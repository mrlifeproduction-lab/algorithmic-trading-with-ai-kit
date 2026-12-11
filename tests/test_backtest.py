"""Tests of the backtester (prompt 11.1). SYNTHETIC series written by hand, calculations shown in the comments.

Example cost per side: 0.05% (cfg). Test capital: 10,000.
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

from tsystem.backtest.costs import trade_cost  # noqa: E402
from tsystem.backtest.engine import Component, run_backtest  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402

DATES = pd.bdate_range("2023-01-02", periods=8)


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["costs"]["cost_per_side_pct"] = 0.05
    c["settings"]["backtest"]["whole_shares"] = True
    c["settings"]["account"]["starting_capital"] = 10_000
    return c


def _prices(open_, high=None, low=None, close=None) -> pd.DataFrame:
    o = np.array(open_, dtype=float)
    c = np.array(close if close is not None else open_, dtype=float)
    h = np.array(high if high is not None else np.maximum(o, c) * 1.01)
    lo = np.array(low if low is not None else np.minimum(o, c) * 0.99)
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c}, index=DATES[:len(o)])


def _weights(values, ticker="AAA") -> pd.DataFrame:
    return pd.DataFrame({ticker: values}, index=DATES[:len(values)], dtype=float)


def test_cost(cfg):
    # 10,000 × 0.05 / 100 = 5 ; with multiplier 2 → 10
    assert trade_cost(10_000, cfg) == pytest.approx(5.0)
    assert trade_cost(10_000, cfg, 2) == pytest.approx(10.0)


def test_no_signal_constant_equity(cfg):
    r = run_backtest([Component("s", _weights([0] * 8))], {"AAA": _prices([100] * 8)}, cfg)
    assert (r.equity == 10_000).all() and r.trades.empty and r.total_costs == 0


def test_entry_at_the_next_open(cfg):
    # Signal at the close of day 1 (index 1) → entry at the OPEN of day 2 (= 101)
    weights = _weights([0, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5])
    opens = [100, 100, 101, 102, 103, 104, 105, 106]
    closes_a = [100, 100, 150, 102, 103, 104, 105, 106]
    closes_b = [100, 100, 60, 102, 103, 104, 105, 106]   # I change the close of day 2
    for ch in (closes_a, closes_b):
        p = _prices(opens, high=[200] * 8, low=[50] * 8, close=ch)
        r = run_backtest([Component("s", weights)], {"AAA": p}, cfg)
        t = r.trades.iloc[0]
        assert t["entry_date"] == DATES[2] and t["entry_price"] == 101
        # shares = floor(0.5 × 10,000 / 101) = floor(49.50) = 49
        assert t["shares"] == 49


def test_exact_entry_and_exit_costs(cfg):
    # enters on day 2 at 100 (weight 0.5 → 50 shares = 5,000, cost 2.5); exits on day 5 at 110
    # (5,500, cost 2.75). Net profit = 50 × 10 − 2.5 − 2.75 = 494.75
    weights = _weights([0, 0.5, 0.5, 0.5, 0, 0, 0, 0])
    p = _prices([100, 100, 100, 105, 108, 110, 110, 110])
    r = run_backtest([Component("s", weights)], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["exit_date"] == DATES[5] and t["exit_price"] == 110
    assert t["costs"] == pytest.approx(2.5 + 2.75)
    assert t["net_profit"] == pytest.approx(494.75)
    assert r.equity.iloc[-1] == pytest.approx(10_000 + 494.75)
    # net return on the invested value: 494.75 / 5,000 = 9.895%
    assert t["net_return_pct"] == pytest.approx(9.895)
    assert t["account_return_pct"] == pytest.approx(4.9475)


def test_whole_shares_and_remainder_in_cash(cfg):
    # weight 0.5, open 333 → floor(5,000 / 333) = 15 shares = 4,995 ; cost 2.4975
    p = _prices([333] * 8)
    r = run_backtest([Component("s", _weights([0.5] * 8))], {"AAA": p}, cfg)
    assert r.trades.iloc[0]["shares"] == 15
    assert r.cash.iloc[1] == pytest.approx(10_000 - 4_995 - 2.4975)


def test_purchase_limited_by_cash(cfg):
    # two components of 0.6 on the same day: the second finds only ~3,997 of cash
    p = {"AAA": _prices([100] * 8), "BBB": _prices([100] * 8)}
    comps = [Component("a", _weights([0.6] * 8, "AAA")), Component("b", _weights([0.6] * 8, "BBB"))]
    r = run_backtest(comps, p, cfg)
    b = r.trades[r.trades.component == "b"].iloc[0]
    # cash after a: 10,000 − 6,000 − 3 = 3,997 ; per share 100.05 → floor(39.95) = 39
    assert b["shares"] == 39 and "cash" in b["notes"]
    assert (r.cash >= -1e-9).all()


def test_stop_intraday(cfg):
    # entry on day 2 at 100, stop 5% → 95; on day 3 the low is 94 → exit at 95
    p = _prices([100, 100, 100, 99, 99, 99, 99, 99], low=[99, 99, 99, 94, 98, 98, 98, 98])
    r = run_backtest([Component("s", _weights([0, 1, 1, 1, 1, 1, 1, 1]) * 0.5, stop_pct=5)], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["exit_reason"] == "stop" and t["exit_price"] == pytest.approx(95.0) and t["exit_date"] == DATES[3]


def test_stop_with_gap(cfg):
    # day 3 opens at 90, below the stop 95 → exit at the open 90
    p = _prices([100, 100, 100, 90, 90, 90, 90, 90])
    r = run_backtest([Component("s", _weights([0.5] * 8), stop_pct=5)], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["exit_reason"] == "stop" and t["exit_price"] == 90 and t["exit_date"] == DATES[3]


def test_stop_on_the_entry_day(cfg):
    p = _prices([100] * 8, low=[99, 94, 94, 99, 99, 99, 99, 99])
    r = run_backtest([Component("s", _weights([0.5] * 8), stop_pct=5)], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["entry_date"] == DATES[1] and t["exit_date"] == DATES[1] and t["exit_price"] == 95


def test_no_reentry_after_stop(cfg):
    # stop on day 2; the signal stays 1 until day 3, goes back to 0 on day 4, then 1 from day 5
    weights = _weights([0.5, 0.5, 0.5, 0.5, 0, 0.5, 0.5, 0.5])
    p = _prices([100] * 8, low=[99, 99, 90, 99, 99, 99, 99, 99])
    r = run_backtest([Component("s", weights, stop_pct=5)], {"AAA": p}, cfg)
    assert list(r.trades["entry_date"]) == [DATES[1], DATES[6]]
    assert r.trades.iloc[0]["exit_reason"] == "stop"


def test_position_open_at_the_end_of_the_test(cfg):
    p = _prices([100, 100, 100, 100, 100, 100, 100, 120], close=[100] * 7 + [120])
    r = run_backtest([Component("s", _weights([0.5] * 8))], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["exit_reason"] == "end of test" and t["exit_price"] == 120
    assert t["costs"] == pytest.approx(2.5)   # only the entry cost, no fictitious exit
    assert r.pending_orders == []
    # last weight different: pending exit order
    r = run_backtest([Component("s", _weights([0.5] * 7 + [0]))], {"AAA": p}, cfg)
    assert r.pending_orders[0]["action"] == "exit"


def test_two_components_and_a_zero_weight_component(cfg):
    p = {"AAA": _prices([100, 101, 102, 103, 102, 104, 105, 106]),
         "BBB": _prices([50, 51, 50, 52, 53, 52, 54, 55])}
    a = Component("a", _weights([0.6] * 8, "AAA"))
    b = Component("b", _weights([0.4] * 8, "BBB"))
    base = run_backtest([a, b], p, cfg)
    with_zero = run_backtest([a, b, Component("z", _weights([0.0] * 8, "BBB"))], p, cfg)
    pd.testing.assert_series_equal(base.equity, with_zero.equity)
    pd.testing.assert_frame_equal(base.pnl_by_component[["a", "b"]], with_zero.pnl_by_component[["a", "b"]])
    assert (with_zero.pnl_by_component["z"] == 0).all()


def test_accounting_identity(cfg):
    rng = np.random.default_rng(3)
    opens = 100 * np.cumprod(1 + rng.normal(0, 0.02, 8))
    p = _prices(opens, close=opens * (1 + rng.normal(0, 0.01, 8)))
    weights = _weights([0, 0.5, 0, 0.5, 0.5, 0, 0.5, 0.5])
    r = run_backtest([Component("s", weights)], {"AAA": p}, cfg)
    assert len(r.trades) >= 2
    # final equity = capital + profits of closed trades + unrealised − costs (already in the net profits)
    assert r.equity.iloc[-1] == pytest.approx(10_000 + r.trades["net_profit"].sum())
    # the sum of the profits by component matches the change in equity
    assert r.pnl_by_component.sum().sum() == pytest.approx(r.equity.iloc[-1] - 10_000)


def test_determinism(cfg):
    p = _prices([100, 102, 101, 103, 104, 102, 105, 106])
    comps = [Component("s", _weights([0, 0.5, 0.5, 0, 0.5, 0.5, 0, 0]), stop_pct=3)]
    a, b = run_backtest(comps, {"AAA": p}, cfg), run_backtest(comps, {"AAA": p}, cfg)
    pd.testing.assert_series_equal(a.equity, b.equity)
    pd.testing.assert_frame_equal(a.trades, b.trades)


def test_cost_multiplier(cfg):
    # same value (small weight, identical shares): the cost of each trade doubles
    weights = _weights([0, 0.3, 0.3, 0, 0, 0, 0, 0])
    p = _prices([100] * 8)
    one = run_backtest([Component("s", weights)], {"AAA": p}, cfg)
    two = run_backtest([Component("s", weights)], {"AAA": p}, cfg, cost_multiplier=2)
    assert one.trades.iloc[0]["shares"] == two.trades.iloc[0]["shares"]
    assert two.trades.iloc[0]["costs"] == pytest.approx(2 * one.trades.iloc[0]["costs"])


def test_different_calendars(cfg):
    p = {"AAA": _prices([100] * 8), "BBB": _prices([50] * 6)}
    r = run_backtest([Component("a", _weights([0.2] * 8, "AAA")), Component("b", _weights([0.2] * 8, "BBB"))], p, cfg)
    assert len(r.equity) == 6 and any("common dates" in m for m in r.messages)


def test_clear_errors(cfg):
    with pytest.raises(ValueError, match="Missing prices"):
        run_backtest([Component("s", _weights([0.5] * 8))], {}, cfg)
    with pytest.raises(ValueError, match="stop_pct"):
        run_backtest([Component("s", _weights([0.5] * 8), stop_pct=0)], {"AAA": _prices([100] * 8)}, cfg)
