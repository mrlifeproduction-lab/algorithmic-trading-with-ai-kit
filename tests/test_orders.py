"""Tests of orders, identifiers and state file (prompt 14.2).

All data are SYNTHETIC and declared as such: prices, weights and accounts invented for the test.
Only the FakeBroker is used: no network, no real broker.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import orders as od  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.broker_base import AccountInfo, BrokerAuthError, OrderRequest  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402

DAY = date(2026, 12, 10)
PRICES = {"SPY": 500.0, "TLT": 100.0, "XLK": 200.0}  # SYNTHETIC


@pytest.fixture()
def cfg() -> dict[str, Any]:
    c = load_config(ROOT)
    c = copy.deepcopy(c)
    c["strategies"]["sleeves"] = [{"id": "sat1", "type": "breakout", "tickers": ["XLK"], "stop_pct": 5,
                                   "enabled": True, "state": "active"}]
    return c


def _account(equity: float = 100_000, cash: float | None = None) -> AccountInfo:
    return AccountInfo(equity=equity, cash=equity if cash is None else cash, last_equity=equity)


def _pos(comp: str, ticker: str, shares: int, status: str = "open", **kw: Any) -> dict[str, Any]:
    base = {"component": comp, "ticker": ticker, "shares": shares, "entry_date": "2026-12-01",
            "entry_price": 100.0, "stop_pct": None, "stop_price": None, "stop_order_id": None, "status": status}
    base.update(kw)
    return base


# ---------------------------------------------------------------- identifier
def test_identifier_deterministic_and_sensitive() -> None:
    args = (DAY, "sat1", "XLK", "buy", "open")
    a = od.make_client_order_id(*args)
    assert a == od.make_client_order_id(*args)
    assert a.startswith("ts-20261210-sat1-XLK-b-op-") and len(a) <= 128
    variants = [(date(2026, 12, 11), "sat1", "XLK", "buy", "open"), (DAY, "sat2", "XLK", "buy", "open"),
                (DAY, "sat1", "SPY", "buy", "open"), (DAY, "sat1", "XLK", "sell", "open"),
                (DAY, "sat1", "XLK", "buy", "stop"), (DAY, "sat_1", "XLK", "buy", "open")]
    for v in variants:
        assert od.make_client_order_id(*v) != a
    OrderRequest(a, "XLK", "buy", 1, "open")  # respects length and allowed characters


# ---------------------------------------------------------------- build_orders
def test_whole_shares_rounded_down_with_reserve(cfg: dict[str, Any]) -> None:
    plan = od.build_orders({"core": {"SPY": 0.7}, "sleeves": {}}, st.empty_state(), PRICES, _account(), cfg, DAY)
    (o,) = plan.orders
    # 0.7 × 100 000 × 0.98 / 500 = 137.2 → 137
    assert (o.side, o.qty, o.order_type, o.ref_price) == ("buy", 137, "open", 500.0)
    assert o.stop_pct is None  # the core has no stop


def test_order_too_small_discarded(cfg: dict[str, Any]) -> None:
    plan = od.build_orders({"core": {}, "sleeves": {"sat1": {"XLK": 0.1}}}, st.empty_state(), PRICES,
                            _account(equity=1_500), cfg, DAY)
    assert plan.orders == []
    assert plan.discarded[0]["reason"] == od.SMALL_REASON


def test_exits_before_entries_and_proceeds(cfg: dict[str, Any]) -> None:
    state = st.empty_state()
    state["positions"].append(_pos("core", "SPY", 190))  # account fully invested (SYNTHETIC)
    plan = od.build_orders({"core": {"TLT": 0.95}, "sleeves": {}}, state, PRICES, _account(cash=0), cfg, DAY)
    assert [(o.side, o.ticker) for o in plan.orders] == [("sell", "SPY"), ("buy", "TLT")]
    assert plan.orders[0].qty == 190
    # entry funded by the estimated proceeds 190×500 = 95 000 discounted by 2% = 93 100 → 931 shares
    assert plan.orders[1].qty == 931
    assert any("ESTIMATED" in n for n in plan.notes)


def test_no_order_for_unchanged_position(cfg: dict[str, Any]) -> None:
    state = st.empty_state()
    state["positions"].append(_pos("core", "SPY", 100))
    plan = od.build_orders({"core": {"SPY": 0.9}, "sleeves": {}}, state, PRICES, _account(), cfg, DAY)
    assert plan.orders == [] and plan.discarded == []


def test_no_reentry_with_stop_triggered(cfg: dict[str, Any]) -> None:
    state = st.empty_state()
    state["stop_triggered"].append({"component": "sat1", "ticker": "XLK"})
    plan = od.build_orders({"core": {}, "sleeves": {"sat1": {"XLK": 0.1}}}, state, PRICES, _account(), cfg, DAY)
    assert plan.orders == [] and "stop triggered" in plan.discarded[0]["reason"]
    plan2 = od.build_orders({"core": {}, "sleeves": {"sat1": {"XLK": 0.0}}}, state, PRICES, _account(), cfg, DAY)
    assert plan2.stop_flags_to_clear == [("sat1", "XLK")]


def test_sleeve_entry_with_stop_pct_and_cash(cfg: dict[str, Any]) -> None:
    weights = {"core": {"SPY": 0.7}, "sleeves": {"sat1": {"XLK": 0.1}}}
    plan = od.build_orders(weights, st.empty_state(), PRICES, _account(cash=80_000), cfg, DAY)
    core, sat = plan.orders
    assert (core.qty, sat.qty, sat.stop_pct) == (137, 49, 5)  # 68 500 + 9 800 ≤ 80 000
    # cash 50 000: the core is reduced to 100 shares and nothing is left for the sleeve
    plan = od.build_orders(weights, st.empty_state(), PRICES, _account(cash=50_000), cfg, DAY)
    (core,) = plan.orders
    assert core.qty == 100 and "reduced" in core.reason
    assert "insufficient cash" in plan.discarded[0]["reason"]
    assert sum(o.qty * o.ref_price for o in plan.orders) <= 50_000


def test_unconfirmed_entry_is_not_sold(cfg: dict[str, Any]) -> None:
    state = st.empty_state()
    state["positions"].append(_pos("sat1", "XLK", 10, status="entering", entry_price=None))
    plan = od.build_orders({"core": {}, "sleeves": {}}, state, PRICES, _account(), cfg, DAY)
    assert plan.orders == [] and "not yet confirmed" in plan.discarded[0]["reason"]


# ---------------------------------------------------------------- queue_orders
def _orders(cfg: dict[str, Any]) -> list[od.PlannedOrder]:
    return od.build_orders({"core": {"SPY": 0.7}, "sleeves": {"sat1": {"XLK": 0.1}}}, st.empty_state(), PRICES,
                           _account(), cfg, DAY).orders


def test_repeated_run_without_duplicates(cfg: dict[str, Any], tmp_path: Path) -> None:
    fb, state, path = FakeBroker(), st.empty_state(), tmp_path / "state.json"
    orders = _orders(cfg)
    first = od.queue_orders(fb, orders, state, path, DAY)
    assert [e.outcome for e in first] == ["accepted", "accepted"]
    second = od.queue_orders(fb, orders, state, path, DAY)
    assert [e.outcome for e in second] == ["already_sent", "already_sent"]
    # state lost: the same cycle on an empty state creates no duplicates (the broker knows them)
    third = od.queue_orders(fb, orders, st.empty_state(), None, DAY)
    assert [e.outcome for e in third] == ["already_sent", "already_sent"]
    assert len(fb.orders) == 2
    saved = st.load_state(path)
    assert {p["status"] for p in saved["positions"]} == {"entering"}


def test_network_drops_during_submission(cfg: dict[str, Any]) -> None:
    order = _orders(cfg)[:1]
    # case 1: the order arrived before the drop → «already_sent», a single order
    fb = FakeBroker()
    fb.network_drops_after_submit = True
    state = st.empty_state()
    (e,) = od.queue_orders(fb, order, state, None, DAY)
    assert e.outcome == "already_sent" and len(fb.orders) == 1
    assert fb.calls.count("submit_order") == 1
    # case 2: network down during the submission → no second submission, state «to_retry»
    fb2, state2 = FakeBroker(), st.empty_state()
    original = fb2.submit_order

    def failed_submit(req: OrderRequest) -> Any:
        fb2.calls.append("submit_order")
        from tsystem.execution.broker_base import BrokerUnavailable
        raise BrokerUnavailable("network down (simulated)", uncertain_outcome=True)

    fb2.submit_order = failed_submit  # type: ignore[method-assign]
    (e2,) = od.queue_orders(fb2, order, state2, None, DAY)
    assert e2.outcome == "to_retry" and fb2.calls.count("submit_order") == 1
    assert state2["pending_orders"][0]["status"] == "to_retry" and state2["positions"] == []
    # the next cycle sends it only once
    fb2.submit_order = original  # type: ignore[method-assign]
    (e3,) = od.queue_orders(fb2, order, state2, None, DAY)
    assert e3.outcome == "accepted" and len(fb2.orders) == 1


def test_rejection_recorded_and_the_cycle_goes_on(cfg: dict[str, Any]) -> None:
    fb, state = FakeBroker(), st.empty_state()
    fb.reject_next = "security not tradable (simulated)"
    results = od.queue_orders(fb, _orders(cfg), state, None, DAY)
    assert [e.outcome for e in results] == ["rejected", "accepted"]
    assert state["pending_orders"][0]["status"] == "rejected"


def test_stop_canceled_before_the_exit(cfg: dict[str, Any]) -> None:
    fb, state = FakeBroker(), st.empty_state()
    fb.submit_order(OrderRequest("c-in", "XLK", "buy", 10, "open"))
    fb.set_open_prices({"XLK": 200.0})
    stop_id = od.make_client_order_id(date(2026, 12, 2), "sat1", "XLK", "sell", "stop")
    fb.submit_order(OrderRequest(stop_id, "XLK", "sell", 10, "stop", stop_price=190.0))
    state["positions"].append(_pos("sat1", "XLK", 10, stop_pct=5, stop_price=190.0, stop_order_id=stop_id))
    plan = od.build_orders({"core": {}, "sleeves": {}}, state, PRICES, _account(), cfg, DAY)
    (e,) = od.queue_orders(fb, plan.orders, state, None, DAY)
    assert e.outcome == "accepted"
    assert fb.get_order_by_client_id(stop_id).status == "canceled"  # type: ignore[union-attr]
    pos = st.find_position(state, "sat1", "XLK")
    assert pos is not None and pos["status"] == "exiting" and pos["stop_order_id"] is None
    assert fb.calls.index("cancel_order") < len(fb.calls) - 1 - fb.calls[::-1].index("submit_order")


def test_failed_cancellation_exit_not_sent(cfg: dict[str, Any]) -> None:
    fb, state = FakeBroker(), st.empty_state()
    stop_id = od.make_client_order_id(date(2026, 12, 2), "sat1", "XLK", "sell", "stop")
    fb.submit_order(OrderRequest(stop_id, "XLK", "sell", 10, "stop", stop_price=190.0))
    state["positions"].append(_pos("sat1", "XLK", 10, stop_pct=5, stop_price=190.0, stop_order_id=stop_id))

    def bad_cancel(_id: str) -> None:
        from tsystem.execution.broker_base import BrokerUnavailable
        raise BrokerUnavailable("network down (simulated)")

    fb.cancel_order = bad_cancel  # type: ignore[method-assign]
    sent_before = len(fb.orders)
    plan = od.build_orders({"core": {}, "sleeves": {}}, state, PRICES, _account(), cfg, DAY)
    (e,) = od.queue_orders(fb, plan.orders, state, None, DAY)
    assert e.outcome == "not_sent" and "failed" in e.detail
    assert len(fb.orders) == sent_before
    assert st.find_position(state, "sat1", "XLK")["status"] == "open"  # type: ignore[index]


def test_write_ahead_and_recovery(cfg: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    orders = _orders(cfg)
    for arrived in (False, True):
        fb, state = FakeBroker(), st.empty_state()
        original = fb.submit_order

        def interrupted(req: OrderRequest) -> Any:
            if arrived:
                original(req)  # the order reaches the broker, then the program stops
            raise RuntimeError("simulated interruption")

        fb.submit_order = interrupted  # type: ignore[method-assign]
        with pytest.raises(RuntimeError):
            od.queue_orders(fb, orders, state, path, DAY)
        saved = st.load_state(path)  # written BEFORE the submission
        assert [o["status"] for o in saved["pending_orders"]] == ["to_send", "to_send"]
        fb.submit_order = original  # type: ignore[method-assign]
        results = od.queue_orders(fb, orders, saved, path, DAY)
        assert len(fb.orders) == 2  # no duplicate in both cases
        assert results[0].outcome == ("already_sent" if arrived else "accepted")
        path.unlink()
        path.with_name("state.json.bak").unlink(missing_ok=True)


def test_bad_keys_stop_the_cycle(cfg: dict[str, Any], tmp_path: Path) -> None:
    fb, state = FakeBroker(), st.empty_state()
    fb.bad_keys = True
    with pytest.raises(BrokerAuthError):
        od.queue_orders(fb, _orders(cfg), state, tmp_path / "s.json", DAY)
    assert len(st.load_state(tmp_path / "s.json")["pending_orders"]) == 2


# ---------------------------------------------------------------- stops after the fills
def test_stop_after_fill_at_the_real_price(cfg: dict[str, Any]) -> None:
    fb, state = FakeBroker(), st.empty_state()
    orders = _orders(cfg)
    od.queue_orders(fb, orders, state, None, DAY)
    fb.partial_fraction["XLK"] = 0.5
    fb.set_open_prices({"SPY": 501.0, "XLK": 201.37})
    fills = [fb.get_order_by_client_id(o.client_order_id) for o in orders]
    stop = od.build_stop_orders(state, [f for f in fills if f], cfg, date(2026, 12, 11))
    (s,) = stop  # no stop for the core
    assert s.ticker == "XLK" and s.order_type == "stop" and s.side == "sell"
    assert s.qty == fills[1].qty_filled  # type: ignore[union-attr]
    # 201.37 × 0.95 = 191.3015 → rounded up to the cent: 191.31
    assert s.stop_price == 191.31


# ---------------------------------------------------------------- state file
def test_missing_state_is_empty(tmp_path: Path) -> None:
    assert st.load_state(tmp_path / "missing.json") == st.empty_state()


def test_corrupted_state_no_restore(tmp_path: Path) -> None:
    p = tmp_path / "state.json"
    p.write_text("{ not json", encoding="utf-8")
    (tmp_path / "state.json.bak").write_text(json.dumps(st.empty_state()), encoding="utf-8")
    with pytest.raises(st.StateError, match="No automatic restore"):
        st.load_state(p)
    assert p.read_text(encoding="utf-8") == "{ not json"  # the file stays as it was


@pytest.mark.parametrize("fault", [
    lambda s: s["positions"].append(_pos("core", "SPY", -5)),
    lambda s: s["positions"].extend([_pos("core", "SPY", 5), _pos("core", "SPY", 6)]),
    lambda s: s["pending_orders"].extend([{"client_order_id": "x", "status": "accepted"}] * 2),
    lambda s: s["pending_orders"].append({"client_order_id": "x", "status": "dunno"}),
    lambda s: s["positions"].append(_pos("core", "SPY", 5, status="closed")),
])
def test_inconsistent_state_rejected(fault: Any) -> None:
    s = st.empty_state()
    fault(s)
    with pytest.raises(st.StateError):
        st.validate_state(s)


def test_atomic_write_and_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path / "state.json"
    first = st.empty_state()
    first["max_equity"] = 100_000.0
    st.save_state(first, p)
    second = st.empty_state()
    second["max_equity"] = 120_000.0

    def interruption(*_a: Any) -> None:
        raise OSError("simulated interruption during the rename")

    monkeypatch.setattr(os, "replace", interruption)
    with pytest.raises(OSError):
        st.save_state(second, p)
    monkeypatch.undo()
    assert st.load_state(p)["max_equity"] == 100_000.0  # the previous file is intact
    assert not list(tmp_path.glob(".state-*.tmp"))       # no temporary file left
    st.save_state(second, p)
    assert st.load_state(p)["max_equity"] == 120_000.0
    assert json.loads((tmp_path / "state.json.bak").read_text(encoding="utf-8"))["max_equity"] == 100_000.0


def test_trivial_migration(tmp_path: Path) -> None:
    p = tmp_path / "state.json"
    p.write_text(json.dumps({"positions": [], "pending_orders": []}), encoding="utf-8")
    s = st.load_state(p)
    assert s["schema_version"] == st.SCHEMA_VERSION and s["stop_triggered"] == []
    p.write_text(json.dumps({**st.empty_state(), "schema_version": 99}), encoding="utf-8")
    with pytest.raises(st.StateError, match="version"):
        st.load_state(p)
