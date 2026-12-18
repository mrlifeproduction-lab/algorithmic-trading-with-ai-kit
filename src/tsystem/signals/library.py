"""Library of indicators for the strategies you write (oscillators, volumes, trend, volatility).

Every function is PURE and uses ONLY data up to day t (today included): the value of day t never changes
when later days are added. The first rows without enough data stay missing (NaN). Prices must be daily
columns of a table with `open, high, low, close, volume`.

Terms (in plain words):
- oscillator: a number that moves between two limits (for example 0 and 100) and says «stretched up» or «stretched down».
- volume: how many shares were traded in the day.
- warm-up: the first rows, where the indicator cannot be computed yet.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tsystem.signals.indicators import atr, ema, roc, rolling_max, rolling_min, rsi, sma

__all__ = ["atr", "ema", "roc", "rolling_max", "rolling_min", "rsi", "sma", "stochastic", "williams_r", "cci", "macd",
           "bollinger", "donchian", "obv", "relative_volume", "rolling_vwap", "money_flow_index", "signals_frame"]


def stochastic(high: pd.Series, low: pd.Series, close: pd.Series, k: int = 14, d: int = 3) -> pd.DataFrame:
    """Stochastic oscillator: where the close sits inside the range of the last k days, from 0 to 100.

    %K = 100 * (close - lowest low) / (highest high - lowest low); %D = average of the last d values of %K.
    Below 20 = «stretched down», above 80 = «stretched up» (common conventions, not laws).
    """
    lowest = low.rolling(k, min_periods=k).min()
    highest = high.rolling(k, min_periods=k).max()
    span = (highest - lowest).replace(0.0, np.nan)
    pct_k = 100.0 * (close - lowest) / span
    return pd.DataFrame({"k": pct_k, "d": pct_k.rolling(d, min_periods=d).mean()})


def williams_r(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    """Williams %R, from -100 to 0: the stochastic turned upside down (-80 or lower = stretched down)."""
    lowest = low.rolling(n, min_periods=n).min()
    highest = high.rolling(n, min_periods=n).max()
    return -100.0 * (highest - close) / (highest - lowest).replace(0.0, np.nan)


def cci(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 20) -> pd.Series:
    """Commodity Channel Index: distance of the typical price from its average, in units of mean deviation."""
    typical = (high + low + close) / 3.0
    average = typical.rolling(n, min_periods=n).mean()
    deviation = typical.rolling(n, min_periods=n).apply(lambda w: np.abs(w - w.mean()).mean(), raw=True)
    return (typical - average) / (0.015 * deviation.replace(0.0, np.nan))


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    """MACD: difference between a fast and a slow exponential average, its signal line and the histogram."""
    if fast >= slow:
        raise ValueError("macd: «fast» must be smaller than «slow».")
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line.dropna(), signal).reindex(line.index)
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def bollinger(close: pd.Series, n: int = 20, width: float = 2.0) -> pd.DataFrame:
    """Bollinger bands: average of n days ± `width` standard deviations; `pct_b` = position of the close (0 = lower band, 1 = upper)."""
    middle = close.rolling(n, min_periods=n).mean()
    deviation = close.rolling(n, min_periods=n).std(ddof=0)
    upper, lower = middle + width * deviation, middle - width * deviation
    return pd.DataFrame({"middle": middle, "upper": upper, "lower": lower,
                         "pct_b": (close - lower) / (upper - lower).replace(0.0, np.nan)})


def donchian(high: pd.Series, low: pd.Series, n: int = 20) -> pd.DataFrame:
    """Donchian channel of the PREVIOUS n days (today excluded): the levels that a breakout has to beat."""
    return pd.DataFrame({"upper": high.rolling(n, min_periods=n).max().shift(1),
                         "lower": low.rolling(n, min_periods=n).min().shift(1)})


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    """On-Balance Volume: running total that adds the volume of up days and subtracts that of down days.

    The first day counts as zero. Only the SHAPE (rising or falling) is meaningful, not the level.
    """
    direction = np.sign(close.diff()).fillna(0.0)
    return (direction * volume).cumsum()


def relative_volume(volume: pd.Series, n: int = 20) -> pd.Series:
    """Volume of today divided by the average volume of the previous n days (today excluded). 1.0 = normal."""
    return volume / volume.rolling(n, min_periods=n).mean().shift(1).replace(0.0, np.nan)


def rolling_vwap(high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series, n: int = 20) -> pd.Series:
    """Volume-weighted average price of the last n days (typical price weighted by volume)."""
    typical = (high + low + close) / 3.0
    weighted = (typical * volume).rolling(n, min_periods=n).sum()
    return weighted / volume.rolling(n, min_periods=n).sum().replace(0.0, np.nan)


def money_flow_index(high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series, n: int = 14) -> pd.Series:
    """Money Flow Index, from 0 to 100: an RSI that also weighs the volume."""
    typical = (high + low + close) / 3.0
    flow = typical * volume
    change = typical.diff()
    known = change.notna()
    positive = flow.where(change > 0, 0.0).where(known).rolling(n, min_periods=n).sum()
    negative = flow.where(change < 0, 0.0).where(known).rolling(n, min_periods=n).sum()
    mfi = 100.0 - 100.0 / (1.0 + positive / negative.replace(0.0, np.nan))
    return mfi.where(negative != 0.0, 100.0).where(positive.notna())


def signals_frame(index: pd.Index, position: list[int] | np.ndarray, reasons: list[str] | None = None) -> pd.DataFrame:
    """Builds the table that signal() must return, from the position wanted at the close of every day (0 or 1).

    `entry` and `exit` are derived from the changes of the position, so they are always consistent.
    """
    pos = pd.Series(np.asarray(position, dtype=int), index=index)
    if len(pos) and not set(pos.unique()) <= {0, 1}:
        raise ValueError("signals_frame: the position must be 0 or 1.")
    change = pos.diff().fillna(pos.iloc[0] if len(pos) else 0).astype(int)
    why = reasons if reasons is not None else [""] * len(pos)
    return pd.DataFrame({"signal": pos, "entry": change == 1, "exit": change == -1, "reason": why}, index=index)
