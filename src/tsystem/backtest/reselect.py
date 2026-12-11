"""Test of the quarterly re-selection (prompt 13.4): does the METHOD for choosing sleeves beat chance?

Question: «what if I chose well by luck?». The procedure is simulated: at each end of period
(reselect.interval_months), with only the data available UP TO THAT DATE, the choice of sleeves
is redone and kept for the following period. The resulting account is compared with:
(a) the account with fixed selection (final choice of 13.2, if any), (b) the core alone, (c) reselect.random_draws
random choices (fixed seed) among the same candidates, with the same number of sleeves per period and
the same switching costs.

Method (SIMPLIFIED version of 13.2, sleeves only; the core stays fixed):
- admission with only the trades CLOSED up to the date: positive net return, profit factor > 1
  (with no losses and positive profit it counts as > 1), at least validation.min_trades × (months of history /
  months of the selection window) trades;
- sequential selection with the rules of 13.2 (minimum improvement, only one sleeve per ticker,
  maximum correlation, maximum number of sleeves) on the daily profits up to the date.

Why there is no future information: the profit on day t of each candidate depends only on the data
up to t (guaranteed by the acceptance test 11.3) and the choice uses ONLY the profits up to the date; the
«poison» test proves it.

DECLARED approximations: the daily profits come from independent backtests of each
candidate, not from a single account; switches mid-trade are not simulated (the profit of a sleeve
enters or leaves the account from the day after the choice date); each seat (slot) that changes occupant pays
a round trip, 2 × costs.cost_per_side_pct / 100, on the slot share (allocation.sleeves_pct /
max_sleeves of the account at the date): a conservative approximation. It is a test of the METHOD, not an estimate of
the return.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from tsystem.backtest.metrics import computable, return_over_drawdown

PROFIT_COLUMN = "net_profit"


def rebalance_dates(index: pd.DatetimeIndex, cfg: dict[str, Any]) -> list[pd.Timestamp]:
    """Last trading day of each period of interval_months, after min_history_months from the start."""
    rs = cfg["settings"]["reselect"]
    start = index[0] + pd.DateOffset(months=int(rs["min_history_months"]))
    dates, boundary = [], start
    while boundary <= index[-1]:
        before = index[index <= boundary]
        if len(before) and before[-1] >= start - pd.Timedelta(days=7) and before[-1] < index[-1]:
            if not dates or before[-1] > dates[-1]:
                dates.append(before[-1])
        boundary = boundary + pd.DateOffset(months=int(rs["interval_months"]))
    return dates


def _rdd(pnl: pd.Series, capital: float, ppy: int) -> float:
    equity = capital + pnl.cumsum()
    if (equity <= 0).any():
        return math.nan
    v = return_over_drawdown(equity, ppy, capital)
    return float(v) if computable(v) else math.nan


def _admitted(trades: pd.DataFrame, when: pd.Timestamp, minimum: float) -> bool:
    # «end of test» trades have the last day as exit, always after every choice date: they do not count
    closed = trades[pd.to_datetime(trades["exit_date"]) <= when]
    if len(closed) < minimum or len(closed) == 0:
        return False
    p = closed[PROFIT_COLUMN].astype(float)
    losses = -p[p < 0].sum()
    pf_ok = (p[p > 0].sum() / losses > 1) if losses > 0 else p.sum() > 0
    return bool(p.sum() > 0 and pf_ok)


def select_at(when: pd.Timestamp, pnl: pd.DataFrame, trades: dict[str, pd.DataFrame], tickers: dict[str, str],
              core_pnl: pd.Series, cfg: dict[str, Any], capital: float, start: pd.Timestamp,
              has_core: bool) -> list[str]:
    """The choice at the date, with ONLY the data up to the date."""
    s = cfg["settings"]
    months = (when - start).days / 30.4375
    window_months = max(1e-9, (pd.Timestamp(s["windows"]["selection_end"]) -
                               pd.Timestamp(s["windows"]["selection_start"])).days / 30.4375)
    minimum = float(s["validation"]["min_trades"]) * months / window_months
    ppy = int(s["metrics"]["periods_per_year"])
    past = pnl.loc[:when]
    base = core_pnl.loc[:when]
    candidates = [c for c in pnl.columns if _admitted(trades[c], when, minimum)]
    chosen: list[str] = []
    base_rdd = _rdd(base, capital, ppy) if has_core else math.nan
    threshold, max_corr = float(s["selection"]["min_improvement_pct"]), float(s["selection"]["max_sleeve_corr"])
    while len(chosen) < int(s["allocation"]["max_sleeves"]):
        taken = {tickers[x] for x in chosen}
        best = []
        for c in candidates:
            if c in chosen or tickers[c] in taken:
                continue
            a = past[c]
            corr = [float(a.corr(past[x])) for x in chosen if a.std() > 0 and past[x].std() > 0]
            if corr and max(corr) > max_corr:
                continue
            rdd = _rdd(base + past[chosen + [c]].sum(axis=1), capital, ppy)
            if math.isnan(rdd):
                continue
            if not has_core and not chosen:
                ok = rdd > 0              # empty account: the first one improves by definition (absolute metrics)
            else:
                ok = (not math.isnan(base_rdd) and base_rdd > 0 and (rdd - base_rdd) / abs(base_rdd) * 100 >= threshold)
            if ok:
                best.append((rdd, c))
        if not best:
            break
        base_rdd, pick = max(best)
        chosen.append(pick)
    return chosen


def _account(choices: dict[pd.Timestamp, list[str]], pnl: pd.DataFrame, core_pnl: pd.Series,
             cfg: dict[str, Any], capital: float) -> tuple[pd.Series, int]:
    """Daily profit of the re-selected account from the day after the first date; number of slot switches."""
    s = cfg["settings"]
    slot_share = float(s["allocation"]["sleeves_pct"]) / 100 / int(s["allocation"]["max_sleeves"])
    round_trip = 2 * float(s["costs"]["cost_per_side_pct"]) / 100
    dates = sorted(choices)
    total = pd.Series(0.0, index=pnl.index[pnl.index > dates[0]])
    previous: list[str] = []
    switches = 0
    equity = capital + core_pnl.loc[:dates[0]].sum()   # approximate equity at the first date (core only)
    for i, d in enumerate(dates):
        end = dates[i + 1] if i + 1 < len(dates) else pnl.index[-1]
        period = (pnl.index > d) & (pnl.index <= end)
        choice = choices[d]
        n = max(len(set(choice) - set(previous)), len(set(previous) - set(choice)))
        switches += n
        daily = core_pnl[period] + (pnl.loc[period, choice].sum(axis=1) if choice else 0.0)
        if n and period.any():
            first = pnl.index[period][0]
            daily.loc[first] -= n * slot_share * equity * round_trip
        total.loc[daily.index] = daily
        equity += float(daily.sum())
        previous = choice
    return total, switches


def reselect_from_pnl(pnl: pd.DataFrame, trades: dict[str, pd.DataFrame], tickers: dict[str, str],
                      cfg: dict[str, Any], core_pnl: pd.Series | None = None, fixed: list[str] | None = None,
                      capital: float | None = None) -> dict[str, Any]:
    """The test on the daily profit of the candidates only (pure function, reads no files)."""
    s, rs = cfg["settings"], cfg["settings"]["reselect"]
    capital = float(capital if capital is not None else s["account"]["starting_capital"])
    ppy = int(s["metrics"]["periods_per_year"])
    has_core = core_pnl is not None
    core = (core_pnl if has_core else pd.Series(0.0, index=pnl.index)).reindex(pnl.index).fillna(0.0)
    dates = rebalance_dates(pnl.index, cfg)
    if not dates:
        return {"outcome": "not evaluable", "reason": "history too short for at least one re-selection",
                "selections": pd.DataFrame(), "percentile": math.nan}
    choices = {d: select_at(d, pnl, trades, tickers, core, cfg, capital, pnl.index[0], has_core) for d in dates}
    account, switches = _account(choices, pnl, core, cfg, capital)
    method_rdd = _rdd(account, capital, ppy)
    rng = np.random.default_rng(int(rs["seed"]))
    candidates = list(pnl.columns)
    random_rdds = []
    for _ in range(int(rs["random_draws"])):
        sc = {}
        for d in dates:
            order = list(rng.permutation(candidates))
            choice, taken = [], set()
            for c in order:
                if len(choice) == len(choices[d]):
                    break
                if tickers[c] not in taken:
                    choice.append(c)
                    taken.add(tickers[c])
            sc[d] = choice
        random_rdds.append(_rdd(_account(sc, pnl, core, cfg, capital)[0], capital, ppy))
    random_arr = np.array(random_rdds, dtype=float)
    valid = random_arr[~np.isnan(random_arr)]
    percentile = float((valid < method_rdd).mean() * 100) if len(valid) and not math.isnan(method_rdd) else math.nan
    period = account.index
    fixed_rdd = None
    if fixed:
        fixed_rdd = _rdd(core.loc[period] + pnl.loc[period, fixed].sum(axis=1), capital, ppy)
    core_only = _rdd(core.loc[period], capital, ppy) if has_core else math.nan
    threshold = float(rs["min_beat_random_pct"])
    if math.isnan(percentile):
        outcome, reason = "not evaluable", "return/drawdown of the method or of the random choices not computable"
    elif percentile >= threshold:
        outcome, reason = "passed", f"the method beats {percentile:.1f}% of the random choices (threshold {threshold:.0f}%)"
    else:
        outcome, reason = "failed", (f"the method beats only {percentile:.1f}% of the random choices (threshold "
                                     f"{threshold:.0f}%): the choice of sleeves is no more informative than chance")
    selections = pd.DataFrame([{"date": d, "chosen": ", ".join(v) or "(none)", "n": len(v)} for d, v in choices.items()])
    return {"outcome": outcome, "reason": reason, "percentile": percentile, "method_rdd": method_rdd,
            "random_rdds": random_arr, "fixed_rdd": fixed_rdd, "core_only_rdd": core_only, "switches": switches,
            "periods_without_sleeves": int((selections["n"] == 0).sum()), "selections": selections,
            "method_equity": capital + account.cumsum(), "choices": choices}


def reselect_test(cfg: dict[str, Any], data: dict[str, pd.DataFrame], cards: list[dict[str, Any]] | None = None,
                  fixed: list[str] | None = None, signal_functions=None, root=None, log: bool = True) -> dict[str, Any]:
    """Runs ONCE the backtest of each candidate on the selection window and then the method test."""
    from tsystem.backtest.acceptance import require_validated_backtester
    from tsystem.backtest.satellite_search import core_component, work_cards
    from tsystem.backtest.validation import strategy_backtest
    from tsystem.learning.experiment_log import log_experiment
    require_validated_backtester(root)
    cards = work_cards(cfg) if cards is None else cards
    if len(cards) < 2:
        return {"outcome": "not evaluable", "reason": f"at least 2 candidates with tickers are needed, found {len(cards)}",
                "selections": pd.DataFrame(), "percentile": math.nan}
    results = {c["id"]: strategy_backtest(c, cfg, data, signal_functions=signal_functions) for c in cards}
    pnl = pd.DataFrame({k: r.pnl_by_component.iloc[:, 0] for k, r in results.items()}).fillna(0.0)
    trades = {k: r.trades for k, r in results.items()}
    core = core_component(cfg, data)
    core_pnl = None
    if core is not None:
        from tsystem.backtest.engine import run_backtest
        rc = run_backtest([core], {t: data[t] for t in core.weights.columns}, cfg, start=pnl.index[0], end=pnl.index[-1])
        core_pnl = rc.pnl_by_component["core"]
    out = reselect_from_pnl(pnl, trades, {c["id"]: c["ticker"] for c in cards}, cfg, core_pnl, fixed)
    if log:
        log_experiment(cfg, "method:reselection", "selection", f"{len(cards)} candidates", out["outcome"],
                       out["reason"][:200], root=root)
    return out
