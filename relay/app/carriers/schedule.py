"""When to ask the carrier for the balance next: a random time in waking hours, and around the
plan's renewal day. Pure: the zone and the random source are passed in."""

from __future__ import annotations

import calendar
import random
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Protocol

from app.carriers.base import RenewalDoc

# Local hours [start, end) in the family zone.
DAILY_WINDOW = (9, 20)
RENEWAL_WINDOW = (10, 20)


class Rng(Protocol):
    def randrange(self, start: int, stop: int) -> int: ...


def _draw(day: date, window: tuple[int, int], zone: tzinfo, rng: Rng) -> int:
    """A uniformly drawn second inside `window` on local `day`, as epoch seconds. A local time
    that does not exist (spring-forward) is drawn again; an ambiguous one takes its first."""
    lo, hi = window[0] * 3600, window[1] * 3600
    for _ in range(20):
        sec = rng.randrange(lo, hi)
        local = datetime(day.year, day.month, day.day, sec // 3600, sec % 3600 // 60, sec % 60, tzinfo=zone)
        roundtrip = local.astimezone(UTC).astimezone(zone)
        if roundtrip.replace(tzinfo=None) == local.replace(tzinfo=None):
            return int(local.timestamp())
    return int(datetime(day.year, day.month, day.day, window[0], tzinfo=zone).timestamp())


def _renewal_dates(renewal: RenewalDoc, start: date, zone: tzinfo) -> list[date]:
    """The renewal day in this and the next two months (clamped to short months) on or after
    `start`, each followed by the day after it (a renewal may post a day late)."""
    out: list[date] = []
    y, m = start.year, start.month
    for _ in range(3):
        last = calendar.monthrange(y, m)[1]
        d = date(y, m, min(renewal.day, last))
        if d >= start:
            out.append(d)
            # Seen on the day itself: no retry the day after.
            seen = datetime.fromtimestamp(renewal.at, tz=zone).date()
            if seen != d:
                out.append(d + timedelta(days=1))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def next_check_at(
    now: int, zone: tzinfo, renewal: RenewalDoc | None, rng: Rng = random  # type: ignore[assignment]
) -> int:
    """The earlier of a random time tomorrow and one around the next renewal day."""
    tomorrow = datetime.fromtimestamp(now, tz=zone).date() + timedelta(days=1)
    best = _draw(tomorrow, DAILY_WINDOW, zone, rng)
    if renewal is not None:
        dates = _renewal_dates(renewal, tomorrow, zone)
        if dates:
            best = min(best, _draw(dates[0], RENEWAL_WINDOW, zone, rng))
    return best
