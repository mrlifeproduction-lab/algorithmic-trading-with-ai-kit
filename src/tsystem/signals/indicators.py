"""Technical indicators (prompt 6.1; extended in prompt 9.1).

Pure functions. All of them use only data up to day t, except forward_return,
which looks AHEAD by construction and says so in its name: it is only for studying,
never as a signal. The first rows without enough data stay missing.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def sma(series: pd.Series, n: int) -> pd.Series:
    """Simple moving average of the last n observations (today included)."""
    return series.rolling(n, min_periods=n).mean()


def rolling_vol(returns: pd.Series, n: int) -> pd.Series:
    """Volatility: rolling standard deviation of the last n daily returns."""
    return returns.rolling(n, min_periods=n).std()


def is_new_high(series: pd.Series, n: int) -> pd.Series:
    """True if today's close is the maximum of the last n closes (today included).

    Returns boolean values with «missing» in the first n-1 rows.
    """
    maximum = series.rolling(n, min_periods=n).max()
    result = (series >= maximum).astype("boolean")
    return result.mask(maximum.isna())


def forward_return(series: pd.Series, h: int) -> pd.Series:
    """FUTURE RESULT: close in h sessions / today's close - 1.

    It uses information after day t: only for descriptive studies, NEVER as a signal.
    """
    return series.shift(-h) / series - 1


# ---------------------------------------------------------------- additions of prompt 9.1
def _wilder(values: pd.Series, n: int) -> pd.Series:
    """Wilder smoothing: first a simple average of the first n values, then
    avg_today = avg_yesterday + (value_today - avg_yesterday) / n  (alpha = 1/n)."""
    arr = values.to_numpy(dtype=float)
    out = np.full(len(arr), np.nan)
    valid = np.flatnonzero(~np.isnan(arr))
    if len(valid) < n:
        return pd.Series(out, index=values.index)
    start = valid[0]
    window = arr[start:start + n]
    if np.isnan(window).any():
        return pd.Series(out, index=values.index)
    pos = start + n - 1
    out[pos] = window.mean()
    for i in range(pos + 1, len(arr)):
        out[i] = out[i - 1] + (arr[i] - out[i - 1]) / n if not np.isnan(arr[i]) else np.nan
    return pd.Series(out, index=values.index)


def ema(series: pd.Series, n: int) -> pd.Series:
    """Exponential moving average with alpha = 2/(n+1), started after n values.

    What it is for: an average that reacts to recent moves sooner than the simple average.
    Example: ema([10, 11, 12], 2) → missing, 10.5 (average of the first 2), 11.5 (10.5 + 2/3·(12-10.5)).
    """
    arr = series.to_numpy(dtype=float)
    out = np.full(len(arr), np.nan)
    if len(arr) >= n:
        alpha = 2.0 / (n + 1)
        out[n - 1] = arr[:n].mean()
        for i in range(n, len(arr)):
            out[i] = out[i - 1] + alpha * (arr[i] - out[i - 1])
    return pd.Series(out, index=series.index)


def rsi(series: pd.Series, n: int) -> pd.Series:
    """Relative Strength Index with Wilder smoothing, between 0 and 100.

    What it is for: it measures how strong the recent rises were compared with the falls;
    low values indicate a marked recent drop (oversold).
    Example with n=2 and prices 10, 11, 10: rises 1, 0; falls 0, 1 → averages 0.5 and 0.5 → RSI 50.
    If there are no falls in the averages the RSI is 100; with neither rises nor falls it is 50.
    """
    delta = series.diff()
    ups = _wilder(delta.clip(lower=0), n)
    downs = _wilder((-delta).clip(lower=0), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        value = 100 - 100 / (1 + ups / downs)
    value = value.where(downs != 0, 100.0)
    value = value.where(~((ups == 0) & (downs == 0)), 50.0)
    return value.where(ups.notna() & downs.notna())


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int) -> pd.Series:
    """Average True Range with Wilder smoothing.

    What it is for: it measures the typical width of a daily move, gap openings included.
    True range = maximum of (high - low), |high - yesterday's close|, |low - yesterday's close|.
    Example: yesterday close 10; today high 12, low 11 → true range = max(1, 2, 1) = 2.
    """
    yesterday = close.shift(1)
    tr = pd.concat([high - low, (high - yesterday).abs(), (low - yesterday).abs()], axis=1).max(axis=1, skipna=False)
    return _wilder(tr, n)


def rolling_max(series: pd.Series, n: int) -> pd.Series:
    """Maximum of the last n observations, today included.

    What it is for: recognising a new high (breakout). Example: [1, 3, 2] with n=2 → -, 3, 3.
    """
    return series.rolling(n, min_periods=n).max()


def rolling_min(series: pd.Series, n: int) -> pd.Series:
    """Minimum of the last n observations, today included.

    What it is for: an exit level. Example: [3, 1, 2] with n=2 → -, 1, 1.
    """
    return series.rolling(n, min_periods=n).min()


def roc(series: pd.Series, n: int) -> pd.Series:
    """Rate of change: percentage change over the last n days, as a fraction.

    What it is for: measuring recent strength (score of a screener). Example: 100 → 110 in n days = 0.10.
    """
    return series / series.shift(n) - 1
