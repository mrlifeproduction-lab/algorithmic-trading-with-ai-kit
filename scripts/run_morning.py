"""Morning check (prompt 15.1): verifies the executions, updates the state with the real prices, places the stops.

Usage:  python scripts/run_morning.py [--dry-run] [--force] [--date YYYY-MM-DD] [--if-due]

--if-due: (for the scheduler) act only if it is the right moment in the market time zone, the check is not already
          completed and the previous evening cycle is present; otherwise print «not due: <reason>» and exit 0.

Exit codes: 0 ok / nothing to do / already done / already running; 2 blocked for safety; 3 unexpected error.
It works on the account of the current mode: PAPER unless you switched GO LIVE on (docs/decisions/live_mode.md).
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone

from _runner_cli import ROOT, clock_for, load, make_broker, parse, report  # noqa: E402

from tsystem.execution.broker_base import BrokerError  # noqa: E402
from tsystem.execution.due import gate, log_scheduler  # noqa: E402
from tsystem.execution.runner import run_morning  # noqa: E402
from tsystem.monitoring import alerts  # noqa: E402


def main() -> int:
    if_due = "--if-due" in sys.argv
    if if_due:
        sys.argv.remove("--if-due")
    args = parse("Morning check: executions, real prices, stops (paper account only)")
    cfg = load()
    if cfg is None:
        return 1
    broker = make_broker(cfg)
    if broker is None:
        if if_due:
            log_scheduler(ROOT, "run_morning.py", "error: broker not available")
        return 2
    alerts.install(cfg, ROOT, send_alerts=not args.dry_run)
    now = clock_for(cfg, args.date, "morning")
    if if_due:
        try:
            if not gate("morning", "run_morning.py", cfg, broker, now or datetime.now(timezone.utc), ROOT).due:
                return 0
        except BrokerError as exc:
            print(f"Broker not available: {exc}")
            log_scheduler(ROOT, "run_morning.py", "error: broker not available")
            return 2
    result = run_morning(cfg, broker, now=now, dry_run=args.dry_run, force=args.force, root=ROOT)
    code = report(result)
    if if_due:
        log_scheduler(ROOT, "run_morning.py", f"{result.status}: {result.message} (code {code})")
    return code


if __name__ == "__main__":
    sys.exit(main())
