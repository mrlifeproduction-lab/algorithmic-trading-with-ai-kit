"""Read-only view of the system for the web interface.

Everything here only READS files of the kit and returns plain dictionaries ready for JSON.
Missing files give empty answers (the page then says «no data yet»), never an error.
The values of the .env file are never returned: only «present», «missing» or «to fill in».
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tsystem.config.config import ConfigError, load_config, validate_config
from tsystem.execution.state import QUEUED_STATES
from tsystem.learning import change_log
from tsystem.monitoring import journal as jr
from tsystem.monitoring import snapshots as sn
from tsystem.monitoring.dashboard import read_events, recent_problems
from tsystem.risk import killswitch

ENV_KEYS = ("BROKER_API_KEY", "BROKER_API_SECRET", "BROKER_PAPER", "ALERT_BOT_TOKEN", "ALERT_CHAT_ID")
PLACEHOLDERS = ("PUT_YOUR_KEY_HERE", "INSERISCI_QUI")
REPORT_SUFFIXES = (".html", ".md")
SERIES_MAX = 600
TRADES_MAX = 30
EVENTS_MAX = 40
EVENT_DAYS = 7
REPORT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def clean(value: Any) -> Any:
    """Makes a value safe for JSON: NaN and infinity become None."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return clean(value.item())
        except (ValueError, AttributeError):
            return str(value)
    return value


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def load_checked_config(root: Path) -> dict[str, Any]:
    """Loads and validates the configuration. Raises ConfigError with a clear message."""
    cfg = load_config(root)
    validate_config(cfg)
    return cfg


def env_presence(root: Path) -> dict[str, str]:
    """For each key of .env: «present», «missing» or «to fill in». The VALUES are never returned.

    If the .env file does not exist the answer is «no .env file» for every key.
    """
    path = Path(root) / ".env"
    if not path.exists():
        return {key: "no .env file" for key in ENV_KEYS}
    from dotenv import dotenv_values

    values = dotenv_values(path)
    out: dict[str, str] = {}
    for key in ENV_KEYS:
        raw = values.get(key)
        if raw is None or str(raw).strip() == "":
            out[key] = "missing"
        elif str(raw).strip() in PLACEHOLDERS:
            out[key] = "to fill in"
        else:
            out[key] = "present"
    return out


def _series(root: Path) -> list[dict[str, Any]]:
    snaps = sn.read_snapshots(root)
    if snaps.empty:
        return []
    tail = snaps.tail(SERIES_MAX)
    return [{"date": r["date"], "equity": r["equity"], "cash": r["cash"], "drawdown_pct": r["drawdown_pct"],
             "positions_count": r["positions_count"], "status": r["status"]}
            for r in tail.to_dict("records")]


def _trades(root: Path) -> list[dict[str, Any]]:
    journal = jr.read_journal(root)
    if journal.empty:
        return []
    tail = journal.tail(TRADES_MAX).iloc[::-1]
    return clean(tail.astype(object).where(tail.notna(), None).to_dict("records"))


def _positions(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"component": p.get("component"), "ticker": p.get("ticker"), "shares": p.get("shares"),
             "entry_price": p.get("entry_price"), "entry_date": p.get("entry_date"),
             "stop_price": p.get("stop_price"), "status": p.get("status")}
            for p in (state.get("positions") or [])]


def _strategies(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    strat = cfg.get("strategies") or {}
    core = strat.get("core") or {}
    rows = [{"component": "core", "type": "engine / safe asset", "state": core.get("state", "—"), "enabled": None}]
    for s in strat.get("sleeves") or []:
        rows.append({"component": s.get("id"), "type": s.get("type"), "state": s.get("state"),
                     "enabled": s.get("enabled")})
    return rows


def list_reports(root: Path) -> list[dict[str, Any]]:
    """Reports that can be opened from the browser: the .html and .md files of reports/, newest first."""
    folder = Path(root) / "reports"
    if not folder.exists():
        return []
    out = []
    for p in folder.iterdir():
        if p.is_file() and p.suffix.lower() in REPORT_SUFFIXES and REPORT_NAME.match(p.name):
            st = p.stat()
            out.append({"name": p.name, "size": st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds")})
    return sorted(out, key=lambda r: r["modified"], reverse=True)


def report_path(root: Path, name: str) -> Path | None:
    """Path of a report to serve, or None. Only plain file names directly inside reports/ are accepted."""
    if not REPORT_NAME.match(name or "") or Path(name).suffix.lower() not in REPORT_SUFFIXES:
        return None
    path = Path(root) / "reports" / name
    return path if path.is_file() else None


def overview(root: Path, now: datetime | None = None) -> dict[str, Any]:
    """Everything the Overview page shows, in one dictionary."""
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    out: dict[str, Any] = {"generated_utc": now.isoformat(timespec="seconds")}
    try:
        cfg = load_checked_config(root)
        out["config_error"] = None
    except ConfigError as exc:
        out["config_error"] = str(exc)
        cfg = None
    except Exception as exc:  # noqa: BLE001 - the page must still open and show the problem
        out["config_error"] = f"{type(exc).__name__}: {exc}"
        cfg = None

    out["currency"] = ((cfg or {}).get("settings") or {}).get("account", {}).get("currency", "USD")
    from tsystem.execution.trading_mode import read_mode
    out["mode"] = read_mode(root) if ((cfg or {}).get("settings") or {}).get("project", {}).get("mode") == "paper" else "unknown"
    pause = killswitch.read_pause(root)
    out["pause"] = clean(pause) if pause else None
    drift, drift_detail = change_log.drift_status(root)
    out["change_control"] = {"status": drift, "detail": drift_detail}
    out["env"] = env_presence(root)

    state: dict[str, Any] = {}
    if cfg:
        state = read_json(root / cfg["settings"]["execution"]["state_path"]) or {}
    queued = [o for o in (state.get("pending_orders") or []) if o.get("state") in QUEUED_STATES]
    out["state"] = {"last_evening_run": state.get("last_evening_run"),
                    "last_morning_check": state.get("last_morning_check"),
                    "queued_orders": len(queued), "max_equity": state.get("max_equity"),
                    "suspended": state.get("suspended_components") or []}
    out["positions"] = _positions(state)
    out["series"] = _series(root)
    out["trades"] = _trades(root)
    events = read_events(root)
    out["events"] = clean([{"time_utc": e.get("time_utc") or e.get("ts_utc"), "level": e.get("level"),
                            "code": e.get("code"), "message": e.get("message")}
                           for e in recent_problems(events, now, EVENT_DAYS)[:EVENTS_MAX]])
    out["strategies"] = _strategies(cfg) if cfg else []
    out["risk"] = clean((cfg or {}).get("risk") or {})
    out["reports"] = list_reports(root)
    return out


def _registry_view(root: Path) -> dict[str, dict[str, Any]]:
    """The custom sleeves written in config/strategies.yaml: {folder id: state, enabled, fingerprint}. Never raises."""
    try:
        from tsystem.config.config import load_config
        sleeves = (load_config(root).get("strategies") or {}).get("sleeves") or []
    except Exception:  # noqa: BLE001 - a broken configuration is shown on the Overview page, not here
        return {}
    out = {}
    for s in sleeves:
        kind = str(s.get("type", ""))
        if kind.startswith("custom:"):
            out[kind[len("custom:"):]] = {"sleeve": s.get("id"), "state": s.get("state"), "enabled": bool(s.get("enabled")),
                                          "fingerprint": s.get("code_fingerprint")}
    return out


def indicators(root: Path) -> dict[str, Any]:
    """The indicators a strategy can use: the ones built into the kit and the ones of the indicators/ folder.

    Reading the folder runs the loader checks (card, code read without running it, look-ahead test on SYNTHETIC prices).
    """
    from tsystem.signals.catalog import builtin_indicators
    from tsystem.strategies.custom_indicators import load_indicator_catalog, usage

    used = usage(Path(root))
    custom = []
    for p in load_indicator_catalog(Path(root)):
        item = p.summary()
        item["used_by"] = used.get(p.id, [])
        custom.append(item)
    builtin = builtin_indicators()
    return {"folder": "indicators", "builtin": builtin, "custom": custom,
            "count": len(builtin) + len(custom), "custom_loadable": sum(1 for i in custom if i["loadable"])}


def strategies(root: Path) -> dict[str, Any]:
    """The strategies found in the strategies/ folder, with the result of the loader checks (see strategy_format.md).

    Reading the folder runs the checks, and for a strategy that passes them also its code on SYNTHETIC prices.
    """
    from tsystem.strategies import trial
    from tsystem.strategies.plugins import load_catalog

    registry = _registry_view(Path(root))
    items = []
    for p in load_catalog(Path(root)):
        item = p.summary()
        item["registry"] = registry.get(p.id)
        if item["registry"] is not None:
            item["registry"]["in_sync"] = bool(p.fingerprint) and item["registry"].pop("fingerprint") == p.fingerprint
        record = trial.funnel_record(Path(root), p.id) if item["registry"] is not None else None
        item["funnel"] = ({"outcome": str(record.get("outcome", "")), "admitted": trial.funnel_admitted(Path(root), p.id),
                           "date": str(record.get("date", ""))} if record else None)
        chart = f"strategy_{p.id}_chart.html"
        item["chart"] = chart if (Path(root) / "reports" / chart).is_file() else None
        items.append(item)
    return {"folder": "strategies", "count": len(items), "loadable": sum(1 for i in items if i["loadable"]),
            "items": items}
