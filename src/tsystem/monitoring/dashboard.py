"""Static dashboard (prompt 16.1): reports/dashboard.html, ONE file, no external resource, in English.

It only READS (registers, state, events, strategies, operational data). It gives no judgement on the results:
every figure carries the date it refers to. Missing registers show «no data yet», never an error.
The date field of logs/events.jsonl is «time_utc» (written by monitoring/events.py); «ts_utc» is also accepted.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from tsystem.monitoring import journal as jr  # noqa: E402
from tsystem.monitoring import snapshots as sn  # noqa: E402
from tsystem.monitoring.report import COLORS, build_page, figure_to_html, guide_box, table_to_html, warning_box  # noqa: E402
from tsystem.risk import killswitch  # noqa: E402

NO_DATA = "no data yet"
RECONCILE_CODES = ("EVE_03_RECONCILE", "MOR_04_RECONCILE")
HEALTH_PREFIXES = ("HEALTH_", "EVENING_CYCLE_MISSING", "MORNING_CYCLE_MISSING")
EVENT_DAYS = 7


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def read_events(root: Path) -> list[dict[str, Any]]:
    """All the readable lines of logs/events.jsonl (a damaged line is skipped)."""
    path = Path(root) / "logs" / "events.jsonl"
    out: list[dict[str, Any]] = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _when(rec: dict[str, Any]) -> datetime | None:
    raw = rec.get("time_utc") or rec.get("ts_utc")
    try:
        t = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def recent_problems(events: list[dict[str, Any]], now: datetime, days: int = EVENT_DAYS) -> list[dict[str, Any]]:
    """WARNING and CRITICAL events of the last «days» days, newest first."""
    limit = now - timedelta(days=days)
    keep = [(t, r) for r in events if r.get("level") in ("WARNING", "CRITICAL") and (t := _when(r)) and t >= limit]
    return [r for _, r in sorted(keep, key=lambda x: x[0], reverse=True)]


def _last(events: list[dict[str, Any]], codes: tuple[str, ...] = (), prefixes: tuple[str, ...] = ()) -> dict[str, Any] | None:
    found = [r for r in events if r.get("code") in codes or any(str(r.get("code", "")).startswith(p) for p in prefixes)]
    return max(found, key=lambda r: _when(r) or datetime.min.replace(tzinfo=timezone.utc)) if found else None


def engine_reference(root: Path, engine: str | None, snaps: pd.DataFrame) -> pd.Series | None:
    """«engine only, always invested», REDUCED to the average exposure of the system in the period.

    Definition valid for the whole book (also used by the weekly report, prompt 16.3):
    reference_t = E0 x (1 + exposure x (P_t / P_0 - 1)), where E0 is the first snapshot equity, P the engine close
    and «exposure» the average of positions_value / equity over the snapshots of the period. None if not computable.
    """
    if not engine or snaps.empty:
        return None
    from tsystem.execution.dry_run import load_operational
    try:
        prices = load_operational(engine, Path(root))["close"]
    except (OSError, ValueError):
        return None
    dates = pd.to_datetime(snaps["date"])
    aligned = prices.reindex(prices.index.union(dates)).ffill().reindex(dates)
    if aligned.isna().any() or aligned.iloc[0] <= 0:
        return None
    exposure = float((snaps["positions_value"] / snaps["equity"]).mean())
    ref = float(snaps["equity"].iloc[0]) * (1 + exposure * (aligned / aligned.iloc[0] - 1))
    ref.index = snaps["date"].tolist()
    return ref


def _status_section(root: Path, events: list[dict[str, Any]], cfg: dict[str, Any]) -> str:
    state = _read_json(Path(root) / cfg["settings"]["execution"]["state_path"]) or {}
    pause = killswitch.read_pause(Path(root))
    beat = _read_json(Path(root) / "state" / "heartbeat.json") or {}
    rec = _last(events, codes=RECONCILE_CODES)
    health = _last(events, prefixes=HEALTH_PREFIXES)
    rows = [("Pause", f"YES: {pause.get('reason', '?')} (since {pause.get('time_utc', '?')}, {pause.get('origin', '?')})"
             if pause else "no"),
            ("Last evening cycle (session date)", state.get("last_evening_run") or NO_DATA),
            ("Last morning check (session date)", state.get("last_morning_check") or NO_DATA),
            ("Last tick heartbeat (UTC)", beat.get("time_utc") or NO_DATA),
            ("Last reconciliation", f"{rec.get('message')} ({rec.get('time_utc')})" if rec else NO_DATA),
            ("Last health problem recorded in the events", f"{health.get('code')}: {health.get('message')} "
             f"({health.get('time_utc')})" if health else "none recorded in the events file")]
    return table_to_html(pd.DataFrame(rows, columns=["Item", "Value"]), index=False)


def _account_section(snaps: pd.DataFrame, reference: pd.Series | None) -> str:
    if snaps.empty:
        return f"<p>{NO_DATA}</p>"
    last = snaps.iloc[-1]
    html = table_to_html(pd.DataFrame([
        ("Equity", f"{last['equity']:,.2f}", last["date"]), ("Cash", f"{last['cash']:,.2f}", last["date"]),
        ("Current drawdown", f"{last['drawdown_pct']:.2f} %", last["date"]),
        ("Maximum equity", f"{last['max_equity']:,.2f}", last["date"])], columns=["Item", "Value", "Date"]), index=False)
    fig, ax = plt.subplots(figsize=(8, 3.2))
    x = pd.to_datetime(snaps["date"])
    ax.plot(x, snaps["equity"], color=COLORS["navy"], label="account equity")
    if reference is not None:
        ax.plot(x, reference.values, color=COLORS["green"], linestyle="--",
                label="reference: engine only, always invested (scaled to average exposure)")
    ax.set_title("Equity from the first paper day")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3)
    html += figure_to_html(fig, f"Equity, paper account, {snaps['date'].iloc[0]} to {snaps['date'].iloc[-1]}")
    fig, ax = plt.subplots(figsize=(8, 2.4))
    ax.fill_between(x, -snaps["drawdown_pct"], 0, color=COLORS["blue"], alpha=0.6)
    ax.set_title("Drawdown from the maximum equity (%)")
    ax.grid(alpha=0.3)
    html += figure_to_html(fig, f"Drawdown, {snaps['date'].iloc[0]} to {snaps['date'].iloc[-1]}")
    if reference is None:
        html += guide_box("Reference not shown: the engine ticker or its operational data is not available.")
    return html


def _positions_section(root: Path, cfg: dict[str, Any]) -> str:
    state = _read_json(Path(root) / cfg["settings"]["execution"]["state_path"]) or {}
    pos = state.get("positions") or []
    if not pos:
        return f"<p>{NO_DATA}: no open position.</p>"
    df = pd.DataFrame([{"component": p.get("component"), "ticker": p.get("ticker"), "shares": p.get("shares"),
                        "entry price": p.get("entry_price"), "entry date": p.get("entry_date"),
                        "stop price": p.get("stop_price"), "status": p.get("status")} for p in pos])
    return table_to_html(df.astype(object).where(df.notna(), "—"), index=False)


def _trades_section(journal: pd.DataFrame) -> str:
    if journal.empty:
        return f"<p>{NO_DATA}</p>"
    tail = journal.tail(20).iloc[::-1]
    return table_to_html(tail.astype(object).where(tail.notna(), "—"), index=False)


def _events_section(problems: list[dict[str, Any]]) -> str:
    if not problems:
        return f"<p>No WARNING or CRITICAL event in the last {EVENT_DAYS} days (or {NO_DATA}).</p>"
    df = pd.DataFrame([{"time (UTC)": p.get("time_utc") or p.get("ts_utc"), "level": p.get("level"),
                        "code": p.get("code"), "message": p.get("message")} for p in problems[:100]])
    return table_to_html(df, index=False)


def _strategies_section(cfg: dict[str, Any]) -> str:
    strat = cfg.get("strategies") or {}
    rows = []
    core = strat.get("core") or {}
    rows.append({"component": "core", "type": "engine / safe asset", "state": core.get("state", "—"), "enabled": "—"})
    for s in strat.get("sleeves") or []:
        rows.append({"component": s.get("id"), "type": s.get("type"), "state": s.get("state"),
                     "enabled": s.get("enabled")})
    return table_to_html(pd.DataFrame(rows).astype(object), index=False)


LIMITS = ("The paper period is short and made of new data: early figures are noise as much as signal. "
          "No figure here is a forecast or a promise of return. Paper trading is simulated: it is not real money, "
          "and real fills, costs and rules may differ. Every figure shows the date it refers to.")


def build_dashboard_html(cfg: dict[str, Any], root: Path, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    root = Path(root)
    snaps, journal = sn.read_snapshots(root), jr.read_journal(root)
    events = read_events(root)
    engine = (cfg.get("strategies") or {}).get("core", {}).get("engine")
    reference = engine_reference(root, engine, snaps)
    sections = [("Status", _status_section(root, events, cfg)),
                ("Account", _account_section(snaps, reference)),
                ("Positions", _positions_section(root, cfg)),
                ("Latest trades", _trades_section(journal)),
                ("Events", _events_section(recent_problems(events, now))),
                ("Strategies", _strategies_section(cfg)),
                ("Limits and warnings", warning_box(LIMITS))]
    return build_page("Paper trading dashboard", sections,
                      f"Generated {now.isoformat(timespec='seconds')} (UTC). Paper trading only.")


def build_dashboard(cfg: dict[str, Any], root: Path, now: datetime | None = None) -> Path:
    """Writes reports/dashboard.html and returns its path."""
    page = build_dashboard_html(cfg, root, now)
    out = Path(root) / "reports" / "dashboard.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out
