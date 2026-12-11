"""Neighbor test on a strategy of the registry (prompt 12.2).

Usage:  python scripts/run_neighbors.py --strategy ID [--example]
It changes ONE parameter at a time by ±neighbors.step_pct% and checks whether the result holds
(«hill») or collapses («peak»). Data: store.load_selection (never the lock window).
Saves reports/neighbors_<ID>.csv and reports/neighbors_<ID>.html; every neighbor is recorded in
docs/experiments.csv. It requires the backtester acceptance test (prompt 11.3).
--example: uses the book's example card on IWM (dip_buy, EXAMPLE values, not a choice)
to see the test in action when the registry has no tickers filled in yet.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.validation import neighbors_test  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import (COLORS, build_page, figure_to_html, guide_box,  # noqa: E402
                                       table_to_html, warning_box)
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

EXAMPLE = {"id": "example_dip_buy_IWM", "type": "dip_buy", "tickers": ["IWM"], "stop_pct": 5,
           "enabled": False, "state": "candidate",
           "params": {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10}}


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def build_html(out: dict, cfg: dict) -> str:
    tab = out["table"]
    sections = [("What you are looking at", guide_box(
        f"Strategy {out['strategy']}. Each row is a backtest on the selection window, costs included: the "
        "first row is the card as it is (base), the others change ONE parameter at a time by "
        f"±{cfg['settings']['neighbors']['step_pct']}%. «Hill»: the neighbors give similar results, the result "
        "does not depend on a magic value. «Peak»: the result holds only for that exact value, almost certainly "
        "chance. «Hill» is NOT a guarantee."))]
    sections.append(("Outcome", table_to_html(pd.DataFrame([{
        "outcome": out["outcome"], "neighbors passing the 7 checks (%)": out["pct_neighbors_passed"],
        "threshold (%)": out["thresholds"]["min_pass_pct"],
        "median return/drawdown of the neighbors (% of base)": out["median_ratio_pct"],
        "threshold (% of base)": out["thresholds"]["min_median_ratio_pct"], "trials recorded": out["trials"]}]),
        {c: _fmt for c in ["neighbors passing the 7 checks (%)",
                           "median return/drawdown of the neighbors (% of base)"]}, index=False)))
    sections.append(("Base and neighbors", table_to_html(tab, {"return_drawdown": _fmt}, index=False)))
    sections.append(("Seven checks of the base", table_to_html(out["base_checks"], {"value": _fmt}, index=False)))
    charts = ""
    for name in [p for p in tab["parameter"].unique() if p != "(base)"]:
        rows = tab[tab["parameter"] == name]
        values = list(rows["value"])
        fig, ax = plt.subplots(figsize=(6, 3))
        ax.plot(values, rows["return_drawdown"], "o-", color=COLORS["blue"], label="neighbors")
        base_val = (rows["value"].iloc[0] + rows["value"].iloc[-1]) / 2 if len(rows) > 1 else None
        if base_val is not None:
            ax.scatter([base_val], [tab.iloc[0]["return_drawdown"]], color=COLORS["navy"], s=80, zorder=3,
                       label="base")
        ax.set_xlabel(name)
        ax.set_ylabel("return/drawdown")
        ax.grid(alpha=0.3)
        ax.legend()
        charts += figure_to_html(fig, f"Return/drawdown as «{name}» changes; the dark point is the base "
                                      "(indicative position halfway between the neighbors). A hill is flat; a peak "
                                      "collapses as soon as you move.")
    if charts:
        sections.append(("Charts", charts))
    notes = out["notes"] + ["The more trials you run, the easier it is to find by chance a result that looks good."]
    sections.append(("Limits", warning_box(" ".join(notes))))
    return build_page(f"Neighbor test — {out['strategy']} — {datetime.now():%Y-%m-%d %H:%M}", sections)


def main() -> int:
    parser = argparse.ArgumentParser(description="Neighbor test")
    parser.add_argument("--strategy", help="id of the strategy in the registry")
    parser.add_argument("--example", action="store_true", help="the book's example card on IWM")
    args = parser.parse_args()
    if not args.strategy and not args.example:
        parser.error("give --strategy ID or --example")
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        if args.example:
            card = EXAMPLE
        else:
            _, sleeves = load_strategies(cfg)
            found = [s.info for s in sleeves if s.info["id"] == args.strategy]
            if not found:
                print(f"ERROR: the strategy «{args.strategy}» is not in the registry (config/strategies.yaml).")
                return 1
            card = found[0]
            if not card.get("tickers"):
                print(f"The strategy «{args.strategy}» has no tickers filled in: the neighbor test does not run. "
                      "The tickers are filled in after the pairing (prompt 8.2).")
                return 0
        data = {t: load_selection(t, cfg) for t in card["tickers"]}
        out = neighbors_test(card, cfg, data)
    except BacktesterNotValidated as exc:
        print(f"ERROR: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERROR: {exc}")
        return 1
    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    out["table"].to_csv(folder / f"neighbors_{out['strategy']}.csv", index=False)
    (folder / f"neighbors_{out['strategy']}.html").write_text(build_html(out, cfg), encoding="utf-8")
    print(f"Strategy: {out['strategy']}" + ("   (EXAMPLE MODE)" if args.example else ""))
    with pd.option_context("display.width", 160):
        print(out["table"].to_string(index=False))
    print(f"\nNeighbors passing all 7 checks: {out['pct_neighbors_passed']:.0f}% "
          f"(threshold {out['thresholds']['min_pass_pct']}%)")
    print(f"Median return/drawdown of the neighbors: {out['median_ratio_pct']:.0f}% of the base "
          f"(threshold {out['thresholds']['min_median_ratio_pct']}%)")
    print(f"OUTCOME: {out['outcome']}   trials recorded: {out['trials']}")
    for n in out["notes"]:
        print(f"Note: {n}")
    print(f"Saved reports/neighbors_{out['strategy']}.csv and .html.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
