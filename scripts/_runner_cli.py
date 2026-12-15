"""Shared part of scripts/run_evening.py and scripts/run_morning.py (prompt 15.1): setup of broker and data."""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import BrokerError  # noqa: E402
from tsystem.execution.runner import RunResult, market_zone, session_time  # noqa: E402


def parse(description: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--dry-run", action="store_true",
                        help="nothing is sent or canceled and the real state is not modified")
    parser.add_argument("--force", action="store_true",
                        help="go on outside the time window or when already done (the identifiers still prevent duplicates)")
    parser.add_argument("--date", default=None,
                        help="simulated day YYYY-MM-DD (the cycle behaves as if it were this day, at the right time)")
    return parser.parse_args()


def load() -> dict[str, Any] | None:
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        return cfg
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return None


def clock_for(cfg: dict[str, Any], date_text: str | None, cycle: str) -> datetime | None:
    """Now, or the right moment of the day given with --date (evening: 30 minutes after the close margin; morning: open + margin)."""
    if date_text is None:
        return None
    from datetime import date, timedelta
    day = date.fromisoformat(date_text)
    ex = cfg["settings"]["execution"]
    if cycle == "evening":
        return (session_time(cfg, day, "market_close_time")
                + timedelta(minutes=int(ex["evening_after_close_minutes"]) + 1)).astimezone(timezone.utc)
    return (session_time(cfg, day, "market_open_time")
            + timedelta(minutes=int(ex["morning_after_open_minutes"]) + 1)).astimezone(timezone.utc)


def make_broker(cfg: dict[str, Any]):
    """Paper broker from the environment (the adapter refuses anything that is not paper)."""
    try:
        return AlpacaPaperBroker.from_environment(cfg, ROOT)
    except BrokerError as exc:
        print(f"Broker not available: {exc}")
        return None


def report(result: RunResult) -> int:
    print(f"{result.cycle.upper()} · session {result.session} · {result.status}: {result.message}")
    for q in result.queued:
        print(f"  queued: {q['client_order_id']} → {q['outcome']}")
    for d in result.discarded:
        print(f"  discarded: {d['component']}/{d['ticker']} {d['side']}: {d['reason']}")
    for w in result.details.get("warnings", []):
        print(f"  WARNING: {w}")
    if result.risk_decision:
        print(f"  risk level: {result.risk_decision}")
    print("Events: logs/events.jsonl · summary: logs/last_run.json")
    return result.code
