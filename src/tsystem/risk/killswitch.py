"""Pause (kill switch) of the system (prompt 15.2).

The pause is the file state/PAUSE (JSON: date and time, reason, origin «automatic» or «manual», details).
It switches on BY ITSELF when needed (loss limits, repeated blocks, broker keys refused) but it is removed ONLY BY
HAND, with a written note and the phrase «RESUME OPERATIONS». The pause never closes positions: closing everything is
an explicit human action that needs the phrase «CLOSE EVERYTHING» (flatten). No function here sends orders except
flatten, and only with the phrase.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from tsystem.config.config import ROOT
from tsystem.execution import orders as od
from tsystem.execution import state as st
from tsystem.execution.broker_base import Broker, BrokerError
from tsystem.execution.reconcile import reconcile
from tsystem.monitoring import events

RESUME_PHRASE = "RESUME OPERATIONS"
FLATTEN_PHRASE = "CLOSE EVERYTHING"
MIN_NOTE_LENGTH = 10


def pause_path(root: Path | None = None) -> Path:
    return (root or ROOT) / "state" / "PAUSE"


def is_paused(root: Path | None = None) -> bool:
    return pause_path(root).exists()


def read_pause(root: Path | None = None) -> dict[str, Any] | None:
    path = pause_path(root)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"reason": "pause file present but not readable", "origin": "unknown", "details": {}}


def config_drift(root: Path | None = None) -> str | None:
    """Prompt 17.3: text if the configuration changed OUTSIDE the change log (only exits are allowed), otherwise None.

    A missing reference fingerprint is not a drift (it only appears as information in the preflight).
    """
    from tsystem.learning.change_log import drift_status
    status, detail = drift_status(root)
    return detail if status == "drift" else None


def pause(reason: str, origin: str, details: dict[str, Any] | None = None, root: Path | None = None,
          now: datetime | None = None) -> bool:
    """Switches the pause on. IDEMPOTENT: an existing pause is not overwritten (a line is added to the log).

    Returns True if the file was created now. Emits a CRITICAL event. Sends no orders.
    """
    if origin not in ("automatic", "manual"):
        raise ValueError("The origin of a pause is «automatic» or «manual».")
    path = pause_path(root)
    now = now or datetime.now(timezone.utc)
    if path.exists():
        events.emit("WARNING", "PAUSE_ALREADY_ACTIVE", f"pause already active; new reason not stored: {reason}")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"time_utc": now.astimezone(timezone.utc).isoformat(timespec="seconds"), "reason": events.redact(reason),
              "origin": origin, "details": events.redact(details or {})}
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    events.emit("CRITICAL", "PAUSE_ON", f"PAUSE ({origin}): {reason}", details)
    return True


def consecutive_problems(state: dict[str, Any]) -> int:
    """Blocks (reconciliation, data) and unexpected errors in a row, from the counters of the state."""
    c = state.get("counters", {})
    return int(c.get("consecutive_blocks", 0)) + int(c.get("consecutive_errors", 0))


def pause_if_too_many_blocks(state: dict[str, Any], cfg: dict[str, Any], root: Path | None = None) -> bool:
    """Automatic pause when the blocks in a row reach execution.max_consecutive_blocks."""
    limit = int(cfg["settings"]["execution"]["max_consecutive_blocks"])
    n = consecutive_problems(state)
    if n >= limit:
        pause(f"{n} consecutive blocks or errors (limit {limit}): look at logs/events.jsonl", "automatic",
              {"consecutive": n, "limit": limit}, root)
        return True
    return False


@dataclass
class ResumeResult:
    resumed: bool
    message: str


def _loss_and_drawdown(broker: Broker, state: dict[str, Any]) -> tuple[float, float]:
    account = broker.get_account()
    loss = max(0.0, (account.last_equity - account.equity) / account.last_equity * 100) if account.last_equity > 0 else 0.0
    peak = max(float(state.get("max_equity") or 0.0), account.equity)
    drawdown = max(0.0, (peak - account.equity) / peak * 100) if peak > 0 else 0.0
    return loss, drawdown


def resume(note: str, confirmation: str, cfg: dict[str, Any], broker: Broker, state: dict[str, Any],
           as_of: date, root: Path | None = None) -> ResumeResult:
    """Removes the pause. Refuses (and changes nothing) if:
    the phrase is wrong; the note has fewer than 10 characters; the reconciliation is not «ok»; the cause of the
    pause is still active (daily loss or drawdown still beyond the pause thresholds: resuming would pause again at once).
    On success it removes the file and writes the resumption, with the note, in docs/change_log.md.
    """
    root = root or ROOT
    if not is_paused(root):
        return ResumeResult(False, "The system is not paused: nothing to resume.")
    if confirmation.strip() != RESUME_PHRASE:
        return ResumeResult(False, f"Wrong confirmation: type exactly «{RESUME_PHRASE}». The pause stays on.")
    if len(note.strip()) < MIN_NOTE_LENGTH:
        return ResumeResult(False, f"The note is too short: write at least {MIN_NOTE_LENGTH} characters saying what "
                                   "you checked and why it is safe to resume. The pause stays on.")
    try:
        report = reconcile(state, broker, cfg, as_of)
        loss, drawdown = _loss_and_drawdown(broker, state)
    except BrokerError as exc:
        return ResumeResult(False, f"Broker not readable ({exc}): when in doubt, the pause stays on.")
    if report.outcome != "ok":
        return ResumeResult(False, f"Reconciliation is «{report.outcome}»: fix the differences first "
                                   f"({'; '.join(report.blocking_reasons) or 'unmanaged tickers'}). The pause stays on.")
    r = cfg["risk"]
    if loss > float(r["pause_daily_loss_pct"]) or drawdown > float(r["pause_drawdown_pct"]):
        return ResumeResult(False, f"The cause is still active: daily loss {loss:.2f}% (pause above "
                                   f"{r['pause_daily_loss_pct']}%), drawdown {drawdown:.2f}% (pause above "
                                   f"{r['pause_drawdown_pct']}%). Resuming would pause again at once: decide by hand "
                                   "as described in chapter 17. The pause stays on.")
    previous = read_pause(root) or {}
    pause_path(root).unlink()
    now = datetime.now(timezone.utc)
    log = root / "docs" / "change_log.md"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(f"| {now:%Y-%m-%d} | Operations resumed after a pause ({previous.get('origin')}: "
                f"{previous.get('reason')}) | {events.redact(note.strip())} | scripts/reconcile.py: ok |\n")
    events.emit("WARNING", "PAUSE_OFF", "pause removed by hand", {"note": note.strip()})
    return ResumeResult(True, "Pause removed. Operations resume at the next cycle.")


def build_flatten_orders(state: dict[str, Any], day: date) -> list[od.PlannedOrder]:
    """Exit orders (at the next open) for ALL the open positions. Positions already exiting or not yet confirmed are skipped."""
    orders = []
    for p in state["positions"]:
        if p["status"] != "open":
            continue
        orders.append(od.PlannedOrder(
            component=p["component"], ticker=p["ticker"], side="sell", qty=int(p["shares"]), order_type="open",
            client_order_id=od.make_client_order_id(day, p["component"], p["ticker"], "sell", "open"),
            reason="manual flatten: exit of every position"))
    return orders


def flatten(confirmation: str, broker: Broker, state: dict[str, Any], day: date,
            state_path: Path | None = None) -> list[od.QueueResult]:
    """Queues the exit of every open position, ONLY with the phrase «CLOSE EVERYTHING». Otherwise nothing happens."""
    if confirmation.strip() != FLATTEN_PHRASE:
        return []
    orders = build_flatten_orders(state, day)
    events.emit("CRITICAL", "FLATTEN", f"manual flatten: {len(orders)} exit orders queued")
    return od.queue_orders(broker, orders, state, state_path, day) if orders else []
