"""Archivio dei dati (prompt 5.3).

- data/processed: copia «di ricerca», pulita e congelata, con impronta SHA-256.
- data/operational: copia operativa, che il ciclo serale aggiornerà in seguito.
- load_selection: dati fino a selection_end COMPRESA, mai oltre.
- load_lock: finestra bloccata, SOLO con un gettone del registro degli accessi (prompt 12.1).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.config.config import RADICE

COLONNE = ["open", "high", "low", "close", "volume"]


class DataIntegrityError(RuntimeError):
    """I dati salvati sono stati modificati dopo il salvataggio."""


class LockNotEnabledError(RuntimeError):
    """La finestra bloccata non è ancora accessibile."""


def _sha256(percorso: Path) -> str:
    return hashlib.sha256(percorso.read_bytes()).hexdigest()


def check_standard(df: pd.DataFrame, ticker: str) -> None:
    """Verifica lo standard dei dati; solleva ValueError con un messaggio in italiano."""
    if list(df.columns) != COLONNE:
        raise ValueError(f"{ticker}: le colonne devono essere esattamente {COLONNE}.")
    if not isinstance(df.index, pd.DatetimeIndex) or df.index.tz is not None:
        raise ValueError(f"{ticker}: l'indice deve essere di date senza fuso orario.")
    if df.index.name != "date":
        raise ValueError(f"{ticker}: l'indice deve chiamarsi «date».")
    if df.empty or not df.index.is_monotonic_increasing or df.index.duplicated().any():
        raise ValueError(f"{ticker}: la serie deve essere non vuota, ordinata e senza date duplicate.")


def save_processed(df: pd.DataFrame, ticker: str, meta_extra: dict[str, Any] | None = None,
                   radice: Path | None = None) -> Path:
    """Salva la copia di ricerca e i suoi metadati (hash, righe, date, provenienza)."""
    check_standard(df, ticker)
    cartella = (radice or RADICE) / "data" / "processed"
    cartella.mkdir(parents=True, exist_ok=True)
    file_csv = cartella / f"{ticker}.csv"
    df.to_csv(file_csv, index_label="date", float_format="%.10g")
    meta = {
        "ticker": ticker,
        "sha256": _sha256(file_csv),
        "rows": int(len(df)),
        "first_date": df.index[0].date().isoformat(),
        "last_date": df.index[-1].date().isoformat(),
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    meta.update(meta_extra or {})
    (cartella / f"{ticker}.meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return file_csv


def load_processed(ticker: str, cfg: dict[str, Any] | None = None, verify_hash: bool = True,
                   radice: Path | None = None) -> pd.DataFrame:
    """Legge la copia di ricerca; se richiesto, verifica che non sia stata alterata."""
    cartella = (radice or RADICE) / "data" / "processed"
    file_csv = cartella / f"{ticker}.csv"
    file_meta = cartella / f"{ticker}.meta.json"
    if not file_csv.exists() or not file_meta.exists():
        raise FileNotFoundError(f"Dati di {ticker} non trovati in data/processed: esegui scripts/prepare_data.py.")
    if verify_hash:
        atteso = json.loads(file_meta.read_text(encoding="utf-8")).get("sha256")
        if atteso != _sha256(file_csv):
            raise DataIntegrityError(f"{ticker}: i dati sono stati alterati: ripeti la preparazione dei dati.")
    df = pd.read_csv(file_csv, index_col="date", parse_dates=True)
    df.index = df.index.astype("datetime64[ns]")
    return df[COLONNE].astype(float)


def _date_finestra(cfg: dict[str, Any]) -> tuple[date, date, date]:
    finestre = cfg["settings"]["windows"]
    inizio = date.fromisoformat(str(finestre["selection_start"]))
    fine = date.fromisoformat(str(finestre["selection_end"]))
    riscaldamento = inizio - timedelta(days=int(cfg["settings"]["data"]["warmup_days"]))
    return riscaldamento, inizio, fine


def load_selection(ticker: str, cfg: dict[str, Any], radice: Path | None = None) -> pd.DataFrame:
    """Dati da (selection_start - warmup_days) a selection_end COMPRESA. Mai oltre."""
    riscaldamento, _, fine = _date_finestra(cfg)
    df = load_processed(ticker, cfg, radice=radice)
    maschera = (df.index >= pd.Timestamp(riscaldamento)) & (df.index <= pd.Timestamp(fine))
    return df.loc[maschera].copy()


def in_selection_mask(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.Series:
    """Vero per le righe che appartengono davvero alla finestra di selezione (non al riscaldamento)."""
    _, inizio, fine = _date_finestra(cfg)
    return pd.Series((df.index >= pd.Timestamp(inizio)) & (df.index <= pd.Timestamp(fine)), index=df.index)


def in_lock_mask(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.Series:
    """Vero per le righe dalla data windows.lock_start in poi (le precedenti sono riscaldamento)."""
    inizio = pd.Timestamp(str(cfg["settings"]["windows"]["lock_start"]))
    return pd.Series(df.index >= inizio, index=df.index)


def load_lock(ticker: str, cfg: dict[str, Any], token: str | None = None,
              radice: Path | None = None) -> pd.DataFrame:
    """Finestra bloccata: dati da (lock_start − warmup_days) alla fine dei dati disponibili.

    Funziona SOLO con un gettone valido e non consumato del registro degli accessi
    (data/lock_ledger.request_read), una volta per ticker. Usa in_lock_mask per sapere quali
    righe sono davvero nella finestra. Ogni lettura viene registrata e contata.
    """
    from tsystem.data.lock_ledger import LockLedgerError, authorize_ticker
    if not token:
        raise LockNotEnabledError(
            "La finestra bloccata si legge solo con un gettone: scrivi prima scopo e criterio in un file, poi "
            "chiedi il gettone con lock_ledger.request_read (una sola lettura per decisione).")
    try:
        authorize_ticker(cfg, token, ticker, radice)
    except LockLedgerError as exc:
        raise LockNotEnabledError(str(exc)) from exc
    inizio = date.fromisoformat(str(cfg["settings"]["windows"]["lock_start"]))
    riscaldamento = inizio - timedelta(days=int(cfg["settings"]["data"]["warmup_days"]))
    df = load_processed(ticker, cfg, radice=radice)
    return df.loc[df.index >= pd.Timestamp(riscaldamento)].copy()


def freeze_to_operational(ticker: str, radice: Path | None = None) -> Path:
    """Copia la serie di ricerca nella copia operativa, registrando data e ora."""
    base = radice or RADICE
    sorgente = base / "data" / "processed" / f"{ticker}.csv"
    if not sorgente.exists():
        raise FileNotFoundError(f"Dati di ricerca di {ticker} non trovati: esegui scripts/prepare_data.py.")
    cartella = base / "data" / "operational"
    cartella.mkdir(parents=True, exist_ok=True)
    destinazione = cartella / f"{ticker}.csv"
    shutil.copyfile(sorgente, destinazione)
    meta = {"ticker": ticker, "copied_from": "data/processed",
            "copied_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sha256": _sha256(destinazione)}
    (cartella / f"{ticker}.meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return destinazione
