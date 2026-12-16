# Weekly review with Claude

The weekly review is an independent reading of the weekly report. Claude **analyses and proposes**: it changes no rule,
no configuration, no code and no state. A bad week alone is not a reason to change anything: changes need a criterion
written in advance (prompt 17.1) and go through the change cycle (prompt 17.3).

## How to do it

1. After the weekly report is produced (`reports/weekly_<year>-W<nn>.md` and `reports/weekly_input.json`; the scheduler
   task `weekly` produces it once after the last session of the week, or run `python scripts/weekly_report.py`).
2. Open a **new** Claude session in the same project and paste the text below, replacing `<date>` with today's date.
3. Read `docs/reviews/<date>.md`. It is a set of observations to evaluate, not decisions.

## Text to paste (in Italian: it is addressed to Claude by the reader)

```
Agisci come revisore indipendente e prudente del mio trading system in paper trading. Leggi CLAUDE.md, docs/STATUS.md, reports/weekly_input.json (e il file weekly corrispondente), reports/compare_*.html più recente, docs/validation.md e config/strategies.yaml. Non modificare NESSUN file tranne docs/reviews/<date>.md, che scrivi in inglese. Non eseguire comandi che cambiano lo stato. Non aprire il file .env. Con me parla in italiano.
Scrivi docs/reviews/<date>.md con: 1) ciò che è andato come previsto (con il dato); 2) anomalie (con la riga o il numero che le mostra); 3) tre domande che vorresti farmi; 4) PROPOSTE, ciascuna con: tipo (observation, check, technical change, strategy change), evidenza, cosa NON è provato, e il criterio scritto in anticipo (threshold, reselection, anomaly, technical error) che la giustifica oppure la dicitura "no criterion: do not propose changes"; 5) un elenco "not to do this week".
Regole: nessuna proposta basata solo sul rendimento della settimana; nessuna previsione di mercato; nessuna promessa; ogni affermazione con il riferimento al file e al dato; se un dato manca scrivi "not available".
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
