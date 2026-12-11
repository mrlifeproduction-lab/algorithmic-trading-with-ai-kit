"""Tests of the seven minimum checks and of the neighbor test (prompt 12.2).

All data and strategies are SYNTHETIC and declared as such: prices with a planted edge
(backtest/synthetic.py) and signal functions built for the tests. Temporary folders: the real
docs/experiments.csv is not touched.
"""
from __future__ import annotations

import copy
import csv
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import acceptance  # noqa: E402
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.minimum_checks import NOT_COMPUTABLE, PASSED, all_passed, minimum_checks  # noqa: E402
from tsystem.backtest.validation import build_neighbors, neighbors_test, strategy_backtest  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402

N_DAYS, FIRST = 3000, 300
EVENTS = sy.spaced_events(N_DAYS, 150, 12, seed=3, first=FIRST, last_margin=10)
PRICES, SIGNALS = sy.planted_edge(N_DAYS, 0.01, EVENTS, 5, 0.004, seed=5)   # SYNTHETIC


def _held_signal(df: pd.DataFrame, days: int, delay: int = 0) -> pd.DataFrame:
    s = SIGNALS.reindex(df.index).fillna(0).shift(delay).fillna(0)
    return pd.DataFrame({"signal": s.rolling(days, min_periods=1).max()}, index=df.index)


def hill(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """SYNTHETIC: holds the position h days after the event; nearby h capture almost the same edge."""
    return _held_signal(df, int(p["h"]))


def peak(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """SYNTHETIC: aligned with the events ONLY with exactly k = 10; any other value shifts them by 40 days."""
    return _held_signal(df, 5, 0 if int(p["k"]) == 10 else 40)


FUNCTIONS = {"hill": hill, "peak": peak}


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["windows"].update(selection_start=str(PRICES.index[FIRST].date()),
                                    selection_end=str(PRICES.index[-1].date()))
    return c


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    """Temporary root with a simulated valid acceptance test and an empty trial log."""
    for rel in acceptance.FINGERPRINTED_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"passed": True, "fingerprints": acceptance.fingerprints(tmp_path)}), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    return tmp_path


def _card(kind: str, params: dict) -> dict:
    return {"id": kind, "type": kind, "tickers": ["TST"], "stop_pct": 5, "params": params}


# ---------- neighbor test ----------

def test_synthetic_hill(cfg, root):
    out = neighbors_test(_card("hill", {"h": 5}), cfg, {"TST": PRICES}, FUNCTIONS, root=root)
    assert out["outcome"] == "hill"
    assert out["pct_neighbors_passed"] == 100.0


def test_synthetic_peak(cfg, root):
    out = neighbors_test(_card("peak", {"k": 10}), cfg, {"TST": PRICES}, FUNCTIONS, root=root)
    assert out["outcome"] == "peak"
    assert out["median_ratio_pct"] < cfg["settings"]["neighbors"]["min_median_ratio_pct"]


def test_base_equal_to_the_standard_backtest(cfg, root):
    card = _card("hill", {"h": 5})
    out = neighbors_test(card, cfg, {"TST": PRICES}, FUNCTIONS, root=root)
    r = strategy_backtest(card, cfg, {"TST": PRICES}, signal_functions=FUNCTIONS)
    assert out["table"].iloc[0]["trades"] == len(r.trades)


def test_building_the_neighbors(cfg):
    # 200 × 0.8 = 160 and × 1.2 = 240; 2 × 0.8 = 1.6 → 2 (equal to the base, discarded), 2 × 1.2 = 2.4 → 2 (discarded)
    # 10 (decimal 10.0) → 8.0 and 12.0; texts are not numeric parameters
    neighbors, messages = build_neighbors({"sma": 200, "rsi": 2, "threshold": 10.0, "name": "x"}, cfg)
    values = {(v["parameter"], v["step"]): v["value"] for v in neighbors}
    assert values == {("sma", -1): 160, ("sma", 1): 240, ("threshold", -1): 8.0, ("threshold", 1): 12.0}
    assert isinstance(values[("sma", 1)], int)
    assert sum("rsi" in m for m in messages) == 2


def test_only_one_parameter_at_a_time(cfg):
    base = {"a": 100, "b": 50, "c": 20.0}
    neighbors, _ = build_neighbors(base, cfg)
    for v in neighbors:
        different = [k for k in base if v["params"][k] != base[k]]
        assert different == [v["parameter"]]
    assert len(neighbors) == 6          # 2 steps × 3 parameters, not the full grid (26)


def test_exact_trials_recorded(cfg, root):
    out = neighbors_test(_card("hill", {"h": 5}), cfg, {"TST": PRICES}, FUNCTIONS, root=root)
    rows = list(csv.reader((root / "docs" / "experiments.csv").open(encoding="utf-8")))
    assert len(rows) - 1 == out["trials"] == 2
    assert all(r[2] == "hill:neighbor" for r in rows[1:])


def test_refusal_without_acceptance(cfg, tmp_path):
    with pytest.raises(BacktesterNotValidated):
        neighbors_test(_card("hill", {"h": 5}), cfg, {"TST": PRICES}, FUNCTIONS, root=tmp_path)


# ---------- seven checks ----------

def _result(profits: list[float], exit_dates: list[str], equity: pd.Series, capital: float = 1000.0):
    """Minimal SYNTHETIC BacktestResult: only the fields used by the checks."""
    trades = pd.DataFrame({"entry_date": pd.to_datetime(exit_dates), "exit_date": pd.to_datetime(exit_dates),
                           "net_profit": profits, "account_return_pct": [p / capital * 100 for p in profits]})
    return SimpleNamespace(equity=equity, trades=trades, initial_capital=capital)


def _equity_from(yearly_profits: dict[int, float], capital: float = 1000.0) -> pd.Series:
    """SYNTHETIC daily equity that earns each year's profit linearly."""
    pieces, level = [], capital
    for year, profit in yearly_profits.items():
        days = pd.bdate_range(f"{year}-01-01", f"{year}-12-31")
        pieces.append(pd.Series(level + np.linspace(profit / len(days), profit, len(days)), index=days))
        level += profit
    return pd.concat(pieces)


def _outcomes(tab: pd.DataFrame) -> dict[str, str]:
    return dict(zip(tab["check"].str[0], tab["outcome"]))


def test_all_passed(cfg):
    years = {2020: 50.0, 2021: 50.0, 2022: 50.0}
    profits = [10.0] * 36 + [-5.0] * 6                 # 42 trades, PF = 360 / 30 = 12
    dates = [f"{2020 + i % 3}-06-15" for i in range(42)]
    equity = _equity_from(years)
    equity.iloc[100:110] -= 20.0      # small dip (about 2%): without drawdown the ratio is not computable
    tab = minimum_checks(_result(profits, dates, equity), cfg)
    assert all_passed(tab) and tab.attrs["all_passed"]


def test_every_check_not_passed(cfg):
    # 1) few trades
    few = minimum_checks(_result([10.0] * 5 + [-1.0], ["2020-06-15"] * 6,
                                 _equity_from({2020: 50.0, 2021: 50.0})), cfg)
    assert _outcomes(few)["1"] != PASSED
    # 2) and 3) negative return and profit factor < 1
    losing = minimum_checks(_result([5.0] * 10 + [-10.0] * 30, ["2020-06-15"] * 40,
                                    _equity_from({2020: -250.0})), cfg)
    assert _outcomes(losing)["2"] != PASSED and _outcomes(losing)["3"] != PASSED
    # 5) drawdown beyond 25%: a 40% crash and recovery
    days = pd.bdate_range("2020-01-01", "2022-12-31")
    values = np.concatenate([np.full(300, 1000.0), np.full(300, 600.0), np.full(len(days) - 600, 1300.0)])
    crash = minimum_checks(_result([10.0] * 40, ["2021-06-15"] * 40, pd.Series(values, index=days)), cfg)
    assert _outcomes(crash)["5"] != PASSED
    # 6) concentration: one trade makes 90% of the profit
    concentrated = minimum_checks(_result([900.0] + [5.0] * 30 + [-1.0] * 30, ["2020-06-15"] * 61,
                                          _equity_from({2020: 1000.0, 2021: 0.0, 2022: 0.0})), cfg)
    assert _outcomes(concentrated)["6"] != PASSED
    # 6) one year makes >= 100% of the profit even with small trades; 7) only one positive year out of three
    single_year = minimum_checks(_result([10.0] * 40 + [-1.0] * 5,
                                         [f"{2020 + i % 3}-06-15" for i in range(45)],
                                         _equity_from({2020: 300.0, 2021: -50.0, 2022: -50.0})), cfg)
    assert _outcomes(single_year)["6"] != PASSED and _outcomes(single_year)["7"] != PASSED
    # 4) return/drawdown below 0.5: +1% a year with a 10% dip
    days = pd.bdate_range("2020-01-01", "2022-12-31")
    slow = pd.Series(np.linspace(1000, 1030, len(days)), index=days)
    slow.iloc[100:200] = 920.0
    low = minimum_checks(_result([1.0] * 35 + [-0.1] * 5, ["2021-06-15"] * 40, slow), cfg)
    assert _outcomes(low)["4"] != PASSED


def test_not_computable_counts_as_not_passed(cfg):
    flat = pd.Series(1000.0, index=pd.bdate_range("2020-01-01", "2021-12-31"))
    empty = SimpleNamespace(equity=flat, initial_capital=1000.0,
                            trades=pd.DataFrame(columns=["entry_date", "exit_date", "net_profit",
                                                         "account_return_pct"]))
    tab = minimum_checks(empty, cfg)
    outcomes = _outcomes(tab)
    assert outcomes["3"] == NOT_COMPUTABLE and outcomes["4"] == NOT_COMPUTABLE and outcomes["7"] == NOT_COMPUTABLE
    assert not all_passed(tab)


def test_profit_factor_without_losses_counts_as_passed(cfg):
    tab = minimum_checks(_result([10.0] * 40, [f"{2020 + i % 3}-06-15" for i in range(40)],
                                 _equity_from({2020: 130.0, 2021: 130.0, 2022: 140.0})), cfg)
    row = tab[tab["check"].str.startswith("3")].iloc[0]
    assert row["outcome"] == PASSED and "no losses" in row["note"]
