"""Change control (prompt 17.3): ONE path for every change, traced and reversible.

    written proposal → criterion written in advance → waiting period → your confirmation → tests → log + restore point

Types of change: «state» (active/observation/review/out), «configuration» (operating parameters), «rule» (changes the
behaviour of a strategy) and «technical» (fix of a verified error). «A bad week» is NOT a criterion: the criteria are
the ones written in advance (shut-off threshold, reselection, anomalous behaviour, verified technical error).
A change of type «rule» never modifies the existing strategy: it is a NEW hypothesis (new decision_id, full funnel).

Records. state/changes.json is APPEND ONLY: a list of entries (proposal, applied, withdrawn, baseline); the status of a
change («proposed», «applied», «withdrawn») is derived from the entries, so an old entry is never rewritten.
docs/change_log.md keeps the readable table of prompt 4.1 (one row per applied or withdrawn change).
Restore points: backups/changes/CH-xxxx/ holds a copy of config/strategies.yaml and config/settings.yaml taken when
the proposal was written.

Drift detector: the SHA-256 of the two files must equal the last fingerprint recorded in the log. If it does not,
the configuration was changed outside the change log: CRITICAL, and the evening cycle only allows exits.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from tsystem.config.config import ROOT

TYPES = ("state", "configuration", "rule", "technical")
CRITERIA = ("threshold", "reselection", "anomaly", "technical error")
STATES = ("candidate", "active", "observation", "review", "out")
ON_STATES = ("active", "observation", "review")
NO_CRITERION = "no criterion written in advance: do not propose changes"
TRACKED = {"strategies": "config/strategies.yaml", "settings": "config/settings.yaml"}
SCHEMA = 1

TestRunner = Callable[[Path], tuple[bool, str]]
Calendar = Callable[[date], bool]


class ChangeError(RuntimeError):
    """A refused or impossible change: a clear message, nothing is modified."""


def apply_phrase(ch_id: str) -> str:
    return f"APPLY {ch_id}"


def restore_phrase(ch_id: str) -> str:
    return f"RESTORE {ch_id}"


# ---------------------------------------------------------------- the record (append only)

def changes_path(root: Path | None = None) -> Path:
    return (root or ROOT) / "state" / "changes.json"


def load_entries(root: Path | None = None) -> list[dict[str, Any]]:
    path = changes_path(root)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = data["entries"]
        if not isinstance(entries, list):
            raise TypeError
        return entries
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ChangeError(f"{path.name} is not readable ({type(exc).__name__}): look at it by hand, nothing is rewritten.") from exc


def _append(root: Path | None, entry: dict[str, Any]) -> None:
    """Appends one entry. The old ones are copied as they are; the file is replaced atomically."""
    entries = load_entries(root) + [entry]
    path = changes_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".changes-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"schema": SCHEMA, "entries": entries}, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "missing"


def fingerprints(root: Path | None = None) -> dict[str, str]:
    base = root or ROOT
    return {k: _sha(base / rel) for k, rel in TRACKED.items()}


def proposals(root: Path | None = None) -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in load_entries(root) if e.get("kind") == "proposal"}


def status_of(ch_id: str, root: Path | None = None) -> str:
    """«proposed» / «applied» / «withdrawn»; the latest entry about the change decides."""
    if ch_id not in proposals(root):
        raise ChangeError(f"{ch_id} not found in state/changes.json.")
    state = "proposed"
    for e in load_entries(root):
        if e.get("id") == ch_id and e.get("kind") in ("applied", "withdrawn"):
            state = e["kind"]
    return state


def _next_id(root: Path | None) -> str:
    return f"CH-{len(proposals(root)) + 1:04d}"


# ---------------------------------------------------------------- calendar and waiting period

def weekday_calendar(day: date) -> bool:
    """Fallback calendar Monday-Friday: it does NOT know the holidays (so the wait may be shorter than real sessions)."""
    return day.weekday() < 5


def sessions_between(start: date, end: date, calendar: Calendar | None = None) -> int:
    """Sessions AFTER start, up to end included."""
    calendar = calendar or weekday_calendar
    day, n = start, 0
    while day < end:
        day += timedelta(days=1)
        if calendar(day):
            n += 1
    return n


def cooling_remaining(entry: dict[str, Any], cfg: dict[str, Any], today: date, calendar: Calendar | None = None) -> int:
    """Sessions still to wait before the change can be applied (0 = it can)."""
    need = int(cfg["settings"]["change"]["cooling_days"])
    return max(0, need - sessions_between(date.fromisoformat(entry["date"]), today, calendar))


# ---------------------------------------------------------------- proposals

def _validate_proposal(cfg: dict[str, Any], root: Path | None, change_type: str, component: str | None,
                       new_state: str | None, description: str, reason: str, criterion_kind: str | None,
                       criterion_ref: str | None, evidence: str | None) -> None:
    if change_type not in TYPES:
        raise ChangeError(f"Type «{change_type}» not allowed. Allowed: {', '.join(TYPES)}.")
    if cfg["settings"]["change"]["require_trigger"]:
        if not criterion_kind or criterion_kind not in CRITERIA or not (criterion_ref or "").strip():
            raise ChangeError(NO_CRITERION + (f" (criterion kinds: {', '.join(CRITERIA)}; with the file and the figure "
                                              "that show it)" if criterion_kind not in CRITERIA else
                                              " (the file and the figure that show it are missing)"))
        if criterion_kind == "technical error" and not (evidence or "").strip():
            raise ChangeError("A technical error must be VERIFIED: give the evidence (report, test or log line).")
    for name, value in (("description", description), ("reason", reason)):
        if not (value or "").strip():
            raise ChangeError(f"The {name} of the change is missing.")
    if change_type == "state":
        if new_state not in STATES:
            raise ChangeError(f"A state change needs --new-state, one of: {', '.join(STATES)}.")
        known = {"core"} | {s["id"] for s in (cfg.get("strategies") or {}).get("sleeves") or []}
        if component not in known:
            raise ChangeError(f"Component «{component}» not found in config/strategies.yaml.")
    elif not (component or "").strip():
        raise ChangeError("The component (or area) of the change is missing.")


def create_proposal(cfg: dict[str, Any], root: Path | None, today: date, *, change_type: str, component: str | None,
                    description: str, reason: str, criterion_kind: str | None, criterion_ref: str | None,
                    evidence: str | None = None, new_state: str | None = None) -> dict[str, Any]:
    """Writes a proposal (entry, docs/proposals/CH-xxxx.md and the restore point). Refused without a criterion."""
    base = root or ROOT
    _validate_proposal(cfg, root, change_type, component, new_state, description, reason, criterion_kind,
                       criterion_ref, evidence)
    ch_id = _next_id(root)
    point = base / "backups" / "changes" / ch_id
    point.mkdir(parents=True, exist_ok=True)
    for rel in TRACKED.values():
        if (base / rel).exists():
            shutil.copy2(base / rel, point / Path(rel).name)
    entry = {"kind": "proposal", "id": ch_id, "date": today.isoformat(), "type": change_type, "component": component,
             "new_state": new_state, "description": description.strip(), "reason": reason.strip(),
             "criterion": {"kind": criterion_kind, "reference": (criterion_ref or "").strip()},
             "evidence": (evidence or "").strip(), "snapshot": fingerprints(root),
             "restore_point": f"backups/changes/{ch_id}", "status": "proposed"}
    _append(root, entry)
    doc = base / "docs" / "proposals" / f"{ch_id}.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    wait = int(cfg["settings"]["change"]["cooling_days"])
    doc.write_text("\n".join([
        f"# {ch_id} — {change_type} change: {component}", "",
        f"- **Date written:** {entry['date']}", f"- **Type:** {change_type}", f"- **Component:** {component}",
        f"- **New state:** {new_state or 'n/a'}", "", "## Description", entry["description"], "", "## Reason", entry["reason"], "",
        "## Criterion written in advance",
        f"- kind: {criterion_kind or 'none'}", f"- reference: {entry['criterion']['reference'] or 'none'}", "",
        "## Evidence", entry["evidence"] or "none", "",
        "## Rules", f"- Waiting period: {wait} sessions from the date written.",
        f"- Applied only with the exact phrase `{apply_phrase(ch_id)}`, after the tests, with a restore point in "
        f"`{entry['restore_point']}`.",
        "- A bad week is not a criterion.", ""]), encoding="utf-8")
    return entry


# ---------------------------------------------------------------- editing strategies.yaml (state only)

def _set_core_state(root: Path | None, new_state: str) -> None:
    path = (root or ROOT) / "config" / "strategies.yaml"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    start = next((i for i, r in enumerate(lines) if re.match(r"^core:\s*(#.*)?$", r.rstrip("\n"))), None)
    if start is None:
        raise ChangeError("Block «core:» not found in config/strategies.yaml.")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() and not lines[i].startswith((" ", "#"))),
               len(lines))
    for i in range(start + 1, end):
        m = re.match(r"^(\s+)state:(\s*)([^#\n]*?)(\s*#.*)?(\n?)$", lines[i])
        if m:
            comment = (m.group(4) or "").strip()
            lines[i] = f"{m.group(1)}state: {new_state}{'  ' + comment if comment else ''}{m.group(5)}"
            path.write_text("".join(lines), encoding="utf-8")
            return
    raise ChangeError("Field «state» of the core not found in config/strategies.yaml.")


def current_state(cfg: dict[str, Any], component: str) -> str | None:
    reg = cfg.get("strategies") or {}
    if component == "core":
        return (reg.get("core") or {}).get("state")
    return next((s.get("state") for s in reg.get("sleeves") or [] if s["id"] == component), None)


def lift_suspension(state: dict[str, Any], component: str) -> bool:
    """Removes a component from the suspended ones. ONLY this manual command may do it (prompt 17.1). True if it was there."""
    current = list(state.get("suspended_components") or [])
    if component not in current:
        return False
    state["suspended_components"] = [c for c in current if c != component]
    return True


def _restore_files(root: Path | None, ch_id: str) -> None:
    base = root or ROOT
    point = base / "backups" / "changes" / ch_id
    for rel in TRACKED.values():
        src = point / Path(rel).name
        if src.exists():
            shutil.copy2(src, base / rel)


def default_test_runner(root: Path) -> tuple[bool, str]:
    """Runs the whole test suite (can take minutes). Returns (passed, «command → last line»)."""
    command = [sys.executable, "-m", "pytest", "-q"]
    try:
        done = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=3600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"{' '.join(command)} → not completed ({type(exc).__name__})"
    last = (done.stdout.strip().splitlines() or ["no output"])[-1]
    return done.returncode == 0, f"{' '.join(command)} → {last}"


# ---------------------------------------------------------------- applying

def _check_ready(cfg: dict[str, Any], root: Path | None, ch_id: str, phrase: str, today: date,
                 calendar: Calendar | None) -> dict[str, Any]:
    entry = proposals(root).get(ch_id)
    if entry is None:
        raise ChangeError(f"{ch_id} not found in state/changes.json.")
    if status_of(ch_id, root) != "proposed":
        raise ChangeError(f"{ch_id} is already {status_of(ch_id, root)}: nothing to apply.")
    if cfg["settings"]["change"]["require_trigger"] and entry["criterion"]["kind"] not in CRITERIA:
        raise ChangeError(NO_CRITERION)
    wait = cooling_remaining(entry, cfg, today, calendar)
    if wait > 0:
        raise ChangeError(f"{ch_id}: waiting period not over, {wait} session(s) to go (written on {entry['date']}, "
                          f"{cfg['settings']['change']['cooling_days']} sessions required).")
    if phrase != apply_phrase(ch_id):
        raise ChangeError(f"Confirmation needed: the exact phrase «{apply_phrase(ch_id)}».")
    return entry


def rule_steps(entry: dict[str, Any]) -> str:
    return (f"{entry['id']} is a RULE change: it is never applied by a script. The existing strategy stays as it is. Steps: "
            "(1) write the new hypothesis with a NEW decision_id (prompts 8.1-10.2); (2) run the full funnel G1-G6 "
            "(prompt 12.3), with the lock window read once and the criterion written first; (3) enter the account through the "
            "bench and the gradual entry (prompts 13.2 and 17.2). The old strategy stays in the log.")


def apply_state_change(cfg: dict[str, Any], root: Path | None, ch_id: str, phrase: str, today: date,
                       test_runner: TestRunner | None = None, calendar: Calendar | None = None) -> dict[str, Any]:
    """Applies a change of type «state»: checks, diff, edit, tests, record. On failed tests the files go back."""
    from tsystem.backtest import satellite_search as ss
    from tsystem.execution import state as st
    from tsystem.learning.bench import append_change_log
    base = root or ROOT
    entry = proposals(root).get(ch_id)
    if entry is not None and entry["type"] == "rule":
        raise ChangeError(rule_steps(entry))
    if entry is not None and entry["type"] in ("configuration", "technical"):
        raise ChangeError(f"{ch_id} is a {entry['type']} change: there is no script for it. Make the edit by hand and then "
                          f"register it with --register {ch_id}.")
    entry = _check_ready(cfg, root, ch_id, phrase, today, calendar)
    if fingerprints(root) != entry["snapshot"]:
        raise ChangeError(f"The configuration changed after {ch_id} was written (drift): nothing is applied. "
                          "Register or restore the other change first, then write the proposal again.")
    component, new = entry["component"], entry["new_state"]
    old = current_state(cfg, component)
    if old is None:
        raise ChangeError(f"Component «{component}» not found in config/strategies.yaml.")
    if old == new:
        raise ChangeError(f"{component} is already in state «{new}»: nothing to change.")
    diff = {"component": component, "state": (old, new)}
    try:
        if component == "core":
            _set_core_state(root, new)
        else:
            fields = {"state": new}
            if new not in ON_STATES:
                fields["enabled"] = "false"
                diff["enabled"] = ("(unchanged)", "false")
            ss.set_sleeve_fields(component, fields, root)
        passed, line = (test_runner or default_test_runner)(base)
    except Exception:
        _restore_files(root, ch_id)
        raise
    if not passed:
        _restore_files(root, ch_id)
        raise ChangeError(f"Tests failed ({line}): the files went back as they were, nothing is recorded as applied.")
    lifted = False
    if new in ("active", "observation") and component != "core":
        path = base / cfg["settings"]["execution"]["state_path"]
        if path.exists():
            state = st.load_state(path)
            lifted = lift_suspension(state, component)
            if lifted:
                st.save_state(state, path)
    after = fingerprints(root)
    _append(root, {"kind": "applied", "id": ch_id, "date": today.isoformat(), "approval": {"phrase": phrase, "date": today.isoformat()},
                   "tests": {"line": line, "passed": True}, "fingerprints": after, "suspension_lifted": lifted,
                   "restore_point": entry["restore_point"]})
    append_change_log(root, today, f"{ch_id} (state): {component} {old} → {new}",
                      f"{entry['criterion']['kind']}: {entry['criterion']['reference']}", f"{line}; restore point {entry['restore_point']}")
    return {"id": ch_id, "diff": diff, "tests": line, "suspension_lifted": lifted, "fingerprints": after}


def register_manual(cfg: dict[str, Any], root: Path | None, ch_id: str, phrase: str, today: date,
                    test_runner: TestRunner | None = None, calendar: Calendar | None = None) -> dict[str, Any]:
    """Registers a «configuration» or «technical» change that you made BY HAND (the edit is yours, the record is here)."""
    from tsystem.learning.bench import append_change_log
    entry = _check_ready(cfg, root, ch_id, phrase, today, calendar)
    if entry["type"] not in ("configuration", "technical"):
        raise ChangeError(f"{ch_id} is a {entry['type']} change: only configuration and technical changes are registered by hand.")
    after = fingerprints(root)
    if after == entry["snapshot"]:
        raise ChangeError(f"The files are identical to the restore point of {ch_id}: there is nothing to register. "
                          "Make the edit first.")
    passed, line = (test_runner or default_test_runner)(root or ROOT)
    if not passed:
        raise ChangeError(f"Tests failed ({line}): the change is NOT registered. Fix it or restore with --restore {ch_id}.")
    _append(root, {"kind": "applied", "id": ch_id, "date": today.isoformat(), "approval": {"phrase": phrase, "date": today.isoformat()},
                   "tests": {"line": line, "passed": True}, "fingerprints": after, "suspension_lifted": False,
                   "restore_point": entry["restore_point"]})
    append_change_log(root, today, f"{ch_id} ({entry['type']}): {entry['description']}",
                      f"{entry['criterion']['kind']}: {entry['criterion']['reference']}", f"{line}; restore point {entry['restore_point']}")
    return {"id": ch_id, "tests": line, "fingerprints": after}


def restore(cfg: dict[str, Any], root: Path | None, ch_id: str, phrase: str, today: date, reason: str = "restored") -> dict[str, Any]:
    """Puts config/strategies.yaml and config/settings.yaml back as they were when the proposal was written."""
    from tsystem.learning.bench import append_change_log
    entry = proposals(root).get(ch_id)
    if entry is None:
        raise ChangeError(f"{ch_id} not found in state/changes.json.")
    if entry.get("trial") or not entry.get("restore_point"):
        raise ChangeError(f"{ch_id} is a paper trial: it has no restore point. Undo it with the «Stop trial» button "
                          "(scripts/start_trial.py --stop).")
    if phrase != restore_phrase(ch_id):
        raise ChangeError(f"Confirmation needed: the exact phrase «{restore_phrase(ch_id)}».")
    point = (root or ROOT) / entry["restore_point"]
    for key, rel in TRACKED.items():
        src = point / Path(rel).name
        if entry["snapshot"][key] != "missing" and (not src.exists() or _sha(src) != entry["snapshot"][key]):
            raise ChangeError(f"The restore point of {ch_id} is damaged ({src.name}): nothing is restored.")
    _restore_files(root, ch_id)
    after = fingerprints(root)
    if after != entry["snapshot"]:
        raise ChangeError("The restored files do not match the recorded fingerprint: look at them by hand.")
    _append(root, {"kind": "withdrawn", "id": ch_id, "date": today.isoformat(), "reason": reason, "fingerprints": after})
    append_change_log(root, today, f"{ch_id}: withdrawn, files restored", reason, f"fingerprint {after['strategies'][:12]}… verified")
    return {"id": ch_id, "fingerprints": after}


# ---------------------------------------------------------------- paper trial (short road)

def record_trial(root: Path | None, today: date, component: str, action: str, reference: str) -> str | None:
    """Records a paper trial («start» or «stop») in the change log, so the drift detector stays quiet.

    Called AFTER strategies.yaml was edited by strategies/trial.py. If no reference fingerprint exists yet (setup phase)
    there is nothing to keep in step and nothing is written: returns None. Otherwise it writes a «state» proposal and its
    «applied» entry in one go (no waiting period, no full test run: a trial only runs on the paper account and the registry
    was validated again by the edit). These entries have `trial: true` and no restore point: a trial is undone with «stop».
    """
    if baseline(root) is None:
        return None
    if action not in ("start", "stop"):
        raise ChangeError("A trial action is «start» or «stop».")
    ch_id = _next_id(root)
    before = baseline(root) or {}
    new_state = "observation" if action == "start" else "candidate"
    _append(root, {"kind": "proposal", "id": ch_id, "date": today.isoformat(), "type": "state", "component": component,
                   "new_state": new_state, "description": f"paper trial {action}: {component} → {new_state}",
                   "reason": "short road to the PAPER account; the locked window is NOT read",
                   "criterion": {"kind": "threshold", "reference": reference}, "evidence": "", "snapshot": before,
                   "restore_point": None, "status": "proposed", "trial": True})
    after = fingerprints(root)
    _append(root, {"kind": "applied", "id": ch_id, "date": today.isoformat(),
                   "approval": {"phrase": f"PAPER TRIAL {action.upper()}", "date": today.isoformat()},
                   "tests": {"line": "registry validated again after the edit", "passed": True}, "fingerprints": after,
                   "suspension_lifted": False, "restore_point": None, "trial": True})
    return ch_id


# ---------------------------------------------------------------- drift detector

def record_baseline(root: Path | None, today: date) -> dict[str, str]:
    """Records the FIRST fingerprint (it uses no change identifier). Refused if the log already has a reference."""
    if baseline(root) is not None:
        raise ChangeError("A reference fingerprint already exists in state/changes.json: it is only changed by a registered change.")
    prints = fingerprints(root)
    _append(root, {"kind": "baseline", "date": today.isoformat(), "fingerprints": prints})
    return prints


def baseline(root: Path | None = None) -> dict[str, str] | None:
    """The last fingerprint recorded in the log (baseline, applied or withdrawn), or None if there is none."""
    last = None
    for e in load_entries(root):
        if e.get("kind") in ("baseline", "applied", "withdrawn") and "fingerprints" in e:
            last = e["fingerprints"]
    return last


def drift_status(root: Path | None = None) -> tuple[str, str]:
    """(«ok» | «drift» | «no_baseline» | «unreadable», detail). It only reads."""
    try:
        reference = baseline(root)
    except ChangeError as exc:
        return "unreadable", str(exc)
    if reference is None:
        return "no_baseline", "no reference fingerprint yet: run scripts/apply_state_change.py --fingerprint"
    now = fingerprints(root)
    changed = [TRACKED[k] for k in TRACKED if now[k] != reference.get(k)]
    if changed:
        return "drift", "configuration changed outside the change log: " + ", ".join(changed)
    return "ok", "configuration matches the change log"
