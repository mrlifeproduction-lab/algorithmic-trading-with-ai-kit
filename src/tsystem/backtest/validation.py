"""Backtest of a single strategy and neighbor test (prompt 12.2).

Backtest of a strategy: it uses the SAME path as the system (signals/rules.py through the
sleeve map, regimes, portfolio/sizing.target_weights, engine.run_backtest), with only that
strategy in the account. The data passed is that of store.load_selection: the account starts on
the first day of the selection window; the warm-up only serves the indicators.

Neighbor test: an «optimal» parameter found by searching among many values is almost always luck.
ONE parameter at a time is changed by ±step_pct% (steps neighbors.steps) and we look at whether the
result holds («hill») or collapses («peak»).
Why one at a time and not the full grid: with k parameters and 2 steps the full grid
costs 3^k − 1 backtests (26 with 3 parameters), one at a time only 2k (6): every neighbor is a
trial that increases the risk of fooling yourself, so as few as possible are run.
Only the numeric parameters in the card's `params`: the stop (stop_pct) is a risk limit
decided in prompt 10.1, not a parameter of the rule, and it is not varied here.
"""
from __future__ import annotations

import copy
import math
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.analysis.regimes import regime_table
from tsystem.backtest.acceptance import require_validated_backtester
from tsystem.backtest.engine import BacktestResult, Component, run_backtest
from tsystem.backtest.metrics import computable, return_over_drawdown
from tsystem.backtest.minimum_checks import PASSED, all_passed, minimum_checks
from tsystem.data.store import in_selection_mask
from tsystem.learning.experiment_log import log_experiment
from tsystem.portfolio.sizing import target_weights

SignalFunctions = dict[str, Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]]


def _functions(signal_functions: SignalFunctions | None) -> SignalFunctions:
    if signal_functions is not None:
        return signal_functions
    from tsystem.strategies.sleeves import SIGNAL_FUNCTIONS
    return SIGNAL_FUNCTIONS


def _card(strategy: Any) -> dict[str, Any]:
    """Accepts a SleeveStrategy (attribute info) or directly the card dictionary."""
    card = dict(getattr(strategy, "info", strategy))
    if not card.get("tickers"):
        raise ValueError(f"The strategy «{card.get('id')}» has no tickers filled in: nothing to test.")
    return card


def strategy_backtest(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                      cost_multiplier: float = 1.0, signal_functions: SignalFunctions | None = None,
                      start: pd.Timestamp | None = None, end: pd.Timestamp | None = None) -> BacktestResult:
    """Backtest of the strategy (sleeve) alone on the selection window, costs included.

    Optional start/end narrow the simulated period (used by the walk-forward); by
    default the selection window given by cfg is used.
    """
    card = _card(strategy)
    functions = _functions(signal_functions)
    if card["type"] not in functions:
        raise NotImplementedError(f"Type «{card['type']}» has no rules in signals/rules.py.")
    tickers = [str(t).upper() for t in card["tickers"]]
    missing = [t for t in tickers if t not in data]
    if missing:
        raise KeyError(f"The prices of {', '.join(missing)} are missing for the strategy {card['id']}.")
    signals = {card["id"]: {t: functions[card["type"]](data[t], card["params"]) for t in tickers}}
    regimes = {t: regime_table(data[t], cfg) for t in tickers}
    calc_cfg = copy.deepcopy(cfg)
    calc_cfg["strategies"] = {"core": None, "sleeves": [card]}
    weights = target_weights(None, signals, regimes, calc_cfg)
    component = Component(card["id"], weights["sleeves"][card["id"]], card.get("stop_pct"))
    reference = data[tickers[0]]
    mask = in_selection_mask(reference, cfg)
    if not mask.any():
        raise ValueError("The data does not cover the selection window.")
    first = start if start is not None else reference.index[mask][0]
    last = end if end is not None else reference.index[mask][-1]
    return run_backtest([component], {t: data[t] for t in tickers}, cfg, start=first, end=last,
                        cost_multiplier=cost_multiplier)


def build_neighbors(params: dict[str, Any], cfg: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Neighbors: ONE numeric parameter at a time, value × (1 + step × step_pct/100).

    Integers are rounded to the integer; duplicate neighbors or neighbors equal to the base are discarded.
    Returns (neighbors, messages): each neighbor is {"parameter", "step", "value", "params"}.
    """
    nb = cfg["settings"]["neighbors"]
    neighbors, messages = [], []
    for name, base in params.items():
        if isinstance(base, bool) or not isinstance(base, (int, float)):
            continue
        seen = set()
        for step in nb["steps"]:
            value = base * (1 + step * float(nb["step_pct"]) / 100)
            if isinstance(base, int):
                value = int(round(value))
            if value == base or value in seen:
                messages.append(f"{name}: neighbor {value} (step {step:+d}) discarded: equal to the base or duplicate.")
                continue
            if isinstance(base, int) and value < 1 <= base:
                messages.append(f"{name}: neighbor {value} (step {step:+d}) discarded: it must stay at least 1.")
                continue
            seen.add(value)
            new_params = dict(params)
            new_params[name] = value
            neighbors.append({"parameter": name, "step": step, "value": value, "params": new_params})
    return neighbors, messages


def _rdd(result: BacktestResult, cfg: dict[str, Any]) -> float:
    v = return_over_drawdown(result.equity, int(cfg["settings"]["metrics"]["periods_per_year"]),
                             result.initial_capital)
    return float(v) if computable(v) else math.nan


def neighbors_test(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                   signal_functions: SignalFunctions | None = None, root=None,
                   log: bool = True) -> dict[str, Any]:
    """Neighbor test on a strategy. Requires the backtester acceptance test (prompt 11.3).

    Outcome «hill» if the % of neighbors that pass ALL seven checks is >= min_pass_pct AND the
    median of their return/drawdown is >= min_median_ratio_pct% of that of the base;
    otherwise «peak». If the return/drawdown of the base is not computable or not positive:
    «peak», with a note. Every neighbor tried is recorded in docs/experiments.csv.
    """
    require_validated_backtester(root)
    nb = cfg["settings"]["neighbors"]
    card = _card(strategy)
    base = strategy_backtest(card, cfg, data, signal_functions=signal_functions)
    base_checks = minimum_checks(base, cfg)
    base_rdd = _rdd(base, cfg)
    rows = [{"parameter": "(base)", "step": 0, "value": "", "trades": len(base.trades),
             "return_drawdown": base_rdd, "checks_passed": int((base_checks["outcome"] == PASSED).sum()),
             "all_passed": all_passed(base_checks)}]
    neighbors, messages = build_neighbors(card.get("params") or {}, cfg)
    for neighbor in neighbors:
        variant = {**card, "params": neighbor["params"]}
        r = strategy_backtest(variant, cfg, data, signal_functions=signal_functions)
        checks = minimum_checks(r, cfg)
        rdd = _rdd(r, cfg)
        rows.append({"parameter": neighbor["parameter"], "step": neighbor["step"], "value": neighbor["value"],
                     "trades": len(r.trades), "return_drawdown": rdd,
                     "checks_passed": int((checks["outcome"] == PASSED).sum()),
                     "all_passed": all_passed(checks)})
        if log:
            log_experiment(cfg, f"{card['id']}:neighbor", "selection",
                           f"{neighbor['parameter']}={neighbor['value']}", "done",
                           f"{len(r.trades)} trades; checks passed {rows[-1]['checks_passed']}/7",
                           root=root)
    table = pd.DataFrame(rows)
    only_neighbors = table.iloc[1:]
    notes = list(messages)
    if only_neighbors.empty:
        outcome, pct, median_pct = "peak", 0.0, math.nan
        notes.append("No neighbor can be built: stability cannot be shown.")
    else:
        pct = float(only_neighbors["all_passed"].mean() * 100)
        median = float(np.nanmedian(only_neighbors["return_drawdown"].astype(float))) \
            if only_neighbors["return_drawdown"].notna().any() else math.nan
        if not (base_rdd > 0):
            median_pct = math.nan
            outcome = "peak"
            notes.append("Return/drawdown of the base not computable or not positive: outcome «peak».")
        else:
            median_pct = median / base_rdd * 100 if not math.isnan(median) else math.nan
            hill = pct >= nb["min_pass_pct"] and not math.isnan(median_pct) \
                and median_pct >= nb["min_median_ratio_pct"]
            outcome = "hill" if hill else "peak"
    return {"strategy": card["id"], "outcome": outcome, "table": table, "base_checks": base_checks,
            "pct_neighbors_passed": pct, "median_ratio_pct": median_pct,
            "thresholds": {"min_pass_pct": nb["min_pass_pct"], "min_median_ratio_pct": nb["min_median_ratio_pct"]},
            "trials": len(neighbors), "notes": notes}
