"""Cleaning tests (prompt 5.2). SYNTHETIC series, declared as such."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tsystem.data.cleaning import clean_history  # noqa: E402


def synthetic(n: int = 6) -> pd.DataFrame:
    """SYNTHETIC series already in the standard format."""
    idx = pd.date_range("2024-01-02", periods=n, freq="B", name="date")
    base = np.linspace(100.0, 105.0, n)
    return pd.DataFrame({"open": base, "high": base + 1, "low": base - 1, "close": base + 0.5,
                         "volume": np.full(n, 1000.0)}, index=idx)


def test_clean_series_no_intervention() -> None:
    df, log = clean_history(synthetic(), "TST")
    assert log == []
    pd.testing.assert_frame_equal(df, synthetic(), check_index_type=False, check_freq=False)


def test_rename_columns() -> None:
    raw = synthetic().rename(columns=str.capitalize)
    df, log = clean_history(raw, "TST")
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert any("lower case" in r for r in log)


def test_time_zone() -> None:
    raw = synthetic()
    raw.index = raw.index.tz_localize("UTC")
    df, log = clean_history(raw, "TST")
    assert df.index.tz is None and any("time zone" in r for r in log)


def test_non_numeric_values_not_filled() -> None:
    raw = synthetic().astype(object)
    raw.iloc[2, 3] = "n/a"
    df, log = clean_history(raw, "TST")
    assert np.isnan(df.iloc[2]["close"])  # stays missing: no filling
    assert any("non-numeric" in r for r in log)


def test_sorting() -> None:
    df, log = clean_history(synthetic().iloc[::-1], "TST")
    assert df.index.is_monotonic_increasing and any("sorted" in r for r in log)


def test_duplicates_keep_last() -> None:
    raw = synthetic()
    double = raw.iloc[[2]].copy()
    double["close"] = 999.0
    df, log = clean_history(pd.concat([raw.iloc[:3], double, raw.iloc[3:]]), "TST")
    assert len(df) == 6 and df.loc["2024-01-04", "close"] == 999.0
    assert any("duplicate" in r and "2024-01-04" in r for r in log)


def test_rows_without_prices_removed() -> None:
    raw = synthetic()
    raw.iloc[1, :4] = np.nan
    df, log = clean_history(raw, "TST")
    assert len(df) == 5 and any("without any price" in r for r in log)


def test_single_missing_price_stays() -> None:
    raw = synthetic()
    raw.iloc[1, 0] = np.nan  # only the open is missing: the row stays, no filling
    df, _ = clean_history(raw, "TST")
    assert len(df) == 6 and np.isnan(df.iloc[1]["open"])
