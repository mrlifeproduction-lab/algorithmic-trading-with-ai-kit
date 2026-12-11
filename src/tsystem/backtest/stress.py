"""Cost stress and break-even cost (prompt 12.6, gate G3).

In reality slippage (difference between expected price and price obtained) is higher on hectic
days and costs change over time. A strategy that lives on a few cents per trade disappears with
slightly higher costs. Here the backtest is repeated with costs multiplied by each value of
stress.multipliers and the margin is measured.

BREAK-EVEN COST: the multiplier at which the net return becomes zero, found by
LINEAR INTERPOLATION between the two consecutive multipliers where the sign changes (it is
an approximation: between two points the curve is not exactly a straight line). If the return stays
positive up to the maximum tested: «beyond the maximum tested». It is also translated into cost per side:
costs.cost_per_side_pct × multiplier.

G3: passed if, with stress.gate_multiplier, net return positive AND profit factor > 1 (with no
losses and positive return it counts as > 1) AND number of trades equal to that with normal
costs (costs must not change the signals).
"""
from __future__ import annotations

from typing import Any, Callable

import pandas as pd

from tsystem.backtest.acceptance import require_validated_backtester
from tsystem.backtest.metrics import computable, profit_factor, return_over_drawdown, total_return
from tsystem.backtest.validation import _card, strategy_backtest
from tsystem.learning.experiment_log import log_experiment


def break_even(table: pd.DataFrame) -> float | str:
    """Break-even multiplier by linear interpolation, or a text explaining why it is missing."""
    m = table["multiplier"].astype(float).tolist()
    r = table["net_return_pct"].astype(float).tolist()
    if r[0] <= 0:
        return f"return not positive already at ×{m[0]:g}"
    for (m0, r0), (m1, r1) in zip(zip(m, r), zip(m[1:], r[1:])):
        if r0 > 0 >= r1:
            return m0 + (m1 - m0) * r0 / (r0 - r1)
    return "beyond the maximum tested"


def cost_stress_test(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                     signal_functions: dict[str, Callable] | None = None, root=None,
                     log: bool = True) -> dict[str, Any]:
    """Backtest for every cost multiplier, break-even cost and outcome of G3."""
    require_validated_backtester(root)
    st = cfg["settings"]["stress"]
    cost = float(cfg["settings"]["costs"]["cost_per_side_pct"])
    ppy = int(cfg["settings"]["metrics"]["periods_per_year"])
    card = _card(strategy)
    rows = []
    for mult in st["multipliers"]:
        r = strategy_backtest(card, cfg, data, cost_multiplier=float(mult), signal_functions=signal_functions)
        pf = profit_factor(r.trades)
        ret = total_return(r.equity, r.initial_capital)
        rdd = return_over_drawdown(r.equity, ppy, r.initial_capital)
        pf_ok = (computable(pf) and pf > 1) or (not computable(pf) and pf.reason == "no losses" and ret > 0)
        rows.append({"multiplier": float(mult), "cost_per_side_pct": cost * float(mult),
                     "total_costs": float(r.total_costs), "net_return_pct": float(ret),
                     "profit_factor": float(pf) if computable(pf) else str(pf), "pf_above_1": pf_ok,
                     "return_drawdown": float(rdd) if computable(rdd) else str(rdd), "trades": len(r.trades)})
        if log:
            log_experiment(cfg, f"{card['id']}:stress", "selection", f"costs ×{mult:g}", "done",
                           f"{len(r.trades)} trades; net return {float(ret):.3f}%", root=root)
    table = pd.DataFrame(rows)
    breakeven = break_even(table)
    row = table[table["multiplier"] == float(st["gate_multiplier"])].iloc[0]
    base_trades = int(table.iloc[0]["trades"])
    same_trades = bool((table["trades"] == base_trades).all())
    reasons = []
    if not row["net_return_pct"] > 0:
        reasons.append("net return not positive")
    if not row["pf_above_1"]:
        reasons.append("profit factor not above 1")
    if int(row["trades"]) != base_trades:
        reasons.append("the number of trades changes with costs")
    outcome = "passed" if not reasons else "failed"
    return {"strategy": card["id"], "outcome": outcome, "table": table,
            "breakeven_multiplier": breakeven,
            "breakeven_cost_per_side_pct": breakeven * cost if isinstance(breakeven, float) else breakeven,
            "same_trades": same_trades,
            "reason": "; ".join(reasons) or f"passed with costs ×{st['gate_multiplier']:g}",
            "thresholds": {"gate_multiplier": st["gate_multiplier"], "cost_per_side_pct": cost},
            "note": "The break-even cost is an approximation by linear interpolation."}
