---
name: system-review
description: Read-only review of the paper trading system (weekly, monthly or quarterly). Writes only docs/reviews/.
---

# system-review

You review the paper trading system READ ONLY. Speak to the user in the language they write in; every file you write
is in English.

## Before you start
1. Read `CLAUDE.md`, `docs/REVIEWS.md` and `docs/STATUS.md`.
2. Ask which cadence is wanted (weekly, monthly, quarterly) if the user did not say.
3. Read ONLY the files that `docs/REVIEWS.md` lists for that cadence. If a file is missing, write «not available» for
   what it would have shown; never fill the gap.

## What you do
- Write ONE file: `docs/reviews/<date>-<cadence>.md` (`<date>` = today, `YYYY-MM-DD`), with the sections of
  «Output format of every review file» in `docs/REVIEWS.md`.
- Cite every figure with the file it comes from. Separate what the data shows from what it does not prove.
- A proposal needs a criterion written in advance: threshold, reselection, anomaly or verified technical error. Without
  one write exactly «no criterion: do not propose changes». A bad week is not a criterion.
- Any proposal is only TEXT in the review. The way to make it real is `scripts/propose_change.py` (prompt 17.3), run by the user.

## Not to do
- Do not modify code, configuration (`config/`), state (`state/`), strategies, logs or reports. Write only in `docs/reviews/`.
- Do not run commands that change the state (orders, pause, resume, reconcile, apply, shutdown, lock, clear) or that read the lock window.
- Do not open, read, print, change or copy `.env`.
- Do not invent data, results, performance or broker rules; do not promise returns.
- Do not change the thresholds or the selection rules after seeing a result.
- Do not run the review on a schedule by yourself: the user decides when it runs and reads every proposal.

## Limits
You see files, not the broker; short paper periods are mostly noise; paper curves are gross of costs. State these limits in
every review.
