# Strategy hypotheses

Each card describes an idea that is **NOT YET VALIDATED**. The three cards below are **EXAMPLES** from the book:
they show the system at work, they are not recommendations and no result has been measured.
Replace them or add your own cards next to them (prompt 8.1).

---

## core — engine/safe-asset rotation (EXAMPLE) — NOT YET VALIDATED

1. **Market:** a broad equity ETF as the engine and a defensive ETF as the safe asset (chosen in prompt 13.1).
2. **Setup:** none: the core is always invested, in one of the two.
3. **Filter:** trend regime of the engine (close above the 200-day moving average).
4. **Entry:** at the close of t, if the engine is in an uptrend the target is the engine, otherwise the safe asset; execution at the open of t+1.
5. **Exit:** the regime change moves the share to the other instrument.
6. **Stop:** no stop per trade: the control is the trend switch and the risk module.
7. **Size:** allocation.core_pct of the account (EXAMPLE 70%).

- **Hypothesis:** staying out of the engine in downtrends reduces the deepest drops.
- **How it can be false:** the regime changes arrive late and the false signals cost more than they avoid.
- **Failure criterion:** on the lock window the maximum drawdown is not lower than that of the engine alone, with the same costs.

## dip_rsi2_example — dip_buy (EXAMPLE) — NOT YET VALIDATED

1. **Market:** the compatible tickers given by the pairing (prompt 8.2).
2. **Setup:** 2-day RSI below 10 (quick drop).
3. **Filter:** close above the 200-day moving average.
4. **Entry:** at the close of t, if setup and filter are true; execution at the open of t+1.
5. **Exit:** the first of RSI above 70, 10 days in position, close below the 200-day average.
6. **Stop:** 5% below the entry price (EXAMPLE).
7. **Size:** sleeves share ÷ maximum number of sleeves, with the loss cap per trade (chapter 10).

- **Hypothesis:** in assets in an uptrend, quick drops tend to recover within a few days.
- **How it can be false:** the rebounds do not cover the costs, or the stop triggers often.
- **Failure criterion:** average return per trade, net of costs, not positive in the validation.

## breakout_50_20_example — breakout (EXAMPLE) — NOT YET VALIDATED

1. **Market:** the compatible tickers given by the pairing (prompt 8.2).
2. **Setup:** close equal to the maximum of the last 50 days.
3. **Filter:** close above the 200-day moving average.
4. **Entry:** at the close of t, if setup and filter are true; execution at the open of t+1.
5. **Exit:** close below the minimum of the previous 20 days, or below the 200-day average.
6. **Stop:** 5% below the entry price (EXAMPLE).
7. **Size:** as for the other sleeves (chapter 10).

- **Hypothesis:** after a new high the move tends to continue.
- **How it can be false:** new highs are followed by pullbacks (false breakouts).
- **Failure criterion:** average return per trade, net of costs, not positive in the validation.
