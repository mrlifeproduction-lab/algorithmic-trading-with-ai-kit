# Weekly review with Claude

The weekly review is an independent reading of the weekly report. Claude **analyses and proposes**: it changes no rule,
no configuration, no code and no state. A bad week alone is not a reason to change anything: changes need a criterion
written in advance (prompt 17.1) and go through the change cycle (prompt 17.3).

## How to do it

1. After the weekly report is produced (`reports/weekly_<year>-W<nn>.md` and `reports/weekly_input.json`; the scheduler
   task `weekly` produces it once after the last session of the week, or run `python scripts/weekly_report.py`).
2. Open a **new** Claude session in the same project and paste the text below, replacing `<date>` with today's date.
3. Read `docs/reviews/<date>.md`. It is a set of observations to evaluate, not decisions.

## Text to paste (in English: language-independent; the book gives a translation for each edition)

```
Act as an independent and cautious reviewer of my paper trading system. Read CLAUDE.md, docs/STATUS.md, reports/weekly_input.json (and the matching weekly file), the most recent reports/compare_*.html, docs/validation.md and config/strategies.yaml. Change NO file except docs/reviews/<date>.md, which you write in English. Do not run commands that change the state. Do not open the .env file. Reply to me in the language I write in.
Write docs/reviews/<date>.md with: 1) what went as expected (with the datum); 2) anomalies (with the line or number that shows them); 3) three questions you would like to ask me; 4) PROPOSALS, each with: type (observation, check, technical change, strategy change), evidence, what is NOT proven, and the criterion written in advance (threshold, reselection, anomaly, technical error) that justifies it, or the words "no criterion: do not propose changes"; 5) a "not to do this week" list.
Rules: no proposal based only on the return of the week; no market forecasts; no promises; every statement with the reference to the file and the datum; if a datum is missing write "not available".
```

## Limits of a review made by an AI

- Claude does not see the broker: it only sees the files. If the files are wrong or incomplete, the review is too.
- Claude can be wrong, and can sound sure when it is wrong. Every statement must cite a file and a number: if it does
  not, ask for the source.
- The review is a second pair of eyes, not an authority: a proposal is an observation to weigh against the criteria of
  prompt 17.1, never a decision.
- The wrong question is «what would you change?». The right one is «what does not add up?».
- Check after the first reviews that the session wrote **only** `docs/reviews/<date>.md`: if it touched other files,
  the review was not done as written.
