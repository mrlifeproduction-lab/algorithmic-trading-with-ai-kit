"""Removes the runner lock (prompt 15.1), only after an explicit confirmation.

Usage:  python scripts/clear_lock.py

A stale lock means that a cycle stopped halfway. BEFORE removing it, check logs/events.jsonl and run
scripts/reconcile.py. You must type the phrase: REMOVE THE LOCK
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ROOT as PROJECT_ROOT  # noqa: E402
from tsystem.monitoring import events  # noqa: E402

PHRASE = "REMOVE THE LOCK"


def main(root: Path = PROJECT_ROOT, answer: str | None = None) -> int:
    events.configure(root)
    lock = root / "state" / "runner.lock"
    if not lock.exists():
        print("No lock present: nothing to remove.")
        return 0
    try:
        content = json.loads(lock.read_text(encoding="utf-8"))
        print(f"Lock created at {content.get('started_utc')} (process {content.get('pid')}).")
    except (OSError, json.JSONDecodeError):
        print("The lock file is present but not readable.")
    print("Check logs/events.jsonl and run scripts/reconcile.py before going on.")
    typed = answer if answer is not None else input(f"Type {PHRASE} to remove it (anything else cancels): ")
    if typed.strip() != PHRASE:
        print("Cancelled: the lock was NOT removed.")
        return 2
    lock.unlink()
    events.emit("WARNING", "LOCK_REMOVED", "runner lock removed by hand with the confirmation phrase")
    print("Lock removed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
