"""Creates reports/backtest_report.html (prompt 11.2).

Usage:  python scripts/build_backtest_report.py [--example]
It runs the backtest of the active components (or of the example ones with --example). If there are
no components, it builds the report on a SYNTHETIC case declared as such, only to check the page.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from run_backtest import run_components  # noqa: E402
from tsystem.backtest.backtest_report import build_backtest_report  # noqa: E402
from tsystem.backtest.engine import Component, run_backtest  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402


def _synthetic_case(cfg: dict):
    """Invented prices (random walk, fixed seed) and an alternating signal: ONLY for the page."""
    rng = np.random.default_rng(42)
    dates = pd.bdate_range("2021-01-04", periods=504)
    close = 100 * np.cumprod(1 + rng.normal(0.0003, 0.01, len(dates)))
    open_ = np.r_[100, close[:-1]]
    prices = pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * 1.005,
                           "low": np.minimum(open_, close) * 0.995, "close": close}, index=dates)
    weights = pd.DataFrame({"SYNT": ((np.arange(len(dates)) // 10) % 2) * 0.5}, index=dates)
    return run_backtest([Component("synthetic", weights, 5)], {"SYNT": prices}, cfg)


def main() -> int:
    parser = argparse.ArgumentParser(description="HTML report of the backtest")
    parser.add_argument("--example", action="store_true", help="uses the example core and sleeve")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        outcome = run_components(cfg, args.example)
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1
    if outcome is None:
        result = _synthetic_case(cfg)
        note = "WARNING: SYNTHETIC CASE with invented prices, only to check the page."
        print("No active component: report built on a SYNTHETIC case declared as such.")
    else:
        result = outcome[0]
        note = "EXAMPLE MODE: the book's example components." if args.example else ""
    try:
        from tsystem.backtest.acceptance import backtester_validated
        validated = backtester_validated()
    except ImportError:
        validated = False
    page = build_backtest_report(result, cfg, note, validated)
    target = ROOT / "reports" / "backtest_report.html"
    target.parent.mkdir(exist_ok=True)
    target.write_text(page, encoding="utf-8")
    print(f"Report saved in {target.relative_to(ROOT)} ({target.stat().st_size // 1024} KB).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
