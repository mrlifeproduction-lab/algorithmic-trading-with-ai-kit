"""Esegue lo studio descrittivo degli asset (prompt 6.1).

Uso:  python scripts/run_asset_study.py
Salva reports/asset_study.csv, reports/asset_correlation.csv,
reports/asset_correlation_benchmark_down.csv e aggiunge una riga a docs/experiments.csv.
Ogni esecuzione è un tentativo registrato, anche con parametri uguali.
"""
from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.analysis.asset_study import run_asset_study, study_params  # noqa: E402
from tsystem.config.config import ConfigError, fingerprint, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402

COLONNE_PRINCIPALI = ["mom_n", "mom_etichetta", "rev_n", "rev_etichetta", "divario_trend",
                      "rapporto_volatile_calmo", "difensivo", "etichetta"]


def registra_tentativo(parametri: str, impronta: str, note: str) -> None:
    """Aggiunge una riga a docs/experiments.csv (id progressivo)."""
    percorso = RADICE / "docs" / "experiments.csv"
    with percorso.open(encoding="utf-8") as f:
        righe = list(csv.reader(f))
    nuovo_id = len(righe)  # la prima riga è l'intestazione
    with percorso.open("a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow([nuovo_id, datetime.now().isoformat(timespec="seconds"), "asset_study",
                                "selezione", parametri, impronta, "eseguito", note])


def main() -> int:
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        tabella, corr, corr_giu, avvisi = run_asset_study(cfg)
    except (ConfigError, FileNotFoundError, DataIntegrityError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    for avviso in avvisi:
        print(avviso)

    cartella = RADICE / "reports"
    tabella.to_csv(cartella / "asset_study.csv")
    corr.to_csv(cartella / "asset_correlation.csv")
    corr_giu.to_csv(cartella / "asset_correlation_benchmark_down.csv")

    p = study_params(cfg)
    parametri = "; ".join(f"{k}={v}" for k, v in sorted(p.items()))
    registra_tentativo(parametri, fingerprint(cfg, RADICE), f"{len(tabella)} ticker")

    import pandas as pd
    with pd.option_context("display.width", 160, "display.max_columns", 20, "display.precision", 3):
        ordinata = tabella.reset_index().sort_values(["etichetta", "ticker"]).set_index("ticker")
        print(ordinata[COLONNE_PRINCIPALI])
    print("\nStudio DESCRITTIVO del passato (finestra di selezione): non è una previsione.")
    print("Salvati: reports/asset_study.csv, reports/asset_correlation.csv, "
          "reports/asset_correlation_benchmark_down.csv; riga aggiunta a docs/experiments.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
