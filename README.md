# Algorithmic trading with AI — Starter kit

Starter kit of the book **«Trading algoritmico con l'IA»** (Algorithmic trading with AI) by **Ettore Marcolin**.

It contains the trading system built in the book with the **SISTEMA** method
(Structure, Investigation, Strategy, Test, Execution, Monitoring, Learning — in Italian
Struttura, Indagine, Strategia, Test, Esecuzione, Monitoraggio, Apprendimento):
data, long/short scanner, strategies, risk management, backtest with validation,
paper trading, monitoring and periodic reviews.

The code, the messages and the user interface are in English, so that the kit serves
every edition of the book.

> 🚧 **Kit under construction.** The available parts and the upcoming ones are listed in
> [docs/STATUS.md](docs/STATUS.md). The first usable version will appear on the **Releases** page.

> ⚠️ **Paper mode by default.** The kit trades on a simulated account.
> It is not financial advice and it does not guarantee any result.
> Read [WARNINGS.md](WARNINGS.md) before using it.

## Who it is for

For readers of the book. Each part of the kit matches a chapter: the book explains
what it does, why it is built that way and how to check it. Without the book the kit is code
that is hard to use safely.

## What you need

- a Windows 10/11 or macOS computer;
- Python 3.11 or later (guided installation in **chapter 19**);
- a free **paper** account with the reference broker (Appendix G);
- optional: an API key for the AI assistant (Claude or OpenAI), with costs at your expense.

## Quick start

| Step | Windows | macOS | In the book |
|---|---|---|---|
| 1. Download the zip from the **Releases** page and extract it | — | — | ch. 19 |
| 2. Install | `install.bat` | `install.command` | ch. 4 |
| 3. Configure the keys | `configure.bat` | `configure.command` | ch. 4 and App. G |
| 4. Start the interface | `start.bat` | `start.command` | ch. 16 |
| 5. Check that everything works | `test.bat` | `test.command` | ch. 4 |

On macOS, the first time you open a `.command` file you may need:
right click → **Open** → **Open**.

## Structure

```
config/      settings (settings.yaml, strategies.yaml, risk.yaml)
src/tsystem/ the system, organized according to SISTEMA
scripts/     evening and morning cycles, pause, launchers
web/         interface and configuration page
tests/       automatic tests
docs/        architecture, status, hypotheses, logs
```

## Security

- The keys live only in the `.env` file on your computer, never in the repository or in the logs.
- The configuration page works only on your computer (127.0.0.1).
- The code refuses to connect to a live account until you pass the gate
  described in Appendix H.

## Updates

New versions appear on the **Releases** page.
Brokers and external services change over time: always check their official documentation.

## License

Personal use. See [LICENSE.md](LICENSE.md).

---

**The book:** «Trading algoritmico con l'IA», Ettore Marcolin.
