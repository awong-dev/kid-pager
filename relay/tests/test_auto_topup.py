# ruff: noqa: F811
"""Opt-in automatic top-up: gates, evidence, rails, backoff, pauses, renewal and the resume route."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from firebase_admin import auth as fb_auth

from app import auto_topup, notices, topups
from app.carriers import service as svc
from app.carriers.base import BalanceDoc, CarrierState, Pack
from app.carriers.usmobile import SERVICE_NUMBER, UsMobile
from app.db.firestore import get_db
from app.store import bridge_outbox, carrier_log
from app.store import bridges as bridges_store
from app.store import families as families_store
from app.store import topups as topups_store
from app.store import users as users_store
from tests.bridge_world import (  # noqa: F401
    RecordingFCM,
    World,
    broker,
    client,
    fcm,
    make_pager_device,
    pair_bridge,
    world,
)
from tests.fake_transport import FakeBrokerClient
from tests.firebase_test_utils import auth_header
from tests.test_bridge_health import _texts
from tests.test_carriers import Env
from tests.test_carriers_usmobile import RECORDED_MENU, RECORDED_REJECTED

# Noon on 15 Dec 2026 in Los Angeles: mid-month, so offsets of a few days stay in the month.
NOW = int(datetime(2026, 12, 15, 20, 0, tzinfo=UTC).timestamp())
H = 3600


@pytest.fixture(autouse=True)
def _zone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELAY_TIMEZONE", "America/Los_Angeles")


@pytest.fixture
def env(client: TestClient, world: World, broker: FakeBrokerClient) -> Env:
    return Env(client, world, broker)


def _policy(world: World, mode: str = "unlimited", *, auto: bool = True, per_month: int | None = None) -> None:
    topup: dict = {"mode": mode, "auto": auto}
    if per_month is not None:
        topup["perMonth"] = per_month
    families_store.update_family(
        world.family_id,
        settings=families_store.FamilySettingsPatch.model_validate({"topup": topup}),
    )


@pytest.fixture
def armed(env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    """Switch on, `unlimited`, and a carrier that has been verified (as a test double)."""
    monkeypatch.setattr(UsMobile, "auto_topup_ok", True)
    _policy(env.world)
    return env


def _evidence(env: Env, at: int, texts: int = -4, source: str = "carrier", sent: int = 0) -> None:
    bridges_store.update_carrier(
        env.bridge.id,
        lambda s: s.model_copy(
            update={"balance": BalanceDoc(texts=texts, at=at, source=source, dataMb=100), "sentSince": sent}
        ),
    )


def _row(env: Env, topup_id: str, state: str, at: int, *, by: str = "auto", evidence: int | None = None) -> None:
    get_db().collection("bridges").document(env.bridge.id).collection("topups").document(topup_id).set(
        {
            "pack": "text100", "packLabel": "100 texts", "texts": 100, "by": by,
            "at": datetime.fromtimestamp(at, UTC), "state": state, "outboxId": None, "note": None,
            "evidenceAt": evidence,
        }
    )


def _consider(env: Env, now: int = NOW) -> str:
    return auto_topup.consider(env.fresh(), now=now, broker=env.broker)


def _rows(env: Env) -> list[topups_store.TopupDoc]:
    return topups_store.list_recent(env.bridge.id)


def _tu_items(env: Env) -> list[bridge_outbox.OutboxItem]:
    return [i for i in bridge_outbox.list_pending(env.bridge.id) if i.id.startswith("ob_cr_tu_")]


class _Spy:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.codes: list[tuple[str, str]] = []
        real = notices.notify

        def notify(family_id, code, text, **kw):
            self.codes.append((code, text))
            return real(family_id, code, text, **kw)

        monkeypatch.setattr(notices, "notify", notify)

    def held(self) -> list[str]:
        return [t for c, t in self.codes if c == auto_topup.HELD_CODE]


# ---- gates -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("switch", "mode", "verified"),
    [(False, "unlimited", True), (True, "off", True), (True, "unlimited", False), (False, "off", False)],
)
def test_any_gate_off_means_no_row_on_any_path(
    env: Env, monkeypatch: pytest.MonkeyPatch, switch: bool, mode: str, verified: bool
):
    monkeypatch.setattr(UsMobile, "auto_topup_ok", verified)
    _policy(env.world, mode, auto=switch)
    now = int(time.time())
    _evidence(env, now - 5)
    assert _consider(env, now) == "off"
    assert svc.tick(now=now + 10, broker=env.broker) >= 0
    # The webhook path: a carrier balance of -4 arrives.
    env.sms_event("You have -4 TEXTS, 0 MINUTES and 100MB DATA")
    assert _rows(env) == [] and _tu_items(env) == []


def test_the_shipped_carrier_cannot_buy_with_the_family_switch_off(env: Env):
    _policy(env.world, auto=False)
    assert UsMobile.auto_topup_ok is True
    _evidence(env, NOW - 5)
    assert _consider(env) == "off" and _rows(env) == []


def test_frozen_family_and_offline_bridge_are_unavailable(armed: Env):
    _evidence(armed, NOW - 5)
    families_store.set_frozen(armed.world.family_id, True)
    assert _consider(armed) == "unavailable"
    families_store.set_frozen(armed.world.family_id, False)
    get_db().collection("bridges").document(armed.bridge.id).update({"health": {"state": "offline", "since": 1}})
    assert _consider(armed) == "unavailable"
    assert _rows(armed) == []


# ---- evidence ---------------------------------------------------------------------------


def test_an_estimate_never_buys_and_asks_for_a_check(armed: Env):
    now = int(time.time())
    _evidence(armed, now - 100, texts=10, sent=15)  # carrier said 10, then 15 parts went out
    assert svc.evaluate_level(armed.bridge.id, now=now, broker=armed.broker) == "out"
    assert armed.carrier().checkDue is True
    assert _consider(armed, now) == "no_evidence"
    # An estimate-sourced negative number is no evidence either.
    _evidence(armed, now - 5, texts=-3, source="estimate")
    assert _consider(armed, now) == "no_evidence" and _rows(armed) == []


def test_a_positive_or_unlimited_balance_is_no_evidence(armed: Env):
    _evidence(armed, NOW - 5, texts=1)
    assert _consider(armed) == "no_evidence"
    bridges_store.update_carrier(
        armed.bridge.id,
        lambda s: s.model_copy(update={"balance": BalanceDoc(texts=None, at=NOW - 5, source="carrier")}),
    )
    assert _consider(armed) == "no_evidence" and _rows(armed) == []


def test_stale_evidence_asks_for_a_new_check_instead_of_buying(armed: Env):
    _evidence(armed, NOW - auto_topup.EVIDENCE_MAX_AGE_S - 1)
    assert _consider(armed) == "check_due"
    assert armed.carrier().checkDue is True and _rows(armed) == []


def test_fresh_evidence_buys_exactly_once_however_often_it_is_seen(armed: Env):
    now = int(time.time())
    # The webhook path: a BALANCE reply of -4 buys on the spot.
    armed.sms_event("You have -4 TEXTS, 0 MINUTES and 100MB DATA")
    (row,) = _rows(armed)
    bal = armed.carrier().balance
    assert bal is not None and bal.dataMb == 100
    assert row.by == "auto" and row.state == "requested" and row.id == f"t_auto_{bal.at}"
    assert row.evidenceAt == bal.at and row.texts == 100
    (item,) = _tu_items(armed)
    assert item.text == "TOPUP" and item.to == {"phone": SERVICE_NUMBER}
    assert ("out", "topup") in [(r.dir, r.kind) for r in carrier_log.list_recent(armed.bridge.id)]
    # The tick sees the same evidence: nothing more, however many times.
    for k in range(3):
        assert svc.tick(now=now + 60 * (k + 1), broker=armed.broker) >= 0
        assert _consider(armed, now + 60 * (k + 1)) in ("in_flight", "no_evidence")
    assert len(_rows(armed)) == 1 and len(_tu_items(armed)) == 1


def test_a_second_balance_while_one_waits_does_not_buy(armed: Env):
    _evidence(armed, NOW - 20)
    assert _consider(armed) == "bought"
    _evidence(armed, NOW + 30)
    assert _consider(armed, NOW + 40) == "in_flight"
    assert len(_rows(armed)) == 1


# ---- concurrency ------------------------------------------------------------------------


def test_concurrent_considers_on_the_same_evidence_create_one_row(
    armed: Env, monkeypatch: pytest.MonkeyPatch
):
    _evidence(armed, NOW - 20)
    n = 6
    barrier = threading.Barrier(n)
    real = topups_store.list_recent

    def racing(bridge_id: str, limit: int = 100):
        rows = real(bridge_id, limit=limit)
        barrier.wait(15)  # every thread has read "no row" before any of them writes
        return rows

    monkeypatch.setattr(topups_store, "list_recent", racing)
    results: list[str] = []
    lock = threading.Lock()
    bridge = armed.fresh()

    def run() -> None:
        out = auto_topup.consider(bridge, now=NOW, broker=armed.broker)
        with lock:
            results.append(out)

    threads = [threading.Thread(target=run) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    monkeypatch.undo()
    assert sorted(results) == ["bought"] + ["duplicate"] * (n - 1), results
    assert len(topups_store.list_recent(armed.bridge.id)) == 1
    assert len(_tu_items(armed)) == 1


def test_the_store_refuses_a_second_create_under_the_same_id(armed: Env):
    bridge = armed.fresh()
    when = datetime.fromtimestamp(NOW, UTC)
    start, end = topups.month_bounds(bridge.familyId, when)
    args = {
        "pack": "text100", "pack_label": "100 texts", "texts": 100, "by": "auto", "now": when,
        "month_start": start, "month_end": end, "limit": None,
    }
    topups_store.request(bridge.id, "t_auto_1", **args)
    topups_store.set_state(bridge.id, "t_auto_1", "failed", only_from=("requested",))
    with pytest.raises(topups_store.Duplicate) as exc:
        topups_store.request(bridge.id, "t_auto_1", **args)
    assert exc.value.row.id == "t_auto_1"
    assert len(_rows(armed)) == 1


# ---- rails ------------------------------------------------------------------------------


def test_limited_mode_shares_the_per_month_limit_with_presses(armed: Env, monkeypatch: pytest.MonkeyPatch):
    _policy(armed.world, "limited", per_month=1)
    spy = _Spy(monkeypatch)
    _row(armed, "t_press", "confirmed", NOW - 20 * H, by="adm")
    _evidence(armed, NOW - 20)
    assert _consider(armed) == "limit"
    assert [r.id for r in _rows(armed)] == ["t_press"]
    assert armed.carrier().auto.heldReason == "limit"
    assert _consider(armed) == "limit"
    assert len(spy.held()) == 1  # told once


def test_unlimited_stops_at_three_counted_automatic_top_ups_and_says_so_once(
    armed: Env, monkeypatch: pytest.MonkeyPatch
):
    spy = _Spy(monkeypatch)
    for i in range(3):
        _row(armed, f"t_auto_old{i}", "confirmed", NOW - (7 + 7 * i) * H)
    _evidence(armed, NOW - 20)
    assert _consider(armed) == "limit"
    assert _consider(armed, NOW + 5) == "limit"
    assert len(_rows(armed)) == 3 and _tu_items(armed) == []
    assert spy.held() == ["Bridge phone is out of texts; automatic top-ups for this month are used up."]


def test_at_most_four_automatic_attempts_a_month(armed: Env):
    _row(armed, "t_auto_a", "confirmed", NOW - 10 * H)
    for i, hours in enumerate((20, 30, 40)):
        _row(armed, f"t_auto_f{i}", "failed", NOW - hours * H)
    _evidence(armed, NOW - 20)
    assert _consider(armed) == "limit" and len(_rows(armed)) == 4


def test_six_hours_between_counted_automatic_top_ups(armed: Env):
    _row(armed, "t_auto_a", "confirmed", NOW - 3 * H)
    _evidence(armed, NOW - 20)
    assert _consider(armed) == "backoff"
    assert armed.carrier().auto.heldReason is None  # waiting, not held
    assert len(_rows(armed)) == 1
    _evidence(armed, NOW + 3 * H + 1)
    assert _consider(armed, NOW + 3 * H + 10) == "bought"


def test_the_guard_runs_on_the_rows_it_is_given():
    when = datetime.fromtimestamp(NOW, UTC)
    start, end = datetime(2026, 12, 1, 8, tzinfo=UTC), datetime(2027, 1, 1, 8, tzinfo=UTC)
    rows = [
        topups_store.TopupDoc(id=f"t_auto_{i}", pack="p", by="auto", at=when, state="confirmed")
        for i in range(3)
    ]
    with pytest.raises(topups_store.Refused):
        auto_topup.auto_guard(rows, start, end, "unlimited", NOW)
    # limited mode leaves the count to `perMonth`; the gap still applies.
    with pytest.raises(auto_topup.TooSoon):
        auto_topup.auto_guard(rows, start, end, "limited", NOW + 60)


# ---- backoff and pause -------------------------------------------------------------------


def test_a_failure_backs_off_six_hours_then_a_day_then_pauses(armed: Env, monkeypatch: pytest.MonkeyPatch):
    spy = _Spy(monkeypatch)
    _row(armed, "t_auto_1", "failed", NOW - 3 * H)
    _evidence(armed, NOW - 20)
    assert _consider(armed) == "backoff"
    auto = armed.carrier().auto
    assert auto.heldReason == "failed" and auto.retryAt == NOW - 3 * H + 6 * H
    assert spy.held() and spy.held()[0].startswith("Automatic top-up failed: ")
    assert spy.held()[0].endswith(".") and "Retrying after" in spy.held()[0]
    # After six hours a new balance buys again.
    later = NOW + 3 * H + 5
    _evidence(armed, later - 20)
    assert _consider(armed, later) == "bought"
    assert armed.carrier().auto.heldReason == "failed"  # cleared by the confirmation, not by buying


def test_the_second_failure_waits_a_day_and_the_third_pauses(armed: Env, monkeypatch: pytest.MonkeyPatch):
    spy = _Spy(monkeypatch)
    _row(armed, "t_auto_1", "failed", NOW - 30 * H)
    _row(armed, "t_auto_2", "failed", NOW - 3 * H)
    _evidence(armed, NOW - 20)
    assert _consider(armed) == "backoff"
    assert armed.carrier().auto.retryAt == NOW - 3 * H + 24 * H
    _row(armed, "t_auto_3", "failed", NOW - 100)
    _evidence(armed, NOW - 20)
    assert _consider(armed) == "paused"
    auto = armed.carrier().auto
    assert auto.pausedAt == NOW and auto.heldReason == "paused_failed"
    assert spy.held()[-1] == "Automatic top-up failed 3 times. Paused; check the US Mobile account."
    assert _consider(armed, NOW + 10) == "paused"


def test_when_the_backoff_is_over_a_stale_failure_asks_for_a_fresh_balance(armed: Env):
    _row(armed, "t_auto_1", "failed", NOW - 7 * H)
    _evidence(armed, NOW - 8 * H)  # older than the failed row: used up
    assert _consider(armed) == "check_due"
    assert armed.carrier().checkDue is True and len(_rows(armed)) == 1


def test_an_unconfirmed_purchase_pauses_on_the_tick_even_with_the_switch_off(env: Env):
    # Nothing here turns the switch on: the row came from before it was turned off.
    now = int(time.time())
    _row(env, "t_auto_1", "unconfirmed", now - 20 * 60, evidence=now - 30 * 60)
    assert svc.tick(now=now, broker=env.broker) == 1
    auto = env.carrier().auto
    assert auto.pausedAt == now and auto.pausedRow == "t_auto_1" and auto.heldReason == "paused_unconfirmed"


def test_an_unanswered_purchase_goes_requested_unconfirmed_paused(armed: Env):
    now = int(time.time())
    _evidence(armed, now - 5)
    assert _consider(armed, now) == "bought"
    (row,) = _rows(armed)
    bridge_outbox.ack(armed.bridge.id, f"ob_cr_tu_{row.id}", "sent", None, 1)
    armed.tick(now=now + 20 * 60)
    assert topups_store.get(armed.bridge.id, row.id).state == "unconfirmed"
    assert armed.carrier().auto.heldReason == "paused_unconfirmed"
    assert _consider(armed, now + 21 * 60) == "paused"
    assert len(_rows(armed)) == 1


def _pause(env: Env, row_id: str = "t_auto_1", at: int | None = None) -> int:
    now = at or int(time.time())
    _row(env, row_id, "unconfirmed", now - 1800, evidence=now - 2000)
    bridges_store.update_carrier(
        env.bridge.id,
        lambda s: s.model_copy(
            update={"auto": s.auto.model_copy(update={
                "pausedAt": now - 60, "pausedRow": row_id, "heldReason": "paused_unconfirmed", "heldAt": now - 60,
            })}
        ),
    )
    return now


def test_a_carrier_balance_above_zero_newer_than_the_pause_clears_it(armed: Env):
    _pause(armed)
    armed.sms_event("You have 50 TEXTS, 0 MINUTES and 100MB DATA")
    auto = armed.carrier().auto
    assert auto.pausedAt is None and auto.heldReason is None
    assert _consider(armed, int(time.time()) + 5) == "no_evidence"  # and it does not re-pause


def test_a_balance_at_or_below_zero_does_not_clear_the_pause(armed: Env):
    _pause(armed)
    armed.sms_event("You have 0 TEXTS, 0 MINUTES and 100MB DATA")
    assert armed.carrier().auto.pausedAt is not None
    assert len(_rows(armed)) == 1


def test_a_late_failure_keeps_the_pause_and_a_late_success_lifts_it(armed: Env):
    _pause(armed)
    armed.sms_event('Top-up failed: payment was declined.')
    assert topups_store.get(armed.bridge.id, "t_auto_1").state == "failed"
    assert armed.carrier().auto.pausedAt is not None
    _pause(armed, "t_auto_2")
    armed.sms_event("Top-up successful! 100 texts have been added. You now have 112 texts remaining.")
    assert topups_store.get(armed.bridge.id, "t_auto_2").state == "confirmed"
    assert armed.carrier().auto.pausedAt is None


def test_a_reply_after_the_window_settles_nothing(armed: Env):
    now = int(time.time())
    _row(armed, "t_auto_1", "unconfirmed", now - topups.REPLY_WINDOW_S - 60)
    assert topups.topup_awaited(armed.fresh(), now) is False
    armed.sms_event("Top-up successful! 100 texts have been added.")
    assert topups_store.get(armed.bridge.id, "t_auto_1").state == "unconfirmed"


# ---- replies and notices -----------------------------------------------------------------


def test_a_topup_ok_with_nothing_waiting_writes_nothing(env: Env):
    before = env.carrier()
    assert env.sms_event("Top-up successful! 100 texts have been added.") == "carrier_unknown"
    assert _rows(env) == [] and env.carrier().balance == before.balance
    assert _texts(env.broker) == []


def test_a_confirmed_automatic_top_up_is_announced_as_automatic(armed: Env):
    _evidence(armed, int(time.time()) - 5)
    assert _consider(armed, int(time.time())) == "bought"
    armed.broker.clear()
    armed.sms_event("Top-up successful! 100 texts have been added. You now have 112 texts remaining.")
    assert _texts(armed.broker) == ["Bridge phone texts topped up automatically. 112 left."]
    (row,) = _rows(armed)
    assert row.state == "confirmed" and armed.carrier().checkDue is True


def test_a_pack_of_unknown_size_leaves_the_balance_and_asks_for_a_check(env: Env, monkeypatch: pytest.MonkeyPatch):
    pack = UsMobile().topup_packs()[0]
    monkeypatch.setattr(UsMobile, "topup_packs", lambda self: [Pack(**{**pack.model_dump(), "texts": None})])
    _policy(env.world, auto=False)
    env.sms_event("You have 3 TEXTS, 0 MINUTES and 100MB DATA")
    env.broker.clear()
    topups.request(env.fresh(), "text100", "adm")
    env.sms_event("Top-up complete.")
    state = env.carrier()
    assert state.balance is not None and state.balance.texts == 3 and state.balance.source == "carrier"
    assert state.checkDue is True
    assert _texts(env.broker) == ["Bridge phone texts topped up."]
    (row,) = _rows(env)
    assert row.texts is None and row.state == "confirmed"


def test_no_automatic_balance_check_while_a_top_up_waits_for_the_carrier(env: Env):
    _policy(env.world, auto=False)
    now = int(time.time())
    topups.request(env.fresh(), "text100", "adm")
    assert env.carrier().lastCheckAt is None  # the first check is due
    assert env.tick(now=now) == 0 and env.pending_checks() == []
    # The carrier's menu is answered inside the conversation; the row stays open, no check yet.
    assert env.sms_event(RECORDED_MENU) == "carrier_topup_prompt"
    (row,) = _rows(env)
    assert row.state == "requested"
    assert [i.text for i in bridge_outbox.list_pending(env.bridge.id) if i.id.startswith("ob_cr_ts_")] == ["3"]
    assert env.tick(now=now + 5) == 0
    # The carrier rejects it: the row is settled and a check after a settled top-up is fine.
    assert env.sms_event(RECORDED_REJECTED) == "carrier_topup_failed"
    assert _rows(env)[0].state == "failed"
    assert env.tick(now=now + 10) == 1


def test_a_menu_reply_with_nothing_waiting_is_not_answered(env: Env):
    assert env.sms_event(RECORDED_MENU) == "carrier_topup_prompt"
    assert [i for i in bridge_outbox.list_pending(env.bridge.id) if i.id.startswith("ob_cr_ts_")] == []
    assert env.carrier().unknownReplies == 1
    assert _rows(env) == []


# ---- renewal -----------------------------------------------------------------------------


def _reply(env: Env, text: str, now: int, n: int) -> None:
    svc.handle_inbound(env.fresh(), SERVICE_NUMBER, text, f"e{n}", now=now, broker=env.broker)


def test_a_texts_rise_with_no_top_up_is_a_renewal(env: Env):
    t0 = NOW
    _reply(env, "You have -4 TEXTS, 0 MINUTES and 100MB DATA", t0, 1)
    assert env.carrier().renewal is None
    _reply(env, "You have 300 TEXTS, 0 MINUTES and 100MB DATA", t0 + 86400 + 6 * H, 2)
    renewal = env.carrier().renewal
    expect = datetime.fromtimestamp(t0 + 86400 + 6 * H, ZoneInfo("America/Los_Angeles")).day
    assert renewal is not None and renewal.day == expect and renewal.at == t0 + 86400 + 6 * H
    assert svc.view(env.fresh()).renewalDay == expect


def test_a_data_rise_alone_is_a_renewal(env: Env):
    _reply(env, "You have -4 TEXTS, 0 MINUTES and 0MB DATA", NOW, 1)
    _reply(env, "You have -4 TEXTS, 0 MINUTES and 100MB DATA", NOW + 2 * H, 2)
    assert env.carrier().renewal is not None
    assert svc.view(env.fresh()).dataMb == 100


def test_sent_texts_do_not_fake_a_renewal(env: Env):
    _reply(env, "You have 100 TEXTS, 0 MINUTES and 100MB DATA", NOW, 1)
    bridges_store.update_carrier(env.bridge.id, lambda s: s.model_copy(update={"sentSince": 100}))
    _reply(env, "You have 40 TEXTS, 0 MINUTES and 100MB DATA", NOW + H, 2)
    assert env.carrier().renewal is None


def test_a_rise_after_a_top_up_is_not_a_renewal(env: Env):
    _reply(env, "You have -4 TEXTS, 0 MINUTES and 100MB DATA", NOW, 1)
    _row(env, "t_press", "confirmed", NOW + H, by="adm")
    _reply(env, "You have 96 TEXTS, 0 MINUTES and 100MB DATA", NOW + 2 * H, 2)
    assert env.carrier().renewal is None


def test_a_bracket_over_three_days_is_not_a_renewal(env: Env):
    _reply(env, "You have -4 TEXTS, 0 MINUTES and 100MB DATA", NOW, 1)
    _reply(env, "You have 300 TEXTS, 0 MINUTES and 100MB DATA", NOW + 3 * 86400 + 1, 2)
    assert env.carrier().renewal is None


def test_the_renewal_redraws_the_next_check(env: Env):
    _reply(env, "You have -4 TEXTS, 0 MINUTES and 100MB DATA", NOW, 1)
    _reply(env, "You have 300 TEXTS, 0 MINUTES and 100MB DATA", NOW + 2 * H, 2)
    nxt = env.carrier().nextCheckAt
    assert nxt is not None and nxt > NOW + 2 * H


# ---- old documents -----------------------------------------------------------------------


def test_documents_without_the_new_fields_validate_with_defaults():
    old = CarrierState.model_validate({"id": "usmobile", "balance": {"texts": 3, "at": 1, "source": "carrier"}})
    assert old.nextCheckAt is None and old.renewal is None and old.auto == auto_topup.AutoState()
    assert old.balance is not None and old.balance.dataMb is None
    assert families_store.FamilySettings.model_validate({"topup": {"mode": "limited"}}).topup.auto is False
    row = topups_store.TopupDoc.model_validate({"id": "t", "pack": "text100", "texts": 100, "at": datetime.now(UTC)})
    assert row.texts == 100 and row.evidenceAt is None


# ---- API ---------------------------------------------------------------------------------


def _get(env: Env, headers: dict | None = None) -> dict:
    r = env.client.get(f"/api/family/bridges/{env.bridge.id}/topups", headers=headers or env.world.admin_headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_topups_payload_carries_the_auto_block(env: Env, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(UsMobile, "auto_topup_ok", False)
    body = _get(env)
    assert body["packs"] == [{"id": "text100", "label": "100 texts", "texts": 100, "textsKnown": True}]
    assert body["auto"] == {
        "enabled": False, "available": False,
        "unavailableReason": "top-ups are off for this family",
        "active": False, "paused": False, "pausedAt": None, "heldReason": None, "retryAt": None,
        "cap": None, "usedAuto": 0, "canResume": False,
    }
    _policy(env.world, "unlimited", auto=True)
    auto = _get(env)["auto"]
    assert auto["enabled"] is True and auto["available"] is False and auto["active"] is False
    assert auto["unavailableReason"] == "automatic top-up is not verified for US Mobile yet"
    assert auto["cap"] == 3
    _policy(env.world, "limited", auto=True, per_month=2)
    assert _get(env)["auto"]["cap"] == 2


def test_the_auto_block_counts_and_labels_automatic_rows(armed: Env):
    now = datetime.now(UTC)
    _row(armed, "t_auto_9", "confirmed", int(now.timestamp()) - 10, evidence=1)
    _row(armed, "t_auto_8", "failed", int(now.timestamp()) - 20, evidence=1)
    body = _get(armed)
    assert body["auto"]["available"] is True and body["auto"]["active"] is True
    assert body["auto"]["usedAuto"] == 1 and body["auto"]["canResume"] is False
    assert [(h["id"], h["auto"]) for h in body["history"]] == [("t_auto_9", True), ("t_auto_8", True)]


def test_pressing_a_button_row_is_not_auto(env: Env):
    _policy(env.world, "unlimited", auto=False)
    r = env.client.post(
        f"/api/family/bridges/{env.bridge.id}/topup", json={"pack": "text100"}, headers=env.world.admin_headers
    )
    assert r.status_code == 201 and r.json()["auto"] is False and r.json()["texts"] == 100


def test_the_family_patch_takes_auto_and_rejects_null(env: Env):
    h = env.world.admin_headers
    r = env.client.patch("/api/family", json={"settings": {"topup": {"auto": True}}}, headers=h)
    assert r.status_code == 200 and r.json()["settings"]["topup"]["auto"] is True
    r = env.client.patch("/api/family", json={"settings": {"topup": {"auto": None}}}, headers=h)
    assert r.status_code == 422
    assert families_store.get_family(env.world.family_id).settings.topup.auto is True


def test_the_carrier_view_has_the_new_fields(env: Env):
    r = env.client.get(f"/api/family/bridges/{env.bridge.id}/carrier", headers=env.world.admin_headers)
    c = r.json()["carrier"]
    assert c["nextCheckAt"] is None and c["renewalDay"] is None and c["dataMb"] is None


def _resume(env: Env, headers: dict | None = None):
    return env.client.post(
        f"/api/family/bridges/{env.bridge.id}/topup/auto/resume", headers=headers or env.world.admin_headers
    )


def test_resume_route_roles_and_states(env: Env, world: World):
    assert _resume(env).status_code == 409
    _pause(env)
    users_store.create_user(uid="sis", alias="sis", display_name="Sis", family_id=world.family_id)
    for uid in ("kid", "sis"):
        fb_auth.create_user(uid=uid, email=f"{uid}@example.com")
        fb_auth.set_custom_user_claims(uid, {"role": "member", "fam": world.family_id})
    assert _get(env)["auto"]["paused"] is True and _get(env)["auto"]["canResume"] is True
    owner = auth_header("kid")
    assert _get(env, owner)["auto"]["canResume"] is False
    assert _resume(env, owner).status_code == 403
    assert _resume(env, auth_header("sis")).status_code == 403
    other = families_store.create_family(name="Other", created_by="root")
    fb_auth.create_user(uid="adm2", email="adm2@example.com")
    users_store.create_user(uid="adm2", alias="adm2", display_name="a2", role="admin", family_id=other.id)
    fb_auth.set_custom_user_claims("adm2", {"role": "admin", "fam": other.id})
    assert _resume(env, auth_header("adm2")).status_code == 404
    assert env.carrier().auto.pausedAt is not None
    r = _resume(env)
    assert r.status_code == 200 and r.json()["auto"]["paused"] is False and r.json()["auto"]["heldReason"] is None
    assert env.carrier().auto.pausedAt is None
    assert _resume(env).status_code == 409


def test_resume_does_not_repause_on_the_same_unconfirmed_row(armed: Env):
    _pause(armed)
    assert _resume(armed).status_code == 200
    assert _consider(armed, int(time.time()) + 5) == "no_evidence"
    assert armed.carrier().auto.pausedAt is None
