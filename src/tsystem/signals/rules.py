"""SINGLE SOURCE OF THE SIGNALS (prompt 9.1). Backtest and paper trading use this module.

A signal on day t uses ONLY data up to the close of t and means:
«at the close of t I want to be in position after the open of t+1».
The signal is an intention: orders, execution prices and stops are not computed here.
The functions are pure: same input data, same result.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from tsystem.analysis.regimes import trend_regime
from tsystem.signals.indicators import rolling_max, rolling_min, rsi, sma

REQUIRED_PARAMETERS: dict[str, tuple[str, ...]] = {
    "dip_buy": ("rsi_period", "entry_below", "exit_above", "trend_sma", "max_hold_days"),
    "breakout": ("breakout_lookback", "exit_lookback", "trend_sma"),
}


def _int(params: dict[str, Any], name: str) -> int:
    return int(params[name])


def core_target(engine_df: pd.DataFrame, safe_df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Target of the core at the close of every day: «engine» or «safe».

    «engine» if the trend regime of the engine is «up», otherwise «safe». During the warm-up
    the target is «safe» with valid = False (prudence wins). If the dates of the two series
    differ the intersection is used and this is written in `attrs["messages"]`.
    """
    core = (cfg.get("strategies") or {}).get("core") or {}
    regimes = cfg["settings"]["regimes"]
    n = int(core.get("trend_sma") or regimes["trend_sma"])
    buffer = float(core.get("trend_buffer_pct", regimes.get("trend_buffer_pct", 0.0)) or 0.0)
    messages: list[str] = []
    common = engine_df.index.intersection(safe_df.index)
    if len(common) != len(engine_df.index) or len(common) != len(safe_df.index):
        messages.append(f"Different dates between engine and safe asset: using the {len(common)} common dates.")
    close = engine_df.loc[common, "close"]
    trend = trend_regime(close, n, buffer)
    result = pd.DataFrame({"target": np.where(trend == "up", "engine", "safe"),
                           "valid": trend.notna().to_numpy()}, index=common)
    result.attrs["messages"] = messages
    return result


def _result(index: pd.Index, signal: list[int], entry: list[bool], exit_: list[bool],
            reason: list[str]) -> pd.DataFrame:
    return pd.DataFrame({"signal": signal, "entry": entry, "exit": exit_, "reason": reason}, index=index)


def dip_buy_signal(df: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
    """Buy after a drop (state machine).

    ENTRY: no position AND rsi(close, rsi_period) < entry_below AND close > sma(close, trend_sma).
    EXIT (the first that occurs): rsi > exit_above; days in position >= max_hold_days;
    close < sma(close, trend_sma). After an exit there is no re-entry on the same day.
    The days in position are counted from the close of the day of the entry signal.
    """
    close = df["close"]
    rsi_value = rsi(close, _int(params, "rsi_period")).to_numpy()
    average = sma(close, _int(params, "trend_sma")).to_numpy()
    prices = close.to_numpy(dtype=float)
    below, above = float(params["entry_below"]), float(params["exit_above"])
    max_days = _int(params, "max_hold_days")

    signal, entry, exit_, reason = [], [], [], []
    in_position, days = False, 0
    for r, m, c in zip(rsi_value, average, prices):
        e = x = False
        why = ""
        data_ok = not (np.isnan(r) or np.isnan(m))
        if in_position:
            days += 1
            if data_ok and r > above:
                x, why = True, f"exit: RSI {r:.1f} above {above:g}"
            elif days >= max_days:
                x, why = True, f"exit: {days} days in position"
            elif data_ok and c < m:
                x, why = True, "exit: close below the trend average"
            elif not data_ok:
                x, why = True, "exit: insufficient data"
            if x:
                in_position, days = False, 0
        elif data_ok and r < below and c > m:
            e, why = True, f"entry: RSI {r:.1f} below {below:g} in uptrend"
            in_position, days = True, 0
        signal.append(int(in_position))
        entry.append(e)
        exit_.append(x)
        reason.append(why)
    return _result(df.index, signal, entry, exit_, reason)


def breakout_signal(df: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
    """Buy on a new high.

    ENTRY: no position AND close = maximum of the last breakout_lookback closes AND close > sma.
    EXIT: close < minimum of the PREVIOUS exit_lookback closes (today excluded) or close < sma.
    After an exit there is no re-entry on the same day.
    """
    close = df["close"]
    maximum = rolling_max(close, _int(params, "breakout_lookback")).to_numpy()
    minimum = rolling_min(close, _int(params, "exit_lookback")).shift(1).to_numpy()
    average = sma(close, _int(params, "trend_sma")).to_numpy()
    prices = close.to_numpy(dtype=float)

    signal, entry, exit_, reason = [], [], [], []
    in_position = False
    for c, mx, mn, m in zip(prices, maximum, minimum, average):
        e = x = False
        why = ""
        if in_position:
            if np.isnan(mn) or np.isnan(m):
                x, why = True, "exit: insufficient data"
            elif c < mn:
                x, why = True, "exit: close below the previous minimum"
            elif c < m:
                x, why = True, "exit: close below the trend average"
            if x:
                in_position = False
        elif not (np.isnan(mx) or np.isnan(m) or np.isnan(mn)) and c >= mx and c > m:
            # entry only if the exit level is already computable too
            e, why, in_position = True, "entry: new high in uptrend", True
        signal.append(int(in_position))
        entry.append(e)
        exit_.append(x)
        reason.append(why)
    return _result(df.index, signal, entry, exit_, reason)
