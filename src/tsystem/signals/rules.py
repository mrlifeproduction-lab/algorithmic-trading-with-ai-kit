"""FONTE UNICA DEI SEGNALI (prompt 9.1). Backtest e paper trading usano questo modulo.

Un segnale al giorno t usa SOLO dati fino alla chiusura di t e significa:
«alla chiusura di t voglio essere in posizione dopo l'apertura di t+1».
Il segnale è un'intenzione: ordini, prezzi di esecuzione e stop non si calcolano qui.
Le funzioni sono pure: stessi dati in ingresso, stesso risultato.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from tsystem.analysis.regimes import trend_regime
from tsystem.signals.indicators import rolling_max, rolling_min, rsi, sma

PARAMETRI_OBBLIGATORI: dict[str, tuple[str, ...]] = {
    "dip_buy": ("rsi_period", "entry_below", "exit_above", "trend_sma", "max_hold_days"),
    "breakout": ("breakout_lookback", "exit_lookback", "trend_sma"),
}


def _intero(params: dict[str, Any], nome: str) -> int:
    return int(params[nome])


def core_target(engine_df: pd.DataFrame, safe_df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Target del core alla chiusura di ogni giorno: «engine» (motore) oppure «safe» (rifugio).

    «engine» se il regime di trend del motore è «up», altrimenti «safe». Nel riscaldamento
    il target è «safe» con valid = False (la prudenza prevale). Se le date delle due serie
    differiscono si usa l'intersezione e lo si scrive in `attrs["messaggi"]`.
    """
    core = (cfg.get("strategies") or {}).get("core") or {}
    regimi = cfg["settings"]["regimes"]
    n = int(core.get("trend_sma") or regimi["trend_sma"])
    fascia = float(core.get("trend_buffer_pct", regimi.get("trend_buffer_pct", 0.0)) or 0.0)
    messaggi: list[str] = []
    comuni = engine_df.index.intersection(safe_df.index)
    if len(comuni) != len(engine_df.index) or len(comuni) != len(safe_df.index):
        messaggi.append(f"Date diverse tra motore e rifugio: uso le {len(comuni)} date comuni.")
    close = engine_df.loc[comuni, "close"]
    trend = trend_regime(close, n, fascia)
    risultato = pd.DataFrame({"target": np.where(trend == "up", "engine", "safe"),
                              "valid": trend.notna().to_numpy()}, index=comuni)
    risultato.attrs["messaggi"] = messaggi
    return risultato


def _risultato(index: pd.Index, signal: list[int], entry: list[bool], exit_: list[bool],
               reason: list[str]) -> pd.DataFrame:
    return pd.DataFrame({"signal": signal, "entry": entry, "exit": exit_, "reason": reason}, index=index)


def dip_buy_signal(df: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
    """Acquisto dopo un ribasso (macchina a stati).

    ENTRATA: nessuna posizione E rsi(close, rsi_period) < entry_below E close > sma(close, trend_sma).
    USCITA (la prima che si verifica): rsi > exit_above; giorni in posizione >= max_hold_days;
    close < sma(close, trend_sma). Dopo un'uscita non si rientra lo stesso giorno.
    I giorni in posizione si contano dalla chiusura del giorno del segnale di entrata.
    """
    close = df["close"]
    valore_rsi = rsi(close, _intero(params, "rsi_period")).to_numpy()
    media = sma(close, _intero(params, "trend_sma")).to_numpy()
    prezzi = close.to_numpy(dtype=float)
    sotto, sopra = float(params["entry_below"]), float(params["exit_above"])
    max_giorni = _intero(params, "max_hold_days")

    signal, entry, exit_, reason = [], [], [], []
    in_posizione, giorni = False, 0
    for r, m, c in zip(valore_rsi, media, prezzi):
        e = x = False
        motivo = ""
        dati_ok = not (np.isnan(r) or np.isnan(m))
        if in_posizione:
            giorni += 1
            if dati_ok and r > sopra:
                x, motivo = True, f"uscita: RSI {r:.1f} sopra {sopra:g}"
            elif giorni >= max_giorni:
                x, motivo = True, f"uscita: {giorni} giorni in posizione"
            elif dati_ok and c < m:
                x, motivo = True, "uscita: chiusura sotto la media di trend"
            elif not dati_ok:
                x, motivo = True, "uscita: dati insufficienti"
            if x:
                in_posizione, giorni = False, 0
        elif dati_ok and r < sotto and c > m:
            e, motivo = True, f"entrata: RSI {r:.1f} sotto {sotto:g} in uptrend"
            in_posizione, giorni = True, 0
        signal.append(int(in_posizione))
        entry.append(e)
        exit_.append(x)
        reason.append(motivo)
    return _risultato(df.index, signal, entry, exit_, reason)


def breakout_signal(df: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
    """Acquisto su nuovo massimo.

    ENTRATA: nessuna posizione E close = massimo delle ultime breakout_lookback chiusure E close > sma.
    USCITA: close < minimo delle PRECEDENTI exit_lookback chiusure (oggi escluso) oppure close < sma.
    Dopo un'uscita non si rientra lo stesso giorno.
    """
    close = df["close"]
    massimo = rolling_max(close, _intero(params, "breakout_lookback")).to_numpy()
    minimo = rolling_min(close, _intero(params, "exit_lookback")).shift(1).to_numpy()
    media = sma(close, _intero(params, "trend_sma")).to_numpy()
    prezzi = close.to_numpy(dtype=float)

    signal, entry, exit_, reason = [], [], [], []
    in_posizione = False
    for c, mx, mn, m in zip(prezzi, massimo, minimo, media):
        e = x = False
        motivo = ""
        if in_posizione:
            if np.isnan(mn) or np.isnan(m):
                x, motivo = True, "uscita: dati insufficienti"
            elif c < mn:
                x, motivo = True, "uscita: chiusura sotto il minimo precedente"
            elif c < m:
                x, motivo = True, "uscita: chiusura sotto la media di trend"
            if x:
                in_posizione = False
        elif not (np.isnan(mx) or np.isnan(m) or np.isnan(mn)) and c >= mx and c > m:
            # si entra solo se anche il livello di uscita è già calcolabile
            e, motivo, in_posizione = True, "entrata: nuovo massimo in uptrend", True
        signal.append(int(in_posizione))
        entry.append(e)
        exit_.append(x)
        reason.append(motivo)
    return _risultato(df.index, signal, entry, exit_, reason)
