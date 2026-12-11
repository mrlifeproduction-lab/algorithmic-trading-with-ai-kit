"""Tests of the asset study (prompt 6.1).

All series are SYNTHETIC, generated here with fixed seeds: no real market data.
The parameters are reduced compared with the configuration, to have short series and fast tests.
"""
from __future__ import annotations

import copy
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.analysis import asset_study as st  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.signals.indicators import sma  # noqa: E402

P: dict[str, Any] = {
    "trend_sma": 20, "vol_lookback": 10, "vol_baseline_lookback": 40,
    "benchmark": "BEN", "high_lookback": 10, "momentum_horizon": 5, "drop_days": 3,
    "drop_vol_lookback": 20, "drop_vol_mult": 1.5, "reversion_horizon": 3,
    "min_events_momentum": 10, "min_events_reversion": 10, "min_ratio": 1.0,
    "min_days_per_regime": 30, "defensive_max_corr": 0.5, "periods_per_year": 252,
}
N = 1500
DATES = pd.bdate_range("2015-01-01", periods=N)


def _df(close: np.ndarray, dates: pd.DatetimeIndex = DATES) -> pd.DataFrame:
    """Synthetic bars: open/high/low consistent with the close, constant volume."""
    c = pd.Series(close, index=dates, name="close")
    return pd.DataFrame({"open": c, "high": c * 1.001, "low": c * 0.999, "close": c, "volume": 1e6},
                        index=pd.Index(dates, name="date"))


def _all(df: pd.DataFrame) -> pd.Series:
    return pd.Series(True, index=df.index)


def _planted_series(seed: int, kind: str, P: dict[str, Any] = P) -> np.ndarray:
    """Price built day by day; with kind 'momentum' or 'rebound' an effect is planted."""
    rng = np.random.default_rng(seed)
    prices = [100.0]
    extra = np.zeros(N + 10)
    for t in range(1, N):
        prices.append(prices[-1] * (1 + 0.0004 + rng.normal(0, 0.01) + extra[t]))
        series = np.array(prices)
        if len(series) <= P["trend_sma"]:
            continue
        above = series[-1] > series[-P["trend_sma"]:].mean()
        if kind == "momentum" and above and series[-1] >= series[-P["high_lookback"]:].max():
            extra[t + 1: t + 1 + P["momentum_horizon"]] = 0.004
        if kind == "rebound" and above and len(series) > P["drop_vol_lookback"] + 1:
            rets = np.diff(series[-P["drop_vol_lookback"] - 1:]) / series[-P["drop_vol_lookback"] - 1:-1]
            threshold = -P["drop_vol_mult"] * rets.std(ddof=1) * math.sqrt(P["drop_days"])
            if series[-1] / series[-1 - P["drop_days"]] - 1 <= threshold:
                extra[t + 1: t + 1 + P["reversion_horizon"]] = 0.008
    return np.array(prices)


def test_planted_momentum_recognised() -> None:
    df = _df(_planted_series(7, "momentum"))
    assert st.momentum_behavior(df["close"], _all(df), P)["label"] == "yes"


def test_planted_rebound_recognised() -> None:
    # lower drop threshold only in this test, to have enough events over 1500 sessions
    p_rev = {**P, "drop_vol_mult": 1.0}
    df = _df(_planted_series(11, "rebound", p_rev))
    res = st.reversion_behavior(df["close"], _all(df), p_rev)
    assert res["label"] == "yes", res


def test_pure_noise_rarely_gives_yes() -> None:
    """STATISTICAL test (non-deterministic by nature), made repeatable with 20 fixed seeds.

    On pure noise the share of «yes» must stay small: at most 30% of the seeds.
    """
    seeds = range(100, 120)
    yes_mom = yes_rev = 0
    for seed in seeds:
        df = _df(_planted_series(seed, "none"))
        yes_mom += st.momentum_behavior(df["close"], _all(df), P)["label"] == "yes"
        yes_rev += st.reversion_behavior(df["close"], _all(df), P)["label"] == "yes"
    assert yes_mom / len(seeds) <= 0.30
    assert yes_rev / len(seeds) <= 0.30


def test_close_events_removed() -> None:
    events = pd.Series([True, True, True, False, False, False, True, True, False, True])
    kept = st.thin_events(events, 3)
    assert list(kept[kept].index) == [0, 6]  # 1,2 within 3 sessions of 0; 7,9 within 3 of 6


def test_insufficient_data_with_few_events() -> None:
    df = _df(_planted_series(3, "momentum")[:60], DATES[:60])
    assert st.momentum_behavior(df["close"], _all(df), P)["label"] == "insufficient data"
    assert st.label_behavior(5, 0.1, 9.0, 10, 1.0) == "insufficient data"
    assert st.label_behavior(20, 0.1, 0.5, 10, 1.0) == "uncertain"
    assert st.label_behavior(20, -0.1, 9.0, 10, 1.0) == "no"


def test_trend_state_applied_to_the_next_day() -> None:
    """TOMORROW's return depends on TODAY's state: the gap must see it.

    If the study used the same day's return by mistake, the signs would not be
    the planted ones; we also check the value with a hand calculation.
    """
    rng = np.random.default_rng(5)
    prices = [100.0 + rng.normal(0, 1) for _ in range(P["trend_sma"])]
    for _ in range(N - P["trend_sma"]):
        above = prices[-1] > np.mean(prices[-P["trend_sma"]:])
        prices.append(prices[-1] * (1 + (0.004 if above else -0.004) + rng.normal(0, 0.01)))
    df = _df(np.array(prices))
    res = st.trend_gap(df["close"], _all(df), P)
    assert res["ann_return_above"] > 0 > res["ann_return_below"]

    close = df["close"]
    avg = sma(close, P["trend_sma"])
    tomorrow = close.pct_change().shift(-1)
    valid = avg.notna() & tomorrow.notna()
    expected = tomorrow[valid & (close > avg)].mean() * 252
    assert math.isclose(res["ann_return_above"], expected)


def test_defensive_asset_built_ad_hoc() -> None:
    rng = np.random.default_rng(21)
    r_ben = rng.normal(0, 0.01, N)
    r_asset = -0.6 * r_ben + 0.002 + rng.normal(0, 0.003, N)
    ben = _df(100 * np.cumprod(1 + r_ben))
    asset = _df(100 * np.cumprod(1 + r_asset))
    res = st.defensive_behavior(asset["close"], ben["close"], _all(asset), P)
    assert res["defensive"] == "defensive"
    assert res["corr_bench_down"] < 0
    res_ben = st.defensive_behavior(ben["close"], ben["close"], _all(ben), P)
    assert res_ben["defensive"] == "not defensive"  # correlation 1 with itself


# ------------------------------------------------------------ complete study and poisoned future
def _synthetic_cfg() -> dict[str, Any]:
    cfg = copy.deepcopy(load_config(ROOT))
    s = cfg["settings"]
    s["universe"]["study_tickers"] = ["BEN", "AAA", "BBB"]
    s["windows"].update(selection_start=str(DATES[300].date()), selection_end=str(DATES[1200].date()),
                        lock_start=str(DATES[1201].date()))
    s["regimes"] = {k: P[k] for k in ("trend_sma", "vol_lookback", "vol_baseline_lookback")}
    s["asset_study"] = {k: v for k, v in P.items() if k not in s["regimes"]}
    return cfg


def _synthetic_data(poison: bool) -> dict[str, pd.DataFrame]:
    data = {"BEN": _planted_series(31, "none"), "AAA": _planted_series(32, "momentum"),
            "BBB": _planted_series(33, "rebound")}
    if poison:  # ABSURD values after selection_end: they must change nothing
        for name in data:
            data[name] = data[name].copy()
            data[name][1201:] = np.where(np.arange(N - 1201) % 2, 1e9, 1e-3)
    return {t: _df(v) for t, v in data.items()}


def _mask(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.Series:
    w = cfg["settings"]["windows"]
    return pd.Series((df.index >= pd.Timestamp(w["selection_start"])) &
                     (df.index <= pd.Timestamp(w["selection_end"])), index=df.index)


def _run(poison: bool):
    data = _synthetic_data(poison)
    return st.run_asset_study(_synthetic_cfg(), loader=lambda t, c: data[t], mask_fn=_mask)


def test_no_read_of_the_future_with_poisoned_values() -> None:
    clean, corr_c, down_c, _ = _run(poison=False)
    poisoned, corr_p, down_p, _ = _run(poison=True)
    pd.testing.assert_frame_equal(clean, poisoned)
    pd.testing.assert_frame_equal(corr_c, corr_p)
    pd.testing.assert_frame_equal(down_c, down_p)


def test_complete_study_structure() -> None:
    table, corr, corr_down, warnings = _run(poison=False)
    assert list(table.index) == ["BEN", "AAA", "BBB"]
    assert table.loc["BEN", "defensive"] == "benchmark"
    assert table["label"].notna().all()
    assert table["description"].str.startswith("In the selection window:").all()
    assert np.allclose(np.diag(corr.to_numpy()), 1.0)
    assert corr_down.shape == corr.shape
    assert warnings == []


def test_ticker_without_data_skipped_with_warning() -> None:
    data = _synthetic_data(False)
    del data["BBB"]

    def loader(t: str, c: dict) -> pd.DataFrame:
        if t not in data:
            raise FileNotFoundError(f"{t}.csv")
        return data[t]

    table, _, _, warnings = st.run_asset_study(_synthetic_cfg(), loader=loader, mask_fn=_mask)
    assert "BBB" not in table.index
    assert any("BBB" in a for a in warnings)
