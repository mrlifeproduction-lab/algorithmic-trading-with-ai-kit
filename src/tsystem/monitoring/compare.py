"""Paper against backtest (prompt 16.2): «is the system doing what the backtest said it would do?»

The backtest is REDONE on the OPERATIONAL data (data/operational/), over the paper period, flat at the start, with the
same strategies, capital and costs of the configuration. Trades are matched one by one with the key
(component, ticker, signal date), the dates being normalised to text YYYY-MM-DD. Differences are classified in SIX groups:
FILL, TIMING, DATA, ROUNDING, LIMITS, UNCLEAR RULES. The judgement is only descriptive («in line», «to watch»,
«not explained») and uses the thresholds of settings.yaml / compare, written before seeing any result.

This module NEVER reads the lock window (no load_lock): the paper period is made of new data. The effects are ESTIMATES.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from tsystem.backtest.acceptance import require_validated_backtester
from tsystem.data import lock_ledger
from tsystem.execution.dry_run import load_operational
from tsystem.monitoring import dashboard, journal, snapshots

GROUPS = ("FILL", "TIMING", "DATA", "ROUNDING", "LIMITS", "UNCLEAR RULES")
IN_LINE, TO_WATCH, NOT_EXPLAINED = "in line", "to watch", "not explained"
END_OF_TEST = "end of test"
DATA_TOLERANCE = 1e-4        # relative difference of a close above which the bar is considered different
OVERLAP_WARNING = "period overlapping data already read: comparison less independent"


@dataclass
class CompareResult:
    start: str | None
    end: str | None
    pairs: pd.DataFrame
    unmatched: pd.DataFrame
    groups: pd.DataFrame
    summary: dict[str, Any]
    judgement: str
    reasons: list[str]
    warnings: list[str]
    equity: pd.DataFrame = field(default_factory=lambda: pd.DataFrame())


def _day(value: Any) -> str:
    """Date as text YYYY-MM-DD, whatever the input (text or timestamp): the only form used to match."""
    return str(pd.Timestamp(value).date())


def _signal_day(index: pd.DatetimeIndex, entry: Any) -> str:
    """Decision date of a backtest execution: the session before the execution day."""
    earlier = index[index < pd.Timestamp(entry)]
    return _day(earlier[-1]) if len(earlier) else _day(entry)


def real_trades(root: Path) -> pd.DataFrame:
    """Closed real trades with the signal date of their entry, from the journal."""
    jr = journal.read_journal(root)
    trades = journal.closed_trades(jr, snapshots.read_snapshots(root))
    if trades.empty:
        return trades.assign(signal_date=pd.Series(dtype=str))
    entries = jr[jr["kind"] == "entry"]
    sig = {(r["component"], r["ticker"], r["session_date"]): r["signal_date"] for _, r in entries.iterrows()}
    trades = trades.copy()
    trades["signal_date"] = [sig.get((r.component, r.ticker, r.entry_date), "") for r in trades.itertuples()]
    return trades


def _events_between(events: list[dict[str, Any]], first: str, last: str) -> list[dict[str, Any]]:
    out = []
    for e in events:
        t = dashboard._when(e)
        if t is not None and first <= str(t.date()) <= last:
            out.append(e)
    return out


def _cause_in_log(events: list[dict[str, Any]], first: str, last: str) -> tuple[str, str] | None:
    """Looks for a documented cause around a trade; LIMITS before DATA before TIMING. None if nothing is found."""
    window = _events_between(events, first, last)
    for e in window:
        code, msg, level = str(e.get("code", "")), str(e.get("message", "")), e.get("level")
        low = msg.lower()
        if "RECONCILE" in code and (level == "CRITICAL" or "block" in low):
            return "LIMITS", f"reconciliation block ({code}, {e.get('time_utc')})"
        if code in ("PAUSE_ON", "EVE_01_BLOCK") or "pause" in low:
            return "LIMITS", f"pause or block ({code}, {e.get('time_utc')})"
        if "too small for this account" in low:
            return "LIMITS", f"order discarded: too small for this account ({e.get('time_utc')})"
        if code == "EVE_09_RISK" and level in ("WARNING", "CRITICAL"):
            return "LIMITS", f"risk level intervention ({e.get('time_utc')})"
    for e in window:
        if str(e.get("code")) == "EVE_04_DATA" and e.get("level") in ("WARNING", "CRITICAL"):
            return "DATA", f"operational data problem ({e.get('time_utc')}): {e.get('message')}"
    for e in window:
        low = str(e.get("message", "")).lower()
        if e.get("level") in ("WARNING", "CRITICAL") and any(w in low for w in ("rejected", "canceled", "cancelled",
                                                                            "expired", "not found", "not executed")):
            return "TIMING", f"order rejected or not executed ({e.get('code')}, {e.get('time_utc')})"
    return None


def _data_differs(jr: pd.DataFrame, prices: dict[str, pd.DataFrame], comp: str, ticker: str, signal: str) -> str | None:
    """Evidence that the bar differs: the reference price written in the journal at the time against today's close."""
    rows = jr[(jr["component"] == comp) & (jr["ticker"] == ticker) & (jr["signal_date"] == signal)
              & jr["ref_price"].notna()]
    df = prices.get(ticker)
    if rows.empty or df is None:
        return None
    day = pd.Timestamp(signal)
    if day not in df.index:
        return f"the bar of {signal} is not in the operational data now"
    now_close = float(df.at[day, "close"])
    for ref in rows["ref_price"]:
        if abs(float(ref) - now_close) > DATA_TOLERANCE * abs(now_close):
            return f"close of {signal}: {float(ref):.4f} at the time, {now_close:.4f} now"
    return None


def _backtest(cfg: dict[str, Any], root: Path, start: pd.Timestamp, end: pd.Timestamp,
              signal_functions: dict[str, Any] | None):
    from tsystem.portfolio.account import backtest_with_limits
    from tsystem.portfolio.allocation import assemble_components, needed_tickers
    data = {t: load_operational(t, root) for t in needed_tickers(cfg)}
    components, _ = assemble_components(cfg, data, signal_functions)
    tickers = sorted({t for c in components for t in c.weights.columns})
    prices = {t: data[t] for t in tickers}
    result, _, _, _ = backtest_with_limits(components, prices, cfg, start, end)
    return result, data


def compare_paper_backtest(cfg: dict[str, Any], start: str | date | None = None, end: str | date | None = None,
                           root: Path | None = None, signal_functions: dict[str, Any] | None = None
                           ) -> CompareResult:
    """The comparison. See the module docstring."""
    from tsystem.config.config import ROOT
    root = Path(root) if root is not None else ROOT
    require_validated_backtester(root)
    cmp_cfg = cfg["settings"]["compare"]
    jr, snaps = journal.read_journal(root), snapshots.read_snapshots(root)
    warnings: list[str] = []
    empty = CompareResult(None, None, pd.DataFrame(), pd.DataFrame(), pd.DataFrame(
        {"group": GROUPS, "cases": 0, "effect_bps": 0.0}), {}, TO_WATCH, ["no paper trade yet: nothing to compare"],
        warnings)
    if jr.empty:
        return empty
    # the backtest starts flat ON the first decision day: it decides at that close and executes at the next open,
    # exactly as the real system did (starting on the first execution day would shift every entry by one session)
    signals = jr.loc[jr["signal_date"] != "", "signal_date"]
    first = _day(start) if start is not None else str(signals.min() if len(signals) else jr["session_date"].min())
    last_candidates = [str(snaps["date"].max())] if not snaps.empty else []
    last_candidates.append(str(jr["session_date"].max()))
    last = _day(end) if end is not None else max(last_candidates)
    reads = [d["date_utc"] for d in lock_ledger.lock_summary(cfg, root)["decisions_read"]]
    if reads and first <= str(max(reads))[:10]:
        warnings.append(OVERLAP_WARNING)

    result, data = _backtest(cfg, root, pd.Timestamp(first), pd.Timestamp(last), signal_functions)
    index = next(iter(data.values())).index
    bt = result.trades.copy()
    bt["signal_date"] = [_signal_day(index, e) for e in bt["entry_date"]]
    bt["entry_date"] = [_day(d) for d in bt["entry_date"]]
    bt["exit_date"] = [_day(d) for d in bt["exit_date"]]
    real = real_trades(root)
    real = real[(real["entry_date"] >= first) & (real["entry_date"] <= last)]
    events = dashboard.read_events(root)
    capital = float(result.initial_capital)

    pairs, unmatched = [], []
    used: set[int] = set()
    for b in bt.itertuples():
        key_match = [i for i, r in real.reset_index(drop=True).iterrows()
                     if i not in used and (r["component"], r["ticker"], r["signal_date"]) == (b.component, b.ticker, b.signal_date)]
        if not key_match:
            continue
        i = key_match[0]
        used.add(i)
        r = real.reset_index(drop=True).iloc[i]
        end_of_test = b.exit_reason == END_OF_TEST
        entry_bps = 1e4 * (float(r["entry_price"]) / float(b.entry_price) - 1)
        exit_bps = math.nan if end_of_test else 1e4 * (float(r["exit_price"]) / float(b.exit_price) - 1)
        d_qty = int(r["shares"]) - int(b.shares)
        # GROSS profits (costs left out): the journal holds no cost declared by the broker, so a comparison of
        # net profits would book the backtest costs as a difference that none of the six groups could explain
        real_gross = int(r["shares"]) * (float(r["exit_price"]) - float(r["entry_price"]))
        bt_gross = int(b.shares) * (float(b.exit_price) - float(b.entry_price))
        d_profit = real_gross - bt_gross
        d_return = 100 * (real_gross / (int(r["shares"]) * float(r["entry_price"]))
                          - bt_gross / (int(b.shares) * float(b.entry_price)))
        fill_effect = int(r["shares"]) * ((0.0 if end_of_test else float(r["exit_price"]) - float(b.exit_price))
                                          - (float(r["entry_price"]) - float(b.entry_price)))
        dates_differ = r["entry_date"] != b.entry_date or (not end_of_test and r["exit_date"] != b.exit_date)
        if dates_differ:
            group, effects = "TIMING", {"TIMING": d_profit}
        else:
            effects = {"FILL": fill_effect, "ROUNDING": d_profit - fill_effect}
            group = max(effects, key=lambda g: abs(effects[g])) if any(abs(v) > 1e-9 for v in effects.values()) else ""
            if group == "FILL" and abs(effects["FILL"]) < 1e-9:
                group = ""
        pairs.append({"component": b.component, "ticker": b.ticker, "signal_date": b.signal_date,
                      "entry_date_bt": b.entry_date, "entry_date_real": r["entry_date"],
                      "exit_date_bt": b.exit_date, "exit_date_real": r["exit_date"],
                      "entry_bps": entry_bps, "exit_bps": exit_bps, "qty_diff": d_qty,
                      "return_diff_pct": d_return,
                      "profit_diff": d_profit, "group": group, "effects": effects})
    matched_real = set(used)
    for b in bt.itertuples():
        if any(p["component"] == b.component and p["ticker"] == b.ticker and p["signal_date"] == b.signal_date
               for p in pairs):
            continue
        if b.exit_reason == END_OF_TEST:
            continue            # closed by the test itself: not a trade of the system
        cause = _cause_in_log(events, b.signal_date, _day(pd.Timestamp(b.entry_date) + pd.Timedelta(days=1)))
        group, why = cause if cause else ("UNCLEAR RULES", "no cause found in the log or in the journal")
        unmatched.append({"side": "backtest only", "component": b.component, "ticker": b.ticker,
                          "signal_date": b.signal_date, "group": group, "cause": why,
                          "profit_diff": -(float(b.net_profit) + float(b.costs))})
    for i, r in real.reset_index(drop=True).iterrows():
        if i in matched_real:
            continue
        why = _data_differs(jr, data, r["component"], r["ticker"], r["signal_date"])
        group, cause = ("DATA", why) if why else ("UNCLEAR RULES", "no cause found in the log or in the journal")
        unmatched.append({"side": "paper only", "component": r["component"], "ticker": r["ticker"],
                          "signal_date": r["signal_date"], "group": group, "cause": cause,
                          "profit_diff": float(r["net_profit"]) + float(r["costs"])})

    pairs_df = pd.DataFrame(pairs)
    unm_df = pd.DataFrame(unmatched, columns=["side", "component", "ticker", "signal_date", "group", "cause",
                                              "profit_diff"])
    rows = []
    for g in GROUPS:
        cases, effect = 0, 0.0
        for p in pairs:
            if g in p["effects"]:
                effect += p["effects"][g]
            if p["group"] == g:
                cases += 1
        for u in unmatched:
            if u["group"] == g:
                cases += 1
                effect += u["profit_diff"]
        rows.append({"group": g, "cases": cases, "effect_bps": 1e4 * effect / capital})
    groups = pd.DataFrame(rows)

    # equity: paper (snapshots) against backtest, from the first common date
    eq = pd.DataFrame({"paper": snaps.set_index(pd.to_datetime(snaps["date"]))["equity"]}) if not snaps.empty \
        else pd.DataFrame({"paper": pd.Series(dtype=float)})
    eq["backtest"] = result.equity.reindex(eq.index)
    eq = eq.dropna()
    summary: dict[str, Any] = {"matched": len(pairs), "backtest_only": sum(u["side"] == "backtest only" for u in unmatched),
                               "paper_only": sum(u["side"] == "paper only" for u in unmatched)}
    total = summary["matched"] + summary["backtest_only"] + summary["paper_only"]
    summary["matched_pct"] = 100 * summary["matched"] / total if total else math.nan
    summary["unmatched_pct"] = 100 - summary["matched_pct"] if total else math.nan
    gap = None
    if len(eq) >= 2:
        norm = eq / eq.iloc[0]
        gap = 100 * float(norm["paper"].iloc[-1] - norm["backtest"].iloc[-1])
        summary["cumulative_gap_pct"] = gap
        diffs = norm["paper"].pct_change().dropna() - norm["backtest"].pct_change().dropna()
        if len(diffs) >= int(cmp_cfg["min_tracking_sessions"]):
            ppy = int(cfg["settings"]["metrics"]["periods_per_year"])
            summary["tracking_error_pct"] = 100 * float(diffs.std(ddof=1)) * math.sqrt(ppy)
        else:
            summary["tracking_error_pct"] = "not computable: too few data"
    else:
        summary["cumulative_gap_pct"] = "not computable: too few data"
        summary["tracking_error_pct"] = "not computable: too few data"
    summary["sessions"] = len(eq)

    reasons: list[str] = []
    explained = 100 * sum(float(groups.loc[groups["group"] == g, "effect_bps"].iloc[0])
                          for g in GROUPS[:5]) / 1e4
    unclear = int(groups.loc[groups["group"] == "UNCLEAR RULES", "cases"].iloc[0])
    judgement = IN_LINE
    if unclear:
        judgement = NOT_EXPLAINED
        reasons.append(f"{unclear} case(s) in UNCLEAR RULES")
    if gap is not None and abs(gap) > float(cmp_cfg["max_gap_pct"]):
        if abs(gap - explained) > float(cmp_cfg["max_gap_pct"]):
            judgement = NOT_EXPLAINED
            reasons.append(f"cumulative gap {gap:.2f} % not explained by groups 1-5 (estimated {explained:.2f} %)")
        elif judgement == IN_LINE:
            judgement = TO_WATCH
            reasons.append(f"cumulative gap {gap:.2f} % above {cmp_cfg['max_gap_pct']} %, explained by groups 1-5")
    if judgement == IN_LINE:
        worst = max([abs(p["entry_bps"]) for p in pairs] + [abs(p["exit_bps"]) for p in pairs
                                                            if not math.isnan(p["exit_bps"])] + [0.0])
        if worst > float(cmp_cfg["max_fill_bps"]):
            judgement = TO_WATCH
            reasons.append(f"a fill differs by {worst:.1f} bps (maximum {cmp_cfg['max_fill_bps']})")
        if total and summary["unmatched_pct"] > float(cmp_cfg["max_unmatched_pct"]):
            judgement = TO_WATCH
            reasons.append(f"unmatched trades {summary['unmatched_pct']:.1f} % (maximum {cmp_cfg['max_unmatched_pct']} %)")
    if not reasons:
        reasons.append("all differences within the thresholds written in advance")
    return CompareResult(first, last, pairs_df, unm_df, groups, summary, judgement, reasons, warnings, eq)


# ----------------------------------------------------------------------------------------------- report
EXPLANATION = [
    "FILL: the real execution price differs from the open used by the backtest (slippage, behaviour of the order at the open).",
    "TIMING: an order was executed a day later, or not executed. DATA: the operational bars differ from the ones used before.",
    "ROUNDING: whole shares, cash buffer, reference price. LIMITS: risk level, pause, reconciliation blocks, discarded orders. "
    "UNCLEAR RULES: a signal that one side has and the other has not, with no cause above.",
]
SAMPLE_WARNING = ("Small sample: a few sessions and a few trades are noise as much as signal. The effects are ESTIMATES "
                  "(differences of profit attributed to a group). The judgement is descriptive: it is not a verdict "
                  "on the strategy and not a forecast.")


def trade_table(res: CompareResult) -> pd.DataFrame:
    """One table, trade by trade, with the cause (pairs and unmatched)."""
    rows = []
    for p in res.pairs.to_dict("records") if not res.pairs.empty else []:
        rows.append({"kind": "matched", "component": p["component"], "ticker": p["ticker"],
                     "signal_date": p["signal_date"], "group": p["group"] or "none (identical)",
                     "entry_bps": round(p["entry_bps"], 2), "exit_bps": None if math.isnan(p["exit_bps"]) else round(p["exit_bps"], 2),
                     "qty_diff": p["qty_diff"], "return_diff_pct": round(p["return_diff_pct"], 4),
                     "profit_diff": round(p["profit_diff"], 2), "cause": ""})
    for u in res.unmatched.to_dict("records") if not res.unmatched.empty else []:
        rows.append({"kind": u["side"], "component": u["component"], "ticker": u["ticker"],
                     "signal_date": u["signal_date"], "group": u["group"], "entry_bps": None, "exit_bps": None,
                     "qty_diff": None, "return_diff_pct": None, "profit_diff": round(u["profit_diff"], 2),
                     "cause": u["cause"]})
    return pd.DataFrame(rows, columns=["kind", "component", "ticker", "signal_date", "group", "entry_bps", "exit_bps",
                                       "qty_diff", "return_diff_pct", "profit_diff", "cause"])


def report_html(res: CompareResult, now: datetime | None = None) -> str:
    import matplotlib.pyplot as plt
    from tsystem.monitoring.report import (COLORS, build_page, figure_to_html, guide_box, table_to_html, warning_box)
    summary = pd.DataFrame([(k, "—" if v is None else (f"{v:.2f}" if isinstance(v, float) else str(v)))
                            for k, v in res.summary.items()], columns=["measure", "value"])
    head = (f"<p>Period: {res.start or 'no data yet'} to {res.end or 'no data yet'}. <b>Judgement: {res.judgement}</b> "
            f"({'; '.join(res.reasons)}).</p>")
    head += "".join(warning_box(w) for w in res.warnings)
    chart = "<p>no data yet</p>"
    if not res.equity.empty:
        fig, ax = plt.subplots(2, 1, figsize=(8, 5), sharex=True)
        norm = 100 * res.equity / res.equity.iloc[0]
        ax[0].plot(norm.index, norm["paper"], color=COLORS["navy"], label="paper")
        ax[0].plot(norm.index, norm["backtest"], color=COLORS["green"], linestyle="--", label="backtest (operational data)")
        ax[0].legend(fontsize=8)
        ax[1].plot(norm.index, norm["paper"] - norm["backtest"], color=COLORS["blue"])
        ax[1].set_ylabel("difference (points)")
        for a in ax:
            a.grid(alpha=0.3)
        chart = figure_to_html(fig, f"Equity, base 100 at {norm.index[0].date()}: paper against backtest and difference")
    sections = [("Summary", head + table_to_html(summary, index=False)),
                ("Six groups", table_to_html(res.groups.round(2), index=False)),
                ("Trade by trade", table_to_html(trade_table(res).astype(object).fillna("—"), index=False)),
                ("Equity", chart),
                ("What the groups mean", guide_box(" ".join(EXPLANATION))),
                ("Warnings", warning_box(SAMPLE_WARNING))]
    now = now or datetime.now()
    return build_page("Paper against backtest", sections, f"Generated {now.isoformat(timespec='seconds')}. Paper trading only.")
