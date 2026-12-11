"""Tests of the validation funnel (prompt 12.3). SYNTHETIC data and strategies declared as such."""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_neighbors import FUNCTIONS, PRICES, _card, cfg, root  # noqa: E402,F401  (SYNTHETIC fixtures)
from tsystem.backtest import funnel  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.funnel import ORDER, Gate, gates, record_validation, register_gate, run_funnel  # noqa: E402


@pytest.fixture()
def original_gates():
    """Restores the gate registry after the tests that change it."""
    copy = dict(funnel._GATES)
    yield
    funnel._GATES.clear()
    funnel._GATES.update(copy)


def _run(cfg, root, kind="hill", params=None, **kw):
    card = _card(kind, params or {"h": 5})
    return run_funnel(kind, cfg, strategy=card, data={"TST": PRICES}, signal_functions=FUNCTIONS,
                      root=root, **kw)


def test_gates_in_order():
    assert [g.code for g in gates()] == ORDER


def test_not_available_does_not_count_as_passed(cfg, root, original_gates):
    for code in ("G3", "G4", "G5", "G6"):
        register_gate(Gate(code, "not implemented yet", True, funnel._not_available("test")))
    r = _run(cfg, root)
    outcomes = {g["code"]: g["outcome"] for g in r.gates}
    assert outcomes == {"G1": "passed", "G2": "passed", "G3": "not available", "G4": "not available",
                        "G5": "not available", "G6": "not available"}
    assert r.outcome == "in progress"               # never «admitted» with missing gates


def test_stop_at_the_first_failure(cfg, root):
    r = _run(cfg, root, "peak", {"k": 10})       # G1 passed, G2 «peak»
    assert [g["code"] for g in r.gates] == ["G1", "G2"]
    assert r.outcome == "rejected" and r.exit_gate == "G2"


def test_up_to(cfg, root):
    r = _run(cfg, root, up_to="G1")
    assert [g["code"] for g in r.gates] == ["G1"] and r.outcome == "in progress"


def test_fake_gate_registered(cfg, root, original_gates):
    calls = []

    def fake(context):
        calls.append(context["card"]["id"])
        return {"outcome": "failed", "values": {"x": 1}, "thresholds": {"x": 0}, "reason": "fake"}

    register_gate(Gate("G3", "fake", True, fake))
    r = _run(cfg, root)
    assert calls == ["hill"]
    assert r.exit_gate == "G3" and r.outcome == "rejected" and r.reason == "fake"
    assert [g["code"] for g in r.gates] == ["G1", "G2", "G3"]


def test_admitted_only_with_g1_g5_passed(cfg, root, original_gates):
    passed = lambda _c: {"outcome": "passed", "values": {}, "thresholds": {}, "reason": "ok"}  # noqa: E731
    for code in ("G3", "G4", "G5"):
        register_gate(Gate(code, "fake", True, passed))
    r = _run(cfg, root)
    assert r.outcome == "admitted to the funnel"     # G6 not available: admitted, NOT validated


def test_trial_count(cfg, root):
    first = _run(cfg, root)
    second = _run(cfg, root)
    rows = list(csv.reader((root / "docs" / "experiments.csv").open(encoding="utf-8")))
    funnels = [r for r in rows[1:] if r[2] == "hill:funnel"]
    assert len(funnels) == 2
    assert second.trials == 2 * first.trials      # every run adds the same rows (funnel + gates)
    assert first.trials == len(rows[1:]) // 2


def test_no_read_of_the_lock_window(cfg, root, monkeypatch):
    import tsystem.data.store as store

    def forbidden(*_a, **_k):
        raise AssertionError("load_lock must never be called by the funnel")

    monkeypatch.setattr(store, "load_lock", forbidden)
    _run(cfg, root)


def test_refusal_without_acceptance(cfg, tmp_path):
    with pytest.raises(BacktesterNotValidated):
        _run(cfg, tmp_path)


def test_validation_log(cfg, root):
    r = _run(cfg, root, up_to="G1")
    p = record_validation(r, root)
    record_validation(r, root)
    rows = [x for x in p.read_text(encoding="utf-8").splitlines() if x.startswith("| 20")]
    assert len(rows) == 2 and "hill" in rows[0]
