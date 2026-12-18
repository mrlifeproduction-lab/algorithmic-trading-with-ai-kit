"""Facts for the anti-bias audit (prompt 18.2). READ ONLY: it collects FACTS with their source, it gives NO verdict.

Run:   python scripts/audit_collect.py
Writes reports/audit_facts_<date>_<time>.json (date and time in the name: an older audit is never overwritten).
For each of the ten traps the file lists facts: {fact, value, source, status}. status is «found» or «not verifiable»
(the source is missing or unreadable: nothing is guessed). The verdict is for the reviewer of docs/AUDIT.md.
It never reads the lock window, never opens the secrets file, never calls the broker, never runs tests and changes
no file but its own output. When it searches the code for words it skips ITSELF, so that its own search patterns are
not reported as clues.
Exit code: 0 done (even with «not verifiable» facts); 3 configuration error.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

SELF_NAME = Path(__file__).name
FOUND, NOT_VERIFIABLE = "found", "not verifiable"
TRAPS = {
    "1": "optimising until perfect", "2": "peeking at the lock window", "3": "look-ahead (future data)",
    "4": "forgetting the costs", "5": "backtester not validated", "6": "too few trades",
    "7": "today's list of tickers (survivorship)", "8": "letting the AI decide", "9": "too much capital",
    "10": "abandoning after a bad week",
}


def fact(statement: str, value: Any, source: str) -> dict[str, Any]:
    return {"fact": statement, "value": value, "source": source, "status": FOUND}


def unknown(statement: str, source: str, why: str) -> dict[str, Any]:
    return {"fact": statement, "value": None, "source": source, "status": NOT_VERIFIABLE, "why": why}


def line_of(path: Path, pattern: str, root: Path) -> str:
    """«relative/path:LINE» of the first line matching the pattern (or just the path)."""
    rel = path.relative_to(root).as_posix() if path.is_absolute() and root in path.parents else path.as_posix()
    try:
        for n, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(pattern, text):
                return f"{rel}:{n}"
    except OSError:
        pass
    return rel


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def scan_code(root: Path, pattern: str) -> list[str]:
    """«file:line» of every match in src/ and scripts/ (never in this script itself)."""
    hits: list[str] = []
    rx = re.compile(pattern)
    for folder in ("src", "scripts"):
        base = root / folder
        for path in sorted(base.rglob("*.py")) if base.exists() else []:
            if path.name == SELF_NAME:
                continue
            for n, text in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(text):
                    hits.append(f"{path.relative_to(root).as_posix()}:{n}")
    return hits


def _load_cfg(root: Path) -> dict[str, Any]:
    from tsystem.config.config import load_config, validate_config
    cfg = load_config(root)
    validate_config(cfg)
    return cfg


def _sleeves(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    return list((cfg.get("strategies") or {}).get("sleeves") or [])


# ---------------------------------------------------------------------------------------------- the ten traps
def trap_1(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    path = root / "docs" / "experiments.csv"
    rows: list[dict[str, str]] | None = None
    try:
        rows = read_csv(path)
    except OSError:
        out.append(unknown("trials recorded in the experiment log", "docs/experiments.csv", "file missing or unreadable"))
    if rows is not None:
        out.append(fact("trials recorded in the experiment log (all ideas)", len(rows), "docs/experiments.csv (data rows)"))
    strategies = [("core", (cfg.get("strategies") or {}).get("core"))] + [(s["id"], s) for s in _sleeves(cfg)]
    for sid, card in strategies:
        if not card:
            continue
        params = card.get("params") or {}
        numeric = [k for k, v in params.items() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        out.append(fact(f"{sid}: number of numeric parameters", len(numeric),
                        line_of(root / "config" / "strategies.yaml", rf"id:\s*{re.escape(sid)}\b" if sid != "core" else r"^core:", root)))
        if rows is not None and sid != "core":
            rx = re.compile(rf"(?<![\w]){re.escape(sid)}(?![\w])")
            mine = [r for r in rows if rx.search(r.get("idea", ""))]
            out.append(fact(f"{sid}: trials in the experiment log (idea and variants)", len(mine), "docs/experiments.csv"))
            out.append(fact(f"{sid}: neighbor trials recorded", sum(1 for r in mine if r["idea"].endswith(":neighbor")),
                            "docs/experiments.csv (idea ending «:neighbor»)"))
        if sid != "core":
            for kind in ("neighbors", "funnel"):
                rep = root / "reports" / f"{kind}_{sid}.{'json' if kind == 'funnel' else 'csv'}"
                if kind == "funnel" and rep.exists():
                    try:
                        data = read_json(rep)
                        out.append(fact(f"{sid}: funnel outcome", {k: data.get(k) for k in ("outcome", "exit_gate", "reason") if k in data},
                                        rep.relative_to(root).as_posix()))
                    except (OSError, ValueError) as exc:
                        out.append(unknown(f"{sid}: funnel outcome", rep.relative_to(root).as_posix(), f"unreadable ({type(exc).__name__})"))
                elif rep.exists():
                    out.append(fact(f"{sid}: neighbors report present", True, rep.relative_to(root).as_posix()))
                else:
                    out.append(unknown(f"{sid}: {kind} report", f"reports/{kind}_{sid}.{'json' if kind == 'funnel' else 'csv'}",
                                       "file missing: the test was not run or its output was removed"))
    return out


def trap_2(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    from tsystem.data.lock_ledger import LockLedgerError, lock_summary
    rel = ((cfg["settings"].get("lock") or {}).get("ledger_path")) or "state/lock_ledger.json"
    if not (root / rel).exists():
        return [unknown("reads of the lock window recorded", rel,
                        "ledger file missing: consistent with zero reads, but indistinguishable from a deleted ledger")]
    try:
        s = lock_summary(cfg, root)
    except LockLedgerError as exc:
        return [unknown("reads of the lock window recorded", rel, str(exc))]
    return [fact("reads of the lock window (peeks)", s["reads"], rel),
            fact("decisions read, with date and outcome", s["decisions_read"], rel),
            fact("decisions «burned»", s["decisions_burned"], rel),
            fact("refused attempts to read the lock window", s["refused_attempts"], rel),
            fact("lock window starts on", str(cfg["settings"]["windows"]["lock_start"]),
                 line_of(root / "config" / "settings.yaml", r"lock_start", root))]


def trap_3(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rel in ("tests/test_lookahead.py", "scripts/check_lookahead.py"):
        p = root / rel
        if p.exists():
            n = len(re.findall(r"^def test_", p.read_text(encoding="utf-8"), re.M)) if rel.startswith("tests") else None
            out.append(fact(f"{rel} present", True if n is None else {"test_functions": n}, rel))
        else:
            out.append(unknown(f"{rel} present", rel, "file missing"))
    try:
        data = read_json(root / "state" / "backtester_validated.json")
        by = {o["test"]: o for o in data.get("outcomes", [])}
        for letter, label in (("C", "a signal that looks at the future is caught"), ("E", "orders are timed at the next open")):
            if letter in by:
                out.append(fact(f"acceptance test {letter}: {label}", by[letter].get("passed"), "state/backtester_validated.json"))
            else:
                out.append(unknown(f"acceptance test {letter}", "state/backtester_validated.json", "test missing from the record"))
    except (OSError, ValueError) as exc:
        out.append(unknown("acceptance tests C and E", "state/backtester_validated.json", f"unreadable ({type(exc).__name__})"))
    return out


def trap_4(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    src = root / "config" / "settings.yaml"
    out = [fact("cost per side (%)", cfg["settings"]["costs"]["cost_per_side_pct"], line_of(src, r"cost_per_side_pct", root)),
           fact("cost stress multiplier", cfg["settings"]["costs"]["cost_stress_multiplier"], line_of(src, r"cost_stress_multiplier", root)),
           fact("stress multipliers tried", cfg["settings"]["stress"]["multipliers"], line_of(src, r"multipliers:", root))]
    for card in _sleeves(cfg):
        rep = root / "reports" / f"stress_{card['id']}.csv"
        if rep.exists():
            try:
                out.append(fact(f"{card['id']}: cost stress table (breakeven is read from it)", read_csv(rep)[:10],
                                rep.relative_to(root).as_posix()))
            except (OSError, csv.Error) as exc:
                out.append(unknown(f"{card['id']}: cost stress table", rep.relative_to(root).as_posix(), f"unreadable ({type(exc).__name__})"))
        else:
            out.append(unknown(f"{card['id']}: cost stress table", f"reports/stress_{card['id']}.csv", "file missing: prompt 12.6 not run"))
    return out


def trap_5(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    from tsystem.backtest.acceptance import backtester_validated, fingerprints
    path = root / "state" / "backtester_validated.json"
    if not path.exists():
        return [unknown("backtester acceptance record", "state/backtester_validated.json", "file missing: prompt 11.3 not run")]
    try:
        data = read_json(path)
        current = fingerprints(root)
    except Exception as exc:  # noqa: BLE001
        return [unknown("backtester acceptance record", "state/backtester_validated.json", f"{type(exc).__name__}: {exc}")]
    return [fact("last acceptance run passed", data.get("passed"), "state/backtester_validated.json"),
            fact("acceptance run date (UTC)", data.get("date_utc"), "state/backtester_validated.json"),
            fact("fingerprints recorded equal the current files (guard require_validated_backtester)",
                 data.get("fingerprints") == current and backtester_validated(root), "state/backtester_validated.json against the engine files"),
            fact("fingerprints of the validated files", current, "src/tsystem/backtest/acceptance.py (FINGERPRINTED_FILES)")]


def trap_6(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    trades = root / "reports" / "backtest_trades.csv"
    try:
        counts: dict[str, int] = {}
        for r in read_csv(trades):
            if r.get("exit_reason") != "end of test":
                counts[r["component"]] = counts.get(r["component"], 0) + 1
        out.append(fact("closed trades per component in the account backtest", counts, "reports/backtest_trades.csv"))
    except OSError:
        out.append(unknown("closed trades per component in the account backtest", "reports/backtest_trades.csv", "file missing"))
    try:
        from tsystem.monitoring import journal, snapshots
        jr = journal.read_journal(root)
        if jr.empty:
            out.append(unknown("closed trades per component in paper", "logs/journal.csv", "journal empty or missing: no paper trade yet"))
        else:
            closed = journal.closed_trades(jr, snapshots.read_snapshots(root))
            out.append(fact("closed trades per component in paper",
                            {} if closed.empty else {k: int(v) for k, v in closed.groupby("component").size().items()}, "logs/journal.csv"))
    except Exception as exc:  # noqa: BLE001
        out.append(unknown("closed trades per component in paper", "logs/journal.csv", f"{type(exc).__name__}: {exc}"))
    out.append(fact("minimum trades required by the validation rules", cfg["settings"]["validation"]["min_trades"],
                    line_of(root / "config" / "settings.yaml", r"min_trades:", root)))
    return out


def trap_7(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    src = root / "config" / "settings.yaml"
    data = cfg["settings"]["data"]
    out = [fact("study tickers (a fixed list written in the configuration)", data.get("study_tickers"), line_of(src, r"study_tickers", root)),
           fact("sleeve tickers", data.get("sleeve_tickers"), line_of(src, r"sleeve_tickers", root))]
    metas = sorted((root / "data" / "processed").glob("*.meta.json")) if (root / "data" / "processed").exists() else []
    if not metas:
        out.append(unknown("history length and download date of each ticker", "data/processed/*.meta.json", "no data prepared"))
    for m in metas:
        try:
            j = read_json(m)
            out.append(fact(f"{j['ticker']}: first date, rows, provider, built on",
                            {"first_date": j.get("first_date"), "rows": j.get("rows"), "provider": j.get("provider"),
                             "created_at_utc": j.get("created_at_utc")}, m.relative_to(root).as_posix()))
        except (OSError, ValueError, KeyError) as exc:
            out.append(unknown(f"{m.name}", m.relative_to(root).as_posix(), f"unreadable ({type(exc).__name__})"))
    out.append(unknown("tickers that left the lists (delisted) during the selection window", "(no record in the project)",
                       "the project keeps no archive of delisted tickers: a list of ETFs built today cannot show them"))
    return out


def trap_8(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    module = root / "src" / "tsystem" / "learning" / "ai_layer.py"
    section = cfg["settings"].get("ai_layer")
    out = [fact("AI layer module present", module.exists(), "src/tsystem/learning/ai_layer.py"),
           fact("ai_layer.enabled in the configuration", section.get("enabled") if isinstance(section, dict) else "section absent",
                "config/settings.yaml")]
    hooks = scan_code(root, r"def apply_ai_layer|apply_ai_layer\(")
    out.append(fact("places where the AI layer hook is defined or called", hooks, "search «apply_ai_layer» in src/ and scripts/"))
    sites = scan_code(root, r"\.submit_order\(")
    defs = scan_code(root, r"def submit_order\(")
    out.append(fact("places where the code can SEND an order (calls of .submit_order)", sites, "search in src/ and scripts/"))
    out.append(fact("places where submit_order is defined (broker implementations)", defs, "search in src/ and scripts/"))
    return out


def trap_9(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    risk, settings = cfg["risk"], cfg["settings"]
    rsrc, ssrc = root / "config" / "risk.yaml", root / "config" / "settings.yaml"
    capital = float(settings["account"]["starting_capital"])
    out = [fact(f"risk limit {k}", risk[k], line_of(rsrc, rf"^{k}:", root)) for k in
           ("leverage_allowed", "max_total_exposure_pct", "max_order_pct", "max_ticker_pct", "max_risk_per_trade_pct",
            "pause_drawdown_pct", "pause_daily_loss_pct") if k in risk]
    out += [fact("starting capital of the simulated account", capital, line_of(ssrc, r"starting_capital", root)),
            fact("allocation (core %, sleeves %, max sleeves)", [settings["allocation"]["core_pct"], settings["allocation"]["sleeves_pct"],
                                                              settings["allocation"]["max_sleeves"]], line_of(ssrc, r"^allocation:", root))]
    if "max_order_pct" in risk:
        out.append(fact("largest single order allowed (derived: capital × max_order_pct / 100)", round(capital * float(risk["max_order_pct"]) / 100, 2),
                        "computed from the two lines above"))
    out.append(unknown("the real money the person would put in a future real account", "(not in the project)",
                       "the project is paper only and records no real capital: the reviewer must ask"))
    return out


def trap_10(cfg: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] | None = None
    if not (root / "state" / "changes.json").exists():
        out.append(unknown("changes recorded", "state/changes.json",
                           "file missing: no change was ever registered, or the file was deleted (a zero is NOT reported)"))
    else:
        try:
            from tsystem.learning.change_log import load_entries
            entries = load_entries(root)
        except Exception as exc:  # noqa: BLE001
            out.append(unknown("changes recorded", "state/changes.json", f"{type(exc).__name__}: {exc}"))
    if entries is not None:
        props = [e for e in entries if e.get("kind") == "proposal"]
        applied = [e for e in entries if e.get("kind") == "applied"]
        ok = {"threshold", "reselection", "anomaly", "technical error"}
        out.append(fact("proposals recorded", len(props), "state/changes.json"))
        out.append(fact("changes applied", len(applied), "state/changes.json"))
        out.append(fact("proposals WITHOUT a criterion written in advance",
                        sum(1 for e in props if (e.get("criterion") or {}).get("kind") not in ok), "state/changes.json"))
        out.append(fact("dates of applied changes", [e.get("date") for e in applied], "state/changes.json"))
    events: list[dict[str, Any]] = []
    try:
        for line in (root / "logs" / "events.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        out.append(fact("pauses switched on (PAUSE_ON events), with time", [e.get("time_utc") for e in events if e.get("code") == "PAUSE_ON"],
                        "logs/events.jsonl"))
        stops = ("RUNNER_STALE_LOCK", "EVENING_ERROR", "MORNING_ERROR", "BROKER_AUTH")
        out.append(fact("interruptions (stale lock, cycle errors, refused keys), with time",
                        [[e.get("code"), e.get("time_utc")] for e in events if e.get("code") in stops], "logs/events.jsonl"))
    except OSError:
        out.append(unknown("pauses and interruptions", "logs/events.jsonl", "event log missing or unreadable"))
    try:
        from tsystem.monitoring import journal, snapshots
        closed = journal.closed_trades(journal.read_journal(root), snapshots.read_snapshots(root))
        losses = [] if closed.empty else sorted(str(d)[:10] for d in closed.loc[closed["net_return_pct"] < 0, "exit_date"])
        out.append(fact("exit dates of the losing trades in paper", losses, "logs/journal.csv"))
        if entries is not None and losses:
            out.append(fact("days from the latest losing trade to each applied change",
                            [[e.get("date"), (datetime.fromisoformat(e["date"]) - datetime.fromisoformat(max([d for d in losses if d <= e["date"]] or [e["date"]]))).days]
                             for e in entries if e.get("kind") == "applied"], "state/changes.json and logs/journal.csv"))
    except Exception as exc:  # noqa: BLE001
        out.append(unknown("losing trades in paper", "logs/journal.csv", f"{type(exc).__name__}: {exc}"))
    rows = 0
    try:
        rows = sum(1 for l in (root / "docs" / "change_log.md").read_text(encoding="utf-8").splitlines() if l.startswith("|"))
        out.append(fact("table lines in docs/change_log.md (header and separator included)", rows, "docs/change_log.md"))
    except OSError:
        out.append(unknown("docs/change_log.md", "docs/change_log.md", "file missing"))
    return out


COLLECTORS: dict[str, Callable[[dict[str, Any], Path], list[dict[str, Any]]]] = {
    "1": trap_1, "2": trap_2, "3": trap_3, "4": trap_4, "5": trap_5, "6": trap_6, "7": trap_7, "8": trap_8, "9": trap_9,
    "10": trap_10,
}


def collect(cfg: dict[str, Any], root: Path, now: datetime) -> dict[str, Any]:
    """All the facts. A failure in one trap becomes a «not verifiable» fact, never a crash."""
    traps: dict[str, Any] = {}
    for key, title in TRAPS.items():
        try:
            facts = COLLECTORS[key](cfg, root)
        except Exception as exc:  # noqa: BLE001
            facts = [unknown(f"facts of trap {key}", "(collector)", f"{type(exc).__name__}: {exc}")]
        traps[key] = {"title": title, "facts": facts}
    return {"schema": 1, "generated_utc": now.isoformat(timespec="seconds"),
            "note": "Facts with their source; no verdict. «not verifiable» means the source is missing: do not assume. "
                    "The lock window was never read to produce this file.", "traps": traps}


def main(argv: list[str] | None = None, root: Path = ROOT, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    try:
        cfg = _load_cfg(root)
    except Exception as exc:  # noqa: BLE001
        print(f"Configuration ERROR: {exc}")
        return 3
    report = collect(cfg, root, now)
    folder = root / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"audit_facts_{now:%Y-%m-%d_%H%M%S}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str, sort_keys=True) + "\n", encoding="utf-8")
    total = sum(len(t["facts"]) for t in report["traps"].values())
    missing = sum(1 for t in report["traps"].values() for f in t["facts"] if f["status"] == NOT_VERIFIABLE)
    print(f"Written: {path.relative_to(root)}: {total} facts, {missing} «not verifiable».")
    for key, t in report["traps"].items():
        nv = sum(1 for f in t["facts"] if f["status"] == NOT_VERIFIABLE)
        print(f"  trap {key} ({t['title']}): {len(t['facts'])} facts, {nv} not verifiable")
    print("Next: open a NEW Claude session and paste the text of docs/AUDIT.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
