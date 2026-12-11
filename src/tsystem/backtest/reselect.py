"""Test della ri-selezione trimestrale (prompt 13.4): il METODO di scelta dei satelliti batte il caso?

Domanda: «e se avessi scelto bene per caso?». Si simula il procedimento: a ogni fine periodo
(reselect.interval_months), con i soli dati disponibili FINO A QUELLA DATA, si rifà la scelta dei
satelliti e la si tiene per il periodo successivo. Il conto così ottenuto si confronta con:
(a) il conto a selezione fissa (scelta finale del 13.2, se c'è), (b) il solo core, (c) reselect.random_draws
scelte casuali (seme fisso) tra gli stessi candidati, con lo stesso numero di satelliti per periodo e
gli stessi costi di cambio.

Metodo (versione SEMPLIFICATA del 13.2, solo satelliti; il core resta fisso):
- ammissione con i soli trade CHIUSI fino alla data: rendimento netto positivo, profit factor > 1
  (senza perdite e con profitto positivo vale > 1), almeno validation.min_trades × (mesi di storia /
  mesi della finestra di selezione) trade;
- selezione sequenziale con le regole del 13.2 (miglioramento minimo, un solo satellite per ticker,
  correlazione massima, numero massimo di satelliti) sui profitti giornalieri fino alla data.

Perché non c'è informazione futura: il profitto del giorno t di ogni candidato dipende solo dai dati
fino a t (lo garantisce il collaudo 11.3) e la scelta usa SOLO i profitti fino alla data; lo dimostra
il test del «veleno».

Approssimazioni DICHIARATE: i profitti giornalieri vengono da backtest indipendenti di ciascun
candidato, non da un conto unico; i cambi a metà trade non sono simulati (il profitto di un satellite
entra o esce dal conto dal giorno dopo la data di scelta); ogni posto (slot) che cambia occupante paga
un'andata e ritorno, 2 × costs.cost_per_side_pct / 100, sulla quota dello slot (allocation.sleeves_pct /
max_sleeves del conto alla data): approssimazione conservativa. È un test del METODO, non una stima del
rendimento.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from tsystem.backtest.metrics import calcolabile, return_over_drawdown

COLONNA_PROFITTO = "profitto_netto"


def rebalance_dates(index: pd.DatetimeIndex, cfg: dict[str, Any]) -> list[pd.Timestamp]:
    """Ultimo giorno di borsa di ogni periodo di interval_months, dopo min_history_months dall'inizio."""
    rs = cfg["settings"]["reselect"]
    inizio = index[0] + pd.DateOffset(months=int(rs["min_history_months"]))
    date, confine = [], inizio
    while confine <= index[-1]:
        prima = index[index <= confine]
        if len(prima) and prima[-1] >= inizio - pd.Timedelta(days=7) and prima[-1] < index[-1]:
            if not date or prima[-1] > date[-1]:
                date.append(prima[-1])
        confine = confine + pd.DateOffset(months=int(rs["interval_months"]))
    return date


def _rdd(pnl: pd.Series, capitale: float, ppy: int) -> float:
    equity = capitale + pnl.cumsum()
    if (equity <= 0).any():
        return math.nan
    v = return_over_drawdown(equity, ppy, capitale)
    return float(v) if calcolabile(v) else math.nan


def _ammesso(trades: pd.DataFrame, data: pd.Timestamp, minimo: float) -> bool:
    # i trade «fine test» hanno come uscita l'ultimo giorno, sempre dopo ogni data di scelta: non entrano
    chiusi = trades[pd.to_datetime(trades["data_uscita"]) <= data]
    if len(chiusi) < minimo or len(chiusi) == 0:
        return False
    p = chiusi[COLONNA_PROFITTO].astype(float)
    perdite = -p[p < 0].sum()
    pf_ok = (p[p > 0].sum() / perdite > 1) if perdite > 0 else p.sum() > 0
    return bool(p.sum() > 0 and pf_ok)


def select_at(data: pd.Timestamp, pnl: pd.DataFrame, trades: dict[str, pd.DataFrame], tickers: dict[str, str],
              core_pnl: pd.Series, cfg: dict[str, Any], capitale: float, inizio: pd.Timestamp,
              ha_core: bool) -> list[str]:
    """La scelta alla data, con i SOLI dati fino alla data."""
    s = cfg["settings"]
    mesi = (data - inizio).days / 30.4375
    mesi_finestra = max(1e-9, (pd.Timestamp(s["windows"]["selection_end"]) -
                               pd.Timestamp(s["windows"]["selection_start"])).days / 30.4375)
    minimo = float(s["validation"]["min_trades"]) * mesi / mesi_finestra
    ppy = int(s["metrics"]["periods_per_year"])
    passato = pnl.loc[:data]
    base = core_pnl.loc[:data]
    candidati = [c for c in pnl.columns if _ammesso(trades[c], data, minimo)]
    scelti: list[str] = []
    rdd_base = _rdd(base, capitale, ppy) if ha_core else math.nan
    soglia, corr_max = float(s["selection"]["min_improvement_pct"]), float(s["selection"]["max_sleeve_corr"])
    while len(scelti) < int(s["allocation"]["max_sleeves"]):
        presi = {tickers[x] for x in scelti}
        migliori = []
        for c in candidati:
            if c in scelti or tickers[c] in presi:
                continue
            a = passato[c]
            corr = [float(a.corr(passato[x])) for x in scelti if a.std() > 0 and passato[x].std() > 0]
            if corr and max(corr) > corr_max:
                continue
            rdd = _rdd(base + passato[scelti + [c]].sum(axis=1), capitale, ppy)
            if math.isnan(rdd):
                continue
            if not ha_core and not scelti:
                ok = rdd > 0              # conto vuoto: il primo migliora per definizione (metriche assolute)
            else:
                ok = (not math.isnan(rdd_base) and rdd_base > 0 and (rdd - rdd_base) / abs(rdd_base) * 100 >= soglia)
            if ok:
                migliori.append((rdd, c))
        if not migliori:
            break
        rdd_base, scelto = max(migliori)
        scelti.append(scelto)
    return scelti


def _conto(scelte: dict[pd.Timestamp, list[str]], pnl: pd.DataFrame, core_pnl: pd.Series,
           cfg: dict[str, Any], capitale: float) -> tuple[pd.Series, int]:
    """Profitto giornaliero del conto ri-selezionato dal giorno dopo la prima data; numero di cambi di slot."""
    s = cfg["settings"]
    quota_slot = float(s["allocation"]["sleeves_pct"]) / 100 / int(s["allocation"]["max_sleeves"])
    andata_ritorno = 2 * float(s["costs"]["cost_per_side_pct"]) / 100
    date = sorted(scelte)
    totale = pd.Series(0.0, index=pnl.index[pnl.index > date[0]])
    precedenti: list[str] = []
    cambi = 0
    equity = capitale + core_pnl.loc[:date[0]].sum()   # equity approssimata alla prima data (solo core)
    for i, d in enumerate(date):
        fine = date[i + 1] if i + 1 < len(date) else pnl.index[-1]
        periodo = (pnl.index > d) & (pnl.index <= fine)
        scelta = scelte[d]
        n = max(len(set(scelta) - set(precedenti)), len(set(precedenti) - set(scelta)))
        cambi += n
        quotidiano = core_pnl[periodo] + (pnl.loc[periodo, scelta].sum(axis=1) if scelta else 0.0)
        if n and periodo.any():
            primo = pnl.index[periodo][0]
            quotidiano.loc[primo] -= n * quota_slot * equity * andata_ritorno
        totale.loc[quotidiano.index] = quotidiano
        equity += float(quotidiano.sum())
        precedenti = scelta
    return totale, cambi


def reselect_from_pnl(pnl: pd.DataFrame, trades: dict[str, pd.DataFrame], tickers: dict[str, str],
                      cfg: dict[str, Any], core_pnl: pd.Series | None = None, fixed: list[str] | None = None,
                      capitale: float | None = None) -> dict[str, Any]:
    """Il test sul solo profitto giornaliero dei candidati (funzione pura, senza leggere file)."""
    s, rs = cfg["settings"], cfg["settings"]["reselect"]
    capitale = float(capitale if capitale is not None else s["account"]["starting_capital"])
    ppy = int(s["metrics"]["periods_per_year"])
    ha_core = core_pnl is not None
    core = (core_pnl if ha_core else pd.Series(0.0, index=pnl.index)).reindex(pnl.index).fillna(0.0)
    date = rebalance_dates(pnl.index, cfg)
    if not date:
        return {"esito": "non valutabile", "motivo": "storia troppo corta per almeno una ri-selezione",
                "selezioni": pd.DataFrame(), "percentile": math.nan}
    scelte = {d: select_at(d, pnl, trades, tickers, core, cfg, capitale, pnl.index[0], ha_core) for d in date}
    conto, cambi = _conto(scelte, pnl, core, cfg, capitale)
    rdd_metodo = _rdd(conto, capitale, ppy)
    rng = np.random.default_rng(int(rs["seed"]))
    candidati = list(pnl.columns)
    casuali = []
    for _ in range(int(rs["random_draws"])):
        sc = {}
        for d in date:
            ordine = list(rng.permutation(candidati))
            scelta, presi = [], set()
            for c in ordine:
                if len(scelta) == len(scelte[d]):
                    break
                if tickers[c] not in presi:
                    scelta.append(c)
                    presi.add(tickers[c])
            sc[d] = scelta
        casuali.append(_rdd(_conto(sc, pnl, core, cfg, capitale)[0], capitale, ppy))
    casuali_arr = np.array(casuali, dtype=float)
    validi = casuali_arr[~np.isnan(casuali_arr)]
    percentile = float((validi < rdd_metodo).mean() * 100) if len(validi) and not math.isnan(rdd_metodo) else math.nan
    periodo = conto.index
    fisso = None
    if fixed:
        fisso = _rdd(core.loc[periodo] + pnl.loc[periodo, fixed].sum(axis=1), capitale, ppy)
    solo_core = _rdd(core.loc[periodo], capitale, ppy) if ha_core else math.nan
    soglia = float(rs["min_beat_random_pct"])
    if math.isnan(percentile):
        esito, motivo = "non valutabile", "rendimento/drawdown del metodo o delle scelte casuali non calcolabile"
    elif percentile >= soglia:
        esito, motivo = "superato", f"il metodo batte il {percentile:.1f}% delle scelte casuali (soglia {soglia:.0f}%)"
    else:
        esito, motivo = "non superato", (f"il metodo batte solo il {percentile:.1f}% delle scelte casuali (soglia "
                                         f"{soglia:.0f}%): la scelta dei satelliti non è più informativa del caso")
    selezioni = pd.DataFrame([{"data": d, "scelti": ", ".join(v) or "(nessuno)", "n": len(v)} for d, v in scelte.items()])
    return {"esito": esito, "motivo": motivo, "percentile": percentile, "rdd_metodo": rdd_metodo,
            "rdd_casuali": casuali_arr, "rdd_fisso": fisso, "rdd_solo_core": solo_core, "cambi": cambi,
            "periodi_senza_satelliti": int((selezioni["n"] == 0).sum()), "selezioni": selezioni,
            "equity_metodo": capitale + conto.cumsum(), "scelte": scelte}


def reselect_test(cfg: dict[str, Any], data: dict[str, pd.DataFrame], cards: list[dict[str, Any]] | None = None,
                  fixed: list[str] | None = None, signal_functions=None, radice=None, log: bool = True) -> dict[str, Any]:
    """Esegue UNA volta il backtest di ogni candidato sulla finestra di selezione e poi il test del metodo."""
    from tsystem.backtest.collaudo import require_validated_backtester
    from tsystem.backtest.satellite_search import core_component, work_cards
    from tsystem.backtest.validation import strategy_backtest
    from tsystem.learning.experiment_log import log_experiment
    require_validated_backtester(radice)
    cards = work_cards(cfg) if cards is None else cards
    if len(cards) < 2:
        return {"esito": "non valutabile", "motivo": f"servono almeno 2 candidati con ticker compilati, trovati {len(cards)}",
                "selezioni": pd.DataFrame(), "percentile": math.nan}
    risultati = {c["id"]: strategy_backtest(c, cfg, data, signal_functions=signal_functions) for c in cards}
    pnl = pd.DataFrame({k: r.pnl_by_component.iloc[:, 0] for k, r in risultati.items()}).fillna(0.0)
    trades = {k: r.trades for k, r in risultati.items()}
    core = core_component(cfg, data)
    core_pnl = None
    if core is not None:
        from tsystem.backtest.engine import run_backtest
        rc = run_backtest([core], {t: data[t] for t in core.weights.columns}, cfg, start=pnl.index[0], end=pnl.index[-1])
        core_pnl = rc.pnl_by_component["core"]
    out = reselect_from_pnl(pnl, trades, {c["id"]: c["ticker"] for c in cards}, cfg, core_pnl, fixed)
    if log:
        log_experiment(cfg, "metodo:riselezione", "selezione", f"{len(cards)} candidati", out["esito"],
                       out["motivo"][:200], radice=radice)
    return out
