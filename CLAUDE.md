# Project rules — Algorithmic trading system (research and paper trading by default)

## Purpose
Build, test and monitor a trading system in Python on daily bars. The system trades in paper trading by default; live trading exists only through the protected activation of rule 4. The working method is SISTEMA: Structure, Investigation, Strategy, Test, Execution, Monitoring, Learning. The architecture is in docs/ARCHITECTURE.md: it must be respected.

## Language
- Everything written in the repository is in English: code, names, comments, docstrings, messages printed by scripts, HTML reports and user interface, generated documents and logs.
- Talk to me (explanations, summaries, questions, end-of-task report) in the language I write in.

## Inviolable rules
1. A single source of signals (src/tsystem/signals/rules.py): backtest and paper use the same code.
2. Decide at the close of the bar and execute at the next open. No signal may use information later than its date.
3. The risk module can only reduce orders and positions, never increase them.
4. Default mode: paper. Live trading (real money) exists only as an operational state, switched on through the protected activation of docs/decisions/live_mode.md (disclaimer + typed phrase, separate live keys, a full preflight in the last 24 hours, tighter limits) and always off again at every start of the interface. The settings (`project.mode`) accept only «paper». The code may know only the two documented Alpaca addresses and must never send paper keys to the live address or live keys to the paper one.
5. The .env file contains the secrets: do not open it, do not read it, do not print it, do not change it, do not copy it. You may only check the PRESENCE of the keys with scripts/check_env.py, without showing their values.
6. Every order has a unique identifier built from date, ticker, side and strategy: the same order cannot be sent twice.
7. When in doubt, do not trade and warn.
8. Never invent market data, backtest results, performance, versions, times or broker rules. If you are not sure, say so and say where to check.
9. No strategy rule changes because of recent results: every change goes through the change log (docs/change_log.md) and a new complete test.
10. Every test attempt (failed ones too) is logged in docs/experiments.csv. The lock window is read ONLY ONCE per strategy, after all choices are made.

## How to work on each task
- One module per task. Before writing code, summarize in 5 lines what you will do, which files you will touch, which assumptions you make. If an essential piece of information is missing, ask for it.
- Touch only the files of the task. If something else needs changing, stop and propose it.
- Exact path of every file; complete code, not fragments; file and function names in snake_case; type hints.
- State the dependencies, the exact command to run and the expected result.
- Write tests (pytest) and RUN them for real. Report the real command and output. Never declare passed a test that was not run.
- Handle errors with clear messages (missing data, absent files, wrong configuration); when in doubt, stop with an explicit error.
- Distrust results that look too good: look for look-ahead, missing costs, wrong data before presenting them.
- Explain every technical term the first time it appears, in plain words.

## End-of-task format
DONE / FILES TOUCHED / HOW TO RUN / EXPECTED RESULT / TESTS RUN (with output) / NOT VERIFIED / NEXT STEP.
At the end of every task update docs/STATUS.md (row of the phase, files touched, tests run, things not verified).

## Allowed libraries
pandas, numpy, pyyaml, python-dotenv, yfinance, matplotlib, requests, pytest; the broker SDK only in src/tsystem/execution/. No database, no web framework. Adding a library requires a reason and my approval.

## Where the settings live
All changeable values (tickers, dates, costs, capital, limits) live in config/settings.yaml, config/strategies.yaml and config/risk.yaml. No "magic" numbers in the code: they are read from the configuration.
