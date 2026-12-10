"""Dimensionamento delle posizioni (prompt 10.1): dai segnali ai pesi, dai pesi alle azioni.

Un «peso» è la quota del valore del conto investita in un ticker (0,10 = 10%).
Regole: nessuna leva (somma dei pesi <= 1, il resto è liquidità); quote separate per core e
satelliti; nei giorni volatili i satelliti si riducono di regimes.volatile_size_factor;
nessun satellite senza stop.

NOTA DI COERENZA: target_weights serve al dimensionamento e agli esempi didattici. La FONTE
UNICA dei pesi usata da backtest e sistema operativo sarà portfolio/allocation.assemble_components
seguita da risk/limits.apply_limits (prompt 13.3 e 15.1): non usare target_weights al loro posto.

ESEMPIO DIDATTICO (numeri inventati, non una raccomandazione). Conto 10.000; satelliti 30%,
massimo 3 satelliti; stop 5%; perdita massima per operazione 0,5%.
- Giorno calmo: peso = 0,30 / 3 × 1 × 1,0 = 0,10; tetto = 0,5 / 5 = 0,10 → peso 0,10 → 1.000.
  Con prezzo 95: azioni = parte intera di 1.000 / 95 = 10 → valore 950.
- Giorno volatile (fattore 0,5): peso = 0,10 × 0,5 = 0,05 → 500 → 5 azioni a 95 → valore 475.
Se lo stop fosse 10%, il tetto sarebbe 0,5 / 10 = 0,05: anche nel giorno calmo il peso sarebbe 0,05.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd

AVVISO_PICCOLA = "posizione troppo piccola per questo conto: non viene aperta"


def _mancante(x: Any) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def core_params(cfg: dict[str, Any]) -> dict[str, Any]:
    """Scheda del core da strategies.yaml (engine e safe al primo livello, come nel prompt 8.1)."""
    core = (cfg.get("strategies") or {}).get("core") or {}
    return {**(core.get("params") or {}), **{k: v for k, v in core.items() if k != "params"}}


def core_weight(core_target_row: pd.Series | dict[str, Any], cfg: dict[str, Any],
                size_factor: float | None = None) -> dict[str, float]:
    """Peso del core per una data: {ticker: allocation.core_pct / 100} sul motore o sul rifugio.

    core_target_row ha «target» ("engine" o "safe") e «valid». Se il target non è valido
    (riscaldamento) il core resta in liquidità: nel dubbio non si opera.
    I ticker vengono dalla scheda del core (engine e safe).
    """
    params = core_params(cfg)
    if not bool(core_target_row.get("valid", False)):
        return {}
    target = core_target_row.get("target")
    if target not in ("engine", "safe"):
        raise ValueError(f"Target del core sconosciuto: {target!r} (attesi 'engine' o 'safe').")
    ticker = params.get(target)
    if not ticker:
        raise ValueError(f"La scheda del core non indica il ticker '{target}' (si sceglie nel prompt 13.1).")
    peso = float(cfg["settings"]["allocation"]["core_pct"]) / 100
    if cfg["settings"]["sizing"]["vol_factor_on_core"]:
        if _mancante(size_factor):
            return {}
        peso *= float(size_factor)
    return {str(ticker).upper(): peso}


def sleeve_weight(signal: float, size_factor: float, stop_pct: float | None, cfg: dict[str, Any]) -> float:
    """Peso di un satellite = (sleeves_pct/100) / max_sleeves × segnale × fattore di volatilità.

    Tetto per perdita massima: peso <= max_risk_per_trade_pct / stop_pct (entrambi in %).
    Esempio: 0,5 / 5 = 0,10, cioè con uno stop del 5% non si supera il 10% del conto.
    Stop mancante o zero → errore: nessun satellite senza stop.
    Fattore di volatilità mancante (regime non ancora noto) → peso 0: nel dubbio non si opera.
    """
    if _mancante(stop_pct) or float(stop_pct) <= 0:
        raise ValueError("Stop mancante o pari a zero: nessun satellite può operare senza stop (stop_pct).")
    if _mancante(signal) or _mancante(size_factor):
        return 0.0
    alloc = cfg["settings"]["allocation"]
    base = (float(alloc["sleeves_pct"]) / 100) / int(alloc["max_sleeves"])
    peso = base * float(signal) * float(size_factor)
    tetto = float(cfg["risk"]["max_risk_per_trade_pct"]) / float(stop_pct)
    return max(0.0, min(peso, tetto))


def target_weights(core_target: pd.DataFrame | None,
                   sleeve_signals: dict[str, dict[str, pd.DataFrame | pd.Series]],
                   regimes: dict[str, pd.DataFrame],
                   cfg: dict[str, Any]) -> dict[str, Any]:
    """Pesi per ogni data, separati per componente e aggregati per ticker.

    sleeve_signals: {id satellite: {ticker: DataFrame con colonna «signal» (o Series)}}.
    regimes: {ticker: tabella di regime_table con colonna «size_factor»}.
    Ogni riga usa solo i valori di quella stessa data: nessuna informazione futura.
    Se un satellite ha più ticker, la sua quota si divide in parti uguali tra i ticker
    dichiarati (così i satelliti restano dentro allocation.sleeves_pct).

    Restituisce {"core": DataFrame date×ticker, "sleeves": {id: DataFrame date×ticker},
    "aggregate": DataFrame date×ticker, "messaggi": [testi]}.
    """
    messaggi: list[str] = []
    schede = {s["id"]: s for s in (cfg.get("strategies") or {}).get("sleeves") or []}
    date = pd.DatetimeIndex([])
    if core_target is not None:
        date = date.union(core_target.index)
    for per_ticker in sleeve_signals.values():
        for serie in per_ticker.values():
            date = date.union(serie.index)

    def fattore(ticker: str, giorno: pd.Timestamp) -> float | None:
        tab = regimes.get(ticker)
        if tab is None or giorno not in tab.index:
            return None
        v = tab.at[giorno, "size_factor"]
        return None if pd.isna(v) else float(v)

    # Core
    righe_core: dict[pd.Timestamp, dict[str, float]] = {}
    if core_target is not None:
        params = core_params(cfg)
        for giorno, riga in core_target.iterrows():
            tic = params.get(riga.get("target"), "")
            righe_core[giorno] = core_weight(riga, cfg, fattore(str(tic).upper(), giorno))
    colonne_core: list[str] = []
    if core_target is not None:
        colonne_core = [str(params[k]).upper() for k in ("engine", "safe") if params.get(k)]
    # colonne fisse (motore e rifugio sempre presenti): l'output non dipende da quali date esistono
    core = (pd.DataFrame.from_dict(righe_core, orient="index")
            .reindex(index=date, columns=colonne_core).fillna(0.0))

    # Satelliti
    sleeves: dict[str, pd.DataFrame] = {}
    for ident, per_ticker in sleeve_signals.items():
        stop = (schede.get(ident) or {}).get("stop_pct")
        quota = 1 / max(1, len(per_ticker))
        colonne = {}
        for ticker, serie in per_ticker.items():
            segnale = serie["signal"] if isinstance(serie, pd.DataFrame) else serie
            colonne[ticker.upper()] = pd.Series(
                [sleeve_weight(segnale.get(g, math.nan) if g in segnale.index else math.nan,
                               fattore(ticker.upper(), g), stop, cfg) * quota for g in date], index=date)
        sleeves[ident] = pd.DataFrame(colonne, index=date).fillna(0.0)

    componenti = [core, *sleeves.values()]
    ticker_tutti = sorted({c for comp in componenti for c in comp.columns})
    componenti = [c.reindex(columns=ticker_tutti, fill_value=0.0) for c in componenti]
    if not ticker_tutti or len(date) == 0:
        vuoto = pd.DataFrame(index=date)
        return {"core": vuoto, "sleeves": {k: vuoto for k in sleeves}, "aggregate": vuoto, "messaggi": messaggi}

    # Ticker condivisi: i pesi si sommano
    presenti = sum((c > 0).astype(int) for c in componenti)
    for ticker in ticker_tutti:
        n = int((presenti[ticker] > 1).sum())
        if n:
            messaggi.append(f"{ticker}: presente in più componenti in {n} date; i pesi si sommano.")

    # Tetto per ticker: riduce in proporzione le componenti di quel ticker
    tetto = float(cfg["risk"]["max_ticker_pct"]) / 100
    aggregato = sum(componenti)
    riduzione_t = (tetto / aggregato.where(aggregato > tetto)).fillna(1.0)
    if (riduzione_t < 1).any().any():
        n = int((riduzione_t < 1).any(axis=1).sum())
        messaggi.append(f"Tetto per ticker ({tetto:.0%}) applicato in {n} date.")
    componenti = [c * riduzione_t for c in componenti]

    # Nessuna leva: somma complessiva <= 1
    totale = sum(componenti).sum(axis=1)
    riduzione = (1 / totale.where(totale > 1)).fillna(1.0)
    if (riduzione < 1).any():
        messaggi.append(f"Somma dei pesi oltre 1 in {int((riduzione < 1).sum())} date: ridotto tutto in proporzione.")
    componenti = [c.mul(riduzione, axis=0) for c in componenti]

    core_f, *sleeves_f = componenti
    return {"core": core_f, "sleeves": dict(zip(sleeves.keys(), sleeves_f)),
            "aggregate": sum(componenti), "messaggi": messaggi}


def to_shares(weights: dict[str, float] | pd.Series, prices: dict[str, float] | pd.Series,
              equity: float, cfg: dict[str, Any]) -> pd.DataFrame:
    """Azioni INTERE = parte intera di (peso × equity / prezzo). Gli ordini non si arrotondano per eccesso.

    Restituisce una riga per ticker (peso, prezzo, azioni, valore, avviso); la liquidità
    residua è in `attrs["liquidita"]`.
    """
    if equity is None or float(equity) <= 0:
        raise ValueError("Il valore del conto (equity) deve essere positivo.")
    minimo = float(cfg["settings"]["sizing"]["min_order_value"])
    righe = []
    for ticker, peso in dict(weights).items():
        peso = float(peso)
        if peso < 0:
            raise ValueError(f"{ticker}: peso negativo ({peso}); il sistema non apre posizioni corte.")
        if peso == 0:
            continue
        prezzo = dict(prices).get(ticker)
        if _mancante(prezzo) or float(prezzo) <= 0:
            raise ValueError(f"{ticker}: prezzo mancante o non valido; nel dubbio non si calcolano azioni.")
        azioni = math.floor(peso * float(equity) / float(prezzo))
        valore = azioni * float(prezzo)
        avviso = ""
        if azioni == 0 or valore < minimo:
            avviso, azioni, valore = AVVISO_PICCOLA, 0, 0.0
        righe.append({"ticker": ticker, "peso": peso, "prezzo": float(prezzo), "azioni": azioni,
                      "valore": valore, "avviso": avviso})
    tabella = pd.DataFrame(righe, columns=["ticker", "peso", "prezzo", "azioni", "valore", "avviso"])
    tabella.attrs["liquidita"] = float(equity) - float(tabella["valore"].sum())
    return tabella
