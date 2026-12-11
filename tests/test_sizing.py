"""Tests of the sizing (prompt 10.1). Cases computed by hand, EXAMPLE numbers."""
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
from tsystem.analysis.regimes import regime_table  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.portfolio.sizing import (SMALL_WARNING, core_weight, sleeve_weight,  # noqa: E402
                                      target_weights, to_shares)
from tsystem.signals.rules import core_target  # noqa: E402


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    s = c["settings"]
    s["allocation"].update({"core_pct": 70, "sleeves_pct": 30, "max_sleeves": 3})
    s["sizing"].update({"vol_factor_on_core": False, "min_order_value": 50})
    c["risk"].update({"max_ticker_pct": 80, "max_risk_per_trade_pct": 0.5})
    c["strategies"] = {"core": {"engine": "SPY", "safe": "IEF", "trend_sma": 200, "state": "active"},
                       "sleeves": [{"id": "s1", "stop_pct": 5}, {"id": "s2", "stop_pct": 5},
                                   {"id": "s3", "stop_pct": 5}, {"id": "s4", "stop_pct": 5}]}
    return c


def test_core_engine_and_safe(cfg):
    # 70 / 100 = 0.70 on the ticker given by the target
    assert core_weight({"target": "engine", "valid": True}, cfg) == {"SPY": 0.70}
    assert core_weight({"target": "safe", "valid": True}, cfg) == {"IEF": 0.70}
    assert core_weight({"target": "safe", "valid": False}, cfg) == {}   # warm-up: cash


def test_core_with_volatility_factor(cfg):
    cfg["settings"]["sizing"]["vol_factor_on_core"] = True
    assert core_weight({"target": "engine", "valid": True}, cfg, 0.5) == {"SPY": pytest.approx(0.35)}


def test_sleeve_calm_and_volatile(cfg):
    # 0.30 / 3 × 1 × 1.0 = 0.10 ; cap 0.5 / 5 = 0.10
    assert sleeve_weight(1, 1.0, 5, cfg) == pytest.approx(0.10)
    # volatile day: 0.10 × 0.5 = 0.05
    assert sleeve_weight(1, 0.5, 5, cfg) == pytest.approx(0.05)
    assert sleeve_weight(0, 1.0, 5, cfg) == 0.0
    assert sleeve_weight(1, np.nan, 5, cfg) == 0.0   # unknown regime: when in doubt, no trading


def test_maximum_loss_cap(cfg):
    # stop 10%: cap = 0.5 / 10 = 0.05 < 0.10
    assert sleeve_weight(1, 1.0, 10, cfg) == pytest.approx(0.05)


@pytest.mark.parametrize("stop", [None, 0, np.nan])
def test_missing_stop_error(cfg, stop):
    with pytest.raises(ValueError, match="without a stop"):
        sleeve_weight(1, 1.0, stop, cfg)


def _dates(n=3):
    return pd.bdate_range("2023-01-02", periods=n)


def _regimes(tickers, factor=1.0, n=3):
    return {t: pd.DataFrame({"size_factor": [factor] * n}, index=_dates(n)) for t in tickers}


def test_sum_never_above_one(cfg):
    # core 0.70 + 4 sleeves × 0.10 = 1.10 → reduced proportionally to 1
    ct = pd.DataFrame({"target": ["engine"] * 3, "valid": [True] * 3}, index=_dates())
    signals = {f"s{i}": {t: pd.Series(1, index=_dates())} for i, t in enumerate(["QQQ", "IWM", "DIA", "XLK"], 1)}
    r = target_weights(ct, signals, _regimes(["SPY", "QQQ", "IWM", "DIA", "XLK"]), cfg)
    total = r["aggregate"].sum(axis=1)
    assert (total <= 1 + 1e-12).all()
    assert total.iloc[0] == pytest.approx(1.0)
    assert r["aggregate"].iloc[0]["SPY"] == pytest.approx(0.70 / 1.10)
    assert any("above 1" in m for m in r["messages"])


def test_shared_ticker_and_cap(cfg):
    # SPY: core 0.70 + sleeve 0.10 = 0.80 = cap (80%) → unchanged
    ct = pd.DataFrame({"target": ["engine"] * 3, "valid": [True] * 3}, index=_dates())
    signals = {"s1": {"SPY": pd.Series(1, index=_dates())}}
    r = target_weights(ct, signals, _regimes(["SPY"]), cfg)
    assert r["aggregate"].iloc[0]["SPY"] == pytest.approx(0.80)
    assert any("add up" in m for m in r["messages"])
    # cap 60%: 0.80 → 0.60; components reduced proportionally (0.525 and 0.075)
    cfg["risk"]["max_ticker_pct"] = 60
    r = target_weights(ct, signals, _regimes(["SPY"]), cfg)
    assert r["aggregate"].iloc[0]["SPY"] == pytest.approx(0.60)
    assert r["core"].iloc[0]["SPY"] == pytest.approx(0.525)
    assert r["sleeves"]["s1"].iloc[0]["SPY"] == pytest.approx(0.075)


def test_sleeve_with_two_tickers_stays_in_its_share(cfg):
    signals = {"s1": {"QQQ": pd.Series(1, index=_dates()), "IWM": pd.Series(1, index=_dates())}}
    r = target_weights(None, signals, _regimes(["QQQ", "IWM"]), cfg)
    assert r["sleeves"]["s1"].iloc[0].sum() == pytest.approx(0.10)


def test_shares_rounded_down(cfg):
    # 0.70 × 10,000 / 400 = 17.5 → 17 shares, value 6,800, cash 3,200
    t = to_shares({"SPY": 0.70}, {"SPY": 400.0}, 10_000, cfg)
    assert t.loc[0, "shares"] == 17
    assert t.loc[0, "value"] == pytest.approx(6800)
    assert t.attrs["cash"] == pytest.approx(3200)


def test_teaching_example(cfg):
    # calm sleeve 0.10 and volatile 0.05 on 10,000 at price 95: 10 and 5 shares
    assert to_shares({"X": sleeve_weight(1, 1.0, 5, cfg)}, {"X": 95.0}, 10_000, cfg).loc[0, "shares"] == 10
    assert to_shares({"X": sleeve_weight(1, 0.5, 5, cfg)}, {"X": 95.0}, 10_000, cfg).loc[0, "shares"] == 5


def test_position_too_small(cfg):
    # 0.05 × 1,000 = 50 < price 600 → 0 shares; warning, no rounding up
    t = to_shares({"XYZ": 0.05}, {"XYZ": 600.0}, 1_000, cfg)
    assert t.loc[0, "shares"] == 0 and t.loc[0, "warning"] == SMALL_WARNING
    # 0.05 × 1,000 / 40 = 1.25 → 1 share = 40 < 50 minimum → not opened
    t = to_shares({"ABC": 0.05}, {"ABC": 40.0}, 1_000, cfg)
    assert t.loc[0, "shares"] == 0 and t.loc[0, "warning"] == SMALL_WARNING
    assert t.attrs["cash"] == pytest.approx(1_000)


def test_missing_price_error(cfg):
    with pytest.raises(ValueError, match="price missing"):
        to_shares({"SPY": 0.5}, {}, 10_000, cfg)


def _price_series(n=400):
    rng = np.random.default_rng(7)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, n)))
    idx = pd.bdate_range("2020-01-01", periods=n)
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": 1e6}, index=idx)


def _pipeline(cfg):
    def f(df: pd.DataFrame) -> pd.DataFrame:
        safe = df.assign(close=100.0)
        ct = core_target(df, safe, cfg)
        reg = regime_table(df, cfg)
        signal = (df["close"] > df["close"].rolling(20).mean()).astype(int)
        r = target_weights(ct, {"s1": {"SPY": signal}}, {"SPY": reg, "IEF": regime_table(safe, cfg)}, cfg)
        return r["aggregate"]
    return f


def test_invariance_and_no_lookahead(cfg):
    df = _price_series()
    f = _pipeline(cfg)
    pd.testing.assert_frame_equal(f(df), f(df))
    dates = df.index[np.sort(np.random.default_rng(1).choice(len(df), 30, replace=False))]
    assert_no_lookahead(f, df, dates)
