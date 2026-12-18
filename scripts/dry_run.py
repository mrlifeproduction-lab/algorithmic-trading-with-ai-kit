"""Dry-run of the evening cycle (prompt 14.4): builds the orders and NEVER sends them.

Usage:
    python scripts/dry_run.py --example [--equity 10000]
        SYNTHETIC data and a fake in-memory broker: no keys, no network. For learning and for checking the tool.
    python scripts/dry_run.py [--date YYYY-MM-DD]
        Real operational data (data/operational) and READ-ONLY access to the paper account.
        Needs the keys in .env (only their presence is checked, never their values).

The orders are printed in a table and saved in reports/dry_run_<date>.md. The real state file
(state/state.json) is only read: all the work is done on a copy. Nothing is sent or canceled at any broker.

Exit codes: 0 plan built; 2 blocked for safety (reconciliation, data, broker); 1 configuration or files not valid.
"""
from __future__ import annotations

import argparse
import copy
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import Broker, BrokerAuthError, BrokerError  # noqa: E402
from tsystem.execution.dry_run import DryRunBroker, load_operational, plan_orders, table, write_report  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402
from tsystem.execution.pipeline import DataNotFresh  # noqa: E402
from tsystem.portfolio.allocation import EmptyAccount, needed_tickers  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402


def example_setup(cfg: dict[str, Any], equity: float) -> tuple[dict[str, Any], dict[str, pd.DataFrame], Broker]:
    """SYNTHETIC example: invented prices, an example core, an empty fake account. Not market data."""
    cfg = copy.deepcopy(cfg)
    u = cfg["settings"]["universe"]
    engine, safe = u["engine_candidates"][0], u["safe_candidates"][0]
    core = dict(cfg["strategies"].get("core") or {})
    core.update(engine=engine, safe=safe, state="active", trend_sma=core.get("trend_sma", 100))
    cfg["strategies"]["core"] = core
    cfg["strategies"]["sleeves"] = []
    data = {engine: sy.random_walk(1000, 0.01, seed=1, drift=0.0008),
            safe: sy.random_walk(1000, 0.003, seed=2, drift=0.0001)}
    return cfg, data, FakeBroker(capital=equity)


def real_setup(cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, pd.DataFrame], Broker]:
    """Real operational data and read-only paper account."""
    data = {t: load_operational(t, ROOT) for t in needed_tickers(cfg)}
    broker = AlpacaPaperBroker.from_environment(cfg, ROOT)
    return cfg, data, broker


def main() -> int:
    parser = argparse.ArgumentParser(description="Dry-run of the evening cycle: orders built, never sent")
    parser.add_argument("--example", action="store_true", help="synthetic data and fake broker (no keys, no network)")
    parser.add_argument("--equity", type=float, default=10_000.0, help="fake account value (only with --example)")
    parser.add_argument("--date", default=None, help="decision date YYYY-MM-DD (default: last date of the data)")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        if args.example:
            cfg, data, inner = example_setup(cfg, args.equity)
            source = "SYNTHETIC example data and fake in-memory broker (not market data, not a real account)"
            state: dict[str, Any] = st.empty_state()
        else:
            cfg, data, inner = real_setup(cfg)
            source = "operational data (data/operational) and READ-ONLY paper account"
            state = st.load_state(ROOT / cfg["settings"]["execution"]["state_path"])
        tickers = needed_tickers(cfg)
        if not tickers:
            raise EmptyAccount("The account is empty: no core in state «active»/«observation» and no sleeve "
                               "switched on in config/strategies.yaml, so there is nothing to plan. "
                               "Use --example to see the tool on synthetic data.")
        as_of =(date.fromisoformat(args.date) if args.date
                 else max(df.index[-1] for t, df in data.items() if t in tickers).date())
        plan = plan_orders(cfg, data, state, DryRunBroker(inner), as_of)
    except (ConfigError, RegistryError, EmptyAccount, FileNotFoundError, st.StateError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1
    except DataNotFresh as exc:
        print(f"BLOCKED (data): {exc}")
        return 2
    except BrokerAuthError as exc:
        print(f"BLOCKED (broker keys refused): {exc}")
        return 2
    except BrokerError as exc:
        print(f"BLOCKED (broker): {exc}")
        return 2
    print(f"Source: {source}")
    print(f"Decision date: {plan.as_of} · outcome: {plan.outcome}")
    if plan.report is not None:
        print(f"Reconciliation: {plan.report.outcome}")
    for reason in plan.blocking:
        print(f"  BLOCK: {reason}")
    for note in plan.notes:
        print(f"  {note}")
    if plan.weights is not None:
        print(f"Risk level decision: {plan.weights.decision}")
    print(table(plan))
    path = write_report(plan, ROOT, source)
    print(f"Report saved: {path.relative_to(ROOT)}")
    print("Nothing was sent to any broker. The state file was not modified.")
    return 2 if plan.outcome == "blocked" else 0


if __name__ == "__main__":
    sys.exit(main())
