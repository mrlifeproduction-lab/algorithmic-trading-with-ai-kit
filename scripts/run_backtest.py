"""Backtest of the active components on the selection window (prompt 11.1).

Usage:  python scripts/run_backtest.py [--example]
Components: the core (if it has engine and safe asset) and the sleeves with enabled: true. If all are
missing, continue from prompt 13.1 (core search). --example uses the book's example core and sleeve
(EXAMPLE values). The warm-up data serve only the signals: the account starts on the
first day of the selection window.
Saves reports/backtest_equity.csv, reports/backtest_trades.csv and reports/backtest_metrics.csv,
prints the metrics table (prompt 11.2) and adds a row to docs/experiments.csv.
WARNING: until the acceptance test (prompt 11.3) is passed, these numbers are not reliable.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from show_weights import compute_weights  # noqa: E402
from tsystem.backtest.engine import Component, run_backtest  # noqa: E402
from tsystem.backtest.metrics import metrics_table  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, in_selection_mask  # noqa: E402
from tsystem.learning.experiment_log import log_experiment  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402


def run_components(cfg: dict, example: bool):
    """Builds the components and runs the backtest. Returns (result, components) or None."""
    core, sleeves = load_strategies(cfg)
    calc = compute_weights(cfg, core, sleeves, example)
    if calc is None:
        return None
    r, _, ct, data, _, sleeve_cards = calc
    components = []
    if ct is not None:
        components.append(Component("core", r["core"], None))
    stop = {s["id"]: s.get("stop_pct") for s in sleeve_cards}
    for ident, weights in r["sleeves"].items():
        components.append(Component(ident, weights, stop[ident]))
    tickers = {t for c in components for t in c.weights.columns}
    reference = data[sorted(tickers)[0]]
    mask = in_selection_mask(reference, cfg)
    start, end = reference.index[mask][0], reference.index[mask][-1]
    result = run_backtest(components, {t: data[t] for t in tickers}, cfg, start=start, end=end)
    return result, components


def log_trial(cfg: dict, example: bool, n_trades: int) -> None:
    """Adds a row to docs/experiments.csv: a backtest is a trial too."""
    costs = cfg["settings"]["costs"]["cost_per_side_pct"]
    log_experiment(cfg, "backtest of the active components" + (" (example)" if example else ""), "selection",
                   f"cost per side {costs}%", "run", f"{n_trades} trades", root=ROOT)


def main() -> int:
    parser = argparse.ArgumentParser(description="Backtest on the selection window")
    parser.add_argument("--example", action="store_true", help="uses the example core and sleeve")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        outcome = run_components(cfg, args.example)
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1
    if outcome is None:
        print("No component to simulate: the core has no engine and safe asset yet and no sleeve is active.")
        print("Continue from prompt 13.1 (core search). To see the engine in action: --example.")
        return 0
    r, components = outcome
    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    pd.DataFrame({"equity": r.equity, "cash": r.cash}).to_csv(folder / "backtest_equity.csv")
    r.trades.to_csv(folder / "backtest_trades.csv", index=False)
    table = metrics_table(r, cfg)
    table.to_csv(folder / "backtest_metrics.csv", index=False)
    log_trial(cfg, args.example, len(r.trades))
    print(f"Components: {', '.join(c.id for c in components)}" + ("   (EXAMPLE MODE)" if args.example else ""))
    print(f"Period: {r.equity.index[0].date()} → {r.equity.index[-1].date()}   days: {len(r.equity)}")
    print(f"Trades: {len(r.trades)}   total costs: {r.total_costs:,.2f}   pending orders: {len(r.pending_orders)}")
    for m in r.messages:
        print(f"Note: {m}")
    columns = ["entry_date", "exit_date", "component", "ticker", "shares", "entry_price",
               "exit_price", "exit_reason"]
    with pd.option_context("display.width", 160):
        print("\nFirst 10 trades:")
        print(r.trades[columns].head(10).to_string(index=False) if len(r.trades) else "  none")
    print("\nMetrics:")
    with pd.option_context("display.width", 200, "display.max_colwidth", 70):
        view = table.copy()
        view["value"] = [f"{v:,.3f}" if isinstance(v, float) else v for v in view["value"]]
        print(view.to_string(index=False))
    print("\nSaved reports/backtest_equity.csv, backtest_trades.csv and backtest_metrics.csv; "
          "row added to docs/experiments.csv.")
    print("Backtester NOT yet validated (prompt 11.3): draw no conclusions from these numbers.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
