"""Crea reports/backtest_report.html (prompt 11.2).

Uso:  python scripts/build_backtest_report.py [--esempio]
Esegue il backtest dei componenti attivi (o di quelli di esempio con --esempio). Se non ci sono
componenti, crea il report su un caso SINTETICO dichiarato tale, solo per controllare la pagina.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "scripts"))

from run_backtest import esegui  # noqa: E402
from tsystem.backtest.backtest_report import build_backtest_report  # noqa: E402
from tsystem.backtest.engine import Component, run_backtest  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402


def _caso_sintetico(cfg: dict):
    """Prezzi inventati (passeggiata casuale, seme fisso) e un segnale alternato: SOLO per la pagina."""
    rng = np.random.default_rng(42)
    date = pd.bdate_range("2021-01-04", periods=504)
    chiusura = 100 * np.cumprod(1 + rng.normal(0.0003, 0.01, len(date)))
    apertura = np.r_[100, chiusura[:-1]]
    prezzi = pd.DataFrame({"open": apertura, "high": np.maximum(apertura, chiusura) * 1.005,
                           "low": np.minimum(apertura, chiusura) * 0.995, "close": chiusura}, index=date)
    pesi = pd.DataFrame({"SINT": ((np.arange(len(date)) // 10) % 2) * 0.5}, index=date)
    return run_backtest([Component("sintetico", pesi, 5)], {"SINT": prezzi}, cfg)


def main() -> int:
    parser = argparse.ArgumentParser(description="Report HTML del backtest")
    parser.add_argument("--esempio", action="store_true", help="usa core e satellite di esempio")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        esito = esegui(cfg, args.esempio)
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    if esito is None:
        risultato = _caso_sintetico(cfg)
        nota = "ATTENZIONE: CASO SINTETICO con prezzi inventati, solo per controllare la pagina."
        print("Nessun componente attivo: report creato su un caso SINTETICO dichiarato tale.")
    else:
        risultato = esito[0]
        nota = "MODALITÀ ESEMPIO: componenti di esempio del libro." if args.esempio else ""
    try:
        from tsystem.backtest.collaudo import backtester_validated
        collaudato = backtester_validated()
    except ImportError:
        collaudato = False
    pagina = build_backtest_report(risultato, cfg, nota, collaudato)
    destinazione = RADICE / "reports" / "backtest_report.html"
    destinazione.parent.mkdir(exist_ok=True)
    destinazione.write_text(pagina, encoding="utf-8")
    print(f"Report salvato in {destinazione.relative_to(RADICE)} ({destinazione.stat().st_size // 1024} KB).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
