"""Loads and validates the configuration, then prints and saves the fingerprint (prompt 4.4).

Run with the environment active:  python scripts/show_fingerprint.py
Saves the fingerprint in reports/fingerprint.txt.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, fingerprint, load_config, validate_config  # noqa: E402


def main() -> int:
    """Returns 0 if the configuration is valid, 1 otherwise."""
    try:
        config = load_config(ROOT)
        warns = validate_config(config)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    for warn in warns:
        print(warn)
    fp = fingerprint(config, ROOT)
    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    (folder / "fingerprint.txt").write_text(
        f"{fp}  {datetime.now().isoformat(timespec='seconds')}\n", encoding="utf-8"
    )
    print("Configuration valid.")
    print(f"Fingerprint: {fp}  (saved in reports/fingerprint.txt)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
