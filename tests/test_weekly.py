"""Tests of the weekly report (prompt 16.3). Registers and logs are SYNTHETIC and declared as such.

Week used: Monday 2024-03-04 to Friday 2024-03-08 (ISO week 2024-W10). No broker, no network.
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from test_compare import cfg_for  # noqa: E402
from test_runner import ny  # noqa: E402
from tsystem.monitoring import journal as jr  # noqa: E402
from tsystem.monitoring import snapshots as sn  # noqa: E402
from tsystem.monitoring import weekly as wk  # noqa: E402

FRI = date(2024, 3, 8)
SESSIONS = ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08"]


def event(day: str, level: str, code: str, message: str = "m", details: dict | None = None) -> dict:
    return {"time_utc": f"{day}T21:00:00+00:00", "level": level, "code": code, "message": message,
            "details": details or {}}


def write_events(root: Path, items: list[dict]) -> None:
    path = root / "logs" / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")


def world(root: Path, skip_evening: str | None = None) -> None:
    items = []
    for d in SESSIONS:
        items.append(event(d, "INFO", "EVE_10_ORDERS", "2 orders queued, 1 discarded",
                           {"queued": [{"client_order_id": "a"}, {"client_order_id": "b"}],
                            "discarded": [{"ticker": "X", "reason": "too small for this account"}]}))
        if d != skip_evening:
            items.append(event(d, "INFO", "EVE_11_LOG", "evening cycle completed", {"session": d}))
    items += [event("2024-03-05", "WARNING", "HEALTH_DISK", "disk"), event("2024-03-06", "WARNING", "HEALTH_DISK", "disk"),
              event("2024-03-07", "CRITICAL", "MOR_04_RECONCILE", "reconciliation in BLOCK"),
              event("2024-03-07", "CRITICAL", "PAUSE_ON", "PAUSE"), event("2024-03-07", "WARNING", "EVE_09_RISK", "cut"),
              event("2024-02-20", "WARNING", "OLD_CODE", "outside the week")]
    write_events(root, items)
    eq = 10_000.0
    for i, d in enumerate(SESSIONS):
        eq *= 1.01
        sn.append_snapshot(root, day=d, equity=eq, cash=eq / 2, positions_count=1, max_equity=eq, status="ok",
                           orders_queued=2, orders_filled=1)
    jr.append_fill(root, session_date="2024-03-05", signal_date="2024-03-04", component="s1", ticker="AAA", side="buy",
                   qty=10, fill_price=100.0, ref_price=100.0, client_order_id="e1", kind="entry")
    jr.append_fill(root, session_date="2024-03-07", signal_date="2024-03-06", component="s1", ticker="AAA", side="sell",
                   qty=10, fill_price=105.0, ref_price=104.0, client_order_id="x1", kind="exit")
    jr.append_fill(root, session_date="2024-03-06", signal_date="2024-03-05", component="s2", ticker="BBB", side="buy",
                   qty=5, fill_price=50.0, ref_price=50.0, client_order_id="e2", kind="entry")
    jr.append_fill(root, session_date="2024-03-08", signal_date="2024-03-07", component="s2", ticker="BBB", side="sell",
                   qty=5, fill_price=47.0, ref_price=47.0, client_order_id="s2", kind="stop")


def report(root: Path, **kw) -> wk.WeeklyReport:
    return wk.weekly_report(cfg_for(root), FRI, root, run_compare=False, **kw)


def test_missed_cycle_is_highlighted(tmp_path: Path) -> None:
    world(tmp_path, skip_evening="2024-03-06")
    rep = report(tmp_path)
    c = rep.data["cycles"]
    assert c["evening_missed"] == ["2024-03-06"] and len(c["evening_done"]) == 4
    assert c["morning_missed"] == [] and len(c["morning_done"]) == 5
    assert "MISSED: 2024-03-06" in rep.markdown


def test_event_counts_are_correct_and_outside_week_excluded(tmp_path: Path) -> None:
    world(tmp_path)
    ev = report(tmp_path).data["events"]
    assert ev["by_code"]["WARNING HEALTH_DISK"] == 2 and ev["by_code"]["CRITICAL MOR_04_RECONCILE"] == 1
    assert not any("OLD_CODE" in k for k in ev["by_code"])
    assert (ev["pauses_activated"], ev["reconciliation_blocks"], ev["risk_interventions"]) == (1, 1, 1)


def test_orders_trades_and_account_by_hand(tmp_path: Path) -> None:
    world(tmp_path)
    d = report(tmp_path).data
    assert d["orders"]["queued"] == 10 and d["orders"]["discarded"] == 5 and d["orders"]["executed"] == 4
    assert d["orders"]["discard_reasons"] == {"too small for this account": 5}
    t = d["trades"]
    assert (t["opened"], t["closed"], t["stops_triggered"]) == (2, 2, 1)
    by = {x["ticker"]: x for x in t["closed_detail"]}
    assert by["AAA"]["net_return_pct"] == pytest.approx(5.0) and by["BBB"]["exit_reason"] == "stop"
    assert by["BBB"]["net_return_pct"] == pytest.approx(-6.0)
    # equity grows 1 % per session from the first snapshot: 4 sessions after the base (the first one)
    assert d["account"]["equity_change_pct"] == pytest.approx(100 * (1.01 ** 4 - 1), abs=0.01)  # equities are rounded to cents
    assert d["account"]["current_drawdown_pct"] == 0.0


def test_week_without_trades_says_no_trades_and_does_not_fail(tmp_path: Path) -> None:
    write_events(tmp_path, [event("2024-03-04", "INFO", "EVE_11_LOG", "evening cycle completed", {"session": "2024-03-04"})])
    rep = report(tmp_path)
    assert rep.data["trades"]["note"] == "no trades" and "(no trades)" in rep.markdown
    assert rep.data["account"]["equity_change_pct"] == wk.NA


def test_completely_empty_system_still_reports(tmp_path: Path) -> None:
    rep = wk.weekly_report(cfg_for(tmp_path), FRI, tmp_path, run_compare=False)
    assert rep.md_path.exists() and rep.data["cycles"]["evening_done"] == []
    assert rep.data["comparison"].startswith(wk.NA)


def test_json_has_all_expected_fields(tmp_path: Path) -> None:
    world(tmp_path)
    rep = report(tmp_path)
    saved = json.loads(rep.json_path.read_text(encoding="utf-8"))
    assert {"week", "first_day", "last_day", "calendar", "cycles", "orders", "trades", "account", "events",
            "comparison", "strategies", "kill_line_distance"} <= set(saved)
    assert saved["week"] == "2024-W10" and rep.md_path.name == "weekly_2024-W10.md"
    assert {"evening_done", "evening_missed", "morning_done", "morning_blocked", "morning_missed"} <= set(saved["cycles"])
    assert {"queued", "executed", "rejected_or_failed", "discarded"} <= set(saved["orders"])


def test_kill_line_distance_not_available_without_17_1(tmp_path: Path) -> None:
    world(tmp_path)
    assert report(tmp_path).data["kill_line_distance"] == wk.NA
    assert "not available" in report(tmp_path).markdown


def test_cycles_csv_is_append_only_and_survives_event_loss(tmp_path: Path) -> None:
    world(tmp_path)
    assert wk.sync_cycles(tmp_path) == 10         # 5 evening (events) + 5 morning (snapshots)
    before = wk.cycles_path(tmp_path).read_bytes()
    assert wk.sync_cycles(tmp_path) == 0
    (tmp_path / "logs" / "events.jsonl").unlink()   # the event log is lost or rotated
    rep = report(tmp_path)
    assert len(rep.data["cycles"]["evening_done"]) == 5   # the history is still there
    assert wk.cycles_path(tmp_path).read_bytes() == before


def test_dry_run_evening_is_not_a_completed_cycle(tmp_path: Path) -> None:
    write_events(tmp_path, [event("2024-03-04", "INFO", "EVE_10_ORDERS", "0 orders queued, 0 discarded (dry-run: nothing sent)"),
                            event("2024-03-04", "INFO", "EVE_11_LOG", "evening cycle completed", {"session": "2024-03-04"})])
    assert wk.sync_cycles(tmp_path) == 0


def test_blocked_morning_is_listed(tmp_path: Path) -> None:
    sn.append_snapshot(tmp_path, day="2024-03-05", equity=10_000.0, cash=1.0, positions_count=0, max_equity=10_000.0,
                       status="blocked", orders_queued=0, orders_filled=0)
    assert report(tmp_path).data["cycles"]["morning_blocked"] == ["2024-03-05"]


def test_holidays_come_from_the_calendar_when_given(tmp_path: Path) -> None:
    world(tmp_path)
    rep = report(tmp_path, is_trading_day=lambda d: d != date(2024, 3, 6))
    assert "2024-03-06" not in rep.data["cycles"]["sessions"] and rep.data["calendar"] == "broker calendar"


def test_report_does_not_touch_state_or_config(tmp_path: Path) -> None:
    world(tmp_path)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "state.json").write_text("{}", encoding="utf-8")
    before = (tmp_path / "state" / "state.json").read_bytes()
    report(tmp_path)
    assert (tmp_path / "state" / "state.json").read_bytes() == before
    assert sorted(p.name for p in (tmp_path / "state").iterdir()) == ["state.json"]


# --------------------------------------------------------------------------------------------- --if-due
def due_cfg(root: Path) -> dict:
    cfg = cfg_for(root)
    cfg["settings"]["execution"].update(evening_after_close_minutes=30)
    return cfg


def test_due_only_after_the_last_session_of_the_week(tmp_path: Path) -> None:
    world(tmp_path)
    cfg, weekdays = due_cfg(tmp_path), (lambda d: d.weekday() < 5)
    early = wk.weekly_due(cfg, ny("2024-03-08", 15, 0), tmp_path, weekdays)
    assert early[0] is False
    late = wk.weekly_due(cfg, ny("2024-03-08", 17, 0), tmp_path, weekdays)
    assert late[0] is True and late[2] == FRI
    thursday_holiday = wk.weekly_due(cfg, ny("2024-03-07", 17, 0), tmp_path, lambda d: d.weekday() < 5 and d != FRI)
    assert thursday_holiday[0] is True and thursday_holiday[2] == date(2024, 3, 7)


def test_not_produced_twice(tmp_path: Path) -> None:
    import weekly_report as script
    world(tmp_path)
    shutil.copytree(ROOT / "config", tmp_path / "config")
    broker = type("B", (), {"is_trading_day": staticmethod(lambda d: d.weekday() < 5)})()
    factory = lambda cfg, root: broker  # noqa: E731
    now = ny("2024-03-08", 17, 0)
    args = ["--if-due"]
    first = tmp_path / "reports" / "weekly_2024-W10.md"
    assert script.main(args, root=tmp_path, factory=factory, now=now) == 0 and first.exists()
    stamp = first.stat().st_mtime_ns
    assert script.main(args, root=tmp_path, factory=factory, now=now) == 0
    assert first.stat().st_mtime_ns == stamp
    log = (tmp_path / "logs" / "scheduler.log").read_text(encoding="utf-8")
    assert "weekly_report.py" in log and "not due: already produced" in log


def test_catches_up_the_previous_week_once(tmp_path: Path) -> None:
    world(tmp_path)
    cfg, weekdays = due_cfg(tmp_path), (lambda d: d.weekday() < 5)
    monday_after = wk.weekly_due(cfg, ny("2024-03-11", 10, 0), tmp_path, weekdays)
    assert monday_after[0] is True and monday_after[2] == FRI
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "weekly_2024-W10.md").write_text("x", encoding="utf-8")
    assert wk.weekly_due(cfg, ny("2024-03-11", 10, 0), tmp_path, weekdays)[0] is False


def test_script_without_if_due_writes_the_files(tmp_path: Path) -> None:
    import weekly_report as script
    world(tmp_path)
    shutil.copytree(ROOT / "config", tmp_path / "config")
    cfg = cfg_for(tmp_path)
    import yaml
    (tmp_path / "config" / "settings.yaml").write_text(yaml.safe_dump(cfg["settings"]), encoding="utf-8")
    (tmp_path / "config" / "strategies.yaml").write_text(yaml.safe_dump(cfg["strategies"]), encoding="utf-8")
    from tsystem.execution.broker_base import BrokerError

    def no_broker(cfg, root):
        raise BrokerError("no keys (synthetic)")
    assert script.main(["--week-end", "2024-03-08"], root=tmp_path, factory=no_broker) == 0
    assert (tmp_path / "reports" / "weekly_2024-W10.md").exists() and (tmp_path / "reports" / "weekly_input.json").exists()


def test_weekly_task_is_in_the_schedule() -> None:
    import make_schedule as ms
    assert "weekly_report.py" in [t.script for t in ms.TASKS]
