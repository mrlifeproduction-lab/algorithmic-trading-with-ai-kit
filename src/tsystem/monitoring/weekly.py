"""Weekly report (prompt 16.3): what happened in the week, in numbers, for a human or for a review with Claude.

READ ONLY on the system: it never changes rules, configuration, state or orders. It writes only
reports/weekly_<year>-W<nn>.md (readable), reports/weekly_input.json (same data, structured) and, append only,
logs/cycles.csv (the history of completed cycles).

Why logs/cycles.csv: the state keeps only the date of the LAST cycle, not the history, and events can be lost if the
event log is rotated or cleaned. Each run of the weekly report (and of sync_cycles) copies the completed cycles that
are not yet in that file: evening cycles from the events (a dry-run evening is skipped), morning checks from the
snapshots (written only by real morning runs). The history is therefore as complete as the last time it was synced.
"""
from __future__ import annotations

import csv
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.execution.due import market_zone, session_time
from tsystem.monitoring import compare as cmp
from tsystem.monitoring import dashboard, journal, snapshots

CYCLES_HEADER = ["cycle", "session_date", "status", "time_utc", "source"]
NA = "not available"


@dataclass
class WeeklyReport:
    data: dict[str, Any]
    markdown: str
    md_path: Path
    json_path: Path


def week_label(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def week_bounds(day: date) -> tuple[date, date]:
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def cycles_path(root: Path) -> Path:
    return Path(root) / "logs" / "cycles.csv"


def read_cycles(root: Path) -> pd.DataFrame:
    path = cycles_path(root)
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame(columns=CYCLES_HEADER)
    return pd.read_csv(path, dtype=str, keep_default_na=False).reindex(columns=CYCLES_HEADER)


def sync_cycles(root: Path) -> int:
    """Appends to logs/cycles.csv the completed cycles not yet there. Returns the number of rows added."""
    known = {(r.cycle, r.session_date) for r in read_cycles(root).itertuples()}
    new: list[dict[str, str]] = []
    dry_marker = False
    for e in dashboard.read_events(root):
        code = e.get("code")
        if code == "EVE_10_ORDERS":
            dry_marker = "(dry-run" in str(e.get("message", ""))
        elif code == "EVE_11_LOG":
            session = str((e.get("details") or {}).get("session", ""))
            if session and not dry_marker and ("evening", session) not in known:
                new.append({"cycle": "evening", "session_date": session, "status": "done",
                            "time_utc": str(e.get("time_utc")), "source": "events"})
                known.add(("evening", session))
            dry_marker = False
    snaps = snapshots.read_snapshots(root)
    for r in snaps.itertuples():
        if ("morning", r.date) not in known:
            new.append({"cycle": "morning", "session_date": r.date, "status": "blocked" if r.status == "blocked" else "done",
                        "time_utc": "", "source": "snapshots"})
            known.add(("morning", r.date))
    if not new:
        return 0
    path = cycles_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CYCLES_HEADER)
        if fresh:
            writer.writeheader()
        writer.writerows(new)
    return len(new)


def _pct(a: float, b: float) -> float | None:
    return None if not b or math.isnan(b) else 100 * (a / b - 1)


def _in_week(day: Any, first: date, last: date) -> bool:
    return first.isoformat() <= str(day)[:10] <= last.isoformat()


def _default_week_end(root: Path, now: datetime | None) -> date:
    snaps = snapshots.read_snapshots(root)
    if not snaps.empty:
        return date.fromisoformat(str(snaps["date"].max()))
    cyc = read_cycles(root)
    if not cyc.empty:
        return date.fromisoformat(str(cyc["session_date"].max()))
    day = (now or datetime.now(timezone.utc)).date()
    while day.weekday() > 4:
        day -= timedelta(days=1)
    return day


def kill_line_distances(cfg: dict[str, Any], root: Path) -> Any:
    """Distance of each satellite from its shut-off threshold (prompt 17.1). «not available» while 17.1 does not exist."""
    try:
        from tsystem.learning import kill_lines
    except ImportError:
        return NA
    func = getattr(kill_lines, "weekly_distances", None)
    if func is None:
        return NA
    try:
        return func(cfg, root)
    except Exception as exc:  # noqa: BLE001
        return f"{NA}: {type(exc).__name__}: {exc}"


def collect(cfg: dict[str, Any], root: Path, week_end: date, is_trading_day: Callable[[date], bool] | None = None,
            run_compare: bool = True, signal_functions: dict[str, Any] | None = None) -> dict[str, Any]:
    root = Path(root)
    first, _ = week_bounds(week_end)
    last = week_end
    sync_cycles(root)
    trading = is_trading_day or (lambda d: d.weekday() < 5)
    sessions = [first + timedelta(days=i) for i in range((last - first).days + 1) if trading(first + timedelta(days=i))]
    cyc = read_cycles(root)
    out: dict[str, Any] = {"week": week_label(week_end), "first_day": first.isoformat(), "last_day": last.isoformat(),
                           "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "calendar": "broker calendar" if is_trading_day else "weekdays only: holidays are NOT known"}
    # cycles
    done = lambda name: {r.session_date: r.status for r in cyc.itertuples() if r.cycle == name}  # noqa: E731
    ev, mo = done("evening"), done("morning")
    out["cycles"] = {"sessions": [d.isoformat() for d in sessions],
                     "evening_done": [d.isoformat() for d in sessions if d.isoformat() in ev],
                     "evening_missed": [d.isoformat() for d in sessions if d.isoformat() not in ev],
                     "morning_done": [d.isoformat() for d in sessions if mo.get(d.isoformat()) == "done"],
                     "morning_blocked": [d.isoformat() for d in sessions if mo.get(d.isoformat()) == "blocked"],
                     "morning_missed": [d.isoformat() for d in sessions if d.isoformat() not in mo]}
    # orders and trades
    events = [e for e in dashboard.read_events(root) if (t := dashboard._when(e)) and _in_week(t.date(), first, last)]
    queued = discarded = rejected = 0
    reasons: dict[str, int] = {}
    for e in events:
        if e.get("code") != "EVE_10_ORDERS":
            continue
        d = e.get("details") or {}
        if e.get("level") == "INFO":
            queued += len(d.get("queued", []))
            for item in d.get("discarded", []):
                discarded += 1
                why = str(item.get("reason") or item.get("why") or "reason not recorded")
                reasons[why] = reasons.get(why, 0) + 1
        else:
            rejected += 1
    jr = journal.read_journal(root)
    week_rows = jr[jr["session_date"].map(lambda d: _in_week(d, first, last))] if not jr.empty else jr
    snaps = snapshots.read_snapshots(root)
    trades = journal.closed_trades(jr, snaps)
    closed = trades[trades["exit_date"].map(lambda d: _in_week(d, first, last))] if not trades.empty else trades
    out["orders"] = {"queued": queued, "executed": int(len(week_rows)), "rejected_or_failed": rejected,
                     "discarded": discarded, "discard_reasons": reasons}
    out["trades"] = {"opened": int((week_rows["kind"] == "entry").sum()) if len(week_rows) else 0,
                     "closed": int(len(closed)), "stops_triggered": int((week_rows["kind"] == "stop").sum()) if len(week_rows) else 0,
                     "closed_detail": [{"component": r.component, "ticker": r.ticker, "entry_date": r.entry_date,
                                        "exit_date": r.exit_date, "net_return_pct": round(float(r.net_return_pct), 4),
                                        "exit_reason": r.exit_reason} for r in closed.itertuples()],
                     "note": "no trades" if not len(week_rows) else ""}
    # account
    acct: dict[str, Any] = {"equity_change_pct": NA, "reference_change_pct": NA, "current_drawdown_pct": NA,
                            "reference_definition": "engine only, always invested, scaled to the average exposure of "
                                                    "the system in the period (same as the dashboard)"}
    if not snaps.empty:
        upto = snaps[snaps["date"] <= last.isoformat()]
        base_rows = upto[upto["date"] < first.isoformat()]
        base = base_rows.iloc[-1] if len(base_rows) else (upto.iloc[0] if len(upto) else None)
        if base is not None and len(upto):
            acct["equity_change_pct"] = _pct(float(upto.iloc[-1]["equity"]), float(base["equity"]))
            acct["current_drawdown_pct"] = float(upto.iloc[-1]["drawdown_pct"])
            acct["last_snapshot_date"] = str(upto.iloc[-1]["date"])
            engine = (cfg.get("strategies") or {}).get("core", {}).get("engine")
            ref = dashboard.engine_reference(root, engine, snaps[snaps["date"] <= last.isoformat()])
            if ref is not None:
                before = ref[ref.index < first.isoformat()]
                refbase = float(before.iloc[-1]) if len(before) else float(ref.iloc[0])
                acct["reference_change_pct"] = _pct(float(ref.iloc[-1]), refbase)
    out["account"] = acct
    # events and risk
    counts: dict[str, int] = {}
    for e in events:
        if e.get("level") in ("WARNING", "CRITICAL"):
            key = f"{e['level']} {e.get('code')}"
            counts[key] = counts.get(key, 0) + 1
    out["events"] = {"by_code": counts,
                     "risk_interventions": sum(1 for e in events if e.get("code") == "EVE_09_RISK"
                                               and e.get("level") in ("WARNING", "CRITICAL")),
                     "pauses_activated": sum(1 for e in events if e.get("code") == "PAUSE_ON"),
                     "reconciliation_blocks": sum(1 for e in events if "RECONCILE" in str(e.get("code"))
                                                  and e.get("level") == "CRITICAL")}
    # comparison paper / backtest (16.2)
    if run_compare:
        try:
            res = cmp.compare_paper_backtest(cfg, root=root, signal_functions=signal_functions)
            out["comparison"] = {"period": [res.start, res.end], "judgement": res.judgement, "reasons": res.reasons,
                                 "groups": {r.group: {"cases": int(r.cases), "effect_bps": round(float(r.effect_bps), 2)}
                                            for r in res.groups.itertuples()}, "warnings": res.warnings}
        except Exception as exc:  # noqa: BLE001
            out["comparison"] = f"{NA}: {type(exc).__name__}: {exc}"
    else:
        out["comparison"] = f"{NA}: not requested"
    # strategies and kill lines
    strat = cfg.get("strategies") or {}
    out["strategies"] = {"core": (strat.get("core") or {}).get("state", NA),
                         **{s.get("id"): s.get("state") for s in strat.get("sleeves") or []}}
    out["kill_line_distance"] = kill_line_distances(cfg, root)
    return out


def _fmt(v: Any) -> str:
    return f"{v:.2f} %" if isinstance(v, float) else (NA if v is None else str(v))


def to_markdown(d: dict[str, Any]) -> str:
    c, o, t, a, e = d["cycles"], d["orders"], d["trades"], d["account"], d["events"]
    lines = [f"# Weekly report {d['week']} ({d['first_day']} to {d['last_day']})", "",
             f"Generated {d['generated_utc']} (UTC). Calendar: {d['calendar']}. Paper trading only: no forecast, no promise.", "",
             "## Cycles",
             f"- Sessions: {len(c['sessions'])} ({', '.join(c['sessions']) or 'none'})",
             f"- Evening cycles done: {len(c['evening_done'])}; MISSED: {', '.join(c['evening_missed']) or 'none'}",
             f"- Morning checks done: {len(c['morning_done'])}; blocked: {', '.join(c['morning_blocked']) or 'none'}; "
             f"MISSED: {', '.join(c['morning_missed']) or 'none'}", "",
             "## Orders",
             f"- Queued {o['queued']}, executed {o['executed']}, rejected or failed {o['rejected_or_failed']}, discarded {o['discarded']}"]
    lines += [f"  - discarded: {why} ({n})" for why, n in o["discard_reasons"].items()]
    lines += ["", "## Trades", f"- Opened {t['opened']}, closed {t['closed']}, stops triggered {t['stops_triggered']}"
              + (" (no trades)" if t["note"] else "")]
    lines += [f"  - {x['component']} {x['ticker']} {x['entry_date']} to {x['exit_date']}: {x['net_return_pct']:.2f} % ({x['exit_reason']})"
              for x in t["closed_detail"]]
    lines += ["", "## Account",
              f"- Account change in the week: {_fmt(a['equity_change_pct'])} (last snapshot {a.get('last_snapshot_date', NA)})",
              f"- Reference «engine only, always invested» (scaled to average exposure): {_fmt(a['reference_change_pct'])}",
              f"- Current drawdown: {_fmt(a['current_drawdown_pct'])}", "", "## Events (WARNING and CRITICAL)"]
    lines += [f"- {k}: {n}" for k, n in e["by_code"].items()] or ["- none"]
    lines += [f"- Risk level interventions: {e['risk_interventions']}; pauses activated: {e['pauses_activated']}; "
              f"reconciliation blocks: {e['reconciliation_blocks']}", "", "## Paper against backtest (16.2)"]
    comp = d["comparison"]
    if isinstance(comp, str):
        lines.append(f"- {comp}")
    else:
        lines.append(f"- Period {comp['period'][0]} to {comp['period'][1]}: judgement «{comp['judgement']}» ({'; '.join(comp['reasons'])})")
        lines += [f"  - {g}: {v['cases']} case(s), estimated effect {v['effect_bps']} bps" for g, v in comp["groups"].items()]
    lines += ["", "## Strategies"] + [f"- {k}: {v}" for k, v in d["strategies"].items()]
    kl = d["kill_line_distance"]
    lines += ["", "## Distance from the shut-off threshold (17.1)"]
    lines += [f"- {kl}"] if isinstance(kl, str) else [f"- {k}: {v}" for k, v in kl.items()]
    lines += ["", "A short period is mostly noise. A bad week alone is not a reason to change anything."]
    return "\n".join(lines) + "\n"


def weekly_report(cfg: dict[str, Any], week_end: date | str | None = None, root: Path | None = None,
                  is_trading_day: Callable[[date], bool] | None = None, run_compare: bool = True,
                  signal_functions: dict[str, Any] | None = None, now: datetime | None = None) -> WeeklyReport:
    """Prepares and saves the weekly report of the week ending on week_end (default: the last completed session)."""
    from tsystem.config.config import ROOT
    root = Path(root) if root is not None else ROOT
    end = date.fromisoformat(str(week_end)) if week_end is not None else _default_week_end(root, now)
    data = collect(cfg, root, end, is_trading_day, run_compare, signal_functions)
    md = to_markdown(data)
    out = root / "reports"
    out.mkdir(parents=True, exist_ok=True)
    md_path = out / f"weekly_{data['week']}.md"
    json_path = out / "weekly_input.json"
    md_path.write_text(md, encoding="utf-8")
    json_path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return WeeklyReport(data, md, md_path, json_path)


def _has_data(root: Path, first: date, last: date) -> bool:
    snaps, cyc = snapshots.read_snapshots(root), read_cycles(root)
    days = list(snaps["date"]) + list(cyc["session_date"])
    return any(_in_week(d, first, last) for d in days)


def weekly_due(cfg: dict[str, Any], now: datetime, root: Path, is_trading_day: Callable[[date], bool]) -> tuple[bool, str, date | None]:
    """Due after the last session of the week and only if not already produced. Also catches up the PREVIOUS week once."""
    local = now.astimezone(market_zone(cfg)).date()
    grace = timedelta(minutes=int(cfg["settings"]["execution"]["evening_after_close_minutes"]))
    for back in (0, 7):
        monday, _ = week_bounds(local - timedelta(days=back))
        days = [monday + timedelta(days=i) for i in range(5) if is_trading_day(monday + timedelta(days=i))]
        if not days:
            continue
        end = days[-1]
        if now < session_time(cfg, end, "market_close_time") + grace:
            continue
        if (Path(root) / "reports" / f"weekly_{week_label(end)}.md").exists():
            if back == 0:
                return False, f"already produced for {week_label(end)}", None
            continue
        if back and not _has_data(root, monday, monday + timedelta(days=6)):
            continue
        return True, f"weekly report of {week_label(end)}", end
    return False, "the last session of the week is not over", None
