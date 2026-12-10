"""Esegue il collaudo del backtester (prompt 11.3).

Uso:  python scripts/run_collaudo.py
Salva reports/collaudo_backtester.json, reports/collaudo_backtester.md e
state/backtester_validated.json. Termina con codice diverso da zero se un test fallisce.
Va ripetuto dopo ogni modifica a backtest/engine.py, costs.py, metrics.py o signals/rules.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest.collaudo import run_collaudo  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402


def main() -> int:
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"ERRORE: {exc}")
        return 1
    print("Collaudo in corso su prezzi sintetici (circa 10 secondi)...")
    r = run_collaudo(cfg, RADICE)
    for e in r["esiti"]:
        print(f"  Test {e['test']} — {e['nome']}: {'superato' if e['superato'] else 'NON SUPERATO'}")
        for k, v in e.items():
            if k not in ("test", "nome", "superato"):
                print(f"      {k}: {v:.4f}" if isinstance(v, float) else f"      {k}: {v}")
    print("\nEsito complessivo:", "COLLAUDATO" if r["superato"] else "NON COLLAUDATO")
    print("Rapporto: reports/collaudo_backtester.md — stato: state/backtester_validated.json")
    print("«Collaudato» significa che il motore calcola ciò che dichiara, non che le strategie funzionano.")
    return 0 if r["superato"] else 1


if __name__ == "__main__":
    sys.exit(main())
