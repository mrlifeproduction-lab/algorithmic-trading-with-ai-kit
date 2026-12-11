"""Shows the regimes per ticker (prompt 7.1).

Usage:  python scripts/show_regimes.py
The last date is the END OF THE SELECTION WINDOW, not today: this is intended.
Saves reports/regimes_summary.csv and reports/regimes_latest.csv.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.analysis.regimes import build_regimes  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402


def main() -> int:
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        _, overview, recent = build_regimes(cfg, report_folder=ROOT / "reports")
    except (ConfigError, FileNotFoundError, DataIntegrityError) as exc:
        print(f"ERROR: {exc}")
        return 1
    with pd.option_context("display.width", 160, "display.max_columns", 10, "display.precision", 1):
        print("Regime at the last date of the selection window:")
        print(recent)
        print("\nSummary in the selection window (% of days and trend switches per year):")
        print(overview)
    print("\nSaved: reports/regimes_summary.csv, reports/regimes_latest.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
