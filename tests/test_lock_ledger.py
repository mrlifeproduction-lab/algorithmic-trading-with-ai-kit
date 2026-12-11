"""Tests of the access ledger and of the trial log (prompt 12.1).

SYNTHETIC data and temporary folders: no read of the real lock window and no
change to the real state/.
"""
from __future__ import annotations

import copy
import csv
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import acceptance  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, complete_read, lock_summary, request_read  # noqa: E402
from tsystem.data.store import LockNotEnabledError, in_lock_mask, load_lock, save_processed  # noqa: E402
from tsystem.learning.experiment_log import experiments_summary, log_experiment, trials_for  # noqa: E402


@pytest.fixture()
def environment(tmp_path: Path):
    """Temporary root with the engine files, a simulated valid acceptance and a written criterion."""
    for rel in acceptance.FINGERPRINTED_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"passed": True, "fingerprints": acceptance.fingerprints(tmp_path)}), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "criterion.md").write_text("Positive net return.", encoding="utf-8")
    cfg = copy.deepcopy(load_config(ROOT))
    cfg["settings"]["windows"].update(selection_start="2021-01-01", selection_end="2022-12-30", lock_start="2023-01-02")
    cfg["settings"]["data"]["warmup_days"] = 30
    cfg["settings"]["lock"].update(ledger_path="state/lock_ledger.json", require_validated_backtester=True)
    return cfg, tmp_path


def _request(cfg, root, decision="sat1", fingerprint="p1", criterion="Positive net return."):
    return request_read(cfg, decision, fingerprint, "final test", criterion, "docs/criterion.md", root=root)


def _series() -> pd.DataFrame:
    idx = pd.bdate_range("2022-06-01", "2023-06-30", name="date").astype("datetime64[ns]")
    v = 100 + np.arange(len(idx)) * 0.1
    return pd.DataFrame({"open": v, "high": v + 1, "low": v - 1, "close": v, "volume": 1000.0}, index=idx)


def test_no_read_without_criterion(environment):
    cfg, root = environment
    with pytest.raises(LockLedgerError, match="criterion"):
        _request(cfg, root, criterion="  ")
    with pytest.raises(LockLedgerError, match="does not exist"):
        request_read(cfg, "x", "p", "purpose", "criterion", "docs/missing.md", root=root)
    with pytest.raises(LockLedgerError, match="purpose"):
        request_read(cfg, "x", "p", "", "criterion", "docs/criterion.md", root=root)


def test_no_read_without_valid_acceptance(environment):
    cfg, root = environment
    engine = root / "src/tsystem/backtest/engine.py"
    engine.write_text(engine.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")  # different fingerprint
    with pytest.raises(LockLedgerError, match="not been validated"):
        _request(cfg, root)


def test_one_read_per_decision_and_burned(environment):
    cfg, root = environment
    _request(cfg, root)
    with pytest.raises(LockLedgerError, match="only once"):
        _request(cfg, root)                       # same parameters
    with pytest.raises(LockLedgerError, match="BURNED"):
        _request(cfg, root, fingerprint="p2")     # parameters changed after the read
    s = lock_summary(cfg, root)
    assert s["reads"] == 1 and s["decisions_burned"] == ["sat1"] and s["refused_attempts"] == 2


def test_criterion_modified_after_the_request(environment):
    cfg, root = environment
    save_processed(_series(), "TST", root=root)
    token = _request(cfg, root)
    (root / "docs" / "criterion.md").write_text("Criterion changed afterwards.", encoding="utf-8")
    with pytest.raises(LockNotEnabledError, match="modified"):
        load_lock("TST", cfg, token, root=root)


def test_single_use_token(environment):
    cfg, root = environment
    save_processed(_series(), "TST", root=root)
    token = _request(cfg, root)
    load_lock("TST", cfg, token, root=root)
    complete_read(cfg, token, "passed", root=root)
    with pytest.raises(LockLedgerError, match="single-use"):
        complete_read(cfg, token, "again", root=root)
    save_processed(_series(), "ALT", root=root)
    with pytest.raises(LockNotEnabledError, match="single-use"):
        load_lock("ALT", cfg, token, root=root)
    assert lock_summary(cfg, root)["decisions_read"][0]["outcome"] == "passed"


def test_ledger_append_only(environment):
    cfg, root = environment
    _request(cfg, root)
    ledger = root / "state" / "lock_ledger.json"
    before = ledger.read_text(encoding="utf-8")
    with pytest.raises(LockLedgerError):
        _request(cfg, root)
    after = ledger.read_text(encoding="utf-8")
    assert after.startswith(before) and len(after) > len(before)
    numbers = [json.loads(r)["n"] for r in after.splitlines()]
    assert numbers == list(range(1, len(numbers) + 1))


def test_load_lock_data_and_mask(environment):
    cfg, root = environment
    save_processed(_series(), "TST", root=root)
    df = load_lock("TST", cfg, _request(cfg, root), root=root)
    assert df.index.min() >= pd.Timestamp("2022-12-03")   # no row before the warm-up
    m = in_lock_mask(df, cfg)
    assert not m[df.index < "2023-01-02"].any() and m[df.index >= "2023-01-02"].all()
    assert df.index.max() == pd.Timestamp("2023-06-30")


def test_load_lock_without_token(environment):
    cfg, root = environment
    with pytest.raises(LockNotEnabledError, match="token"):
        load_lock("TST", cfg, root=root)
    with pytest.raises(LockNotEnabledError, match="Unknown token"):
        load_lock("TST", cfg, "invented-token", root=root)


def test_count_of_peeks(environment):
    cfg, root = environment
    assert lock_summary(cfg, root)["reads"] == 0
    _request(cfg, root, "core")
    _request(cfg, root, "sat1")
    assert lock_summary(cfg, root)["reads"] == 2


def test_trial_log_and_counts(tmp_path: Path):
    cfg = load_config(ROOT)
    (tmp_path / "docs").mkdir()
    with (tmp_path / "docs" / "experiments.csv").open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([["date", "idea", "window", "parameters", "outcome", "notes"],
                                 ["2026-01-01", "dip", "selection", "a=1", "done", ""]])
    assert log_experiment(cfg, "dip@IWM", "selection", "a=1", "done", root=tmp_path) == 2
    log_experiment(cfg, "dip:funnel", "selection", "", "in progress", root=tmp_path)
    log_experiment(cfg, "dipx", "selection", "", "done", root=tmp_path)
    rows = list(csv.reader((tmp_path / "docs" / "experiments.csv").open(encoding="utf-8")))
    assert rows[0][:2] == ["id", "date"] and rows[1][0] == "1"       # extended header, rows kept
    assert trials_for(cfg, "dip", root=tmp_path) == 3                # «dipx» is another idea
    summary = experiments_summary(cfg, root=tmp_path)
    assert int(summary["trials"].sum()) == 4
