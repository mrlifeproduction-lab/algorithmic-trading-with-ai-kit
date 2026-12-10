"""Registro dei tentativi (prompt 12.1): docs/experiments.csv.

Più tentativi si fanno, più è facile trovare per caso un risultato che sembra buono (data snooping,
cioè «frugare nei dati finché qualcosa sembra funzionare»). L'unica difesa pratica è CONTARE:
ogni backtest, vicino, imbuto o lettura è una riga, e ogni report di validazione riporta il numero
di tentativi.
"""
from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.config.config import RADICE, fingerprint

INTESTAZIONE = ["id", "data", "idea", "finestra", "parametri", "impronta", "esito", "note"]


def _percorso(radice: Path | None) -> Path:
    return (radice or RADICE) / "docs" / "experiments.csv"


def _righe(radice: Path | None) -> list[list[str]]:
    p = _percorso(radice)
    if not p.exists():
        return []
    with p.open(encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def _assicura_intestazione(radice: Path | None) -> None:
    """Crea il file o, se ha l'intestazione a sei colonne del prompt 4.1, la estende con id e impronta."""
    p = _percorso(radice)
    righe = _righe(radice)
    if not righe:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerow(INTESTAZIONE)
        return
    testa = righe[0]
    if testa == INTESTAZIONE:
        return
    nuove = [INTESTAZIONE]
    for i, riga in enumerate(righe[1:], start=1):
        valori = dict(zip(testa, riga))
        nuove.append([valori.get("id", str(i)), *(valori.get(c, "") for c in INTESTAZIONE[1:])])
    with p.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(nuove)


def log_experiment(cfg: dict[str, Any], idea: str, window: str, params_text: str, outcome: str,
                   notes: str = "", radice: Path | None = None) -> int:
    """Aggiunge una riga e restituisce il suo identificativo progressivo."""
    if not idea or not idea.strip():
        raise ValueError("L'idea del tentativo non può essere vuota.")
    _assicura_intestazione(radice)
    nuovo_id = len(_righe(radice))   # la prima riga è l'intestazione
    try:
        impronta = fingerprint(cfg, radice or RADICE)
    except (OSError, ValueError):
        impronta = "non disponibile"
    with _percorso(radice).open("a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow([nuovo_id, datetime.now().isoformat(timespec="seconds"), idea, window,
                                params_text, impronta, outcome, notes])
    return nuovo_id


def _tabella(radice: Path | None) -> pd.DataFrame:
    righe = _righe(radice)
    if len(righe) <= 1:
        return pd.DataFrame(columns=INTESTAZIONE)
    testa = righe[0]
    return pd.DataFrame([dict(zip(testa, r)) for r in righe[1:]]).reindex(columns=INTESTAZIONE).fillna("")


def experiments_summary(cfg: dict[str, Any], by: str = "idea", radice: Path | None = None) -> pd.DataFrame:
    """Numero di tentativi per idea (by="idea") o per idea e famiglia di parametri (by="parametri")."""
    t = _tabella(radice)
    if t.empty:
        return pd.DataFrame(columns=["idea", "tentativi"])
    chiavi = ["idea"] if by == "idea" else ["idea", "parametri"]
    return t.groupby(chiavi).size().rename("tentativi").reset_index().sort_values("tentativi", ascending=False)


def trials_for(cfg: dict[str, Any], strategy_id: str, radice: Path | None = None) -> int:
    """Tentativi legati a una strategia: la sua idea e le varianti («id@TICKER», «id:imbuto», vicini…)."""
    t = _tabella(radice)
    if t.empty:
        return 0
    schema = re.compile(rf"(?<![\w]){re.escape(strategy_id)}(?![\w])")
    return int(t["idea"].map(lambda x: bool(schema.search(str(x)))).sum())
