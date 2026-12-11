"""Tests of the Monte Carlo on the trades (prompt 12.5). SYNTHETIC sets of trades declared as such."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_neighbors import FUNCTIONS, PRICES, _card, cfg, root  # noqa: E402,F401
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.funnel import gates  # noqa: E402
from tsystem.backtest.montecarlo import montecarlo_test, path_drawdown_pct, simulate  # noqa: E402


def test_identical_trades_same_drawdown():
    # 20 trades of −1%: any order → drawdown = 1 − 0.99^20 = 18.209…%
    sim = simulate([-1.0] * 20, 200, 1)
    expected = (1 - 0.99 ** 20) * 100
    assert np.allclose(np.abs(sim["drawdown_pct"]), expected)


def test_bounds_computed_by_hand():
    # +10, +10, −5, −5, −5 (in % of the account). Computed by hand:
    #  - worst case, three losses in a row: 0.95^3 − 1 = −14.2625%;
    #  - best case, losses separated by gains (L G L G L): each fall is a single −5%.
    sim = simulate([10.0, 10.0, -5.0, -5.0, -5.0], 1000, 7)
    dd = np.abs(sim["drawdown_pct"])
    assert dd.min() >= 5 - 1e-9 and dd.max() <= (1 - 0.95 ** 3) * 100 + 1e-9
    assert np.isclose(dd.min(), 5) and np.isclose(dd.max(), (1 - 0.95 ** 3) * 100)   # both reached
    assert np.isclose(path_drawdown_pct(np.array([-0.05, 0.10, -0.05, 0.10, -0.05])), -5)


def test_final_value_same_for_every_permutation():
    rng = np.random.default_rng(3)
    sim = simulate(rng.normal(0.3, 2, 60), 300, 11)
    assert np.allclose(sim["permutation_finals_pct"], sim["permutation_finals_pct"][0])


def test_same_seed_same_result_different_seed_close():
    trades = np.random.default_rng(5).normal(0.2, 1.5, 80)
    a, b, c = simulate(trades, 1000, 12345), simulate(trades, 1000, 12345), simulate(trades, 1000, 999)
    assert np.array_equal(a["drawdown_pct"], b["drawdown_pct"]) and a["positive_pct"] == b["positive_pct"]
    assert not np.array_equal(a["drawdown_pct"], c["drawdown_pct"])
    # «statistically close»: with 1000 simulations the percentiles differ little (wide tolerances, fixed seeds)
    assert abs(a["dd_p95"] - c["dd_p95"]) < 0.15 * a["dd_p95"]
    # difference between two proportions estimated on 1000 samples: standard error = √2 × √(p(1−p)/1000);
    # tolerance of 4 standard errors
    p = a["positive_pct"] / 100
    assert abs(a["positive_pct"] - c["positive_pct"]) < 4 * np.sqrt(2 * p * (1 - p) / 1000) * 100


def test_synthetic_strategy_and_worst_drawdown(cfg, root):
    out = montecarlo_test(_card("hill", {"h": 5}), cfg, {"TST": PRICES}, FUNCTIONS, root=root)
    assert out["outcome"] == "passed" and out["n_trades"] == 150
    assert out["worst_dd_tested"] == max(out["dd_backtest"], out["sim"]["dd_p95"])


def test_few_trades(cfg, root):
    cfg["settings"]["validation"]["min_trades"] = 1000
    out = montecarlo_test(_card("hill", {"h": 5}), cfg, {"TST": PRICES}, FUNCTIONS, root=root)
    assert out["outcome"] == "failed: few trades" and out["sim"] is None


def test_refusal_without_acceptance(cfg, tmp_path):
    with pytest.raises(BacktesterNotValidated):
        montecarlo_test(_card("hill", {"h": 5}), cfg, {"TST": PRICES}, FUNCTIONS, root=tmp_path)


def test_g5_registered_in_the_funnel():
    g5 = [g for g in gates() if g.code == "G5"][0]
    assert g5.function.__name__ == "_g5"
