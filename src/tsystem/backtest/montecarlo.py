"""Monte Carlo sui trade (prompt 12.5, cancello G5).

Il backtest segue UN solo ordine dei trade: con un ordine diverso (stessi trade, sequenza diversa)
il drawdown poteva essere molto peggiore. Qui si rimescolano molte volte i trade già ottenuti.

IPOTESI SEMPLIFICATRICE (dichiarata): i trade sono trattati come indipendenti tra loro. Nel mercato
non è sempre vero: periodi di perdite raggruppate rendono il rischio reale maggiore.

Rendimenti usati: rend_conto_pct di ogni trade (rendimento netto in % del conto alla chiusura
precedente l'entrata, prompt 11.1), finestra di selezione.
- Simulazione 1 (rimescolamento senza reinserimento): n_runs permutazioni; equity = prodotto
  di (1 + r) nell'ordine ottenuto; drawdown massimo di ciascuna. Il rendimento finale è identico
  per tutte le permutazioni (il prodotto non dipende dall'ordine): cambia solo il percorso.
- Simulazione 2 (bootstrap, con reinserimento): n_runs campioni dello stesso numero di trade;
  % di campioni con rendimento finale positivo e percentili 5, 50, 95.
G5: superato se il 95° percentile del drawdown (sim. 1), in valore assoluto, è <=
montecarlo.max_dd_p95_pct E la % di campioni positivi (sim. 2) è >= montecarlo.min_positive_pct.
Con meno di validation.min_trades trade: «non superato: pochi trade».
Peggior drawdown testato = massimo tra il drawdown del backtest e il 95° percentile (prompt 17.1).
"""
from __future__ import annotations

from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.backtest.collaudo import require_validated_backtester
from tsystem.backtest.metrics import max_drawdown
from tsystem.backtest.validation import _scheda, strategy_backtest
from tsystem.learning.experiment_log import log_experiment

IPOTESI = ("I trade sono trattati come indipendenti tra loro: nel mercato non è sempre vero, e periodi di "
           "perdite raggruppate rendono il rischio reale maggiore di quello stimato qui.")


def path_drawdown_pct(rendimenti: np.ndarray) -> float:
    """Drawdown massimo in % (negativo o zero) della curva 1 × Π(1 + r), partendo da 1."""
    curva = np.concatenate([[1.0], np.cumprod(1.0 + np.asarray(rendimenti, dtype=float))])
    massimi = np.maximum.accumulate(curva)
    return float((curva / massimi - 1.0).min() * 100)


def simulate(rendimenti_pct: np.ndarray | list[float], n_runs: int, seed: int) -> dict[str, Any]:
    """Le due simulazioni su rendimenti per trade in % del conto. Deterministica dato il seme."""
    r = np.asarray(rendimenti_pct, dtype=float) / 100
    rng = np.random.default_rng(seed)
    dd = np.empty(n_runs)
    finali_perm = np.empty(n_runs)
    for i in range(n_runs):
        perm = rng.permutation(r)
        dd[i] = path_drawdown_pct(perm)
        finali_perm[i] = (np.prod(1 + perm) - 1) * 100
    campioni = rng.choice(r, size=(n_runs, len(r)), replace=True)
    finali = (np.prod(1 + campioni, axis=1) - 1) * 100
    dd_abs = np.abs(dd)
    return {
        "drawdown_pct": dd, "finali_permutazioni_pct": finali_perm, "finali_bootstrap_pct": finali,
        "dd_mediana": float(np.median(dd_abs)), "dd_p95": float(np.percentile(dd_abs, 95)),
        "dd_massimo": float(dd_abs.max()),
        "positivi_pct": float((finali > 0).mean() * 100),
        "finale_p5": float(np.percentile(finali, 5)), "finale_p50": float(np.percentile(finali, 50)),
        "finale_p95": float(np.percentile(finali, 95)),
    }


def montecarlo_test(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                    signal_functions: dict[str, Callable] | None = None, radice=None,
                    log: bool = True) -> dict[str, Any]:
    """Monte Carlo sui trade del backtest della strategia; esito del cancello G5."""
    require_validated_backtester(radice)
    mc = cfg["settings"]["montecarlo"]
    minimo = int(cfg["settings"]["validation"]["min_trades"])
    scheda = _scheda(strategy)
    r = strategy_backtest(scheda, cfg, data, signal_functions=signal_functions)
    rendimenti = r.trades["rend_conto_pct"].astype(float).to_numpy() if len(r.trades) else np.array([])
    dd_backtest = abs(float(max_drawdown(r.equity)["valore"]))
    out: dict[str, Any] = {"strategia": scheda["id"], "n_trade": len(rendimenti), "dd_backtest": dd_backtest,
                           "ipotesi": IPOTESI, "soglie": {"max_dd_p95_pct": mc["max_dd_p95_pct"],
                                                          "min_positive_pct": mc["min_positive_pct"],
                                                          "min_trades": minimo},
                           "n_runs": mc["n_runs"], "seed": mc["seed"]}
    if len(rendimenti) < minimo:
        out.update(esito="non superato: pochi trade", sim=None, peggior_dd_testato=dd_backtest)
    else:
        sim = simulate(rendimenti, int(mc["n_runs"]), int(mc["seed"]))
        ok = sim["dd_p95"] <= float(mc["max_dd_p95_pct"]) and sim["positivi_pct"] >= float(mc["min_positive_pct"])
        out.update(esito="superato" if ok else "non superato", sim=sim,
                   peggior_dd_testato=max(dd_backtest, sim["dd_p95"]))
    if log:
        log_experiment(cfg, f"{scheda['id']}:montecarlo", "selezione",
                       f"n_runs={mc['n_runs']}; seed={mc['seed']}", out["esito"],
                       f"{len(rendimenti)} trade; peggior drawdown testato {out['peggior_dd_testato']:.2f}%",
                       radice=radice)
    return out
