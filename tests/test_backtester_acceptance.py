"""Acceptance test of the backtester (prompt 11.3): tests A–E on SYNTHETIC prices.

Parameters and intervals: constant PARAMETERS in src/tsystem/backtest/acceptance.py, derived in
docs/backtester_acceptance.md BEFORE the run. If a test fails, the engine is fixed.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import acceptance  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402


@pytest.fixture(scope="module")
def cfg() -> dict:
    return load_config(ROOT)


def test_intervals_as_in_the_document():
    text = (ROOT / "docs" / "backtester_acceptance.md").read_text(encoding="utf-8")
    # the document uses the typographic minus sign (−): the absolute value is compared
    for value in (*acceptance.INTERVAL_A, *acceptance.INTERVAL_B):
        assert f"{abs(value):.4f}" in text, value


def test_a_planted_edge(cfg):
    e = acceptance.test_a(cfg)
    assert e["passed"], e


def test_b_pure_noise(cfg):
    e = acceptance.test_b(cfg)
    assert e["passed"], e


def test_c_cheating_signal(cfg):
    e = acceptance.test_c(cfg)
    assert e["passed"], e
    assert e["guard_refuses_it"]


def test_d_identity_and_invariances(cfg):
    e = acceptance.test_d(cfg)
    assert e["passed"], e


def test_e_timing(cfg):
    e = acceptance.test_e(cfg)
    assert e["passed"], e


def _fake_root(tmp_path: Path) -> Path:
    for rel in acceptance.FINGERPRINTED_FILES:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, dest)
    return tmp_path


def test_refusal_without_acceptance(tmp_path):
    root = _fake_root(tmp_path)
    with pytest.raises(acceptance.BacktesterNotValidated, match="prompt 11.3"):
        acceptance.require_validated_backtester(root)


def test_refusal_after_change_and_after_failure(tmp_path):
    root = _fake_root(tmp_path)
    (root / "state").mkdir()
    state = {"passed": True, "fingerprints": acceptance.fingerprints(root)}
    (root / "state" / "backtester_validated.json").write_text(json.dumps(state), encoding="utf-8")
    acceptance.require_validated_backtester(root)          # valid
    engine = root / "src/tsystem/backtest/engine.py"
    engine.write_text(engine.read_text(encoding="utf-8") + "\n# change\n", encoding="utf-8")
    with pytest.raises(acceptance.BacktesterNotValidated):
        acceptance.require_validated_backtester(root)      # file changed
    state = {"passed": False, "fingerprints": acceptance.fingerprints(root)}
    (root / "state" / "backtester_validated.json").write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(acceptance.BacktesterNotValidated, match="NOT passed"):
        acceptance.require_validated_backtester(root)
