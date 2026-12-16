"""Diagnostic package (prompt 18.1): the evidence of an incident, cleaned of secrets. READ ONLY.

Run:   python scripts/diagnostics.py
Writes reports/diagnostics_<date>.md (never over an existing one: a second run on the same day gets «-2», «-3»...).
It changes NOTHING: no state, no pause, no order, no configuration. It never opens the .env file, never calls the
broker and never runs the tests; for that reason it does NOT run scripts/preflight.py (which does all three): the
package says so and tells you to run it by hand and paste only its OK/KO lines.
Before pasting the package anywhere, search it by hand for the words KEY, SECRET, TOKEN, PASSWORD: the cleaning works
on patterns, so it can miss a secret of an unusual shape.
Exit code: 0 package written; 1 the file could not be written.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

MASK = "***"
SENSITIVE_NAME = re.compile(r"(key|secret|token|passw|pwd|chat_?id|account_?(id|number|no)|iban|email|e-mail|credential|auth)",
                            re.IGNORECASE)
LIBRARIES = ("pandas", "numpy", "pyyaml", "python-dotenv", "yfinance", "matplotlib", "requests", "pytest")
EVENTS_SHOWN = 200
JOURNAL_ROWS_SHOWN = 50

# Typical shapes of secrets (SYNTHETIC examples are used in the tests). The order matters.
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1" + MASK + "@"),                       # user:password@host
    (re.compile(r"/bot[0-9]+:[A-Za-z0-9_-]+"), "/bot" + MASK),                                   # messaging bot token in a path
    (re.compile(r"\b[0-9]{6,}:[A-Za-z0-9_-]{25,}\b"), MASK),                                     # bot token alone
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer " + MASK),                    # authorization header
    (re.compile(r"(?i)\b(authorization|apikey|api[-_ ]?key|secret|token|passw(?:or)?d|pwd)([\"']?\s*[:=]\s*)([\"']?)[^\s\"',;}{]+"),
     lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{MASK}"),                                     # name = value
    (re.compile(r"(?i)\b(APCA-API-(?:KEY-ID|SECRET-KEY)|X-API-KEY)(\s*[:=]\s*)\S+"),
     lambda m: f"{m.group(1)}{m.group(2)}{MASK}"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), MASK),                                              # «sk-» keys
    (re.compile(r"\b(?:PK|AK|CK)[A-Z0-9]{16,24}\b"), MASK),                                      # broker key identifiers
    (re.compile(r"\b[A-Za-z0-9]{32,}\b"), MASK),                                                 # long alphanumeric run
    (re.compile(r"\b[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}\b"), MASK),                                  # IBAN
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), MASK),                                         # e-mail addresses
    (re.compile(r"(?i)\b(account(?:[_ ]?(?:id|number|no))?|conto)(\s*[:=#]\s*)[A-Za-z0-9-]{6,}"),
     lambda m: f"{m.group(1)}{m.group(2)}{MASK}"),                                               # account numbers
]
_URL = re.compile(r"https?://[^\s\"'<>)]+")


def _url_to_host(match: re.Match[str]) -> str:
    """Of a web address only the host stays: paths and parameters may carry identifiers."""
    host = re.sub(r"^https?://", "", match.group(0)).split("/")[0].split("?")[0]
    scheme = "https" if match.group(0).startswith("https") else "http"
    return f"{scheme}://{host.split('@')[-1]}/…"


def sensitive_values(environ: Mapping[str, str] | None = None) -> list[str]:
    """Values of the sensitive variables of THIS process (the .env file is never read here). Longest first."""
    from tsystem.monitoring.events import MIN_SECRET_LENGTH, SENSITIVE_VARIABLES
    env = os.environ if environ is None else environ
    names = set(SENSITIVE_VARIABLES) | {n for n in env if SENSITIVE_NAME.search(n)}
    values = {env[n] for n in names if n in env and len(str(env[n])) >= MIN_SECRET_LENGTH}
    return sorted(values, key=len, reverse=True)


def sanitize(text: str, environ: Mapping[str, str] | None = None) -> str:
    """Removes secrets from a text: values of sensitive variables, typical key shapes, credentials, addresses."""
    for value in sensitive_values(environ):
        text = text.replace(value, MASK)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return _URL.sub(_url_to_host, text)


def strip_sensitive_fields(value: Any) -> Any:
    """Drops from dictionaries every field whose NAME looks sensitive (key, secret, token, password, account...)."""
    if isinstance(value, dict):
        return {k: strip_sensitive_fields(v) for k, v in value.items() if not SENSITIVE_NAME.search(str(k))}
    if isinstance(value, list):
        return [strip_sensitive_fields(v) for v in value]
    return value


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "absent"


def _tail(path: Path, n: int) -> list[str] | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return None


def _fence(text: str) -> str:
    return "```\n" + text.rstrip("\n") + "\n```"


# ---------------------------------------------------------------------------------------------- sections
def section_environment() -> str:
    lines = [f"- Python {platform.python_version()} on {platform.system()} {platform.release()}"]
    for lib in LIBRARIES:
        try:
            lines.append(f"- {lib} {metadata.version(lib)}")
        except metadata.PackageNotFoundError:
            lines.append(f"- {lib}: not installed")
    return "\n".join(lines)


def section_preflight() -> str:
    return ("not run by this script (it opens the secrets file, calls the broker and runs the whole test suite). "
            "Run `python scripts/preflight.py` by hand and paste only its «[OK]/[KO]» lines.")


def section_health(cfg: dict[str, Any] | None, cfg_error: str | None, root: Path, now: datetime) -> str:
    if cfg is None:
        return f"not available: configuration unreadable ({cfg_error})"
    try:
        from tsystem.monitoring.health import check_health
        problems = check_health(cfg, now, root)
    except Exception as exc:  # noqa: BLE001 - a broken system must still produce a package
        return f"not available: the health check failed ({type(exc).__name__}: {exc})"
    if not problems:
        return "no problem found (holidays are not known to this check: confirm any missing cycle against the calendar)"
    return "\n".join(f"- [{p.severity}] {p.code}: {p.message}" for p in problems)


def section_state(cfg: dict[str, Any] | None, root: Path) -> str:
    rel = (cfg or {}).get("settings", {}).get("execution", {}).get("state_path", "state/state.json")
    path = root / rel
    if not path.exists():
        return f"absent ({rel})"
    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        data = strip_sensitive_fields(json.loads(raw))
    except json.JSONDecodeError as exc:
        return f"UNREADABLE state file ({exc.msg} at line {exc.lineno}); raw content, cleaned:\n" + _fence(raw[:4000])
    return _fence(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def section_pause(root: Path) -> str:
    from tsystem.risk import killswitch
    pause = killswitch.read_pause(root)
    lock = root / "state" / "runner.lock"
    lines = [("PAUSE ON: " + json.dumps(pause, ensure_ascii=False, default=str)) if pause else "no pause",
             "runner lock: " + (f"present ({lock.read_text(encoding='utf-8', errors='replace').strip()[:200]})" if lock.exists()
                                else "absent")]
    return "\n".join(lines)


def section_last_run(root: Path) -> str:
    path = root / "logs" / "last_run.json"
    return _fence(path.read_text(encoding="utf-8", errors="replace")) if path.exists() else "absent (logs/last_run.json)"


def read_events(root: Path) -> list[dict[str, Any]]:
    lines = _tail(root / "logs" / "events.jsonl", EVENTS_SHOWN) or []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            out.append({"time_utc": "?", "level": "?", "code": "UNREADABLE_LINE", "message": line[:200]})
    return out


def section_events(events: list[dict[str, Any]]) -> str:
    if not events:
        return "no events (logs/events.jsonl absent or empty)"
    return _fence("\n".join(json.dumps(e, ensure_ascii=False, default=str) for e in events))


def section_journal(root: Path) -> str:
    path = root / "logs" / "journal.csv"
    lines = _tail(path, JOURNAL_ROWS_SHOWN + 1)
    if not lines:
        return "no journal rows yet (logs/journal.csv absent or empty)"
    header = (path.read_text(encoding="utf-8", errors="replace").splitlines() or [""])[0]
    rows = lines if lines and lines[0] == header else [header] + lines
    return _fence("\n".join(rows[-(JOURNAL_ROWS_SHOWN + 1):]))


def section_reconciliation(events: list[dict[str, Any]]) -> str:
    rec = [e for e in events if str(e.get("code", "")).endswith("RECONCILE")]
    if not rec:
        return "no reconciliation event among the events shown"
    return _fence(json.dumps(rec[-1], ensure_ascii=False, default=str))


def section_comparison(root: Path) -> str:
    lines: list[str] = []
    files = sorted((root / "reports").glob("compare_*.csv")) if (root / "reports").exists() else []
    lines.append(f"latest comparison report: {files[-1].name}" if files else "no comparison report in reports/ (prompt 16.2)")
    try:
        weekly = json.loads((root / "reports" / "weekly_input.json").read_text(encoding="utf-8")).get("comparison")
        lines.append("comparison in the latest weekly input: " + json.dumps(weekly, ensure_ascii=False, default=str)[:1500])
    except (OSError, json.JSONDecodeError):
        lines.append("comparison in the latest weekly input: not available")
    return "\n".join(lines)


def section_fingerprints(root: Path) -> str:
    lines = [f"- config/strategies.yaml  SHA-256 {_sha(root / 'config' / 'strategies.yaml')}",
             f"- config/settings.yaml    SHA-256 {_sha(root / 'config' / 'settings.yaml')}"]
    try:
        from tsystem.learning.change_log import drift_status
        status, detail = drift_status(root)
        lines.append(f"- change log: {status} — {detail}")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"- change log: not available ({type(exc).__name__})")
    return "\n".join(lines)


def build_package(root: Path, now: datetime, environ: Mapping[str, str] | None = None) -> str:
    """The whole diagnostic package as one text. The fingerprints (hashes we computed) are the only part not cleaned."""
    cfg, cfg_error = None, None
    try:
        from tsystem.config.config import load_config, validate_config
        cfg = load_config(root)
        validate_config(cfg)
    except Exception as exc:  # noqa: BLE001
        cfg, cfg_error = None, f"{type(exc).__name__}: {exc}"
    events = read_events(root)
    parts = [("Environment and packages", section_environment()),
             ("Preflight", section_preflight()),
             ("Health check", section_health(cfg, cfg_error, root, now)),
             ("State", section_state(cfg, root)),
             ("Pause and lock", section_pause(root)),
             ("Last run of a cycle", section_last_run(root)),
             (f"Last {EVENTS_SHOWN} events", section_events(events)),
             (f"Last {JOURNAL_ROWS_SHOWN} journal rows", section_journal(root)),
             ("Last reconciliation", section_reconciliation(events)),
             ("Last paper / backtest comparison", section_comparison(root))]
    head = (f"# Diagnostic package — {now.date().isoformat()}\n\n"
            f"Generated {now.isoformat(timespec='seconds')}. READ ONLY: nothing in the system was changed. Paper trading only.\n"
            "Secrets are removed by patterns: before pasting this anywhere, search it by hand for KEY, SECRET, TOKEN, PASSWORD.\n"
            + (f"\nConfiguration problem: {sanitize(cfg_error, environ)}\n" if cfg_error else ""))
    body = "\n\n".join(f"## {i}. {title}\n\n{sanitize(content, environ)}" for i, (title, content) in enumerate(parts, 1))
    tail = f"\n\n## {len(parts) + 1}. Configuration fingerprints\n\n{section_fingerprints(root)}\n"
    return head + "\n" + body + tail


def main(argv: list[str] | None = None, root: Path = ROOT, now: datetime | None = None,
         environ: Mapping[str, str] | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    text = build_package(root, now, environ)
    folder = root / "reports"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path, n = folder / f"diagnostics_{now.date().isoformat()}.md", 1
        while path.exists():
            n += 1
            path = folder / f"diagnostics_{now.date().isoformat()}-{n}.md"
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        print(f"ERROR: the package could not be written ({exc}).")
        return 1
    print("\n".join(text.splitlines()[:12]))
    print(f"...\nWritten: {path.relative_to(root)} ({len(text.splitlines())} lines).")
    print("Before pasting it: search it by hand for KEY, SECRET, TOKEN, PASSWORD. Nothing in the system was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
