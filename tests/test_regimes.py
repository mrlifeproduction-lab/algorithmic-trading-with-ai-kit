"""Tests of the regimes (prompt 7.1). SYNTHETIC series generated here, with fixed seeds."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import assert_no_lookahead  # noqa: E402
from tsystem.analysis.asset_study import volatility_state  # noqa: E402
from tsystem.analysis.regimes import (build_regimes, regime_summary, regime_table,  # noqa: E402
                                      trend_regime, volatility_regime)
from tsystem.config.config import load_config  # noqa: E402

N_AVERAGE, VOL, BASE = 20, 10, 40


def _df(close: np.ndarray) -> pd.DataFrame:
    dates = pd.bdate_range("2018-01-01", periods=len(close))
    c = pd.Series(close, index=pd.Index(dates, name="date"))
    return pd.DataFrame({"open": c, "high": c * 1.001, "low": c * 0.999, "close": c, "volume": 1e6})


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["regimes"].update(trend_sma=N_AVERAGE, vol_lookback=VOL, vol_baseline_lookback=BASE,
                                    volatile_size_factor=0.5, trend_buffer_pct=0.0)
    return c


def _noise(seed: int = 4, n: int = 600) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return _df(100 * np.cumprod(1 + rng.normal(0.0003, 0.012, n)))


def test_rising_series_up_and_falling_series_down() -> None:
    up = trend_regime(pd.Series(np.linspace(50, 150, 100)), N_AVERAGE)
    down = trend_regime(pd.Series(np.linspace(150, 50, 100)), N_AVERAGE)
    assert up.iloc[:N_AVERAGE - 1].isna().all()  # warm-up missing
    assert (up.iloc[N_AVERAGE:] == "up").all()
    assert (down.iloc[N_AVERAGE:] == "down").all()


def test_crossing_above_and_below_the_average() -> None:
    prices = np.r_[np.linspace(100, 120, 60), np.linspace(120, 90, 60)]
    state = trend_regime(pd.Series(prices), N_AVERAGE)
    assert state.iloc[59] == "up" and state.iloc[-1] == "down"
    assert (state.dropna() != state.dropna().shift()).iloc[1:].sum() == 1  # a single switch


def test_buffer_reduces_the_switches() -> None:
    oscillating = pd.Series(100 + 2 * np.sin(np.arange(400) / 3) + np.random.default_rng(2).normal(0, 0.5, 400))

    def switches(s: pd.Series) -> int:
        s = s.dropna()
        return int((s != s.shift()).iloc[1:].sum())

    without = switches(trend_regime(oscillating, N_AVERAGE, 0.0))
    with_buffer = switches(trend_regime(oscillating, N_AVERAGE, 1.0))
    assert with_buffer < without


def test_from_calm_to_volatile() -> None:
    rng = np.random.default_rng(8)
    returns = np.r_[rng.normal(0, 0.003, 200), rng.normal(0, 0.03, 60)]
    state = volatility_regime(pd.Series(100 * np.cumprod(1 + returns)), VOL, BASE)
    assert state.iloc[: VOL + BASE].isna().all()  # warm-up
    assert state.iloc[190] == "calm" or state.iloc[150] == "calm"
    assert state.iloc[215] == "volatile"


def test_size_factor_and_valid(cfg: dict) -> None:
    tab = regime_table(_noise(), cfg)
    assert set(tab["size_factor"].dropna().unique()) <= {0.5, 1.0}
    assert (tab.loc[tab["vol"] == "volatile", "size_factor"] == 0.5).all()
    assert (tab.loc[tab["vol"] == "calm", "size_factor"] == 1.0).all()
    assert (tab["valid"] == (tab["trend"].notna() & tab["vol"].notna())).all()


def test_consistency_with_the_asset_study() -> None:
    close = _noise()["close"]
    regime = volatility_regime(close, VOL, BASE)
    study = volatility_state(close, VOL, BASE)
    known = study.notna().to_numpy()
    assert (regime.notna().to_numpy() == known).all()
    assert ((regime[known] == "volatile").to_numpy() == study[known].astype(bool).to_numpy()).all()


def test_summary(cfg: dict) -> None:
    tab = regime_table(_noise(), cfg)
    res = regime_summary(tab, pd.Series(True, index=tab.index))
    assert res["pct_up"] + res["pct_down"] == pytest.approx(100)
    assert res["pct_calm"] + res["pct_volatile"] == pytest.approx(100)
    assert res["trend_switches_per_year"] >= 0


# ------------------------------------------------------------------ no look-ahead
SAMPLE_DATES = slice(60, 600, 15)  # 36 dates, beyond the warm-up


def test_trend_without_lookahead() -> None:
    df = _noise()
    assert_no_lookahead(lambda d: trend_regime(d["close"], N_AVERAGE, 0.5), df, df.index[SAMPLE_DATES])


def test_volatility_without_lookahead() -> None:
    df = _noise()
    assert_no_lookahead(lambda d: volatility_regime(d["close"], VOL, BASE), df, df.index[SAMPLE_DATES])


def test_table_without_lookahead(cfg: dict) -> None:
    df = _noise()
    assert_no_lookahead(lambda d: regime_table(d, cfg), df, df.index[SAMPLE_DATES])


def test_the_check_catches_lookahead() -> None:
    """The check itself must fail on a function that looks ahead."""
    df = _noise()
    with pytest.raises(AssertionError, match="Look-ahead"):
        assert_no_lookahead(lambda d: d["close"].shift(-1), df, df.index[SAMPLE_DATES])


def test_build_regimes_does_not_go_past_selection_end(cfg: dict) -> None:
    df = _noise(n=700)
    cfg["settings"]["universe"]["study_tickers"] = ["AAA"]
    cfg["settings"]["windows"].update(selection_start=str(df.index[100].date()),
                                      selection_end=str(df.index[500].date()),
                                      lock_start=str(df.index[501].date()))

    def mask(d: pd.DataFrame, c: dict) -> pd.Series:
        return pd.Series(d.index >= df.index[100], index=d.index)

    tables, summary, recent = build_regimes(cfg, loader=lambda t, c: df, mask_fn=mask)
    assert tables["AAA"].index.max() == df.index[500]
    assert recent.loc["AAA", "date"] == df.index[500].date()
