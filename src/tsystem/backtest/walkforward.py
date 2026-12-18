"""Walk-forward with fixed parameters (prompt 12.4, gate G4).

An overall result can hide a single good season. Here the selection window is split into
consecutive, non-overlapping segments of walkforward.test_months months and we look at how
the strategy does, with the parameters ALREADY FIXED in the card, in each segment. Nothing is
recalibrated (periodic recalibration is another test: prompt 13.4).

For every segment:
- the earlier data only warms up the indicators; the account starts flat (cash only);
- signals born BEFORE the start of the segment do not open positions: a signal already on at the
  close of the day before the start stays ignored until it returns to 0 (then a new signal
  counts normally);
- the segment ends at the last session of the period: positions still open are valued at the
  close («end of test»), with no exit cost.
Outcome of the segment: «evaluable» if it has at least min_trades_per_segment trades; «passed» if
evaluable with positive net return AND profit factor > 1. DECLARED EXCEPTION: a segment with no
losses and positive return counts as passed (it is the only exception to the rule «not computable =
not passed» of gate G1). Otherwise «failed» or «not evaluable».
G4: passed if the evaluable segments are at least min_segments AND the passed ones are at least
min_pass_pct% of the evaluable ones; with fewer than min_segments evaluable segments: «failed:
insufficient data» (never ignored). The last incomplete segment is discarded and declared.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

import pandas as pd

from tsystem.backtest.acceptance import require_validated_backtester
from tsystem.backtest.metrics import computable, max_drawdown, profit_factor, total_return
from tsystem.backtest.validation import _card, _functions, strategy_backtest
from tsystem.learning.experiment_log import log_experiment


def segments(cfg: dict[str, Any]) -> tuple[list[tuple[pd.Timestamp, pd.Timestamp]], str | None]:
    """Consecutive segments [start, end] of test_months months inside the selection window.

    Returns (segments, note): the note declares the last incomplete segment, if discarded.
    """
    windows = cfg["settings"]["windows"]
    start = pd.Timestamp(date.fromisoformat(str(windows["selection_start"])))
    window_end = pd.Timestamp(date.fromisoformat(str(windows["selection_end"])))
    months = int(cfg["settings"]["walkforward"]["test_months"])
    segs, note = [], None
    while start <= window_end:
        end = start + pd.DateOffset(months=months) - pd.Timedelta(days=1)
        if end > window_end:
            note = (f"Last incomplete segment discarded: {start.date()} → {window_end.date()} "
                    f"(less than {months} months).")
            break
        segs.append((start, end))
        start = end + pd.Timedelta(days=1)
    return segs, note


def _without_old_signals(function: Callable, start: pd.Timestamp) -> Callable:
    """Wraps a signal function: a signal already on before `start` stays off until
    it returns to 0. It does not look at the future: it only uses the signal up to each date."""
    def wrapped(df: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
        out = function(df, params).copy()
        s = out["signal"].fillna(0)
        before = s[s.index < start]
        if len(before) and before.iloc[-1] > 0:
            after = s[s.index >= start]
            zeros = after[after <= 0]
            old_end = zeros.index[0] if len(zeros) else None
            mask = (s.index >= start) & ((s.index < old_end) if old_end is not None else True)
            out.loc[mask, "signal"] = 0.0
        return out
    return wrapped


def _segment_outcome(r: Any, minimum: int) -> dict[str, Any]:
    n = len(r.trades)
    ret = total_return(r.equity, r.initial_capital)
    pf = profit_factor(r.trades)
    dd = float(max_drawdown(r.equity)["value"])
    note = ""
    if n < minimum:
        outcome = "not evaluable"
    else:
        pf_ok = computable(pf) and pf > 1
        if not computable(pf) and pf.reason == "no losses" and ret > 0:
            pf_ok, note = True, "no losses with positive return: counts as passed (declared exception)"
        outcome = "passed" if (ret > 0 and pf_ok) else "failed"
    return {"trades": n, "net_return_pct": ret, "profit_factor": pf if computable(pf) else str(pf),
            "max_drawdown_pct": dd, "outcome": outcome, "note": note}


def walkforward_test(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                     signal_functions: dict[str, Callable] | None = None, root=None,
                     log: bool = True) -> dict[str, Any]:
    """Runs the walk-forward and returns the segment table, the outcome of G4 and the worst segment."""
    require_validated_backtester(root)
    wf = cfg["settings"]["walkforward"]
    card = _card(strategy)
    functions = _functions(signal_functions)
    segs, discard_note = segments(cfg)
    reference = data[str(card["tickers"][0]).upper()].index
    rows = []
    for start, end in segs:
        days = reference[(reference >= start) & (reference <= end)]
        if len(days) < 2:
            rows.append({"start": start.date(), "end": end.date(), "trades": 0, "net_return_pct": None,
                         "profit_factor": "not computable (no sessions)", "max_drawdown_pct": None,
                         "outcome": "not evaluable", "note": "no sessions in the segment"})
            continue
        # Only the rule of THIS strategy is wrapped. Iterating the whole map would miss the «custom:<id>» types,
        # which are resolved on request (strategies/sleeves.py) and are not listed in it.
        seg_functions = {card["type"]: _without_old_signals(functions[card["type"]], days[0])}
        r = strategy_backtest(card, cfg, data, signal_functions=seg_functions, start=days[0], end=days[-1])
        rows.append({"start": start.date(), "end": end.date(),
                     **_segment_outcome(r, int(wf["min_trades_per_segment"]))})
    table = pd.DataFrame(rows)
    evaluable = table[table["outcome"] != "not evaluable"] if len(table) else table
    n_eval = len(evaluable)
    passed = int((evaluable["outcome"] == "passed").sum()) if n_eval else 0
    pct = passed / n_eval * 100 if n_eval else 0.0
    if n_eval < int(wf["min_segments"]):
        outcome = "failed: insufficient data"
    elif pct >= float(wf["min_pass_pct"]):
        outcome = "passed"
    else:
        outcome = "failed"
    worst = None
    if len(table) and table["net_return_pct"].notna().any():
        row = table.loc[table["net_return_pct"].astype(float).idxmin()]
        worst = {"start": row["start"], "end": row["end"], "net_return_pct": float(row["net_return_pct"])}
    notes = [n for n in [discard_note] if n]
    if (table.get("note", pd.Series(dtype=str)) != "").any():
        notes.append("At least one segment without losses was counted as passed (declared exception).")
    if log:
        log_experiment(cfg, f"{card['id']}:walkforward", "selection",
                       f"{wf['test_months']} months per segment; fixed parameters", outcome,
                       f"{passed}/{n_eval} evaluable segments passed", root=root)
    return {"strategy": card["id"], "outcome": outcome, "table": table, "evaluable": n_eval,
            "passed": passed, "pct_passed": pct, "worst": worst, "notes": notes,
            "thresholds": {"min_segments": wf["min_segments"], "min_pass_pct": wf["min_pass_pct"],
                           "min_trades_per_segment": wf["min_trades_per_segment"]}}
