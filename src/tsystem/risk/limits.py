"""Risk limits (prompt 10.2): the last filter before the orders. IT CAN ONLY REDUCE.

For each ticker and component the approved weight is <= the requested one and >= 0; no new
ticker; the sum does not exceed max_total_exposure_pct / 100. Every reduction has a written reason.
Sales and reductions are always allowed.

Rules, in this order:
a) PAUSE: daily loss > pause_daily_loss_pct or drawdown > pause_drawdown_pct
   → no increase: only values not above the current weights are approved.
b) NEW ENTRIES BLOCKED: daily loss > soft_daily_loss_pct → the sleeves do not
   exceed the current weights; the core is not touched.
c) CAP PER ORDER: the weight increase of a ticker does not exceed max_order_pct / 100 of the account
   (the value of each order is derived from the weights: |weight change| × equity_today).
d) CAP PER TICKER: the sum of the weights of a ticker does not exceed max_ticker_pct / 100.
e) EXPOSURE CAP: the sum of the weights does not exceed max_total_exposure_pct / 100.
Account data missing → «pause» (fail-safe). This module only DECIDES: the pause
file and the safe stop are the job of prompts 15.x.

Terms. Daily loss = (yesterday's equity − today's equity) / yesterday's equity, in %.
Drawdown = fall from the account's historical peak: (peak − today) / peak, in %.
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any

Weights = dict[str, Any]   # {"core": {ticker: weight}, "sleeves": {id: {ticker: weight}}}
EPS = 1e-12


@dataclass
class RiskOutcome:
    """Result of apply_limits."""
    approved: Weights
    decision: str                      # "ok", "reduced", "reductions_only", "pause"
    reasons: list[tuple[str, str]] = field(default_factory=list)   # (code, text)
    metrics: dict[str, float | None] = field(default_factory=dict)


def _components(weights: Weights) -> list[tuple[tuple[str, ...], dict[str, float]]]:
    """List (component key, weight dictionary) for core and sleeves."""
    items = [(("core",), weights.setdefault("core", {}))]
    for ident, d in weights.setdefault("sleeves", {}).items():
        items.append((("sleeves", ident), d))
    return items


def _per_ticker(weights: Weights) -> dict[str, float]:
    total: dict[str, float] = {}
    for _, d in _components(weights):
        for t, w in d.items():
            total[t] = total.get(t, 0.0) + float(w)
    return total


def _current_per_component(requested: Weights, holdings: dict[str, Any] | None) -> Weights:
    """Current weights in the same structure as requested.

    If holdings is already split by component it is used as it is; if it is only per ticker, the current
    weight of a ticker is split among the components in proportion to what they request.
    holdings missing → everything 0 (unknown positions: no increase can be justified).
    """
    current: Weights = {"core": {t: 0.0 for t in requested["core"]},
                        "sleeves": {i: {t: 0.0 for t in d} for i, d in requested["sleeves"].items()}}
    if not holdings:
        return current
    if "core" in holdings or "sleeves" in holdings:
        for key, d in _components(current):
            source = holdings.get("core", {}) if key == ("core",) else \
                holdings.get("sleeves", {}).get(key[1], {})
            for t in d:
                d[t] = max(0.0, float(source.get(t, 0.0) or 0.0))
        return current
    requested_tot = _per_ticker(requested)
    for key, d in _components(current):
        origin = requested["core"] if key == ("core",) else requested["sleeves"][key[1]]
        for t in d:
            tot = requested_tot.get(t, 0.0)
            now = max(0.0, float(holdings.get(t, 0.0) or 0.0))
            if tot > 0:
                d[t] = now * float(origin[t]) / tot
            elif key == ("core",):
                d[t] = now
    return current


def _valid_number(x: Any) -> bool:
    try:
        return x is not None and math.isfinite(float(x)) and float(x) > 0
    except (TypeError, ValueError):
        return False


def apply_limits(requested: Weights, holdings: dict[str, Any] | None, equity_state: dict[str, Any] | None,
                 cfg: dict[str, Any]) -> RiskOutcome:
    """Applies the risk limits to the requested weights. See the module docstring."""
    r = cfg["risk"]
    req = copy.deepcopy(requested) if requested else {}
    req.setdefault("core", {})
    req.setdefault("sleeves", {})
    for _, d in _components(req):
        for t, w in d.items():
            if w is None or not math.isfinite(float(w)) or float(w) < 0:
                raise ValueError(f"Requested weight not valid for {t}: {w!r} (expected a number >= 0).")
            d[t] = float(w)
    approved = copy.deepcopy(req)
    current = _current_per_component(req, holdings)
    reasons: list[tuple[str, str]] = []
    decision = "ok"

    state = equity_state or {}
    today, yesterday, peak = (state.get("equity_today"), state.get("equity_previous_close"),
                              state.get("equity_account_peak"))
    metrics: dict[str, float | None] = {"daily_loss_pct": None, "drawdown_pct": None}

    def freeze(sleeves_only: bool) -> bool:
        changed = False
        for key, d in _components(approved):
            if sleeves_only and key == ("core",):
                continue
            cur = current["core"] if key == ("core",) else current["sleeves"][key[1]]
            for t in d:
                new = min(d[t], cur.get(t, 0.0))
                if new < d[t] - EPS:
                    changed = True
                d[t] = new
        return changed

    if not (_valid_number(today) and _valid_number(yesterday) and _valid_number(peak)) or holdings is None:
        freeze(sleeves_only=False)
        reasons.append(("MISSING_DATA", "Account data not available: safety pause, no increase."))
        decision = "pause"
    else:
        today, yesterday, peak = float(today), float(yesterday), max(float(peak), float(today))
        loss = max(0.0, (yesterday - today) / yesterday * 100)
        drawdown = max(0.0, (peak - today) / peak * 100)
        metrics = {"daily_loss_pct": loss, "drawdown_pct": drawdown}
        # a) pause
        if loss > float(r["pause_daily_loss_pct"]) or drawdown > float(r["pause_drawdown_pct"]):
            freeze(sleeves_only=False)
            reasons.append(("PAUSE", f"Daily loss {loss:.2f}% or drawdown {drawdown:.2f}% beyond the pause "
                                     f"thresholds ({r['pause_daily_loss_pct']}% / {r['pause_drawdown_pct']}%): "
                                     "only reductions and exits."))
            decision = "pause"
        # b) new entries of the sleeves blocked
        elif loss > float(r["soft_daily_loss_pct"]):
            freeze(sleeves_only=True)
            reasons.append(("REDUCTIONS_ONLY", f"Daily loss {loss:.2f}% beyond {r['soft_daily_loss_pct']}%: "
                                               "no new entry or increase of the sleeves; core unchanged."))
            decision = "reductions_only"

    # c) cap per order (only on increases)
    order_cap = float(r["max_order_pct"]) / 100
    tot_cur, tot_app = _per_ticker(current), _per_ticker(approved)
    for t, w in tot_app.items():
        increase = w - tot_cur.get(t, 0.0)
        if increase > order_cap + EPS:
            f = (tot_cur.get(t, 0.0) + order_cap) / w
            for _, d in _components(approved):
                if t in d:
                    d[t] *= f
            reasons.append(("ORDER_CAP", f"{t}: order of {increase:.1%} of the account beyond {order_cap:.0%}; "
                                         "increase reduced to the maximum allowed."))

    # d) cap per ticker
    ticker_cap = float(r["max_ticker_pct"]) / 100
    for t, w in _per_ticker(approved).items():
        if w > ticker_cap + EPS:
            f = ticker_cap / w
            for _, d in _components(approved):
                if t in d:
                    d[t] *= f
            reasons.append(("TICKER_CAP", f"{t}: weight {w:.1%} beyond {ticker_cap:.0%}; components reduced "
                                          "proportionally."))

    # e) exposure cap
    exposure_cap = float(r["max_total_exposure_pct"]) / 100
    total = sum(_per_ticker(approved).values())
    if total > exposure_cap + EPS:
        f = exposure_cap / total
        for _, d in _components(approved):
            for t in d:
                d[t] *= f
        reasons.append(("EXPOSURE_CAP", f"Exposure {total:.1%} beyond {exposure_cap:.0%}; everything reduced "
                                        "proportionally."))

    if decision == "ok" and reasons:
        decision = "reduced"
    _check_invariants(req, approved, exposure_cap)
    return RiskOutcome(approved=approved, decision=decision, reasons=reasons, metrics=metrics)


def _check_invariants(requested: Weights, approved: Weights, exposure_cap: float) -> None:
    """Internal error if the module had increased something: it must never happen."""
    comp_r = dict(_components(requested))
    comp_a = dict(_components(approved))
    if comp_r.keys() != comp_a.keys():
        raise AssertionError("Invariant violated: components different from the requested ones.")
    for key, d in comp_a.items():
        if d.keys() != comp_r[key].keys():
            raise AssertionError(f"Invariant violated: new or missing tickers in {key}.")
        for t, w in d.items():
            if w < -EPS or w > comp_r[key][t] + 1e-9:
                raise AssertionError(f"Invariant violated for {t} in {key}: approved {w}, "
                                     f"requested {comp_r[key][t]}.")
    if sum(_per_ticker(approved).values()) > exposure_cap + 1e-9:
        raise AssertionError("Invariant violated: total exposure beyond the cap.")
