"""Mostra i regimi per ticker (prompt 7.1).

Uso:  python scripts/show_regimes.py
L'ultima data è la FINE DELLA FINESTRA DI SELEZIONE, non oggi: è voluto.
Salva reports/regimes_summary.csv e reports/regimes_latest.csv.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.analysis.regimes import build_regimes  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402


def main() -> int:
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        _, sintesi, recenti = build_regimes(cfg, cartella_report=RADICE / "reports")
    except (ConfigError, FileNotFoundError, DataIntegrityError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    with pd.option_context("display.width", 160, "display.max_columns", 10, "display.precision", 1):
        print("Regime all'ultima data della finestra di selezione:")
        print(recenti)
        print("\nRiepilogo nella finestra di selezione (% di giorni e cambi di trend all'anno):")
        print(sintesi)
    print("\nSalvati: reports/regimes_summary.csv, reports/regimes_latest.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
