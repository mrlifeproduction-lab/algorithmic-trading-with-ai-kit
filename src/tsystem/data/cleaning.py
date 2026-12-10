"""Pulizia dei dati giornalieri (prompt 5.2).

Principio: i dati non si «aggiustano» di nascosto. Ogni intervento finisce nel registro.
Non si riempiono buchi, non si correggono outlier, non si toccano i volumi.
"""
from __future__ import annotations

import pandas as pd

COLONNE = ["open", "high", "low", "close", "volume"]
PREZZI = ["open", "high", "low", "close"]


def clean_history(df_grezzo: pd.DataFrame, ticker: str) -> tuple[pd.DataFrame, list[str]]:
    """Restituisce (tabella pulita, registro degli interventi in italiano)."""
    registro: list[str] = []
    df = df_grezzo.copy()

    nuovi = {c: str(c).strip().lower() for c in df.columns}
    if any(k != v for k, v in nuovi.items()):
        registro.append("colonne rinominate in minuscolo")
    df = df.rename(columns=nuovi)
    presenti = [c for c in COLONNE if c in df.columns]
    df = df[presenti]

    indice = pd.to_datetime(df.index)
    if indice.tz is not None:
        indice = indice.tz_localize(None)
        registro.append("fuso orario rimosso dalle date")
    df.index = indice.normalize().astype("datetime64[ns]")
    df.index.name = "date"

    for col in presenti:
        prima = df[col].isna().sum()
        df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
        nuovi_nan = int(df[col].isna().sum() - prima)
        if nuovi_nan:
            registro.append(f"{nuovi_nan} valori non numerici in «{col}» resi mancanti")

    if not df.index.is_monotonic_increasing:
        df = df.sort_index(kind="stable")
        registro.append("righe ordinate per data")

    doppie = df.index[df.index.duplicated(keep="last")]
    if len(doppie):
        date = ", ".join(sorted({d.date().isoformat() for d in doppie}))
        df = df[~df.index.duplicated(keep="last")]
        registro.append(f"{len(doppie)} righe duplicate rimosse (tenuta l'ultima): {date}")

    prezzi = [c for c in PREZZI if c in df.columns]
    if prezzi:
        vuote = df[prezzi].isna().all(axis=1)
        if vuote.any():
            registro.append(f"{int(vuote.sum())} righe senza alcun prezzo rimosse")
            df = df[~vuote]
    return df, registro


def read_raw(percorso) -> pd.DataFrame:
    """Legge un CSV di data/raw così com'è (prima colonna = date), senza pulirlo."""
    from pathlib import Path

    percorso = Path(percorso)
    if not percorso.exists():
        raise FileNotFoundError(f"File di dati grezzi non trovato: {percorso}")
    return pd.read_csv(percorso, index_col=0, parse_dates=True)
