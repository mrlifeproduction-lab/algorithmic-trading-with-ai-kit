"""Check of the PRESENCE of the keys in the .env file (prompt 4.3).

It never shows the values, nor their length, nor parts of them.
Run with the environment active:  python scripts/check_env.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

# Placeholder of .env.example (the second one is that of older copies of the kit).
PLACEHOLDERS = ("PUT_YOUR_KEY_HERE", "INSERISCI_QUI")
KEYS = ["BROKER_API_KEY", "BROKER_API_SECRET", "BROKER_PAPER", "ALERT_BOT_TOKEN", "ALERT_CHAT_ID"]


def key_status(values: dict[str, str | None], key: str) -> str:
    """Returns «present», «missing» or «to fill in», without exposing the value."""
    value = values.get(key)
    if value is None or str(value).strip() == "":
        return "missing"
    if str(value).strip() in PLACEHOLDERS:
        return "to fill in"
    return "present"


def check_git(root: Path) -> str:
    """Checks with «git check-ignore» that .env is ignored, if git is available."""
    if shutil.which("git") is None:
        return "git not available: check skipped"
    if not (root / ".git").exists():
        return "no git repository in the folder: check skipped"
    outcome = subprocess.run(
        ["git", "check-ignore", "-q", ".env"], cwd=root, capture_output=True, check=False
    )
    return ".env is ignored by git: OK" if outcome.returncode == 0 else "WARNING: .env is NOT ignored by git"


def main(root: Path | None = None) -> int:
    """Runs the checks and returns the exit code (0 = all fine)."""
    root = root or Path(__file__).resolve().parent.parent
    path = root / ".env"
    if not path.exists():
        print(
            "The .env file does not exist. Create it by copying .env.example to .env "
            "(from File Explorer or Finder) and enter the values by hand."
        )
        return 2

    values = dotenv_values(path)
    for key in KEYS:
        print(f"{key}: {key_status(values, key)}")

    code = 0
    paper = str(values.get("BROKER_PAPER") or "").strip().lower()
    if paper != "true":
        print("ERROR: BROKER_PAPER must be «true». The system works only in paper trading.")
        code = 1

    print(check_git(root))
    return code


if __name__ == "__main__":
    sys.exit(main())
