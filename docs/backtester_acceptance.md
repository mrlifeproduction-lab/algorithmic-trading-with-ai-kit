# Backtester acceptance test — pass intervals (written BEFORE the tests)

**Status:** document written before running tests A–E (prompt 11.3). The intervals come from the
construction of the data, not from the results. **If a test fails, the backtester is fixed, NEVER the interval.**

All prices are SYNTHETIC (`src/tsystem/backtest/synthetic.py`), with a fixed seed. No real data.

## Common parameters (single source of truth: constant `PARAMETERS` in `src/tsystem/backtest/acceptance.py`)

| Symbol | Value | Meaning |
|---|---|---|
| `n_days` | 4000 | synthetic trading days |
| `daily_vol` (σ) | 0.01 | daily close-to-close variability (1%) |
| overnight gap | 0.3 × σ | std. dev. of the gap (zero mean); intraday: sqrt(1 − 0.09) × σ |
| `hold_days` (h) | 5 | holding days |
| `extra_daily_return` (e) | 0.004 | edge planted on the intraday move (0.4% a day) |
| `n_events` (n) | 200 | events (trades) per series, at least h + 2 days apart |
| weight | 0.9 | share of the account per trade (with weight 1 the cash would limit the position) |
| shares | fractional | `whole_shares: false`, so as not to mix rounding with the acceptance test |
| cost per side (c) | 0.05% | fixed in the acceptance test (independent of `costs.cost_per_side_pct`, so the intervals stay valid if you change your cost) |

**Net return of a trade** (field `net_return_pct`, net profit / value invested):
with gross return R, entry cost c and exit cost c × (1 + R):
**net = R − c × (2 + R)**.

**Standard error of the mean over n trades:** each trade lasts h days (h intraday moves plus h overnight
gaps, all independent), so the std. dev. of a trade is about σ × sqrt(h) = 0.01 × 2.2361 = 2.236%;
the standard error of the mean is **SE = σ × sqrt(h) / sqrt(n)** = 2.236% / 14.142 = **0.1581%**.

## Test A — planted edge (it must emerge)

Random events chosen beforehand (they do not depend on the prices); entry at the open of the day after the
event, exit at the open after h days: the position lives through the h intraday moves with the edge.

- Expected gross: E[R] = (1 + e)^h − 1 = 1.004^5 − 1 = **2.0161%** (the gaps have zero mean).
- Expected net: 2.0161% − 0.05% × (2 + 0.0202) = 2.0161% − 0.1010% = **1.9151%**.
- Interval = expected ± 3 SE = 1.9151% ± 0.4743% → **[1.4407%; 2.3894%]** (rounding corrected on 2026-12-10: the formula and the parameters did not change) on the mean of `net_return_pct`.
- The half-interval (0.47%) is much narrower than the planted edge (2.02%): the test really
  tells an edge apart from zero.
- Additional check: number of trades = 200 (all closed by «signal», none by «stop» or «end of test»).

## Test B — pure noise (nothing good must emerge)

Same rule on `random_walk` without drift, with random events; repeated on **30 seeds** (1000–1029).

- Expected net per trade: E[R] = 0 → −c × 2 = **−0.1000%** (only the round-trip cost is lost).
- For a single seed SE = 0.1581%; for the **mean of the 30 mean returns** SE₃₀ = 0.1581% / sqrt(30) = 0.0289%.
- Interval = −0.1000% ± 3 × 0.0289% → **[−0.1866%; −0.0134%]** for the mean of the 30 seeds.
- **Profit factor > 1.5 in at most 10% of the seeds (3 out of 30).** Reasoning: with std. dev. per trade
  s = 2.236%, the mean of the absolute values is about s × sqrt(2/π) = 1.784%. A profit factor of 1.5
  requires profits = 1.5 × losses, i.e. a mean per trade of about 0.2 × 1.784% = 0.357%.
  Starting from −0.100% it takes a deviation of (0.357 + 0.100) / 0.1581 = 2.89 standard errors:
  probability about 0.2% per seed, so in 30 seeds 0.06 cases are expected. The 10% limit
  is wide on purpose: only a backtester that creates gains out of nothing would exceed it.

## Test C — cheating signal (it must be unmasked)

A signal that peeks at the future: weight 0.9 at the close of t if the close of t+1 is higher than that of t.
Series: `random_walk`, seed 7.

- **Plausibility limit (written now):** z ratio = mean of `net_return_pct` /
  (σ × sqrt(average duration in sessions) / sqrt(number of trades)) **≥ 10**. An honest result on pure
  noise has z around −0.5 and almost never above 3.
- Reasoning on the expected value: knowing that tomorrow's close goes up, tomorrow's intraday move
  has mean (intraday variance / σ) × 0.798 = 0.91 × 0.798% = 0.726% and the gap
  (gap variance / σ) × 0.798 = 0.09 × 0.798% = 0.072% (0.798 = φ(0)/Φ(0), mean of a normal cut in half).
  The runs of «rising» days last 2 sessions on average → about 1.5% gross per trade, 1.4% net, with
  std. dev. about 1.5% and about 1000 trades in 4000 days: expected z around 25–30. The threshold 10 leaves
  a wide margin.
- **The guard must refuse it:** `assert_no_lookahead` of `tests/helpers.py` must raise an error on the
  signal function. The test shows that the backtester alone does NOT detect look-ahead: the defense is
  the guard of prompt 9.2.

## Test D — identity and invariances (they must hold exactly, up to numerical rounding)

1. **Accounting identity** (data of test A): final equity = capital + sum of the net profits of all
   trades (realized profits + unrealized, costs already subtracted). Tolerance 1e-6 on the currency.
2. **Price scale:** with all prices multiplied by 10 and fractional shares, the curve
   equity / capital and the `net_return_pct` values are identical. Relative tolerance 1e-9.
3. **Doubled costs, one trade with weight 0.9:** the cost of each fill is
   c × 2 × value filled; the net return falls by exactly c × (2 + R) more
   (≈ 0.1%). Tolerance 1e-9. Over several trades the total costs are NOT exactly double, because the
   size of the positions depends on the equity: the test checks it (ratio different from 2).
4. **No signal:** flat equity, equal to the capital, zero trades, zero costs.

## Test E — timing (it must hold for every trade of test A)

- Entry price = **open** of the day after the event.
- Exit price = **open** of the event day + h + 1.
- Optional experiment of the book: if the execution is temporarily changed from the open of t+1 to
  the close of t, test E must fail (test A may not notice). Then the change is undone.

## Outcome

The backtester is «validated» only if A, B, C, D and E are all passed. «Validated» means that the
engine computes what it declares, **not** that the strategies work. After every change to
`backtest/engine.py`, `costs.py`, `metrics.py` or `signals/rules.py` the acceptance test must be repeated.
