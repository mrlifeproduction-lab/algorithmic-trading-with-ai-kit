"""Tests of bench and rotation (prompt 17.2).

All prices, strategies, ledger events and states are SYNTHETIC and declared as such (backtest/synthetic.py,
the same planted edges of tests/test_satellite_search.py):
- U1: useful sleeve that STAYS in the account; U2: same events as U1 (CORRELATED with it);
- RW: no edge: the sleeve that LEAVES (and the USELESS candidate on the same ticker, which is allowed because the
  leaving sleeve gives its ticker back); V2: useful and independent (the GOOD candidate).
Temporary folders: the real config, state, docs and the lock window are never touched.
"""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import test_satellite_search as tss  # noqa: E402
from test_integration import ALWAYS_ON  # noqa: E402
from test_pipeline_consistency import DATA, EQUITY_STATE, FIRST as P_FIRST, build_cfg  # noqa: E402
from tsystem.backtest import acceptance  # noqa: E402
from tsystem.backtest import satellite_search as ss  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.data import lock_ledger  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import save_processed  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.pipeline import compute_target_weights  # noqa: E402
from tsystem.learning import bench  # noqa: E402

PRICES = tss.PRICES
NOW = datetime(2003, 6, 2, 16, 0, tzinfo=timezone.utc)
SELECTION_END = 1400


def event(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """SYNTHETIC: the series is recognised from the prices (so the card needs no special parameter)."""
    for ticker, series in (("U1", tss.S_U1), ("U2", tss.S_U2), ("V1", tss.S_V1), ("V2", tss.S_V2), ("RW", tss.S_RW)):
        first = PRICES[ticker]["close"].get(df.index[0])
        if first is not None and abs(first - df["close"].iloc[0]) < 1e-6 * abs(first):    # the CSV round trip rounds
            s = series.reindex(df.index).fillna(0)
            return pd.DataFrame({"signal": s.rolling(5, min_periods=1).max()}, index=df.index)
    raise KeyError("unknown synthetic series")


FUNCTIONS = {"dip_buy": event}


def sleeve(ident: str, ticker: str, enabled: bool = False, state: str = "candidate", bench_flag: bool = True) -> dict:
    return {"id": ident, "type": "dip_buy", "tickers": [ticker],
            "params": {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10},
            "stop_pct": 5, "enabled": enabled, "state": state, "bench": bench_flag}


def strategies_text(specs: list[dict]) -> str:
    lines = ["core:", "  engine: null", "  safe: null", "  state: candidate", "sleeves:"]
    for s in specs:
        params = ", ".join(f"{k}: {v}" for k, v in s["params"].items())
        lines += [f"  - id: {s['id']}", f"    type: {s['type']}", f"    tickers: [{', '.join(s['tickers'])}]",
                  f"    params: {{{params}}}", f"    stop_pct: {s['stop_pct']}",
                  f"    enabled: {str(s['enabled']).lower()}", f"    state: {s['state']}",
                  f"    bench: {str(s['bench']).lower()}"]
    return "\n".join(lines) + "\n"


def specs(out_state: str = "review", bench_ids: tuple[str, ...] = ("good", "corr", "useless", "taken")) -> list[dict]:
    everything = {"good": sleeve("good", "V2"), "corr": sleeve("corr", "U2"), "useless": sleeve("useless", "RW"),
                  "taken": sleeve("taken", "U1")}
    return ([sleeve("stay", "U1", True, "active", False), sleeve("old", "RW", out_state != "out", out_state, False)]
            + [everything[i] for i in bench_ids])


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    for rel in acceptance.FINGERPRINTED_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"passed": True, "fingerprints": acceptance.fingerprints(tmp_path)}), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    shutil.copytree(ROOT / "config", tmp_path / "config")
    return tmp_path


def make_cfg(spec_list: list[dict], selection_end: int = SELECTION_END) -> dict:
    c = copy.deepcopy(load_config(ROOT))
    first = tss.U1.index[tss.FIRST]
    c["settings"]["windows"].update(selection_start=str(first.date()), selection_end=str(tss.U1.index[selection_end].date()),
                                    lock_start=str(tss.U1.index[selection_end + 1].date()))
    c["settings"]["universe"]["sleeve_tickers"] = ["U1", "U2", "V1", "V2", "RW"]
    c["settings"]["lock"]["ledger_path"] = "state/lock_ledger.json"
    c["settings"]["allocation"]["max_sleeves"] = 3
    c["strategies"] = yaml.safe_load(strategies_text(spec_list))
    return c


@pytest.fixture()
def cfg() -> dict:
    return make_cfg(specs())


def cut(selection_end: int = SELECTION_END) -> dict[str, pd.DataFrame]:
    end = tss.U1.index[selection_end]
    return {t: df.loc[:end] for t, df in PRICES.items()}


def propose(cfg: dict, root: Path, out_id: str = "old", **kw) -> bench.RotationReport:
    kw.setdefault("data", cut())
    kw.setdefault("signal_functions", FUNCTIONS)
    return bench.propose_replacement(cfg, out_id, root=root, **kw)


def by_card(rep: bench.RotationReport) -> dict[str, dict]:
    return {c["card"]: c for c in rep.candidates}


def codes(row: dict) -> dict[str, bool | None]:
    return {c["code"]: c["passed"] for c in row["checks"]}


# ---------------------------------------------------------------- the proposal

def test_good_candidate_is_proposed_the_others_are_excluded_with_a_reason(cfg, root):
    rep = propose(cfg, root)
    cards = by_card(rep)
    assert rep.proposed == "good@V2"
    assert codes(cards["good@V2"]) == {"a": True, "b": True, "c": True, "d": True, "e": True}
    # one sleeve per ticker (check a): «taken» uses U1, which the sleeve «stay» already uses
    assert codes(cards["taken@U1"])["a"] is False
    # correlated with the sleeve that stays (check b)
    assert codes(cards["corr@U2"])["b"] is False and "correlation" in [k for k in cards["corr@U2"]["checks"] if k["code"] == "b"][0]["reason"]
    # no edge: it cannot be eligible
    assert cards["useless@RW"]["eligible"] is False
    # every candidate shows ALL five checks, each with an outcome (passed / failed / not run) and a reason
    for row in rep.candidates:
        assert [k["code"] for k in row["checks"]] == list(bench.CHECKS)
        assert all(k["reason"] for k in row["checks"])
    assert rep.lock_reads == 0


def test_expensive_checks_are_not_run_after_a_failure_and_say_why(cfg, root):
    row = by_card(propose(cfg, root))["taken@U1"]
    got = {k["code"]: k for k in row["checks"]}
    assert got["a"]["passed"] is False
    assert [got[c]["passed"] for c in "bcd"] == [None, None, None] and got["b"]["reason"].startswith("not run")
    assert got["e"]["passed"] is True                   # the cheap check always runs


def test_state_is_reported_per_satellite_not_per_pair(cfg, root):
    rep = propose(cfg, root)
    grouped = rep.by_strategy()
    assert set(grouped) == {"good", "corr", "useless", "taken"} and all(len(v) == 1 for v in grouped.values())
    text = bench.report_markdown(rep)
    assert "## Satellite good: eligible" in text and "## Satellite taken: not eligible" in text


def test_no_replacement_when_nobody_satisfies_the_rules(root):
    c = make_cfg(specs(bench_ids=("corr", "useless", "taken")))
    rep = propose(c, root)
    assert rep.proposed is None and any("No replacement" in n and "cash" in n for n in rep.notes)
    assert "no replacement" in bench.report_markdown(rep)


def test_empty_bench_is_no_replacement(root):
    c = make_cfg(specs(bench_ids=()))
    rep = propose(c, root)
    assert rep.proposed is None and rep.candidates == [] and "bench is empty" in rep.notes[0]


def test_leaving_sleeve_out_compares_with_the_account_without_it(root):
    c = make_cfg(specs(out_state="out"))
    rep = propose(c, root)
    assert rep.out_state == "out" and rep.proposed == "good@V2"
    reason = [k for k in by_card(rep)["good@V2"]["checks"] if k["code"] == "c"][0]["reason"]
    assert "without the leaving sleeve" in reason


def test_only_a_sleeve_in_review_or_out_can_be_replaced(cfg, root):
    with pytest.raises(bench.BenchError, match="only a sleeve in review or out"):
        propose(cfg, root, out_id="stay")
    with pytest.raises(bench.BenchError, match="not found"):
        propose(cfg, root, out_id="nobody")


def test_burned_or_already_read_candidates_are_excluded(cfg, root):
    lock_ledger._append(cfg, root, {"type": "refusal", "decision_id": "sleeve:good@V2", "reason": "burned", "burned": True})
    row = by_card(propose(cfg, root))["good@V2"]
    assert codes(row)["e"] is False and "BURNED" in [k for k in row["checks"] if k["code"] == "e"][0]["reason"]
    assert row["eligible"] is False


def test_a_candidate_whose_window_was_already_read_is_excluded(cfg, root):
    lock_ledger._append(cfg, root, {"type": "request", "decision_id": "sleeve:good@V2", "params_fingerprint": "x",
                                    "purpose": "synthetic", "criterion": "synthetic", "criterion_file": "x",
                                    "criterion_sha256": "x", "token_sha256": "t1"})
    rep = propose(cfg, root)
    assert rep.proposed is None
    assert "already read" in [k for k in by_card(rep)["good@V2"]["checks"] if k["code"] == "e"][0]["reason"]


def test_a_suspended_candidate_is_excluded(cfg, root):
    state = st.empty_state()
    st.suspend_component(state, "good")
    st.save_state(state, root / cfg["settings"]["execution"]["state_path"])
    rep = propose(cfg, root)
    assert rep.proposed is None and "suspended" in [k for k in by_card(rep)["good@V2"]["checks"] if k["code"] == "e"][0]["reason"]


def test_a_card_without_rules_for_its_type_fails_with_a_clear_message(cfg, root):
    def broken(df, p):                                    # SYNTHETIC: no rules exist for the candidate's prices
        if abs(PRICES["V2"]["close"].get(df.index[0], -1.0) - df["close"].iloc[0]) < 1e-6:
            raise KeyError("no rules for this card")
        return event(df, p)
    rep = propose(cfg, root, signal_functions={"dip_buy": broken})
    row = by_card(rep)["good@V2"]
    assert row["eligible"] is False
    assert "the card cannot be built" in [k for k in row["checks"] if k["code"] == "b"][0]["reason"]


def test_missing_prices_of_a_candidate_do_not_crash(cfg, root):
    data = cut()
    data.pop("V2")
    row = by_card(propose(cfg, root, data=data))["good@V2"]
    assert row["eligible"] is False and "missing" in [k for k in row["checks"] if k["code"] == "b"][0]["reason"]


def test_missing_prices_of_the_account_stop_the_proposal(cfg, root):
    data = cut()
    data.pop("U1")
    with pytest.raises(bench.BenchError, match="Prices of U1"):
        propose(cfg, root, data=data)


def test_every_attempt_is_logged_as_a_trial(cfg, root):
    propose(cfg, root)
    rows = pd.read_csv(root / "docs" / "experiments.csv")
    assert rows["idea"].str.endswith(":rotation").sum() == 4          # one row per candidate
    assert rows["idea"].str.endswith(":funnel").sum() >= 1            # the funnel logs its own trials


def test_proposal_changes_nothing_and_never_reads_the_lock_window(cfg, root, monkeypatch):
    import tsystem.data.store as store

    def forbidden(*_a, **_k):
        raise AssertionError("propose_replacement must never read the lock window")
    monkeypatch.setattr(store, "load_lock", forbidden)
    (root / "config" / "strategies.yaml").write_text(strategies_text(specs()), encoding="utf-8")

    def snapshot() -> dict[str, str]:
        return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for folder in ("config", "state") for p in sorted((root / folder).rglob("*")) if p.is_file()}
    before = snapshot()
    propose(cfg, root)
    assert snapshot() == before
    assert lock_summary(cfg, root)["reads"] == 0


def test_without_acceptance_the_proposal_is_refused(cfg, tmp_path):
    from tsystem.backtest.acceptance import BacktesterNotValidated
    with pytest.raises(BacktesterNotValidated):
        propose(cfg, tmp_path)


def test_report_files(cfg, root):
    rep = propose(cfg, root)
    paths = bench.save_report(rep, root)
    assert [p.name for p in paths] == ["rotation_old.md", "rotation_old.html", "rotation_old.json"]
    html = paths[1].read_text(encoding="utf-8")
    assert "Rotation proposal for old" in html and "<script" not in html and "good@V2" in html
    assert json.loads(paths[2].read_text(encoding="utf-8"))["proposed"] == "good@V2"
    assert bench.load_saved_report("old", root)["out_id"] == "old"


# ---------------------------------------------------------------- gradual entry (state and pipeline)

def ramp_cfg_and_dates():
    c = build_cfg()
    dates = list(DATA["U1"].index)
    start = dates[P_FIRST + 10]
    return c, start, dates


def requested(c: dict, state: dict, day: pd.Timestamp) -> float:
    return compute_target_weights(day, DATA, state, EQUITY_STATE, c, ALWAYS_ON).requested["sleeves"]["s1"]["U1"]


def test_empty_state_has_no_ramp_and_old_files_are_still_valid():
    assert st.empty_state()["ramp"] == {}
    old = st.empty_state()
    old.pop("ramp")
    assert st.validate_state(old) and st.ramp_factor(old.get("ramp", {}).get("s1"), [], pd.Timestamp("2003-01-01")) == 1.0


def test_set_ramp_can_only_reduce_and_is_validated():
    state = st.empty_state()
    st.set_ramp(state, "s1", 0.5, "2003-03-03", 10)
    assert st.validate_state(state)["ramp"]["s1"] == {"factor": 0.5, "start_date": "2003-03-03", "sessions": 10}
    for factor in (1.5, 0, -0.2):
        with pytest.raises(st.StateError, match="only reduce"):
            st.set_ramp(state, "s1", factor, "2003-03-03", 10)
    with pytest.raises(st.StateError):
        st.set_ramp(state, "s1", 0.5, "2003-03-03", 0)
    state["ramp"] = {"s1": {"factor": 1.2, "start_date": "2003-03-03", "sessions": 3}}
    with pytest.raises(st.StateError, match="Gradual entry"):
        st.validate_state(state)
    state["ramp"] = {"s1": {"factor": 0.5, "start_date": "not a date", "sessions": 3}}
    with pytest.raises(st.StateError, match="Gradual entry"):
        st.validate_state(state)


def test_gradual_entry_reduces_the_weights_for_the_written_sessions_and_then_stops():
    c, start, dates = ramp_cfg_and_dates()
    state = st.empty_state()
    st.set_ramp(state, "s1", 0.5, str(start.date()), 3)
    window = dates[P_FIRST + 10:P_FIRST + 16]
    free = [requested(c, st.empty_state(), d) for d in window]
    ramped = [requested(c, state, d) for d in window]
    assert max(free) > 0
    # the start day and the first 3 sessions after it are reduced (each day against its own full size);
    # from the fourth session on the full size is back
    assert ramped[:4] == pytest.approx([f * 0.5 for f in free[:4]])
    assert ramped[4:] == pytest.approx(free[4:])


def test_gradual_entry_is_idempotent_and_writes_nothing_in_the_state():
    c, start, dates = ramp_cfg_and_dates()
    state = st.empty_state()
    st.set_ramp(state, "s1", 0.5, str(start.date()), 3)
    before = json.dumps(state, sort_keys=True)
    day = dates[P_FIRST + 13]                                    # the last session of the ramp
    first = requested(c, state, day)
    again = [requested(c, state, day) for _ in range(3)]         # the same day, run again and again
    assert again == [first] * 3
    assert json.dumps(state, sort_keys=True) == before           # the pipeline stays PURE: no write of any kind


def test_the_ramp_never_increases_the_size_and_touches_only_its_sleeve():
    c, start, dates = ramp_cfg_and_dates()
    day = dates[P_FIRST + 11]
    free = compute_target_weights(day, DATA, st.empty_state(), EQUITY_STATE, c, ALWAYS_ON)
    state = st.empty_state()
    st.set_ramp(state, "s1", 0.5, str(start.date()), 3)
    ramped = compute_target_weights(day, DATA, state, EQUITY_STATE, c, ALWAYS_ON)
    assert ramped.approved["sleeves"]["s1"]["U1"] <= free.approved["sleeves"]["s1"]["U1"]
    assert ramped.approved["core"] == free.approved["core"]
    assert any("gradual entry" in m for m in ramped.messages)
    # a ramp for a component that is not in the account changes nothing
    other = st.empty_state()
    st.set_ramp(other, "someone_else", 0.5, str(start.date()), 3)
    assert compute_target_weights(day, DATA, other, EQUITY_STATE, c, ALWAYS_ON).approved == free.approved


# ---------------------------------------------------------------- scripts and the replacement itself

def make_script_root(root: Path, out_state: str = "review", bench_ids: tuple[str, ...] = ("good", "corr", "taken"),
                     min_trades_lock: int | None = None) -> dict:
    spec_list = specs(out_state, bench_ids)
    c = make_cfg(spec_list)
    if min_trades_lock is not None:
        c["settings"]["selection"]["min_trades_lock"] = min_trades_lock
    (root / "config" / "settings.yaml").write_text(yaml.safe_dump(c["settings"]), encoding="utf-8")
    (root / "config" / "risk.yaml").write_text(yaml.safe_dump(c["risk"]), encoding="utf-8")
    (root / "config" / "strategies.yaml").write_text(strategies_text(spec_list), encoding="utf-8")
    save_processed(PRICES["V2"].rename_axis("date"), "V2", root=root)
    return c


def run_apply(root: Path, step: str, card: str = "good@V2", confirm: str = "", out: str = "old") -> int:
    import apply_rotation
    argv = ["--out", out, "--in", card, "--step", step] + (["--confirm", confirm] if confirm else [])
    return apply_rotation.main(argv, root=root, now=NOW, data=cut(), signal_functions=FUNCTIONS)


READ = bench.CONFIRM_READ.format(card="good@V2")
APPLY = bench.CONFIRM_APPLY.format(out="old", card="good@V2")


def test_propose_script_writes_the_reports_and_exits_zero(root, capsys):
    import propose_rotation
    make_script_root(root)
    code = propose_rotation.main(["--out", "old"], root=root, data=cut(), signal_functions=FUNCTIONS)
    assert code == 0
    out = capsys.readouterr().out
    assert "good@V2" in out and "the lock window was NOT read" in out
    assert (root / "reports" / "rotation_old.html").exists() and (root / "reports" / "rotation_old.md").exists()


def test_propose_script_with_a_sleeve_that_is_not_leaving_exits_one(root, capsys):
    import propose_rotation
    make_script_root(root)
    assert propose_rotation.main(["--out", "stay"], root=root, data=cut(), signal_functions=FUNCTIONS) == 1
    assert "only a sleeve in review or out" in capsys.readouterr().out


def test_criterion_step_writes_the_criterion_and_stops(root, capsys):
    make_script_root(root)
    assert run_apply(root, "criterion") == 2
    assert (root / ss.criterion_file("good@V2")).exists()
    assert "STOP HERE" in capsys.readouterr().out
    assert lock_summary(load_config_root(root), root)["reads"] == 0


def load_config_root(root: Path) -> dict:
    return load_config(root)


def test_a_candidate_that_is_not_eligible_is_refused_and_nothing_is_written(root, capsys):
    make_script_root(root)
    assert run_apply(root, "criterion", card="corr@U2") == 1
    assert "REFUSED" in capsys.readouterr().out
    assert not (root / ss.criterion_file("corr@U2")).exists()


def test_no_read_without_the_exact_phrase_and_the_criterion(root, capsys):
    make_script_root(root)
    run_apply(root, "criterion")
    assert run_apply(root, "read") == 2                                  # no phrase
    assert run_apply(root, "read", confirm="go ahead") == 2              # wrong phrase
    assert lock_summary(load_config_root(root), root)["reads"] == 0


def test_no_read_if_the_criterion_was_not_written_first(root, capsys):
    make_script_root(root)
    import propose_rotation
    propose_rotation.main(["--out", "old"], root=root, data=cut(), signal_functions=FUNCTIONS)
    assert run_apply(root, "read", confirm=READ) == 1
    assert "criterion" in capsys.readouterr().out
    assert lock_summary(load_config_root(root), root)["reads"] == 0


def test_read_once_then_apply_the_replacement_with_gradual_entry(root, capsys):
    make_script_root(root)
    strategies = root / "config" / "strategies.yaml"
    assert run_apply(root, "criterion") == 2
    before = strategies.read_text(encoding="utf-8")
    assert run_apply(root, "read", confirm=READ) == 0
    c = load_config_root(root)
    assert lock_summary(c, root)["reads"] == 1
    assert strategies.read_text(encoding="utf-8") == before              # passed: NOTHING changes until you confirm
    assert "validated" in (root / "docs" / "hypotheses.md").read_text(encoding="utf-8").lower()
    # the lock window is read only once
    assert run_apply(root, "read", confirm=READ) == 1
    assert lock_summary(c, root)["reads"] == 1
    # apply: wrong phrase → nothing; right phrase → done
    assert run_apply(root, "apply", confirm="REPLACE EVERYTHING") == 2
    assert strategies.read_text(encoding="utf-8") == before
    assert run_apply(root, "apply", confirm=APPLY) == 0
    after = yaml.safe_load(strategies.read_text(encoding="utf-8"))["sleeves"]
    got = {s["id"]: s for s in after}
    assert (got["old"]["state"], got["old"]["enabled"]) == ("out", False)
    assert (got["good"]["state"], got["good"]["enabled"], got["good"]["bench"]) == ("active", True, False)
    assert got["stay"]["state"] == "active" and got["corr"]["bench"] is True          # the others are untouched
    state = st.load_state(root / c["settings"]["execution"]["state_path"])
    assert state["ramp"]["good"] == {"factor": 0.5, "start_date": "2003-06-02", "sessions": 10}
    log = (root / "docs" / "change_log.md").read_text(encoding="utf-8")
    assert "Rotation: old" in log and "gradual entry x0.5 for 10 sessions" in log and "2003-06-02" in log
    # it cannot be applied twice: «old» is no longer in review or out
    assert run_apply(root, "apply", confirm=APPLY) == 1


def test_a_sleeve_in_out_state_is_replaced_the_same_way(root):
    make_script_root(root, out_state="out")
    assert run_apply(root, "criterion") == 2
    assert run_apply(root, "read", confirm=READ) == 0
    assert run_apply(root, "apply", confirm=APPLY) == 0


def test_not_decidable_candidate_cannot_replace_anyone(root, capsys):
    make_script_root(root, min_trades_lock=10_000)
    run_apply(root, "criterion")
    assert run_apply(root, "read", confirm=READ) == 0
    assert "not decidable" in capsys.readouterr().out
    before = (root / "config" / "strategies.yaml").read_text(encoding="utf-8")
    assert run_apply(root, "apply", confirm=APPLY) == 1
    assert (root / "config" / "strategies.yaml").read_text(encoding="utf-8") == before
    assert not (root / "docs" / "change_log.md").exists() or "Rotation" not in (root / "docs" / "change_log.md").read_text(encoding="utf-8")


def test_apply_without_a_recorded_read_is_refused(root):
    make_script_root(root)
    run_apply(root, "criterion")
    assert run_apply(root, "apply", confirm=APPLY) == 1


def test_a_failed_second_change_restores_the_first(root, cfg, monkeypatch):
    make_script_root(root)
    c = load_config_root(root)
    path = root / "config" / "strategies.yaml"
    original = path.read_text(encoding="utf-8")
    real = ss.set_sleeve_fields
    calls = []

    def flaky(strategy_id, fields, root=None):
        calls.append(strategy_id)
        if len(calls) == 2:
            raise ValueError("synthetic failure")
        return real(strategy_id, fields, root)
    monkeypatch.setattr(ss, "set_sleeve_fields", flaky)
    with pytest.raises(ValueError, match="synthetic failure"):
        bench.apply_replacement(c, "old", bench.find_card(c, "good@V2"), NOW.date(), "passed: synthetic", root)
    assert path.read_text(encoding="utf-8") == original
    assert not (root / c["settings"]["execution"]["state_path"]).exists()


def test_only_a_passed_outcome_can_replace(root):
    make_script_root(root)
    c = load_config_root(root)
    with pytest.raises(bench.BenchError, match="only «passed»"):
        bench.apply_replacement(c, "old", bench.find_card(c, "good@V2"), NOW.date(), "failed: synthetic", root)


def test_change_log_rows_are_only_added(root):
    (root / "docs" / "change_log.md").write_text("# Change log\n\n| Date | What changes | Why | Supporting test |\n|---|---|---|---|\n"
                                                 "| 2003-01-01 | first | synthetic | none |", encoding="utf-8")
    before = (root / "docs" / "change_log.md").read_text(encoding="utf-8")
    bench.append_change_log(root, NOW.date(), "a | b", "why", "test")
    after = (root / "docs" / "change_log.md").read_text(encoding="utf-8")
    assert after.startswith(before) and after.endswith("| 2003-06-02 | a / b | why | test |\n")
