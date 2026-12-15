"""Event log (prompt 15.1): one JSON line per event in logs/events.jsonl.

emit(level, code, message, details) writes the line and calls the registered handlers (prompt 15.3 adds the
alerts). Nothing secret is ever written: every text and every detail passes through redact(), which replaces
with «***» the value of each sensitive environment variable. A failure of the log or of a handler never stops
the system: the event is lost, the program goes on.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tsystem.config.config import ROOT

LEVELS = ("INFO", "WARNING", "CRITICAL")
SENSITIVE_VARIABLES = ("BROKER_API_KEY", "BROKER_API_SECRET", "ALERT_BOT_TOKEN", "ALERT_CHAT_ID")
MIN_SECRET_LENGTH = 4   # shorter values would also match harmless text: they are not treated as secrets

Handler = Callable[[dict[str, Any]], None]
_handlers: list[Handler] = []
_log_path: Path = ROOT / "logs" / "events.jsonl"


def configure(root: Path) -> Path:
    """Points the log to <root>/logs/events.jsonl (the project root: never an empty or relative path)."""
    global _log_path
    if not str(root).strip() or str(root) in ("", "/", "."):
        raise ValueError("The project root is not usable for the event log.")
    _log_path = Path(root) / "logs" / "events.jsonl"
    return _log_path


def log_path() -> Path:
    return _log_path


def register_handler(handler: Handler) -> None:
    """Adds a function called with every event (for example the alerts of prompt 15.3)."""
    if handler not in _handlers:
        _handlers.append(handler)


def clear_handlers() -> None:
    _handlers.clear()


def _secrets() -> list[str]:
    values = [os.environ.get(name, "") for name in SENSITIVE_VARIABLES]
    return sorted({v for v in values if len(v) >= MIN_SECRET_LENGTH}, key=len, reverse=True)


# Filter for credentials inside addresses (prompt 15.3): «https://user:password@host» and the «/bot<token>/» form of
# the messaging service. They are removed even when the value is not in the environment.
_URL_CREDENTIALS = re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@")
_URL_BOT_TOKEN = re.compile(r"/bot[0-9]+:[A-Za-z0-9_-]+")


def scrub_text(text: str) -> str:
    """Removes credentials written inside web addresses."""
    return _URL_BOT_TOKEN.sub("/bot***", _URL_CREDENTIALS.sub(r"\1***@", text))


def redact(value: Any) -> Any:
    """Replaces any sensitive value found in texts, lists and dictionaries with «***»."""
    secrets = _secrets()

    def walk(x: Any) -> Any:
        if isinstance(x, str):
            for secret in secrets:
                x = x.replace(secret, "***")
            return scrub_text(x)
        if isinstance(x, dict):
            return {str(walk(k)): walk(v) for k, v in x.items()}
        if isinstance(x, (list, tuple, set)):
            return [walk(v) for v in x]
        if isinstance(x, (int, float)) and not isinstance(x, bool) and str(x) in secrets:
            return "***"
        return x

    return walk(value)


def emit(level: str, code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Records an event. Returns the record written (already free of secrets)."""
    if level not in LEVELS:
        raise ValueError(f"Unknown event level: {level!r} (expected one of {LEVELS}).")
    record = {"time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": level,
              "code": str(code), "message": redact(message), "details": redact(details or {})}
    try:
        _log_path.parent.mkdir(parents=True, exist_ok=True)
        with _log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass  # the log cannot stop the system
    for handler in list(_handlers):
        try:
            handler(record)
        except Exception:  # noqa: BLE001 - a handler must never stop the system
            pass
    return record
