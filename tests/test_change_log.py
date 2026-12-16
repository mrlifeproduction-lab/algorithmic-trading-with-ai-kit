"""Tests of change control (prompt 17.3).

Everything is SYNTHETIC and declared as such: copies of the configuration in temporary folders, a registry with one
invented sleeve «s1», dates chosen by hand and a STUB test runner (the real one runs the whole suite).
The real config, state, docs and backups are never touched.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from test_runner import clean_events, evening, full_scenario, read_events  # noqa: E402,F401
from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.learning import change_log as cl  # noqa: E402
from tsystem.monitoring.health import check_health  # noqa: E402
from tsystem.risk import killswitch  # noqa: E402

D0 = date(2026, 3, 2)          # a Monday
TOO_EARLY = date(2026, 3, 6)   # 4 sessions later
READY = date(2026, 3, 9)       # 5 sessions later
STRATEGIES = """core:
  engine: null
  safe: null
  state: candidate        # the core is not admitted yet
sleeves:
  - id: s1
    type: dip_buy
    tickers: []
    params: {rsi_period: 2, entry_below: 10, exit_above: 70, trend_sma: 200, max_hold_days: 10}
    stop_pct: 5
    enabled: true
    state: active
"""
GOOD = dict(change_type="state", component="s1", new_state="review", description="s1 to review",
            reason="drawdown above the written threshold", criterion_kind="threshold",
            criterion_ref="reports/states.json: s1 drawdown 7.1 % against 6.0 %")


def passing(_root: Path) -> tuple[bool, str]:
    return True, "pytest -q → 123 passed (STUB runner, SYNTHETIC)"


def failing(_root: Path) -> tuple[bool, str]:
    return False, "pytest -q → 1 failed (STUB runner, SYNTHETIC)"


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "config" / "strategies.yaml").write_text(STRATEGIES, encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "state").mkdir()
    return tmp_path


def cfg_of(root: Path) -> dict:
    return load_config(root)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def propose(root: Path, today: date = D0, **over) -> dict:
    return cl.create_proposal(cfg_of(root), root, today, **{**GOOD, **over})


def apply(root: Path, ch: str = "CH-0001", today: date = READY, phrase: str | None = None, runner=passing) -> dict:
    return cl.apply_state_change(cfg_of(root), root, ch, cl.apply_phrase(ch) if phrase is None else phrase, today, runner)


# ---------------------------------------------------------------- proposals

def test_a_proposal_without_criterion_is_refused(root):
    for over in (dict(criterion_kind=None), dict(criterion_kind=""), dict(criterion_ref=""), dict(criterion_ref="  ")):
        with pytest.raises(cl.ChangeError, match="no criterion written in advance: do not propose changes"):
            propose(root, **over)
    assert cl.load_entries(root) == [] and not (root / "docs" / "proposals").exists()


def test_a_bad_week_is_not_a_criterion(root):
    with pytest.raises(cl.ChangeError, match="no criterion written in advance"):
        propose(root, criterion_kind="bad week", criterion_ref="the week was bad")


def test_the_rule_can_be_switched_off_in_the_configuration(root):
    cfg = cfg_of(root)
    cfg["settings"]["change"]["require_trigger"] = False
    entry = cl.create_proposal(cfg, root, D0, **{**GOOD, "criterion_kind": None, "criterion_ref": None})
    assert entry["id"] == "CH-0001"


def test_a_technical_error_needs_evidence(root):
    with pytest.raises(cl.ChangeError, match="VERIFIED"):
        propose(root, change_type="technical", criterion_kind="technical error", criterion_ref="log line 3", evidence="")


def test_wrong_type_component_or_state_are_refused(root):
    for over, text in ((dict(change_type="magic"), "not allowed"), (dict(new_state="paused"), "needs --new-state"),
                       (dict(component="nobody"), "not found"), (dict(reason=""), "reason")):
        with pytest.raises(cl.ChangeError, match=text):
            propose(root, **over)


def test_proposal_files_ids_and_restore_point(root):
    first, second = propose(root), propose(root, component="core", new_state="out")
    assert (first["id"], second["id"]) == ("CH-0001", "CH-0002")
    doc = (root / "docs" / "proposals" / "CH-0001.md").read_text(encoding="utf-8")
    assert "threshold" in doc and "reports/states.json" in doc and "APPLY CH-0001" in doc and "5 sessions" in doc
    point = root / "backups" / "changes" / "CH-0001"
    assert sha(point / "strategies.yaml") == sha(root / "config" / "strategies.yaml")
    assert sha(point / "settings.yaml") == sha(root / "config" / "settings.yaml")
    assert cl.status_of("CH-0001", root) == "proposed"


def test_the_record_is_append_only(root):
    propose(root)
    before = cl.load_entries(root)
    propose(root, component="core", new_state="out")
    apply(root)
    after = cl.load_entries(root)
    assert after[:len(before)] == before and len(after) == 3        # earlier entries are identical; the new ones are added
    assert cl.status_of("CH-0001", root) == "applied"


# ---------------------------------------------------------------- applying

def test_waiting_period(root):
    propose(root)
    original = (root / "config" / "strategies.yaml").read_bytes()
    with pytest.raises(cl.ChangeError, match=r"waiting period not over, 1 session\(s\) to go"):
        apply(root, today=TOO_EARLY)
    assert (root / "config" / "strategies.yaml").read_bytes() == original
    assert apply(root, today=READY)["id"] == "CH-0001"


def test_wrong_phrase_changes_nothing(root):
    propose(root)
    original = (root / "config" / "strategies.yaml").read_bytes()
    for phrase in ("", "apply ch-0001", "APPLY CH-0002", "yes"):
        with pytest.raises(cl.ChangeError, match="exact phrase"):
            apply(root, phrase=phrase)
    assert (root / "config" / "strategies.yaml").read_bytes() == original and cl.status_of("CH-0001", root) == "proposed"


def test_state_change_is_applied_with_restore_point_and_log_row(root):
    propose(root)
    out = apply(root)
    got = {s["id"]: s for s in __import__("yaml").safe_load((root / "config" / "strategies.yaml").read_text(encoding="utf-8"))["sleeves"]}
    assert got["s1"]["state"] == "review" and got["s1"]["enabled"] is True
    assert "# the core is not admitted yet" in (root / "config" / "strategies.yaml").read_text(encoding="utf-8")   # comments kept
    assert out["diff"]["state"] == ("active", "review") and "STUB" in out["tests"]
    entry = [e for e in cl.load_entries(root) if e["kind"] == "applied"][0]
    assert entry["approval"]["phrase"] == "APPLY CH-0001" and entry["tests"]["passed"] is True
    assert entry["fingerprints"] == cl.fingerprints(root) and entry["restore_point"] == "backups/changes/CH-0001"
    log = (root / "docs" / "change_log.md").read_text(encoding="utf-8")
    assert "CH-0001 (state): s1 active → review" in log and "STUB" in log


def test_moving_out_also_switches_the_sleeve_off(root):
    propose(root, new_state="out")
    apply(root)
    got = __import__("yaml").safe_load((root / "config" / "strategies.yaml").read_text(encoding="utf-8"))["sleeves"][0]
    assert (got["state"], got["enabled"]) == ("out", False)


def test_the_core_state_is_changed_in_its_own_block(root):
    propose(root, component="core", new_state="observation")
    apply(root)
    text = (root / "config" / "strategies.yaml").read_text(encoding="utf-8")
    assert "  state: observation  # the core is not admitted yet" in text and text.count("state: active") == 1


def test_failed_tests_put_the_files_back_and_record_nothing(root):
    propose(root)
    original = {p: sha(root / "config" / p) for p in ("strategies.yaml", "settings.yaml")}
    with pytest.raises(cl.ChangeError, match="Tests failed"):
        apply(root, runner=failing)
    assert {p: sha(root / "config" / p) for p in original} == original
    assert cl.status_of("CH-0001", root) == "proposed"
    assert not (root / "docs" / "change_log.md").exists()


def test_it_cannot_be_applied_twice(root):
    propose(root)
    apply(root)
    with pytest.raises(cl.ChangeError, match="already applied"):
        apply(root)


def test_a_change_after_the_proposal_blocks_the_application(root):
    propose(root)
    (root / "config" / "strategies.yaml").write_text(STRATEGIES + "# hand edit\n", encoding="utf-8")
    with pytest.raises(cl.ChangeError, match="changed after CH-0001"):
        apply(root)


def test_the_suspension_is_lifted_only_for_active_or_observation(root):
    cfg = cfg_of(root)
    path = root / cfg["settings"]["execution"]["state_path"]
    for new, lifted in (("review", False), ("observation", True)):
        shutil.rmtree(root / "backups", ignore_errors=True)
        (root / "state" / "changes.json").unlink(missing_ok=True)
        (root / "config" / "strategies.yaml").write_text(STRATEGIES, encoding="utf-8")
        state = st.empty_state()
        st.suspend_component(state, "s1")
        st.save_state(state, path)
        propose(root, new_state=new)
        out = apply(root)
        assert out["suspension_lifted"] is lifted
        assert (st.suspended_components(st.load_state(path)) == []) is lifted


def test_a_rule_change_is_never_applied_by_the_script(root, capsys):
    import apply_state_change
    propose(root, change_type="rule", description="new entry level", reason="verified anomaly", criterion_kind="anomaly",
            criterion_ref="reports/compare_x.csv: 3 UNCLEAR RULES", new_state=None)
    original = (root / "config" / "strategies.yaml").read_bytes()
    with pytest.raises(cl.ChangeError, match="NEW hypothesis|new hypothesis"):
        apply(root)
    code = apply_state_change.main(["--id", "CH-0001", "--confirm", "APPLY CH-0001"], root=root,
                                   now=datetime(2026, 3, 10, tzinfo=timezone.utc), test_runner=passing)
    assert code == 1 and "NEW decision_id" in capsys.readouterr().out
    assert (root / "config" / "strategies.yaml").read_bytes() == original


def test_configuration_and_technical_changes_have_no_script_but_can_be_registered(root):
    propose(root, change_type="configuration", component="settings.yaml", new_state=None, description="cooling 6",
            reason="verified anomaly", criterion_kind="anomaly", criterion_ref="reports/x: 4 cases")
    with pytest.raises(cl.ChangeError, match="no script"):
        apply(root)
    with pytest.raises(cl.ChangeError, match="nothing to register"):
        cl.register_manual(cfg_of(root), root, "CH-0001", "APPLY CH-0001", READY, passing)
    cfg = cfg_of(root)                                            # read before the hand edit, as the script would on its own run
    path = root / "config" / "settings.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n# hand edit registered below\n", encoding="utf-8")
    out = cl.register_manual(cfg, root, "CH-0001", "APPLY CH-0001", READY, passing)
    assert out["fingerprints"] == cl.fingerprints(root) and cl.status_of("CH-0001", root) == "applied"
    assert cl.baseline(root) == cl.fingerprints(root) and cl.drift_status(root)[0] == "ok"


# ---------------------------------------------------------------- restore

def test_restore_brings_the_files_back_identical(root):
    original = {p: sha(root / "config" / p) for p in ("strategies.yaml", "settings.yaml")}
    propose(root)
    apply(root)
    assert sha(root / "config" / "strategies.yaml") != original["strategies.yaml"]
    with pytest.raises(cl.ChangeError, match="exact phrase"):
        cl.restore(cfg_of(root), root, "CH-0001", "restore", READY)
    cl.restore(cfg_of(root), root, "CH-0001", cl.restore_phrase("CH-0001"), READY)
    assert {p: sha(root / "config" / p) for p in original} == original
    assert cl.status_of("CH-0001", root) == "withdrawn" and cl.drift_status(root)[0] == "ok"
    assert "withdrawn" in (root / "docs" / "change_log.md").read_text(encoding="utf-8")


def test_a_damaged_restore_point_restores_nothing(root):
    propose(root)
    apply(root)
    (root / "backups" / "changes" / "CH-0001" / "strategies.yaml").write_text("tampered", encoding="utf-8")
    applied = sha(root / "config" / "strategies.yaml")
    with pytest.raises(cl.ChangeError, match="damaged"):
        cl.restore(cfg_of(root), root, "CH-0001", cl.restore_phrase("CH-0001"), READY)
    assert sha(root / "config" / "strategies.yaml") == applied


# ---------------------------------------------------------------- drift detector

def test_without_a_reference_there_is_no_drift_and_no_block(root):
    assert cl.drift_status(root)[0] == "no_baseline" and killswitch.config_drift(root) is None


def test_first_fingerprint_is_recorded_once_and_uses_no_change_id(root):
    cl.record_baseline(root, D0)
    assert cl.proposals(root) == {} and cl.drift_status(root)[0] == "ok"
    with pytest.raises(cl.ChangeError, match="already exists"):
        cl.record_baseline(root, D0)


def test_drift_is_detected_when_strategies_change_by_hand(root):
    cl.record_baseline(root, D0)
    (root / "config" / "strategies.yaml").write_text(STRATEGIES.replace("stop_pct: 5", "stop_pct: 9"), encoding="utf-8")
    status, detail = cl.drift_status(root)
    assert status == "drift" and "config/strategies.yaml" in detail and "outside the change log" in detail
    assert killswitch.config_drift(root) == detail
    problems = check_health(cfg_of(root), datetime(2026, 3, 10, 12, tzinfo=timezone.utc), root, lambda d: d.weekday() < 5)
    assert [p for p in problems if p.code == "CONFIG_DRIFT" and p.severity == "CRITICAL"]


def test_no_health_problem_without_drift(root):
    cl.record_baseline(root, D0)
    problems = check_health(cfg_of(root), datetime(2026, 3, 10, 12, tzinfo=timezone.utc), root, lambda d: d.weekday() < 5)
    assert not [p for p in problems if p.code == "CONFIG_DRIFT"]


def test_an_applied_change_is_not_a_drift_and_a_second_hand_edit_is(root):
    cl.record_baseline(root, D0)
    propose(root)
    apply(root)
    assert cl.drift_status(root)[0] == "ok"
    (root / "config" / "settings.yaml").write_text((root / "config" / "settings.yaml").read_text(encoding="utf-8") + "\n# x\n",
                                                   encoding="utf-8")
    assert cl.drift_status(root)[0] == "drift"


def test_evening_cycle_trades_as_usual_without_drift(tmp_path):
    cfg, broker, state, now = full_scenario(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "strategies.yaml").write_text("sleeves: []\n", encoding="utf-8")
    cl.record_baseline(tmp_path, D0)
    result = evening(cfg, broker, tmp_path, now)
    assert result.code == 0 and any(o["side"] == "buy" for o in broker.orders.values())
    assert not [e for e in read_events(tmp_path) if e["code"] == "EVE_DRIFT"]


def test_evening_cycle_blocks_new_entries_on_drift(tmp_path):
    cfg, broker, state, now = full_scenario(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "strategies.yaml").write_text("sleeves: []\n", encoding="utf-8")
    cl.record_baseline(tmp_path, D0)
    (tmp_path / "config" / "strategies.yaml").write_text("sleeves: []\n# edited by hand\n", encoding="utf-8")
    result = evening(cfg, broker, tmp_path, now)
    assert result.code == 0
    assert not any(o["side"] == "buy" for o in broker.orders.values())      # only exits are allowed
    drift = [e for e in read_events(tmp_path) if e["code"] == "EVE_DRIFT"]
    assert len(drift) == 1 and drift[0]["level"] == "CRITICAL" and "outside the change log" in drift[0]["message"]


# ---------------------------------------------------------------- scripts

def test_propose_script_refuses_a_bad_week_and_writes_a_good_proposal(root, capsys):
    import propose_change
    now = datetime(2026, 3, 2, 12, tzinfo=timezone.utc)
    bad = ["--type", "state", "--component", "s1", "--new-state", "review", "--description", "d", "--reason", "bad week",
           "--criterion-kind", "bad week", "--criterion-ref", "my feeling"]
    assert propose_change.main(bad, root=root, now=now) == 1
    assert "no criterion written in advance" in capsys.readouterr().out and cl.load_entries(root) == []
    good = ["--type", "state", "--component", "s1", "--new-state", "review", "--description", "s1 to review", "--reason", "threshold",
            "--criterion-kind", "threshold", "--criterion-ref", "reports/states.json: s1"]
    assert propose_change.main(good, root=root, now=now) == 0
    assert "CH-0001 written" in capsys.readouterr().out


def test_propose_script_asks_for_missing_fields_when_interactive(root):
    import propose_change
    answers = iter(["state", "s1", "s1 to review", "threshold", "threshold", "reports/states.json: s1"])
    code = propose_change.main(["--new-state", "review"], root=root, now=datetime(2026, 3, 2, 12, tzinfo=timezone.utc),
                               ask=lambda _label: next(answers))
    assert code == 0 and cl.proposals(root)["CH-0001"]["description"] == "s1 to review"


def test_apply_script_end_to_end_with_first_fingerprint(root, capsys):
    import apply_state_change
    now = datetime(2026, 3, 10, 12, tzinfo=timezone.utc)
    run = lambda *a: apply_state_change.main(list(a), root=root, now=now, test_runner=passing)  # noqa: E731
    assert run("--fingerprint") == 0 and run("--fingerprint") == 1               # the first reference is recorded once
    propose(root)
    assert run("--id", "CH-0001") == 2                                           # no phrase: it only shows what it would do
    assert "waiting sessions left" in capsys.readouterr().out
    assert run("--id", "CH-0001", "--confirm", "APPLY CH-0001") == 0
    assert cl.drift_status(root)[0] == "ok"
    original_state = __import__("yaml").safe_load((root / "backups" / "changes" / "CH-0001" / "strategies.yaml").read_text(encoding="utf-8"))
    assert original_state["sleeves"][0]["state"] == "active"
    assert run("--restore", "CH-0001") == 2 and run("--restore", "CH-0001", "--confirm", "RESTORE CH-0001") == 0
    assert (root / "config" / "strategies.yaml").read_text(encoding="utf-8") == STRATEGIES
    assert run("--id", "CH-0009", "--confirm", "APPLY CH-0009") == 1


def test_the_scripts_never_open_the_env_file():
    for name in ("propose_change.py", "apply_state_change.py"):
        assert ".env" not in (ROOT / "scripts" / name).read_text(encoding="utf-8").replace("the .env", "")
    assert "env" not in (ROOT / "src" / "tsystem" / "learning" / "change_log.py").read_text(encoding="utf-8").lower().replace("environ", "")
