"""Quarterly review input (prompt 17.4). READ ONLY on the system: no rule, configuration, state or order is changed.

Run:   python scripts/quarterly_review.py [--as-of YYYY-MM-DD]
Writes reports/quarterly_input.json (metrics of the quarter for each component) and reports/reselect_status.json
(for each satellite active, in observation, in review or on the bench: still_selected and consecutive_excluded_quarters).
The reselection test repeats the selection method of 13.4 (the SAME rules, the same parameters in config/settings.yaml)
at each quarter end, with ONLY the data available up to that date, using the operational data. The lock window is
never opened here. With too little data the files say «not available»: nothing is guessed.
Exit code: 0 done («not available» is a result, not an error); 3 configuration error.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402

NA = "not available"
ON_STATES = ("active", "observation", "review")
SCHEMA = 1


def quarter_ends(index: pd.DatetimeIndex, cfg: dict[str, Any], as_of: pd.Timestamp | None = None) -> list[pd.Timestamp]:
    """Last trading day of each CALENDAR quarter (Mar, Jun, Sep, Dec) that is complete in the data and comes after
    reselect.min_history_months from the first date. A quarter still running is never used."""
    if len(index) == 0:
        return []
    last = index[-1] if as_of is None else min(index[-1], as_of)
    first_choice = index[0] + pd.DateOffset(months=int(cfg["settings"]["reselect"]["min_history_months"]))
    out: list[pd.Timestamp] = []
    for year in range(index[0].year, last.year + 1):
        for month in (3, 6, 9, 12):
            end = pd.Timestamp(year=year, month=month, day=1) + pd.offsets.MonthEnd(0)
            if end < first_choice or end > last:
                continue
            before = index[index <= end]
            if len(before) and (not out or before[-1] > out[-1]):
                out.append(before[-1])
    return out


def trailing_excluded(selected_by_quarter: list[bool]) -> int:
    """Consecutive quarters NOT selected, counted backwards from the latest quarter (0 if the latest is selected)."""
    n = 0
    for chosen in reversed(selected_by_quarter):
        if chosen:
            break
        n += 1
    return n


def selection_history(pnl: pd.DataFrame, trades: dict[str, pd.DataFrame], tickers: dict[str, str],
                      core_pnl: pd.Series | None, cfg: dict[str, Any], capital: float,
                      dates: list[pd.Timestamp]) -> dict[pd.Timestamp, list[str]]:
    """The choice of 13.4 at every date, each with ONLY the data up to that date (same function as the test of 13.4)."""
    from tsystem.backtest.reselect import select_at
    core = (core_pnl if core_pnl is not None else pd.Series(0.0, index=pnl.index)).reindex(pnl.index).fillna(0.0)
    return {d: select_at(d, pnl, trades, tickers, core, cfg, capital, pnl.index[0], core_pnl is not None) for d in dates}


def reselect_status(cfg: dict[str, Any], pnl: pd.DataFrame, trades: dict[str, pd.DataFrame], tickers: dict[str, str],
                    core_pnl: pd.Series | None, strategy_of: dict[str, str], tracked: list[str],
                    as_of: pd.Timestamp | None = None, capital: float | None = None) -> dict[str, Any]:
    """The content of reports/reselect_status.json from the daily profits of the candidates (pure function)."""
    dates = quarter_ends(pnl.index, cfg, as_of)
    if not dates:
        return {"schema": SCHEMA, "status": NA, "reason": "no complete quarter after the minimum history "
                f"({cfg['settings']['reselect']['min_history_months']} months)", "satellites": {}}
    capital = float(capital if capital is not None else cfg["settings"]["account"]["starting_capital"])
    history = selection_history(pnl, trades, tickers, core_pnl, cfg, capital, dates)
    satellites: dict[str, Any] = {}
    for sid in tracked:
        cards = [c for c, s in strategy_of.items() if s == sid]
        if not cards:
            satellites[sid] = {"still_selected": None, "note": f"{NA}: no ticker filled in, no candidate for this strategy"}
            continue
        flags = [any(c in history[d] for c in cards) for d in dates]
        satellites[sid] = {"still_selected": flags[-1], "consecutive_excluded_quarters": trailing_excluded(flags),
                           "quarters_evaluated": len(dates),
                           "history": {d.date().isoformat(): f for d, f in zip(dates, flags)}}
    return {"schema": SCHEMA, "status": "ok", "as_of": dates[-1].date().isoformat(),
            "quarter_ends": [d.date().isoformat() for d in dates], "satellites": satellites,
            "note": "Same method and same parameters as prompt 13.4; only data up to each quarter end; lock window never read."}


def build_inputs(cfg: dict[str, Any], root: Path, signal_functions=None):
    """Backtests of every candidate over ALL the operational data (daily profit does not depend on later days).

    Returns (pnl, trades, tickers, strategy_of, core_pnl). Raises FileNotFoundError / ValueError if data is missing.
    """
    from tsystem.backtest.satellite_search import core_component, work_cards
    from tsystem.backtest.validation import strategy_backtest
    from tsystem.execution.dry_run import load_operational
    cards = work_cards(cfg)
    if len(cards) < 2:
        raise ValueError(f"at least 2 candidates with tickers are needed, found {len(cards)}")
    names = {c["ticker"] for c in cards}
    core = (cfg.get("strategies") or {}).get("core") or {}
    if core.get("state") in ON_STATES:
        names |= {str(core[k]).upper() for k in ("engine", "safe") if core.get(k)}
    data = {t: load_operational(t, root) for t in sorted(names)}
    from tsystem.data.store import in_selection_mask
    first = data[cards[0]["ticker"]]
    start = first.index[in_selection_mask(first, cfg)][0]
    end = max(df.index[-1] for df in data.values())
    results = {c["id"]: strategy_backtest(c, cfg, data, signal_functions=signal_functions, start=start, end=end) for c in cards}
    pnl = pd.DataFrame({k: r.pnl_by_component.iloc[:, 0] for k, r in results.items()}).fillna(0.0)
    trades = {k: r.trades for k, r in results.items()}
    core_pnl = None
    comp = core_component(cfg, data) if core.get("state") in ON_STATES else None
    if comp is not None:
        from tsystem.backtest.engine import run_backtest
        core_pnl = run_backtest([comp], {t: data[t] for t in comp.weights.columns}, cfg, start=pnl.index[0],
                                end=pnl.index[-1]).pnl_by_component["core"]
    return pnl, trades, {c["id"]: c["ticker"] for c in cards}, {c["id"]: c["strategy"] for c in cards}, core_pnl


def tracked_satellites(cfg: dict[str, Any]) -> list[str]:
    return [s["id"] for s in (cfg.get("strategies") or {}).get("sleeves") or []
            if s.get("state") in ON_STATES or s.get("bench")]


def quarter_metrics(cfg: dict[str, Any], root: Path, as_of: date) -> dict[str, Any]:
    """Metrics of the quarter for each component, from the paper journal (gross of costs, like the kill lines)."""
    from tsystem.learning import kill_lines as kl
    from tsystem.monitoring import journal, snapshots
    year, month = as_of.year, 3 * ((as_of.month - 1) // 3 + 1)
    q_end = (pd.Timestamp(year=year, month=month, day=1) + pd.offsets.MonthEnd(0)).date()
    q_start = (pd.Timestamp(year=year, month=month, day=1) - pd.DateOffset(months=2)).date()
    try:
        comparison = json.loads((root / "reports" / "weekly_input.json").read_text(encoding="utf-8")).get("comparison", NA)
    except (OSError, json.JSONDecodeError):
        comparison = f"{NA}: reports/weekly_input.json is missing or unreadable"
    try:
        jr = journal.read_journal(root)
        closed = journal.closed_trades(jr, snapshots.read_snapshots(root))
    except Exception as exc:  # noqa: BLE001  (a missing journal is a result, not a crash)
        closed = pd.DataFrame()
        comparison = comparison if comparison != NA else f"{NA}: journal unreadable ({type(exc).__name__})"
    components: dict[str, Any] = {}
    names = (["core"] if ((cfg.get("strategies") or {}).get("core") or {}).get("state") in ON_STATES else []) + [
        s["id"] for s in (cfg.get("strategies") or {}).get("sleeves") or [] if s.get("state") in ON_STATES and s.get("enabled")]
    for name in names:
        row: dict[str, Any] = {}
        try:
            curve = kl.live_curve(name, cfg, root, as_of)
            if curve.empty:
                row.update(note="no trades yet", quarter_return_pct=None, drawdown_pct=None, max_drawdown_pct=None)
            else:
                before = curve[curve.index < pd.Timestamp(q_start)]
                start_value = float(before.iloc[-1]) if len(before) else 0.0
                row["quarter_return_pct"] = round(float(curve.iloc[-1]) - start_value, 4)
                current, worst = kl.curve_drawdowns(curve)
                row.update(drawdown_pct=round(current, 4), max_drawdown_pct=round(worst, 4))
        except kl.KillError as exc:
            row.update(note=f"{NA}: {exc}", quarter_return_pct=None, drawdown_pct=None, max_drawdown_pct=None)
        mine = closed[closed["component"] == name] if len(closed) else closed
        in_q = mine[(pd.to_datetime(mine["exit_date"]) >= pd.Timestamp(q_start)) & (pd.to_datetime(mine["exit_date"]) <= pd.Timestamp(q_end))] if len(mine) else mine
        row["trades_closed_in_quarter"] = int(len(in_q))
        if name == "core":
            threshold = kl.core_attention_threshold(cfg)
        else:
            try:
                threshold = kl.kill_line(name, cfg, root).threshold_pct
            except kl.KillError as exc:
                threshold = None
                row.setdefault("note", f"{NA}: {exc}")
        row["threshold_pct"] = threshold
        dd = row.get("drawdown_pct")
        row["distance_to_threshold_points"] = round(threshold - dd, 4) if threshold is not None and dd is not None else None
        components[name] = row
    return {"schema": SCHEMA, "quarter": [q_start.isoformat(), q_end.isoformat()], "as_of": as_of.isoformat(),
            "comparison_paper_vs_backtest": comparison, "components": components,
            "note": "Paper curves are GROSS of costs; a short period is noise as much as signal; no forecast, no promise."}


def _write_json(path: Path, content: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None, root: Path = ROOT, now: datetime | None = None,
         build: Callable[..., Any] = build_inputs, signal_functions=None) -> int:
    parser = argparse.ArgumentParser(description="Quarterly review input (read only).")
    parser.add_argument("--as-of", help="evaluate up to this date, YYYY-MM-DD (default: today in the market time zone)")
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    from tsystem.execution.runner import market_zone
    as_of = date.fromisoformat(args.as_of) if args.as_of else now.astimezone(market_zone(cfg)).date()
    try:
        pnl, trades, tickers, strategy_of, core_pnl = build(cfg, root, signal_functions)
        status = reselect_status(cfg, pnl, trades, tickers, core_pnl, strategy_of, tracked_satellites(cfg), pd.Timestamp(as_of))
    except (FileNotFoundError, ValueError, KeyError, NotImplementedError) as exc:
        status = {"schema": SCHEMA, "status": NA, "reason": f"{type(exc).__name__}: {exc}", "satellites": {}}
    status["generated_on"] = as_of.isoformat()
    metrics = quarter_metrics(cfg, root, as_of)
    _write_json(root / "reports" / "reselect_status.json", status)
    _write_json(root / "reports" / "quarterly_input.json", metrics)
    print(f"Reselection status: {status['status']}" + (f" ({status['reason']})" if status["status"] == NA else
          f", quarters evaluated up to {status['as_of']}"))
    for sid, entry in status["satellites"].items():
        print(f"  {sid}: still selected {entry.get('still_selected')}, consecutive excluded quarters "
              f"{entry.get('consecutive_excluded_quarters', NA)}")
    print(f"Quarter {metrics['quarter'][0]} → {metrics['quarter'][1]}: {len(metrics['components'])} component(s).")
    print("Written: reports/reselect_status.json, reports/quarterly_input.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
