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
2. **The code, read without running it**: only `pandas`, `numpy`, `math`, `typing` and the indicator modules of the kit;
   no `open`, `eval`, `exec`, `getattr`…; no `shift(-1)` or `center=True` (they look at the future).
3. **The behavior on SYNTHETIC prices**: the result has the right format, and the **look-ahead test** passes: the
   signals of the first days must not change when later days are added.

A strategy that passes is only *loadable*. It is **not validated**: it does not trade until it has gone through the
validation funnel of chapter 12 and the change control. These checks catch mistakes, they are **not a security
sandbox**: the code runs on your computer, so read it and never load a strategy you do not trust.
