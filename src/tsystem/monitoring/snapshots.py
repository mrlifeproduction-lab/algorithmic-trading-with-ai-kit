"""Daily snapshots of the account (prompt 16.1): logs/snapshots.csv, one row per session, APPEND ONLY.

Columns: date, equity, cash, positions_value (= equity - cash: the system uses no leverage and no shorts), positions_count,
max_equity, drawdown_pct (from the maximum equity, in percent, >= 0), status (ok / blocked / paused), orders_queued,
orders_filled. A second call for the same date adds nothing.
"""
from __future__ import annotations

import csv
import math
from datetime import date
from pathlib import Path

import pandas as pd

HEADER = ["date", "equity", "cash", "positions_value", "positions_count", "max_equity", "drawdown_pct", "status",
          "orders_queued", "orders_filled"]
STATUSES = ("ok", "blocked", "paused")


class SnapshotError(ValueError):
    """Invalid snapshot."""


def snapshots_path(root: Path) -> Path:
    if not str(root).strip() or str(root) in ("", "/", "."):
        raise SnapshotError("The project root is not usable for the snapshots.")
    return Path(root) / "logs" / "snapshots.csv"


def append_snapshot(root: Path, *, day: str | date, equity: float, cash: float, positions_count: int, max_equity: float,
                    status: str, orders_queued: int, orders_filled: int) -> bool:
    """Adds the row of the day. Returns False if there is already one for that date."""
    if status not in STATUSES:
        raise SnapshotError(f"status must be one of {STATUSES}, found {status!r}")
    for name, value in (("equity", equity), ("cash", cash), ("max_equity", max_equity)):
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            raise SnapshotError(f"{name} must be a finite number, found {value!r}")
    if equity <= 0:
        raise SnapshotError("equity must be positive")
    path = snapshots_path(root)
    if str(day) in set(read_snapshots(root)["date"]):
        return False
    peak = max(max_equity, equity)
    row = {"date": str(day), "equity": round(float(equity), 2), "cash": round(float(cash), 2),
           "positions_value": round(float(equity - cash), 2), "positions_count": int(positions_count),
           "max_equity": round(float(peak), 2), "drawdown_pct": round(100 * (1 - equity / peak), 4), "status": status,
           "orders_queued": int(orders_queued), "orders_filled": int(orders_filled)}
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=HEADER)
        if new:
            writer.writeheader()
        writer.writerow(row)
    return True


def read_snapshots(root: Path) -> pd.DataFrame:
    path = snapshots_path(root)
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame(columns=HEADER)
    df = pd.read_csv(path, dtype={"date": str, "status": str})
    return df.reindex(columns=HEADER)
