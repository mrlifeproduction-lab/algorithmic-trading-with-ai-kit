# Architettura del trading system

> Riferimento per ogni compito (capitolo 3 del libro). Nessun numero di performance, nessun dato di mercato.

## A. Scopo e perimetro

**Fa:** ricerca su barre giornaliere di ETF molto liquidi, backtest, validazione e paper trading, con monitoraggio e revisioni periodiche. Il conto è composto da un **core** (componente lenta, a rotazione tra un asset «motore» e un asset «rifugio» in base al regime di trend) e da **satelliti** (strategie brevi, sostituibili). La suddivisione core/satelliti è un parametro.

**Non fa:** trading reale, leva, trading veloce, uso di un'IA che invii ordini. L'IA può intervenire al massimo come parere opzionale sul solo core, che può soltanto ridurre il rischio.

## B. Principi non negoziabili

1. Una sola fonte dei segnali: backtest e paper usano lo stesso codice.
2. Decisione alla chiusura della barra, esecuzione all'apertura successiva.
3. Il livello rischio può solo ridurre ordini e posizioni, mai aumentarli.
4. Paper per impostazione: il codice rifiuta qualunque modalità diversa da paper.
5. Le chiavi vivono solo nel file `.env`, mai in chat, nei log o nel repository.
6. Ogni ordine è idempotente: ha un identificativo univoco costruito da data, ticker, lato e strategia.
7. Fail-safe: nel dubbio non si opera e si avvisa.
8. Nessun test è dichiarato superato se non è stato eseguito, e l'output viene conservato.
9. Nessuna regola cambia per risultati recenti: ogni modifica passa da un ciclo con registro.
10. Ogni tentativo di test è registrato, anche quelli falliti.

## C. Flussi di dati

1. **Ricerca:** provider dati → `data/raw` → pulizia e controlli → `data/processed` → studio degli asset e regimi → segnali → backtest → validazione → report.
2. **Ciclo serale:** blocco di esecuzione → calendario di mercato → riconciliazione con il broker → dati → regimi → segnali → [strato IA opzionale, solo core, solo riduzione] → pesi → rischio → ordini in coda → log e avvisi.
3. **Controllo mattutino** (dopo l'apertura): verifica delle esecuzioni → piazzamento degli stop → riconciliazione → log e avvisi.

## D. Moduli

Percorsi relativi a `src/tsystem/`. Ogni modulo ha una sola responsabilità e un test dedicato.

| Fase | Modulo | Funzione | Input → Output |
|---|---|---|---|
| S | `config/config.py` | carica e valida le impostazioni; impronta di riproducibilità | YAML → configurazione validata |
| I | `data/providers.py` | scarica i prezzi giornalieri | ticker, date → barre grezze |
| I | `data/cleaning.py` | pulisce i dati | barre grezze → barre pulite |
| I | `data/validation.py` | controlla qualità, buchi, duplicati, dati vecchi | barre → esito e segnalazioni |
| I | `data/store.py` | salva i dati e ne calcola l'impronta | barre → file + hash |
| I | `analysis/asset_study.py` | studia il comportamento degli asset | barre → report ed etichette |
| I | `analysis/asset_report.py` | report HTML dello studio degli asset | risultati → `reports/asset_study.html` |
| I | `analysis/regimes.py` | calcola i regimi (trend, volatilità) | barre → regime per data |
| I | `analysis/market_filter.py` *(opzionale)* | filtro di mercato sul solo core | VIX, ampiezza → filtro attivo |
| S | `signals/indicators.py` | indicatori (medie, RSI, massimi/minimi, volatilità) | barre → serie |
| S | `signals/rules.py` | **fonte unica dei segnali** | barre, parametri → segnale 0/1 |
| S | `strategies/core.py` | strategia del core | segnali → posizione core |
| S | `strategies/sleeves.py` | strategie dei satelliti | segnali → posizioni satelliti |
| S | `strategies/registry.py` | elenco e stato delle strategie | `strategies.yaml` → registro |
| S | `analysis/pairing.py` | abbinamento meccanico strategia–asset | studio degli asset, schede → griglia |
| S | `portfolio/sizing.py` | dimensione delle posizioni | segnali, conto → quantità |
| S | `risk/limits.py` | limiti di rischio (solo riducono) | ordini → ordini ridotti o bloccati |
| S | `risk/killswitch.py` | pausa e arresto sicuro | eventi → file di pausa |
| T | `backtest/engine.py` | simula il conto sul passato | barre, strategie → operazioni, conto |
| T | `backtest/costs.py` | commissioni e slippage | operazioni → costi |
| T | `backtest/metrics.py` | metriche | conto → metriche |
| T | `backtest/synthetic.py` | prezzi sintetici per collaudo | parametri → barre sintetiche |
| T | `backtest/validation.py` | finestre, vicini, verifiche minime | risultati → esiti |
| T | `backtest/funnel.py` | imbuto di validazione a cancelli | candidati → esiti G1–G6 |
| T | `backtest/reselect.py` | test del metodo di selezione | storico → percentile |
| T | `portfolio/allocation.py` | scelta e peso di core e satelliti | esiti → allocazione |
| T | `portfolio/account.py` | assemblaggio del conto | componenti → conto |
| E | `execution/broker_base.py` | contratto di ogni broker | — |
| E | `execution/alpaca_adapter.py` | adattatore di riferimento, **solo paper** | ordini → esecuzioni |
| E | `execution/orders.py` | dai pesi agli ordini idempotenti | pesi → ordini |
| E | `execution/reconcile.py` | confronto broker / stato interno | posizioni → divergenze |
| E | `execution/runner.py` | ciclo serale e controllo mattutino | — |
| M | `monitoring/logger.py` | registro degli eventi | eventi → log |
| M | `monitoring/alerts.py` | avvisi | eventi → messaggi |
| M | `monitoring/report.py` | report HTML statici | risultati → report |
| M | `monitoring/compare.py` | confronto paper / backtest | due serie → scostamenti |
| A | `learning/kill_lines.py` | soglie di spegnimento e stati | metriche → stato |
| A | `learning/bench.py` | panchina e sostituzione | candidati → sostituti |
| A | `learning/change_log.py` | registro delle modifiche | modifiche → `docs/change_log.md` |
| A | `learning/review.py` | revisioni periodiche | storico → revisione |
| A | `learning/experiment_log.py` | registro di tutti i tentativi | test → `docs/experiments.csv` |

## E. Struttura delle cartelle

```
CLAUDE.md · README.md · requirements.txt · .env (a mano, mai versionato) · .env.example · .gitignore
config/   settings.yaml · strategies.yaml · risk.yaml
data/     raw/ · processed/ · operational/ · import/
src/tsystem/  config · data · analysis · signals · strategies · portfolio · risk
              backtest · execution · monitoring · learning
scripts/  tests/  reports/  logs/  state/  docs/  prompts/
```

## F. Configurazione

`config/settings.yaml`: progetto e modalità (solo `paper`), dati, universo, finestre (selezione e bloccata), costi, conto, allocazione, rischio (rinvio a `risk.yaml`), esecuzione, avvisi. `config/risk.yaml`: limiti di ordine, esposizione, perdita giornaliera, leva vietata. `config/strategies.yaml`: core e satelliti. Nessun valore di performance nei file di configurazione.

## G. Modalità e sicurezza

Due modalità: **research** (nessun ordine) e **paper** (conto simulato). Il codice accetta solo `paper` e l'adattatore rifiuta indirizzi non paper. Le chiavi vivono solo nel `.env`; un controllo ne verifica la sola presenza. Mai nei log: chiavi, token, numeri di conto, dati che permettano di agire sul conto.

## H. Ordine di costruzione (SISTEMA)

S (config) → I (data, analysis) → S (signals, strategies, portfolio/sizing, risk) → T (backtest, allocation, account) → E (execution) → M (monitoring) → A (learning).

## I. Rischi e difese

| Rischio | Difesa |
|---|---|
| Look-ahead | decisione alla chiusura, esecuzione all'apertura; test «veleno» |
| Overfitting | finestra bloccata letta una volta; registro dei tentativi; test dei vicini |
| Ordini doppi | identificativo idempotente |
| Divergenza broker/stato | riconciliazione serale e mattutina |
| Interruzioni | stato scritto prima dell'invio; blocco di esecuzione |
| Errori di configurazione | validazione con messaggi chiari e test di fumo |

## J. Glossario

**Barra giornaliera** (apertura, massimo, minimo, chiusura, volume di un giorno) · **Core** · **Satellite** · **Segnale** (0/1) · **Look-ahead** · **Slippage** · **Backtest** · **Finestra di selezione** · **Finestra bloccata** · **Idempotenza** · **Riconciliazione** · **Fail-safe**.
