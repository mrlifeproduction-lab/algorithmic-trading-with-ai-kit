# Algorithmic Trading with AI — Companion Software

A complete, working trading system for daily bars, organized with the SISTEMA method: Structure, Investigation, Strategy, Test, Execution, Monitoring, Adaptation. It was built following the instructions of the book *Algorithmic Trading with AI* by Ettore Marcolin. By default it runs on a simulated account (paper trading).

## Capabilities

- A local web interface with one page for each task: overview, command center, run, strategies, indicators, broker, settings and reports.
- A **Command center** page that shows the whole system at work: market flow of the assets, the seven stages of the daily cycle, the paper account and the fills log. Anything not yet in your files is shown as demo data and tagged as such. A vertical 9:16 view can be recorded as a short clip.
- **Create and test your own strategies.** Rules are written before testing, and backtest and paper trading share the same signal code.
- **Create new indicators**, standard or your own, and use them in your strategies.
- Validate a strategy with out-of-sample tests, transaction costs and risk limits before relying on it.
- Run the daily cycles on an Alpaca paper account and follow results, logs and alerts.

## Download

Download the zip file, extract it into a folder of your own and start it with the launcher for your system: `Start-Trading-System.bat` on Windows, `Start-Trading-System.command` on macOS. Open the link in the web browser of a computer, since some phone and social media apps cannot download files.

- Zip file: <https://github.com/mrlifeproduction-lab/algorithmic-trading-with-ai-kit/archive/refs/heads/main.zip>

## Documentation

The book describes how the system is built, installed and used, step by step. Chapter 20 is entirely dedicated to how the system works, page by page. It also contains a prompt that creates **Ector**, an agent that assists you with the trading system: it explains each screen, helps you write and test strategies and indicators, and guides you when something goes wrong. Ector is provided in the book, not in this repository. Never share your broker keys with Ector.

[Algorithmic Trading with AI on Amazon](https://amzn.eu/d/03Y6cxYW)

## Important notice

This software is not financial advice and does not guarantee any result. It trades only on a simulated account unless you deliberately switch live trading on. Trading carries the risk of losing capital, up to all of it. Read [WARNINGS.md](WARNINGS.md) before using it.

## License

Personal use. See [LICENSE.md](LICENSE.md).
