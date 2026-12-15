"""Morning check (prompt 15.1): verifies the executions, updates the state with the real prices, places the stops.

Usage:  python scripts/run_morning.py [--dry-run] [--force] [--date YYYY-MM-DD]

Exit codes: 0 ok / nothing to do / already done / already running; 2 blocked for safety; 3 unexpected error.
It works only on the PAPER account.
"""
from __future__ import annotations

import sys

from _runner_cli import ROOT, clock_for, load, make_broker, parse, report  # noqa: E402

from tsystem.execution.runner import run_morning  # noqa: E402


def main() -> int:
    args = parse("Morning check: executions, real prices, stops (paper account only)")
    cfg = load()
    if cfg is None:
        return 1
    broker = make_broker(cfg)
    if broker is None:
        return 2
    result = run_morning(cfg, broker, now=clock_for(cfg, args.date, "morning"), dry_run=args.dry_run,
                         force=args.force, root=ROOT)
    return report(result)


if __name__ == "__main__":
    sys.exit(main())
