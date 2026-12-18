"""The FIXED list of commands the web interface can run, and the runner that executes them.

Safety rules of this module:
- only the commands in COMMANDS can run: the browser sends an identifier, never a command line;
- no shell is used: the command is a list of arguments, so text typed in a form cannot become a second command;
- one command at a time, with a time limit;
- every command works on the PAPER account only (the scripts themselves refuse anything else);
- the output is cut to a maximum size and obvious «key = value» secrets are masked as a last safety net;
- every run is appended to logs/web_actions.csv (time, command, exit code).
"""
from __future__ import annotations

import csv
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_OUTPUT_CHARS = 200_000
MAX_PARAM_CHARS = 300
DEFAULT_TIMEOUT_S = 15 * 60
LONG_TIMEOUT_S = 45 * 60
ACTIONS_LOG = "web_actions.csv"
_SECRET = re.compile(r"(?i)\b([A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD))\b(\s*[=:]\s*)(?!(?:present|missing|to fill in)\b)\S+")


class CommandError(ValueError):
    """The request is not allowed or not valid. The message is shown to the user."""


@dataclass(frozen=True)
class Param:
    name: str
    label: str
    help: str
    via: str                 # «flag» = passed as --flag=value; «stdin» = typed to the script's prompt
    flag: str = ""
    min_chars: int = 1
    pattern: str = ""        # if given, the whole value must match this regular expression


@dataclass(frozen=True)
class Command:
    id: str
    group: str               # Check, Data, Cycles, Safety
    label: str
    description: str
    script: tuple[str, ...]  # path relative to the project folder, then fixed arguments
    level: str = "read"      # read = changes nothing · write = writes files here · paper = acts on the paper account
    confirm: str = ""        # text of the confirmation dialog; empty = no confirmation
    params: tuple[Param, ...] = ()
    timeout_s: int = DEFAULT_TIMEOUT_S
    module: tuple[str, ...] = ()   # alternative to script: python -m <module> <args>

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "group": self.group, "label": self.label, "description": self.description,
                "level": self.level, "confirm": self.confirm,
                "params": [{"name": p.name, "label": p.label, "help": p.help, "min_chars": p.min_chars}
                           for p in self.params]}


COMMANDS: tuple[Command, ...] = (
    Command("check_install", "Check", "Check the installation",
            "Verifies that Python and the required libraries are installed.",
            ("scripts/check_install.py",)),
    Command("check_env", "Check", "Check the keys file",
            "Says whether each key in the .env file is present. It never shows a value.",
            ("scripts/check_env.py",)),
    Command("check_broker", "Check", "Check the paper broker connection",
            "Connects to the PAPER account and reads equity, cash and the market clock. Sends no order.",
            ("scripts/check_broker.py",), level="read"),
    Command("health_check", "Check", "Health check",
            "Looks for missing cycles, stale data and low disk space. Only reads.",
            ("scripts/health_check.py",)),
    Command("preflight_fast", "Check", "Preflight (without tests)",
            "Every mandatory start-up check except the full test suite. Changes nothing.",
            ("scripts/preflight.py", "--skip-tests")),
    Command("preflight_full", "Check", "Preflight (with all tests)",
            "The full start-up check, including the whole test suite. It takes a few minutes.",
            ("scripts/preflight.py",), timeout_s=LONG_TIMEOUT_S),
    Command("run_tests", "Check", "Run the test suite",
            "Runs every automatic test of the kit. It takes a few minutes.",
            ("-m", "pytest", "-q"), timeout_s=LONG_TIMEOUT_S, module=("pytest",)),
    Command("dry_run_example", "Check", "Dry run with example data",
            "Builds example orders on SYNTHETIC data and a fake broker. No keys, no network, nothing is sent.",
            ("scripts/dry_run.py", "--example"), level="write"),
    Command("strategy_backtest", "Strategies", "Backtest of one of your strategies",
            "Simulates one strategy of the strategies/ folder on the selection window, with costs. The locked window is NOT read.",
            ("scripts/run_strategy.py",), level="write", timeout_s=LONG_TIMEOUT_S,
            confirm="This simulates the strategy on the selection window and records one attempt in docs/experiments.csv. "
                    "The locked window is not read and the strategy stays a candidate. Continue?",
            params=(Param("id", "Strategy", "The id of the strategy (the name of its folder).", "flag", "--id", 3,
                          r"[a-z][a-z0-9_]{2,47}"),)),
    Command("strategy_adopt", "Strategies", "Add one of your strategies to the registry",
            "Writes the strategy into config/strategies.yaml as a CANDIDATE that is switched OFF, bound to the fingerprint of its files. It does not trade.",
            ("scripts/adopt_strategy.py",), level="write",
            confirm="This adds the strategy to config/strategies.yaml as a candidate that is switched off. It will not trade. "
                    "If change control is already active the script refuses and tells you which proposal to write first. Continue?",
            params=(Param("id", "Strategy", "The id of the strategy (the name of its folder).", "flag", "--id", 3,
                          r"[a-z][a-z0-9_]{2,47}"),)),
    Command("strategy_funnel", "Strategies", "Validation funnel of a registered strategy",
            "Runs gates G1 to G5 of the validation funnel (chapter 12) on a strategy that is in the registry. It never reads the locked window.",
            ("scripts/run_funnel.py",), level="write", timeout_s=LONG_TIMEOUT_S,
            confirm="The funnel runs the validation gates G1 to G5 on the selection window. It NEVER reads the locked window (that "
                    "is a separate step, done once, in the terminal). Every trial is recorded in docs/experiments.csv and the more "
                    "trials you run, the easier it is to find a good-looking result by chance. It needs the backtester acceptance "
                    "test passed (prompt 11.3). It does not change the registry. Continue?",
            params=(Param("id", "Strategy", "The id of the strategy (the name of its folder).", "flag", "--strategy", 3,
                          r"[a-z][a-z0-9_]{2,47}"),)),
    Command("strategy_trial", "Strategies", "Put a strategy on paper trial",
            "Switches on a strategy that the funnel admitted, on the PAPER account only (play money). The locked window is not read.",
            ("scripts/start_trial.py",), level="write",
            confirm="The strategy will be traded by the evening cycle on the PAPER account, with play money. It is a trial: it has "
                    "NOT read the locked window, so the switch to LIVE stays closed until the full road is done. You can stop the "
                    "trial at any time. Continue?",
            params=(Param("id", "Strategy", "The id of the strategy (the name of its folder).", "flag", "--id", 3,
                          r"[a-z][a-z0-9_]{2,47}"),)),
    Command("strategy_trial_stop", "Strategies", "Stop the paper trial of a strategy",
            "Takes the strategy off trial: back to candidate and switched off. The next evening cycle closes what it holds.",
            ("scripts/start_trial.py", "--stop"), level="write",
            confirm="The strategy goes back to candidate and is switched off. The next evening cycle closes the positions it holds "
                    "on the paper account. Continue?",
            params=(Param("id", "Strategy", "The id of the strategy (the name of its folder).", "flag", "--id", 3,
                          r"[a-z][a-z0-9_]{2,47}"),)),
    Command("download_data", "Data", "Download market data",
            "Downloads the daily history of the tickers in your settings into data/raw.",
            ("scripts/download_data.py",), level="write", timeout_s=LONG_TIMEOUT_S),
    Command("prepare_data", "Data", "Prepare the data",
            "Cleans and checks the downloaded data and saves the research copy.",
            ("scripts/prepare_data.py",), level="write"),
    Command("build_dashboard", "Data", "Build the static dashboard file",
            "Writes reports/dashboard.html, a single page you can also open by double-click.",
            ("scripts/build_dashboard.py",), level="write"),
    Command("dry_run", "Cycles", "Dry run with your data",
            "Plans the next orders with your real data and a READ-ONLY look at the paper account. Sends nothing.",
            ("scripts/dry_run.py",), level="write"),
    Command("run_evening_dry", "Cycles", "Evening cycle, dry run",
            "Runs the whole evening cycle without sending or canceling anything and without changing your state.",
            ("scripts/run_evening.py", "--dry-run"), level="write"),
    Command("run_morning_dry", "Cycles", "Morning check, dry run",
            "Runs the morning check without changing anything.",
            ("scripts/run_morning.py", "--dry-run"), level="write"),
    Command("run_evening", "Cycles", "Run the evening cycle (paper)",
            "Decides on the last closed session and QUEUES paper orders for the next open.",
            ("scripts/run_evening.py",), level="paper",
            confirm="This sends paper orders to your SIMULATED account. The script refuses to run if it is not the right "
                    "moment or if a safety check fails. Continue?"),
    Command("run_morning", "Cycles", "Run the morning check (paper)",
            "Checks the fills, updates the state with the real prices and places the stops on the paper account.",
            ("scripts/run_morning.py",), level="paper",
            confirm="This acts on your SIMULATED account (fills check and stops). Continue?"),
    Command("pause", "Safety", "Pause the system",
            "Switches the pause on: the evening cycle then builds only exits. It does not close positions.",
            ("scripts/pause.py",), level="write",
            confirm="The system will only build exits until you resume it. Continue?",
            params=(Param("reason", "Reason", "Why you are pausing (kept in the log).", "flag", "--reason", 3),)),
    Command("resume", "Safety", "Resume after a pause",
            "Removes the pause only if the checks pass: reconciliation ok and losses back inside the thresholds.",
            ("scripts/resume.py",), level="write",
            confirm="The system will start building entries again if every check passes. Continue?",
            params=(Param("note", "What you checked", "At least 10 characters: what you verified and why it is safe.",
                          "flag", "--note", 10),
                    Param("phrase", "Confirmation phrase", "Type exactly: RESUME OPERATIONS", "stdin", "", 1))),
)
BY_ID = {c.id: c for c in COMMANDS}


def public_commands() -> list[dict[str, Any]]:
    return [c.public() for c in COMMANDS]


def mask_secrets(text: str) -> str:
    """Last safety net: hides the value after KEY/SECRET/TOKEN/PASSWORD names. The scripts never print values."""
    return _SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)


def build_argv(cmd: Command, root: Path, params: dict[str, Any]) -> tuple[list[str], str | None]:
    """Returns (argument list, text for the script's input prompt). Raises CommandError on a bad parameter."""
    argv = [sys.executable]
    if cmd.module:
        argv += ["-m", *cmd.module, *cmd.script[2:]]
    else:
        argv += [str(Path(root) / cmd.script[0]), *cmd.script[1:]]
    stdin_text: str | None = None
    given = params or {}
    unknown = set(given) - {p.name for p in cmd.params}
    if unknown:
        raise CommandError(f"Unknown field: {', '.join(sorted(unknown))}.")
    for p in cmd.params:
        value = str(given.get(p.name, "")).strip()
        if len(value) < p.min_chars:
            raise CommandError(f"«{p.label}» is required (at least {p.min_chars} characters).")
        if len(value) > MAX_PARAM_CHARS or "\n" in value or "\r" in value or "\x00" in value:
            raise CommandError(f"«{p.label}» must be one line of at most {MAX_PARAM_CHARS} characters.")
        if p.pattern and not re.fullmatch(p.pattern, value):
            raise CommandError(f"«{p.label}» has a form that is not allowed.")
        if p.via == "flag":
            argv.append(f"{p.flag}={value}")
        else:
            stdin_text = value + "\n"
    return argv, stdin_text


@dataclass
class Job:
    id: str
    command: str
    label: str
    started_utc: str
    status: str = "running"          # running · ok · failed · timeout · error
    exit_code: int | None = None
    output: str = ""
    finished_utc: str | None = None
    truncated: bool = False
    _proc: Any = field(default=None, repr=False)

    def public(self, offset: int = 0) -> dict[str, Any]:
        return {"id": self.id, "command": self.command, "label": self.label, "status": self.status,
                "exit_code": self.exit_code, "started_utc": self.started_utc, "finished_utc": self.finished_utc,
                "truncated": self.truncated, "output": self.output[offset:], "length": len(self.output)}


class JobManager:
    """Runs one command at a time in a background thread and keeps the latest jobs in memory."""

    def __init__(self, root: Path, keep: int = 20) -> None:
        self.root = Path(root)
        self.keep = keep
        self._lock = threading.Lock()
        self._jobs: list[Job] = []

    def _running(self) -> Job | None:
        return next((j for j in self._jobs if j.status == "running"), None)

    def start(self, command_id: str, params: dict[str, Any] | None, confirmed: bool) -> Job:
        cmd = BY_ID.get(command_id)
        if cmd is None:
            raise CommandError("This command is not in the list of allowed commands.")
        if cmd.confirm and not confirmed:
            raise CommandError("This command needs your confirmation.")
        argv, stdin_text = build_argv(cmd, self.root, params or {})
        if not cmd.module and not (self.root / cmd.script[0]).is_file():
            raise CommandError(f"The script {cmd.script[0]} was not found in this copy of the kit.")
        with self._lock:
            busy = self._running()
            if busy is not None:
                raise CommandError(f"«{busy.label}» is still running. Wait for it to finish.")
            job = Job(id=uuid.uuid4().hex[:10], command=cmd.id, label=cmd.label,
                      started_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            self._jobs.append(job)
            self._jobs = self._jobs[-self.keep:]
        threading.Thread(target=self._run, args=(job, cmd, argv, stdin_text), daemon=True).start()
        return job

    def _append(self, job: Job, text: str) -> None:
        text = mask_secrets(text)
        room = MAX_OUTPUT_CHARS - len(job.output)
        if room <= 0:
            job.truncated = True
            return
        job.output += text[:room]
        if len(text) > room:
            job.truncated = True

    def _run(self, job: Job, cmd: Command, argv: list[str], stdin_text: str | None) -> None:
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        deadline = time.monotonic() + cmd.timeout_s
        try:
            proc = subprocess.Popen(argv, cwd=self.root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            job._proc = proc
            if proc.stdin is not None:
                try:
                    proc.stdin.write(stdin_text or "")
                    proc.stdin.close()
                except OSError:
                    pass
            timer = threading.Timer(max(1.0, deadline - time.monotonic()), self._kill, args=(job,))
            timer.daemon = True
            timer.start()
            assert proc.stdout is not None
            for line in proc.stdout:
                self._append(job, line)
            code = proc.wait()
            timer.cancel()
            job.exit_code = code
            if job.status == "running":
                job.status = "ok" if code == 0 else "failed"
        except Exception as exc:  # noqa: BLE001 - reported to the user, never raised in the thread
            self._append(job, f"\nThe command could not be started: {type(exc).__name__}: {exc}\n")
            job.status = "error"
        finally:
            job.finished_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._log_action(job)

    def _kill(self, job: Job) -> None:
        proc = job._proc
        if proc is not None and proc.poll() is None:
            job.status = "timeout"
            self._append(job, "\nStopped: the time limit was reached.\n")
            proc.kill()

    def _log_action(self, job: Job) -> None:
        path = self.root / "logs" / ACTIONS_LOG
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            new = not path.exists() or path.stat().st_size == 0
            with path.open("a", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                if new:
                    writer.writerow(["time_utc", "kind", "name", "result", "detail"])
                writer.writerow([job.finished_utc, "command", job.command, job.status, f"exit code {job.exit_code}"])
        except OSError:
            pass  # the log is a convenience: a failure to write it must not hide the result of the command

    def get(self, job_id: str) -> Job | None:
        return next((j for j in self._jobs if j.id == job_id), None)

    def latest(self) -> list[Job]:
        return list(reversed(self._jobs))

    def stop(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None or job.status != "running" or job._proc is None:
            return False
        job.status = "failed"
        self._append(job, "\nStopped by you.\n")
        job._proc.kill()
        return True
