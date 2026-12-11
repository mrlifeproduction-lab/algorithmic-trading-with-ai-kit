"""Core search in five steps (prompt 13.1). One step at a time, with two approvals.

Usage:
  python scripts/run_core_search.py --step 1                 candidate pairs (then: approval)
  python scripts/run_core_search.py --step 2 --approved      backtest of the pairs (after your «go ahead»)
  python scripts/run_core_search.py --step 3                 neighbors of the switch
  python scripts/run_core_search.py --step 4                 writes docs/lock_criteria_core.md (then: approval)
  python scripts/run_core_search.py --step 5 --approved      ONE read of the lock window
Steps 1–4 use only the selection window. Step 5 reads the lock window ONCE
(access ledger) and writes the outcome in the core block of config/strategies.yaml.
Every step updates reports/core_search.md and reports/core_search.html.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import core_search as cs  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import DataIntegrityError, LockNotEnabledError, load_selection  # noqa: E402
from tsystem.learning.experiment_log import trials_for  # noqa: E402
from tsystem.monitoring.report import build_page, guide_box, table_to_html, warning_box  # noqa: E402

COLUMNS = ["engine", "safe", "trend_sma", "trend_buffer_pct", "core_net_return_pct", "core_max_drawdown_pct",
           "core_return_drawdown", "bench_net_return_pct", "bench_max_drawdown_pct", "switches", "switches_per_year",
           "core_costs", "passes", "reason"]


def _state(step: str):
    try:
        return cs.load_state(step)
    except FileNotFoundError:
        return None


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def write_report(cfg: dict) -> None:
    """reports/core_search.md and .html with what has been run so far."""
    s1, s2, s3, s5 = _state("step1"), _state("step2"), _state("step3"), _state("step5")
    looks = lock_summary(cfg)["reads"]
    trials = trials_for(cfg, "core")
    md = [f"# Core search — {datetime.now():%Y-%m-%d %H:%M}", "",
          "The core is judged against the «benchmark»: always invested in the engine at the same exposure. "
          "No promise: it is the past, with example costs.", ""]
    sections = [("What you are looking at", guide_box(md[2]))]
    if s1:
        t = pd.DataFrame(s1["pairs"])
        md += ["## Step 1 — pairs", t.to_string(index=False), ""]
        sections.append(("Step 1 — candidate pairs", table_to_html(t, index=False)))
    if s2:
        t = pd.DataFrame(s2["table"])
        md += ["## Step 2 — backtest of the pairs (selection window)", t.to_string(index=False),
               f"Choice: {s2['choice']['engine']}/{s2['choice']['safe']}" if s2["choice"] else
               "No pair passes the preselection.", ""]
        sections.append(("Step 2 — pairs", table_to_html(t[[c for c in COLUMNS if c in t]],
                                                         {c: _fmt for c in COLUMNS}, index=False)))
    if s3:
        t = pd.DataFrame(s3["table"])
        md += [f"## Step 3 — neighbors: {s3['outcome']}", t.to_string(index=False), ""]
        sections.append((f"Step 3 — neighbors: {s3['outcome']}", table_to_html(
            t[[c for c in COLUMNS + ["neighbor_ok"] if c in t]], {c: _fmt for c in COLUMNS}, index=False)))
    if s5:
        md += [f"## Step 5 — lock window: {s5['outcome']}", s5["reason"], json.dumps(s5["core"]),
               json.dumps(s5["benchmark"]), ""]
        sections.append((f"Step 5 — lock window: {s5['outcome']}", table_to_html(pd.DataFrame(
            [{"who": "core", **s5["core"]}, {"who": "benchmark", **s5["benchmark"]}]), index=False)))
    md += [f"Trials recorded for the core: {trials}. Reads of the lock window («one look» reads): {looks}.",
           "The more trials you run, the easier it is to find by chance a result that looks good."]
    sections.append(("Trials and «one look» reads", warning_box(md[-2] + " " + md[-1])))
    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    (folder / "core_search.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (folder / "core_search.html").write_text(build_page("Core search", sections), encoding="utf-8")


def _data(cfg, pairs: pd.DataFrame) -> dict:
    tickers = sorted(set(pairs["engine"]) | set(pairs["safe"]))
    return {t: load_selection(t, cfg) for t in tickers}


def main() -> int:
    parser = argparse.ArgumentParser(description="Core search (prompt 13.1)")
    parser.add_argument("--step", required=True, choices=["1", "2", "3", "4", "5"])
    parser.add_argument("--approved", action="store_true",
                        help="explicit confirmation of your «go ahead» (required for steps 2 and 5)")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        if args.step == "1":
            pairs = cs.candidate_pairs(cfg)
            cs.save_state("step1", {"pairs": pairs.to_dict(orient="records")})
            print(pairs.to_string(index=False))
            n = int(pairs["included"].sum())
            print(f"\nPairs included: {n} of {len(pairs)} → step 2 involves {n} trials (one per pair).")
            print("STOP HERE: step 2 runs only after your «go ahead» (--step 2 --approved).")
        elif args.step == "2":
            if not args.approved:
                print("Step 2 requires your «go ahead» on the pairs: run again with --approved.")
                return 1
            pairs = pd.DataFrame(cs.load_state("step1")["pairs"])
            out = cs.search_pairs(pairs, cfg, _data(cfg, pairs[pairs["included"]]))
            cs.save_state("step2", {"table": out["table"].to_dict(orient="records"), "choice": out["choice"]})
            with pd.option_context("display.width", 220, "display.max_colwidth", 60):
                print(out["table"][[c for c in COLUMNS if c in out["table"]]].to_string(index=False))
            print("\nChoice: " + (f"{out['choice']['engine']}/{out['choice']['safe']}" if out["choice"] else
                                  "no pair passes the preselection: the core is not admitted."))
        elif args.step == "3":
            choice = cs.load_state("step2")["choice"]
            if not choice:
                print("No pair chosen at step 2: step 3 does not run.")
                return 0
            out = cs.core_neighbors(choice, cfg, _data(cfg, pd.DataFrame([choice])))
            cs.save_state("step3", {"table": out["table"].to_dict(orient="records"), "outcome": out["outcome"],
                                    "choice": choice})
            with pd.option_context("display.width", 220):
                print(out["table"][[c for c in COLUMNS + ["neighbor_ok"] if c in out["table"]]].to_string(index=False))
            print(f"\nNeighbor OUTCOME: {out['outcome']}" + ("" if out["outcome"] == "hill" else
                                                           " → the core is NOT admitted: stop, without looking for "
                                                           "other parameters."))
        elif args.step == "4":
            s3 = cs.load_state("step3")
            if s3["outcome"] != "hill":
                print("The core is a «peak» at step 3: it is not admitted and the criterion is not written.")
                return 0
            path = cs.write_criterion(s3["choice"], cfg)
            print(path.read_text(encoding="utf-8"))
            print("STOP HERE: the lock window is read only after your «go ahead» (--step 5 --approved).")
        else:
            if not args.approved:
                print("Step 5 reads the lock window ONCE and requires your «go ahead» on the criterion: "
                      "run again with --approved.")
                return 1
            choice = cs.load_state("step3")["choice"]
            out = cs.read_lock_once(choice, cfg)
            state = cs.apply_outcome(out["outcome"], choice)
            cs.save_state("step5", {**out, "choice": choice, "state": state})
            row = (f"| {datetime.now().isoformat(timespec='seconds')} | core {cs.params_fingerprint(choice)} | "
                   f"{out['outcome']} | G6 | {out['reason']} | {trials_for(cfg, 'core')} |\n")
            with (ROOT / "docs" / "validation.md").open("a", encoding="utf-8") as f:
                f.write(row)
            label = "VALIDATED" if out["outcome"] == "passed" else "NOT VALIDATED"
            with (ROOT / "docs" / "hypotheses.md").open("a", encoding="utf-8") as f:
                f.write(f"\n- Core {cs.params_fingerprint(choice)}: {label} on {datetime.now():%Y-%m-%d} "
                        f"({out['outcome']}: {out['reason']}).\n")
            print(f"Lock window OUTCOME: {out['outcome']} — {out['reason']}")
            print(f"config/strategies.yaml: core.state = {state}")
        write_report(cfg)
        print(f"\nTrials recorded for the core: {trials_for(cfg, 'core')}   "
              f"reads of the lock window: {lock_summary(cfg)['reads']}")
        print("Updated reports/core_search.md and .html.")
    except BacktesterNotValidated as exc:
        print(f"ERROR: {exc}")
        return 1
    except (ConfigError, FileNotFoundError, DataIntegrityError, KeyError, ValueError, LockLedgerError,
            LockNotEnabledError) as exc:
        print(f"ERROR: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
