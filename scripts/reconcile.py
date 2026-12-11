"""Reconciliation between the state file and the paper account (prompt 14.3). It changes nothing.

Usage:  python scripts/reconcile.py

Prints the explained report. Exit codes: 0 «ok» or «warning»; 2 «block»; 3 keys refused
by the broker (the authentication error is not hidden as «broker not readable»);
1 configuration not valid.
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import Broker, BrokerAuthError, BrokerError  # noqa: E402
from tsystem.execution.reconcile import ReconcileReport, explain, reconcile  # noqa: E402
from tsystem.execution.state import StateError, load_state  # noqa: E402


def print_report(r: ReconcileReport) -> None:
    """Prints the report in readable form."""
    print(f"RECONCILIATION of {r.as_of} — outcome: {r.outcome.upper()}")
    if r.positions:
        print("Positions (state / broker):")
        for p in r.positions:
            print(f"  {p['ticker']}: {p['qty_state']} / {p['qty_broker']} → {p['outcome']}")
    if r.orders:
        print("Orders:")
        for o in r.orders:
            print(f"  {o['client_order_id']}: {o['outcome']} (state: {o['state_status']}, broker: {o['broker_status']})")
    if r.stops:
        print("Stops:")
        for s in r.stops:
            print(f"  {s['component']}/{s['ticker']}: {s['outcome']}")
    if r.account:
        a = r.account
        dd = "n/a" if a["drawdown_pct"] is None else f"{a['drawdown_pct']:.2f}%"
        print(f"Account: equity {a['equity']:,.2f} · cash {a['cash']:,.2f} · drawdown from the peak {dd}")
    print("Explanation:")
    for line in explain(r):
        print(f"  - {line}")


def main(root: Path = ROOT, factory: Callable[[dict[str, Any], Path], Broker] | None = None,
         today: date | None = None) -> int:
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    path = root / cfg["settings"]["execution"]["state_path"]
    try:
        state = load_state(path)
    except StateError as exc:
        print(f"RECONCILIATION — outcome: BLOCK\nState not readable: {exc}")
        return 2
    try:
        broker = (factory or AlpacaPaperBroker.from_environment)(cfg, root)
        report = reconcile(state, broker, cfg, today or date.today())
    except BrokerAuthError as exc:
        print(f"Broker AUTHENTICATION ERROR: {exc}")
        return 3
    except BrokerError as exc:  # for example the adapter refuses to start
        print(f"RECONCILIATION — outcome: BLOCK\nBroker not usable: {exc}")
        return 2
    print_report(report)
    return 2 if report.outcome == "block" else 0


if __name__ == "__main__":
    sys.exit(main())
