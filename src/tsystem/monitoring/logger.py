"""System log (prompt 15.3): logs/system.log, one file per day, kept for alerts.log_days days.

setup_logging(cfg, root) configures the «tsystem» logger and returns it. Every message passes through a safety
filter (SecretFilter) that replaces with «***» the value of the sensitive environment variables and the
credentials written in web addresses. log_event is the handler that copies every event of monitoring.events
into the system log. The project root comes from the caller: an empty or «/» root is refused, so the log can
never end up in the root of the disk.
"""
from __future__ import annotations

import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Any

from tsystem.monitoring import events

LOGGER_NAME = "tsystem"
_LEVELS = {"INFO": logging.INFO, "WARNING": logging.WARNING, "CRITICAL": logging.CRITICAL}


class SecretFilter(logging.Filter):
    """Safety filter: no secret leaves through the log, whatever the message or the arguments."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
        except Exception:  # noqa: BLE001 - a wrong format must not stop the log
            text = str(record.msg)
        record.msg = events.redact(text)
        record.args = ()
        if record.exc_info:   # a traceback may contain an address with a token: it is written already cleaned
            import traceback
            record.msg += "\n" + events.redact("".join(traceback.format_exception(*record.exc_info)))
            record.exc_info = None
        elif record.exc_text:   # text of the traceback already built by another handler: cleaned too, never written as is
            record.msg += "\n" + events.redact(record.exc_text)
        record.exc_text = None
        return True


def log_file(root: Path) -> Path:
    folder = Path(root)
    if not str(root).strip() or folder == folder.parent:   # empty, «.» or the root of a drive («/» or «C:\»): never a project
        raise ValueError("The project root is not usable for the system log.")
    return Path(root) / "logs" / "system.log"


def setup_logging(cfg: dict[str, Any], root: Path) -> logging.Logger:
    """Creates (once) the rotating file handler of the «tsystem» logger and returns the logger."""
    path = log_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    days = int(cfg["settings"]["alerts"]["log_days"])
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        if getattr(handler, "_tsystem_file", None) is not None:
            if handler._tsystem_file == str(path) and getattr(handler, "_tsystem_days", None) == days:
                return logger
            logger.removeHandler(handler)
            handler.close()
    handler = TimedRotatingFileHandler(path, when="midnight", backupCount=days, encoding="utf-8", delay=True)
    handler._tsystem_file = str(path)   # type: ignore[attr-defined]
    handler._tsystem_days = days        # type: ignore[attr-defined]
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    handler.addFilter(SecretFilter())
    logger.addHandler(handler)
    return logger


def log_event(record: dict[str, Any]) -> None:
    """Event handler: copies the event in logs/system.log (the details stay in events.jsonl)."""
    logging.getLogger(LOGGER_NAME).log(_LEVELS.get(record.get("level", "INFO"), logging.INFO),
                                       "%s %s", record.get("code", "?"), record.get("message", ""))


def close_logging() -> None:
    """Closes and removes the file handlers (used by the tests and at the end of a program)."""
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
