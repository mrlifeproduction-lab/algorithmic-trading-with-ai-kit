"""Writes a change proposal (prompt 17.3). It changes NOTHING in the system.

Run (all fields are given as options; missing ones are asked when you run it in a terminal):
  python scripts/propose_change.py --type state --component s1 --new-state review \
      --description "..." --reason "..." --criterion-kind threshold --criterion-ref "reports/states.json: s1 ..." \
      [--evidence "reports/..."]
Types: state, configuration, rule, technical. Criterion kinds: threshold, reselection, anomaly, technical error.
A proposal without a criterion written in advance is REFUSED («a bad week» is not a criterion).
Writes state/changes.json (append only), docs/proposals/CH-xxxx.md and the restore point backups/changes/CH-xxxx/.
Exit code: 0 written; 1 refused; 3 configuration error.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.runner import market_zone  # noqa: E402
from tsystem.learning import change_log as cl  # noqa: E402

FIELDS = (("type", "Type (state/configuration/rule/technical)"), ("component", "Component"),
          ("description", "What changes"), ("reason", "Why"),
          ("criterion_kind", "Criterion kind (threshold/reselection/anomaly/technical error)"),
          ("criterion_ref", "Criterion: file and figure that show it"))


def main(argv: list[str] | None = None, root: Path = ROOT, now: datetime | None = None,
         ask: Callable[[str], str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Writes a change proposal; changes nothing else.")
    parser.add_argument("--type", dest="type")
    parser.add_argument("--component")
    parser.add_argument("--new-state", dest="new_state")
    parser.add_argument("--description")
    parser.add_argument("--reason")
    parser.add_argument("--criterion-kind", dest="criterion_kind")
    parser.add_argument("--criterion-ref", dest="criterion_ref")
    parser.add_argument("--evidence")
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    interactive = ask is not None or sys.stdin.isatty()
    ask = ask or input
    values = vars(args)
    for key, label in FIELDS:
        if not values.get(key) and interactive:
            values[key] = ask(f"{label}: ").strip()
    try:
        cfg = load_config(root)
        validate_config(cfg)
        entry = cl.create_proposal(cfg, root, now.astimezone(market_zone(cfg)).date(), change_type=values["type"] or "",
                                   component=values["component"], description=values["description"] or "",
                                   reason=values["reason"] or "", criterion_kind=values["criterion_kind"],
                                   criterion_ref=values["criterion_ref"], evidence=values["evidence"],
                                   new_state=values["new_state"])
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    except (cl.ChangeError, FileNotFoundError) as exc:
        print(f"REFUSED: {exc}")
        return 1
    wait = cfg["settings"]["change"]["cooling_days"]
    print(f"{entry['id']} written: docs/proposals/{entry['id']}.md, restore point {entry['restore_point']}.")
    print(f"Waiting period: {wait} sessions. Then (state changes only): "
          f'python scripts/apply_state_change.py --id {entry["id"]} --confirm "{cl.apply_phrase(entry["id"])}"')
    if entry["type"] == "rule":
        print(cl.rule_steps(entry))
    return 0


if __name__ == "__main__":
    sys.exit(main())
