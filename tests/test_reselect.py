"""Tests of the quarterly reselection (prompt 13.4).

All data are SYNTHETIC and declared as such: daily profits of built candidates (normal
noise plus a known mean) and trades obtained in blocks of 5 days from the same profits.
- «good»: stable positive mean; «bad»: negative mean;
- «late»: negative up to date D, very positive afterwards (good ONLY after D).
"""
from __future__ import annotations

import copy
import json
import math
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import acceptance  # noqa: E402
from tsystem.backtest import reselect as rs  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402

INDEX = pd.bdate_range("2015-01-01", periods=1500)
D = INDEX[900]


def candidate(mean_before: float, mean_after: float, seed: int, sd: float = 200.0):
    """SYNTHETIC daily profit (in currency) and trades in blocks of 5 days with the same profit."""
    rng = np.random.default_rng(seed)
    mean = np.where(INDEX <= D, mean_before, mean_after)
    pnl = pd.Series(mean + rng.normal(0, sd, len(INDEX)), index=INDEX)
    return pnl, trades_from(pnl)


def trades_from(pnl: pd.Series) -> pd.DataFrame:
    blocks = np.arange(len(pnl)) // 5
    g = pnl.groupby(blocks)
    return pd.DataFrame({"exit_date": [pnl.index[i[-1]] for i in g.indices.values()],
                         "net_profit": g.sum().to_numpy()})


def group(spec: dict[str, tuple]):
    pnl, trades = {}, {}
    for name, args in spec.items():
        pnl[name], trades[name] = candidate(*args)
    return pd.DataFrame(pnl), trades


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["windows"].update(selection_start=str(INDEX[0].date()), selection_end=str(INDEX[-1].date()))
    c["settings"]["reselect"]["random_draws"] = 100
    return c


def test_reselection_dates(cfg):
    dates = rs.rebalance_dates(INDEX, cfg)
    assert dates[0] >= INDEX[0] + pd.DateOffset(months=24) - pd.Timedelta(days=7)
    gaps = pd.Series(dates).diff().dt.days.dropna()
    assert gaps.between(80, 100).all() and dates[-1] < INDEX[-1]


def test_chooses_the_good_one_and_not_the_late_one_before_d(cfg):
    pnl, trades = group({"good": (30, 30, 1), "bad": (-30, -30, 2), "late": (-30, 120, 3)})
    out = rs.reselect_from_pnl(pnl, trades, {k: k for k in pnl}, cfg)
    for d, chosen in out["choices"].items():
        assert "good" in chosen and "bad" not in chosen
        if d <= D:
            assert "late" not in chosen


def test_poison_after_d_does_not_change_the_choices_up_to_d(cfg):
    pnl, trades = group({"good": (30, 30, 1), "bad": (-30, -30, 2), "late": (-30, 120, 3)})
    base = rs.reselect_from_pnl(pnl, trades, {k: k for k in pnl}, cfg)
    poisoned = pnl.copy()
    rng = np.random.default_rng(99)
    poisoned.loc[poisoned.index > D] = rng.normal(0, 5000, ((poisoned.index > D).sum(), 3))
    trades_p = {k: trades_from(poisoned[k]) for k in poisoned}
    after = rs.reselect_from_pnl(poisoned, trades_p, {k: k for k in pnl}, cfg)
    before_d = [d for d in base["choices"] if d <= D]
    assert before_d and all(base["choices"][d] == after["choices"][d] for d in before_d)


def test_only_one_sleeve_per_ticker(cfg):
    pnl, trades = group({"a": (30, 30, 1), "b": (30, 30, 2), "c": (-30, -30, 3)})
    out = rs.reselect_from_pnl(pnl, trades, {"a": "SPY", "b": "SPY", "c": "QQQ"}, cfg)
    assert all(not {"a", "b"} <= set(v) for v in out["choices"].values())


def test_same_seed_same_distribution(cfg):
    pnl, trades = group({"a": (30, 30, 1), "b": (10, 10, 2), "c": (-30, -30, 3)})
    t = {k: k for k in pnl}
    x, y = rs.reselect_from_pnl(pnl, trades, t, cfg), rs.reselect_from_pnl(pnl, trades, t, cfg)
    np.testing.assert_array_equal(x["random_rdds"], y["random_rdds"])
    cfg["settings"]["reselect"]["seed"] = 7
    z = rs.reselect_from_pnl(pnl, trades, t, cfg)
    assert not np.array_equal(x["random_rdds"], z["random_rdds"])


def test_equivalent_candidates_percentile_near_50(cfg):
    """STATISTICAL test with fixed seeds: with candidates all alike the method must not beat chance.

    Over 5 different histories the mean of the percentiles must stay between 25 and 75 (declared: wide
    threshold because 5 histories are few; a method that «peeks» would give values close to 100).
    """
    cfg["settings"]["allocation"]["max_sleeves"] = 2
    percentiles = []
    for history in range(5):
        pnl, trades = group({f"x{i}": (15, 15, 100 * history + i) for i in range(6)})
        out = rs.reselect_from_pnl(pnl, trades, {k: k for k in pnl}, cfg)
        percentiles.append(out["percentile"])
    assert 25 <= float(np.mean(percentiles)) <= 75, percentiles


def test_switching_costs_only_when_the_choice_changes(cfg):
    pnl, _ = group({"a": (30, 30, 1), "b": (30, 30, 2)})
    core = pd.Series(0.0, index=INDEX)
    d1, d2 = INDEX[600], INDEX[700]
    cap = 100_000.0
    same, n1 = rs._account({d1: ["a"], d2: ["a"]}, pnl, core, cfg, cap)
    different, n2 = rs._account({d1: ["a"], d2: ["b"]}, pnl, core, cfg, cap)
    s = cfg["settings"]
    unit_cost = float(s["allocation"]["sleeves_pct"]) / 100 / s["allocation"]["max_sleeves"] * 2 * \
        float(s["costs"]["cost_per_side_pct"]) / 100
    assert n1 == 1 and n2 == 2      # the initial entry is a switch; afterwards only if it changes
    expected = pnl["a"][INDEX > d1].sum() - cap * unit_cost        # a single cost, at the entry
    assert same.sum() == pytest.approx(expected)
    assert different.loc[INDEX[701]] == pytest.approx(pnl["b"][INDEX[701]] - unit_cost *
                                                      (cap + same.loc[:d2].sum()), rel=1e-9)


def test_not_evaluable_with_a_single_candidate(cfg, tmp_path):
    for rel in acceptance.FINGERPRINTED_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    with pytest.raises(BacktesterNotValidated):
        rs.reselect_test(cfg, {}, cards=[], root=tmp_path)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"passed": True, "fingerprints": acceptance.fingerprints(tmp_path)}), encoding="utf-8")
    out = rs.reselect_test(cfg, {}, cards=[], root=tmp_path, log=False)
    assert out["outcome"] == "not evaluable" and math.isnan(out["percentile"])
