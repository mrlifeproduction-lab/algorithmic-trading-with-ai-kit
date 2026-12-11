"""Sleeve search (prompt 13.2). One step at a time, with the approvals.

Usage:
  python scripts/run_satellite_search.py --step A                funnel G1–G5 for each (strategy, ticker)
  python scripts/run_satellite_search.py --step A --approved     in addition: the strategies rejected on ALL their
                                                                 tickers move to state: out (after your «go ahead»)
  python scripts/run_satellite_search.py --step B                sequential selection and bench
  python scripts/run_satellite_search.py --step C                writes the criteria docs/lock_criteria_<ID>.md
                                                                 (then: approval)
  python scripts/run_satellite_search.py --step D --approved     ONE read of the lock window for each
                                                                 chosen sleeve, and the outcome in strategies.yaml
Steps A–C use only the selection window. Every step updates reports/satellites_selection.*.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import satellite_search as ss  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import DataIntegrityError, LockNotEnabledError, load_selection  # noqa: E402
from tsystem.monitoring.report import build_page, guide_box, table_to_html, warning_box  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402

GUIDE = ("Each row is a (strategy, ticker) pair. A sleeve is chosen if it IMPROVES THE ACCOUNT "
         "(return/drawdown) and is not a duplicate of the sleeves already chosen. Those that pass the funnel but "
         "find no seat go to the bench, with the reason. No promise: it is the past, with example costs.")


def _state(step: str):
    try:
        return ss.load_state(step)
    except FileNotFoundError:
        return None


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def write_report(cfg: dict) -> None:
    """reports/satellites_selection.csv and .html with what has been run so far."""
    sa, sb, sc, sd = _state("A"), _state("B"), _state("C"), _state("D")
    sections = [("What you are looking at", guide_box(GUIDE))]
    csv_rows = []
    if sa:
        t = pd.DataFrame(sa["table"])
        sections.append(("Step A — funnel G1–G5", table_to_html(t, index=False) if len(t) else
                         warning_box(sa.get("note", "no card"))))
    if sb:
        steps = pd.DataFrame(sb["steps"])
        text = " ".join(sb["notes"]) + f" Chosen: {', '.join(sb['chosen']) or 'none'}."
        sections.append(("Step B — sequential selection", guide_box(text) +
                         (table_to_html(steps, {c: _fmt for c in steps.columns}, index=False) if len(steps) else "")))
        bench = pd.DataFrame([{"card": k, "reason": v} for k, v in sb["bench"].items()])
        if len(bench):
            sections.append(("Bench", table_to_html(bench, index=False)))
        csv_rows = steps.to_dict(orient="records")
    if sc:
        sections.append(("Step C — criteria written", guide_box("Files: " + ", ".join(sc["files"]))))
    if sd:
        sections.append(("Step D — lock window", table_to_html(pd.DataFrame(sd["outcomes"]), index=False)))
    looks = lock_summary(cfg)["reads"]
    sections.append(("Trials and «one look» reads", warning_box(
        f"Reads of the lock window («one look» reads) in total: {looks}. Every attempt of step B is a "
        "trial recorded in docs/experiments.csv. The more trials you run, the easier it is to find by chance a "
        "result that looks good.")))
    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    pd.DataFrame(csv_rows).to_csv(folder / "satellites_selection.csv", index=False)
    (folder / "satellites_selection.html").write_text(build_page("Sleeve search", sections), encoding="utf-8")


def _data(cfg, cards: list[dict]) -> dict:
    tickers = {c["ticker"] for c in cards}
    core = (cfg.get("strategies") or {}).get("core") or {}
    if core.get("state") in ("active", "observation"):
        tickers |= {str(core[k]).upper() for k in ("engine", "safe") if core.get(k)}
    return {t: load_selection(t, cfg) for t in sorted(tickers)}


def _cards_by_id(cfg, ids: list[str]) -> list[dict]:
    everything = {c["id"]: c for c in ss.work_cards(cfg)}
    missing = [i for i in ids if i not in everything]
    if missing:
        raise ValueError(f"Cards no longer in the registry: {', '.join(missing)}. Run again from step A.")
    return [everything[i] for i in ids]


def main() -> int:
    parser = argparse.ArgumentParser(description="Sleeve search (prompt 13.2)")
    parser.add_argument("--step", required=True, choices=["A", "B", "C", "D"])
    parser.add_argument("--approved", action="store_true",
                        help="explicit confirmation of your «go ahead» (step A: rejected → out; step D: required)")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        if args.step == "A":
            cards = ss.work_cards(cfg)
            if not cards:
                note = ("No sleeve strategy has tickers filled in (prompt 8.2): there is nothing to pass through "
                        "the funnel.")
                ss.save_state("A", {"table": [], "note": note})
                print(note)
            else:
                t = ss.funnel_table(cards, cfg, _data(cfg, cards))
                ss.save_state("A", {"table": t.to_dict(orient="records")})
                with pd.option_context("display.width", 220, "display.max_colwidth", 70):
                    print(t.to_string(index=False))
                rejected = sorted(set(t["strategy"]) - set(t.loc[t["outcome"] != "rejected", "strategy"]))
                print(f"\nTotal trials recorded: {int(t['trials'].sum())}.")
                if rejected:
                    if args.approved:
                        for sid in rejected:
                            ss.set_sleeve_fields(sid, {"state": "out"})
                        print(f"Rejected on all tickers → state: out: {', '.join(rejected)}.")
                    else:
                        print(f"Rejected on all tickers: {', '.join(rejected)}. They move to «out» only after "
                              "your «go ahead» (--step A --approved).")
        elif args.step == "B":
            sa = ss.load_state("A")
            admitted = [r["card"] for r in sa["table"] if r["outcome"] == "admitted to the funnel"]
            if not admitted:
                note = "No card «admitted to the funnel» at step A: no sleeve to choose."
                ss.save_state("B", {"chosen": [], "bench": {}, "steps": [], "notes": [note], "empty_account": True})
                print(note)
            else:
                cards = _cards_by_id(cfg, admitted)
                data = _data(cfg, cards)
                out = ss.sequential_selection(cards, cfg, data, core=ss.core_component(cfg, data))
                ss.save_state("B", {"chosen": out["chosen"], "bench": out["bench"],
                                    "steps": out["steps"].to_dict(orient="records"), "notes": out["notes"],
                                    "empty_account": out["empty_account"]})
                print("\n".join(out["notes"]))
                with pd.option_context("display.width", 220):
                    print(out["steps"].to_string(index=False))
                print(f"\nChosen: {', '.join(out['chosen']) or 'none'}")
                for k, v in out["bench"].items():
                    print(f"Bench: {k} — {v}")
        elif args.step == "C":
            chosen = ss.load_state("B")["chosen"]
            if not chosen:
                print("No sleeve chosen at step B: no criterion to write.")
                ss.save_state("C", {"files": []})
            else:
                files = []
                for card in _cards_by_id(cfg, chosen):
                    path = ss.write_criterion(card, cfg)
                    files.append(str(path.relative_to(ROOT)))
                    print(path.read_text(encoding="utf-8"))
                ss.save_state("C", {"files": files})
                print("STOP HERE: the lock window is read only after your «go ahead» (--step D --approved).")
        else:
            if not args.approved:
                print("Step D reads the lock window ONCE per sleeve and requires your «go ahead» on the "
                      "criteria: run again with --approved.")
                return 1
            chosen = ss.load_state("B")["chosen"]
            outcomes = []
            for card in _cards_by_id(cfg, chosen):
                out = ss.read_lock_once(card, cfg)
                fields = ss.apply_outcome(card, out["outcome"])
                outcomes.append({"card": card["id"], "outcome": out["outcome"], "reason": out["reason"],
                                 "fields written": str(fields)})
                with (ROOT / "docs" / "validation.md").open("a", encoding="utf-8") as f:
                    f.write(f"| {datetime.now().isoformat(timespec='seconds')} | {card['id']} | {out['outcome']} | "
                            f"G6 | {out['reason']} | — |\n")
                word = {"passed": "VALIDATED", "failed": "NOT VALIDATED"}.get(out["outcome"], "NOT DECIDABLE")
                with (ROOT / "docs" / "hypotheses.md").open("a", encoding="utf-8") as f:
                    f.write(f"\n- {datetime.now():%Y-%m-%d} — {card['id']}: {word} (lock window: "
                            f"{out['reason']})\n")
                print(f"{card['id']}: {out['outcome']} — {out['reason']}")
            ss.save_state("D", {"outcomes": outcomes})
            print(f"«One look» reads of the lock window in total: {lock_summary(cfg)['reads']}.")
        write_report(cfg)
        print("Report: reports/satellites_selection.html")
        return 0
    except (BacktesterNotValidated, ConfigError, RegistryError, LockLedgerError, LockNotEnabledError,
            DataIntegrityError, FileNotFoundError, FileExistsError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
