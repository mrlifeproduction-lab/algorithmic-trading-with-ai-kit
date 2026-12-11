"""Monte Carlo on the trades (prompt 12.5).

Usage:  python scripts/run_montecarlo.py --strategy ID   (or --example: example card on IWM)
Saves reports/montecarlo_<ID>.json and reports/montecarlo_<ID>.html. Same seed, same result.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from run_neighbors import EXAMPLE  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.montecarlo import montecarlo_test  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import (COLORS, build_page, figure_to_html, guide_box,  # noqa: E402
                                       table_to_html, warning_box)
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

KEYS = ["dd_median", "dd_p95", "dd_max", "positive_pct", "final_p5", "final_p50", "final_p95"]


def summary(out: dict) -> dict:
    sim = out["sim"] or {}
    return {"strategy": out["strategy"], "outcome": out["outcome"], "n_trades": out["n_trades"],
            "backtest_drawdown_pct": out["dd_backtest"], "worst_drawdown_tested_pct": out["worst_dd_tested"],
            **{k: sim.get(k) for k in KEYS}, "thresholds": out["thresholds"], "n_runs": out["n_runs"],
            "seed": out["seed"], "assumption": out["assumption"]}


def build_html(out: dict) -> str:
    sections = [("What you are looking at", guide_box(
        f"Strategy {out['strategy']}: {out['n_trades']} trades of the selection window reshuffled "
        f"{out['n_runs']} times (seed {out['seed']}). Simulation 1: same trades in a different order → distribution "
        "of the maximum drawdown. Simulation 2: trades drawn at random with replacement → distribution of the "
        "final return. The backtest drawdown is only the order that happened."))]
    r = summary(out)
    sections.append(("Outcome of gate G5", table_to_html(pd.DataFrame([{k: r[k] for k in [
        "outcome", "n_trades", "backtest_drawdown_pct", "dd_p95", "worst_drawdown_tested_pct", "positive_pct"]}]),
        {k: (lambda v: "—" if v is None else f"{v:,.2f}") for k in
         ["backtest_drawdown_pct", "dd_p95", "worst_drawdown_tested_pct", "positive_pct"]}, index=False)))
    if out["sim"]:
        sim = out["sim"]
        fig, ax = plt.subplots(figsize=(8, 3))
        ax.hist(-sim["drawdown_pct"], bins=40, color=COLORS["blue"])
        ax.axvline(out["dd_backtest"], color=COLORS["navy"], linewidth=2, label="backtest")
        ax.axvline(sim["dd_p95"], color=COLORS["green"], linestyle="--", linewidth=2, label="95th percentile")
        ax.set_xlabel("maximum drawdown (%, absolute value)")
        ax.legend()
        sections.append(("Drawdown (simulation 1)", figure_to_html(fig, "Maximum drawdown for each order of the trades.")))
        fig, ax = plt.subplots(figsize=(8, 3))
        ax.hist(sim["bootstrap_finals_pct"], bins=40, color=COLORS["blue"])
        ax.axvline(0, color="black", linewidth=1)
        ax.set_xlabel("final return (%)")
        sections.append(("Final return (simulation 2)", figure_to_html(fig, "Final return of the samples.")))
    sections.append(("Assumptions and limits", warning_box(
        out["assumption"] + " The simulation creates no information that is not there: with few trades it says little.")))
    return build_page(f"Monte Carlo — {out['strategy']} — {datetime.now():%Y-%m-%d %H:%M}", sections)


def main() -> int:
    parser = argparse.ArgumentParser(description="Monte Carlo on the trades")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--strategy", help="id of the strategy")
    group.add_argument("--example", action="store_true", help="the book's example card on IWM")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        if args.example:
            card = EXAMPLE
        else:
            _, sleeves = load_strategies(cfg)
            found = [s.info for s in sleeves if s.info["id"] == args.strategy]
            if not found:
                print(f"ERROR: the strategy «{args.strategy}» is not in the registry.")
                return 1
            card = found[0]
            if not card.get("tickers"):
                print(f"The strategy «{args.strategy}» has no tickers filled in: the Monte Carlo does not run.")
                return 0
        out = montecarlo_test(card, cfg, {t: load_selection(t, cfg) for t in card["tickers"]})
    except BacktesterNotValidated as exc:
        print(f"ERROR: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERROR: {exc}")
        return 1
    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    r = summary(out)
    (folder / f"montecarlo_{out['strategy']}.json").write_text(json.dumps(r, indent=2, ensure_ascii=False),
                                                               encoding="utf-8")
    (folder / f"montecarlo_{out['strategy']}.html").write_text(build_html(out), encoding="utf-8")
    print(f"Strategy: {out['strategy']}" + ("   (EXAMPLE MODE)" if args.example else ""))
    for k, v in r.items():
        if k != "assumption":
            print(f"  {k}: {f'{v:,.3f}' if isinstance(v, float) else v}")
    print(f"Assumption: {out['assumption']}")
    print(f"Saved reports/montecarlo_{out['strategy']}.json and .html.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
