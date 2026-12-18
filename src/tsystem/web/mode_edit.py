"""The mode switch of the interface: PAPER TRADING / GO LIVE. All the rules live in execution/trading_mode.py."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from tsystem.execution import trading_mode as tm


class ModeRequestError(ValueError):
    """The request is not valid or live cannot be switched on. The message is shown to the user."""


def describe(root: Path, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the page needs: the current mode, the conditions for live, the disclaimer and the phrase to type."""
    factor = None
    try:
        factor = tm.live_factor(cfg) if cfg else tm.DEFAULT_LIVE_FACTOR
    except tm.ModeError:
        factor = None
    return {"mode": tm.read_mode(root), "conditions": tm.conditions(root),
            "disclaimer": {"version": tm.DISCLAIMER_VERSION, "text": tm.DISCLAIMER_TEXT}, "phrase": tm.ACCEPT_PHRASE,
            "live_limit_factor": factor}


def apply(root: Path, body: dict[str, Any]) -> dict[str, Any]:
    """{"action": "paper"} switches to paper (always allowed). {"action": "live", "accepted": true, "phrase": "..."}
    switches live on if every condition holds."""
    action = body.get("action") if isinstance(body, dict) else None
    if action == "paper":
        tm.set_paper(root, "switched by the user in the interface")
        _log(root, "mode set to paper")
        return {"mode": "paper"}
    if action == "live":
        try:
            tm.activate_live(root, body.get("accepted") is True, str(body.get("phrase", "")))
        except tm.ModeError as exc:
            raise ModeRequestError(str(exc)) from None
        _log(root, "mode set to LIVE (disclaimer v" + tm.DISCLAIMER_VERSION + " accepted)")
        return {"mode": "live"}
    raise ModeRequestError("Unknown action: use «paper» or «live».")


def _log(root: Path, detail: str) -> None:
    from tsystem.web.settings_edit import _log_action
    _log_action(root, detail)
