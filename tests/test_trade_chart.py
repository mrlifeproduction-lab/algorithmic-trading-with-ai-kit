"""The chart of the backtest: arrows for entries and exits, three timeframes, no script, no invented data."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tsystem.backtest.trade_chart import ChartError, build_trade_chart, resample_bars


def _bars(days: int = 300) -> pd.DataFrame:
    idx = pd.bdate_range("2022-01-03", periods=days)
    close = 100 + np.cumsum(np.ones(days) * 0.1)
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close,
                         "volume": np.full(days, 1000.0)}, index=idx)


def _trades(bars: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame([{"entry_date": bars.index[20], "exit_date": bars.index[60], "ticker": "SPY",
                          "entry_price": 102.0, "exit_price": 106.0, "net_return_pct": 3.9, "exit_reason": "signal"}])


def test_page_has_one_green_and_one_red_arrow_per_timeframe():
    bars = _bars()
    page = build_trade_chart("T", {"SPY": bars}, _trades(bars))
    assert page.count("BUY SPY") == 3 and page.count("SELL SPY") == 3  # daily, weekly, monthly
    assert "#2e9d5b" in page and "#d64545" in page
    assert "<script" not in page.lower()


def test_weekly_and_monthly_bars_come_from_the_daily_ones():
    bars = _bars()
    weekly, monthly = resample_bars(bars, "W-FRI"), resample_bars(bars, "ME")
    assert len(weekly) < len(bars) and len(monthly) < len(weekly)
    assert weekly["volume"].sum() == bars["volume"].sum()
    assert weekly["high"].iloc[0] == bars["high"].iloc[:5].max()
    assert monthly["close"].iloc[0] == bars.loc[(bars.index.year == 2022) & (bars.index.month == 1), "close"].iloc[-1]


def test_empty_prices_or_missing_columns_stop_with_a_clear_error():
    bars = _bars()
    with pytest.raises(ChartError):
        build_trade_chart("T", {}, _trades(bars))
    with pytest.raises(ChartError):
        build_trade_chart("T", {"SPY": bars.drop(columns=["volume"])}, _trades(bars))


def test_no_trades_still_draws_the_price():
    bars = _bars()
    page = build_trade_chart("T", {"SPY": bars}, _trades(bars).iloc[0:0])
    assert "<polyline" in page and "BUY" not in page
