"""Removes the pause by hand (prompt 15.2).

Usage:  python scripts/resume.py --note "what you checked and why it is safe"

The pause is removed only if: you type the phrase RESUME OPERATIONS; the note has at least 10 characters; the
reconciliation is «ok»; the cause (daily loss, drawdown) is no longer beyond the pause thresholds. The resumption and
the note are recorded in docs/change_log.md. Nothing is sent to the broker.
Exit codes: 0 resumed; 1 configuration error; 2 refused.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import Broker, BrokerError  # noqa: E402
from tsystem.execution.runner import market_zone  # noqa: E402
from tsystem.monitoring import events  # noqa: E402
from tsystem.risk import killswitch  # noqa: E402


def main(argv: list[str] | None = None, root: Path = ROOT, answer: str | None = None,
         factory: Callable[[dict[str, Any], Path], Broker] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Remove the pause (by hand, with a written note)")
    parser.add_argument("--note", required=True, help="at least 10 characters: what you checked")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    events.configure(root)
    if not killswitch.is_paused(root):
        print("The system is not paused.")
        return 0
    info = killswitch.read_pause(root) or {}
    print(f"Pause since {info.get('time_utc')} ({info.get('origin')}): {info.get('reason')}")
    typed = answer if answer is not None else input(f"Type {killswitch.RESUME_PHRASE} to resume (anything else cancels): ")
    try:
        state = st.load_state(root / cfg["settings"]["execution"]["state_path"])
        broker = (factory or AlpacaPaperBroker.from_environment)(cfg, root)
    except (st.StateError, BrokerError) as exc:
        print(f"Cannot check the conditions: {exc}. The pause stays on.")
        return 2
    day = datetime.now(timezone.utc).astimezone(market_zone(cfg)).date()
    result = killswitch.resume(args.note, typed, cfg, broker, state, day, root)
    print(result.message)
    return 0 if result.resumed else 2


if __name__ == "__main__":
    sys.exit(main())
