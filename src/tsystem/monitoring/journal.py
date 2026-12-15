"""Journal of the executions (prompt 16.1): logs/journal.csv, APPEND ONLY. The past is never rewritten.

One row per confirmed execution (entry, exit or triggered stop): date of the session, date of the signal, component,
ticker, side, quantity, REAL execution price, REFERENCE price used to size the order (the last close before the
decision, read from the operational data), client_order_id, kind, costs declared by the broker (empty if unknown)
and a note. A wrong row is never corrected: a new row with a note is added elsewhere (or an explanation is written).
closed_trades() rebuilds the closed trades with the same columns as the backtester (prompt 11.1).
"""
from __future__ import annotations

import csv
import math
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

HEADER = ["session_date", "signal_date", "component", "ticker", "side", "qty", "fill_price", "ref_price",
          "client_order_id", "kind", "costs", "note"]
KINDS = ("entry", "exit", "stop")
TRADE_COLUMNS = ["entry_date", "exit_date", "component", "ticker", "shares", "entry_price", "exit_price", "costs",
                 "exit_reason", "net_return_pct", "account_return_pct", "net_profit", "notes"]


class JournalError(ValueError):
    """Invalid row for the journal."""


def journal_path(root: Path) -> Path:
    if not str(root).strip() or str(root) in ("", "/", "."):
        raise JournalError("The project root is not usable for the journal.")
    return Path(root) / "logs" / "journal.csv"


def _known_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    with path.open(newline="", encoding="utf-8") as handle:
        return {row["client_order_id"] for row in csv.DictReader(handle)}


def append_fill(root: Path, *, session_date: str | date, signal_date: str | date | None, component: str, ticker: str,
                side: str, qty: int, fill_price: float, ref_price: float | None, client_order_id: str, kind: str,
                costs: float | None = None, note: str = "") -> bool:
    """Adds one row. Returns False (and writes nothing) if that client_order_id is already in the journal."""
    if side not in ("buy", "sell"):
        raise JournalError(f"side must be buy or sell, found {side!r}")
    if kind not in KINDS:
        raise JournalError(f"kind must be one of {KINDS}, found {kind!r}")
    if isinstance(qty, bool) or int(qty) != qty or qty <= 0:
        raise JournalError(f"qty must be a positive whole number, found {qty!r}")
    if not (isinstance(fill_price, (int, float)) and fill_price > 0 and math.isfinite(fill_price)):
        raise JournalError(f"fill_price must be a positive number, found {fill_price!r}")
    if not client_order_id:
        raise JournalError("client_order_id is required")
    path = journal_path(root)
    if client_order_id in _known_ids(path):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    row = {"session_date": str(session_date), "signal_date": "" if signal_date is None else str(signal_date),
           "component": component, "ticker": ticker, "side": side, "qty": int(qty), "fill_price": float(fill_price),
           "ref_price": "" if ref_price is None else float(ref_price), "client_order_id": client_order_id,
           "kind": kind, "costs": "" if costs is None else float(costs), "note": note}
    with path.open("a", newline="", encoding="utf-8") as handle:   # «a»: only additions
        writer = csv.DictWriter(handle, fieldnames=HEADER)
        if new:
            writer.writeheader()
        writer.writerow(row)
    return True


def read_journal(root: Path) -> pd.DataFrame:
    path = journal_path(root)
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame(columns=HEADER)
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    for col in ("qty", "fill_price", "ref_price", "costs"):
        df[col] = pd.to_numeric(df[col].replace("", math.nan), errors="coerce")
    return df.reindex(columns=HEADER)


def reference_close(root: Path, ticker: str, signal_date: str | date | None) -> float | None:
    """Last close of the operational data on or before the signal date: the price used to size the order."""
    if signal_date is None:
        return None
    from tsystem.execution.dry_run import load_operational
    try:
        data = load_operational(ticker, Path(root))
    except (OSError, ValueError):
        return None
    data = data[data.index <= pd.Timestamp(str(signal_date))]
    return float(data["close"].iloc[-1]) if len(data) else None


def closed_trades(journal: pd.DataFrame, snapshots: pd.DataFrame | None = None) -> pd.DataFrame:
    """Closed trades per component and ticker (entries consumed first-in-first-out by the exits and stops).

    net_return_pct = profit / invested value; account_return_pct = profit / equity of the last snapshot BEFORE the
    entry session (NaN if there is none). Profit = quantity x (exit - entry) - declared costs (empty = 0).
    """
    rows: list[dict[str, Any]] = []
    lots: dict[tuple[str, str], list[dict[str, Any]]] = {}
    snaps = snapshots if snapshots is not None and len(snapshots) else None

    def equity_before(day: str) -> float:
        if snaps is None:
            return math.nan
        earlier = snaps[snaps["date"] < day]
        return float(earlier["equity"].iloc[-1]) if len(earlier) else math.nan

    ordered = journal.sort_values("session_date", kind="stable") if len(journal) else journal
    for _, r in ordered.iterrows():
        key = (r["component"], r["ticker"])
        costs = 0.0 if pd.isna(r["costs"]) else float(r["costs"])
        if r["kind"] == "entry":
            lots.setdefault(key, []).append({"qty": int(r["qty"]), "price": float(r["fill_price"]),
                                             "date": r["session_date"], "costs": costs, "left": int(r["qty"])})
            continue
        remaining = int(r["qty"])
        for lot in lots.get(key, []):
            if remaining <= 0:
                break
            take = min(lot["left"], remaining)
            if take <= 0:
                continue
            share_costs = lot["costs"] * take / lot["qty"] + costs * take / int(r["qty"])
            invested = take * lot["price"]
            profit = take * (float(r["fill_price"]) - lot["price"]) - share_costs
            base = equity_before(lot["date"])
            rows.append({"entry_date": lot["date"], "exit_date": r["session_date"], "component": key[0], "ticker": key[1],
                         "shares": take, "entry_price": lot["price"], "exit_price": float(r["fill_price"]),
                         "costs": share_costs, "exit_reason": "stop" if r["kind"] == "stop" else "exit",
                         "net_return_pct": 100 * profit / invested, "account_return_pct":
                         100 * profit / base if base and not math.isnan(base) else math.nan,
                         "net_profit": profit, "notes": ""})
            lot["left"] -= take
            remaining -= take
    return pd.DataFrame(rows, columns=TRADE_COLUMNS)
