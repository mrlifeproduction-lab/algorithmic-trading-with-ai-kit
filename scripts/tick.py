"""Light check during the session (prompt 15.2): daily loss, drawdown, presence of the stops. It never opens positions.

Usage:  python scripts/tick.py [--dry-run] [--example] [--if-due]

Run it every few minutes while the market is open (the scheduler of prompt 15.4 calls it with --if-due:
it acts only if the market is open and the last tick is older than scheduler.tick_minutes; otherwise «not due»). It writes
state/heartbeat.json, and may only: warn, switch the pause on, place a missing STOP again.
--dry-run: nothing is placed and the real state and heartbeat are not written.
--example: SYNTHETIC data and fake broker in a temporary folder (no keys, no network): a position lost its stop.
Exit codes: 0 ok; 2 blocked (keys refused, state not readable) ; 1 configuration error.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import BrokerError, MarketClock  # noqa: E402
from tsystem.execution.due import gate, log_scheduler  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402
from tsystem.execution.runner import session_time  # noqa: E402
from tsystem.execution.tick import TickResult, run_tick  # noqa: E402
from tsystem.monitoring import alerts, events  # noqa: E402


def show(result: TickResult) -> int:
    print(f"TICK: {result.status}")
    for w in result.warnings:
        print(f"  WARNING: {w}")
    for s in result.stops_replaced:
        print(f"  stop placed again: {s}")
    if result.paused_now:
        print("  PAUSE switched on.")
    return 2 if result.status == "blocked" else 0


def example(cfg: dict, dry_run: bool) -> int:
    print("SYNTHETIC example: fake broker, temporary folder. A sleeve position has lost its stop.")
    with tempfile.TemporaryDirectory(prefix="tsystem-tick-") as folder:
        root = Path(folder)
        cfg["strategies"]["sleeves"] = [{"id": "s1", "type": "dip_buy", "tickers": ["XLK"], "stop_pct": 5,
                                         "enabled": True, "state": "active"}]
        broker = FakeBroker(capital=10_000.0)
        broker.positions = {"XLK": (10, 100.0)}
        broker.last_prices = {"XLK": 100.0}
        broker.cash = 9_000.0
        state = st.empty_state()
        state["positions"] = [{"component": "s1", "ticker": "XLK", "shares": 10, "entry_date": "2003-10-30",
                               "entry_price": 100.0, "stop_pct": 5, "stop_price": 95.0, "stop_order_id": "lost-stop",
                               "status": "open"}]
        state["max_equity"] = 10_000.0
        st.save_state(state, root / cfg["settings"]["execution"]["state_path"])
        day = datetime(2003, 10, 31).date()
        now = session_time(cfg, day, "market_open_time") + timedelta(hours=2)
        broker.clock = MarketClock(is_open=True, next_open=now + timedelta(days=1), next_close=now + timedelta(hours=4),
                                   timestamp=now)
        code = show(run_tick(cfg, broker, now=now.astimezone(timezone.utc), dry_run=dry_run, root=root))
        print(f"Orders at the fake broker: {len(broker.orders)} (types: "
              f"{sorted({o['order_type'] for o in broker.orders.values()})})")
    events.configure(ROOT)
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description="Light check during the session")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--example", action="store_true")
    parser.add_argument("--if-due", action="store_true", help="act only if the market is open and the last tick is old enough")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    if args.example:
        return example(cfg, args.dry_run)
    try:
        broker = AlpacaPaperBroker.from_environment(cfg, ROOT)
    except BrokerError as exc:
        print(f"Broker not available: {exc}")
        if args.if_due:
            log_scheduler(ROOT, "tick.py", "error: broker not available")
        return 2
    alerts.install(cfg, ROOT, send_alerts=not args.dry_run)
    if args.if_due:
        try:
            if not gate("tick", "tick.py", cfg, broker, datetime.now(timezone.utc), ROOT).due:
                return 0
        except BrokerError as exc:
            print(f"Broker not available: {exc}")
            log_scheduler(ROOT, "tick.py", "error: broker not available")
            return 2
    result = run_tick(cfg, broker, dry_run=args.dry_run, root=ROOT)
    code = show(result)
    if args.if_due:
        log_scheduler(ROOT, "tick.py", f"{result.status} (code {code})")
    return code


if __name__ == "__main__":
    sys.exit(main())
