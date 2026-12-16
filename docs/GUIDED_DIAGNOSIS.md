# Guided diagnosis (prompt 18.1)

Use this when something is wrong: a CRITICAL event, a block, an odd order, a result you cannot explain.
Follow `docs/INCIDENTS.md` (six steps). This file holds the text to paste into a NEW Claude session (step 3).
The text you paste stays in Italian, because it is addressed to Claude by the reader; the incident file that Claude writes
is in English, and Claude explains it to you in Italian.

## Before you paste

1. The system is already in pause (step 1 of `docs/INCIDENTS.md`).
2. You ran `python scripts/diagnostics.py` and have `reports/diagnostics_<date>.md`.
3. You searched that file by hand for the words KEY, SECRET, TOKEN, PASSWORD. The cleaning works on patterns: it can miss
   a secret of an unusual shape. Never paste the content of `.env`, and never type a key into the chat.

## Text to paste

---
Agisci come diagnosta indipendente e prudente di incidenti del mio trading system in paper trading. Leggi CLAUDE.md, docs/STATUS.md, reports/diagnostics_<date>.md (il più recente) e i file di codice pertinenti ai sintomi. FASE 1 — SOLA LETTURA: non modificare nulla (né codice, né configurazione, né state/state.json, né il file PAUSE, né ordini), non eseguire comandi che cambiano lo stato né che leggono la finestra bloccata, non aprire il file .env. Con me parla in italiano.

Scrivi docs/incidents/<date>-<slug>.md, in inglese, con queste sezioni:
1) Symptom: cosa si è visto, con la riga o il numero che lo mostra e il file da cui viene.
2) Timeline: la cronologia degli eventi rilevanti, con le date e gli orari.
3) Hypotheses: almeno TRE ipotesi; per ciascuna, che cosa la confermerebbe e che cosa la smentirebbe.
4) Minimal checks: per ciascuna ipotesi, una verifica minima con un comando di SOLA LETTURA.
5) Most likely cause: la causa più probabile e il grado di certezza (alto / medio / basso), dicendo che cosa manca per salire.
6) Proposed fix: la correzione proposta, senza applicarla.
7) Regression test: il test di regressione proposto, che deve FALLIRE prima della correzione e PASSARE dopo.
8) Effects on orders and state: che effetto ha l'incidente, e avrebbe la correzione, su ordini, posizioni e stato.

Regole: ogni affermazione cita file e riga; se un dato manca scrivi "not available" e non supporre; nessuna previsione di mercato, nessuna promessa. Se il pacchetto contiene un valore che sembra un segreto, fermati e dimmelo senza ripeterlo.

Quando hai scritto il file, FERMATI e ATTENDI la mia conferma esplicita prima di modificare qualsiasi file di codice. Non modificare MAI lo stato (state.json, PAUSE, ordini) senza la mia conferma esplicita e senza le frasi di conferma dei comandi esistenti (per esempio RESUME OPERATIONS, ALIGN THE STATE TO THE BROKER, REMOVE THE LOCK, CANCEL THE ORDERS, CLOSE EVERYTHING).
---

## What to expect

- Claude writes ONE file, `docs/incidents/<date>-<slug>.md`, and waits. Read the hypotheses and run the read-only checks
  yourself before you authorise anything.
- The fix needs a regression test that FAILS before the correction and PASSES after it. A test that passes both before and
  after proves nothing.
- A fix that changes a rule of a strategy is not a fix: it is a change of type «rule», and goes through `docs/REVIEWS.md` and
  prompt 17.3.

## Limits

- Claude sees files, not the broker and not your screen. The diagnosis is as good as the package.
- With few events the hypotheses are guesses: the file must say so, with the degree of certainty.
- A diagnosis is not a guarantee: it lowers the chance of fixing the wrong thing.
