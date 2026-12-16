"""Tests of the shut-off thresholds and states (prompt 17.1).

Everything is SYNTHETIC and declared as such: the synthetic prices of tests/test_pipeline_consistency.py, a journal
written by hand and Monte Carlo files invented for the test. No broker, no network, no lock window.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from test_integration import ALWAYS_ON, AS_OF, data_until  # noqa: E402
from test_pipeline_consistency import DATA, EQUITY_STATE, build_cfg  # noqa: E402
from test_runner import clean_events, evening, full_scenario, next_open_prices, ny, read_events, state_file  # noqa: E402,F401
from tsystem.data import store  # noqa: E402
from tsystem.data.operational import save_operational  # noqa: E402
from tsystem.execution import runner as rn  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.pipeline import compute_target_weights  # noqa: E402
from tsystem.learning import kill_lines as kl  # noqa: E402
from tsystem.monitoring import journal as jr  # noqa: E402

D0, D1, TODAY = "2003-03-03", "2003-03-04", "2003-03-31"
CAPITAL = 100_000.0


@pytest.fixture(autouse=True)
def no_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*a, **k):
        raise AssertionError("the states must never read the lock window")
    monkeypatch.setattr(store, "load_lock", forbidden, raising=False)


def world(tmp_path: Path, state: str = "active", worst: float | None = 4.0) -> dict:
    """Operational data, configuration and (optionally) the Monte Carlo file of the satellite s1. SYNTHETIC."""
    for t, df in DATA.items():
        save_operational(df, t, tmp_path)
    cfg = build_cfg()
    cfg["settings"]["kill"] = {"kill_multiple": 1.5, "watch_fraction": 0.6, "anomaly_window_trades": 10,
                               "anomaly_stop_excess_pct": 30, "reselect_exclusion_quarters": 2,
                               "watch_to_active_sessions": 20}
    cfg["strategies"]["sleeves"][0]["state"] = state
    if worst is not None:
        (tmp_path / "reports").mkdir(exist_ok=True)
        (tmp_path / "reports" / "montecarlo_s1.json").write_text(json.dumps({"worst_drawdown_tested_pct": worst}))
    return cfg


def close_on(ticker: str, day: str) -> float:
    return float(DATA[ticker].loc[pd.Timestamp(day), "close"])


def trade(root: Path, comp: str, ticker: str, loss_pct: float, qty: int = 100, cid: str = "t1",
          d0: str = D0, d1: str = D1, kind: str = "exit") -> None:
    """A closed trade that loses loss_pct % of the capital (gross). It enters at the real synthetic close of d0."""
    p0 = close_on(ticker, d0)
    p1 = p0 - loss_pct * CAPITAL / 100 / qty
    jr.append_fill(root, session_date=d0, signal_date=d0, component=comp, ticker=ticker, side="buy", qty=qty,
                   fill_price=p0, ref_price=p0, client_order_id=f"{cid}-in", kind="entry")
    jr.append_fill(root, session_date=d1, signal_date=d1, component=comp, ticker=ticker, side="sell", qty=qty,
                   fill_price=p1, ref_price=p1, client_order_id=f"{cid}-out", kind=kind)


def evaluate(cfg: dict, root: Path, **kw) -> dict:
    kw.setdefault("backtest_stop_share", lambda sid: 20.0)
    kw.setdefault("unclear_by_component", {})
    out = kl.evaluate_states(cfg, root, TODAY, **kw)
    return {i["component"]: i for i in out}


# ---------------------------------------------------------------------------------------- thresholds
def test_threshold_is_multiple_times_worst_tested_drawdown(tmp_path: Path) -> None:
    cfg = world(tmp_path, worst=8.0)
    line = kl.kill_line("s1", cfg, tmp_path)
    assert (line.worst_tested_pct, line.multiple, line.threshold_pct) == (8.0, 1.5, 12.0)   # 1.5 x 8 by hand


def test_missing_montecarlo_file_gives_a_clear_error(tmp_path: Path) -> None:
    cfg = world(tmp_path, worst=None)
    with pytest.raises(kl.KillError, match="run prompt 12.5 for this strategy"):
        kl.kill_line("s1", cfg, tmp_path)


def test_unusable_montecarlo_file_gives_a_clear_error(tmp_path: Path) -> None:
    cfg = world(tmp_path, worst=0.0)
    with pytest.raises(kl.KillError, match="threshold cannot be derived"):
        kl.kill_line("s1", cfg, tmp_path)
    (tmp_path / "reports" / "montecarlo_s1.json").write_text("{}")
    with pytest.raises(kl.KillError, match="12.5"):
        kl.kill_line("s1", cfg, tmp_path)


def test_core_threshold_is_a_different_criterion(tmp_path: Path) -> None:
    cfg = world(tmp_path)
    assert kl.core_attention_threshold(cfg) == pytest.approx(0.6 * cfg["risk"]["pause_drawdown_pct"])
    text = kl.write_thresholds(cfg, tmp_path, {"s1": kl.kill_line("s1", cfg, tmp_path)}).read_text(encoding="utf-8")
    assert "| s1 | 4.00 | 1.5 | 6.00 |" in text and "Core (different criterion)" in text


# ---------------------------------------------------------------------------------------- real curve
def test_curve_drawdowns_by_hand() -> None:
    assert kl.curve_drawdowns(pd.Series([1.0, 3.0, 2.0, 0.5])) == (2.5, 2.5)     # peak 3, now 0.5
    assert kl.curve_drawdowns(pd.Series([-1.0, -2.0, -1.5])) == (1.5, 2.0)       # the curve starts from zero
    assert kl.curve_drawdowns(pd.Series(dtype=float)) == (0.0, 0.0)


def test_live_curve_closed_and_open_positions(tmp_path: Path) -> None:
    cfg = world(tmp_path)
    trade(tmp_path, "s1", "U1", 1.0)                                            # closed: -1000 = 1 %
    jr.append_fill(tmp_path, session_date="2003-03-12", signal_date="2003-03-11", component="s1", ticker="U1",
                   side="buy", qty=10, fill_price=50.0, ref_price=50.0, client_order_id="open-in", kind="entry")
    curve = kl.live_curve("s1", cfg, tmp_path, TODAY)
    assert curve[pd.Timestamp(D0)] == pytest.approx(0.0, abs=1e-4)               # entered at the close of the day
    assert curve[pd.Timestamp(D1)] == pytest.approx(-1.0)                        # -1000 / 100000
    close = float(DATA["U1"].loc[pd.Timestamp("2003-03-20"), "close"])
    assert curve[pd.Timestamp("2003-03-20")] == pytest.approx(100 * (-1000 + 10 * (close - 50.0)) / CAPITAL)


def test_live_curve_without_trades_is_empty(tmp_path: Path) -> None:
    assert kl.live_curve("s1", world(tmp_path), tmp_path).empty


# ---------------------------------------------------------------------------------------- states
def test_active_to_observation_at_the_watch_line(tmp_path: Path) -> None:
    cfg = world(tmp_path, "active")            # threshold 6 %, watch line 3.6 %
    trade(tmp_path, "s1", "U1", 4.0)   # -4000 = 4 %
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert s1["drawdown_pct"] == pytest.approx(4.0) and s1["threshold_pct"] == pytest.approx(6.0)
    assert (s1["proposed_state"], s1["suspend"]) == ("observation", False)
    assert s1["reasons"]["threshold"] is False


def test_threshold_reason_sends_to_review_and_suspends(tmp_path: Path) -> None:
    cfg = world(tmp_path, "observation")
    trade(tmp_path, "s1", "U1", 7.0)   # -7000 = 7 % >= 6 %
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert s1["reasons"]["threshold"] is True and s1["proposed_state"] == "review" and s1["suspend"] is True
    assert s1["distance_pct"] == pytest.approx(-1.0)


def test_active_over_threshold_goes_straight_to_review(tmp_path: Path) -> None:
    cfg = world(tmp_path, "active")
    trade(tmp_path, "s1", "U1", 7.0)
    assert evaluate(cfg, tmp_path)["s1"]["proposed_state"] == "review"


def test_review_with_active_reason_proposes_out_only_for_your_decision(tmp_path: Path) -> None:
    cfg = world(tmp_path, "review")
    trade(tmp_path, "s1", "U1", 7.0)
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert (s1["proposed_state"], s1["needs_decision"]) == ("out", True)


def test_review_without_reason_stays_in_review(tmp_path: Path) -> None:
    cfg = world(tmp_path, "review")
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert (s1["proposed_state"], s1["needs_decision"], s1["suspend"]) == ("review", False, True)


def fill_history(root: Path, sessions: int, reason_on: int | None = None) -> None:
    days = [d for d in pd.bdate_range("2003-03-03", "2003-03-28")][:sessions]
    for i, d in enumerate(days):
        kl.record_states(root, str(d.date()), [("s1", "observation", ["anomalous"] if i == reason_on else [])])


def test_observation_to_active_needs_quiet_sessions_and_your_decision(tmp_path: Path) -> None:
    cfg = world(tmp_path, "observation")
    fill_history(tmp_path, 20)                                                 # 20 quiet weekdays, today makes 21
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert (s1["proposed_state"], s1["needs_decision"]) == ("active", True)


def test_observation_to_active_not_computable_with_a_short_history(tmp_path: Path) -> None:
    cfg = world(tmp_path, "observation")
    fill_history(tmp_path, 5)
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert s1["proposed_state"] == "observation" and any("not computable" in r for r in s1["rules"])


def test_observation_stays_if_a_reason_was_active_in_the_period(tmp_path: Path) -> None:
    cfg = world(tmp_path, "observation")
    fill_history(tmp_path, 20, reason_on=10)
    assert evaluate(cfg, tmp_path)["s1"]["proposed_state"] == "observation"


def test_observation_stays_if_the_history_misses_a_session(tmp_path: Path) -> None:
    cfg = world(tmp_path, "observation")
    days = [d for d in pd.bdate_range("2003-03-03", "2003-03-28") if str(d.date()) != "2003-03-14"]
    for d in days:
        kl.record_states(tmp_path, str(d.date()), [("s1", "observation", [])])
    assert kl.quiet_sessions(tmp_path, "s1", 19) is None
    assert evaluate(cfg, tmp_path)["s1"]["proposed_state"] == "observation"


def test_states_history_is_append_only_one_row_per_day(tmp_path: Path) -> None:
    kl.record_states(tmp_path, "2003-03-03", [("s1", "active", [])])
    before = kl.states_path(tmp_path).read_bytes()
    assert kl.record_states(tmp_path, "2003-03-03", [("s1", "active", ["threshold"])]) == 0
    assert kl.record_states(tmp_path, "2003-03-04", [("s1", "active", [])]) == 1
    assert kl.states_path(tmp_path).read_bytes().startswith(before)


# ---------------------------------------------------------------------------------------- the three reasons
def test_reselection_reason_with_and_without_the_file(tmp_path: Path) -> None:
    cfg = world(tmp_path, "observation")
    assert evaluate(cfg, tmp_path)["s1"]["reasons"]["reselection"] == kl.NA          # no file: not available
    f = tmp_path / "reports" / "reselect_status.json"
    f.write_text(json.dumps({"s1": {"still_selected": False, "consecutive_excluded_quarters": 1}}))
    assert evaluate(cfg, tmp_path)["s1"]["reasons"]["reselection"] is False
    f.write_text(json.dumps({"satellites": {"s1": {"still_selected": False, "consecutive_excluded_quarters": 2}}}))
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert s1["reasons"]["reselection"] is True and s1["proposed_state"] == "review"
    f.write_text(json.dumps({"other": {"consecutive_excluded_quarters": 5}}))
    assert evaluate(cfg, tmp_path)["s1"]["reasons"]["reselection"] == kl.NA          # satellite not in the file


def stops(root: Path, n_stop: int, total: int = 10) -> None:
    for i in range(total):
        d0 = str(pd.bdate_range("2003-02-03", periods=40)[2 * i].date())
        d1 = str(pd.bdate_range("2003-02-03", periods=40)[2 * i + 1].date())
        trade(root, "s1", "U1", 0.001, qty=1, cid=f"x{i}", d0=d0, d1=d1, kind="stop" if i < n_stop else "exit")


def test_anomalous_reason_from_too_many_stops(tmp_path: Path) -> None:
    cfg = world(tmp_path, "active")
    stops(tmp_path, n_stop=8)                          # 80 % stops against 20 % + 30 points allowed
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert s1["reasons"]["anomalous"] is True and s1["proposed_state"] == "observation"


def test_stops_within_the_allowance_are_not_anomalous(tmp_path: Path) -> None:
    cfg = world(tmp_path, "active")
    stops(tmp_path, n_stop=4)                          # 40 % <= 50 %
    assert evaluate(cfg, tmp_path)["s1"]["reasons"]["anomalous"] is False


def test_too_few_trades_do_not_evaluate_the_stop_share(tmp_path: Path) -> None:
    cfg = world(tmp_path, "active")
    stops(tmp_path, n_stop=3, total=3)
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert s1["reasons"]["anomalous"] is False and any("fewer than 10 closed trades" in n for n in s1["notes"])
    assert evaluate(cfg, tmp_path, unclear_by_component=None)["s1"]["reasons"]["anomalous"] == kl.NA   # nothing evaluable


def test_anomalous_reason_from_unclear_rules_cases(tmp_path: Path) -> None:
    cfg = world(tmp_path, "active")
    s1 = evaluate(cfg, tmp_path, unclear_by_component={"s1": 2})["s1"]
    assert s1["reasons"]["anomalous"] is True and s1["proposed_state"] == "observation"
    assert evaluate(cfg, tmp_path, unclear_by_component=None)["s1"]["reasons"]["anomalous"] == kl.NA


def test_missing_montecarlo_file_is_reported_not_hidden(tmp_path: Path) -> None:
    cfg = world(tmp_path, "active", worst=None)
    s1 = evaluate(cfg, tmp_path)["s1"]
    assert s1["reasons"]["threshold"] == kl.NA and any("12.5" in n for n in s1["notes"])
    assert s1["proposed_state"] == "active"


# ---------------------------------------------------------------------------------------- the core
def test_core_only_receives_a_warning_never_a_state(tmp_path: Path) -> None:
    cfg = world(tmp_path)                                  # attention line = 0.6 x 15 = 9 %
    trade(tmp_path, "core", "ENG", 15.0, qty=1000, cid="c1")   # -15000 = 15 %
    core = evaluate(cfg, tmp_path)["core"]
    assert core["proposed_state"] == core["state"] == "active"
    assert core["needs_decision"] is True and kl.CORE_WARNING in core["warning"]
    assert "suspend" not in core


def test_core_below_the_attention_line_has_no_warning(tmp_path: Path) -> None:
    cfg = world(tmp_path)
    trade(tmp_path, "core", "ENG", 5.0, qty=1000, cid="c1")   # -5 %
    core = evaluate(cfg, tmp_path)["core"]
    assert core["warning"] is None and core["needs_decision"] is False


# ---------------------------------------------------------------------------------------- suspension
def test_suspended_satellite_opens_nothing_but_can_exit(tmp_path: Path) -> None:
    cfg = world(tmp_path)
    data = data_until(pd.Timestamp(AS_OF))
    free = compute_target_weights(AS_OF, data, st.empty_state(), EQUITY_STATE, cfg, ALWAYS_ON)
    assert free.approved["sleeves"]["s1"]["U1"] > 0                           # without suspension it would enter
    state = st.empty_state()
    st.suspend_component(state, "s1")
    blocked = compute_target_weights(AS_OF, data, state, EQUITY_STATE, cfg, ALWAYS_ON)
    assert blocked.approved["sleeves"]["s1"]["U1"] == 0.0 and any("reductions only" in m for m in blocked.messages)
    # it holds a small position: the target is capped to what it holds (no increase) ...
    price = float(data["U1"]["close"].iloc[-1])
    held_shares = 5
    state["positions"] = [{"component": "s1", "ticker": "U1", "shares": held_shares, "status": "open"}]
    kept = compute_target_weights(AS_OF, data, state, EQUITY_STATE, cfg, ALWAYS_ON)
    assert kept.approved["sleeves"]["s1"]["U1"] == pytest.approx(held_shares * price / 100_000.0, rel=1e-6)
    # ... and the regular exit by signal is untouched
    off = compute_target_weights(AS_OF, data, state, EQUITY_STATE, cfg,
                                 {"dip_buy": lambda df, p: pd.DataFrame({"signal": 0.0}, index=df.index)})
    assert off.approved["sleeves"]["s1"]["U1"] == 0.0


def test_suspension_does_not_touch_the_other_components(tmp_path: Path) -> None:
    cfg = world(tmp_path)
    data = data_until(pd.Timestamp(AS_OF))
    free = compute_target_weights(AS_OF, data, st.empty_state(), EQUITY_STATE, cfg, ALWAYS_ON)
    state = st.empty_state()
    st.suspend_component(state, "s1")
    blocked = compute_target_weights(AS_OF, data, state, EQUITY_STATE, cfg, ALWAYS_ON)
    assert blocked.approved["core"] == free.approved["core"]


def test_state_suspend_helpers_and_validation(tmp_path: Path) -> None:
    state = st.empty_state()
    assert st.suspended_components(state) == [] and st.suspend_component(state, "s1") is True
    assert st.suspend_component(state, "s1") is False and st.suspended_components(state) == ["s1"]
    st.validate_state(state)
    state["suspended_components"] = "s1"
    with pytest.raises(st.StateError):
        st.validate_state(state)
    old = st.empty_state()
    old.pop("suspended_components")                    # a state file written before 17.1 is still valid
    assert st.validate_state(old) and st.suspended_components(old) == []


def test_no_automatic_function_removes_a_suspension() -> None:
    names = [n for n in dir(st) + dir(kl) + dir(rn) if "unsuspend" in n.lower() or "remove_susp" in n.lower()
             or "resume_component" in n.lower()]
    assert names == []


def write_states(root: Path, proposed: str) -> None:
    (root / "reports").mkdir(exist_ok=True)
    (root / "reports" / "states.json").write_text(json.dumps({"date": "2002-09-09", "components": [
        {"component": "s1", "kind": "satellite", "proposed_state": proposed, "rules": ["synthetic rule"]},
        {"component": "core", "kind": "core", "proposed_state": "review", "rules": []}]}))


def test_evening_cycle_suspends_and_emits_critical(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    write_states(tmp_path, "review")
    result = evening(cfg, broker, tmp_path, now)
    assert (result.code, result.status) == (0, "done")
    saved = st.load_state(state_file(tmp_path))
    assert saved["suspended_components"] == ["s1"]                 # the core is never suspended
    assert not any(o["ticker"] == "U1" and o["side"] == "buy" for o in broker.orders.values())
    crit = [e for e in read_events(tmp_path) if e["code"] == "EVE_SUSPEND"]
    assert len(crit) == 1 and crit[0]["level"] == "CRITICAL" and "s1" in crit[0]["message"]


def test_suspension_stays_when_the_proposal_improves(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    write_states(tmp_path, "review")
    evening(cfg, broker, tmp_path, now)
    write_states(tmp_path, "active")
    evening(cfg, broker, tmp_path, now, force=True)
    assert st.load_state(state_file(tmp_path))["suspended_components"] == ["s1"]


def test_without_proposal_nothing_is_suspended(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    evening(cfg, broker, tmp_path, now)
    assert st.suspended_components(st.load_state(state_file(tmp_path))) == []
    assert any(o["ticker"] == "U1" and o["side"] == "buy" for o in broker.orders.values())


def test_dry_run_does_not_write_the_suspension(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    write_states(tmp_path, "review")
    before = state_file(tmp_path).read_bytes()
    evening(cfg, broker, tmp_path, now, dry_run=True)
    assert state_file(tmp_path).read_bytes() == before


def test_damaged_states_file_does_not_block_the_cycle(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "states.json").write_text("{not json")
    assert evening(cfg, broker, tmp_path, now).code == 0


# ---------------------------------------------------------------------------------------- script
def script_root(tmp_path: Path, state: str = "observation") -> tuple[Path, dict]:
    import yaml
    cfg = world(tmp_path, state)
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "config" / "settings.yaml").write_text(yaml.safe_dump(cfg["settings"]), encoding="utf-8")
    (tmp_path / "config" / "strategies.yaml").write_text(yaml.safe_dump(cfg["strategies"]), encoding="utf-8")
    (tmp_path / "config" / "risk.yaml").write_text(yaml.safe_dump(cfg["risk"]), encoding="utf-8")
    return tmp_path, cfg


def test_script_writes_reports_and_never_touches_strategies(tmp_path: Path) -> None:
    import evaluate_states as script
    root, cfg = script_root(tmp_path)
    trade(root, "s1", "U1", 7.0)
    digest = hashlib.sha256((root / "config" / "strategies.yaml").read_bytes()).hexdigest()
    assert script.main([], root=root, now=ny(TODAY, 18, 0), backtest_stop_share=lambda s: 20.0,
                       unclear_by_component={}) == 0
    assert hashlib.sha256((root / "config" / "strategies.yaml").read_bytes()).hexdigest() == digest
    data = json.loads((root / "reports" / "states.json").read_text(encoding="utf-8"))
    s1 = next(c for c in data["components"] if c["component"] == "s1")
    assert s1["proposed_state"] == "review" and data["date"] == TODAY
    html = (root / "reports" / "states.html").read_text(encoding="utf-8")
    assert "proposed state" in html and "<script" not in html
    assert "| s1 | 4.00 | 1.5 | 6.00 |" in (root / "docs" / "thresholds.md").read_text(encoding="utf-8")
    warn = [e for e in read_events(root) if e["code"] == "STATE_CHANGE_PROPOSED"]
    assert len(warn) == 1 and warn[0]["level"] == "WARNING"
    assert kl.proposed_suspensions(root)[0][0] == "s1"


def test_script_if_due_only_after_the_morning_check_and_once(tmp_path: Path) -> None:
    import evaluate_states as script
    root, cfg = script_root(tmp_path)
    kw = dict(root=root, now=ny("2002-09-11", 18, 0), backtest_stop_share=lambda s: 20.0, unclear_by_component={})
    st.save_state(st.empty_state(), root / cfg["settings"]["execution"]["state_path"])
    assert script.main(["--if-due"], **kw) == 0 and not (root / "reports" / "states.json").exists()
    state = st.empty_state()
    state["last_morning_check"] = "2002-09-11"
    st.save_state(state, root / cfg["settings"]["execution"]["state_path"])
    assert script.main(["--if-due"], **kw) == 0 and (root / "reports" / "states.json").exists()
    stamp = (root / "reports" / "states.json").stat().st_mtime_ns
    assert script.main(["--if-due"], **kw) == 0 and (root / "reports" / "states.json").stat().st_mtime_ns == stamp


def test_weekly_report_distance_from_the_threshold(tmp_path: Path) -> None:
    from tsystem.monitoring import weekly
    cfg = world(tmp_path)
    assert weekly.kill_line_distances(cfg, tmp_path) == weekly.NA                  # no evaluation yet
    (tmp_path / "reports").mkdir(exist_ok=True)
    (tmp_path / "reports" / "states.json").write_text(json.dumps({"date": TODAY, "components": [
        {"component": "s1", "kind": "satellite", "distance_pct": 2.0, "dd_over_threshold_pct": 66.7}]}))
    assert "2.00 points left" in weekly.kill_line_distances(cfg, tmp_path)["s1"]
