"""Runs the acceptance test of the backtester (prompt 11.3).

Usage:  python scripts/run_acceptance.py
Saves reports/backtester_acceptance.json, reports/backtester_acceptance.md and
state/backtester_validated.json. Exits with a non-zero code if a test fails.
It must be repeated after every change to backtest/engine.py, costs.py, metrics.py or signals/rules.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest.acceptance import run_acceptance  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402


def main() -> int:
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"ERROR: {exc}")
        return 1
    print("Acceptance test running on synthetic prices (about 10 seconds)...")
    r = run_acceptance(cfg, ROOT)
    for e in r["outcomes"]:
        print(f"  Test {e['test']} — {e['name']}: {'passed' if e['passed'] else 'NOT PASSED'}")
        for k, v in e.items():
            if k not in ("test", "name", "passed"):
                print(f"      {k}: {v:.4f}" if isinstance(v, float) else f"      {k}: {v}")
    print("\nOverall outcome:", "VALIDATED" if r["passed"] else "NOT VALIDATED")
    print("Report: reports/backtester_acceptance.md — state: state/backtester_validated.json")
    print("«Validated» means that the engine computes what it declares, not that the strategies work.")
    return 0 if r["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
