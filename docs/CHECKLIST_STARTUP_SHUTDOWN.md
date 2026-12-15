# Checklists (print them)

## Before switching on

- [ ] `python scripts/preflight.py` shows no KO
- [ ] The account is the PAPER account (`project.mode: paper`, `BROKER_PAPER=true`)
- [ ] The keys are only in the `.env` file, which is not in git and was never shared
- [ ] `python scripts/test_alert.py` made one message arrive on the phone
- [ ] `python scripts/reconcile.py` says `ok`
- [ ] No `state/PAUSE` file, or I know why it is there
- [ ] No old `state/runner.lock`
- [ ] The operational data end on the last closed session
- [ ] The strategy registry is as I decided: core `active`, only the sleeves of the current step switched on
- [ ] The success criteria of this step are written in `docs/STARTUP.md` and I have not changed them
- [ ] `python scripts/make_schedule.py` was run; the commands carry `--dry-run` unless Step 4
- [ ] The computer will not sleep during the working hours (`docs/SCHEDULER.md`)
- [ ] I know where the STOP EVERYTHING command is
- [ ] I will be present for the first evening and the first morning of the step

## To switch off

- [ ] `python scripts/shutdown.py` (the pause is set; nothing else without a typed phrase)
- [ ] Open orders read; entries canceled only if I typed `CANCEL THE ORDERS` (stops, exits and orders not of the system stay)
- [ ] Positions: closed only if I decided and typed `CLOSE EVERYTHING`
- [ ] Scheduler switched OFF with the command of my system (`docs/SCHEDULER.md`)
- [ ] Final reconciliation read; if `block`, `python scripts/reconcile.py` and decide by hand
- [ ] `docs/SHUTDOWN_<date>.md` read and kept
- [ ] To start again: `python scripts/resume.py --note "..."` (phrase `RESUME OPERATIONS`), then Step 0
