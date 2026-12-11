"""Generators of SYNTHETIC prices for the backtester acceptance test (prompt 11.3).

Made-up, deterministic prices (fixed seed), for which we know the right answer.
Construction of every day t:
  open_t  = close_{t−1} × (1 + gap_t)          overnight gap, zero mean, std = 0.3 × daily_vol
  close_t = open_t × (1 + intraday_t)          move of the day, std = sqrt(1 − 0.09) × daily_vol
In this way the total close-to-close variability is about daily_vol, and the overnight gap
exposes an engine that executed at the close of t instead of at the open of t+1.
High and low: high = max(open, close) × (1 + |noise|), low = min(open, close) × (1 − |noise|).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

GAP_SHARE = 0.3          # std of the overnight gap as a fraction of daily_vol
INITIAL_PRICE = 100.0
START = "2000-01-03"


def _series(n_days: int, daily_vol: float, seed: int, drift: float = 0.0,
            extra_intraday: np.ndarray | None = None) -> pd.DataFrame:
    if n_days < 2:
        raise ValueError("At least 2 days are needed.")
    if daily_vol <= 0:
        raise ValueError("daily_vol must be positive.")
    rng = np.random.default_rng(seed)
    gap_vol = GAP_SHARE * daily_vol
    day_vol = math.sqrt(1 - GAP_SHARE ** 2) * daily_vol
    gap = rng.normal(0.0, gap_vol, n_days)
    gap[0] = 0.0
    intraday = rng.normal(drift, day_vol, n_days)
    if extra_intraday is not None:
        intraday = intraday + extra_intraday
    shadow = np.abs(rng.normal(0.0, 0.3 * daily_vol, (2, n_days)))
    opens = np.empty(n_days)
    closes = np.empty(n_days)
    previous = INITIAL_PRICE
    for t in range(n_days):
        opens[t] = previous * (1 + gap[t])
        closes[t] = opens[t] * (1 + intraday[t])
        previous = closes[t]
    high = np.maximum(opens, closes) * (1 + shadow[0])
    low = np.minimum(opens, closes) * (1 - shadow[1])
    index = pd.bdate_range(START, periods=n_days)
    return pd.DataFrame({"open": opens, "high": high, "low": low, "close": closes,
                         "volume": 1_000_000.0}, index=index)


def random_walk(n_days: int, daily_vol: float, seed: int, drift: float = 0.0) -> pd.DataFrame:
    """Pure noise (with an optional daily `drift` on the move of the day)."""
    return _series(n_days, daily_vol, seed, drift)


def spaced_events(n_days: int, n_events: int, min_gap: int, seed: int, first: int = 1,
                  last_margin: int = 0) -> np.ndarray:
    """Event days chosen IN ADVANCE and at random, at least `min_gap` days apart.

    They do not depend on prices. The events lie between `first` and n_days − 1 − last_margin.
    """
    rng = np.random.default_rng(seed)
    space = n_days - 1 - last_margin - first
    free = space - (n_events - 1) * min_gap
    if free < n_events:
        raise ValueError("Too many events for the length of the series.")
    chosen = np.sort(rng.choice(free, size=n_events, replace=False))
    return first + chosen + np.arange(n_events) * min_gap


def planted_edge(n_days: int, daily_vol: float, event_days: np.ndarray | list[int], hold_days: int,
                 extra_daily_return: float, seed: int) -> tuple[pd.DataFrame, pd.Series]:
    """Like random_walk, but on days t+1 … t+hold_days after each event the move of the day
    receives an extra `extra_daily_return` (the «planted edge»).

    Returns (prices, signals): signals is 1 on the event days and 0 elsewhere, decided at the
    close of the event. The events are chosen beforehand and do not depend on prices.
    """
    extra = np.zeros(n_days)
    events = np.asarray(event_days, dtype=int)
    for e in events:
        extra[e + 1:min(n_days, e + 1 + hold_days)] += extra_daily_return
    prices = _series(n_days, daily_vol, seed, 0.0, extra)
    signals = pd.Series(0, index=prices.index, dtype=int)
    signals.iloc[events] = 1
    return prices, signals


def hold_weights(signals: pd.Series, hold_days: int, weight: float) -> pd.Series:
    """Target weights: `weight` from the event day for hold_days closes, then 0.

    With an event at the close of t: entry at the open of t+1, weight 0 decided at the close of
    t+hold_days, exit at the open of t+hold_days+1. The position lives through the day moves
    of days t+1 … t+hold_days (the ones with the planted edge).
    """
    weights = np.zeros(len(signals))
    for e in np.flatnonzero(signals.to_numpy() == 1):
        weights[e:e + hold_days] = weight
    return pd.Series(weights, index=signals.index)


def multi_ticker(tickers: list[str], n_days: int, daily_vol: float, seed: int) -> dict[str, pd.DataFrame]:
    """Several tickers with identical calendars (different, repeatable seeds)."""
    return {t: random_walk(n_days, daily_vol, seed + i) for i, t in enumerate(tickers)}
