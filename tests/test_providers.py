"""Tests of the data module (prompt 5.1). No network calls: SYNTHETIC data."""
from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.providers import DataError, DataProvider, normalize_history  # noqa: E402

_spec = importlib.util.spec_from_file_location("download_data", ROOT / "scripts" / "download_data.py")
download_data = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(download_data)  # type: ignore[union-attr]


def _synthetic(n: int = 5) -> pd.DataFrame:
    """SYNTHETIC series with yfinance-style names."""
    index = pd.date_range("2024-01-02", periods=n, freq="B", name="Date")
    base = np.linspace(100, 104, n)
    return pd.DataFrame({"Open": base, "High": base + 1, "Low": base - 1, "Close": base + 0.5,
                         "Volume": np.arange(n) * 1000.0}, index=index)


def test_simple_columns() -> None:
    df = normalize_history(_synthetic())
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.name == "date"
    assert df.index.tz is None


def test_multi_level_columns() -> None:
    raw = _synthetic()
    raw.columns = pd.MultiIndex.from_tuples([(c, "SPY") for c in raw.columns], names=["Price", "Ticker"])
    df = normalize_history(raw)
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]


def test_index_with_time_zone() -> None:
    raw = _synthetic()
    raw.index = raw.index.tz_localize("America/New_York")
    df = normalize_history(raw)
    assert df.index.tz is None
    assert df.index[0] == pd.Timestamp("2024-01-02")


def test_columns_in_different_order() -> None:
    raw = _synthetic()[["Volume", "Close", "Low", "High", "Open"]]
    assert list(normalize_history(raw).columns) == ["open", "high", "low", "close", "volume"]


def test_missing_columns() -> None:
    with pytest.raises(DataError, match="Missing columns"):
        normalize_history(_synthetic().drop(columns=["Volume"]))


def test_empty_table() -> None:
    with pytest.raises(DataError, match="No data"):
        normalize_history(pd.DataFrame())


def test_order_and_duplicates() -> None:
    raw = _synthetic()
    raw = pd.concat([raw.iloc[[3]], raw, raw.iloc[[1]]])
    df = normalize_history(raw)
    assert df.index.is_monotonic_increasing
    assert not df.index.duplicated().any()
    assert len(df) == 5


class FakeProvider(DataProvider):
    """Fake provider: no network. Fails for the given tickers."""

    name = "fake"

    def __init__(self, failing: set[str]) -> None:
        self.failing = failing
        self.calls: list[str] = []

    def get_history(self, ticker: str, start: date, end: date | None) -> pd.DataFrame:
        self.calls.append(ticker)
        if ticker in self.failing:
            raise DataError("empty response (simulated)")
        return normalize_history(_synthetic(), ticker)


def test_download_continues_and_does_not_overwrite(tmp_path: Path) -> None:
    cfg = load_config(ROOT)
    cfg["settings"]["universe"] = {"study_tickers": ["AAA", "BBB"], "engine_candidates": ["AAA"],
                                   "safe_candidates": ["CCC"], "sleeve_tickers": ["BBB"]}
    provider = FakeProvider({"BBB"})
    summary = download_data.download_all(cfg, provider, tmp_path, overwrite=False, pause=0)
    outcomes = {r["ticker"]: r["outcome"] for r in summary}
    assert outcomes["AAA"] == "OK" and outcomes["CCC"] == "OK"
    assert outcomes["BBB"].startswith("ERROR")
    assert provider.calls.count("BBB") == 1 + cfg["settings"]["data"]["download_retries"]
    assert (tmp_path / "AAA.meta.json").exists()
    # Second run without --overwrite: no silent overwriting.
    summary2 = download_data.download_all(cfg, FakeProvider(set()), tmp_path, overwrite=False, pause=0)
    assert {r["ticker"]: r["outcome"] for r in summary2}["AAA"].startswith("already present")
