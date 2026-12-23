# ruff: noqa: F811
"""`carriers/schedule.py`: the jittered daily check and the renewal-day check; plus its use."""

from __future__ import annotations

import random
import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.carriers import schedule
from app.carriers import service as svc
from app.carriers.base import BalanceDoc, RenewalDoc
from app.store import bridge_outbox
from app.store import bridges as bridges_store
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
from tests.test_carriers import Env

LA = ZoneInfo("America/Los_Angeles")


def _ts(y: int, mo: int, d: int, h: int = 12, mi: int = 0) -> int:
    return int(datetime(y, mo, d, h, mi, tzinfo=LA).timestamp())


class _Seq:
    """An rng that returns the next `offset` seconds into the window on each draw."""

    def __init__(self, *hours: float) -> None:
        self.hours = list(hours)

    def randrange(self, start: int, stop: int) -> int:
        h = self.hours.pop(0)
        assert start <= h * 3600 < stop
        return int(h * 3600)


@pytest.fixture
def env(client: TestClient, world: World, broker: FakeBrokerClient) -> Env:
    return Env(client, world, broker)


def test_a_thousand_draws_stay_in_waking_hours_and_cover_many_slots():
    rng = random.Random(42)
    now = _ts(2026, 12, 15)
    slots: set[int] = set()
    for _ in range(1000):
        at = schedule.next_check_at(now, LA, None, rng)
        local = datetime.fromtimestamp(at, LA)
        assert local.date() == date(2026, 12, 16)
        assert 9 <= local.hour < 20
        slots.add(at // 300)
    assert len(slots) > 100


@pytest.mark.parametrize("day", [(2026, 3, 7), (2026, 10, 31)], ids=["spring-forward", "fall-back"])
def test_dst_change_days_still_land_in_the_window(day: tuple[int, int, int]):
    rng = random.Random(1)
    for _ in range(200):
        at = schedule.next_check_at(_ts(*day), LA, None, rng)
        local = datetime.fromtimestamp(at, LA)
        assert local.date() == date(*day) + timedelta(days=1) and 9 <= local.hour < 20


def test_a_time_that_does_not_exist_is_drawn_again():
    # 02:00-03:00 on 8 Mar 2026 in Los Angeles never happens.
    rng = random.Random(3)
    for _ in range(50):
        at = schedule._draw(date(2026, 3, 8), (2, 4), LA, rng)
        local = datetime.fromtimestamp(at, LA)
        assert local.hour == 3 and local.replace(tzinfo=None).date() == date(2026, 3, 8)


def test_an_ambiguous_time_takes_the_first_occurrence():
    at = schedule._draw(date(2026, 11, 1), (1, 2), LA, _Seq(1.5))
    assert datetime.fromtimestamp(at, UTC).hour == 8  # 01:30 PDT = 08:30 UTC, not PST


def test_renewal_day_31_in_a_thirty_day_month_falls_on_the_thirtieth():
    dates = schedule._renewal_dates(RenewalDoc(day=31, at=1), date(2026, 4, 29), LA)
    assert dates[0] == date(2026, 4, 30)
    assert date(2026, 5, 31) in dates


def test_the_earlier_of_daily_and_renewal_wins():
    now = _ts(2026, 12, 15)
    renewal = RenewalDoc(day=16, at=_ts(2026, 11, 16))
    # Draw order: daily first, then renewal.
    at = schedule.next_check_at(now, LA, renewal, _Seq(15.0, 10.5))
    assert datetime.fromtimestamp(at, LA) == datetime(2026, 12, 16, 10, 30, tzinfo=LA)
    at = schedule.next_check_at(now, LA, renewal, _Seq(9.5, 18.0))
    assert datetime.fromtimestamp(at, LA) == datetime(2026, 12, 16, 9, 30, tzinfo=LA)
    # A renewal days away does not pull the check earlier than tomorrow's draw.
    far = RenewalDoc(day=25, at=_ts(2026, 11, 25))
    at = schedule.next_check_at(now, LA, far, _Seq(14.0, 11.0))
    assert datetime.fromtimestamp(at, LA).date() == date(2026, 12, 16)


def test_the_day_after_renewal_is_a_second_chance_unless_the_rise_was_seen():
    unseen = RenewalDoc(day=16, at=_ts(2026, 11, 16))
    dates = schedule._renewal_dates(unseen, date(2026, 12, 16), LA)
    assert dates[:2] == [date(2026, 12, 16), date(2026, 12, 17)]
    seen = RenewalDoc(day=16, at=_ts(2026, 12, 16))
    assert schedule._renewal_dates(seen, date(2026, 12, 16), LA)[0] == date(2026, 12, 16)
    assert date(2026, 12, 17) not in schedule._renewal_dates(seen, date(2026, 12, 16), LA)


def test_a_queued_check_draws_the_next_one_in_tomorrows_window(env: Env):
    now = int(time.time())
    assert svc.enqueue_check(env.fresh(), now=now) is not None
    nxt = env.carrier().nextCheckAt
    assert nxt is not None
    local = datetime.fromtimestamp(nxt, LA)
    assert 9 <= local.hour < 20 and local.date() > datetime.fromtimestamp(now, LA).date()


def test_the_daily_check_waits_for_next_check_at_and_the_hour_floor_still_applies(env: Env):
    now = int(time.time())
    env.tick(now=now)
    for p in env.pending_checks():
        bridge_outbox.ack(env.bridge.id, p.id, "sent", None, 1)
    env.sms_event("You have 100 texts left.")
    nxt = env.carrier().nextCheckAt
    assert nxt is not None
    # A day on, but before the drawn time: not due (the old 24 h rule would fire).
    assert env.tick(now=nxt - 60) == 0
    # At the drawn time it is due ...
    assert env.tick(now=nxt) == 1
    # ... and the one-hour floor applies after any check.
    for p in env.pending_checks():
        bridge_outbox.ack(env.bridge.id, p.id, "sent", None, 1)
    env.sms_event("You have 100 texts left.")
    bridges_store.update_carrier(
        env.bridge.id, lambda s: s.model_copy(update={"nextCheckAt": nxt, "lastCheckAt": nxt})
    )
    assert env.tick(now=nxt + 600) == 0
    assert env.tick(now=nxt + 3600) == 1


def test_an_old_document_without_next_check_at_keeps_the_daily_rule(env: Env):
    now = int(time.time())
    bridges_store.update_carrier(
        env.bridge.id,
        lambda s: s.model_copy(
            update={"lastCheckAt": now - 86400 - 5, "balance": BalanceDoc(texts=50, at=now - 90000)}
        ),
    )
    assert env.tick(now=now) == 1
