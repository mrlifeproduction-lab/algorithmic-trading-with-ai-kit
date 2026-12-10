"""Crea il report HTML dello studio degli asset (prompt 6.2).

Uso:  python scripts/build_asset_report.py
Poi apri reports/asset_study.html con un doppio clic.
"""
from __future__ import annotations

import sys
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.analysis.asset_report import write_asset_report  # noqa: E402
from tsystem.config.config import ConfigError, fingerprint, load_config, validate_config  # noqa: E402


def main() -> int:
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        percorso = write_asset_report(RADICE, cfg, fingerprint(cfg, RADICE))
    except (ConfigError, FileNotFoundError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    print(f"Report creato: {percorso}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
