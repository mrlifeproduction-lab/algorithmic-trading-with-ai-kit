"""Weekly report (prompt 16.3). READ ONLY on the system: it changes no rule, no configuration, no state, no order.

Run:   python scripts/weekly_report.py [--week-end YYYY-MM-DD]
       python scripts/weekly_report.py --if-due     (for the scheduler: produced once, after the last session of the week)
Writes reports/weekly_<year>-W<nn>.md, reports/weekly_input.json and, append only, logs/cycles.csv.
Exit code: 0 done (or not due); 3 configuration error.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import BrokerError  # noqa: E402
from tsystem.execution.due import log_scheduler  # noqa: E402
from tsystem.monitoring import weekly  # noqa: E402


def default_factory(cfg, root):
    return AlpacaPaperBroker.from_environment(cfg, root)


def main(argv: list[str] | None = None, root: Path = ROOT, factory=default_factory, now: datetime | None = None,
         signal_functions=None) -> int:
    parser = argparse.ArgumentParser(description="Weekly report (read only).")
    parser.add_argument("--week-end", help="last day of the week to report, YYYY-MM-DD (default: last completed session)")
    parser.add_argument("--if-due", action="store_true", help="for the scheduler: only after the last session of the week, once")
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    is_trading_day = None
    try:
        is_trading_day = factory(cfg, root).is_trading_day
    except BrokerError as exc:
        print(f"NOTE: broker calendar not available ({exc}). Only weekdays are known, not holidays.")
    week_end = args.week_end
    if args.if_due:
        calendar = is_trading_day or (lambda d: d.weekday() < 5)
        due, reason, end = weekly.weekly_due(cfg, now, root, calendar)
        log_scheduler(root, "weekly_report.py", f"{'due' if due else 'not due'}: {reason}", now)
        if not due:
            print(f"Not due: {reason}")
            return 0
        week_end = end.isoformat()
    report = weekly.weekly_report(cfg, week_end, root, is_trading_day, signal_functions=signal_functions, now=now)
    print("\n".join(report.markdown.splitlines()[:25]))
    print(f"Written: {report.md_path} and {report.json_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
