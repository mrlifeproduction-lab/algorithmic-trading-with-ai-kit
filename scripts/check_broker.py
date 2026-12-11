"""Connection check to the PAPER account (prompt 14.1). Read only: it sends no orders.

Usage:  python scripts/check_broker.py

First it runs the key presence check (scripts/check_env.py), then it connects to the
paper account and prints ONLY: connection outcome, equity and cash of the paper account, number of
positions, state of the market clock. It never prints keys or parts of them.

Exit codes: 0 connected; 1 configuration not valid; 2 keys missing or .env not valid;
3 keys refused by the broker; 4 network or service not available; 5 other broker error.
"""
from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import (  # noqa: E402
    Broker,
    BrokerAuthError,
    BrokerError,
    BrokerUnavailable,
)


def _check_keys(root: Path) -> int:
    """Runs scripts/check_env.py (only presence of the keys, never the values)."""
    path = Path(__file__).resolve().parent / "check_env.py"
    spec = importlib.util.spec_from_file_location("check_env", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return int(module.main(root))


def main(root: Path = ROOT,
         factory: Callable[[dict[str, Any], Path], Broker] | None = None) -> int:
    """Runs the check. factory lets the tests use a simulated broker."""
    print("1) Presence of the keys (check_env)")
    if _check_keys(root) != 0:
        print("Connection not tried: fix the .env file first (guide in Chapter 19).")
        return 2
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    print("2) Connection to the paper account")
    try:
        broker = (factory or AlpacaPaperBroker.from_environment)(cfg, root)
        account = broker.get_account()
        positions = broker.get_positions()
        clock = broker.get_clock()
    except BrokerAuthError as exc:
        print(f"ERROR: keys refused or missing. {exc}")
        return 3
    except BrokerUnavailable as exc:
        print(f"ERROR: broker not reachable. {exc}")
        return 4
    except BrokerError as exc:
        print(f"Broker ERROR: {exc}")
        return 5
    print("Connection: OK (paper account)")
    print(f"Paper account equity: {account.equity:,.2f}")
    print(f"Paper account cash: {account.cash:,.2f}")
    print(f"Open positions: {len(positions)}")
    status = "OPEN" if clock.is_open else "CLOSED"
    print(f"Market: {status} · next open {clock.next_open.isoformat()} · "
          f"next close {clock.next_close.isoformat()}")
    print("No order sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
