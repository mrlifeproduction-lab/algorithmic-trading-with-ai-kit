"""Market regimes per ticker and per day (prompt 7.1).

The «regime» is the kind of market an asset is in at the CLOSE of day t:
- trend: «up» (above the moving average) or «down» (below);
- volatility: «calm» or «volatile».
The state of day t uses ONLY data up to t; whoever uses it acts at the open of t+1.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.analysis.asset_study import volatility_state
from tsystem.signals.indicators import sma

Loader = Callable[[str, dict[str, Any]], pd.DataFrame]


def trend_regime(close: pd.Series, n: int, buffer_pct: float = 0.0) -> pd.Series:
    """Trend at the close: «up», «down» or missing during the warm-up.

    «up» if close > average_n * (1 + band); «down» if close < average_n * (1 - band);
    inside the band the state of the previous day is kept. The band (buffer_pct, in %)
    prevents the signal from changing every time the price moves a little around the
    average: fewer switches mean fewer useless trades and lower costs. With band 0 and a price
    exactly equal to the average the state stays the previous one.
    """
    average = sma(close, n).to_numpy()
    values = close.to_numpy(dtype=float)
    band = buffer_pct / 100.0
    states: list[object] = []
    previous: object = None
    for price, m in zip(values, average):
        if np.isnan(m) or np.isnan(price):
            states.append(None)
            previous = None
            continue
        if price > m * (1 + band):
            previous = "up"
        elif price < m * (1 - band):
            previous = "down"
        # inside the band: the previous state is kept (missing if there is none yet)
        states.append(previous)
    return pd.Series(states, index=close.index, dtype="object")


def volatility_regime(close: pd.Series, lookback: int, baseline_lookback: int) -> pd.Series:
    """Volatility at the close: «calm», «volatile» or missing during the warm-up.

    It uses the SAME definition as the asset study (asset_study.volatility_state):
    volatile if the volatility of the last `lookback` days exceeds the median of the
    volatilities of the previous `baseline_lookback` days.
    """
    state = volatility_state(close, lookback, baseline_lookback)
    text = pd.Series(None, index=close.index, dtype="object")
    known = state.notna().to_numpy()
    text[known] = np.where(state[known].astype(bool), "volatile", "calm")
    return text


def regime_table(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    """Regime table of a ticker: trend, vol, size_factor, valid."""
    r = cfg["settings"]["regimes"]
    close = df["close"]
    trend = trend_regime(close, r["trend_sma"], r["trend_buffer_pct"])
    vol = volatility_regime(close, r["vol_lookback"], r["vol_baseline_lookback"])
    factor = pd.Series(np.where(vol == "volatile", float(r["volatile_size_factor"]), 1.0), index=close.index)
    factor[vol.isna()] = np.nan
    return pd.DataFrame({"close": close, "trend": trend, "vol": vol, "size_factor": factor,
                         "valid": trend.notna() & vol.notna()}, index=close.index)


def regime_summary(table: pd.DataFrame, mask: pd.Series, periods_per_year: int = 252) -> dict[str, Any]:
    """Summary in the selection window: % of days per regime and trend switches per year."""
    t = table[mask & table["valid"]]
    n = len(t)
    if n == 0:
        return {"valid_days": 0, "pct_up": np.nan, "pct_down": np.nan, "pct_calm": np.nan,
                "pct_volatile": np.nan, "trend_switches_per_year": np.nan}
    switches = int((t["trend"] != t["trend"].shift(1)).iloc[1:].sum())
    return {"valid_days": n,
            "pct_up": 100 * (t["trend"] == "up").mean(), "pct_down": 100 * (t["trend"] == "down").mean(),
            "pct_calm": 100 * (t["vol"] == "calm").mean(), "pct_volatile": 100 * (t["vol"] == "volatile").mean(),
            "trend_switches_per_year": switches / (n / periods_per_year)}


def build_regimes(cfg: dict[str, Any], loader: Loader | None = None,
                  mask_fn: Callable[[pd.DataFrame, dict[str, Any]], pd.Series] | None = None,
                  report_folder: Path | None = None) -> tuple[dict[str, pd.DataFrame], pd.DataFrame, pd.DataFrame]:
    """Regimes for all the tickers of the study (selection window only, never load_lock).

    Returns (tables per ticker, summary, last row per ticker) and, if a folder is given,
    saves regimes_summary.csv and regimes_latest.csv.
    """
    from tsystem.data import store

    loader = loader or store.load_selection
    mask_fn = mask_fn or store.in_selection_mask
    end = pd.Timestamp(cfg["settings"]["windows"]["selection_end"])
    ppy = cfg["settings"]["asset_study"]["periods_per_year"]
    tables: dict[str, pd.DataFrame] = {}
    summary, latest = [], []
    for ticker in cfg["settings"]["universe"]["study_tickers"]:
        try:
            df = loader(ticker, cfg)
        except (FileNotFoundError, OSError):
            continue
        df = df.loc[df.index <= end]  # never beyond selection_end
        tab = regime_table(df, cfg)
        mask = mask_fn(df, cfg)
        tables[ticker] = tab
        summary.append({"ticker": ticker, **regime_summary(tab, mask, ppy)})
        last = tab.iloc[-1]
        latest.append({"ticker": ticker, "date": tab.index[-1].date(), "trend": last["trend"],
                       "vol": last["vol"], "size_factor": last["size_factor"], "valid": bool(last["valid"])})
    if not tables:
        raise FileNotFoundError("No processed data: run scripts/prepare_data.py first.")
    overview = pd.DataFrame(summary).set_index("ticker")
    recent = pd.DataFrame(latest).set_index("ticker")
    if report_folder is not None:
        overview.to_csv(report_folder / "regimes_summary.csv")
        recent.to_csv(report_folder / "regimes_latest.csv")
    return tables, overview, recent
