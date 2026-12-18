"""Light check during the session (prompt 15.2). It is NOT a trading cycle and NEVER opens positions.

Each run: 1) writes state/heartbeat.json; 2) if the market is closed it stops; 3) daily loss: above
risk.soft_daily_loss_pct → WARNING, above risk.pause_daily_loss_pct → pause; 4) every position that needs a stop must
have it at the broker: if missing it is placed again (the only orders a tick can send are stops);
5) drawdown from the maximum equity above risk.pause_drawdown_pct → pause; 6) broker not reachable → WARNING and
try again at the next run. With dry_run nothing is placed and nothing is written in the real state.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from tsystem.config.config import ROOT
from tsystem.execution import orders as od
from tsystem.execution import state as st
from tsystem.execution import trading_mode
from tsystem.execution.broker_base import Broker, BrokerAuthError, BrokerError
from tsystem.execution.dry_run import DryRunBroker
from tsystem.execution.runner import _acquire_lock, market_zone
from tsystem.monitoring import events
from tsystem.risk import killswitch


@dataclass
class TickResult:
    status: str                      # ok / market_closed / broker_unreachable / paused / busy / blocked
    warnings: list[str] = field(default_factory=list)
    stops_replaced: list[str] = field(default_factory=list)
    paused_now: bool = False


def _stop_id(day: date, position: dict[str, Any], broker: Broker) -> str:
    """Deterministic stop identifier; if the broker already holds it as canceled or expired, a variant «-r2»."""
    base = od.make_client_order_id(day, position["component"], position["ticker"], "sell", "stop")
    found = broker.get_order_by_client_id(base)
    return base if found is None or found.live else base + "-r2"


def run_tick(cfg: dict[str, Any], broker: Broker, now: datetime | None = None, dry_run: bool = False,
             root: Path | None = None) -> TickResult:
    cfg = trading_mode.cfg_for_broker(cfg, broker)       # live: tighter limits (can only reduce)
    root = root or ROOT
    events.configure(root)
    now = now or datetime.now(timezone.utc)
    paths = {"state": root / cfg["settings"]["execution"]["state_path"], "lock": root / "state" / "runner.lock",
             "heartbeat": root / "state" / "heartbeat.json"}
    if not dry_run:
        paths["heartbeat"].parent.mkdir(parents=True, exist_ok=True)
        paths["heartbeat"].write_text(json.dumps({"time_utc": now.astimezone(timezone.utc).isoformat(timespec="seconds")})
                                      + "\n", encoding="utf-8")
    taken = _acquire_lock(paths["lock"], cfg, now)
    if taken != "ok":
        events.emit("INFO", "TICK_BUSY", "a cycle is running (or a lock is present): the tick does nothing")
        return TickResult("busy")
    try:
        return _tick(cfg, broker, now, dry_run, root, paths)
    finally:
        try:
            paths["lock"].unlink()
        except OSError:
            pass


def _tick(cfg: dict[str, Any], real_broker: Broker, now: datetime, dry_run: bool, root: Path,
          paths: dict[str, Path]) -> TickResult:
    broker: Broker = DryRunBroker(real_broker) if dry_run else real_broker
    result = TickResult("ok")
    try:
        clock = broker.get_clock()
        if not clock.is_open:
            return TickResult("market_closed")
        stored = st.load_state(paths["state"])
        state = st.copy_state(stored) if dry_run else stored
        account = broker.get_account()
        open_orders = broker.get_open_orders()
    except BrokerAuthError as exc:
        events.emit("CRITICAL", "BROKER_AUTH", f"broker keys refused: {exc}")
        if not dry_run:
            killswitch.pause("broker keys refused", "automatic", {"where": "tick"}, root, now)
        return TickResult("blocked", paused_now=not dry_run)
    except BrokerError as exc:
        events.emit("WARNING", "TICK_BROKER_UNREACHABLE", f"broker not reachable: {exc}; trying again at the next run")
        return TickResult("broker_unreachable", [str(exc)])
    except st.StateError as exc:
        events.emit("CRITICAL", "STATE_UNREADABLE", str(exc))
        return TickResult("blocked")

    r = cfg["risk"]
    loss = (max(0.0, (account.last_equity - account.equity) / account.last_equity * 100)
            if account.last_equity > 0 else 0.0)
    peak = max(float(state.get("max_equity") or 0.0), account.equity)
    drawdown = max(0.0, (peak - account.equity) / peak * 100) if peak > 0 else 0.0
    if loss > float(r["pause_daily_loss_pct"]):
        text = f"daily loss {loss:.2f}% beyond the pause threshold {r['pause_daily_loss_pct']}%"
        result.warnings.append(text)
        if not dry_run:
            result.paused_now = killswitch.pause(text, "automatic", {"daily_loss_pct": round(loss, 4)}, root, now)
    elif loss > float(r["soft_daily_loss_pct"]):
        text = (f"daily loss {loss:.2f}% beyond {r['soft_daily_loss_pct']}%: new sleeve entries will be blocked "
                "by the evening cycle")
        result.warnings.append(text)
        events.emit("WARNING", "TICK_DAILY_LOSS", text)
    if drawdown > float(r["pause_drawdown_pct"]):
        text = f"drawdown {drawdown:.2f}% beyond the pause threshold {r['pause_drawdown_pct']}%"
        result.warnings.append(text)
        if not dry_run:
            result.paused_now = killswitch.pause(text, "automatic", {"drawdown_pct": round(drawdown, 4)}, root, now) \
                or result.paused_now

    # stops: only these orders can be sent by a tick
    live = {o.client_order_id for o in open_orders if o.live}
    today = now.astimezone(market_zone(cfg)).date()
    missing = [p for p in state["positions"]
               if p["status"] == "open" and p.get("stop_pct") is not None and p.get("stop_order_id") not in live]
    for p in missing:
        sid = p.get("stop_order_id")
        previous = broker.get_order_by_client_id(sid) if sid else None
        if previous is not None and previous.status in ("filled", "partially_filled"):
            text = f"{p['component']}/{p['ticker']}: the stop was triggered: the morning check will close the position"
            events.emit("WARNING", "TICK_STOP_TRIGGERED", text)
            result.warnings.append(text)
            continue
        reference = p.get("entry_price")
        price = p.get("stop_price") or (od._round_stop(float(reference) * (1 - float(p["stop_pct"]) / 100))
                                        if reference else None)
        if price is None:
            events.emit("CRITICAL", "TICK_STOP_IMPOSSIBLE", f"{p['component']}/{p['ticker']}: stop missing and "
                        "no entry price to compute it: check by hand")
            result.warnings.append(f"{p['component']}/{p['ticker']}: stop missing, cannot be recomputed")
            continue
        order = od.PlannedOrder(component=p["component"], ticker=p["ticker"], side="sell", qty=int(p["shares"]),
                                order_type="stop", client_order_id=_stop_id(today, p, broker),
                                reason="stop placed again by the tick", stop_price=float(price),
                                stop_pct=float(p["stop_pct"]))
        outcomes = od.queue_orders(broker, [order], state, None if dry_run else paths["state"], today)
        text = f"{p['component']}/{p['ticker']}: stop missing at the broker, placed again ({outcomes[0].outcome})"
        events.emit("WARNING", "TICK_STOP_REPLACED", text)
        result.warnings.append(text)
        result.stops_replaced.append(order.client_order_id)
    return result
