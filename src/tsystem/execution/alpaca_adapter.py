"""Reference adapter for the Alpaca account: PAPER by default, LIVE only when explicitly authorized (prompt 14.1).

It uses only the ``requests`` library (no SDK). Everything specific to the broker lives in
this file: address, headers, paths, field names and the state map.

SOURCE of the technical details: official Alpaca documentation (docs.alpaca.markets), consulted
on 11/12/2026:
- «Authentication»: headers APCA-API-KEY-ID and APCA-API-SECRET-KEY; paper account on
  paper-api.alpaca.markets; separate paper and live credentials;
- OpenAPI definitions of the Trading API: GET /v2/account (equity, cash, last_equity as text),
  GET /v2/positions (symbol, qty, avg_entry_price, side), GET /v2/orders (status=open, limit
  at most 500), POST /v2/orders (symbol, qty, side, type, time_in_force, stop_price,
  client_order_id of at most 128 characters), DELETE /v2/orders/{order_id} (204; 422 if it cannot
  be canceled), GET /v2/orders:by_client_order_id, GET /v2/clock (timestamp, is_open, next_open,
  next_close), GET /v2/calendar (start, end; date, open, close);
- «Orders at Alpaca»: list of the lifecycle states; «accepted» is typical outside market hours;
  OPG orders sent between 9:28 and 19:00 (New York time) are rejected; GTC orders
  are canceled automatically after 90 days.
These details change over time: they must be checked again at the date of use (prompt G.1).

Security:
- the keys are read ONLY from the environment variables (loaded by python-dotenv with
  ``from_environment``) and never appear in logs, messages or files;
- ``assert_paper_only`` prevents start-up if the mode is not «paper», if BROKER_PAPER is not
  «true» or if the address is not that of the paper account;
- LIVE: the adapter works with real money only if ``from_environment`` finds the mode «live» in
  state/trading_mode.json (see execution/trading_mode.py: disclaimer, confirmation phrase, live keys and a recent
  preflight are required to write it). It then uses ONLY the two documented addresses of this file and the
  SEPARATE variables LIVE_BROKER_API_KEY / LIVE_BROKER_API_SECRET, so a paper key can never reach the live address
  and a live key can never reach the paper one;
- reads and cancellations are retried; an order submission NEVER.
"""
from __future__ import annotations

import itertools
import logging
import os
import time
from collections.abc import Callable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

import requests

from tsystem.execution.broker_base import (
    AccountInfo,
    Broker,
    BrokerAuthError,
    BrokerError,
    BrokerRejected,
    BrokerUnavailable,
    MarketClock,
    OrderRequest,
    OrderStatus,
    Position,
)

LOG = logging.getLogger(__name__)

# The only address known to this file: that of the SIMULATED account (source: «Authentication» page).
PAPER_BASE_URL = "https://paper-api.alpaca.markets"
# The address of the REAL-MONEY account (Alpaca documentation, «Authentication»; to be checked again at the date of use).
# It is used only by a broker created with mode="live", which only from_environment does, after trading_mode says so.
LIVE_BASE_URL = "https://api.alpaca.markets"

SECRET_VARIABLES: tuple[str, ...] = ("BROKER_API_KEY", "BROKER_API_SECRET")
LIVE_SECRET_VARIABLES: tuple[str, ...] = ("LIVE_BROKER_API_KEY", "LIVE_BROKER_API_SECRET")
# Placeholder values of .env.example: a key still equal to one of these has not been filled in.
PLACEHOLDERS: tuple[str, ...] = ("PUT_YOUR_KEY_HERE", "INSERISCI_QUI")
OPEN_ORDERS_LIMIT = 500  # documented maximum of the «limit» parameter of GET /v2/orders

# EXPLICIT map Alpaca state → system state. No «else» branch.
STATE_MAP: dict[str, str] = {
    "new": "new",
    "pending_new": "new",
    "accepted": "accepted",               # received but not yet routed: live, typical in the evening
    "accepted_for_bidding": "accepted",
    "pending_review": "accepted",
    "held": "accepted",
    "pending_cancel": "accepted",         # cancellation in progress: still live until it is canceled
    "done_for_day": "accepted",           # no update until the next session: still live
    "partially_filled": "partially_filled",
    "filled": "filled",
    "canceled": "canceled",
    "expired": "expired",
    "rejected": "rejected",
}
# Documented states that the system cannot interpret safely: it stops and asks you.
UNHANDLED_STATES: frozenset[str] = frozenset({
    "replaced", "pending_replace", "stopped", "suspended", "calculated",
})

# Translation of the system's order forms into the broker's fields.
ORDER_FORMS: dict[str, dict[str, str]] = {
    "open": {"type": "market", "time_in_force": "opg"},
    "stop": {"type": "stop", "time_in_force": "gtc"},
}


def normalize_status(broker_state: str) -> str:
    """Translates a broker state into a system state.

    A state not handled or not documented raises BrokerError with its name: translating it
    «at random» into a known one would mean letting chance decide.
    """
    if broker_state in STATE_MAP:
        return STATE_MAP[broker_state]
    if broker_state in UNHANDLED_STATES:
        raise BrokerError(f"Order state «{broker_state}» not handled by the system: check the order "
                          "by hand on the broker's website.")
    raise BrokerError(f"Unknown order state received from the broker: «{broker_state}». When in doubt "
                      "the system does not trade: update the state map after reading the documentation.")


def assert_paper_only(cfg: dict[str, Any], env: Mapping[str, str]) -> None:
    """Refuses to start if anything does not point, unambiguously, to the paper account."""
    settings = cfg.get("settings", cfg)
    mode = (settings.get("project") or {}).get("mode")
    if mode != "paper":
        raise BrokerError(f"Mode «{mode}» refused: the system operates only in paper trading.")
    paper = str(env.get("BROKER_PAPER", "")).strip().lower()
    if paper != "true":
        raise BrokerError("BROKER_PAPER is not «true»: the adapter refuses to start. The system "
                          "operates only with the paper account.")
    configured = str((settings.get("broker") or {}).get("paper_base_url") or "").strip().rstrip("/")
    if configured != PAPER_BASE_URL:
        raise BrokerError("The address configured in broker.paper_base_url is not that of the documented "
                          "paper account: the adapter refuses to start.")


def _redact(text: str, secrets: list[str]) -> str:
    """Replaces with *** every secret present in the text."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


def _field(data: Any, name: str) -> Any:
    """Returns a required field of the response; if missing, BrokerError with the name."""
    if not isinstance(data, dict) or name not in data:
        raise BrokerError(f"Broker response without the expected field «{name}»: when in doubt, do not trade.")
    return data[name]


def _decimal(value: Any, name: str, allow_null: bool = False) -> float | None:
    """Converts a number received as text; clear error if it cannot be converted."""
    if value is None:
        if allow_null:
            return None
        raise BrokerError(f"Field «{name}» empty in the broker response.")
    if isinstance(value, bool):
        raise BrokerError(f"Field «{name}» not numeric: {value!r}.")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise BrokerError(f"Field «{name}» not numeric: {value!r}.") from exc


def _whole(value: Any, name: str) -> int:
    """Converts a quantity into whole shares; a fractional quantity is reported, not rounded."""
    number = _decimal(value, name)
    assert number is not None
    if not number.is_integer():
        raise BrokerError(f"Fractional quantity in «{name}» ({value}): the system handles only whole "
                          "shares. Check the account by hand: I do not round.")
    return int(number)


def _instant(value: Any, name: str, allow_null: bool = False) -> datetime | None:
    """Reads an ISO 8601 instant (with «Z» or offset) and returns it with time zone."""
    if value is None and allow_null:
        return None
    if not isinstance(value, str):
        raise BrokerError(f"Field «{name}» is not a valid instant: {value!r}.")
    text = value.strip().replace("Z", "+00:00")
    # Some responses have more than 6 decimal digits in the seconds: cut to 6.
    if "." in text:
        head, rest = text.split(".", 1)
        digits = "".join(itertools.takewhile(str.isdigit, rest))
        offset = rest[len(digits):]
        text = f"{head}.{digits[:6]}{offset}"
    try:
        result = datetime.fromisoformat(text)
    except ValueError as exc:
        raise BrokerError(f"Field «{name}» is not a valid instant: {value!r}.") from exc
    if result.tzinfo is None:
        raise BrokerError(f"Field «{name}» without time zone: {value!r}.")
    return result


def _system_form(kind: Any, validity: Any) -> str:
    """Recognises the two order forms of the system; everything else is «other»."""
    for form, fields in ORDER_FORMS.items():
        if kind == fields["type"] and validity == fields["time_in_force"]:
            return form
    return "other"


def parse_order(data: Any) -> OrderStatus:
    """Translates a broker Order object into OrderStatus, validating the fields used."""
    qty = _field(data, "qty")
    return OrderStatus(
        broker_order_id=str(_field(data, "id")),
        client_order_id=str(_field(data, "client_order_id")),
        status=normalize_status(str(_field(data, "status"))),
        qty_requested=_whole(qty, "qty") if qty is not None else 0,
        qty_filled=_whole(_field(data, "filled_qty"), "filled_qty"),
        avg_fill_price=_decimal(_field(data, "filled_avg_price"), "filled_avg_price", allow_null=True),
        reason=None,
        ticker=str(_field(data, "symbol")),
        side=str(_field(data, "side")),
        order_type=_system_form(_field(data, "type"), _field(data, "time_in_force")),
        stop_price=_decimal(data.get("stop_price"), "stop_price", allow_null=True),
        created_at=_instant(data.get("created_at"), "created_at", allow_null=True),
    )


class AlpacaPaperBroker(Broker):
    """Implementation of the Broker interface for the Alpaca paper account."""

    def __init__(self, cfg: dict[str, Any], env: Mapping[str, str] | None = None,
                 session: Any = None, sleep: Callable[[float], None] = time.sleep, mode: str = "paper") -> None:
        if mode not in ("paper", "live"):
            raise BrokerError(f"Unknown mode «{mode}»: only «paper» and «live» exist.")
        environment = os.environ if env is None else env
        if mode == "paper":
            assert_paper_only(cfg, environment)
            names = SECRET_VARIABLES
        else:
            names = LIVE_SECRET_VARIABLES
        key = str(environment.get(names[0]) or "").strip()
        secret = str(environment.get(names[1]) or "").strip()
        if not key or not secret or any(p in (key, secret) for p in PLACEHOLDERS):
            raise BrokerAuthError(f"Broker keys missing or still to be filled in the .env file "
                                  f"({names[0]}, {names[1]}). Check with scripts/check_env.py.")
        self.mode = mode
        settings = cfg.get("settings", cfg)
        br = settings["broker"]
        self._base = PAPER_BASE_URL if mode == "paper" else LIVE_BASE_URL
        self._timeout = int(br["timeout_seconds"])
        self._retries = int(br["retries"])
        self._pause = int(br["retry_pause_seconds"])
        self._headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
        self._secrets = [key, secret]
        self._session = session if session is not None else requests.Session()
        self._sleep = sleep

    @classmethod
    def from_environment(cls, cfg: dict[str, Any], root: Path) -> "AlpacaPaperBroker":
        """Loads the variables from .env with python-dotenv (without showing them) and creates the adapter.

        The mode comes from state/trading_mode.json, which reads «paper» in every case of doubt.
        """
        from dotenv import load_dotenv

        from tsystem.execution import trading_mode

        load_dotenv(root / ".env", override=False)
        mode = trading_mode.read_mode(root)
        if mode == "live":
            print("*** LIVE MODE: REAL MONEY, REAL ACCOUNT ***", flush=True)
        return cls(cfg, mode=mode)

    # ------------------------------------------------------------------ HTTP calls
    def _clean(self, text: str) -> str:
        return _redact(text, self._secrets)

    def _broker_message(self, response: Any) -> str:
        """Extracts the broker's error message, cleaned and shortened."""
        try:
            body = response.json()
            text = str(body.get("message", "")) if isinstance(body, dict) else str(body)
        except ValueError:
            text = str(getattr(response, "text", ""))
        return self._clean(text)[:200] or "no details"

    def _request(self, method: str, path: str, params: dict[str, Any] | None = None,
                 body: dict[str, Any] | None = None, retry: bool = True) -> Any:
        """Performs a call. With ``retry`` false (order submission) there is only one attempt."""
        submission = not retry
        attempts = 1 + (self._retries if retry else 0)
        last = ""
        for number in range(1, attempts + 1):
            try:
                response = self._session.request(method, self._base + path, headers=self._headers,
                                                 params=params, json=body, timeout=self._timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last = f"network not available ({type(exc).__name__})"
                if submission:
                    raise BrokerUnavailable(f"{method} {path}: {last} during the submission: the order "
                                            "might have arrived. I do not retry: check with the "
                                            "client_order_id.", uncertain_outcome=True) from None
                LOG.warning("%s %s: %s (attempt %d of %d)", method, path, last, number, attempts)
                if number < attempts:
                    self._sleep(self._pause)
                continue
            code = int(response.status_code)
            if 200 <= code < 300:
                if code == 204 or not getattr(response, "content", b"x"):
                    return None
                try:
                    return response.json()
                except ValueError as exc:
                    raise BrokerError(f"{method} {path}: unreadable response (invalid JSON).") from exc
            detail = self._broker_message(response)
            if code == 401 or (code == 403 and not submission):
                raise BrokerAuthError(f"{method} {path}: keys not valid or not authorized "
                                      f"(code {code}). Check the keys of the paper account.")
            if code == 403 and submission:
                raise BrokerRejected(f"order rejected (code 403): {detail}")
            if code == 404:
                return _NOT_FOUND
            if code == 422:
                raise BrokerRejected(f"request rejected by the broker (code 422): {detail}")
            if code == 429 or code >= 500:
                last = f"service not available (code {code})"
                if submission:
                    raise BrokerUnavailable(f"{method} {path}: {last} during the submission: uncertain outcome. "
                                            "I do not retry: check with the client_order_id.", uncertain_outcome=True)
                LOG.warning("%s %s: %s (attempt %d of %d)", method, path, last, number, attempts)
                if number < attempts:
                    self._sleep(self._pause)
                continue
            raise BrokerError(f"{method} {path}: unexpected response (code {code}): {detail}")
        raise BrokerUnavailable(f"{method} {path}: {last} after {attempts} attempts.")

    def _read(self, path: str, params: dict[str, Any] | None = None) -> Any:
        data = self._request("GET", path, params=params)
        if data is _NOT_FOUND:
            raise BrokerError(f"GET {path}: resource not found (code 404).")
        return data

    # ------------------------------------------------------------------ the eight operations
    def get_account(self) -> AccountInfo:
        data = self._read("/v2/account")
        return AccountInfo(
            equity=float(_decimal(_field(data, "equity"), "equity")),
            cash=float(_decimal(_field(data, "cash"), "cash")),
            last_equity=float(_decimal(_field(data, "last_equity"), "last_equity")),
        )

    def get_positions(self) -> list[Position]:
        data = self._read("/v2/positions")
        if not isinstance(data, list):
            raise BrokerError("GET /v2/positions: a list of positions was expected.")
        positions = []
        for row in data:
            qty = _whole(_field(row, "qty"), "qty")
            side = _field(row, "side")
            if side not in ("long", "short"):
                raise BrokerError(f"Unknown position side: «{side}».")
            if side == "short":
                qty = -abs(qty)
            positions.append(Position(ticker=str(_field(row, "symbol")), qty=qty,
                                      avg_price=float(_decimal(_field(row, "avg_entry_price"),
                                                               "avg_entry_price"))))
        return positions

    def get_open_orders(self) -> list[OrderStatus]:
        data = self._read("/v2/orders", params={"status": "open", "limit": OPEN_ORDERS_LIMIT,
                                                "nested": "false"})
        if not isinstance(data, list):
            raise BrokerError("GET /v2/orders: a list of orders was expected.")
        if len(data) >= OPEN_ORDERS_LIMIT:
            raise BrokerError(f"The broker returned {len(data)} open orders, the maximum for one "
                              "request: the list might be incomplete. When in doubt, do not trade.")
        return [parse_order(row) for row in data]

    def submit_order(self, request: OrderRequest) -> OrderStatus:
        body: dict[str, Any] = {
            "symbol": request.ticker,
            "qty": str(request.qty),
            "side": request.side,
            **ORDER_FORMS[request.order_type],
            "client_order_id": request.client_order_id,
        }
        if request.order_type == "stop":
            body["stop_price"] = f"{request.stop_price:.2f}"
        data = self._request("POST", "/v2/orders", body=body, retry=False)
        if data is _NOT_FOUND:
            raise BrokerError("POST /v2/orders: unexpected 404 response.")
        return parse_order(data)

    def cancel_order(self, broker_order_id: str) -> None:
        if not broker_order_id or "/" in broker_order_id:
            raise ValueError("Broker order identifier not valid.")
        outcome = self._request("DELETE", f"/v2/orders/{broker_order_id}")
        if outcome is _NOT_FOUND:
            raise BrokerRejected("cancellation impossible: order not found at the broker (code 404).")

    def get_order_by_client_id(self, client_order_id: str) -> OrderStatus | None:
        data = self._request("GET", "/v2/orders:by_client_order_id",
                             params={"client_order_id": client_order_id})
        if data is _NOT_FOUND:
            return None
        return parse_order(data)

    def get_clock(self) -> MarketClock:
        data = self._read("/v2/clock")
        is_open = _field(data, "is_open")
        if not isinstance(is_open, bool):
            raise BrokerError(f"Field «is_open» not boolean: {is_open!r}.")
        return MarketClock(
            is_open=is_open,
            next_open=_instant(_field(data, "next_open"), "next_open"),
            next_close=_instant(_field(data, "next_close"), "next_close"),
            timestamp=_instant(_field(data, "timestamp"), "timestamp"),
        )

    def is_trading_day(self, day: date) -> bool:
        text = day.isoformat()
        data = self._read("/v2/calendar", params={"start": text, "end": text})
        if not isinstance(data, list):
            raise BrokerError("GET /v2/calendar: a list of days was expected.")
        return any(str(_field(row, "date")) == text for row in data)


class _NotFound:
    """Internal placeholder for a 404 response."""


_NOT_FOUND = _NotFound()
