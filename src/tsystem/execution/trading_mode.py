"""Trading mode: PAPER (the default) or LIVE (real money, only after an explicit, protected activation).

Decision of the author, recorded in docs/decisions/live_mode.md (rule 4 of CLAUDE.md rewritten):
- the system STARTS and RESTARTS in paper mode; live is never the default;
- live can be switched on only if ALL of these hold:
    1. the reader accepted the disclaimer (checkbox) AND typed the confirmation phrase exactly;
    2. the LIVE keys are present (LIVE_BROKER_API_KEY, LIVE_BROKER_API_SECRET): they are separate from the
       paper keys, so one can never be mistaken for the other;
    3. the full preflight (all tests included) passed in the last 24 hours;
- in live mode every risk limit is tightened by `risk.live_limit_factor` (the risk module can only reduce);
- the mode lives in state/trading_mode.json, NOT in settings.yaml: switching it is an operational act and it does
  not touch the change-control fingerprints of the strategies and settings;
- every doubt means paper: a missing, unreadable, altered or outdated mode file is read as «paper».
The disclaimer text is part of the check: if it changes, an old acceptance no longer counts.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

MODE_FILE = Path("state") / "trading_mode.json"
PREFLIGHT_FILE = Path("state") / "preflight_last.json"
PREFLIGHT_MAX_AGE_HOURS = 24
LIVE_KEY_VARS = ("LIVE_BROKER_API_KEY", "LIVE_BROKER_API_SECRET")
PLACEHOLDERS = ("PUT_YOUR_KEY_HERE", "INSERISCI_QUI")
ACCEPT_PHRASE = "I ACCEPT THE RISK OF LIVE TRADING"
DISCLAIMER_VERSION = "1"
DEFAULT_LIVE_FACTOR = 0.5
SCALED_LIMITS = ("max_order_pct", "max_total_exposure_pct", "max_ticker_pct", "max_risk_per_trade_pct",
                 "soft_daily_loss_pct", "pause_daily_loss_pct", "pause_drawdown_pct")

DISCLAIMER_TEXT = """\
LIVE TRADING: READ THIS BEFORE YOU CONTINUE

You are about to let this software place orders with REAL MONEY in your own broker account.

1. You can lose some or all of the money in the account, and in some accounts (margin, short selling) more than you deposited. Never trade money you cannot afford to lose.
2. This software is an educational example that comes with the book. It is provided «as is», without any warranty. It may contain errors. Its strategies are teaching examples: they have NOT been validated for your case, and nothing in the book or in the software is a promise or forecast of returns.
3. Results in paper trading or in a backtest do not predict live results. Real prices, delays, costs, partial fills, halts and gaps can make a live result very different, and worse.
4. Nothing here is investment, financial, tax or legal advice. The author is not a financial advisor and does not manage your money. You alone decide, and you alone are responsible for every order and every loss.
5. A computer program can fail: a lost connection, a wrong data point, a power cut, a bug. Check your account yourself, every day, on your broker's website, and know how to stop the system and close positions by hand.
6. Your broker's own terms and rules apply. Trading may be restricted or taxed where you live: it is your duty to check.
7. Live mode starts OFF, goes back to paper every time this interface is started, and uses tighter risk limits than paper. These limits reduce some risks; they do not remove them.

If you do not fully understand and accept all of this, stay in paper trading.
"""


class ModeError(ValueError):
    """The mode cannot be changed. The message says why, in plain words, and never contains a key."""

    def __init__(self, message: str, unmet: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.unmet = unmet or []


def disclaimer_sha256() -> str:
    return hashlib.sha256((DISCLAIMER_VERSION + "\n" + DISCLAIMER_TEXT).encode("utf-8")).hexdigest()


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_record(root: Path) -> dict[str, Any]:
    try:
        data = json.loads((Path(root) / MODE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_mode(root: Path) -> str:
    """«live» only if the file says so AND the acceptance belongs to the current disclaimer text. Otherwise «paper»."""
    rec = read_record(root)
    if (rec.get("mode") == "live" and rec.get("disclaimer_version") == DISCLAIMER_VERSION
            and rec.get("disclaimer_sha256") == disclaimer_sha256() and rec.get("phrase_accepted") is True):
        return "live"
    return "paper"


def live_keys_present(root: Path) -> bool:
    """True if both live keys are in .env and are not placeholders. The values are read here and never returned."""
    path = Path(root) / ".env"
    if not path.exists():
        return False
    from dotenv import dotenv_values

    values = dotenv_values(path)
    for name in LIVE_KEY_VARS:
        raw = str(values.get(name) or "").strip()
        if not raw or raw in PLACEHOLDERS:
            return False
    return True


def preflight_fresh(root: Path, now: datetime | None = None) -> tuple[bool, str]:
    try:
        rec = json.loads((Path(root) / PREFLIGHT_FILE).read_text(encoding="utf-8"))
        when = datetime.fromisoformat(str(rec["time_utc"]))
    except (OSError, ValueError, KeyError, TypeError):
        return False, "the full preflight has not been run yet"
    if rec.get("ok") is not True or rec.get("mode") != "paper" or rec.get("tests_run") is not True:
        return False, "the last preflight did not pass completely (all checks and all tests, in paper mode)"
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    age = _now(now) - when
    if age > timedelta(hours=PREFLIGHT_MAX_AGE_HOURS) or age < timedelta(minutes=-5):
        return False, f"the last passing preflight is older than {PREFLIGHT_MAX_AGE_HOURS} hours: run it again"
    return True, "passed in the last 24 hours"


def conditions(root: Path, now: datetime | None = None) -> list[dict[str, Any]]:
    """The conditions that must hold before live can be switched on (except the disclaimer, asked in the window)."""
    keys = live_keys_present(root)
    fresh, why = preflight_fresh(root, now)
    trial_ok, trial_why = no_strategy_on_trial(root)
    return [{"id": "live_keys", "ok": keys, "label": "Live keys saved (Broker page)",
             "detail": "present" if keys else "missing: enter the LIVE keys in the Broker page"},
            {"id": "preflight", "ok": fresh, "label": "Full preflight passed (all tests included)", "detail": why},
            {"id": "no_trial", "ok": trial_ok, "label": "No strategy only on paper trial (locked window read)", "detail": trial_why}]


def no_strategy_on_trial(root: Path) -> tuple[bool, str]:
    """LIVE needs every switched-on strategy to have gone through the full road (locked window read once).

    A strategy on paper trial (state observation, switched on) has not: while one exists, live stays closed.
    If the registry cannot be read, live stays closed too (when in doubt, do not trade).
    """
    try:
        from tsystem.config.config import load_config
        from tsystem.strategies import trial
        names = trial.on_trial(load_config(Path(root)))
    except Exception as exc:  # noqa: BLE001 - any failure to read the registry closes live
        return False, f"the registry could not be read ({type(exc).__name__}): live stays closed"
    if names:
        return False, ("on paper trial: " + ", ".join(names) + ". Stop the trial, or do the full road "
                       "(written criteria and ONE read of the locked window) before live")
    return True, "none"


def activate_live(root: Path, accepted: bool, phrase: str, now: datetime | None = None) -> dict[str, Any]:
    """Switches live on. Raises ModeError if anything is missing."""
    if accepted is not True:
        raise ModeError("You must tick the box to confirm that you have read and understood the disclaimer.")
    if str(phrase).strip() != ACCEPT_PHRASE:
        raise ModeError(f"Type the confirmation phrase exactly: {ACCEPT_PHRASE}")
    unmet = [c for c in conditions(root, now) if not c["ok"]]
    if unmet:
        raise ModeError("Live cannot be switched on yet: " + "; ".join(f"{c['label']} ({c['detail']})" for c in unmet), unmet)
    record = {"mode": "live", "changed_utc": _now(now).isoformat(timespec="seconds"),
              "disclaimer_version": DISCLAIMER_VERSION, "disclaimer_sha256": disclaimer_sha256(), "phrase_accepted": True}
    _write_json(Path(root) / MODE_FILE, record)
    return record


def set_paper(root: Path, reason: str = "requested", now: datetime | None = None) -> dict[str, Any]:
    record = {"mode": "paper", "changed_utc": _now(now).isoformat(timespec="seconds"), "reason": reason}
    _write_json(Path(root) / MODE_FILE, record)
    return record


def reset_to_paper_at_start(root: Path) -> bool:
    """Called when the web interface starts: live never survives a restart. True if live was switched off."""
    was_live = read_mode(root) == "live"
    if Path(root, MODE_FILE).exists() and read_record(root).get("mode") != "paper":
        set_paper(root, "interface restarted")
    return was_live


def live_factor(cfg: dict[str, Any]) -> float:
    value = (cfg.get("risk") or {}).get("live_limit_factor", DEFAULT_LIVE_FACTOR)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < float(value) <= 1:
        raise ModeError("risk.live_limit_factor must be a number above 0 and not above 1 (it can only tighten).")
    return float(value)


def limits_for_mode(cfg: dict[str, Any], mode: str) -> dict[str, Any]:
    """The configuration to use for a mode. Paper: the same object. Live: a copy with every limit tightened."""
    if mode != "live":
        return cfg
    factor = live_factor(cfg)
    out = copy.deepcopy(cfg)
    for name in SCALED_LIMITS:
        if name in out["risk"] and isinstance(out["risk"][name], (int, float)) and not isinstance(out["risk"][name], bool):
            out["risk"][name] = out["risk"][name] * factor
    return out


def cfg_for_broker(cfg: dict[str, Any], broker: Any) -> dict[str, Any]:
    """Tightens the limits if the broker object works in live mode (fake and paper brokers: unchanged)."""
    return limits_for_mode(cfg, getattr(broker, "mode", "paper"))
