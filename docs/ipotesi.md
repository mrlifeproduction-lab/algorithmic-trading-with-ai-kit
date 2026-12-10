# Ipotesi delle strategie

Ogni scheda descrive un'idea **NON ANCORA VALIDATA**. Le tre schede qui sotto sono **ESEMPI** del libro:
servono a vedere il sistema all'opera, non sono raccomandazioni e nessun risultato è stato misurato.
Sostituiscile o affiancale con le tue schede (prompt 8.1).

---

## core — rotazione motore/rifugio (ESEMPIO) — NON ANCORA VALIDATA

1. **Mercato:** un ETF azionario ampio come motore e un ETF difensivo come rifugio (si scelgono nel prompt 13.1).
2. **Setup:** nessuno: il core è sempre investito, su uno dei due.
3. **Filtro:** regime di trend del motore (chiusura sopra la media mobile a 200 giorni).
4. **Entrata:** alla chiusura di t, se il motore è in trend rialzista il bersaglio è il motore, altrimenti il rifugio; esecuzione all'apertura di t+1.
5. **Uscita:** il cambio di regime sposta la quota sull'altro strumento.
6. **Stop:** nessuno stop per operazione: il controllo è l'interruttore di trend e il modulo rischio.
7. **Dimensione:** allocation.core_pct del conto (ESEMPIO 70%).

- **Ipotesi:** stare fuori dal motore nei trend ribassisti riduce i cali più profondi.
- **Come può essere falsa:** i cambi di regime arrivano in ritardo e i falsi segnali costano più di quanto evitano.
- **Criterio di fallimento:** sulla finestra bloccata il drawdown massimo non è inferiore a quello del solo motore, a parità di costi.

## dip_rsi2_esempio — dip_buy (ESEMPIO) — NON ANCORA VALIDATA

1. **Mercato:** i ticker compatibili indicati dall'abbinamento (prompt 8.2).
2. **Setup:** RSI a 2 giorni sotto 10 (calo rapido).
3. **Filtro:** chiusura sopra la media mobile a 200 giorni.
4. **Entrata:** alla chiusura di t, se setup e filtro sono veri; esecuzione all'apertura di t+1.
5. **Uscita:** la prima tra RSI sopra 70, 10 giorni in posizione, chiusura sotto la media a 200 giorni.
6. **Stop:** 5% sotto il prezzo di entrata (ESEMPIO).
7. **Dimensione:** quota satelliti ÷ numero massimo di satelliti, con il tetto di perdita per operazione (capitolo 10).

- **Ipotesi:** negli asset in trend rialzista i cali rapidi tendono a rientrare in pochi giorni.
- **Come può essere falsa:** i rimbalzi non superano i costi, oppure lo stop scatta spesso.
- **Criterio di fallimento:** rendimento medio per operazione, al netto dei costi, non positivo nella validazione.

## breakout_50_20_esempio — breakout (ESEMPIO) — NON ANCORA VALIDATA

1. **Mercato:** i ticker compatibili indicati dall'abbinamento (prompt 8.2).
2. **Setup:** chiusura uguale al massimo degli ultimi 50 giorni.
3. **Filtro:** chiusura sopra la media mobile a 200 giorni.
4. **Entrata:** alla chiusura di t, se setup e filtro sono veri; esecuzione all'apertura di t+1.
5. **Uscita:** chiusura sotto il minimo dei 20 giorni precedenti, oppure sotto la media a 200 giorni.
6. **Stop:** 5% sotto il prezzo di entrata (ESEMPIO).
7. **Dimensione:** come per gli altri satelliti (capitolo 10).

- **Ipotesi:** dopo un nuovo massimo il movimento tende a proseguire.
- **Come può essere falsa:** i nuovi massimi sono seguiti da ritorni indietro (falsi breakout).
- **Criterio di fallimento:** rendimento medio per operazione, al netto dei costi, non positivo nella validazione.
