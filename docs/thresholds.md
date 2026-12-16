# Shut-off thresholds

Written by `scripts/evaluate_states.py` from `reports/montecarlo_<ID>.json` (prompt 12.5). Values are EXAMPLES decided in advance: they are never changed after a loss.

| Strategy | Worst tested drawdown (%) | Multiplier | Threshold (%) |
|---|---|---|---|

## Core (different criterion)

The core has no Monte Carlo (it did not go through the funnel). Its attention line is `watch_fraction x risk.pause_drawdown_pct` = 0.6 x 15 = 9.00 %. Crossing it only produces a warning: changing the core is your decision.
