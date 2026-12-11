"""HTML report of the backtest (prompt 11.2). Measures only, no judgement on the results."""
from __future__ import annotations

from datetime import datetime
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from tsystem.backtest.metrics import drawdown_series, metrics_table, yearly_returns  # noqa: E402
from tsystem.monitoring.report import (COLORS, build_page, figure_to_html, guide_box,  # noqa: E402
                                       table_to_html, warning_box)


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:,.0f}" if v.is_integer() and abs(v) >= 1 else f"{v:,.2f}"
    return str(v)


def build_backtest_report(result: Any, cfg: dict[str, Any], extra_title: str = "",
                          validated: bool = False) -> str:
    """HTML page with metrics, equity, drawdown, yearly returns, trades and limits."""
    cost = cfg["settings"]["costs"]["cost_per_side_pct"]
    first, last = result.equity.index[0].date(), result.equity.index[-1].date()
    what = (f"Backtest from {first} to {last} (selection window), initial capital "
            f"{result.initial_capital:,.0f}. Costs included: {cost}% for every buy or sell (example "
            "value that includes commissions and slippage). Decisions are taken at the close and executed "
            "at the open of the next day. It is the past: no guarantee for the future. " + extra_title)
    table = metrics_table(result, cfg)

    fig, ax = plt.subplots(figsize=(9, 3.2))
    ax.plot(result.equity.index, result.equity.values, color=COLORS["navy"], linewidth=1.2)
    ax.set_title("Equity of the simulated account")
    ax.grid(alpha=0.3)
    equity_chart = figure_to_html(fig, "Value of the account day by day, costs included.")

    dd = drawdown_series(result.equity)
    fig, ax = plt.subplots(figsize=(9, 2.6))
    ax.fill_between(dd.index, dd.values, 0, color="#c0392b", alpha=0.4)
    ax.set_title("Drawdown (%)")
    ax.grid(alpha=0.3)
    dd_chart = figure_to_html(fig, "Percentage fall from the previous peak.")

    yearly = yearly_returns(result.equity, result.initial_capital).rename("return %").to_frame()
    yearly.index.name = "year"
    columns = ["entry_date", "exit_date", "component", "ticker", "shares", "entry_price",
               "exit_price", "costs", "exit_reason", "net_return_pct"]
    trades = result.trades[columns].head(50).copy()
    for c in ("entry_date", "exit_date"):
        trades[c] = pd.to_datetime(trades[c]).dt.date.astype(str)

    limits = ("Limits: a single market history; small samples make all the metrics uncertain; "
              "example costs; " + ("backtester validated by the acceptance test (prompt 11.3) for this version of the code."
                                   if validated else
                                   "backtester NOT yet validated (prompt 11.3): the numbers are not reliable."))
    sections = [
        ("What you are looking at", guide_box(what)),
        ("Metrics", table_to_html(table, {"value": _fmt}, index=False)),
        ("Equity", equity_chart),
        ("Drawdown", dd_chart),
        ("Returns by year", table_to_html(yearly, {"return %": lambda v: f"{v:.2f}"})),
        ("Trades (first 50)", table_to_html(trades, {"entry_price": lambda v: f"{v:.2f}",
                                                     "exit_price": lambda v: f"{v:.2f}",
                                                     "costs": lambda v: f"{v:.2f}",
                                                     "net_return_pct": lambda v: f"{v:.2f}"}, index=False)
         if len(trades) else "<p>No trades.</p>"),
        ("Limits", warning_box(limits)),
    ]
    return build_page("Backtest report", sections, f"Created on {datetime.now():%Y-%m-%d %H:%M}.")
