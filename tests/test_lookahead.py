"""Anti look-ahead tests of the signals (prompt 9.2).

Look-ahead = using, without meaning to, a piece of data from the future. Method: compute on the whole
series and on the series CUT at a date; at that date the values must be identical.
SYNTHETIC series generated here with fixed seeds: trending with noise, sideways, with a crash.

Declared exception: forward_return looks ahead by construction (it is a future RESULT
used only in descriptive studies) and is never a signal: that is why it is not tested here.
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
sys.path.insert(0, str(ROOT / "tests"))

from helpers import assert_no_lookahead  # noqa: E402
from tsystem.analysis.regimes import regime_table, trend_regime, volatility_regime  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.signals import indicators as ind  # noqa: E402
from tsystem.signals.rules import breakout_signal, core_target, dip_buy_signal  # noqa: E402
from tsystem.strategies.registry import load_strategies  # noqa: E402

N = 500
DIP = {"rsi_period": 2, "entry_below": 15, "exit_above": 70, "trend_sma": 50, "max_hold_days": 10}
BRK = {"breakout_lookback": 30, "exit_lookback": 15, "trend_sma": 50}


def _ohlc(close: np.ndarray, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    c = pd.Series(close, index=pd.Index(pd.bdate_range("2016-01-04", periods=len(close)), name="date"))
    open_ = c.shift(1).fillna(c.iloc[0]) * (1 + rng.normal(0, 0.003, len(c)))
    high = np.maximum(c, open_) * (1 + np.abs(rng.normal(0, 0.004, len(c))))
    low = np.minimum(c, open_) * (1 - np.abs(rng.normal(0, 0.004, len(c))))
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": c, "volume": 1e6})


def _series(kind: str) -> pd.DataFrame:
    rng = np.random.default_rng({"trend": 1, "sideways": 2, "crash": 3}[kind])
    if kind == "trend":
        r = rng.normal(0.0006, 0.011, N)
    elif kind == "sideways":
        r = rng.normal(0, 0.01, N) - 0.05 * (np.sin(np.arange(N) / 15))  * 0.01
    else:
        r = rng.normal(0.0004, 0.01, N)
        r[300:315] = -0.04
    return _ohlc(100 * np.cumprod(1 + r), seed=10)


SERIES = {t: _series(t) for t in ("trend", "sideways", "crash")}


def _dates(df: pd.DataFrame) -> pd.DatetimeIndex:
    """40 dates with a fixed seed: close to the warm-up, spread along the series and close to the end."""
    rng = np.random.default_rng(42)
    pos = set(rng.choice(np.arange(55, N - 5), size=34, replace=False).tolist())
    pos |= {50, 52, 54, N - 3, N - 2, N - 1}
    return df.index[sorted(pos)]


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["regimes"].update(trend_sma=50, vol_lookback=10, vol_baseline_lookback=30)
    c["strategies"] = {
        "core": {"engine": "SPY", "safe": "TLT", "trend_sma": 50, "trend_buffer_pct": 0.5, "state": "candidate"},
        "sleeves": [
            {"id": "dip_test", "type": "dip_buy", "tickers": ["SPY"], "params": DIP, "stop_pct": 5,
             "enabled": False, "state": "candidate"},
            {"id": "brk_test", "type": "breakout", "tickers": ["QQQ"], "params": BRK, "stop_pct": 8,
             "enabled": False, "state": "candidate"},
        ]}
    return c


INDICATORS = {
    "sma": lambda d: ind.sma(d["close"], 20),
    "ema": lambda d: ind.ema(d["close"], 20),
    "rsi": lambda d: ind.rsi(d["close"], 14),
    "atr": lambda d: ind.atr(d["high"], d["low"], d["close"], 14),
    "rolling_max": lambda d: ind.rolling_max(d["close"], 20),
    "rolling_min": lambda d: ind.rolling_min(d["close"], 20),
    "roc": lambda d: ind.roc(d["close"], 20),
    "rolling_vol": lambda d: ind.rolling_vol(d["close"].pct_change(), 20),
    "is_new_high": lambda d: ind.is_new_high(d["close"], 20).astype(float),
}


@pytest.mark.parametrize("kind", SERIES)
@pytest.mark.parametrize("name", INDICATORS)
def test_indicators_without_lookahead(kind: str, name: str) -> None:
    df = SERIES[kind]
    assert_no_lookahead(INDICATORS[name], df, _dates(df))


@pytest.mark.parametrize("kind", SERIES)
def test_regimes_without_lookahead(kind: str, cfg: dict) -> None:
    df = SERIES[kind]
    assert_no_lookahead(lambda d: trend_regime(d["close"], 50, 0.5), df, _dates(df))
    assert_no_lookahead(lambda d: volatility_regime(d["close"], 10, 30), df, _dates(df))
    assert_no_lookahead(lambda d: regime_table(d, cfg), df, _dates(df))


@pytest.mark.parametrize("kind", SERIES)
def test_signals_without_lookahead(kind: str, cfg: dict) -> None:
    df = SERIES[kind]
    safe = SERIES["sideways"]
    assert_no_lookahead(lambda d: dip_buy_signal(d, DIP), df, _dates(df))
    assert_no_lookahead(lambda d: breakout_signal(d, BRK), df, _dates(df))
    assert_no_lookahead(lambda d: core_target(d, safe.loc[d.index], cfg), df, _dates(df))


def test_registry_strategies_without_lookahead(cfg: dict) -> None:
    core, sleeves = load_strategies(cfg)
    df = SERIES["trend"]
    for s in sleeves:  # also the disabled ones: force=True only for the calculation test
        ticker = s.info["tickers"][0]
        assert_no_lookahead(lambda d, s=s, t=ticker: s.signals({t: d}, force=True)[t], df, _dates(df))
    assert_no_lookahead(lambda d: core.signals({"SPY": d, "TLT": SERIES["sideways"].loc[d.index]}), df, _dates(df))


# ------------------------------------------------------------------ tests of the guard
def _wrong_shift(d: pd.DataFrame) -> pd.Series:
    return d["close"].shift(-1)  # uses TOMORROW's price


def _wrong_centered(d: pd.DataFrame) -> pd.Series:
    return d["close"].rolling(11, center=True).mean()  # centered window: half in the future


def _wrong_total_max(d: pd.DataFrame) -> pd.Series:
    return (d["close"] >= d["close"].max() * 0.9).astype(int)  # maximum of the WHOLE series


@pytest.mark.parametrize("function", [_wrong_shift, _wrong_centered, _wrong_total_max])
def test_the_guard_rejects_the_wrong_functions(function) -> None:
    df = SERIES["trend"]
    with pytest.raises(AssertionError, match="Look-ahead"):
        assert_no_lookahead(function, df, _dates(df))


# ------------------------------------------------------------------ poison tests
@pytest.mark.parametrize("name,function", [
    ("dip_buy", lambda d: dip_buy_signal(d, DIP)),
    ("breakout", lambda d: breakout_signal(d, BRK)),
])
def test_poison_after_the_date(name: str, function) -> None:
    df = SERIES["crash"]
    day = df.index[350]
    poisoned = df.copy()
    poisoned.loc[poisoned.index > day, ["open", "high", "low", "close"]] *= 1000
    pd.testing.assert_frame_equal(function(df).loc[:day], function(poisoned).loc[:day])


def test_poison_core(cfg: dict) -> None:
    df, safe = SERIES["crash"], SERIES["sideways"]
    day = df.index[350]
    poisoned = df.copy()
    poisoned.loc[poisoned.index > day, "close"] *= 1000
    pd.testing.assert_frame_equal(core_target(df, safe, cfg).loc[:day],
                                  core_target(poisoned, safe, cfg).loc[:day])


# ------------------------------------------------------------------ timing test
def test_signal_of_t_does_not_depend_on_open_high_low_of_t_plus_1() -> None:
    df = SERIES["trend"].copy()
    t = df.index[400]
    tomorrow = df.index[401]
    modified = df.copy()
    modified.loc[tomorrow, ["open", "high", "low"]] = [1.0, 9999.0, 0.5]
    for function in (lambda d: dip_buy_signal(d, DIP), lambda d: breakout_signal(d, BRK)):
        assert function(df).loc[t].equals(function(modified).loc[t])
