"""Contract that every broker must respect (prompt 14.1).

The system knows no broker: it knows the eight operations of the abstract class
``Broker``. An *adapter* is a class that implements them for a specific broker; changing
broker means writing another adapter, without touching the rest of the system.

Terms used:
- **client_order_id**: identifier that WE assign to the order before sending it. It is used to
  ask the broker «do you know this order?» after a network error (prompt 14.2).
- **normalized state**: one of the seven states of the system (``STATES``), into which the adapter
  translates the broker's more numerous states.

The system operates ONLY in paper trading: no class of this module enables anything else.
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime

# Normalized states of an order.
STATES: tuple[str, ...] = ("new", "accepted", "partially_filled", "filled",
                           "canceled", "rejected", "expired")
# States in which the order is still live at the broker.
LIVE_STATES: frozenset[str] = frozenset({"new", "accepted", "partially_filled"})
# Final states: the order will not change any more.
FINAL_STATES: frozenset[str] = frozenset({"filled", "canceled", "rejected", "expired"})

SIDES: tuple[str, ...] = ("buy", "sell")
# Order forms of the system: «open» = at market at the open of the next session;
# «stop» = protective order held at the broker.
ORDER_TYPES: tuple[str, ...] = ("open", "stop")
# Validity of each form: the opening auction for «open», until canceled for «stop».
VALIDITY: dict[str, str] = {"open": "opening", "stop": "good_till_canceled"}

MAX_ID_LENGTH = 128
_ID_CHARACTERS = re.compile(r"^[A-Za-z0-9._-]+$")


class BrokerError(Exception):
    """Generic broker error: unknown or invalid response. When in doubt, do not trade."""


class BrokerAuthError(BrokerError):
    """Keys missing, wrong or not authorized. It must not be retried: stop and warn."""


class BrokerRejected(BrokerError):
    """The broker answered «no» with a reason. It is recorded and not retried."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class BrokerUnavailable(BrokerError):
    """Network or service not reachable.

    ``uncertain_outcome`` is true when the connection dropped DURING the submission of an order: the order
    might have arrived. In that case it is not retried: the broker is queried with the
    client_order_id (prompt 14.2).
    """

    def __init__(self, message: str, uncertain_outcome: bool = False) -> None:
        super().__init__(message)
        self.uncertain_outcome = uncertain_outcome


def validate_client_order_id(client_order_id: str) -> str:
    """Checks that the identifier is not empty, within 128 characters and with simple characters."""
    if not isinstance(client_order_id, str) or not client_order_id:
        raise ValueError("client_order_id missing: every order must have its identifier.")
    if len(client_order_id) > MAX_ID_LENGTH:
        raise ValueError(f"client_order_id too long ({len(client_order_id)} characters, maximum "
                         f"{MAX_ID_LENGTH}).")
    if not _ID_CHARACTERS.match(client_order_id):
        raise ValueError("client_order_id with characters not allowed: use letters, digits, dot, hyphen "
                         "and underscore.")
    return client_order_id


@dataclass(frozen=True)
class OrderRequest:
    """Order request of the system, independent of the broker.

    Fields: client_order_id, ticker, side («buy»/«sell»), positive whole quantity, type
    («open»/«stop»), stop price (only for «stop») and validity (derived from the type).
    """

    client_order_id: str
    ticker: str
    side: str
    qty: int
    order_type: str
    stop_price: float | None = None
    validity: str | None = None

    def __post_init__(self) -> None:
        validate_client_order_id(self.client_order_id)
        if not isinstance(self.ticker, str) or not self.ticker.strip():
            raise ValueError("Ticker missing in the order request.")
        if self.side not in SIDES:
            raise ValueError(f"Side not valid: {self.side!r}. Allowed: buy, sell.")
        if isinstance(self.qty, bool) or not isinstance(self.qty, int) or self.qty <= 0:
            raise ValueError(f"The quantity must be a whole number of shares greater than zero, "
                             f"found: {self.qty!r}.")
        if self.order_type not in ORDER_TYPES:
            raise ValueError(f"Order type not valid: {self.order_type!r}. Allowed: open, stop.")
        if self.order_type == "stop":
            if self.stop_price is None or isinstance(self.stop_price, bool) or self.stop_price <= 0:
                raise ValueError("A stop order requires a stop price greater than zero.")
        elif self.stop_price is not None:
            raise ValueError("The stop price is given only for orders of type «stop».")
        expected = VALIDITY[self.order_type]
        if self.validity is None:
            object.__setattr__(self, "validity", expected)
        elif self.validity != expected:
            raise ValueError(f"Validity {self.validity!r} not allowed for type {self.order_type!r}: "
                             f"the system uses {expected!r}.")


@dataclass(frozen=True)
class OrderStatus:
    """State of an order at the broker, translated into the states of the system.

    ``order_type`` is «open», «stop» or «other» (an order that the system does not create, for
    example one entered by hand on the broker's website).
    """

    broker_order_id: str
    client_order_id: str
    status: str
    qty_requested: int
    qty_filled: int
    avg_fill_price: float | None
    reason: str | None = None
    ticker: str | None = None
    side: str | None = None
    order_type: str | None = None
    stop_price: float | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.status not in STATES:
            raise ValueError(f"Unknown normalized state: {self.status!r}.")

    @property
    def live(self) -> bool:
        """True if the order can still be filled."""
        return self.status in LIVE_STATES


@dataclass(frozen=True)
class Position:
    """Position at the broker: ticker, quantity (whole shares) and average cost price."""

    ticker: str
    qty: int
    avg_price: float


@dataclass(frozen=True)
class AccountInfo:
    """Account: equity, cash and equity at the previous close (for the loss of the day)."""

    equity: float
    cash: float
    last_equity: float


@dataclass(frozen=True)
class MarketClock:
    """Market clock: market open, next open and next close (with time zone)."""

    is_open: bool
    next_open: datetime
    next_close: datetime
    timestamp: datetime | None = None


class Broker(ABC):
    """The eight operations the system can ask of a broker.

    Each adapter implements all of them and uses the exceptions of this module precisely,
    because the system behaves differently for each one.

    ``mode`` is «paper» for every broker except the one that was explicitly authorized for live trading
    (see execution/trading_mode.py): the risk limits are tightened when it is «live».
    """

    mode: str = "paper"

    @abstractmethod
    def get_account(self) -> AccountInfo:
        """Returns equity, cash and equity at the previous close of the paper account."""

    @abstractmethod
    def get_positions(self) -> list[Position]:
        """Returns the open positions (whole shares). A fractional quantity is an error."""

    @abstractmethod
    def get_open_orders(self) -> list[OrderStatus]:
        """Returns the orders still live at the broker."""

    @abstractmethod
    def submit_order(self, request: OrderRequest) -> OrderStatus:
        """Sends ONE order. It is never retried automatically: a network error during
        the submission produces BrokerUnavailable with uncertain_outcome=True."""

    @abstractmethod
    def cancel_order(self, broker_order_id: str) -> None:
        """Cancels an order through the broker's identifier. If it cannot be canceled it raises
        BrokerRejected with the reason."""

    @abstractmethod
    def get_order_by_client_id(self, client_order_id: str) -> OrderStatus | None:
        """Looks up an order through OUR identifier. None if the broker does not know it."""

    @abstractmethod
    def get_clock(self) -> MarketClock:
        """Returns the market clock."""

    @abstractmethod
    def is_trading_day(self, day: date) -> bool:
        """True if the day is a trading session according to the broker's calendar."""
