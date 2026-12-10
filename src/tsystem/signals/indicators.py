"""Indicatori tecnici (prompt 6.1; esteso nel prompt 9.1).

Funzioni pure. Tutte usano solo dati fino al giorno t, tranne forward_return,
che guarda AVANTI per costruzione e lo dichiara nel nome: serve solo a studiare,
mai come segnale. Le prime righe senza dati sufficienti restano mancanti.
"""
from __future__ import annotations

import numpy as np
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


# ---------------------------------------------------------------- aggiunte del prompt 9.1
def _wilder(valori: pd.Series, n: int) -> pd.Series:
    """Smussamento di Wilder: prima media semplice dei primi n valori, poi
    media_oggi = media_ieri + (valore_oggi - media_ieri) / n  (alpha = 1/n)."""
    arr = valori.to_numpy(dtype=float)
    out = np.full(len(arr), np.nan)
    validi = np.flatnonzero(~np.isnan(arr))
    if len(validi) < n:
        return pd.Series(out, index=valori.index)
    inizio = validi[0]
    finestra = arr[inizio:inizio + n]
    if np.isnan(finestra).any():
        return pd.Series(out, index=valori.index)
    pos = inizio + n - 1
    out[pos] = finestra.mean()
    for i in range(pos + 1, len(arr)):
        out[i] = out[i - 1] + (arr[i] - out[i - 1]) / n if not np.isnan(arr[i]) else np.nan
    return pd.Series(out, index=valori.index)


def ema(serie: pd.Series, n: int) -> pd.Series:
    """Media mobile esponenziale con alpha = 2/(n+1), avviata dopo n valori.

    A cosa serve: una media che reagisce prima della media semplice ai movimenti recenti.
    Esempio: ema([10, 11, 12], 2) → mancante, 10.5 (media dei primi 2), 11.5 (10.5 + 2/3·(12-10.5)).
    """
    arr = serie.to_numpy(dtype=float)
    out = np.full(len(arr), np.nan)
    if len(arr) >= n:
        alpha = 2.0 / (n + 1)
        out[n - 1] = arr[:n].mean()
        for i in range(n, len(arr)):
            out[i] = out[i - 1] + alpha * (arr[i] - out[i - 1])
    return pd.Series(out, index=serie.index)


def rsi(serie: pd.Series, n: int) -> pd.Series:
    """Relative Strength Index con smussamento di Wilder, tra 0 e 100.

    A cosa serve: misura quanto sono stati forti i rialzi rispetto ai ribassi recenti;
    valori bassi indicano un calo recente marcato (ipervenduto).
    Esempio con n=2 e prezzi 10, 11, 10: rialzi 1, 0; ribassi 0, 1 → medie 0.5 e 0.5 → RSI 50.
    Se nelle medie non ci sono ribassi l'RSI vale 100; senza rialzi né ribassi vale 50.
    """
    delta = serie.diff()
    rialzi = _wilder(delta.clip(lower=0), n)
    ribassi = _wilder((-delta).clip(lower=0), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        valore = 100 - 100 / (1 + rialzi / ribassi)
    valore = valore.where(ribassi != 0, 100.0)
    valore = valore.where(~((rialzi == 0) & (ribassi == 0)), 50.0)
    return valore.where(rialzi.notna() & ribassi.notna())


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int) -> pd.Series:
    """Average True Range con smussamento di Wilder.

    A cosa serve: misura l'ampiezza tipica di movimento giornaliero, comprese le aperture in salto.
    True range = massimo tra (high - low), |high - close di ieri|, |low - close di ieri|.
    Esempio: ieri close 10; oggi high 12, low 11 → true range = max(1, 2, 1) = 2.
    """
    ieri = close.shift(1)
    tr = pd.concat([high - low, (high - ieri).abs(), (low - ieri).abs()], axis=1).max(axis=1, skipna=False)
    return _wilder(tr, n)


def rolling_max(serie: pd.Series, n: int) -> pd.Series:
    """Massimo delle ultime n osservazioni, oggi compreso.

    A cosa serve: riconoscere un nuovo massimo (breakout). Esempio: [1, 3, 2] con n=2 → -, 3, 3.
    """
    return serie.rolling(n, min_periods=n).max()


def rolling_min(serie: pd.Series, n: int) -> pd.Series:
    """Minimo delle ultime n osservazioni, oggi compreso.

    A cosa serve: un livello di uscita. Esempio: [3, 1, 2] con n=2 → -, 1, 1.
    """
    return serie.rolling(n, min_periods=n).min()


def roc(serie: pd.Series, n: int) -> pd.Series:
    """Rate of change: variazione percentuale sugli ultimi n giorni, in frazione.

    A cosa serve: misurare la forza recente (punteggio di uno screener). Esempio: 100 → 110 in n giorni = 0.10.
    """
    return serie / serie.shift(n) - 1
