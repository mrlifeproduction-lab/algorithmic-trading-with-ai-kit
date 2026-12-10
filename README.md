# Trading algoritmico con l'IA — Kit di partenza

Kit di partenza del libro **«Trading algoritmico con l'IA»** di **Ettore Marcolin**.

Contiene il trading system costruito nel libro con il metodo **SISTEMA**
(Struttura, Indagine, Strategia, Test, Esecuzione, Monitoraggio, Apprendimento):
dati, scanner long/short, strategie, gestione del rischio, backtest con validazione,
paper trading, monitoraggio e revisioni periodiche.

> 🚧 **Kit in costruzione.** Le parti disponibili e quelle in arrivo sono elencate in
> [docs/STATO.md](docs/STATO.md). La prima versione utilizzabile comparirà nella pagina **Releases**.

> ⚠️ **Modalità paper per impostazione.** Il kit opera su un conto simulato.
> Non è consulenza finanziaria e non garantisce alcun risultato.
> Leggi [AVVERTENZE.md](AVVERTENZE.md) prima di usarlo.

## Per chi è

Per chi legge il libro. Ogni parte del kit corrisponde a un capitolo: il libro spiega
che cosa fa, perché è fatta così e come verificarla. Senza il libro il kit è codice
difficile da usare in sicurezza.

## Che cosa ti serve

- un computer Windows 10/11 o macOS;
- Python 3.11 o successivo (installazione guidata nel **capitolo 19**);
- un conto **paper** gratuito presso il broker di riferimento (Appendice G);
- facoltativo: una chiave API per l'assistente IA (Claude oppure OpenAI), con costi a tuo carico.

## Avvio rapido

| Passo | Windows | macOS | Nel libro |
|---|---|---|---|
| 1. Scarica lo zip dalla pagina **Releases** ed estrailo | — | — | cap. 19 |
| 2. Installa | `installa.bat` | `installa.command` | cap. 4 |
| 3. Configura le chiavi | `configura.bat` | `configura.command` | cap. 4 e App. G |
| 4. Avvia l'interfaccia | `avvia.bat` | `avvia.command` | cap. 16 |
| 5. Verifica che tutto funzioni | `test.bat` | `test.command` | cap. 4 |

Su macOS, al primo avvio di un file `.command`, potrebbe servire:
tasto destro → **Apri** → **Apri**.

## Struttura

```
config/      impostazioni (settings.yaml, strategies.yaml, risk.yaml)
src/tsystem/ il sistema, organizzato secondo SISTEMA
scripts/     cicli serale e mattutino, pausa, avvii
web/         interfaccia e pagina di configurazione
tests/       test automatici
docs/        architettura, stato, ipotesi, registri
```

## Sicurezza

- Le chiavi stanno solo nel file `.env` sul tuo computer, mai nel repository né nei log.
- La pagina di configurazione funziona solo sul tuo computer (127.0.0.1).
- Il codice rifiuta il collegamento a un conto reale finché non superi il cancello
  descritto nell'Appendice H.

## Aggiornamenti

Le nuove versioni compaiono nella pagina **Releases**.
Broker e servizi esterni cambiano nel tempo: verifica sempre la loro documentazione ufficiale.

## Licenza

Uso personale. Vedi [LICENZA.md](LICENZA.md).

---

**Il libro:** «Trading algoritmico con l'IA», Ettore Marcolin.
