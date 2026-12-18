"""Tests of the walk-forward with fixed parameters (prompt 12.4). SYNTHETIC data and strategies declared as such."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_neighbors import EVENTS, FIRST, FUNCTIONS, N_DAYS, PRICES, SIGNALS, _card, cfg, root  # noqa: E402,F401
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.funnel import gates  # noqa: E402
from tsystem.backtest.walkforward import _without_old_signals, segments, walkforward_test  # noqa: E402

CARD = _card("hill", {"h": 5})


def _wf(cfg, root, prices=PRICES, card=CARD, functions=FUNCTIONS):
    return walkforward_test(card, cfg, {"TST": prices}, functions, root=root)


def test_consecutive_segments_covering_the_window(cfg):
    cfg["settings"]["windows"].update(selection_start="2021-01-01", selection_end="2024-12-31")
    segs, note = segments(cfg)
    assert len(segs) == 8 and note is None
    assert segs[0][0] == pd.Timestamp("2021-01-01") and segs[-1][1] == pd.Timestamp("2024-12-31")
    for (_, end), (start, _) in zip(segs, segs[1:]):
        assert start == end + pd.Timedelta(days=1)      # consecutive, no overlap


def test_last_incomplete_segment_discarded(cfg):
    cfg["settings"]["windows"].update(selection_start="2021-01-01", selection_end="2022-10-31")
    segs, note = segments(cfg)
    assert len(segs) == 3 and "incomplete" in note


def test_stable_edge_passed(cfg, root):
    out = _wf(cfg, root)
    assert out["outcome"] == "passed" and out["evaluable"] >= 4


def test_edge_only_in_the_first_year(cfg, root):
    # SYNTHETIC: edge +0.4% a day after the events of the first year; afterwards it reverses (−0.3%)
    extra = np.zeros(N_DAYS)
    for e in EVENTS:
        extra[e + 1:e + 6] += 0.004 if e < FIRST + 260 else -0.003
    prices = sy._series(N_DAYS, 0.01, 5, 0.0, extra)
    out = _wf(cfg, root, prices)
    assert out["outcome"] == "failed"
    assert out["table"].iloc[:2]["outcome"].eq("passed").all()


def test_segments_with_few_trades_not_evaluable(cfg, root):
    cfg["settings"]["walkforward"]["min_trades_per_segment"] = 50
    out = _wf(cfg, root)
    assert (out["table"]["outcome"] == "not evaluable").all()
    assert out["outcome"] == "failed: insufficient data"


def test_insufficient_data(cfg, root):
    start = PRICES.index[FIRST]
    cfg["settings"]["windows"].update(selection_start=str(start.date()),
                                      selection_end=str((start + pd.DateOffset(months=18)).date()))
    out = _wf(cfg, root)
    assert out["evaluable"] < 4 and out["outcome"] == "failed: insufficient data"


def test_poison_after_the_segment(cfg, root):
    base = _wf(cfg, root)
    end_third = pd.Timestamp(base["table"].iloc[2]["end"])
    poisoned = PRICES.copy()
    poisoned.loc[poisoned.index > end_third, ["open", "high", "low", "close"]] *= 7.0
    after = _wf(cfg, root, poisoned)
    columns = ["trades", "net_return_pct", "max_drawdown_pct", "outcome"]
    pd.testing.assert_frame_equal(base["table"].iloc[:3][columns], after["table"].iloc[:3][columns])


def test_signal_on_before_the_segment_does_not_open(cfg):
    day = SIGNALS.index[EVENTS[10] + 1]                  # the day after an event: signal already on
    wrapped = _without_old_signals(FUNCTIONS["hill"], day)
    s = wrapped(PRICES, {"h": 5})["signal"]
    original = FUNCTIONS["hill"](PRICES, {"h": 5})["signal"]
    assert original.loc[day] > 0 and s.loc[day] == 0
    following = SIGNALS.index[EVENTS[11]]
    assert s.loc[following] == original.loc[following] == 1     # the new signal counts normally


def test_refusal_without_acceptance(cfg, tmp_path):
    with pytest.raises(BacktesterNotValidated):
        _wf(cfg, tmp_path)


def test_g4_registered_in_the_funnel():
    g4 = [g for g in gates() if g.code == "G4"][0]
    assert g4.name == "walk-forward" and g4.function.__name__ == "_g4"


class _LazyFunctions(dict):
    """Like strategies/sleeves.SIGNAL_FUNCTIONS for «custom:<id>»: the type is found on request, not listed in items()."""

    def __contains__(self, key):
        return key == "custom:hill" or dict.__contains__(self, key)

    def __missing__(self, key):
        if key == "custom:hill":
            return FUNCTIONS["hill"]
        raise KeyError(key)


def test_walkforward_works_with_a_type_resolved_on_request(cfg, root):
    """A folder strategy («custom:<id>») must go through G4 like the explicit types (it was not listed in items())."""
    card = _card("custom:hill", {"h": 5})
    out = walkforward_test(card, cfg, {"TST": PRICES}, _LazyFunctions(), root=root)
    assert out["outcome"] == "passed" and out["evaluable"] >= 4
