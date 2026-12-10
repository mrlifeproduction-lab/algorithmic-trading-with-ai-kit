# Collaudo del backtester — intervalli di riuscita (scritti PRIMA dei test)

**Stato:** documento scritto prima di eseguire i test A–E (prompt 11.3). Gli intervalli derivano dalla
costruzione dei dati, non dai risultati. **Se un test fallisce si corregge il backtester, MAI l'intervallo.**

Tutti i prezzi sono SINTETICI (`src/tsystem/backtest/synthetic.py`), con seme fisso. Nessun dato reale.

## Parametri comuni (unico punto di verità: costante `PARAMETRI` in `src/tsystem/backtest/collaudo.py`)

| Simbolo | Valore | Significato |
|---|---|---|
| `n_days` | 4000 | giorni di borsa sintetici |
| `daily_vol` (σ) | 0,01 | variabilità giornaliera da chiusura a chiusura (1%) |
| gap notturno | 0,3 × σ | dev. std del gap (media zero); giornata: radice(1 − 0,09) × σ |
| `hold_days` (h) | 5 | giorni di tenuta |
| `extra_daily_return` (e) | 0,004 | vantaggio piantato sul movimento di giornata (0,4% al giorno) |
| `n_events` (n) | 200 | eventi (trade) per serie, distanziati di almeno h + 2 giorni |
| peso | 0,9 | quota del conto per trade (con peso 1 la liquidità limiterebbe la posizione) |
| azioni | frazionarie | `whole_shares: false`, per non mescolare l'arrotondamento con il collaudo |
| costo per lato (c) | 0,05% | fissato nel collaudo (indipendente da `costs.cost_per_side_pct`, così gli intervalli restano validi se cambi il tuo costo) |

**Rendimento netto di un trade** (campo `rend_netto_pct`, profitto netto / controvalore investito):
con rendimento lordo R, costo d'entrata c e costo d'uscita c × (1 + R):
**netto = R − c × (2 + R)**.

**Errore standard della media su n trade:** ogni trade dura h giorni (h movimenti di giornata più h gap
notturni, tutti indipendenti), quindi la dev. std di un trade è circa σ × radice(h) = 0,01 × 2,2361 = 2,236%;
l'errore standard della media è **SE = σ × radice(h) / radice(n)** = 2,236% / 14,142 = **0,1581%**.

## Test A — vantaggio piantato (deve emergere)

Eventi casuali scelti prima (non dipendono dai prezzi); entrata all'apertura del giorno dopo l'evento,
uscita all'apertura dopo h giorni: la posizione vive i h movimenti di giornata con il vantaggio.

- Lordo atteso: E[R] = (1 + e)^h − 1 = 1,004^5 − 1 = **2,0161%** (i gap hanno media zero).
- Netto atteso: 2,0161% − 0,05% × (2 + 0,0202) = 2,0161% − 0,1010% = **1,9151%**.
- Intervallo = atteso ± 3 SE = 1,9151% ± 0,4743% → **[1,4407%; 2,3894%]** (arrotondamento corretto il 10-12-2026: la formula e i parametri non sono cambiati) sulla media di `rend_netto_pct`.
- Il semi-intervallo (0,47%) è molto più stretto del vantaggio piantato (2,02%): il test distingue
  davvero un vantaggio da zero.
- Controllo aggiuntivo: numero di trade = 200 (tutti chiusi «segnale», nessuno «stop» o «fine test»).

## Test B — rumore puro (non deve emergere nulla di buono)

Stessa regola su `random_walk` senza deriva, con eventi casuali; ripetuto su **30 semi** (1000–1029).

- Netto atteso per trade: E[R] = 0 → −c × 2 = **−0,1000%** (si perde solo il costo di andata e ritorno).
- Per un singolo seme SE = 0,1581%; per la **media dei 30 rendimenti medi** SE₃₀ = 0,1581% / radice(30) = 0,0289%.
- Intervallo = −0,1000% ± 3 × 0,0289% → **[−0,1866%; −0,0134%]** per la media dei 30 semi.
- **Profit factor > 1,5 al massimo nel 10% dei semi (3 su 30).** Ragionamento: con dev. std per trade
  s = 2,236%, la media dei valori assoluti è circa s × radice(2/π) = 1,784%. Un profit factor di 1,5
  richiede profitti = 1,5 × perdite, cioè una media per trade di circa 0,2 × 1,784% = 0,357%.
  Partendo da −0,100% serve uno scarto di (0,357 + 0,100) / 0,1581 = 2,89 errori standard:
  probabilità circa 0,2% per seme, quindi in 30 semi ci si aspetta 0,06 casi. Il limite del 10%
  è largo di proposito: lo supererebbe solo un backtester che crea guadagni dal nulla.

## Test C — segnale truffaldino (deve essere smascherato)

Segnale che sbircia il futuro: peso 0,9 alla chiusura di t se la chiusura di t+1 è maggiore di quella di t.
Serie: `random_walk`, seme 7.

- **Limite di plausibilità (scritto ora):** rapporto z = media di `rend_netto_pct` /
  (σ × radice(durata media in sedute) / radice(numero di trade)) **≥ 10**. Un risultato onesto su rumore
  puro ha z intorno a −0,5 e quasi mai sopra 3.
- Ragionamento sul valore atteso: sapendo che la chiusura di domani sale, il movimento di giornata di
  domani ha media (varianza della giornata / σ) × 0,798 = 0,91 × 0,798% = 0,726% e il gap
  (varianza del gap / σ) × 0,798 = 0,09 × 0,798% = 0,072% (0,798 = φ(0)/Φ(0), media di una normale tagliata a metà).
  Le serie di giorni «in salita» durano in media 2 sedute → circa 1,5% lordo per trade, 1,4% netto, con
  dev. std circa 1,5% e circa 1000 trade in 4000 giorni: z atteso intorno a 25–30. La soglia 10 lascia
  ampio margine.
- **La guardia deve rifiutarlo:** `assert_no_lookahead` di `tests/helpers.py` deve sollevare errore sulla
  funzione del segnale. Il test dimostra che il backtester da solo NON scopre il look-ahead: la difesa è
  la guardia del prompt 9.2.

## Test D — identità e invarianze (devono valere esattamente, a meno dell'arrotondamento numerico)

1. **Identità contabile** (dati del test A): equity finale = capitale + somma dei profitti netti di tutti
   i trade (profitti realizzati + non realizzato, costi già sottratti). Tolleranza 1e-6 sulla valuta.
2. **Scala dei prezzi:** con tutti i prezzi moltiplicati per 10 e azioni frazionarie, la curva
   equity / capitale e i `rend_netto_pct` sono identici. Tolleranza relativa 1e-9.
3. **Costi raddoppiati, un trade con peso 0,9:** il costo di ogni esecuzione vale
   c × 2 × controvalore eseguito; il rendimento netto cala esattamente di c × (2 + R) in più
   (≈ 0,1%). Tolleranza 1e-9. Su più trade i costi totali NON sono esattamente doppi, perché la
   dimensione delle posizioni dipende dall'equity: il test lo verifica (rapporto diverso da 2).
4. **Nessun segnale:** equity piatta, uguale al capitale, zero trade, zero costi.

## Test E — tempistica (deve valere per ogni trade del test A)

- Prezzo di entrata = **apertura** del giorno successivo all'evento.
- Prezzo di uscita = **apertura** del giorno evento + h + 1.
- Esperimento facoltativo del libro: se si cambia temporaneamente l'esecuzione da apertura di t+1 a
  chiusura di t, il test E deve fallire (il test A può non accorgersene). Poi si annulla la modifica.

## Esito

Il backtester è «collaudato» solo se A, B, C, D ed E sono tutti superati. «Collaudato» significa che il
motore calcola ciò che dichiara, **non** che le strategie funzionano. Dopo ogni modifica a
`backtest/engine.py`, `costs.py`, `metrics.py` o `signals/rules.py` il collaudo va ripetuto.
