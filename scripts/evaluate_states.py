"""Evaluates the state of every component against the shut-off thresholds (prompt 17.1).

Run:   python scripts/evaluate_states.py            (always evaluates)
       python scripts/evaluate_states.py --if-due   (for the scheduler: once a day, after the morning check)
Writes reports/states.html, reports/states.json, docs/thresholds.md and, append only, logs/states.csv.
It NEVER changes config/strategies.yaml: a state change goes through prompt 17.3 with your confirmation.
The evening cycle reads reports/states.json and may SUSPEND new entries of a satellite (it only reduces risk).
Exit code: 0 done (or not due); 3 configuration error.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.due import log_scheduler  # noqa: E402
from tsystem.execution.runner import market_zone  # noqa: E402
from tsystem.learning import kill_lines as kl  # noqa: E402
from tsystem.monitoring import alerts, events  # noqa: E402
from tsystem.monitoring.report import build_page, guide_box, table_to_html, warning_box  # noqa: E402


def states_due(cfg, now: datetime, root: Path) -> tuple[bool, str]:
    """Due once a day, after the morning check of that day, if not already evaluated."""
    today = now.astimezone(market_zone(cfg)).date().isoformat()
    try:
        state = st.load_state(Path(root) / cfg["settings"]["execution"]["state_path"])
    except st.StateError as exc:
        return False, f"state unreadable: {exc}"
    if state.get("last_morning_check") != today:
        return False, f"the morning check of {today} is not done yet"
    try:
        done = json.loads((Path(root) / "reports" / "states.json").read_text(encoding="utf-8")).get("date")
    except (OSError, json.JSONDecodeError):
        done = None
    return (False, f"already evaluated for {today}") if done == today else (True, f"evaluation of {today}")


def _num(v) -> str:
    return "—" if v is None or (isinstance(v, float) and v != v) else (f"{v:.2f}" if isinstance(v, float) else str(v))


def html_report(items: list[dict], day: str) -> str:
    rows = [{"component": i["component"], "current state": i["state"], "proposed state": i["proposed_state"]
             + (" (your decision)" if i.get("needs_decision") else ""),
             "real drawdown (%)": _num(i["drawdown_pct"]), "threshold (%)": _num(i["threshold_pct"]),
             "distance (points)": _num(i.get("distance_pct")),
             "active reasons": ", ".join(i.get("active_reasons", [])) or "none"} for i in items]
    detail = []
    for i in items:
        detail.append(f"<h3>{i['component']}</h3><ul>"
                      + "".join(f"<li>{r}</li>" for r in i["rules"] + i["notes"] + ([i["warning"]] if i.get("warning") else []))
                      + "</ul>" + ("" if i["kind"] == "core" else
                                   "<p>Reasons: " + ", ".join(f"{k}: {v}" for k, v in i["reasons"].items()) + "</p>"))
    return build_page("States and shut-off thresholds", [
        ("What this is", guide_box("Each satellite has a threshold written in advance: the multiple of its worst tested "
                                   "drawdown. A proposed state is a PROPOSAL: nothing is changed here. A satellite proposed "
                                   "as «review» or «out» has its NEW entries suspended by the evening cycle (exits and "
                                   "stops stay as they are).")),
        ("Components", table_to_html(pd.DataFrame(rows), index=False) if rows else "<p>no data yet</p>"),
        ("Rules applied", "".join(detail) or "<p>no data yet</p>"),
        ("Limits", warning_box("The paper period is short: drawdowns early on are noise as much as signal. "
                               "The curve is gross of costs (the journal holds no broker cost). No forecast, no promise."))],
        f"Evaluation of {day}. Paper trading only.")


def main(argv: list[str] | None = None, root: Path = ROOT, now: datetime | None = None, **kwargs) -> int:
    parser = argparse.ArgumentParser(description="States against the shut-off thresholds (changes no strategy).")
    parser.add_argument("--if-due", action="store_true", help="for the scheduler: once a day after the morning check")
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 3
    alerts.install(cfg, root)
    if args.if_due:
        due, reason = states_due(cfg, now, root)
        log_scheduler(root, "evaluate_states.py", f"{'due' if due else 'not due'}: {reason}", now)
        if not due:
            print(f"Not due: {reason}")
            return 0
    day = now.astimezone(market_zone(cfg)).date()
    items = kl.evaluate_states(cfg, root, day, **kwargs)
    lines = {}
    for s in (cfg.get("strategies") or {}).get("sleeves") or []:
        if s.get("state") in kl.EVALUATED and s.get("enabled", False):
            try:
                lines[s["id"]] = kl.kill_line(s["id"], cfg, root)
            except kl.KillError as exc:
                lines[s["id"]] = f"not available: {exc}"
    kl.write_thresholds(cfg, root, lines)
    out = Path(root) / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / "states.json").write_text(json.dumps({"date": day.isoformat(), "components": items}, indent=2,
                                                ensure_ascii=False, default=str), encoding="utf-8")
    (out / "states.html").write_text(html_report(items, day.isoformat()), encoding="utf-8")
    for i in items:
        if i["kind"] == "core" and i.get("warning"):
            events.emit("WARNING", "STATE_CORE_ATTENTION", i["warning"])
        elif i["kind"] == "satellite" and i["proposed_state"] != i["state"]:
            events.emit("WARNING", "STATE_CHANGE_PROPOSED",
                        f"{i['component']}: {i['state']} -> {i['proposed_state']} proposed ({'; '.join(i['rules'][:2])})")
    if not items:
        print("No component in state active, observation or review: nothing to evaluate.")
    for i in items:
        print(f"{i['component']:<28} {i['state']:<12} -> {i['proposed_state']:<12} drawdown {_num(i['drawdown_pct'])} %, "
              f"threshold {_num(i['threshold_pct'])} %")
    print(f"Written: {out / 'states.html'}, {out / 'states.json'}, docs/thresholds.md. strategies.yaml NOT touched.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
