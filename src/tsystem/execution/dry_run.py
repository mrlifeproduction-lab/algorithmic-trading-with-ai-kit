"""Dry-run (prompt 14.4): the evening's orders are BUILT but never SENT.

DryRunBroker wraps a broker and uses it only for reading (account, positions, open orders, clock, calendar).
submit_order and cancel_order send NOTHING: they record the request and return a simulated outcome.
plan_orders runs the evening steps: reconciliation → freshness → target weights (single source) → orders.
It works on a temporary COPY of the state and writes nothing in the real one.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.execution import orders as od
from tsystem.execution import state as st
from tsystem.execution import trading_mode
from tsystem.execution.broker_base import (
    AccountInfo,
    Broker,
    BrokerAuthError,
    BrokerError,
    MarketClock,
    OrderRequest,
    OrderStatus,
    Position,
)
from tsystem.execution.pipeline import PipelineResult, check_freshness, compute_target_weights
from tsystem.execution.reconcile import ReconcileReport, explain, reconcile
from tsystem.portfolio.allocation import SignalFunctions, needed_tickers

COLUMNS = ["open", "high", "low", "close", "volume"]


class DryRunBroker(Broker):
    """Reads from the wrapped broker; every write is recorded and NOT sent."""

    def __init__(self, inner: Broker) -> None:
        self._inner = inner
        self.mode = getattr(inner, "mode", "paper")
        self.submitted: list[OrderRequest] = []     # requests that WOULD have been sent
        self.canceled: list[str] = []               # cancellations that WOULD have been sent

    def get_account(self) -> AccountInfo:
        return self._inner.get_account()

    def get_positions(self) -> list[Position]:
        return self._inner.get_positions()

    def get_open_orders(self) -> list[OrderStatus]:
        return self._inner.get_open_orders()

    def get_clock(self) -> MarketClock:
        return self._inner.get_clock()

    def is_trading_day(self, day: date) -> bool:
        return self._inner.is_trading_day(day)

    def _simulated(self, request: OrderRequest) -> OrderStatus:
        return OrderStatus(broker_order_id=f"dry-{len(self.submitted):06d}",
                           client_order_id=request.client_order_id, status="accepted",
                           qty_requested=request.qty, qty_filled=0, avg_fill_price=None,
                           reason="dry-run: not sent", ticker=request.ticker, side=request.side,
                           order_type=request.order_type, stop_price=request.stop_price)

    def submit_order(self, request: OrderRequest) -> OrderStatus:
        """Records the request and returns a simulated outcome. Nothing is sent to anyone."""
        self.submitted.append(request)
        return self._simulated(request)

    def cancel_order(self, broker_order_id: str) -> None:
        """Records the cancellation. Nothing is sent to anyone."""
        self.canceled.append(broker_order_id)

    def get_order_by_client_id(self, client_order_id: str) -> OrderStatus | None:
        for request in self.submitted:
            if request.client_order_id == client_order_id:
                return self._simulated(request)
        return self._inner.get_order_by_client_id(client_order_id)


@dataclass
class DryRunPlan:
    """What the evening cycle WOULD do. Nothing has been sent."""

    as_of: str
    outcome: str                                    # planned / blocked / nothing_to_do
    blocking: list[str] = field(default_factory=list)
    report: ReconcileReport | None = None
    weights: PipelineResult | None = None
    plan: od.OrderPlan | None = None
    notes: list[str] = field(default_factory=list)


def plan_orders(cfg: dict[str, Any], data: dict[str, pd.DataFrame], state: dict[str, Any], broker: Broker,
                as_of: date, signal_functions: SignalFunctions | None = None) -> DryRunPlan:
    """Evening steps without sending anything. The state passed in is NOT modified (a copy is used).

    Order of the steps (when in doubt, no orders and a clear reason):
    1) reconciliation (14.3): «block» → no orders; BrokerAuthError is re-raised with its own message;
    2) calendar: not a trading day → nothing to do;
    3) freshness: DataNotFresh is raised (no orders);
    4) target weights (single source) with the equity state taken from the account;
    5) orders (14.2) with the last close as reference price.
    """
    cfg = trading_mode.cfg_for_broker(cfg, broker)       # live: tighter limits (can only reduce)
    work = st.copy_state(state)
    result = DryRunPlan(as_of=as_of.isoformat(), outcome="planned")
    report = reconcile(work, broker, cfg, as_of)           # never modifies state or broker
    result.report = report
    if report.outcome == "block":
        result.outcome = "blocked"
        result.blocking = report.blocking_reasons
        result.notes += explain(report)
        return result
    try:
        trading_day = broker.is_trading_day(as_of)
        account = broker.get_account()
    except BrokerAuthError:
        raise
    except BrokerError as exc:
        result.outcome, result.blocking = "blocked", [f"broker not readable: {exc}"]
        return result
    if not trading_day:
        result.outcome = "nothing_to_do"
        result.notes.append(f"{as_of.isoformat()} is not a trading day: no orders.")
        return result
    check_freshness(data, as_of, needed_tickers(cfg))      # raises DataNotFresh
    peak = max(float(work.get("max_equity") or 0.0), float(account.equity))
    equity_state = {"equity_today": float(account.equity), "equity_previous_close": float(account.last_equity),
                    "equity_account_peak": peak}
    weights = compute_target_weights(as_of, data, work, equity_state, cfg, signal_functions)
    result.weights = weights
    prices = {t: float(data[t].loc[:pd.Timestamp(as_of)]["close"].iloc[-1]) for t in data}
    result.plan = od.build_orders(weights.approved, work, prices, account, cfg, as_of)
    if weights.decision == "pause":
        result.notes.append("Risk level in PAUSE: only exits and reductions are possible.")
    return result


def table(plan: DryRunPlan) -> str:
    """Markdown table of the orders that would be built, and of the discarded ones, each with its reason."""
    lines = ["| Component | Ticker | Side | Shares | Reference price | Est. value | Reason |",
             "|---|---|---|---|---|---|---|"]
    if plan.plan is not None:
        for o in plan.plan.orders:
            price = "n/a" if o.ref_price is None else f"{o.ref_price:,.2f}"
            value = "n/a" if o.est_value is None else f"{o.est_value:,.2f}"
            lines.append(f"| {o.component} | {o.ticker} | {o.side} | {o.qty} | {price} | {value} | {o.reason} |")
        for d in plan.plan.discarded:
            lines.append(f"| {d['component']} | {d['ticker']} | {d['side']} | 0 | n/a | n/a | "
                         f"DISCARDED: {d['reason']} |")
    if len(lines) == 2:
        lines.append("| – | – | – | – | – | – | no order |")
    return "\n".join(lines)


def write_report(plan: DryRunPlan, root: Path, source: str) -> Path:
    """Writes reports/dry_run_<date>.md (in English). source declares where the data and the broker come from."""
    folder = root / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"dry_run_{plan.as_of}.md"
    out = [f"# Dry-run of {plan.as_of}", "",
           "**NOTHING WAS SENT TO ANY BROKER.** These are the orders the evening cycle would build.", "",
           f"- Source of data and account: {source}",
           f"- Generated at (UTC): {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
           f"- Outcome: **{plan.outcome}**"]
    if plan.report is not None:
        out.append(f"- Reconciliation: **{plan.report.outcome}**")
    if plan.weights is not None:
        out.append(f"- Risk level decision: **{plan.weights.decision}**")
        for code, text in plan.weights.reasons:
            out.append(f"  - {code}: {text}")
    if plan.blocking:
        out += ["", "## Blocking reasons", *[f"- {b}" for b in plan.blocking]]
    if plan.weights is not None:
        out += ["", "## Weights", "",
                "| Component | Ticker | Requested | Approved |", "|---|---|---|---|"]
        approved = plan.weights.approved
        for comp, req in [("core", plan.weights.requested["core"]), *plan.weights.requested["sleeves"].items()]:
            app = approved["core"] if comp == "core" else approved["sleeves"].get(comp, {})
            for t in sorted(req):
                out.append(f"| {comp} | {t} | {float(req[t]):.2%} | {float(app.get(t, 0.0)):.2%} |")
        out += ["", "## Why", *[f"- {c}: {l}" for c, ls in plan.weights.explanation.items() for l in ls]]
    out += ["", "## Orders", "", table(plan)]
    if plan.plan is not None and plan.plan.notes:
        out += ["", "## Notes", *[f"- {n}" for n in plan.plan.notes]]
    if plan.notes:
        out += ["", "## Explanations", *[f"- {n}" for n in plan.notes]]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


def load_operational(ticker: str, root: Path) -> pd.DataFrame:
    """Reads an operational copy (data/operational) and checks that it has not been altered."""
    folder = root / "data" / "operational"
    csv_file, meta_file = folder / f"{ticker}.csv", folder / f"{ticker}.meta.json"
    if not csv_file.exists() or not meta_file.exists():
        raise FileNotFoundError(f"Operational data of {ticker} not found in data/operational: "
                                "run scripts/prepare_data.py and freeze the data first.")
    expected = json.loads(meta_file.read_text(encoding="utf-8")).get("sha256")
    if expected != hashlib.sha256(csv_file.read_bytes()).hexdigest():
        raise ValueError(f"{ticker}: the operational copy has been altered: repeat the data preparation.")
    df = pd.read_csv(csv_file, index_col="date", parse_dates=True)
    df.index = df.index.astype("datetime64[ns]")
    return df[COLUMNS].astype(float)
