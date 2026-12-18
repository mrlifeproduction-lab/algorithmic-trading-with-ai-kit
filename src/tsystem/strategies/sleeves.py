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

class _SignalFunctions(dict):
    """The explicit map type → function, plus the types «custom:<id>» that point to a checked folder strategy.

    The folder strategy is the SAME function in backtest and paper (rule 1). A custom type that does not pass the
    loader checks is not in the map: it raises the same clear error as an unwritten type, never a fallback."""

    def _custom(self, key: object):
        from tsystem.strategies import plugins
        if not (isinstance(key, str) and key.startswith(plugins.CUSTOM_PREFIX)):
            return None
        try:
            plugin = plugins.get_plugin(key[len(plugins.CUSTOM_PREFIX):])
        except plugins.PluginError:
            return None
        return plugin.signal_function() if plugin.loadable else None

    def __contains__(self, key: object) -> bool:
        return dict.__contains__(self, key) or self._custom(key) is not None

    def __missing__(self, key: str):
        function = self._custom(key)
        if function is None:
            raise KeyError(key)
        return function


SIGNAL_FUNCTIONS: dict[str, Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]] = _SignalFunctions({
    "dip_buy": dip_buy_signal,
    "breakout": breakout_signal,
})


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
