"""Reconciliation between the system state and the broker (prompt 14.3).

It compares what the system BELIEVES it holds (state file) with what the broker SAYS
you hold. Principle: when in doubt, do not trade and warn. The reconciliation changes NEITHER the
state NOR the broker: it describes the differences and gives an outcome:
- «ok»: everything matches and the required stops are there;
- «warning»: only tickers present at the broker but outside the system's universe (unmanaged:
  the system never touches them, but they can distort the equity);
- «block»: any quantity difference, unknown or vanished order, different order state,
  missing stop, broker or state not readable.

Design notes:
- the state does not store the cash, so there is no comparison on cash;
- an entry order still queued is not a difference; a difference in the order STATE
  (for example «accepted» in the state, «filled» at the broker) is: that is why the morning
  check must run BEFORE the evening reconciliation;
- an AUTHENTICATION error is not swallowed: it is re-raised with its message.

Realigning the state to the broker is an explicit human action: ``plan_alignment`` describes
only the unambiguous corrections and ``apply_alignment`` applies them to a state; the script
scripts/reconcile_apply.py asks for the confirmation phrase and makes the safety copy.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from tsystem.execution.broker_base import AccountInfo, Broker, BrokerAuthError, BrokerError, Position
from tsystem.execution.state import find_order

OUTCOMES = ("ok", "warning", "block")
# Internal order states that the system considers sent and still live.
_SENT_LIVE = frozenset({"new", "accepted", "partially_filled"})

MATCHES = "matches"
STOP_MISSING = "stop missing"


@dataclass
class ReconcileReport:
    """Reconciliation report (description only)."""

    as_of: str
    positions: list[dict[str, Any]] = field(default_factory=list)
    unmanaged: list[dict[str, Any]] = field(default_factory=list)
    orders: list[dict[str, Any]] = field(default_factory=list)
    stops: list[dict[str, Any]] = field(default_factory=list)
    account: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    broker_positions: dict[str, dict[str, Any]] = field(default_factory=dict)
    outcome: str = "ok"

    @property
    def blocking_reasons(self) -> list[str]:
        """Short list of the blocking reasons."""
        reasons = list(self.errors)
        reasons += [f"{p['ticker']}: {p['outcome']}" for p in self.positions if p["outcome"] != MATCHES]
        reasons += [f"{o['client_order_id']}: {o['outcome']}" for o in self.orders if o["outcome"] != MATCHES]
        reasons += [f"{s['component']}/{s['ticker']}: {s['outcome']}" for s in self.stops
                    if s["outcome"] == STOP_MISSING]
        return reasons


def universe_tickers(cfg: dict[str, Any], state: dict[str, Any]) -> set[str]:
    """Tickers managed by the system: configuration universe, registry and state."""
    u = cfg["settings"].get("universe") or {}
    tickers = {str(t).upper() for key in ("study_tickers", "engine_candidates", "safe_candidates",
                                          "sleeve_tickers") for t in u.get(key) or []}
    reg = cfg.get("strategies") or {}
    for s in [reg.get("core") or {}, *(reg.get("sleeves") or [])]:
        for key in ("tickers", "engine", "safe"):
            value = s.get(key) if isinstance(s, dict) else None
            if isinstance(value, str):
                tickers.add(value.upper())
            elif isinstance(value, list):
                tickers |= {str(t).upper() for t in value}
    tickers |= {str(p["ticker"]).upper() for p in state["positions"]}
    return tickers


def reconcile(state: dict[str, Any], broker: Broker, cfg: dict[str, Any], as_of: date) -> ReconcileReport:
    """Compares state and broker. It changes neither the state nor the broker."""
    report = ReconcileReport(as_of=as_of.isoformat())
    try:
        positions: list[Position] = broker.get_positions()
        open_orders = broker.get_open_orders()
        account: AccountInfo = broker.get_account()
    except BrokerAuthError:
        raise
    except BrokerError as exc:
        report.errors.append(f"broker not readable: {exc}")
        report.outcome = "block"
        return report

    universe = universe_tickers(cfg, state)
    at_broker = {p.ticker.upper(): p for p in positions}
    report.broker_positions = {t: {"qty": p.qty, "avg_price": p.avg_price} for t, p in at_broker.items()}

    # Positions: the state counts the «open» and «exiting» shares (still held until
    # the exit is filled); «entering» counts zero until the entry is confirmed.
    expected: dict[str, int] = {}
    for p in state["positions"]:
        t = str(p["ticker"]).upper()
        expected[t] = expected.get(t, 0) + (int(p["shares"]) if p["status"] in ("open", "exiting") else 0)
    for ticker in sorted(set(expected) | set(at_broker)):
        if ticker not in universe:
            report.unmanaged.append({"ticker": ticker, "qty_broker": at_broker[ticker].qty})
            continue
        q_state = expected.get(ticker, 0)
        q_broker = at_broker[ticker].qty if ticker in at_broker else 0
        if q_state == q_broker:
            outcome = MATCHES
        elif q_broker == 0:
            outcome = "missing at the broker"
        elif q_state == 0:
            outcome = "extra at the broker"
        else:
            outcome = "different quantity"
        if q_state == 0 and q_broker == 0:
            continue
        entering = any(str(p["ticker"]).upper() == ticker and p["status"] == "entering"
                       for p in state["positions"])
        report.positions.append({"ticker": ticker, "qty_state": q_state, "qty_broker": q_broker,
                                 "outcome": outcome, "entry_pending": entering})

    # Orders: those open at the broker must be known to the state.
    open_by_id = {o.client_order_id: o for o in open_orders}
    for cid, o in sorted(open_by_id.items()):
        entry = find_order(state, cid)
        if entry is None:
            report.orders.append({"client_order_id": cid, "ticker": o.ticker, "outcome": "unknown order",
                                  "state_status": None, "broker_status": o.status})
    # Orders that the state considers sent and live: the broker must have them, in the same state.
    for entry in state["pending_orders"]:
        cid, internal_state = entry["client_order_id"], entry["status"]
        if internal_state in _SENT_LIVE or (internal_state in ("to_send", "to_retry") and cid in open_by_id):
            found = open_by_id.get(cid)
            if found is None:
                try:
                    found = broker.get_order_by_client_id(cid)
                except BrokerAuthError:
                    raise
                except BrokerError as exc:
                    report.errors.append(f"order {cid} cannot be checked: {exc}")
                    continue
            if found is None:
                outcome, broker_state = "vanished order", None
            elif found.status != internal_state:
                outcome, broker_state = "different state", found.status
            else:
                outcome, broker_state = MATCHES, found.status
            report.orders.append({"client_order_id": cid, "ticker": entry.get("ticker"), "outcome": outcome,
                                  "state_status": internal_state, "broker_status": broker_state})

    # Stops: every open position that requires one must have a live stop at the broker.
    for p in state["positions"]:
        required = p.get("stop_pct") is not None and p["status"] == "open"
        sid = p.get("stop_order_id")
        if not required and not sid:
            continue
        present = bool(sid) and sid in open_by_id and open_by_id[sid].live
        if required:
            outcome = "stop present" if present else STOP_MISSING
        else:
            outcome = "stop present (not required)" if present else "no stop required"
        report.stops.append({"component": p["component"], "ticker": p["ticker"], "stop_order_id": sid,
                             "outcome": outcome})

    peak = state.get("max_equity")
    report.account = {"equity": account.equity, "cash": account.cash, "last_equity": account.last_equity,
                      "max_equity": peak,
                      "drawdown_pct": (round((peak - account.equity) / peak * 100, 4)
                                       if peak else None)}
    if report.blocking_reasons:
        report.outcome = "block"
    elif report.unmanaged:
        report.outcome = "warning"
    else:
        report.outcome = "ok"
    return report


def explain(report: ReconcileReport) -> list[str]:
    """Plain-language explanation of each difference, with the suggested action. It executes nothing."""
    lines: list[str] = []
    for e in report.errors:
        lines.append(f"{e}. Check the connection with scripts/check_broker.py and try again: when in doubt, do not trade.")
    for p in report.positions:
        t, qs, qb = p["ticker"], p["qty_state"], p["qty_broker"]
        if p["outcome"] == MATCHES:
            continue
        if p["outcome"] == "extra at the broker" and p["entry_pending"]:
            lines.append(f"{t}: the broker has {qb} shares, the state is still waiting for the entry confirmation. "
                         "Entry probably filled: run the morning check first; if it remains, use "
                         "scripts/reconcile_apply.py.")
        elif p["outcome"] == "extra at the broker":
            lines.append(f"{t}: the broker has {qb} shares that the state does not know. Possible manual trade or "
                         "filled order not recorded: check the broker's order history.")
        elif p["outcome"] == "missing at the broker":
            lines.append(f"{t}: the state believes it has {qs} shares, the broker none. Possible stop filled or "
                         "manual sale: check the broker's history and use scripts/reconcile_apply.py.")
        else:
            diff = qb - qs
            lines.append(f"{t}: the broker has {abs(diff)} shares {'more' if diff > 0 else 'fewer'} "
                         f"({qb} against {qs}). Probably a partial fill or a manual trade: check the broker's "
                         "order history and use scripts/reconcile_apply.py.")
    for o in report.orders:
        cid = o["client_order_id"]
        if o["outcome"] == "unknown order":
            lines.append(f"Order {cid} ({o['ticker']}) open at the broker but unknown to the system: "
                         "probably entered by hand. Cancel it on the broker's website if it is not needed.")
        elif o["outcome"] == "vanished order":
            lines.append(f"Order {cid} ({o['ticker']}): the state has it queued, the broker does not know it. "
                         "Check the broker's history; then scripts/reconcile_apply.py marks it canceled.")
        elif o["outcome"] == "different state":
            lines.append(f"Order {cid} ({o['ticker']}): state «{o['state_status']}» in the system, «{o['broker_status']}» "
                         "at the broker. Run the morning check before the evening reconciliation.")
    for s in report.stops:
        if s["outcome"] == STOP_MISSING:
            lines.append(f"{s['component']}/{s['ticker']}: the position has no live stop at the broker. "
                         "The position is unprotected: the stop must be placed again (morning check or tick).")
    for u in report.unmanaged:
        lines.append(f"{u['ticker']}: {u['qty_broker']} shares at the broker outside the system's universe. "
                     "Unmanaged and never touched by the system, but they weigh on the account equity.")
    if not lines:
        lines.append("No differences: state and broker match.")
    return lines


# ---------------------------------------------------------------- realignment (human action)
def plan_alignment(report: ReconcileReport, state: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Describes the UNAMBIGUOUS corrections of the state towards the broker and those to do by hand.

    Returns (applicable actions, cases to decide by hand). It changes nothing.
    """
    actions: list[dict[str, Any]] = []
    by_hand: list[str] = []
    if report.errors:
        by_hand.append("Broker or orders not readable: no realignment possible until they can be read.")
        return actions, by_hand
    for p in report.positions:
        if p["outcome"] == MATCHES:
            continue
        t = p["ticker"]
        mine = [q for q in state["positions"] if str(q["ticker"]).upper() == t]
        info = report.broker_positions.get(t, {"qty": 0, "avg_price": None})
        if len(mine) == 1:
            actions.append({"kind": "position", "component": mine[0]["component"], "ticker": mine[0]["ticker"],
                            "from": mine[0]["shares"], "to": info["qty"], "avg_price": info["avg_price"]})
        elif not mine:
            queued = [v for v in state["pending_orders"] if str(v.get("ticker", "")).upper() == t
                      and v.get("side") == "buy" and v.get("order_type") == "open" and v["status"] in _SENT_LIVE]
            if len(queued) == 1 and info["qty"] > 0:
                actions.append({"kind": "position", "component": queued[0]["component"], "ticker": queued[0]["ticker"],
                                "from": 0, "to": info["qty"], "avg_price": info["avg_price"]})
                by_hand.append(f"{t}: the position is recorded without stop data; check the stop before "
                               "the next cycle.")
            else:
                by_hand.append(f"{t}: shares at the broker that cannot be attributed to a component: decide by hand "
                               "(the system does not adopt positions it did not open).")
        else:
            by_hand.append(f"{t}: several components in the state; ambiguous split, decide by hand.")
    for o in report.orders:
        if o["outcome"] == "vanished order":
            actions.append({"kind": "order", "client_order_id": o["client_order_id"], "from": o["state_status"],
                            "to": "canceled"})
        elif o["outcome"] == "different state":
            actions.append({"kind": "order", "client_order_id": o["client_order_id"], "from": o["state_status"],
                            "to": o["broker_status"]})
        elif o["outcome"] == "unknown order":
            by_hand.append(f"Order {o['client_order_id']}: unknown to the system; cancel it on the broker's website if "
                           "it is not needed. The system does not adopt other people's orders.")
    for s in report.stops:
        if s["outcome"] == STOP_MISSING:
            by_hand.append(f"{s['component']}/{s['ticker']}: stop missing; it is not placed again from here (no order "
                           "is sent by the realignment).")
    return actions, by_hand


def apply_alignment(state: dict[str, Any], actions: list[dict[str, Any]]) -> dict[str, Any]:
    """Returns a COPY of the state with only the given actions applied. No order is sent."""
    new = copy.deepcopy(state)
    for a in actions:
        if a["kind"] == "position":
            pos = next((p for p in new["positions"] if p["component"] == a["component"]
                        and p["ticker"] == a["ticker"]), None)
            if a["to"] <= 0:
                if pos is not None:
                    new["positions"].remove(pos)
                continue
            if pos is None:
                pos = {"component": a["component"], "ticker": a["ticker"], "shares": a["to"], "entry_date": None,
                       "entry_price": None, "stop_pct": None, "stop_price": None, "stop_order_id": None,
                       "status": "open"}
                new["positions"].append(pos)
            pos["shares"] = int(a["to"])
            if pos["status"] == "entering":
                pos["status"] = "open"
            if pos.get("entry_price") is None and a.get("avg_price"):
                pos["entry_price"] = float(a["avg_price"])
        elif a["kind"] == "order":
            entry = find_order(new, a["client_order_id"])
            if entry is not None:
                entry["status"] = a["to"]
                entry["detail"] = f"realigned by hand to the broker (it was «{a['from']}»)"
    return new
