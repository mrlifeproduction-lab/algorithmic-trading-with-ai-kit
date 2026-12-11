"""Tests of the core search (prompt 13.1). SYNTHETIC series declared as such, temporary folders:
no read of the real lock window and no change to the real files."""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import acceptance  # noqa: E402
from tsystem.backtest import core_search as cs  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import save_processed  # noqa: E402

N = 1250


def series(rets, seed: int, vol: float) -> pd.DataFrame:
    """SYNTHETIC prices: given daily returns + noise; open = previous close."""
    rng = np.random.default_rng(seed)
    r = np.asarray(rets, dtype=float) + rng.normal(0, vol, len(rets))
    close = 100 * np.cumprod(1 + r)
    open_ = np.r_[100.0, close[:-1]]
    idx = pd.bdate_range("2010-01-04", periods=len(rets), name="date").astype("datetime64[ns]")
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * 1.002,
                         "low": np.minimum(open_, close) * 0.998, "close": close, "volume": 1e6}, index=idx)


# SYNTHETIC: engine with a long crash (the core avoids it), «wavy» engine with period equal to the average
# (the core buys high and sells low), steadily rising engine (never crosses the average), calm safe asset.
CRASH = series([0.0008] * 600 + [-0.003] * 150 + [0.0008] * 500, 1, 0.004)
_t = np.arange(N)
_level = 100 * (1 + 0.15 * np.sin(2 * np.pi * _t / 100))
WAVES = series(np.r_[0, np.diff(_level) / _level[:-1]], 3, 0.002)
RISE = series([0.0006] * N, 4, 0.002)
SAFE = series([0.0001] * N, 2, 0.001)


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["windows"].update(selection_start=str(CRASH.index[300].date()),
                                    selection_end=str(CRASH.index[-1].date()))
    c["settings"]["regimes"]["vol_baseline_lookback"] = 60
    c["settings"]["universe"].update(engine_candidates=["ENG"], safe_candidates=["SAF", "BAD"])
    c["strategies"]["core"].update(trend_sma=100, trend_buffer_pct=1.0)
    return c


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    for rel in acceptance.FINGERPRINTED_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"passed": True, "fingerprints": acceptance.fingerprints(tmp_path)}), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "config").mkdir()
    shutil.copy(ROOT / "config" / "strategies.yaml", tmp_path / "config" / "strategies.yaml")
    return tmp_path


def _pairs(cfg):
    study = pd.DataFrame({"ticker": ["SAF", "BAD"], "defensive": ["defensive", "not defensive"]})
    return cs.candidate_pairs(cfg, study)


def test_step1_excludes_non_defensive_safe_assets(cfg):
    p = _pairs(cfg)
    assert p[["engine", "safe", "included"]].values.tolist() == [["ENG", "SAF", True], ["ENG", "BAD", False]]
    assert "not defensive" in p.iloc[1]["reason"]


def test_core_that_reduces_the_drawdown_passes(cfg, root):
    out = cs.search_pairs(_pairs(cfg), cfg, {"ENG": CRASH, "SAF": SAFE}, root=root)
    row = out["table"].iloc[0]
    assert row["passes"] and abs(row["core_max_drawdown_pct"]) < abs(row["bench_max_drawdown_pct"])
    assert out["choice"]["safe"] == "SAF"


def test_core_that_does_not_reduce_the_drawdown_does_not_pass(cfg, root):
    out = cs.search_pairs(_pairs(cfg), cfg, {"ENG": WAVES, "SAF": SAFE}, root=root)
    assert not out["table"].iloc[0]["passes"] and out["choice"] is None
    assert "drawdown" in out["table"].iloc[0]["reason"]


def test_neighbors_hill_and_peak(cfg, root):
    data = {"ENG": CRASH, "SAF": SAFE}
    choice = cs.search_pairs(_pairs(cfg), cfg, data, root=root)["choice"]
    neighbors = cs.core_neighbors(choice, cfg, data, root=root)
    assert neighbors["outcome"] == "hill" and len(neighbors["table"]) == 4    # sma 80 and 120; buffer 0 and 2
    # built «peak»: a base with a return/drawdown the neighbors cannot reach → not admitted
    fake = {**choice, "core_return_drawdown": 1000.0}
    assert cs.core_neighbors(fake, cfg, data, root=root)["outcome"] == "peak"


def test_steps_1_3_do_not_read_the_lock_window(cfg, root, monkeypatch):
    import tsystem.data.store as store
    monkeypatch.setattr(store, "load_lock", lambda *a, **k: (_ for _ in ()).throw(AssertionError("forbidden")))
    data = {"ENG": CRASH, "SAF": SAFE}
    choice = cs.search_pairs(_pairs(cfg), cfg, data, root=root)["choice"]
    cs.core_neighbors(choice, cfg, data, root=root)


def test_refusal_without_acceptance(cfg, tmp_path):
    with pytest.raises(BacktesterNotValidated):
        cs.search_pairs(_pairs(cfg), cfg, {"ENG": CRASH, "SAF": SAFE}, root=tmp_path)


def _prepare_window(cfg, root, engine: pd.DataFrame, selection_end: int = 900):
    save_processed(engine, "ENG", root=root)
    save_processed(SAFE, "SAF", root=root)
    cfg["settings"]["windows"].update(selection_end=str(engine.index[selection_end].date()),
                                      lock_start=str(engine.index[selection_end + 1].date()))
    cfg["settings"]["lock"]["ledger_path"] = "state/lock_ledger.json"
    return {"engine": "ENG", "safe": "SAF", "trend_sma": 100, "trend_buffer_pct": 1.0}


def test_no_read_without_written_criterion(cfg, root):
    choice = _prepare_window(cfg, root, CRASH)
    with pytest.raises(FileNotFoundError, match="criterion"):
        cs.read_lock_once(choice, cfg, root=root)
    assert lock_summary(cfg, root)["reads"] == 0


def test_a_single_read_and_outcome(cfg, root):
    choice = _prepare_window(cfg, root, CRASH, selection_end=550)   # the crash falls in the lock window
    cs.write_criterion(choice, cfg, root)
    out = cs.read_lock_once(choice, cfg, root=root)
    assert out["outcome"] == "passed" and out["switches"] >= 1
    assert lock_summary(cfg, root)["reads"] == 1
    with pytest.raises(LockLedgerError, match="only once"):
        cs.read_lock_once(choice, cfg, root=root)


def test_not_decidable_if_the_engine_never_crosses_the_average(cfg, root):
    choice = _prepare_window(cfg, root, RISE)
    cs.write_criterion(choice, cfg, root)
    out = cs.read_lock_once(choice, cfg, root=root)
    assert out["switches"] == 0 and out["outcome"] == "not decidable"


def test_criterion_applied_as_it_is():
    core, bench = {"max_drawdown_pct": -5.0, "net_return_pct": 2.0}, {"max_drawdown_pct": -10.0}
    assert cs.evaluate_lock(core, bench, 3)[0] == "passed"
    assert cs.evaluate_lock({**core, "net_return_pct": -0.1}, bench, 3)[0] == "failed"
    assert cs.evaluate_lock({**core, "max_drawdown_pct": -10.0}, bench, 3)[0] == "failed"
    assert cs.evaluate_lock(core, bench, 0)[0] == "not decidable"


@pytest.mark.parametrize("outcome,state,engine", [("passed", "active", "SPY"), ("failed", "out", None),
                                                   ("not decidable", "observation", "SPY")])
def test_outcome_written_only_in_the_core_block(root, outcome, state, engine):
    path = root / "config" / "strategies.yaml"
    before = yaml.safe_load(path.read_text(encoding="utf-8"))
    cs.apply_outcome(outcome, {"engine": "SPY", "safe": "GLD", "trend_sma": 200, "trend_buffer_pct": 0.0}, root)
    text = path.read_text(encoding="utf-8")
    after = yaml.safe_load(text)
    assert after["core"]["state"] == state and after["core"]["engine"] == engine
    assert after["sleeves"] == before["sleeves"]                    # the sleeves do not change
    assert "# engine ticker" in text                              # the comments stay
    if outcome == "failed":
        assert after["core"]["trend_sma"] == before["core"]["trend_sma"]   # no tweaking of the parameters
