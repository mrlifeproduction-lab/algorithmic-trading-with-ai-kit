# Format of your own strategies

A strategy is a folder inside `strategies/`, named with the strategy id:

```
strategies/
  my_first_idea/
    card.yaml      the card: what the strategy is
    strategy.py    the rule: one function, signal(df, params)
```

## card.yaml

```yaml
id: my_first_idea            # equal to the folder name: lowercase letters, digits, "_"
name: My first idea
description: Buy when the close is above its 50-day average, sell when it falls below.
kind: user                   # "demo" for the examples shipped with the kit, "user" for yours
indicators: [sma]            # for the list in the interface (free text)
tickers: [SPY, QQQ]          # a CLOSED list, written by you
params:                      # numbers only; the code reads them from `params`
  fast: 50
stop_pct: 5                  # maximum loss per trade, in % (optional)
```

## strategy.py

One function. It receives the daily prices of ONE ticker (columns `open, high, low, close, volume`, one row per
day) and returns a table with the same dates and four columns:

| column | meaning |
|---|---|
| `signal` | 1 = I want to be in position after the next open, 0 = flat |
| `entry` | true exactly on the day `signal` goes from 0 to 1 |
| `exit` | true exactly on the day `signal` goes from 1 to 0 |
| `reason` | short text explaining the decision (can be empty) |

The row of day *t* may use ONLY data up to the close of *t*: you decide at the close and the order is executed at
the next open. Orders, sizes and stops are NOT computed here: the system does it, and the risk module can only
reduce.

## What the loader checks (and what it does not)

1. **The card**: fields, types, id equal to the folder, at least one ticker, numeric parameters.
2. **The code, read without running it**: only `pandas`, `numpy`, `math`, `typing`, the indicator modules of the kit and `tsystem.signals.custom` (your own indicators, see `docs/indicator_format.md`);
   no `open`, `eval`, `exec`, `getattr`…; no `shift(-1)` or `center=True` (they look at the future).
3. **The behavior on SYNTHETIC prices**: the result has the right format, and the **look-ahead test** passes: the
   signals of the first days must not change when later days are added.

A strategy that passes is only *loadable*. It is **not validated**: it does not trade until it has gone through the
validation funnel of chapter 12 and the change control. These checks catch mistakes, they are **not a security
sandbox**: the code runs on your computer, so read it and never load a strategy you do not trust.

## The short road to the PAPER account (paper trial)

For the paper account (play money) there is a shorter road, all with buttons on the Strategies page:
**Add to registry → Backtest → Validation funnel → Put on paper trial.** A strategy that the funnel admitted (gates G1–G5)
goes to the state `observation` and is switched on: the evening cycle trades it on the paper account. «Stop trial» undoes it.
The trial does **not** read the locked window. Because of that the switch to LIVE stays closed while any strategy is on trial:
before live, the full road above (steps 5 to 7, with ONE read of the locked window) is needed.

## From the folder to the account: the road a strategy follows

A strategy of the folder can trade on the paper account only after ALL these steps (steps 5 to 7 are the ones of chapter 13 and chapter 17). The system never skips one.

| # | Step | How | What it records |
|---|---|---|---|
| 1 | Loadable | the loader checks above (Strategies page, «Load / refresh») | nothing |
| 2 | Added to the registry as a **candidate, off** | button «Add to registry» or `python scripts/adopt_strategy.py --id <id>` | a sleeve `type: custom:<id>` in `config/strategies.yaml`, with `code_fingerprint`, `enabled: false`, `state: candidate` |
| 3 | Backtest on the selection window | button «Backtest» or `scripts/run_strategy.py --id <id>` | one row in `docs/experiments.csv` |
| 4 | Validation funnel, gates G1–G5 (selection window only; **never** the locked window). It needs the backtester acceptance test passed (prompt 11.3) | button «Validation funnel» or `scripts/run_funnel.py --strategy <id>` | `docs/validation.md`, `reports/funnel_<id>.*`, every trial in `docs/experiments.csv` |
| 5 | Selection and criteria written in advance (chapter 13) | `scripts/run_satellite_search.py --step B`, then `--step C` and your approval | `reports/satellites_selection.*`, `docs/lock_criteria_<id>.md` |
| 6 | The locked window is read **ONCE** per strategy, after every choice is made | `scripts/run_satellite_search.py --step D --approved` | the access ledger and the outcome of the read in the sleeve |
| 7 | Change of state with your written consent | `propose_change.py --type state …`, then `apply_state_change.py --id CH-xxxx --confirm "…"` (waiting period, tests, restore point) | `state/changes.json`, `docs/change_log.md` |
| 8 | Evening cycle | the same `signals` code as the backtest, the risk module can only reduce | orders with unique identifiers |

Rules of the road:
- **Same code in backtest and paper (rule 1).** A `custom:<id>` sleeve runs the function `signal()` of the folder, in both.
- **The files are tied to the registry.** `code_fingerprint` is the SHA-256 of `card.yaml` and `strategy.py`. If either file changes
  after the adoption, the registry refuses the sleeve while it is switched on and nothing trades with it. A change of rules is a NEW
  hypothesis (rule 9): copy the folder under a new id and adopt that one, with its own funnel.
- **A candidate that is off is never read as code**, so a broken folder cannot stop the other strategies.
- **Change control.** Before the first reference fingerprint exists (setup phase) step 2 needs no proposal. After that, write a
  «configuration» proposal for the component `<id>`, run the adoption with `--change CH-xxxx`, then register it with
  `apply_state_change.py --register CH-xxxx`.
- The state `active` / `observation` is never set from the web page: it needs your typed phrase in the terminal.
