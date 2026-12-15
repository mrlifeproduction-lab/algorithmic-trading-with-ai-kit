"""Tests of log and alerts (prompt 15.3). The sending is ALWAYS replaced by a fake function: no network, no real
service, no real keys (the keys of the tests are invented strings). The clock is injected."""
from __future__ import annotations

import copy
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.monitoring import alerts, events  # noqa: E402
from tsystem.monitoring import logger as syslog  # noqa: E402

TOKEN = "123456789:FAKE-token_for_tests_only"
CHAT = "-1009988776655"
T0 = datetime(2026, 3, 18, 15, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, status: int = 200, payload: Any = None) -> None:
        self.status_code = status
        self._payload = {"ok": True} if payload is None else payload

    def json(self) -> Any:
        if self._payload == "bad":
            raise ValueError("not json")
        return self._payload


class FakePost:
    """Records the calls and answers with the given responses (an exception is raised, not returned)."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"url": url, **kwargs})
        answer = self.answers.pop(0) if self.answers else FakeResponse()
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture()
def cfg() -> dict[str, Any]:
    return copy.deepcopy(load_config(ROOT))


@pytest.fixture(autouse=True)
def clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    events.clear_handlers()
    events.configure(tmp_path)
    monkeypatch.setenv("ALERT_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("ALERT_CHAT_ID", CHAT)
    yield
    events.clear_handlers()
    syslog.close_logging()


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)


def manager(cfg: dict[str, Any], root: Path, post: FakePost, clock: Clock | None = None) -> alerts.AlertManager:
    return alerts.AlertManager(cfg, root, post=post, clock=clock or Clock(), sleep=lambda s: None)


def record(level: str = "WARNING", code: str = "SOME_CODE", message: str = "something happened") -> dict[str, Any]:
    return {"time_utc": T0.isoformat(), "level": level, "code": code, "message": message, "details": {}}


# ----------------------------------------------------------------------------- sending
def test_send_alert_uses_config_url_and_fields(cfg: dict, tmp_path: Path) -> None:
    post = FakePost()
    outcome = alerts.send_alert("WARNING", "hello", cfg, tmp_path, post, lambda s: None)
    assert outcome.sent and len(post.calls) == 1
    call = post.calls[0]
    assert call["url"] == cfg["settings"]["alerts"]["service_url"].format(token=TOKEN)
    assert call["json"] == {"chat_id": CHAT, "text": "hello"}
    assert call["timeout"] == cfg["settings"]["alerts"]["timeout_seconds"]


def test_text_is_cut_to_the_service_limit(cfg: dict, tmp_path: Path) -> None:
    post = FakePost()
    alerts.send_alert("WARNING", "x" * 9000, cfg, tmp_path, post, lambda s: None)
    assert len(post.calls[0]["json"]["text"]) == cfg["settings"]["alerts"]["max_text_length"]


@pytest.mark.parametrize("token,chat", [("", CHAT), (TOKEN, ""), ("PUT_YOUR_KEY_HERE", CHAT),
                                        (TOKEN, "INSERISCI_QUI")])
def test_missing_or_placeholder_keys_send_nothing(cfg: dict, tmp_path: Path, monkeypatch, token: str, chat: str) -> None:
    monkeypatch.setenv("ALERT_BOT_TOKEN", token)
    monkeypatch.setenv("ALERT_CHAT_ID", chat)
    post = FakePost()
    outcome = alerts.send_alert("WARNING", "hello", cfg, tmp_path, post, lambda s: None)
    assert not outcome.sent and post.calls == []


def test_one_retry_after_a_network_error(cfg: dict, tmp_path: Path) -> None:
    pauses: list[float] = []
    post = FakePost(ConnectionError("down"), FakeResponse())
    outcome = alerts.send_alert("WARNING", "hello", cfg, tmp_path, post, pauses.append)
    assert outcome.sent and len(post.calls) == 2
    assert pauses == [cfg["settings"]["alerts"]["retry_pause_seconds"]]


def test_two_failures_give_up_without_raising(cfg: dict, tmp_path: Path) -> None:
    post = FakePost(ConnectionError("down"), TimeoutError("slow"), FakeResponse())
    outcome = alerts.send_alert("WARNING", "hello", cfg, tmp_path, post, lambda s: None)
    assert not outcome.sent and len(post.calls) == 2   # only ONE retry


def test_refused_by_the_service_is_not_retried(cfg: dict, tmp_path: Path) -> None:
    post = FakePost(FakeResponse(401, {"ok": False, "description": "Unauthorized"}))
    outcome = alerts.send_alert("WARNING", "hello", cfg, tmp_path, post, lambda s: None)
    assert not outcome.sent and len(post.calls) == 1 and "401" in outcome.detail


def test_server_error_is_retried_once(cfg: dict, tmp_path: Path) -> None:
    post = FakePost(FakeResponse(502, "bad"), FakeResponse(200, {"ok": True}))
    assert alerts.send_alert("WARNING", "hello", cfg, tmp_path, post, lambda s: None).sent


def test_answer_with_ok_false_is_not_a_success(cfg: dict, tmp_path: Path) -> None:
    post = FakePost(FakeResponse(200, {"ok": False}))
    assert not alerts.send_alert("WARNING", "hello", cfg, tmp_path, post, lambda s: None).sent


def test_error_details_never_contain_the_token(cfg: dict, tmp_path: Path) -> None:
    url = cfg["settings"]["alerts"]["service_url"].format(token=TOKEN)
    post = FakePost(RuntimeError(f"cannot reach {url}"), RuntimeError(f"cannot reach {url}"))
    outcome = alerts.send_alert("WARNING", "hello", cfg, tmp_path, post, lambda s: None)
    assert TOKEN not in outcome.detail and CHAT not in outcome.detail


# ----------------------------------------------------------------------------- text
def test_message_has_severity_system_code_description_action(cfg: dict) -> None:
    text = alerts.format_alert(cfg, record("CRITICAL", "RUNNER_STALE_LOCK", "old lock found"))
    assert text.startswith("[CRITICAL] " + cfg["settings"]["alerts"]["system_name"])
    assert "RUNNER_STALE_LOCK" in text and "old lock found" in text and "Action:" in text and "clear_lock" in text


def test_message_hides_secrets_and_account_amounts(cfg: dict) -> None:
    text = alerts.format_alert(cfg, record("WARNING", "X", f"key {TOKEN} chat {CHAT} equity $123,456.78 cash 5000 USD"))
    assert TOKEN not in text and CHAT not in text
    assert "123,456" not in text and "5000" not in text


# ----------------------------------------------------------------------------- limits
def test_info_events_are_not_sent(cfg: dict, tmp_path: Path) -> None:
    post = FakePost()
    manager(cfg, tmp_path, post).handle(record("INFO"))
    assert post.calls == []


def test_disabled_alerts_send_nothing(cfg: dict, tmp_path: Path) -> None:
    cfg["settings"]["alerts"]["enabled"] = False
    post = FakePost()
    manager(cfg, tmp_path, post).handle(record("CRITICAL"))
    assert post.calls == []


def test_same_warning_is_sent_once_per_window(cfg: dict, tmp_path: Path) -> None:
    post, clock = FakePost(), Clock()
    m = manager(cfg, tmp_path, post, clock)
    m.handle(record("WARNING", "A"))
    clock.advance(59)
    m.handle(record("WARNING", "A"))
    assert len(post.calls) == 1
    m.handle(record("WARNING", "B"))                  # another code: sent
    assert len(post.calls) == 2
    clock.advance(2)                                  # 61 minutes after the first
    m.handle(record("WARNING", "A"))
    assert len(post.calls) == 3


def test_critical_repeats_at_most_once_per_window(cfg: dict, tmp_path: Path) -> None:
    post, clock = FakePost(), Clock()
    m = manager(cfg, tmp_path, post, clock)
    m.handle(record("CRITICAL", "C"))
    clock.advance(29)
    m.handle(record("CRITICAL", "C"))
    assert len(post.calls) == 1
    clock.advance(2)
    m.handle(record("CRITICAL", "C"))
    assert len(post.calls) == 2


def test_limits_survive_between_programs(cfg: dict, tmp_path: Path) -> None:
    """Every cycle is a separate program: a NEW manager must know what the previous one sent."""
    post, clock = FakePost(), Clock()
    manager(cfg, tmp_path, post, clock).handle(record("CRITICAL", "C"))
    manager(cfg, tmp_path, post, clock).handle(record("CRITICAL", "C"))
    assert len(post.calls) == 1


def test_daily_limit_then_one_message_then_silence(cfg: dict, tmp_path: Path) -> None:
    cfg["settings"]["alerts"]["max_per_day"] = 3
    post = FakePost()
    m = manager(cfg, tmp_path, post)
    for i in range(8):
        m.handle(record("WARNING", f"CODE_{i}"))
    texts = [c["json"]["text"] for c in post.calls]
    assert len(texts) == 4 and "too many alerts" in texts[-1]
    assert sum("too many alerts" in t for t in texts) == 1


def test_counter_restarts_the_next_day(cfg: dict, tmp_path: Path) -> None:
    cfg["settings"]["alerts"]["max_per_day"] = 1
    post, clock = FakePost(), Clock()
    m = manager(cfg, tmp_path, post, clock)
    m.handle(record("WARNING", "A"))
    m.handle(record("WARNING", "B"))                  # over the limit: «too many» message
    clock.advance(24 * 60)
    m.handle(record("WARNING", "C"))
    assert "[WARNING]" in post.calls[-1]["json"]["text"] and "C" in post.calls[-1]["json"]["text"]


def test_sending_error_never_blocks_and_is_retried_later(cfg: dict, tmp_path: Path) -> None:
    post = FakePost(ConnectionError("x"), ConnectionError("x"), FakeResponse())
    m = manager(cfg, tmp_path, post)
    m.handle(record("CRITICAL", "C"))                 # fails twice: no exception
    m.handle(record("CRITICAL", "C"))                 # not marked as sent: tries again
    assert len(post.calls) == 3


def test_missing_keys_do_not_raise_and_are_logged(cfg: dict, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ALERT_BOT_TOKEN")
    syslog.setup_logging(cfg, tmp_path)
    post = FakePost()
    manager(cfg, tmp_path, post).handle(record("CRITICAL", "C"))
    logging.shutdown()
    assert post.calls == [] and "keys missing" in (tmp_path / "logs" / "system.log").read_text(encoding="utf-8")


# ----------------------------------------------------------------------------- install and events
def test_install_connects_events_to_alerts_and_log(cfg: dict, tmp_path: Path) -> None:
    post = FakePost()
    alerts.install(cfg, tmp_path, post=post, clock=Clock())
    events.emit("INFO", "I", "nothing")
    events.emit("WARNING", "W", f"token {TOKEN} seen")
    assert len(post.calls) == 1 and TOKEN not in post.calls[0]["json"]["text"]
    log = (tmp_path / "logs" / "system.log")
    for handler in logging.getLogger(syslog.LOGGER_NAME).handlers:
        handler.flush()
    content = log.read_text(encoding="utf-8")
    assert "W token" in content and "nothing" in content and TOKEN not in content


def test_alert_failure_inside_the_handler_does_not_stop_emit(cfg: dict, tmp_path: Path) -> None:
    alerts.install(cfg, tmp_path, post=FakePost(RuntimeError("boom"), RuntimeError("boom")), clock=Clock())
    record_written = events.emit("CRITICAL", "C", "still logged")
    assert record_written["code"] == "C"


# ----------------------------------------------------------------------------- system log
def test_log_filter_removes_secrets_and_url_credentials(cfg: dict, tmp_path: Path) -> None:
    log = syslog.setup_logging(cfg, tmp_path)
    log.info("key %s and https://user:pw123@host.example/x and /bot123456:ABC-def/send", TOKEN)
    try:
        raise RuntimeError(f"failed at {TOKEN}")
    except RuntimeError:
        log.exception("with traceback")
    for handler in log.handlers:
        handler.flush()
    content = (tmp_path / "logs" / "system.log").read_text(encoding="utf-8")
    assert TOKEN not in content and "pw123" not in content and "ABC-def" not in content
    assert "***" in content and "with traceback" in content


def test_log_setup_is_idempotent_and_keeps_configured_days(cfg: dict, tmp_path: Path) -> None:
    cfg["settings"]["alerts"]["log_days"] = 7
    syslog.setup_logging(cfg, tmp_path)
    logger = syslog.setup_logging(cfg, tmp_path)
    handlers = [h for h in logger.handlers if hasattr(h, "_tsystem_file")]
    assert len(handlers) == 1 and handlers[0].backupCount == 7


@pytest.mark.parametrize("bad", ["", "/", "."])
def test_log_refuses_an_empty_or_root_folder(cfg: dict, bad: str) -> None:
    with pytest.raises(ValueError):
        syslog.setup_logging(cfg, Path(bad))


def test_url_credentials_are_scrubbed_even_if_not_in_the_environment() -> None:
    assert "secret" not in events.scrub_text("see https://me:secret@example.org/a")
    assert "999:XYZ" not in events.scrub_text("POST https://api.example/bot999:XYZ/sendMessage")


# ----------------------------------------------------------------------------- daily summary
def write_day_events(root: Path) -> None:
    emit = events.emit
    emit("INFO", "EVE_10_ORDERS", "2 orders queued, 1 discarded",
         {"queued": [{"client_order_id": "a", "outcome": "accepted"}, {"client_order_id": "b", "outcome": "accepted"}],
          "discarded": [{"ticker": "U1", "side": "buy", "reason": "order below the minimum value"}]})
    emit("INFO", "MOR_02_EXECUTIONS", "2 entries confirmed")
    emit("INFO", "MOR_03_STOPS", "3 stops placed")
    emit("WARNING", "MOR_04_RECONCILE", "reconciliation warning")
    emit("WARNING", "DATA_SLOW", "provider slow")
    emit("WARNING", "DATA_SLOW", "provider slow again")


def test_daily_summary_has_all_the_fields(cfg: dict, tmp_path: Path) -> None:
    (tmp_path / "logs").mkdir(exist_ok=True)
    (tmp_path / "logs" / "last_run.json").write_text(json.dumps({"outcome": "done"}), encoding="utf-8")
    write_day_events(tmp_path)
    s = alerts.daily_summary(cfg, tmp_path, datetime.now(timezone.utc), daily_change_pct=-1.256)
    assert s["status"] == "ok" and s["orders_queued"] == 2 and s["orders_filled"] == 2 and s["stops_placed"] == 3
    assert s["orders_discarded"] == ["U1 buy: order below the minimum value"]
    assert s["reconciliation"] == "reconciliation warning" and s["problems"] == {"MOR_04_RECONCILE": 1, "DATA_SLOW": 2}
    text = alerts.format_summary(s, cfg)
    assert "-1.26%" in text and "Orders queued: 2, filled: 2, stops placed: 3" in text and "DATA_SLOW x2" in text
    assert "$" not in text


def test_summary_does_not_invent_what_is_missing(cfg: dict, tmp_path: Path) -> None:
    s = alerts.daily_summary(cfg, tmp_path, datetime.now(timezone.utc))
    assert s["orders_queued"] is None and s["orders_filled"] is None and s["daily_change_pct"] is None
    text = alerts.format_summary(s, cfg)
    assert "n/a" in text and "Warnings: none" in text


def test_summary_status_blocked_and_paused(cfg: dict, tmp_path: Path) -> None:
    (tmp_path / "logs").mkdir(exist_ok=True)
    (tmp_path / "logs" / "last_run.json").write_text(json.dumps({"outcome": "blocked"}), encoding="utf-8")
    assert alerts.daily_summary(cfg, tmp_path, datetime.now(timezone.utc))["status"] == "blocked"
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "PAUSE").write_text(json.dumps({"reason": "test reason here"}), encoding="utf-8")
    assert alerts.daily_summary(cfg, tmp_path, datetime.now(timezone.utc))["status"] == "paused"


def test_summary_is_sent_once_per_day(cfg: dict, tmp_path: Path) -> None:
    post = FakePost()
    m = manager(cfg, tmp_path, post)
    assert m.send_daily_summary(0.5).sent
    assert not m.send_daily_summary(0.5).sent and len(post.calls) == 1
    assert m.send_daily_summary(0.5, force=True).sent and len(post.calls) == 2
    assert "daily summary" in post.calls[0]["json"]["text"]
