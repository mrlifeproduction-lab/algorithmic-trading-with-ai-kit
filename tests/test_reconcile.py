"""Tests of the reconciliation and of the explicit realignment (prompt 14.3).

State and broker are SYNTHETIC and declared as such: positions and orders invented in the FakeBroker.
No network.
"""
from __future__ import annotations

import copy
import shutil
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import reconcile as rc  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.broker_base import BrokerAuthError, OrderRequest  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402

TODAY = date(2026, 12, 10)
STOP_ID = "ts-20261202-sat1-XLK-s-st-aaaaaa"


@pytest.fixture()
def cfg() -> dict[str, Any]:
    c = copy.deepcopy(load_config(ROOT))
    c["strategies"]["sleeves"] = [{"id": "sat1", "tickers": ["XLK"], "stop_pct": 5}]
    return c


def _scenario() -> tuple[FakeBroker, dict[str, Any]]:
    """Consistent account: core 100 SPY, sleeve 10 XLK with a live stop (SYNTHETIC)."""
    fb = FakeBroker(capital=100_000)
    fb.submit_order(OrderRequest("c-spy", "SPY", "buy", 100, "open"))
    fb.submit_order(OrderRequest("c-xlk", "XLK", "buy", 10, "open"))
    fb.set_open_prices({"SPY": 500.0, "XLK": 200.0})
    fb.submit_order(OrderRequest(STOP_ID, "XLK", "sell", 10, "stop", stop_price=190.0))
    state = st.empty_state()
    state["max_equity"] = 101_000.0
    state["positions"] = [
        {"component": "core", "ticker": "SPY", "shares": 100, "entry_date": "2026-12-01", "entry_price": 500.0,
         "stop_pct": None, "stop_price": None, "stop_order_id": None, "status": "open"},
        {"component": "sat1", "ticker": "XLK", "shares": 10, "entry_date": "2026-12-01", "entry_price": 200.0,
         "stop_pct": 5, "stop_price": 190.0, "stop_order_id": STOP_ID, "status": "open"},
    ]
    state["pending_orders"] = [
        {"client_order_id": "c-spy", "status": "filled", "ticker": "SPY"},
        {"client_order_id": "c-xlk", "status": "filled", "ticker": "XLK"},
        {"client_order_id": STOP_ID, "status": "accepted", "ticker": "XLK", "component": "sat1", "side": "sell",
         "order_type": "stop", "qty": 10},
    ]
    return fb, state


def _reconcile(state: dict[str, Any], fb: FakeBroker, cfg: dict[str, Any]) -> rc.ReconcileReport:
    state_before, orders_before = copy.deepcopy(state), copy.deepcopy(fb.orders)
    pos_before, cash_before = dict(fb.positions), fb.cash
    start = len(fb.calls)
    r = rc.reconcile(state, fb, cfg, TODAY)
    new_calls = fb.calls[start:]
    # the reconciliation never changes either the state or the broker
    assert state == state_before and fb.orders == orders_before
    assert fb.positions == pos_before and fb.cash == cash_before
    assert "submit_order" not in new_calls and "cancel_order" not in new_calls
    return r


def test_everything_matches(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "ok" and r.blocking_reasons == []
    assert r.account["drawdown_pct"] == pytest.approx((101_000 - 100_000) / 101_000 * 100, rel=1e-6)
    assert {s["outcome"] for s in r.stops} == {"stop present"}


def test_empty_account_empty_state_ok(cfg: dict[str, Any]) -> None:
    r = _reconcile(st.empty_state(), FakeBroker(), cfg)
    assert r.outcome == "ok"


def test_different_quantity(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    state["positions"][0]["shares"] = 90
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "block" and r.positions[0]["outcome"] == "different quantity"
    assert any("10 shares more" in line for line in rc.explain(r))


def test_position_missing_at_the_broker(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.positions.pop("SPY")
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "block"
    assert next(p for p in r.positions if p["ticker"] == "SPY")["outcome"] == "missing at the broker"


def test_extra_at_the_broker(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.positions["QQQ"] = (1, 400.0)  # share bought by hand on the website (SYNTHETIC)
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "block"
    assert next(p for p in r.positions if p["ticker"] == "QQQ")["outcome"] == "extra at the broker"


def test_ticker_outside_the_universe_only_warning(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.positions["ZZZZ"] = (3, 10.0)
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "warning" and r.unmanaged == [{"ticker": "ZZZZ", "qty_broker": 3}]


def test_unknown_order(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.submit_order(OrderRequest("manual-1", "SPY", "sell", 5, "open"))
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "block" and any(o["outcome"] == "unknown order" for o in r.orders)


def test_vanished_order(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    state["pending_orders"].append({"client_order_id": "ghost", "status": "accepted", "ticker": "IWM"})
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "block" and any(o["outcome"] == "vanished order" for o in r.orders)


def test_missing_stop(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.orders[next(k for k, o in fb.orders.items() if o["client_order_id"] == STOP_ID)]["status"] = "canceled"
    state["pending_orders"][2]["status"] = "canceled"
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "block" and any(s["outcome"] == "stop missing" for s in r.stops)


def test_core_stop_not_required_ok(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.submit_order(OrderRequest("stop-core", "SPY", "sell", 100, "stop", stop_price=400.0))
    state["positions"][0]["stop_order_id"] = "stop-core"
    state["pending_orders"].append({"client_order_id": "stop-core", "status": "accepted", "ticker": "SPY"})
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "ok"
    assert any(s["outcome"] == "stop present (not required)" for s in r.stops)


def test_queued_entry_is_not_a_difference(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.submit_order(OrderRequest("c-iwm", "IWM", "buy", 5, "open"))
    state["positions"].append({"component": "core", "ticker": "IWM", "shares": 5, "entry_date": "2026-12-10",
                               "entry_price": None, "stop_pct": None, "stop_price": None, "stop_order_id": None,
                               "status": "entering"})
    state["pending_orders"].append({"client_order_id": "c-iwm", "status": "accepted", "ticker": "IWM"})
    assert _reconcile(state, fb, cfg).outcome == "ok"


def test_partial_fill_recognised(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.partial_fraction["IWM"] = 0.6
    fb.submit_order(OrderRequest("c-iwm", "IWM", "buy", 10, "open"))
    fb.set_open_prices({"IWM": 200.0})
    state["positions"].append({"component": "core", "ticker": "IWM", "shares": 10, "entry_date": "2026-12-10",
                               "entry_price": None, "stop_pct": None, "stop_price": None, "stop_order_id": None,
                               "status": "entering"})
    state["pending_orders"].append({"client_order_id": "c-iwm", "status": "accepted", "ticker": "IWM",
                                    "component": "core", "side": "buy", "order_type": "open", "qty": 10})
    r = _reconcile(state, fb, cfg)
    assert r.outcome == "block"
    iwm = next(p for p in r.positions if p["ticker"] == "IWM")
    assert (iwm["qty_state"], iwm["qty_broker"], iwm["entry_pending"]) == (0, 6, True)
    assert any(o["outcome"] == "different state" and o["broker_status"] == "partially_filled" for o in r.orders)
    assert any("morning check" in line for line in rc.explain(r))


def test_broker_not_readable_and_authentication(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.network_down = True
    r = rc.reconcile(state, fb, cfg, TODAY)
    assert r.outcome == "block" and "not readable" in r.errors[0]
    fb.network_down, fb.bad_keys = False, True
    with pytest.raises(BrokerAuthError):  # it is not swallowed
        rc.reconcile(state, fb, cfg, TODAY)


# ---------------------------------------------------------------- script
def _project(tmp_path: Path, state: dict[str, Any]) -> Path:
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "change_log.md").write_text("# Change log\n", encoding="utf-8")
    st.save_state(state, tmp_path / "state" / "state.json")
    return tmp_path


def _with_sleeve(root: Path) -> None:
    p = root / "config" / "strategies.yaml"
    text = p.read_text(encoding="utf-8")
    p.write_text(text.replace("id: breakout_50_20_example", "id: sat1"), encoding="utf-8")


def test_reconcile_script_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import reconcile as script

    fb, state = _scenario()
    root = _project(tmp_path, state)
    _with_sleeve(root)
    assert script.main(root, factory=lambda c, r: fb, today=TODAY) == 0
    fb.positions["QQQ"] = (1, 400.0)
    assert script.main(root, factory=lambda c, r: fb, today=TODAY) == 2
    fb.bad_keys = True
    assert script.main(root, factory=lambda c, r: fb, today=TODAY) == 3
    assert "AUTHENTICATION" in capsys.readouterr().out


def test_reconcile_apply_confirmation_copy_and_dry_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import reconcile_apply as script

    fb, state = _scenario()
    fb.positions["SPY"] = (90, 500.0)  # 10 shares sold by hand (SYNTHETIC)
    root = _project(tmp_path, state)
    _with_sleeve(root)
    path = root / "state" / "state.json"
    original = path.read_bytes()
    log_before = (root / "docs" / "change_log.md").read_text(encoding="utf-8")
    # --dry-run: no change
    assert script.main(["--dry-run"], root, factory=lambda c, r: fb, today=TODAY) == 0
    assert path.read_bytes() == original
    # without the phrase: no change
    assert script.main([], root, factory=lambda c, r: fb, ask=lambda _: "yes", today=TODAY) == 1
    assert path.read_bytes() == original and not (root / "state" / "backups").exists()
    # with the phrase: only the SPY quantity changes, safety copy, change_log updated
    broker_orders = copy.deepcopy(fb.orders)
    code = script.main([], root, factory=lambda c, r: fb, ask=lambda _: script.PHRASE, today=TODAY)
    assert code == 0
    new = st.load_state(path)
    assert st.find_position(new, "core", "SPY")["shares"] == 90  # type: ignore[index]
    old = st.load_state(root / "state" / "state.json.bak")
    new_without = copy.deepcopy(new)
    st.find_position(new_without, "core", "SPY")["shares"] = 100  # type: ignore[index]
    assert new_without == old  # nothing else changed
    assert len(list((root / "state" / "backups").glob("state_*.json"))) == 1
    log_after = (root / "docs" / "change_log.md").read_text(encoding="utf-8")
    assert log_after.startswith(log_before) and "Realignment" in log_after
    assert (root / "logs" / "reconcile_apply.log").exists()
    assert fb.orders == broker_orders
    assert rc.reconcile(new, fb, load_config(root), TODAY).outcome == "ok"


def test_plan_does_not_adopt_foreign_positions(cfg: dict[str, Any]) -> None:
    fb, state = _scenario()
    fb.positions["QQQ"] = (1, 400.0)
    fb.submit_order(OrderRequest("manual-1", "SPY", "sell", 5, "open"))
    r = rc.reconcile(state, fb, cfg, TODAY)
    actions, by_hand = rc.plan_alignment(r, state)
    assert actions == []
    assert any("QQQ" in line for line in by_hand) and any("manual-1" in line for line in by_hand)
