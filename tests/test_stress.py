"""Tests of the cost stress (prompt 12.6). SYNTHETIC data and strategies declared as such."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_neighbors import FUNCTIONS, N_DAYS, PRICES, _card, cfg, root  # noqa: E402,F401
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.funnel import gates, run_funnel  # noqa: E402
from tsystem.backtest.stress import break_even, cost_stress_test  # noqa: E402
from tsystem.backtest.validation import strategy_backtest  # noqa: E402

CARD = _card("hill", {"h": 5})


def test_break_even_computed_by_hand(cfg, root):
    # High cost (0.6% per side, TEST value) so that the break-even falls between ×1 and ×5.
    cfg["settings"]["costs"]["cost_per_side_pct"] = 0.6
    out = cost_stress_test(CARD, cfg, {"TST": PRICES}, FUNCTIONS, root=root)
    # By hand, from the trades with normal costs: break-even ≈ Σ gross gain / Σ cost per unit of multiplier
    # (entry + exit; the «end of test» positions do not pay the exit).
    t = strategy_backtest(CARD, cfg, {"TST": PRICES}, signal_functions=FUNCTIONS).trades
    gross = (t["shares"] * (t["exit_price"] - t["entry_price"])).sum()
    exit_value = t["exit_price"].where(t["exit_reason"] != "end of test", 0.0)
    unit_cost = (0.006 * t["shares"] * (t["entry_price"] + exit_value)).sum()
    expected = gross / unit_cost
    assert isinstance(out["breakeven_multiplier"], float)
    assert abs(out["breakeven_multiplier"] - expected) / expected < 0.05   # interpolation tolerance
    assert np.isclose(out["breakeven_cost_per_side_pct"], out["breakeven_multiplier"] * 0.6)
    assert out["outcome"] == "failed"                                     # at ×2 the return is negative


def test_strategy_without_edge_does_not_pass(cfg, root):
    cfg["settings"]["costs"]["cost_per_side_pct"] = 0.6
    noise = sy.random_walk(N_DAYS, 0.01, 21)            # SYNTHETIC: no edge
    out = cost_stress_test(CARD, cfg, {"TST": noise}, FUNCTIONS, root=root)
    assert out["outcome"] == "failed"


def test_signals_unchanged_and_costs_almost_linear(cfg, root):
    out = cost_stress_test(CARD, cfg, {"TST": PRICES}, FUNCTIONS, root=root)
    tab = out["table"]
    assert out["same_trades"] and (tab["trades"] == tab["trades"].iloc[0]).all()
    per_unit = tab["total_costs"] / tab["multiplier"]
    # almost linear: the position sizes depend on the equity, so not exactly
    assert (abs(per_unit / per_unit.iloc[0] - 1) < 0.05).all()
    assert tab["total_costs"].is_monotonic_increasing


def test_beyond_the_maximum_tested(cfg, root):
    out = cost_stress_test(CARD, cfg, {"TST": PRICES}, FUNCTIONS, root=root)
    assert out["breakeven_multiplier"] == "beyond the maximum tested" and out["outcome"] == "passed"


def test_interpolation():
    tab = pd.DataFrame({"multiplier": [1, 2, 3], "net_return_pct": [4.0, 1.0, -2.0]})
    assert break_even(tab) == pytest.approx(2 + 1 / 3)       # between 2 (+1) and 3 (−2): 2 + 1/3
    tab["net_return_pct"] = [-1.0, -2.0, -3.0]
    assert "already" in break_even(tab)


def test_refusal_without_acceptance(cfg, tmp_path):
    with pytest.raises(BacktesterNotValidated):
        cost_stress_test(CARD, cfg, {"TST": PRICES}, FUNCTIONS, root=tmp_path)


def test_funnel_g1_g5_available_and_admitted(cfg, root):
    assert [g.function.__name__ for g in gates()][:5] == ["_g1", "_g2", "_g3", "_g4", "_g5"]
    r = run_funnel("hill", cfg, strategy=CARD, data={"TST": PRICES}, signal_functions=FUNCTIONS,
                   root=root)
    outcomes = {g["code"]: g["outcome"] for g in r.gates}
    assert all(outcomes[g] == "passed" for g in ("G1", "G2", "G3", "G4", "G5"))
    assert outcomes["G6"] == "not available" and r.outcome == "admitted to the funnel"


def test_rejected_at_the_first_failure(cfg, root):
    cfg["settings"]["costs"]["cost_per_side_pct"] = 0.6
    r = run_funnel("hill", cfg, strategy=CARD, data={"TST": PRICES}, signal_functions=FUNCTIONS,
                   root=root)
    assert r.outcome == "rejected" and r.exit_gate in ("G1", "G2", "G3")
