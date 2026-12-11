"""Tests of the risk limits (prompt 10.2). Cases computed by hand with EXAMPLE values.

Thresholds used: order 75%, ticker 80%, exposure 100%, soft 3%, pause 5%, drawdown 15%.
"""
from __future__ import annotations

import copy
import math
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.risk.limits import apply_limits  # noqa: E402


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["risk"].update({"max_order_pct": 75, "max_ticker_pct": 80, "max_total_exposure_pct": 100,
                      "soft_daily_loss_pct": 3, "pause_daily_loss_pct": 5, "pause_drawdown_pct": 15})
    return c


def _state(today=10_000, yesterday=10_000, peak=10_000):
    return {"equity_today": today, "equity_previous_close": yesterday, "equity_account_peak": peak}


REQUESTED = {"core": {"SPY": 0.70}, "sleeves": {"dip": {"IWM": 0.10}, "brk": {"QQQ": 0.10}}}
CURRENT = {"core": {"SPY": 0.70}, "sleeves": {"dip": {"IWM": 0.0}, "brk": {"QQQ": 0.05}}}


def test_no_rule(cfg):
    e = apply_limits(REQUESTED, CURRENT, _state(), cfg)
    assert e.decision == "ok" and e.approved == REQUESTED and e.reasons == []


def test_soft_threshold(cfg):
    # (10,000 − 9,600) / 10,000 = 4% > 3% and < 5% → sleeves frozen at the current weights, core free
    e = apply_limits(REQUESTED, CURRENT, _state(today=9_600), cfg)
    assert e.decision == "reductions_only"
    assert e.metrics["daily_loss_pct"] == pytest.approx(4.0)
    assert e.approved["core"]["SPY"] == 0.70
    assert e.approved["sleeves"]["dip"]["IWM"] == 0.0
    assert e.approved["sleeves"]["brk"]["QQQ"] == 0.05


def test_soft_threshold_core_can_increase(cfg):
    e = apply_limits({"core": {"SPY": 0.70}, "sleeves": {}}, {"core": {"SPY": 0.0}}, _state(today=9_600), cfg)
    assert e.approved["core"]["SPY"] == 0.70


def test_pause_loss(cfg):
    # 6% > 5% → pause: SPY requested 0.70, current 0.50 → stays 0.50
    e = apply_limits({"core": {"SPY": 0.70}, "sleeves": {}}, {"core": {"SPY": 0.50}}, _state(today=9_400), cfg)
    assert e.decision == "pause" and e.approved["core"]["SPY"] == 0.50


def test_pause_drawdown(cfg):
    # (12,000 − 10,000) / 12,000 = 16.7% > 15% → pause even without a daily loss
    e = apply_limits(REQUESTED, CURRENT, _state(today=10_000, yesterday=10_000, peak=12_000), cfg)
    assert e.decision == "pause"
    assert e.metrics["drawdown_pct"] == pytest.approx(16.6667, rel=1e-4)
    assert e.approved["sleeves"]["dip"]["IWM"] == 0.0


def test_exit_always_allowed(cfg):
    e = apply_limits({"core": {"SPY": 0.0}, "sleeves": {}}, {"core": {"SPY": 0.70}}, _state(today=9_000), cfg)
    assert e.decision == "pause" and e.approved["core"]["SPY"] == 0.0


def test_order_too_large(cfg):
    # increase 0 → 0.80 = 80% > 75% → approved 0.75
    e = apply_limits({"core": {"SPY": 0.80}, "sleeves": {}}, {"core": {"SPY": 0.0}}, _state(), cfg)
    assert e.decision == "reduced" and e.approved["core"]["SPY"] == pytest.approx(0.75)
    assert e.reasons[0][0] == "ORDER_CAP"


def test_ticker_over_cap(cfg):
    # SPY: core 0.70 + sleeve 0.20 = 0.90 > 0.80 → factor 0.80/0.90: 0.6222 and 0.1778
    e = apply_limits({"core": {"SPY": 0.70}, "sleeves": {"s": {"SPY": 0.20}}},
                     {"core": {"SPY": 0.70}, "sleeves": {"s": {"SPY": 0.20}}}, _state(), cfg)
    assert e.approved["core"]["SPY"] == pytest.approx(0.70 * 0.8 / 0.9)
    assert e.approved["sleeves"]["s"]["SPY"] == pytest.approx(0.20 * 0.8 / 0.9)
    assert ("TICKER_CAP" in [c for c, _ in e.reasons])


def test_exposure_over_cap(cfg):
    # 0.70 + 0.20 + 0.20 = 1.10 > 1 → everything × 1/1.10
    requested = {"core": {"SPY": 0.70}, "sleeves": {"a": {"IWM": 0.20}, "b": {"QQQ": 0.20}}}
    e = apply_limits(requested, requested, _state(), cfg)
    assert sum([e.approved["core"]["SPY"], e.approved["sleeves"]["a"]["IWM"],
                e.approved["sleeves"]["b"]["QQQ"]]) == pytest.approx(1.0)
    assert e.approved["core"]["SPY"] == pytest.approx(0.70 / 1.10)


@pytest.mark.parametrize("state", [None, {}, _state(today=None), _state(yesterday=math.nan), _state(peak=0)])
def test_missing_data_pause(cfg, state):
    e = apply_limits(REQUESTED, CURRENT, state, cfg)
    assert e.decision == "pause"
    assert e.reasons[0][0] == "MISSING_DATA"
    assert e.approved["sleeves"]["dip"]["IWM"] == 0.0


def test_missing_holdings_pause(cfg):
    e = apply_limits(REQUESTED, None, _state(), cfg)
    assert e.decision == "pause"


def test_holdings_by_ticker(cfg):
    # holdings only by ticker: SPY 0.70 current → no further increase, soft threshold does not touch the core
    e = apply_limits(REQUESTED, {"SPY": 0.70, "QQQ": 0.05}, _state(today=9_600), cfg)
    assert e.approved["sleeves"]["brk"]["QQQ"] == pytest.approx(0.05)
    assert e.approved["sleeves"]["dip"]["IWM"] == 0.0


def test_negative_weight_error(cfg):
    with pytest.raises(ValueError, match="not valid"):
        apply_limits({"core": {"SPY": -0.1}, "sleeves": {}}, {}, _state(), cfg)


def test_property_2000_cases(cfg):
    """REPEATABLE RANDOM TEST (seed 2026): 2,000 random structures and values, extremes included."""
    rng = random.Random(2026)
    tickers = ["SPY", "QQQ", "IWM", "DIA", "GLD", "IEF"]
    for _ in range(2000):
        c = copy.deepcopy(cfg)
        c["risk"].update({"max_order_pct": rng.choice([1, 10, 30, 75, 100]),
                          "max_ticker_pct": rng.choice([5, 50, 80, 100]),
                          "max_total_exposure_pct": rng.choice([10, 60, 100]),
                          "soft_daily_loss_pct": 3, "pause_daily_loss_pct": 5,
                          "pause_drawdown_pct": rng.choice([1, 15, 100])})

        def weights():
            return {t: rng.choice([0.0, rng.random(), rng.random() * 3]) for t in rng.sample(tickers, rng.randint(0, 3))}

        requested = {"core": weights(), "sleeves": {f"s{i}": weights() for i in range(rng.randint(0, 4))}}
        current = rng.choice([None, {t: rng.random() for t in tickers},
                              {"core": weights(), "sleeves": {f"s{i}": weights() for i in range(3)}}])
        state = rng.choice([None, _state(today=rng.choice([None, 1, 5_000, 10_000, 20_000]),
                                         yesterday=rng.choice([0, 10_000, 1e9]), peak=rng.choice([1, 10_000, 1e12]))])
        e = apply_limits(requested, current, state, c)
        total = 0.0
        for key, d in [("core", e.approved["core"]), *e.approved["sleeves"].items()]:
            orig = requested["core"] if key == "core" else requested["sleeves"][key]
            assert d.keys() == orig.keys()
            for t, w in d.items():
                assert -1e-12 <= w <= orig[t] + 1e-9
                total += w
        assert total <= c["risk"]["max_total_exposure_pct"] / 100 + 1e-9
        assert e.decision in ("ok", "reduced", "reductions_only", "pause")
