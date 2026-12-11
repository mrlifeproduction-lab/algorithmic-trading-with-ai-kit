"""Runs the descriptive study of the assets (prompt 6.1).

Usage:  python scripts/run_asset_study.py
Saves reports/asset_study.csv, reports/asset_correlation.csv,
reports/asset_correlation_benchmark_down.csv and adds a row to docs/experiments.csv.
Every run is a recorded trial, even with the same parameters.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.analysis.asset_study import run_asset_study, study_params  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402
from tsystem.learning.experiment_log import log_experiment  # noqa: E402

MAIN_COLUMNS = ["mom_n", "mom_label", "rev_n", "rev_label", "trend_gap",
                "volatile_calm_ratio", "defensive", "label"]


def main() -> int:
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        table, corr, corr_down, warns = run_asset_study(cfg)
    except (ConfigError, FileNotFoundError, DataIntegrityError) as exc:
        print(f"ERROR: {exc}")
        return 1
    for warn in warns:
        print(warn)

    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    table.to_csv(folder / "asset_study.csv")
    corr.to_csv(folder / "asset_correlation.csv")
    corr_down.to_csv(folder / "asset_correlation_benchmark_down.csv")

    p = study_params(cfg)
    params = "; ".join(f"{k}={v}" for k, v in sorted(p.items()))
    log_experiment(cfg, "asset_study", "selection", params, "run", f"{len(table)} tickers", root=ROOT)

    with pd.option_context("display.width", 160, "display.max_columns", 20, "display.precision", 3):
        ordered = table.reset_index().sort_values(["label", "ticker"]).set_index("ticker")
        print(ordered[MAIN_COLUMNS])
    print("\nDESCRIPTIVE study of the past (selection window): it is not a forecast.")
    print("Saved: reports/asset_study.csv, reports/asset_correlation.csv, "
          "reports/asset_correlation_benchmark_down.csv; row added to docs/experiments.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
