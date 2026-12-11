"""IN-MEMORY simulated broker, for tests and dry runs (prompt 14.1).

It implements the same ``Broker`` interface without network and without money, not even simulated at
a real broker. Orders are filled only when the test asks for it:
- ``set_open_prices({ticker: price})`` fills the «open» orders at the open;
- ``set_day_range(ticker, low, high, open_price)`` fills the «stop» orders that are hit.

It can simulate: rejection, partial fill, network unavailable (even mid-submission),
wrong keys and holidays. Every call is recorded in ``calls`` for the tests.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from tsystem.execution.broker_base import (
    AccountInfo,
    Broker,
    BrokerAuthError,
    BrokerRejected,
    BrokerUnavailable,
    MarketClock,
    OrderRequest,
    OrderStatus,
    Position,
)


class FakeBroker(Broker):
    """Fake in-memory broker. All amounts are in the account currency."""

    def __init__(self, capital: float = 100_000.0, holidays: set[date] | None = None) -> None:
        self.cash = float(capital)
        self.last_equity = float(capital)
        self.positions: dict[str, tuple[int, float]] = {}   # ticker -> (shares, average price)
        self.last_prices: dict[str, float] = {}
        self.orders: dict[str, dict] = {}                    # broker id -> order
        self.holidays: set[date] = set(holidays or set())
        self.clock: MarketClock | None = None
        self.calls: list[str] = []
        # Simulation switches
        self.network_down = False                # every call raises BrokerUnavailable
        self.network_drops_after_submit = False  # the order arrives, then the network drops (uncertain outcome)
        self.bad_keys = False                    # every call raises BrokerAuthError
        self.reject_next: str | None = None      # reason of the next rejection
        self.partial_fraction: dict[str, float] = {}  # ticker -> fraction filled (0..1)
        self._counter = 0

    # ------------------------------------------------------------------ simulation
    def _enter(self, name: str) -> None:
        self.calls.append(name)
        if self.bad_keys:
            raise BrokerAuthError("invalid keys (simulated)")
        if self.network_down:
            raise BrokerUnavailable("network not available (simulated)")

    def _status(self, order: dict) -> OrderStatus:
        return OrderStatus(
            broker_order_id=order["id"], client_order_id=order["client_order_id"],
            status=order["status"], qty_requested=order["qty"], qty_filled=order["filled"],
            avg_fill_price=order["price"], reason=order["reason"], ticker=order["ticker"],
            side=order["side"], order_type=order["order_type"], stop_price=order["stop_price"],
            created_at=order["created"],
        )

    def _fill(self, order: dict, price: float) -> None:
        """Fills (all or part of) an order at the given price and updates account and positions."""
        fraction = self.partial_fraction.pop(order["ticker"], 1.0)
        quantity = math.floor(order["qty"] * fraction)
        ticker = order["ticker"]
        shares, avg = self.positions.get(ticker, (0, 0.0))
        if order["side"] == "sell" and quantity > shares:
            order.update(status="rejected", reason="insufficient shares (simulated)")
            return
        if order["side"] == "buy":
            total = shares + quantity
            avg = (shares * avg + quantity * price) / total if total else 0.0
            self.cash -= quantity * price
            shares = total
        else:
            self.cash += quantity * price
            shares -= quantity
        if shares:
            self.positions[ticker] = (shares, avg)
        else:
            self.positions.pop(ticker, None)
        self.last_prices[ticker] = price
        order["filled"] = quantity
        order["price"] = price if quantity else None
        order["status"] = "filled" if quantity == order["qty"] else "partially_filled"

    def set_open_prices(self, prices: dict[str, float]) -> None:
        """Fills at the open the live «open» orders of the given tickers (sales first)."""
        live = [o for o in self.orders.values() if o["order_type"] == "open"
                and o["status"] in ("new", "accepted") and o["ticker"] in prices]
        for order in sorted(live, key=lambda o: o["side"] != "sell"):
            self._fill(order, float(prices[order["ticker"]]))
        self.last_prices.update({t: float(p) for t, p in prices.items()})

    def set_day_range(self, ticker: str, low: float, high: float, open_price: float) -> None:
        """Fills the «stop» orders hit during the session: at the open price if there is a gap."""
        for order in list(self.orders.values()):
            if order["order_type"] != "stop" or order["ticker"] != ticker or order["status"] not in (
                    "new", "accepted"):
                continue
            stop = order["stop_price"]
            if order["side"] == "sell":
                if open_price <= stop:
                    self._fill(order, open_price)
                elif low <= stop:
                    self._fill(order, stop)
            else:
                if open_price >= stop:
                    self._fill(order, open_price)
                elif high >= stop:
                    self._fill(order, stop)

    def close_session(self) -> None:
        """Sets the end-of-session equity as the «equity at the previous close»."""
        self.last_equity = self.get_account().equity

    # ------------------------------------------------------------------ the eight operations
    def get_account(self) -> AccountInfo:
        self._enter("get_account")
        value = sum(q * self.last_prices.get(t, m) for t, (q, m) in self.positions.items())
        return AccountInfo(equity=self.cash + value, cash=self.cash, last_equity=self.last_equity)

    def get_positions(self) -> list[Position]:
        self._enter("get_positions")
        return [Position(ticker=t, qty=q, avg_price=m) for t, (q, m) in sorted(self.positions.items())]

    def get_open_orders(self) -> list[OrderStatus]:
        self._enter("get_open_orders")
        return [self._status(o) for o in self.orders.values() if o["status"] in ("new", "accepted")]

    def submit_order(self, request: OrderRequest) -> OrderStatus:
        self._enter("submit_order")
        if any(o["client_order_id"] == request.client_order_id for o in self.orders.values()):
            raise BrokerRejected(f"duplicate: client_order_id «{request.client_order_id}» already used")
        if self.reject_next is not None:
            reason, self.reject_next = self.reject_next, None
            raise BrokerRejected(reason)
        self._counter += 1
        order = {
            "id": f"fake-{self._counter:06d}", "client_order_id": request.client_order_id,
            "ticker": request.ticker, "side": request.side, "qty": request.qty,
            "order_type": request.order_type, "stop_price": request.stop_price, "status": "accepted",
            "filled": 0, "price": None, "reason": None, "created": datetime.now(timezone.utc),
        }
        self.orders[order["id"]] = order
        if self.network_drops_after_submit:
            raise BrokerUnavailable("connection dropped after the submission (simulated)", uncertain_outcome=True)
        return self._status(order)

    def cancel_order(self, broker_order_id: str) -> None:
        self._enter("cancel_order")
        order = self.orders.get(broker_order_id)
        if order is None:
            raise BrokerRejected("cancellation impossible: order not found")
        if order["status"] not in ("new", "accepted"):
            raise BrokerRejected(f"order cannot be canceled: state «{order['status']}»")
        order["status"] = "canceled"

    def get_order_by_client_id(self, client_order_id: str) -> OrderStatus | None:
        self._enter("get_order_by_client_id")
        for order in self.orders.values():
            if order["client_order_id"] == client_order_id:
                return self._status(order)
        return None

    def get_clock(self) -> MarketClock:
        self._enter("get_clock")
        if self.clock is not None:
            return self.clock
        now = datetime.now(timezone.utc)
        return MarketClock(is_open=False, next_open=now + timedelta(hours=12),
                           next_close=now + timedelta(hours=18), timestamp=now)

    def is_trading_day(self, day: date) -> bool:
        self._enter("is_trading_day")
        return day.weekday() < 5 and day not in self.holidays
