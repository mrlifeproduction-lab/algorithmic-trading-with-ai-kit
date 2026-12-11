"""Cost stress (prompt 12.6).

Usage:  python scripts/run_stress.py --strategy ID   (or --example: example card on IWM)
It repeats the backtest with the costs multiplied by stress.multipliers and estimates the break-even cost.
Saves reports/stress_<ID>.csv and reports/stress_<ID>.html.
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
sys.path.insert(0, str(ROOT / "scripts"))

from run_neighbors import EXAMPLE  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.stress import cost_stress_test  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import (COLORS, build_page, figure_to_html, guide_box,  # noqa: E402
                                       table_to_html, warning_box)
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def build_html(out: dict) -> str:
    tab = out["table"]
    fig, ax = plt.subplots(figsize=(8, 3.2))
    ax.plot(tab["multiplier"], tab["net_return_pct"], "o-", color=COLORS["navy"])
    ax.axhline(0, color="black", linewidth=0.8)
    if isinstance(out["breakeven_multiplier"], float):
        ax.axvline(out["breakeven_multiplier"], color=COLORS["green"], linestyle="--", label="break-even cost")
        ax.legend()
    ax.set_xlabel("cost multiplier")
    ax.set_ylabel("net return (%)")
    ax.grid(alpha=0.3)
    breakeven = out["breakeven_multiplier"]
    sections = [
        ("What you are looking at", guide_box(
            f"Strategy {out['strategy']}: the same backtest repeated with the costs multiplied. The starting "
            f"cost is {out['thresholds']['cost_per_side_pct']}% per side (example value: compare it with the real "
            "cost of your broker, to be checked on the date of use). The number of trades should stay the same: "
            "costs do not change the signals.")),
        ("Outcome of gate G3", table_to_html(pd.DataFrame([{
            "outcome": out["outcome"], "gate multiplier": out["thresholds"]["gate_multiplier"],
            "reason": out["reason"],
            "break-even cost (multiplier)": _fmt(breakeven),
            "break-even cost (% per side)": _fmt(out["breakeven_cost_per_side_pct"]),
            "same number of trades": out["same_trades"]}]), index=False)),
        ("Return as costs change", figure_to_html(fig, "Net return by cost multiplier.")),
        ("Table", table_to_html(tab, {c: _fmt for c in ["total_costs", "net_return_pct", "profit_factor",
                                                        "return_drawdown", "cost_per_side_pct"]},
                                index=False)),
        ("Limits", warning_box(out["note"] + " Real costs are not constant: that is why several multiples "
                                             "are tested. The more trials you run, the easier it is to find by "
                                             "chance a result that looks good.")),
    ]
    return build_page(f"Cost stress — {out['strategy']} — {datetime.now():%Y-%m-%d %H:%M}", sections)


def main() -> int:
    parser = argparse.ArgumentParser(description="Cost stress")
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
                print(f"The strategy «{args.strategy}» has no tickers filled in: the cost stress does not run.")
                return 0
        out = cost_stress_test(card, cfg, {t: load_selection(t, cfg) for t in card["tickers"]})
    except BacktesterNotValidated as exc:
        print(f"ERROR: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERROR: {exc}")
        return 1
    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    out["table"].to_csv(folder / f"stress_{out['strategy']}.csv", index=False)
    (folder / f"stress_{out['strategy']}.html").write_text(build_html(out), encoding="utf-8")
    print(f"Strategy: {out['strategy']}" + ("   (EXAMPLE MODE)" if args.example else ""))
    with pd.option_context("display.width", 200):
        print(out["table"].to_string(index=False))
    print(f"Break-even cost: {_fmt(out['breakeven_multiplier'])} (multiplier) = "
          f"{_fmt(out['breakeven_cost_per_side_pct'])} (% per side) — {out['note']}")
    print(f"G3 OUTCOME: {out['outcome']} ({out['reason']})")
    print(f"Saved reports/stress_{out['strategy']}.csv and .html.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
