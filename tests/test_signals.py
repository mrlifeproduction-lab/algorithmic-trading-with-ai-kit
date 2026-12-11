"""Tests of indicators, signals, strategies and registry (prompt 9.1).

SYNTHETIC series written by hand: no real market data.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.signals.indicators import atr, ema, roc, rolling_max, rolling_min, rsi  # noqa: E402
from tsystem.signals.rules import breakout_signal, core_target, dip_buy_signal  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402
from tsystem.strategies.sleeves import SleeveStrategy  # noqa: E402


def _df(prices: list[float]) -> pd.DataFrame:
    c = pd.Series(prices, index=pd.Index(pd.bdate_range("2022-01-03", periods=len(prices)), name="date"),
                  dtype=float)
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1e6})


# ------------------------------------------------------------------ indicators computed by hand
def test_rsi_2_days_by_hand() -> None:
    # Prices 10, 11, 12, 11, 10, 11 → changes +1, +1, -1, -1, +1
    # First average (changes 1 and 2): gains (1+1)/2 = 1, losses 0 → RSI 100
    # Day 3: gains 1 + (0-1)/2 = 0.5;  losses 0 + (1-0)/2 = 0.5   → RS 1    → RSI 50
    # Day 4: gains 0.5 + (0-0.5)/2 = 0.25; losses 0.5 + (1-0.5)/2 = 0.75 → RS 1/3 → RSI 25
    # Day 5: gains 0.25 + (1-0.25)/2 = 0.625; losses 0.75 + (0-0.75)/2 = 0.375 → RS 5/3 → RSI 62.5
    values = rsi(pd.Series([10, 11, 12, 11, 10, 11.0]), 2)
    assert values.iloc[:2].isna().all()
    assert np.allclose(values.iloc[2:].to_numpy(), [100, 50, 25, 62.5])


def test_ema_by_hand() -> None:
    # n=3, alpha = 2/(3+1) = 0.5. Start: average of 10, 11, 12 = 11.
    # 11 + 0.5·(11-11) = 11;  11 + 0.5·(10-11) = 10.5
    values = ema(pd.Series([10, 11, 12, 11, 10.0]), 3)
    assert values.iloc[:2].isna().all()
    assert np.allclose(values.iloc[2:].to_numpy(), [11, 11, 10.5])


def test_atr_by_hand() -> None:
    # Day 1: max(12-10, |12-10|, |10-10|) = 2; day 2: max(2, |13-11|, |11-11|) = 2;
    # day 3: max(12-9, |12-12|, |9-12|) = 3. ATR n=2: start (2+2)/2 = 2; then 2 + (3-2)/2 = 2.5
    high = pd.Series([11, 12, 13, 12.0])
    low = pd.Series([9, 10, 11, 9.0])
    close = pd.Series([10, 11, 12, 10.0])
    values = atr(high, low, close, 2)
    assert values.iloc[:2].isna().all()
    assert np.allclose(values.iloc[2:].to_numpy(), [2, 2.5])


def test_max_min_roc_by_hand() -> None:
    s = pd.Series([10, 11, 12, 11, 10.0])
    assert rolling_max(s, 3).iloc[2:].tolist() == [12, 12, 12]
    assert rolling_min(s, 3).iloc[2:].tolist() == [10, 11, 10]
    # 2-day roc: 12/10-1 = 0.2; 11/11-1 = 0; 10/12-1 = -1/6
    assert np.allclose(roc(s, 2).iloc[2:].to_numpy(), [0.2, 0.0, -1 / 6])


# ------------------------------------------------------------------ dip_buy
# Rise of 1 per day from 100 to 129, then the values written below. RSI(2) and average(10)
# computed with the functions tested above: 14/02 RSI 33.3 (close 127 > average 125.2),
# 15/02 RSI 20.0 (126 > 125.7), 16/02 RSI 69.2, 17/02 RSI 89.2, 24/02 close 130 < average 130.1.
PRICES_DIP = list(np.arange(100, 130.0)) + [127, 126, 128, 131, 134, 133, 132, 131, 130, 129, 128, 127, 126, 125]
BASE_DIP = {"rsi_period": 2, "entry_below": 25, "exit_above": 70, "trend_sma": 10, "max_hold_days": 20}


def _dip(**changes: float) -> pd.DataFrame:
    return dip_buy_signal(_df(PRICES_DIP), {**BASE_DIP, **changes})


def test_dip_buy_entry_and_exit_by_rsi() -> None:
    s = _dip()
    assert s.loc["2022-02-15", "entry"] and s.loc["2022-02-15", "signal"] == 1
    assert s.loc["2022-02-16", "signal"] == 1  # RSI 69.2: not yet above 70
    assert s.loc["2022-02-17", "exit"] and s.loc["2022-02-17", "signal"] == 0
    assert "RSI" in s.loc["2022-02-17", "reason"]


def test_dip_buy_exit_by_days() -> None:
    s = _dip(exit_above=99, max_hold_days=2)
    assert s.loc["2022-02-15", "entry"]
    assert s.loc["2022-02-17", "exit"] and "days" in s.loc["2022-02-17", "reason"]


def test_dip_buy_exit_by_trend() -> None:
    s = _dip(exit_above=99)
    assert s.loc["2022-02-24", "exit"] and "average" in s.loc["2022-02-24", "reason"]


def test_dip_buy_without_trend_no_entry() -> None:
    # From 25/02 the RSI is below 25 but the close is below the average: no entry.
    s = _dip(exit_above=99)
    assert not s.loc["2022-02-25":, "entry"].any()
    assert (rsi(_df(PRICES_DIP)["close"], 2).loc["2022-02-25":] < 25).all()


def test_dip_buy_no_reentry_on_the_same_day() -> None:
    # With entry_below 50: entry on 14/02; exit by days on 15/02, when the entry conditions
    # are still true (RSI 20, above the average): no re-entry on the same day.
    s = _dip(entry_below=50, exit_above=99, max_hold_days=1)
    assert s.loc["2022-02-14", "entry"]
    assert s.loc["2022-02-15", "exit"] and not s.loc["2022-02-15", "entry"]
    assert s.loc["2022-02-15", "signal"] == 0


# ------------------------------------------------------------------ breakout
PRICES_BRK = [10, 10, 10, 10, 10, 11, 12, 12.5, 12.2, 12.4, 11.9, 12.6, 13, 12.8, 12.9, 12.0, 11.0, 10.5]


def test_breakout_entry_and_exit_on_the_minimum() -> None:
    s = breakout_signal(_df(PRICES_BRK), {"breakout_lookback": 5, "exit_lookback": 3, "trend_sma": 5})
    assert s.loc["2022-01-10", "entry"]  # 11 = 5-day maximum, above the average 10.2
    # 17/01: 11.9 < minimum of the 3 PREVIOUS days (12.2), today excluded
    assert s.loc["2022-01-17", "exit"] and "minimum" in s.loc["2022-01-17", "reason"]


def test_breakout_exit_on_the_trend() -> None:
    # Five extra 10s in front, exit_lookback 10: the previous minimum stays 10, so
    # the exit comes from the average: 11.9 < 5-day average (12.2), on 24/01.
    s = breakout_signal(_df([10.0] * 5 + PRICES_BRK), {"breakout_lookback": 5, "exit_lookback": 10, "trend_sma": 5})
    assert s.loc["2022-01-17", "entry"]
    assert s.loc["2022-01-24", "exit"] and "average" in s.loc["2022-01-24", "reason"]


def test_breakout_does_not_enter_without_an_exit_level() -> None:
    s = breakout_signal(_df(PRICES_BRK), {"breakout_lookback": 5, "exit_lookback": 10, "trend_sma": 5})
    assert not s["entry"].iloc[:10].any()


# ------------------------------------------------------------------ core
@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["strategies"] = {"core": {"engine": None, "safe": None, "trend_sma": 5, "trend_buffer_pct": 0.0,
                                "state": "candidate"}, "sleeves": []}
    return c


def test_core_engine_in_uptrend_safe_in_downtrend(cfg: dict) -> None:
    engine = _df(list(range(100, 115)) + list(range(114, 99, -1)))
    safe = _df([50.0] * 30)
    t = core_target(engine, safe, cfg)
    assert t["target"].iloc[:4].eq("safe").all() and not t["valid"].iloc[:4].any()  # warm-up
    assert t.loc[t.index[10], "target"] == "engine"
    assert t["target"].iloc[-1] == "safe" and t["valid"].iloc[-1]


def test_core_intersection_of_the_dates(cfg: dict) -> None:
    engine = _df([float(x) for x in range(100, 120)])
    safe = _df([50.0] * 20).iloc[2:]
    t = core_target(engine, safe, cfg)
    assert len(t) == 18 and t.attrs["messages"]


# ------------------------------------------------------------------ registry
def _sleeve(**changes) -> dict:
    base = {"id": "dip_spy", "type": "dip_buy", "tickers": ["SPY"], "params": dict(BASE_DIP),
            "stop_pct": 5, "enabled": False, "state": "candidate"}
    return {**base, **changes}


@pytest.mark.parametrize("sleeves,message", [
    ([_sleeve(), _sleeve()], "Duplicate"),
    ([_sleeve(type="martingale")], "type"),
    ([_sleeve(state="ready")], "state"),
    ([_sleeve(tickers=["XYZ"])], "universe"),
    ([_sleeve(params={"rsi_period": 2})], "missing"),
    ([_sleeve(params={**BASE_DIP, "entry_below": "ten"})], "number"),
    ([_sleeve(enabled=True, state="candidate")], "switched-on"),
    ([_sleeve(id=f"s{i}", enabled=True, state="active") for i in range(4)], "max_sleeves"),
    ([_sleeve(bench="yes")], "bench"),
    ([_sleeve(bench=True, enabled=True, state="active")], "bench \\(bench: true\\)"),
])
def test_registry_rejects_errors(cfg: dict, sleeves: list, message: str) -> None:
    cfg["strategies"]["sleeves"] = sleeves
    with pytest.raises(RegistryError, match=message):
        load_strategies(cfg)


def test_valid_registry_and_switched_off_strategy_without_signals(cfg: dict) -> None:
    cfg["strategies"]["sleeves"] = [_sleeve()]
    core, sleeves = load_strategies(cfg)
    assert core is not None and len(sleeves) == 1
    data = {"SPY": _df(PRICES_DIP)}
    assert sleeves[0].signals(data) == {}  # enabled: false → no signal
    assert "SPY" in sleeves[0].signals(data, force=True)


def test_registry_allows_bench(cfg: dict) -> None:
    cfg["strategies"]["sleeves"] = [_sleeve(bench=True), _sleeve(id="dip_qqq", bench=False)]
    _, sleeves = load_strategies(cfg)
    assert [s.info["bench"] for s in sleeves] == [True, False]


def test_type_not_implemented_clear_error() -> None:
    s = SleeveStrategy(info={"id": "scr", "type": "screener", "enabled": True, "tickers": ["SPY"], "params": {}})
    with pytest.raises(NotImplementedError, match="not yet written"):
        s.signals({"SPY": _df(PRICES_DIP)})


def test_core_without_engine_clear_error(cfg: dict) -> None:
    core, _ = load_strategies(cfg)
    with pytest.raises(ValueError, match="13.1"):
        core.signals({})
