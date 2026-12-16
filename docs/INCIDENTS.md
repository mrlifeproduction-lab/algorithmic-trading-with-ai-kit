# Incident procedure (prompt 18.1)

Faced with a problem in a system that touches money (even simulated) the temptation is to «fix it quickly». The correct
order is: STOP (pause), COLLECT the evidence, EXPLAIN the cause with evidence, FIX with a test that proves the fix,
DOCUMENT. Never print or send secrets, and never open `.env`.

Use it every time: a CRITICAL event, a block, an odd order, a result you cannot explain.

## The six steps

1. **Pause** (skip if the system is already paused). The command needs the reason:

   ```
   python scripts/pause.py --reason "<short reason>"
   ```

   The pause only stops NEW entries: exits and stops go on. It closes nothing (`--flatten` is a separate, confirmed step).
2. **Collect the evidence**:

   ```
   python scripts/diagnostics.py
   ```

   It writes `reports/diagnostics_<date>.md`, cleaned of secrets, and changes nothing. Then search the file by hand for
   KEY, SECRET, TOKEN, PASSWORD. Run `python scripts/preflight.py` yourself if you want its result in the package (the script
   does not run it: preflight opens the secrets file and calls the broker); paste only its OK/KO lines.
3. **Open a NEW Claude session** and paste the text of `docs/GUIDED_DIAGNOSIS.md`. A new session has not written the code and
   does not defend it.
4. **Read the hypotheses** in `docs/incidents/<date>-<slug>.md` and run the read-only checks it lists. Decide which hypothesis
   the evidence supports.
5. **Authorise the fix** only when the cause is clear. The fix needs a regression test that FAILS before and PASSES after.
   State changes (`state.json`, the pause, orders) only with the confirmation phrases of the existing commands.
6. **Record and resume.** Complete `docs/incidents/<date>-<slug>.md` (what was wrong, the fix, the test), add an entry to the
   change log if a change was made (`scripts/propose_change.py`, prompt 17.3), and only then resume with the phrase
   `RESUME OPERATIONS` (`python scripts/resume.py --note "<what you checked, at least 10 characters>"`).

## Common mistakes

- Pasting the content of `.env` in a chat «to explain the problem».
- Fixing the code without a test that fails first and then passes.
- Removing the pause before understanding the cause.
- Fixing two problems with one change: the test no longer says which one worked.

## Where things are

| What | Where |
|---|---|
| diagnostic package | `reports/diagnostics_<date>.md` |
| text for Claude | `docs/GUIDED_DIAGNOSIS.md` |
| incident files | `docs/incidents/` |
| events and journal | `logs/events.jsonl`, `logs/journal.csv` |
| pause | `state/PAUSE` |
