"""Tests of the health check (prompt 15.3). Clock injected, calendar injected, disk replaced: nothing depends on
the computer or on the network. Dates are chosen in March 2026 (Mon 16 ... Fri 20, Sat 21): the data are invented."""
from __future__ import annotations

import copy
import json
import sys
from collections import namedtuple
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.monitoring import events, health  # noqa: E402
from tsystem.monitoring.health import Problem, check_health, has_serious  # noqa: E402
from tsystem.risk import killswitch  # noqa: E402

NY = ZoneInfo("America/New_York")
Usage = namedtuple("Usage", "total used free")


def ny(day: str, hh: int, mm: int = 0) -> datetime:
    y, m, d = (int(x) for x in day.split("-"))
    return datetime(y, m, d, hh, mm, tzinfo=NY).astimezone(timezone.utc)


@pytest.fixture()
def cfg() -> dict[str, Any]:
    return copy.deepcopy(load_config(ROOT))


@pytest.fixture(autouse=True)
def clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    events.clear_handlers()
    events.configure(tmp_path)
    monkeypatch.setattr(health.shutil, "disk_usage", lambda p: Usage(10**12, 10**11, 10**11))   # plenty of disk
    yield
    events.clear_handlers()


def write_state(root: Path, cfg: dict, evening: str | None, morning: str | None) -> None:
    path = root / cfg["settings"]["execution"]["state_path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"last_evening_run": evening, "last_morning_check": morning}), encoding="utf-8")


def codes(problems: list[Problem]) -> list[str]:
    return [p.code for p in problems]


def calendar(*holidays: str):
    off = {date.fromisoformat(h) for h in holidays}
    return lambda d: d.weekday() < 5 and d not in off


# ----------------------------------------------------------------------------- cycles
def test_regular_system_has_no_problem(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-18", "2026-03-18")
    assert check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar()) == []


def test_missing_evening_cycle_is_serious(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-18")
    problems = check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar())
    assert codes(problems) == ["EVENING_CYCLE_MISSING"] and has_serious(problems)
    assert "cycle not run" in problems[0].message and "2026-03-18" in problems[0].message


def test_evening_cycle_not_reported_before_its_time(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-18")
    assert check_health(cfg, ny("2026-03-18", 16, 30), tmp_path, calendar()) == []   # the cycle is not due yet


def test_weekend_expects_the_friday_cycle_only(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-20", "2026-03-20")
    assert check_health(cfg, ny("2026-03-21", 12), tmp_path, calendar()) == []
    write_state(tmp_path, cfg, "2026-03-19", "2026-03-20")
    assert codes(check_health(cfg, ny("2026-03-21", 12), tmp_path, calendar())) == ["EVENING_CYCLE_MISSING"]


def test_holiday_uses_the_given_calendar(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-17")
    # 18 March is a holiday in this test calendar: the last closed session is the 17th, already done
    assert check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar("2026-03-18")) == []


def test_missing_morning_check_is_serious(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-17")
    problems = check_health(cfg, ny("2026-03-18", 12), tmp_path, calendar())
    assert "MORNING_CYCLE_MISSING" in codes(problems) and has_serious(problems)


def test_morning_check_not_reported_too_early(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-17")
    assert check_health(cfg, ny("2026-03-18", 9, 45), tmp_path, calendar()) == []


def test_state_missing_and_unreadable(cfg: dict, tmp_path: Path) -> None:
    missing = check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar())
    assert codes(missing) == ["HEALTH_STATE"] and missing[0].severity == "WARNING"
    path = tmp_path / cfg["settings"]["execution"]["state_path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    broken = check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar())
    assert codes(broken) == ["HEALTH_STATE"] and broken[0].severity == "CRITICAL"


def test_without_calendar_the_message_warns_about_holidays(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-18")
    problems = check_health(cfg, ny("2026-03-18", 18), tmp_path)
    assert "holidays are not known" in problems[0].message


# ----------------------------------------------------------------------------- heartbeat
def write_beat(root: Path, when: datetime) -> None:
    (root / "state").mkdir(parents=True, exist_ok=True)
    (root / "state" / "heartbeat.json").write_text(json.dumps({"time_utc": when.isoformat()}), encoding="utf-8")


def test_old_heartbeat_during_the_session_is_a_problem(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-18")
    now = ny("2026-03-18", 14)
    write_beat(tmp_path, now - timedelta(minutes=120))
    problems = check_health(cfg, now, tmp_path, calendar())
    assert codes(problems) == ["HEALTH_HEARTBEAT"] and problems[0].severity == "WARNING"


def test_recent_heartbeat_is_fine(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-18")
    now = ny("2026-03-18", 14)
    write_beat(tmp_path, now - timedelta(minutes=10))
    assert check_health(cfg, now, tmp_path, calendar()) == []


def test_missing_heartbeat_during_the_session_is_a_problem(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-18")
    assert codes(check_health(cfg, ny("2026-03-18", 14), tmp_path, calendar())) == ["HEALTH_HEARTBEAT"]


def test_old_heartbeat_with_the_market_closed_is_fine(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-18", "2026-03-18")
    now = ny("2026-03-18", 18)
    write_beat(tmp_path, now - timedelta(hours=5))
    assert check_health(cfg, now, tmp_path, calendar()) == []


def test_heartbeat_not_expected_at_the_very_start_of_the_session(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-17")
    assert check_health(cfg, ny("2026-03-18", 9, 40), tmp_path, calendar()) == []


# ----------------------------------------------------------------------------- pause, lock, disk, data
def test_active_pause_is_reported_as_information(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-18", "2026-03-18")
    killswitch.pause("three blocks in a row", "automatic", root=tmp_path)
    problems = check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar())
    assert codes(problems) == ["HEALTH_PAUSE"] and problems[0].severity == "INFO" and not has_serious(problems)
    assert "three blocks in a row" in problems[0].message


def write_lock(root: Path, started: datetime | str) -> None:
    (root / "state").mkdir(parents=True, exist_ok=True)
    text = started if isinstance(started, str) else json.dumps({"started_utc": started.isoformat(), "pid": 1})
    (root / "state" / "runner.lock").write_text(text, encoding="utf-8")


def test_stale_lock_is_serious_and_recent_lock_is_not(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-18", "2026-03-18")
    now = ny("2026-03-18", 18)
    write_lock(tmp_path, now - timedelta(minutes=5))
    assert check_health(cfg, now, tmp_path, calendar()) == []
    write_lock(tmp_path, now - timedelta(hours=3))
    problems = check_health(cfg, now, tmp_path, calendar())
    assert codes(problems) == ["HEALTH_STALE_LOCK"] and has_serious(problems)
    write_lock(tmp_path, "garbage")
    assert codes(check_health(cfg, now, tmp_path, calendar())) == ["HEALTH_STALE_LOCK"]


def test_almost_full_disk_is_serious(cfg: dict, tmp_path: Path, monkeypatch) -> None:
    write_state(tmp_path, cfg, "2026-03-18", "2026-03-18")
    monkeypatch.setattr(health.shutil, "disk_usage", lambda p: Usage(10**12, 10**12 - 100 * 2**20, 100 * 2**20))
    problems = check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar())
    assert codes(problems) == ["HEALTH_DISK"] and has_serious(problems)


def write_meta(root: Path, ticker: str, last_date: str) -> None:
    folder = root / "data" / "operational"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{ticker}.meta.json").write_text(json.dumps({"ticker": ticker, "last_date": last_date}), encoding="utf-8")


def test_old_operational_data_is_reported(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-18", "2026-03-18")
    write_meta(tmp_path, "AAA", "2026-03-18")
    write_meta(tmp_path, "BBB", "2026-03-12")
    problems = check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar())
    assert codes(problems) == ["HEALTH_DATA_OLD"] and "BBB" in problems[0].message and "AAA" not in problems[0].message


def test_current_operational_data_is_fine(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-18", "2026-03-18")
    write_meta(tmp_path, "AAA", "2026-03-18")
    assert check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar()) == []


def test_health_check_writes_nothing(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, "2026-03-17", "2026-03-17")
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    check_health(cfg, ny("2026-03-18", 18), tmp_path, calendar())
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before
