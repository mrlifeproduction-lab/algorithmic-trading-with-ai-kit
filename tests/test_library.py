"""Tests of the indicator library and of the demo strategies. Prices are SYNTHETIC."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.signals import library as lib  # noqa: E402
from tsystem.signals import rules  # noqa: E402
from tsystem.strategies import plugins as pl  # noqa: E402

DF = pl.synthetic_prices(rows=900, seed=11)


def _all(df: pd.DataFrame) -> dict[str, pd.DataFrame | pd.Series]:
    h, l, c, v = df["high"], df["low"], df["close"], df["volume"]
    return {"stochastic": lib.stochastic(h, l, c), "williams_r": lib.williams_r(h, l, c), "cci": lib.cci(h, l, c),
            "macd": lib.macd(c), "bollinger": lib.bollinger(c), "donchian": lib.donchian(h, l),
            "obv": lib.obv(c, v), "relative_volume": lib.relative_volume(v), "rolling_vwap": lib.rolling_vwap(h, l, c, v),
            "mfi": lib.money_flow_index(h, l, c, v), "rsi": lib.rsi(c, 14), "atr": lib.atr(h, l, c, 14)}


@pytest.mark.parametrize("cut", [300, 500, 700])
def test_every_indicator_uses_only_the_past(cut):
    full, part = _all(DF), _all(DF.iloc[:cut])
    for name, value in full.items():
        pd.testing.assert_frame_equal(pd.DataFrame(value).iloc[:cut], pd.DataFrame(part[name]),
                                      check_exact=False, rtol=1e-9, atol=1e-9, obj=name)


def test_warm_up_rows_are_missing():
    out = _all(DF)
    assert out["stochastic"]["k"].iloc[:13].isna().all() and out["stochastic"]["k"].iloc[13:].notna().all()
    assert out["bollinger"]["middle"].iloc[:19].isna().all()
    assert out["relative_volume"].iloc[:20].isna().all() and pd.notna(out["relative_volume"].iloc[20])
    assert out["donchian"]["upper"].iloc[:20].isna().all()


def test_ranges_and_known_values():
    out = _all(DF)
    k = out["stochastic"]["k"].dropna()
    assert k.min() >= 0 and k.max() <= 100
    assert out["williams_r"].dropna().between(-100, 0).all()
    assert out["mfi"].dropna().between(0, 100).all()
    # close at the top of the range → %K = 100, %R = 0
    idx = pd.RangeIndex(5)
    high, low, close = pd.Series([2, 3, 4, 5, 6.0], idx), pd.Series([1, 2, 3, 4, 5.0], idx), pd.Series([2, 3, 4, 5, 6.0], idx)
    assert lib.stochastic(high, low, close, k=3, d=2)["k"].iloc[-1] == pytest.approx(100 * (6 - 3) / (6 - 3))
    assert lib.williams_r(high, low, close, 3).iloc[-1] == pytest.approx(0.0)
    m = out["macd"]
    assert ((m["macd"] - m["signal"]) - m["hist"]).abs().dropna().max() < 1e-12
    b = out["bollinger"].dropna()
    assert (b["upper"] >= b["middle"]).all() and (b["middle"] >= b["lower"]).all()
    assert lib.bollinger(pd.Series([5.0] * 30))["pct_b"].isna().all()  # flat prices: no band width, no position


def test_obv_relative_volume_vwap_exact():
    close = pd.Series([10, 11, 11, 10, 12.0])
    vol = pd.Series([100, 200, 300, 400, 500.0])
    assert lib.obv(close, vol).tolist() == [0, 200, 200, -200, 300]
    rv = lib.relative_volume(vol, 2)
    assert rv.iloc[2] == pytest.approx(300 / ((100 + 200) / 2)) and rv.iloc[:2].isna().all()
    flat = pd.Series([10.0] * 6)
    assert lib.rolling_vwap(flat, flat, flat, pd.Series([1.0, 2, 3, 4, 5, 6]), 3).dropna().eq(10.0).all()


def test_macd_refuses_wrong_periods():
    with pytest.raises(ValueError, match="fast"):
        lib.macd(DF["close"], fast=26, slow=12)


def test_signals_frame_is_consistent():
    out = lib.signals_frame(pd.RangeIndex(6), [0, 1, 1, 0, 1, 1], list("abcdef"))
    assert out["entry"].tolist() == [False, True, False, False, True, False]
    assert out["exit"].tolist() == [False, False, False, True, False, False]
    assert lib.signals_frame(pd.RangeIndex(2), [1, 1])["entry"].tolist() == [True, False]  # in position from the start
    with pytest.raises(ValueError, match="0 or 1"):
        lib.signals_frame(pd.RangeIndex(2), [0, 2])


# ------------------------------------------------------------------ demo strategies

def _demo(name: str) -> pl.Plugin:
    return pl.load_plugin(ROOT / "strategies" / name)


@pytest.mark.parametrize("name", ["demo_rsi2_dip", "demo_breakout_50_20", "demo_stochastic_volume"])
def test_demo_is_loadable_and_declared_as_teaching(name):
    p = _demo(name)
    assert p.loadable, p.problems
    assert p.kind == "demo" and "NOT VALIDATED" in p.card["description"]
    assert "recommendation" in p.card["description"]


@pytest.mark.parametrize("name,reference", [("demo_rsi2_dip", rules.dip_buy_signal),
                                            ("demo_breakout_50_20", rules.breakout_signal)])
def test_demo_equals_the_rule_of_the_kit(name, reference):
    p = _demo(name)
    ours = p.signal_function()(DF, p.card["params"])
    theirs = reference(DF, p.card["params"])
    for col in ("signal", "entry", "exit"):
        assert ours[col].astype(int).tolist() == theirs[col].astype(int).tolist(), col


def test_stochastic_demo_trades_and_is_consistent():
    p = _demo("demo_stochastic_volume")
    long_df = pl.synthetic_prices(rows=4000, seed=5)
    out = p.signal_function()(long_df, p.card["params"])
    assert out["entry"].sum() >= 1
    assert abs(int(out["entry"].sum()) - int(out["exit"].sum())) <= 1
    held = out["signal"].to_numpy()
    runs = np.diff(np.flatnonzero(np.diff(np.r_[0, held, 0])))[::2]
    assert runs.max() <= int(p.card["params"]["max_hold_days"]) + 1
