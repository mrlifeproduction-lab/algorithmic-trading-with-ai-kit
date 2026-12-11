"""EXPLICIT realignment of the state to the broker (prompt 14.3). The only way to do it.

Usage:
  python scripts/reconcile_apply.py --dry-run   # shows what it would do, changes nothing
  python scripts/reconcile_apply.py             # asks for the confirmation phrase

Steps: reconciliation → list of the differences and of the UNAMBIGUOUS corrections → confirmation
phrase «ALIGN THE STATE TO THE BROKER» → copy of the state file in state/backups/ with date and time →
application of only the corrections described → row in the log (logs/reconcile_apply.log) and in
docs/change_log.md. It never sends, cancels or changes orders at the broker.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from reconcile import print_report  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import Broker, BrokerAuthError, BrokerError  # noqa: E402
from tsystem.execution.reconcile import apply_alignment, plan_alignment, reconcile  # noqa: E402
from tsystem.execution.state import StateError, load_state, save_state  # noqa: E402

PHRASE = "ALIGN THE STATE TO THE BROKER"


def _describe(a: dict[str, Any]) -> str:
    if a["kind"] == "position":
        return f"position {a['component']}/{a['ticker']}: shares {a['from']} → {a['to']}"
    return f"order {a['client_order_id']}: state «{a['from']}» → «{a['to']}»"


def main(argv: list[str] | None = None, root: Path = ROOT,
         factory: Callable[[dict[str, Any], Path], Broker] | None = None,
         ask: Callable[[str], str] = input, today: date | None = None) -> int:
    parser = argparse.ArgumentParser(description="Realigns the state to the broker, with confirmation.")
    parser.add_argument("--dry-run", action="store_true", help="shows what it would do without changing anything")
    args = parser.parse_args(argv)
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
        print(f"State not readable: {exc}\nThe realignment does not repair a corrupted file: decide by hand.")
        return 2
    try:
        broker = (factory or AlpacaPaperBroker.from_environment)(cfg, root)
        report = reconcile(state, broker, cfg, today or date.today())
    except BrokerAuthError as exc:
        print(f"Broker AUTHENTICATION ERROR: {exc}")
        return 3
    except BrokerError as exc:
        print(f"Broker not usable: {exc}")
        return 2
    print_report(report)
    actions, by_hand = plan_alignment(report, state)
    print("\nCorrections that would be applied to the STATE (the broker is not touched):")
    for a in actions or []:
        print(f"  - {_describe(a)}")
    if not actions:
        print("  (none)")
    if by_hand:
        print("To decide by hand:")
        for line in by_hand:
            print(f"  - {line}")
    if not actions:
        return 0
    if args.dry_run:
        print("\n--dry-run: no change made.")
        return 0
    answer = ask(f"\nTo apply, type exactly: {PHRASE}\n> ")
    if answer.strip() != PHRASE:
        print("Phrase does not match: no change.")
        return 1
    instant = datetime.now(timezone.utc)
    backups = path.parent / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = backups / f"{path.stem}_{instant:%Y%m%d_%H%M%S}.json"
        shutil.copy2(path, backup)
        print(f"Safety copy: {backup.relative_to(root)}")
    save_state(apply_alignment(state, actions), path)
    description = "; ".join(_describe(a) for a in actions)
    log = root / "logs" / "reconcile_apply.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(f"{instant.isoformat()} state→broker realignment: {description}\n")
    change_log = root / "docs" / "change_log.md"
    change_log.parent.mkdir(parents=True, exist_ok=True)
    with change_log.open("a", encoding="utf-8") as f:
        f.write(f"| {instant:%Y-%m-%d} | Realignment of the state to the broker: {description} | Reconciliation "
                f"differences confirmed by hand with the phrase «{PHRASE}» | scripts/reconcile.py |\n")
    print("State realigned. Run scripts/reconcile.py again to verify.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
