"""ADX (Average Directional Index, Wilder). TEACHING EXAMPLE, not validated.

Input: df with the columns open, high, low, close, volume (one ticker, one row per day).
Output: a table with the same dates and the columns adx, plus_di, minus_di (0 to 100). The first rows stay missing.
Everything uses only data up to day t: the smoothing is Wilder's (alpha = 1/n) and looks backwards only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def compute(df, params):
    n = int(params["n"])
    high, low, close = df["high"], df["low"], df["close"]
    up = high.diff()
    down = -low.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    prev_close = close.shift(1)
    true_range = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    atr = true_range.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    plus_di = 100.0 * plus_dm.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean() / atr
    minus_di = 100.0 * minus_dm.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean() / atr
    total = (plus_di + minus_di).replace(0.0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / total
    adx = dx.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    return pd.DataFrame({"adx": adx, "plus_di": plus_di, "minus_di": minus_di}, index=df.index)
