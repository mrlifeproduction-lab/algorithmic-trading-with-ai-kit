"""Stress dei costi e costo di pareggio (prompt 12.6, cancello G3).

Nella realtà lo slippage (differenza tra prezzo atteso e prezzo ottenuto) è più alto nei giorni
agitati e i costi cambiano nel tempo. Una strategia che vive di pochi centesimi per operazione
sparisce con costi appena più alti. Qui si ripete il backtest con i costi moltiplicati per ciascun
valore di stress.multipliers e si misura quanto margine c'è.

COSTO DI PAREGGIO: il moltiplicatore a cui il rendimento netto diventa zero, trovato per
INTERPOLAZIONE LINEARE tra i due moltiplicatori consecutivi in cui il segno cambia (è
un'approssimazione: tra due punti la curva non è esattamente una retta). Se il rendimento resta
positivo fino al massimo testato: «oltre il massimo testato». Si traduce anche in costo per lato:
costs.cost_per_side_pct × moltiplicatore.

G3: superato se, con stress.gate_multiplier, rendimento netto positivo E profit factor > 1 (senza
perdite e con rendimento positivo vale come > 1) E numero di trade uguale a quello con costi
normali (i costi non devono cambiare i segnali).
"""
from __future__ import annotations

from typing import Any, Callable

import pandas as pd

from tsystem.backtest.collaudo import require_validated_backtester
from tsystem.backtest.metrics import calcolabile, profit_factor, return_over_drawdown, total_return
from tsystem.backtest.validation import _scheda, strategy_backtest
from tsystem.learning.experiment_log import log_experiment


def break_even(tabella: pd.DataFrame) -> float | str:
    """Moltiplicatore di pareggio per interpolazione lineare, oppure un testo che spiega perché manca."""
    m = tabella["moltiplicatore"].astype(float).tolist()
    r = tabella["rendimento_netto_pct"].astype(float).tolist()
    if r[0] <= 0:
        return f"rendimento non positivo già con ×{m[0]:g}"
    for (m0, r0), (m1, r1) in zip(zip(m, r), zip(m[1:], r[1:])):
        if r0 > 0 >= r1:
            return m0 + (m1 - m0) * r0 / (r0 - r1)
    return "oltre il massimo testato"


def cost_stress_test(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                     signal_functions: dict[str, Callable] | None = None, radice=None,
                     log: bool = True) -> dict[str, Any]:
    """Backtest per ogni moltiplicatore dei costi, costo di pareggio ed esito di G3."""
    require_validated_backtester(radice)
    st = cfg["settings"]["stress"]
    costo = float(cfg["settings"]["costs"]["cost_per_side_pct"])
    ppy = int(cfg["settings"]["metrics"]["periods_per_year"])
    scheda = _scheda(strategy)
    righe = []
    for molt in st["multipliers"]:
        r = strategy_backtest(scheda, cfg, data, cost_multiplier=float(molt), signal_functions=signal_functions)
        pf = profit_factor(r.trades)
        rend = total_return(r.equity, r.initial_capital)
        rdd = return_over_drawdown(r.equity, ppy, r.initial_capital)
        pf_ok = (calcolabile(pf) and pf > 1) or (not calcolabile(pf) and pf.motivo == "nessuna perdita" and rend > 0)
        righe.append({"moltiplicatore": float(molt), "costo_per_lato_pct": costo * float(molt),
                      "costi_totali": float(r.total_costs), "rendimento_netto_pct": float(rend),
                      "profit_factor": float(pf) if calcolabile(pf) else str(pf), "pf_maggiore_di_1": pf_ok,
                      "rendimento_drawdown": float(rdd) if calcolabile(rdd) else str(rdd), "trade": len(r.trades)})
        if log:
            log_experiment(cfg, f"{scheda['id']}:stress", "selezione", f"costi ×{molt:g}", "eseguito",
                           f"{len(r.trades)} trade; rendimento netto {float(rend):.3f}%", radice=radice)
    tabella = pd.DataFrame(righe)
    pareggio = break_even(tabella)
    riga = tabella[tabella["moltiplicatore"] == float(st["gate_multiplier"])].iloc[0]
    trade_base = int(tabella.iloc[0]["trade"])
    stessi_trade = bool((tabella["trade"] == trade_base).all())
    motivi = []
    if not riga["rendimento_netto_pct"] > 0:
        motivi.append("rendimento netto non positivo")
    if not riga["pf_maggiore_di_1"]:
        motivi.append("profit factor non maggiore di 1")
    if int(riga["trade"]) != trade_base:
        motivi.append("il numero di trade cambia con i costi")
    esito = "superato" if not motivi else "non superato"
    return {"strategia": scheda["id"], "esito": esito, "tabella": tabella,
            "pareggio_moltiplicatore": pareggio,
            "pareggio_costo_per_lato_pct": pareggio * costo if isinstance(pareggio, float) else pareggio,
            "stessi_trade": stessi_trade, "motivo": "; ".join(motivi) or f"superato con costi ×{st['gate_multiplier']:g}",
            "soglie": {"gate_multiplier": st["gate_multiplier"], "cost_per_side_pct": costo},
            "nota": "Il costo di pareggio è un'approssimazione per interpolazione lineare."}
