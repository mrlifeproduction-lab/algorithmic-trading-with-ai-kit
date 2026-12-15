"""Compares the paper account with the backtest redone on the operational data (prompt 16.2). Read only.

Run:   python scripts/compare_paper_backtest.py [--start YYYY-MM-DD] [--end YYYY-MM-DD]
Saves reports/compare_<end date>.csv and .html. Never reads the lock window, never touches the broker or the state.
Exit code: 0 done; 2 no paper data yet or backtester not validated; 3 configuration error.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.monitoring import compare  # noqa: E402


def main(argv: list[str] | None = None, root: Path = ROOT, signal_functions=None) -> int:
    parser = argparse.ArgumentParser(description="Paper against backtest (read only).")
    parser.add_argument("--start")
    parser.add_argument("--end")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    try:
        res = compare.compare_paper_backtest(cfg, args.start, args.end, root=root, signal_functions=signal_functions)
    except BacktesterNotValidated as exc:
        print(f"ERROR: {exc}")
        return 2
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 2
    if res.start is None:
        print("No paper trade yet: nothing to compare. " + "; ".join(res.reasons))
        return 2
    out = root / "reports"
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"compare_{res.end}"
    compare.trade_table(res).to_csv(stem.with_suffix(".csv"), index=False)
    stem.with_suffix(".html").write_text(compare.report_html(res), encoding="utf-8")
    print(f"Period {res.start} to {res.end}: judgement «{res.judgement}» ({'; '.join(res.reasons)})")
    print(res.groups.round(2).to_string(index=False))
    print(f"Written: {stem}.csv and {stem}.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
