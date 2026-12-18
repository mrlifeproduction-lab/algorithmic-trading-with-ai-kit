# Start-up in steps (paper account only)

Starting an automatic system is like opening a shop: inspection first, then a few customers, and fully open only when things work.
**This guide runs on the paper account.** Real money needs the protected GO LIVE activation of `docs/decisions/live_mode.md`, which this guide never uses.

**The rule of this document:** the success criteria below are written NOW, before starting, and are NOT changed afterwards.
If a criterion is not met, you **repeat the step or go back one step. You never move on "because it is almost there".**
The numbers of sessions are EXAMPLES: choose yours before Step 1, write them in the table at the end, and do not change them later.

How to stop at any moment: `docs/SCHEDULER.md` (box "STOP EVERYTHING") and `python scripts/shutdown.py` (see `docs/CHECKLIST_STARTUP_SHUTDOWN.md`).

## Step 0 - Preflight

- **Do:** `python scripts/preflight.py` (it runs all the tests: a couple of minutes).
- **Look at:** every line must be `[OK]`. A `[KO]` has its reason written next to it.
- **Success criterion:** zero KO. Exit code 0.
- **If not met:** fix the KO and run it again. Do not start Step 1 with a KO, not even "a small one".
- **Typical KO at the beginning:** no operational data (run the evening cycle with `--dry-run` once), alert never tested
  (`python scripts/test_alert.py`), scheduler files not generated (`python scripts/make_schedule.py`), core still `candidate`.

## Step 1 - Observation (nothing is sent)

- **Do:** every evening only `python scripts/run_evening.py --dry-run` (by hand, or with the scheduler generated WITH `--dry-run`)
  for **[5] sessions**. The next morning read `reports/dry_run_<date>.md`, `logs/last_run.json` and `logs/events.jsonl`.
- **Look at:** the orders that would be built (ticker, side, quantity, reason); the events of the 11 steps; the alerts received.
- **Success criteria (all of them):**
  1. no unexpected block (reconciliation, data, lock) in any of the sessions;
  2. every order the dry-run would build is one you can explain by reading the report (signal, regime, limits);
  3. no alert you do not understand; every WARNING or CRITICAL has a cause you identified;
  4. `scripts/health_check.py` reports no serious problem.
- **If not met:** repeat Step 1 from the first session (the count restarts) after fixing the cause.

## Step 2 - First paper cycle, core only

- **Do:** in `config/strategies.yaml` keep every sleeve `enabled: false`; the core `active`. Run the evening cycle for real (without `--dry-run`)
  and the morning check the next day, **with you present** both times. Repeat for **[3] sessions**.
- **Look at:** the orders at the broker's website (paper), `state/state.json`, `scripts/reconcile.py`.
- **Success criteria:**
  1. orders queued in the evening are executed at the open;
  2. state and broker are reconciled: `scripts/reconcile.py` says `ok` after every morning check;
  3. no duplicate order (one order per identifier);
  4. execution prices are close to the reference prices written in the report (you decided the tolerance before starting: write it below).
- **If not met:** pause (`scripts/pause.py`), understand, go back to Step 1.

## Step 3 - Sleeves, one at a time

- **Do:** switch ON one sleeve at a time (`enabled: true`, state `active`), after a new `scripts/preflight.py`. Observe it for **[10] sessions**
  before adding the next. Record each change in `docs/change_log.md`.
- **Look at:** the stop of every position (present at the broker), the differences between what the paper account does and what the backtest
  would have done (tools of Chapter 16).
- **Success criteria, for each sleeve:**
  1. every position has its stop at the broker the same morning it is confirmed;
  2. no unexpected block in the observation period;
  3. every difference between paper and backtest has an explanation you can write in one sentence.
- **If not met:** switch the sleeve off (a change through the change log, never in a hurry) and go back to the previous sleeve count.

## Step 4 - Automatic

- **Do:** generate the scheduler files WITHOUT `--dry-run` (`python scripts/make_schedule.py --live`), stop the dry-run tasks, install the new ones
  following `docs/SCHEDULER.md`. Alerts on. For the first week check the alerts and `logs/scheduler.log` every day.
- **Allowed only if:** Step 3 is passed for **every** active sleeve and Step 0 is clean on the same day.
- **Success criterion for staying in Step 4:** each day the health check has no serious problem and every evening/morning cycle is completed.
- **If not met:** run `python scripts/shutdown.py`, go back to Step 3.

## Record of the steps (fill in; do not edit the criteria)

| Step | Sessions required | Started (date) | Result (passed / repeated / back) | Signature |
|---|---|---|---|---|
| 0 Preflight | - | | | |
| 1 Observation | [5] | | | |
| 2 Core only | [3] | | | |
| 3 Sleeve 1 | [10] | | | |
| 3 Sleeve 2 | [10] | | | |
| 4 Automatic | - | | | |

Tolerance for execution prices at Step 2 (decided before starting): __________
