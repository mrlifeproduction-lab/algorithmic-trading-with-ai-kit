"""Cleaning of daily data (prompt 5.2).

Principle: data is never «fixed» silently. Every intervention goes into the log.
Gaps are not filled, outliers are not corrected, volumes are not touched.
"""
from __future__ import annotations

import pandas as pd

COLUMNS = ["open", "high", "low", "close", "volume"]
PRICES = ["open", "high", "low", "close"]


def clean_history(df_raw: pd.DataFrame, ticker: str) -> tuple[pd.DataFrame, list[str]]:
    """Returns (clean table, log of the interventions)."""
    log: list[str] = []
    df = df_raw.copy()

    renamed = {c: str(c).strip().lower() for c in df.columns}
    if any(k != v for k, v in renamed.items()):
        log.append("columns renamed to lower case")
    df = df.rename(columns=renamed)
    present = [c for c in COLUMNS if c in df.columns]
    df = df[present]

    index = pd.to_datetime(df.index)
    if index.tz is not None:
        index = index.tz_localize(None)
        log.append("time zone removed from the dates")
    df.index = index.normalize().astype("datetime64[ns]")
    df.index.name = "date"

    for col in present:
        before = df[col].isna().sum()
        df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
        new_nan = int(df[col].isna().sum() - before)
        if new_nan:
            log.append(f"{new_nan} non-numeric values in «{col}» set to missing")

    if not df.index.is_monotonic_increasing:
        df = df.sort_index(kind="stable")
        log.append("rows sorted by date")

    doubles = df.index[df.index.duplicated(keep="last")]
    if len(doubles):
        dates = ", ".join(sorted({d.date().isoformat() for d in doubles}))
        df = df[~df.index.duplicated(keep="last")]
        log.append(f"{len(doubles)} duplicate rows removed (last one kept): {dates}")

    prices = [c for c in PRICES if c in df.columns]
    if prices:
        empty = df[prices].isna().all(axis=1)
        if empty.any():
            log.append(f"{int(empty.sum())} rows without any price removed")
            df = df[~empty]
    return df, log


def read_raw(path) -> pd.DataFrame:
    """Reads a CSV of data/raw as it is (first column = dates), without cleaning it."""
    from pathlib import Path

    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Raw data file not found: {path}")
    return pd.read_csv(path, index_col=0, parse_dates=True)
