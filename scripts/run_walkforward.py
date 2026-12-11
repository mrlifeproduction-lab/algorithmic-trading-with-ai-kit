"""Walk-forward with fixed parameters (prompt 12.4).

Usage:  python scripts/run_walkforward.py --strategy ID   (or --example: example card on IWM)
It splits the selection window into consecutive segments and measures the strategy in each one, without
recalibrating anything. Saves reports/walkforward_<ID>.csv and reports/walkforward_<ID>.html.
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
from tsystem.backtest.walkforward import walkforward_test  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import (COLORS, build_page, figure_to_html, guide_box,  # noqa: E402
                                       table_to_html, warning_box)
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def build_html(out: dict, cfg: dict) -> str:
    tab = out["table"]
    wf = cfg["settings"]["walkforward"]
    fig, ax = plt.subplots(figsize=(9, 3.2))
    values = pd.to_numeric(tab["net_return_pct"], errors="coerce")
    colors = [COLORS["green"] if e == "passed" else COLORS["grey"] if e == "not evaluable" else COLORS["navy"]
              for e in tab["outcome"]]
    ax.bar([str(d) for d in tab["start"]], values.fillna(0), color=colors)
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_ylabel("net return of the segment (%)")
    ax.tick_params(axis="x", rotation=45)
    ax.grid(alpha=0.3, axis="y")
    worst = out["worst"]
    sections = [
        ("What you are looking at", guide_box(
            f"Strategy {out['strategy']}. The selection window is split into consecutive segments of "
            f"{wf['test_months']} months; in each one the account starts from cash only and the parameters are those "
            "of the card, without recalibrating anything. A segment is evaluable with at least "
            f"{wf['min_trades_per_segment']} trades. Green = passed, blue = not passed, grey = not evaluable.")),
        ("Outcome of gate G4", table_to_html(pd.DataFrame([{
            "outcome": out["outcome"], "evaluable segments": out["evaluable"], "minimum": wf["min_segments"],
            "passed": out["passed"], "passed (%)": out["pct_passed"], "threshold (%)": wf["min_pass_pct"],
            "worst segment": "—" if worst is None else
            f"{worst['start']} → {worst['end']}: {worst['net_return_pct']:.2f}% of the account"}]),
            {"passed (%)": _fmt}, index=False)),
        ("Return by segment", figure_to_html(fig, "Net return of each segment, costs included.")),
        ("Segments", table_to_html(tab, {"net_return_pct": _fmt, "profit_factor": _fmt,
                                         "max_drawdown_pct": _fmt}, index=False)),
        ("Limits", warning_box(" ".join(out["notes"] + [
            "Few trades per segment mean a lot of uncertainty. The walk-forward looks at the past: it guarantees "
            "nothing about the future. The more trials you run, the easier it is to find by chance a result that "
            "looks good."]))),
    ]
    return build_page(f"Walk-forward — {out['strategy']} — {datetime.now():%Y-%m-%d %H:%M}", sections)


def main() -> int:
    parser = argparse.ArgumentParser(description="Walk-forward with fixed parameters")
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
                print(f"The strategy «{args.strategy}» has no tickers filled in: the walk-forward does not run.")
                return 0
        data = {t: load_selection(t, cfg) for t in card["tickers"]}
        out = walkforward_test(card, cfg, data)
    except BacktesterNotValidated as exc:
        print(f"ERROR: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERROR: {exc}")
        return 1
    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    out["table"].to_csv(folder / f"walkforward_{out['strategy']}.csv", index=False)
    (folder / f"walkforward_{out['strategy']}.html").write_text(build_html(out, cfg), encoding="utf-8")
    print(f"Strategy: {out['strategy']}" + ("   (EXAMPLE MODE)" if args.example else ""))
    with pd.option_context("display.width", 200, "display.max_colwidth", 40):
        print(out["table"].drop(columns=["note"]).to_string(index=False))
    print(f"\nEvaluable segments: {out['evaluable']}   passed: {out['passed']} ({out['pct_passed']:.0f}%)")
    if out["worst"]:
        w = out["worst"]
        print(f"Worst segment: {w['start']} → {w['end']}: {w['net_return_pct']:.2f}% of the account")
    print(f"G4 OUTCOME: {out['outcome']}")
    for n in out["notes"]:
        print(f"Note: {n}")
    print(f"Saved reports/walkforward_{out['strategy']}.csv and .html.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
