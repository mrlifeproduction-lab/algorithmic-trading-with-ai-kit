"""Shut-off thresholds and states (prompt 17.1): decide IN ADVANCE, with numbers, when a satellite is stopped.

- threshold of a satellite = kill_multiple x its WORST TESTED DRAWDOWN (prompt 12.5, reports/montecarlo_<ID>.json);
- the real drawdown in paper comes from the journal (closed trades + open positions valued at the operational close);
- three exit reasons, evaluated separately: «threshold», «reselection», «anomalous»;
- states: the proposed state follows written rules; strategies.yaml is NEVER changed here (changes go through 17.3);
- the only automatic action is the SUSPENSION of new entries (execution/state.suspended_components), which can only
  reduce the risk;
- the core has no Monte Carlo: only a WARNING at watch_fraction x risk.pause_drawdown_pct, the decision is yours.

This module reads no lock window and never touches the broker.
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

from tsystem.monitoring import journal, snapshots

REASONS = ("threshold", "reselection", "anomalous")
NA = "not available"
STATES_HEADER = ["date", "component", "state", "reasons"]
CORE_WARNING = "the core crossed the attention threshold: your decision"
EVALUATED = ("active", "observation", "review")


class KillError(RuntimeError):
    """A threshold or a curve cannot be computed: clear message, never a guess."""


@dataclass(frozen=True)
class KillLine:
    strategy_id: str
    worst_tested_pct: float
    multiple: float
    threshold_pct: float


def kill_line(strategy_id: str, cfg: dict[str, Any], root: Path) -> KillLine:
    """threshold = kill_multiple x worst tested drawdown (absolute value, % of the account)."""
    path = Path(root) / "reports" / f"montecarlo_{strategy_id}.json"
    if not path.exists():
        raise KillError(f"run prompt 12.5 for this strategy: {path.name} is missing")
    try:
        worst = abs(float(json.loads(path.read_text(encoding="utf-8"))["worst_drawdown_tested_pct"]))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise KillError(f"{path.name} has no valid «worst_drawdown_tested_pct»: run prompt 12.5 again ({exc})") from exc
    if not math.isfinite(worst) or worst <= 0:
        raise KillError(f"{path.name}: the worst tested drawdown is {worst}: a threshold cannot be derived")
    multiple = float(cfg["settings"]["kill"]["kill_multiple"])
    return KillLine(strategy_id, worst, multiple, multiple * worst)


def core_attention_threshold(cfg: dict[str, Any]) -> float:
    """The core has no «worst tested drawdown»: its attention line is watch_fraction x risk.pause_drawdown_pct."""
    return float(cfg["settings"]["kill"]["watch_fraction"]) * float(cfg["risk"]["pause_drawdown_pct"])


def write_thresholds(cfg: dict[str, Any], root: Path, lines: dict[str, KillLine | str]) -> Path:
    """docs/thresholds.md: one row per satellite with the derivation, and the core criterion (a different one)."""
    k = cfg["settings"]["kill"]
    out = ["# Shut-off thresholds", "",
           "Written by `scripts/evaluate_states.py` from `reports/montecarlo_<ID>.json` (prompt 12.5). "
           "Values are EXAMPLES decided in advance: they are never changed after a loss.", "",
           "| Strategy | Worst tested drawdown (%) | Multiplier | Threshold (%) |", "|---|---|---|---|"]
    for sid, line in sorted(lines.items()):
        if isinstance(line, KillLine):
            out.append(f"| {sid} | {line.worst_tested_pct:.2f} | {line.multiple:g} | {line.threshold_pct:.2f} |")
        else:
            out.append(f"| {sid} | {line} | {k['kill_multiple']:g} | not computable |")
    out += ["", "## Core (different criterion)", "",
            f"The core has no Monte Carlo (it did not go through the funnel). Its attention line is "
            f"`watch_fraction x risk.pause_drawdown_pct` = {k['watch_fraction']:g} x {cfg['risk']['pause_drawdown_pct']:g} "
            f"= {core_attention_threshold(cfg):.2f} %. Crossing it only produces a warning: changing the core is your decision.", ""]
    path = Path(root) / "docs" / "thresholds.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")
    return path


# ------------------------------------------------------------------------------------------------ real curve
def initial_equity(cfg: dict[str, Any], root: Path) -> float:
    snaps = snapshots.read_snapshots(root)
    return float(snaps["equity"].iloc[0]) if not snaps.empty else float(cfg["settings"]["account"]["starting_capital"])


def live_curve(component: str, cfg: dict[str, Any], root: Path, end: date | str | None = None) -> pd.Series:
    """Profit curve of the component in paper, in % of the INITIAL equity of the account.

    Realised profit (closed lots, first in first out) + open lots valued at the operational close of each day.
    Costs are not in the journal (the broker declares none): the curve is GROSS. Starts from zero. Empty if no trade.
    """
    from tsystem.execution.dry_run import load_operational
    jr = journal.read_journal(root)
    rows = jr[jr["component"] == component].sort_values("session_date", kind="stable")
    if rows.empty:
        return pd.Series(dtype=float)
    tickers = sorted(set(rows["ticker"]))
    try:
        closes = {t: load_operational(t, Path(root))["close"] for t in tickers}
    except (OSError, ValueError) as exc:
        raise KillError(f"operational data missing for {component}: {exc}") from exc
    first = pd.Timestamp(rows["session_date"].min())
    last = pd.Timestamp(str(end)) if end is not None else max(c.index.max() for c in closes.values())
    days = closes[tickers[0]].index
    days = days[(days >= first) & (days <= last)]
    capital = initial_equity(cfg, root)
    lots: dict[str, list[list[float]]] = {t: [] for t in tickers}   # [qty_left, entry_price]
    realised, pointer, values = 0.0, 0, []
    records = rows.to_dict("records")
    for day in days:
        while pointer < len(records) and pd.Timestamp(records[pointer]["session_date"]) <= day:
            r = records[pointer]
            pointer += 1
            if r["kind"] == "entry":
                lots[r["ticker"]].append([float(r["qty"]), float(r["fill_price"])])
                continue
            left = float(r["qty"])
            for lot in lots[r["ticker"]]:
                take = min(lot[0], left)
                realised += take * (float(r["fill_price"]) - lot[1])
                lot[0] -= take
                left -= take
                if left <= 0:
                    break
        unreal = 0.0
        for t, ls in lots.items():
            price = float(closes[t].reindex(closes[t].index.union([day])).ffill().at[day])
            unreal += sum(q * (price - e) for q, e in ls if q > 0)
        values.append(100 * (realised + unreal) / capital)
    return pd.Series(values, index=days, dtype=float)


def curve_drawdowns(curve: pd.Series) -> tuple[float, float]:
    """(current, maximum) drawdown in percentage points of the initial equity, from the maximum of the curve (starts at 0)."""
    if curve.empty:
        return 0.0, 0.0
    peak = curve.cummax().clip(lower=0.0)
    dd = peak - curve
    return float(dd.iloc[-1]), float(dd.max())


# ------------------------------------------------------------------------------------------------ reasons
def read_reselect(root: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((Path(root) / "reports" / "reselect_status.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data.get("satellites", data) if isinstance(data, dict) else None


def stop_share_pct(trades: pd.DataFrame, window: int) -> float | None:
    """Share (%) of exits by stop among the last «window» closed trades. None if there are fewer trades."""
    if len(trades) < window:
        return None
    last = trades.sort_values("exit_date", kind="stable").tail(window)
    return 100 * float((last["exit_reason"] == "stop").mean())


def default_backtest_stop_share(cfg: dict[str, Any], root: Path, strategy_id: str) -> float | None:
    """Share of exits by stop seen in the backtest of the selection window. None if it cannot be computed."""
    try:
        from tsystem.backtest.validation import strategy_backtest
        from tsystem.data.store import load_selection
        card = next(s for s in cfg["strategies"]["sleeves"] if s["id"] == strategy_id)
        result = strategy_backtest(card, cfg, {t: load_selection(t, cfg, root) for t in card["tickers"]})
        trades = result.trades[result.trades["exit_reason"] != "end of test"]
        return 100 * float((trades["exit_reason"] == "stop").mean()) if len(trades) else None
    except Exception:  # noqa: BLE001
        return None


def default_unclear_by_component(cfg: dict[str, Any], root: Path) -> dict[str, int] | None:
    """Cases in UNCLEAR RULES per component, from the comparison of prompt 16.2. None if it cannot run."""
    try:
        from tsystem.monitoring import compare
        res = compare.compare_paper_backtest(cfg, root=root)
        if res.start is None or res.unmatched.empty:
            return {}
        bad = res.unmatched[res.unmatched["group"] == "UNCLEAR RULES"]
        return {str(k): int(v) for k, v in bad.groupby("component").size().items()}
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------------------------------------ history
def states_path(root: Path) -> Path:
    return Path(root) / "logs" / "states.csv"


def read_states(root: Path) -> pd.DataFrame:
    path = states_path(root)
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame(columns=STATES_HEADER)
    return pd.read_csv(path, dtype=str, keep_default_na=False).reindex(columns=STATES_HEADER)


def record_states(root: Path, day: str, rows: list[tuple[str, str, list[str]]]) -> int:
    """Appends (day, component, state, active reasons); one row per day and component. Returns the rows added."""
    known = {(r.date, r.component) for r in read_states(root).itertuples()}
    new = [{"date": day, "component": c, "state": s, "reasons": ";".join(r)} for c, s, r in rows if (day, c) not in known]
    if not new:
        return 0
    path = states_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=STATES_HEADER)
        if fresh:
            writer.writeheader()
        writer.writerows(new)
    return len(new)


def quiet_sessions(root: Path, component: str, needed: int,
                   is_trading_day: Callable[[date], bool] | None = None) -> bool | None:
    """True/False: were the last «needed» recorded sessions free of reasons? None = not computable (history too short
    or with missing sessions). Never «granted» when the history does not cover the period."""
    trading = is_trading_day or (lambda d: d.weekday() < 5)
    rows = read_states(root)
    rows = rows[rows["component"] == component].sort_values("date").tail(needed)
    if len(rows) < needed:
        return None
    days = [date.fromisoformat(d) for d in rows["date"]]
    for a, b in zip(days, days[1:]):
        gap = a + timedelta(days=1)
        while gap < b:
            if trading(gap):
                return None            # a session is missing in the history
            gap += timedelta(days=1)
    return all(r == "" for r in rows["reasons"])


# ------------------------------------------------------------------------------------------------ evaluation
def evaluate_states(cfg: dict[str, Any], root: Path, day: date | str | None = None, *,
                    backtest_stop_share: Callable[[str], float | None] | None = None,
                    unclear_by_component: dict[str, int] | None | str = "default",
                    is_trading_day: Callable[[date], bool] | None = None, record: bool = True) -> list[dict[str, Any]]:
    """Current and PROPOSED state of every component, with the rule applied. Never writes strategies.yaml."""
    root = Path(root)
    k = cfg["settings"]["kill"]
    when = date.fromisoformat(str(day)) if day is not None else date.today()
    reselect = read_reselect(root)
    bt_share = backtest_stop_share or (lambda sid: default_backtest_stop_share(cfg, root, sid))
    unclear = default_unclear_by_component(cfg, root) if isinstance(unclear_by_component, str) else unclear_by_component
    jr = journal.read_journal(root)
    trades = journal.closed_trades(jr, snapshots.read_snapshots(root))
    results: list[dict[str, Any]] = []
    core = (cfg.get("strategies") or {}).get("core") or {}
    if core.get("state") in EVALUATED:
        notes: list[str] = []
        try:
            current, worst = curve_drawdowns(live_curve("core", cfg, root, when))
        except KillError as exc:
            current, worst, notes = math.nan, math.nan, [str(exc)]
        limit = core_attention_threshold(cfg)
        crossed = (not math.isnan(current)) and current >= limit
        results.append({"component": "core", "kind": "core", "state": core["state"], "proposed_state": core["state"],
                        "needs_decision": crossed, "drawdown_pct": current, "max_drawdown_pct": worst,
                        "threshold_pct": limit, "reasons": {r: NA for r in REASONS},
                        "rules": ["core: no state proposal, only a warning at watch_fraction x pause_drawdown_pct"],
                        "warning": f"{CORE_WARNING}: drawdown {current:.2f} % >= {limit:.2f} %" if crossed else None,
                        "notes": notes})
    for s in (cfg.get("strategies") or {}).get("sleeves") or []:
        if s.get("state") not in EVALUATED or not s.get("enabled", False):
            continue
        sid, notes, rules = s["id"], [], []
        line: KillLine | None = None
        try:
            line = kill_line(sid, cfg, root)
        except KillError as exc:
            notes.append(str(exc))
        try:
            curve = live_curve(sid, cfg, root, when)
            current, worst = curve_drawdowns(curve)
            if curve.empty:
                notes.append("no trades yet")
        except KillError as exc:
            current, worst = math.nan, math.nan
            notes.append(str(exc))
        reasons: dict[str, Any] = {}
        # 1) threshold
        if line is None or math.isnan(current):
            reasons["threshold"] = NA
        else:
            reasons["threshold"] = current >= line.threshold_pct
            rules.append(f"threshold: drawdown {current:.2f} % against {line.threshold_pct:.2f} % "
                         f"({line.multiple:g} x {line.worst_tested_pct:.2f} %)")
        # 2) reselection
        entry = (reselect or {}).get(sid) if reselect is not None else None
        if entry is None or "consecutive_excluded_quarters" not in entry:
            reasons["reselection"] = NA
        else:
            n = int(entry["consecutive_excluded_quarters"])
            reasons["reselection"] = n >= int(k["reselect_exclusion_quarters"])
            rules.append(f"reselection: {n} consecutive quarter(s) excluded, limit {k['reselect_exclusion_quarters']}")
        # 3) anomalous behaviour
        mine = trades[trades["component"] == sid] if not trades.empty else trades
        real_share = stop_share_pct(mine, int(k["anomaly_window_trades"])) if len(mine) else None
        base = bt_share(sid)
        excess = None
        if real_share is not None and base is not None:
            excess = real_share > base + float(k["anomaly_stop_excess_pct"])
            rules.append(f"anomalous: stops {real_share:.0f} % of the last {k['anomaly_window_trades']} trades against "
                         f"{base:.0f} % in the backtest (+{k['anomaly_stop_excess_pct']:g} points allowed)")
        elif real_share is None:
            notes.append(f"fewer than {k['anomaly_window_trades']} closed trades: stop share not evaluated")
        else:
            notes.append("backtest stop share not available")
        unclear_cases = None if unclear is None else int(unclear.get(sid, 0))
        if unclear is None:
            notes.append("comparison of prompt 16.2 not available")
        elif unclear_cases:
            rules.append(f"anomalous: {unclear_cases} case(s) in UNCLEAR RULES in the comparison")
        reasons["anomalous"] = NA if (excess is None and unclear_cases is None) else bool(excess) or bool(unclear_cases)
        active = [r for r in REASONS if reasons[r] is True]
        distance = None if line is None or math.isnan(current) else line.threshold_pct - current
        watch_line = None if line is None else float(k["watch_fraction"]) * line.threshold_pct
        results.append({"component": sid, "kind": "satellite", "state": s["state"], "drawdown_pct": current,
                        "max_drawdown_pct": worst, "threshold_pct": None if line is None else line.threshold_pct,
                        "distance_pct": distance,
                        "dd_over_threshold_pct": None if line is None or math.isnan(current) else 100 * current / line.threshold_pct,
                        "reasons": reasons, "active_reasons": active, "rules": rules, "notes": notes,
                        "_watch_line": watch_line, "_current": current})
    # states.csv: the history of the active reasons (needed to count the quiet sessions)
    if record:
        record_states(root, when.isoformat(), [(r["component"], r["state"], r.get("active_reasons", [])) for r in results
                                               if r["kind"] == "satellite"])
    for r in results:
        if r["kind"] == "satellite":
            _propose(r, k, root, is_trading_day)
        r.pop("_watch_line", None)
        r.pop("_current", None)
    return results


def _propose(r: dict[str, Any], k: dict[str, Any], root: Path, is_trading_day: Callable[[date], bool] | None) -> None:
    """The WRITTEN rules of the state transitions."""
    state, active = r["state"], r["active_reasons"]
    watch_line, current = r["_watch_line"], r["_current"]
    r["needs_decision"] = False
    proposed = state
    near = watch_line is not None and not math.isnan(current) and current >= watch_line
    if state in ("active", "observation") and ("threshold" in active or "reselection" in active):
        proposed = "review"
        r["rules"].append(f"{state} -> review: reason {', '.join(a for a in active if a != 'anomalous')} is active")
    elif state == "active" and (near or "anomalous" in active):
        proposed = "observation"
        r["rules"].append("active -> observation: drawdown at or above watch_fraction x threshold, or anomalous behaviour")
    elif state == "observation":
        quiet = quiet_sessions(root, r["component"], int(k["watch_to_active_sessions"]), is_trading_day)
        if quiet is None:
            r["rules"].append(f"observation -> active: not computable (states.csv covers fewer than "
                              f"{k['watch_to_active_sessions']} consecutive sessions)")
        elif quiet and not near:
            proposed, r["needs_decision"] = "active", True
            r["rules"].append(f"observation -> active proposed: {k['watch_to_active_sessions']} quiet sessions (needs YOUR decision)")
    elif state == "review":
        if "threshold" in active or "reselection" in active:
            proposed, r["needs_decision"] = "out", True
            r["rules"].append("review -> out proposed: the reason is still active (needs YOUR decision, prompt 17.3)")
        else:
            r["rules"].append("review: waits for your decision (prompt 17.3)")
    r["proposed_state"] = proposed
    r["suspend"] = proposed in ("review", "out")


def proposed_suspensions(root: Path) -> list[tuple[str, str]]:
    """Components for which the last evaluation (reports/states.json) proposes «review» or «out»: (component, reason).
    Satellites only. The caller (evening cycle) only ADDS them to the suspended components."""
    try:
        data = json.loads((Path(root) / "reports" / "states.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    out = []
    for item in data.get("components", []):
        if item.get("kind") == "satellite" and item.get("proposed_state") in ("review", "out"):
            out.append((str(item["component"]), f"proposed state {item['proposed_state']}: "
                        + "; ".join(item.get("rules", [])[:3])))
    return out


def weekly_distances(cfg: dict[str, Any], root: Path) -> dict[str, str] | str:
    """For the weekly report (prompt 16.3): distance of each satellite from its threshold, from the last evaluation."""
    try:
        data = json.loads((Path(root) / "reports" / "states.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return NA
    out = {}
    for item in data.get("components", []):
        if item.get("kind") != "satellite":
            continue
        dist, over = item.get("distance_pct"), item.get("dd_over_threshold_pct")
        out[str(item["component"])] = NA if dist is None or over is None else \
            f"{over:.0f} % of the threshold used, {dist:.2f} points left (evaluation of {data.get('date')})"
    return out or NA
