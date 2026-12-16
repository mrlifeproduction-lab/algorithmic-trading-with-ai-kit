"""Account assembly (prompt 13.3): from the registry to the engine components.

The account includes:
- the core, if its state is «active» or «observation» and engine and safe asset are filled in;
- the sleeves with enabled: true and state «active», «observation» or «review» (a sleeve under watch stays in the
  account so that its positions are managed and its exits are executed; in «review» it can only reduce: the pipeline
  blocks its new entries).
The weights are computed with the SAME modules as the operating system: signals/rules.py (through the
sleeve map), analysis/regimes.py and portfolio/sizing.target_weights, all together, so the cap
per ticker and the no-leverage rule apply to the whole account. No rule is copied here.
"""
from __future__ import annotations

import copy
from typing import Any, Callable

import pandas as pd

from tsystem.analysis.regimes import regime_table
from tsystem.backtest.engine import Component
from tsystem.portfolio.sizing import target_weights

SignalFunctions = dict[str, Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]]


SLEEVE_STATES = ("active", "observation", "review")


class EmptyAccount(ValueError):
    """There is no component to assemble in the registry."""


def active_core(cfg: dict[str, Any]) -> dict[str, Any] | None:
    """The core block if it enters the account, otherwise None."""
    core = (cfg.get("strategies") or {}).get("core") or {}
    if core.get("state") in ("active", "observation") and core.get("engine") and core.get("safe"):
        return core
    return None


def active_sleeves(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """The sleeves switched on and in state «active», «observation» or «review», validated by the registry."""
    from tsystem.strategies.registry import load_strategies
    _, sleeves = load_strategies(cfg)
    return [s.info for s in sleeves if s.info.get("enabled") and s.info.get("state") in SLEEVE_STATES]


def needed_tickers(cfg: dict[str, Any]) -> list[str]:
    """Tickers needed by the account (core and active sleeves)."""
    tickers: set[str] = set()
    core = active_core(cfg)
    if core:
        tickers |= {str(core["engine"]).upper(), str(core["safe"]).upper()}
    for s in active_sleeves(cfg):
        tickers |= {str(t).upper() for t in s.get("tickers") or []}
    return sorted(tickers)


def assemble_components(cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                        signal_functions: SignalFunctions | None = None,
                        only_core: bool = False) -> tuple[list[Component], list[str]]:
    """Engine components from the registry. Returns (components, sizing messages).

    only_core=True assembles the core alone (needed by the «core only» benchmark).
    Raises EmptyAccount if there is nothing to assemble.
    """
    from tsystem.signals.rules import core_target
    if signal_functions is None:
        from tsystem.strategies.sleeves import SIGNAL_FUNCTIONS as signal_functions
    core = active_core(cfg)
    sleeves = [] if only_core else active_sleeves(cfg)
    if core is None and not sleeves:
        raise EmptyAccount("The account is empty: no «active»/«observation» core and no sleeve switched on and "
                           "«active» in the registry (prompts 13.1 and 13.2).")
    ct = None
    regimes: dict[str, pd.DataFrame] = {}
    if core is not None:
        e, s = str(core["engine"]).upper(), str(core["safe"]).upper()
        ct = core_target(data[e], data[s], cfg)
        regimes |= {e: regime_table(data[e], cfg), s: regime_table(data[s], cfg)}
    signals: dict[str, dict[str, pd.DataFrame]] = {}
    for info in sleeves:
        if info["type"] not in signal_functions:
            raise NotImplementedError(f"Type «{info['type']}» has no rules in signals/rules.py.")
        signals[info["id"]] = {}
        for t in info["tickers"]:
            t = str(t).upper()
            signals[info["id"]][t] = signal_functions[info["type"]](data[t], info["params"])
            regimes.setdefault(t, regime_table(data[t], cfg))
    calc_cfg = copy.deepcopy(cfg)
    calc_cfg["strategies"] = {"core": core, "sleeves": sleeves}
    weights = target_weights(ct, signals, regimes, calc_cfg)
    components = []
    if core is not None:
        components.append(Component("core", weights["core"], None))
    for info in sleeves:
        components.append(Component(info["id"], weights["sleeves"][info["id"]], info.get("stop_pct")))
    return components, weights["messages"]
