"""Status of the lock window and of the trials (prompt 12.1).

Usage:  python scripts/show_lock_status.py
Shows how many times the lock window was read («one look» reads), which decisions,
which ones are «burned» and how many trials there are in docs/experiments.csv. It reads no data.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.learning.experiment_log import experiments_summary  # noqa: E402


def main() -> int:
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        status = lock_summary(cfg)
    except (ConfigError, LockLedgerError) as exc:
        print(f"ERROR: {exc}")
        return 1
    print("LOCK WINDOW")
    print(f"  Reads («one look»): {status['reads']}")
    print(f"  Refused read attempts: {status['refused_attempts']}")
    print(f"  Burned decisions: {', '.join(status['decisions_burned']) or 'none'}")
    if status["decisions_read"]:
        print(pd.DataFrame(status["decisions_read"]).to_string(index=False))
    trials = experiments_summary(cfg)
    print(f"\nTRIALS RECORDED in docs/experiments.csv: {int(trials['trials'].sum()) if len(trials) else 0}")
    if len(trials):
        print(trials.to_string(index=False))
    print("\nThe more trials you run, the easier it is to find by chance a result that looks good.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
