"""Safe shutdown in steps (prompt 15.5). Paper account only; it never enables anything real.

Usage:  python scripts/shutdown.py
Steps, each reported in the log and in docs/SHUTDOWN_<date>.md:
  1) PAUSE (origin «manual»). ALWAYS done, no phrase needed. From now on the evening cycle builds only exits.
  2) Open orders at the broker are LISTED. Only after you type  CANCEL THE ORDERS  are the system's ENTRY orders
     (buy, at the open) canceled. NOT canceled, only listed: the exit orders (sell at the open: they are the exits
     queued by step 3 or by the cycle), the STOP orders (they protect the positions) and the orders that are not
     the system's (entered by hand).
  3) Optional: only after you type  CLOSE EVERYTHING  the exit of every open position is queued for the next open.
  4) The commands to switch the scheduler OFF are printed (from docs/SCHEDULER.md). They are NOT run.
  5) Final reconciliation and summary of what stays open.
Without any phrase only the pause is set. Running it again creates no duplicate (deterministic identifiers).
Exit codes: 0 done; 1 configuration error; 2 a step could not be completed (broker, state).
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import Broker, BrokerError, OrderStatus  # noqa: E402
from tsystem.execution.reconcile import reconcile  # noqa: E402
from tsystem.execution.runner import market_zone  # noqa: E402
from tsystem.monitoring import events  # noqa: E402
from tsystem.risk import killswitch  # noqa: E402

CANCEL_PHRASE = "CANCEL THE ORDERS"
STOP_COMMANDS = {
    "Windows": "scheduler\\windows\\stop_all.cmd",
    "macOS": "sh scheduler/macos/stop_all.sh",
    "Linux (cron)": "sh scheduler/linux/stop_all_cron.sh",
    "Linux (systemd)": "sh scheduler/linux/stop_all_systemd.sh",
}


def classify(orders: list[OrderStatus]) -> dict[str, list[OrderStatus]]:
    """entries (to cancel on request) / exits / stops / foreign (not touched)."""
    groups: dict[str, list[OrderStatus]] = {"entries": [], "exits": [], "stops": [], "foreign": []}
    for o in orders:
        if o.order_type == "stop":
            groups["stops"].append(o)
        elif o.order_type == "open" and o.side == "buy":
            groups["entries"].append(o)
        elif o.order_type == "open" and o.side == "sell":
            groups["exits"].append(o)
        else:
            groups["foreign"].append(o)
    return groups


def _ask(prompt: str, supplied: str | None) -> str:
    if supplied is not None:
        return supplied
    try:
        return input(prompt)
    except EOFError:
        return ""


def main(root: Path = ROOT, factory: Callable[[dict[str, Any], Path], Broker] | None = None,
         answers: dict[str, str] | None = None, now: datetime | None = None) -> int:
    answers = answers or {}
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    events.configure(root)
    now = now or datetime.now(timezone.utc)
    today: date = now.astimezone(market_zone(cfg)).date()
    report: list[str] = [f"## Shutdown {now.isoformat(timespec='seconds')} (market date {today})", ""]
    code = 0

    def say(text: str) -> None:
        print(text)
        report.append(text)

    # 1) pause
    created = killswitch.pause("safe shutdown requested with scripts/shutdown.py", "manual", None, root, now)
    say("1) PAUSE ON: the evening cycle builds only exits." if created else "1) The pause was already on: nothing changed.")

    broker: Broker | None = None
    state: dict[str, Any] | None = None
    state_path = root / cfg["settings"]["execution"]["state_path"]
    try:
        state = st.load_state(state_path)
        broker = (factory or AlpacaPaperBroker.from_environment)(cfg, root)
        orders = broker.get_open_orders()
    except (st.StateError, BrokerError) as exc:
        say(f"Cannot go on with steps 2, 3 and 5: {exc}")
        orders = []
        broker = None
        code = 2

    # 2) open orders
    if broker is not None:
        groups = classify(orders)
        say(f"2) Open orders at the broker: {len(orders)}")
        for label, key in (("entries (can be canceled)", "entries"), ("exits (kept)", "exits"),
                           ("stops (kept: they protect the positions)", "stops"), ("not the system's (never touched)", "foreign")):
            for o in groups[key]:
                say(f"   {label}: {o.client_order_id or o.broker_order_id} {o.side} {o.ticker} {o.qty_requested}")
        if groups["entries"]:
            typed = _ask(f"Type {CANCEL_PHRASE} to cancel the {len(groups['entries'])} entry orders (anything else skips): ",
                         answers.get("cancel"))
            if typed.strip() == CANCEL_PHRASE:
                for o in groups["entries"]:
                    try:
                        broker.cancel_order(o.broker_order_id)
                        say(f"   canceled: {o.client_order_id}")
                        events.emit("WARNING", "SHUTDOWN_CANCEL", f"entry order canceled: {o.client_order_id}")
                    except BrokerError as exc:
                        say(f"   NOT canceled: {o.client_order_id}: {exc}")
                        code = 2
                say("   The state still lists these orders: the final reconciliation may say «block»; "
                    "decide with scripts/reconcile_apply.py.")
            else:
                say("   Not confirmed: no order was canceled.")
        else:
            say("   No entry order to cancel.")

        # 3) flatten
        held = [p for p in state["positions"] if p["status"] == "open"] if state else []
        if held:
            say("3) Open positions: " + ", ".join(f"{p['component']}/{p['ticker']} x{p['shares']}" for p in held))
            typed = _ask(f"Type {killswitch.FLATTEN_PHRASE} to queue the exit of every position at the next open (anything else skips): ",
                         answers.get("flatten"))
            results = killswitch.flatten(typed, broker, state, today, state_path) if state else []
            if results:
                for r in results:
                    say(f"   {r.client_order_id}: {r.outcome}")
            else:
                say("   Not confirmed: no position was closed.")
        else:
            say("3) No open position to close.")
    else:
        say("2-3) Not done: broker or state not available.")

    # 4) scheduler
    say("4) Switch the scheduler OFF (NOT done by this script; run the line of YOUR system from the project folder):")
    for system, command in STOP_COMMANDS.items():
        say(f"   {system}: {command}")
    say("   Details: docs/SCHEDULER.md")

    # 5) final reconciliation
    if broker is not None and state is not None:
        try:
            final = reconcile(st.load_state(state_path), broker, cfg, today)
            say(f"5) Final reconciliation: {final.outcome}")
            if final.outcome != "ok":
                say("   Run scripts/reconcile.py and read the explanation.")
            positions = broker.get_positions()
            say(f"   Positions still open at the broker: {len(positions)}")
            say(f"   Orders still open at the broker: {len(broker.get_open_orders())}")
        except BrokerError as exc:
            say(f"5) Final reconciliation not possible: {exc}")
            code = 2
    else:
        say("5) Final reconciliation not done.")
    say("Nothing real was enabled. To start again: scripts/resume.py with the confirmation phrase.")

    path = root / "docs" / f"SHUTDOWN_{today.isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(report) + "\n\n")
    print(f"Report: {path.relative_to(root)}")
    events.emit("CRITICAL", "SHUTDOWN", "safe shutdown run", {"report": path.name})
    return code


if __name__ == "__main__":
    sys.exit(main())
