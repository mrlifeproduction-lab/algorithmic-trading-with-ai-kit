"""The complete account (prompt 13.3): core + active sleeves, measured and described.

Nothing is chosen here any more: what was chosen (13.1, 13.2) is assembled, measured with the
same metrics and compared with two benchmarks at the SAME exposure:
- «engine only»: the core engine always invested with weight allocation.core_pct / 100;
- «core only»: the core alone (without sleeves).

Risk limits by ITERATED PASSES. The limits (risk/limits.apply_limits) depend on the state of the
account (loss of the day, drawdown, positions), which depends on the simulation, which depends on the weights.
We start from the requested weights, simulate, derive the state day by day from the curve obtained,
apply the limits again to the requested weights and repeat, at most MAX_ITERATIONS times
(EXAMPLE) or until the approved weights no longer change. The number of passes is declared.

Small account. With the initial capital and with 1/2 and 1/4 of it, we count how many entry orders
of the account would not be opened because of whole shares or minimum value (portfolio/sizing.to_shares),
using the equity of the simulation at that capital on the decision day and the closing price
(declared approximation: the real order is executed at the open of the next day).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.backtest.engine import BacktestResult, Component, run_backtest
from tsystem.backtest.metrics import computable, max_drawdown, metrics_table, return_over_drawdown, total_return
from tsystem.data.store import in_lock_mask, in_selection_mask
from tsystem.portfolio.allocation import EmptyAccount, active_core, assemble_components
from tsystem.portfolio.sizing import SMALL_WARNING, to_shares
from tsystem.risk.limits import apply_limits

MAX_ITERATIONS = 6           # EXAMPLE, declared
SMALL_ACCOUNT_FRACTIONS = (1.0, 0.5, 0.25)
INTERVENTION_COLUMNS = ["date", "decision", "reasons"]


@dataclass
class AccountReport:
    window: str
    result: BacktestResult
    metrics: pd.DataFrame
    contributions: pd.DataFrame
    correlations: pd.DataFrame
    benchmarks: dict[str, BacktestResult | None]
    small_account: pd.DataFrame
    risk_interventions: pd.DataFrame
    iterations: int
    converged: bool
    notes: list[str] = field(default_factory=list)


def _period(data: dict[str, pd.DataFrame], cfg: dict[str, Any], window: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    reference = data[sorted(data)[0]]
    mask = in_selection_mask(reference, cfg) if window == "selection" else in_lock_mask(reference, cfg)
    if not mask.any():
        raise ValueError(f"The data does not cover the «{window}» window.")
    return reference.index[mask][0], reference.index[mask][-1]


def _requested(components: list[Component], day: pd.Timestamp) -> dict[str, Any]:
    weights: dict[str, Any] = {"core": {}, "sleeves": {}}
    for c in components:
        row = {t: float(c.weights.at[day, t]) if day in c.weights.index else 0.0 for t in c.weights.columns}
        if c.id == "core":
            weights["core"] = row
        else:
            weights["sleeves"][c.id] = row
    return weights


def _with_limits(components: list[Component], r: BacktestResult, prices: dict[str, pd.DataFrame],
                 cfg: dict[str, Any]) -> tuple[list[Component], list[dict[str, Any]]]:
    """Applies the limits again to the REQUESTED weights using the account state derived from simulation r."""
    new = {c.id: c.weights.copy() for c in components}
    interventions = []
    peak = r.equity.cummax()
    previous = r.initial_capital
    for day in r.equity.index:
        today = float(r.equity[day])
        positions = r.positions.loc[day] if day in r.positions.index else pd.Series(dtype=float)
        holdings: dict[str, Any] = {"core": {}, "sleeves": {}}
        for key, shares in positions.items():
            comp, t = str(key).split(":", 1)
            weight = float(shares) * float(prices[t]["close"][day]) / today
            (holdings["core"] if comp == "core" else holdings["sleeves"].setdefault(comp, {}))[t] = weight
        state = {"equity_today": today, "equity_previous_close": previous,
                 "equity_account_peak": float(peak[day])}
        outcome = apply_limits(_requested(components, day), holdings, state, cfg)
        previous = today
        for c in components:
            if c.id not in new or day not in new[c.id].index:
                continue
            approved = outcome.approved["core"] if c.id == "core" else outcome.approved["sleeves"].get(c.id, {})
            for t, w in approved.items():
                new[c.id].at[day, t] = w
        if outcome.decision != "ok":
            interventions.append({"date": day, "decision": outcome.decision,
                                  "reasons": "; ".join(code for code, _ in outcome.reasons)})
    return [Component(c.id, new[c.id], c.stop_pct) for c in components], interventions


def backtest_with_limits(components: list[Component], prices: dict[str, pd.DataFrame], cfg: dict[str, Any],
                         start: pd.Timestamp, end: pd.Timestamp, initial_capital: float | None = None,
                         max_iter: int = MAX_ITERATIONS) -> tuple[BacktestResult, pd.DataFrame, int, bool]:
    """Backtest with the risk limits by iterated passes. Returns (result, interventions, passes, converged)."""
    current = components
    r = run_backtest(current, prices, cfg, start=start, end=end, initial_capital=initial_capital)
    interventions: list[dict[str, Any]] = []
    for step in range(1, max_iter + 1):
        new, interventions = _with_limits(components, r, prices, cfg)
        same = all(np.allclose(n.weights.to_numpy(), c.weights.reindex_like(n.weights).to_numpy(), atol=1e-12)
                   for n, c in zip(new, current))
        if same:
            return r, pd.DataFrame(interventions, columns=INTERVENTION_COLUMNS), step, True
        current = new
        r = run_backtest(current, prices, cfg, start=start, end=end, initial_capital=initial_capital)
    return r, pd.DataFrame(interventions, columns=INTERVENTION_COLUMNS), max_iter, False


def contributions(r: BacktestResult) -> pd.DataFrame:
    """Contribution of each component to the profit, in currency and in % of the total profit.

    The sum of the contributions equals the total profit (final equity − capital): an accounting
    identity, because the daily profit per component includes the costs paid.
    """
    total = float(r.equity.iloc[-1] - r.initial_capital)
    rows = []
    for comp in r.pnl_by_component.columns:
        value = float(r.pnl_by_component[comp].sum())
        rows.append({"component": comp, "profit": value,
                     "share_pct": value / total * 100 if total != 0 else float("nan")})
    rows.append({"component": "TOTAL", "profit": total, "share_pct": 100.0 if total != 0 else float("nan")})
    return pd.DataFrame(rows)


def small_account(components: list[Component], prices: dict[str, pd.DataFrame], cfg: dict[str, Any],
                  start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Entry orders that would NOT be opened with the initial capital, 1/2 and 1/4 (whole shares, minimum value)."""
    capital = float(cfg["settings"]["account"]["starting_capital"])
    rows = []
    for fraction in SMALL_ACCOUNT_FRACTIONS:
        cap = capital * fraction
        r = run_backtest(components, prices, cfg, start=start, end=end, initial_capital=cap)
        orders = not_opened = 0
        for c in components:
            weights = c.weights.reindex(r.equity.index).fillna(0.0)
            entries = (weights > 0) & (weights.shift(1, fill_value=0.0) <= 0)
            for day, row in entries.iterrows():
                for t in row.index[row.to_numpy()]:
                    orders += 1
                    q = to_shares({t: float(weights.at[day, t])}, {t: float(prices[t]["close"][day])},
                                  float(r.equity[day]), cfg)
                    if len(q) == 0 or (q["warning"] == SMALL_WARNING).any():
                        not_opened += 1
        rows.append({"capital": cap, "entry_orders": orders, "not_opened": not_opened,
                     "not_opened_pct": not_opened / orders * 100 if orders else float("nan")})
    return pd.DataFrame(rows)


def _engine_benchmark(cfg: dict[str, Any], prices: dict[str, pd.DataFrame], start, end) -> BacktestResult | None:
    core = active_core(cfg)
    if core is None:
        return None
    e = str(core["engine"]).upper()
    share = float(cfg["settings"]["allocation"]["core_pct"]) / 100
    weights = pd.DataFrame({e: share}, index=prices[e].index)
    return run_backtest([Component("engine_only", weights, None)], {e: prices[e]}, cfg, start=start, end=end)


def _market_filter(cfg: dict[str, Any], with_market_filter: bool, notes: list[str]) -> None:
    if not with_market_filter:
        return
    flt = cfg["settings"].get("market_filter")
    if flt is None:
        raise ValueError("Market filter not defined: run prompt 7.2.")
    if not flt.get("enabled", False):
        notes.append("Market filter requested but market_filter.enabled is false: NOT applied.")
        return
    raise NotImplementedError("The market filter is not yet connected (signals/rules.apply_market_filter, "
                              "optional part of prompt 13.3): it must be added and then the acceptance test 11.3 rerun.")


def run_account(cfg: dict[str, Any], window: str = "selection", with_market_filter: bool = False,
                data: dict[str, pd.DataFrame] | None = None,
                signal_functions: dict[str, Callable] | None = None, root=None) -> AccountReport:
    """Backtest of the account on the given window («selection» or «lock»).

    data: prices per ticker. For «selection», if missing, they are read with store.load_selection. For
    «lock» they must be PASSED (read with load_lock and the token of the access ledger): this
    function never reads the lock window by itself.
    """
    from tsystem.backtest.acceptance import require_validated_backtester
    from tsystem.portfolio.allocation import needed_tickers
    require_validated_backtester(root)
    if window not in ("selection", "lock"):
        raise ValueError("window must be «selection» or «lock».")
    notes: list[str] = []
    _market_filter(cfg, with_market_filter, notes)
    if data is None:
        if window == "lock":
            raise ValueError("For the lock window the data is passed already read with the token (load_lock).")
        from tsystem.data.store import load_selection
        data = {t: load_selection(t, cfg) for t in needed_tickers(cfg)}
    components, messages = assemble_components(cfg, data, signal_functions)
    notes += messages
    tickers = sorted({t for c in components for t in c.weights.columns})
    prices = {t: data[t] for t in tickers}
    start, end = _period(prices, cfg, window)
    r, interventions, passes, converged = backtest_with_limits(components, prices, cfg, start, end)
    notes.append(f"Risk limits applied in {passes} passes"
                 + ("" if converged else " (maximum reached without convergence: declared)") + ".")
    core_only = None
    if active_core(cfg) is not None:
        core_comp, _ = assemble_components(cfg, data, signal_functions, only_core=True)
        core_only = run_backtest(core_comp, {t: data[t] for t in core_comp[0].weights.columns}, cfg,
                                 start=start, end=end)
    else:
        notes.append("No core in the account: the «engine only» and «core only» benchmarks are not available.")
    return AccountReport(
        window=window, result=r, metrics=metrics_table(r, cfg), contributions=contributions(r),
        correlations=r.pnl_by_component.corr(), small_account=small_account(components, prices, cfg, start, end),
        benchmarks={"engine only": _engine_benchmark(cfg, data, start, end), "core only": core_only},
        risk_interventions=interventions, iterations=passes, converged=converged, notes=notes)


# ---------------------------------------------------------------- lock window of the account

DECISION = "account"
CRITERION_FILE = "docs/lock_criteria_account.md"
MIN_LOCK_SESSIONS = 60          # EXAMPLE: below this length the window is «too short»


def criterion_text() -> str:
    return ("In the lock window the net return of the account is positive AND its maximum drawdown is, in "
            "absolute value, not above that of the «engine only, always invested» benchmark. If the window "
            f"has fewer than {MIN_LOCK_SESSIONS} sessions or an active component does not have at least one trade, "
            "the outcome is «not decidable».")


def evaluate_lock(rep: AccountReport) -> tuple[str, str]:
    """Applies the criterion as it is."""
    r = rep.result
    if len(r.equity) < MIN_LOCK_SESSIONS:
        return "not decidable", f"window of {len(r.equity)} sessions, {MIN_LOCK_SESSIONS} are needed"
    without = [c for c in r.pnl_by_component.columns if (r.trades["component"] == c).sum() == 0]
    if without:
        return "not decidable", f"components without trades: {', '.join(without)}"
    bench = rep.benchmarks.get("engine only")
    if bench is None:
        return "not decidable", "«engine only» benchmark not available (no core)"
    ret = float(total_return(r.equity, r.initial_capital))
    dd, dd_bench = float(max_drawdown(r.equity)["value"]), float(max_drawdown(bench.equity)["value"])
    text = f"net return {ret:.2f}%, drawdown {dd:.2f}% against {dd_bench:.2f}% of the engine only"
    return ("passed" if ret > 0 and abs(dd) <= abs(dd_bench) else "failed"), text


def return_drawdown(r: BacktestResult, cfg: dict[str, Any]) -> float:
    v = return_over_drawdown(r.equity, int(cfg["settings"]["metrics"]["periods_per_year"]), r.initial_capital)
    return float(v) if computable(v) else float("nan")


def params_fingerprint(cfg: dict[str, Any]) -> str:
    """Fingerprint of the account composition: core and active sleeves with their parameters."""
    import json
    from tsystem.portfolio.allocation import active_sleeves
    return json.dumps({"core": active_core(cfg), "sleeves": active_sleeves(cfg),
                       "allocation": cfg["settings"]["allocation"]}, sort_keys=True, default=str)


def write_criterion(root=None):
    """Writes docs/lock_criteria_account.md BEFORE the read. It does not overwrite an existing criterion."""
    from tsystem.config.config import ROOT
    path = (root or ROOT) / CRITERION_FILE
    if path.exists():
        raise FileExistsError(f"{path.name} already exists: a written criterion is not rewritten.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([
        "# Criterion for the lock window — account", "",
        "## Purpose",
        "Final check of the assembled account (core + active sleeves), read ONLY once (prompt 13.3).", "",
        "## Success criterion (EXAMPLE values, decided beforehand)", criterion_text(), "",
        "## If it fails",
        "Nothing is tweaked: the outcome is recorded and decided with the criteria of chapter 17.", "",
        "**This criterion does not change after the read.** The file is pinned by a SHA-256 fingerprint in the "
        "access ledger.", ""]), encoding="utf-8")
    return path


def read_lock_once(cfg: dict[str, Any], root=None, signal_functions=None) -> dict[str, Any]:
    """ONE read of the lock window for the account, with the criterion already written."""
    from tsystem.config.config import ROOT
    from tsystem.data.lock_ledger import complete_read, request_read
    from tsystem.data.store import load_lock
    from tsystem.learning.experiment_log import log_experiment
    from tsystem.portfolio.allocation import needed_tickers
    base = root or ROOT
    if not (base / CRITERION_FILE).exists():
        raise FileNotFoundError(f"{CRITERION_FILE} is missing: the criterion is written BEFORE.")
    tickers = needed_tickers(cfg)
    if not tickers:
        raise EmptyAccount("The account is empty: there is nothing to read in the lock window.")
    token = request_read(cfg, DECISION, params_fingerprint(cfg), "final check of the account",
                         criterion_text(), CRITERION_FILE, root=root)
    data = {t: load_lock(t, cfg, token, root=root) for t in tickers}
    rep = run_account(cfg, window="lock", data=data, signal_functions=signal_functions, root=root)
    outcome, reason = evaluate_lock(rep)
    complete_read(cfg, token, f"{outcome}: {reason}", root=root)
    log_experiment(cfg, "account:lock_window", "lock", "account composition", outcome, reason, root=root)
    return {"outcome": outcome, "reason": reason, "report": rep}
