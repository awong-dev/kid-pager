#!/usr/bin/env python3
"""Fit measured fuel-gauge drain to the pager's battery-stats counters.

    python3 tools/battery_fit.py samples.csv [--capacity 2500] [--merge-minutes 60]
    python3 tools/battery_fit.py --self-test

`samples.csv` is the web Battery card's CSV export (needs the socPct, chargeState, pings and
resumes columns). Pure stdlib; it prints a report and never sends anything.

Windows: consecutive rows of one boot session, both with socPct, both chargeState == 0, sq
incrementing by one. The measured drain of the later row's window is
(socPct_prev - socPct_now) / 100 * capacity_mAh. Consecutive valid windows are summed until at
least --merge-minutes are covered (the gauge is voltage based and noisy over short windows),
then a non-negative least squares fit gives one coefficient per term.
"""

from __future__ import annotations

import argparse
import csv
import random
import sys
from dataclasses import dataclass
from itertools import pairwise

AWAKE = ("aw_timer", "aw_attn", "aw_hot", "aw_ui", "aw_modem", "aw_fetch")
# (label, CSV column, kind). "time": column is seconds, coefficient in mA. "count": mAh per event.
TERMS: list[tuple[str, str, str]] = [
    ("sleep", "sleepS", "time"),
    *[(c, c, "time") for c in AWAKE],
    ("railS", "railS", "time"),
    ("md_gnss", "md_gnss", "time"),
    ("md_search", "md_search", "time"),
    ("pings", "pings", "count"),
    ("resumes", "resumes", "count"),
    ("connects", "connects", "count"),
    ("radioEvents", "radioEvents", "count"),
    ("rf_full", "rf_full", "count"),
    ("rf_partial", "rf_partial", "count"),
]
NEEDED = ("session", "sq", "socPct", "chargeState", "dtS", *(c for _, c, _ in TERMS))


@dataclass
class Window:
    feats: list[float]  # time terms in hours, count terms as counts
    mah: float
    seconds: float


def _num(row: dict[str, str], key: str) -> float | None:
    v = row.get(key, "")
    if v is None or v == "":
        return None
    try:
        return float(v)
    except ValueError:
        return None


def base_windows(rows: list[dict[str, str]], capacity: float) -> list[list[Window]]:
    """Chains of consecutive valid windows; a chain breaks wherever a pair is unusable."""
    by_session: dict[str, list[dict[str, str]]] = {}
    for r in rows:
        if r.get("session"):
            by_session.setdefault(r["session"], []).append(r)
    chains: list[list[Window]] = []
    for srows in by_session.values():
        srows = [r for r in srows if _num(r, "sq") is not None]
        srows.sort(key=lambda r: float(r["sq"]))
        chain: list[Window] = []
        for prev, cur in pairwise(srows):
            sp, sc = _num(prev, "socPct"), _num(cur, "socPct")
            ok = (
                sp is not None and sc is not None
                and _num(prev, "chargeState") == 0 and _num(cur, "chargeState") == 0
                and float(cur["sq"]) == float(prev["sq"]) + 1
                and _num(cur, "dtS") is not None
            )
            if not ok:
                if chain:
                    chains.append(chain)
                chain = []
                continue
            assert sp is not None and sc is not None
            feats = []
            for _, col, kind in TERMS:
                v = _num(cur, col) or 0.0
                feats.append(v / 3600.0 if kind == "time" else v)
            chain.append(Window(feats, (sp - sc) / 100.0 * capacity, float(cur["dtS"] or 0)))
        if chain:
            chains.append(chain)
    return chains


def merge(chains: list[list[Window]], minutes: float) -> list[Window]:
    out: list[Window] = []
    need = minutes * 60.0
    for chain in chains:
        acc: Window | None = None
        for w in chain:
            if acc is None:
                acc = Window(list(w.feats), w.mah, w.seconds)
            else:
                acc.feats = [a + b for a, b in zip(acc.feats, w.feats, strict=True)]
                acc.mah += w.mah
                acc.seconds += w.seconds
            if acc.seconds >= need:
                out.append(acc)
                acc = None
        # A trailing group shorter than the target is dropped.
    return out


def nnls(x: list[list[float]], y: list[float], iters: int = 20000, tol: float = 1e-12) -> list[float]:
    """Non-negative least squares by cyclic coordinate descent on (column-scaled) X."""
    n = len(x[0])
    scale = [max((abs(r[j]) for r in x), default=0.0) or 1.0 for j in range(n)]
    xs = [[r[j] / scale[j] for j in range(n)] for r in x]
    cols = [[r[j] for r in xs] for j in range(n)]
    sq = [sum(v * v for v in c) for c in cols]
    b = [0.0] * n
    resid = list(y)
    for _ in range(iters):
        moved = 0.0
        for j in range(n):
            if sq[j] == 0.0:
                continue
            g = sum(c * r for c, r in zip(cols[j], resid, strict=True))
            nb = max(0.0, b[j] + g / sq[j])
            d = nb - b[j]
            if d:
                resid = [r - d * c for r, c in zip(resid, cols[j], strict=True)]
                b[j] = nb
                moved = max(moved, abs(d))
        if moved < tol:
            break
    return [b[j] / scale[j] for j in range(n)]


def fit(windows: list[Window]) -> tuple[list[float], list[float]]:
    coefs = nnls([w.feats for w in windows], [w.mah for w in windows])
    pred = [sum(c * f for c, f in zip(coefs, w.feats, strict=True)) for w in windows]
    return coefs, pred


def report(windows: list[Window], n_base: int, capacity: float, minutes: float) -> str:
    lines = [f"capacity {capacity:g} mAh, merge >= {minutes:g} min, {n_base} valid 1-sample windows"]
    n_terms = len(TERMS)
    lines.append(f"windows used for the fit: {len(windows)} ({n_terms} terms)")
    if not windows:
        lines.append("NO WINDOWS: need consecutive same-session rows with socPct and chargeState 0.")
        return "\n".join(lines)
    if len(windows) < n_terms:
        lines.append(
            f"WARNING: only {len(windows)} windows for {n_terms} terms; the fit is underdetermined "
            "and the coefficients are not trustworthy. Collect more data or lower --merge-minutes."
        )
    elif len(windows) < 3 * n_terms:
        lines.append(
            f"WARNING: {len(windows)} windows for {n_terms} terms is few (aim for >= {3 * n_terms}); "
            "expect noisy coefficients."
        )
    coefs, pred = fit(windows)
    total_s = sum(w.seconds for w in windows)
    meas, fitted = sum(w.mah for w in windows), sum(pred)
    lines.append(f"covered {total_s / 3600:.2f} h; measured {meas:.2f} mAh, fitted {fitted:.2f} mAh")
    lines.append(f"{'term':<12}{'coefficient':>14}  unit{'':<10}{'mAh/day':>10}")
    for i, (label, _, kind) in enumerate(TERMS):
        total = sum(w.feats[i] for w in windows)
        per_day = coefs[i] * total / total_s * 86400 if total_s else 0.0
        unit = "mA" if kind == "time" else "mAh/event"
        lines.append(f"{label:<12}{coefs[i]:>14.5f}  {unit:<14}{per_day:>10.2f}")
    day = sum(
        coefs[i] * sum(w.feats[i] for w in windows) for i in range(n_terms)
    ) / total_s * 86400
    lines.append(f"{'total':<12}{'':>14}  {'':<14}{day:>10.2f}")
    return "\n".join(lines)


def self_test() -> None:
    """Synthetic data with known coefficients must be recovered."""
    rng = random.Random(7)
    truth = {"sleepS": 0.2, "aw_timer": 40.0, "aw_ui": 90.0, "pings": 0.05, "connects": 0.4,
             "radioEvents": 0.01, "rf_full": 0.3, "md_gnss": 60.0}
    rows: list[dict[str, str]] = []
    soc = 100.0
    cap = 2500.0
    for sq in range(400):
        r = {c: "0" for _, c, _ in TERMS}
        r.update(session="s1", sq=str(sq), chargeState="0", dtS="900")
        r["sleepS"] = "840"
        for c in ("aw_timer", "aw_ui", "md_gnss"):
            r[c] = str(rng.randint(0, 60))
        for c in ("pings", "connects", "radioEvents", "rf_full"):
            r[c] = str(rng.randint(0, 6))
        mah = sum(truth[c] / 3600.0 * float(r[c]) if c in ("sleepS", "aw_timer", "aw_ui", "md_gnss")
                  else truth[c] * float(r[c]) for c in truth)
        soc -= mah / cap * 100.0
        r["socPct"] = f"{soc:.6f}"
        rows.append(r)
    wins = merge(base_windows(rows, cap), 60)
    coefs, _ = fit(wins)
    got = {label: c for (label, _, _), c in zip(TERMS, coefs, strict=True)}
    for col, want in truth.items():
        label = next(lbl for lbl, c, _ in TERMS if c == col)
        assert abs(got[label] - want) <= 0.03 * want + 1e-3, (label, got[label], want)
    # Charging rows and sq gaps must break chains.
    rows[10]["chargeState"] = "1"
    rows[200]["sq"] = "999"
    assert len(base_windows(rows, cap)[0]) < 400
    print("self-test ok")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="?")
    ap.add_argument("--capacity", type=float, default=2500.0, help="battery capacity in mAh")
    ap.add_argument("--merge-minutes", type=float, default=60.0)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        self_test()
        return 0
    if not a.csv:
        ap.error("csv path required")
    with open(a.csv, newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in NEEDED if c not in (reader.fieldnames or [])]
        if missing:
            print(f"CSV lacks columns: {', '.join(missing)}", file=sys.stderr)
            return 2
        rows = list(reader)
    chains = base_windows(rows, a.capacity)
    print(report(merge(chains, a.merge_minutes), sum(len(c) for c in chains), a.capacity, a.merge_minutes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
