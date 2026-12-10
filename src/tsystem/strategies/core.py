"""Strategia del core: rotazione motore/rifugio con interruttore di trend (prompt 9.1).

Classe sottile: le regole stanno in signals/rules.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from tsystem.signals.rules import core_target


@dataclass
class CoreStrategy:
    """Il core. `info` contiene id, tipo, stato e parametri."""

    info: dict[str, Any]
    cfg: dict[str, Any] = field(repr=False)

    def signals(self, data: dict[str, pd.DataFrame], engine: str | None = None,
                safe: str | None = None) -> pd.DataFrame:
        """Target del core. Motore e rifugio vengono da strategies.yaml, salvo indicarli qui."""
        engine = engine or self.info["params"].get("engine")
        safe = safe or self.info["params"].get("safe")
        if not engine or not safe:
            raise ValueError("Il core non ha ancora motore e rifugio: si scelgono nel prompt 13.1. "
                             "Per una prova indica engine e safe esplicitamente.")
        for ticker in (engine, safe):
            if ticker not in data:
                raise KeyError(f"Mancano i prezzi di {ticker} per il core.")
        return core_target(data[engine], data[safe], self.cfg)
