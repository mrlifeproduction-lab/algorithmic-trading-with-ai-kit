"""Paper trial of a strategy of the strategies/ folder: the short road to the PAPER account.

A strategy that the validation funnel ADMITTED (gates G1 to G5, selection window only) can be put «on trial»: its state
becomes «observation» and it is switched on, so the evening cycle trades it on the PAPER account (play money).
It has NOT read the locked window: that read, the written criteria and the full change control are the road to LIVE.
For this reason the switch to live refuses while a strategy is only on trial (execution/trading_mode.py).

Everything here goes through the same registry checks as any other change: if the result is not valid, the file goes back.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from tsystem.config.config import load_config, validate_config
from tsystem.strategies import plugins
from tsystem.strategies.registry import load_strategies

TRIAL_STATE = "observation"
FUNNEL_ADMITTED = "admitted"


class TrialError(RuntimeError):
    """A trial that cannot start or stop: a clear message, nothing is modified."""


def funnel_record(root: Path, strategy_id: str) -> dict[str, Any] | None:
    """The saved report of the funnel (reports/funnel_<id>.json) or None. Only reads."""
    path = Path(root) / "reports" / f"funnel_{strategy_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def funnel_admitted(root: Path, strategy_id: str) -> bool:
    record = funnel_record(root, strategy_id)
    return bool(record) and str(record.get("outcome", "")).lower().startswith(FUNNEL_ADMITTED)


def _sleeve(cfg: dict[str, Any], strategy_id: str) -> dict[str, Any]:
    _, sleeves = load_strategies(cfg)
    found = next((s.info for s in sleeves if s.info["id"] == strategy_id), None)
    if found is None:
        raise TrialError(f"«{strategy_id}» is not in the registry: add it first (button «Add to registry»).")
    if not str(found.get("type", "")).startswith(plugins.CUSTOM_PREFIX):
        raise TrialError(f"«{strategy_id}» is not a strategy of the strategies/ folder: the trial is only for those.")
    return found


def check_can_start(cfg: dict[str, Any], root: Path, strategy_id: str) -> dict[str, Any]:
    """Every condition to start a trial. Returns the sleeve or raises TrialError with the FIRST thing that is missing."""
    from tsystem.backtest.acceptance import BacktesterNotValidated, require_validated_backtester
    from tsystem.execution import trading_mode

    root = Path(root)
    sleeve = _sleeve(cfg, strategy_id)
    if trading_mode.read_mode(root) != "paper":
        raise TrialError("The system is in LIVE mode: a trial runs only on the paper account. Switch to paper first.")
    if sleeve.get("state") != "candidate" or sleeve.get("enabled"):
        raise TrialError(f"«{strategy_id}» is in state «{sleeve.get('state')}», "
                         f"{'switched on' if sleeve.get('enabled') else 'switched off'}: "
                         "only a candidate that is off can start a trial.")
    plugin = plugins.get_plugin(strategy_id, root)
    if not plugin.loadable:
        raise TrialError("The strategy folder does not pass the checks: " + "; ".join(plugin.problems))
    if plugin.fingerprint != sleeve.get("code_fingerprint"):
        raise TrialError("The files of the strategy changed after they were added to the registry. A change of rules is a NEW "
                         "strategy: copy the folder under a new id and add that one.")
    try:
        require_validated_backtester(root)
    except BacktesterNotValidated as exc:
        raise TrialError(str(exc)) from exc
    if not funnel_admitted(root, strategy_id):
        raise TrialError("The validation funnel has not admitted this strategy yet: run the funnel (button «Validation funnel») "
                         "and pass gates G1 to G5.")
    missing = [t for t in sleeve.get("tickers") or [] if not (root / "data" / "processed" / f"{t}.csv").exists()]
    if missing:
        raise TrialError(f"No prepared data for {', '.join(missing)}: press «Download market data» and «Prepare the data».")
    return sleeve


def start_trial(root: Path, strategy_id: str, today: date) -> dict[str, Any]:
    """Puts the strategy on trial: state observation, switched on. Records the change. Raises TrialError."""
    from tsystem.backtest import satellite_search as ss
    from tsystem.learning import change_log as cl
    from tsystem.learning.bench import append_change_log

    root = Path(root)
    cfg = load_config(root)
    validate_config(cfg)
    check_can_start(cfg, root, strategy_id)
    reference = f"reports/funnel_{strategy_id}.json: funnel admitted (gates G1-G5), locked window NOT read"
    try:
        ss.set_sleeve_fields(strategy_id, {"state": TRIAL_STATE, "enabled": "true"}, root)
    except Exception as exc:                                        # the registry refused: the file went back
        raise TrialError(f"The registry refused the change, nothing was modified: {exc}") from exc
    cl.record_trial(root, today, strategy_id, "start", reference)
    append_change_log(root, today, f"paper trial started: {strategy_id} candidate → {TRIAL_STATE}, switched on", reference,
                      "registry validated again after the edit")
    return {"id": strategy_id, "state": TRIAL_STATE, "enabled": True, "reference": reference}


def stop_trial(root: Path, strategy_id: str, today: date) -> dict[str, Any]:
    """Takes the strategy off trial: back to candidate and switched off. Only a strategy that is on trial."""
    from tsystem.backtest import satellite_search as ss
    from tsystem.learning import change_log as cl
    from tsystem.learning.bench import append_change_log

    root = Path(root)
    cfg = load_config(root)
    validate_config(cfg)
    sleeve = _sleeve(cfg, strategy_id)
    if sleeve.get("state") != TRIAL_STATE or not sleeve.get("enabled"):
        raise TrialError(f"«{strategy_id}» is not on trial (state «{sleeve.get('state')}»): nothing to stop.")
    try:
        ss.set_sleeve_fields(strategy_id, {"state": "candidate", "enabled": "false"}, root)
    except Exception as exc:
        raise TrialError(f"The registry refused the change, nothing was modified: {exc}") from exc
    cl.record_trial(root, today, strategy_id, "stop", "trial stopped by the user")
    append_change_log(root, today, f"paper trial stopped: {strategy_id} {TRIAL_STATE} → candidate, switched off",
                      "trial stopped by the user", "registry validated again after the edit")
    return {"id": strategy_id, "state": "candidate", "enabled": False}


def on_trial(cfg: dict[str, Any]) -> list[str]:
    """Ids of the strategies that are switched on in state «observation» (trial: the locked window was not read)."""
    _, sleeves = load_strategies(cfg)
    return [s.info["id"] for s in sleeves if s.info.get("enabled") and s.info.get("state") == TRIAL_STATE]
