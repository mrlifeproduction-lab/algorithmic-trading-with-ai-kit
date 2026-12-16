"""Generates the files of the scheduler (prompt 15.4). It INSTALLS NOTHING and runs no command.

Usage:  python scripts/make_schedule.py [--system windows|macos|linux|all] [--live] [--root PATH] [--python PATH]
                                         [--output FOLDER]
Run it on the computer where the system will work: the files contain the ABSOLUTE paths of the project and of the
Python of the virtual environment (detected in .venv or venv, otherwise the Python that runs this script).
By default every command carries --dry-run (the scripts look and report, but send nothing): the first time you watch
what happens. --live removes --dry-run from the commands (do it only after the checks of docs/SCHEDULER.md).
Five tasks: evening, morning, tick, health, weekly. All are called every scheduler.poll_minutes with --if-due: the scripts
decide, in the MARKET time zone, if it is the right moment. The files are written in scheduler/ (ignored by git:
they contain the paths of your computer). The commands to install, check, STOP and uninstall are in
scheduler/<system>/*.cmd or *.sh and in docs/SCHEDULER.md. No key or secret is ever written in these files.
"""
from __future__ import annotations

import argparse
import plistlib
import re
import shlex
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402

TASK_NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
SYSTEMS = ("windows", "macos", "linux")
MARKER = "# TSYSTEM"   # at the end of every crontab line: it is how the stop command finds them


@dataclass(frozen=True)
class Task:
    name: str
    script: str
    description: str
    dry_run_option: bool    # health_check has no --dry-run: it only reads


TASKS: tuple[Task, ...] = (
    Task("evening", "run_evening.py", "Evening cycle: decide on the last closed session and queue the orders.", True),
    Task("morning", "run_morning.py", "Morning check: executions, real prices, stops.", True),
    Task("tick", "tick.py", "In-session check: daily loss, drawdown, stops.", True),
    Task("health", "health_check.py", "Health check: are the cycles being done? Sends alerts.", False),
    Task("weekly", "weekly_report.py", "Weekly report: produced once, after the last session of the week.", False),
)


def is_windows_path(text: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", text)) or "\\" in text


def join(base: str, *parts: str) -> str:
    """Joins a path in the style of the target system (Windows with backslashes, otherwise slashes)."""
    return str(PureWindowsPath(base, *parts)) if is_windows_path(base) else str(PurePosixPath(base, *parts))


def detect_python(root: Path) -> str:
    """Python of the virtual environment of the project, otherwise the one that runs this script."""
    for candidate in (root / ".venv" / "Scripts" / "python.exe", root / ".venv" / "bin" / "python",
                      root / "venv" / "Scripts" / "python.exe", root / "venv" / "bin" / "python"):
        if candidate.exists():
            return str(candidate)
    return sys.executable


def arguments(task: Task, root: str, live: bool) -> list[str]:
    """Arguments after the interpreter: absolute script path, --if-due and (by default) --dry-run."""
    args = [join(root, "scripts", task.script), "--if-due"]
    if task.dry_run_option and not live:
        args.append("--dry-run")
    return args


def task_name(task: Task) -> str:
    return f"TSYSTEM-{task.name}"


# ----------------------------------------------------------------------------- Windows
def windows_xml(task: Task, root: str, python: str, poll: int, live: bool) -> bytes:
    """Task Scheduler definition (XML 1.2, UTF-16). Repeats every poll minutes, runs a missed start as soon as possible,
    wakes the computer, does not start a second copy, limit of 30 minutes per run."""
    ET.register_namespace("", TASK_NS)

    def el(parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
        node = ET.SubElement(parent, f"{{{TASK_NS}}}{tag}")
        if text is not None:
            node.text = text
        return node

    top = ET.Element(f"{{{TASK_NS}}}Task", {"version": "1.2"})
    el(el(top, "RegistrationInfo"), "Description", f"TSYSTEM paper - {task.description}")
    trigger = el(el(top, "Triggers"), "TimeTrigger")
    repetition = el(trigger, "Repetition")
    el(repetition, "Interval", f"PT{poll}M")
    el(repetition, "StopAtDurationEnd", "false")
    el(trigger, "StartBoundary", "2026-01-01T00:00:00")
    el(trigger, "Enabled", "true")
    principal = el(el(top, "Principals"), "Principal")
    principal.set("id", "Author")
    el(principal, "LogonType", "InteractiveToken")
    el(principal, "RunLevel", "LeastPrivilege")
    settings = el(top, "Settings")
    for tag, value in (("MultipleInstancesPolicy", "IgnoreNew"), ("DisallowStartIfOnBatteries", "false"),
                       ("StopIfGoingOnBatteries", "false"), ("AllowHardTerminate", "true"),
                       ("StartWhenAvailable", "true"), ("RunOnlyIfNetworkAvailable", "true"),
                       ("AllowStartOnDemand", "true"), ("Enabled", "true"), ("Hidden", "false"),
                       ("WakeToRun", "true"), ("ExecutionTimeLimit", "PT30M")):
        el(settings, tag, value)
    actions = el(top, "Actions")
    actions.set("Context", "Author")
    exe = el(actions, "Exec")
    el(exe, "Command", python)
    el(exe, "Arguments", " ".join(f'"{a}"' if " " in a else a for a in arguments(task, root, live)))
    el(exe, "WorkingDirectory", root)
    return ET.tostring(top, encoding="utf-16", xml_declaration=True)


def windows_commands(root: str, folder: str) -> dict[str, str]:
    def each(template: str) -> str:
        return "\n".join(template.format(name=task_name(t), xml=join(folder, f"{task_name(t)}.xml")) for t in TASKS)

    head = "@echo off\nREM Generated by scripts/make_schedule.py. Read docs/SCHEDULER.md before running.\n"
    return {
        "install.cmd": head + each('schtasks /Create /TN "{name}" /XML "{xml}" /F'),
        "check.cmd": head + each('schtasks /Query /TN "{name}" /V /FO LIST'),
        "stop_all.cmd": head + "REM STOPS EVERYTHING: the tasks stay installed but disabled and the running ones end.\n"
                        + each('schtasks /Change /TN "{name}" /DISABLE\nschtasks /End /TN "{name}"'),
        "start_all.cmd": head + each('schtasks /Change /TN "{name}" /ENABLE'),
        "uninstall.cmd": head + each('schtasks /Delete /TN "{name}" /F'),
    }


# ----------------------------------------------------------------------------- macOS
def macos_plist(task: Task, root: str, python: str, poll: int, live: bool) -> bytes:
    data = {"Label": f"com.tsystem.{task.name}", "ProgramArguments": [python, *arguments(task, root, live)],
            "WorkingDirectory": root, "StartInterval": poll * 60, "RunAtLoad": False,
            "StandardOutPath": join(root, "logs", f"launchd_{task.name}.log"),
            "StandardErrorPath": join(root, "logs", f"launchd_{task.name}.log")}
    return plistlib.dumps(data)


def macos_commands(folder: str) -> dict[str, str]:
    head = "#!/bin/sh\n# Generated by scripts/make_schedule.py. Read docs/SCHEDULER.md before running.\n"
    agents = "$HOME/Library/LaunchAgents"
    out: dict[str, list[str]] = {"install.sh": [], "check.sh": [], "stop_all.sh": [], "uninstall.sh": []}
    for t in TASKS:
        label, plist = f"com.tsystem.{t.name}", f"{agents}/com.tsystem.{t.name}.plist"
        out["install.sh"] += [f'mkdir -p "{agents}"', f'cp "{join(folder, label + ".plist")}" "{plist}"',
                              f'launchctl bootstrap gui/$(id -u) "{plist}"']
        out["check.sh"] += [f"launchctl print gui/$(id -u)/{label} | head -20"]
        out["stop_all.sh"] += [f"launchctl bootout gui/$(id -u)/{label}"]
        out["uninstall.sh"] += [f"launchctl bootout gui/$(id -u)/{label} 2>/dev/null", f'rm -f "{plist}"']
    return {k: head + "\n".join(v) + "\n" for k, v in out.items()}


# ----------------------------------------------------------------------------- Linux
def cron_minute_field(poll: int) -> str:
    return "0" if poll >= 60 else f"*/{poll}"


def cron_lines(root: str, python: str, poll: int, live: bool) -> list[str]:
    lines = []
    for t in TASKS:
        command = " ".join(shlex.quote(a) for a in [python, *arguments(t, root, live)])
        log = shlex.quote(join(root, "logs", f"cron_{t.name}.log"))
        lines.append(f"{cron_minute_field(poll)} * * * * cd {shlex.quote(root)} && {command} >> {log} 2>&1 {MARKER}")
    return lines


def systemd_units(task: Task, root: str, python: str, poll: int, live: bool) -> dict[str, str]:
    command = " ".join(shlex.quote(a) for a in [python, *arguments(task, root, live)])
    name = f"tsystem-{task.name}"
    calendar = "hourly" if poll >= 60 else f"*:0/{poll}"
    return {f"{name}.service": f"[Unit]\nDescription=TSYSTEM paper - {task.description}\n\n[Service]\nType=oneshot\n"
                               f"WorkingDirectory={root}\nExecStart={command}\n",
            f"{name}.timer": f"[Unit]\nDescription=TSYSTEM paper - {task.name} every {poll} minutes\n\n[Timer]\n"
                             f"OnCalendar={calendar}\nPersistent=true\nUnit={name}.service\n\n[Install]\nWantedBy=timers.target\n"}


def linux_commands(folder: str) -> dict[str, str]:
    head = "#!/bin/sh\n# Generated by scripts/make_schedule.py. Read docs/SCHEDULER.md before running.\n"
    cron_file = join(folder, "tsystem.cron")
    units = " ".join(f"tsystem-{t.name}.timer" for t in TASKS)
    unit_dir = "$HOME/.config/systemd/user"
    return {
        "install_cron.sh": head + f'( crontab -l 2>/dev/null | grep -v "{MARKER}" ; cat "{cron_file}" ) | crontab -\n',
        "check_cron.sh": head + f'crontab -l | grep "{MARKER}"\n',
        "stop_all_cron.sh": head + f'crontab -l 2>/dev/null | grep -v "{MARKER}" | crontab -\n',
        "install_systemd.sh": head + f'mkdir -p "{unit_dir}"\ncp "{join(folder, "systemd")}"/tsystem-* "{unit_dir}/"\n'
                              f"systemctl --user daemon-reload\nsystemctl --user enable --now {units}\n",
        "check_systemd.sh": head + "systemctl --user list-timers 'tsystem-*'\n",
        "stop_all_systemd.sh": head + f"systemctl --user disable --now {units}\n",
        "uninstall_systemd.sh": head + f"systemctl --user disable --now {units}\n"
                                f'rm -f "{unit_dir}"/tsystem-*\nsystemctl --user daemon-reload\n',
    }


# ----------------------------------------------------------------------------- writing
def generate(cfg: dict, root: str, python: str, output: Path, systems: tuple[str, ...], live: bool) -> list[Path]:
    """Writes the files and returns their list. Runs NO installation command."""
    poll = int(cfg["settings"]["scheduler"]["poll_minutes"])
    written: list[Path] = []

    def write(path: Path, content: str | bytes, newline: str | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            with path.open("w", encoding="utf-8", newline=newline) as handle:
                handle.write(content)
        written.append(path)

    if "windows" in systems:
        folder = output / "windows"
        for t in TASKS:
            write(folder / f"{task_name(t)}.xml", windows_xml(t, root, python, poll, live))
        for name, text in windows_commands(root, join(root, "scheduler", "windows")).items():
            write(folder / name, text.replace("\n", "\r\n") + "\r\n", newline="")
    if "macos" in systems:
        folder = output / "macos"
        for t in TASKS:
            write(folder / f"com.tsystem.{t.name}.plist", macos_plist(t, root, python, poll, live))
        for name, text in macos_commands(join(root, "scheduler", "macos")).items():
            write(folder / name, text)
    if "linux" in systems:
        folder = output / "linux"
        write(folder / "tsystem.cron", "\n".join(cron_lines(root, python, poll, live)) + "\n")
        for t in TASKS:
            for name, text in systemd_units(t, root, python, poll, live).items():
                write(folder / "systemd" / name, text)
        for name, text in linux_commands(join(root, "scheduler", "linux")).items():
            write(folder / name, text)
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="Generates the scheduler files (installs nothing).")
    parser.add_argument("--system", choices=(*SYSTEMS, "all"), default="all")
    parser.add_argument("--live", action="store_true", help="commands WITHOUT --dry-run (only after the checks)")
    parser.add_argument("--root", default=None, help="absolute project path to write in the files (default: this project)")
    parser.add_argument("--python", default=None, help="absolute path of the Python to write in the files")
    parser.add_argument("--output", default=None, help="folder where to write (default: scheduler/)")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    root = args.root or str(ROOT)
    if not (is_windows_path(root) or root.startswith("/")):
        print("ERROR: --root must be an absolute path.")
        return 1
    python = args.python or detect_python(ROOT)
    systems = SYSTEMS if args.system == "all" else (args.system,)
    output = Path(args.output) if args.output else ROOT / "scheduler"
    files = generate(cfg, root, python, output, systems, args.live)
    print(f"Files written ({len(files)}); NOTHING was installed or started:")
    for f in files:
        print(f"  {f}")
    print("Mode:", "LIVE (no --dry-run)" if args.live else "DRY-RUN (commands carry --dry-run)")
    print("Next: read docs/SCHEDULER.md, then install ONE test task by hand.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
