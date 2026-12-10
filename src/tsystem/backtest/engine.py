"""Il backtester (prompt 11.1): simula giorno per giorno un conto che segue i pesi delle strategie.

Regole non negoziabili:
- la decisione presa alla CHIUSURA del giorno t si esegue all'APERTURA del giorno t+1;
- ogni esecuzione paga trade_cost (commissioni + slippage, parametro di esempio);
- nessuna leva: gli acquisti non superano la liquidità disponibile;
- il motore non calcola segnali: riceve i pesi TARGET già decisi (portfolio/sizing.py);
- il motore non legge file e non conosce la finestra bloccata: usa solo i dati che riceve.

Scelte del sistema di base (decisione D29 del libro):
- conto unico con liquidità condivisa tra i componenti (core e ciascun satellite);
- una posizione aperta non si ridimensiona finché non esce (il peso si fissa all'entrata);
- dopo uno stop non si rientra finché il peso target di quel componente e ticker non torna a 0;
- il conto parte senza posizioni il primo giorno: le decisioni prese prima dell'inizio del
  periodo simulato non vengono eseguite (il primo ordine possibile è all'apertura del secondo giorno);
- un peso target mancante (NaN) vale 0: nel dubbio non si è in posizione.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from tsystem.backtest.costs import trade_cost


@dataclass
class Component:
    """Un componente del conto: pesi target (data × ticker) decisi alla chiusura e stop in %.

    stop_pct è None per il core, che non ha stop (lo governa l'interruttore di trend).
    """
    id: str
    weights: pd.DataFrame
    stop_pct: float | None = None


@dataclass
class BacktestResult:
    """Risultato della simulazione."""
    equity: pd.Series
    cash: pd.Series
    trades: pd.DataFrame
    positions: pd.DataFrame
    pnl_by_component: pd.DataFrame
    pending_orders: list[dict[str, Any]]
    initial_capital: float
    total_costs: float
    messages: list[str] = field(default_factory=list)


COLONNE_TRADE = ["data_entrata", "data_uscita", "componente", "ticker", "azioni", "prezzo_entrata",
                 "prezzo_uscita", "costi", "motivo_uscita", "rend_netto_pct", "rend_conto_pct",
                 "profitto_netto", "note"]


@dataclass
class _Posizione:
    azioni: float
    prezzo: float
    data: pd.Timestamp
    costo_entrata: float
    equity_prima: float
    note: str = ""


def _calendario(prices: dict[str, pd.DataFrame], tickers: list[str], start: Any, end: Any,
                messaggi: list[str]) -> pd.DatetimeIndex:
    mancanti = [t for t in tickers if t not in prices]
    if mancanti:
        raise ValueError(f"Prezzi mancanti per: {', '.join(mancanti)}.")
    for t in tickers:
        assenti = [c for c in ("open", "high", "low", "close") if c not in prices[t].columns]
        if assenti:
            raise ValueError(f"{t}: mancano le colonne {', '.join(assenti)}.")
    date = None
    for t in tickers:
        indice = prices[t].index
        date = indice if date is None else date.intersection(indice)
    if date is None:
        return pd.DatetimeIndex([])
    if any(len(prices[t].index) != len(date) for t in tickers):
        messaggi.append(f"Calendari diversi tra i ticker: uso le {len(date)} date comuni.")
    date = date.sort_values()
    if start is not None:
        date = date[date >= pd.Timestamp(start)]
    if end is not None:
        date = date[date <= pd.Timestamp(end)]
    return date


def run_backtest(components: list[Component], prices: dict[str, pd.DataFrame], cfg: dict[str, Any],
                 start: Any = None, end: Any = None, cost_multiplier: float = 1.0,
                 whole_shares: bool | None = None, initial_capital: float | None = None) -> BacktestResult:
    """Esegue la simulazione. Vedi la docstring del modulo per le regole."""
    messaggi: list[str] = []
    ids = [c.id for c in components]
    if len(set(ids)) != len(ids):
        raise ValueError("Identificativi dei componenti duplicati.")
    for c in components:
        if c.stop_pct is not None and not (isinstance(c.stop_pct, (int, float)) and c.stop_pct > 0):
            raise ValueError(f"{c.id}: stop_pct deve essere un numero positivo oppure None.")
    intere = cfg["settings"]["backtest"]["whole_shares"] if whole_shares is None else whole_shares
    capitale = float(cfg["settings"]["account"]["starting_capital"] if initial_capital is None else initial_capital)
    if capitale <= 0:
        raise ValueError("Il capitale iniziale deve essere positivo.")
    tickers = sorted({str(t) for c in components for t in c.weights.columns})
    date = _calendario(prices, tickers, start, end, messaggi)
    if len(date) == 0:
        raise ValueError("Nessuna data da simulare nel periodo richiesto.")
    pesi = {c.id: c.weights.reindex(index=date).fillna(0.0) for c in components}
    apertura = {t: prices[t]["open"].reindex(date) for t in tickers}
    massimo = {t: prices[t]["high"].reindex(date) for t in tickers}
    minimo = {t: prices[t]["low"].reindex(date) for t in tickers}
    chiusura = {t: prices[t]["close"].reindex(date) for t in tickers}
    for t in tickers:
        for nome, serie in (("open", apertura[t]), ("low", minimo[t]), ("close", chiusura[t])):
            if serie.isna().any() or (serie <= 0).any():
                raise ValueError(f"{t}: prezzi {nome} mancanti o non positivi nel periodo simulato.")
        _ = massimo[t]

    liquidita = capitale
    posizioni: dict[tuple[str, str], _Posizione] = {}
    bloccati: set[tuple[str, str]] = set()
    trade: list[dict[str, Any]] = []
    costi_totali = 0.0
    equity_prec = capitale
    valore_comp_prec = {c.id: 0.0 for c in components}
    serie_equity, serie_liquidita, righe_pos, righe_pnl = [], [], [], []

    def chiudi(chiave: tuple[str, str], giorno: pd.Timestamp, prezzo: float, motivo: str) -> None:
        nonlocal liquidita, costi_totali
        pos = posizioni.pop(chiave)
        costo = trade_cost(pos.azioni * prezzo, cfg, cost_multiplier)
        liquidita += pos.azioni * prezzo - costo
        costi_totali += costo
        flussi[chiave[0]] += pos.azioni * prezzo - costo
        _registra(chiave, pos, giorno, prezzo, pos.costo_entrata + costo, motivo)

    def _registra(chiave, pos, giorno, prezzo, costi, motivo) -> None:
        investito = pos.azioni * pos.prezzo
        profitto = pos.azioni * (prezzo - pos.prezzo) - costi
        trade.append({"data_entrata": pos.data, "data_uscita": giorno, "componente": chiave[0],
                      "ticker": chiave[1], "azioni": pos.azioni, "prezzo_entrata": pos.prezzo,
                      "prezzo_uscita": prezzo, "costi": costi, "motivo_uscita": motivo,
                      "rend_netto_pct": 100 * profitto / investito if investito > 0 else math.nan,
                      "rend_conto_pct": 100 * profitto / pos.equity_prima,
                      "profitto_netto": profitto, "note": pos.note})

    for i, giorno in enumerate(date):
        flussi = {c.id: 0.0 for c in components}
        if i > 0:
            ieri = date[i - 1]
            # a) ESECUZIONE ALL'APERTURA: prima le uscite, poi le entrate
            for c in components:
                for t in c.weights.columns:
                    chiave = (c.id, t)
                    target = float(pesi[c.id].at[ieri, t])
                    if target <= 0:
                        bloccati.discard(chiave)
                        if chiave in posizioni:
                            chiudi(chiave, giorno, float(apertura[t][giorno]), "segnale")
            for c in components:
                for t in sorted(c.weights.columns):
                    chiave = (c.id, t)
                    target = float(pesi[c.id].at[ieri, t])
                    if target <= 0 or chiave in posizioni or chiave in bloccati:
                        continue
                    prezzo = float(apertura[t][giorno])
                    desiderato = target * equity_prec / prezzo
                    azioni = math.floor(desiderato) if intere else desiderato
                    nota = ""
                    per_azione = prezzo * (1 + float(cfg["settings"]["costs"]["cost_per_side_pct"]) / 100
                                           * cost_multiplier)
                    if azioni * per_azione > liquidita + 1e-9:
                        massimo_az = liquidita / per_azione
                        azioni = math.floor(massimo_az) if intere else massimo_az
                        nota = "azioni ridotte: liquidità insufficiente"
                    if azioni <= 0:
                        continue
                    costo = trade_cost(azioni * prezzo, cfg, cost_multiplier)
                    liquidita -= azioni * prezzo + costo
                    costi_totali += costo
                    flussi[c.id] -= azioni * prezzo + costo
                    posizioni[chiave] = _Posizione(azioni, prezzo, giorno, costo, equity_prec, nota)
            # b) STOP INTRADAY (anche nel giorno di entrata)
            for c in components:
                if c.stop_pct is None:
                    continue
                for t in c.weights.columns:
                    chiave = (c.id, t)
                    if chiave not in posizioni:
                        continue
                    livello = posizioni[chiave].prezzo * (1 - c.stop_pct / 100)
                    aperto = float(apertura[t][giorno])
                    if posizioni[chiave].data != giorno and aperto <= livello:
                        chiudi(chiave, giorno, aperto, "stop")
                        bloccati.add(chiave)
                    elif float(minimo[t][giorno]) <= livello:
                        chiudi(chiave, giorno, livello, "stop")
                        bloccati.add(chiave)
        # c) VALUTAZIONE ALLA CHIUSURA
        valore_comp = {c.id: 0.0 for c in components}
        riga_pos = {}
        for (comp, t), pos in posizioni.items():
            valore_comp[comp] += pos.azioni * float(chiusura[t][giorno])
            riga_pos[f"{comp}:{t}"] = pos.azioni
        equity = liquidita + sum(valore_comp.values())
        righe_pnl.append({cid: valore_comp[cid] - valore_comp_prec[cid] + flussi[cid] for cid in valore_comp})
        valore_comp_prec = valore_comp
        serie_equity.append(equity)
        serie_liquidita.append(liquidita)
        righe_pos.append(riga_pos)
        equity_prec = equity

    ultimo = date[-1]
    for chiave, pos in list(posizioni.items()):
        _registra(chiave, pos, ultimo, float(chiusura[chiave[1]][ultimo]), pos.costo_entrata, "fine test")

    pendenti = []
    for c in components:
        for t in sorted(c.weights.columns):
            chiave = (c.id, t)
            target = float(pesi[c.id].at[ultimo, t])
            if target > 0 and chiave not in posizioni and chiave not in bloccati:
                pendenti.append({"componente": c.id, "ticker": t, "azione": "entrata", "peso": target,
                                 "decisa_il": ultimo})
            elif target <= 0 and chiave in posizioni:
                pendenti.append({"componente": c.id, "ticker": t, "azione": "uscita", "peso": 0.0,
                                 "decisa_il": ultimo})

    return BacktestResult(
        equity=pd.Series(serie_equity, index=date, name="equity"),
        cash=pd.Series(serie_liquidita, index=date, name="liquidita"),
        trades=pd.DataFrame(trade, columns=COLONNE_TRADE),
        positions=pd.DataFrame(righe_pos, index=date).fillna(0.0),
        pnl_by_component=pd.DataFrame(righe_pnl, index=date, columns=[c.id for c in components]),
        pending_orders=pendenti, initial_capital=capitale, total_costs=costi_totali, messages=messaggi)
