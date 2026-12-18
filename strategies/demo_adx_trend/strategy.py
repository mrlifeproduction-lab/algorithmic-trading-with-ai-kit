"""TEACHING EXAMPLE, NOT VALIDATED: follow a strong trend, with the custom indicator demo_adx."""
from __future__ import annotations

import numpy as np

from tsystem.signals.custom import indicator
from tsystem.signals.library import signals_frame


def signal(df, params):
    values = indicator("demo_adx", df, {"n": params["adx_n"]})   # a table: adx, plus_di, minus_di
    adx = values["adx"].to_numpy()
    plus_di = values["plus_di"].to_numpy()
    minus_di = values["minus_di"].to_numpy()
    enter, leave = float(params["enter_above"]), float(params["exit_below"])

    position, reasons = [], []
    in_position = False
    for a, p, m in zip(adx, plus_di, minus_di):
        why = ""
        data_ok = not (np.isnan(a) or np.isnan(p) or np.isnan(m))
        if in_position:
            if not data_ok:
                in_position, why = False, "exit: insufficient data"
            elif a < leave:
                in_position, why = False, f"exit: ADX {a:.1f} below {leave:g}"
            elif m > p:
                in_position, why = False, "exit: downward pressure above upward pressure"
        elif data_ok and a > enter and p > m:
            in_position, why = True, f"entry: ADX {a:.1f} above {enter:g}, +DI above -DI"
        position.append(int(in_position))
        reasons.append(why)
    return signals_frame(df.index, position, reasons)
