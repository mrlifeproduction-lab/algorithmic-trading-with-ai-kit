"""Tests of the light in-session check (prompt 15.2). SYNTHETIC accounts, FakeBroker only, injected clock."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from test_runner import make_cfg, ny, read_events, set_clock, state_file  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402
from tsystem.execution.tick import run_tick  # noqa: E402
from tsystem.monitoring import events  # noqa: E402
from tsystem.risk import killswitch as ks  # noqa: E402

NOW = ny("2002-09-12", 11, 0)


@pytest.fixture(autouse=True)
def clean_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    events.clear_handlers()
    events.configure(tmp_path)
    for name in events.SENSITIVE_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    yield
    events.clear_handlers()


def scenario(tmp_path: Path, equity: float = 100_000.0, last_equity: float = 100_000.0, peak: float | None = None,
             with_position: bool = True, is_open: bool = True):
    """A sleeve position of 10 shares at 100 whose stop does NOT exist at the broker."""
    cfg = make_cfg()
    broker = FakeBroker(capital=equity)
    broker.last_equity = last_equity
    state = st.empty_state()
    state["max_equity"] = peak if peak is not None else max(equity, last_equity)
    if with_position:
        broker.positions = {"U1": (10, 100.0)}
        broker.last_prices = {"U1": 100.0}
        broker.cash = equity - 1_000
        state["positions"] = [{"component": "s1", "ticker": "U1", "shares": 10, "entry_date": "2002-09-10",
                               "entry_price": 100.0, "stop_pct": 5, "stop_price": 95.0, "stop_order_id": "gone-stop",
                               "status": "open"}]
    st.save_state(state, state_file(tmp_path))
    set_clock(broker, NOW, is_open=is_open)
    return cfg, broker


def tick(cfg, broker, tmp_path, **kw):
    return run_tick(cfg, broker, now=kw.pop("now", NOW), root=tmp_path, **kw)


def test_loss_below_threshold_no_event(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path, equity=98_500, with_position=False)         # -1.5%
    result = tick(cfg, broker, tmp_path)
    assert result.status == "ok" and result.warnings == [] and not ks.is_paused(tmp_path)
    assert [e for e in read_events(tmp_path) if e["level"] != "INFO"] == []


def test_loss_beyond_soft_threshold_warns(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path, equity=96_000, with_position=False)         # -4%
    result = tick(cfg, broker, tmp_path)
    assert not ks.is_paused(tmp_path)
    assert any("new sleeve entries will be blocked" in w for w in result.warnings)
    assert any(e["level"] == "WARNING" and e["code"] == "TICK_DAILY_LOSS" for e in read_events(tmp_path))


def test_loss_beyond_pause_threshold_pauses(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path, equity=93_000, with_position=False)         # -7%
    result = tick(cfg, broker, tmp_path)
    assert result.paused_now and ks.is_paused(tmp_path)
    assert ks.read_pause(tmp_path)["origin"] == "automatic"
    assert any(e["level"] == "CRITICAL" and e["code"] == "PAUSE_ON" for e in read_events(tmp_path))
    assert broker.orders == {}, "the pause never sends or closes anything"


def test_drawdown_beyond_threshold_pauses(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path, equity=100_000, last_equity=100_000, peak=125_000, with_position=False)
    result = tick(cfg, broker, tmp_path)
    assert result.paused_now and "drawdown" in ks.read_pause(tmp_path)["reason"]


def test_missing_stop_is_placed_once_even_if_tick_runs_twice(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path)
    first = tick(cfg, broker, tmp_path)
    assert len(first.stops_replaced) == 1 and len(broker.orders) == 1
    order = next(iter(broker.orders.values()))
    assert order["order_type"] == "stop" and order["side"] == "sell" and order["qty"] == 10
    assert order["stop_price"] == pytest.approx(95.0)
    second = tick(cfg, broker, tmp_path)
    assert second.stops_replaced == [] and len(broker.orders) == 1
    saved = st.load_state(state_file(tmp_path))
    assert saved["positions"][0]["stop_order_id"] == first.stops_replaced[0]
    assert any(e["level"] == "WARNING" and e["code"] == "TICK_STOP_REPLACED" for e in read_events(tmp_path))


def test_canceled_stop_gets_a_variant_identifier(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path)
    first = tick(cfg, broker, tmp_path).stops_replaced[0]
    broker.cancel_order(next(iter(broker.orders)))               # the stop is canceled at the broker
    second = tick(cfg, broker, tmp_path).stops_replaced
    assert second == [first + "-r2"] and len(broker.orders) == 2


def test_triggered_stop_is_not_placed_again(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path)
    tick(cfg, broker, tmp_path)
    broker.set_day_range("U1", low=50.0, high=101.0, open_price=100.0)       # the stop is hit
    result = tick(cfg, broker, tmp_path)
    assert result.stops_replaced == [] and any("triggered" in w for w in result.warnings)
    assert len(broker.orders) == 1


def test_broker_unreachable_warns_and_does_nothing(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path)
    broker.network_down = True
    result = tick(cfg, broker, tmp_path)
    assert result.status == "broker_unreachable" and not ks.is_paused(tmp_path)
    assert any(e["level"] == "WARNING" and e["code"] == "TICK_BROKER_UNREACHABLE" for e in read_events(tmp_path))
    broker.network_down = False
    assert tick(cfg, broker, tmp_path).status == "ok"             # it tries again at the next run


def test_authentication_failure_pauses(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path)
    broker.bad_keys = True
    result = tick(cfg, broker, tmp_path)
    assert result.status == "blocked" and ks.is_paused(tmp_path)


def test_market_closed_does_nothing_but_writes_the_heartbeat(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path, equity=90_000, is_open=False)
    result = tick(cfg, broker, tmp_path)
    assert result.status == "market_closed" and broker.orders == {} and not ks.is_paused(tmp_path)
    beat = json.loads((tmp_path / "state" / "heartbeat.json").read_text(encoding="utf-8"))
    assert beat["time_utc"].startswith("2002-09-12T15:00:00")
    tick(cfg, broker, tmp_path, now=NOW.replace(minute=30))
    assert json.loads((tmp_path / "state" / "heartbeat.json").read_text(encoding="utf-8"))["time_utc"] != beat["time_utc"]


def test_tick_can_only_send_stop_orders(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path)
    tick(cfg, broker, tmp_path)
    broker.cancel_order(next(iter(broker.orders)))
    tick(cfg, broker, tmp_path)
    flat_cfg, flat_broker = scenario(tmp_path / "flat", with_position=False)
    tick(flat_cfg, flat_broker, tmp_path / "flat")
    assert flat_broker.orders == {}
    assert {o["order_type"] for o in broker.orders.values()} == {"stop"}
    assert {o["side"] for o in broker.orders.values()} == {"sell"}


def test_dry_run_places_nothing_and_writes_nothing_real(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path, equity=93_000)
    before = state_file(tmp_path).read_bytes()
    result = tick(cfg, broker, tmp_path, dry_run=True)
    assert result.stops_replaced and broker.orders == {} and "submit_order" not in broker.calls
    assert state_file(tmp_path).read_bytes() == before
    assert not (tmp_path / "state" / "heartbeat.json").exists() and not ks.is_paused(tmp_path)


def test_tick_does_not_run_during_a_cycle(tmp_path: Path) -> None:
    cfg, broker = scenario(tmp_path)
    lock = tmp_path / "state" / "runner.lock"
    lock.write_text(json.dumps({"started_utc": NOW.isoformat(), "pid": 1}))
    assert tick(cfg, broker, tmp_path).status == "busy" and broker.orders == {}
    assert lock.exists()
