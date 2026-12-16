"""Tests of the scheduler (prompt 15.4): --if-due logic and generated files.

Clock injected, FakeBroker as calendar (SYNTHETIC: weekdays minus the declared holidays), temporary folders. No
installation command is ever run; the generated files are only read back with real parsers."""
from __future__ import annotations

import ast
import copy
import json
import plistlib
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import make_schedule as ms  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import due  # noqa: E402
from tsystem.execution.broker_base import MarketClock  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402
from tsystem.monitoring import events  # noqa: E402

NY, ROME = ZoneInfo("America/New_York"), ZoneInfo("Europe/Rome")


def ny(day: str, hh: int, mm: int = 0) -> datetime:
    y, m, d = (int(x) for x in day.split("-"))
    return datetime(y, m, d, hh, mm, tzinfo=NY).astimezone(timezone.utc)


@pytest.fixture()
def cfg() -> dict[str, Any]:
    return copy.deepcopy(load_config(ROOT))


@pytest.fixture(autouse=True)
def clean(tmp_path: Path):
    events.clear_handlers()
    events.configure(tmp_path)
    yield
    events.clear_handlers()


def write_state(root: Path, cfg: dict, evening: str | None = None, morning: str | None = None) -> None:
    path = root / cfg["settings"]["execution"]["state_path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"last_evening_run": evening, "last_morning_check": morning}), encoding="utf-8")


def check(cycle: str, cfg: dict, now: datetime, root: Path, holidays: set[date] | None = None, open_now: bool = False):
    broker = FakeBroker(holidays=holidays)
    return due.is_due(cycle, cfg, now, root, broker.is_trading_day, open_now)


# ----------------------------------------------------------------------------- evening
@pytest.mark.parametrize("hh,mm,expected,word", [
    (16, 30, False, "too early"),        # 30 minutes after the close: the margin is 45
    (16, 50, True, "evening cycle of 2026-03-18"),
    (23, 0, True, "evening cycle"),
    (9, 0, True, "evening cycle of 2026-03-17"),   # next morning, before the open - 30 minutes
])
def test_evening_windows(cfg: dict, tmp_path: Path, hh: int, mm: int, expected: bool, word: str) -> None:
    day = "2026-03-18" if hh >= 16 else "2026-03-19"
    write_state(tmp_path, cfg, evening="2026-03-17")
    if hh < 16:
        write_state(tmp_path, cfg, evening="2026-03-16")
        day = "2026-03-18"
    answer = check("evening", cfg, ny(day, hh, mm), tmp_path)
    assert answer.due is expected and word in answer.reason


def test_evening_too_late_after_the_window(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, evening="2026-03-17")
    # 9:15 on the 19th: open 9:30 minus 30 minutes = 9:00, so the window of the 18th is closed
    answer = check("evening", cfg, ny("2026-03-19", 9, 15), tmp_path)
    assert not answer.due and "too late" in answer.reason


def test_evening_already_completed(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, evening="2026-03-18")
    answer = check("evening", cfg, ny("2026-03-18", 18), tmp_path)
    assert not answer.due and "already completed" in answer.reason


def test_evening_on_a_holiday_evening_works_on_the_last_session(cfg: dict, tmp_path: Path) -> None:
    holiday = {date(2026, 3, 18)}
    write_state(tmp_path, cfg, evening="2026-03-16")
    answer = check("evening", cfg, ny("2026-03-18", 18), tmp_path, holiday)
    assert answer.due and "2026-03-17" in answer.reason
    write_state(tmp_path, cfg, evening="2026-03-17")
    assert not check("evening", cfg, ny("2026-03-18", 18), tmp_path, holiday).due


def test_evening_on_weekend_recovers_friday(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, evening="2026-03-19")
    answer = check("evening", cfg, ny("2026-03-21", 12), tmp_path)
    assert answer.due and "2026-03-20" in answer.reason


def test_evening_without_state_file_is_due(cfg: dict, tmp_path: Path) -> None:
    assert check("evening", cfg, ny("2026-03-18", 18), tmp_path).due


def test_half_day_makes_the_evening_later_not_earlier(cfg: dict, tmp_path: Path) -> None:
    """27 Nov 2026 is a half day (real close 13:00, nominal 16:00 in settings; 26 Nov is a holiday, declared here):
    at 13:50 the cycle of the 27th is NOT due yet (documented: only later, never earlier); at 17:00 it is."""
    write_state(tmp_path, cfg, evening="2026-11-25")
    holiday = {date(2026, 11, 26)}
    assert not check("evening", cfg, ny("2026-11-27", 13, 50), tmp_path, holiday).due
    assert check("evening", cfg, ny("2026-11-27", 17), tmp_path, holiday).due


# ----------------------------------------------------------------------------- morning
def test_morning_windows(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, evening="2026-03-17", morning="2026-03-17")
    early = check("morning", cfg, ny("2026-03-18", 9, 33), tmp_path)           # open 9:30 + 5 minutes
    assert not early.due and "too early" in early.reason
    assert check("morning", cfg, ny("2026-03-18", 9, 40), tmp_path).due
    late = check("morning", cfg, ny("2026-03-18", 16, 5), tmp_path)
    assert not late.due and "too late" in late.reason


def test_morning_already_completed(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, evening="2026-03-17", morning="2026-03-18")
    answer = check("morning", cfg, ny("2026-03-18", 11), tmp_path)
    assert not answer.due and "already completed" in answer.reason


def test_morning_needs_the_previous_evening_cycle(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, evening="2026-03-16", morning="2026-03-17")
    answer = check("morning", cfg, ny("2026-03-18", 11), tmp_path)
    assert not answer.due and "evening cycle of 2026-03-17 is missing" in answer.reason


def test_morning_not_on_holiday_or_weekend(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, evening="2026-03-17")
    assert "not a trading day" in check("morning", cfg, ny("2026-03-18", 11), tmp_path, {date(2026, 3, 18)}).reason
    assert not check("morning", cfg, ny("2026-03-21", 11), tmp_path).due


def test_morning_after_a_holiday_checks_the_session_before(cfg: dict, tmp_path: Path) -> None:
    write_state(tmp_path, cfg, evening="2026-03-17")           # the 18th was a holiday: the previous session is the 17th
    assert check("morning", cfg, ny("2026-03-19", 11), tmp_path, {date(2026, 3, 18)}).due


# ----------------------------------------------------------------------------- tick and health
def test_tick_follows_the_market_clock_and_the_distance(cfg: dict, tmp_path: Path) -> None:
    now = ny("2026-03-18", 11)
    assert not check("tick", cfg, now, tmp_path, open_now=False).due
    assert check("tick", cfg, now, tmp_path, open_now=True).due
    (tmp_path / "state").mkdir(exist_ok=True)
    beat = tmp_path / "state" / "heartbeat.json"
    beat.write_text(json.dumps({"time_utc": (now - timedelta(minutes=14)).isoformat()}), encoding="utf-8")
    assert "last tick" in check("tick", cfg, now, tmp_path, open_now=True).reason
    assert not check("tick", cfg, now, tmp_path, open_now=True).due
    beat.write_text(json.dumps({"time_utc": (now - timedelta(minutes=29, seconds=30)).isoformat()}), encoding="utf-8")
    assert check("tick", cfg, now, tmp_path, open_now=True).due      # the scheduler may arrive a little early


def test_tick_half_day_after_the_real_close_is_not_due(cfg: dict, tmp_path: Path) -> None:
    """Half day: the clock of the broker says «closed» at 14:00 even if the nominal close is 16:00."""
    broker = FakeBroker()
    now = ny("2026-11-27", 14)
    broker.clock = MarketClock(is_open=False, next_open=ny("2026-11-30", 9, 30), next_close=ny("2026-11-30", 16),
                               timestamp=now)
    answer = due.gate("tick", "tick.py", cfg, broker, now, tmp_path)
    assert not answer.due and "market closed" in answer.reason


def test_health_is_always_due(cfg: dict, tmp_path: Path) -> None:
    assert check("health", cfg, ny("2026-03-21", 3), tmp_path).due


def test_unknown_cycle_is_refused(cfg: dict, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        check("lunch", cfg, ny("2026-03-18", 11), tmp_path)


def test_gate_writes_the_scheduler_line_for_not_due(cfg: dict, tmp_path: Path, capsys) -> None:
    write_state(tmp_path, cfg, evening="2026-03-18")
    answer = due.gate("evening", "run_evening.py", cfg, FakeBroker(), ny("2026-03-18", 18), tmp_path)
    assert not answer.due and "not due: already completed" in capsys.readouterr().out
    line = (tmp_path / "logs" / "scheduler.log").read_text(encoding="utf-8").strip()
    assert line.endswith("run_evening.py not due: already completed for 2026-03-18")


# ----------------------------------------------------------------------------- daylight saving: three dates
@pytest.mark.parametrize("day,rome_close,utc_close,offset", [
    ("2026-02-18", "22:00", "21:00", 6),   # normal distance Italy-market
    ("2026-03-18", "21:00", "20:00", 5),   # week with the US already on summer time and Italy not yet
    ("2026-04-15", "22:00", "20:00", 6),   # after the alignment
])
def test_close_and_due_time_are_correct_in_three_dates(cfg: dict, tmp_path: Path, day: str, rome_close: str,
                                                      utc_close: str, offset: int) -> None:
    from tsystem.execution.runner import session_time
    close = session_time(cfg, date.fromisoformat(day), "market_close_time")
    assert close.astimezone(timezone.utc).strftime("%H:%M") == utc_close
    assert close.astimezone(ROME).strftime("%H:%M") == rome_close
    assert (close.astimezone(ROME).utcoffset() - close.astimezone(NY).utcoffset()).total_seconds() / 3600 == offset
    previous = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    write_state(tmp_path, cfg, evening=previous)
    after = timedelta(minutes=cfg["settings"]["execution"]["evening_after_close_minutes"])
    assert not due.is_due("evening", cfg, close + after - timedelta(minutes=1), tmp_path, FakeBroker().is_trading_day).due
    assert due.is_due("evening", cfg, close + after + timedelta(minutes=1), tmp_path, FakeBroker().is_trading_day).due


# ----------------------------------------------------------------------------- generated files
@pytest.fixture()
def generated(cfg: dict, tmp_path: Path) -> tuple[Path, list[Path], dict]:
    out = tmp_path / "scheduler"
    files = ms.generate(cfg, "/home/user/tsystem kit", "/home/user/tsystem kit/.venv/bin/python", out, ms.SYSTEMS, False)
    return out, files, cfg


def test_windows_xml_is_valid_and_has_the_wanted_options(generated) -> None:
    out, _, _ = generated
    for t in ms.TASKS:
        tree = ET.parse(out / "windows" / f"TSYSTEM-{t.name}.xml")
        ns = {"t": ms.TASK_NS}
        root = tree.getroot()
        assert root.find(".//t:Repetition/t:Interval", ns).text == "PT15M"
        assert root.find(".//t:Settings/t:StartWhenAvailable", ns).text == "true"
        assert root.find(".//t:Settings/t:WakeToRun", ns).text == "true"
        assert root.find(".//t:Settings/t:MultipleInstancesPolicy", ns).text == "IgnoreNew"
        assert root.find(".//t:Exec/t:Command", ns).text.endswith("python")
        assert "--if-due" in root.find(".//t:Exec/t:Arguments", ns).text
        assert root.find(".//t:Exec/t:WorkingDirectory", ns).text == "/home/user/tsystem kit"


def test_windows_paths_use_windows_style_when_given(cfg: dict, tmp_path: Path) -> None:
    ms.generate(cfg, "C:\\Users\\me\\kit", "C:\\Users\\me\\kit\\.venv\\Scripts\\python.exe", tmp_path, ("windows",), False)
    root = ET.parse(tmp_path / "windows" / "TSYSTEM-tick.xml").getroot()
    ns = {"t": ms.TASK_NS}
    assert root.find(".//t:Exec/t:Arguments", ns).text.startswith("C:\\Users\\me\\kit\\scripts\\tick.py")
    assert "schtasks /Create" in (tmp_path / "windows" / "install.cmd").read_text(encoding="utf-8")


def test_plists_are_readable_by_plistlib(generated) -> None:
    out, _, _ = generated
    for t in ms.TASKS:
        data = plistlib.loads((out / "macos" / f"com.tsystem.{t.name}.plist").read_bytes())
        assert data["Label"] == f"com.tsystem.{t.name}" and data["StartInterval"] == 900
        assert data["ProgramArguments"][0].endswith("python") and "--if-due" in data["ProgramArguments"]
        assert data["WorkingDirectory"] == "/home/user/tsystem kit"


def test_cron_lines_have_five_fields_and_a_command(generated) -> None:
    out, _, _ = generated
    lines = (out / "linux" / "tsystem.cron").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 5
    for line in lines:
        fields = line.split(None, 5)
        assert fields[:5] == ["*/15", "*", "*", "*", "*"] and "--if-due" in fields[5]
        assert "'/home/user/tsystem kit/scripts/" in fields[5] and line.endswith(ms.MARKER)


def test_systemd_units_are_complete(generated) -> None:
    out, _, _ = generated
    timer = (out / "linux" / "systemd" / "tsystem-tick.timer").read_text(encoding="utf-8")
    service = (out / "linux" / "systemd" / "tsystem-tick.service").read_text(encoding="utf-8")
    assert "OnCalendar=*:0/15" in timer and "Persistent=true" in timer
    assert "ExecStart=/home/user/tsystem kit/.venv/bin/python" not in service   # the path with a space is quoted
    assert "WorkingDirectory=/home/user/tsystem kit" in service and "--if-due" in service


def test_commands_carry_dry_run_by_default_and_live_removes_it(cfg: dict, tmp_path: Path) -> None:
    ms.generate(cfg, "/p", "/p/py", tmp_path / "a", ("linux",), False)
    ms.generate(cfg, "/p", "/p/py", tmp_path / "b", ("linux",), True)
    dry = (tmp_path / "a" / "linux" / "tsystem.cron").read_text(encoding="utf-8").splitlines()
    live = (tmp_path / "b" / "linux" / "tsystem.cron").read_text(encoding="utf-8").splitlines()
    assert sum("--dry-run" in l for l in dry) == 3 and not any("health_check.py --if-due --dry-run" in l for l in dry)
    assert not any("--dry-run" in l for l in live)


def test_stop_commands_exist_for_every_system(generated) -> None:
    out, _, _ = generated
    assert "/DISABLE" in (out / "windows" / "stop_all.cmd").read_text(encoding="utf-8")
    assert "bootout" in (out / "macos" / "stop_all.sh").read_text(encoding="utf-8")
    assert "grep -v" in (out / "linux" / "stop_all_cron.sh").read_text(encoding="utf-8")
    assert "disable --now" in (out / "linux" / "stop_all_systemd.sh").read_text(encoding="utf-8")


def test_no_generated_file_contains_keys(generated, monkeypatch) -> None:
    out, files, _ = generated
    for name in ("BROKER_API_KEY", "BROKER_API_SECRET", "ALERT_BOT_TOKEN", "ALERT_CHAT_ID"):
        monkeypatch.setenv(name, "SECRETVALUE-123456")
    for f in files:
        text = f.read_bytes().decode("utf-8", "ignore").replace("\x00", "")
        assert "SECRETVALUE" not in text and "BROKER_API" not in text and "ALERT_BOT" not in text


def test_make_schedule_runs_no_command() -> None:
    tree = ast.parse((ROOT / "scripts" / "make_schedule.py").read_text(encoding="utf-8"))
    imported = {n.names[0].name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not imported & {"subprocess", "os", "shutil", "ctypes"}
    assert "os.system" not in (ROOT / "scripts" / "make_schedule.py").read_text(encoding="utf-8")


def test_every_command_file_is_inside_the_task_list(generated) -> None:
    out, files, _ = generated
    assert len(files) == 37 and all(out in f.parents for f in files)
