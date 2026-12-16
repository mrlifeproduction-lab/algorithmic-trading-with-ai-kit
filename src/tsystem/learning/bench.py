"""Bench and rotation (prompt 17.2): who may replace a sleeve that leaves, and how it enters.

When a sleeve is in state «review» or «out», one of the sleeves on the BENCH (bench: true: they passed the funnel but
found no seat, prompt 13.2) may take its place. Never by force: if nobody satisfies the written rules, the seat stays
empty and that share of the account stays in cash.

THE FIVE CHECKS (in this order; every candidate is a PAIR «<strategy>@<TICKER>» as in 13.2):
  a) ticker      no other sleeve of the account already uses the ticker (the leaving sleeve does not count);
  b) correlation the correlation of daily profits (selection window) with each sleeve that stays does not exceed
                 selection.max_sleeve_corr;
  c) improvement the account with the candidate in place of the leaving sleeve improves return/drawdown by at least
                 selection.min_improvement_pct (leaving sleeve in «review»); if it is «out», the account with the
                 candidate must simply be better than the account without it;
  d) gates       G1–G5 of the funnel are still passed (same thresholds);
  e) ledger      the candidate is not suspended, not «out», not «burned» and its lock window was not read yet.
Checks a and e are cheap and always run. Checks b, c and d (backtests, funnel trials) run only if all the previous
ones passed: otherwise the report says «not run» and why. Every attempt is logged in docs/experiments.csv.

THE LOCK WINDOW IS NEVER READ HERE. propose_replacement works on the selection window only. The final exam of the
proposed candidate (gate G6) is done by scripts/apply_rotation.py, once, with the criterion written first and your
«go ahead» (same rules as 13.2). Coverage of each check is declared in the report.

GRADUAL ENTRY: the new sleeve starts with a fraction of its size (rotation.entry_size_factor) for
rotation.ramp_sessions sessions. The factor can only REDUCE the size. See execution/state.set_ramp and the pipeline.
"""
from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.backtest import satellite_search as ss
from tsystem.backtest.engine import BacktestResult, Component
from tsystem.config.config import ROOT
from tsystem.execution import state as st
from tsystem.learning.experiment_log import log_experiment

CHECKS = ("a", "b", "c", "d", "e")
CHECK_NAMES = {"a": "ticker not already used", "b": "correlation with the sleeves that stay",
               "c": "improvement of the account", "d": "gates G1-G5 of the funnel", "e": "not suspended, not burned"}
LEAVING_STATES = ("review", "out")
ON_STATES = ("active", "observation", "review")
CONFIRM_READ = "READ THE LOCK WINDOW ONCE FOR {card}"
CONFIRM_APPLY = "REPLACE {out} WITH {card}"


class BenchError(RuntimeError):
    """The proposal cannot be built (wrong state, missing data): a clear message, no guess."""


# ---------------------------------------------------------------- registry helpers

def _infos(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    from tsystem.strategies.registry import load_strategies
    _, sleeves = load_strategies(cfg)
    return [s.info for s in sleeves]


def pair_cards(cfg: dict[str, Any], strategy_ids: set[str] | None = None) -> list[dict[str, Any]]:
    """One card «<id>@<TICKER>» for each pair (sleeve, ticker), in ANY state (13.2 skips «out»; here we need it)."""
    cards = []
    for info in _infos(cfg):
        if strategy_ids is not None and info["id"] not in strategy_ids:
            continue
        for t in info.get("tickers") or []:
            card = copy.deepcopy(info)
            card.update(id=f"{info['id']}@{t}", strategy=info["id"], ticker=t, tickers=[t])
            cards.append(card)
    return cards


def find_card(cfg: dict[str, Any], card_id: str) -> dict[str, Any]:
    cards = {c["id"]: c for c in pair_cards(cfg)}
    if card_id not in cards:
        raise BenchError(f"Card «{card_id}» not found in config/strategies.yaml (format <strategy>@<TICKER>).")
    return cards[card_id]


# ---------------------------------------------------------------- the report

@dataclass
class RotationReport:
    out_id: str
    out_state: str
    candidates: list[dict[str, Any]] = field(default_factory=list)   # one per pair
    proposed: str | None = None
    notes: list[str] = field(default_factory=list)
    lock_reads: int = 0
    selection_end: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"out_id": self.out_id, "out_state": self.out_state, "proposed": self.proposed,
                "candidates": self.candidates, "notes": self.notes, "lock_reads": self.lock_reads,
                "selection_end": self.selection_end}

    def by_strategy(self) -> dict[str, list[dict[str, Any]]]:
        """Pairs grouped by satellite: the state is reported PER SATELLITE (13.2: the funnel works per pair)."""
        grouped: dict[str, list[dict[str, Any]]] = {}
        for c in self.candidates:
            grouped.setdefault(c["strategy"], []).append(c)
        return grouped


def _check(code: str, passed: bool | None, reason: str, covers: str) -> dict[str, Any]:
    return {"code": code, "name": CHECK_NAMES[code], "passed": passed, "reason": reason, "covers": covers}


def _not_run(code: str, why: str) -> dict[str, Any]:
    return _check(code, None, f"not run: {why}", "—")


# ---------------------------------------------------------------- data and components

def _load_data(cfg: dict[str, Any], tickers: set[str], root: Path | None) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    from tsystem.data.store import load_selection
    data, missing = {}, {}
    for t in sorted(tickers):
        try:
            data[t] = load_selection(t, cfg, root=root)
        except Exception as exc:  # noqa: BLE001 - any data problem becomes a clear reason, never a guess
            missing[t] = f"{type(exc).__name__}: {exc}"
    return data, missing


def _rdd(result: BacktestResult | None, cfg: dict[str, Any]) -> float:
    return math.nan if result is None else ss._rdd(result, cfg)


def _account(components: list[Component], cfg: dict[str, Any], data: dict[str, pd.DataFrame]) -> BacktestResult | None:
    return ss.account_backtest(components, cfg, data) if components else None


def _improvement(candidate: float, reference: float) -> float:
    """Relative improvement in %. Reference missing or zero: infinite if the candidate is positive, otherwise not defined."""
    if math.isnan(candidate):
        return math.nan
    if math.isnan(reference) or reference == 0:
        return math.inf if candidate > 0 else math.nan
    return (candidate - reference) / abs(reference) * 100


def _suspended(cfg: dict[str, Any], root: Path | None) -> list[str]:
    path = (root or ROOT) / cfg["settings"]["execution"]["state_path"]
    if not path.exists():
        return []
    try:
        return st.suspended_components(st.load_state(path))
    except st.StateError:
        return []


# ---------------------------------------------------------------- the proposal

def propose_replacement(cfg: dict[str, Any], out_id: str, data: dict[str, pd.DataFrame] | None = None,
                        signal_functions: ss.SignalFunctions | None = None, root: Path | None = None,
                        log: bool = True) -> RotationReport:
    """Examines the bench for the leaving sleeve «out_id» (state review or out). Reads no lock window, changes no file."""
    from tsystem.backtest.acceptance import require_validated_backtester
    from tsystem.backtest.funnel import run_funnel
    from tsystem.data.lock_ledger import lock_summary
    require_validated_backtester(root)
    infos = {i["id"]: i for i in _infos(cfg)}
    if out_id not in infos:
        raise BenchError(f"Sleeve «{out_id}» not found in config/strategies.yaml.")
    out_state = infos[out_id].get("state")
    if out_state not in LEAVING_STATES:
        raise BenchError(f"Sleeve «{out_id}» is in state «{out_state}»: only a sleeve in review or out can be replaced.")
    sel = cfg["settings"]["selection"]
    max_corr, min_impr = float(sel["max_sleeve_corr"]), float(sel["min_improvement_pct"])
    stay_ids = {i for i, info in infos.items() if i != out_id and info.get("enabled") and info.get("state") in ON_STATES}
    bench_ids = {i for i, info in infos.items() if info.get("bench") and i != out_id}
    stay_cards = pair_cards(cfg, stay_ids)
    out_cards = pair_cards(cfg, {out_id})
    cand_cards = pair_cards(cfg, bench_ids)
    report = RotationReport(out_id=out_id, out_state=out_state, selection_end=str(cfg["settings"]["windows"]["selection_end"]))
    if not cand_cards:
        report.notes.append("The bench is empty (no sleeve with bench: true and tickers filled in): no replacement. "
                            "That share of the account stays in cash.")
        return report
    core = (cfg.get("strategies") or {}).get("core") or {}
    needed = {t for c in stay_cards + out_cards + cand_cards for t in c["tickers"]}
    if core.get("state") in ("active", "observation") and core.get("engine") and core.get("safe"):
        needed |= {str(core["engine"]).upper(), str(core["safe"]).upper()}
    missing: dict[str, str] = {}
    if data is None:
        data, missing = _load_data(cfg, needed, root)
    else:
        missing = {t: "prices not provided" for t in needed if t not in data}
    for c in stay_cards + out_cards:
        if c["ticker"] in missing:
            raise BenchError(f"Prices of {c['ticker']} (sleeve {c['strategy']}) are missing: {missing[c['ticker']]}. "
                             "The comparison cannot be built, and when in doubt there is no replacement.")
    core_c = ss.core_component(cfg, data) if not ({str(core.get('engine')).upper(), str(core.get('safe')).upper()} & set(missing)) else None
    base = [core_c] if core_c is not None else []
    stay = [ss.sleeve_component(c, cfg, data, signal_functions) for c in stay_cards]
    leaving = [ss.sleeve_component(c, cfg, data, signal_functions) for c in out_cards]
    without = base + stay
    reference = without + (leaving if out_state == "review" else [])
    ref_rdd = _rdd(_account(reference, cfg, data), cfg)
    report.notes.append(f"Reference account for check c: {'core + sleeves that stay + the leaving sleeve (review)' if out_state == 'review' else 'core + sleeves that stay (the leaving sleeve is out)'}; "
                        f"return/drawdown {ref_rdd:.4g}." if not math.isnan(ref_rdd) else
                        "Reference account for check c: return/drawdown not computable (no trades or no components).")
    ledger = lock_summary(cfg, root)
    burned = set(ledger["decisions_burned"])
    already_read = {d["decision_id"] for d in ledger["decisions_read"]}
    suspended = set(_suspended(cfg, root))
    taken = {t for c in stay_cards for t in c["tickers"]}
    selection_cover = f"selection window up to {report.selection_end}"
    for card in cand_cards:
        cid = card["id"]
        checks: list[dict[str, Any]] = []
        row = {"card": cid, "strategy": card["strategy"], "ticker": card["ticker"], "improvement_pct": math.nan,
               "max_correlation": math.nan, "eligible": False, "checks": checks}
        # a) ticker
        if card["ticker"] in taken:
            checks.append(_check("a", False, f"{card['ticker']} is already used by a sleeve of the account (one sleeve per ticker)",
                                 "strategies.yaml today"))
        else:
            checks.append(_check("a", True, f"{card['ticker']} is free", "strategies.yaml today"))
        # e) cheap: computed now, placed last in the list
        decision = ss.DECISION_PREFIX + cid
        problems = []
        if card.get("state") == "out":
            problems.append("its state is «out»")
        if card["strategy"] in suspended:
            problems.append("it is suspended in the state file")
        if decision in burned:
            problems.append("its lock window is BURNED")
        if decision in already_read:
            problems.append("its lock window was already read once: it cannot be read again")
        e_check = _check("e", not problems, "; ".join(problems) if problems else "not suspended, not burned, lock window never read",
                         "access ledger and state file today")

        def finish(rest_reason: str | None = None) -> None:
            codes = {c["code"] for c in checks}
            for code in ("b", "c", "d"):
                if code not in codes:
                    checks.append(_not_run(code, rest_reason or "an earlier check failed"))
            checks.append(e_check)
            checks.sort(key=lambda c: CHECKS.index(c["code"]))
            row["eligible"] = all(c["passed"] is True for c in checks)
            report.candidates.append(row)
            if log:
                log_experiment(cfg, f"{cid}:rotation", "selection", f"replace {out_id} ({out_state})",
                               "eligible" if row["eligible"] else "not eligible",
                               "; ".join(f"{c['code']}={c['passed']}" for c in checks), root=root)

        if not checks[0]["passed"]:
            finish("check a failed")
            continue
        if card["ticker"] in missing:
            for code in ("b", "c", "d"):
                checks.append(_check(code, False, f"prices of {card['ticker']} missing: {missing[card['ticker']]}", "—"))
            finish()
            continue
        try:
            cand = ss.sleeve_component(card, cfg, data, signal_functions)
        except (KeyError, NotImplementedError) as exc:
            checks.append(_check("b", False, f"the card cannot be built: {exc} (the card needs the field «type»)", "—"))
            finish("the card cannot be built")
            continue
        # b) correlation
        result = ss.account_backtest(without + [cand], cfg, data)
        corr = ss._max_correlation(result.pnl_by_component, cid, [c["id"] for c in stay_cards])
        row["max_correlation"] = corr
        if not math.isnan(corr) and corr > max_corr:
            checks.append(_check("b", False, f"correlation {corr:.2f} above the limit {max_corr:g}", selection_cover))
        else:
            checks.append(_check("b", True, "no sleeve that stays to compare with (correlation not defined)" if math.isnan(corr)
                                 else f"correlation {corr:.2f}, limit {max_corr:g}", selection_cover))
        # c) improvement
        if checks[-1]["passed"]:
            rdd = ss._rdd(result, cfg)
            impr = _improvement(rdd, ref_rdd)
            row["improvement_pct"] = impr
            if out_state == "review":
                ok = not math.isnan(impr) and impr >= min_impr
                why = (f"improvement {impr:.1f} % against the leaving sleeve, minimum {min_impr:g} %" if not math.isnan(impr)
                       else "improvement not computable")
            else:
                ok = not math.isnan(rdd) and (math.isnan(ref_rdd) and rdd > 0 or rdd > ref_rdd)
                why = (f"account return/drawdown {rdd:.4g} against {ref_rdd:.4g} without the leaving sleeve" if not math.isnan(rdd)
                       else "return/drawdown not computable")
            checks.append(_check("c", ok, why, selection_cover))
        else:
            checks.append(_not_run("c", "check b failed"))
        # d) gates G1-G5
        if checks[-1]["passed"]:
            f = run_funnel(cid, cfg, up_to="G5", strategy=card, data={card["ticker"]: data[card["ticker"]]},
                           signal_functions=signal_functions, root=root, log=log)
            gates_ok = f.outcome.startswith("admitted") or f.outcome.startswith("validated")
            checks.append(_check("d", gates_ok, f"{f.outcome}: {f.reason}",
                                 f"selection window up to {report.selection_end}; the data after it is the lock window and is not read"))
        else:
            checks.append(_not_run("d", "an earlier check failed"))
        finish()
    report.lock_reads = int(ledger["reads"])
    eligible = [c for c in report.candidates if c["eligible"]]
    if eligible:
        best = max(eligible, key=lambda c: (math.inf if math.isinf(c["improvement_pct"]) else
                                            (-math.inf if math.isnan(c["improvement_pct"]) else c["improvement_pct"])))
        report.proposed = best["card"]
        if len(eligible) > 1:
            report.notes.append("Several candidates are eligible: the one with the largest improvement is proposed "
                                f"({best['card']}); the others: {', '.join(c['card'] for c in eligible if c is not best)}.")
    else:
        report.notes.append("No replacement: nobody satisfies all the written rules. The seat stays empty and that share "
                            "of the account stays in cash. An empty seat is a legitimate option.")
    report.notes.append("Nothing was changed and the lock window was NOT read. The final exam (G6) is done only with "
                        "scripts/apply_rotation.py, after the criterion and your go-ahead.")
    return report


# ---------------------------------------------------------------- report files

def _mark(c: dict[str, Any]) -> str:
    return {True: "PASSED", False: "FAILED", None: "NOT RUN"}[c["passed"]]


def report_markdown(rep: RotationReport) -> str:
    lines = [f"# Rotation proposal for {rep.out_id} (state: {rep.out_state})", "",
             f"**Proposed replacement:** {rep.proposed or 'no replacement'}", ""]
    for strategy, cards in rep.by_strategy().items():
        verdict = "eligible" if any(c["eligible"] for c in cards) else "not eligible"
        lines += [f"## Satellite {strategy}: {verdict}", ""]
        for c in cards:
            lines += [f"### {c['card']}", "", "| Check | Outcome | Reason | Covers |", "|---|---|---|---|"]
            for k in c["checks"]:
                lines.append(f"| {k['code']}) {k['name']} | {_mark(k)} | {str(k['reason']).replace('|', '/')} | {k['covers']} |")
            lines.append("")
    lines += ["## Notes", ""] + [f"- {n}" for n in rep.notes]
    lines += ["", f"Reads of the lock window so far (all decisions): {rep.lock_reads}.", ""]
    return "\n".join(lines)


def report_html(rep: RotationReport) -> str:
    from tsystem.monitoring.report import build_page, guide_box, table_to_html, warning_box
    sections = [("What you are looking at", guide_box(
        "The leaving sleeve may be replaced by a sleeve from the bench ONLY if it passes five written checks. "
        "If nobody does, the seat stays empty and that share of the account stays in cash. Nothing is changed here "
        "and the lock window is not read."))]
    sections.append(("Proposed replacement", guide_box(rep.proposed or "no replacement")))
    for strategy, cards in rep.by_strategy().items():
        parts = []
        for c in cards:
            rows = pd.DataFrame([{"check": f"{k['code']}) {k['name']}", "outcome": _mark(k), "reason": k["reason"],
                                  "covers": k["covers"]} for k in c["checks"]])
            parts.append(f"<h3>{c['card']}</h3>" + table_to_html(rows, index=False))
        sections.append((f"Satellite {strategy}", "".join(parts)))
    sections.append(("Notes", "<ul>" + "".join(f"<li>{n}</li>" for n in rep.notes) + "</ul>"))
    sections.append(("Limits", warning_box("Synthetic or past data with example costs: no promise. "
                                           f"Reads of the lock window so far (all decisions): {rep.lock_reads}.")))
    return build_page(f"Rotation proposal for {rep.out_id}", sections)


def save_report(rep: RotationReport, root: Path | None = None) -> list[Path]:
    folder = (root or ROOT) / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"rotation_{rep.out_id}"
    paths = [folder / f"{name}.md", folder / f"{name}.html", folder / f"{name}.json"]
    paths[0].write_text(report_markdown(rep), encoding="utf-8")
    paths[1].write_text(report_html(rep), encoding="utf-8")
    paths[2].write_text(json.dumps(rep.to_dict(), indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return paths


def load_saved_report(out_id: str, root: Path | None = None) -> dict[str, Any]:
    path = (root or ROOT) / "reports" / f"rotation_{out_id}.json"
    if not path.exists():
        raise BenchError(f"{path.name} is missing: run scripts/propose_rotation.py --out {out_id} first.")
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- applying the replacement

def append_change_log(root: Path | None, when: date, what: str, why: str, test: str) -> None:
    """Adds ONE row to docs/change_log.md (append only, same table as the prompt 4.1). Prompt 17.3 will take these over."""
    path = (root or ROOT) / "docs" / "change_log.md"
    text = path.read_text(encoding="utf-8") if path.exists() else (
        "# Change log\n\n| Date | What changes | Why | Supporting test |\n|---|---|---|---|\n")
    if not text.endswith("\n"):
        text += "\n"
    clean = lambda v: str(v).replace("|", "/").replace("\n", " ")  # noqa: E731
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + f"| {when.isoformat()} | {clean(what)} | {clean(why)} | {clean(test)} |\n", encoding="utf-8")


def apply_replacement(cfg: dict[str, Any], out_id: str, card: dict[str, Any], today: date, lock_text: str,
                      root: Path | None = None) -> dict[str, Any]:
    """Applies a replacement whose G6 PASSED and that you confirmed: the leaving sleeve goes out, the new one comes in.

    - strategies.yaml: the leaving sleeve → state out, enabled false; the new one → state active, enabled true, bench false
      (if the second change fails, the first is undone: the file goes back as it was);
    - state file: gradual entry (state.set_ramp) for the new sleeve;
    - docs/change_log.md: one row.
    A strategy with several tickers is refused (the outcome of ONE pair does not decide the whole strategy).
    """
    if not str(lock_text).startswith("passed"):
        raise BenchError(f"The lock window outcome of {card['id']} is «{lock_text}»: only «passed» can replace a sleeve.")
    infos = {i["id"]: i for i in _infos(cfg)}
    if infos[card["strategy"]].get("tickers") and len(infos[card["strategy"]]["tickers"]) > 1:
        raise BenchError(f"«{card['strategy']}» has several tickers: decide by hand (for example splitting the strategy by ticker).")
    if not infos[card["strategy"]].get("bench"):
        raise BenchError(f"«{card['strategy']}» is not on the bench (bench: true): it may have been applied already.")
    if infos[out_id].get("state") not in LEAVING_STATES:
        raise BenchError(f"Sleeve «{out_id}» is no longer in review or out: nothing to replace.")
    base = root or ROOT
    yaml_path = base / "config" / "strategies.yaml"
    original = yaml_path.read_text(encoding="utf-8")
    try:
        ss.set_sleeve_fields(out_id, {"state": "out", "enabled": "false"}, root)
        ss.set_sleeve_fields(card["strategy"], {"state": "active", "enabled": "true", "bench": "false"}, root)
    except Exception:
        yaml_path.write_text(original, encoding="utf-8")
        raise
    rot = cfg["settings"]["rotation"]
    state_path = base / cfg["settings"]["execution"]["state_path"]
    state = st.load_state(state_path) if state_path.exists() else st.empty_state()
    st.set_ramp(state, card["strategy"], float(rot["entry_size_factor"]), today.isoformat(), int(rot["ramp_sessions"]))
    st.save_state(state, state_path)
    append_change_log(root, today,
                      f"Rotation: {out_id} (was {infos[out_id].get('state')}) → state out, enabled false; "
                      f"{card['strategy']} (bench) → state active, enabled true, gradual entry x{rot['entry_size_factor']:g} "
                      f"for {rot['ramp_sessions']} sessions",
                      f"{out_id} left the account; criterion written before; lock window read once for {card['id']}",
                      f"G6: {lock_text}; confirmations: {CONFIRM_READ.format(card=card['id'])} / "
                      f"{CONFIRM_APPLY.format(out=out_id, card=card['id'])}")
    return {"out": {"state": "out", "enabled": "false"},
            "in": {"state": "active", "enabled": "true", "bench": "false"},
            "ramp": {"factor": float(rot["entry_size_factor"]), "sessions": int(rot["ramp_sessions"]),
                     "start_date": today.isoformat()}}
