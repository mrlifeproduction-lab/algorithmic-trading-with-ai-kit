"""Builds reports/dashboard.html (prompt 16.1). Read only: it never trades and never touches the broker.

Run:   python scripts/build_dashboard.py
Then double-click reports/dashboard.html. Exit code: 0 done; 3 configuration error.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.monitoring.dashboard import build_dashboard  # noqa: E402


def main(root: Path = ROOT) -> int:
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    print(f"Dashboard written: {build_dashboard(cfg, root)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
