"""Quality check of daily data (prompt 5.2).

Levels: BLOCK (ticker not usable), WARNING (to be looked at), INFO.
The thresholds come from settings.yaml, section data_quality.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

import pandas as pd

COLUMNS = ["open", "high", "low", "close", "volume"]
# Typical moves of an unadjusted split (in %): 2:1, 3:1, 1:2, 1:3.
SPLIT_MOVES = [-50.0, -66.67, 100.0, 200.0]
SPLIT_TOLERANCE = 5.0


@dataclass
class Finding:
    """One finding of the quality check."""

    level: str
    code: str
    ticker: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def validate_history(df: pd.DataFrame, ticker: str, cfg: dict[str, Any], today: date | None = None) -> list[Finding]:
    """Checks a clean series and returns the list of findings."""
    q = cfg["settings"]["data_quality"]
    today = today or date.today()
    out: list[Finding] = []

    def add(level: str, code: str, detail: str) -> None:
        out.append(Finding(level, code, ticker, detail))

    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        add("BLOCK", "missing_columns", f"Missing columns: {', '.join(missing)}.")
        return out
    if df.empty:
        add("BLOCK", "empty_series", "The series has no rows.")
        return out

    add("INFO", "rows", f"{len(df)} bars from {df.index[0].date()} to {df.index[-1].date()}.")
    nan = int(df[COLUMNS].isna().sum().sum())
    add("INFO", "missing", f"Remaining missing values: {nan}.")

    if df.index.duplicated().any():
        add("BLOCK", "duplicate_dates", "There are duplicate dates after cleaning.")
    if not df.index.is_monotonic_increasing:
        add("BLOCK", "unsorted_dates", "The dates are not in increasing order.")

    prices = df[["open", "high", "low", "close"]]
    non_positive = (prices <= 0).any(axis=1)
    if non_positive.any():
        add("BLOCK", "non_positive_prices", f"{int(non_positive.sum())} bars with zero or negative prices "
            f"(first: {non_positive[non_positive].index[0].date()}).")
    hl = df["high"] < df["low"]
    if hl.any():
        add("BLOCK", "high_below_low", f"{int(hl.sum())} bars with the high below the low "
            f"(first: {hl[hl].index[0].date()}).")
    # small tolerance for the rounding of adjusted prices
    tol = 1e-6 * df["close"].abs()
    outside = ((df["open"] < df["low"] - tol) | (df["open"] > df["high"] + tol)
               | (df["close"] < df["low"] - tol) | (df["close"] > df["high"] + tol))
    if outside.any():
        add("BLOCK", "out_of_range", f"{int(outside.sum())} bars with open or close outside [low, high] "
            f"(first: {outside[outside].index[0].date()}).")

    gaps = df.index.to_series().diff().dt.days
    large = gaps[gaps > q["max_gap_calendar_days"]]
    for d, days in large.items():
        add("WARNING", "calendar_gap", f"{int(days)} calendar days without bars before {d.date()}.")

    moves = df["close"].pct_change() * 100
    strong = moves[moves.abs() > q["max_daily_move_pct"]]
    for d, v in strong.items():
        text = f"Move of {v:+.1f}% on {d.date()}."
        if any(abs(v - s) <= SPLIT_TOLERANCE for s in SPLIT_MOVES):
            text += " Possible unadjusted split or real event: check it."
        add("WARNING", "strong_move", text)

    zero = float((df["volume"] == 0).mean() * 100)
    if zero > q["max_zero_volume_pct"]:
        add("WARNING", "zero_volume", f"{zero:.1f}% of days have zero volume.")
    if len(df) < q["min_rows"]:
        add("WARNING", "short_history", f"Only {len(df)} bars (recommended minimum {q['min_rows']}).")
    age = (today - df.index[-1].date()).days
    if age > q["max_staleness_days"]:
        add("WARNING", "stale_data", f"The last bar is {age} calendar days old.")
    return out


def count_levels(findings: list[Finding]) -> dict[str, int]:
    """Counts the findings by level."""
    counts = {"INFO": 0, "WARNING": 0, "BLOCK": 0}
    for s in findings:
        counts[s.level] += 1
    return counts
