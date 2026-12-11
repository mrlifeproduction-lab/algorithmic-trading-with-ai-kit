"""DESCRIPTIVE study of the assets in the selection window (prompt 6.1).

It is not a backtest and it does not predict the future: it describes how each asset behaved
in the past. It uses only data obtained with store.load_selection (never load_lock, never
data after selection_end). The rows before selection_start only serve to warm up
the indicators; the measures are computed on the rows of the window.

Terms used:
- event: a day on which a condition occurs (for example a new high);
- forward return at h days: how much the price changed h sessions after the event;
- standard error: how uncertain an average is (here standard deviation / root of the
  number of events: a SIMPLIFICATION, because it ignores the dependence between days);
- ratio: difference divided by the standard error; the higher it is, the less likely it is that
  the difference is just noise.
"""
from __future__ import annotations

import math
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.config.config import load_config
from tsystem.signals.indicators import forward_return, is_new_high, rolling_vol, sma

Loader = Callable[[str, dict[str, Any]], pd.DataFrame]

INSUFFICIENT = "insufficient data"


# ---------------------------------------------------------------- common tools
def volatility_state(close: pd.Series, lookback: int, baseline_lookback: int) -> pd.Series:
    """Volatility state at the close of t: True = volatile, False = calm, NA during the warm-up.

    Volatile if the volatility of the last `lookback` returns exceeds the MEDIAN of the
    volatilities of the PREVIOUS `baseline_lookback` days (t excluded). Single definition,
    reused by analysis/regimes.py.
    """
    vol = rolling_vol(close.pct_change(), lookback)
    median = vol.shift(1).rolling(baseline_lookback, min_periods=baseline_lookback).median()
    state = (vol > median).astype("boolean")
    return state.mask(vol.isna() | median.isna())


def thin_events(events: pd.Series, distance: int) -> pd.Series:
    """Keeps one event and ignores those in the following `distance` sessions (same episode)."""
    kept = pd.Series(False, index=events.index)
    next_free = -1
    for pos, value in enumerate(events.to_numpy()):
        if bool(value) and pos > next_free:
            kept.iloc[pos] = True
            next_free = pos + distance
    return kept


def label_behavior(n: int, diff: float, ratio: float, min_events: int, min_ratio: float) -> str:
    """Label of a behavior according to the rule of prompt 6.1."""
    if n < min_events:
        return INSUFFICIENT
    if diff > 0:
        return "yes" if ratio >= min_ratio else "uncertain"
    return "no"


def _compare(events: pd.Series, fwd_return: pd.Series, base: pd.Series) -> dict[str, float]:
    """Average of the events against the comparison average, with standard error and ratio."""
    ev = fwd_return[events].dropna()
    bs = fwd_return[base].dropna()
    n = int(len(ev))
    mean_ev = float(ev.mean()) if n else math.nan
    mean_bs = float(bs.mean()) if len(bs) else math.nan
    diff = mean_ev - mean_bs
    se = float(ev.std(ddof=1) / math.sqrt(n)) if n > 1 else math.nan
    if se and not math.isnan(se):
        ratio = diff / se
    else:
        ratio = math.inf if diff > 0 else math.nan
    return {"n": n, "event_mean": mean_ev, "comparison_mean": mean_bs,
            "difference": diff, "standard_error": se, "ratio": ratio}


# ---------------------------------------------------------------- measures for one asset
def momentum_behavior(close: pd.Series, mask: pd.Series, p: dict[str, Any]) -> dict[str, Any]:
    """(a) Does it continue after a new high? Like-for-like comparison with the days above the average."""
    h = p["momentum_horizon"]
    above = (close > sma(close, p["trend_sma"])).fillna(False)
    fr = forward_return(close, h)
    valid = mask & fr.notna()
    events = is_new_high(close, p["high_lookback"]).fillna(False).astype(bool) & above & valid
    events = thin_events(events, h)
    result = _compare(events, fr, above & valid)
    result["label"] = label_behavior(result["n"], result["difference"], result["ratio"],
                                     p["min_events_momentum"], p["min_ratio"])
    return result


def reversion_behavior(close: pd.Series, mask: pd.Series, p: dict[str, Any]) -> dict[str, Any]:
    """(b) Does it rebound after a quick drop? Same like-for-like comparison."""
    h, k = p["reversion_horizon"], p["drop_days"]
    above = (close > sma(close, p["trend_sma"])).fillna(False)
    drop = close / close.shift(k) - 1
    threshold = -p["drop_vol_mult"] * rolling_vol(close.pct_change(), p["drop_vol_lookback"]) * math.sqrt(k)
    fr = forward_return(close, h)
    valid = mask & fr.notna()
    events = (drop <= threshold).fillna(False) & above & valid
    events = thin_events(events, h)
    result = _compare(events, fr, above & valid)
    result["label"] = label_behavior(result["n"], result["difference"], result["ratio"],
                                     p["min_events_reversion"], p["min_ratio"])
    return result


def trend_gap(close: pd.Series, mask: pd.Series, p: dict[str, Any]) -> dict[str, Any]:
    """(c) Return of the NEXT day on the days above and below the average (annualised)."""
    average = sma(close, p["trend_sma"])
    tomorrow = close.pct_change().shift(-1)
    valid = mask & average.notna() & tomorrow.notna()
    above = valid & (close > average)
    below = valid & (close <= average)
    n_up, n_down = int(above.sum()), int(below.sum())
    ann = p["periods_per_year"]
    r_up = float(tomorrow[above].mean() * ann) if n_up else math.nan
    r_down = float(tomorrow[below].mean() * ann) if n_down else math.nan
    enough = n_up >= p["min_days_per_regime"] and n_down >= p["min_days_per_regime"]
    return {"days_above": n_up, "days_below": n_down, "ann_return_above": r_up, "ann_return_below": r_down,
            "trend_gap": (r_up - r_down) if enough else math.nan,
            "trend_note": "" if enough else INSUFFICIENT}


def calm_volatile(close: pd.Series, mask: pd.Series, p: dict[str, Any]) -> dict[str, Any]:
    """(d) Average absolute move of the next day on calm and volatile days."""
    state = volatility_state(close, p["vol_lookback"], p["vol_baseline_lookback"])
    tomorrow = close.pct_change().shift(-1).abs()
    valid = mask & state.notna().to_numpy() & tomorrow.notna()
    vol = valid & state.fillna(False).astype(bool)
    calm = valid & ~state.fillna(True).astype(bool)
    m_calm = float(tomorrow[calm].mean()) if calm.any() else math.nan
    m_vol = float(tomorrow[vol].mean()) if vol.any() else math.nan
    ratio = m_vol / m_calm if m_calm and not math.isnan(m_calm) else math.nan
    return {"calm_days": int(calm.sum()), "volatile_days": int(vol.sum()),
            "avg_move_calm": m_calm, "avg_move_volatile": m_vol, "volatile_calm_ratio": ratio}


def defensive_behavior(close: pd.Series, bench_close: pd.Series, mask: pd.Series,
                       p: dict[str, Any]) -> dict[str, Any]:
    """(e) How the asset moves the day after the benchmark closed below its average."""
    bench = bench_close.reindex(close.index)
    bench_avg = sma(bench, p["trend_sma"])
    down = (bench < bench_avg) & bench_avg.notna()
    r_asset = close.pct_change().shift(-1)
    r_bench = bench.pct_change().shift(-1)
    days = mask & down & r_asset.notna() & r_bench.notna()
    n = int(days.sum())
    mean = float(r_asset[days].mean() * p["periods_per_year"]) if n else math.nan
    corr = float(r_asset[days].corr(r_bench[days])) if n > 2 else math.nan
    if n < p["min_days_per_regime"]:
        label = INSUFFICIENT
    elif mean > 0 and corr < p["defensive_max_corr"]:
        label = "defensive"
    else:
        label = "not defensive"
    return {"bench_down_days": n, "ann_return_bench_down": mean, "corr_bench_down": corr,
            "defensive": label}


def overall_label(a: str, b: str) -> str:
    """(f) Overall label."""
    if a == "yes" and b == "yes":
        return "mixed"
    if a == "yes":
        return "momentum"
    if b == "yes":
        return "mean reversion"
    return "no clear behavior"


def describe(a: str, b: str, e: str) -> str:
    """Description line from a fixed TEXT TEMPLATE (no free sentences)."""
    return (f"In the selection window: continues after new highs = {a}; "
            f"rebounds after quick drops = {b}; defensive = {e}")


def study_one(ticker: str, df: pd.DataFrame, bench_df: pd.DataFrame | None, mask: pd.Series,
              p: dict[str, Any], is_benchmark: bool) -> dict[str, Any]:
    """All the measures for one ticker.

    For safety the series is cut at the last date of the window: no measure,
    not even a forward return, can use data after selection_end.
    """
    if not mask.any():
        raise ValueError(f"{ticker}: no rows in the selection window.")
    end = mask[mask].index.max()
    df, mask = df.loc[:end], mask.loc[:end]
    if bench_df is not None:
        bench_df = bench_df.loc[:end]
    close = df["close"]
    mom = momentum_behavior(close, mask, p)
    rev = reversion_behavior(close, mask, p)
    row: dict[str, Any] = {"ticker": ticker, "window_rows": int(mask.sum())}
    for prefix, res in (("mom", mom), ("rev", rev)):
        for key, value in res.items():
            row[f"{prefix}_{key}"] = value
    row.update(trend_gap(close, mask, p))
    row.update(calm_volatile(close, mask, p))
    if is_benchmark or bench_df is None:
        row.update({"bench_down_days": math.nan, "ann_return_bench_down": math.nan,
                    "corr_bench_down": math.nan,
                    "defensive": "benchmark" if is_benchmark else INSUFFICIENT})
    else:
        row.update(defensive_behavior(close, bench_df["close"], mask, p))
    row["label"] = overall_label(mom["label"], rev["label"])
    row["description"] = describe(mom["label"], rev["label"], row["defensive"])
    return row


def study_params(cfg: dict[str, Any]) -> dict[str, Any]:
    """Merges the regimes and asset_study sections into a single dictionary of parameters."""
    s = cfg["settings"]
    return {**s["regimes"], **s["asset_study"]}


def run_asset_study(cfg: dict[str, Any] | None = None, loader: Loader | None = None,
                    mask_fn: Callable[[pd.DataFrame, dict[str, Any]], pd.Series] | None = None,
                    ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[str]]:
    """Runs the study. Returns (table, correlation, correlation with benchmark down, warnings)."""
    from tsystem.data import store

    cfg = cfg or load_config()
    loader = loader or store.load_selection
    mask_fn = mask_fn or store.in_selection_mask
    p = study_params(cfg)
    benchmark = str(p["benchmark"]).upper()
    warns: list[str] = []
    data: dict[str, pd.DataFrame] = {}
    for ticker in cfg["settings"]["universe"]["study_tickers"]:
        try:
            data[ticker] = loader(ticker, cfg)
        except (FileNotFoundError, OSError) as exc:
            warns.append(f"WARNING: {ticker} skipped, processed data not available ({exc}).")
    if not data:
        raise FileNotFoundError("No processed data: run scripts/prepare_data.py first.")
    bench_df = data.get(benchmark)
    if bench_df is None:
        warns.append(f"WARNING: benchmark {benchmark} without data: defensive behavior not computable.")

    rows = []
    returns = {}
    end = pd.Timestamp(cfg["settings"]["windows"]["selection_end"])
    data = {t: d.loc[d.index <= end] for t, d in data.items()}  # never beyond selection_end
    bench_df = data.get(benchmark)
    for ticker, df in data.items():
        mask = mask_fn(df, cfg)
        rows.append(study_one(ticker, df, bench_df, mask, p, ticker.upper() == benchmark))
        returns[ticker] = df["close"].pct_change()[mask]
    table = pd.DataFrame(rows).set_index("ticker")

    ret = pd.DataFrame(returns)
    corr = ret.corr()
    if bench_df is not None:
        bc = bench_df["close"]
        down = (bc < sma(bc, p["trend_sma"])) & sma(bc, p["trend_sma"]).notna()
        # benchmark state at the close of t-1, returns of day t (same logic as point e)
        down_yesterday = down.astype(bool).shift(1, fill_value=False)
        corr_down = ret[down_yesterday.reindex(ret.index).fillna(False).astype(bool)].corr()
    else:
        corr_down = pd.DataFrame(np.nan, index=corr.index, columns=corr.columns)
    return table, corr, corr_down, warns
