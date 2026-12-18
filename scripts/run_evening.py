"""Evening cycle (prompt 15.1): decides on the last closed session and queues the orders for the next open.

Usage:  python scripts/run_evening.py [--dry-run] [--force] [--date YYYY-MM-DD] [--if-due]
        python scripts/run_evening.py --example [--dry-run]

--if-due:  (for the scheduler) act only if it is the right moment in the market time zone and the cycle is not
           already completed; otherwise print «not due: <reason>» and exit 0. Every run writes logs/scheduler.log.
--dry-run: nothing is sent or canceled and the real state is not modified (the broker is only read).
--example: SYNTHETIC data and a fake in-memory broker, in a temporary folder: no keys, no network, nothing real
           is touched. It shows the eleven steps and the content of logs/last_run.json.
Exit codes: 0 ok / nothing to do / already done / already running; 2 blocked for safety; 3 unexpected error.
It works on the account of the current mode: PAPER unless you switched GO LIVE on (docs/decisions/live_mode.md). Data: data/operational is updated with the free provider.
"""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _runner_cli import ROOT, clock_for, load, make_broker, parse, report  # noqa: E402

from tsystem.data.providers import YahooProvider  # noqa: E402
from tsystem.execution.broker_base import BrokerError  # noqa: E402
from tsystem.execution.due import gate, log_scheduler  # noqa: E402
from tsystem.execution.runner import run_evening, session_time  # noqa: E402
from tsystem.monitoring import alerts, events  # noqa: E402


def run_example(cfg: dict, dry_run: bool) -> int:
    """Complete evening cycle on SYNTHETIC data and a fake broker, inside a temporary folder."""
    from dry_run import example_setup

    from tsystem.execution.broker_base import MarketClock
    cfg, data, broker = example_setup(cfg, 10_000.0)
    session = max(df.index[-1] for df in data.values()).date()
    now = (session_time(cfg, session, "market_close_time") + timedelta(minutes=60))
    next_open = session_time(cfg, session + timedelta(days=3 if session.weekday() == 4 else 1), "market_open_time")
    broker.clock = MarketClock(is_open=False, next_open=next_open, next_close=next_open + timedelta(hours=6.5),
                               timestamp=now)
    with tempfile.TemporaryDirectory(prefix="tsystem-example-") as folder:
        root = Path(folder)
        print("SYNTHETIC example: invented prices, fake in-memory broker, temporary folder (nothing real is touched).")
        result = run_evening(cfg, broker, now=now, dry_run=dry_run, root=root,
                             data_source=lambda s: {t: df.loc[:s.isoformat()] for t, df in data.items()})
        code = report(result)
        print("--- events (logs/events.jsonl) ---")
        for line in (root / "logs" / "events.jsonl").read_text(encoding="utf-8").splitlines():
            print(line)
        print("--- logs/last_run.json ---")
        print((root / "logs" / "last_run.json").read_text(encoding="utf-8"))
        print(f"Orders present at the fake broker: {len(broker.orders)}")
    events.configure(ROOT)
    return code


def main() -> int:
    example = "--example" in sys.argv
    if example:
        sys.argv.remove("--example")
    if_due = "--if-due" in sys.argv
    if if_due:
        sys.argv.remove("--if-due")
    args = parse("Evening cycle: decide and queue the orders (paper account only)")
    cfg = load()
    if cfg is None:
        return 1
    if example:
        return run_example(cfg, args.dry_run)
    broker = make_broker(cfg)
    if broker is None:
        if if_due:
            log_scheduler(ROOT, "run_evening.py", "error: broker not available")
        return 2
    alerts.install(cfg, ROOT, send_alerts=not args.dry_run)
    now = clock_for(cfg, args.date, "evening")
    if if_due:
        try:
            if not gate("evening", "run_evening.py", cfg, broker, now or datetime.now(timezone.utc), ROOT).due:
                return 0
        except BrokerError as exc:
            print(f"Broker not available: {exc}")
            log_scheduler(ROOT, "run_evening.py", "error: broker not available")
            return 2
    result = run_evening(cfg, broker, now=now, dry_run=args.dry_run, force=args.force, root=ROOT,
                         provider=YahooProvider())
    code = report(result)
    if if_due:
        log_scheduler(ROOT, "run_evening.py", f"{result.status}: {result.message} (code {code})")
    return code


if __name__ == "__main__":
    sys.exit(main())
