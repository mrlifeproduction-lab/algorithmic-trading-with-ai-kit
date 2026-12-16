"""Health check (prompt 15.3): is the system doing what it must do? It only READS: it never trades.

check_health(cfg, now, root, is_trading_day) returns a list of Problem. Checks:
1. the evening cycle of the last closed session was done (state «last_evening_run»);
2. the morning check of today was done, if the session opened more than the margin ago;
3. during the session the heartbeat of the tick is recent (alerts.heartbeat_max_minutes);
4. an active pause is reported (INFO);
5. a stale runner lock is reported;
6. the free disk space is above alerts.min_disk_mb;
7. the operational data end on the last closed session.
The calendar comes from the caller (is_trading_day): if it is not given, only weekdays are known and holidays are
NOT: on a holiday a missing cycle could be reported by mistake (the message says so). The clock is injected.
"""
from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tsystem.execution.runner import market_zone, session_time
from tsystem.learning.change_log import drift_status
from tsystem.risk import killswitch

SEVERITIES = ("INFO", "WARNING", "CRITICAL")


@dataclass(frozen=True)
class Problem:
    severity: str          # INFO / WARNING / CRITICAL (same names as the event levels)
    code: str
    message: str


def weekday_calendar(day: date) -> bool:
    """Fallback calendar: Monday-Friday. It does not know the holidays."""
    return day.weekday() < 5


def _last_closed(cfg: dict[str, Any], now: datetime, is_trading_day: Callable[[date], bool]) -> tuple[date, datetime] | None:
    local = now.astimezone(market_zone(cfg))
    for back in range(0, 11):
        day = local.date() - timedelta(days=back)
        if is_trading_day(day):
            close = session_time(cfg, day, "market_close_time")
            if close <= now:
                return day, close
    return None


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def check_health(cfg: dict[str, Any], now: datetime | None = None, root: Path | None = None,
                 is_trading_day: Callable[[date], bool] | None = None) -> list[Problem]:
    from tsystem.config.config import ROOT
    root = Path(root) if root is not None else ROOT
    now = now or datetime.now(timezone.utc)
    calendar = is_trading_day or weekday_calendar
    note = "" if is_trading_day is not None else " (holidays are not known: check the calendar)"
    ex, a = cfg["settings"]["execution"], cfg["settings"]["alerts"]
    zone = market_zone(cfg)
    grace = timedelta(minutes=int(a["cycle_grace_minutes"]))
    problems: list[Problem] = []

    state_file = root / ex["state_path"]
    state = _read_json(state_file)
    last_closed = _last_closed(cfg, now, calendar)
    if state is None:
        problems.append(Problem("CRITICAL" if state_file.exists() else "WARNING", "HEALTH_STATE",
                                "state file missing or not readable: " + state_file.name))
    else:
        # 1) evening cycle
        if last_closed is not None:
            day, close = last_closed
            due = close + timedelta(minutes=int(ex["evening_after_close_minutes"])) + grace
            if now >= due and str(state.get("last_evening_run") or "") < day.isoformat():
                problems.append(Problem("CRITICAL", "EVENING_CYCLE_MISSING",
                                        f"cycle not run: the evening cycle of {day} is missing (last done: "
                                        f"{state.get('last_evening_run') or 'never'}){note}"))
        # 2) morning check
        today = now.astimezone(zone).date()
        if calendar(today):
            due = session_time(cfg, today, "market_open_time") + timedelta(
                minutes=int(ex["morning_after_open_minutes"])) + grace
            if now >= due and str(state.get("last_morning_check") or "") < today.isoformat():
                problems.append(Problem("CRITICAL", "MORNING_CYCLE_MISSING",
                                        f"cycle not run: the morning check of {today} is missing (last done: "
                                        f"{state.get('last_morning_check') or 'never'}){note}"))

    # 3) heartbeat during the session
    today = now.astimezone(zone).date()
    if calendar(today):
        opens, closes = session_time(cfg, today, "market_open_time"), session_time(cfg, today, "market_close_time")
        limit = timedelta(minutes=int(a["heartbeat_max_minutes"]))
        if opens + limit <= now < closes:
            beat = _read_json(root / "state" / "heartbeat.json")
            try:
                age = now - datetime.fromisoformat(str((beat or {})["time_utc"]))
            except (KeyError, ValueError):
                age = None
            if age is None or age > limit:
                problems.append(Problem("WARNING", "HEALTH_HEARTBEAT",
                                        "the in-session check (tick) has not run recently: stops are not being watched"
                                        + (f" (last {int(age.total_seconds() // 60)} minutes ago)" if age else
                                           " (no heartbeat file)") + note))

    # 4) pause
    pause = killswitch.read_pause(root)
    if pause is not None or killswitch.is_paused(root):
        problems.append(Problem("INFO", "HEALTH_PAUSE", "the system is paused: " + str((pause or {}).get("reason", "reason unknown"))))

    # 5) stale lock
    lock = root / "state" / "runner.lock"
    if lock.exists():
        data = _read_json(lock)
        try:
            age = now - datetime.fromisoformat(str((data or {})["started_utc"]))
            stale = age >= timedelta(minutes=int(ex["lock_max_age_minutes"]))
        except (KeyError, ValueError):
            stale = True
        if stale:
            problems.append(Problem("CRITICAL", "HEALTH_STALE_LOCK",
                                    "old or unreadable lock state/runner.lock: no cycle can start (scripts/clear_lock.py)"))

    # 6) disk
    try:
        free_mb = shutil.disk_usage(root).free / (1024 * 1024)
        if free_mb < int(a["min_disk_mb"]):
            problems.append(Problem("CRITICAL", "HEALTH_DISK", f"free disk space {free_mb:.0f} MB, below the minimum "
                                                               f"of {a['min_disk_mb']} MB"))
    except OSError:
        problems.append(Problem("WARNING", "HEALTH_DISK", "the free disk space cannot be read"))

    # 7b) configuration changed outside the change log (prompt 17.3); a missing reference is not a problem here
    status, detail = drift_status(root)
    if status in ("drift", "unreadable"):
        problems.append(Problem("CRITICAL", "CONFIG_DRIFT", detail))

    # 7) operational data
    if last_closed is not None:
        folder = root / "data" / "operational"
        stale_tickers = []
        for meta in sorted(folder.glob("*.meta.json")) if folder.exists() else []:
            info = _read_json(meta)
            if info is None or str(info.get("last_date", "")) < last_closed[0].isoformat():
                stale_tickers.append(meta.name.removesuffix(".meta.json"))
        if stale_tickers and now >= last_closed[1] + timedelta(minutes=int(ex["evening_after_close_minutes"])) + grace:
            problems.append(Problem("WARNING", "HEALTH_DATA_OLD",
                                    f"operational data older than the session {last_closed[0]}: "
                                    + ", ".join(stale_tickers[:8]) + note))
    return problems


def has_serious(problems: list[Problem]) -> bool:
    return any(p.severity == "CRITICAL" for p in problems)
