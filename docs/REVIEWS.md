# Reviews (prompt 17.4)

Regular reviews reduce emotional decisions. There are three cadences. Claude takes part ONLY as a read-only reviewer:
the review never changes the system. Days and times below are EXAMPLES: choose yours and keep them.

## Rule: no changes during the review

During a review nothing is changed: no code, no configuration, no state, no order, no strategy rule. A review only
READS and WRITES ONE FILE in `docs/reviews/`. Anything it finds goes into a proposal, and a proposal only exists with a
criterion written in advance (threshold, reselection, anomaly, verified technical error), through prompt 17.3
(`scripts/propose_change.py`, waiting period, your confirmation phrase). «A bad week» is not a criterion. A review never
reads the lock window and never opens `.env`.

## The three cadences

| Cadence | When (EXAMPLE) | Question it answers | Output file |
|---|---|---|---|
| weekly | Friday evening, after the evening cycle | what happened this week | `docs/reviews/<date>-weekly.md` |
| monthly | first Friday of the month | how the system behaves against the backtest and the thresholds | `docs/reviews/<date>-monthly.md` |
| quarterly | first week after the quarter closes | would the selection method still choose today's satellites? | `docs/reviews/<date>-quarterly.md` |

`<date>` is the date of the review, `YYYY-MM-DD`.

### Weekly
- Produce first: `python scripts/weekly_report.py` (it is read only).
- Files to read: `reports/weekly_<year>-W<nn>.md`, `reports/weekly_input.json`, `logs/events.jsonl` of the week,
  `docs/WEEKLY_REVIEW.md` (the written procedure).
- Content: what went as expected (with the figure); anomalies (with the line or number that shows them); three questions for
  you; proposals each with type, evidence, what is NOT proven and the criterion; a list «not to do this week».

### Monthly
- Produce first: `python scripts/evaluate_states.py` (it never changes `strategies.yaml`).
- Files to read: the four weekly reviews of the month, `reports/states.json`, `docs/thresholds.md`, `logs/states.csv`,
  `reports/weekly_input.json` (comparison paper / backtest), `docs/change_log.md`, `state/changes.json`.
- Content: distance of each component from its threshold; paper against backtest (only what the comparison says, with its
  limits); changes registered in the month and their status; open proposals and the sessions left in their waiting period.

### Quarterly
- Produce first: `python scripts/quarterly_review.py` (it repeats the reselection test of 13.4 with the operational data up to
  the quarter end, with the SAME rules, without reading the lock window).
- Files to read: `reports/reselect_status.json`, `reports/quarterly_input.json`, the three monthly reviews, `docs/thresholds.md`,
  `docs/hypotheses.md`, `docs/change_log.md`, `docs/experiments.csv`.
- Content: for each satellite (active, observation, review, bench) whether it is still selected and for how many
  consecutive quarters it has not been; metrics of the quarter per component; whether the reason «reselection» of the shut-off
  thresholds (17.1) is close; what the review does NOT prove (short sample, gross-of-cost paper curves).

## Output format of every review file

1. Date, cadence, files read (names and dates).
2. What went as expected, with the figure and the file it comes from.
3. Anomalies, with the line or number that shows them.
4. Questions for you.
5. Proposals: type (observation, check, technical change, strategy change), evidence, what is NOT proven, and the criterion
   written in advance, or the exact words «no criterion: do not propose changes».
6. Not to do now.
7. Limits: what the data cannot say.

## Running the scripts automatically (optional)

You can run `scripts/weekly_report.py --if-due` and `scripts/quarterly_review.py` from a scheduled task of your operating
system, as described in `docs/SCHEDULER.md` (the scheduled tasks of this kit run ONLY these read-only scripts). The review
WITH Claude stays a decision of yours: proposals must be read by a person. For any scheduling feature of a product, read the
official documentation on the day you use it: do not rely on a description from memory.

## Limits

- Claude reads files; it does not see the broker. A review is only as good as the logs and reports it reads.
- Short paper periods are noise as much as signal. Nothing here forecasts a return or promises one.
