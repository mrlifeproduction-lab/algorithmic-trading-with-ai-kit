"""Tests of the dashboard and of its link to the morning check (prompt 16.1).

All data are SYNTHETIC and declared as such. Only the FakeBroker is used: no network, no real broker.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from test_pipeline_consistency import DATA  # noqa: E402
from test_runner import clean_events, evening, full_scenario, make_cfg, next_open_prices, ny  # noqa: E402,F401
from tsystem.data.operational import save_operational  # noqa: E402
from tsystem.execution import runner as rn  # noqa: E402
from tsystem.monitoring import dashboard as db  # noqa: E402
from tsystem.monitoring import journal as jr  # noqa: E402
from tsystem.monitoring import snapshots as sn  # noqa: E402

SECTIONS = ("Status", "Account", "Positions", "Latest trades", "Events", "Strategies", "Limits and warnings")
NOW = datetime(2024, 3, 15, 12, 0, tzinfo=timezone.utc)


def cfg_for_dashboard() -> dict:
    cfg = make_cfg()
    cfg["strategies"]["core"]["engine"] = "ENG"
    return cfg


def test_all_sections_with_empty_registers(tmp_path: Path) -> None:
    page = db.build_dashboard_html(cfg_for_dashboard(), tmp_path, NOW)
    for title in SECTIONS:
        assert f"<h2>{title}</h2>" in page
    assert page.count("no data yet") >= 3
    assert "<!DOCTYPE html>" in page and 'lang="en"' in page


def test_no_external_resource_and_no_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BROKER_API_KEY", "SECRETKEY-9f3a77c1")
    sn.append_snapshot(tmp_path, day="2024-03-14", equity=10_000.0, cash=5_000.0, positions_count=1,
                       max_equity=10_000.0, status="ok", orders_queued=0, orders_filled=0)
    page = db.build_dashboard_html(cfg_for_dashboard(), tmp_path, NOW)
    assert not re.findall(r'(?:src|href)="https?://', page) and "<script" not in page and "@import" not in page
    assert "SECRETKEY" not in page


def test_account_section_with_snapshots_and_reference(tmp_path: Path) -> None:
    for day, eq in (("2002-09-03", 10_000.0), ("2002-09-04", 10_100.0), ("2002-09-05", 9_900.0)):
        sn.append_snapshot(tmp_path, day=day, equity=eq, cash=2_000.0, positions_count=1,
                           max_equity=10_100.0 if eq < 10_100 else eq, status="ok", orders_queued=0, orders_filled=0)
    save_operational(DATA["ENG"], "ENG", tmp_path)
    page = db.build_dashboard_html(cfg_for_dashboard(), tmp_path, NOW)
    assert "data:image/png;base64," in page and "2002-09-05" in page
    assert "Reference not shown" not in page


def test_reference_definition_by_hand(tmp_path: Path) -> None:
    # SYNTHETIC: engine 100 -> 110 -> 121; exposure 50 % (positions 5000 of 10000); E0 = 10000
    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    df = pd.DataFrame({"open": [100, 110, 121.0], "high": [100, 110, 121.0], "low": [100, 110, 121.0],
                       "close": [100, 110, 121.0], "volume": [1.0] * 3}, index=idx)
    save_operational(df, "ENG", tmp_path)
    snaps = pd.DataFrame({"date": ["2024-01-02", "2024-01-03", "2024-01-04"], "equity": [10_000.0] * 3,
                          "positions_value": [5_000.0] * 3})
    ref = db.engine_reference(tmp_path, "ENG", snaps)
    assert ref is not None
    assert list(ref.round(2)) == [10_000.0, 10_500.0, 11_050.0]   # 10000 x (1 + 0.5 x (P/P0 - 1))
    assert db.engine_reference(tmp_path, None, snaps) is None
    assert db.engine_reference(tmp_path, "ZZZ", snaps) is None


def test_events_use_the_real_date_field_and_filter_seven_days(tmp_path: Path) -> None:
    lines = [{"time_utc": "2024-03-14T10:00:00+00:00", "level": "WARNING", "code": "A", "message": "recent"},
             {"time_utc": "2024-03-01T10:00:00+00:00", "level": "CRITICAL", "code": "B", "message": "old"},
             {"time_utc": "2024-03-15T09:00:00+00:00", "level": "INFO", "code": "C", "message": "info"},
             {"ts_utc": "2024-03-13T10:00:00+00:00", "level": "CRITICAL", "code": "D", "message": "other field"}]
    path = tmp_path / "logs" / "events.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n", encoding="utf-8")
    found = db.recent_problems(db.read_events(tmp_path), NOW)
    assert [r["code"] for r in found] == ["A", "D"]   # old one and INFO excluded; damaged line skipped
    page = db.build_dashboard_html(cfg_for_dashboard(), tmp_path, NOW)
    assert "recent" in page and ">old<" not in page


def test_status_shows_pause_and_strategies(tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "PAUSE").write_text(json.dumps({"reason": "test pause reason", "origin": "manual",
                                                           "time_utc": "2024-03-14T10:00:00+00:00"}), encoding="utf-8")
    page = db.build_dashboard_html(cfg_for_dashboard(), tmp_path, NOW)
    assert "YES: test pause reason" in page and "s1" in page


def test_dashboard_file_is_written(tmp_path: Path) -> None:
    out = db.build_dashboard(cfg_for_dashboard(), tmp_path, NOW)
    assert out == tmp_path / "reports" / "dashboard.html" and out.stat().st_size > 1000


def test_build_dashboard_script(tmp_path: Path) -> None:
    import shutil
    import build_dashboard as script
    shutil.copytree(ROOT / "config", tmp_path / "config")
    assert script.main(tmp_path) == 0 and (tmp_path / "reports" / "dashboard.html").exists()


# ------------------------------------------------------------------------------- link to the morning check
def run_day(tmp_path: Path, dry_run: bool = False):
    cfg, broker, state, now = full_scenario(tmp_path)
    evening(cfg, broker, tmp_path, now)
    broker.set_open_prices(next_open_prices("2002-09-11"))
    return cfg, broker, rn.run_morning(cfg, broker, now=ny("2002-09-11", 9, 40), root=tmp_path, dry_run=dry_run)


def test_morning_writes_journal_snapshot_and_dashboard(tmp_path: Path) -> None:
    cfg, broker, result = run_day(tmp_path)
    assert result.code == 0
    journal = jr.read_journal(tmp_path)
    assert set(journal["kind"]) == {"entry", "exit"} and len(journal) == 3
    assert journal["fill_price"].notna().all() and (journal["client_order_id"] != "").all()
    snaps = sn.read_snapshots(tmp_path)
    assert list(snaps["date"]) == ["2002-09-11"] and snaps.iloc[0]["status"] == "ok"
    assert snaps.iloc[0]["orders_filled"] == 3
    assert (tmp_path / "reports" / "dashboard.html").exists()


def test_morning_twice_adds_nothing(tmp_path: Path) -> None:
    cfg, broker, _ = run_day(tmp_path)
    before = (jr.journal_path(tmp_path).read_bytes(), sn.snapshots_path(tmp_path).read_bytes())
    rn.run_morning(cfg, broker, now=ny("2002-09-11", 10, 0), root=tmp_path, force=True)
    assert (jr.journal_path(tmp_path).read_bytes(), sn.snapshots_path(tmp_path).read_bytes()) == before


def test_dry_run_leaves_registers_and_dashboard_untouched(tmp_path: Path) -> None:
    run_day(tmp_path, dry_run=True)
    assert not jr.journal_path(tmp_path).exists() and not sn.snapshots_path(tmp_path).exists()
    assert not (tmp_path / "reports" / "dashboard.html").exists()


def test_dashboard_failure_does_not_block_the_morning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a, **k):
        raise RuntimeError("synthetic dashboard failure")
    monkeypatch.setattr(db, "build_dashboard", boom)
    cfg, broker, result = run_day(tmp_path)
    assert (result.code, result.status) == (0, "done")
    codes = [json.loads(x)["code"] for x in (tmp_path / "logs" / "events.jsonl").read_text().splitlines()]
    assert "MOR_DASHBOARD" in codes and "MOR_05_SUMMARY" in codes
    assert len(jr.read_journal(tmp_path)) == 3   # the registers were written anyway


def test_journal_failure_does_not_block_the_morning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a, **k):
        raise OSError("synthetic disk failure")
    monkeypatch.setattr(jr, "append_fill", boom)
    cfg, broker, result = run_day(tmp_path)
    assert (result.code, result.status) == (0, "done")
    codes = [json.loads(x)["code"] for x in (tmp_path / "logs" / "events.jsonl").read_text().splitlines()]
    assert "MOR_REGISTERS" in codes
