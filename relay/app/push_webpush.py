"""Web Push (VAPID, RFC 8291) to browsers, with an SSRF guard on subscription endpoints."""

from __future__ import annotations

import ipaddress
import json
import logging
import socket
from collections.abc import Callable
from typing import Protocol
from urllib.parse import urlsplit

import requests
from py_vapid import Vapid02, VapidException
from pywebpush import WebPushException, webpush

from app.store import push_subscriptions as subs_store
from app.store import vapid as vapid_store

logger = logging.getLogger("relay.push_webpush")

TTL_S = 14400
_HEADERS = {"Urgency": "high"}
_DEAD_STATUSES = (404, 410)
_TIMEOUT_S = 10


class EndpointRefused(ValueError):
    """The endpoint's host is not a public push service address."""


def _getaddrinfo(host: str) -> list[str]:
    return [ai[4][0] for ai in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]


_resolver: Callable[[str], list[str]] = _getaddrinfo


def set_resolver(fn: Callable[[str], list[str]] | None) -> None:
    """Test seam: `fn(host) -> [address, ...]`; None restores getaddrinfo."""
    global _resolver
    _resolver = fn or _getaddrinfo


def _is_public(text: str) -> bool:
    try:
        addr = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_global


def check_endpoint(endpoint: str) -> None:
    """Raise `EndpointRefused` unless `endpoint` is https and every resolved address is global."""
    try:
        parts = urlsplit(endpoint)
        host = parts.hostname
    except ValueError as exc:
        raise EndpointRefused("malformed endpoint") from exc
    if parts.scheme != "https" or not host:
        raise EndpointRefused("endpoint must be an https:// URL")
    try:
        addrs = [host] if _literal(host) else _resolver(host)
    except (OSError, UnicodeError) as exc:
        raise EndpointRefused(f"endpoint host {host!r} does not resolve") from exc
    if not addrs:
        raise EndpointRefused(f"endpoint host {host!r} does not resolve")
    bad = [a for a in addrs if not _is_public(a)]
    if bad:
        raise EndpointRefused(f"endpoint host {host!r} is not a public address")


def _literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


class BrowserPushSender(Protocol):
    # False when no VAPID key is set; `BrowserPush` then skips listing subscriptions.
    configured: bool

    def send(
        self, uid: str, subs: list[subs_store.PushSubscription], data: dict[str, str]
    ) -> None: ...


class NullWebPushSender:
    """No VAPID key configured: nothing is sent."""

    configured = False

    def send(
        self, uid: str, subs: list[subs_store.PushSubscription], data: dict[str, str]
    ) -> None:
        return None


class WebPushSender:
    configured = True

    def __init__(
        self,
        private_key: str,
        subject: str,
        session: requests.Session | None = None,
        base_url: str | None = None,
    ) -> None:
        self._vapid = Vapid02.from_string(private_key)
        self._subject = subject
        try:
            self._vapid.sign({"sub": subject, "aud": "https://push.invalid"})
        except VapidException as exc:
            logger.error("web push: subject %r is unusable, every send will fail: %s", subject, exc)
        self._session = session
        self._base_url = (base_url or "").rstrip("/")
        self._moved_vapid: dict[str, Vapid02] = {}

    def _moved_key(self, kid: str) -> Vapid02 | None:
        """The key of a moved-from server, read once it exists."""
        if kid not in self._moved_vapid:
            key = vapid_store.get(kid)
            if key is not None:
                self._moved_vapid[kid] = Vapid02.from_string(key.privateKey)
        return self._moved_vapid.get(kid)

    def send(
        self, uid: str, subs: list[subs_store.PushSubscription], data: dict[str, str]
    ) -> None:
        own = [s for s in subs if s.vapidKid is None]
        self._send_each(uid, own, self._vapid, data)
        moved: dict[str, list[subs_store.PushSubscription]] = {}
        for s in subs:
            if s.vapidKid is not None:
                moved.setdefault(s.vapidKid, []).append(s)
        if not moved:
            return
        # the browser's service worker belongs to the old origin: the click opens this server
        url = data.get("url")
        if self._base_url and url and url.startswith("/"):
            data = {**data, "url": self._base_url + url}
        for kid, group in sorted(moved.items()):
            key = self._moved_key(kid)
            if key is None:
                logger.warning(
                    "web push: %d moved subscription(s) but no vapid/%s key", len(group), kid
                )
                continue
            self._send_each(uid, group, key, data)

    def _send_each(
        self,
        uid: str,
        subs: list[subs_store.PushSubscription],
        vapid: Vapid02,
        data: dict[str, str],
    ) -> None:
        body = json.dumps(data, separators=(",", ":"))
        for sub in subs:
            try:
                check_endpoint(sub.endpoint)
            except EndpointRefused as exc:
                logger.warning("web push to subscription %s… skipped: %s", sub.id[:12], exc)
                continue
            try:
                webpush(
                    subscription_info={
                        "endpoint": sub.endpoint,
                        "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
                    },
                    data=body,
                    vapid_private_key=vapid,
                    # fresh dict per send: pywebpush fills `aud` from the endpoint origin
                    vapid_claims={"sub": self._subject},
                    ttl=TTL_S,
                    headers=dict(_HEADERS),
                    timeout=_TIMEOUT_S,
                    requests_session=self._session,
                )
            except WebPushException as exc:
                status = exc.response.status_code if exc.response is not None else None
                if status in _DEAD_STATUSES:
                    subs_store.remove(uid, sub.id)
                    logger.info("web push subscription %s… gone (%s), removed", sub.id[:12], status)
                else:
                    logger.info("web push failed for subscription %s…: %s", sub.id[:12], exc)
            except requests.RequestException as exc:
                logger.info("web push failed for subscription %s…: %s", sub.id[:12], exc)


_sender: BrowserPushSender = NullWebPushSender()


def set_sender(sender: BrowserPushSender) -> None:
    """Replace the process-wide sender."""
    global _sender
    _sender = sender


def get_sender() -> BrowserPushSender:
    return _sender
