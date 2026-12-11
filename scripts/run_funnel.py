"""Validation funnel (prompt 12.3).

Usage:  python scripts/run_funnel.py --strategy ID
        python scripts/run_funnel.py --all        («candidate» strategies with tickers filled in)
        python scripts/run_funnel.py --example    (the book's example card on IWM: demonstration)
Saves reports/funnel_<ID>.json and reports/funnel_<ID>.html and adds a row to docs/validation.md.
It never reads the lock window and does NOT change config/strategies.yaml: it only proposes.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from run_neighbors import EXAMPLE  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.funnel import FunnelReport, record_validation, run_funnel, save_json  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402
from tsystem.monitoring.report import build_page, guide_box, table_to_html, warning_box  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

SENTENCE = "The more trials you run, the easier it is to find by chance a result that looks good."


def _table(r: FunnelReport) -> pd.DataFrame:
    return pd.DataFrame([{"gate": g["code"], "name": g["name"], "outcome": g["outcome"],
                          "values": "; ".join(f"{k}: {v}" for k, v in g["values"].items()) or "—",
                          "thresholds": "; ".join(f"{k}: {v}" for k, v in g["thresholds"].items()) or "—",
                          "reason": g["reason"]} for g in r.gates])


def build_html(r: FunnelReport) -> str:
    sections = [
        ("What you are looking at", guide_box(
            "The validation funnel: the gates G1 (minimum checks), G2 (neighbors), G3 (doubled costs), G4 "
            "(walk-forward), G5 (Monte Carlo) and G6 (lock window) are passed in order; at the first one not passed "
            "the strategy exits. «Not available» does not count as passed. «Admitted to the funnel» does NOT mean "
            "«validated»: the lock window has not been read yet.")),
        ("Outcome", table_to_html(pd.DataFrame([{"strategy": r.strategy, "outcome": r.outcome,
                                                 "exit gate": r.exit_gate or "—", "reason": r.reason,
                                                 "trials recorded": r.trials}]), index=False)),
        ("Gates", table_to_html(_table(r), index=False)),
        ("Trials", warning_box(f"Trials recorded for this strategy: {r.trials}. {SENTENCE}")),
    ]
    return build_page(f"Validation funnel — {r.strategy} — {r.date}", sections)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validation funnel")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--strategy", help="id of the strategy")
    group.add_argument("--all", action="store_true", help="all the candidates with tickers filled in")
    group.add_argument("--example", action="store_true", help="the book's example card on IWM")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        _, sleeves = load_strategies(cfg)
        if args.example:
            cards = [EXAMPLE]
        elif args.all:
            cards = [s.info for s in sleeves if s.info["state"] == "candidate" and s.info.get("tickers")]
        else:
            cards = [s.info for s in sleeves if s.info["id"] == args.strategy]
            if not cards:
                print(f"ERROR: the strategy «{args.strategy}» is not in the registry.")
                return 1
            if not cards[0].get("tickers"):
                print(f"The strategy «{args.strategy}» has no tickers filled in: the funnel does not run "
                      "(the tickers are filled in after the pairing, prompt 8.2).")
                return 0
        if not cards:
            print("No «candidate» strategy with tickers filled in: nothing to pass through the funnel.")
            print("The tickers are filled in config/strategies.yaml after the pairing (prompt 8.2).")
            return 0
        folder = ROOT / "reports"
        folder.mkdir(exist_ok=True)
        for card in cards:
            r = run_funnel(card["id"], cfg, strategy=card)
            save_json(r, folder / f"funnel_{r.strategy}.json")
            (folder / f"funnel_{r.strategy}.html").write_text(build_html(r), encoding="utf-8")
            record_validation(r)
            print(f"\nStrategy: {r.strategy}" + ("   (EXAMPLE MODE)" if args.example else ""))
            with pd.option_context("display.width", 200, "display.max_colwidth", 90):
                print(_table(r)[["gate", "name", "outcome", "reason"]].to_string(index=False))
            print(f"OUTCOME: {r.outcome}" + (f" (exit at {r.exit_gate})" if r.exit_gate else "") +
                  f"   trials recorded: {r.trials}")
            print(f"Saved reports/funnel_{r.strategy}.json and .html; row added to docs/validation.md.")
        print(f"\n{SENTENCE}")
        print("config/strategies.yaml was NOT changed: the states change only with your consent.")
    except BacktesterNotValidated as exc:
        print(f"ERROR: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERROR: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
