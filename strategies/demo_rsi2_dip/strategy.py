"""TEACHING EXAMPLE, NOT VALIDATED: buy a short drop in an uptrend (RSI 2)."""
from __future__ import annotations

import numpy as np

from tsystem.signals.library import rsi, signals_frame, sma


def signal(df, params):
    close = df["close"]
    rsi_value = rsi(close, int(params["rsi_period"])).to_numpy()
    average = sma(close, int(params["trend_sma"])).to_numpy()
    prices = close.to_numpy(dtype=float)
    below, above = float(params["entry_below"]), float(params["exit_above"])
    max_days = int(params["max_hold_days"])

    position, reasons = [], []
    in_position, days = False, 0
    for r, m, c in zip(rsi_value, average, prices):
        why = ""
        data_ok = not (np.isnan(r) or np.isnan(m))
        if in_position:
            days += 1
            if data_ok and r > above:
                in_position, why = False, f"exit: RSI {r:.1f} above {above:g}"
            elif days >= max_days:
                in_position, why = False, f"exit: {days} days in position"
            elif data_ok and c < m:
                in_position, why = False, "exit: close below the trend average"
            elif not data_ok:
                in_position, why = False, "exit: insufficient data"
            if not in_position:
                days = 0
        elif data_ok and r < below and c > m:
            in_position, days, why = True, 0, f"entry: RSI {r:.1f} below {below:g} in uptrend"
        position.append(int(in_position))
        reasons.append(why)
    return signals_frame(df.index, position, reasons)
