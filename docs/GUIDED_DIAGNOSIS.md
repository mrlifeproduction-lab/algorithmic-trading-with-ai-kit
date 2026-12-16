# Guided diagnosis (prompt 18.1)

Use this when something is wrong: a CRITICAL event, a block, an odd order, a result you cannot explain.
Follow `docs/INCIDENTS.md` (six steps). This file holds the text to paste into a NEW Claude session (step 3).
The text you paste is in English and language-independent: the incident file that Claude writes is in English, and Claude
talks to you in the language you write in. The book gives a translation of this text for each language edition.

## Before you paste

1. The system is already in pause (step 1 of `docs/INCIDENTS.md`).
2. You ran `python scripts/diagnostics.py` and have `reports/diagnostics_<date>.md`.
3. You searched that file by hand for the words KEY, SECRET, TOKEN, PASSWORD. The cleaning works on patterns: it can miss
   a secret of an unusual shape. Never paste the content of `.env`, and never type a key into the chat.

## Text to paste

---
Act as an independent and cautious incident diagnostician for my paper trading system. Read CLAUDE.md, docs/STATUS.md, reports/diagnostics_<date>.md (the most recent one) and the code files relevant to the symptoms. PHASE 1 — READ ONLY: change nothing (no code, no configuration, no state/state.json, no PAUSE file, no orders), do not run commands that change the state or that read the lock window, do not open the .env file. Reply to me in the language I write in.

Write docs/incidents/<date>-<slug>.md, in English, with these sections:
1) Symptom: what was seen, with the line or number that shows it and the file it comes from.
2) Timeline: the chronology of the relevant events, with dates and times.
3) Hypotheses: at least THREE hypotheses; for each one, what would confirm it and what would rule it out.
4) Minimal checks: for each hypothesis, one minimal check with a READ-ONLY command.
5) Most likely cause: the most likely cause and the degree of certainty (high / medium / low), saying what is missing to raise it.
6) Proposed fix: the proposed correction, without applying it.
7) Regression test: the proposed regression test, which must FAIL before the fix and PASS after it.
8) Effects on orders and state: what effect the incident has, and the fix would have, on orders, positions and state.

Rules: every statement cites file and line; if a datum is missing write "not available" and do not assume; no market forecasts, no promises. If the package contains a value that looks like a secret, stop and tell me without repeating it.

When you have written the file, STOP and WAIT for my explicit confirmation before changing any code file. NEVER change the state (state.json, PAUSE, orders) without my explicit confirmation and without the confirmation phrases of the existing commands (for example RESUME OPERATIONS, ALIGN THE STATE TO THE BROKER, REMOVE THE LOCK, CANCEL THE ORDERS, CLOSE EVERYTHING).
---

## What to expect

- Claude writes ONE file, `docs/incidents/<date>-<slug>.md`, and waits. Read the hypotheses and run the read-only checks
  yourself before you authorise anything.
- The fix needs a regression test that FAILS before the correction and PASSES after it. A test that passes both before and
  after proves nothing.
- A fix that changes a rule of a strategy is not a fix: it is a change of type «rule», and goes through `docs/REVIEWS.md` and
  prompt 17.3.

## Limits

- Claude sees files, not the broker and not your screen. The diagnosis is as good as the package.
- With few events the hypotheses are guesses: the file must say so, with the degree of certainty.
- A diagnosis is not a guarantee: it lowers the chance of fixing the wrong thing.
