"""Manual pause (prompt 15.2).

Usage:  python scripts/pause.py --reason "text" [--flatten]

Switches the pause on (file state/PAUSE): from then on the evening cycle builds only exits. With --flatten it also
queues the exit of EVERY open position for the next open, but only after you type the phrase: CLOSE EVERYTHING
(the list of positions is shown first). Without the phrase nothing is closed. Paper account only.
Exit codes: 0 done; 1 configuration error; 2 flatten not confirmed or broker not available.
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
    parser = argparse.ArgumentParser(description="Manual pause; with --flatten also queue the exit of every position")
    parser.add_argument("--reason", required=True, help="why you pause (written in the pause file)")
    parser.add_argument("--flatten", action="store_true", help="also queue the exit of every position (needs the phrase)")
    args = parser.parse_args(argv)
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    events.configure(root)
    created = killswitch.pause(args.reason, "manual", {"flatten_requested": args.flatten}, root)
    print("PAUSE ON: the evening cycle will build only exits." if created
          else "The pause was already on: the original reason is kept.")
    if not args.flatten:
        print("No position was closed. To close everything use --flatten (it asks for a confirmation phrase).")
        return 0
    try:
        state = st.load_state(root / cfg["settings"]["execution"]["state_path"])
        broker = (factory or AlpacaPaperBroker.from_environment)(cfg, root)
    except (st.StateError, BrokerError) as exc:
        print(f"Cannot continue with --flatten: {exc}")
        return 2
    held = [p for p in state["positions"] if p["status"] == "open"]
    if not held:
        print("No open position to close.")
        return 0
    print("Positions that would be closed at the next open:")
    for p in held:
        print(f"  {p['component']}/{p['ticker']}: {p['shares']} shares")
    typed = answer if answer is not None else input(f"Type {killswitch.FLATTEN_PHRASE} to queue the exits (anything else cancels): ")
    day = datetime.now(timezone.utc).astimezone(market_zone(cfg)).date()
    results = killswitch.flatten(typed, broker, state, day, root / cfg["settings"]["execution"]["state_path"])
    if not results:
        print("Not confirmed: NO position was closed. The pause stays on.")
        return 2
    for r in results:
        print(f"  {r.client_order_id}: {r.outcome}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
