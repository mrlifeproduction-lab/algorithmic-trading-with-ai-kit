"""From approved weights to orders, with deterministic identifiers (prompt 14.2).

The evening cycle decides; the broker executes at the open. The system must be able to run again
without damage: the same order ALWAYS has the same identifier (client_order_id), so a
second submission is rejected by the broker as a duplicate and recognised as «already sent».

Functions:
- make_client_order_id: readable and repeatable identifier, with no personal data;
- build_orders: compares approved weights and state; exits before entries; whole shares;
- build_stop_orders: stop orders on the filled entries, at the REAL fill price;
- queue_orders: writes into the state BEFORE sending (write-ahead) and sends one at a time;
- cancel_stop_before_exit: cancels the stop of a position before queueing its exit.

No function retries a submission: after a network error the broker is queried with the
client_order_id and a decision is made.
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any

from tsystem.execution.broker_base import (
    AccountInfo,
    Broker,
    BrokerAuthError,
    BrokerError,
    BrokerRejected,
    BrokerUnavailable,
    OrderRequest,
    OrderStatus,
)
from tsystem.execution.state import (
    QUEUED_STATES,
    find_order,
    find_position,
    save_state,
    stop_is_triggered,
)

PREFIX = "ts"
SMALL_REASON = "position too small for this account"
_SIDE_CODE = {"buy": "b", "sell": "s"}
_TYPE_CODE = {"open": "op", "stop": "st"}


def make_client_order_id(day: date, component: str, ticker: str, side: str, kind: str) -> str:
    """Deterministic identifier: ts-YYYYMMDD-component-TICKER-side-type-check.

    The same set of arguments always produces the same string; changing any of the
    arguments changes it (the 6-character «check» is a fingerprint of all the fields, so two
    components with similar names stay distinct even after shortening). Only letters, digits and
    hyphens; length well below the 128 characters documented by the broker. No personal data.
    """
    if side not in _SIDE_CODE or kind not in _TYPE_CODE:
        raise ValueError(f"Side or type not valid: {side!r}, {kind!r}.")
    if not component or not ticker:
        raise ValueError("Component and ticker are required for the identifier.")
    comp = re.sub(r"[^A-Za-z0-9]", "", component)[:24] or "x"
    tick = re.sub(r"[^A-Za-z0-9]", "", ticker.upper())[:10] or "x"
    check = hashlib.sha256(
        f"{day.isoformat()}|{component}|{ticker.upper()}|{side}|{kind}".encode("utf-8")).hexdigest()[:6]
    return f"{PREFIX}-{day:%Y%m%d}-{comp}-{tick}-{_SIDE_CODE[side]}-{_TYPE_CODE[kind]}-{check}"


@dataclass(frozen=True)
class PlannedOrder:
    """Order built by the system, with the readable reason."""

    component: str
    ticker: str
    side: str
    qty: int
    order_type: str
    client_order_id: str
    reason: str
    ref_price: float | None = None
    stop_price: float | None = None
    stop_pct: float | None = None

    @property
    def est_value(self) -> float | None:
        """Estimated value at the last close (or at the stop price)."""
        price = self.ref_price if self.ref_price is not None else self.stop_price
        return None if price is None else round(self.qty * price, 2)

    def to_request(self) -> OrderRequest:
        return OrderRequest(client_order_id=self.client_order_id, ticker=self.ticker, side=self.side,
                            qty=self.qty, order_type=self.order_type, stop_price=self.stop_price)


@dataclass
class OrderPlan:
    """Result of build_orders."""

    orders: list[PlannedOrder] = field(default_factory=list)
    discarded: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    stop_flags_to_clear: list[tuple[str, str]] = field(default_factory=list)


def _components(weights: dict[str, Any]) -> dict[str, dict[str, float]]:
    """{component: {ticker: weight}} from {"core": {...}, "sleeves": {id: {...}}}."""
    result = {"core": dict(weights.get("core") or {})}
    for ident, d in (weights.get("sleeves") or {}).items():
        if ident == "core":
            raise ValueError("A sleeve cannot be called «core».")
        result[str(ident)] = dict(d or {})
    return result


def _stop_pct(cfg: dict[str, Any], component: str) -> float | None:
    """Stop percentage of the sleeve from the registry; the core has no stop."""
    if component == "core":
        return None
    for card in (cfg.get("strategies") or {}).get("sleeves") or []:
        if card.get("id") == component:
            value = card.get("stop_pct")
            return None if value is None else float(value)
    raise ValueError(f"Sleeve «{component}» not present in the strategy registry.")


def build_orders(approved_weights: dict[str, Any], state: dict[str, Any], prices: dict[str, float],
                 account: AccountInfo, cfg: dict[str, Any], decision_date: date) -> OrderPlan:
    """Builds the evening's orders. Pure function: it does not change the state and does not call the broker.

    - EXITS: target 0 (or component missing) with an «open» position → all the shares.
    - ENTRIES: target > 0, no position, no stop triggered →
      shares = integer part of (weight × equity × (1 − cash_buffer_pct/100) / last close).
      The reference price is the LAST CLOSE: tomorrow's open is not known.
    - No resizing of open positions.
    - Cash: cash + ESTIMATED proceeds of the same evening's exits (at the last close,
      discounted by the buffer). Exits and entries are executed at the same open, so the
      proceeds fund the entries. An entry that exceeds the cash is reduced; if it becomes
      too small it is discarded with the reason.
    """
    ex = cfg["settings"]["execution"]
    buffer = float(ex["cash_buffer_pct"]) / 100
    minimum = float(cfg["settings"]["sizing"]["min_order_value"])
    equity = float(account.equity)
    if not math.isfinite(equity) or equity <= 0:
        raise ValueError("Account equity not valid: when in doubt no orders are built.")
    plan = OrderPlan()
    target = _components(approved_weights)
    for p in state["positions"]:
        target.setdefault(p["component"], {})

    def discard(comp: str, ticker: str, side: str, reason: str) -> None:
        plan.discarded.append({"component": comp, "ticker": ticker, "side": side, "reason": reason})

    def price_of(ticker: str) -> float | None:
        v = prices.get(ticker)
        if v is None or isinstance(v, bool):
            return None
        v = float(v)
        return v if math.isfinite(v) and v > 0 else None

    exits: list[PlannedOrder] = []
    entries: list[PlannedOrder] = []
    for comp in sorted(target, key=lambda c: (c != "core", c)):
        weights = target[comp]
        tickers = sorted(set(weights) | {p["ticker"] for p in state["positions"] if p["component"] == comp})
        for ticker in tickers:
            weight = float(weights.get(ticker, 0.0) or 0.0)
            if weight < 0:
                raise ValueError(f"{comp}/{ticker}: negative weight, the system does not open short positions.")
            pos = find_position(state, comp, ticker)
            if weight <= 0:
                if stop_is_triggered(state, comp, ticker):
                    plan.stop_flags_to_clear.append((comp, ticker))
                if pos is None:
                    continue
                if pos["status"] == "exiting":
                    plan.notes.append(f"{comp}/{ticker}: exit already queued.")
                    continue
                if pos["status"] == "entering":
                    discard(comp, ticker, "sell", "entry not yet confirmed: no exit on unverified "
                                                  "shares")
                    continue
                exits.append(PlannedOrder(
                    component=comp, ticker=ticker, side="sell", qty=int(pos["shares"]), order_type="open",
                    client_order_id=make_client_order_id(decision_date, comp, ticker, "sell", "open"),
                    reason="target at zero: exit", ref_price=price_of(ticker)))
                continue
            if pos is not None:
                continue  # position already present: no resizing
            if stop_is_triggered(state, comp, ticker):
                discard(comp, ticker, "buy", "stop triggered: no re-entry until the target returns to zero")
                continue
            price = price_of(ticker)
            if price is None:
                discard(comp, ticker, "buy", "reference price missing: when in doubt, no entry")
                continue
            shares = math.floor(weight * equity * (1 - buffer) / price)
            if shares <= 0 or shares * price < minimum:
                discard(comp, ticker, "buy", SMALL_REASON)
                continue
            entries.append(PlannedOrder(
                component=comp, ticker=ticker, side="buy", qty=shares, order_type="open",
                client_order_id=make_client_order_id(decision_date, comp, ticker, "buy", "open"),
                reason=f"target {weight:.2%}: entry", ref_price=price, stop_pct=_stop_pct(cfg, comp)))

    proceeds = sum(o.qty * o.ref_price for o in exits if o.ref_price is not None)
    if any(o.ref_price is None for o in exits):
        plan.notes.append("Proceeds of an exit cannot be estimated (price missing): not counted in the cash.")
    available = float(account.cash) + proceeds * (1 - buffer)
    if proceeds:
        plan.notes.append(f"Cash for the entries: cash {account.cash:,.2f} + ESTIMATED proceeds of the exits "
                          f"{proceeds:,.2f} at the last close, discounted by {buffer:.0%}.")
    approved: list[PlannedOrder] = []
    for o in entries:
        assert o.ref_price is not None
        cost = o.qty * o.ref_price
        if cost > available:
            reduced = math.floor(max(available, 0.0) / o.ref_price)
            if reduced <= 0 or reduced * o.ref_price < minimum:
                discard(o.component, o.ticker, "buy", f"{SMALL_REASON} (insufficient cash)")
                continue
            o = PlannedOrder(**{**o.__dict__, "qty": reduced,
                                "reason": o.reason + f"; reduced from {o.qty} to {reduced} shares for cash"})
            cost = reduced * o.ref_price
        available -= cost
        approved.append(o)
    plan.orders = exits + approved
    return plan


def _round_stop(price: float) -> float:
    """Rounds the stop price UP to the cent: the loss never exceeds stop_pct.

    The cent is used because the documentation consulted does not give another tick rule.
    """
    return float(Decimal(str(price)).quantize(Decimal("0.01"), rounding=ROUND_CEILING))


def build_stop_orders(state: dict[str, Any], fills: list[OrderStatus], cfg: dict[str, Any],
                      day: date) -> list[PlannedOrder]:
    """Stop orders for the entries just filled (even partly), at the REAL fill price.

    Each fill is linked to the position through the order ledger of the state. The core
    has no stop. The shares protected are those actually filled.
    """
    stops: list[PlannedOrder] = []
    for fill in fills:
        if fill.status not in ("filled", "partially_filled") or fill.qty_filled <= 0:
            continue
        entry = find_order(state, fill.client_order_id)
        if entry is None or entry.get("side") != "buy" or entry.get("order_type") != "open":
            continue
        comp, ticker = entry["component"], entry["ticker"]
        pct = _stop_pct(cfg, comp)
        if pct is None:
            continue
        if fill.avg_fill_price is None or fill.avg_fill_price <= 0:
            raise BrokerError(f"{comp}/{ticker}: fill without average price: the stop cannot be computed.")
        stop_price = _round_stop(fill.avg_fill_price * (1 - pct / 100))
        stops.append(PlannedOrder(
            component=comp, ticker=ticker, side="sell", qty=int(fill.qty_filled), order_type="stop",
            client_order_id=make_client_order_id(day, comp, ticker, "sell", "stop"),
            reason=f"stop {pct:g}% below the fill at {fill.avg_fill_price:.2f}",
            stop_price=stop_price, stop_pct=pct))
    return stops


@dataclass(frozen=True)
class QueueResult:
    """Outcome of queueing an order."""

    client_order_id: str
    outcome: str        # "accepted", "already_sent", "rejected", "to_retry", "not_sent"
    detail: str = ""


def _matches(found: OrderStatus, order: PlannedOrder) -> bool:
    return (found.ticker == order.ticker and found.side == order.side
            and found.qty_requested == order.qty and found.order_type == order.order_type)


def cancel_stop_before_exit(broker: Broker, position: dict[str, Any], state: dict[str, Any]) -> tuple[bool, str]:
    """Cancels the stop of a position before the exit: the broker does not accept two orders that
    commit the same shares.

    Returns (can the exit be sent?, explanation). If the cancellation fails, or if the stop
    turns out to be already filled, the exit must NOT be sent.
    """
    stop_id = position.get("stop_order_id")
    if not stop_id:
        return True, "no stop to cancel"
    found = broker.get_order_by_client_id(stop_id)
    if found is None:
        return False, f"stop {stop_id} not found at the broker: check with the reconciliation"
    if found.status in ("filled", "partially_filled"):
        return False, f"stop {stop_id} already filled: the position might no longer exist"
    if found.live:
        try:
            broker.cancel_order(found.broker_order_id)
        except BrokerError as exc:
            return False, f"cancellation of the stop {stop_id} failed: {exc}"
    entry = find_order(state, stop_id)
    if entry is not None:
        entry["status"] = "canceled"
    position["stop_order_id"] = None
    position["stop_price"] = None
    return True, f"stop {stop_id} canceled before the exit"


def _record(state: dict[str, Any], order: PlannedOrder, day: date) -> dict[str, Any]:
    entry = find_order(state, order.client_order_id)
    if entry is None:
        entry = {"client_order_id": order.client_order_id, "status": "to_send", "component": order.component,
                 "ticker": order.ticker, "side": order.side, "qty": order.qty, "order_type": order.order_type,
                 "stop_price": order.stop_price, "decision_date": day.isoformat(), "broker_order_id": None,
                 "detail": order.reason}
        state["pending_orders"].append(entry)
    return entry


def _after_acceptance(state: dict[str, Any], order: PlannedOrder, day: date) -> None:
    """Updates the positions when an order turns out to be accepted at the broker."""
    pos = find_position(state, order.component, order.ticker)
    if order.order_type == "open" and order.side == "buy" and pos is None:
        state["positions"].append({
            "component": order.component, "ticker": order.ticker, "shares": order.qty,
            "entry_date": day.isoformat(), "entry_price": None, "stop_pct": order.stop_pct,
            "stop_price": None, "stop_order_id": None, "status": "entering"})
    elif order.order_type == "open" and order.side == "sell" and pos is not None:
        pos["status"] = "exiting"
    elif order.order_type == "stop" and pos is not None:
        pos["stop_order_id"] = order.client_order_id
        pos["stop_price"] = order.stop_price


def queue_orders(broker: Broker, orders: list[PlannedOrder], state: dict[str, Any],
                 state_path: Path | None = None, day: date | None = None) -> list[QueueResult]:
    """Queues the orders: first it writes them into the state (write-ahead), then sends them ONE at a time.

    - already accepted in the ledger → not sent again;
    - entry «to_send»/«to_retry» (program interrupted or network dropped) → first the broker is
      asked whether the order exists; only if it does not exist is it sent;
    - duplicate or other rejection → the broker is queried: if the order exists and matches, it was already sent;
    - network not available → NO second submission: the broker is queried; if the order exists it
      was sent, otherwise «to_retry» (the next cycle will handle it);
    - keys refused → the state is saved and the error re-raised: the cycle stops.
    With ``state_path`` the state is saved to disk before each submission and after each outcome.
    """
    today = day or date.today()

    def save() -> None:
        if state_path is not None:
            save_state(state, state_path)

    entries = {o.client_order_id: _record(state, o, today) for o in orders}
    save()  # write-ahead: everything is written before the first submission
    outcomes: list[QueueResult] = []
    for order in orders:
        entry = entries[order.client_order_id]
        if entry["status"] not in ("to_send", "to_retry"):
            outcomes.append(QueueResult(order.client_order_id, "already_sent", f"state in the ledger: {entry['status']}"))
            continue
        try:
            existing = broker.get_order_by_client_id(order.client_order_id)
        except BrokerAuthError:
            save()
            raise
        except BrokerError as exc:
            outcomes.append(QueueResult(order.client_order_id, "not_sent",
                                        f"broker cannot be queried before the submission: {exc}"))
            entry["status"] = "to_retry"
            save()
            continue
        if existing is not None:
            outcomes.append(_accept(state, entry, order, existing, today, "already_sent"))
            save()
            continue
        if order.side == "sell" and order.order_type == "open":
            pos = find_position(state, order.component, order.ticker)
            if pos is not None and pos.get("stop_order_id"):
                ok, explanation = cancel_stop_before_exit(broker, pos, state)
                save()
                if not ok:
                    entry["status"] = "to_retry"
                    entry["detail"] = explanation
                    outcomes.append(QueueResult(order.client_order_id, "not_sent", explanation))
                    save()
                    continue
        try:
            response = broker.submit_order(order.to_request())
            outcomes.append(_accept(state, entry, order, response, today, "accepted"))
        except BrokerAuthError:
            save()
            raise
        except BrokerRejected as exc:
            outcomes.append(_after_error(broker, state, entry, order, today, f"rejected: {exc.reason}",
                                         if_missing="rejected"))
        except BrokerUnavailable as exc:
            outcomes.append(_after_error(broker, state, entry, order, today, f"network: {exc}", if_missing="to_retry"))
        save()
    return outcomes


def _accept(state: dict[str, Any], entry: dict[str, Any], order: PlannedOrder, status: OrderStatus,
            day: date, outcome: str) -> QueueResult:
    if not _matches(status, order):
        entry["status"] = "rejected"
        entry["detail"] = "an order with the same identifier but different exists at the broker: check by hand"
        return QueueResult(order.client_order_id, "rejected", entry["detail"])
    entry["status"] = status.status
    entry["broker_order_id"] = status.broker_order_id
    if status.status in ("rejected", "canceled", "expired"):
        entry["detail"] = f"order present at the broker but in state «{status.status}»"
        return QueueResult(order.client_order_id, "rejected", entry["detail"])
    _after_acceptance(state, order, day)
    return QueueResult(order.client_order_id, outcome, f"state at the broker: {status.status}")


def _after_error(broker: Broker, state: dict[str, Any], entry: dict[str, Any], order: PlannedOrder,
                 day: date, detail: str, if_missing: str) -> QueueResult:
    """After a rejection or a network error: it is NOT sent again; the broker is asked whether the order exists."""
    try:
        found = broker.get_order_by_client_id(order.client_order_id)
    except BrokerError as exc:
        entry["status"] = "to_retry"
        entry["detail"] = f"{detail}; check impossible ({exc})"
        return QueueResult(order.client_order_id, "to_retry", entry["detail"])
    if found is not None:
        return _accept(state, entry, order, found, day, "already_sent")
    entry["status"] = if_missing
    entry["detail"] = detail
    return QueueResult(order.client_order_id, if_missing, detail)
