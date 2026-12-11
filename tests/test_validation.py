"""Quality check tests (prompt 5.2). SYNTHETIC series, declared as such.

For every check: one case that must fire and one that must not fire.
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.validation import validate_history  # noqa: E402

N = 600
TODAY_OK = date(2026, 5, 5)


@pytest.fixture()
def cfg() -> dict:
    return load_config(ROOT)


def synthetic(n: int = N) -> pd.DataFrame:
    """Regular SYNTHETIC series ending a few days before TODAY_OK."""
    idx = pd.bdate_range(end="2026-05-04", periods=n, name="date")
    base = 100 + np.sin(np.arange(n) / 10)
    return pd.DataFrame({"open": base, "high": base + 1, "low": base - 1, "close": base + 0.2,
                         "volume": np.full(n, 1000.0)}, index=idx)


def codes(cfg: dict, df: pd.DataFrame, today: date = TODAY_OK) -> dict[str, str]:
    return {s.code: s.level for s in validate_history(df, "TST", cfg, today=today)}


def test_regular_series_info_only(cfg: dict) -> None:
    assert set(codes(cfg, synthetic()).values()) == {"INFO"}


def test_missing_columns(cfg: dict) -> None:
    assert codes(cfg, synthetic().drop(columns=["volume"]))["missing_columns"] == "BLOCK"


def test_empty_series(cfg: dict) -> None:
    assert codes(cfg, synthetic().iloc[:0])["empty_series"] == "BLOCK"


def test_negative_prices(cfg: dict) -> None:
    df = synthetic()
    df.iloc[10, 2] = -1.0
    assert codes(cfg, df)["non_positive_prices"] == "BLOCK"


def test_high_below_low(cfg: dict) -> None:
    df = synthetic()
    df.iloc[10, 1] = df.iloc[10, 2] - 5
    assert codes(cfg, df)["high_below_low"] == "BLOCK"


def test_close_out_of_range(cfg: dict) -> None:
    df = synthetic()
    df.iloc[10, 3] = df.iloc[10, 1] + 3
    assert codes(cfg, df)["out_of_range"] == "BLOCK"


def test_duplicates_and_order(cfg: dict) -> None:
    df = synthetic()
    df = pd.concat([df, df.iloc[[5]]])
    c = codes(cfg, df)
    assert c["duplicate_dates"] == "BLOCK" and c["unsorted_dates"] == "BLOCK"


def test_calendar_gap(cfg: dict) -> None:
    df = synthetic().drop(synthetic().index[100:106])  # 6 sessions removed: more than a week
    assert codes(cfg, df)["calendar_gap"] == "WARNING"
    assert "calendar_gap" not in codes(cfg, synthetic())  # weekends do not fire


def test_unadjusted_split(cfg: dict) -> None:
    df = synthetic()
    df.iloc[300:] = df.iloc[300:] / 2  # 50% drop in one day (volume included, irrelevant)
    findings = validate_history(df, "TST", cfg, today=TODAY_OK)
    strong = [s for s in findings if s.code == "strong_move"]
    assert len(strong) == 1 and "split" in strong[0].detail


def test_strong_move_without_split(cfg: dict) -> None:
    df = synthetic()
    df.iloc[300:] = df.iloc[300:] * 1.3
    strong = [s for s in validate_history(df, "TST", cfg, today=TODAY_OK) if s.code == "strong_move"]
    assert len(strong) == 1 and "split" not in strong[0].detail


def test_zero_volume(cfg: dict) -> None:
    df = synthetic()
    df.iloc[:20, 4] = 0
    assert codes(cfg, df)["zero_volume"] == "WARNING"


def test_short_history(cfg: dict) -> None:
    assert codes(cfg, synthetic(100))["short_history"] == "WARNING"


def test_stale_data(cfg: dict) -> None:
    assert codes(cfg, synthetic(), today=date(2026, 6, 1))["stale_data"] == "WARNING"
