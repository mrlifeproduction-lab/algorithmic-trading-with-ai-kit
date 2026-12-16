# Anti-bias audit (prompt 18.2)

An audit that trusts what the system says about itself is worthless. This one collects FACTS from files, with their
source, and has them judged by a reviewer who did not write the code. It is read only: it changes nothing.

## The ten traps

1. optimising until perfect; 2. peeking at the lock window; 3. look-ahead (using future data); 4. forgetting the costs;
5. a backtester that is not validated; 6. too few trades; 7. today's list of tickers (survivorship); 8. letting the AI
decide; 9. too much capital; 10. abandoning after a bad week.

## Steps

1. Collect the facts: `python scripts/audit_collect.py`. It writes `reports/audit_facts_<date>_<time>.json` (an older file is
   never overwritten). It never reads the lock window, never opens `.env`, never calls the broker and never runs the tests.
2. Open a NEW Claude session (see «Why a new session» below) in the same project.
3. Paste the text below. The text is in English and language-independent: the report Claude writes is in English, and
   Claude talks to you in the language you write in. The book gives a translation of this text for each language edition.
4. Read `reports/audit_<date>.md`. For every «not verifiable» decide whether to collect the missing data or to accept the limit.
5. Turn every «problem» into a proposal with `scripts/propose_change.py` (prompt 17.3), with a criterion written in advance.

## Text to paste

---
Act as an independent and skeptical reviewer of my paper trading system. You wrote nothing of this project: do not defend it. Read CLAUDE.md, docs/STATUS.md, docs/validation.md, the latest reports/audit_facts_*.json (the most recent by the date and time in its name) and the files that the facts cite as their source.

For each of the TEN traps (1 optimising until perfect; 2 peeking at the lock window; 3 look-ahead; 4 forgetting the costs; 5 backtester not validated; 6 too few trades; 7 today's list of tickers; 8 letting the AI decide; 9 too much capital; 10 abandoning after a bad week) write:
- verdict: exactly one of "under control", "to watch", "problem", "not verifiable";
- supporting facts, each with its source reference (file and line) as it appears in the JSON;
- what can NOT be concluded from those facts;
- recommended action, with its type (observation, check, technical change, strategy change).

Rules: write ONLY the file reports/audit_<date>.md, in English. Do NOT change any other file and do not run commands that change the state or that read the lock window. Do not open the .env file. If a fact is missing or has status "not verifiable", write "not verifiable" and do not assume. No market forecasts and no promises. An "under control" verdict is not a quality seal: always say what could escape. Close with the THREE most important things to do. Reply to me in the language I write in.
---

## Why a new session

The session that built the system has read its own code and decisions, and tends to find them reasonable. A new session
starts with no memory of that: it only has the facts and the sources, which is what an outside reviewer would have. An
audit made by the same session is a self-assessment.

## Limits

- The audit finds problems; it does not prove there are none. «Under control» means «nothing found in these facts».
- The facts come from files that can be incomplete or wrong. A missing file is «not verifiable», never a zero.
- Some facts need a person: how much real money would ever be at stake (trap 9), whether tickers that left the lists are
  missing from the study (trap 7).
- Every «problem» must become a tracked proposal. Filing the report without doing so defeats the purpose.
