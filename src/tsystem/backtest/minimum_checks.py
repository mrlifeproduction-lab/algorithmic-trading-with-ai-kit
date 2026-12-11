"""The seven minimum checks (prompt 12.2, gate G1 of the funnel of 12.3).

They apply to the backtest of ONE strategy on the selection window, costs included. The thresholds
are in config/settings.yaml → validation (EXAMPLE values decided before seeing the results):
the function uses no others.

  1) trades: number of trades >= validation.min_trades (with few trades the result is noise);
  2) return net of costs positive;
  3) profit factor > 1 (more is earned than lost);
  4) return/drawdown >= validation.min_return_over_drawdown;
  5) maximum drawdown, in absolute value, <= validation.max_drawdown_pct;
  6) concentration: best trade <= validation.max_best_trade_share_pct of the total profit
     AND no calendar year with net profit >= 100% of the total profit;
  7) consistency over time: % of years (with trades) closed positive >= validation.min_positive_years_pct.

«Not computable» counts as NOT passed. Only exception: a profit factor with no losses and with
positive profit counts as greater than 1.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from tsystem.backtest import metrics as m

PASSED = "passed"
FAILED = "failed"
NOT_COMPUTABLE = "not computable"


def _row(name: str, value: Any, threshold: str, outcome: str, note: str = "") -> dict[str, Any]:
    return {"check": name, "value": value, "threshold": threshold, "outcome": outcome, "note": note}


def _years_with_trades(trades: pd.DataFrame) -> set[int]:
    """Calendar years in which at least one trade was open (from entry to exit)."""
    years: set[int] = set()
    for _, t in trades.iterrows():
        years.update(range(pd.Timestamp(t["entry_date"]).year, pd.Timestamp(t["exit_date"]).year + 1))
    return years


def minimum_checks(result: Any, cfg: dict[str, Any]) -> pd.DataFrame:
    """Applies the seven checks to a BacktestResult. Columns: check, value, threshold, outcome, note.

    The attribute attrs["all_passed"] says whether ALL seven are passed.
    """
    v = cfg["settings"]["validation"]
    ppy = int(cfg["settings"]["metrics"]["periods_per_year"])
    capital = float(result.initial_capital)
    equity, trades = result.equity, result.trades
    rows = []

    # 1) number of trades
    n = m.n_trades(trades)
    rows.append(_row("1 number of trades", n, f">= {v['min_trades']}",
                     PASSED if n >= v["min_trades"] else FAILED))

    # 2) net return
    ret = m.total_return(equity, capital)
    if not m.computable(ret):
        rows.append(_row("2 net return (%)", str(ret), "> 0", NOT_COMPUTABLE, ret.reason))
    else:
        rows.append(_row("2 net return (%)", ret, "> 0", PASSED if ret > 0 else FAILED))
    total_profit = float(equity.iloc[-1]) - capital

    # 3) profit factor
    pf = m.profit_factor(trades)
    if m.computable(pf):
        rows.append(_row("3 profit factor", pf, "> 1", PASSED if pf > 1 else FAILED))
    elif pf.reason == "no losses" and float(trades["net_profit"].sum()) > 0:
        rows.append(_row("3 profit factor", str(pf), "> 1", PASSED,
                         "no losses with positive profit: counts as greater than 1"))
    else:
        rows.append(_row("3 profit factor", str(pf), "> 1", NOT_COMPUTABLE, pf.reason))

    # 4) return / drawdown
    rdd = m.return_over_drawdown(equity, ppy, capital)
    rdd_threshold = f">= {v['min_return_over_drawdown']}"
    if m.computable(rdd):
        rows.append(_row("4 return/drawdown", rdd, rdd_threshold,
                         PASSED if rdd >= v["min_return_over_drawdown"] else FAILED))
    else:
        rows.append(_row("4 return/drawdown", str(rdd), rdd_threshold, NOT_COMPUTABLE, rdd.reason))

    # 5) maximum drawdown
    dd = abs(float(m.max_drawdown(equity)["value"]))
    rows.append(_row("5 maximum drawdown (%)", -dd, f"|dd| <= {v['max_drawdown_pct']}",
                     PASSED if dd <= v["max_drawdown_pct"] else FAILED))

    # 6) concentration: best trade and dominant year
    share = m.best_trade_share(trades)
    threshold6 = f"best trade <= {v['max_best_trade_share_pct']}%; no year >= 100% of the profit"
    if not m.computable(share) or total_profit <= 0:
        reason = share.reason if not m.computable(share) else "total profit not positive"
        rows.append(_row("6 concentration", str(share), threshold6, NOT_COMPUTABLE, reason))
    else:
        year_end = equity.groupby(equity.index.year).last()
        year_profits = year_end.diff()
        year_profits.iloc[0] = year_end.iloc[0] - capital
        max_year = float(year_profits.max()) / total_profit * 100
        ok = share <= v["max_best_trade_share_pct"] and max_year < 100
        rows.append(_row("6 concentration", share, threshold6, PASSED if ok else FAILED,
                         f"best year = {max_year:.1f}% of the total profit"))

    # 7) consistency across years
    years = sorted(_years_with_trades(trades)) if len(trades) else []
    threshold7 = f">= {v['min_positive_years_pct']}%"
    if not years:
        rows.append(_row("7 positive years (%)", "not computable", threshold7, NOT_COMPUTABLE, "no trades"))
    else:
        yearly = m.yearly_returns(equity, capital)
        evaluated = [a for a in years if a in yearly.index]
        positive = sum(1 for a in evaluated if yearly[a] > 0)
        pct = positive / len(evaluated) * 100 if evaluated else 0.0
        rows.append(_row("7 positive years (%)", pct, threshold7,
                         PASSED if pct >= v["min_positive_years_pct"] else FAILED,
                         f"{positive} of {len(evaluated)} years with trades"))

    table = pd.DataFrame(rows)
    table.attrs["all_passed"] = bool((table["outcome"] == PASSED).all())
    return table


def all_passed(table: pd.DataFrame) -> bool:
    """True only if all seven checks are passed («not computable» = not passed)."""
    return bool((table["outcome"] == PASSED).all())
