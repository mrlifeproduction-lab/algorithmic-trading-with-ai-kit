"""Single source of the target weights (prompt 14.4).

Golden rule: backtest and paper trading decide with the SAME code. This module computes, for a decision
date (the close that just happened), the same weights that the backtest uses for that date:

    portfolio/allocation.assemble_components  →  requested weights (core and active sleeves)
    risk/limits.apply_limits                  →  approved weights (the risk level can only reduce)

compute_target_weights is a PURE function: it reads no file, does not call the broker and writes nothing.
The data are cut at the decision date, so nothing later than that date can influence the result.
tests/test_pipeline_consistency.py proves that the weights equal those of the backtest on sample dates.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pandas as pd

from tsystem.analysis.regimes import regime_table
from tsystem.execution import state as st
from tsystem.portfolio.allocation import SignalFunctions, assemble_components, needed_tickers
from tsystem.risk.limits import apply_limits


class DataNotFresh(RuntimeError):
    """The last date of the data is not the expected last session: when in doubt, no orders."""


@dataclass
class PipelineResult:
    """Result of compute_target_weights for one decision date."""

    as_of: str
    requested: dict[str, Any]
    approved: dict[str, Any]
    decision: str                                   # ok / reduced / reductions_only / pause
    reasons: list[tuple[str, str]]
    metrics: dict[str, float | None]
    regimes: dict[str, dict[str, Any]]              # ticker -> {"trend", "vol"}
    explanation: dict[str, list[str]]               # component -> lines in plain English
    messages: list[str] = field(default_factory=list)


def _day(value: date | pd.Timestamp | str) -> pd.Timestamp:
    return pd.Timestamp(value).normalize()


def check_freshness(data: dict[str, pd.DataFrame], expected_session: date | pd.Timestamp | str,
                    tickers: list[str] | None = None) -> None:
    """Raises DataNotFresh if the last date of a ticker differs from the expected last session.

    «Different» includes both older (data not downloaded yet) and newer (wrong expectation): in both cases
    the decision would not be about the close we think it is. Missing tickers count as not fresh.
    """
    expected = _day(expected_session)
    wanted = sorted(tickers if tickers is not None else data)
    bad: list[str] = []
    for t in wanted:
        df = data.get(t)
        if df is None or df.empty:
            bad.append(f"{t}: no data")
        elif _day(df.index[-1]) != expected:
            bad.append(f"{t}: last date {_day(df.index[-1]).date()} instead of {expected.date()}")
    if bad:
        raise DataNotFresh("Data not up to date for the last expected session: " + "; ".join(bad)
                           + ". No orders are built.")


def _cut(data: dict[str, pd.DataFrame], as_of: pd.Timestamp, tickers: list[str]) -> dict[str, pd.DataFrame]:
    """Data cut at as_of INCLUDED. Raises DataNotFresh if a needed ticker is missing or ends before as_of."""
    cut: dict[str, pd.DataFrame] = {}
    for t in tickers:
        if t not in data:
            raise DataNotFresh(f"{t}: data missing, needed by the account. No orders are built.")
        df = data[t].loc[:as_of]
        if df.empty or _day(df.index[-1]) != as_of:
            last = "none" if df.empty else str(_day(df.index[-1]).date())
            raise DataNotFresh(f"{t}: no bar on {as_of.date()} (last available: {last}). No orders are built.")
        cut[t] = df
    return cut


def _requested_at(components: list[Any], day: pd.Timestamp) -> dict[str, Any]:
    """Requested weights of the day in the structure of risk/limits. A missing (NaN) weight counts as 0."""
    weights: dict[str, Any] = {"core": {}, "sleeves": {}}
    for c in components:
        row: dict[str, float] = {}
        for t in c.weights.columns:
            v = float(c.weights.at[day, t]) if day in c.weights.index else 0.0
            row[t] = v if math.isfinite(v) and v > 0 else 0.0
        if c.id == "core":
            weights["core"] = row
        else:
            weights["sleeves"][c.id] = row
    return weights


def _holdings(state: dict[str, Any], closes: dict[str, float], equity: float | None) -> dict[str, Any] | None:
    """Current weights per component from the state (shares × last close / equity). None if not computable."""
    if equity is None or not math.isfinite(float(equity)) or float(equity) <= 0:
        return None
    holdings: dict[str, Any] = {"core": {}, "sleeves": {}}
    for p in state.get("positions", []):
        shares = int(p.get("shares") or 0)
        price = closes.get(p["ticker"])
        if shares <= 0:
            continue
        if price is None or not math.isfinite(price) or price <= 0:
            return None  # a position without a price: the weight is unknown, the risk module pauses
        weight = shares * price / float(equity)
        target = holdings["core"] if p["component"] == "core" else holdings["sleeves"].setdefault(p["component"], {})
        target[p["ticker"]] = target.get(p["ticker"], 0.0) + weight
    return holdings


def _cap_suspended(requested: dict[str, Any], holdings: dict[str, Any] | None, suspended: list[str],
                   messages: list[str]) -> dict[str, Any]:
    """«Reductions only» (prompt 17.1): a suspended sleeve cannot open or increase a position.

    Its target weight is limited to the weight it holds now; exits by signal and the stops are unchanged.
    The action can only REDUCE (min of the two). If the holdings are not known the requested weights are kept
    (the risk module pauses in that case) and a message says so.
    """
    sleeves = {k: dict(v) for k, v in requested["sleeves"].items()}
    for ident in suspended:
        if ident not in sleeves:
            continue
        if holdings is None:
            messages.append(f"{ident} is suspended but the holdings are not known: requested weights kept.")
            continue
        held = holdings["sleeves"].get(ident, {})
        for t, w in sleeves[ident].items():
            sleeves[ident][t] = min(float(w), float(held.get(t, 0.0)) * (1 + 1e-9))
        messages.append(f"{ident} is suspended: reductions only (no new entries).")
    return {"core": requested["core"], "sleeves": sleeves}


def _apply_ramp(requested: dict[str, Any], ramp: dict[str, Any], index: pd.DatetimeIndex, day: pd.Timestamp,
                messages: list[str]) -> dict[str, Any]:
    """Gradual entry (prompt 17.2): the weights of a new sleeve are multiplied by a factor <= 1 for a few sessions.

    It can only REDUCE the size. Pure: the sessions used are counted on the dates of the data.
    """
    sleeves = {k: dict(v) for k, v in requested["sleeves"].items()}
    for ident, entry in ramp.items():
        if ident not in sleeves:
            continue
        factor = min(1.0, st.ramp_factor(entry, index, day))
        if factor < 1.0:
            sleeves[ident] = {t: float(w) * factor for t, w in sleeves[ident].items()}
            messages.append(f"{ident} is in gradual entry: size x {factor:g}.")
    return {"core": requested["core"], "sleeves": sleeves}


def _explain(requested: dict[str, Any], approved: dict[str, Any],
             regimes: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """One plain-English line per ticker of each component: weight requested, approved and regime."""
    out: dict[str, list[str]] = {}
    items = [("core", requested["core"], approved["core"])]
    items += [(ident, w, approved["sleeves"].get(ident, {})) for ident, w in requested["sleeves"].items()]
    for comp, req, app in items:
        lines = []
        for t in sorted(req):
            r, a = float(req[t]), float(app.get(t, 0.0))
            reg = regimes.get(t, {})
            context = f"trend {reg.get('trend')}, volatility {reg.get('vol')}"
            if r <= 0:
                lines.append(f"{t}: no position requested ({context}).")
            elif a < r - 1e-12:
                lines.append(f"{t}: requested {r:.2%}, approved {a:.2%} after the risk limits ({context}).")
            else:
                lines.append(f"{t}: requested and approved {a:.2%} ({context}).")
        out[comp] = lines
    return out


def compute_target_weights(as_of: date | pd.Timestamp | str, data: dict[str, pd.DataFrame],
                           state: dict[str, Any], equity_state: dict[str, Any] | None, cfg: dict[str, Any],
                           signal_functions: SignalFunctions | None = None) -> PipelineResult:
    """Target weights for the decision date as_of (the close that just happened). Pure function.

    - data: {ticker: table with open/high/low/close/volume}; they are cut at as_of included.
    - state: execution state (only the positions are read, to know the current weights).
    - equity_state: {"equity_today", "equity_previous_close", "equity_account_peak"} as in risk/limits.
    - signal_functions: only for tests with synthetic signals; None = the real ones of the registry.
    Raises DataNotFresh if a needed ticker has no bar on as_of, EmptyAccount if there is nothing to assemble.
    """
    day = _day(as_of)
    tickers = needed_tickers(cfg)
    cut = _cut(data, day, tickers)
    components, messages = assemble_components(cfg, cut, signal_functions)
    requested = _requested_at(components, day)
    regimes: dict[str, dict[str, Any]] = {}
    for t in tickers:
        row = regime_table(cut[t], cfg).iloc[-1]
        regimes[t] = {"trend": None if pd.isna(row["trend"]) else str(row["trend"]),
                      "vol": None if pd.isna(row["vol"]) else str(row["vol"])}
    closes = {t: float(df["close"].iloc[-1]) for t, df in cut.items()}
    equity = (equity_state or {}).get("equity_today")
    holdings = _holdings(state, closes, equity)
    messages = list(messages)
    ramp = state.get("ramp") or {}
    if ramp:
        index = next(iter(cut.values())).index
        requested = _apply_ramp(requested, ramp, index, day, messages)
    suspended = [c for c in state.get("suspended_components", []) if isinstance(c, str)]
    # a sleeve in state «review» can only reduce (prompt 17.1), even if the evening cycle has not suspended it yet
    suspended += [s["id"] for s in (cfg.get("strategies") or {}).get("sleeves") or []
                  if s.get("state") == "review" and s["id"] not in suspended]
    if suspended:
        requested = _cap_suspended(requested, holdings, suspended, messages)
    outcome = apply_limits(requested, holdings, equity_state, cfg)
    return PipelineResult(
        as_of=str(day.date()), requested=requested, approved=outcome.approved, decision=outcome.decision,
        reasons=list(outcome.reasons), metrics=dict(outcome.metrics), regimes=regimes,
        explanation=_explain(requested, outcome.approved, regimes), messages=messages)
