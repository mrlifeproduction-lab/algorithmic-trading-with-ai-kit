"""Tests of the indicators (prompt 6.1) on short SYNTHETIC series computed by hand."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.signals.indicators import forward_return, is_new_high, rolling_vol, sma  # noqa: E402

SERIES = pd.Series([10.0, 11.0, 12.0, 11.0, 13.0], index=pd.bdate_range("2022-01-03", periods=5))


def test_sma_by_hand() -> None:
    result = sma(SERIES, 3)
    assert result.iloc[:2].isna().all()  # warm-up: stays missing
    assert np.allclose(result.iloc[2:].to_numpy(), [11.0, 34 / 3, 12.0])


def test_rolling_vol_by_hand() -> None:
    returns = pd.Series([0.01, -0.01, 0.02, 0.0])
    result = rolling_vol(returns, 2)
    assert np.isnan(result.iloc[0])
    assert np.isclose(result.iloc[1], np.std([0.01, -0.01], ddof=1))
    assert np.isclose(result.iloc[3], np.std([0.02, 0.0], ddof=1))


def test_is_new_high_by_hand() -> None:
    result = is_new_high(SERIES, 3)
    assert result.iloc[:2].isna().all()
    assert list(result.iloc[2:]) == [True, False, True]


def test_forward_return_looks_ahead_and_says_so() -> None:
    result = forward_return(SERIES, 2)
    assert np.isclose(result.iloc[0], 12 / 10 - 1)
    assert result.iloc[-2:].isna().all()  # the future does not exist yet: missing
    assert "FUTURE" in (forward_return.__doc__ or "")


def test_indicators_do_not_change_the_past() -> None:
    """sma, rolling_vol and is_new_high on day t do not depend on the days after t."""
    long = pd.Series(np.random.default_rng(1).normal(100, 5, 60))
    short = long.iloc[:40]
    for function in (lambda s: sma(s, 10), lambda s: rolling_vol(s.pct_change(), 10),
                     lambda s: is_new_high(s, 10).astype(float)):
        assert function(long).iloc[:40].equals(function(short))
