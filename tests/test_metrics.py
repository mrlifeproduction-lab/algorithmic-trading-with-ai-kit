"""Tests of the metrics (prompt 11.2). SYNTHETIC equity and trades of a few rows, calculations in the comments."""
from __future__ import annotations

import copy
import math
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest.engine import BacktestResult  # noqa: E402
from tsystem.backtest.metrics import (NotComputable, best_trade_share, cagr, exposure_pct,  # noqa: E402
                                      expectancy, max_drawdown, metrics_table, profit_factor,
                                      return_over_drawdown, total_return, win_rate, yearly_returns)
from tsystem.config.config import load_config  # noqa: E402


def _eq(values, start="2023-01-02"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


def _trades(profits, ret=None):
    ret = ret if ret is not None else [p / 100 for p in profits]
    return pd.DataFrame({"net_profit": profits, "account_return_pct": ret, "costs": [1.0] * len(profits),
                         "entry_date": pd.Timestamp("2023-01-02"), "exit_date": pd.Timestamp("2023-01-05"),
                         "shares": 1, "entry_price": 100.0, "exit_price": 100.0,
                         "exit_reason": "signal"})


def test_total_return_on_capital():
    # capital 10,000, final equity 11,000 → 10%; on the first point (10,100) → 8.91%
    e = _eq([10_100, 10_500, 11_000])
    assert total_return(e, 10_000) == pytest.approx(10.0)
    assert total_return(e) == pytest.approx((11_000 / 10_100 - 1) * 100)


def test_drawdown_with_dates():
    # 100 → 120 → 90 → 130: (90/120 − 1) = −25%; start at 120, trough at 90, recovery at 130
    e = _eq([100, 120, 90, 130])
    dd = max_drawdown(e)
    assert dd["value"] == pytest.approx(-25.0)
    assert dd["start"] == e.index[1] and dd["trough"] == e.index[2] and dd["recovery"] == e.index[3]
    assert max_drawdown(_eq([100, 120, 90, 110]))["recovery"] == "not recovered"


def test_zero_drawdown_and_ratio_not_computable():
    e = pd.Series([100.0 * 1.001 ** i for i in range(300)], index=pd.bdate_range("2020-01-01", periods=300))
    assert max_drawdown(e)["value"] == 0.0
    r = return_over_drawdown(e, 252)
    assert isinstance(r, NotComputable) and "zero drawdown" in r.reason


def test_cagr_exactly_one_year():
    # from 2020-01-01 to 2020-12-31 there are 365 days → 0.99932 years; 10,000 → 11,000
    idx = pd.date_range("2020-01-01", "2020-12-31", periods=260)
    e = pd.Series([10_000.0] * 259 + [11_000.0], index=idx)
    years = 365 / 365.25
    assert cagr(e, 252) == pytest.approx(((11_000 / 10_000) ** (1 / years) - 1) * 100)


def test_short_period():
    r = cagr(_eq([100, 101, 102]), 252)
    assert isinstance(r, NotComputable) and "short period" in r.reason


def test_profit_factor():
    # +300, +200, −250 → 500 / 250 = 2
    assert profit_factor(_trades([300, 200, -250])) == pytest.approx(2.0)
    assert isinstance(profit_factor(_trades([100, 50])), NotComputable)      # no losses
    assert isinstance(profit_factor(_trades([])), NotComputable)             # no trades


def test_win_rate_wilson():
    # 6 winners out of 10: p = 0.6, z = 1.96, z² = 3.8415
    # centre = (0.6 + 0.19207) / 1.38415 = 0.57224; width = 1.96 × sqrt(0.024 + 0.0096037) / 1.38415
    #        = 1.96 × 0.183313 / 1.38415 = 0.259579 → interval 31.27% – 83.18%
    w = win_rate(_trades([1] * 6 + [-1] * 4))
    assert w["value"] == pytest.approx(60.0)
    assert w["low"] == pytest.approx(31.27, abs=0.01)
    assert w["high"] == pytest.approx(83.18, abs=0.01)


def test_expectancy():
    # +1%, −0.5%, +0.4% → 0.3%
    assert expectancy(_trades([1, -1, 1], ret=[1.0, -0.5, 0.4])) == pytest.approx(0.3)
    assert isinstance(expectancy(_trades([])), NotComputable)


def test_exposure():
    pos = pd.DataFrame({"a:X": [0, 5, 5, 0], "b:Y": [0, 0, 3, 0]})
    assert exposure_pct(pos) == pytest.approx(50.0)   # 2 days out of 4


def test_best_trade_share():
    # +800, +100, +100, −200 → total 800 → 800/800 = 100%
    assert best_trade_share(_trades([800, 100, 100, -200])) == pytest.approx(100.0)
    assert isinstance(best_trade_share(_trades([-5, -1])), NotComputable)


def test_yearly_returns():
    idx = pd.to_datetime(["2022-06-01", "2022-12-30", "2023-06-01", "2023-12-29"])
    e = pd.Series([10_200.0, 11_000.0, 10_000.0, 9_900.0], index=idx)
    r = yearly_returns(e, 10_000)
    # 2022: 11,000/10,000 − 1 = 10%; 2023: 9,900/11,000 − 1 = −10%
    assert r[2022] == pytest.approx(10.0) and r[2023] == pytest.approx(-10.0)


def test_table_with_notes():
    cfg = copy.deepcopy(load_config(ROOT))
    eq = _eq([10_000, 10_100, 10_050])
    res = BacktestResult(eq, eq, _trades([]), pd.DataFrame(index=eq.index), pd.DataFrame(), [], 10_000, 0.0)
    t = metrics_table(res, cfg).set_index("metric")
    assert "not computable" in t.at["Profit factor", "value"]
    assert "small sample" in t.at["Number of trades", "note"]
    assert "short period" in t.at["CAGR", "value"]
    assert not any(isinstance(v, float) and math.isnan(v) for v in t["value"])
