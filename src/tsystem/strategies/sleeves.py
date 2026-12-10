"""Strategie satellite (prompt 9.1). Classe sottile sopra signals/rules.py.

La funzione di segnale si sceglie da una MAPPA ESPLICITA tipo → funzione: un tipo ammesso
dal registro ma non ancora implementato (per esempio «screener») solleva un errore chiaro,
mai un ripiego su un'altra regola.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd

from tsystem.signals.rules import breakout_signal, dip_buy_signal

FUNZIONI_SEGNALE: dict[str, Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]] = {
    "dip_buy": dip_buy_signal,
    "breakout": breakout_signal,
}


@dataclass
class SleeveStrategy:
    """Un satellite. `info`: id, type, state, enabled, tickers, params, stop_pct."""

    info: dict[str, Any]

    def signal_function(self) -> Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]:
        tipo = self.info["type"]
        if tipo not in FUNZIONI_SEGNALE:
            raise NotImplementedError(
                f"Il tipo di strategia «{tipo}» ({self.info['id']}) è ammesso dal registro ma le sue regole "
                "non sono ancora scritte in signals/rules.py. Resta spenta finché non esistono."
            )
        return FUNZIONI_SEGNALE[tipo]

    def signals(self, data: dict[str, pd.DataFrame], force: bool = False) -> dict[str, pd.DataFrame]:
        """Segnali per ogni ticker della strategia. Spenta (enabled: false) → nessun segnale,
        salvo force=True, usato solo dai test di calcolo."""
        if not self.info.get("enabled", False) and not force:
            return {}
        funzione = self.signal_function()
        risultato = {}
        for ticker in self.info.get("tickers") or []:
            if ticker not in data:
                raise KeyError(f"Mancano i prezzi di {ticker} per la strategia {self.info['id']}.")
            risultato[ticker] = funzione(data[ticker], self.info["params"])
        return risultato
