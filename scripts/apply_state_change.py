"""Applies, registers or restores a change (prompt 17.3). Every mode needs your exact confirmation phrase.

  python scripts/apply_state_change.py --fingerprint
        records the FIRST reference fingerprint of config/strategies.yaml and config/settings.yaml (no change id used)
  python scripts/apply_state_change.py --id CH-0001 --confirm "APPLY CH-0001"
        applies a «state» change: criterion, waiting period, phrase, diff, restore point, edit, TESTS, record.
        If the tests fail the files go back as they were. A suspension is lifted only if the new state is active/observation.
  python scripts/apply_state_change.py --register CH-0002 --confirm "APPLY CH-0002"
        records a «configuration» or «technical» change that you made BY HAND (there is no script for those edits)
  python scripts/apply_state_change.py --restore CH-0001 --confirm "RESTORE CH-0001"
        puts the two files back as they were when the proposal was written, and records the withdrawal
A change of type «rule» is never applied: the script prints the steps (new hypothesis, full funnel).
Exit code: 0 done; 1 refused or error; 2 waiting for the confirmation phrase.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.runner import market_zone  # noqa: E402
from tsystem.learning import change_log as cl  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402


def main(argv: list[str] | None = None, root: Path = ROOT, now: datetime | None = None, test_runner=None,
         calendar=None) -> int:
    parser = argparse.ArgumentParser(description="Applies, registers or restores a change, with confirmation.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fingerprint", action="store_true", help="record the first reference fingerprint")
    mode.add_argument("--id", help="apply a state change")
    mode.add_argument("--register", help="register a configuration/technical change made by hand")
    mode.add_argument("--restore", help="restore the files of a proposal")
    parser.add_argument("--confirm", default="", help="the exact confirmation phrase")
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    try:
        cfg = load_config(root)
        validate_config(cfg)
        today = now.astimezone(market_zone(cfg)).date()
        if args.fingerprint:
            prints = cl.record_baseline(root, today)
            print("Reference fingerprint recorded: " + ", ".join(f"{k} {v[:12]}…" for k, v in prints.items()))
            return 0
        if args.restore:
            if args.confirm != cl.restore_phrase(args.restore):
                print(f'Confirmation needed: --confirm "{cl.restore_phrase(args.restore)}".')
                return 2
            out = cl.restore(cfg, root, args.restore, args.confirm, today)
            print(f"{out['id']}: files restored and withdrawal recorded.")
            return 0
        ch_id = args.register or args.id
        entry = cl.proposals(root).get(ch_id)
        if entry is None:
            print(f"ERROR: {ch_id} not found in state/changes.json.")
            return 1
        if args.id and entry["type"] == "rule":
            print(cl.rule_steps(entry))
            return 1
        if args.confirm != cl.apply_phrase(ch_id):
            wait = cl.cooling_remaining(entry, cfg, today, calendar)
            print(f"{ch_id}: {entry['type']} change on {entry['component']} (criterion {entry['criterion']['kind']}: "
                  f"{entry['criterion']['reference']}); waiting sessions left: {wait}.")
            print(f'Confirmation needed: --confirm "{cl.apply_phrase(ch_id)}".')
            return 2
        if args.register:
            out = cl.register_manual(cfg, root, ch_id, args.confirm, today, test_runner, calendar)
            print(f"{out['id']} registered. Tests: {out['tests']}")
            return 0
        out = cl.apply_state_change(cfg, root, ch_id, args.confirm, today, test_runner, calendar)
        old, new = out["diff"]["state"]
        print(f"{out['id']} applied: {out['diff']['component']} {old} → {new}. Tests: {out['tests']}")
        if out["suspension_lifted"]:
            print("The suspension of new entries was lifted.")
        print(f"Restore point: backups/changes/{out['id']}/ (undo with --restore {out['id']}).")
        return 0
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    except (cl.ChangeError, RegistryError, FileNotFoundError, ValueError) as exc:
        print(f"REFUSED: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
