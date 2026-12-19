"""battery_fit recovers known coefficients from synthetic data."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import battery_fit


def test_self_test_recovers_coefficients() -> None:
    battery_fit.self_test()


def test_too_few_windows_is_flagged() -> None:
    w = battery_fit.Window([1.0] * len(battery_fit.TERMS), 1.0, 3600.0)
    assert "WARNING" in battery_fit.report([w, w], 2, 2500.0, 60.0)
