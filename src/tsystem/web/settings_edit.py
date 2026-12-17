"""Editing of a SHORT list of settings from the browser, without losing the comments of the YAML files.

What can be edited (and nothing else):
- a few operating values of config/settings.yaml (capital, costs, split of the account, cash buffer, alerts on/off);
- the numeric limits of config/risk.yaml. «leverage_allowed» is NOT editable: the basic system has no leverage.

Change control (rule 9): config/settings.yaml is watched by the drift detector. Once a reference fingerprint is
recorded, editing it by hand makes the system report «drift» and the evening cycle allows only exits. So from that moment
the settings are READ ONLY here and every change goes through the change log (docs/change_log.md). Before the first
fingerprint is recorded (the setup phase) they can be edited. config/risk.yaml is not watched by the detector.

Safety: every edit is validated with the same validator the system uses, on a temporary copy, BEFORE any file is
touched; the previous files are copied to backups/web/<time>/; the write is atomic; every edit is logged.
Strategy parameters, dates and windows are never editable here.
"""
from __future__ import annotations

import csv
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tsystem.config.config import ConfigError, load_config, validate_config
from tsystem.learning import change_log
from tsystem.web.commands import ACTIONS_LOG

BACKUP_DIR = Path("backups") / "web"


class SettingsError(ValueError):
    """The change is not allowed or not valid. The message is shown to the user."""


@dataclass(frozen=True)
class Field:
    key: str            # «section.name» for settings.yaml, «risk.name» for risk.yaml
    file: str           # «settings» or «risk»
    section: str | None
    name: str
    label: str
    help: str
    kind: str           # «number», «int» or «bool»
    low: float = 0.0
    high: float = 0.0
    step: float = 1.0
    group: str = ""


FIELDS: tuple[Field, ...] = (
    Field("account.starting_capital", "settings", "account", "starting_capital", "Starting capital",
          "Simulated money at the start, in the account currency.", "number", 1000, 1_000_000_000, 1000, "Account"),
    Field("allocation.core_pct", "settings", "allocation", "core_pct", "Share for the core (%)",
          "Core and sleeves must add up to 100.", "int", 0, 100, 1, "Account"),
    Field("allocation.sleeves_pct", "settings", "allocation", "sleeves_pct", "Share for the sleeves (%)",
          "Core and sleeves must add up to 100.", "int", 0, 100, 1, "Account"),
    Field("allocation.max_sleeves", "settings", "allocation", "max_sleeves", "Maximum active sleeves",
          "How many satellite strategies can be on at the same time.", "int", 0, 10, 1, "Account"),
    Field("costs.cost_per_side_pct", "settings", "costs", "cost_per_side_pct", "Cost per side (%)",
          "Commission plus slippage of each purchase or sale, in %.", "number", 0, 2, 0.01, "Costs"),
    Field("execution.cash_buffer_pct", "settings", "execution", "cash_buffer_pct", "Cash buffer (%)",
          "Share of the account left free for the gap between last close and next open.", "number", 0, 20, 0.5, "Costs"),
    Field("alerts.enabled", "settings", "alerts", "enabled", "Send alerts",
          "With the messaging keys missing nothing is sent: the event stays in the log.", "bool", 0, 0, 1, "Alerts"),
    Field("risk.max_order_pct", "risk", None, "max_order_pct", "Largest single order (% of account)",
          "No order may be larger than this share of the account.", "number", 1, 100, 1, "Risk limits"),
    Field("risk.max_total_exposure_pct", "risk", None, "max_total_exposure_pct", "Total exposure (%)",
          "Maximum total invested share of the account.", "number", 1, 100, 1, "Risk limits"),
    Field("risk.max_ticker_pct", "risk", None, "max_ticker_pct", "Largest share in one ticker (%)",
          "Core and sleeves summed.", "number", 1, 100, 1, "Risk limits"),
    Field("risk.max_risk_per_trade_pct", "risk", None, "max_risk_per_trade_pct", "Maximum loss per trade (%)",
          "Loss up to the stop, in % of the account.", "number", 0.01, 10, 0.05, "Risk limits"),
    Field("risk.soft_daily_loss_pct", "risk", None, "soft_daily_loss_pct", "Daily loss: no new sleeves (%)",
          "Above this daily loss no new sleeve is opened.", "number", 0.1, 50, 0.5, "Risk limits"),
    Field("risk.pause_daily_loss_pct", "risk", None, "pause_daily_loss_pct", "Daily loss: pause (%)",
          "Above this daily loss the pause file is created.", "number", 0.1, 50, 0.5, "Risk limits"),
    Field("risk.pause_drawdown_pct", "risk", None, "pause_drawdown_pct", "Drawdown: pause (%)",
          "Drop from the account peak beyond which the pause triggers.", "number", 1, 90, 1, "Risk limits"),
)
BY_KEY = {f.key: f for f in FIELDS}


# ---------------------------------------------------------------- text editing that keeps the comments

def _literal(field: Field, value: Any) -> str:
    if field.kind == "bool":
        return "true" if value else "false"
    if field.kind == "int":
        return str(int(value))
    number = float(value)
    return str(int(number)) if number == int(number) and abs(number) < 1e15 else repr(number)


_VALUE_LINE = r"^(?P<indent>[ \t]*){key}:[ \t]*(?P<value>[^#\n]*?)(?P<gap>[ \t]*)(?P<comment>#.*)?(?P<eol>\r?\n?)$"


def replace_scalar(text: str, section: str | None, name: str, literal: str) -> str:
    """Replaces the value of «name» (inside «section», or at the top level) and keeps the comment on its line."""
    lines = text.splitlines(keepends=True)
    start, end = 0, len(lines)
    if section is not None:
        head = re.compile(rf"^{re.escape(section)}:[ \t]*(#.*)?\r?\n?$")
        found = next((i for i, ln in enumerate(lines) if head.match(ln)), None)
        if found is None:
            raise SettingsError(f"The section «{section}» was not found in the file.")
        start = found + 1
        end = next((i for i in range(start, len(lines))
                    if lines[i].strip() and not lines[i].startswith((" ", "\t", "#"))), len(lines))
    pattern = re.compile(_VALUE_LINE.format(key=re.escape(name)))
    for i in range(start, end):
        m = pattern.match(lines[i])
        if not m or (section is None and m.group("indent")) or (section is not None and not m.group("indent")):
            continue
        old_field = m.group("value") + m.group("gap")
        comment = m.group("comment")
        pad = " " * max(1, len(old_field) - len(literal)) if comment else ""
        lines[i] = f"{m.group('indent')}{name}: {literal}{pad}{comment or ''}{m.group('eol')}"
        return "".join(lines)
    raise SettingsError(f"The value «{name}» was not found in the file, so it cannot be edited here.")


# ---------------------------------------------------------------- what can be edited right now

def settings_lock(root: Path) -> tuple[bool, str]:
    """(locked, reason). The settings file is locked once change control has a reference fingerprint."""
    status, detail = change_log.drift_status(root)
    if status == "no_baseline":
        return False, ("No reference fingerprint is recorded yet, so the settings can still be edited. "
                       "Once you record it, changes go through the change log.")
    if status == "ok":
        return True, ("Change control is active: config/settings.yaml is read only here. A change goes through the "
                      "change log (docs/change_log.md) with a criterion written in advance.")
    return True, f"Settings locked: {detail}"


def _risk_rel(cfg: dict[str, Any]) -> str:
    return str(((cfg.get("settings") or {}).get("risk") or {}).get("config_file", "config/risk.yaml"))


def _current(cfg: dict[str, Any], field: Field) -> Any:
    block = cfg["risk"] if field.file == "risk" else cfg["settings"].get(field.section) or {}
    return block.get(field.name)


def describe(root: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    locked, reason = settings_lock(Path(root))
    fields = []
    for f in FIELDS:
        read_only = locked and f.file == "settings"
        fields.append({"key": f.key, "label": f.label, "help": f.help, "kind": f.kind, "min": f.low, "max": f.high,
                       "step": f.step, "group": f.group, "file": f.file, "value": _current(cfg, f),
                       "editable": not read_only})
    return {"locked": locked, "lock_reason": reason, "fields": fields,
            "note": "Dates, windows and strategy parameters are not editable here by design."}


# ---------------------------------------------------------------- applying a change

def _coerce(field: Field, raw: Any) -> Any:
    if field.kind == "bool":
        if isinstance(raw, bool):
            return raw
        raise SettingsError(f"«{field.label}» must be on or off.")
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise SettingsError(f"«{field.label}» must be a number.")
    try:
        number = float(str(raw).strip().replace(",", "."))
    except ValueError as exc:
        raise SettingsError(f"«{field.label}» must be a number.") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise SettingsError(f"«{field.label}» must be a finite number.")
    if field.kind == "int":
        if number != int(number):
            raise SettingsError(f"«{field.label}» must be a whole number.")
        number = int(number)
    if not field.low <= number <= field.high:
        raise SettingsError(f"«{field.label}» must be between {field.low:g} and {field.high:g}.")
    return int(number) if number == int(number) else number


def _log_action(root: Path, detail: str) -> None:
    path = Path(root) / "logs" / ACTIONS_LOG
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists() or path.stat().st_size == 0
        with path.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            if new:
                writer.writerow(["time_utc", "kind", "name", "result", "detail"])
            writer.writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"), "settings", "edit", "ok", detail])
    except OSError:
        pass


def _atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def apply_changes(root: Path, changes: dict[str, Any]) -> list[dict[str, Any]]:
    """Validates and writes the changes. Returns [{key, label, old, new}]. Raises SettingsError."""
    root = Path(root)
    if not isinstance(changes, dict) or not changes:
        raise SettingsError("There is nothing to change.")
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        raise SettingsError(f"The current configuration is not valid, fix it first: {exc}") from exc

    locked, reason = settings_lock(root)
    parsed: dict[str, Any] = {}
    for key, raw in changes.items():
        field = BY_KEY.get(key)
        if field is None:
            raise SettingsError(f"«{key}» cannot be edited here.")
        if locked and field.file == "settings":
            raise SettingsError(reason)
        parsed[key] = _coerce(field, raw)

    # The split of the account is checked as a pair, using the current value for the one not sent.
    if "allocation.core_pct" in parsed or "allocation.sleeves_pct" in parsed:
        core = parsed.get("allocation.core_pct", cfg["settings"]["allocation"]["core_pct"])
        sleeves = parsed.get("allocation.sleeves_pct", cfg["settings"]["allocation"]["sleeves_pct"])
        if core + sleeves != 100:
            raise SettingsError("The share for the core and the share for the sleeves must add up to 100.")

    files = {"settings": Path("config") / "settings.yaml", "risk": Path(_risk_rel(cfg))}
    texts = {name: (root / rel).read_text(encoding="utf-8") for name, rel in files.items()}
    new_texts = dict(texts)
    result = []
    for key, value in parsed.items():
        field = BY_KEY[key]
        old = _current(cfg, field)
        if old == value:
            continue
        new_texts[field.file] = replace_scalar(new_texts[field.file], field.section, field.name, _literal(field, value))
        result.append({"key": key, "label": field.label, "old": old, "new": value})
    if not result:
        raise SettingsError("The values you entered are the same as the current ones.")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for name, rel in files.items():
            target = tmp_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(new_texts[name], encoding="utf-8")
        shutil.copy2(root / "config" / "strategies.yaml", tmp_root / "config" / "strategies.yaml")
        try:
            candidate = load_config(tmp_root)
            validate_config(candidate)
        except ConfigError as exc:
            raise SettingsError(f"Not saved, the new values are not valid: {exc}") from exc

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    backup = root / BACKUP_DIR / stamp
    backup.mkdir(parents=True, exist_ok=True)
    for name, rel in files.items():
        if new_texts[name] != texts[name]:
            shutil.copy2(root / rel, backup / Path(rel).name)
            _atomic_write(root / rel, new_texts[name])
    _log_action(root, "; ".join(f"{r['key']}: {r['old']} -> {r['new']}" for r in result))
    return result
