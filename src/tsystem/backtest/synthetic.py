"""Generatori di prezzi SINTETICI per il collaudo del backtester (prompt 11.3).

Prezzi inventati, deterministici (seme fisso), di cui conosciamo la risposta giusta.
Costruzione di ogni giorno t:
  apertura_t = chiusura_{t−1} × (1 + gap_t)          gap notturno, media zero, dev.std = 0,3 × daily_vol
  chiusura_t = apertura_t × (1 + intraday_t)          movimento di giornata, dev.std = radice(1 − 0,09) × daily_vol
In questo modo la variabilità totale da chiusura a chiusura vale circa daily_vol, e il gap notturno
permette di scoprire un motore che eseguisse alla chiusura di t invece che all'apertura di t+1.
Massimo e minimo: high = max(apertura, chiusura) × (1 + |rumore|), low = min(apertura, chiusura) × (1 − |rumore|).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

QUOTA_GAP = 0.3          # dev.std del gap notturno come frazione di daily_vol
PREZZO_INIZIALE = 100.0
INIZIO = "2000-01-03"


def _serie(n_days: int, daily_vol: float, seed: int, drift: float = 0.0,
           extra_intraday: np.ndarray | None = None) -> pd.DataFrame:
    if n_days < 2:
        raise ValueError("Servono almeno 2 giorni.")
    if daily_vol <= 0:
        raise ValueError("daily_vol deve essere positiva.")
    rng = np.random.default_rng(seed)
    vol_gap = QUOTA_GAP * daily_vol
    vol_giorno = math.sqrt(1 - QUOTA_GAP ** 2) * daily_vol
    gap = rng.normal(0.0, vol_gap, n_days)
    gap[0] = 0.0
    intraday = rng.normal(drift, vol_giorno, n_days)
    if extra_intraday is not None:
        intraday = intraday + extra_intraday
    ombra = np.abs(rng.normal(0.0, 0.3 * daily_vol, (2, n_days)))
    apertura = np.empty(n_days)
    chiusura = np.empty(n_days)
    precedente = PREZZO_INIZIALE
    for t in range(n_days):
        apertura[t] = precedente * (1 + gap[t])
        chiusura[t] = apertura[t] * (1 + intraday[t])
        precedente = chiusura[t]
    high = np.maximum(apertura, chiusura) * (1 + ombra[0])
    low = np.minimum(apertura, chiusura) * (1 - ombra[1])
    indice = pd.bdate_range(INIZIO, periods=n_days)
    return pd.DataFrame({"open": apertura, "high": high, "low": low, "close": chiusura,
                         "volume": 1_000_000.0}, index=indice)


def random_walk(n_days: int, daily_vol: float, seed: int, drift: float = 0.0) -> pd.DataFrame:
    """Puro rumore (con eventuale deriva giornaliera `drift` sul movimento di giornata)."""
    return _serie(n_days, daily_vol, seed, drift)


def spaced_events(n_days: int, n_events: int, min_gap: int, seed: int, first: int = 1,
                  last_margin: int = 0) -> np.ndarray:
    """Giorni di evento scelti IN ANTICIPO e a caso, distanziati di almeno `min_gap` giorni.

    Non dipendono dai prezzi. Gli eventi stanno tra `first` e n_days − 1 − last_margin.
    """
    rng = np.random.default_rng(seed)
    spazio = n_days - 1 - last_margin - first
    libero = spazio - (n_events - 1) * min_gap
    if libero < n_events:
        raise ValueError("Troppi eventi per la lunghezza della serie.")
    scelti = np.sort(rng.choice(libero, size=n_events, replace=False))
    return first + scelti + np.arange(n_events) * min_gap


def planted_edge(n_days: int, daily_vol: float, event_days: np.ndarray | list[int], hold_days: int,
                 extra_daily_return: float, seed: int) -> tuple[pd.DataFrame, pd.Series]:
    """Come random_walk, ma nei giorni t+1 … t+hold_days dopo ogni evento il movimento di giornata
    riceve in più `extra_daily_return` (il «vantaggio piantato»).

    Restituisce (prezzi, segnali): segnali vale 1 nei giorni di evento e 0 altrove, decisi alla
    chiusura dell'evento. Gli eventi sono scelti prima e non dipendono dai prezzi.
    """
    extra = np.zeros(n_days)
    eventi = np.asarray(event_days, dtype=int)
    for e in eventi:
        extra[e + 1:min(n_days, e + 1 + hold_days)] += extra_daily_return
    prezzi = _serie(n_days, daily_vol, seed, 0.0, extra)
    segnali = pd.Series(0, index=prezzi.index, dtype=int)
    segnali.iloc[eventi] = 1
    return prezzi, segnali


def hold_weights(signals: pd.Series, hold_days: int, weight: float) -> pd.Series:
    """Pesi target: `weight` dal giorno dell'evento per hold_days chiusure, poi 0.

    Con evento alla chiusura di t: entrata all'apertura di t+1, peso 0 deciso alla chiusura di
    t+hold_days, uscita all'apertura di t+hold_days+1. La posizione vive i movimenti di giornata
    dei giorni t+1 … t+hold_days (quelli con il vantaggio piantato).
    """
    pesi = np.zeros(len(signals))
    for e in np.flatnonzero(signals.to_numpy() == 1):
        pesi[e:e + hold_days] = weight
    return pd.Series(pesi, index=signals.index)


def multi_ticker(tickers: list[str], n_days: int, daily_vol: float, seed: int) -> dict[str, pd.DataFrame]:
    """Più ticker con calendari identici (semi diversi e ripetibili)."""
    return {t: random_walk(n_days, daily_vol, seed + i) for i, t in enumerate(tickers)}
