"""Monte Carlo on the trades (prompt 12.5, gate G5).

The backtest follows ONE order of trades only: with a different order (same trades, different
sequence) the drawdown could have been much worse. Here the trades already obtained are shuffled many times.

SIMPLIFYING ASSUMPTION (declared): the trades are treated as independent of each other. In the market
this is not always true: periods of clustered losses make the real risk larger.

Returns used: account_return_pct of every trade (net return in % of the account at the close
before the entry, prompt 11.1), selection window.
- Simulation 1 (shuffling without replacement): n_runs permutations; equity = product
  of (1 + r) in the order obtained; maximum drawdown of each. The final return is identical
  for all permutations (the product does not depend on the order): only the path changes.
- Simulation 2 (bootstrap, with replacement): n_runs samples of the same number of trades;
  % of samples with positive final return and percentiles 5, 50, 95.
G5: passed if the 95th percentile of the drawdown (sim. 1), in absolute value, is <=
montecarlo.max_dd_p95_pct AND the % of positive samples (sim. 2) is >= montecarlo.min_positive_pct.
With fewer than validation.min_trades trades: «failed: few trades».
Worst drawdown tested = maximum between the backtest drawdown and the 95th percentile (prompt 17.1).
"""
from __future__ import annotations

from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.backtest.acceptance import require_validated_backtester
from tsystem.backtest.metrics import max_drawdown
from tsystem.backtest.validation import _card, strategy_backtest
from tsystem.learning.experiment_log import log_experiment

ASSUMPTION = ("The trades are treated as independent of each other: in the market this is not always true, and "
              "periods of clustered losses make the real risk larger than the one estimated here.")


def path_drawdown_pct(returns: np.ndarray) -> float:
    """Maximum drawdown in % (negative or zero) of the curve 1 × Π(1 + r), starting from 1."""
    curve = np.concatenate([[1.0], np.cumprod(1.0 + np.asarray(returns, dtype=float))])
    peaks = np.maximum.accumulate(curve)
    return float((curve / peaks - 1.0).min() * 100)


def simulate(returns_pct: np.ndarray | list[float], n_runs: int, seed: int) -> dict[str, Any]:
    """The two simulations on per-trade returns in % of the account. Deterministic given the seed."""
    r = np.asarray(returns_pct, dtype=float) / 100
    rng = np.random.default_rng(seed)
    dd = np.empty(n_runs)
    perm_finals = np.empty(n_runs)
    for i in range(n_runs):
        perm = rng.permutation(r)
        dd[i] = path_drawdown_pct(perm)
        perm_finals[i] = (np.prod(1 + perm) - 1) * 100
    samples = rng.choice(r, size=(n_runs, len(r)), replace=True)
    finals = (np.prod(1 + samples, axis=1) - 1) * 100
    dd_abs = np.abs(dd)
    return {
        "drawdown_pct": dd, "permutation_finals_pct": perm_finals, "bootstrap_finals_pct": finals,
        "dd_median": float(np.median(dd_abs)), "dd_p95": float(np.percentile(dd_abs, 95)),
        "dd_max": float(dd_abs.max()),
        "positive_pct": float((finals > 0).mean() * 100),
        "final_p5": float(np.percentile(finals, 5)), "final_p50": float(np.percentile(finals, 50)),
        "final_p95": float(np.percentile(finals, 95)),
    }


def montecarlo_test(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                    signal_functions: dict[str, Callable] | None = None, root=None,
                    log: bool = True) -> dict[str, Any]:
    """Monte Carlo on the trades of the strategy backtest; outcome of gate G5."""
    require_validated_backtester(root)
    mc = cfg["settings"]["montecarlo"]
    minimum = int(cfg["settings"]["validation"]["min_trades"])
    card = _card(strategy)
    r = strategy_backtest(card, cfg, data, signal_functions=signal_functions)
    returns = r.trades["account_return_pct"].astype(float).to_numpy() if len(r.trades) else np.array([])
    dd_backtest = abs(float(max_drawdown(r.equity)["value"]))
    out: dict[str, Any] = {"strategy": card["id"], "n_trades": len(returns), "dd_backtest": dd_backtest,
                           "assumption": ASSUMPTION, "thresholds": {"max_dd_p95_pct": mc["max_dd_p95_pct"],
                                                                    "min_positive_pct": mc["min_positive_pct"],
                                                                    "min_trades": minimum},
                           "n_runs": mc["n_runs"], "seed": mc["seed"]}
    if len(returns) < minimum:
        out.update(outcome="failed: few trades", sim=None, worst_dd_tested=dd_backtest)
    else:
        sim = simulate(returns, int(mc["n_runs"]), int(mc["seed"]))
        ok = sim["dd_p95"] <= float(mc["max_dd_p95_pct"]) and sim["positive_pct"] >= float(mc["min_positive_pct"])
        out.update(outcome="passed" if ok else "failed", sim=sim,
                   worst_dd_tested=max(dd_backtest, sim["dd_p95"]))
    if log:
        log_experiment(cfg, f"{card['id']}:montecarlo", "selection",
                       f"n_runs={mc['n_runs']}; seed={mc['seed']}", out["outcome"],
                       f"{len(returns)} trades; worst drawdown tested {out['worst_dd_tested']:.2f}%",
                       root=root)
    return out
