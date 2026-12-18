"""TEACHING EXAMPLE, NOT VALIDATED: new 50-day high in an uptrend."""
from __future__ import annotations

import numpy as np

from tsystem.signals.library import rolling_max, rolling_min, signals_frame, sma


def signal(df, params):
    close = df["close"]
    maximum = rolling_max(close, int(params["breakout_lookback"])).to_numpy()
    minimum = rolling_min(close, int(params["exit_lookback"])).shift(1).to_numpy()  # previous days only
    average = sma(close, int(params["trend_sma"])).to_numpy()
    prices = close.to_numpy(dtype=float)

    position, reasons = [], []
    in_position = False
    for c, mx, mn, m in zip(prices, maximum, minimum, average):
        why = ""
        if in_position:
            if np.isnan(mn) or np.isnan(m):
                in_position, why = False, "exit: insufficient data"
            elif c < mn:
                in_position, why = False, "exit: close below the previous minimum"
            elif c < m:
                in_position, why = False, "exit: close below the trend average"
        elif not (np.isnan(mx) or np.isnan(m) or np.isnan(mn)) and c >= mx and c > m:
            in_position, why = True, "entry: new high in uptrend"
        position.append(int(in_position))
        reasons.append(why)
    return signals_frame(df.index, position, reasons)
