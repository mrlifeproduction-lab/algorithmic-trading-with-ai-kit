"""Backtest di una singola strategia e test dei vicini (prompt 12.2).

Backtest di una strategia: si usa lo STESSO percorso del sistema (signals/rules.py tramite la
mappa dei satelliti, regimi, portfolio/sizing.target_weights, engine.run_backtest), con la sola
strategia nel conto. I dati passati sono quelli di store.load_selection: il conto parte dal primo
giorno della finestra di selezione; il riscaldamento serve solo agli indicatori.

Test dei vicini: un parametro «ottimale» trovato cercando fra molti valori è quasi sempre un caso.
Si cambia UN parametro alla volta del ±step_pct% (passi neighbors.steps) e si guarda se il
risultato regge («collina») o crolla («picco»).
Perché uno alla volta e non la griglia completa: con k parametri e 2 passi la griglia completa
costa 3^k − 1 backtest (26 con 3 parametri), uno alla volta solo 2k (6): ogni vicino è un
tentativo che aumenta il rischio di ingannarsi, quindi se ne fanno il meno possibile.
Solo i parametri numerici in `params` della scheda: lo stop (stop_pct) è un limite di rischio
deciso nel prompt 10.1, non un parametro della regola, e non si varia qui.
"""
from __future__ import annotations

import copy
import math
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.analysis.regimes import regime_table
from tsystem.backtest.collaudo import require_validated_backtester
from tsystem.backtest.engine import BacktestResult, Component, run_backtest
from tsystem.backtest.metrics import calcolabile, return_over_drawdown
from tsystem.backtest.minimum_checks import all_passed, minimum_checks
from tsystem.data.store import in_selection_mask
from tsystem.learning.experiment_log import log_experiment
from tsystem.portfolio.sizing import target_weights

FunzioniSegnale = dict[str, Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]]


def _funzioni(signal_functions: FunzioniSegnale | None) -> FunzioniSegnale:
    if signal_functions is not None:
        return signal_functions
    from tsystem.strategies.sleeves import FUNZIONI_SEGNALE
    return FUNZIONI_SEGNALE


def _scheda(strategy: Any) -> dict[str, Any]:
    """Accetta una SleeveStrategy (attributo info) o direttamente il dizionario della scheda."""
    scheda = dict(getattr(strategy, "info", strategy))
    if not scheda.get("tickers"):
        raise ValueError(f"La strategia «{scheda.get('id')}» non ha ticker compilati: niente da testare.")
    return scheda


def strategy_backtest(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                      cost_multiplier: float = 1.0, signal_functions: FunzioniSegnale | None = None,
                      start: pd.Timestamp | None = None, end: pd.Timestamp | None = None) -> BacktestResult:
    """Backtest della sola strategia (satellite) sulla finestra di selezione, costi inclusi.

    start/end facoltativi restringono il periodo simulato (servono al walk-forward); per
    impostazione si usa la finestra di selezione indicata da cfg.
    """
    scheda = _scheda(strategy)
    funzioni = _funzioni(signal_functions)
    if scheda["type"] not in funzioni:
        raise NotImplementedError(f"Tipo «{scheda['type']}» senza regole in signals/rules.py.")
    tickers = [str(t).upper() for t in scheda["tickers"]]
    mancanti = [t for t in tickers if t not in data]
    if mancanti:
        raise KeyError(f"Mancano i prezzi di {', '.join(mancanti)} per la strategia {scheda['id']}.")
    segnali = {scheda["id"]: {t: funzioni[scheda["type"]](data[t], scheda["params"]) for t in tickers}}
    regimi = {t: regime_table(data[t], cfg) for t in tickers}
    cfg_calc = copy.deepcopy(cfg)
    cfg_calc["strategies"] = {"core": None, "sleeves": [scheda]}
    pesi = target_weights(None, segnali, regimi, cfg_calc)
    componente = Component(scheda["id"], pesi["sleeves"][scheda["id"]], scheda.get("stop_pct"))
    riferimento = data[tickers[0]]
    maschera = in_selection_mask(riferimento, cfg)
    if not maschera.any():
        raise ValueError("I dati non coprono la finestra di selezione.")
    inizio = start if start is not None else riferimento.index[maschera][0]
    fine = end if end is not None else riferimento.index[maschera][-1]
    return run_backtest([componente], {t: data[t] for t in tickers}, cfg, start=inizio, end=fine,
                        cost_multiplier=cost_multiplier)


def build_neighbors(params: dict[str, Any], cfg: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Vicini: UN parametro numerico alla volta, valore × (1 + passo × step_pct/100).

    Gli interi si arrotondano all'intero; vicini duplicati o uguali alla base si scartano.
    Restituisce (vicini, messaggi): ogni vicino è {"parametro", "passo", "valore", "params"}.
    """
    vic = cfg["settings"]["neighbors"]
    vicini, messaggi = [], []
    for nome, base in params.items():
        if isinstance(base, bool) or not isinstance(base, (int, float)):
            continue
        visti = set()
        for passo in vic["steps"]:
            valore = base * (1 + passo * float(vic["step_pct"]) / 100)
            if isinstance(base, int):
                valore = int(round(valore))
            if valore == base or valore in visti:
                messaggi.append(f"{nome}: vicino {valore} (passo {passo:+d}) scartato: uguale alla base o duplicato.")
                continue
            if isinstance(base, int) and valore < 1 <= base:
                messaggi.append(f"{nome}: vicino {valore} (passo {passo:+d}) scartato: deve restare almeno 1.")
                continue
            visti.add(valore)
            nuovi = dict(params)
            nuovi[nome] = valore
            vicini.append({"parametro": nome, "passo": passo, "valore": valore, "params": nuovi})
    return vicini, messaggi


def _rdd(result: BacktestResult, cfg: dict[str, Any]) -> float:
    v = return_over_drawdown(result.equity, int(cfg["settings"]["metrics"]["periods_per_year"]),
                             result.initial_capital)
    return float(v) if calcolabile(v) else math.nan


def neighbors_test(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                   signal_functions: FunzioniSegnale | None = None, radice=None,
                   log: bool = True) -> dict[str, Any]:
    """Test dei vicini su una strategia. Richiede il collaudo del backtester (prompt 11.3).

    Esito «collina» se la % di vicini che superano TUTTE le sette verifiche è >= min_pass_pct E la
    mediana dei loro rendimento/drawdown è >= min_median_ratio_pct% di quello della base;
    altrimenti «picco». Se il rendimento/drawdown della base non è calcolabile o non è positivo:
    «picco», con una nota. Ogni vicino provato è registrato in docs/experiments.csv.
    """
    require_validated_backtester(radice)
    vic = cfg["settings"]["neighbors"]
    scheda = _scheda(strategy)
    base = strategy_backtest(scheda, cfg, data, signal_functions=signal_functions)
    verifiche_base = minimum_checks(base, cfg)
    rdd_base = _rdd(base, cfg)
    righe = [{"parametro": "(base)", "passo": 0, "valore": "", "trade": len(base.trades),
              "rendimento_drawdown": rdd_base, "verifiche_superate": int((verifiche_base["esito"] == "superata").sum()),
              "tutte_superate": all_passed(verifiche_base)}]
    vicini, messaggi = build_neighbors(scheda.get("params") or {}, cfg)
    for vicino in vicini:
        variante = {**scheda, "params": vicino["params"]}
        r = strategy_backtest(variante, cfg, data, signal_functions=signal_functions)
        verifiche = minimum_checks(r, cfg)
        rdd = _rdd(r, cfg)
        righe.append({"parametro": vicino["parametro"], "passo": vicino["passo"], "valore": vicino["valore"],
                      "trade": len(r.trades), "rendimento_drawdown": rdd,
                      "verifiche_superate": int((verifiche["esito"] == "superata").sum()),
                      "tutte_superate": all_passed(verifiche)})
        if log:
            log_experiment(cfg, f"{scheda['id']}:vicino", "selezione",
                           f"{vicino['parametro']}={vicino['valore']}", "eseguito",
                           f"{len(r.trades)} trade; verifiche superate {righe[-1]['verifiche_superate']}/7",
                           radice=radice)
    tabella = pd.DataFrame(righe)
    soli_vicini = tabella.iloc[1:]
    note = list(messaggi)
    if soli_vicini.empty:
        esito, pct, mediana_pct = "picco", 0.0, math.nan
        note.append("Nessun vicino costruibile: la stabilità non si può dimostrare.")
    else:
        pct = float(soli_vicini["tutte_superate"].mean() * 100)
        mediana = float(np.nanmedian(soli_vicini["rendimento_drawdown"].astype(float))) \
            if soli_vicini["rendimento_drawdown"].notna().any() else math.nan
        if not (rdd_base > 0):
            mediana_pct = math.nan
            esito = "picco"
            note.append("Rendimento/drawdown della base non calcolabile o non positivo: esito «picco».")
        else:
            mediana_pct = mediana / rdd_base * 100 if not math.isnan(mediana) else math.nan
            collina = pct >= vic["min_pass_pct"] and not math.isnan(mediana_pct) \
                and mediana_pct >= vic["min_median_ratio_pct"]
            esito = "collina" if collina else "picco"
    return {"strategia": scheda["id"], "esito": esito, "tabella": tabella, "verifiche_base": verifiche_base,
            "pct_vicini_superati": pct, "mediana_rapporto_pct": mediana_pct,
            "soglie": {"min_pass_pct": vic["min_pass_pct"], "min_median_ratio_pct": vic["min_median_ratio_pct"]},
            "tentativi": len(vicini), "note": note}

