"""Backtest metrics (prompt 11.2). Pure functions.

A single number is not enough: a high return with a huge drawdown is fragile; a high win rate
with large losses is a trap. Metrics are compared only over the SAME period and with the
SAME costs. When the data is not enough, the value is NotComputable with the reason: never zero,
never a made-up number.

The trade metrics include any positions still open at the end of the test, valued at the
close of the last day (reason «end of test»).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

Z_95 = 1.959963984540054   # quantile of the normal distribution for a 95% interval


@dataclass(frozen=True)
class NotComputable:
    """Value that cannot be computed with the available data; `reason` explains why."""
    reason: str

    def __str__(self) -> str:
        return f"not computable ({self.reason})"


Value = float | NotComputable


def computable(v: Any) -> bool:
    return not isinstance(v, NotComputable)


def _equity(equity: pd.Series) -> pd.Series:
    e = pd.Series(equity, dtype=float).dropna()
    if (e <= 0).any():
        raise ValueError("The equity must be positive on every day.")
    return e


def total_return(equity: pd.Series, initial_capital: float | None = None) -> Value:
    """Total return in %, computed on the INITIAL CAPITAL when it is known.

    What it is for: it says how much the account grew. Formula: (final equity / capital − 1) × 100.
    Example: capital 10,000, final equity 11,000 → 10%. Without the capital the first point of the
    curve is used (the first day is lost: the value does not match profit / capital).
    """
    e = _equity(equity)
    if len(e) == 0:
        return NotComputable("empty curve")
    base = float(initial_capital) if initial_capital else float(e.iloc[0])
    return (float(e.iloc[-1]) / base - 1) * 100


def _years(e: pd.Series) -> float:
    return (e.index[-1] - e.index[0]).days / 365.25


def cagr(equity: pd.Series, periods_per_year: int = 252, initial_capital: float | None = None) -> Value:
    """Compound annual growth rate (CAGR) in %.

    What it is for: it compares periods of different length. Formula: (final / initial)^(1/years) − 1,
    with years = calendar days / 365.25. Example: from 10,000 to 12,100 in two years → 10%.
    With fewer than periods_per_year trading days: «short period: CAGR not meaningful».
    """
    e = _equity(equity)
    if len(e) < periods_per_year:
        return NotComputable("short period: CAGR not meaningful")
    years = _years(e)
    base = float(initial_capital) if initial_capital else float(e.iloc[0])
    return ((float(e.iloc[-1]) / base) ** (1 / years) - 1) * 100


def _returns(e: pd.Series) -> pd.Series:
    return e.pct_change().dropna()


def annual_volatility(equity: pd.Series, periods_per_year: int = 252) -> Value:
    """Annual volatility in %: standard deviation of daily returns × sqrt(periods per year).

    What it is for: it measures how much the account swings. Example: 1% a day → about 15.9% a year.
    """
    r = _returns(_equity(equity))
    if len(r) < 2:
        return NotComputable("fewer than two daily returns")
    return float(r.std(ddof=1)) * math.sqrt(periods_per_year) * 100


def sharpe(equity: pd.Series, periods_per_year: int = 252, risk_free_pct: float = 0.0) -> Value:
    """Sharpe ratio: mean excess return / standard deviation, annualized.

    What it is for: return per unit of fluctuation. Formula: mean(r − rf/periods) / std(r)
    × sqrt(periods). Example: mean 0.05% a day, std 1% → 0.05 × sqrt(252) ≈ 0.79.
    """
    r = _returns(_equity(equity))
    if len(r) < 2:
        return NotComputable("fewer than two daily returns")
    dev = float(r.std(ddof=1))
    if dev == 0:
        return NotComputable("no fluctuation")
    excess = r - risk_free_pct / 100 / periods_per_year
    return float(excess.mean()) / dev * math.sqrt(periods_per_year)


def drawdown_series(equity: pd.Series) -> pd.Series:
    """Percentage drop (negative or zero) from the previous peak, for every day."""
    e = _equity(equity)
    return (e / e.cummax() - 1) * 100


def max_drawdown(equity: pd.Series) -> dict[str, Any]:
    """Maximum drawdown in % (negative) with start date (previous peak), trough and recovery.

    What it is for: the worst loss suffered from a peak. Example: 100 → 120 → 90 → 130:
    (90 / 120 − 1) = −25%, start at 120, trough at 90, recovery when it goes back above 120.
    """
    e = _equity(equity)
    dd = drawdown_series(e)
    value = float(dd.min()) if len(dd) else 0.0
    if value >= 0:
        return {"value": 0.0, "start": None, "trough": None, "recovery": None}
    trough = dd.idxmin()
    start = e.loc[:trough].idxmax()
    after = e.loc[trough:]
    recovered = after[after >= e.loc[start]]
    recovery = recovered.index[0] if len(recovered) else "not recovered"
    return {"value": value, "start": start, "trough": trough, "recovery": recovery}


def return_over_drawdown(equity: pd.Series, periods_per_year: int = 252,
                         initial_capital: float | None = None) -> Value:
    """CAGR / absolute value of the maximum drawdown.

    What it is for: how much the account earns for each point of drop endured. Example: CAGR 10%,
    drawdown −20% → 0.5. Not computable if the drawdown is zero or the CAGR is not computable.
    """
    c = cagr(equity, periods_per_year, initial_capital)
    if not computable(c):
        return c
    dd = max_drawdown(equity)["value"]
    if dd == 0:
        return NotComputable("zero drawdown")
    return c / abs(dd)


def _profits(trades: pd.DataFrame) -> pd.Series:
    return pd.Series(trades["net_profit"], dtype=float) if len(trades) else pd.Series(dtype=float)


def profit_factor(trades: pd.DataFrame) -> Value:
    """Sum of net profits / absolute value of the sum of net losses.

    What it is for: >1 means more was earned than lost. Example: +300, +200, −250
    → 500 / 250 = 2. Not computable without trades or without losses.
    """
    p = _profits(trades)
    if len(p) == 0:
        return NotComputable("no trades")
    losses = -p[p < 0].sum()
    if losses == 0:
        return NotComputable("no losses")
    return float(p[p > 0].sum()) / float(losses)


def win_rate(trades: pd.DataFrame) -> dict[str, Value]:
    """Percentage of winning trades with a 95% Wilson interval.

    Wilson formula (n trades, p share of winners, z = 1.96):
      centre = (p + z²/(2n)) / (1 + z²/n)
      width = z × sqrt(p(1−p)/n + z²/(4n²)) / (1 + z²/n)
      interval = centre ± width.
    Example: 6 winners out of 10 → 60%, interval about 31%–83%: with few trades the uncertainty is huge.
    """
    p = _profits(trades)
    n = len(p)
    if n == 0:
        nc = NotComputable("no trades")
        return {"value": nc, "low": nc, "high": nc}
    q = float((p > 0).sum()) / n
    z2 = Z_95 ** 2
    centre = (q + z2 / (2 * n)) / (1 + z2 / n)
    width = Z_95 * math.sqrt(q * (1 - q) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return {"value": q * 100, "low": (centre - width) * 100, "high": (centre + width) * 100}


def expectancy(trades: pd.DataFrame) -> Value:
    """Expectancy: mean net return per trade, in % of the account. Example: +1%, −0.5%, +0.4% → 0.3%."""
    if len(trades) == 0:
        return NotComputable("no trades")
    return float(pd.Series(trades["account_return_pct"], dtype=float).mean())


def avg_win(trades: pd.DataFrame) -> Value:
    """Average win per winning trade, in % of the account."""
    r = pd.Series(trades["account_return_pct"], dtype=float) if len(trades) else pd.Series(dtype=float)
    v = r[pd.Series(_profits(trades).values, index=r.index) > 0] if len(r) else r
    return float(v.mean()) if len(v) else NotComputable("no winning trades")


def avg_loss(trades: pd.DataFrame) -> Value:
    """Average loss per losing trade, in % of the account (negative)."""
    r = pd.Series(trades["account_return_pct"], dtype=float) if len(trades) else pd.Series(dtype=float)
    v = r[pd.Series(_profits(trades).values, index=r.index) < 0] if len(r) else r
    return float(v.mean()) if len(v) else NotComputable("no losses")


def n_trades(trades: pd.DataFrame) -> int:
    """Number of trades (including those open at the end of the test)."""
    return int(len(trades))


def avg_holding_days(trades: pd.DataFrame) -> Value:
    """Average trade duration in calendar days."""
    if len(trades) == 0:
        return NotComputable("no trades")
    duration = pd.to_datetime(trades["exit_date"]) - pd.to_datetime(trades["entry_date"])
    return float(duration.dt.days.mean())


def exposure_pct(positions: pd.DataFrame) -> Value:
    """Percentage of days with at least one open position. Example: 50 days out of 200 → 25%."""
    if len(positions) == 0:
        return NotComputable("no simulated days")
    if positions.shape[1] == 0:
        return 0.0
    return float((positions.abs().sum(axis=1) > 0).mean()) * 100


def turnover(trades: pd.DataFrame, equity: pd.Series) -> Value:
    """Annual turnover: notional traded / 2 / mean equity / years.

    What it is for: how many times a year the account is «turned over»; more turnover = more costs.
    Example: 200,000 traded (100,000 purchases + 100,000 sales) in one year on an average account of
    50,000 → 2 times. Positions open at the end of the test count only for the purchase.
    """
    e = _equity(equity)
    years = _years(e)
    if years <= 0:
        return NotComputable("zero-length period")
    if len(trades) == 0:
        return 0.0
    purchases = (trades["shares"] * trades["entry_price"]).sum()
    closed = trades["exit_reason"] != "end of test"
    sales = (trades.loc[closed, "shares"] * trades.loc[closed, "exit_price"]).sum()
    return float((purchases + sales) / 2 / e.mean() / years)


def total_costs(trades: pd.DataFrame) -> float:
    """Total costs paid (commissions + example slippage)."""
    return float(trades["costs"].sum()) if len(trades) else 0.0


def costs_pct_of_gross(trades: pd.DataFrame) -> Value:
    """Costs in % of the gross profit (profit before costs). Example: gross 1,000, costs 150 → 15%."""
    if len(trades) == 0:
        return NotComputable("no trades")
    gross = float((trades["net_profit"] + trades["costs"]).sum())
    if gross <= 0:
        return NotComputable("gross profit not positive")
    return total_costs(trades) / gross * 100


def best_trade_share(trades: pd.DataFrame) -> Value:
    """Share of the total profit due to the best trade, in %.

    What it is for: if a single trade makes almost all the result, the result is fragile.
    Example: profits +800, +100, +100, −200 → total 800 → 800 / 800 = 100%.
    """
    p = _profits(trades)
    if len(p) == 0:
        return NotComputable("no trades")
    total = float(p.sum())
    if total <= 0:
        return NotComputable("total profit not positive")
    return float(p.max()) / total * 100


def yearly_returns(equity: pd.Series, initial_capital: float | None = None) -> pd.Series:
    """Return in % per calendar year (the first year starts from the initial capital if known)."""
    e = _equity(equity)
    year_end = e.groupby(e.index.year).last()
    start = float(initial_capital) if initial_capital else float(e.iloc[0])
    previous = year_end.shift(1)
    previous.iloc[0] = start
    return (year_end / previous - 1) * 100


def metrics_table(result: Any, cfg: dict[str, Any]) -> pd.DataFrame:
    """Ordered table of all metrics, with units and notes (BacktestResult of prompt 11.1)."""
    m = cfg["settings"]["metrics"]
    ppy, rf = int(m["periods_per_year"]), float(m["risk_free_pct"])
    minimum = int(((cfg["settings"].get("validation") or {}).get("min_trades")) or 30)
    eq, tr, cap = result.equity, result.trades, result.initial_capital
    dd = max_drawdown(eq)
    wr = win_rate(tr)
    sample_note = f"small sample: fewer than {minimum} trades" if len(tr) < minimum else ""

    def as_date(x: Any) -> str:
        return x.date().isoformat() if isinstance(x, pd.Timestamp) else ("—" if x is None else str(x))

    rows = [
        ("Total return", total_return(eq, cap), "%", "on the initial capital, costs included"),
        ("CAGR", cagr(eq, ppy, cap), "%", ""),
        ("Annual volatility", annual_volatility(eq, ppy), "%", ""),
        ("Sharpe", sharpe(eq, ppy, rf), "", f"risk-free return {rf}%"),
        ("Maximum drawdown", dd["value"], "%",
         f"start {as_date(dd['start'])}, trough {as_date(dd['trough'])}, recovery {as_date(dd['recovery'])}"),
        ("Return / drawdown", return_over_drawdown(eq, ppy, cap), "", ""),
        ("Number of trades", n_trades(tr), "", sample_note),
        ("Profit factor", profit_factor(tr), "", sample_note),
        ("Win rate", wr["value"], "%",
         (f"95% interval {wr['low']:.1f}–{wr['high']:.1f}%" if computable(wr["low"]) else "")
         + (f"; {sample_note}" if sample_note else "")),
        ("Expectancy per trade", expectancy(tr), "% of account", ""),
        ("Average win", avg_win(tr), "% of account", ""),
        ("Average loss", avg_loss(tr), "% of account", ""),
        ("Average trade duration", avg_holding_days(tr), "days", "calendar days"),
        ("Exposure", exposure_pct(result.positions), "% of days", ""),
        ("Annual turnover", turnover(tr, eq), "times", ""),
        ("Total costs", total_costs(tr), "currency", f"cost per side {cfg['settings']['costs']['cost_per_side_pct']}%"),
        ("Costs / gross profit", costs_pct_of_gross(tr), "%", ""),
        ("Best trade share", best_trade_share(tr), "%", ""),
    ]
    table = pd.DataFrame([{"metric": n, "value": v if computable(v) else str(v), "unit": u, "note": no}
                          for n, v, u, no in rows])
    return table


def is_number(v: Any) -> bool:
    return isinstance(v, (int, float, np.floating)) and not isinstance(v, bool) and math.isfinite(float(v))
