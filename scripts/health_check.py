"""Health check of the system (prompt 15.3). It only reads: it never trades.

Run:   python scripts/health_check.py            (problems are printed and, if serious, sent as alerts)
       python scripts/health_check.py --summary  (also sends the daily summary)
       python scripts/health_check.py --if-due   (for the scheduler: always due; writes logs/scheduler.log)
Exit code: 0 no serious problem; 2 at least one serious problem (CRITICAL); 3 the check could not run.
The calendar is the one of the paper broker when the keys are present; otherwise only weekdays are known and
the output says so (a holiday could look like a missing cycle).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import BrokerError  # noqa: E402
from tsystem.execution.due import log_scheduler  # noqa: E402
from tsystem.monitoring import alerts, events  # noqa: E402
from tsystem.monitoring.health import check_health, has_serious  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Health check of the trading system (read only).")
    parser.add_argument("--summary", action="store_true", help="also send the daily summary")
    parser.add_argument("--if-due", action="store_true", help="for the scheduler: the health check is always due")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    manager = alerts.install(cfg, ROOT)
    broker = None
    try:
        broker = AlpacaPaperBroker.from_environment(cfg, ROOT)
    except BrokerError as exc:
        print(f"NOTE: broker calendar not available ({exc}). Only weekdays are known, not holidays.")
    problems = check_health(cfg, root=ROOT, is_trading_day=broker.is_trading_day if broker else None)
    if not problems:
        print("HEALTH OK: no problem found.")
    for p in problems:
        print(f"[{p.severity}] {p.code}: {p.message}")
        if p.severity in ("WARNING", "CRITICAL"):
            events.emit(p.severity, p.code, p.message)   # the alerts handler decides what is sent (dedup, limits)
    if args.summary:
        change = None
        if broker is not None:
            try:
                account = broker.get_account()
                change = (account.equity / account.last_equity - 1) * 100 if account.last_equity else None
            except BrokerError:
                change = None
        outcome = manager.send_daily_summary(change)
        print(f"Daily summary: {'sent' if outcome.sent else 'not sent'} ({outcome.detail})")
    code = 2 if has_serious(problems) else 0
    if args.if_due:
        log_scheduler(ROOT, "health_check.py", f"{len(problems)} problems, serious: {has_serious(problems)} (code {code})")
    return code


if __name__ == "__main__":
    sys.exit(main())
