"""FastAPI app: the relay's request-driven HTTP surface; device traffic arrives on /webhooks/mqtt."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app import alerts as alerts_module
from app import live, push_webpush, scheduler, static_web
from app import move as move_module
from app import sysmsg as sysmsg_module
from app.backends.registry import build_registry
from app.backends.webapp import NullFCMClient
from app.base_path import BasePathMiddleware
from app.broker import BrokerClient, make_broker_client
from app.broker_mqtt import MqttBrokerClient
from app.config import Settings, auth_backend
from app.db.firestore import get_db
from app.fed import sender as fed_sender
from app.ingest import Ingest
from app.location import Location
from app.logging_config import configure_logging, request_id_var
from app.move_source import MoveError
from app.ring import Ring
from app.routers import (
    admin,
    auth_home,
    battery,
    book,
    bridge,
    ca,
    conversations,
    dev,
    devdb,
    device_book,
    devices,
    family,
    family_bridge_health,
    family_bridges,
    family_move,
    fed,
    fed_admin,
    fwcache,
    hooks_admin,
    hooks_api,
    internal,
    me,
    move,
    push,
    webhooks,
)
from app.routing import Routing
from app.store.families import FROZEN_REPLY, FamilyFrozen

configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
logger = logging.getLogger("relay.api")

REQUEST_ID_HEADER = "X-Request-Id"

MOVING_DETAIL = "moving"
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_MOVING_EXEMPT = ("/api/admin/move", "/api/auth/")


def create_app(
    settings: Settings | None = None,
    broker_client: BrokerClient | None = None,
) -> FastAPI:
    """Build the app; tests inject a fake `BrokerClient`."""

    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings
        app.state.broker = broker_client or make_broker_client(settings)
        # One backend registry per app; /api/me/backends calls `start_link()` on a new backend.
        fcm_client = None
        if settings.push_backend == "fcm":
            from app.backends.fcm import FirebaseFCMClient

            fcm_client = FirebaseFCMClient()
        # alerts keeps a module-level FCM client; reset it on every create_app().
        alerts_module.set_fcm_client(fcm_client if fcm_client is not None else NullFCMClient())
        sysmsg_module.set_broker(app.state.broker)
        # The sender has no request to read settings from.
        fed_sender.configure(settings)
        push_webpush.set_sender(
            push_webpush.WebPushSender(
                settings.webpush_vapid_private_key,  # type: ignore[arg-type]
                settings.webpush_subject or "mailto:pager@localhost",
                base_url=settings.public_base_url,
            )
            if settings.webpush_configured
            else push_webpush.NullWebPushSender()
        )
        app.state.backend_registry = build_registry(app.state.broker, fcm_client=fcm_client)
        # One Routing instance shared by the webhook path and every API router.
        app.state.routing = Routing(app.state.broker, registry=app.state.backend_registry)
        app.state.ingest = Ingest(app.state.broker, app.state.routing, settings)
        # Shares the Routing instance so a claimed `loc_req` redelivers through one registry.
        app.state.location = Location(app.state.routing)
        app.state.ring = Ring(app.state.routing)
        get_db()  # fail fast at startup if Firestore/Auth are misconfigured
        # Under BROKER_MODE=mqtt, device messages go to the same dispatch as the webhook route.
        mqtt_client = app.state.broker if isinstance(app.state.broker, MqttBrokerClient) else None
        if mqtt_client is not None:
            ingest = app.state.ingest
            mqtt_client.start(lambda topic, payload, _qos: webhooks.dispatch(ingest, topic, payload))
        scheduled = None
        if settings.scheduler_mode == "internal":
            scheduled = asyncio.create_task(scheduler.run(app.state.routing))
        yield
        if scheduled is not None:
            scheduled.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await scheduled
        if mqtt_client is not None:
            mqtt_client.stop()

    app = FastAPI(title="School Pager Relay", lifespan=lifespan)

    # Correlation id: the caller's X-Request-Id if sent, else generated; echoed on the response.
    @app.middleware("http")
    async def _request_id_middleware(request: Request, call_next):
        request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        token = request_id_var.set(request_id)
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response

    # While frozen for a move nothing may change that the bundle does not carry; the Move routes
    # and the sign-in answers are the exceptions.
    @app.middleware("http")
    async def _moving_guard(request: Request, call_next):
        path = request.url.path
        if (
            request.method in _WRITE_METHODS
            and path.startswith("/api/")
            and not path.startswith(_MOVING_EXEMPT)
            and await run_in_threadpool(move_module.frozen_for_move)
        ):
            return JSONResponse(status_code=503, content={"detail": MOVING_DETAIL})
        return await call_next(request)

    @app.exception_handler(MoveError)
    async def _move_error(_request: Request, exc: MoveError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.body())

    @app.exception_handler(FamilyFrozen)
    async def _family_frozen(_request: Request, _exc: FamilyFrozen) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": FROZEN_REPLY})

    app.include_router(webhooks.router)
    app.include_router(bridge.router)
    app.include_router(ca.router)
    app.include_router(admin.router)
    app.include_router(hooks_admin.router)
    app.include_router(hooks_api.router)
    app.include_router(dev.router)
    if settings.dev_mode:
        # Raw store access for e2e tooling; never registered in a real deployment.
        app.include_router(devdb.router)
    app.include_router(devices.router)
    app.include_router(battery.router)
    app.include_router(device_book.router)
    app.include_router(conversations.router)
    app.include_router(family.router)
    app.include_router(family_bridges.router)
    app.include_router(family_bridges.me_router)
    app.include_router(family_move.router)
    app.include_router(family_bridge_health.router)
    app.include_router(book.router)
    app.include_router(me.router)
    app.include_router(move.router)
    app.include_router(move.me_router)
    app.include_router(move.import_router)
    app.include_router(move.public_router)
    app.include_router(push.router)
    app.include_router(internal.router)
    app.include_router(fed.router)
    app.include_router(fed_admin.state_router)
    app.include_router(fed_admin.admin_router)
    app.include_router(fed_admin.family_router)
    if auth_backend() == "home":
        app.include_router(auth_home.router)
        app.include_router(auth_home.setup_router)
    if settings.fw_cache == "local":
        app.include_router(fwcache.router)
    if settings.db_backend == "sqlite":
        # Live reads over SSE need the shim's change feed.
        app.include_router(live.router)

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        # Checks Firestore and the broker; no Cloud Run probe uses this route.
        firestore_ok = True
        try:
            get_db().collection("settings").document("meta").get()
        except Exception:
            logger.exception("healthz: firestore check failed")
            firestore_ok = False

        broker_ok = True
        try:
            broker_ok = app.state.broker.healthcheck()
        except Exception:
            logger.exception("healthz: broker check failed")
            broker_ok = False

        ok = firestore_ok and broker_ok
        body = {"ok": ok, "firestore": firestore_ok, "broker": broker_ok}
        return JSONResponse(status_code=200 if ok else 503, content=body)

    # Registered last so it only sees unclaimed paths.
    if static_web.WEB_ROOT.is_dir():
        static_web.mount(app, base_path=settings.base_path)

    # Added last, so it is outermost and every other middleware sees the path without the prefix.
    if settings.base_path:
        app.add_middleware(BasePathMiddleware, base_path=settings.base_path)

    return app


app = create_app()
