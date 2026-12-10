"""Stato della finestra bloccata e dei tentativi (prompt 12.1).

Uso:  python scripts/show_lock_status.py
Mostra quante volte è stata letta la finestra bloccata («colpi d'occhio»), quali decisioni,
quali sono «bruciate» e quanti tentativi ci sono in docs/experiments.csv. Non legge alcun dato.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.learning.experiment_log import experiments_summary  # noqa: E402


def main() -> int:
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        stato = lock_summary(cfg)
    except (ConfigError, LockLedgerError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    print("FINESTRA BLOCCATA")
    print(f"  Letture («colpi d'occhio»): {stato['letture']}")
    print(f"  Tentativi di lettura rifiutati: {stato['tentativi_rifiutati']}")
    print(f"  Decisioni bruciate: {', '.join(stato['decisioni_bruciate']) or 'nessuna'}")
    if stato["decisioni_lette"]:
        print(pd.DataFrame(stato["decisioni_lette"]).to_string(index=False))
    tentativi = experiments_summary(cfg)
    print(f"\nTENTATIVI REGISTRATI in docs/experiments.csv: {int(tentativi['tentativi'].sum()) if len(tentativi) else 0}")
    if len(tentativi):
        print(tentativi.to_string(index=False))
    print("\nPiù tentativi si fanno, più è facile trovare per caso un risultato che sembra buono.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
