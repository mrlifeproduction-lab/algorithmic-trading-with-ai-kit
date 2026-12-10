"""Indicatori tecnici (prompt 6.1; esteso nel prompt 9.1).

Funzioni pure. Tutte usano solo dati fino al giorno t, tranne forward_return,
che guarda AVANTI per costruzione e lo dichiara nel nome: serve solo a studiare,
mai come segnale. Le prime righe senza dati sufficienti restano mancanti.
"""
from __future__ import annotations

import pandas as pd


def sma(serie: pd.Series, n: int) -> pd.Series:
    """Media mobile semplice delle ultime n osservazioni (oggi compreso)."""
    return serie.rolling(n, min_periods=n).mean()


def rolling_vol(rendimenti: pd.Series, n: int) -> pd.Series:
    """Volatilità: deviazione standard mobile degli ultimi n rendimenti giornalieri."""
    return rendimenti.rolling(n, min_periods=n).std()


def is_new_high(serie: pd.Series, n: int) -> pd.Series:
    """Vero se la chiusura di oggi è il massimo delle ultime n chiusure (oggi compreso).

    Restituisce valori booleani con «mancante» nelle prime n-1 righe.
    """
    massimo = serie.rolling(n, min_periods=n).max()
    risultato = (serie >= massimo).astype("boolean")
    return risultato.mask(massimo.isna())


def forward_return(serie: pd.Series, h: int) -> pd.Series:
    """RISULTATO FUTURO: chiusura tra h sedute / chiusura di oggi - 1.

    Usa informazioni successive al giorno t: solo per studi descrittivi, MAI come segnale.
    """
    return serie.shift(-h) / serie - 1
