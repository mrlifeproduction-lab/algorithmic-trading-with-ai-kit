"""Preliminary check before switching the system on (prompt 15.5). It changes NOTHING and sends NO order.

Usage:  python scripts/preflight.py [--skip-tests]
Prints one line per check: [OK] / [KO] / [INFO]. Exit code 0 only if EVERY mandatory check is OK; 2 otherwise.
The tests take a couple of minutes. --skip-tests marks that check KO («not run»): a start-up needs it.
Only the paper account is used; no value of any key is ever printed (only «present» / «missing»).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import check_broker  # noqa: E402
import check_env  # noqa: E402
from tsystem.backtest.acceptance import backtester_validated  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import lock_summary  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import Broker, BrokerError  # noqa: E402
from tsystem.execution.reconcile import reconcile  # noqa: E402
from tsystem.execution.runner import market_zone  # noqa: E402
from tsystem.learning.change_log import drift_status  # noqa: E402
from tsystem.learning.experiment_log import experiments_summary  # noqa: E402
from tsystem.monitoring.health import check_health  # noqa: E402
from tsystem.risk import killswitch  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

Factory = Callable[[dict[str, Any], Path], Broker]
TestRunner = Callable[[Path], tuple[bool, str]]


@dataclass(frozen=True)
class Item:
    name: str
    status: str      # OK / KO / INFO
    detail: str = ""


def ok(name: str, detail: str = "") -> Item:
    return Item(name, "OK", detail)


def ko(name: str, detail: str) -> Item:
    return Item(name, "KO", detail)


def default_test_runner(root: Path) -> tuple[bool, str]:
    """Runs «python -m pytest -q» in the project folder."""
    try:
        done = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True, text=True,
                              timeout=1800, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"could not run the tests ({type(exc).__name__})"
    lines = [l for l in done.stdout.strip().splitlines() if l.strip()]
    return done.returncode == 0, (lines[-1] if lines else "no output")


def _captured(function: Callable[..., int], *args: Any, **kwargs: Any) -> tuple[int, str]:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = function(*args, **kwargs)
    return code, buffer.getvalue()


def check_registry(cfg: dict[str, Any]) -> Item:
    name = "strategy registry consistent"
    try:
        core, sleeves = load_strategies(cfg)
    except RegistryError as exc:
        return ko(name, str(exc))
    problems = []
    core_params = (core.info.get("params") or {}) if core is not None else {}
    core_configured = bool(core_params.get("engine") and core_params.get("safe"))
    if core_configured and core.info["state"] not in ("active", "observation"):
        problems.append(f"core state is «{core.info['state']}» (expected active or observation)")
    for s in sleeves:
        # «observation» = paper trial or a strategy under watch: it trades on paper (the switch to live checks it separately)
        if s.info["enabled"] and s.info["state"] not in ("active", "observation"):
            problems.append(f"sleeve {s.info['id']} is switched on but its state is «{s.info['state']}»")
    core_on = core is not None and core.info["state"] in ("active", "observation")
    if not core_on and not any(s.info["enabled"] for s in sleeves):
        problems.append("nothing to trade: no core configured and no strategy switched on "
                        "(put a strategy on paper trial from the Strategies page)")
    maximum = cfg["settings"]["allocation"]["max_sleeves"]
    on = sum(1 for s in sleeves if s.info["enabled"])
    if on > maximum:
        problems.append(f"{on} sleeves switched on, maximum {maximum}")
    return ko(name, "; ".join(problems)) if problems else ok(name, f"{on} sleeves switched on (maximum {maximum})")


def check_test_alert(root: Path) -> Item:
    name = "alert test sent at least once"
    try:
        lines = (root / "logs" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ko(name, "no event log: run scripts/test_alert.py by hand")
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("code") == "TEST_ALERT_SENT" and (rec.get("details") or {}).get("sent") is True:
            return ok(name, f"event TEST_ALERT_SENT of {rec.get('time_utc')}")
    return ko(name, "no TEST_ALERT_SENT with sent=true in logs/events.jsonl: run scripts/test_alert.py by hand")


def check_scheduler_files(root: Path) -> Item:
    name = "scheduler files generated"
    folder = root / "scheduler"
    files = [p for p in folder.rglob("*") if p.is_file() and p.name != ".gitkeep"] if folder.exists() else []
    return ok(name, f"{len(files)} files in scheduler/") if files else ko(name, "run scripts/make_schedule.py")


def check_status_doc(root: Path) -> Item:
    name = "docs/STATUS.md present with the phase E row"
    try:
        text = (root / "docs" / "STATUS.md").read_text(encoding="utf-8")
    except OSError:
        return ko(name, "docs/STATUS.md missing")
    return ok(name, "present (only the presence is checked: reading it is up to you)") if "E · Execution" in text \
        else ko(name, "no «E · Execution» row")


def run_preflight(root: Path, factory: Factory | None = None, test_runner: TestRunner | None = None,
                  skip_tests: bool = False, now: datetime | None = None) -> list[Item]:
    items: list[Item] = []
    now = now or datetime.now(timezone.utc)
    # 1) tests
    if skip_tests:
        items.append(ko("all tests pass", "not run (--skip-tests)"))
    else:
        passed, line = (test_runner or default_test_runner)(root)
        items.append(ok("all tests pass", line) if passed else ko("all tests pass", line))
    # 2) configuration and mode
    try:
        cfg = load_config(root)
        validate_config(cfg)
    except ConfigError as exc:
        items.append(ko("configuration valid", str(exc)))
        return items
    items.append(ok("configuration valid"))
    mode = cfg["settings"]["project"]["mode"]
    items.append(ok("project.mode = paper") if mode == "paper" else ko("project.mode = paper", f"found «{mode}»"))
    items.append(ok("backtester validated") if backtester_validated(root)
                 else ko("backtester validated", "run scripts/run_acceptance.py"))
    # 3) keys
    code, _ = _captured(check_env.main, root)
    items.append(ok("keys present (check_env)", "names only, values never shown") if code == 0
                 else ko("keys present (check_env)", "run scripts/check_env.py and fill in the .env file"))
    # 4) broker connection
    broker: Broker | None = None
    code, _ = _captured(check_broker.main, root, factory)
    items.append(ok("connection to the paper account (check_broker)") if code == 0
                 else ko("connection to the paper account (check_broker)", f"exit code {code}: run scripts/check_broker.py"))
    if code == 0:
        try:
            broker = (factory or AlpacaPaperBroker.from_environment)(cfg, root)
        except BrokerError as exc:
            items.append(ko("broker usable", str(exc)))
    # 5) reconciliation
    name = "reconciliation «ok»"
    state_path = root / cfg["settings"]["execution"]["state_path"]
    try:
        state = st.load_state(state_path)
        if broker is None:
            items.append(ko(name, "broker not available"))
        else:
            report = reconcile(state, broker, cfg, now.astimezone(market_zone(cfg)).date())
            items.append(ok(name) if report.outcome == "ok" else ko(name, f"outcome «{report.outcome}»: run scripts/reconcile.py"))
    except st.StateError as exc:
        items.append(ko(name, f"state not readable: {exc}"))
    except BrokerError as exc:
        items.append(ko(name, f"broker error: {exc}"))
    # 6) health-based items (data, lock, disk) and pause
    calendar = broker.is_trading_day if broker is not None else None
    try:
        problems = check_health(cfg, now, root, calendar)
    except Exception as exc:  # noqa: BLE001 - the calendar of the broker may fail
        problems = []
        items.append(ko("health check readable", f"{type(exc).__name__}"))
    by_code = {p.code: p for p in problems}
    meta = list((root / "data" / "operational").glob("*.meta.json")) if (root / "data" / "operational").exists() else []
    if not meta:
        items.append(ko("operational data up to date", "no operational data: run the evening cycle with --dry-run"))
    elif "HEALTH_DATA_OLD" in by_code:
        items.append(ko("operational data up to date", by_code["HEALTH_DATA_OLD"].message))
    else:
        items.append(ok("operational data up to date", f"{len(meta)} tickers"))
    items.append(ko("no stale lock", by_code["HEALTH_STALE_LOCK"].message) if "HEALTH_STALE_LOCK" in by_code
                 else ok("no stale lock"))
    items.append(ko("free disk space", by_code["HEALTH_DISK"].message) if "HEALTH_DISK" in by_code else ok("free disk space"))
    items.append(check_registry(cfg))
    drift_state, drift_detail = drift_status(root)
    if drift_state == "ok":
        items.append(ok("configuration matches the change log"))
    elif drift_state == "no_baseline":
        items.append(Item("configuration matches the change log", "INFO", drift_detail))
    else:
        items.append(ko("configuration matches the change log", drift_detail))
    items.append(check_test_alert(root))
    items.append(check_scheduler_files(root))
    items.append(check_status_doc(root))
    # 7) information
    pause = killswitch.read_pause(root)
    items.append(Item("pause", "INFO", f"ACTIVE: {pause.get('reason')}" if pause else "not active"))
    try:
        items.append(Item("looks at the locked window (lock_summary)", "INFO", f"{lock_summary(cfg, root)['reads']} reads"))
    except Exception as exc:  # noqa: BLE001
        items.append(Item("looks at the locked window (lock_summary)", "INFO", f"not readable ({type(exc).__name__})"))
    try:
        trials = int(experiments_summary(cfg, "idea", root)["trials"].sum())
        items.append(Item("test attempts logged (experiments_summary)", "INFO", f"{trials} attempts"))
    except Exception as exc:  # noqa: BLE001
        items.append(Item("test attempts logged (experiments_summary)", "INFO", f"not readable ({type(exc).__name__})"))
    return items


def exit_code(items: list[Item]) -> int:
    return 0 if all(i.status != "KO" for i in items) else 2


def _save_result(root: Path, items: list[Item], skipped_tests: bool) -> None:
    """Remembers the outcome (state/preflight_last.json): the switch to live trading needs a recent full pass."""
    from tsystem.execution import trading_mode

    record = {"time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": exit_code(items) == 0,
              "tests_run": not skipped_tests, "mode": trading_mode.read_mode(root)}
    try:
        trading_mode._write_json(Path(root) / trading_mode.PREFLIGHT_FILE, record)
    except OSError:
        pass  # a failure to write the note only means that live cannot be switched on yet


def main(argv: list[str] | None = None, root: Path = ROOT, factory: Factory | None = None,
         test_runner: TestRunner | None = None) -> int:
    parser = argparse.ArgumentParser(description="Preliminary check before switching the system on.")
    parser.add_argument("--skip-tests", action="store_true", help="do not run the tests (the check counts as KO)")
    args = parser.parse_args(argv)
    items = run_preflight(root, factory, test_runner, args.skip_tests)
    _save_result(root, items, args.skip_tests)
    for i in items:
        print(f"[{i.status}] {i.name}" + (f" — {i.detail}" if i.detail else ""))
    bad = [i for i in items if i.status == "KO"]
    print(f"PREFLIGHT: {sum(i.status == 'OK' for i in items)} OK, {len(bad)} KO. "
          + ("You may go on to Step 1 of docs/STARTUP.md." if not bad else "Solve every KO before going on."))
    print("The connection to the REAL paper service is only as good as this run: nothing here proves the orders.")
    return exit_code(items)


if __name__ == "__main__":
    sys.exit(main())
