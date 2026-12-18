# Scheduler: running the system by itself (paper account only)

> ## STOP EVERYTHING
> Run the "stop all" file of your system. Nothing is deleted: the tasks stay installed but disabled.
>
> | System | Command (run from the project folder) |
> |---|---|
> | Windows | `scheduler\windows\stop_all.cmd` |
> | macOS | `sh scheduler/macos/stop_all.sh` |
> | Linux, cron | `sh scheduler/linux/stop_all_cron.sh` |
> | Linux, systemd | `sh scheduler/linux/stop_all_systemd.sh` |
>
> Stopping the scheduler does NOT cancel the orders and the stops already at the broker. To also stop the system itself
> use `python scripts/pause.py --reason "..."` (see prompt 15.2). The stops placed at the broker keep protecting the satellites.

## How it works

The scheduler does not know the market hours. It calls four scripts every `scheduler.poll_minutes` (15) with `--if-due`.
Each script asks, in the **market** time zone, "is it the right moment, and is today's work not already done?". If not, it prints
`not due: <reason>`, writes one line in `logs/scheduler.log` and exits with code 0.

| Task | Acts when |
|---|---|
| evening (`run_evening.py`) | after the close + `evening_after_close_minutes`, until the next open - `evening_min_minutes_before_open`, and the cycle of that session is not completed |
| morning (`run_morning.py`) | trading day, after the open + `morning_after_open_minutes`, before the close, check not completed, previous evening cycle present |
| tick (`tick.py`) | the market is open (clock of the broker, so half days are right) and the last tick is older than `scheduler.tick_minutes` (30) |
| health (`health_check.py`) | always |

The scripts are idempotent (prompt 15.1): calling them many times is safe. On a half day the real close is earlier than the nominal
one in `settings.yaml`: the evening cycle is only a little later, never earlier; the tick follows the real clock of the broker.

## Daylight saving time: why there is no fixed local hour

Italy and the USA change the clock on different dates, so for about a week in spring and a week in autumn the distance between the two
changes. Example: the US close (16:00 New York) is 22:00 in Rome normally, but 21:00 in Rome between 8 and 29 March 2026. A task fixed at
22:05 Rome time would run an hour after the right moment in those weeks. Here the scripts compute the market time with the time zone
database and the scheduler only "knocks every 15 minutes".

## Generate the files (nothing is installed)

Run it **on the computer where the system will work**, with the virtual environment active:

    python scripts/make_schedule.py

It writes `scheduler/windows`, `scheduler/macos` and `scheduler/linux` (use `--system windows|macos|linux` for one only) with the absolute
paths of the project and of the Python of the virtual environment. By default every command carries `--dry-run`: the scripts look and
report but send nothing. Add `--live` only after the checks below. The `scheduler/` folder is not uploaded to git (it contains your paths).

## Install ONE test task first

Pick the **health** task if you want the safest first test (it only reads), or **tick** with `--dry-run`. Then watch `logs/scheduler.log`:
every 15 minutes a line must appear, and outside the right time it must say `not due`.

### Windows (Task Scheduler)
1. Install one task: `schtasks /Create /TN "TSYSTEM-health" /XML "scheduler\windows\TSYSTEM-health.xml" /F`
2. Check it exists and see the last run: `schtasks /Query /TN "TSYSTEM-health" /V /FO LIST` (fields "Last Run Time", "Last Result").
3. All four tasks: `scheduler\windows\install.cmd`; check: `scheduler\windows\check.cmd`.
4. Stop: `scheduler\windows\stop_all.cmd` (resume with `start_all.cmd`). Uninstall: `scheduler\windows\uninstall.cmd`.
The XML asks Windows to run a missed start as soon as possible, to wake the computer, to start no second copy and to stop a run after 30 minutes.

### macOS (launchd)
1. Install: `sh scheduler/macos/install.sh` (copies the four `.plist` files into `~/Library/LaunchAgents` and loads them).
   For one task only, copy and load that single plist by hand with the same two commands the script uses.
2. Check: `sh scheduler/macos/check.sh`, or `launchctl print gui/$(id -u)/com.tsystem.health`.
3. Stop: `sh scheduler/macos/stop_all.sh`. Uninstall: `sh scheduler/macos/uninstall.sh`.
A launchd interval job is not made up after sleep: it runs again at the next interval after wake-up (the evening window is wide enough for that). The output of each task is in `logs/launchd_<task>.log`.

### Linux, cron
1. Install: `sh scheduler/linux/install_cron.sh` (adds the four lines marked `# TSYSTEM`, keeps your other lines).
2. Check: `sh scheduler/linux/check_cron.sh`; the output of each task is in `logs/cron_<task>.log`.
3. Stop and uninstall: `sh scheduler/linux/stop_all_cron.sh` (it removes the marked lines).

### Linux, systemd (alternative to cron)
1. Install: `sh scheduler/linux/install_systemd.sh` (user timers, no administrator rights).
2. Check and last run: `sh scheduler/linux/check_systemd.sh`, `journalctl --user -u tsystem-health.service -n 20`.
3. Stop: `sh scheduler/linux/stop_all_systemd.sh`. Uninstall: `sh scheduler/linux/uninstall_systemd.sh`.
The timers use `Persistent=true`: a run missed while the computer was off is made up at the next start.

## Going from dry-run to real paper trading

1. Leave the `--dry-run` tasks for at least a few sessions. Read `logs/scheduler.log`, `logs/events.jsonl`, `reports/dry_run_<date>.md`.
2. Only when everything is as expected: `python scripts/make_schedule.py --live`, then stop the old tasks, install the new files.
3. «Live» here only means «not a dry run»: the account is the one of the current mode, PAPER unless you switched GO LIVE on (docs/decisions/live_mode.md). The scheduled cycles follow the mode written in `state/trading_mode.json`.

## Always-on computer

- **Sleep.** If the computer sleeps at the planned time, the cycle is skipped. Disable sleep during the working hours (Windows: Power options,
  "sleep: never" while plugged in; macOS: Battery/Energy settings, prevent automatic sleep, or run `caffeinate -s` in a terminal; Linux:
  power settings or `systemd-inhibit`). Enable "wake to run" where available: the Windows XML already asks for it; on macOS use
  scheduled power-on in the energy settings.
- **If the computer is off.** No decision is lost silently: the evening cycle can still run later inside its window (until 30 minutes before the next
  open), and the health check reports a missing cycle as soon as the computer is on again (alert "cycle not run"). The stops already placed at
  the broker keep protecting the satellite positions.
- Keep the clock of the computer synchronized: the scripts trust it.

## Where to run the system (by category)

| Option | Advantages | Risks | Keys |
|---|---|---|---|
| Your own computer | no extra cost, you see everything | sleeps, updates, restarts, travel; the cycles are missed | the `.env` stays in your folder; protect the computer with a password and disk encryption |
| An always-on computer or server at home | stable, off the daily-use machine | power cuts, home network down, you must maintain it | the `.env` lives on a machine other people may reach: limit access, keep it off shared folders |
| A cloud service | always on, good network | you rely on a provider, configuration errors, the files are outside your home | the keys live on a remote machine: use the provider's secret store when available, restrict access, never put them in the code or the repository |

For all options: paper account keys only, never in the repository, never shared (Claude included).

## Files

`scripts/make_schedule.py` (generator), `scheduler/` (generated), `logs/scheduler.log` (one line per call: time, script, outcome),
`logs/cron_*.log`, `logs/launchd_*.log` (output of the tasks). Settings: `config/settings.yaml`, section `scheduler`
(`poll_minutes` must divide 60; `tick_minutes` is not smaller than `poll_minutes`).
