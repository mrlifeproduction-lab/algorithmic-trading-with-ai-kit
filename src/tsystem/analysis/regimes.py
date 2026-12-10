"""Regimi di mercato per ticker e per giorno (prompt 7.1).

Il «regime» è il tipo di mercato in cui un asset si trova alla CHIUSURA del giorno t:
- trend: «up» (sopra la media mobile) o «down» (sotto);
- volatilità: «calm» (calmo) o «volatile».
Lo stato del giorno t usa SOLO dati fino a t; chi lo usa agisce all'apertura di t+1.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.analysis.asset_study import volatility_state
from tsystem.signals.indicators import sma

Loader = Callable[[str, dict[str, Any]], pd.DataFrame]


def trend_regime(close: pd.Series, n: int, buffer_pct: float = 0.0) -> pd.Series:
    """Trend alla chiusura: «up», «down» o mancante nel riscaldamento.

    «up» se close > media_n * (1 + fascia); «down» se close < media_n * (1 - fascia);
    dentro la fascia resta lo stato del giorno precedente. La fascia (buffer_pct, in %)
    evita che il segnale cambi ogni volta che il prezzo oscilla di poco attorno alla
    media: meno cambi significa meno scambi inutili e meno costi. Con fascia 0 e prezzo
    esattamente uguale alla media lo stato resta quello precedente.
    """
    media = sma(close, n).to_numpy()
    valori = close.to_numpy(dtype=float)
    fascia = buffer_pct / 100.0
    stati: list[object] = []
    precedente: object = None
    for prezzo, m in zip(valori, media):
        if np.isnan(m) or np.isnan(prezzo):
            stati.append(None)
            precedente = None
            continue
        if prezzo > m * (1 + fascia):
            precedente = "up"
        elif prezzo < m * (1 - fascia):
            precedente = "down"
        # dentro la fascia: resta lo stato precedente (mancante se non ce n'è ancora uno)
        stati.append(precedente)
    return pd.Series(stati, index=close.index, dtype="object")


def volatility_regime(close: pd.Series, lookback: int, baseline_lookback: int) -> pd.Series:
    """Volatilità alla chiusura: «calm», «volatile» o mancante nel riscaldamento.

    Usa la STESSA definizione dello studio degli asset (asset_study.volatility_state):
    volatile se la volatilità degli ultimi `lookback` giorni supera la mediana delle
    volatilità dei `baseline_lookback` giorni precedenti.
    """
    stato = volatility_state(close, lookback, baseline_lookback)
    testo = pd.Series(None, index=close.index, dtype="object")
    noto = stato.notna().to_numpy()
    testo[noto] = np.where(stato[noto].astype(bool), "volatile", "calm")
    return testo


def regime_table(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Tabella dei regimi di un ticker: trend, vol, size_factor, valid."""
    r = cfg["settings"]["regimes"]
    close = df["close"]
    trend = trend_regime(close, r["trend_sma"], r["trend_buffer_pct"])
    vol = volatility_regime(close, r["vol_lookback"], r["vol_baseline_lookback"])
    fattore = pd.Series(np.where(vol == "volatile", float(r["volatile_size_factor"]), 1.0), index=close.index)
    fattore[vol.isna()] = np.nan
    return pd.DataFrame({"close": close, "trend": trend, "vol": vol, "size_factor": fattore,
                         "valid": trend.notna() & vol.notna()}, index=close.index)


def regime_summary(tabella: pd.DataFrame, mask: pd.Series, periods_per_year: int = 252) -> dict[str, Any]:
    """Riepilogo nella finestra di selezione: % di giorni per regime e cambi di trend all'anno."""
    t = tabella[mask & tabella["valid"]]
    n = len(t)
    if n == 0:
        return {"giorni_validi": 0, "pct_up": np.nan, "pct_down": np.nan, "pct_calm": np.nan,
                "pct_volatile": np.nan, "cambi_trend_anno": np.nan}
    cambi = int((t["trend"] != t["trend"].shift(1)).iloc[1:].sum())
    return {"giorni_validi": n,
            "pct_up": 100 * (t["trend"] == "up").mean(), "pct_down": 100 * (t["trend"] == "down").mean(),
            "pct_calm": 100 * (t["vol"] == "calm").mean(), "pct_volatile": 100 * (t["vol"] == "volatile").mean(),
            "cambi_trend_anno": cambi / (n / periods_per_year)}


def build_regimes(cfg: dict[str, Any], loader: Loader | None = None,
                  mask_fn: Callable[[pd.DataFrame, dict[str, Any]], pd.Series] | None = None,
                  cartella_report: Path | None = None) -> tuple[dict[str, pd.DataFrame], pd.DataFrame, pd.DataFrame]:
    """Regimi per tutti i ticker dello studio (solo finestra di selezione, mai load_lock).

    Restituisce (tabelle per ticker, riepilogo, ultima riga per ticker) e, se indicata una
    cartella, salva regimes_summary.csv e regimes_latest.csv.
    """
    from tsystem.data import store

    loader = loader or store.load_selection
    mask_fn = mask_fn or store.in_selection_mask
    fine = pd.Timestamp(cfg["settings"]["windows"]["selection_end"])
    ppy = cfg["settings"]["asset_study"]["periods_per_year"]
    tabelle: dict[str, pd.DataFrame] = {}
    riepilogo, ultime = [], []
    for ticker in cfg["settings"]["universe"]["study_tickers"]:
        try:
            df = loader(ticker, cfg)
        except (FileNotFoundError, OSError):
            continue
        df = df.loc[df.index <= fine]  # mai oltre selection_end
        tab = regime_table(df, cfg)
        mask = mask_fn(df, cfg)
        tabelle[ticker] = tab
        riepilogo.append({"ticker": ticker, **regime_summary(tab, mask, ppy)})
        ultima = tab.iloc[-1]
        ultime.append({"ticker": ticker, "data": tab.index[-1].date(), "trend": ultima["trend"],
                       "vol": ultima["vol"], "size_factor": ultima["size_factor"], "valid": bool(ultima["valid"])})
    if not tabelle:
        raise FileNotFoundError("Nessun dato processato: esegui prima scripts/prepare_data.py.")
    sintesi = pd.DataFrame(riepilogo).set_index("ticker")
    recenti = pd.DataFrame(ultime).set_index("ticker")
    if cartella_report is not None:
        sintesi.to_csv(cartella_report / "regimes_summary.csv")
        recenti.to_csv(cartella_report / "regimes_latest.csv")
    return tabelle, sintesi, recenti
