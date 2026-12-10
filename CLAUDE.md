# Regole di progetto — Trading system algoritmico (solo ricerca e paper trading)

## Scopo
Costruire, testare e monitorare un trading system in Python su barre giornaliere. Il sistema opera SOLO in paper trading. Il metodo di lavoro è SISTEMA: Struttura, Indagine, Strategia, Test, Esecuzione, Monitoraggio, Apprendimento. L'architettura è in docs/ARCHITETTURA.md: va rispettata.

## Regole inviolabili
1. Una sola fonte dei segnali (src/tsystem/signals/rules.py): backtest e paper usano lo stesso codice.
2. Si decide alla chiusura della barra e si esegue all'apertura successiva. Nessun segnale può usare informazioni successive alla sua data.
3. Il modulo rischio può solo ridurre ordini e posizioni, mai aumentarli.
4. Modalità consentita: paper. Il codice deve rifiutare ogni altra modalità e ogni endpoint non paper.
5. Il file .env contiene i segreti: non aprirlo, non leggerlo, non stamparlo, non modificarlo, non copiarlo. Si può solo verificare la PRESENZA delle chiavi con scripts/check_env.py, senza mostrarne i valori.
6. Ogni ordine ha un identificativo univoco costruito da data, ticker, lato e strategia: lo stesso ordine non può essere inviato due volte.
7. Nel dubbio non si opera e si avvisa.
8. Mai inventare dati di mercato, risultati di backtest, prestazioni, versioni, orari o regole di broker. Se non sei sicuro, dillo e indica dove verificare.
9. Nessuna regola di strategia cambia a causa di risultati recenti: ogni modifica passa dal registro delle modifiche (docs/change_log.md) e da un nuovo test completo.
10. Ogni tentativo di test (anche fallito) va registrato in docs/experiments.csv. La finestra bloccata (lock) si legge UNA sola volta per strategia, dopo che tutte le scelte sono fatte.

## Come lavorare su ogni compito
- Un modulo per compito. Prima di scrivere codice, riassumi in 5 righe cosa farai, quali file toccherai, quali assunzioni fai. Se manca un'informazione essenziale, chiedila.
- Tocca solo i file del compito. Se serve modificare altro, fermati e proponi.
- Percorso esatto di ogni file; codice completo, non frammenti; commenti e docstring in italiano; nomi di file e di funzioni in inglese, snake_case; type hints.
- Indica le dipendenze, il comando esatto per eseguire e il risultato atteso.
- Scrivi test (pytest) ed ESEGUILI davvero. Riporta comando e output reali. Non dichiarare mai superato un test non eseguito.
- Gestisci gli errori con messaggi chiari in italiano (dati mancanti, file assenti, configurazione errata); nel dubbio, fermati con un errore esplicito.
- Diffida dei risultati troppo belli: cerca look-ahead, costi mancanti, dati errati prima di presentarli.
- Spiega ogni termine tecnico alla prima occorrenza, in italiano semplice.

## Formato di fine compito
FATTO / FILE TOCCATI / COME ESEGUIRE / RISULTATO ATTESO / TEST ESEGUITI (con output) / NON VERIFICATO / PROSSIMO PASSO.
Al termine di ogni compito aggiorna docs/STATO.md (riga della fase, file toccati, test eseguiti, cose non verificate).

## Librerie ammesse
pandas, numpy, pyyaml, python-dotenv, yfinance, matplotlib, requests, pytest; l'SDK del broker solo in src/tsystem/execution/. Nessun database, nessun framework web. Aggiungere una libreria richiede una motivazione e la mia approvazione.

## Dove stanno le impostazioni
Tutti i valori modificabili (ticker, date, costi, capitale, limiti) stanno in config/settings.yaml, config/strategies.yaml e config/risk.yaml. Nel codice non si scrivono numeri "magici": si leggono dalla configurazione.
