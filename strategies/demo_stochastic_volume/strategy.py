"""TEACHING EXAMPLE, NOT VALIDATED: stochastic rebound confirmed by volume, in an uptrend."""
from __future__ import annotations

import numpy as np

from tsystem.signals.library import relative_volume, signals_frame, sma, stochastic


def signal(df, params):
    st = stochastic(df["high"], df["low"], df["close"], int(params["stoch_k"]), int(params["stoch_d"]))
    k = st["k"]
    k_now, k_before = k.to_numpy(), k.shift(1).to_numpy()
    average = sma(df["close"], int(params["trend_sma"])).to_numpy()
    rel_vol = relative_volume(df["volume"], int(params["volume_days"])).to_numpy()
    prices = df["close"].to_numpy(dtype=float)
    low, high = float(params["oversold"]), float(params["overbought"])
    min_vol, max_days = float(params["min_relative_volume"]), int(params["max_hold_days"])

    position, reasons = [], []
    in_position, days = False, 0
    for c, kn, kb, m, rv in zip(prices, k_now, k_before, average, rel_vol):
        why = ""
        data_ok = not (np.isnan(kn) or np.isnan(kb) or np.isnan(m) or np.isnan(rv))
        if in_position:
            days += 1
            if not data_ok:
                in_position, why = False, "exit: insufficient data"
            elif kn > high:
                in_position, why = False, f"exit: %K {kn:.0f} above {high:g}"
            elif days >= max_days:
                in_position, why = False, f"exit: {days} days in position"
            elif c < m:
                in_position, why = False, "exit: close below the trend average"
            if not in_position:
                days = 0
        elif data_ok and kb < low <= kn and c > m and rv >= min_vol:
            in_position, days, why = True, 0, f"entry: %K back above {low:g}, volume {rv:.1f}x, uptrend"
        position.append(int(in_position))
        reasons.append(why)
    return signals_frame(df.index, position, reasons)
