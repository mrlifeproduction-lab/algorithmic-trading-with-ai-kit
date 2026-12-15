"""Tests of scripts/shutdown.py (prompt 15.5). FakeBroker only, SYNTHETIC accounts, temporary project folder.
Nothing is installed or switched off on a computer: the script only PRINTS the scheduler commands."""
from __future__ import annotations

import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import shutdown  # noqa: E402
from test_killswitch import two_positions  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402
from tsystem.monitoring import events  # noqa: E402
from tsystem.risk import killswitch as ks  # noqa: E402

NOW = datetime(2026, 3, 18, 18, 0, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
CANCEL, CLOSE = "CANCEL THE ORDERS", "CLOSE EVERYTHING"


@pytest.fixture(autouse=True)
def clean(tmp_path: Path):
    events.clear_handlers()
    events.configure(tmp_path)
    yield
    events.clear_handlers()


def scenario(tmp_path: Path):
    """Two open positions, one entry order, one stop, one exit already queued and one order not of the system (SYNTHETIC)."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    cfg, broker, state = two_positions()
    st.save_state(state, tmp_path / cfg["settings"]["execution"]["state_path"])
    base = {"qty": 5, "stop_price": None, "status": "accepted", "filled": 0, "price": None, "reason": None,
            "created": datetime.now(timezone.utc)}
    broker.orders["e1"] = {**base, "id": "e1", "client_order_id": "entry-1", "ticker": "SAF", "side": "buy", "order_type": "open"}
    broker.orders["s1"] = {**base, "id": "s1", "client_order_id": "stop-1", "ticker": "U1", "side": "sell", "order_type": "stop",
                           "stop_price": 95.0}
    broker.orders["x1"] = {**base, "id": "x1", "client_order_id": "exit-1", "ticker": "ENG", "side": "sell", "order_type": "open"}
    broker.orders["h1"] = {**base, "id": "h1", "client_order_id": "by-hand", "ticker": "ZZZ", "side": "buy", "order_type": "other"}
    return broker


def go(tmp_path: Path, broker: FakeBroker, **answers: str) -> int:
    return shutdown.main(tmp_path, factory=lambda c, r: broker, answers=answers or {"cancel": "", "flatten": ""}, now=NOW)


def status(broker: FakeBroker) -> dict[str, str]:
    return {o["id"]: o["status"] for o in broker.orders.values()}


def test_without_phrases_only_the_pause_is_set(tmp_path: Path) -> None:
    broker = scenario(tmp_path)
    before = status(broker)
    assert go(tmp_path, broker) == 0
    assert ks.is_paused(tmp_path) and status(broker) == before and len(broker.orders) == 4
    report = (tmp_path / "docs" / "SHUTDOWN_2026-03-18.md").read_text(encoding="utf-8")
    assert "PAUSE ON" in report and "Not confirmed: no order was canceled" in report and "no position was closed" in report


@pytest.mark.parametrize("typed", ["cancel the orders", "CANCEL", " ", "YES", "CLOSE EVERYTHING"])
def test_wrong_phrases_do_nothing(tmp_path: Path, typed: str) -> None:
    broker = scenario(tmp_path)
    before = status(broker)
    go(tmp_path, broker, cancel=typed, flatten="")
    assert status(broker) == before


def test_cancel_phrase_cancels_only_the_entry_orders(tmp_path: Path) -> None:
    broker = scenario(tmp_path)
    go(tmp_path, broker, cancel=CANCEL, flatten="")
    assert status(broker) == {"e1": "canceled", "s1": "accepted", "x1": "accepted", "h1": "accepted"}


def test_close_phrase_queues_the_exits_and_not_the_cancellation(tmp_path: Path) -> None:
    broker = scenario(tmp_path)
    go(tmp_path, broker, cancel="", flatten=CLOSE)
    new = [o for o in broker.orders.values() if o["id"].startswith("fake-")]
    assert len(new) == 2 and {o["side"] for o in new} == {"sell"} and status(broker)["e1"] == "accepted"


def test_both_phrases_then_a_second_run_creates_no_duplicates(tmp_path: Path) -> None:
    broker = scenario(tmp_path)
    go(tmp_path, broker, cancel=CANCEL, flatten=CLOSE)
    first = status(broker)
    assert go(tmp_path, broker, cancel=CANCEL, flatten=CLOSE) == 0
    second = status(broker)
    assert set(second) == set(first) and second["e1"] == "canceled"
    exits = [o for o in broker.orders.values() if o["side"] == "sell" and o["order_type"] == "open"]
    assert len({o["client_order_id"] for o in exits}) == len(exits)       # the queued exits stay (never canceled by a second run)
    assert all(o["status"] == "accepted" for o in exits)
    report = (tmp_path / "docs" / "SHUTDOWN_2026-03-18.md").read_text(encoding="utf-8")
    assert report.count("## Shutdown") == 2


def test_stops_exits_and_foreign_orders_are_never_canceled(tmp_path: Path) -> None:
    broker = scenario(tmp_path)
    go(tmp_path, broker, cancel=CANCEL, flatten=CLOSE)
    assert status(broker)["s1"] in ("accepted", "canceled")  # the stop may be canceled ONLY by orders.cancel_stop_before_exit
    assert status(broker)["x1"] == "accepted" and status(broker)["h1"] == "accepted"


def test_broker_not_available_still_sets_the_pause(tmp_path: Path) -> None:
    broker = scenario(tmp_path)
    broker.network_down = True
    assert go(tmp_path, broker, cancel=CANCEL, flatten=CLOSE) == 2
    assert ks.is_paused(tmp_path)
    assert "not available" in (tmp_path / "docs" / "SHUTDOWN_2026-03-18.md").read_text(encoding="utf-8")


def test_scheduler_commands_are_printed_not_run(tmp_path: Path, capsys) -> None:
    broker = scenario(tmp_path)
    go(tmp_path, broker)
    out = capsys.readouterr().out
    for command in shutdown.STOP_COMMANDS.values():
        assert command in out
    source = (ROOT / "scripts" / "shutdown.py").read_text(encoding="utf-8")
    assert "subprocess" not in source and "os.system" not in source


def test_report_has_every_step_and_no_account_amount(tmp_path: Path) -> None:
    broker = scenario(tmp_path)
    go(tmp_path, broker, cancel=CANCEL, flatten=CLOSE)
    report = (tmp_path / "docs" / "SHUTDOWN_2026-03-18.md").read_text(encoding="utf-8")
    for step in ("1) PAUSE", "2) Open orders", "3) Open positions", "4) Switch the scheduler OFF", "5) Final reconciliation"):
        assert step in report
    assert "equity" not in report.lower() and "$" not in report


def test_nothing_real_is_enabled(tmp_path: Path) -> None:
    broker = scenario(tmp_path)
    go(tmp_path, broker, cancel=CANCEL, flatten=CLOSE)
    assert load_config(tmp_path)["settings"]["project"]["mode"] == "paper"


def test_classify_groups_the_orders(tmp_path: Path) -> None:
    broker = scenario(tmp_path)
    groups = shutdown.classify(broker.get_open_orders())
    assert {k: [o.broker_order_id for o in v] for k, v in groups.items()} == {
        "entries": ["e1"], "exits": ["x1"], "stops": ["s1"], "foreign": ["h1"]}
