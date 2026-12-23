"""Opt-in automatic top-ups. A purchase needs carrier-sourced evidence that the line is out of
texts (never an estimate), is created by a transaction under a deterministic id, and is bounded by
rails that count calendar months: the plan cycle is inferred and a money cap must not depend on it.
See docs/BRIDGE_HEALTH_DESIGN.md section 6."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from pydantic import BaseModel

from app import alerts as alerts_module
from app import clockfmt, notices, topups
from app.broker import BrokerClient
from app.carriers import registry
from app.carriers.base import AutoState, CarrierState
from app.store import bridges as bridges_store
from app.store import families as families_store
from app.store import topups as topups_store
from app.store.topups import COUNTED, Duplicate, Refused, TopupDoc

logger = logging.getLogger("relay.auto_topup")

# Counted automatic top-ups per bridge per calendar month in `unlimited` mode.
AUTO_MAX_PER_MONTH = 3
# Automatic rows of any state per bridge per calendar month.
AUTO_MAX_ATTEMPTS = 4
# Between counted automatic top-ups.
AUTO_MIN_GAP_S = 6 * 3600
# After the 1st and 2nd consecutive automatic failure; the 3rd pauses.
AUTO_BACKOFF_S = (6 * 3600, 24 * 3600)
EVIDENCE_MAX_AGE_S = 2 * 3600

HELD_CODE = "topup_auto_held"

HeldReason = str


class TooSoon(Refused):
    """The last counted automatic top-up is under `AUTO_MIN_GAP_S` old."""


def _ts(row: TopupDoc) -> int:
    return int(topups_store.aware(row.at).timestamp())


def _in_month(row: TopupDoc, start: datetime, end: datetime) -> bool:
    return start <= topups_store.aware(row.at) < end


def auto_guard(
    rows: list[TopupDoc], month_start: datetime, month_end: datetime, mode: str, now: int
) -> None:
    """Runs inside the creating transaction on the rows it read; raises `Refused(403)` over a
    cap and `TooSoon` inside the minimum gap."""
    auto = [r for r in rows if r.by == "auto" and _in_month(r, month_start, month_end)]
    counted = [r for r in auto if r.state in COUNTED]
    if mode == "unlimited" and len(counted) >= AUTO_MAX_PER_MONTH:
        raise Refused(403, f"{len(counted)} of {AUTO_MAX_PER_MONTH} automatic top-ups used this month")
    if len(auto) >= AUTO_MAX_ATTEMPTS:
        raise Refused(403, f"{len(auto)} automatic attempts this month")
    newest = max((_ts(r) for r in rows if r.by == "auto" and r.state in COUNTED), default=None)
    if newest is not None and now - newest < AUTO_MIN_GAP_S:
        raise TooSoon(409, "too soon after the last automatic top-up")


class AutoStatus(BaseModel):
    """What the web shows about automatic top-up for one bridge."""

    enabled: bool
    available: bool
    unavailableReason: str | None
    active: bool
    paused: bool
    pausedAt: datetime | None
    heldReason: str | None
    retryAt: datetime | None
    cap: int | None
    usedAuto: int
    canResume: bool


def _when(epoch: int | None) -> datetime | None:
    return datetime.fromtimestamp(epoch, tz=UTC) if epoch is not None else None


def status(
    bridge: bridges_store.Bridge, *, can_resume: bool, now: datetime | None = None
) -> AutoStatus:
    now = now or datetime.now(UTC)
    family = families_store.get_family(bridge.familyId)
    policy = family.settings.topup if family is not None else families_store.TopupSettings()
    state = bridge.carrier or CarrierState()
    carrier = registry.get(state.id)
    reason: str | None = None
    if policy.mode == "off":
        reason = "top-ups are off for this family"
    elif not carrier.topup_packs():
        reason = f"{carrier.name} has no top-up"
    elif not carrier.auto_topup_ok:
        reason = f"automatic top-up is not verified for {carrier.name} yet"
    start, end = topups.month_bounds(bridge.familyId, now)
    used = sum(
        1
        for r in topups_store.list_recent(bridge.id, limit=10_000)
        if r.by == "auto" and r.state in COUNTED and _in_month(r, start, end)
    )
    paused = state.auto.pausedAt is not None
    available = reason is None
    return AutoStatus(
        enabled=policy.auto,
        available=available,
        unavailableReason=reason,
        active=policy.auto and available and not paused,
        paused=paused,
        pausedAt=_when(state.auto.pausedAt),
        heldReason=state.auto.heldReason,
        retryAt=_when(state.auto.retryAt) if state.auto.heldReason == "failed" else None,
        cap={"unlimited": AUTO_MAX_PER_MONTH, "limited": policy.perMonth}.get(policy.mode),
        usedAuto=used,
        canResume=paused and can_resume,
    )


def released(auto: AutoState, now: int, *, pause: bool) -> AutoState:
    """`auto` with the hold cleared, and the pause too when `pause`. A cleared pause also sets
    `resumedAt` so the paused row is not read as a new `unconfirmed` one."""
    update: dict = {"heldReason": None, "heldAt": None, "retryAt": None}
    if pause:
        update.update({"pausedAt": None, "pausedRow": None, "resumedAt": now})
    return auto.model_copy(update=update)


def resume(bridge: bridges_store.Bridge, *, now: int) -> CarrierState:
    """An admin pressed Resume."""
    state = bridges_store.update_carrier(
        bridge.id, lambda s: s.model_copy(update={"auto": released(s.auto, now, pause=True)})
    )
    alerts_module.resolve_system(bridge.familyId, HELD_CODE, bridge.id)
    return state


def _hold_text(reason: str, carrier_name: str, family_id: str, note: str | None, retry_at: int | None) -> str:
    if reason == "failed":
        why = " ".join((note or "no reason given").split())[:40]
        return f"Automatic top-up failed: {why}. Retrying after {clockfmt.clock(retry_at or 0, family_id)}."
    if reason == "paused_failed":
        return f"Automatic top-up failed 3 times. Paused; check the {carrier_name} account."
    if reason == "paused_unconfirmed":
        return f"Automatic top-up got no clear reply from {carrier_name}. Paused; check the account."
    return "Bridge phone is out of texts; automatic top-ups for this month are used up."


def _hold(
    bridge: bridges_store.Bridge,
    reason: HeldReason,
    now: int,
    broker: BrokerClient | None,
    *,
    pause_row: str | None = None,
    pause: bool = False,
    note: str | None = None,
    retry_at: int | None = None,
) -> None:
    """Records why nothing is being bought; the notice goes out only when the reason changes."""
    changed = False

    def fn(s: CarrierState) -> CarrierState:
        nonlocal changed
        changed = s.auto.heldReason != reason
        update: dict = {"retryAt": retry_at}
        if changed:
            update.update({"heldReason": reason, "heldAt": now})
        if pause:
            update.update({"pausedAt": now, "pausedRow": pause_row})
        return s.model_copy(update={"auto": s.auto.model_copy(update=update)})

    bridges_store.update_carrier(bridge.id, fn)
    if not changed:
        return
    name = registry.get(bridge.carrier.id if bridge.carrier else None).name
    notices.notify(
        bridge.familyId, HELD_CODE, _hold_text(reason, name, bridge.familyId, note, retry_at),
        key=bridge.id, pager=False, since=now, broker=broker,
    )


def _mark_check_due(bridge_id: str) -> None:
    bridges_store.update_carrier(bridge_id, lambda s: s.model_copy(update={"checkDue": True}))


def consider(bridge: bridges_store.Bridge, *, now: int, broker: BrokerClient | None = None) -> str:
    """Buys a top-up when the rules say so; returns what happened (for logs and tests). Never
    raises: it runs inside the webhook and the tick."""
    try:
        return _consider(bridge, now, broker)
    except Exception:
        logger.exception("auto top-up failed bridge=%s", bridge.id)
        return "error"


def _consider(stale: bridges_store.Bridge, now: int, broker: BrokerClient | None) -> str:
    bridge = bridges_store.get(stale.id)
    if bridge is None:
        return "unavailable"
    state = bridge.carrier or CarrierState()
    carrier = registry.get(state.id)
    rows = topups_store.list_recent(bridge.id, limit=10_000)
    autos = [r for r in rows if r.by == "auto"]

    # An unconfirmed purchase may have cost money: stop until a person looks, switch or not.
    newest = autos[0] if autos else None
    if (
        newest is not None
        and newest.state == "unconfirmed"
        and _ts(newest) > state.auto.resumedAt
        and state.auto.pausedRow != newest.id
    ):
        _hold(bridge, "paused_unconfirmed", now, broker, pause=True, pause_row=newest.id)
        return "paused"

    family = families_store.get_family(bridge.familyId)
    if family is None:
        return "unavailable"
    policy = family.settings.topup
    if not (policy.auto and policy.mode != "off" and carrier.auto_topup_ok):
        return "off"
    pack = next((p for p in carrier.topup_packs() if p.command.method == "sms"), None)
    if (
        pack is None
        or not bridge.paired
        or not bridge.caps.sms
        or (bridge.health is not None and bridge.health.state == "offline")
        or family.frozen
    ):
        return "unavailable"

    if state.auto.pausedAt is not None:
        return "paused"
    if any(r.state == "requested" for r in rows):
        return "in_flight"

    # Consecutive failed automatic rows since the last settled one (or the last resume).
    failures: list[TopupDoc] = []
    for r in autos:
        if _ts(r) <= state.auto.resumedAt or r.state != "failed":
            break
        failures.append(r)
    if len(failures) >= 3:
        _hold(bridge, "paused_failed", now, broker, pause=True)
        return "paused"
    retry_due = False
    if failures:
        retry_at = _ts(failures[0]) + AUTO_BACKOFF_S[len(failures) - 1]
        if now < retry_at:
            _hold(bridge, "failed", now, broker, note=failures[0].note, retry_at=retry_at)
            return "backoff"
        retry_due = True

    balance = state.balance
    if balance is None or balance.source != "carrier" or balance.texts is None or balance.texts > 0:
        return "no_evidence"
    newer_than = max((_ts(r) for r in rows if r.state in COUNTED), default=-1)
    newer_than = max(newer_than, max((_ts(r) for r in autos), default=-1))
    if balance.at <= newer_than:
        # The same evidence already bought, or failed: only a new balance can buy again.
        if retry_due:
            _mark_check_due(bridge.id)
            return "check_due"
        return "no_evidence"
    if now - balance.at > EVIDENCE_MAX_AGE_S:
        if state.auto.heldReason == "limit":
            return "limit"
        _mark_check_due(bridge.id)
        return "check_due"

    when = datetime.fromtimestamp(now, tz=UTC)
    start, end = topups.month_bounds(bridge.familyId, when)
    mode = policy.mode
    try:
        topups.request(
            bridge, pack.id, "auto", now=when, topup_id=f"t_auto_{balance.at}",
            evidence_at=balance.at,
            guard=lambda locked: auto_guard(locked, start, end, mode, now),
        )
    except Duplicate:
        return "duplicate"
    except TooSoon:
        return "backoff"
    except Refused as exc:
        if exc.status == 403:
            _hold(bridge, "limit", now, broker)
            return "limit"
        if exc.status == 409:
            return "in_flight"
        logger.warning("auto top-up refused bridge=%s status=%s: %s", bridge.id, exc.status, exc.detail)
        return "unavailable"
    logger.info("auto top-up requested bridge=%s evidence=%s", bridge.id, balance.at)
    return "bought"
