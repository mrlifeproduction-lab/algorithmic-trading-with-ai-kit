"""Controllo qualità dei dati giornalieri (prompt 5.2).

Livelli: BLOCCO (ticker non utilizzabile), AVVISO (da guardare), INFO.
Le soglie vengono da settings.yaml, sezione data_quality.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

import pandas as pd

COLONNE = ["open", "high", "low", "close", "volume"]
# Variazioni tipiche di uno split non aggiustato (in %): 2:1, 3:1, 1:2, 1:3.
VARIAZIONI_SPLIT = [-50.0, -66.67, 100.0, 200.0]
TOLLERANZA_SPLIT = 5.0


@dataclass
class Segnalazione:
    """Una segnalazione del controllo qualità."""

    livello: str
    codice: str
    ticker: str
    dettaglio: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def validate_history(df: pd.DataFrame, ticker: str, cfg: dict[str, Any], oggi: date | None = None) -> list[Segnalazione]:
    """Controlla una serie pulita e restituisce l'elenco delle segnalazioni."""
    q = cfg["settings"]["data_quality"]
    oggi = oggi or date.today()
    out: list[Segnalazione] = []

    def add(livello: str, codice: str, dettaglio: str) -> None:
        out.append(Segnalazione(livello, codice, ticker, dettaglio))

    mancanti = [c for c in COLONNE if c not in df.columns]
    if mancanti:
        add("BLOCCO", "colonne_mancanti", f"Mancano le colonne: {', '.join(mancanti)}.")
        return out
    if df.empty:
        add("BLOCCO", "serie_vuota", "La serie non contiene righe.")
        return out

    add("INFO", "righe", f"{len(df)} barre dal {df.index[0].date()} al {df.index[-1].date()}.")
    nan = int(df[COLONNE].isna().sum().sum())
    add("INFO", "mancanti", f"Valori mancanti residui: {nan}.")

    if df.index.duplicated().any():
        add("BLOCCO", "date_duplicate", "Ci sono date duplicate dopo la pulizia.")
    if not df.index.is_monotonic_increasing:
        add("BLOCCO", "date_non_ordinate", "Le date non sono in ordine crescente.")

    prezzi = df[["open", "high", "low", "close"]]
    non_positivi = (prezzi <= 0).any(axis=1)
    if non_positivi.any():
        add("BLOCCO", "prezzi_non_positivi", f"{int(non_positivi.sum())} barre con prezzi zero o negativi "
            f"(prima: {non_positivi[non_positivi].index[0].date()}).")
    hl = df["high"] < df["low"]
    if hl.any():
        add("BLOCCO", "high_minore_low", f"{int(hl.sum())} barre con massimo inferiore al minimo "
            f"(prima: {hl[hl].index[0].date()}).")
    # piccola tolleranza per gli arrotondamenti dei prezzi aggiustati
    tol = 1e-6 * df["close"].abs()
    fuori = ((df["open"] < df["low"] - tol) | (df["open"] > df["high"] + tol)
             | (df["close"] < df["low"] - tol) | (df["close"] > df["high"] + tol))
    if fuori.any():
        add("BLOCCO", "fuori_intervallo", f"{int(fuori.sum())} barre con apertura o chiusura fuori da [minimo, massimo] "
            f"(prima: {fuori[fuori].index[0].date()}).")

    salti = df.index.to_series().diff().dt.days
    grandi = salti[salti > q["max_gap_calendar_days"]]
    for d, giorni in grandi.items():
        add("AVVISO", "salto_calendario", f"{int(giorni)} giorni di calendario senza barre prima del {d.date()}.")

    variazioni = df["close"].pct_change() * 100
    forti = variazioni[variazioni.abs() > q["max_daily_move_pct"]]
    for d, v in forti.items():
        testo = f"Variazione di {v:+.1f}% il {d.date()}."
        if any(abs(v - s) <= TOLLERANZA_SPLIT for s in VARIAZIONI_SPLIT):
            testo += " Possibile split non aggiustato o evento reale: controlla."
        add("AVVISO", "variazione_forte", testo)

    zero = float((df["volume"] == 0).mean() * 100)
    if zero > q["max_zero_volume_pct"]:
        add("AVVISO", "volume_zero", f"{zero:.1f}% dei giorni ha volume zero.")
    if len(df) < q["min_rows"]:
        add("AVVISO", "storico_corto", f"Solo {len(df)} barre (minimo consigliato {q['min_rows']}).")
    eta = (oggi - df.index[-1].date()).days
    if eta > q["max_staleness_days"]:
        add("AVVISO", "dati_vecchi", f"L'ultima barra ha {eta} giorni di calendario.")
    return out


def count_levels(segnalazioni: list[Segnalazione]) -> dict[str, int]:
    """Conta le segnalazioni per livello."""
    conteggio = {"INFO": 0, "AVVISO": 0, "BLOCCO": 0}
    for s in segnalazioni:
        conteggio[s.livello] += 1
    return conteggio
