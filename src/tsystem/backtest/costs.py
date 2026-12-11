"""Transaction costs of the backtest (prompt 11.1).

A single parameter, costs.cost_per_side_pct, covers commissions and slippage (the difference between
the expected price and the price obtained). It is an EXAMPLE value chosen by the reader.
"""
from __future__ import annotations

from typing import Any


def trade_cost(notional: float, cfg: dict[str, Any], multiplier: float = 1.0) -> float:
    """Cost of an execution = notional × cost_per_side_pct / 100 × multiplier.

    Example (made-up numbers): purchase of 10,000, cost per side 0.05% → 10,000 × 0.05 / 100 = 5.
    With multiplier 2 (cost stress) → 10.
    The cost is never negative: the absolute value of the notional is used.
    """
    if multiplier < 0:
        raise ValueError("The cost multiplier cannot be negative.")
    pct = float(cfg["settings"]["costs"]["cost_per_side_pct"])
    if pct < 0:
        raise ValueError("costs.cost_per_side_pct cannot be negative.")
    return abs(float(notional)) * pct / 100 * float(multiplier)
