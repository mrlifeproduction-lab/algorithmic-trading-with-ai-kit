"""The list of the indicators built into the kit, for the interface (the «Indicators» page) and for the book.

It lists what a strategy can import from tsystem.signals.indicators and tsystem.signals.library. The text of each
entry is the first line of the docstring of the function, so the list cannot drift away from the code. Functions that
look ahead by construction (forward_return) or that are only helpers are NOT listed.
"""
from __future__ import annotations

import inspect
from typing import Any

from tsystem.signals import indicators, library

# name -> (module, category). Categories: trend, oscillator, volatility, volume, other.
BUILTIN: dict[str, tuple[Any, str]] = {
    "sma": (indicators, "trend"), "ema": (indicators, "trend"), "macd": (library, "trend"),
    "rsi": (indicators, "oscillator"), "stochastic": (library, "oscillator"), "williams_r": (library, "oscillator"),
    "cci": (library, "oscillator"), "roc": (indicators, "oscillator"),
    "atr": (indicators, "volatility"), "bollinger": (library, "volatility"), "donchian": (library, "volatility"),
    "rolling_vol": (indicators, "volatility"),
    "rolling_max": (indicators, "other"), "rolling_min": (indicators, "other"),
    "obv": (library, "volume"), "relative_volume": (library, "volume"), "rolling_vwap": (library, "volume"),
    "money_flow_index": (library, "volume"),
}


def builtin_indicators() -> list[dict[str, Any]]:
    """The built-in indicators: id, category, what it does (first line), the inputs it needs and its parameters with the default values."""
    out = []
    for name, (module, category) in BUILTIN.items():
        function = getattr(module, name)
        doc = inspect.getdoc(function) or ""
        signature = inspect.signature(function).parameters.values()
        # what it reads (a Series of prices, returns or volume) versus the numbers you choose; a number without a
        # default value (for example the window n of sma) is listed with None: the strategy must give it
        inputs = [p.name for p in signature if "Series" in str(p.annotation)]
        params = {p.name: (None if p.default is inspect.Parameter.empty else p.default)
                  for p in signature if "Series" not in str(p.annotation)}
        out.append({"id": name, "name": name, "kind": "built-in", "category": category,
                    "description": doc.split("\n\n")[0].replace("\n", " ").strip(),
                    "inputs": inputs, "params": params, "import": f"from {module.__name__} import {name}"})
    return sorted(out, key=lambda i: (i["category"], i["id"]))
