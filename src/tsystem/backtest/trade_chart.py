"""Price chart of a backtest with the entries (green arrows up) and the exits (red arrows down).

It is a plain HTML page with SVG drawings and NO script: the reports of the interface are served with a policy
that blocks scripts, and a page without script also works when opened by double click. The buttons «Daily /
Weekly / Monthly» and the choice of the ticker are CSS-only (radio buttons). Weekly and monthly bars are built
from the daily bars (open = first, high = highest, low = lowest, close = last, volume = sum): no other data.
Passing the mouse over an arrow shows date, price and result of the trade (native tooltip of the browser).
The chart only DRAWS what the backtest did: it never recomputes a signal.
"""
from __future__ import annotations

import html
import math
from typing import Any

import pandas as pd

WIDTH, PRICE_H, VOLUME_H, LEFT, RIGHT, TOP, GAP = 1000, 340, 80, 62, 14, 14, 10
GREEN, RED, NAVY, GREY = "#2e9d5b", "#d64545", "#1f3a5f", "#6b7280"
TIMEFRAMES = (("d", "Daily", None), ("w", "Weekly", "W-FRI"), ("m", "Monthly", "ME"))


class ChartError(ValueError):
    """The chart cannot be drawn (no prices, no trades table)."""


def resample_bars(df: pd.DataFrame, rule: str | None) -> pd.DataFrame:
    """Daily bars → weekly / monthly bars (rule None = unchanged). Only existing days are used."""
    if rule is None:
        return df
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df.resample(rule).agg(agg).dropna(subset=["close"])


def _bucket_index(bars: pd.DataFrame, day: pd.Timestamp) -> int | None:
    """Position of the bar that contains the day (the first bar whose index is >= day, for the resampled ones)."""
    pos = int(bars.index.searchsorted(day, side="left"))
    return pos if pos < len(bars) else len(bars) - 1


def _nice_ticks(low: float, high: float, count: int = 5) -> list[float]:
    span = high - low
    if span <= 0:
        return [low]
    raw = span / count
    magnitude = 10 ** math.floor(math.log10(raw))
    step = min((m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw), default=raw)
    first = math.ceil(low / step) * step
    ticks, v = [], first
    while v <= high + 1e-9:
        ticks.append(round(v, 6))
        v += step
    return ticks


def _fmt_price(v: float) -> str:
    return f"{v:,.2f}"


def _svg(bars: pd.DataFrame, trades: pd.DataFrame, ticker: str, label: str) -> str:
    n = len(bars)
    close = bars["close"].astype(float)
    shown = trades[(trades["entry_date"] <= bars.index[-1] + pd.Timedelta(days=31)) & (trades["exit_date"] >= bars.index[0])]
    prices = list(close.values) + list(shown["entry_price"].astype(float)) + list(shown["exit_price"].astype(float))
    low, high = min(prices), max(prices)
    pad = (high - low) * 0.06 or 1.0
    low, high = low - pad, high + pad
    plot_w = WIDTH - LEFT - RIGHT
    total_h = TOP + PRICE_H + GAP + VOLUME_H + 26

    def x(i: int) -> float:
        return LEFT + (plot_w * i / (n - 1) if n > 1 else plot_w / 2)

    def y(v: float) -> float:
        return TOP + PRICE_H * (1 - (v - low) / (high - low))

    out = [f'<svg viewBox="0 0 {WIDTH} {total_h}" width="100%" role="img" '
           f'aria-label="{html.escape(ticker)} {html.escape(label)} price with entries and exits" '
           'xmlns="http://www.w3.org/2000/svg" font-family="Arial, Helvetica, sans-serif" font-size="11">']
    for t in _nice_ticks(low, high):
        out.append(f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="#e3e8ee"/>'
                   f'<text x="{LEFT - 6}" y="{y(t) + 4:.1f}" text-anchor="end" fill="{GREY}">{_fmt_price(t)}</text>')
    last_year = None
    for i, d in enumerate(bars.index):
        if d.year != last_year:
            last_year = d.year
            out.append(f'<line x1="{x(i):.1f}" x2="{x(i):.1f}" y1="{TOP}" y2="{TOP + PRICE_H + GAP + VOLUME_H}" stroke="#eef1f5"/>'
                       f'<text x="{x(i) + 3:.1f}" y="{TOP + PRICE_H + GAP + VOLUME_H + 16}" fill="{GREY}">{d.year}</text>')
    points = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(close.values))
    out.append(f'<polyline points="{points}" fill="none" stroke="{NAVY}" stroke-width="1.3" stroke-linejoin="round"/>')
    # volume
    volume = bars["volume"].astype(float)
    vmax = float(volume.max()) or 1.0
    base = TOP + PRICE_H + GAP + VOLUME_H
    bar_w = max(0.6, min(6.0, plot_w / max(n, 1) * 0.8))
    for i, v in enumerate(volume.values):
        h = VOLUME_H * v / vmax
        out.append(f'<rect x="{x(i) - bar_w / 2:.1f}" y="{base - h:.1f}" width="{bar_w:.1f}" height="{h:.1f}" fill="#b9c7d6"/>')
    out.append(f'<text x="{LEFT - 6}" y="{TOP + PRICE_H + GAP + 10}" text-anchor="end" fill="{GREY}">Vol.</text>')
    # entries and exits
    for _, t in shown.iterrows():
        profit = float(t["net_return_pct"])
        result = "n/a" if math.isnan(profit) else f"{profit:+.2f}%"
        entry_i, exit_i = _bucket_index(bars, t["entry_date"]), _bucket_index(bars, t["exit_date"])
        ex, ey = x(entry_i), y(float(t["entry_price"]))
        out.append(f'<g><title>BUY {html.escape(ticker)} on {t["entry_date"].date()} at {_fmt_price(float(t["entry_price"]))}'
                   f' — trade result {result}</title>'
                   f'<path d="M{ex:.1f},{ey + 3:.1f} l-7,12 h14 z" fill="{GREEN}" stroke="#fff" stroke-width="1"/></g>')
        sx, sy = x(exit_i), y(float(t["exit_price"]))
        reason = html.escape(str(t.get("exit_reason", "")))
        out.append(f'<g><title>SELL {html.escape(ticker)} on {t["exit_date"].date()} at {_fmt_price(float(t["exit_price"]))}'
                   f' — {reason} — trade result {result}</title>'
                   f'<path d="M{sx:.1f},{sy - 3:.1f} l-7,-12 h14 z" fill="{RED}" stroke="#fff" stroke-width="1"/></g>')
    out.append("</svg>")
    return "".join(out)


STYLE = f"""
body {{ font-family: Arial, Helvetica, sans-serif; color: #1f2933; max-width: 1100px; margin: 24px auto; padding: 0 16px; }}
h1 {{ color: {NAVY}; margin-bottom: 4px; }} .sub {{ color: {GREY}; margin-top: 0; }}
.bar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 14px 0 6px; }}
.bar .grp {{ display: flex; gap: 4px; margin-right: 16px; }} .bar .name {{ color: {GREY}; margin-right: 6px; }}
input.r {{ position: absolute; opacity: 0; pointer-events: none; }}
label.b {{ border: 1px solid #c5d0dc; border-radius: 6px; padding: 5px 12px; cursor: pointer; background: #f6f8fb; }}
.pane {{ display: none; }}
.legend {{ margin: 8px 0 14px; color: #374151; }} .up {{ color: {GREEN}; font-weight: bold; }} .down {{ color: {RED}; font-weight: bold; }}
.note {{ background: #fff4e5; border-left: 4px solid #e0a030; padding: 8px 12px; margin-top: 14px; }}
table {{ border-collapse: collapse; margin-top: 8px; }} td, th {{ border: 1px solid #d5dde6; padding: 3px 8px; text-align: right; }}
"""


def build_trade_chart(title: str, bars_by_ticker: dict[str, pd.DataFrame], trades: pd.DataFrame,
                      note: str = "") -> str:
    """The whole page. `bars_by_ticker`: daily bars (open, high, low, close, volume) indexed by date.
    `trades`: the table of the backtest (entry_date, exit_date, ticker, entry_price, exit_price, ...)."""
    if not bars_by_ticker:
        raise ChartError("No prices to draw.")
    for t, df in bars_by_ticker.items():
        missing = {"open", "high", "low", "close", "volume"} - set(df.columns)
        if missing or df.empty:
            raise ChartError(f"The prices of {t} are empty or lack the columns {sorted(missing)}.")
    trades = trades.copy()
    for col in ("entry_date", "exit_date"):
        trades[col] = pd.to_datetime(trades[col])
    tickers = list(bars_by_ticker)
    css, controls, panes = [], [], []
    for k, t in enumerate(tickers):
        controls.append((f't{k}', t))
        css.append(f"#t{k}:checked ~ .bar label[for=t{k}]{{background:{NAVY};color:#fff;border-color:{NAVY}}}")
    for code, name, _ in TIMEFRAMES:
        css.append(f"#f{code}:checked ~ .bar label[for=f{code}]{{background:{NAVY};color:#fff;border-color:{NAVY}}}")
    # a pane is visible only when its ticker AND its timeframe are selected
    css_visible = " ".join(f"#t{k}:checked ~ #f{c}:checked ~ .panes .tk{k}.tf{c}{{display:block}}"
                           for k in range(len(tickers)) for c, _, _ in TIMEFRAMES)
    css_base = ".panes .pane{display:none}"
    inputs = "".join(f'<input class="r" type="radio" name="tk" id="t{k}"{" checked" if k == 0 else ""}>' for k in range(len(tickers)))
    inputs += "".join(f'<input class="r" type="radio" name="tf" id="f{c}"{" checked" if c == "d" else ""}>' for c, _, _ in TIMEFRAMES)
    bar = ('<div class="bar"><span class="name">Ticker</span><span class="grp">'
           + "".join(f'<label class="b" for="t{k}">{html.escape(t)}</label>' for k, t in enumerate(tickers))
           + '</span><span class="name">Timeframe</span><span class="grp">'
           + "".join(f'<label class="b" for="f{c}">{name}</label>' for c, name, _ in TIMEFRAMES) + "</span></div>")
    for k, t in enumerate(tickers):
        mine = trades[trades["ticker"] == t]
        for code, name, rule in TIMEFRAMES:
            bars = resample_bars(bars_by_ticker[t].sort_index(), rule)
            panes.append(f'<div class="pane tk{k} tf{code}">{_svg(bars, mine, t, name)}</div>')
    summary = []
    for t in tickers:
        mine = trades[trades["ticker"] == t]
        wins = int((mine["net_return_pct"] > 0).sum())
        summary.append(f"<tr><th>{html.escape(t)}</th><td>{len(mine)}</td><td>{wins}</td></tr>")
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f"<style>{STYLE}{css_base} {' '.join(css)} {css_visible}</style></head><body>"
            f'<h1>{html.escape(title)}</h1><p class="sub">Entries and exits of the backtest, drawn on the price.</p>'
            f'{inputs}{bar}'
            '<p class="legend"><span class="up">▲ green arrow up</span> = buy (entry, executed at the open) &nbsp; '
            '<span class="down">▼ red arrow down</span> = sell (exit). Pass the mouse over an arrow for date, price and result. '
            'Grey bars at the bottom = traded volume.</p>'
            f'<div class="panes">{"".join(panes)}</div>'
            '<table><tr><th>Ticker</th><th>Trades</th><th>Winning</th></tr>' + "".join(summary) + "</table>"
            f'<p class="note">This is the past, on the selection window, costs included in the backtest. It is not a validation '
            f"and promises nothing about the future. {html.escape(note)}</p></body></html>")
