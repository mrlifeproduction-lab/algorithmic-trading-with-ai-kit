"""Data store (prompt 5.3).

- data/processed: «research» copy, clean and frozen, with SHA-256 fingerprint.
- data/operational: operational copy, which the evening cycle will update later.
- load_selection: data up to selection_end INCLUDED, never beyond.
- load_lock: lock window, ONLY with a token of the access ledger (prompt 12.1).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.config.config import ROOT

COLUMNS = ["open", "high", "low", "close", "volume"]


class DataIntegrityError(RuntimeError):
    """The saved data was modified after it was saved."""


class LockNotEnabledError(RuntimeError):
    """The lock window is not accessible yet."""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_standard(df: pd.DataFrame, ticker: str) -> None:
    """Checks the data standard; raises ValueError with a clear message."""
    if list(df.columns) != COLUMNS:
        raise ValueError(f"{ticker}: the columns must be exactly {COLUMNS}.")
    if not isinstance(df.index, pd.DatetimeIndex) or df.index.tz is not None:
        raise ValueError(f"{ticker}: the index must be of dates without time zone.")
    if df.index.name != "date":
        raise ValueError(f"{ticker}: the index must be called «date».")
    if df.empty or not df.index.is_monotonic_increasing or df.index.duplicated().any():
        raise ValueError(f"{ticker}: the series must be non-empty, sorted and without duplicate dates.")


def save_processed(df: pd.DataFrame, ticker: str, meta_extra: dict[str, Any] | None = None,
                   root: Path | None = None) -> Path:
    """Saves the research copy and its metadata (hash, rows, dates, origin)."""
    check_standard(df, ticker)
    folder = (root or ROOT) / "data" / "processed"
    folder.mkdir(parents=True, exist_ok=True)
    csv_file = folder / f"{ticker}.csv"
    df.to_csv(csv_file, index_label="date", float_format="%.10g")
    meta = {
        "ticker": ticker,
        "sha256": _sha256(csv_file),
        "rows": int(len(df)),
        "first_date": df.index[0].date().isoformat(),
        "last_date": df.index[-1].date().isoformat(),
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    meta.update(meta_extra or {})
    (folder / f"{ticker}.meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return csv_file


def load_processed(ticker: str, cfg: dict[str, Any] | None = None, verify_hash: bool = True,
                   root: Path | None = None) -> pd.DataFrame:
    """Reads the research copy; if requested, checks that it has not been altered."""
    folder = (root or ROOT) / "data" / "processed"
    csv_file = folder / f"{ticker}.csv"
    meta_file = folder / f"{ticker}.meta.json"
    if not csv_file.exists() or not meta_file.exists():
        raise FileNotFoundError(f"Data of {ticker} not found in data/processed: run scripts/prepare_data.py.")
    if verify_hash:
        expected = json.loads(meta_file.read_text(encoding="utf-8")).get("sha256")
        if expected != _sha256(csv_file):
            raise DataIntegrityError(f"{ticker}: the data has been altered: repeat the data preparation.")
    df = pd.read_csv(csv_file, index_col="date", parse_dates=True)
    df.index = df.index.astype("datetime64[ns]")
    return df[COLUMNS].astype(float)


def _window_dates(cfg: dict[str, Any]) -> tuple[date, date, date]:
    windows = cfg["settings"]["windows"]
    start = date.fromisoformat(str(windows["selection_start"]))
    end = date.fromisoformat(str(windows["selection_end"]))
    warmup = start - timedelta(days=int(cfg["settings"]["data"]["warmup_days"]))
    return warmup, start, end


def load_selection(ticker: str, cfg: dict[str, Any], root: Path | None = None) -> pd.DataFrame:
    """Data from (selection_start - warmup_days) to selection_end INCLUDED. Never beyond."""
    warmup, _, end = _window_dates(cfg)
    df = load_processed(ticker, cfg, root=root)
    mask = (df.index >= pd.Timestamp(warmup)) & (df.index <= pd.Timestamp(end))
    return df.loc[mask].copy()


def in_selection_mask(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.Series:
    """True for the rows that really belong to the selection window (not to the warm-up)."""
    _, start, end = _window_dates(cfg)
    return pd.Series((df.index >= pd.Timestamp(start)) & (df.index <= pd.Timestamp(end)), index=df.index)


def in_lock_mask(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.Series:
    """True for the rows from windows.lock_start onward (the earlier ones are warm-up)."""
    start = pd.Timestamp(str(cfg["settings"]["windows"]["lock_start"]))
    return pd.Series(df.index >= start, index=df.index)


def load_lock(ticker: str, cfg: dict[str, Any], token: str | None = None,
              root: Path | None = None) -> pd.DataFrame:
    """Lock window: data from (lock_start − warmup_days) to the end of the available data.

    It works ONLY with a valid, unused token of the access ledger
    (data/lock_ledger.request_read), once per ticker. Use in_lock_mask to know which
    rows are really in the window. Every read is recorded and counted.
    """
    from tsystem.data.lock_ledger import LockLedgerError, authorize_ticker
    if not token:
        raise LockNotEnabledError(
            "The lock window can only be read with a token: first write purpose and criterion in a file, then "
            "ask for the token with lock_ledger.request_read (one read per decision).")
    try:
        authorize_ticker(cfg, token, ticker, root)
    except LockLedgerError as exc:
        raise LockNotEnabledError(str(exc)) from exc
    start = date.fromisoformat(str(cfg["settings"]["windows"]["lock_start"]))
    warmup = start - timedelta(days=int(cfg["settings"]["data"]["warmup_days"]))
    df = load_processed(ticker, cfg, root=root)
    return df.loc[df.index >= pd.Timestamp(warmup)].copy()


def freeze_to_operational(ticker: str, root: Path | None = None) -> Path:
    """Copies the research series into the operational copy, recording date and time."""
    base = root or ROOT
    source = base / "data" / "processed" / f"{ticker}.csv"
    if not source.exists():
        raise FileNotFoundError(f"Research data of {ticker} not found: run scripts/prepare_data.py.")
    folder = base / "data" / "operational"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{ticker}.csv"
    shutil.copyfile(source, target)
    meta = {"ticker": ticker, "copied_from": "data/processed",
            "copied_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sha256": _sha256(target)}
    (folder / f"{ticker}.meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return target
