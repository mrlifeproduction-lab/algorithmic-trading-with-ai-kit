# Architecture of the trading system

> Reference for every task (chapter 3 of the book). No performance figures, no market data.

## A. Purpose and scope

**It does:** research on daily bars of highly liquid ETFs, backtest, validation and paper trading, with monitoring and periodic reviews. The account is made of a **core** (slow component, rotating between an «engine» asset and a «safe» asset according to the trend regime) and of **sleeves** (short, replaceable strategies). The core/sleeves split is a parameter.

**It does not do:** live trading, leverage, fast trading, use of an AI that sends orders. The AI can at most give an optional opinion on the core only, and that opinion can only reduce risk.

## B. Non-negotiable principles

1. A single source of signals: backtest and paper use the same code.
2. Decision at the close of the bar, execution at the next open.
3. The risk layer can only reduce orders and positions, never increase them.
4. Paper by default. Live (real money) exists only through the protected activation of docs/decisions/live_mode.md and is switched off at every start of the interface.
5. The keys live only in the `.env` file, never in chat, in the logs or in the repository.
6. Every order is idempotent: it has a unique identifier built from date, ticker, side and strategy.
7. Fail-safe: when in doubt, do not trade and warn.
8. No test is declared passed unless it was run, and its output is kept.
9. No rule changes because of recent results: every change goes through a logged cycle.
10. Every test attempt is logged, failed ones included.

## C. Data flows

1. **Research:** data provider → `data/raw` → cleaning and checks → `data/processed` → asset study and regimes → signals → backtest → validation → report.
2. **Evening cycle:** execution lock → market calendar → reconciliation with the broker → data → regimes → signals → [optional AI layer, core only, reduction only] → weights → risk → queued orders → logs and alerts.
3. **Morning check** (after the open): check of the fills → placement of the stops → reconciliation → logs and alerts.

## D. Modules

Paths relative to `src/tsystem/`. Each module has a single responsibility and a dedicated test.

| Phase | Module | Function | Input → Output |
|---|---|---|---|
| S | `config/config.py` | loads and validates the settings; reproducibility fingerprint | YAML → validated configuration |
| I | `data/providers.py` | downloads the daily prices | tickers, dates → raw bars |
| I | `data/cleaning.py` | cleans the data | raw bars → clean bars |
| I | `data/validation.py` | checks quality, gaps, duplicates, stale data | bars → outcome and findings |
| I | `data/store.py` | saves the data and computes its fingerprint | bars → file + hash |
| I | `analysis/asset_study.py` | studies the behavior of the assets | bars → report and labels |
| I | `analysis/asset_report.py` | HTML report of the asset study | results → `reports/asset_study.html` |
| I | `analysis/regimes.py` | computes the regimes (trend, volatility) | bars → regime by date |
| I | `analysis/market_filter.py` *(optional)* | market filter on the core only | VIX, breadth → filter on |
| S | `signals/indicators.py` | indicators (averages, RSI, highs/lows, volatility) | bars → series |
| S | `signals/rules.py` | **single source of the signals** | bars, parameters → signal 0/1 |
| S | `strategies/core.py` | core strategy | signals → core position |
| S | `strategies/sleeves.py` | sleeve strategies | signals → sleeve positions |
| S | `strategies/registry.py` | list and state of the strategies | `strategies.yaml` → registry |
| S | `analysis/pairing.py` | mechanical strategy–asset pairing | asset study, cards → grid |
| S | `portfolio/sizing.py` | position size | signals, account → quantities |
| S | `risk/limits.py` | risk limits (they only reduce) | orders → reduced or blocked orders |
| S | `risk/killswitch.py` | pause and safe stop | events → pause file |
| T | `backtest/engine.py` | simulates the account on the past | bars, strategies → trades, account |
| T | `backtest/costs.py` | commissions and slippage | trades → costs |
| T | `backtest/metrics.py` | metrics | account → metrics |
| T | `backtest/synthetic.py` | synthetic prices for the acceptance test | parameters → synthetic bars |
| T | `backtest/validation.py` | windows, neighbors, minimum checks | results → outcomes |
| T | `backtest/funnel.py` | gated validation funnel | candidates → outcomes G1–G6 |
| T | `backtest/reselect.py` | test of the selection method | history → percentile |
| T | `portfolio/allocation.py` | choice and weight of core and sleeves | outcomes → allocation |
| T | `portfolio/account.py` | assembly of the account | components → account |
| E | `execution/broker_base.py` | contract of every broker | — |
| E | `execution/alpaca_adapter.py` | reference adapter, **paper only** | orders → fills |
| E | `execution/orders.py` | from weights to idempotent orders | weights → orders |
| E | `execution/reconcile.py` | comparison broker / internal state | positions → differences |
| E | `execution/runner.py` | evening cycle and morning check | — |
| M | `monitoring/logger.py` | event log | events → logs |
| M | `monitoring/alerts.py` | alerts | events → messages |
| M | `monitoring/report.py` | static HTML reports | results → reports |
| M | `monitoring/compare.py` | paper / backtest comparison | two series → deviations |
| M | `web/server.py` | local web server: 127.0.0.1 only, Host and session-token checks, standard library only | requests → pages and JSON |
| M | `web/data.py` | read-only view of the system for the pages; never returns the values of `.env` | files → JSON |
| M | `web/static/command.js` | the Command center page: one canvas that draws the market flow, the daily cycle, the account and the fills log from `/api/command`; made-up numbers only when a piece of data is missing, always tagged DEMO; Social 9:16 mode and clip recording in the browser | JSON → animation |
| M | `web/commands.py` | the FIXED list of scripts the page can run, one at a time, no shell | button → script output |
| M | `web/broker_edit.py` | the Broker page: writes the Alpaca PAPER keys to `.env` (values never returned or logged, BROKER_PAPER always true, key that looks live refused) | page → .env |
| M | `web/mode_edit.py` | the PAPER TRADING / GO LIVE switch of the interface; all rules in `execution/trading_mode.py` | page → state/trading_mode.json |
| M | `strategies/plugins.py` | loader of the strategies written by the reader (`strategies/<id>/`): card, code reading, look-ahead test | folder → loadable strategies |
| E | `scripts/adopt_strategy.py` + registry type `custom:<id>` (`strategies/registry.py`, `strategies/sleeves.py`) | a folder strategy enters the registry as an off candidate bound to the fingerprint of its code; once switched on it runs through the same pipeline, risk module and change control as the built-in types | strategies/<id>/ → config/strategies.yaml → signals, backtest and cycle |
| M | `strategies/custom_indicators.py`, `signals/custom.py`, `signals/catalog.py` | indicators written by the reader (`indicators/<id>/`): same three checks as the strategies; a strategy calls `indicator("id", df)` and its fingerprint includes the indicators it uses; the catalog lists the 18 built in for the interface | indicator folder → loadable indicator → strategy |
| M | `strategies/trial.py`, `scripts/start_trial.py` | paper trial: a strategy the funnel admitted goes to «observation», switched on, for the PAPER account only; the switch to live refuses while one is on trial (the full road, with the locked window, is needed) | registry + funnel report → state |
| M | `signals/library.py` | indicators for your own strategies: oscillators, volumes, trend, volatility; only past data | prices → indicator |
| E | `scripts/run_strategy.py` | backtest of ONE strategy of `strategies/` on the selection window only; logs one attempt in experiments.csv | strategy folder + prices → reports/strategy_<id>_*.csv |
| E | `execution/trading_mode.py` | paper by default; live only after disclaimer + phrase + live keys + recent full preflight; tighter limits in live; every doubt is paper | state/trading_mode.json, preflight_last.json → mode, limits |
| M | `web/settings_edit.py` | edit of a few settings keeping the YAML comments; settings.yaml is read only once change control has a baseline | form → YAML |
| A | `learning/kill_lines.py` | switch-off thresholds and states | metrics → state |
| A | `learning/bench.py` | bench and replacement | candidates → replacements |
| A | `learning/change_log.py` | change log | changes → `docs/change_log.md` |
| A | `learning/review.py` | periodic reviews | history → review |
| A | `learning/experiment_log.py` | log of all trials | tests → `docs/experiments.csv` |

## E. Folder structure

```
CLAUDE.md · README.md · requirements.txt · .env (by hand, never versioned) · .env.example · .gitignore
Start-Trading-System.bat / .command (double-click start of the local web interface)
config/   settings.yaml · strategies.yaml · risk.yaml
data/     raw/ · processed/ · operational/ · import/
src/tsystem/  config · data · analysis · signals · strategies · portfolio · risk
              backtest · execution · monitoring · learning · web
scripts/  tests/  reports/  logs/  state/  docs/  prompts/
```

## F. Configuration

`config/settings.yaml`: project and mode (only `paper`), data, universe, windows (selection and lock), costs, account, allocation, risk (pointer to `risk.yaml`), execution, alerts. `config/risk.yaml`: order, exposure and daily loss limits, leverage forbidden. `config/strategies.yaml`: core and sleeves. No performance value in the configuration files.

## G. Modes and security

Two modes: **research** (no orders) and **paper** (simulated account). The code accepts only `paper` and the adapter refuses non-paper addresses. The keys live only in `.env`; a check verifies only their presence. Never in the logs: keys, tokens, account numbers, data that allow acting on the account.

## H. Build order (SISTEMA)

S (config) → I (data, analysis) → S (signals, strategies, portfolio/sizing, risk) → T (backtest, allocation, account) → E (execution) → M (monitoring) → A (learning).

## I. Risks and defenses

| Risk | Defense |
|---|---|
| Look-ahead | decision at the close, execution at the open; «poison» test |
| Overfitting | lock window read once; trial log; neighbors test |
| Duplicate orders | idempotent identifier |
| Broker/state divergence | evening and morning reconciliation |
| Interruptions | state written before the submission; execution lock |
| Configuration errors | validation with clear messages and smoke tests |

## J. Glossary

**Daily bar** (open, high, low, close, volume of one day) · **Core** · **Sleeve** (satellite strategy) · **Signal** (0/1) · **Look-ahead** · **Slippage** · **Backtest** · **Selection window** · **Lock window** · **Idempotence** · **Reconciliation** · **Fail-safe**.
