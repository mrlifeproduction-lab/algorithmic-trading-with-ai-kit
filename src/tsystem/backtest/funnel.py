"""The validation funnel (prompt 12.3): a sequence of gates, in order.

  G1 minimum checks (seven checks, 12.2)
  G2 neighbor test (12.2)
  G3 doubled costs (12.6)
  G4 walk-forward (12.4)
  G5 Monte Carlo (12.5)
  G6 lock window (13.x, one recorded read)

A strategy goes from the first to the last; at the first gate NOT passed it leaves («rejected»), with
the reason written down. A gate not yet implemented results «not available» and does NOT count as
passed: as long as there is one, the outcome is «in progress», never «admitted».
«Admitted to the funnel» = G1–G5 passed and G6 not yet read: it does NOT mean «validated».
The funnel NEVER reads the lock window.
Later prompts add their gates with register_gate, without touching the rest.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from tsystem.backtest.acceptance import require_validated_backtester
from tsystem.backtest.minimum_checks import PASSED, all_passed, minimum_checks
from tsystem.backtest.validation import neighbors_test, strategy_backtest
from tsystem.config.config import ROOT
from tsystem.learning.experiment_log import log_experiment, trials_for

ORDER = ["G1", "G2", "G3", "G4", "G5", "G6"]
OUTCOMES = ("passed", "failed", "not available")


@dataclass
class Gate:
    """A gate: code (G1…G6), name, whether it is mandatory and the function that evaluates it.

    The function receives the context (dictionary with card, cfg, data, root…) and returns
    {"outcome": one of OUTCOMES, "values": {...}, "thresholds": {...}, "reason": text}.
    """
    code: str
    name: str
    mandatory: bool
    function: Callable[[dict[str, Any]], dict[str, Any]] | None = None


_GATES: dict[str, Gate] = {}


def register_gate(gate: Gate) -> None:
    """Registers (or replaces) a gate. The order always stays G1 → G6."""
    if gate.code not in ORDER:
        raise ValueError(f"Unknown gate code: «{gate.code}». Allowed: {', '.join(ORDER)}.")
    _GATES[gate.code] = gate


def gates() -> list[Gate]:
    """Registered gates, in the order of the funnel."""
    return [_GATES[c] for c in ORDER if c in _GATES]


def _not_available(reason: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def function(_context: dict[str, Any]) -> dict[str, Any]:
        return {"outcome": "not available", "values": {}, "thresholds": {}, "reason": reason}
    return function


# ---------- G1 and G2 ----------

def _g1(context: dict[str, Any]) -> dict[str, Any]:
    r = strategy_backtest(context["card"], context["cfg"], context["data"],
                          signal_functions=context.get("signal_functions"))
    tab = minimum_checks(r, context["cfg"])
    context["backtest"] = r
    failed = tab[tab["outcome"] != PASSED]
    return {"outcome": "passed" if all_passed(tab) else "failed",
            "values": {row["check"]: (row["value"] if not isinstance(row["value"], float)
                                      else round(row["value"], 4)) for _, row in tab.iterrows()},
            "thresholds": dict(zip(tab["check"], tab["threshold"])),
            "reason": "all seven passed" if failed.empty else
            "; ".join(f"{r['check']}: {r['outcome']}" for _, r in failed.iterrows())}


def _g2(context: dict[str, Any]) -> dict[str, Any]:
    out = neighbors_test(context["card"], context["cfg"], context["data"],
                         signal_functions=context.get("signal_functions"), root=context.get("root"))
    return {"outcome": "passed" if out["outcome"] == "hill" else "failed",
            "values": {"neighbor outcome": out["outcome"],
                       "neighbors passed (%)": round(out["pct_neighbors_passed"], 2),
                       "median return/drawdown (% of base)": None if pd.isna(out["median_ratio_pct"])
                       else round(out["median_ratio_pct"], 2), "neighbors tried": out["trials"]},
            "thresholds": out["thresholds"],
            "reason": out["outcome"] + ("" if not out["notes"] else " — " + " ".join(out["notes"]))}


def _g4(context: dict[str, Any]) -> dict[str, Any]:
    """G4 walk-forward (prompt 12.4)."""
    from tsystem.backtest.walkforward import walkforward_test
    out = walkforward_test(context["card"], context["cfg"], context["data"],
                           signal_functions=context.get("signal_functions"), root=context.get("root"))
    worst = out["worst"]
    return {"outcome": "passed" if out["outcome"] == "passed" else "failed",
            "values": {"evaluable segments": out["evaluable"], "segments passed": out["passed"],
                       "passed (%)": round(out["pct_passed"], 2),
                       "worst segment": None if worst is None else
                       f"{worst['start']}→{worst['end']}: {worst['net_return_pct']:.2f}%"},
            "thresholds": out["thresholds"], "reason": out["outcome"]}


def _g5(context: dict[str, Any]) -> dict[str, Any]:
    """G5 Monte Carlo (prompt 12.5)."""
    from tsystem.backtest.montecarlo import montecarlo_test
    out = montecarlo_test(context["card"], context["cfg"], context["data"],
                          signal_functions=context.get("signal_functions"), root=context.get("root"))
    sim = out["sim"] or {}
    return {"outcome": "passed" if out["outcome"] == "passed" else "failed",
            "values": {"trades": out["n_trades"], "drawdown p95 (%)": round(sim.get("dd_p95", float("nan")), 2),
                       "positive samples (%)": round(sim.get("positive_pct", float("nan")), 2),
                       "worst drawdown tested (%)": round(out["worst_dd_tested"], 2)},
            "thresholds": out["thresholds"], "reason": out["outcome"] + " — " + out["assumption"]}


def _g3(context: dict[str, Any]) -> dict[str, Any]:
    """G3 doubled costs (prompt 12.6)."""
    from tsystem.backtest.stress import cost_stress_test
    out = cost_stress_test(context["card"], context["cfg"], context["data"],
                           signal_functions=context.get("signal_functions"), root=context.get("root"))
    breakeven = out["breakeven_multiplier"]
    return {"outcome": out["outcome"],
            "values": {"break-even cost (multiplier)": round(breakeven, 3) if isinstance(breakeven, float)
                       else breakeven, "same number of trades": out["same_trades"]},
            "thresholds": out["thresholds"], "reason": out["reason"]}


register_gate(Gate("G1", "minimum checks", True, _g1))
register_gate(Gate("G2", "neighbor test", True, _g2))
register_gate(Gate("G3", "doubled costs", True, _g3))
register_gate(Gate("G4", "walk-forward", True, _g4))
register_gate(Gate("G5", "Monte Carlo", True, _g5))


def _g6(context: dict[str, Any]) -> dict[str, Any]:
    """G6 lock window (prompt 13.2). It NEVER reads the lock window.

    It only reports the outcome of a read ALREADY recorded in the access ledger (the read
    is done with scripts/run_satellite_search.py --step D, after the criterion and the consent). If no
    read is recorded, G6 stays «not available»: otherwise every run of the funnel
    would consume a read.
    """
    from tsystem.backtest.satellite_search import lock_outcome
    text = lock_outcome(context["cfg"], context["card"]["id"], context.get("root"))
    if text is None or text == "in progress":
        return {"outcome": "not available", "values": {}, "thresholds": {},
                "reason": "no recorded read of the lock window (it is read once, in 13.2)"}
    if text.startswith("passed"):
        outcome = "passed"
    elif text.startswith("failed"):
        outcome = "failed"
    else:
        outcome = "not available"  # «not decidable»: stays on the bench
    return {"outcome": outcome, "values": {"recorded read": text}, "thresholds": {}, "reason": text}


register_gate(Gate("G6", "lock window", True, _g6))


# ---------- run ----------

@dataclass
class FunnelReport:
    strategy: str
    gates: list[dict[str, Any]] = field(default_factory=list)
    outcome: str = "in progress"
    exit_gate: str | None = None
    reason: str = ""
    trials: int = 0
    date: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"strategy": self.strategy, "date": self.date, "outcome": self.outcome, "exit_gate": self.exit_gate,
                "reason": self.reason, "trials": self.trials, "gates": self.gates}


def _final_outcome(gate_rows: list[dict[str, Any]]) -> tuple[str, str | None, str]:
    """Outcome of the funnel from the rows of the gates run."""
    for c in gate_rows:
        if c["outcome"] == "failed":
            return "rejected", c["code"], c["reason"]
    outcomes = {c["code"]: c["outcome"] for c in gate_rows}
    mandatory = [g.code for g in gates() if g.mandatory]
    before_g6 = [c for c in mandatory if c != "G6"]
    if all(outcomes.get(c) == "passed" for c in before_g6):
        if outcomes.get("G6") == "passed":
            return "validated (G1–G6 passed)", None, "all gates passed, lock window included"
        return "admitted to the funnel", None, "G1–G5 passed; G6 (lock window) not yet read"
    missing = [c for c in before_g6 if outcomes.get(c) != "passed"]
    return "in progress", None, f"gates not available or not run: {', '.join(missing)}"


def run_funnel(strategy_id: str, cfg: dict[str, Any], up_to: str | None = None, *,
               strategy: dict[str, Any] | None = None, data: dict[str, pd.DataFrame] | None = None,
               signal_functions: dict[str, Callable] | None = None, root: Path | None = None,
               log: bool = True) -> FunnelReport:
    """Runs the registered gates in order, stopping at the first one not passed.

    strategy: the card (if missing, strategy_id is looked up in the registry). data: prices per ticker
    (if missing they are read with store.load_selection: never the lock window). up_to: last
    gate to run (for example "G2"). Requires the backtester acceptance test.
    """
    require_validated_backtester(root)
    if up_to is not None and up_to not in ORDER:
        raise ValueError(f"up_to must be one of {', '.join(ORDER)}.")
    if strategy is None:
        from tsystem.strategies.registry import load_strategies
        _, sleeves = load_strategies(cfg)
        found = [s.info for s in sleeves if s.info["id"] == strategy_id]
        if not found:
            raise ValueError(f"The strategy «{strategy_id}» is not in the registry.")
        strategy = found[0]
    if not strategy.get("tickers"):
        raise ValueError(f"The strategy «{strategy_id}» has no tickers filled in: the funnel does not run.")
    if data is None:
        from tsystem.data.store import load_selection
        data = {t: load_selection(t, cfg, root=root) for t in strategy["tickers"]}
    context = {"card": strategy, "cfg": cfg, "data": data, "signal_functions": signal_functions,
               "root": root}
    report = FunnelReport(strategy=strategy_id, date=datetime.now().isoformat(timespec="seconds"))
    for gate in gates():
        result = gate.function(context) if gate.function else _not_available("not implemented")(context)
        if result["outcome"] not in OUTCOMES:
            raise ValueError(f"{gate.code}: outcome not allowed «{result['outcome']}».")
        report.gates.append({"code": gate.code, "name": gate.name, "mandatory": gate.mandatory, **result})
        if result["outcome"] == "failed" or gate.code == up_to:
            break
    report.outcome, report.exit_gate, report.reason = _final_outcome(report.gates)
    if log:
        log_experiment(cfg, f"{strategy_id}:funnel", "selection", f"up to {up_to or 'G6'}", report.outcome,
                       report.reason[:200], root=root)
    report.trials = trials_for(cfg, strategy_id, root=root)
    return report


def record_validation(report: FunnelReport, root: Path | None = None) -> Path:
    """Appends a row to docs/validation.md (creates the file with the header if missing)."""
    path = (root or ROOT) / "docs" / "validation.md"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(VALIDATION_HEADER, encoding="utf-8")
    reason = report.reason.replace("|", "/").replace("\n", " ")
    with path.open("a", encoding="utf-8") as f:
        f.write(f"| {report.date} | {report.strategy} | {report.outcome} | {report.exit_gate or '—'} | "
                f"{reason} | {report.trials} |\n")
    return path


def save_json(report: FunnelReport, path: Path) -> None:
    path.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False, default=str), encoding="utf-8")


VALIDATION_HEADER = """# Validation log

One row for each run of the funnel (prompt 12.3), added by `scripts/run_funnel.py`.
«Admitted to the funnel» means G1–G5 passed and lock window not yet read: it does NOT mean
«validated». The more trials you run, the easier it is to find by chance a result that looks good.

| Date | Strategy | Outcome | Exit gate | Reason | Trials |
|---|---|---|---|---|---|
"""
