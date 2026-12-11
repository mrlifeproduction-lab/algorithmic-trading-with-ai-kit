"""Acceptance test of the backtester on synthetic prices (prompt 11.3).

The success intervals are in docs/backtester_acceptance.md, written BEFORE running the tests.
Single source of truth for the parameters: the PARAMETERS constant below, quoted in the document.
If a test fails, the backtester is fixed, NEVER the interval.

«Validated» means that the engine computes what it declares, NOT that the strategies work.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.backtest.engine import Component, run_backtest
from tsystem.backtest.metrics import NotComputable, profit_factor
from tsystem.backtest.synthetic import hold_weights, planted_edge, random_walk, spaced_events

ROOT = Path(__file__).resolve().parents[3]

PARAMETERS: dict[str, Any] = {
    "n_days": 4000, "daily_vol": 0.01, "hold_days": 5, "extra_daily_return": 0.004, "n_events": 200,
    "weight": 0.9, "cost_per_side_pct": 0.05, "capital": 100_000.0,
    "seed_a": 11, "seeds_b": list(range(1000, 1030)), "seed_c": 7,
    "max_high_pf_share_b": 0.10, "pf_threshold_b": 1.5, "min_z_c": 10.0,
}

# Intervals derived in the document (same numbers, computed here from the same formulas)
_c = PARAMETERS["cost_per_side_pct"] / 100
_gross_a = (1 + PARAMETERS["extra_daily_return"]) ** PARAMETERS["hold_days"] - 1
_se = PARAMETERS["daily_vol"] * math.sqrt(PARAMETERS["hold_days"]) / math.sqrt(PARAMETERS["n_events"])
EXPECTED_A = 100 * (_gross_a - _c * (2 + _gross_a))
INTERVAL_A = (EXPECTED_A - 300 * _se, EXPECTED_A + 300 * _se)
EXPECTED_B = -100 * 2 * _c
_se_b = _se / math.sqrt(len(PARAMETERS["seeds_b"]))
INTERVAL_B = (EXPECTED_B - 300 * _se_b, EXPECTED_B + 300 * _se_b)

FINGERPRINTED_FILES = ["src/tsystem/backtest/engine.py", "src/tsystem/backtest/costs.py",
                       "src/tsystem/backtest/metrics.py", "src/tsystem/signals/rules.py"]
MSG_NOT_VALIDATED = ("The backtester has not been validated or it changed after validation: run prompt 11.3 "
                     "(python scripts/run_acceptance.py).")


class BacktesterNotValidated(RuntimeError):
    """The acceptance test is missing, failed, or the engine files changed."""


def _acceptance_cfg(cfg: dict[str, Any]) -> dict[str, Any]:
    c = copy.deepcopy(cfg)
    c["settings"]["costs"]["cost_per_side_pct"] = PARAMETERS["cost_per_side_pct"]
    c["settings"]["backtest"]["whole_shares"] = False
    c["settings"]["account"]["starting_capital"] = PARAMETERS["capital"]
    return c


def _events(seed: int) -> np.ndarray:
    p = PARAMETERS
    return spaced_events(p["n_days"], p["n_events"], p["hold_days"] + 2, seed, first=1,
                         last_margin=p["hold_days"] + 2)


def _series_a() -> tuple[pd.DataFrame, np.ndarray, pd.DataFrame]:
    p = PARAMETERS
    events = _events(p["seed_a"])
    prices, signals = planted_edge(p["n_days"], p["daily_vol"], events, p["hold_days"],
                                   p["extra_daily_return"], p["seed_a"])
    weights = hold_weights(signals, p["hold_days"], p["weight"]).to_frame("SYN")
    return prices, events, weights


def test_a(cfg: dict[str, Any]) -> dict[str, Any]:
    """Planted edge: the mean of net_return_pct must fall inside interval A."""
    c = _acceptance_cfg(cfg)
    prices, _, weights = _series_a()
    r = run_backtest([Component("a", weights)], {"SYN": prices}, c)
    mean = float(r.trades["net_return_pct"].mean())
    reasons_ok = bool((r.trades["exit_reason"] == "signal").all())
    ok = INTERVAL_A[0] <= mean <= INTERVAL_A[1] and len(r.trades) == PARAMETERS["n_events"] and reasons_ok
    return {"test": "A", "name": "planted edge", "passed": ok, "value": mean,
            "expected": EXPECTED_A, "interval": list(INTERVAL_A), "n_trades": len(r.trades),
            "all_closed_by_signal": reasons_ok}


def test_b(cfg: dict[str, Any]) -> dict[str, Any]:
    """Pure noise over 30 seeds: mean of the means inside interval B, few high profit factors."""
    c = _acceptance_cfg(cfg)
    p = PARAMETERS
    means, high_pf = [], 0
    for seed in p["seeds_b"]:
        prices = random_walk(p["n_days"], p["daily_vol"], seed)
        signals = pd.Series(0, index=prices.index)
        signals.iloc[_events(seed + 5000)] = 1
        weights = hold_weights(signals, p["hold_days"], p["weight"]).to_frame("SYN")
        r = run_backtest([Component("b", weights)], {"SYN": prices}, c)
        means.append(float(r.trades["net_return_pct"].mean()))
        pf = profit_factor(r.trades)
        if not isinstance(pf, NotComputable) and pf > p["pf_threshold_b"]:
            high_pf += 1
    mean = float(np.mean(means))
    share = high_pf / len(p["seeds_b"])
    ok = INTERVAL_B[0] <= mean <= INTERVAL_B[1] and share <= p["max_high_pf_share_b"]
    return {"test": "B", "name": "pure noise (30 seeds)", "passed": ok, "value": mean, "expected": EXPECTED_B,
            "interval": list(INTERVAL_B), "seeds_with_high_pf": high_pf,
            "limit_seeds_high_pf": int(p["max_high_pf_share_b"] * len(p["seeds_b"]))}


def _cheating_signal(df: pd.DataFrame) -> pd.Series:
    """Weight 0.9 at the close of t if the close of t+1 will be higher: IT USES THE FUTURE (on purpose)."""
    rises = (df["close"].shift(-1) > df["close"]).astype(float)
    return rises * PARAMETERS["weight"]


def _guard() -> Callable[..., None]:
    path = ROOT / "tests" / "helpers.py"
    spec = importlib.util.spec_from_file_location("helpers_acceptance", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.assert_no_lookahead


def test_c(cfg: dict[str, Any]) -> dict[str, Any]:
    """Cheating signal: result too good (z >= threshold) AND refused by the look-ahead guard."""
    c = _acceptance_cfg(cfg)
    p = PARAMETERS
    prices = random_walk(p["n_days"], p["daily_vol"], p["seed_c"])
    weights = _cheating_signal(prices).to_frame("SYN")
    r = run_backtest([Component("c", weights)], {"SYN": prices}, c)
    t = r.trades
    position = {d: i for i, d in enumerate(prices.index)}
    duration = np.array([position[u] - position[e] for e, u in zip(t["entry_date"], t["exit_date"])])
    duration = np.maximum(duration, 1)
    mean = float(t["net_return_pct"].mean())
    z = mean / (100 * p["daily_vol"] * math.sqrt(duration.mean()) / math.sqrt(len(t)))
    try:
        dates = prices.index[np.linspace(300, p["n_days"] - 10, 40).astype(int)]
        _guard()(_cheating_signal, prices, dates)
        refused = False
    except AssertionError:
        refused = True
    ok = z >= p["min_z_c"] and refused
    return {"test": "C", "name": "cheating signal", "passed": ok, "z_value": z, "z_threshold": p["min_z_c"],
            "net_mean_pct": mean, "n_trades": len(t), "guard_refuses_it": refused}


def test_d(cfg: dict[str, Any]) -> dict[str, Any]:
    """Accounting identity, price scale, doubled costs, no signal."""
    c = _acceptance_cfg(cfg)
    prices, events, weights = _series_a()
    base = run_backtest([Component("a", weights)], {"SYN": prices}, c)
    identity = bool(abs(base.equity.iloc[-1] - (base.initial_capital + base.trades["net_profit"].sum())) < 1e-6)

    scaled = prices.copy()
    scaled[["open", "high", "low", "close"]] *= 10
    r10 = run_backtest([Component("a", weights)], {"SYN": scaled}, c)
    scale = (np.allclose(r10.equity / r10.initial_capital, base.equity / base.initial_capital, rtol=1e-9, atol=0)
             and np.allclose(r10.trades["net_return_pct"], base.trades["net_return_pct"], rtol=1e-9, atol=1e-12))

    cc = PARAMETERS["cost_per_side_pct"] / 100
    one_weight = pd.DataFrame({"SYN": 0.0}, index=prices.index)
    e0 = int(events[0])
    one_weight.iloc[e0:e0 + PARAMETERS["hold_days"], 0] = PARAMETERS["weight"]
    r1 = run_backtest([Component("a", one_weight)], {"SYN": prices}, c).trades.iloc[0]
    r2 = run_backtest([Component("a", one_weight)], {"SYN": prices}, c, cost_multiplier=2).trades.iloc[0]
    gross = r1["exit_price"] / r1["entry_price"] - 1
    expected_cost_2 = cc * 2 * r2["shares"] * (r2["entry_price"] + r2["exit_price"])
    drop = (r1["net_return_pct"] - r2["net_return_pct"]) / 100
    double_costs_one = bool(abs(r2["costs"] - expected_cost_2) < 1e-9 * max(1.0, expected_cost_2)
                            and abs(drop - cc * (2 + gross)) < 1e-9)
    r_double = run_backtest([Component("a", weights)], {"SYN": prices}, c, cost_multiplier=2)
    cost_ratio = r_double.total_costs / base.total_costs
    costs_not_exactly_double = abs(cost_ratio - 2) > 1e-9

    flat = run_backtest([Component("a", weights * 0)], {"SYN": prices}, c)
    no_signal = bool((flat.equity == flat.initial_capital).all() and flat.trades.empty
                     and flat.total_costs == 0)
    ok = identity and scale and double_costs_one and costs_not_exactly_double and no_signal
    return {"test": "D", "name": "identity and invariances", "passed": ok, "accounting_identity": identity,
            "price_scale_x10": scale, "double_costs_one_trade": double_costs_one,
            "total_costs_ratio_x2": cost_ratio, "total_costs_not_exactly_double": costs_not_exactly_double,
            "no_signal_flat_equity": no_signal}


def test_e(cfg: dict[str, Any]) -> dict[str, Any]:
    """Timing: entry at the open of the day after the event, exit at the open of day event+h+1."""
    c = _acceptance_cfg(cfg)
    prices, events, weights = _series_a()
    r = run_backtest([Component("a", weights)], {"SYN": prices}, c)
    h = PARAMETERS["hold_days"]
    wrong = 0
    for e, (_, t) in zip(sorted(events), r.trades.sort_values("entry_date").iterrows()):
        expected_in, expected_out = prices.index[e + 1], prices.index[e + h + 1]
        if not (t["entry_date"] == expected_in and t["entry_price"] == prices.at[expected_in, "open"]
                and t["exit_date"] == expected_out and t["exit_price"] == prices.at[expected_out, "open"]):
            wrong += 1
    ok = wrong == 0 and len(r.trades) == len(events)
    return {"test": "E", "name": "timing", "passed": ok, "trades_checked": len(r.trades),
            "trades_with_wrong_timing": wrong}


def fingerprints(root: Path | None = None) -> dict[str, str]:
    """SHA-256 of the engine and signal files."""
    root = root or ROOT
    result = {}
    for rel in FINGERPRINTED_FILES:
        path = root / rel
        if not path.exists():
            raise BacktesterNotValidated(f"Missing file: {rel}. {MSG_NOT_VALIDATED}")
        result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _write_md_report(outcomes: list[dict[str, Any]], all_ok: bool, fps: dict[str, str]) -> str:
    lines = ["# Backtester acceptance report", "",
             f"Date (UTC): {datetime.now(timezone.utc):%Y-%m-%d %H:%M}", "",
             f"**Overall outcome: {'VALIDATED' if all_ok else 'NOT VALIDATED'}**", "",
             "Synthetic prices; intervals written beforehand in docs/backtester_acceptance.md.", "",
             "| Test | Name | Outcome | Values |", "|---|---|---|---|"]
    for e in outcomes:
        values = "; ".join(f"{k}: {v:.4f}" if isinstance(v, float) else f"{k}: {v}"
                           for k, v in e.items() if k not in ("test", "name", "passed"))
        lines.append(f"| {e['test']} | {e['name']} | {'passed' if e['passed'] else 'NOT passed'} | {values} |")
    lines += ["", "SHA-256 fingerprints of the validated files:", ""]
    lines += [f"- `{k}`: `{v}`" for k, v in fps.items()]
    lines += ["", "«Validated» means that the engine computes what it declares, not that the strategies work."]
    return "\n".join(lines) + "\n"


def run_acceptance(cfg: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    """Runs A–E, saves the reports in reports/ and the state in state/backtester_validated.json."""
    root = root or ROOT
    outcomes = [test_a(cfg), test_b(cfg), test_c(cfg), test_d(cfg), test_e(cfg)]
    all_ok = all(e["passed"] for e in outcomes)
    fps = fingerprints(root)
    report = {"date_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "passed": all_ok,
              "parameters": PARAMETERS, "outcomes": outcomes, "fingerprints": fps}
    (root / "reports").mkdir(exist_ok=True)
    (root / "state").mkdir(exist_ok=True)
    text = json.dumps(report, indent=2, ensure_ascii=False, default=str)
    (root / "reports" / "backtester_acceptance.json").write_text(text, encoding="utf-8")
    (root / "reports" / "backtester_acceptance.md").write_text(_write_md_report(outcomes, all_ok, fps),
                                                                encoding="utf-8")
    (root / "state" / "backtester_validated.json").write_text(text, encoding="utf-8")
    return report


def require_validated_backtester(root: Path | None = None) -> None:
    """Clear error if the acceptance test is missing, failed, or the files changed after it."""
    root = root or ROOT
    state = root / "state" / "backtester_validated.json"
    if not state.exists():
        raise BacktesterNotValidated(MSG_NOT_VALIDATED)
    try:
        data = json.loads(state.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BacktesterNotValidated(f"Acceptance state unreadable. {MSG_NOT_VALIDATED}") from exc
    if not data.get("passed"):
        raise BacktesterNotValidated(f"The last acceptance test was NOT passed. {MSG_NOT_VALIDATED}")
    if data.get("fingerprints") != fingerprints(root):
        raise BacktesterNotValidated(MSG_NOT_VALIDATED)


def backtester_validated(root: Path | None = None) -> bool:
    """True if the acceptance test is valid for the current version of the code."""
    try:
        require_validated_backtester(root)
        return True
    except BacktesterNotValidated:
        return False
