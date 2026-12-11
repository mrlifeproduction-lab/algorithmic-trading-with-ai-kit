"""The backtester (prompt 11.1): simulates day by day an account that follows the strategy weights.

Non-negotiable rules:
- the decision taken at the CLOSE of day t is executed at the OPEN of day t+1;
- every execution pays trade_cost (commissions + slippage, example parameter);
- no leverage: purchases never exceed the available cash;
- the engine does not compute signals: it receives the TARGET weights already decided (portfolio/sizing.py);
- the engine does not read files and does not know the lock window: it uses only the data it receives.

Choices of the base system (decision D29 of the book):
- a single account with cash shared between the components (core and each sleeve);
- an open position is not resized until it exits (the weight is fixed at entry);
- after a stop there is no re-entry until the target weight of that component and ticker returns to 0;
- the account starts with no positions on the first day: decisions taken before the start of the
  simulated period are not executed (the first possible order is at the open of the second day);
- a missing target weight (NaN) counts as 0: when in doubt, stay out.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from tsystem.backtest.costs import trade_cost


@dataclass
class Component:
    """A component of the account: target weights (date × ticker) decided at the close and stop in %.

    stop_pct is None for the core, which has no stop (it is governed by the trend switch).
    """
    id: str
    weights: pd.DataFrame
    stop_pct: float | None = None


@dataclass
class BacktestResult:
    """Result of the simulation."""
    equity: pd.Series
    cash: pd.Series
    trades: pd.DataFrame
    positions: pd.DataFrame
    pnl_by_component: pd.DataFrame
    pending_orders: list[dict[str, Any]]
    initial_capital: float
    total_costs: float
    messages: list[str] = field(default_factory=list)


TRADE_COLUMNS = ["entry_date", "exit_date", "component", "ticker", "shares", "entry_price",
                 "exit_price", "costs", "exit_reason", "net_return_pct", "account_return_pct",
                 "net_profit", "notes"]


@dataclass
class _Position:
    shares: float
    price: float
    date: pd.Timestamp
    entry_cost: float
    equity_before: float
    notes: str = ""


def _calendar(prices: dict[str, pd.DataFrame], tickers: list[str], start: Any, end: Any,
              messages: list[str]) -> pd.DatetimeIndex:
    missing = [t for t in tickers if t not in prices]
    if missing:
        raise ValueError(f"Missing prices for: {', '.join(missing)}.")
    for t in tickers:
        absent = [c for c in ("open", "high", "low", "close") if c not in prices[t].columns]
        if absent:
            raise ValueError(f"{t}: the columns {', '.join(absent)} are missing.")
    dates = None
    for t in tickers:
        index = prices[t].index
        dates = index if dates is None else dates.intersection(index)
    if dates is None:
        return pd.DatetimeIndex([])
    if any(len(prices[t].index) != len(dates) for t in tickers):
        messages.append(f"Different calendars between the tickers: using the {len(dates)} common dates.")
    dates = dates.sort_values()
    if start is not None:
        dates = dates[dates >= pd.Timestamp(start)]
    if end is not None:
        dates = dates[dates <= pd.Timestamp(end)]
    return dates


def run_backtest(components: list[Component], prices: dict[str, pd.DataFrame], cfg: dict[str, Any],
                 start: Any = None, end: Any = None, cost_multiplier: float = 1.0,
                 whole_shares: bool | None = None, initial_capital: float | None = None) -> BacktestResult:
    """Runs the simulation. See the module docstring for the rules."""
    messages: list[str] = []
    ids = [c.id for c in components]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate component identifiers.")
    for c in components:
        if c.stop_pct is not None and not (isinstance(c.stop_pct, (int, float)) and c.stop_pct > 0):
            raise ValueError(f"{c.id}: stop_pct must be a positive number or None.")
    whole = cfg["settings"]["backtest"]["whole_shares"] if whole_shares is None else whole_shares
    capital = float(cfg["settings"]["account"]["starting_capital"] if initial_capital is None else initial_capital)
    if capital <= 0:
        raise ValueError("The initial capital must be positive.")
    tickers = sorted({str(t) for c in components for t in c.weights.columns})
    dates = _calendar(prices, tickers, start, end, messages)
    if len(dates) == 0:
        raise ValueError("No dates to simulate in the requested period.")
    weights = {c.id: c.weights.reindex(index=dates).fillna(0.0) for c in components}
    opens = {t: prices[t]["open"].reindex(dates) for t in tickers}
    highs = {t: prices[t]["high"].reindex(dates) for t in tickers}
    lows = {t: prices[t]["low"].reindex(dates) for t in tickers}
    closes = {t: prices[t]["close"].reindex(dates) for t in tickers}
    for t in tickers:
        for name, series in (("open", opens[t]), ("low", lows[t]), ("close", closes[t])):
            if series.isna().any() or (series <= 0).any():
                raise ValueError(f"{t}: {name} prices missing or not positive in the simulated period.")
        _ = highs[t]

    cash = capital
    positions: dict[tuple[str, str], _Position] = {}
    blocked: set[tuple[str, str]] = set()
    trades: list[dict[str, Any]] = []
    total_costs = 0.0
    prev_equity = capital
    prev_comp_value = {c.id: 0.0 for c in components}
    equity_series, cash_series, pos_rows, pnl_rows = [], [], [], []

    def close_position(key: tuple[str, str], day: pd.Timestamp, price: float, reason: str) -> None:
        nonlocal cash, total_costs
        pos = positions.pop(key)
        cost = trade_cost(pos.shares * price, cfg, cost_multiplier)
        cash += pos.shares * price - cost
        total_costs += cost
        flows[key[0]] += pos.shares * price - cost
        _record(key, pos, day, price, pos.entry_cost + cost, reason)

    def _record(key, pos, day, price, costs, reason) -> None:
        invested = pos.shares * pos.price
        profit = pos.shares * (price - pos.price) - costs
        trades.append({"entry_date": pos.date, "exit_date": day, "component": key[0],
                       "ticker": key[1], "shares": pos.shares, "entry_price": pos.price,
                       "exit_price": price, "costs": costs, "exit_reason": reason,
                       "net_return_pct": 100 * profit / invested if invested > 0 else math.nan,
                       "account_return_pct": 100 * profit / pos.equity_before,
                       "net_profit": profit, "notes": pos.notes})

    for i, day in enumerate(dates):
        flows = {c.id: 0.0 for c in components}
        if i > 0:
            yesterday = dates[i - 1]
            # a) EXECUTION AT THE OPEN: exits first, then entries
            for c in components:
                for t in c.weights.columns:
                    key = (c.id, t)
                    target = float(weights[c.id].at[yesterday, t])
                    if target <= 0:
                        blocked.discard(key)
                        if key in positions:
                            close_position(key, day, float(opens[t][day]), "signal")
            for c in components:
                for t in sorted(c.weights.columns):
                    key = (c.id, t)
                    target = float(weights[c.id].at[yesterday, t])
                    if target <= 0 or key in positions or key in blocked:
                        continue
                    price = float(opens[t][day])
                    desired = target * prev_equity / price
                    shares = math.floor(desired) if whole else desired
                    note = ""
                    per_share = price * (1 + float(cfg["settings"]["costs"]["cost_per_side_pct"]) / 100
                                         * cost_multiplier)
                    if shares * per_share > cash + 1e-9:
                        max_shares = cash / per_share
                        shares = math.floor(max_shares) if whole else max_shares
                        note = "shares reduced: insufficient cash"
                    if shares <= 0:
                        continue
                    cost = trade_cost(shares * price, cfg, cost_multiplier)
                    cash -= shares * price + cost
                    total_costs += cost
                    flows[c.id] -= shares * price + cost
                    positions[key] = _Position(shares, price, day, cost, prev_equity, note)
            # b) INTRADAY STOP (also on the entry day)
            for c in components:
                if c.stop_pct is None:
                    continue
                for t in c.weights.columns:
                    key = (c.id, t)
                    if key not in positions:
                        continue
                    level = positions[key].price * (1 - c.stop_pct / 100)
                    open_px = float(opens[t][day])
                    if positions[key].date != day and open_px <= level:
                        close_position(key, day, open_px, "stop")
                        blocked.add(key)
                    elif float(lows[t][day]) <= level:
                        close_position(key, day, level, "stop")
                        blocked.add(key)
        # c) VALUATION AT THE CLOSE
        comp_value = {c.id: 0.0 for c in components}
        pos_row = {}
        for (comp, t), pos in positions.items():
            comp_value[comp] += pos.shares * float(closes[t][day])
            pos_row[f"{comp}:{t}"] = pos.shares
        equity = cash + sum(comp_value.values())
        pnl_rows.append({cid: comp_value[cid] - prev_comp_value[cid] + flows[cid] for cid in comp_value})
        prev_comp_value = comp_value
        equity_series.append(equity)
        cash_series.append(cash)
        pos_rows.append(pos_row)
        prev_equity = equity

    last = dates[-1]
    for key, pos in list(positions.items()):
        _record(key, pos, last, float(closes[key[1]][last]), pos.entry_cost, "end of test")

    pending = []
    for c in components:
        for t in sorted(c.weights.columns):
            key = (c.id, t)
            target = float(weights[c.id].at[last, t])
            if target > 0 and key not in positions and key not in blocked:
                pending.append({"component": c.id, "ticker": t, "action": "entry", "weight": target,
                                "decided_on": last})
            elif target <= 0 and key in positions:
                pending.append({"component": c.id, "ticker": t, "action": "exit", "weight": 0.0,
                                "decided_on": last})

    return BacktestResult(
        equity=pd.Series(equity_series, index=dates, name="equity"),
        cash=pd.Series(cash_series, index=dates, name="cash"),
        trades=pd.DataFrame(trades, columns=TRADE_COLUMNS),
        positions=pd.DataFrame(pos_rows, index=dates).fillna(0.0),
        pnl_by_component=pd.DataFrame(pnl_rows, index=dates, columns=[c.id for c in components]),
        pending_orders=pending, initial_capital=capital, total_costs=total_costs, messages=messages)
