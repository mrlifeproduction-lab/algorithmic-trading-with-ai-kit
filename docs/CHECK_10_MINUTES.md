# The 10-minute manual check

Do it once a week (for example on Friday evening, after the evening cycle), with a timer. If it takes more than
ten minutes, shorten it: a check that is too long stops being done. Paper trading only.

## The five steps (2 minutes each)

| # | Minutes | Action | What you look for |
|---|---------|--------|-------------------|
| 1 | 0-2 | Run `python scripts/build_dashboard.py`, then open `reports/dashboard.html` | Section **Status**: pause «no», last evening and morning cycles are the last session, heartbeat recent |
| 2 | 2-4 | Same page, section **Events**: read the WARNING and CRITICAL lines of the week | Any CRITICAL; a code that repeats every day; a code you do not understand |
| 3 | 4-6 | Check the pause and the lock: look at **Status** for the pause, and check that the file `state/runner.lock` is not left behind while nothing is running (`python scripts/health_check.py` also reports a stale lock) | A pause you did not expect; a lock left behind |
| 4 | 6-9 | Compare the **Positions** table of the dashboard with the positions shown on the broker's website (paper account) | Same tickers, same quantities. A difference is NOT corrected by hand |
| 5 | 9-10 | Write the date, the time taken and your initials in `docs/checks.md` (one line) | The check is recorded even when everything is fine |

## If something does not add up

- **Never edit `state/state.json` by hand and never «fix» the journal.** The state is aligned with the broker only by
  the system: run `python scripts/reconcile.py` (read only: it shows the differences), then, if you agree,
  `python scripts/reconcile_apply.py` and type the phrase it asks for.
- If the system is paused and you do not know why: do not remove the pause. Run `python scripts/diagnostics.py`
  (when it exists, prompt 18.1) or ask Claude to read `docs/INCIDENTS.md`. The pause is removed only with
  `python scripts/resume.py` and the phrase RESUME OPERATIONS, after you understand the cause.
- If a cycle is missing: run `python scripts/health_check.py` and read what it says; do not run the cycle by hand
  twice.
- If positions differ and you are unsure: pause (`python scripts/pause.py --reason "positions differ from the broker"`),
  write the difference in `docs/checks.md`, and look at it with a clear head.
- A bad week is not a reason to change a rule: see `docs/WEEKLY_REVIEW.md`.
