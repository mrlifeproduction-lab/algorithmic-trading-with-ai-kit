"""Replacement of a sleeve (prompt 17.2) in three steps, each with your confirmation.

  python scripts/apply_rotation.py --out OLD --in NEW@TICKER --step criterion
      repeats the five checks and WRITES the criterion docs/lock_criteria_NEW-TICKER.md. Then you say «va bene».
  python scripts/apply_rotation.py --out OLD --in NEW@TICKER --step read --confirm "READ THE LOCK WINDOW ONCE FOR NEW@TICKER"
      ONE read of the lock window (gate G6). The outcome is applied as in 13.2: failed → state out; not decidable →
      stays on the bench; passed → NOTHING changes yet.
  python scripts/apply_rotation.py --out OLD --in NEW@TICKER --step apply --confirm "REPLACE OLD WITH NEW@TICKER"
      only if G6 passed: OLD → out, NEW → active with GRADUAL ENTRY, one row in docs/change_log.md.
A replacement is never forced: a candidate that is not eligible is refused. Run it when no cycle is running.
Exit code: 0 done; 1 refused or error; 2 waiting for your confirmation.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import satellite_search as ss  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import DataIntegrityError, LockNotEnabledError  # noqa: E402
from tsystem.execution.runner import market_zone  # noqa: E402
from tsystem.learning import bench  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402


def _eligible_in_saved_report(out_id: str, card_id: str, root: Path) -> None:
    saved = bench.load_saved_report(out_id, root)
    row = next((c for c in saved["candidates"] if c["card"] == card_id), None)
    if row is None or not row["eligible"]:
        raise bench.BenchError(f"{card_id} is not eligible in reports/rotation_{out_id}.json: a replacement is never "
                               "forced. Run the criterion step again to repeat the checks.")


def main(argv: list[str] | None = None, root: Path = ROOT, now: datetime | None = None, data=None,
         signal_functions=None, log: bool = True) -> int:
    parser = argparse.ArgumentParser(description="Replacement of a sleeve from the bench, with confirmations.")
    parser.add_argument("--out", required=True)
    parser.add_argument("--in", dest="incoming", required=True, help="card of the candidate: <strategy>@<TICKER>")
    parser.add_argument("--step", required=True, choices=["criterion", "read", "apply"])
    parser.add_argument("--confirm", default="", help="the exact confirmation phrase")
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    try:
        cfg = load_config(root)
        validate_config(cfg)
        card = bench.find_card(cfg, args.incoming)
        if args.step == "criterion":
            rep = bench.propose_replacement(cfg, args.out, data=data, signal_functions=signal_functions, root=root, log=log)
            bench.save_report(rep, root)
            row = next((c for c in rep.candidates if c["card"] == card["id"]), None)
            if row is None or not row["eligible"]:
                print(bench.report_markdown(rep))
                print(f"REFUSED: {card['id']} does not satisfy the five checks. A replacement is never forced.")
                return 1
            path = ss.write_criterion(card, cfg, root)
            print(path.read_text(encoding="utf-8"))
            print("STOP HERE: read the criterion. The lock window is read only after your go-ahead:\n"
                  f'  --step read --confirm "{bench.CONFIRM_READ.format(card=card["id"])}"')
            return 2
        if args.step == "read":
            phrase = bench.CONFIRM_READ.format(card=card["id"])
            if args.confirm != phrase:
                print(f'Confirmation needed: --confirm "{phrase}". The lock window is read ONCE.')
                return 2
            _eligible_in_saved_report(args.out, card["id"], root)
            out = ss.read_lock_once(card, cfg, root, signal_functions)
            if out["outcome"] == "failed":
                ss.apply_outcome(card, "failed", root)
            elif out["outcome"] == "not decidable":
                ss.apply_outcome(card, "not decidable", root)
            word = {"passed": "VALIDATED", "failed": "NOT VALIDATED"}.get(out["outcome"], "NOT DECIDABLE")
            stamp = datetime.now().isoformat(timespec="seconds")
            with (root / "docs" / "validation.md").open("a", encoding="utf-8") as f:
                f.write(f"| {stamp} | {card['id']} | {out['outcome']} | G6 | {out['reason']} | — |\n")
            with (root / "docs" / "hypotheses.md").open("a", encoding="utf-8") as f:
                f.write(f"\n- {datetime.now():%Y-%m-%d} — {card['id']}: {word} (lock window: {out['reason']}; rotation for {args.out})\n")
            print(f"{card['id']}: {out['outcome']} — {out['reason']}")
            print(f"«One look» reads of the lock window in total: {lock_summary(cfg, root)['reads']}.")
            if out["outcome"] == "passed":
                print(f'Nothing changed yet. To apply: --step apply --confirm "{bench.CONFIRM_APPLY.format(out=args.out, card=card["id"])}"')
            return 0
        phrase = bench.CONFIRM_APPLY.format(out=args.out, card=card["id"])
        if args.confirm != phrase:
            print(f'Confirmation needed: --confirm "{phrase}".')
            return 2
        text = ss.lock_outcome(cfg, card["id"], root)
        if text is None:
            raise bench.BenchError(f"No recorded read of the lock window for {card['id']}: run --step read first.")
        today = now.astimezone(market_zone(cfg)).date()
        applied = bench.apply_replacement(cfg, args.out, card, today, text, root)
        print(f"{args.out}: {applied['out']}\n{card['strategy']}: {applied['in']}\ngradual entry: {applied['ramp']}")
        print("Registered in docs/change_log.md. The outgoing sleeve's open positions are closed by the next evening cycle "
              "(a component that is no longer in the account has target zero).")
        return 0
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    except (bench.BenchError, BacktesterNotValidated, RegistryError, LockLedgerError, LockNotEnabledError,
            DataIntegrityError, FileNotFoundError, FileExistsError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
