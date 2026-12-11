"""Trial log (prompt 12.1): docs/experiments.csv.

The more trials you run, the easier it is to find by chance a result that looks good (data snooping,
that is «digging through the data until something seems to work»). The only practical defence is to
COUNT: every backtest, neighbor, funnel or read is a row, and every validation report shows the
number of trials.
"""
from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.config.config import ROOT, fingerprint

HEADER = ["id", "date", "idea", "window", "parameters", "fingerprint", "outcome", "notes"]


def _path(root: Path | None) -> Path:
    return (root or ROOT) / "docs" / "experiments.csv"


def _rows(root: Path | None) -> list[list[str]]:
    p = _path(root)
    if not p.exists():
        return []
    with p.open(encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def _ensure_header(root: Path | None) -> None:
    """Creates the file or, if it has the six-column header of prompt 4.1, extends it with id and fingerprint."""
    p = _path(root)
    rows = _rows(root)
    if not rows:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerow(HEADER)
        return
    head = rows[0]
    if head == HEADER:
        return
    new_rows = [HEADER]
    for i, row in enumerate(rows[1:], start=1):
        values = dict(zip(head, row))
        new_rows.append([values.get("id", str(i)), *(values.get(c, "") for c in HEADER[1:])])
    with p.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(new_rows)


def log_experiment(cfg: dict[str, Any], idea: str, window: str, params_text: str, outcome: str,
                   notes: str = "", root: Path | None = None) -> int:
    """Appends a row and returns its progressive identifier."""
    if not idea or not idea.strip():
        raise ValueError("The idea of the trial cannot be empty.")
    _ensure_header(root)
    new_id = len(_rows(root))   # the first row is the header
    try:
        fp = fingerprint(cfg, root or ROOT)
    except (OSError, ValueError):
        fp = "not available"
    with _path(root).open("a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow([new_id, datetime.now().isoformat(timespec="seconds"), idea, window,
                                params_text, fp, outcome, notes])
    return new_id


def _table(root: Path | None) -> pd.DataFrame:
    rows = _rows(root)
    if len(rows) <= 1:
        return pd.DataFrame(columns=HEADER)
    head = rows[0]
    return pd.DataFrame([dict(zip(head, r)) for r in rows[1:]]).reindex(columns=HEADER).fillna("")


def experiments_summary(cfg: dict[str, Any], by: str = "idea", root: Path | None = None) -> pd.DataFrame:
    """Number of trials per idea (by="idea") or per idea and parameter family (by="parameters")."""
    t = _table(root)
    if t.empty:
        return pd.DataFrame(columns=["idea", "trials"])
    keys = ["idea"] if by == "idea" else ["idea", "parameters"]
    return t.groupby(keys).size().rename("trials").reset_index().sort_values("trials", ascending=False)


def trials_for(cfg: dict[str, Any], strategy_id: str, root: Path | None = None) -> int:
    """Trials linked to a strategy: its idea and the variants («id@TICKER», «id:funnel», neighbors…)."""
    t = _table(root)
    if t.empty:
        return 0
    pattern = re.compile(rf"(?<![\w]){re.escape(strategy_id)}(?![\w])")
    return int(t["idea"].map(lambda x: bool(pattern.search(str(x)))).sum())
