"""Position sizing (prompt 10.1): from signals to weights, from weights to shares.

A «weight» is the share of the account value invested in a ticker (0.10 = 10%).
Rules: no leverage (sum of weights <= 1, the rest is cash); separate shares for core and
sleeves; on volatile days the sleeves are reduced by regimes.volatile_size_factor;
no sleeve without a stop.

CONSISTENCY NOTE: target_weights serves sizing and the teaching examples. The SINGLE
SOURCE of the weights used by the backtest and the operating system will be portfolio/allocation.assemble_components
followed by risk/limits.apply_limits (prompts 13.3 and 15.1): do not use target_weights in their place.

TEACHING EXAMPLE (made-up numbers, not a recommendation). Account 10,000; sleeves 30%,
at most 3 sleeves; stop 5%; maximum loss per trade 0.5%.
- Calm day: weight = 0.30 / 3 × 1 × 1.0 = 0.10; cap = 0.5 / 5 = 0.10 → weight 0.10 → 1,000.
  With price 95: shares = integer part of 1,000 / 95 = 10 → value 950.
- Volatile day (factor 0.5): weight = 0.10 × 0.5 = 0.05 → 500 → 5 shares at 95 → value 475.
If the stop were 10%, the cap would be 0.5 / 10 = 0.05: even on a calm day the weight would be 0.05.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd

SMALL_WARNING = "position too small for this account: it is not opened"


def _missing(x: Any) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def core_params(cfg: dict[str, Any]) -> dict[str, Any]:
    """Card of the core from strategies.yaml (engine and safe at the first level, as in prompt 8.1)."""
    core = (cfg.get("strategies") or {}).get("core") or {}
    return {**(core.get("params") or {}), **{k: v for k, v in core.items() if k != "params"}}


def core_weight(core_target_row: pd.Series | dict[str, Any], cfg: dict[str, Any],
                size_factor: float | None = None) -> dict[str, float]:
    """Weight of the core for a date: {ticker: allocation.core_pct / 100} on the engine or on the safe asset.

    core_target_row has «target» ("engine" or "safe") and «valid». If the target is not valid
    (warm-up) the core stays in cash: when in doubt, do not trade.
    The tickers come from the core card (engine and safe).
    """
    params = core_params(cfg)
    if not bool(core_target_row.get("valid", False)):
        return {}
    target = core_target_row.get("target")
    if target not in ("engine", "safe"):
        raise ValueError(f"Unknown core target: {target!r} (expected 'engine' or 'safe').")
    ticker = params.get(target)
    if not ticker:
        raise ValueError(f"The core card does not give the '{target}' ticker (it is chosen in prompt 13.1).")
    weight = float(cfg["settings"]["allocation"]["core_pct"]) / 100
    if cfg["settings"]["sizing"]["vol_factor_on_core"]:
        if _missing(size_factor):
            return {}
        weight *= float(size_factor)
    return {str(ticker).upper(): weight}


def sleeve_weight(signal: float, size_factor: float, stop_pct: float | None, cfg: dict[str, Any]) -> float:
    """Weight of a sleeve = (sleeves_pct/100) / max_sleeves × signal × volatility factor.

    Cap from the maximum loss: weight <= max_risk_per_trade_pct / stop_pct (both in %).
    Example: 0.5 / 5 = 0.10, i.e. with a 5% stop no more than 10% of the account.
    Stop missing or zero → error: no sleeve without a stop.
    Volatility factor missing (regime not yet known) → weight 0: when in doubt, do not trade.
    """
    if _missing(stop_pct) or float(stop_pct) <= 0:
        raise ValueError("Stop missing or equal to zero: no sleeve can trade without a stop (stop_pct).")
    if _missing(signal) or _missing(size_factor):
        return 0.0
    alloc = cfg["settings"]["allocation"]
    base = (float(alloc["sleeves_pct"]) / 100) / int(alloc["max_sleeves"])
    weight = base * float(signal) * float(size_factor)
    cap = float(cfg["risk"]["max_risk_per_trade_pct"]) / float(stop_pct)
    return max(0.0, min(weight, cap))


def target_weights(core_target: pd.DataFrame | None,
                   sleeve_signals: dict[str, dict[str, pd.DataFrame | pd.Series]],
                   regimes: dict[str, pd.DataFrame],
                   cfg: dict[str, Any]) -> dict[str, Any]:
    """Weights for every date, separated by component and aggregated by ticker.

    sleeve_signals: {sleeve id: {ticker: DataFrame with a «signal» column (or Series)}}.
    regimes: {ticker: regime_table with a «size_factor» column}.
    Each row uses only the values of that same date: no future information.
    If a sleeve has several tickers, its share is split equally among the declared
    tickers (so the sleeves stay within allocation.sleeves_pct).

    Returns {"core": DataFrame date×ticker, "sleeves": {id: DataFrame date×ticker},
    "aggregate": DataFrame date×ticker, "messages": [texts]}.
    """
    messages: list[str] = []
    cards = {s["id"]: s for s in (cfg.get("strategies") or {}).get("sleeves") or []}
    dates = pd.DatetimeIndex([])
    if core_target is not None:
        dates = dates.union(core_target.index)
    for per_ticker in sleeve_signals.values():
        for series in per_ticker.values():
            dates = dates.union(series.index)

    def factor(ticker: str, day: pd.Timestamp) -> float | None:
        tab = regimes.get(ticker)
        if tab is None or day not in tab.index:
            return None
        v = tab.at[day, "size_factor"]
        return None if pd.isna(v) else float(v)

    # Core
    core_rows: dict[pd.Timestamp, dict[str, float]] = {}
    if core_target is not None:
        params = core_params(cfg)
        for day, row in core_target.iterrows():
            tic = params.get(row.get("target"), "")
            core_rows[day] = core_weight(row, cfg, factor(str(tic).upper(), day))
    core_columns: list[str] = []
    if core_target is not None:
        core_columns = [str(params[k]).upper() for k in ("engine", "safe") if params.get(k)]
    # fixed columns (engine and safe always present): the output does not depend on which dates exist
    core = (pd.DataFrame.from_dict(core_rows, orient="index")
            .reindex(index=dates, columns=core_columns).fillna(0.0))

    # Sleeves
    sleeves: dict[str, pd.DataFrame] = {}
    for ident, per_ticker in sleeve_signals.items():
        stop = (cards.get(ident) or {}).get("stop_pct")
        share = 1 / max(1, len(per_ticker))
        columns = {}
        for ticker, series in per_ticker.items():
            signal = series["signal"] if isinstance(series, pd.DataFrame) else series
            columns[ticker.upper()] = pd.Series(
                [sleeve_weight(signal.get(g, math.nan) if g in signal.index else math.nan,
                               factor(ticker.upper(), g), stop, cfg) * share for g in dates], index=dates)
        sleeves[ident] = pd.DataFrame(columns, index=dates).fillna(0.0)

    components = [core, *sleeves.values()]
    all_tickers = sorted({c for comp in components for c in comp.columns})
    components = [c.reindex(columns=all_tickers, fill_value=0.0) for c in components]
    if not all_tickers or len(dates) == 0:
        empty = pd.DataFrame(index=dates)
        return {"core": empty, "sleeves": {k: empty for k in sleeves}, "aggregate": empty, "messages": messages}

    # Shared tickers: the weights add up
    present = sum((c > 0).astype(int) for c in components)
    for ticker in all_tickers:
        n = int((present[ticker] > 1).sum())
        if n:
            messages.append(f"{ticker}: present in several components on {n} dates; the weights add up.")

    # Cap per ticker: reduces proportionally the components of that ticker
    cap = float(cfg["risk"]["max_ticker_pct"]) / 100
    aggregate = sum(components)
    ticker_cut = (cap / aggregate.where(aggregate > cap)).fillna(1.0)
    if (ticker_cut < 1).any().any():
        n = int((ticker_cut < 1).any(axis=1).sum())
        messages.append(f"Cap per ticker ({cap:.0%}) applied on {n} dates.")
    components = [c * ticker_cut for c in components]

    # No leverage: overall sum <= 1
    total = sum(components).sum(axis=1)
    cut = (1 / total.where(total > 1)).fillna(1.0)
    if (cut < 1).any():
        messages.append(f"Sum of weights above 1 on {int((cut < 1).sum())} dates: everything reduced proportionally.")
    components = [c.mul(cut, axis=0) for c in components]

    core_f, *sleeves_f = components
    return {"core": core_f, "sleeves": dict(zip(sleeves.keys(), sleeves_f)),
            "aggregate": sum(components), "messages": messages}


def to_shares(weights: dict[str, float] | pd.Series, prices: dict[str, float] | pd.Series,
              equity: float, cfg: dict[str, Any]) -> pd.DataFrame:
    """WHOLE shares = integer part of (weight × equity / price). Orders are never rounded up.

    Returns one row per ticker (weight, price, shares, value, warning); the remaining
    cash is in `attrs["cash"]`.
    """
    if equity is None or float(equity) <= 0:
        raise ValueError("The account value (equity) must be positive.")
    minimum = float(cfg["settings"]["sizing"]["min_order_value"])
    rows = []
    for ticker, weight in dict(weights).items():
        weight = float(weight)
        if weight < 0:
            raise ValueError(f"{ticker}: negative weight ({weight}); the system does not open short positions.")
        if weight == 0:
            continue
        price = dict(prices).get(ticker)
        if _missing(price) or float(price) <= 0:
            raise ValueError(f"{ticker}: price missing or not valid; when in doubt no shares are computed.")
        shares = math.floor(weight * float(equity) / float(price))
        value = shares * float(price)
        warning = ""
        if shares == 0 or value < minimum:
            warning, shares, value = SMALL_WARNING, 0, 0.0
        rows.append({"ticker": ticker, "weight": weight, "price": float(price), "shares": shares,
                     "value": value, "warning": warning})
    table = pd.DataFrame(rows, columns=["ticker", "weight", "price", "shares", "value", "warning"])
    table.attrs["cash"] = float(equity) - float(table["value"].sum())
    return table
