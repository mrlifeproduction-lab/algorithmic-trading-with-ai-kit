"""Core strategy: engine/safe rotation with a trend switch (prompt 9.1).

Thin class: the rules live in signals/rules.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from tsystem.signals.rules import core_target


@dataclass
class CoreStrategy:
    """The core. `info` contains id, type, state and parameters."""

    info: dict[str, Any]
    cfg: dict[str, Any] = field(repr=False)

    def signals(self, data: dict[str, pd.DataFrame], engine: str | None = None,
                safe: str | None = None) -> pd.DataFrame:
        """Target of the core. Engine and safe asset come from strategies.yaml, unless given here."""
        engine = engine or self.info["params"].get("engine")
        safe = safe or self.info["params"].get("safe")
        if not engine or not safe:
            raise ValueError("The core has no engine and safe asset yet: they are chosen in prompt 13.1. "
                             "For a trial pass engine and safe explicitly.")
        for ticker in (engine, safe):
            if ticker not in data:
                raise KeyError(f"The prices of {ticker} are missing for the core.")
        return core_target(data[engine], data[safe], self.cfg)
