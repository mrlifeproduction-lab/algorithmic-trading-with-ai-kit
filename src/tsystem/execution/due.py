"""«Is it the right moment?» (prompt 15.4): the logic of the option --if-due of the scripts.

The scheduler calls the scripts OFTEN (every scheduler.poll_minutes); every script asks is_due() and does the work
only if the answer is yes. All the times are computed in the MARKET time zone (zoneinfo), never with a fixed offset
from the time of the computer: the daylight-saving changes of the two countries do not fall on the same day, so a
fixed local hour would be wrong for some weeks a year.

Cycles (the nominal session times come from settings; a half day only makes the evening cycle later, never earlier):
- evening: after the close + evening_after_close_minutes, until the next open - evening_min_minutes_before_open,
  and only if the evening cycle of that session is not completed;
- morning: today is a trading day, after the open + morning_after_open_minutes, before the close, check not
  completed, and the evening cycle of the previous session present;
- tick: the market is open (clock of the broker, so half days are right) and the last tick is older than
  scheduler.tick_minutes;
- health: always.
Every run writes one line in logs/scheduler.log: date, script, outcome.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tsystem.execution.runner import market_zone, session_time

CYCLES = ("evening", "morning", "tick", "health")
TICK_TOLERANCE_SECONDS = 90   # a tick started a little early by the scheduler still counts as «a period later»


@dataclass(frozen=True)
class Due:
    due: bool
    reason: str


def _state(root: Path, cfg: dict[str, Any]) -> dict[str, Any] | None:
    try:
        data = json.loads((Path(root) / cfg["settings"]["execution"]["state_path"]).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _previous_trading_day(day: date, is_trading_day: Callable[[date], bool]) -> date | None:
    for back in range(1, 11):
        candidate = day - timedelta(days=back)
        if is_trading_day(candidate):
            return candidate
    return None


def _next_trading_day(day: date, is_trading_day: Callable[[date], bool]) -> date | None:
    for ahead in range(1, 11):
        candidate = day + timedelta(days=ahead)
        if is_trading_day(candidate):
            return candidate
    return None


def evening_due(cfg: dict[str, Any], now: datetime, is_trading_day: Callable[[date], bool], state: dict[str, Any] | None) -> Due:
    ex = cfg["settings"]["execution"]
    local = now.astimezone(market_zone(cfg))
    session = None
    for back in range(0, 11):
        day = local.date() - timedelta(days=back)
        if is_trading_day(day) and session_time(cfg, day, "market_close_time") <= now:
            session = day
            break
    if session is None:
        return Due(False, "no closed session found")
    earliest = session_time(cfg, session, "market_close_time") + timedelta(minutes=int(ex["evening_after_close_minutes"]))
    if now < earliest:
        return Due(False, f"too early: the evening cycle of {session} starts at {earliest.isoformat(timespec='minutes')}")
    following = _next_trading_day(session, is_trading_day)
    if following is not None:
        latest = session_time(cfg, following, "market_open_time") - timedelta(minutes=int(ex["evening_min_minutes_before_open"]))
        if now > latest:
            return Due(False, f"too late: the window of {session} closed at {latest.isoformat(timespec='minutes')}")
    if (state or {}).get("last_evening_run") == session.isoformat():
        return Due(False, f"already completed for {session}")
    return Due(True, f"evening cycle of {session}")


def morning_due(cfg: dict[str, Any], now: datetime, is_trading_day: Callable[[date], bool], state: dict[str, Any] | None) -> Due:
    ex = cfg["settings"]["execution"]
    today = now.astimezone(market_zone(cfg)).date()
    if not is_trading_day(today):
        return Due(False, f"{today} is not a trading day")
    earliest = session_time(cfg, today, "market_open_time") + timedelta(minutes=int(ex["morning_after_open_minutes"]))
    if now < earliest:
        return Due(False, f"too early: the morning check starts at {earliest.isoformat(timespec='minutes')}")
    if now >= session_time(cfg, today, "market_close_time"):
        return Due(False, "too late: the session is over")
    if (state or {}).get("last_morning_check") == today.isoformat():
        return Due(False, f"already completed for {today}")
    previous = _previous_trading_day(today, is_trading_day)
    if previous is not None and str((state or {}).get("last_evening_run") or "") < previous.isoformat():
        return Due(False, f"the evening cycle of {previous} is missing: the morning check does not start by itself")
    return Due(True, f"morning check of {today}")


def tick_due(cfg: dict[str, Any], now: datetime, market_is_open: bool, root: Path) -> Due:
    if not market_is_open:
        return Due(False, "market closed")
    try:
        beat = datetime.fromisoformat(json.loads((Path(root) / "state" / "heartbeat.json").read_text(encoding="utf-8"))["time_utc"])
        age = (now - beat).total_seconds()
        if age < int(cfg["settings"]["scheduler"]["tick_minutes"]) * 60 - TICK_TOLERANCE_SECONDS:
            return Due(False, f"last tick {int(age // 60)} minutes ago")
    except (OSError, ValueError, KeyError):
        pass
    return Due(True, "market open")


def is_due(cycle: str, cfg: dict[str, Any], now: datetime, root: Path, is_trading_day: Callable[[date], bool],
           market_is_open: bool = False) -> Due:
    """The answer for one script. For «tick» pass market_is_open from the clock of the broker."""
    if cycle not in CYCLES:
        raise ValueError(f"Unknown cycle: {cycle!r} (expected one of {CYCLES}).")
    if cycle == "health":
        return Due(True, "always")
    state = _state(root, cfg)
    if cycle == "evening":
        return evening_due(cfg, now, is_trading_day, state)
    if cycle == "morning":
        return morning_due(cfg, now, is_trading_day, state)
    return tick_due(cfg, now, market_is_open, root)


def log_scheduler(root: Path, script: str, outcome: str, now: datetime | None = None) -> None:
    """One line in logs/scheduler.log. Never raises."""
    from tsystem.monitoring import events
    now = now or datetime.now(timezone.utc)
    line = f"{now.astimezone(timezone.utc).isoformat(timespec='seconds')} {script} {events.redact(outcome)}"
    try:
        path = Path(root) / "logs" / "scheduler.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def gate(cycle: str, script: str, cfg: dict[str, Any], broker: Any, now: datetime, root: Path) -> Due:
    """Used by the scripts with --if-due: asks the broker calendar (and clock for the tick), writes the line of
    logs/scheduler.log when the answer is «not due» and prints it. May raise BrokerError: the caller handles it."""
    open_now = bool(broker.get_clock().is_open) if cycle == "tick" else False
    answer = is_due(cycle, cfg, now, root, broker.is_trading_day, market_is_open=open_now)
    if not answer.due:
        print(f"not due: {answer.reason}")
        log_scheduler(root, script, f"not due: {answer.reason}", now)
    return answer
