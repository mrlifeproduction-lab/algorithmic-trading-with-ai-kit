"""Costi di transazione del backtest (prompt 11.1).

Un solo parametro, costs.cost_per_side_pct, comprende commissioni e slippage (la differenza tra
il prezzo atteso e quello ottenuto). È un valore di ESEMPIO scelto dal lettore.
"""
from __future__ import annotations

from typing import Any


def trade_cost(notional: float, cfg: dict[str, Any], multiplier: float = 1.0) -> float:
    """Costo di un'esecuzione = controvalore × cost_per_side_pct / 100 × moltiplicatore.

    Esempio (numeri inventati): acquisto di 10.000, costo per lato 0,05% → 10.000 × 0,05 / 100 = 5.
    Con il moltiplicatore 2 (stress dei costi) → 10.
    Il costo non è mai negativo: si usa il valore assoluto del controvalore.
    """
    if multiplier < 0:
        raise ValueError("Il moltiplicatore dei costi non può essere negativo.")
    pct = float(cfg["settings"]["costs"]["cost_per_side_pct"])
    if pct < 0:
        raise ValueError("costs.cost_per_side_pct non può essere negativo.")
    return abs(float(notional)) * pct / 100 * float(multiplier)
