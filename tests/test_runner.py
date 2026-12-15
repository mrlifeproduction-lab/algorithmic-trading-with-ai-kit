"""Tests of the runner (prompt 15.1): evening cycle, morning check, lock, idempotency, events, data.

All data are SYNTHETIC and declared as such (same series as tests/test_pipeline_consistency.py, with a crash that
moves the core to the safe asset on 2002-09-10). Only the FakeBroker is used: no network, no real broker.
The clock is injected (parameter now): nothing depends on the time of the computer.
"""
from __future__ import annotations

import copy
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from test_integration import ALWAYS_ON, SWITCH_DAY, holding_scenario  # noqa: E402
from test_pipeline_consistency import DATA, ENG, build_cfg  # noqa: E402
from tsystem.data.operational import save_operational, update_operational  # noqa: E402
from tsystem.data.providers import DataError, DataProvider  # noqa: E402
from tsystem.execution import runner as rn  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.broker_base import MarketClock  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402
from tsystem.execution.pipeline import DataNotFresh  # noqa: E402
from tsystem.monitoring import events  # noqa: E402

NY = ZoneInfo("America/New_York")
OFF = {"dip_buy": lambda df, p: pd.DataFrame({"signal": 0.0}, index=df.index)}   # SYNTHETIC: sleeve switched off
SECRET = "SECRETKEY-9f3a77c1"


def ny(day: str, hh: int, mm: int = 0) -> datetime:
    y, m, d = (int(x) for x in day.split("-"))
    return datetime(y, m, d, hh, mm, tzinfo=NY).astimezone(timezone.utc)


def set_clock(broker: FakeBroker, now: datetime, is_open: bool = False) -> None:
    """Market clock of the fake broker: next open = first trading day after now, at 09:30 New York."""
    day = now.astimezone(NY).date()
    while True:
        candidate = datetime(day.year, day.month, day.day, 9, 30, tzinfo=NY).astimezone(timezone.utc)
        if candidate > now and broker.is_trading_day(day):
            break
        day += timedelta(days=1)
    broker.clock = MarketClock(is_open=is_open, next_open=candidate, next_close=candidate + timedelta(hours=6.5),
                               timestamp=now)


def source(session: date) -> dict[str, pd.DataFrame]:
    return {t: df.loc[:pd.Timestamp(session)] for t, df in DATA.items()}


def make_cfg() -> dict[str, Any]:
    cfg = build_cfg()
    cfg["settings"]["execution"].update(data_freshness_retries=2, data_freshness_pause_seconds=1)
    return cfg


@pytest.fixture(autouse=True)
def clean_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    events.clear_handlers()
    events.configure(tmp_path)
    for name in events.SENSITIVE_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    yield
    events.clear_handlers()


def state_file(root: Path) -> Path:
    return root / "state" / "state.json"


def evening(cfg, broker, root, now, **kw):
    kw.setdefault("data_source", source)
    kw.setdefault("signal_functions", ALWAYS_ON)
    return rn.run_evening(cfg, broker, now=now, root=root, **kw)


def read_events(root: Path) -> list[dict[str, Any]]:
    path = root / "logs" / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def full_scenario(tmp_path: Path):
    """Holds the core in the engine; state saved on disk; evening of the switch day already clock-ready."""
    cfg, broker, state = holding_scenario()
    cfg = make_cfg()
    st.save_state(state, state_file(tmp_path))
    now = ny("2002-09-10", 17, 0)
    set_clock(broker, now)
    return cfg, broker, state, now


def next_open_prices(day: str) -> dict[str, float]:
    return {t: float(DATA[t].loc[pd.Timestamp(day), "open"]) for t in ("ENG", "SAF", "U1")}


# ------------------------------------------------------------------------------------------ (a) a full day
def test_a_full_day_evening_then_morning(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    result = evening(cfg, broker, tmp_path, now)
    assert (result.code, result.status, result.session) == (0, "done", "2002-09-10")
    assert len(broker.orders) == 3 and {o["side"] for o in broker.orders.values()} == {"sell", "buy"}
    saved = st.load_state(state_file(tmp_path))
    assert saved["last_evening_run"] == "2002-09-10"
    # next morning: the broker fills at the open; the check updates the state with REAL prices and places the stop
    broker.set_open_prices(next_open_prices("2002-09-11"))
    morning = rn.run_morning(cfg, broker, now=ny("2002-09-11", 9, 40), root=tmp_path)
    assert (morning.code, morning.status) == (0, "done")
    after = st.load_state(state_file(tmp_path))
    by = {(p["component"], p["ticker"]): p for p in after["positions"]}
    assert ("core", "ENG") not in by
    assert by[("core", "SAF")]["status"] == "open" and by[("core", "SAF")]["entry_price"] == pytest.approx(
        next_open_prices("2002-09-11")["SAF"])
    sleeve = by[("s1", "U1")]
    assert sleeve["status"] == "open" and sleeve["stop_order_id"] and sleeve["stop_price"] is not None
    stops = [o for o in broker.orders.values() if o["order_type"] == "stop"]
    assert len(stops) == 1 and stops[0]["qty"] == sleeve["shares"]
    assert stops[0]["stop_price"] == pytest.approx(sleeve["entry_price"] * 0.95, abs=0.011)
    assert after["last_morning_check"] == "2002-09-11" and after["max_equity"] >= 100_000 * 0.9


def test_eleven_evening_events_in_order(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    evening(cfg, broker, tmp_path, now)
    codes = [e["code"] for e in read_events(tmp_path) if e["code"].startswith("EVE_")]
    assert codes == ["EVE_01_BLOCK", "EVE_02_CALENDAR", "EVE_03_RECONCILE", "EVE_04_DATA", "EVE_05_REGIMES",
                     "EVE_06_SIGNALS", "EVE_07_AI_LAYER", "EVE_08_WEIGHTS", "EVE_09_RISK", "EVE_10_ORDERS",
                     "EVE_11_LOG"]
    last = json.loads((tmp_path / "logs" / "last_run.json").read_text(encoding="utf-8"))
    assert last["outcome"] == "done" and len(last["queued_orders"]) == 3 and last["dry_run"] is False


# ------------------------------------------------------------------------------------------ (b) idempotency
def test_b_same_cycle_twice(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    evening(cfg, broker, tmp_path, now)
    second = evening(cfg, broker, tmp_path, now + timedelta(minutes=5))
    assert (second.code, second.status) == (0, "already_done")
    forced = evening(cfg, broker, tmp_path, now + timedelta(minutes=10), force=True)
    assert forced.code == 0
    assert len(broker.orders) == 3        # no duplicates, with or without force


# ------------------------------------------------------------------------------------------ (c) reconciliation
def test_c_reconciliation_block_counts_and_builds_nothing(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    shares, price = broker.positions["ENG"]
    broker.positions["ENG"] = (shares + 7, price)
    result = evening(cfg, broker, tmp_path, now)
    assert (result.code, result.status) == (2, "blocked")
    assert broker.orders == {}
    saved = st.load_state(state_file(tmp_path))
    assert saved["counters"]["consecutive_blocks"] == 1 and saved["last_evening_run"] is None
    assert any(e["level"] == "CRITICAL" and e["code"] == "EVE_03_RECONCILE" for e in read_events(tmp_path))
    evening(cfg, broker, tmp_path, now + timedelta(minutes=1))
    assert st.load_state(state_file(tmp_path))["counters"]["consecutive_blocks"] == 2


# ------------------------------------------------------------------------------------------ (d) stale data
def test_d_stale_data_builds_nothing(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)

    def stale(session: date) -> dict[str, pd.DataFrame]:
        data = source(session)
        data["SAF"] = data["SAF"].iloc[:-1]
        return data

    result = evening(cfg, broker, tmp_path, now, data_source=stale)
    assert (result.code, result.status) == (2, "blocked") and broker.orders == {}
    assert any(e["code"] == "EVE_04_DATA" and e["level"] == "CRITICAL" for e in read_events(tmp_path))


class FakeProvider(DataProvider):
    """SYNTHETIC provider: returns the synthetic bars, optionally only up to a date (late data)."""

    name = "synthetic"

    def __init__(self, last: str | None = None, fail: bool = False) -> None:
        self.last, self.fail, self.calls = last, fail, 0

    def get_history(self, ticker: str, start: date, end: date | None) -> pd.DataFrame:
        self.calls += 1
        if self.fail:
            raise DataError("network not available (simulated)")
        df = DATA[ticker].loc[pd.Timestamp(start):pd.Timestamp(end)]
        return df.loc[:pd.Timestamp(self.last)] if self.last else df


def operational_root(tmp_path: Path, until: str) -> None:
    for t, df in DATA.items():
        save_operational(df.loc[:pd.Timestamp(until)], t, tmp_path)


def test_update_operational_extends_and_checks(tmp_path: Path) -> None:
    cfg = make_cfg()
    operational_root(tmp_path, "2002-09-06")
    data = update_operational(cfg, FakeProvider(), date(2002, 9, 10), tmp_path, sleep=lambda s: None)
    assert all(df.index[-1] == pd.Timestamp("2002-09-10") for df in data.values())
    meta = json.loads((tmp_path / "data" / "operational" / "ENG.meta.json").read_text(encoding="utf-8"))
    assert meta["last_date"] == "2002-09-10"
    # the research copies are not touched: they do not even exist here
    assert not (tmp_path / "data" / "processed").exists()


def test_update_operational_gives_up_after_the_attempts(tmp_path: Path) -> None:
    cfg = make_cfg()
    operational_root(tmp_path, "2002-09-06")
    pauses: list[float] = []
    late = FakeProvider(last="2002-09-09")           # the last bar is not available yet
    with pytest.raises(DataNotFresh, match="No orders"):
        update_operational(cfg, late, date(2002, 9, 10), tmp_path, sleep=pauses.append)
    assert pauses == [1.0] and late.calls >= 2
    with pytest.raises(DataNotFresh, match="download failed"):
        update_operational(cfg, FakeProvider(fail=True), date(2002, 9, 10), tmp_path, sleep=lambda s: None)


def test_runner_updates_the_data_with_the_provider(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    operational_root(tmp_path, "2002-09-06")
    result = rn.run_evening(cfg, broker, now=now, root=tmp_path, provider=FakeProvider(),
                            signal_functions=ALWAYS_ON, sleep=lambda s: None)
    assert result.status == "done" and len(broker.orders) == 3


# ------------------------------------------------------------------------------------------ (e) calendar
def test_e_holiday_and_weekend(tmp_path: Path) -> None:
    cfg = make_cfg()
    broker = FakeBroker(holidays={date(2002, 9, 11)})
    morning = rn.run_morning(cfg, broker, now=ny("2002-09-11", 10, 0), root=tmp_path)
    assert (morning.code, morning.status) == (0, "nothing_to_do")
    # on the evening of a holiday the last CLOSED session is the previous one: if done, nothing more to do
    done = st.empty_state()
    done["last_evening_run"] = "2002-09-10"
    st.save_state(done, state_file(tmp_path))
    now = ny("2002-09-11", 18, 0)
    set_clock(broker, now)
    again = evening(cfg, broker, tmp_path, now)
    assert (again.code, again.status, again.session) == (0, "already_done", "2002-09-10")


def test_last_closed_session_on_weekends_and_after_midnight() -> None:
    cfg = make_cfg()
    broker = FakeBroker()
    friday = date(2002, 9, 13)
    assert rn.last_closed_session(cfg, broker, ny("2002-09-14", 12))[0] == friday          # Saturday
    assert rn.last_closed_session(cfg, broker, ny("2002-09-15", 23))[0] == friday          # Sunday
    assert rn.last_closed_session(cfg, broker, ny("2002-09-16", 3))[0] == friday           # Monday before the open
    assert rn.last_closed_session(cfg, broker, ny("2002-09-16", 15))[0] == friday          # Monday, session still open
    assert rn.last_closed_session(cfg, broker, ny("2002-09-16", 17))[0] == date(2002, 9, 16)
    # after midnight in Italy but still the same evening in New York: the session is the one just closed
    late_utc = datetime(2002, 9, 11, 1, 30, tzinfo=timezone.utc)                           # 21:30 New York of 09-10
    assert rn.last_closed_session(cfg, broker, late_utc)[0] == date(2002, 9, 10)


def test_weekend_run_decides_the_friday_session(tmp_path: Path) -> None:
    cfg = make_cfg()
    broker = FakeBroker()
    now = ny("2002-09-14", 12, 0)
    set_clock(broker, now)
    result = evening(cfg, broker, tmp_path, now)
    assert result.session == "2002-09-13" and result.status == "done"


# ------------------------------------------------------------------------------------------ (f) too early
def test_f_too_early_after_the_close(tmp_path: Path) -> None:
    cfg, broker, state, _ = full_scenario(tmp_path)
    early = ny("2002-09-10", 16, 10)
    set_clock(broker, early)
    result = evening(cfg, broker, tmp_path, early)
    assert (result.code, result.status) == (0, "nothing_to_do") and broker.orders == {}
    market_open = ny("2002-09-10", 12, 0)
    set_clock(broker, market_open, is_open=True)
    assert evening(cfg, broker, tmp_path, market_open).status == "nothing_to_do"
    too_late = ny("2002-09-11", 9, 10)                       # 20 minutes to the next open
    set_clock(broker, too_late)
    assert evening(cfg, broker, tmp_path, too_late).status == "nothing_to_do"
    forced = evening(cfg, broker, tmp_path, early, force=True)
    assert forced.status == "done"
    assert any(e["level"] == "WARNING" and e["code"] == "EVE_02_CALENDAR" for e in read_events(tmp_path))


def test_morning_too_early_and_done_once(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    assert rn.run_morning(cfg, broker, now=ny("2002-09-11", 9, 32), root=tmp_path).status == "nothing_to_do"
    evening(cfg, broker, tmp_path, now)
    broker.set_open_prices(next_open_prices("2002-09-11"))
    assert rn.run_morning(cfg, broker, now=ny("2002-09-11", 9, 40), root=tmp_path).status == "done"
    assert rn.run_morning(cfg, broker, now=ny("2002-09-11", 9, 50), root=tmp_path).status == "already_done"


# ------------------------------------------------------------------------------------------ (g) lock
def test_g_recent_and_stale_lock(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    lock = tmp_path / "state" / "runner.lock"
    lock.write_text(json.dumps({"started_utc": (now - timedelta(minutes=10)).isoformat(), "pid": 1}))
    recent = evening(cfg, broker, tmp_path, now)
    assert (recent.code, recent.status) == (0, "already_running") and broker.orders == {}
    assert lock.exists()
    lock.write_text(json.dumps({"started_utc": (now - timedelta(hours=3)).isoformat(), "pid": 1}))
    old = evening(cfg, broker, tmp_path, now)
    assert (old.code, old.status, old.message) == (2, "blocked", "stale lock") and broker.orders == {}
    assert lock.exists(), "a stale lock is never removed automatically"
    assert any(e["code"] == "RUNNER_STALE_LOCK" and e["level"] == "CRITICAL" for e in read_events(tmp_path))


def test_lock_is_released_after_a_normal_run(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    evening(cfg, broker, tmp_path, now)
    assert not (tmp_path / "state" / "runner.lock").exists()


def test_clear_lock_needs_the_phrase(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import clear_lock
    lock = tmp_path / "state" / "runner.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(json.dumps({"started_utc": "2002-09-10T00:00:00+00:00", "pid": 1}))
    assert clear_lock.main(tmp_path, answer="yes") == 2 and lock.exists()
    assert clear_lock.main(tmp_path, answer="REMOVE THE LOCK") == 0 and not lock.exists()


# ------------------------------------------------------------------------------------------ (h) unexpected error
def test_h_unexpected_error_stops_with_code_3(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)

    def boom(session: date):
        raise RuntimeError("something unexpected")

    result = evening(cfg, broker, tmp_path, now, data_source=boom)
    assert (result.code, result.status) == (3, "error") and broker.orders == {}
    assert st.load_state(state_file(tmp_path))["counters"]["consecutive_errors"] == 1
    assert not (tmp_path / "state" / "runner.lock").exists()
    assert any(e["code"] == "EVENING_ERROR" and "RuntimeError" in e["message"] for e in read_events(tmp_path))


# ------------------------------------------------------------------------------------------ (i) stop triggered
def test_i_stop_triggered_then_no_reentry_until_target_is_zero(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    evening(cfg, broker, tmp_path, now)
    broker.set_open_prices(next_open_prices("2002-09-11"))
    rn.run_morning(cfg, broker, now=ny("2002-09-11", 9, 40), root=tmp_path)
    # during the session of 09-12 the price crashes through the stop
    open_12 = float(DATA["U1"].loc[pd.Timestamp("2002-09-12"), "open"])
    broker.set_day_range("U1", low=0.5 * open_12, high=open_12 * 1.01, open_price=open_12)
    morning = rn.run_morning(cfg, broker, now=ny("2002-09-12", 9, 40), root=tmp_path)
    assert morning.status == "done" and any("STOP TRIGGERED" in w for w in morning.details["warnings"])
    after = st.load_state(state_file(tmp_path))
    assert all(p["ticker"] != "U1" for p in after["positions"])
    assert {"component": "s1", "ticker": "U1"} in after["stop_triggered"]
    # evening of 09-12: the sleeve still asks for U1, but there is NO re-entry
    set_clock(broker, ny("2002-09-12", 17, 0))
    again = evening(cfg, broker, tmp_path, ny("2002-09-12", 17, 0))
    assert again.status == "done"
    assert any(d["ticker"] == "U1" and "stop triggered" in d["reason"] for d in again.discarded)
    assert all("U1" not in q["client_order_id"] for q in again.queued)
    # when the target returns to zero the flag is removed
    set_clock(broker, ny("2002-09-13", 17, 0))
    flat = evening(cfg, broker, tmp_path, ny("2002-09-13", 17, 0), signal_functions=OFF)
    assert flat.status == "done"
    assert st.load_state(state_file(tmp_path))["stop_triggered"] == []


# ------------------------------------------------------------------------------------------ (j) partial fill
def test_j_partial_entry_keeps_real_quantities(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    evening(cfg, broker, tmp_path, now)
    ordered = next(o for o in broker.orders.values() if o["ticker"] == "U1")["qty"]
    broker.partial_fraction = {"U1": 0.5}
    broker.set_open_prices(next_open_prices("2002-09-11"))
    morning = rn.run_morning(cfg, broker, now=ny("2002-09-11", 9, 40), root=tmp_path)
    assert any("only in part" in w for w in morning.details["warnings"])
    after = st.load_state(state_file(tmp_path))
    pos = next(p for p in after["positions"] if p["ticker"] == "U1")
    assert pos["shares"] == ordered // 2 and pos["status"] == "open"
    stop = next(o for o in broker.orders.values() if o["order_type"] == "stop")
    assert stop["qty"] == pos["shares"], "the stop protects the shares actually held"
    assert any(e["level"] == "WARNING" and e["code"] == "MOR_02_EXECUTIONS" for e in read_events(tmp_path))


# ------------------------------------------------------------------------------------------ (k) pause
def test_k_pause_file_allows_only_exits(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "PAUSE").write_text("{}")
    result = evening(cfg, broker, tmp_path, now)
    assert result.status == "done"
    assert [o["side"] for o in broker.orders.values()] == ["sell"]
    assert any("system paused" in d["reason"] for d in result.discarded)


# ------------------------------------------------------------------------------------------ (l) dry-run
def test_l_dry_run_sends_nothing_and_keeps_the_real_state(tmp_path: Path) -> None:
    cfg, broker, state, now = full_scenario(tmp_path)
    before = state_file(tmp_path).read_bytes()
    result = evening(cfg, broker, tmp_path, now, dry_run=True)
    assert result.status == "done" and len(result.queued) == 3
    assert broker.orders == {} and "submit_order" not in broker.calls and "cancel_order" not in broker.calls
    assert state_file(tmp_path).read_bytes() == before
    last = json.loads((tmp_path / "logs" / "last_run.json").read_text(encoding="utf-8"))
    assert last["dry_run"] is True
    morning = rn.run_morning(cfg, broker, now=ny("2002-09-11", 9, 40), root=tmp_path, dry_run=True)
    assert morning.code == 0 and state_file(tmp_path).read_bytes() == before
    assert "submit_order" not in broker.calls


# ------------------------------------------------------------------------------------------ (m) secrets
def test_m_secrets_never_reach_the_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BROKER_API_KEY", SECRET)
    monkeypatch.setenv("ALERT_CHAT_ID", "55501234")
    cfg, broker, state, now = full_scenario(tmp_path)

    def leaky(session: date):
        raise RuntimeError(f"request failed with key {SECRET} and chat 55501234")

    evening(cfg, broker, tmp_path, now, data_source=leaky)
    events.emit("INFO", "TEST", f"detail {SECRET}", {"nested": [SECRET, {"chat": 55501234}]})
    for path in (tmp_path / "logs").iterdir():
        text = path.read_text(encoding="utf-8")
        assert SECRET not in text and "55501234" not in text, path.name
    assert "***" in (tmp_path / "logs" / "events.jsonl").read_text(encoding="utf-8")


def test_redact_and_emit_basics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALERT_BOT_TOKEN", "tok-123456")
    assert events.redact({"a": "x tok-123456 y", "b": ["tok-123456"]}) == {"a": "x *** y", "b": ["***"]}
    seen: list[dict] = []
    events.register_handler(seen.append)
    events.register_handler(lambda r: 1 / 0)               # a failing handler never stops anything
    record = events.emit("WARNING", "X", "hello")
    assert seen == [record] and record["level"] == "WARNING"
    with pytest.raises(ValueError):
        events.emit("LOUD", "X", "no such level")
    with pytest.raises(ValueError):
        events.configure(Path(""))


# ------------------------------------------------------------------------------------------ (n) time zone
def test_n_time_zone_is_handled_with_zoneinfo(tmp_path: Path) -> None:
    """Two dates with a DIFFERENT offset between Italy and the market (US summer time starts a week later)."""
    cfg = make_cfg()
    italy = ZoneInfo("Europe/Rome")
    close_a = rn.session_time(cfg, date(2002, 4, 3), "market_close_time")     # US still on standard time
    close_b = rn.session_time(cfg, date(2002, 4, 10), "market_close_time")    # US on summer time
    assert close_a.astimezone(timezone.utc).hour == 21 and close_b.astimezone(timezone.utc).hour == 20
    assert close_a.astimezone(italy).hour == 23 and close_b.astimezone(italy).hour == 22
    for day, utc_ok, utc_early in (("2002-04-03", (21, 50), (21, 30)), ("2002-04-10", (20, 50), (20, 30))):
        y, m, d = (int(x) for x in day.split("-"))
        broker = FakeBroker()
        early = datetime(y, m, d, *utc_early, tzinfo=timezone.utc)
        ok = datetime(y, m, d, *utc_ok, tzinfo=timezone.utc)
        set_clock(broker, early)
        assert evening(cfg, broker, tmp_path, early).status == "nothing_to_do"      # less than 45 minutes after the close
        set_clock(broker, ok)
        assert evening(cfg, broker, tmp_path, ok).status == "done"
        (tmp_path / "state" / "state.json").unlink()                                  # next date starts from scratch
