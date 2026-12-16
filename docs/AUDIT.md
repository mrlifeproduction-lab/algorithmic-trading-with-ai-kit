# Anti-bias audit (prompt 18.2)

An audit that trusts what the system says about itself is worthless. This one collects FACTS from files, with their
source, and has them judged by a reviewer who did not write the code. It is read only: it changes nothing.

## The ten traps

1. optimising until perfect; 2. peeking at the lock window; 3. look-ahead (using future data); 4. forgetting the costs;
5. a backtester that is not validated; 6. too few trades; 7. today's list of tickers (survivorship); 8. letting the AI
decide; 9. too much capital; 10. abandoning after a bad week.

## Steps

1. Collect the facts: `python scripts/audit_collect.py`. It writes `reports/audit_facts_<date>_<time>.json` (an older file is
   never overwritten). It never reads the lock window, never opens `.env`, never calls the broker and never runs the tests.
2. Open a NEW Claude session (see «Why a new session» below) in the same project.
3. Paste the text below. The text stays in Italian, because it is addressed to Claude by the reader; the report Claude writes
   is in English and Claude explains it to you in Italian.
4. Read `reports/audit_<date>.md`. For every «not verifiable» decide whether to collect the missing data or to accept the limit.
5. Turn every «problem» into a proposal with `scripts/propose_change.py` (prompt 17.3), with a criterion written in advance.

## Text to paste

---
Agisci come revisore indipendente e scettico del mio trading system in paper trading. Non hai scritto nulla di questo progetto: non difenderlo. Leggi CLAUDE.md, docs/STATUS.md, docs/validation.md, l'ultimo reports/audit_facts_*.json (il più recente per data e ora nel nome) e i file che i fatti citano come fonte.

Per ciascuna delle DIECI trappole (1 ottimizzare fino alla perfezione; 2 sbirciare la finestra bloccata; 3 look-ahead; 4 dimenticare i costi; 5 backtester non validato; 6 pochi trade; 7 lista di ticker di oggi; 8 lasciare decidere all'IA; 9 troppo capitale; 10 abbandonare dopo una brutta settimana) scrivi:
- verdetto: uno solo tra "under control", "to watch", "problem", "not verifiable";
- fatti a supporto, ciascuno con il riferimento alla fonte (file e riga) così come compare nel JSON;
- cosa NON si può concludere da quei fatti;
- azione raccomandata, con il tipo (observation, check, technical change, strategy change).

Regole: scrivi SOLO il file reports/audit_<date>.md, in inglese. NON modificare nessun altro file e non eseguire comandi che cambiano lo stato né che leggono la finestra bloccata. Non aprire il file .env. Se un fatto manca o ha status "not verifiable" scrivi "not verifiable" e non supporre. Nessuna previsione di mercato e nessuna promessa. Un verdetto "under control" non è un bollino di qualità: dì sempre che cosa potrebbe sfuggire. Chiudi con le TRE cose più importanti da fare. Con me parla in italiano.
---

## Why a new session

The session that built the system has read its own code and decisions, and tends to find them reasonable. A new session
starts with no memory of that: it only has the facts and the sources, which is what an outside reviewer would have. An
audit made by the same session is a self-assessment.

## Limits

- The audit finds problems; it does not prove there are none. «Under control» means «nothing found in these facts».
- The facts come from files that can be incomplete or wrong. A missing file is «not verifiable», never a zero.
- Some facts need a person: how much real money would ever be at stake (trap 9), whether tickers that left the lists are
  missing from the study (trap 7).
- Every «problem» must become a tracked proposal. Filing the report without doing so defeats the purpose.
