"""Builds the strategy–asset grid (prompt 8.2).

Usage:  python scripts/build_pairing.py [--example]
Saves reports/pairing.csv and docs/pairing.md and adds to docs/experiments.csv one row
for each pairing to test. It does NOT change config/strategies.yaml: the tickers are written
into the cards only after your confirmation.
--example uses the book's two example sleeves and only shows the table, without
writing anything in docs/.
"""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.analysis.pairing import build_pairing  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.learning.experiment_log import log_experiment  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

EXAMPLES = [
    {"id": "example_dip_buy", "type": "dip_buy", "tickers": [], "stop_pct": 5, "enabled": False,
     "state": "candidate",
     "params": {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10}},
    {"id": "example_breakout", "type": "breakout", "tickers": [], "stop_pct": 8, "enabled": False,
     "state": "candidate", "params": {"breakout_lookback": 50, "exit_lookback": 20, "trend_sma": 200}},
]
TO_TEST = ("compatible", "weak")


def write_markdown(table: pd.DataFrame, path: Path) -> None:
    from datetime import datetime
    lines = ["# Strategy–asset pairings", "",
             f"Created on {datetime.now():%Y-%m-%d %H:%M}.", "",
             "Rules used: a dip_buy sleeve is compatible with the assets that in the study «bounce after a "
             "fast drop», a breakout with those that «continue after a new high»; «insufficient data» is "
             "always excluded; the benchmark is not a candidate unless stated; beyond the trial limit the highest "
             "ratios remain. **The pairing proves nothing**: it only narrows the trials.", "",
             "| Strategy | Ticker | Compatibility | Label | Events | Ratio | Reason |",
             "|---|---|---|---|---|---|---|"]
    for _, r in table.iterrows():
        events = "—" if pd.isna(r["events"]) else str(int(r["events"]))
        ratio = "—" if pd.isna(r["ratio"]) else f"{r['ratio']:.2f}"
        lines.append(f"| {r['strategy']} | {r['ticker']} | {r['compatibility']} | {r['label']} | "
                     f"{events} | {ratio} | {r['reason']} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def log_pairings(table: pd.DataFrame, cfg: dict) -> int:
    params = {s["id"]: s.get("params", {}) for s in cfg["strategies"].get("sleeves") or []}
    new = table[table["compatibility"].isin(TO_TEST)]
    for _, r in new.iterrows():
        p = "; ".join(f"{k}={v}" for k, v in params.get(r["strategy"], {}).items())
        log_experiment(cfg, f"{r['strategy']}+{r['ticker']}", "none", p, "to test", r["compatibility"], root=ROOT)
    return len(new)


def main() -> int:
    parser = argparse.ArgumentParser(description="Strategy–asset grid")
    parser.add_argument("--example", action="store_true", help="uses the example sleeves, without writing in docs/")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        if args.example:
            cfg = copy.deepcopy(cfg)
            cfg["strategies"] = {**(cfg["strategies"] or {}), "sleeves": EXAMPLES}
        load_strategies(cfg)
        table = build_pairing(cfg, root=ROOT)
    except (ConfigError, RegistryError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}")
        return 1
    if table.empty:
        print("No sleeve in the registry: write a card with prompt 8.1 first (or use --example).")
        return 0
    with pd.option_context("display.width", 180, "display.max_colwidth", 60):
        print(table.drop(columns=["reason"]).to_string(index=False))
    if args.example:
        print("\nExample mode: nothing was written in reports/ or docs/.")
        return 0
    (ROOT / "reports").mkdir(exist_ok=True)
    table.to_csv(ROOT / "reports" / "pairing.csv", index=False)
    write_markdown(table, ROOT / "docs" / "pairing.md")
    n = log_pairings(table, cfg)
    print(f"\nSaved reports/pairing.csv and docs/pairing.md; {n} rows «to test» in docs/experiments.csv.")
    proposed = table[table["compatibility"].isin(TO_TEST)].groupby("strategy")["ticker"].apply(list)
    print("Proposed tickers for each sleeve (to confirm before writing them in strategies.yaml):")
    for strategy, tickers in proposed.items():
        print(f"  {strategy}: {', '.join(tickers)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
