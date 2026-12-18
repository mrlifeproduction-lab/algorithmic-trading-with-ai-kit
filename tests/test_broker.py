"""Tests of the broker interface, of the paper adapter and of the fake broker (prompt 14.1).

No network: the adapter receives a SIMULATED SESSION that returns HTTP responses built
in the test. The keys are FAKE and recognizable, to check that they never appear in any
produced text (error messages, logs, script output).
"""
from __future__ import annotations

import copy
import logging
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import alpaca_adapter as aa  # noqa: E402
from tsystem.execution.broker_base import (  # noqa: E402
    STATES,
    BrokerAuthError,
    BrokerError,
    BrokerRejected,
    BrokerUnavailable,
    OrderRequest,
)
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402

FAKE_KEY = "FAKEKEY-K7Q2-RECOGNIZABLE"
FAKE_SECRET = "FAKESECRET-Z9X8-RECOGNIZABLE"
ENV = {"BROKER_API_KEY": FAKE_KEY, "BROKER_API_SECRET": FAKE_SECRET, "BROKER_PAPER": "true"}


class Response:
    """Simulated HTTP response."""

    def __init__(self, code: int, body: Any = None) -> None:
        self.status_code = code
        self._body = body
        self.content = b"" if body is None else b"x"
        self.text = "" if body is None else str(body)

    def json(self) -> Any:
        if self._body is None:
            raise ValueError("empty")
        return self._body


class Session:
    """Simulated session: returns, in order, the prepared responses or exceptions."""

    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def request(self, method: str, url: str, **kw: Any) -> Response:
        self.calls.append({"method": method, "url": url, **kw})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.fixture()
def cfg() -> dict[str, Any]:
    return load_config(ROOT)


def _broker(cfg: dict[str, Any], *outcomes: Any) -> tuple[aa.AlpacaPaperBroker, Session]:
    session = Session(*outcomes)
    pause: list[float] = []
    broker = aa.AlpacaPaperBroker(cfg, env=ENV, session=session, sleep=pause.append)
    broker.pause = pause  # type: ignore[attr-defined]
    return broker, session


def _order(state: str = "accepted", **extra: Any) -> dict[str, Any]:
    base = {"id": "b-1", "client_order_id": "c-1", "status": state, "qty": "10", "filled_qty": "0",
            "filled_avg_price": None, "symbol": "SPY", "side": "buy", "type": "market",
            "time_in_force": "opg", "stop_price": None, "created_at": "2026-12-10T23:00:00.123456789Z"}
    base.update(extra)
    return base


def _without_secrets(text: str) -> None:
    assert FAKE_KEY not in text and FAKE_SECRET not in text


# ---------------------------------------------------------------- paper only
def test_assert_paper_only_refuses_another_mode(cfg: dict[str, Any]) -> None:
    c = copy.deepcopy(cfg)
    c["settings"]["project"]["mode"] = "live"
    with pytest.raises(BrokerError, match="only in paper"):
        aa.AlpacaPaperBroker(c, env=ENV, session=Session())


@pytest.mark.parametrize("value", ["false", "", "TRUE ", "1"])
def test_assert_paper_only_refuses_broker_paper_not_true(cfg: dict[str, Any], value: str) -> None:
    env = {**ENV, "BROKER_PAPER": value}
    if value.strip().lower() == "true":
        aa.assert_paper_only(cfg, env)  # «TRUE » cleaned up counts as true
        return
    with pytest.raises(BrokerError, match="BROKER_PAPER"):
        aa.AlpacaPaperBroker(cfg, env=env, session=Session())


def test_assert_paper_only_refuses_another_address(cfg: dict[str, Any]) -> None:
    c = copy.deepcopy(cfg)
    c["settings"]["broker"]["paper_base_url"] = "https://other-address.example"
    with pytest.raises(BrokerError, match="address"):
        aa.AlpacaPaperBroker(c, env=ENV, session=Session())


def test_only_the_two_documented_addresses_are_in_the_code() -> None:
    """Rule 4 (rewritten by the author, docs/decisions/live_mode.md): the paper address and ONE live address, nothing else."""
    text = Path(aa.__file__).read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert aa.PAPER_BASE_URL == "https://paper-api.alpaca.markets" and aa.LIVE_BASE_URL == "https://api.alpaca.markets"
    assert code.count("https://") == 2 and code.count("https://api.") == 1
    assert "mode=\"live\"" not in code.replace("# ", "")   # nothing in the adapter selects live by itself


def test_missing_keys(cfg: dict[str, Any]) -> None:
    with pytest.raises(BrokerAuthError, match="missing"):
        aa.AlpacaPaperBroker(cfg, env={"BROKER_PAPER": "true"}, session=Session())


# ---------------------------------------------------------------- authentication and headers
def test_headers_and_address(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, Response(200, {"equity": "1000.5", "cash": "200", "last_equity": "990"}))
    account = broker.get_account()
    assert (account.equity, account.cash, account.last_equity) == (1000.5, 200.0, 990.0)
    call = s.calls[0]
    assert call["url"] == "https://paper-api.alpaca.markets/v2/account"
    assert call["headers"] == {"APCA-API-KEY-ID": FAKE_KEY, "APCA-API-SECRET-KEY": FAKE_SECRET}
    assert call["timeout"] == 15


@pytest.mark.parametrize("code", [401, 403])
def test_failed_authentication(cfg: dict[str, Any], code: int) -> None:
    broker, s = _broker(cfg, Response(code, {"message": f"bad key {FAKE_KEY}"}))
    with pytest.raises(BrokerAuthError) as info:
        broker.get_account()
    _without_secrets(str(info.value))
    assert len(s.calls) == 1  # no retry


# ---------------------------------------------------------------- order submission
def test_submit_open_documented_fields(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, Response(200, _order()))
    result = broker.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    body = s.calls[0]["json"]
    assert body == {"symbol": "SPY", "qty": "10", "side": "buy", "type": "market",
                     "time_in_force": "opg", "client_order_id": "c-1"}
    assert result.status == "accepted" and result.order_type == "open" and result.live


def test_submit_stop_documented_fields(cfg: dict[str, Any]) -> None:
    response = _order("new", type="stop", time_in_force="gtc", side="sell", stop_price="95.12")
    broker, s = _broker(cfg, Response(200, response))
    result = broker.submit_order(OrderRequest("c-2", "SPY", "sell", 10, "stop", stop_price=95.123))
    body = s.calls[0]["json"]
    assert body["type"] == "stop" and body["time_in_force"] == "gtc" and body["stop_price"] == "95.12"
    assert result.order_type == "stop" and result.stop_price == 95.12


def test_rejection_response(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, Response(422, {"message": "qty must be > 0"}))
    with pytest.raises(BrokerRejected) as info:
        broker.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    assert "qty must be" in info.value.reason
    assert len(s.calls) == 1


def test_403_rejection_on_submit_is_not_authentication(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Response(403, {"message": "insufficient buying power"}))
    with pytest.raises(BrokerRejected):
        broker.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))


@pytest.mark.parametrize("outcome", [requests.ConnectionError("down"), requests.Timeout("slow"),
                                   Response(503, {"message": "down"})])
def test_submit_never_retried(cfg: dict[str, Any], outcome: Any) -> None:
    broker, s = _broker(cfg, outcome, Response(200, _order()))
    with pytest.raises(BrokerUnavailable) as info:
        broker.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    assert info.value.uncertain_outcome is True
    assert len(s.calls) == 1
    assert broker.pause == []  # type: ignore[attr-defined]


# ---------------------------------------------------------------- reads with retries
def test_network_unavailable_with_retries(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, requests.ConnectionError("x"), Response(503), requests.Timeout("y"))
    with pytest.raises(BrokerUnavailable) as info:
        broker.get_account()
    assert info.value.uncertain_outcome is False
    assert len(s.calls) == 3  # 1 + retries (2)
    assert broker.pause == [2, 2]  # type: ignore[attr-defined]


def test_read_succeeds_at_the_second_attempt(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, requests.ConnectionError("x"),
                        Response(200, {"equity": "1", "cash": "1", "last_equity": "1"}))
    assert broker.get_account().equity == 1.0
    assert len(s.calls) == 2


def test_cancellation_retried_and_204(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, requests.ConnectionError("x"), Response(204))
    broker.cancel_order("b-1")
    assert [c["method"] for c in s.calls] == ["DELETE", "DELETE"]
    assert s.calls[1]["url"].endswith("/v2/orders/b-1")


def test_cancellation_not_cancelable(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Response(422, {"message": "order is not cancelable"}))
    with pytest.raises(BrokerRejected, match="not cancelable"):
        broker.cancel_order("b-1")


# ---------------------------------------------------------------- state normalization
EXPECTED = {
    "new": "new", "pending_new": "new", "accepted": "accepted", "accepted_for_bidding": "accepted",
    "pending_review": "accepted", "held": "accepted", "pending_cancel": "accepted",
    "done_for_day": "accepted", "partially_filled": "partially_filled", "filled": "filled",
    "canceled": "canceled", "expired": "expired", "rejected": "rejected",
}


@pytest.mark.parametrize("state,expected", sorted(EXPECTED.items()))
def test_state_normalization(state: str, expected: str) -> None:
    assert aa.normalize_status(state) == expected
    assert expected in STATES


@pytest.mark.parametrize("state", sorted(aa.UNHANDLED_STATES) + ["dunno", "FILLED"])
def test_unhandled_or_unknown_state(state: str) -> None:
    with pytest.raises(BrokerError, match=state):
        aa.normalize_status(state)


def test_all_documented_states_are_classified() -> None:
    documented = {"new", "partially_filled", "filled", "done_for_day", "canceled", "expired", "replaced",
                   "pending_cancel", "pending_replace", "accepted", "pending_new", "accepted_for_bidding",
                   "pending_review", "stopped", "rejected", "suspended", "calculated", "held"}
    assert documented == set(aa.STATE_MAP) | aa.UNHANDLED_STATES
    assert not set(aa.STATE_MAP) & aa.UNHANDLED_STATES


# ---------------------------------------------------------------- response validation
def test_missing_field(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Response(200, {"equity": "1", "cash": "1"}))
    with pytest.raises(BrokerError, match="last_equity"):
        broker.get_account()


def test_fractional_quantity_reported(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Response(200, [{"symbol": "SPY", "qty": "1.5", "avg_entry_price": "500",
                                             "side": "long"}]))
    with pytest.raises(BrokerError, match="Fractional"):
        broker.get_positions()


def test_positions_text_converted(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Response(200, [{"symbol": "SPY", "qty": "7", "avg_entry_price": "501.25",
                                             "side": "long"}]))
    (p,) = broker.get_positions()
    assert (p.ticker, p.qty, p.avg_price) == ("SPY", 7, 501.25)


def test_order_by_client_id_and_absent(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, Response(200, _order("filled", filled_qty="10", filled_avg_price="500.1")),
                        Response(404, {"message": "not found"}))
    found = broker.get_order_by_client_id("c-1")
    assert found is not None and found.status == "filled" and found.avg_fill_price == 500.1
    assert s.calls[0]["params"] == {"client_order_id": "c-1"}
    assert broker.get_order_by_client_id("c-zz") is None


def test_too_many_open_orders(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Response(200, [_order(id=f"b-{i}") for i in range(500)]))
    with pytest.raises(BrokerError, match="incomplete"):
        broker.get_open_orders()


def test_clock_and_calendar(cfg: dict[str, Any]) -> None:
    clock = {"timestamp": "2026-12-10T19:00:00.123456789-05:00", "is_open": False,
                "next_open": "2026-12-11T09:30:00-05:00", "next_close": "2026-12-11T16:00:00-05:00"}
    day = [{"date": "2026-12-11", "open": "09:30", "close": "16:00", "session_open": "0400",
               "session_close": "2000", "settlement_date": "2026-12-14"}]
    broker, s = _broker(cfg, Response(200, clock), Response(200, day), Response(200, []))
    c = broker.get_clock()
    assert c.is_open is False and c.next_open.utcoffset() is not None
    assert c.next_open == datetime(2026, 12, 11, 14, 30, tzinfo=timezone.utc)
    assert broker.is_trading_day(date(2026, 12, 11)) is True
    assert s.calls[1]["params"] == {"start": "2026-12-11", "end": "2026-12-11"}
    assert broker.is_trading_day(date(2026, 12, 12)) is False


def test_clock_non_boolean_field(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Response(200, {"timestamp": "2026-12-10T19:00:00Z", "is_open": "false",
                                            "next_open": "2026-12-11T14:30:00Z",
                                            "next_close": "2026-12-11T21:00:00Z"}))
    with pytest.raises(BrokerError, match="is_open"):
        broker.get_clock()


# ---------------------------------------------------------------- secrets
def test_keys_never_in_messages_or_logs(cfg: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    echo = {"message": f"key {FAKE_KEY} secret {FAKE_SECRET}"}
    texts: list[str] = []
    cases = [
        (lambda b: b.get_account(), [Response(401, echo)]),
        (lambda b: b.get_account(), [Response(500, echo)] * 3),
        (lambda b: b.get_account(), [requests.ConnectionError(FAKE_KEY)] * 3),
        (lambda b: b.submit_order(OrderRequest("c-1", "SPY", "buy", 1, "open")), [Response(422, echo)]),
        (lambda b: b.submit_order(OrderRequest("c-1", "SPY", "buy", 1, "open")),
         [requests.Timeout(FAKE_SECRET)]),
        (lambda b: b.get_account(), [Response(418, echo)]),
    ]
    for action, outcomes in cases:
        broker, _ = _broker(cfg, *outcomes)
        with pytest.raises(BrokerError) as info:
            action(broker)
        texts.append(str(info.value))
        texts.append(repr(info.value))
    texts.append(caplog.text)
    for text in texts:
        _without_secrets(text)
    assert "***" in " ".join(texts)  # the broker's message was cleaned up, not discarded


def test_check_broker_does_not_print_keys(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                        cfg: dict[str, Any]) -> None:
    import shutil

    import check_broker

    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / ".env").write_text(
        f"BROKER_API_KEY={FAKE_KEY}\nBROKER_API_SECRET={FAKE_SECRET}\nBROKER_PAPER=true\n"
        "ALERT_BOT_TOKEN=x\nALERT_CHAT_ID=y\n", encoding="utf-8")
    fake = FakeBroker(capital=50_000)
    code = check_broker.main(tmp_path, factory=lambda c, r: fake)
    out = capsys.readouterr().out
    assert code == 0 and "Connection: OK" in out and "50,000.00" in out
    assert fake.calls == ["get_account", "get_positions", "get_clock"]  # nothing sent
    _without_secrets(out)
    # keys refused: code 3; network down: code 4
    fake.bad_keys = True
    assert check_broker.main(tmp_path, factory=lambda c, r: fake) == 3
    fake.bad_keys, fake.network_down = False, True
    assert check_broker.main(tmp_path, factory=lambda c, r: fake) == 4
    _without_secrets(capsys.readouterr().out)


def test_check_broker_without_env(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import check_broker

    assert check_broker.main(tmp_path, factory=lambda c, r: FakeBroker()) == 2
    assert "Connection not tried" in capsys.readouterr().out


# ---------------------------------------------------------------- order request
@pytest.mark.parametrize("kw", [
    {"qty": 0}, {"qty": 1.5}, {"qty": True}, {"side": "short"}, {"order_type": "limit"},
    {"client_order_id": ""}, {"client_order_id": "x" * 129}, {"client_order_id": "with space"},
    {"order_type": "stop"}, {"stop_price": 10.0}, {"validity": "daily"},
])
def test_invalid_order_request(kw: dict[str, Any]) -> None:
    base = {"client_order_id": "c-1", "ticker": "SPY", "side": "buy", "qty": 1, "order_type": "open"}
    base.update(kw)
    with pytest.raises(ValueError):
        OrderRequest(**base)


# ---------------------------------------------------------------- FakeBroker
def test_fake_duplicate_rejected() -> None:
    fb = FakeBroker()
    fb.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    with pytest.raises(BrokerRejected, match="duplicate"):
        fb.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    assert len(fb.orders) == 1


def test_fake_fill_at_the_open() -> None:
    fb = FakeBroker(capital=10_000)
    fb.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    assert [o.client_order_id for o in fb.get_open_orders()] == ["c-1"]
    fb.set_open_prices({"SPY": 100.0})
    o = fb.get_order_by_client_id("c-1")
    assert o is not None and o.status == "filled" and o.qty_filled == 10 and o.avg_fill_price == 100.0
    assert fb.get_positions()[0].qty == 10 and fb.get_account().cash == 9_000
    assert fb.get_open_orders() == []


def test_fake_stop_hit_and_gap() -> None:
    fb = FakeBroker(capital=10_000)
    fb.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    fb.set_open_prices({"SPY": 100.0})
    fb.submit_order(OrderRequest("s-1", "SPY", "sell", 10, "stop", stop_price=95.0))
    fb.set_day_range("SPY", low=96.0, high=101.0, open_price=99.0)
    assert fb.get_order_by_client_id("s-1").status == "accepted"  # type: ignore[union-attr]
    fb.set_day_range("SPY", low=94.0, high=99.0, open_price=98.0)
    o = fb.get_order_by_client_id("s-1")
    assert o is not None and o.status == "filled" and o.avg_fill_price == 95.0
    assert fb.get_positions() == []
    # gap below the stop at the open: fill at the open price
    fb.submit_order(OrderRequest("c-2", "SPY", "buy", 5, "open"))
    fb.set_open_prices({"SPY": 100.0})
    fb.submit_order(OrderRequest("s-2", "SPY", "sell", 5, "stop", stop_price=95.0))
    fb.set_day_range("SPY", low=88.0, high=91.0, open_price=90.0)
    assert fb.get_order_by_client_id("s-2").avg_fill_price == 90.0  # type: ignore[union-attr]


def test_fake_partial_fill() -> None:
    fb = FakeBroker()
    fb.partial_fraction["SPY"] = 0.5
    fb.submit_order(OrderRequest("c-1", "SPY", "buy", 11, "open"))
    fb.set_open_prices({"SPY": 100.0})
    o = fb.get_order_by_client_id("c-1")
    assert o is not None and o.status == "partially_filled" and o.qty_filled == 5


def test_fake_network_keys_rejection_holiday() -> None:
    fb = FakeBroker(holidays={date(2026, 12, 25)})
    assert fb.is_trading_day(date(2026, 12, 24)) and not fb.is_trading_day(date(2026, 12, 25))
    assert not fb.is_trading_day(date(2026, 12, 26))  # Saturday
    fb.reject_next = "security not tradable"
    with pytest.raises(BrokerRejected, match="not tradable"):
        fb.submit_order(OrderRequest("c-1", "SPY", "buy", 1, "open"))
    fb.network_down = True
    with pytest.raises(BrokerUnavailable):
        fb.get_positions()
    fb.network_down, fb.bad_keys = False, True
    with pytest.raises(BrokerAuthError):
        fb.get_account()
    fb.bad_keys, fb.network_drops_after_submit = False, True
    with pytest.raises(BrokerUnavailable) as info:
        fb.submit_order(OrderRequest("c-2", "SPY", "buy", 1, "open"))
    assert info.value.uncertain_outcome and fb.get_order_by_client_id("c-2") is not None


def test_fake_cancellation() -> None:
    fb = FakeBroker()
    status = fb.submit_order(OrderRequest("s-1", "SPY", "sell", 1, "stop", stop_price=90.0))
    fb.cancel_order(status.broker_order_id)
    assert fb.get_order_by_client_id("s-1").status == "canceled"  # type: ignore[union-attr]
    with pytest.raises(BrokerRejected, match="cannot be canceled"):
        fb.cancel_order(status.broker_order_id)
