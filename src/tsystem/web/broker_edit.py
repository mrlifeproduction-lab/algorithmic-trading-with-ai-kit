"""The «Broker» page: enter the Alpaca PAPER keys without editing the .env file by hand.

Rules of this module (they follow the rules of the project):
- the VALUES of the keys are never returned, never logged, never put in an error message: the page only learns
  «present», «missing» or «to fill in»;
- an empty field means «leave it as it is»: you do not have to type a key again to change another one;
- BROKER_PAPER is always written as «true»: the paper keys and the LIVE keys are different variables, so one can
  never be used by mistake in place of the other; switching to live is done only by the mode switch of the interface;
- a PAPER field refuses a key that looks like a live one («AK…») and a LIVE field refuses one that looks like a paper
  one («PK…»): Alpaca key id prefixes, a convenient check and not a guarantee; the real protection is that each kind
  of key is sent only to its own address, fixed in the code;
- the file is written atomically, only the lines of these keys change, and on Linux and Mac it is made readable by you only.
"""
from __future__ import annotations

import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

from tsystem.web.data import env_presence

LOCK = threading.Lock()
MAX_VALUE = 200
VALUE_PATTERN = re.compile(r"^[A-Za-z0-9_:.\-]+$")
LIVE_PREFIX = "AK"
PAPER_PREFIX = "PK"

FIELDS: tuple[dict[str, Any], ...] = (
    {"key": "BROKER_API_KEY", "label": "API key ID", "group": "broker", "required": True,
     "help": "From your Alpaca PAPER account (Paper Trading → API Keys). Paper key ids start with PK."},
    {"key": "BROKER_API_SECRET", "label": "Secret key", "group": "broker", "required": True,
     "help": "Shown by Alpaca only once, when you generate the key. Never share it."},
    {"key": "LIVE_BROKER_API_KEY", "label": "LIVE API key ID (real money)", "group": "live", "required": False,
     "help": "Only for GO LIVE. From your Alpaca LIVE account, never the paper one. Live key ids start with AK."},
    {"key": "LIVE_BROKER_API_SECRET", "label": "LIVE secret key (real money)", "group": "live", "required": False,
     "help": "Only for GO LIVE. Shown by Alpaca only once. Never share it."},
    {"key": "ALERT_BOT_TOKEN", "label": "Alerts bot token (optional)", "group": "alerts", "required": False,
     "help": "Only if you want alert messages on your phone. The system works without it."},
    {"key": "ALERT_CHAT_ID", "label": "Alerts chat id (optional)", "group": "alerts", "required": False,
     "help": "The chat that receives the alerts. Optional."},
)
BY_KEY = {f["key"]: f for f in FIELDS}


class BrokerError(ValueError):
    """The request is not valid. The message never contains a value typed by the user."""


def describe(root: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    """What the page shows: the state of each key (never its value), the mode and the fixed paper address."""
    state = env_presence(root)
    paper = (cfg.get("settings", {}).get("broker") or {}).get("paper_base_url", "")
    ready = all(state.get(f["key"]) == "present" for f in FIELDS if f["required"])
    from tsystem.execution.trading_mode import read_mode
    return {"mode": read_mode(root), "endpoint": paper, "provider": "Alpaca",
            "env_file": (Path(root) / ".env").exists(),
            "fields": [{**f, "status": state.get(f["key"], "missing")} for f in FIELDS],
            "ready": ready and state.get("BROKER_PAPER") == "present"}


def _validate(changes: dict[str, Any]) -> dict[str, str]:
    if not isinstance(changes, dict):
        raise BrokerError("The request is not valid.")
    unknown = set(changes) - set(BY_KEY)
    if unknown:
        raise BrokerError("Unknown field: only the fields of this page can be changed.")
    clean: dict[str, str] = {}
    for key, raw in changes.items():
        value = "" if raw is None else str(raw).strip()
        if not value:
            continue                                         # empty = leave as it is
        label = BY_KEY[key]["label"]
        if len(value) > MAX_VALUE or not VALUE_PATTERN.match(value):
            raise BrokerError(f"«{label}»: use only letters, digits and the signs _ : . - (no spaces, no quotes), "
                              f"at most {MAX_VALUE} characters.")
        if len(value) < 6:
            raise BrokerError(f"«{label}» looks too short: check that you copied all of it.")
        if key == "BROKER_API_KEY" and value.upper().startswith(LIVE_PREFIX):
            raise BrokerError("This looks like the key of a LIVE account. Here only the PAPER keys go: generate them in "
                              "the Paper Trading section of Alpaca. The live keys have their own fields below.")
        if key == "LIVE_BROKER_API_KEY" and value.upper().startswith(PAPER_PREFIX):
            raise BrokerError("This looks like the key of a PAPER account. The LIVE fields take only the keys of your "
                              "real-money account: the paper keys have their own fields above.")
        clean[key] = value
    if not clean:
        raise BrokerError("Nothing to save: type at least one value.")
    return clean


def _merge(lines: list[str], updates: dict[str, str]) -> list[str]:
    """Replaces the lines of the given keys (or adds them); every other line is kept as it is."""
    done: set[str] = set()
    out: list[str] = []
    for line in lines:
        m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        key = m.group(1) if m else None
        if key in updates:
            if key not in done:
                out.append(f"{key}={updates[key]}")
                done.add(key)                                # a duplicated line of the same key is dropped
        else:
            out.append(line)
    out.extend(f"{k}={v}" for k, v in updates.items() if k not in done)
    return out


def apply_changes(root: Path, changes: dict[str, Any]) -> list[str]:
    """Writes the values in the .env file and returns the NAMES of the keys that were written (never the values)."""
    clean = _validate(changes)
    path = Path(root) / ".env"
    with LOCK:
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        merged = _merge(lines, {**clean, "BROKER_PAPER": "true"})
        fd, tmp_name = tempfile.mkstemp(prefix=".env.", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write("\n".join(merged) + "\n")
            if os.name == "posix":
                os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    names = sorted(clean)
    _log(root, "broker keys saved: " + ", ".join(names))
    return names


def _log(root: Path, detail: str) -> None:
    from tsystem.web.settings_edit import _log_action
    _log_action(root, detail)
