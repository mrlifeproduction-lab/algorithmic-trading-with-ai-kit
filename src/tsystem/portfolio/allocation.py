"""Assemblaggio del conto (prompt 13.3): dal registro ai componenti del motore.

Entrano nel conto:
- il core, se ha stato «attiva» o «in_osservazione» e motore e rifugio compilati;
- i satelliti con enabled: true e stato «attiva».
I pesi si calcolano con gli STESSI moduli del sistema operativo: signals/rules.py (tramite la mappa
dei satelliti), analysis/regimes.py e portfolio/sizing.target_weights, tutti insieme, così il tetto
per ticker e il divieto di leva valgono sul conto intero. Nessuna regola è ricopiata qui.
"""
from __future__ import annotations

import copy
from typing import Any, Callable

import pandas as pd

from tsystem.analysis.regimes import regime_table
from tsystem.backtest.engine import Component
from tsystem.portfolio.sizing import target_weights

FunzioniSegnale = dict[str, Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]]


class ContoVuoto(ValueError):
    """Nel registro non c'è nessun componente da assemblare."""


def active_core(cfg: dict[str, Any]) -> dict[str, Any] | None:
    """Il blocco core se entra nel conto, altrimenti None."""
    core = (cfg.get("strategies") or {}).get("core") or {}
    if core.get("state") in ("attiva", "in_osservazione") and core.get("engine") and core.get("safe"):
        return core
    return None


def active_sleeves(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """I satelliti accesi e «attiva», validati dal registro."""
    from tsystem.strategies.registry import load_strategies
    _, satelliti = load_strategies(cfg)
    return [s.info for s in satelliti if s.info.get("enabled") and s.info.get("state") == "attiva"]


def needed_tickers(cfg: dict[str, Any]) -> list[str]:
    """Ticker che servono al conto (core e satelliti attivi)."""
    tickers: set[str] = set()
    core = active_core(cfg)
    if core:
        tickers |= {str(core["engine"]).upper(), str(core["safe"]).upper()}
    for s in active_sleeves(cfg):
        tickers |= {str(t).upper() for t in s.get("tickers") or []}
    return sorted(tickers)


def assemble_components(cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                        signal_functions: FunzioniSegnale | None = None,
                        only_core: bool = False) -> tuple[list[Component], list[str]]:
    """Componenti del motore dal registro. Restituisce (componenti, messaggi del sizing).

    only_core=True assembla il solo core (serve al riferimento «solo core»).
    Solleva ContoVuoto se non c'è nulla da assemblare.
    """
    from tsystem.signals.rules import core_target
    if signal_functions is None:
        from tsystem.strategies.sleeves import FUNZIONI_SEGNALE as signal_functions
    core = active_core(cfg)
    satelliti = [] if only_core else active_sleeves(cfg)
    if core is None and not satelliti:
        raise ContoVuoto("Il conto è vuoto: nessun core «attiva»/«in_osservazione» e nessun satellite acceso e "
                         "«attiva» nel registro (prompt 13.1 e 13.2).")
    ct = None
    regimi: dict[str, pd.DataFrame] = {}
    if core is not None:
        e, s = str(core["engine"]).upper(), str(core["safe"]).upper()
        ct = core_target(data[e], data[s], cfg)
        regimi |= {e: regime_table(data[e], cfg), s: regime_table(data[s], cfg)}
    segnali: dict[str, dict[str, pd.DataFrame]] = {}
    for info in satelliti:
        if info["type"] not in signal_functions:
            raise NotImplementedError(f"Tipo «{info['type']}» senza regole in signals/rules.py.")
        segnali[info["id"]] = {}
        for t in info["tickers"]:
            t = str(t).upper()
            segnali[info["id"]][t] = signal_functions[info["type"]](data[t], info["params"])
            regimi.setdefault(t, regime_table(data[t], cfg))
    cfg_calc = copy.deepcopy(cfg)
    cfg_calc["strategies"] = {"core": core, "sleeves": satelliti}
    pesi = target_weights(ct, segnali, regimi, cfg_calc)
    componenti = []
    if core is not None:
        componenti.append(Component("core", pesi["core"], None))
    for info in satelliti:
        componenti.append(Component(info["id"], pesi["sleeves"][info["id"]], info.get("stop_pct")))
    return componenti, pesi["messaggi"]
