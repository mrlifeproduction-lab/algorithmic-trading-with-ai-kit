"""Sleeve search (prompt 13.2) in four steps.

Sleeves are short, replaceable strategies that sit alongside the core. It is not enough for each one
to «work»: it must IMPROVE THE ACCOUNT and not be a duplicate of the others. The seats are limited
(allocation.max_sleeves): whoever passes the funnel but finds no seat goes on the BENCH, with the reason.

Work cards. The funnel and the registry work per STRATEGY; here PAIRS (strategy, ticker) are
evaluated. Each pair has a work card with identifier «<id>@<TICKER>», used only in this prompt
and in the reports: the registry receives no new entries.

STEP A funnel G1–G5 for each card (selection window).
STEP B sequential selection on the account (selection window). At each round we try adding
       each card «admitted to the funnel» not yet chosen and measure the return/drawdown of the
       ACCOUNT. The one that improves it most is chosen, if the relative improvement is at least
       selection.min_improvement_pct; only one sleeve per ticker; correlation of daily profits
       with the sleeves already chosen not above selection.max_sleeve_corr. We stop at
       allocation.max_sleeves or when nobody satisfies the rules. The others go on the bench.
       If the core is not admitted (13.1), we start from an EMPTY ACCOUNT (cash only): the base ratio
       does not exist, the first sleeve «improves by definition» and the decision looks at the
       absolute metrics (the return/drawdown of the account with that sleeve alone).
STEP C a criterion for the lock window for each chosen sleeve, WRITTEN BEFORE
       (docs/lock_criteria_<ID>.md) → approval.
STEP D ONE read of the lock window for each chosen sleeve (gate G6). The bench
       reads nothing now: it will read only if one day it is promoted (prompt 17.2).
"""
from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from tsystem.analysis.regimes import regime_table
from tsystem.backtest.acceptance import require_validated_backtester
from tsystem.backtest.engine import BacktestResult, Component, run_backtest
from tsystem.backtest.metrics import (computable, max_drawdown, profit_factor, return_over_drawdown,
                                      total_return)
from tsystem.config.config import ROOT
from tsystem.data.store import in_selection_mask
from tsystem.learning.experiment_log import log_experiment
from tsystem.portfolio.sizing import target_weights

SignalFunctions = dict[str, Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]]

DECISION_PREFIX = "sleeve:"   # identifier in the access ledger: «sleeve:<id>@<TICKER>»

BENCH_REASONS = {
    "ticker": "only one sleeve per ticker",
    "correlation": "correlation with a sleeve already chosen",
    "improvement": "no sufficient improvement",
    "seats": "no seats left",
}


# ---------------------------------------------------------------- work cards

def work_cards(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """One card «<id>@<TICKER>» for each pair (sleeve, ticker) of the registry with tickers filled in.

    Strategies in state «out» are no longer considered.
    """
    from tsystem.strategies.registry import load_strategies
    _, sleeves = load_strategies(cfg)
    cards = []
    for s in sleeves:
        info = s.info
        if info.get("state") == "out":
            continue
        for t in info.get("tickers") or []:
            card = copy.deepcopy(info)
            card.update(id=f"{info['id']}@{t}", strategy=info["id"], ticker=t, tickers=[t])
            cards.append(card)
    return cards


def _functions(signal_functions: SignalFunctions | None) -> SignalFunctions:
    if signal_functions is not None:
        return signal_functions
    from tsystem.strategies.sleeves import SIGNAL_FUNCTIONS
    return SIGNAL_FUNCTIONS


def sleeve_component(card: dict[str, Any], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                     signal_functions: SignalFunctions | None = None) -> Component:
    """The engine component for a card: SAME path as the system (rules, regimes, sizing)."""
    functions = _functions(signal_functions)
    t = card["tickers"][0]
    if t not in data:
        raise KeyError(f"The prices of {t} are missing for the card {card['id']}.")
    signals = {card["id"]: {t: functions[card["type"]](data[t], card["params"])}}
    calc_cfg = copy.deepcopy(cfg)
    calc_cfg["strategies"] = {"core": None, "sleeves": [card]}
    weights = target_weights(None, signals, {t: regime_table(data[t], cfg)}, calc_cfg)
    return Component(card["id"], weights["sleeves"][card["id"]], card.get("stop_pct"))


def core_component(cfg: dict[str, Any], data: dict[str, pd.DataFrame]) -> Component | None:
    """The core of the registry as a component, if it is «active» or «observation» with engine and safe.

    Otherwise None: the selection starts from the empty account (13.1 without an admitted core).
    """
    from tsystem.signals.rules import core_target
    core = (cfg.get("strategies") or {}).get("core") or {}
    if core.get("state") not in ("active", "observation") or not core.get("engine") or not core.get("safe"):
        return None
    e, s = str(core["engine"]).upper(), str(core["safe"]).upper()
    ct = core_target(data[e], data[s], cfg)
    regimes = {e: regime_table(data[e], cfg), s: regime_table(data[s], cfg)}
    return Component("core", target_weights(ct, {}, regimes, cfg)["core"], None)


def _window(data: dict[str, pd.DataFrame], cfg: dict[str, Any]) -> tuple[pd.Timestamp, pd.Timestamp]:
    reference = next(iter(data.values()))
    mask = in_selection_mask(reference, cfg)
    if not mask.any():
        raise ValueError("The data does not cover the selection window.")
    return reference.index[mask][0], reference.index[mask][-1]


def account_backtest(components: list[Component], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                     start: pd.Timestamp | None = None, end: pd.Timestamp | None = None) -> BacktestResult:
    """Backtest of the account with several components (shared cash) on the selection window."""
    tickers = sorted({t for c in components for t in c.weights.columns})
    first, last = _window({t: data[t] for t in tickers}, cfg)
    return run_backtest(components, {t: data[t] for t in tickers}, cfg,
                        start=start if start is not None else first, end=end if end is not None else last)


def _rdd(r: BacktestResult, cfg: dict[str, Any]) -> float:
    v = return_over_drawdown(r.equity, int(cfg["settings"]["metrics"]["periods_per_year"]), r.initial_capital)
    return float(v) if computable(v) else math.nan


def _measures(r: BacktestResult, cfg: dict[str, Any]) -> dict[str, Any]:
    return {"net_return_pct": float(total_return(r.equity, r.initial_capital)),
            "max_drawdown_pct": float(max_drawdown(r.equity)["value"]),
            "return_drawdown": _rdd(r, cfg), "trades": int(len(r.trades))}


# ---------------------------------------------------------------- step A

def funnel_table(cards: list[dict[str, Any]], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                 signal_functions: SignalFunctions | None = None, root: Path | None = None,
                 log: bool = True) -> pd.DataFrame:
    """STEP A: funnel up to G5 for each card. It does not read the lock window."""
    from tsystem.backtest.funnel import run_funnel
    require_validated_backtester(root)
    rows = []
    for card in cards:
        r = run_funnel(card["id"], cfg, up_to="G5", strategy=card, data={card["ticker"]: data[card["ticker"]]},
                       signal_functions=signal_functions, root=root, log=log)
        rows.append({"card": card["id"], "strategy": card["strategy"], "ticker": card["ticker"],
                     "outcome": r.outcome, "exit_gate": r.exit_gate or "", "reason": r.reason, "trials": r.trials})
    return pd.DataFrame(rows, columns=["card", "strategy", "ticker", "outcome", "exit_gate", "reason", "trials"])


# ---------------------------------------------------------------- step B

def _max_correlation(pnl: pd.DataFrame, candidate: str, chosen: list[str]) -> float:
    """Highest correlation between the daily profits of the candidate and those of the ones already chosen."""
    values = []
    for s in chosen:
        a, b = pnl[candidate], pnl[s]
        if a.std() == 0 or b.std() == 0:
            continue  # a component with no variation has no defined correlation
        values.append(float(a.corr(b)))
    return max(values) if values else math.nan


def sequential_selection(cards: list[dict[str, Any]], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                         core: Component | None = None, signal_functions: SignalFunctions | None = None,
                         root: Path | None = None, log: bool = True) -> dict[str, Any]:
    """STEP B: sequential selection. `cards` = cards «admitted to the funnel».

    Returns {"chosen", "bench" (card → reason), "steps" (table of every trial),
    "empty_account", "base_rdd", "notes"}.
    """
    require_validated_backtester(root)
    sel = cfg["settings"]["selection"]
    maximum = int(cfg["settings"]["allocation"]["max_sleeves"])
    threshold = float(sel["min_improvement_pct"])
    max_corr = float(sel["max_sleeve_corr"])
    components = {c["id"]: sleeve_component(c, cfg, data, signal_functions) for c in cards}
    by_id = {c["id"]: c for c in cards}
    empty_account = core is None
    notes = ["Starting account: EMPTY (cash only): the core is not admitted. The first sleeve improves "
             "by definition: it is chosen by looking at the return/drawdown of the account with that sleeve alone."
             ] if empty_account else ["Starting account: the core alone."]
    base = [core] if core is not None else []
    base_rdd = _rdd(account_backtest(base, cfg, data), cfg) if base else math.nan
    chosen: list[str] = []
    last_reason: dict[str, str] = {}
    steps = []
    rnd = 0
    while len(chosen) < maximum:
        rnd += 1
        taken_tickers = {by_id[s]["ticker"] for s in chosen}
        best = []
        for cid in by_id:
            if cid in chosen:
                continue
            if by_id[cid]["ticker"] in taken_tickers:
                last_reason[cid] = BENCH_REASONS["ticker"]
                steps.append({"round": rnd, "card": cid, "account_return_drawdown": math.nan,
                              "improvement_pct": math.nan, "max_correlation": math.nan, "outcome": last_reason[cid]})
                continue
            r = account_backtest(base + [components[s] for s in chosen] + [components[cid]], cfg, data)
            rdd = _rdd(r, cfg)
            corr = _max_correlation(r.pnl_by_component, cid, chosen)
            if empty_account and not chosen:
                impr = math.inf if (not math.isnan(rdd) and rdd > 0) else math.nan
            elif math.isnan(base_rdd) or base_rdd <= 0 or math.isnan(rdd):
                impr = math.nan
            else:
                impr = (rdd - base_rdd) / abs(base_rdd) * 100
            if not math.isnan(corr) and corr > max_corr:
                outcome = BENCH_REASONS["correlation"]
            elif math.isnan(impr) or impr < threshold:
                outcome = BENCH_REASONS["improvement"]
            else:
                outcome = "eligible"
                best.append((rdd, cid))
            last_reason[cid] = outcome
            steps.append({"round": rnd, "card": cid, "account_return_drawdown": rdd, "improvement_pct": impr,
                          "max_correlation": corr, "outcome": outcome})
            if log:
                log_experiment(cfg, f"{cid}:selection", "selection", f"round {rnd}; base {base_rdd:.4g}",
                               outcome, f"account return/drawdown {rdd:.4g}", root=root)
        if not best:
            break
        chosen_rdd, chosen_cid = max(best)
        chosen.append(chosen_cid)
        for p in steps:
            if p["round"] == rnd and p["card"] == chosen_cid:
                p["outcome"] = "chosen"
        base_rdd = chosen_rdd
    bench = {cid: (BENCH_REASONS["seats"] if last_reason.get(cid, "eligible") == "eligible"
                   else last_reason[cid]) for cid in by_id if cid not in chosen}
    if len(chosen) == maximum:
        notes.append(f"Selection stopped: allocation.max_sleeves = {maximum} reached.")
    return {"chosen": chosen, "bench": bench, "steps": pd.DataFrame(steps), "empty_account": empty_account,
            "base_rdd": base_rdd, "notes": notes}


# ---------------------------------------------------------------- step C

def criterion_file(card_id: str) -> str:
    """docs/lock_criteria_<ID>.md, with «@» replaced by «-» to get a simple file name."""
    return f"docs/lock_criteria_{card_id.replace('@', '-')}.md"


def criterion_text(card: dict[str, Any], cfg: dict[str, Any]) -> str:
    n = int(cfg["settings"]["selection"]["min_trades_lock"])
    return (f"In the lock window the sleeve {card['id']} has positive net return AND profit factor "
            f"above 1 (a profit factor with no losses and positive return counts as above 1). "
            f"The outcome can be evaluated only with at least {n} trades; with fewer trades it is «not decidable» "
            f"and the sleeve stays on the bench.")


def params_fingerprint(card: dict[str, Any]) -> str:
    return json.dumps({"id": card["id"], "type": card["type"], "params": card.get("params") or {},
                       "stop_pct": card.get("stop_pct")}, sort_keys=True)


def write_criterion(card: dict[str, Any], cfg: dict[str, Any], root: Path | None = None) -> Path:
    """Writes the criterion BEFORE the read. It does not overwrite a criterion already written."""
    path = (root or ROOT) / criterion_file(card["id"])
    if path.exists():
        raise FileExistsError(f"{path.name} already exists: a written criterion is not rewritten.")
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join([
        f"# Criterion for the lock window — sleeve {card['id']}", "",
        "## Purpose",
        "Final exam of the sleeve chosen by the sequential selection (prompt 13.2, gate G6), "
        "read ONLY once.", "",
        "## Sleeve and parameters",
        f"- strategy: {card['strategy']} ({card['type']}), ticker: {card['ticker']}",
        f"- parameters: {json.dumps(card.get('params') or {}, ensure_ascii=False)}; stop: {card.get('stop_pct')}%", "",
        "## Success criterion (EXAMPLE values, decided beforehand)", criterion_text(card, cfg), "",
        "## Outcomes",
        "- passed → state: active, enabled: true, bench: false;",
        "- failed → state: out; the window for this sleeve is «burned»: no tweaking of the "
        "parameters, a new hypothesis with a new identifier is needed;",
        "- not decidable → bench: true, enabled: false.", "",
        "**This criterion does not change after the read.** The file is pinned by a SHA-256 fingerprint in the "
        "access ledger.", ""])
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------- step D

def evaluate_lock(result: BacktestResult, cfg: dict[str, Any]) -> tuple[str, str]:
    """Applies the criterion as it is: passed / failed / not decidable."""
    n_min = int(cfg["settings"]["selection"]["min_trades_lock"])
    n = len(result.trades)
    if n < n_min:
        return "not decidable", f"{n} trades in the lock window, at least {n_min} are needed"
    ret = float(total_return(result.equity, result.initial_capital))
    pf = profit_factor(result.trades)
    pf_ok = (float(pf) > 1) if computable(pf) else ret > 0
    pf_txt = f"{float(pf):.3f}" if computable(pf) else "not computable (no losses)"
    if ret > 0 and pf_ok:
        return "passed", f"net return {ret:.2f}%, profit factor {pf_txt}, {n} trades"
    return "failed", f"net return {ret:.2f}%, profit factor {pf_txt}, {n} trades"


def read_lock_once(card: dict[str, Any], cfg: dict[str, Any], root: Path | None = None,
                   signal_functions: SignalFunctions | None = None) -> dict[str, Any]:
    """ONE read of the lock window for a chosen sleeve, with the criterion already written."""
    from tsystem.backtest.validation import strategy_backtest
    from tsystem.data.lock_ledger import complete_read, request_read
    from tsystem.data.store import in_lock_mask, load_lock
    require_validated_backtester(root)
    base = root or ROOT
    crit_file = criterion_file(card["id"])
    if not (base / crit_file).exists():
        raise FileNotFoundError(f"{crit_file} is missing: the criterion is written BEFORE (step C).")
    token = request_read(cfg, DECISION_PREFIX + card["id"], params_fingerprint(card),
                         f"final exam of the sleeve {card['id']}", criterion_text(card, cfg), crit_file,
                         root=root)
    data = {card["ticker"]: load_lock(card["ticker"], cfg, token, root=root)}
    df = data[card["ticker"]]
    mask = in_lock_mask(df, cfg)
    if not mask.any():
        complete_read(cfg, token, "not decidable: no data in the lock window", root=root)
        return {"outcome": "not decidable", "reason": "no data in the lock window", "measures": {}}
    r = strategy_backtest(card, cfg, data, signal_functions=signal_functions,
                          start=df.index[mask][0], end=df.index[mask][-1])
    outcome, reason = evaluate_lock(r, cfg)
    complete_read(cfg, token, f"{outcome}: {reason}", root=root)
    log_experiment(cfg, f"{card['id']}:lock_window", "lock", params_fingerprint(card), outcome, reason,
                   root=root)
    return {"outcome": outcome, "reason": reason, "measures": _measures(r, cfg)}


FIELDS_BY_OUTCOME = {"passed": {"state": "active", "enabled": "true", "bench": "false"},
                     "failed": {"state": "out", "enabled": "false", "bench": "false"},
                     "not decidable": {"enabled": "false", "bench": "true"}}


def set_sleeve_fields(strategy_id: str, fields: dict[str, str], root: Path | None = None) -> None:
    """Writes some fields (state, enabled, bench) of ONE sleeve in config/strategies.yaml.

    It touches only the «- id: <strategy_id>» block and keeps the comments. The registry is
    validated again right afterwards: if the change made it invalid, the file goes back as it was.
    """
    allowed = {"state", "enabled", "bench"}
    if not set(fields) <= allowed:
        raise ValueError(f"Only {', '.join(sorted(allowed))} can be written.")
    path = (root or ROOT) / "config" / "strategies.yaml"
    original = path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    start = next((i for i, r in enumerate(lines) if re.match(rf"^\s*-\s+id:\s*{re.escape(strategy_id)}\s*(#.*)?$",
                                                             r.rstrip("\n"))), None)
    if start is None:
        raise ValueError(f"Sleeve «{strategy_id}» not found in config/strategies.yaml.")
    indent = len(lines[start]) - len(lines[start].lstrip(" -"))
    end = next((i for i in range(start + 1, len(lines))
                if lines[i].strip() and (re.match(r"^\s*-\s", lines[i]) or not lines[i].startswith(" "))), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    pending = dict(fields)
    for i in range(start + 1, end):
        m = re.match(r"^(\s+)(\w+):(\s*)([^#\n]*?)(\s*#.*)?(\n?)$", lines[i])
        if m and m.group(2) in pending:
            comment = (m.group(5) or "").strip()
            lines[i] = f"{m.group(1)}{m.group(2)}: {pending.pop(m.group(2))}{'  ' + comment if comment else ''}{m.group(6)}"
    for key, value in pending.items():
        lines.insert(end, f"{' ' * indent}{key}: {value}\n")
    path.write_text("".join(lines), encoding="utf-8")
    try:
        from tsystem.config.config import load_config
        from tsystem.strategies.registry import load_strategies
        load_strategies(load_config(root or ROOT))
    except Exception:
        path.write_text(original, encoding="utf-8")
        raise


def apply_outcome(card: dict[str, Any], outcome: str, root: Path | None = None) -> dict[str, str]:
    """Writes the outcome of the lock window into the card's sleeve.

    If the strategy has more than one ticker, the outcome of ONE card does not decide the whole strategy:
    the prompt does not cover it, so it is refused with a clear error and decided by hand.
    """
    if outcome not in FIELDS_BY_OUTCOME:
        raise ValueError(f"Unknown outcome: «{outcome}».")
    from tsystem.config.config import load_config
    from tsystem.strategies.registry import load_strategies
    _, sleeves = load_strategies(load_config(root or ROOT))
    info = next((s.info for s in sleeves if s.info["id"] == card["strategy"]), None)
    if info is None:
        raise ValueError(f"Sleeve «{card['strategy']}» not found in the registry.")
    if len(info.get("tickers") or []) > 1:
        raise ValueError(f"«{card['strategy']}» has several tickers: the outcome of {card['id']} does not decide the "
                         "whole strategy. Decide by hand (for example by splitting the strategy by ticker).")
    fields = FIELDS_BY_OUTCOME[outcome]
    set_sleeve_fields(card["strategy"], fields, root)
    return fields


# ---------------------------------------------------------------- gate G6 and state of the steps

def lock_outcome(cfg: dict[str, Any], card_id: str, root: Path | None = None) -> str | None:
    """Outcome (text) of a read ALREADY recorded for the card, or None. It never reads the data."""
    from tsystem.data.lock_ledger import lock_summary
    reads = [d for d in lock_summary(cfg, root)["decisions_read"]
             if d["decision_id"] == DECISION_PREFIX + card_id]
    return reads[-1]["outcome"] if reads else None


def save_state(step: str, content: dict[str, Any], root: Path | None = None) -> Path:
    folder = (root or ROOT) / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"satellite_search_step{step}.json"
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return path


def load_state(step: str, root: Path | None = None) -> dict[str, Any]:
    path = (root or ROOT) / "reports" / f"satellite_search_step{step}.json"
    if not path.exists():
        raise FileNotFoundError(f"The result of step {step} is missing: run it first.")
    return json.loads(path.read_text(encoding="utf-8"))
