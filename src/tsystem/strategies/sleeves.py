"""Sleeve strategies (prompt 9.1). Thin class on top of signals/rules.py.

The signal function is chosen from an EXPLICIT MAP type → function: a type allowed
by the registry but not yet implemented (for example «screener») raises a clear error,
never a fallback to another rule.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd

from tsystem.signals.rules import breakout_signal, dip_buy_signal

SIGNAL_FUNCTIONS: dict[str, Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]] = {
    "dip_buy": dip_buy_signal,
    "breakout": breakout_signal,
}


@dataclass
class SleeveStrategy:
    """A sleeve. `info`: id, type, state, enabled, tickers, params, stop_pct."""

    info: dict[str, Any]

    def signal_function(self) -> Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]:
        kind = self.info["type"]
        if kind not in SIGNAL_FUNCTIONS:
            raise NotImplementedError(
                f"The strategy type «{kind}» ({self.info['id']}) is allowed by the registry but its rules "
                "are not yet written in signals/rules.py. It stays switched off until they exist."
            )
        return SIGNAL_FUNCTIONS[kind]

    def signals(self, data: dict[str, pd.DataFrame], force: bool = False) -> dict[str, pd.DataFrame]:
        """Signals for every ticker of the strategy. Switched off (enabled: false) → no signals,
        unless force=True, used only by the calculation tests."""
        if not self.info.get("enabled", False) and not force:
            return {}
        function = self.signal_function()
        result = {}
        for ticker in self.info.get("tickers") or []:
            if ticker not in data:
                raise KeyError(f"The prices of {ticker} are missing for the strategy {self.info['id']}.")
            result[ticker] = function(data[ticker], self.info["params"])
        return result
