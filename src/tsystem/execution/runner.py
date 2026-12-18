"""Runner (prompt 15.1): the evening cycle and the morning check, idempotent and fail-safe.

EVENING (after the close): decides on the close that just happened and queues the orders that the broker will
execute at the next open. MORNING (after the open): checks what was executed, updates the state with the REAL
prices, places the stops, reconciles. General rule: when in doubt, no orders and a warning; every step writes an
event in logs/events.jsonl.

Exit codes: 0 ok / «nothing to do» / «already done» / «already running»; 2 blocked for safety
(reconciliation, data, state, stale lock, broker keys refused); 3 unexpected error.

Nothing here switches live trading on: the mode (paper unless the protected activation of docs/decisions/live_mode.md is on) is decided by the broker adapter.
The weights come from execution/pipeline.py (same source as the backtest); the plan of the orders from
execution/dry_run.plan_orders. With dry_run=True nothing is sent, canceled or written in the real state.
"""
from __future__ import annotations

import json
import os
import time as time_module
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from tsystem.config.config import ROOT
from tsystem.data.operational import update_operational
from tsystem.data.providers import DataProvider
from tsystem.execution import orders as od
from tsystem.execution import state as st
from tsystem.execution import trading_mode
from tsystem.execution.broker_base import Broker, BrokerAuthError, BrokerError, OrderStatus
from tsystem.execution.dry_run import DryRunBroker, plan_orders
from tsystem.execution.pipeline import DataNotFresh
from tsystem.execution.reconcile import explain, reconcile
from tsystem.monitoring import events
from tsystem.portfolio.allocation import EmptyAccount, SignalFunctions
from tsystem.risk import killswitch

DataSource = Callable[[date], dict[str, pd.DataFrame]]
EXIT_OK, EXIT_BLOCKED, EXIT_ERROR = 0, 2, 3
FINAL_ENTRY_STATES = ("filled", "partially_filled")
DEAD_STATES = ("canceled", "rejected", "expired")


@dataclass
class RunResult:
    """Outcome of a cycle."""

    code: int
    status: str            # done / nothing_to_do / already_done / already_running / blocked / error
    message: str
    cycle: str             # evening / morning
    session: str | None = None
    queued: list[dict[str, Any]] = field(default_factory=list)
    discarded: list[dict[str, Any]] = field(default_factory=list)
    risk_decision: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


# ----------------------------------------------------------------------------- calendar (market time zone)
def market_zone(cfg: dict[str, Any]) -> ZoneInfo:
    return ZoneInfo(str(cfg["settings"]["execution"]["market_timezone"]))


def session_time(cfg: dict[str, Any], day: date, key: str) -> datetime:
    """Nominal open or close of the session, as an aware datetime in the market time zone (zoneinfo, never a fixed offset)."""
    value = time.fromisoformat(str(cfg["settings"]["execution"][key]))
    return datetime.combine(day, value, tzinfo=market_zone(cfg))


def last_closed_session(cfg: dict[str, Any], broker: Broker, now: datetime) -> tuple[date, datetime] | None:
    """The LAST CLOSED session (not «today»): its date and its close. None if none in the last 10 days.

    On a weekend, on a holiday or after midnight of the market time zone it still finds the session
    that has to be decided, so that its decision is never lost.
    """
    local = now.astimezone(market_zone(cfg))
    for back in range(0, 11):
        day = local.date() - timedelta(days=back)
        if not broker.is_trading_day(day):
            continue
        close = session_time(cfg, day, "market_close_time")
        if close <= now:
            return day, close
    return None


# ----------------------------------------------------------------------------- lock, files
def _paths(cfg: dict[str, Any], root: Path) -> dict[str, Path]:
    return {"state": root / cfg["settings"]["execution"]["state_path"], "lock": root / "state" / "runner.lock",
            "pause": root / "state" / "PAUSE", "last_run": root / "logs" / "last_run.json"}


def _acquire_lock(path: Path, cfg: dict[str, Any], now: datetime) -> str:
    """Returns «ok» (lock taken), «running» (recent lock) or «stale» (old lock: never removed automatically)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    limit = timedelta(minutes=int(cfg["settings"]["execution"]["lock_max_age_minutes"]))
    for _ in range(2):
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                started = datetime.fromisoformat(json.loads(path.read_text(encoding="utf-8"))["started_utc"])
            except (OSError, ValueError, KeyError, json.JSONDecodeError):
                return "stale"   # unreadable lock: treated as old, never deleted
            return "running" if now - started < limit else "stale"
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"started_utc": now.astimezone(timezone.utc).isoformat(), "pid": os.getpid()}, handle)
        return "ok"
    return "running"


def _write_last_run(path: Path, result: RunResult, started: float, dry_run: bool) -> None:
    record = {"date": result.session, "cycle": result.cycle, "outcome": result.status, "message": result.message,
              "exit_code": result.code, "queued_orders": result.queued, "discarded_orders": result.discarded,
              "risk_decision": result.risk_decision, "duration_seconds": round(time_module.monotonic() - started, 3),
              "dry_run": dry_run, "written_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(events.redact(record), indent=2, ensure_ascii=False, default=str) + "\n",
                        encoding="utf-8")
    except OSError:
        pass


def apply_ai_layer(context: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Optional AI layer: DISABLED. In the future it may only choose between engine and safe asset for the core,
    never create orders. Now it returns the context unchanged."""
    events.emit("INFO", "EVE_07_AI_LAYER", "AI layer disabled")
    return context


def _count(state: dict[str, Any], key: str, reset: bool = False) -> int:
    state["counters"][key] = 0 if reset else int(state["counters"].get(key, 0)) + 1
    return int(state["counters"][key])


def _finish_blocked(result: RunResult, state: dict[str, Any] | None, state_path: Path, dry_run: bool,
                    counter: str | None = "consecutive_blocks", cfg: dict[str, Any] | None = None,
                    root: Path | None = None) -> RunResult:
    """Common exit for a block: counter in the state (if real run); too many blocks in a row → automatic pause."""
    if state is not None and counter and not dry_run:
        n = _count(state, counter)
        result.details["consecutive_" + counter.split("_", 1)[1]] = n
        try:
            st.save_state(state, state_path)
        except (OSError, st.StateError):
            pass
        if cfg is not None:
            killswitch.pause_if_too_many_blocks(state, cfg, root)
    return result


def _sync_cycles(root: Path, dry_run: bool) -> None:
    """Copies the completed cycles into logs/cycles.csv (history for the weekly report). It never breaks a cycle."""
    if dry_run:
        return
    try:
        from tsystem.monitoring.weekly import sync_cycles
        sync_cycles(root)
    except Exception as exc:  # noqa: BLE001 - a log problem must not stop trading: it is only reported
        events.emit("WARNING", "CYCLES_LOG", f"logs/cycles.csv not updated: {type(exc).__name__}: {exc}")


# ----------------------------------------------------------------------------- evening
def run_evening(cfg: dict[str, Any], broker: Broker, now: datetime | None = None, dry_run: bool = False,
                force: bool = False, root: Path | None = None, provider: DataProvider | None = None,
                data_source: DataSource | None = None, signal_functions: SignalFunctions | None = None,
                sleep: Callable[[float], None] = time_module.sleep) -> RunResult:
    """Evening cycle. See the module docstring. data_source/signal_functions are for tests."""
    cfg = trading_mode.cfg_for_broker(cfg, broker)       # live: tighter limits (can only reduce)
    root = root or ROOT
    events.configure(root)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("«now» must have a time zone.")
    started = time_module.monotonic()
    paths = _paths(cfg, root)
    taken = _acquire_lock(paths["lock"], cfg, now)
    if taken == "running":
        events.emit("INFO", "RUNNER_ALREADY_RUNNING", "already running: a recent lock exists")
        return RunResult(EXIT_OK, "already_running", "already running", "evening")
    if taken == "stale":
        events.emit("CRITICAL", "RUNNER_STALE_LOCK",
                    "stale lock: a cycle may have stopped halfway; check, then use scripts/clear_lock.py")
        return RunResult(EXIT_BLOCKED, "blocked", "stale lock", "evening")
    state: dict[str, Any] | None = None
    try:
        result, state = _evening(cfg, broker, now, dry_run, force, root, paths, provider, data_source,
                                 signal_functions, sleep)
    except BrokerAuthError as exc:
        events.emit("CRITICAL", "BROKER_AUTH", f"broker keys refused: {exc}")
        if not dry_run:
            killswitch.pause("broker keys refused", "automatic", {"where": "evening cycle"}, root, now)
        result = _finish_blocked(RunResult(EXIT_BLOCKED, "blocked", "broker keys refused", "evening"), state,
                                 paths["state"], dry_run)
    except Exception as exc:  # noqa: BLE001 - any unexpected error: no further orders, exit 3
        events.emit("CRITICAL", "EVENING_ERROR", f"unexpected error: {type(exc).__name__}: {exc}")
        result = RunResult(EXIT_ERROR, "error", f"unexpected error: {type(exc).__name__}", "evening")
        try:
            fresh = st.load_state(paths["state"])
            if not dry_run:
                _count(fresh, "consecutive_errors")
                st.save_state(fresh, paths["state"])
                killswitch.pause_if_too_many_blocks(fresh, cfg, root)
        except Exception:  # noqa: BLE001 - the state is not touched if it cannot be read
            pass
    finally:
        if taken == "ok":
            try:
                paths["lock"].unlink()
            except OSError:
                pass
    _write_last_run(paths["last_run"], result, started, dry_run)
    _sync_cycles(root, dry_run)
    return result


def _evening(cfg: dict[str, Any], real_broker: Broker, now: datetime, dry_run: bool, force: bool, root: Path,
             paths: dict[str, Path], provider: DataProvider | None, data_source: DataSource | None,
             signal_functions: SignalFunctions | None, sleep: Callable[[float], None]
             ) -> tuple[RunResult, dict[str, Any] | None]:
    ex = cfg["settings"]["execution"]
    broker: Broker = DryRunBroker(real_broker) if dry_run else real_broker
    try:
        stored = st.load_state(paths["state"])
    except st.StateError as exc:
        events.emit("CRITICAL", "STATE_UNREADABLE", str(exc))
        return RunResult(EXIT_BLOCKED, "blocked", "state file not readable", "evening"), None
    state = st.copy_state(stored) if dry_run else stored

    # 1) BLOCK
    paused = killswitch.is_paused(root)
    events.emit("WARNING" if paused else "INFO", "EVE_01_BLOCK",
                "pause active: only exits are allowed" if paused else "no pause")
    drift = killswitch.config_drift(root)       # prompt 17.3: configuration changed outside the change log
    if drift:
        paused = True
        events.emit("CRITICAL", "EVE_DRIFT", drift + ": only exits are allowed until the change is registered or restored")

    # 2) CALENDAR: the last CLOSED session, in the time zone of the market
    found = last_closed_session(cfg, broker, now)
    if found is None:
        events.emit("INFO", "EVE_02_CALENDAR", "nothing to do: no closed session found in the last 10 days")
        return RunResult(EXIT_OK, "nothing_to_do", "nothing to do", "evening"), state
    session, close = found
    clock = broker.get_clock()
    after_close = (now - close).total_seconds() / 60
    to_open = (clock.next_open - now).total_seconds() / 60
    reasons = []
    if clock.is_open:
        reasons.append("the market is open")
    if after_close < int(ex["evening_after_close_minutes"]):
        reasons.append(f"only {after_close:.0f} minutes after the close (minimum {ex['evening_after_close_minutes']})")
    if not clock.is_open and to_open < int(ex["evening_min_minutes_before_open"]):
        reasons.append(f"only {to_open:.0f} minutes to the next open (minimum {ex['evening_min_minutes_before_open']})")
    if reasons and not force:
        events.emit("INFO", "EVE_02_CALENDAR", "nothing to do: " + "; ".join(reasons))
        return RunResult(EXIT_OK, "nothing_to_do", "nothing to do", "evening", str(session)), state
    if reasons:
        events.emit("WARNING", "EVE_02_CALENDAR", "forced outside the window: " + "; ".join(reasons))
    if (not dry_run and not force and stored.get("last_evening_run") == session.isoformat()):
        events.emit("INFO", "EVE_02_CALENDAR", f"already done for the session {session}")
        return RunResult(EXIT_OK, "already_done", "already done", "evening", str(session)), state
    events.emit("INFO", "EVE_02_CALENDAR", f"deciding on the session of {session}")

    def blocked(code: str, message: str, text: str) -> tuple[RunResult, dict[str, Any]]:
        events.emit("CRITICAL", code, message)
        return _finish_blocked(RunResult(EXIT_BLOCKED, "blocked", text, "evening", str(session)), state,
                               paths["state"], dry_run, cfg=cfg, root=root), state

    # 3) RECONCILIATION (14.3)
    report = reconcile(state, broker, cfg, session)
    if report.outcome == "block":
        return blocked("EVE_03_RECONCILE", "reconciliation in BLOCK: " + "; ".join(report.blocking_reasons),
                       "reconciliation block")
    events.emit("INFO" if report.outcome == "ok" else "WARNING", "EVE_03_RECONCILE",
                f"reconciliation {report.outcome}", {"explanation": explain(report)})

    # 4) DATA
    try:
        if data_source is not None:
            data = data_source(session)
        elif provider is not None:
            data = update_operational(cfg, provider, session, root, sleep)
        else:
            raise FileNotFoundError("No data source: a provider or data_source is needed to update the data.")
    except (DataNotFresh, FileNotFoundError) as exc:
        return blocked("EVE_04_DATA", f"data not ready: {exc}", "data not up to date")
    events.emit("INFO", "EVE_04_DATA", "operational data up to date", {"tickers": sorted(data)})

    # 4b) SUSPENSION of new entries (prompt 17.1): only ADDS components, only REDUCES risk; removed only by 17.3
    try:
        from tsystem.learning.kill_lines import proposed_suspensions
        for component, why in proposed_suspensions(root):
            if st.suspend_component(state, component):
                events.emit("CRITICAL", "EVE_SUSPEND", f"{component}: new entries suspended ({why})", {"component": component})
    except Exception as exc:  # noqa: BLE001 - a reading problem never blocks the cycle
        events.emit("WARNING", "EVE_SUSPEND", f"suspension step not evaluated: {type(exc).__name__}: {exc}")

    # 5-9) REGIMES, SIGNALS, WEIGHTS, RISK: one single computation (execution/pipeline.py, same source as the backtest)
    try:
        plan = plan_orders(cfg, data, state, broker, session, signal_functions)
    except DataNotFresh as exc:
        return blocked("EVE_04_DATA", f"data not ready: {exc}", "data not up to date")
    except EmptyAccount as exc:
        plan = None
        events.emit("INFO", "EVE_05_REGIMES", f"no active component: {exc}")
    if plan is not None and plan.outcome == "blocked":
        return blocked("EVE_03_RECONCILE", "plan blocked: " + "; ".join(plan.blocking), "plan blocked")
    weights = plan.weights if plan is not None else None
    if weights is not None:
        events.emit("INFO", "EVE_05_REGIMES", "regimes computed", {"regimes": weights.regimes})
        events.emit("INFO", "EVE_06_SIGNALS", "signals computed", {"explanation": weights.explanation})
    context = apply_ai_layer({"weights": weights}, cfg)                                    # 7)
    weights = context["weights"]
    if weights is not None:
        events.emit("INFO", "EVE_08_WEIGHTS", "target weights computed", {"approved": weights.approved})
        events.emit("INFO" if weights.decision in ("ok", "reduced") else "WARNING", "EVE_09_RISK",
                    f"risk level: {weights.decision}", {"reasons": weights.reasons})
        if weights.decision == "pause" and not dry_run:
            killswitch.pause("risk level in pause: " + "; ".join(f"{c}: {t}" for c, t in weights.reasons),
                             "automatic", {"metrics": weights.metrics}, root, now)
            paused = True

    # 10) ORDERS
    planned = list(plan.plan.orders) if plan is not None and plan.plan is not None else []
    discarded = [dict(d) for d in (plan.plan.discarded if plan is not None and plan.plan is not None else [])]
    if paused:
        for o in [o for o in planned if o.side != "sell"]:
            discarded.append({"component": o.component, "ticker": o.ticker, "side": o.side,
                              "reason": "system paused: only exits are allowed"})
        planned = [o for o in planned if o.side == "sell"]
    results = od.queue_orders(broker, planned, state, None if dry_run else paths["state"], session) if planned else []
    if plan is not None and plan.plan is not None:
        for flag in plan.plan.stop_flags_to_clear:
            state["stop_triggered"] = [f for f in state["stop_triggered"]
                                       if (f["component"], f["ticker"]) != tuple(flag)]
    for r in results:
        if r.outcome in ("rejected", "to_retry", "not_sent"):
            events.emit("WARNING", "EVE_10_ORDERS", f"order {r.client_order_id}: {r.outcome}: {r.detail}")
    queued = [{"client_order_id": r.client_order_id, "outcome": r.outcome} for r in results]
    events.emit("INFO", "EVE_10_ORDERS", f"{len(queued)} orders queued, {len(discarded)} discarded"
                + (" (dry-run: nothing sent)" if dry_run else ""), {"queued": queued, "discarded": discarded})

    # 11) LOG and state: ALSO when there is no component and no order, otherwise the cycle would never be «done»
    state["last_evening_run"] = session.isoformat()
    _count(state, "consecutive_blocks", reset=True)
    _count(state, "consecutive_errors", reset=True)
    if not dry_run:
        st.save_state(state, paths["state"])
    events.emit("INFO", "EVE_11_LOG", "evening cycle completed", {"session": session.isoformat()})
    return RunResult(EXIT_OK, "done", "evening cycle completed", "evening", session.isoformat(), queued, discarded,
                     weights.decision if weights is not None else None), state


# ----------------------------------------------------------------------------- morning
def _apply_order_outcomes(state: dict[str, Any], broker: Broker, today: date,
                          executed: list[tuple[dict[str, Any], OrderStatus]] | None = None
                          ) -> tuple[list[OrderStatus], list[str]]:
    """Asks the broker about every order still queued and updates the state with REAL quantities and prices.

    Returns (entries filled even in part, warnings).
    """
    fills: list[OrderStatus] = []
    warnings: list[str] = []
    for entry in list(state["pending_orders"]):
        if entry["status"] not in st.QUEUED_STATES:
            continue
        found = broker.get_order_by_client_id(entry["client_order_id"])
        if found is None:
            warnings.append(f"order {entry['client_order_id']} not found at the broker (state: {entry['status']})")
            continue
        comp, ticker = entry["component"], entry["ticker"]
        pos = st.find_position(state, comp, ticker)
        kind = (entry["side"], entry["order_type"])
        if found.status in FINAL_ENTRY_STATES and found.qty_filled > 0:
            if executed is not None:   # prompt 16.1: every confirmed execution goes to the journal
                executed.append((dict(entry), found))
            if kind == ("buy", "open") and pos is not None and pos["status"] == "entering":
                pos.update(shares=int(found.qty_filled), entry_price=found.avg_fill_price, status="open",
                           entry_date=today.isoformat())
                fills.append(found)
                if found.qty_filled < entry["qty"]:
                    warnings.append(f"{comp}/{ticker}: entry filled only in part ({found.qty_filled} of "
                                    f"{entry['qty']} shares): the state holds the real quantity")
            elif kind == ("sell", "open") and pos is not None:
                left = int(pos["shares"]) - int(found.qty_filled)
                if left > 0:
                    pos.update(shares=left, status="open")
                    warnings.append(f"{comp}/{ticker}: exit filled only in part ({found.qty_filled} shares): "
                                    f"{left} still held")
                else:
                    state["positions"].remove(pos)
            elif kind == ("sell", "stop") and pos is not None:
                left = int(pos["shares"]) - int(found.qty_filled)
                if left > 0:
                    pos.update(shares=left)
                else:
                    state["positions"].remove(pos)
                if not any((f["component"], f["ticker"]) == (comp, ticker) for f in state["stop_triggered"]):
                    state["stop_triggered"].append({"component": comp, "ticker": ticker})
                warnings.append(f"{comp}/{ticker}: STOP TRIGGERED: position closed, no re-entry until the "
                                "target returns to zero")
            entry["status"] = found.status
            entry["broker_order_id"] = found.broker_order_id
        elif found.status in DEAD_STATES:
            entry["status"] = found.status
            entry["detail"] = found.reason or f"order {found.status}"
            if kind == ("buy", "open") and pos is not None and pos["status"] == "entering":
                state["positions"].remove(pos)
            elif kind == ("sell", "open") and pos is not None and pos["status"] == "exiting":
                pos["status"] = "open"
            elif kind == ("sell", "stop") and pos is not None:
                pos["stop_order_id"], pos["stop_price"] = None, None
            warnings.append(f"{comp}/{ticker}: order {entry['client_order_id']} {found.status}"
                            + (f" ({found.reason})" if found.reason else ""))
    return fills, warnings


_KINDS = {("buy", "open"): "entry", ("sell", "open"): "exit", ("sell", "stop"): "stop"}


def _record_registers(cfg: dict[str, Any], root: Path, state: dict[str, Any], account: Any, today: date,
                      executed: list[tuple[dict[str, Any], OrderStatus]], blocked: bool) -> None:
    """Writes journal rows, the snapshot of the day and the dashboard. NON blocking: a failure is a WARNING."""
    from tsystem.monitoring import dashboard, journal, snapshots
    try:
        for entry, found in executed:
            kind = _KINDS.get((entry["side"], entry["order_type"]))
            if kind is None:
                continue
            journal.append_fill(root, session_date=today, signal_date=entry.get("decision_date"),
                                component=entry["component"], ticker=entry["ticker"], side=entry["side"],
                                qty=int(found.qty_filled), fill_price=float(found.avg_fill_price),
                                ref_price=journal.reference_close(root, entry["ticker"], entry.get("decision_date")),
                                client_order_id=entry["client_order_id"], kind=kind)
        status = "blocked" if blocked else ("paused" if killswitch.is_paused(root) else "ok")
        queued = sum(1 for o in state["pending_orders"] if o.get("decision_date") == today.isoformat())
        snapshots.append_snapshot(root, day=today, equity=float(account.equity), cash=float(account.cash),
                                  positions_count=len(state["positions"]), max_equity=float(state["max_equity"]),
                                  status=status, orders_queued=queued, orders_filled=len(executed))
    except Exception as exc:  # noqa: BLE001
        events.emit("WARNING", "MOR_REGISTERS", f"journal or snapshot not written: {type(exc).__name__}: {exc}")
    try:
        dashboard.build_dashboard(cfg, root)
    except Exception as exc:  # noqa: BLE001
        events.emit("WARNING", "MOR_DASHBOARD", f"dashboard not built: {type(exc).__name__}: {exc}")


def run_morning(cfg: dict[str, Any], broker: Broker, now: datetime | None = None, dry_run: bool = False,
                force: bool = False, root: Path | None = None) -> RunResult:
    """Morning check. See the module docstring."""
    cfg = trading_mode.cfg_for_broker(cfg, broker)       # live: tighter limits (can only reduce)
    root = root or ROOT
    events.configure(root)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("«now» must have a time zone.")
    started = time_module.monotonic()
    paths = _paths(cfg, root)
    taken = _acquire_lock(paths["lock"], cfg, now)
    if taken == "running":
        events.emit("INFO", "RUNNER_ALREADY_RUNNING", "already running: a recent lock exists")
        return RunResult(EXIT_OK, "already_running", "already running", "morning")
    if taken == "stale":
        events.emit("CRITICAL", "RUNNER_STALE_LOCK",
                    "stale lock: a cycle may have stopped halfway; check, then use scripts/clear_lock.py")
        return RunResult(EXIT_BLOCKED, "blocked", "stale lock", "morning")
    try:
        result = _morning(cfg, broker, now, dry_run, force, paths, root)
    except BrokerAuthError as exc:
        events.emit("CRITICAL", "BROKER_AUTH", f"broker keys refused: {exc}")
        if not dry_run:
            killswitch.pause("broker keys refused", "automatic", {"where": "morning check"}, root, now)
        result = RunResult(EXIT_BLOCKED, "blocked", "broker keys refused", "morning")
    except Exception as exc:  # noqa: BLE001
        events.emit("CRITICAL", "MORNING_ERROR", f"unexpected error: {type(exc).__name__}: {exc}")
        result = RunResult(EXIT_ERROR, "error", f"unexpected error: {type(exc).__name__}", "morning")
    finally:
        if taken == "ok":
            try:
                paths["lock"].unlink()
            except OSError:
                pass
    _write_last_run(paths["last_run"], result, started, dry_run)
    _sync_cycles(root, dry_run)
    return result


def _morning(cfg: dict[str, Any], real_broker: Broker, now: datetime, dry_run: bool, force: bool,
             paths: dict[str, Path], root: Path) -> RunResult:
    ex = cfg["settings"]["execution"]
    broker: Broker = DryRunBroker(real_broker) if dry_run else real_broker
    try:
        stored = st.load_state(paths["state"])
    except st.StateError as exc:
        events.emit("CRITICAL", "STATE_UNREADABLE", str(exc))
        return RunResult(EXIT_BLOCKED, "blocked", "state file not readable", "morning")
    state = st.copy_state(stored) if dry_run else stored
    today = now.astimezone(market_zone(cfg)).date()
    if not broker.is_trading_day(today):
        events.emit("INFO", "MOR_01_CALENDAR", f"nothing to do: {today} is not a trading day")
        return RunResult(EXIT_OK, "nothing_to_do", "nothing to do", "morning", str(today))
    open_at = session_time(cfg, today, "market_open_time")
    minutes = (now - open_at).total_seconds() / 60
    if minutes < int(ex["morning_after_open_minutes"]) and not force:
        events.emit("INFO", "MOR_01_CALENDAR",
                    f"nothing to do: {minutes:.0f} minutes after the open (minimum {ex['morning_after_open_minutes']})")
        return RunResult(EXIT_OK, "nothing_to_do", "nothing to do", "morning", str(today))
    if not dry_run and not force and stored.get("last_morning_check") == today.isoformat():
        events.emit("INFO", "MOR_01_CALENDAR", f"already done for {today}")
        return RunResult(EXIT_OK, "already_done", "already done", "morning", str(today))
    events.emit("INFO", "MOR_01_CALENDAR", f"morning check of {today}")
    state_path = None if dry_run else paths["state"]

    # 1-3) executions, real prices, exits, triggered stops
    executed: list[tuple[dict[str, Any], OrderStatus]] = []
    fills, warnings = _apply_order_outcomes(state, broker, today, executed)
    for w in warnings:
        events.emit("WARNING", "MOR_02_EXECUTIONS", w)
    events.emit("INFO", "MOR_02_EXECUTIONS", f"{len(fills)} entries confirmed")
    if not dry_run:
        st.save_state(state, paths["state"])

    # 4) stops for the entries just confirmed (at the REAL price)
    stops = od.build_stop_orders(state, fills, cfg, today)
    stop_results = od.queue_orders(broker, stops, state, state_path, today) if stops else []
    for r in stop_results:
        if r.outcome not in ("accepted", "already_sent"):
            events.emit("CRITICAL", "MOR_03_STOPS", f"stop {r.client_order_id} NOT placed: {r.outcome}: {r.detail}")
    events.emit("INFO", "MOR_03_STOPS", f"{len(stops)} stops placed")

    # 5) reconciliation
    report = reconcile(state, broker, cfg, today)
    blocked = report.outcome == "block"
    if blocked:
        events.emit("CRITICAL", "MOR_04_RECONCILE", "reconciliation in BLOCK: " + "; ".join(report.blocking_reasons),
                    {"explanation": explain(report)})
        _count(state, "consecutive_blocks")
    else:
        events.emit("INFO" if report.outcome == "ok" else "WARNING", "MOR_04_RECONCILE",
                    f"reconciliation {report.outcome}")
        _count(state, "consecutive_blocks", reset=True)

    # 6) maximum equity
    account = broker.get_account()
    state["max_equity"] = max(float(state.get("max_equity") or 0.0), float(account.equity))
    state["last_morning_check"] = today.isoformat()
    if not dry_run:
        st.save_state(state, paths["state"])
        if blocked:
            killswitch.pause_if_too_many_blocks(state, cfg, root)

    # 6b) journal, snapshot and dashboard (prompt 16.1): nothing real is written in dry-run; a failure never blocks
    if not dry_run:
        _record_registers(cfg, root, state, account, today, executed, blocked)

    # 7) summary
    events.emit("CRITICAL" if blocked else "INFO", "MOR_05_SUMMARY",
                f"morning check completed: {len(fills)} entries, {len(stops)} stops, reconciliation {report.outcome}")
    if blocked:
        return RunResult(EXIT_BLOCKED, "blocked", "reconciliation block", "morning", str(today),
                         details={"warnings": warnings})
    return RunResult(EXIT_OK, "done", "morning check completed", "morning", str(today),
                     [{"client_order_id": s.client_order_id, "outcome": "stop"} for s in stops],
                     details={"warnings": warnings})
