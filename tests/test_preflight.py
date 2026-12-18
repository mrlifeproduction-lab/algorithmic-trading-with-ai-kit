"""Tests of scripts/preflight.py (prompt 15.5). FakeBroker only, SYNTHETIC data, a temporary project folder.
The .env file used here is created BY THE TEST in the temporary folder with invented values; no real file is read.
The tests of the project are replaced by a fake runner (the real run is done by hand)."""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import preflight  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402
from tsystem.monitoring import events  # noqa: E402

NOW = datetime(2026, 3, 18, 18, 0, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
ALL_FINE = lambda root: (True, "717 passed")  # noqa: E731


@pytest.fixture(autouse=True)
def clean(tmp_path: Path):
    events.clear_handlers()
    events.configure(tmp_path)
    yield
    events.clear_handlers()


def project(tmp_path: Path) -> Path:
    """A temporary project in which every check is satisfied (SYNTHETIC)."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    strategies = tmp_path / "config" / "strategies.yaml"
    strategies.write_text(strategies.read_text(encoding="utf-8").replace("state: candidate", "state: active", 1),
                          encoding="utf-8")
    (tmp_path / ".env").write_text("BROKER_API_KEY=invented-key-123\nBROKER_API_SECRET=invented-secret-456\n"
                                   "BROKER_PAPER=true\nALERT_BOT_TOKEN=invented-token-789\nALERT_CHAT_ID=42\n", encoding="utf-8")
    (tmp_path / "state").mkdir()
    st.save_state(st.empty_state(), tmp_path / "state" / "state.json")
    (tmp_path / "data" / "operational").mkdir(parents=True)
    (tmp_path / "data" / "operational" / "AAA.meta.json").write_text(json.dumps({"ticker": "AAA", "last_date": "2026-03-18"}),
                                                                   encoding="utf-8")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "events.jsonl").write_text(json.dumps(
        {"time_utc": "2026-03-10T10:00:00+00:00", "level": "INFO", "code": "TEST_ALERT_SENT", "message": "ok",
         "details": {"sent": True}}) + "\n", encoding="utf-8")
    (tmp_path / "scheduler" / "linux").mkdir(parents=True)
    (tmp_path / "scheduler" / "linux" / "tsystem.cron").write_text("x\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "STATUS.md").write_text("| E · Execution | done |\n", encoding="utf-8")
    return tmp_path


@pytest.fixture(autouse=True)
def validated(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(preflight, "backtester_validated", lambda root=None: True)


def run(root: Path, broker: FakeBroker | None = None, tests=ALL_FINE):
    broker = broker or FakeBroker()
    return preflight.run_preflight(root, factory=lambda cfg, r: broker, test_runner=tests, now=NOW)


def kos(items) -> list[str]:
    return [i.name for i in items if i.status == "KO"]


def test_everything_in_order_has_no_ko(tmp_path: Path) -> None:
    items = run(project(tmp_path))
    assert kos(items) == [] and preflight.exit_code(items) == 0
    assert {i.name for i in items if i.status == "INFO"} >= {"pause"}


def test_main_exit_codes_and_output(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    # main() reads the real clock: the freshness of the data depends on the time of day, so the clock is fixed here
    import functools
    monkeypatch.setattr(preflight, "run_preflight", functools.partial(preflight.run_preflight, now=NOW))
    root = project(tmp_path)
    assert preflight.main([], root=root, factory=lambda c, r: FakeBroker(), test_runner=ALL_FINE) == 0
    out = capsys.readouterr().out
    assert "PREFLIGHT:" in out and "0 KO" in out and "invented-key-123" not in out and "invented-secret" not in out
    assert preflight.main(["--skip-tests"], root=root, factory=lambda c, r: FakeBroker()) == 2


def test_failing_tests_are_a_ko(tmp_path: Path) -> None:
    items = run(project(tmp_path), tests=lambda root: (False, "3 failed, 700 passed"))
    assert kos(items) == ["all tests pass"] and preflight.exit_code(items) == 2


def test_backtester_not_validated(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(preflight, "backtester_validated", lambda root=None: False)
    assert kos(run(project(tmp_path))) == ["backtester validated"]


def test_mode_other_than_paper_is_refused(tmp_path: Path) -> None:
    root = project(tmp_path)
    settings = root / "config" / "settings.yaml"
    settings.write_text(settings.read_text(encoding="utf-8").replace("mode: paper", "mode: live", 1), encoding="utf-8")
    items = run(root)
    assert "configuration valid" in kos(items) and preflight.exit_code(items) == 2


def test_missing_keys(tmp_path: Path) -> None:
    root = project(tmp_path)
    (root / ".env").unlink()
    items = run(root)
    assert "keys present (check_env)" in kos(items) and "connection to the paper account (check_broker)" in kos(items)


def test_broker_not_reachable(tmp_path: Path) -> None:
    broker = FakeBroker()
    broker.network_down = True
    items = run(project(tmp_path), broker)
    assert "connection to the paper account (check_broker)" in kos(items) and "reconciliation «ok»" in kos(items)


def test_reconciliation_not_ok(tmp_path: Path) -> None:
    broker = FakeBroker()
    broker.positions = {"SPY": (5, 100.0)}     # the state does not know it
    broker.last_prices = {"SPY": 100.0}
    assert "reconciliation «ok»" in kos(run(project(tmp_path), broker))


def test_old_operational_data(tmp_path: Path) -> None:
    root = project(tmp_path)
    (root / "data" / "operational" / "AAA.meta.json").write_text(json.dumps({"ticker": "AAA", "last_date": "2026-03-10"}),
                                                                 encoding="utf-8")
    assert kos(run(root)) == ["operational data up to date"]


def test_no_operational_data(tmp_path: Path) -> None:
    root = project(tmp_path)
    (root / "data" / "operational" / "AAA.meta.json").unlink()
    assert kos(run(root)) == ["operational data up to date"]


def test_stale_lock(tmp_path: Path) -> None:
    root = project(tmp_path)
    (root / "state" / "runner.lock").write_text(json.dumps({"started_utc": "2026-03-17T01:00:00+00:00", "pid": 1}),
                                                encoding="utf-8")
    assert kos(run(root)) == ["no stale lock"]


def test_registry_sleeve_on_with_wrong_state(tmp_path: Path) -> None:
    root = project(tmp_path)
    strategies = root / "config" / "strategies.yaml"
    text = strategies.read_text(encoding="utf-8")
    strategies.write_text(text.replace("enabled: false         # stays false until the tests", "enabled: true", 1)
                          .replace("state: candidate", "state: review", 1),
                          encoding="utf-8")
    items = run(root)
    assert kos(items) == ["strategy registry consistent"]


def test_registry_sleeve_on_trial_is_accepted_for_paper(tmp_path: Path) -> None:
    """«observation» (paper trial) is a state that trades on paper: the preflight accepts it (live checks it separately)."""
    root = project(tmp_path)
    strategies = root / "config" / "strategies.yaml"
    text = strategies.read_text(encoding="utf-8")
    strategies.write_text(text.replace("enabled: false         # stays false until the tests", "enabled: true", 1)
                          .replace("state: candidate", "state: observation", 1), encoding="utf-8")
    assert kos(run(root)) == []


def test_registry_core_still_candidate(tmp_path: Path) -> None:
    root = project(tmp_path)
    strategies = root / "config" / "strategies.yaml"
    strategies.write_text(strategies.read_text(encoding="utf-8").replace("state: active", "state: candidate", 1), encoding="utf-8")
    assert kos(run(root)) == ["strategy registry consistent"]


def test_alert_never_tested(tmp_path: Path) -> None:
    root = project(tmp_path)
    (root / "logs" / "events.jsonl").write_text("", encoding="utf-8")
    assert kos(run(root)) == ["alert test sent at least once"]
    (root / "logs" / "events.jsonl").write_text(json.dumps({"code": "TEST_ALERT_SENT", "details": {"sent": False}}) + "\n",
                                                encoding="utf-8")
    assert kos(run(root)) == ["alert test sent at least once"]


def test_no_scheduler_files(tmp_path: Path) -> None:
    root = project(tmp_path)
    shutil.rmtree(root / "scheduler")
    assert kos(run(root)) == ["scheduler files generated"]


def test_status_document_missing(tmp_path: Path) -> None:
    root = project(tmp_path)
    (root / "docs" / "STATUS.md").unlink()
    assert kos(run(root)) == ["docs/STATUS.md present with the phase E row"]


def test_pause_is_reported_not_a_ko(tmp_path: Path) -> None:
    root = project(tmp_path)
    (root / "state" / "PAUSE").write_text(json.dumps({"reason": "testing pause"}), encoding="utf-8")
    items = run(root)
    assert kos(items) == [] and any(i.name == "pause" and "testing pause" in i.detail for i in items)


def test_preflight_changes_nothing_and_sends_no_order(tmp_path: Path) -> None:
    root = project(tmp_path)
    broker = FakeBroker()
    before = sorted((str(p), p.stat().st_size) for p in root.rglob("*") if p.is_file())
    run(root, broker)
    after = sorted((str(p), p.stat().st_size) for p in root.rglob("*") if p.is_file())
    assert [b for b in before if "events.jsonl" not in b[0]] == [a for a in after if "events.jsonl" not in a[0]]
    assert broker.orders == {} and "submit_order" not in broker.calls and "cancel_order" not in broker.calls
