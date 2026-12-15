"""Alerts (prompt 15.3): short messages to a messaging service, with limits against noise.

What is sent: WARNING and CRITICAL events (INFO only in the daily summary). Rules:
- the same warning (same code) is sent at most once every alerts.dedupe_minutes; a CRITICAL at most once every
  alerts.critical_repeat_minutes;
- at most alerts.max_per_day messages per day; after that ONE message «too many alerts: check the logs»;
- a sending error NEVER stops the system: it is written in logs/system.log and the program goes on;
- the text carries severity, system name, code, description and suggested action. It never carries keys, tokens,
  chat identifiers or full account amounts (only percent changes): the text passes through the same
  safety filter as the log, and money amounts are hidden.
The address, the field names and the limits of the service live in config/settings.yaml (section alerts): the code
does not depend on a specific service. The memory of the limits is in state/alerts_state.json, because every
cycle is a separate program.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time as time_module
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tsystem.monitoring import events, logger as syslog

PLACEHOLDERS = ("PUT_YOUR_KEY_HERE", "INSERISCI_QUI")
TOO_MANY_TEXT = "too many alerts today: check the logs (logs/events.jsonl)"
_MONEY = re.compile(r"[$€£]\s?\d[\d.,]*|\b\d[\d.,]*\s?(?:USD|EUR|GBP)\b")
SUGGESTED_ACTIONS: tuple[tuple[str, str], ...] = (
    ("RUNNER_STALE_LOCK", "check that no cycle is running, then scripts/clear_lock.py"),
    ("STATE_UNREADABLE", "do not trade: restore state/state.json from the copy and run scripts/reconcile.py"),
    ("EVE_03_RECONCILE", "run scripts/reconcile.py and read the explanation"),
    ("MOR_04_RECONCILE", "run scripts/reconcile.py and read the explanation"),
    ("MOR_03_STOPS", "a position may be without stop: run scripts/tick.py"),
    ("PAUSE", "read state/PAUSE; resume only with scripts/resume.py"),
    ("CYCLE_MISSING", "run the cycle by hand (scripts/run_evening.py or run_morning.py) and check the scheduler"),
    ("HEALTH_", "run scripts/health_check.py and read the problem"),
    ("TICK_", "run scripts/tick.py and read the log"),
)
DEFAULT_ACTION = "read logs/events.jsonl"


@dataclass(frozen=True)
class SendOutcome:
    sent: bool
    detail: str


Post = Callable[..., Any]


def _alerts_cfg(cfg: dict[str, Any]) -> dict[str, Any]:
    return cfg["settings"]["alerts"]


def _clean(text: str) -> str:
    """Safety filter of the text: secrets, credentials in addresses, money amounts."""
    return _MONEY.sub("[amount hidden]", str(events.redact(text)))


def suggested_action(code: str) -> str:
    for prefix, action in SUGGESTED_ACTIONS:
        if code.startswith(prefix) or code.endswith(prefix):
            return action
    return DEFAULT_ACTION


def format_alert(cfg: dict[str, Any], record: dict[str, Any]) -> str:
    """Short text: severity, system, code, description (max 300 characters), suggested action."""
    a = _alerts_cfg(cfg)
    code = str(record.get("code", "?"))
    description = _clean(str(record.get("message", "")))[:300]
    return _clean(f"[{record.get('level', 'WARNING')}] {a['system_name']}\nCode: {code}\n{description}\n"
                  f"Action: {suggested_action(code)}")


def _credentials(cfg: dict[str, Any], root: Path) -> tuple[str, str] | None:
    """Token and chat from the environment variables (python-dotenv loads .env without showing it)."""
    a = _alerts_cfg(cfg)
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(root) / ".env", override=False)
    except ImportError:
        pass
    token, chat = os.environ.get(a["token_variable"], ""), os.environ.get(a["chat_variable"], "")
    if not token or not chat or any(p in (token, chat) for p in PLACEHOLDERS):
        return None
    return token, chat


def send_alert(level: str, text: str, cfg: dict[str, Any], root: Path, post: Post | None = None,
               sleep: Callable[[float], None] | None = None) -> SendOutcome:
    """Sends ONE message with timeout and ONE retry. Never raises, never writes the token anywhere."""
    a = _alerts_cfg(cfg)
    credentials = _credentials(cfg, root)
    if credentials is None:
        return SendOutcome(False, "keys missing or still to be filled in the .env file")
    token, chat = credentials
    post = post or _requests_post
    sleep = sleep or time_module.sleep
    body = {a["chat_field"]: chat, a["text_field"]: _clean(text)[:int(a["max_text_length"])]}
    url = str(a["service_url"]).format(token=token)
    detail = "not sent"
    for attempt in (1, 2):
        retry = False
        try:
            response = post(url, json=body, timeout=int(a["timeout_seconds"]))
            status = int(response.status_code)
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            if status == 200 and isinstance(payload, dict) and payload.get("ok") is True:
                return SendOutcome(True, f"sent (attempt {attempt})")
            detail = f"service answered HTTP {status}"
            retry = status == 429 or status >= 500
        except Exception as exc:  # noqa: BLE001 - network or library error: the program goes on
            detail = f"sending failed ({type(exc).__name__})"
            retry = True
        if not retry or attempt == 2:
            break
        sleep(float(a["retry_pause_seconds"]))
    return SendOutcome(False, str(events.redact(detail)))


def _requests_post(url: str, **kwargs: Any) -> Any:
    import requests
    return requests.post(url, **kwargs)


class AlertManager:
    """Event handler with the limits. The clock, the sending and the pause are injected for the tests."""

    def __init__(self, cfg: dict[str, Any], root: Path, post: Post | None = None,
                 clock: Callable[[], datetime] | None = None, sleep: Callable[[float], None] | None = None) -> None:
        self.cfg, self.root = cfg, Path(root)
        self.post, self.sleep = post, sleep
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.state_path = self.root / "state" / "alerts_state.json"
        self._busy = False

    # -- memory of the limits
    def _load(self, today: str) -> dict[str, Any]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError
        except (OSError, ValueError):
            data = {}
        if data.get("day") != today:
            data = {"day": today, "count": 0, "limit_notified": False, "last_sent": data.get("last_sent", {}),
                    "summary_sent": data.get("summary_sent")}
        data.setdefault("last_sent", {})
        return data

    def _save(self, data: dict[str, Any]) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _today(self, now: datetime) -> str:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(str(self.cfg["settings"]["execution"]["market_timezone"]))
        return now.astimezone(zone).date().isoformat()

    def _log(self, level: int, text: str) -> None:
        logging.getLogger(syslog.LOGGER_NAME).log(level, "%s", text)

    # -- the handler
    def handle(self, record: dict[str, Any]) -> None:
        level = str(record.get("level", "INFO"))
        a = _alerts_cfg(self.cfg)
        if level not in ("WARNING", "CRITICAL") or not a["enabled"] or self._busy:
            return
        self._busy = True
        try:
            self._handle(record, level, a)
        except Exception as exc:  # noqa: BLE001 - alerts never stop the system
            self._log(logging.WARNING, f"alerts: unexpected error ({type(exc).__name__})")
        finally:
            self._busy = False

    def _handle(self, record: dict[str, Any], level: str, a: dict[str, Any]) -> None:
        now = self.clock()
        data = self._load(self._today(now))
        code = str(record.get("code", "?"))
        window = timedelta(minutes=int(a["critical_repeat_minutes" if level == "CRITICAL" else "dedupe_minutes"]))
        last = data["last_sent"].get(code)
        if last:
            try:
                if now - datetime.fromisoformat(last) < window:
                    return                                  # same alert too soon: not repeated
            except ValueError:
                pass
        if data["count"] >= int(a["max_per_day"]):
            if not data["limit_notified"]:
                outcome = send_alert("WARNING", f"[WARNING] {a['system_name']}\n{TOO_MANY_TEXT}", self.cfg, self.root,
                                     self.post, self.sleep)
                data["limit_notified"] = True               # one try only: no loop of «too many» messages
                self._save(data)
                if not outcome.sent:
                    self._log(logging.WARNING, f"alerts: {outcome.detail}")
            return
        if _credentials(self.cfg, self.root) is None:
            self._log(logging.INFO, f"alerts: not sent ({code}): keys missing")
            return
        outcome = send_alert(level, format_alert(self.cfg, record), self.cfg, self.root, self.post, self.sleep)
        if outcome.sent:
            data["last_sent"][code] = now.isoformat()
            data["count"] += 1
            self._save(data)
        else:
            self._log(logging.WARNING, f"alerts: {code} not sent: {outcome.detail}")

    # -- daily summary
    def send_daily_summary(self, daily_change_pct: float | None = None, force: bool = False) -> SendOutcome:
        now = self.clock()
        today = self._today(now)
        data = self._load(today)
        if data.get("summary_sent") == today and not force:
            return SendOutcome(False, "the summary of today was already sent")
        text = format_summary(daily_summary(self.cfg, self.root, now, daily_change_pct), self.cfg)
        outcome = send_alert("INFO", text, self.cfg, self.root, self.post, self.sleep)
        if outcome.sent:
            data["summary_sent"] = today
            self._save(data)
        else:
            self._log(logging.WARNING, f"alerts: summary not sent: {outcome.detail}")
        return outcome


def install(cfg: dict[str, Any], root: Path, post: Post | None = None,
            clock: Callable[[], datetime] | None = None, send_alerts: bool = True) -> AlertManager:
    """Starts the system log and registers the log handler and the alerts handler. Call it once at program start.
    With send_alerts=False (dry-run) the log is active but no message is sent."""
    events.configure(root)
    syslog.setup_logging(cfg, root)
    events.register_handler(syslog.log_event)
    manager = AlertManager(cfg, root, post=post, clock=clock)
    if send_alerts:
        events.register_handler(manager.handle)
    return manager


# ----------------------------------------------------------------------------- daily summary
def _day_events(root: Path, day: str, zone: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        lines = (Path(root) / "logs" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            rec = json.loads(line)
            when = datetime.fromisoformat(rec["time_utc"]).astimezone(zone).date().isoformat()
        except (ValueError, KeyError, TypeError):
            continue
        if when == day:
            out.append(rec)
    return out


def _last(items: list[dict[str, Any]], code: str) -> dict[str, Any] | None:
    found = [e for e in items if e.get("code") == code]
    return found[-1] if found else None


def _number_in(record: dict[str, Any] | None, pattern: str) -> int | None:
    match = re.search(pattern, str((record or {}).get("message", "")))
    return int(match.group(1)) if match else None


def daily_summary(cfg: dict[str, Any], root: Path, now: datetime | None = None,
                  daily_change_pct: float | None = None) -> dict[str, Any]:
    """The facts of the day, read from the event log and from the files of the system (nothing is invented:
    what is not found is None). The change of the day is given by the caller (it needs the broker)."""
    from zoneinfo import ZoneInfo
    from tsystem.risk import killswitch
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    zone = ZoneInfo(str(cfg["settings"]["execution"]["market_timezone"]))
    day = now.astimezone(zone).date().isoformat()
    items = _day_events(root, day, zone)
    orders = _last(items, "EVE_10_ORDERS")
    queued_list = ((orders or {}).get("details") or {}).get("queued")
    discarded = ((orders or {}).get("details") or {}).get("discarded") or []
    try:
        last_run = json.loads((root / "logs" / "last_run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last_run = {}
    status = "ok"
    if last_run.get("outcome") == "blocked":
        status = "blocked"
    if killswitch.is_paused(root):
        status = "paused"
    problems: dict[str, int] = {}
    for e in items:
        if e.get("level") in ("WARNING", "CRITICAL"):
            problems[e["code"]] = problems.get(e["code"], 0) + 1
    reconcile = _last(items, "MOR_04_RECONCILE") or _last(items, "EVE_03_RECONCILE")
    return {"date": day, "status": status,
            "orders_queued": len(queued_list) if isinstance(queued_list, list) else None,
            "orders_filled": _number_in(_last(items, "MOR_02_EXECUTIONS"), r"(\d+) entries confirmed"),
            "orders_discarded": [f"{d.get('ticker', '?')} {d.get('side', '')}: {d.get('reason', '')}".strip()
                                 for d in discarded if isinstance(d, dict)],
            "stops_placed": _number_in(_last(items, "MOR_03_STOPS"), r"(\d+) stops placed"),
            "daily_change_pct": daily_change_pct,
            "reconciliation": str(reconcile["message"]) if reconcile else None,
            "problems": problems}


def format_summary(summary: dict[str, Any], cfg: dict[str, Any]) -> str:
    """Daily summary as short text (no account amount: only the percent change)."""
    def show(value: Any) -> str:
        return "n/a" if value is None else str(value)

    change = summary["daily_change_pct"]
    lines = [f"[INFO] {_alerts_cfg(cfg)['system_name']} - daily summary {summary['date']}",
             f"Status: {summary['status']}",
             f"Orders queued: {show(summary['orders_queued'])}, filled: {show(summary['orders_filled'])}, "
             f"stops placed: {show(summary['stops_placed'])}",
             f"Change of the day: {'n/a' if change is None else f'{change:+.2f}%'}",
             f"Reconciliation: {show(summary['reconciliation'])}"]
    if summary["orders_discarded"]:
        lines.append("Discarded: " + "; ".join(summary["orders_discarded"][:5]))
    if summary["problems"]:
        lines.append("Warnings: " + ", ".join(f"{c} x{n}" for c, n in sorted(summary["problems"].items())))
    else:
        lines.append("Warnings: none")
    return _clean("\n".join(lines))
