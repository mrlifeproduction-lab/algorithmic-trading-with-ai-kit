"""Tests of the pause (prompt 15.2): killswitch, automatic pauses, resume rules, flatten.

SYNTHETIC data and accounts, declared as such. FakeBroker only: no network, no real broker.
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from test_integration import AS_OF, holding_scenario  # noqa: E402
from test_runner import evening, full_scenario, make_cfg, read_events, state_file  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402
from tsystem.monitoring import events  # noqa: E402
from tsystem.risk import killswitch as ks  # noqa: E402

PHRASE = ks.RESUME_PHRASE
GOOD_NOTE = "checked the broker and the log, safe to resume"


@pytest.fixture(autouse=True)
def clean_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    events.clear_handlers()
    events.configure(tmp_path)
    for name in events.SENSITIVE_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    yield
    events.clear_handlers()


def paused_scenario(tmp_path: Path):
    cfg, broker, state = holding_scenario()
    cfg = make_cfg()
    ks.pause("test pause", "manual", root=tmp_path)
    return cfg, broker, state


def test_pause_is_idempotent_and_not_overwritten(tmp_path: Path) -> None:
    assert ks.pause("first reason", "automatic", {"x": 1}, tmp_path) is True
    assert ks.pause("second reason", "manual", root=tmp_path) is False
    info = ks.read_pause(tmp_path)
    assert info["reason"] == "first reason" and info["origin"] == "automatic" and info["details"] == {"x": 1}
    codes = [e["code"] for e in read_events(tmp_path)]
    assert codes.count("PAUSE_ON") == 1 and "PAUSE_ALREADY_ACTIVE" in codes
    assert any(e["level"] == "CRITICAL" and e["code"] == "PAUSE_ON" for e in read_events(tmp_path))
    with pytest.raises(ValueError):
        ks.pause("x", "somebody", root=tmp_path / "other")


@pytest.mark.parametrize("phrase, note, expected", [
    ("resume operations", GOOD_NOTE, "Wrong confirmation"),
    ("", GOOD_NOTE, "Wrong confirmation"),
    (PHRASE, "ok", "too short"),
])
def test_resume_refused_without_phrase_or_note(tmp_path: Path, phrase: str, note: str, expected: str) -> None:
    cfg, broker, state = paused_scenario(tmp_path)
    result = ks.resume(note, phrase, cfg, broker, state, AS_OF, tmp_path)
    assert not result.resumed and expected in result.message and ks.is_paused(tmp_path)


def test_resume_refused_when_reconciliation_is_not_ok(tmp_path: Path) -> None:
    cfg, broker, state = paused_scenario(tmp_path)
    shares, price = broker.positions["ENG"]
    broker.positions["ENG"] = (shares + 3, price)
    result = ks.resume(GOOD_NOTE, PHRASE, cfg, broker, state, AS_OF, tmp_path)
    assert not result.resumed and "Reconciliation" in result.message and ks.is_paused(tmp_path)


def test_resume_refused_when_the_cause_is_still_active(tmp_path: Path) -> None:
    cfg, broker, state = paused_scenario(tmp_path)
    broker.cash -= 10_000                                  # -10% in the day: beyond the pause threshold
    result = ks.resume(GOOD_NOTE, PHRASE, cfg, broker, state, AS_OF, tmp_path)
    assert not result.resumed and "still active" in result.message and ks.is_paused(tmp_path)
    broker.cash += 10_000
    broker.last_equity = 100_000
    state["max_equity"] = 130_000                          # drawdown 23% beyond the pause threshold
    again = ks.resume(GOOD_NOTE, PHRASE, cfg, broker, state, AS_OF, tmp_path)
    assert not again.resumed and "drawdown" in again.message


def test_valid_resume_removes_the_file_and_writes_the_change_log(tmp_path: Path) -> None:
    cfg, broker, state = paused_scenario(tmp_path)
    result = ks.resume(GOOD_NOTE, PHRASE, cfg, broker, state, AS_OF, tmp_path)
    assert result.resumed and not ks.is_paused(tmp_path)
    line = (tmp_path / "docs" / "change_log.md").read_text(encoding="utf-8")
    assert "Operations resumed" in line and GOOD_NOTE in line and "test pause" in line
    assert ks.resume(GOOD_NOTE, PHRASE, cfg, broker, state, AS_OF, tmp_path).resumed is False  # nothing left to resume


def test_third_consecutive_block_pauses_automatically(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    shares, price = broker.positions["ENG"]
    broker.positions["ENG"] = (shares + 7, price)           # reconciliation in BLOCK at every run
    for i in range(1, 3):
        assert evening(cfg, broker, tmp_path, now + timedelta(minutes=i)).status == "blocked"
        assert not ks.is_paused(tmp_path)
    assert evening(cfg, broker, tmp_path, now + timedelta(minutes=3)).status == "blocked"
    info = ks.read_pause(tmp_path)
    assert info["origin"] == "automatic" and "3 consecutive" in info["reason"]
    # a completed cycle without blocks resets the counter
    cfg2, broker2, state2, now2 = full_scenario(tmp_path / "b")
    assert evening(cfg2, broker2, tmp_path / "b", now2).status == "done"
    assert st.load_state(state_file(tmp_path / "b"))["counters"]["consecutive_blocks"] == 0


def test_authentication_failure_pauses_at_once(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    broker.bad_keys = True
    result = evening(cfg, broker, tmp_path, now)
    assert result.status == "blocked" and ks.is_paused(tmp_path)
    assert ks.read_pause(tmp_path)["reason"] == "broker keys refused"
    assert any(e["code"] == "BROKER_AUTH" for e in read_events(tmp_path))


def test_risk_pause_decision_switches_the_pause_on_and_builds_only_exits(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    broker.cash -= 10_000                                    # -10% in the day
    result = evening(cfg, broker, tmp_path, now)
    assert result.status == "done" and result.risk_decision == "pause" and ks.is_paused(tmp_path)
    assert [o["side"] for o in broker.orders.values()] == ["sell"]
    assert ks.read_pause(tmp_path)["origin"] == "automatic"
    # dry-run never switches the pause on
    cfg2, broker2, state2, now2 = full_scenario(tmp_path / "d")
    broker2.cash -= 10_000
    evening(cfg2, broker2, tmp_path / "d", now2, dry_run=True)
    assert not ks.is_paused(tmp_path / "d")


def two_positions():
    cfg, broker, state = holding_scenario()
    cfg = make_cfg()
    broker.positions["U1"] = (10, 100.0)
    broker.last_prices["U1"] = 100.0
    broker.cash -= 1_000
    state["positions"].append({"component": "s1", "ticker": "U1", "shares": 10, "entry_date": "2002-09-02",
                               "entry_price": 100.0, "stop_pct": 5, "stop_price": 95.0, "stop_order_id": None,
                               "status": "open"})
    return cfg, broker, state


def test_flatten_needs_the_phrase_and_creates_no_duplicates(tmp_path: Path) -> None:
    cfg, broker, state = two_positions()
    assert ks.flatten("close everything", broker, state, AS_OF) == []      # wrong phrase (lower case)
    assert ks.flatten("", broker, state, AS_OF) == [] and broker.orders == {}
    results = ks.flatten(ks.FLATTEN_PHRASE, broker, state, AS_OF)
    assert [r.outcome for r in results] == ["accepted", "accepted"] and len(broker.orders) == 2
    assert {o["side"] for o in broker.orders.values()} == {"sell"}
    again = ks.flatten(ks.FLATTEN_PHRASE, broker, state, AS_OF)            # positions are «exiting» now: nothing more
    assert again == [] and len(broker.orders) == 2


def test_pause_script(tmp_path: Path) -> None:
    import pause
    shutil.copytree(ROOT / "config", tmp_path / "config")
    cfg, broker, state = two_positions()
    st.save_state(state, state_file(tmp_path))
    factory = lambda c, r: broker  # noqa: E731
    # pause alone: nothing closed
    assert pause.main(["--reason", "manual test"], root=tmp_path, factory=factory) == 0
    assert ks.is_paused(tmp_path) and broker.orders == {}
    # --flatten without the phrase: nothing closed; with the phrase: exits queued
    assert pause.main(["--reason", "again", "--flatten"], root=tmp_path, answer="no", factory=factory) == 2
    assert broker.orders == {}
    assert pause.main(["--reason", "again", "--flatten"], root=tmp_path, answer="CLOSE EVERYTHING",
                      factory=factory) == 0
    assert len(broker.orders) == 2 and ks.read_pause(tmp_path)["reason"] == "manual test"


def test_resume_script(tmp_path: Path) -> None:
    import resume
    shutil.copytree(ROOT / "config", tmp_path / "config")
    cfg, broker, state = holding_scenario()
    st.save_state(state, state_file(tmp_path))
    factory = lambda c, r: broker  # noqa: E731
    ks.pause("test", "manual", root=tmp_path)
    assert resume.main(["--note", GOOD_NOTE], root=tmp_path, answer="yes", factory=factory) == 2
    assert ks.is_paused(tmp_path)
    assert resume.main(["--note", GOOD_NOTE], root=tmp_path, answer=PHRASE, factory=factory) == 0
    assert not ks.is_paused(tmp_path)
