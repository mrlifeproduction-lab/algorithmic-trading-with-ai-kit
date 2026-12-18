"""Registry of the strategies: reads and validates config/strategies.yaml (prompt 9.1).

Format: one `core` entry (only one) and a `sleeves` list.
Allowed types: core, dip_buy, breakout, screener and «custom:<id>» (a strategy of the strategies/ folder, see
docs/strategy_format.md). A custom sleeve carries the fingerprint of its code («code_fingerprint»): if the folder
changes, the sleeve is refused while it is switched on (rule 9: a change of rules is a NEW strategy).
Allowed states: candidate, active, observation, review, out.
Optional field of the sleeves: bench (prompt 13.2), true allowed only with enabled: false.
"""
from __future__ import annotations

from typing import Any

from tsystem.signals.rules import REQUIRED_PARAMETERS
from tsystem.strategies import plugins
from tsystem.strategies.core import CoreStrategy
from tsystem.strategies.sleeves import SleeveStrategy

TYPES = {"core", "dip_buy", "breakout", "screener"}
STATES = {"candidate", "active", "observation", "review", "out"}
ON_STATES = {"active", "observation", "review"}


class RegistryError(ValueError):
    """Error in the strategy registry, with a clear message."""


def _numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _universe(cfg: dict[str, Any]) -> set[str]:
    u = cfg["settings"]["universe"]
    return {str(t).upper() for key in ("study_tickers", "engine_candidates", "safe_candidates",
                                        "sleeve_tickers") for t in u.get(key, [])}


def _validate_core(core: dict[str, Any], universe: set[str]) -> None:
    state = core.get("state", "candidate")
    if state not in STATES:
        raise RegistryError(f"Core: state «{state}» not allowed. Allowed: {', '.join(sorted(STATES))}.")
    for key in ("engine", "safe"):
        ticker = core.get(key)
        if ticker is not None and str(ticker).upper() not in universe:
            raise RegistryError(f"Core: the {key} ticker «{ticker}» is not in the universe.")
    if "trend_sma" in core and not (_numeric(core["trend_sma"]) and core["trend_sma"] >= 1):
        raise RegistryError("Core: «trend_sma» must be a positive integer.")
    if "trend_buffer_pct" in core and not (_numeric(core["trend_buffer_pct"]) and core["trend_buffer_pct"] >= 0):
        raise RegistryError("Core: «trend_buffer_pct» must be a non-negative number.")


def _validate_custom(s: dict[str, Any], ident: str, kind: str) -> None:
    """A sleeve of type custom:<id>: well-formed, and, when switched on, the folder must be the one that was adopted."""
    folder_id = kind[len(plugins.CUSTOM_PREFIX):]
    if not plugins.ID_PATTERN.match(folder_id):
        raise RegistryError(f"{ident}: «{kind}» does not name a valid strategy folder.")
    declared = s.get("code_fingerprint")
    if not isinstance(declared, str) or not plugins.FINGERPRINT_PATTERN.match(declared):
        raise RegistryError(f"{ident}: a custom strategy needs «code_fingerprint» (64 hex characters): adopt it with "
                            "scripts/adopt_strategy.py.")
    for name, value in (s.get("params") or {}).items():
        if not _numeric(value):
            raise RegistryError(f"{ident}: the parameter «{name}» must be a number, found {value!r}.")
    if not s.get("enabled"):
        return                      # a candidate that is off is not read: nothing here can trade
    plugin = plugins.get_plugin(folder_id)
    if not plugin.loadable:
        raise RegistryError(f"{ident}: the strategy folder does not pass the checks, so it cannot be switched on: "
                            + "; ".join(plugin.problems))
    if plugin.fingerprint != declared:
        raise RegistryError(f"{ident}: the files of strategies/{folder_id} are not the ones that were adopted "
                            "(card.yaml or strategy.py changed). Nothing trades with it. A change of rules is a NEW "
                            "strategy: copy the folder under a new id and adopt that one (rule 9).")


def _validate_sleeve(s: dict[str, Any], universe: set[str]) -> None:
    ident = s.get("id")
    if not ident or " " in str(ident):
        raise RegistryError(f"Sleeve without a valid id (a short name without spaces is needed): {s!r}.")
    kind = s.get("type")
    custom = isinstance(kind, str) and kind.startswith(plugins.CUSTOM_PREFIX)
    if not custom and kind not in TYPES - {"core"}:
        raise RegistryError(f"{ident}: type «{kind}» not allowed. Allowed: breakout, dip_buy, screener, "
                            "custom:<strategy id>.")
    if custom:
        _validate_custom(s, ident, kind)
    state = s.get("state")
    if state not in STATES:
        raise RegistryError(f"{ident}: state «{state}» not allowed. Allowed: {', '.join(sorted(STATES))}.")
    if not isinstance(s.get("enabled", False), bool):
        raise RegistryError(f"{ident}: «enabled» must be true or false.")
    if s.get("enabled") and state not in ON_STATES:
        raise RegistryError(f"{ident}: a switched-on strategy must be active, observation or review, "
                            f"not «{state}».")
    outside = [t for t in s.get("tickers") or [] if str(t).upper() not in universe]
    if outside:
        raise RegistryError(f"{ident}: tickers outside the universe: {', '.join(map(str, outside))}.")
    params = s.get("params") or {}
    for name in REQUIRED_PARAMETERS.get(kind, ()):
        if name not in params:
            raise RegistryError(f"{ident}: the required parameter «{name}» is missing.")
        if not _numeric(params[name]):
            raise RegistryError(f"{ident}: the parameter «{name}» must be a number, found {params[name]!r}.")
    if "bench" in s:
        if not isinstance(s["bench"], bool):
            raise RegistryError(f"{ident}: «bench» must be true or false.")
        if s["bench"] and s.get("enabled"):
            raise RegistryError(f"{ident}: a sleeve on the bench (bench: true) must have enabled: false.")
    if "stop_pct" in s and s["stop_pct"] is not None and not _numeric(s["stop_pct"]):
        raise RegistryError(f"{ident}: «stop_pct» must be a number.")


def load_strategies(cfg: dict[str, Any]) -> tuple[CoreStrategy | None, list[SleeveStrategy]]:
    """Validates the registry and returns (core, sleeves). Raises RegistryError if something is wrong."""
    reg = cfg.get("strategies") or {}
    universe = _universe(cfg)
    core_cfg = reg.get("core")
    core = None
    if core_cfg:
        _validate_core(core_cfg, universe)
        core = CoreStrategy(info={"id": "core", "type": "core", "state": core_cfg.get("state", "candidate"),
                                  "params": dict(core_cfg)}, cfg=cfg)

    sleeves_cfg = reg.get("sleeves") or []
    if not isinstance(sleeves_cfg, list):
        raise RegistryError("«sleeves» must be a list (even empty: []).")
    seen: set[str] = set()
    sleeves = []
    for s in sleeves_cfg:
        _validate_sleeve(s, universe)
        if s["id"] in seen:
            raise RegistryError(f"Duplicate id in the registry: «{s['id']}».")
        seen.add(s["id"])
        info = {"enabled": False, "tickers": [], "params": {}, **s}
        info["tickers"] = [str(t).upper() for t in info["tickers"] or []]
        sleeves.append(SleeveStrategy(info=info))
    switched_on = sum(1 for s in sleeves if s.info["enabled"])
    maximum = cfg["settings"]["allocation"]["max_sleeves"]
    if switched_on > maximum:
        raise RegistryError(f"Switched-on sleeves: {switched_on}, but allocation.max_sleeves is {maximum}.")
    return core, sleeves
