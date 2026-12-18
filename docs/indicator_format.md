# Your own indicators: the `indicators/` folder

An indicator is a calculation on prices that a strategy can use: a moving average, an oscillator, a volume measure.
The kit has 18 built in (see the **Indicators** page of the interface, or `src/tsystem/signals/catalog.py`). If you need
one that is not there, a well-known one or one of your own, you write it as a folder and the system picks it up.

**An indicator makes no decision.** It only turns prices into numbers. Buying and selling is the job of a strategy.
An indicator that loads is *accepted*, not *validated*.

## The folder

```
indicators/
  my_indicator/
    card.yaml       the card: what the indicator is
    indicator.py    one function: compute(df, params)
```

The folder name is the **id**: lowercase letters, digits and `_`, starting with a letter, 3 to 48 characters.

### card.yaml

```yaml
id: my_indicator          # equal to the folder name
name: My indicator
description: What it measures, in plain words, and the common reading of its values.
kind: user                # "demo" for the examples shipped with the kit, "user" for yours
category: trend           # trend, oscillator, volatility, volume or other
params:                   # numbers only; the code reads them from `params`
  n: 14
outputs: []               # names of the columns if the result is a table; empty if it is a single series
```

### indicator.py

```python
def compute(df, params):
    ...
```

`df` is the daily table of ONE ticker, columns `open, high, low, close, volume`, one row per day. The function returns a
`pandas` Series or DataFrame with **the same dates**, numbers only (use `NaN` for «not computable yet»; the first rows,
the *warm-up*, are normally empty). The value of day *t* may use ONLY data up to day *t*.

## What the loader checks (and what it does not)

1. **The card**: fields, types, id equal to the folder, category from the list, numeric parameters.
2. **The code, read without running it**: only `pandas`, `numpy`, `math`, `typing` and the indicator modules of the kit;
   no `open`, `eval`, `exec`, `getattr`…; no `shift(-1)` or `center=True`; and no call to other custom indicators.
3. **The behavior on SYNTHETIC prices**: same dates, numbers only, no infinite values, not entirely empty, and the
   **look-ahead test**: the values of the first days must not change when later days are added.

These checks catch mistakes, they are **not a security sandbox**: the code runs on your computer, so read it and never
load an indicator you do not trust.

## Using an indicator in a strategy

```python
from tsystem.signals.custom import indicator

values = indicator("my_indicator", df)               # the numbers of the card
values = indicator("my_indicator", df, {"n": 20})    # replace a number of the card (only names that exist)
```

The name must be written as text inside the call, so that the system can see what the strategy depends on. The
**fingerprint of a strategy includes the fingerprints of the indicators it calls**: if you change an indicator after the
strategy was added to the registry, the registry refuses the strategy while it is switched on (a change of the rules is a
new hypothesis, rule 9). To try a variant, copy the indicator folder under a new id and copy the strategy under a new id too.
A strategy that uses an indicator that is missing or rejected is rejected, with the reason.

The shipped example: `indicators/demo_adx` (ADX, trend strength) and the strategy `strategies/demo_adx_trend` that uses it.
Both are teaching examples, not validated.
