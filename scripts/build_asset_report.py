"""Creates the HTML report of the asset study (prompt 6.2).

Usage:  python scripts/build_asset_report.py
Then open reports/asset_study.html with a double click.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.analysis.asset_report import write_asset_report  # noqa: E402
from tsystem.config.config import ConfigError, fingerprint, load_config, validate_config  # noqa: E402


def main() -> int:
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        path = write_asset_report(ROOT, cfg, fingerprint(cfg, ROOT))
    except (ConfigError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}")
        return 1
    print(f"Report created: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
