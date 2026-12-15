"""Operational data (prompt 15.1): the copies used every day by the evening cycle.

The research copies in data/processed/ are NEVER touched. The operational copies in data/operational/ start
as a frozen copy of the research ones (store.freeze_to_operational) and are extended every day with the missing
bars, cleaned (cleaning.clean_history) and checked (validation.validate_history).

update_operational returns the data up to the last closed session. If after the configured attempts a ticker
still does not end on that session, or the check finds a BLOCK, it raises DataNotFresh with the list of tickers:
when in doubt, no orders.
"""
from __future__ import annotations

import hashlib
import json
import time as time_module
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.data.cleaning import clean_history
from tsystem.data.providers import DataError, DataProvider
from tsystem.data.store import COLUMNS, freeze_to_operational
from tsystem.data.validation import validate_history
from tsystem.execution.dry_run import load_operational
from tsystem.execution.pipeline import DataNotFresh
from tsystem.portfolio.allocation import needed_tickers


def save_operational(df: pd.DataFrame, ticker: str, root: Path, copied_from: str = "data/operational") -> Path:
    """Writes the operational copy and its metadata (hash of the file, rows, dates)."""
    folder = root / "data" / "operational"
    folder.mkdir(parents=True, exist_ok=True)
    csv_file = folder / f"{ticker}.csv"
    df[COLUMNS].to_csv(csv_file, index_label="date", float_format="%.10g")
    meta = {"ticker": ticker, "copied_from": copied_from,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sha256": hashlib.sha256(csv_file.read_bytes()).hexdigest(),
            "rows": int(len(df)), "last_date": df.index[-1].date().isoformat()}
    (folder / f"{ticker}.meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return csv_file


def _extend(ticker: str, df: pd.DataFrame, provider: DataProvider, as_of: date,
            cfg: dict[str, Any]) -> tuple[pd.DataFrame, str | None]:
    """One attempt: downloads the missing bars up to as_of. Returns (table, problem or None)."""
    last = df.index[-1].date()
    if last >= as_of:
        return df, None
    try:
        raw = provider.get_history(ticker, last + timedelta(days=1), as_of)
    except DataError as exc:
        return df, f"{ticker}: download failed ({exc})"
    try:
        new, _ = clean_history(raw, ticker)
    except Exception as exc:  # noqa: BLE001 - the cleaning reports its own clear messages
        return df, f"{ticker}: the downloaded bars cannot be cleaned ({exc})"
    new = new[(new.index > df.index[-1]) & (new.index <= pd.Timestamp(as_of))]
    if new.empty:
        return df, f"{ticker}: no new bar available yet (last date {last})"
    combined = pd.concat([df, new[COLUMNS]])
    blocks = [f for f in validate_history(combined, ticker, cfg, today=as_of) if f.level == "BLOCK"]
    if blocks:
        return df, f"{ticker}: data check BLOCK ({'; '.join(f.code for f in blocks)})"
    if combined.index[-1].date() < as_of:
        return combined, f"{ticker}: last bar {combined.index[-1].date()} instead of {as_of} (not available yet)"
    return combined, None


def update_operational(cfg: dict[str, Any], provider: DataProvider, as_of: date, root: Path,
                       sleep: Callable[[float], None] = time_module.sleep) -> dict[str, pd.DataFrame]:
    """Updates data/operational up to the session as_of and returns {ticker: table}.

    Missing first copies are made from data/processed (FileNotFoundError with a clear message if absent).
    Raises DataNotFresh if, after execution.data_freshness_retries attempts, a ticker does not end on as_of.
    """
    ex = cfg["settings"]["execution"]
    attempts, pause = int(ex["data_freshness_retries"]), float(ex["data_freshness_pause_seconds"])
    data: dict[str, pd.DataFrame] = {}
    for ticker in needed_tickers(cfg):
        if not (root / "data" / "operational" / f"{ticker}.csv").exists():
            freeze_to_operational(ticker, root)
        df = load_operational(ticker, root)
        problem: str | None = None
        for attempt in range(1, attempts + 1):
            df, problem = _extend(ticker, df, provider, as_of, cfg)
            if problem is None:
                break
            if attempt < attempts:
                sleep(pause)
        if problem is not None:
            raise DataNotFresh(f"Operational data not updated: {problem}. No orders are built.")
        save_operational(df, ticker, root)
        data[ticker] = df.loc[:pd.Timestamp(as_of)]
    return data
