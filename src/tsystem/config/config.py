"""Loading, validation and fingerprint of the configuration (prompt 4.4).

- load_config: reads the three YAML files and returns a single dictionary.
- validate_config: checks the rules; raises ConfigError with clear messages.
- fingerprint: reproducibility fingerprint (SHA-256, first 12 characters).

This module never reads the .env file.
"""
from __future__ import annotations

import hashlib
import json
import platform
import warnings
from datetime import date
from importlib import metadata
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[3]

# Default values: used when a key is missing from settings.yaml.
DEFAULTS: dict[str, dict[str, Any]] = {
    "data": {"warmup_days": 400, "end": None, "download_retries": 2, "download_pause_seconds": 2},
    "data_quality": {"max_gap_calendar_days": 5, "max_daily_move_pct": 25, "max_zero_volume_pct": 1,
                     "min_rows": 504, "max_staleness_days": 5},
    "regimes": {"trend_sma": 200, "vol_lookback": 20, "vol_baseline_lookback": 252,
                "volatile_size_factor": 0.5, "trend_buffer_pct": 0.0},
    "asset_study": {"benchmark": "SPY", "high_lookback": 50, "momentum_horizon": 20, "drop_days": 3,
                    "drop_vol_lookback": 60, "drop_vol_mult": 1.5, "reversion_horizon": 5,
                    "min_events_momentum": 10, "min_events_reversion": 15, "min_ratio": 1.0,
                    "min_days_per_regime": 60, "defensive_max_corr": 0.5, "periods_per_year": 252},
    "pairing": {"max_assets_per_sleeve": 4, "allow_uncertain": False},
    "sizing": {"vol_factor_on_core": False, "min_order_value": 50},
    "backtest": {"whole_shares": True},
    "metrics": {"periods_per_year": 252, "risk_free_pct": 0},
    "lock": {"ledger_path": "state/lock_ledger.json", "require_validated_backtester": True},
    "validation": {"min_trades": 30, "min_return_over_drawdown": 0.5, "max_drawdown_pct": 25,
                   "max_best_trade_share_pct": 30, "min_positive_years_pct": 60},
    "neighbors": {"step_pct": 20, "steps": [-1, 1], "min_pass_pct": 70, "min_median_ratio_pct": 60},
    "walkforward": {"test_months": 6, "min_segments": 4, "min_trades_per_segment": 3, "min_pass_pct": 60},
    "montecarlo": {"n_runs": 1000, "seed": 12345, "max_dd_p95_pct": 30, "min_positive_pct": 70},
    "stress": {"multipliers": [1, 2, 3, 4, 5], "gate_multiplier": 2},
    "selection": {"max_sleeve_corr": 0.6, "min_improvement_pct": 5, "min_trades_lock": 10},
    "reselect": {"interval_months": 3, "min_history_months": 24, "random_draws": 200, "seed": 12345,
                 "min_beat_random_pct": 60},
}

# Default values of risk.yaml for the keys added in the Strategy phase.
RISK_DEFAULTS: dict[str, Any] = {"max_ticker_pct": 80, "max_risk_per_trade_pct": 0.5,
                                 "pause_drawdown_pct": 15}


class ConfigError(ValueError):
    """Configuration error with a clear message."""


def _read_yaml(path: Path) -> dict[str, Any]:
    """Reads a YAML file and checks that it contains a dictionary."""
    if not path.exists():
        raise ConfigError(f"Missing configuration file: {path}")
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"The file {path.name} is not valid YAML: {exc}") from exc
    if content is None:
        return {}
    if not isinstance(content, dict):
        raise ConfigError(f"The file {path.name} must contain key: value pairs.")
    return content


def load_config(root: Path | None = None) -> dict[str, Any]:
    """Loads settings.yaml, risk.yaml and strategies.yaml into a single dictionary."""
    root = root or ROOT
    folder = root / "config"
    settings = _read_yaml(folder / "settings.yaml")
    for section, values in DEFAULTS.items():
        block = settings.setdefault(section, {}) or {}
        settings[section] = block
        for key, value in values.items():
            block.setdefault(key, value)
    risk_rel = (settings.get("risk") or {}).get("config_file", "config/risk.yaml")
    return {
        "settings": settings,
        "risk": {**RISK_DEFAULTS, **_read_yaml(root / risk_rel)},
        "strategies": _read_yaml(folder / "strategies.yaml"),
    }


def _require(block: dict[str, Any], key: str, where: str) -> Any:
    """Returns block[key] or raises an error that says what is missing and where."""
    if not isinstance(block, dict) or key not in block:
        raise ConfigError(f"Missing key: «{key}» in {where}.")
    return block[key]


def _number(value: Any, name: str) -> float:
    """Checks that the value is a number (not a boolean)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"«{name}» must be a number, found: {value!r}.")
    return float(value)


def _validate_execution_times(ex: dict[str, Any]) -> None:
    """Time zone, nominal session times and the integers used by the runner (prompt 15.1)."""
    from datetime import time
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    zone = _require(ex, "market_timezone", "execution")
    try:
        ZoneInfo(str(zone))
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ConfigError(f"«execution.market_timezone» is not a known time zone: {zone!r}.") from exc
    parsed: dict[str, time] = {}
    for name in ("market_open_time", "market_close_time"):
        value = _require(ex, name, "execution")
        try:
            parsed[name] = time.fromisoformat(str(value))
        except ValueError as exc:
            raise ConfigError(f"«execution.{name}» must be a time HH:MM, found: {value!r}.") from exc
        if not isinstance(value, str):
            raise ConfigError(f"«execution.{name}» must be written between quotes, for example \"09:30\".")
    if parsed["market_open_time"] >= parsed["market_close_time"]:
        raise ConfigError("«execution.market_open_time» must be earlier than «execution.market_close_time».")
    for name in ("evening_after_close_minutes", "morning_after_open_minutes", "evening_min_minutes_before_open",
                 "lock_max_age_minutes", "max_consecutive_blocks", "data_freshness_retries",
                 "data_freshness_pause_seconds"):
        _positive_int(_require(ex, name, "execution"), f"execution.{name}")


def _validate_alerts(a: dict[str, Any]) -> None:
    """The «alerts» section (prompt 15.3): messaging service, limits and thresholds."""
    if not isinstance(_require(a, "enabled", "alerts"), bool):
        raise ConfigError("«alerts.enabled» must be true or false.")
    url = str(_require(a, "service_url", "alerts"))
    if not url.startswith("https://") or "{token}" not in url:
        raise ConfigError("«alerts.service_url» must start with https:// and contain {token}.")
    for name in ("system_name", "token_variable", "chat_variable", "chat_field", "text_field"):
        if not isinstance(_require(a, name, "alerts"), str) or not a[name].strip():
            raise ConfigError(f"«alerts.{name}» must be a non-empty text.")
    for name in ("max_text_length", "timeout_seconds", "retry_pause_seconds", "dedupe_minutes",
                 "critical_repeat_minutes", "max_per_day", "log_days", "heartbeat_max_minutes",
                 "cycle_grace_minutes", "min_disk_mb"):
        _positive_int(_require(a, name, "alerts"), f"alerts.{name}")


def _validate_scheduler(sc: dict[str, Any], poll_limit: int = 60) -> None:
    """The «scheduler» section (prompt 15.4): call frequency and distance between two in-session checks."""
    poll = _positive_int(_require(sc, "poll_minutes", "scheduler"), "scheduler.poll_minutes")
    tick = _positive_int(_require(sc, "tick_minutes", "scheduler"), "scheduler.tick_minutes")
    if poll > poll_limit:
        raise ConfigError(f"«scheduler.poll_minutes» cannot exceed {poll_limit}: the cycles would be missed.")
    if 60 % poll != 0:
        raise ConfigError("«scheduler.poll_minutes» must divide 60 (5, 10, 15, 20, 30, 60): the calls must be evenly spaced.")
    if tick < poll:
        raise ConfigError("«scheduler.tick_minutes» cannot be smaller than «scheduler.poll_minutes».")


def _validate_compare(c: dict[str, Any]) -> None:
    """The «compare» section (prompt 16.2): thresholds of the paper-against-backtest comparison."""
    for name in ("max_fill_bps", "max_unmatched_pct", "max_gap_pct"):
        if _number(_require(c, name, "compare"), f"compare.{name}") <= 0:
            raise ConfigError(f"«compare.{name}» must be greater than zero.")
    if _number(c["max_unmatched_pct"], "compare.max_unmatched_pct") > 100:
        raise ConfigError("«compare.max_unmatched_pct» cannot exceed 100.")
    _positive_int(_require(c, "min_tracking_sessions", "compare"), "compare.min_tracking_sessions")


def _validate_kill(c: dict[str, Any]) -> None:
    """The «kill» section (prompt 17.1): thresholds written before operating."""
    if _number(_require(c, "kill_multiple", "kill"), "kill.kill_multiple") < 1:
        raise ConfigError("«kill.kill_multiple» must be at least 1 (the threshold cannot be below the worst tested drawdown).")
    fraction = _number(_require(c, "watch_fraction", "kill"), "kill.watch_fraction")
    if not 0 < fraction < 1:
        raise ConfigError("«kill.watch_fraction» must be strictly between 0 and 1.")
    pct = _number(_require(c, "anomaly_stop_excess_pct", "kill"), "kill.anomaly_stop_excess_pct")
    if not 0 < pct <= 100:
        raise ConfigError("«kill.anomaly_stop_excess_pct» must be greater than 0 and at most 100.")
    for name in ("anomaly_window_trades", "reselect_exclusion_quarters", "watch_to_active_sessions"):
        _positive_int(_require(c, name, "kill"), f"kill.{name}")


def _validate_rotation(c: dict[str, Any]) -> None:
    """The «rotation» section (prompt 17.2): the gradual entry can only REDUCE the size, never increase it."""
    factor = _number(_require(c, "entry_size_factor", "rotation"), "rotation.entry_size_factor")
    if not 0 < factor <= 1:
        raise ConfigError("«rotation.entry_size_factor» must be greater than 0 and at most 1 (it can only reduce the size).")
    _positive_int(_require(c, "ramp_sessions", "rotation"), "rotation.ramp_sessions")


def _validate_change(c: dict[str, Any]) -> None:
    """The «change» section (prompt 17.3): the waiting period and the rule «no criterion, no proposal»."""
    _positive_int(_require(c, "cooling_days", "change"), "change.cooling_days")
    if not isinstance(_require(c, "require_trigger", "change"), bool):
        raise ConfigError("«change.require_trigger» must be true or false.")


def _positive_int(value: Any, name: str) -> int:
    """Checks that the value is an integer greater than zero."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"«{name}» must be a positive integer, found: {value!r}.")
    return value


def _date(value: Any, name: str) -> date:
    """Converts a date in the YYYY-MM-DD format."""
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ConfigError(f"«{name}» must be a date in the YYYY-MM-DD format, found: {value!r}.") from exc


def _ticker_list(value: Any, name: str) -> list[str]:
    """Checks that it is a non-empty list of tickers without duplicates."""
    if not isinstance(value, list) or not value:
        raise ConfigError(f"«{name}» must be a non-empty list of tickers.")
    clean = [str(t).strip().upper() for t in value]
    if any(not t for t in clean):
        raise ConfigError(f"«{name}» contains an empty ticker.")
    doubles = sorted({t for t in clean if clean.count(t) > 1})
    if doubles:
        raise ConfigError(f"«{name}» contains duplicate tickers: {', '.join(doubles)}.")
    return clean


def _validate_broker(s: dict[str, Any]) -> None:
    """Validates the broker section (prompt 14.1): paper account address and network timings.

    The broker-neutral rule is: the address must be https and its host name must declare
    itself «paper». The exact comparison with the documented address is done by the adapter.
    """
    br = _require(s, "broker", "settings.yaml")
    url = _require(br, "paper_base_url", "broker")
    if not isinstance(url, str) or not url.strip():
        raise ConfigError("«broker.paper_base_url» is empty: enter the address of the paper account.")
    clean = url.strip().rstrip("/")
    if not clean.startswith("https://"):
        raise ConfigError("«broker.paper_base_url» must start with https://.")
    host = clean[len("https://"):].split("/")[0]
    if "paper" not in host.lower():
        raise ConfigError("«broker.paper_base_url» is not a paper account address: the system "
                          "trades only in paper trading.")
    if "@" in clean:
        raise ConfigError("«broker.paper_base_url» must not contain credentials.")
    for name in ("timeout_seconds", "retries", "retry_pause_seconds"):
        _positive_int(_require(br, name, "broker"), f"broker.{name}")


def validate_config(config: dict[str, Any]) -> list[str]:
    """Validates the configuration. Raises ConfigError; returns the list of warnings."""
    warns: list[str] = []
    s = config.get("settings") or {}
    r = config.get("risk") or {}

    project = _require(s, "project", "settings.yaml")
    mode = _require(project, "mode", "project")
    if mode != "paper":
        raise ConfigError(f"Mode not allowed: «{mode}». The only allowed mode is «paper».")

    universe = _require(s, "universe", "settings.yaml")
    for name in ("study_tickers", "engine_candidates", "safe_candidates", "sleeve_tickers"):
        _ticker_list(_require(universe, name, "universe"), name)

    windows = _require(s, "windows", "settings.yaml")
    start = _date(_require(windows, "selection_start", "windows"), "selection_start")
    end = _date(_require(windows, "selection_end", "windows"), "selection_end")
    lock = _date(_require(windows, "lock_start", "windows"), "lock_start")
    if not start < end < lock:
        raise ConfigError("Dates must satisfy: selection_start < selection_end < lock_start.")
    if lock > date.today():
        raise ConfigError("«lock_start» is in the future: the lock window must start before today.")
    lock_months = (date.today().year - lock.year) * 12 + (date.today().month - lock.month)
    if lock_months < 12:
        msg = (f"WARNING: the lock window covers less than 12 months ({max(lock_months, 0)}): "
               "results are not very reliable.")
        warns.append(msg)
        warnings.warn(msg, stacklevel=2)

    data = s.get("data") or {}
    for name in ("warmup_days", "download_retries", "download_pause_seconds"):
        value = data.get(name)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ConfigError(f"«data.{name}» must be a non-negative integer, found: {value!r}.")
    if data.get("end") is not None:
        data_end = _date(data["end"], "data.end")
        if data_end <= start:
            raise ConfigError("«data.end» must be later than selection_start.")

    for name, value in (s.get("data_quality") or {}).items():
        if _number(value, f"data_quality.{name}") <= 0:
            raise ConfigError(f"«data_quality.{name}» must be a positive number.")

    for name in ("trend_sma", "vol_lookback", "vol_baseline_lookback"):
        _positive_int(s["regimes"].get(name), f"regimes.{name}")
    factor = _number(s["regimes"].get("volatile_size_factor"), "regimes.volatile_size_factor")
    if not 0 < factor <= 1:
        raise ConfigError("«regimes.volatile_size_factor» must be greater than 0 and at most 1.")
    if _number(s["regimes"].get("trend_buffer_pct"), "regimes.trend_buffer_pct") < 0:
        raise ConfigError("«regimes.trend_buffer_pct» cannot be negative.")
    study = s["asset_study"]
    for name in ("high_lookback", "momentum_horizon", "drop_days", "drop_vol_lookback", "reversion_horizon",
                 "min_events_momentum", "min_events_reversion", "min_days_per_regime", "periods_per_year"):
        _positive_int(study.get(name), f"asset_study.{name}")
    if str(study.get("benchmark", "")).upper() not in [str(t).upper() for t in universe["study_tickers"]]:
        raise ConfigError("«asset_study.benchmark» must be among the study_tickers of the universe.")
    if _number(study.get("min_ratio"), "asset_study.min_ratio") < 0:
        raise ConfigError("«asset_study.min_ratio» cannot be negative.")
    if _number(study.get("drop_vol_mult"), "asset_study.drop_vol_mult") <= 0:
        raise ConfigError("«asset_study.drop_vol_mult» must be positive.")
    if not -1 <= _number(study.get("defensive_max_corr"), "asset_study.defensive_max_corr") <= 1:
        raise ConfigError("«asset_study.defensive_max_corr» must be between -1 and 1.")

    pairing = s["pairing"]
    _positive_int(pairing.get("max_assets_per_sleeve"), "pairing.max_assets_per_sleeve")
    if not isinstance(pairing.get("allow_uncertain"), bool):
        raise ConfigError("«pairing.allow_uncertain» must be true or false.")
    sizing = s["sizing"]
    if not isinstance(sizing.get("vol_factor_on_core"), bool):
        raise ConfigError("«sizing.vol_factor_on_core» must be true or false.")
    if _number(sizing.get("min_order_value"), "sizing.min_order_value") < 0:
        raise ConfigError("«sizing.min_order_value» cannot be negative.")

    costs = _require(s, "costs", "settings.yaml")
    for name, value in costs.items():
        if _number(value, name) < 0:
            raise ConfigError(f"The cost «{name}» cannot be negative.")
    _require(costs, "cost_per_side_pct", "costs")
    if _number(_require(costs, "cost_stress_multiplier", "costs"), "cost_stress_multiplier") < 1:
        raise ConfigError("«cost_stress_multiplier» must be at least 1.")

    account = _require(s, "account", "settings.yaml")
    if _number(_require(account, "starting_capital", "account"), "starting_capital") <= 0:
        raise ConfigError("«starting_capital» must be greater than zero.")

    alloc = _require(s, "allocation", "settings.yaml")
    core = _number(_require(alloc, "core_pct", "allocation"), "core_pct")
    sat = _number(_require(alloc, "sleeves_pct", "allocation"), "sleeves_pct")
    if not (0 <= core <= 100 and 0 <= sat <= 100):
        raise ConfigError("core_pct and sleeves_pct must be between 0 and 100.")
    if core + sat != 100:
        raise ConfigError(f"core_pct + sleeves_pct must add up to 100, found {core + sat:g}.")
    maximum = _require(alloc, "max_sleeves", "allocation")
    if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum < 1:
        raise ConfigError("«max_sleeves» must be an integer greater than or equal to 1.")

    if _require(r, "leverage_allowed", "risk.yaml") is not False:
        raise ConfigError("«leverage_allowed» must be false: leverage is forbidden.")
    soft = _number(_require(r, "soft_daily_loss_pct", "risk.yaml"), "soft_daily_loss_pct")
    pause = _number(_require(r, "pause_daily_loss_pct", "risk.yaml"), "pause_daily_loss_pct")
    if soft >= pause:
        raise ConfigError("soft_daily_loss_pct must be smaller than pause_daily_loss_pct.")
    if "live_limit_factor" in r:
        factor = _number(r["live_limit_factor"], "live_limit_factor")
        if not 0 < factor <= 1:
            raise ConfigError("«live_limit_factor» must be above 0 and not above 1: in live mode the limits can only get tighter.")
    lock_cfg = s["lock"]
    if not isinstance(lock_cfg.get("ledger_path"), str) or not lock_cfg["ledger_path"].strip():
        raise ConfigError("«lock.ledger_path» must be a file path.")
    if not isinstance(lock_cfg.get("require_validated_backtester"), bool):
        raise ConfigError("«lock.require_validated_backtester» must be true or false.")
    v = s["validation"]
    _positive_int(v["min_trades"], "validation.min_trades")
    if _number(v["min_return_over_drawdown"], "validation.min_return_over_drawdown") < 0:
        raise ConfigError("«validation.min_return_over_drawdown» cannot be negative.")
    for name in ("max_drawdown_pct", "max_best_trade_share_pct", "min_positive_years_pct"):
        if not 0 <= _number(v[name], f"validation.{name}") <= 100:
            raise ConfigError(f"«validation.{name}» must be a percentage between 0 and 100.")
    nb = s["neighbors"]
    if not 0 < _number(nb["step_pct"], "neighbors.step_pct") < 100:
        raise ConfigError("«neighbors.step_pct» must be a percentage between 0 and 100 (excluded).")
    steps = nb["steps"]
    if (not isinstance(steps, list) or not steps
            or any(isinstance(x, bool) or not isinstance(x, int) or x == 0 for x in steps)):
        raise ConfigError("«neighbors.steps» must be a list of non-zero integers, for example [-1, 1].")
    for name in ("min_pass_pct", "min_median_ratio_pct"):
        if not 0 <= _number(nb[name], f"neighbors.{name}") <= 100:
            raise ConfigError(f"«neighbors.{name}» must be a percentage between 0 and 100.")
    wf = s["walkforward"]
    for name in ("test_months", "min_segments", "min_trades_per_segment"):
        _positive_int(wf[name], f"walkforward.{name}")
    if not 0 <= _number(wf["min_pass_pct"], "walkforward.min_pass_pct") <= 100:
        raise ConfigError("«walkforward.min_pass_pct» must be a percentage between 0 and 100.")
    mc = s["montecarlo"]
    _positive_int(mc["n_runs"], "montecarlo.n_runs")
    seed = mc["seed"]
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ConfigError("«montecarlo.seed» must be a non-negative integer.")
    for name in ("max_dd_p95_pct", "min_positive_pct"):
        if not 0 <= _number(mc[name], f"montecarlo.{name}") <= 100:
            raise ConfigError(f"«montecarlo.{name}» must be a percentage between 0 and 100.")
    st = s["stress"]
    mult = st["multipliers"]
    if (not isinstance(mult, list) or len(mult) < 2
            or any(isinstance(x, bool) or not isinstance(x, (int, float)) or x <= 0 for x in mult)
            or list(mult) != sorted(set(mult))):
        raise ConfigError("«stress.multipliers» must be an increasing list of at least two distinct positive "
                          "numbers, for example [1, 2, 3, 4, 5].")
    gate = _number(st["gate_multiplier"], "stress.gate_multiplier")
    if gate not in [float(x) for x in mult]:
        raise ConfigError("«stress.gate_multiplier» must be one of the values of «stress.multipliers».")
    if gate != _number(s["costs"]["cost_stress_multiplier"], "costs.cost_stress_multiplier"):
        raise ConfigError("«stress.gate_multiplier» must equal «costs.cost_stress_multiplier».")
    sel = s["selection"]
    if not -1 <= _number(sel["max_sleeve_corr"], "selection.max_sleeve_corr") <= 1:
        raise ConfigError("«selection.max_sleeve_corr» must be a correlation between -1 and 1.")
    if _number(sel["min_improvement_pct"], "selection.min_improvement_pct") < 0:
        raise ConfigError("«selection.min_improvement_pct» cannot be negative.")
    _positive_int(sel["min_trades_lock"], "selection.min_trades_lock")
    rs = s["reselect"]
    for name in ("interval_months", "min_history_months", "random_draws"):
        _positive_int(rs[name], f"reselect.{name}")
    if isinstance(rs["seed"], bool) or not isinstance(rs["seed"], int) or rs["seed"] < 0:
        raise ConfigError("«reselect.seed» must be a non-negative integer.")
    if not 0 <= _number(rs["min_beat_random_pct"], "reselect.min_beat_random_pct") <= 100:
        raise ConfigError("«reselect.min_beat_random_pct» must be a percentage between 0 and 100.")
    _validate_broker(s)
    ex = _require(s, "execution", "settings.yaml")
    state_path = _require(ex, "state_path", "execution")
    if (not isinstance(state_path, str) or not state_path.strip() or state_path.startswith(("/", "\\"))
            or Path(state_path).is_absolute() or PurePosixPath(state_path).is_absolute()
            or PureWindowsPath(state_path).is_absolute()):   # absolute on ANY system, whichever one runs the code
        raise ConfigError("«execution.state_path» must be a path relative to the project folder.")
    if not 0 <= _number(_require(ex, "cash_buffer_pct", "execution"), "execution.cash_buffer_pct") < 100:
        raise ConfigError("«execution.cash_buffer_pct» must be a percentage between 0 and 100 (excluded).")
    _validate_execution_times(ex)
    _validate_alerts(_require(s, "alerts", "settings"))
    _validate_scheduler(_require(s, "scheduler", "settings"))
    _validate_compare(_require(s, "compare", "settings"))
    _validate_kill(_require(s, "kill", "settings"))
    _validate_rotation(_require(s, "rotation", "settings"))
    _validate_change(_require(s, "change", "settings"))
    if not isinstance(s["backtest"]["whole_shares"], bool):
        raise ConfigError("«backtest.whole_shares» must be true or false.")
    m = s["metrics"]
    ppy = m["periods_per_year"]
    if isinstance(ppy, bool) or not isinstance(ppy, int) or ppy <= 0:
        raise ConfigError(f"«metrics.periods_per_year» must be a positive integer, found: {ppy!r}.")
    if _number(m["risk_free_pct"], "metrics.risk_free_pct") < 0:
        raise ConfigError("«metrics.risk_free_pct» cannot be negative.")
    study_ppy = (s.get("asset_study") or {}).get("periods_per_year")
    if study_ppy is not None and study_ppy != ppy:
        raise ConfigError(f"«metrics.periods_per_year» ({ppy}) must equal «asset_study.periods_per_year» "
                          f"({study_ppy}).")
    for name in ("max_ticker_pct", "max_risk_per_trade_pct", "pause_drawdown_pct"):
        value = _number(_require(r, name, "risk.yaml"), name)
        if not 0 < value <= 100:
            raise ConfigError(f"«{name}» must be between 0 (excluded) and 100.")
    if _number(r["max_total_exposure_pct"], "max_total_exposure_pct") > 100:
        raise ConfigError("«max_total_exposure_pct» cannot exceed 100: leverage is forbidden.")
    for name in ("max_order_pct", "max_total_exposure_pct"):
        value = _number(_require(r, name, "risk.yaml"), name)
        if not 0 < value <= 100:
            raise ConfigError(f"«{name}» must be between 0 (excluded) and 100.")
    return warns


def _library_versions(root: Path) -> dict[str, str]:
    """Installed versions of the libraries listed in requirements.txt."""
    req = root / "requirements.txt"
    versions: dict[str, str] = {}
    if not req.exists():
        return versions
    for line in req.read_text(encoding="utf-8").splitlines():
        name = line.split("#")[0].strip().split("==")[0].split(">=")[0].strip()
        if not name:
            continue
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = "not installed"
    return versions


def fingerprint(config: dict[str, Any], root: Path | None = None) -> str:
    """Reproducibility fingerprint: configuration + processed data + versions. Never the .env."""
    root = root or ROOT
    h = hashlib.sha256()
    h.update(json.dumps(config, sort_keys=True, default=str).encode("utf-8"))
    data_folder = root / "data" / "processed"
    if data_folder.exists():
        for file in sorted(p for p in data_folder.rglob("*") if p.is_file() and p.suffix == ".csv"):
            h.update(str(file.relative_to(root)).encode("utf-8"))
            h.update(hashlib.sha256(file.read_bytes()).digest())
    h.update(platform.python_version().encode("utf-8"))
    h.update(json.dumps(_library_versions(root), sort_keys=True).encode("utf-8"))
    return h.hexdigest()[:12]
