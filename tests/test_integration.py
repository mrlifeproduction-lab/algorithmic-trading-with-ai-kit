"""Integration tests of the evening plan (prompt 14.4).

All data are SYNTHETIC and declared as such: invented prices (the same series of the consistency test, with a long
crash that switches the core to the safe asset), an always-on sleeve signal, accounts invented for the test.
Only the FakeBroker (or a stub that refuses every write) is used: no network, no real broker.
"""
from __future__ import annotations

import copy
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from test_pipeline_consistency import DATA, ENG, build_cfg  # noqa: E402
from tsystem.execution import orders as od  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.broker_base import Broker, OrderRequest  # noqa: E402
from tsystem.execution.dry_run import DryRunBroker, plan_orders, table, write_report  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402
from tsystem.execution.pipeline import DataNotFresh  # noqa: E402

ALWAYS_ON = {"dip_buy": lambda df, p: pd.DataFrame({"signal": 1.0}, index=df.index)}  # SYNTHETIC signal
SWITCH_DAY = pd.Timestamp("2002-09-10")   # found on the synthetic data: the core goes from ENG to SAF
AS_OF = SWITCH_DAY.date()


def data_until(day: pd.Timestamp) -> dict[str, pd.DataFrame]:
    return {t: df.loc[:day] for t, df in DATA.items()}


def holding_scenario(capital: float = 100_000.0, holidays: set[date] | None = None
                     ) -> tuple[dict[str, Any], FakeBroker, dict[str, Any]]:
    """Account that holds the core in the engine ENG (70% of the account), invested at the last close."""
    price = float(ENG.loc[SWITCH_DAY, "close"])
    shares = int(0.7 * capital // price)
    broker = FakeBroker(capital=capital, holidays=holidays)
    broker.cash = capital - shares * price
    broker.positions = {"ENG": (shares, price)}
    broker.last_prices = {"ENG": price}
    broker.last_equity = capital
    state = st.empty_state()
    state["positions"] = [{"component": "core", "ticker": "ENG", "shares": shares, "entry_date": "2002-01-02",
                           "entry_price": price, "stop_pct": None, "stop_price": None, "stop_order_id": None,
                           "status": "open"}]
    state["max_equity"] = capital
    return build_cfg(), broker, state


def plan(cfg: dict[str, Any], broker: Broker, state: dict[str, Any], data: dict | None = None):
    return plan_orders(cfg, data or data_until(SWITCH_DAY), state, broker, AS_OF, ALWAYS_ON)


def test_a_normal_day_exit_then_entries() -> None:
    """Sleeve entry and core moving to the safe asset: exit of the engine first, then the two entries."""
    cfg, broker, state = holding_scenario()
    p = plan(cfg, broker, state)
    assert p.outcome == "planned" and p.report is not None and p.report.outcome == "ok"
    sides = [(o.side, o.ticker) for o in p.plan.orders]
    assert sides[0] == ("sell", "ENG")
    assert {("buy", "SAF"), ("buy", "U1")} == set(sides[1:])
    assert all(o.side == "buy" for o in p.plan.orders[1:])
    assert len({o.client_order_id for o in p.plan.orders}) == 3
    exit_order = p.plan.orders[0]
    assert exit_order.qty == state["positions"][0]["shares"]
    # the table shows every order with its reason
    text = table(p)
    assert "target at zero: exit" in text and "entry" in text


def test_b_rerun_creates_no_duplicates(tmp_path: Path) -> None:
    cfg, broker, state = holding_scenario()
    first = plan(cfg, broker, state)
    path = tmp_path / "state.json"
    working = st.copy_state(state)
    od.queue_orders(broker, first.plan.orders, working, path, AS_OF)
    assert len(broker.orders) == 3
    again = od.queue_orders(broker, first.plan.orders, working, path, AS_OF)
    assert [r.outcome for r in again] == ["already_sent"] * 3
    assert len(broker.orders) == 3
    # a new plan on the updated state builds nothing more (exit already queued, entries already queued)
    second = plan(cfg, broker, working)
    assert second.outcome == "planned" and second.plan.orders == []


def test_c_reconciliation_difference_builds_no_orders() -> None:
    cfg, broker, state = holding_scenario()
    shares, price = broker.positions["ENG"]
    broker.positions["ENG"] = (shares + 10, price)       # the broker holds 10 more shares than the state
    p = plan(cfg, broker, state)
    assert p.outcome == "blocked" and p.plan is None and p.weights is None
    assert any("ENG" in reason for reason in p.blocking)


def test_d_stale_data_builds_no_orders() -> None:
    cfg, broker, state = holding_scenario()
    stale = data_until(SWITCH_DAY)
    stale["ENG"] = stale["ENG"].iloc[:-1]                # ENG misses the last bar
    with pytest.raises(DataNotFresh, match="ENG"):
        plan(cfg, broker, state, stale)
    assert not any(c in ("submit_order", "cancel_order") for c in broker.calls)


def test_e_risk_pause_allows_only_exits() -> None:
    cfg, broker, state = holding_scenario()
    broker.cash -= 10_000                                # equity -10% in the day: beyond the pause threshold
    p = plan(cfg, broker, state)
    assert p.weights is not None and p.weights.decision == "pause"
    assert [(o.side, o.ticker) for o in p.plan.orders] == [("sell", "ENG")]
    assert any("PAUSE" in note for note in p.notes)


def test_f_broker_unreachable_in_reading() -> None:
    cfg, broker, state = holding_scenario()
    broker.network_down = True
    p = plan(cfg, broker, state)
    assert p.outcome == "blocked" and p.plan is None
    assert any("broker not readable" in reason for reason in p.blocking)


def test_g_holiday_builds_no_orders() -> None:
    cfg, broker, state = holding_scenario(holidays={AS_OF})
    p = plan(cfg, broker, state)
    assert p.outcome == "nothing_to_do" and p.plan is None
    assert "not a trading day" in " ".join(p.notes)


def test_h_small_account_orders_discarded_with_reason() -> None:
    cfg = build_cfg()
    broker = FakeBroker(capital=300.0)                   # 10% of 300 = 30 < minimum order value (50)
    p = plan(cfg, broker, st.empty_state())
    assert p.outcome == "planned"
    reasons = {(d["ticker"], d["reason"]) for d in p.plan.discarded}
    assert any(t == "U1" and "too small for this account" in r for t, r in reasons)
    assert "DISCARDED" in table(p)


class RefusingBroker(Broker):
    """Stub: reads like an empty account, every write is a test failure (it proves that nothing is sent)."""

    def __init__(self) -> None:
        self.writes: list[str] = []
        self._fake = FakeBroker(capital=100_000.0)

    def get_account(self): return self._fake.get_account()
    def get_positions(self): return self._fake.get_positions()
    def get_open_orders(self): return self._fake.get_open_orders()
    def get_clock(self): return self._fake.get_clock()
    def is_trading_day(self, day): return self._fake.is_trading_day(day)
    def get_order_by_client_id(self, client_order_id): return None

    def submit_order(self, request: OrderRequest):
        self.writes.append("submit_order")
        raise AssertionError("the dry-run sent an order")

    def cancel_order(self, broker_order_id: str):
        self.writes.append("cancel_order")
        raise AssertionError("the dry-run canceled an order")


def test_i_dry_run_broker_never_sends(tmp_path: Path) -> None:
    cfg = build_cfg()
    inner = RefusingBroker()
    dry = DryRunBroker(inner)
    state = st.empty_state()
    p = plan(cfg, dry, state)
    assert p.plan.orders
    results = od.queue_orders(dry, p.plan.orders, st.copy_state(state), None, AS_OF)
    assert [r.outcome for r in results] == ["accepted"] * len(p.plan.orders)
    assert len(dry.submitted) == len(p.plan.orders)      # recorded, not sent
    dry.cancel_order("any-id")
    assert dry.canceled == ["any-id"] and inner.writes == []
    # the same on the fake broker: its book stays empty and no write call arrives
    fake = FakeBroker()
    dry2 = DryRunBroker(fake)
    od.queue_orders(dry2, p.plan.orders, st.empty_state(), None, AS_OF)
    assert fake.orders == {} and "submit_order" not in fake.calls and "cancel_order" not in fake.calls


def test_plan_does_not_touch_the_state_and_writes_a_report(tmp_path: Path) -> None:
    cfg, broker, state = holding_scenario()
    before = copy.deepcopy(state)
    p = plan(cfg, broker, state)
    assert state == before                                # the real state is unchanged
    path = write_report(p, tmp_path, "SYNTHETIC test data")
    text = path.read_text(encoding="utf-8")
    assert path.name == f"dry_run_{AS_OF.isoformat()}.md"
    assert "NOTHING WAS SENT" in text and "target at zero: exit" in text
