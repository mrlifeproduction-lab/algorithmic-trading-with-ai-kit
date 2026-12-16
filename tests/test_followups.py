"""Follow-ups confirmed by the user after prompt 17.3.

(a) every completed cycle copies itself into logs/cycles.csv (the runner hook);
(b) a sleeve in «observation» or «review» stays in the account; in «review» it can only reduce.
SYNTHETIC data only (the same worlds as the kill-line and runner tests).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from test_integration import ALWAYS_ON, AS_OF, data_until  # noqa: E402
from test_kill_lines import world  # noqa: E402
from test_pipeline_consistency import EQUITY_STATE  # noqa: E402
from test_runner import clean_events, evening, full_scenario, ny, read_events  # noqa: E402,F401
from tsystem.execution import runner as rn  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.pipeline import compute_target_weights  # noqa: E402
from tsystem.monitoring import weekly  # noqa: E402
from tsystem.portfolio.allocation import active_sleeves, needed_tickers  # noqa: E402
import pandas as pd  # noqa: E402


# ---------------------------------------------------------------- (b) allocation
@pytest.mark.parametrize("state,included", [("active", True), ("observation", True), ("review", True),
                                            ("candidate", False)])
def test_sleeve_states_in_the_account(tmp_path: Path, state: str, included: bool) -> None:
    cfg = world(tmp_path, state)
    if state == "candidate":
        cfg["strategies"]["sleeves"][0]["enabled"] = False       # the registry forbids enabled with a candidate
    ids = [s["id"] for s in active_sleeves(cfg)]
    assert ("s1" in ids) is included
    assert ("U1" in needed_tickers(cfg)) is included


def test_a_disabled_sleeve_is_never_included(tmp_path: Path) -> None:
    cfg = world(tmp_path, "observation")
    cfg["strategies"]["sleeves"][0]["enabled"] = False
    assert [s["id"] for s in active_sleeves(cfg)] == []


def test_review_opens_nothing_even_without_a_suspension_in_the_state(tmp_path: Path) -> None:
    data = data_until(pd.Timestamp(AS_OF))
    free = compute_target_weights(AS_OF, data, st.empty_state(), EQUITY_STATE, world(tmp_path, "active"), ALWAYS_ON)
    assert free.approved["sleeves"]["s1"]["U1"] > 0
    watched = compute_target_weights(AS_OF, data, st.empty_state(), EQUITY_STATE, world(tmp_path, "observation"), ALWAYS_ON)
    assert watched.approved["sleeves"]["s1"]["U1"] == free.approved["sleeves"]["s1"]["U1"]   # observation trades normally
    state = st.empty_state()
    reviewed = compute_target_weights(AS_OF, data, state, EQUITY_STATE, world(tmp_path, "review"), ALWAYS_ON)
    assert reviewed.approved["sleeves"]["s1"]["U1"] == 0.0 and any("reductions only" in m for m in reviewed.messages)
    assert st.suspended_components(state) == []                    # the state file was not touched by the pipeline


def test_review_keeps_what_it_holds(tmp_path: Path) -> None:
    data = data_until(pd.Timestamp(AS_OF))
    state = st.empty_state()
    state["positions"] = [{"component": "s1", "ticker": "U1", "shares": 5, "status": "open"}]
    out = compute_target_weights(AS_OF, data, state, EQUITY_STATE, world(tmp_path, "review"), ALWAYS_ON)
    price = float(data["U1"]["close"].iloc[-1])
    assert out.approved["sleeves"]["s1"]["U1"] == pytest.approx(5 * price / 100_000.0, rel=1e-6)


# ---------------------------------------------------------------- (a) cycles.csv hook
def test_evening_and_morning_write_the_cycles_log(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    assert not weekly.cycles_path(tmp_path).exists()
    assert evening(cfg, broker, tmp_path, now).code == 0
    rows = weekly.read_cycles(tmp_path)
    assert [(r.cycle, r.session_date) for r in rows.itertuples()] == [("evening", "2002-09-10")]


def test_dry_run_does_not_write_the_cycles_log(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    evening(cfg, broker, tmp_path, now, dry_run=True)
    assert not weekly.cycles_path(tmp_path).exists()


def test_the_cycles_log_is_not_duplicated_by_the_next_run(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    evening(cfg, broker, tmp_path, now)
    evening(cfg, broker, tmp_path, now)                              # «already done»
    assert len(weekly.read_cycles(tmp_path)) == 1
    assert weekly.sync_cycles(tmp_path) == 0


def test_a_failing_log_never_stops_the_cycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    monkeypatch.setattr(weekly, "sync_cycles", lambda root: (_ for _ in ()).throw(OSError("disk full")))
    result = evening(cfg, broker, tmp_path, now)
    assert (result.code, result.status) == (0, "done")
    warnings = [e for e in read_events(tmp_path) if e["code"] == "CYCLES_LOG"]
    assert len(warnings) == 1 and warnings[0]["level"] == "WARNING" and "disk full" in warnings[0]["message"]
