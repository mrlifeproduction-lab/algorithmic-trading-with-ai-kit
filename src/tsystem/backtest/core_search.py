"""Core search (prompt 13.1) in five steps.

The core holds the «engine» when it is in an uptrend (above the trend_sma-day average, with the
trend_buffer_pct band) and moves to the «safe» asset when it is not. It is not meant to «beat the market»:
it is meant to reduce deep losses while keeping most of the gains. It is evaluated by COMPARING it with the
«benchmark»: staying always invested in the same engine, with the same exposure
(allocation.core_pct / 100 of the account).

STEP 1 candidate pairs (engine × safe labelled «defensive» in the asset study) → approval.
STEP 2 backtest of the pairs on the selection window and pre-selection (EXAMPLE values):
       |core drawdown| < |benchmark drawdown| AND switches >= 2 AND switches <= 8 per year.
       The pair with the highest return/drawdown is chosen.
STEP 3 neighbors of the switch: trend_sma × 0.8 and × 1.2 (rounded), trend_buffer_pct in
       [0, 1, 2]. «Hill» if ALL the neighbors have a drawdown lower than the benchmark and
       return/drawdown >= neighbors.min_median_ratio_pct% of the base. «Peak» → not admitted.
STEP 4 criterion for the lock window, WRITTEN BEFORE (docs/lock_criteria_core.md) → approval.
STEP 5 ONE read of the lock window (token of the access ledger) and application
       of the criterion as it is.
Note on the switch threshold: it is calibrated on real markets, where an index crosses the 200-day
average a few times a year; on very noisy series (synthetic ones too) there are many more switches and
all pairs are discarded: it is a correct outcome of the criterion, not an error.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.analysis.regimes import regime_table
from tsystem.backtest.acceptance import require_validated_backtester
from tsystem.backtest.engine import BacktestResult, Component, run_backtest
from tsystem.backtest.metrics import computable, max_drawdown, return_over_drawdown, total_return
from tsystem.config.config import ROOT
from tsystem.learning.experiment_log import log_experiment
from tsystem.portfolio.sizing import target_weights
from tsystem.signals.rules import core_target

# Criteria of step 2 and step 3 (EXAMPLE values, written before seeing the results)
MIN_SWITCHES = 2
MAX_SWITCHES_PER_YEAR = 8
SMA_NEIGHBORS = (0.8, 1.2)
BUFFER_NEIGHBORS = (0.0, 1.0, 2.0)
DECISION = "core"
CRITERION_FILE = "docs/lock_criteria_core.md"


# ---------- step 1 ----------

def candidate_pairs(cfg: dict[str, Any], study: pd.DataFrame | None = None,
                    root: Path | None = None) -> pd.DataFrame:
    """Pairs (engine, safe) from the candidates of the universe; excludes safe assets not «defensive».

    Columns: engine, safe, included, reason.
    """
    u = cfg["settings"]["universe"]
    if study is None:
        path = (root or ROOT) / "reports" / "asset_study.csv"
        if not path.exists():
            raise FileNotFoundError("reports/asset_study.csv is missing: run the asset study first (prompt 6.1).")
        study = pd.read_csv(path)
    labels = dict(zip(study["ticker"].astype(str).str.upper(), study["defensive"].astype(str)))
    rows = []
    for engine in u["engine_candidates"]:
        for safe in u["safe_candidates"]:
            label = labels.get(str(safe).upper(), "missing from the study")
            included = label == "defensive"
            rows.append({"engine": str(engine).upper(), "safe": str(safe).upper(), "included": included,
                         "reason": "defensive safe asset" if included else f"safe asset excluded: «{label}»"})
    return pd.DataFrame(rows)


# ---------- backtest of the core and of the benchmark ----------

def _core_cfg(cfg: dict[str, Any], engine: str, safe: str, trend_sma: int, buffer_pct: float) -> dict[str, Any]:
    c = copy.deepcopy(cfg)
    c["strategies"] = {"core": {"engine": engine, "safe": safe, "trend_sma": int(trend_sma),
                                "trend_buffer_pct": float(buffer_pct), "state": "candidate"}, "sleeves": []}
    return c


def _period(index: pd.DatetimeIndex, start: str | date) -> tuple[pd.Timestamp, pd.Timestamp]:
    days = index[index >= pd.Timestamp(str(start))]
    if len(days) < 2:
        raise ValueError("The data does not cover the period to simulate.")
    return days[0], days[-1]


def core_backtest(engine: str, safe: str, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                  trend_sma: int, buffer_pct: float, start: str | date | None = None,
                  end: pd.Timestamp | None = None) -> dict[str, Any]:
    """Backtest of the core and of the benchmark «always invested in the engine» at the same exposure.

    The account starts at `start` (default: selection_start); earlier data only warms up the indicators.
    Returns {"core": BacktestResult, "benchmark": BacktestResult, "switches": int, "years": float}.
    """
    c = _core_cfg(cfg, engine, safe, trend_sma, buffer_pct)
    e_df, s_df = data[engine], data[safe]
    ct = core_target(e_df, s_df, c)
    regimes = {engine: regime_table(e_df, cfg), safe: regime_table(s_df, cfg)}
    weights = target_weights(ct, {}, regimes, c)["core"]
    first, last = _period(ct.index, start or cfg["settings"]["windows"]["selection_start"])
    if end is not None:
        last = min(last, end)
    prices = {engine: e_df, safe: s_df}
    r_core = run_backtest([Component("core", weights, None)], prices, cfg, start=first, end=last)
    share = float(cfg["settings"]["allocation"]["core_pct"]) / 100
    bench_weights = pd.DataFrame({engine: share}, index=ct.index)
    r_bench = run_backtest([Component("benchmark", bench_weights, None)], {engine: e_df}, cfg, start=first, end=last)
    targets = ct.loc[(ct.index >= first) & (ct.index <= last) & ct["valid"], "target"]
    switches = int((targets != targets.shift()).iloc[1:].sum()) if len(targets) > 1 else 0
    years = (last - first).days / 365.25
    return {"core": r_core, "benchmark": r_bench, "switches": switches, "years": years}


def _measures(r: BacktestResult, cfg: dict[str, Any]) -> dict[str, Any]:
    ppy = int(cfg["settings"]["metrics"]["periods_per_year"])
    rdd = return_over_drawdown(r.equity, ppy, r.initial_capital)
    return {"net_return_pct": float(total_return(r.equity, r.initial_capital)),
            "max_drawdown_pct": float(max_drawdown(r.equity)["value"]),
            "return_drawdown": float(rdd) if computable(rdd) else float("nan"),
            "costs": float(r.total_costs)}


def evaluate_pair(engine: str, safe: str, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                  trend_sma: int, buffer_pct: float) -> dict[str, Any]:
    """One comparison row core / benchmark with the outcome of the step-2 pre-selection."""
    b = core_backtest(engine, safe, cfg, data, trend_sma, buffer_pct)
    core, bench = _measures(b["core"], cfg), _measures(b["benchmark"], cfg)
    per_year = b["switches"] / b["years"] if b["years"] > 0 else float("inf")
    reasons = []
    if not abs(core["max_drawdown_pct"]) < abs(bench["max_drawdown_pct"]):
        reasons.append("the core drawdown is not lower than the benchmark's")
    if b["switches"] < MIN_SWITCHES:
        reasons.append(f"fewer than {MIN_SWITCHES} switches in the window")
    if per_year > MAX_SWITCHES_PER_YEAR:
        reasons.append(f"more than {MAX_SWITCHES_PER_YEAR} switches per year")
    return {"engine": engine, "safe": safe, "trend_sma": int(trend_sma), "trend_buffer_pct": float(buffer_pct),
            **{f"core_{k}": v for k, v in core.items()}, **{f"bench_{k}": v for k, v in bench.items()},
            "switches": b["switches"], "switches_per_year": per_year, "passes": not reasons,
            "reason": "; ".join(reasons) or "pre-selection passed"}


# ---------- step 2 ----------

def search_pairs(pairs: pd.DataFrame, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                 root: Path | None = None, log: bool = True) -> dict[str, Any]:
    """Backtest of every included pair and choice of the best among those that pass."""
    require_validated_backtester(root)
    card = (cfg.get("strategies") or {}).get("core") or {}
    sma = int(card.get("trend_sma") or cfg["settings"]["regimes"]["trend_sma"])
    buffer = float(card.get("trend_buffer_pct") or 0.0)
    rows = []
    for _, p in pairs[pairs["included"]].iterrows():
        row = evaluate_pair(p["engine"], p["safe"], cfg, data, sma, buffer)
        rows.append(row)
        if log:
            log_experiment(cfg, "core:pair", "selection", f"{p['engine']}/{p['safe']} sma={sma} buffer={buffer}",
                           "passes" if row["passes"] else "discarded", row["reason"], root=root)
    table = pd.DataFrame(rows)
    choice = None
    if len(table) and table["passes"].any():
        candidates = table[table["passes"]].sort_values("core_return_drawdown", ascending=False)
        choice = candidates.iloc[0].to_dict()
    return {"table": table, "choice": choice}


# ---------- step 3 ----------

def core_neighbors(choice: dict[str, Any], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                   root: Path | None = None, log: bool = True) -> dict[str, Any]:
    """Neighbors of the switch of the chosen pair: «hill» or «peak»."""
    require_validated_backtester(root)
    base_sma, base_buffer = int(choice["trend_sma"]), float(choice["trend_buffer_pct"])
    variants = []
    for f in SMA_NEIGHBORS:
        v = int(round(base_sma * f))
        if v != base_sma:
            variants.append((v, base_buffer))
    for buffer in BUFFER_NEIGHBORS:
        if buffer != base_buffer:
            variants.append((base_sma, buffer))
    threshold = float(cfg["settings"]["neighbors"]["min_median_ratio_pct"]) / 100
    base_rdd = float(choice["core_return_drawdown"])
    rows = []
    for sma, buffer in variants:
        r = evaluate_pair(choice["engine"], choice["safe"], cfg, data, sma, buffer)
        dd_ok = abs(r["core_max_drawdown_pct"]) < abs(r["bench_max_drawdown_pct"])
        rdd_ok = base_rdd > 0 and r["core_return_drawdown"] >= threshold * base_rdd
        r.update(drawdown_ok=dd_ok, ratio_ok=bool(rdd_ok), neighbor_ok=bool(dd_ok and rdd_ok))
        rows.append(r)
        if log:
            log_experiment(cfg, "core:neighbor", "selection", f"{choice['engine']}/{choice['safe']} sma={sma} "
                           f"buffer={buffer}", "ok" if r["neighbor_ok"] else "no", "", root=root)
    table = pd.DataFrame(rows)
    outcome = "hill" if len(table) and table["neighbor_ok"].all() and base_rdd > 0 else "peak"
    return {"table": table, "outcome": outcome, "base_rdd": base_rdd, "threshold_pct": threshold * 100}


# ---------- step 4 ----------

def criterion_text(choice: dict[str, Any]) -> str:
    """The EXACT and decidable success criterion (EXAMPLE values)."""
    return ("In the lock window the maximum drawdown of the core is lower, in absolute value, than that of the "
            "benchmark «always invested in the engine» at the same exposure AND the net return of the core is "
            "positive. If in the lock window the engine never changes state relative to its average (zero "
            "switches between engine and safe asset), the outcome is «not decidable».")


def write_criterion(choice: dict[str, Any], cfg: dict[str, Any], root: Path | None = None) -> Path:
    """Writes docs/lock_criteria_core.md BEFORE any read of the lock window."""
    path = (root or ROOT) / CRITERION_FILE
    text = f"""# Criterion for the lock window — core

Written on {datetime.now():%Y-%m-%d %H:%M}, BEFORE reading the lock window.

## Purpose
Check only once, on data never used to choose, whether the core chosen on the selection window
reduces deep losses compared with staying always invested in the engine.

## Pair and parameters (fixed)
- engine: {choice['engine']}
- safe asset: {choice['safe']}
- trend_sma: {int(choice['trend_sma'])}
- trend_buffer_pct: {float(choice['trend_buffer_pct'])}
- exposure: allocation.core_pct = {cfg['settings']['allocation']['core_pct']}% of the account
- lock window: from {cfg['settings']['windows']['lock_start']} to the end of the available data

## Success criterion (EXAMPLE values)
{criterion_text(choice)}

## Outcomes
- passed → core.engine and core.safe filled in, state: active;
- failed → state: out; the lock window for the core is «burned»: no tweaking of the parameters,
  a new hypothesis with a new identifier is needed;
- not decidable → state: observation (the core does NOT become «active»).

## Rule
The criterion does not change after the read. There is only one read and it is counted («one look»).
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ---------- step 5 ----------

def evaluate_lock(core: dict[str, Any], bench: dict[str, Any], switches: int) -> tuple[str, str]:
    """Applies the criterion as it is. Returns (outcome, reason)."""
    if switches == 0:
        return "not decidable", "the engine never changed state relative to its average"
    reasons = []
    if not abs(core["max_drawdown_pct"]) < abs(bench["max_drawdown_pct"]):
        reasons.append("core drawdown not lower than the benchmark")
    if not core["net_return_pct"] > 0:
        reasons.append("net return of the core not positive")
    return ("passed", "criterion satisfied") if not reasons else ("failed", "; ".join(reasons))


def params_fingerprint(choice: dict[str, Any]) -> str:
    return f"{choice['engine']}/{choice['safe']}/sma={int(choice['trend_sma'])}/buffer={float(choice['trend_buffer_pct'])}"


def read_lock_once(choice: dict[str, Any], cfg: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    """ONE read of the lock window for the «core» decision, with the criterion already written.

    Order: request_read (token) → load_lock for engine and safe → backtest from the first day of the
    lock window → complete_read with the outcome.
    """
    from tsystem.data.lock_ledger import complete_read, request_read
    from tsystem.data.store import load_lock
    require_validated_backtester(root)
    base = root or ROOT
    if not (base / CRITERION_FILE).exists():
        raise FileNotFoundError("docs/lock_criteria_core.md is missing: the criterion is written BEFORE (step 4).")
    token = request_read(cfg, DECISION, params_fingerprint(choice), "final exam of the core",
                         criterion_text(choice), CRITERION_FILE, root=root)
    data = {t: load_lock(t, cfg, token, root=root) for t in (choice["engine"], choice["safe"])}
    b = core_backtest(choice["engine"], choice["safe"], cfg, data, int(choice["trend_sma"]),
                      float(choice["trend_buffer_pct"]), start=cfg["settings"]["windows"]["lock_start"])
    core, bench = _measures(b["core"], cfg), _measures(b["benchmark"], cfg)
    outcome, reason = evaluate_lock(core, bench, b["switches"])
    complete_read(cfg, token, f"{outcome}: {reason}", root=root)
    log_experiment(cfg, "core:lock_window", "lock", params_fingerprint(choice), outcome, reason, root=root)
    return {"outcome": outcome, "reason": reason, "core": core, "benchmark": bench, "switches": b["switches"]}


STATE_BY_OUTCOME = {"passed": "active", "failed": "out", "not decidable": "observation"}


def apply_outcome(outcome: str, choice: dict[str, Any], root: Path | None = None) -> str:
    """Writes the outcome in the core block ONLY of config/strategies.yaml, keeping the comments.

    passed → engine/safe filled in and state: active; failed → state: out (parameters not
    tweaked); not decidable → state: observation. Returns the state written.
    """
    if outcome not in STATE_BY_OUTCOME:
        raise ValueError(f"Unknown outcome: «{outcome}».")
    path = (root or ROOT) / "config" / "strategies.yaml"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    start = next((i for i, r in enumerate(lines) if r.startswith("core:")), None)
    if start is None:
        raise ValueError("Block «core:» not found in config/strategies.yaml.")
    end = next((i for i in range(start + 1, len(lines)) if lines[i][:1] not in (" ", "\n", "#")), len(lines))
    pending = {"state": STATE_BY_OUTCOME[outcome]}
    if outcome in ("passed", "not decidable"):
        pending.update(engine=choice["engine"], safe=choice["safe"], trend_sma=int(choice["trend_sma"]),
                       trend_buffer_pct=float(choice["trend_buffer_pct"]))
    for i in range(start + 1, end):
        m = re.match(r"^(\s+)(\w+):(\s*)([^#\n]*?)(\s*#.*)?(\n?)$", lines[i])
        if m and m.group(2) in pending:
            value = pending.pop(m.group(2))
            comment = m.group(5) or ""
            lines[i] = f"{m.group(1)}{m.group(2)}: {value}{'  ' + comment.strip() if comment else ''}{m.group(6)}"
    for key, value in pending.items():
        lines.insert(end, f"  {key}: {value}\n")
    path.write_text("".join(lines), encoding="utf-8")
    return STATE_BY_OUTCOME[outcome]


def save_state(step: str, content: dict[str, Any], root: Path | None = None) -> Path:
    """Saves the outcome of a step in reports/core_search_<step>.json (needed by the next step)."""
    folder = (root or ROOT) / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"core_search_{step}.json"
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return path


def load_state(step: str, root: Path | None = None) -> dict[str, Any]:
    path = (root or ROOT) / "reports" / f"core_search_{step}.json"
    if not path.exists():
        raise FileNotFoundError(f"reports/core_search_{step}.json is missing: run step {step[-1]} first.")
    return json.loads(path.read_text(encoding="utf-8"))


__all__ = ["candidate_pairs", "core_backtest", "evaluate_pair", "search_pairs", "core_neighbors",
           "write_criterion", "criterion_text", "evaluate_lock", "read_lock_once", "apply_outcome"]
