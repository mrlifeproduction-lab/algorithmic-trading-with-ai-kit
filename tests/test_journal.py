"""Tests of the journal (prompt 16.1). All data are SYNTHETIC and declared as such."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.monitoring import journal as jr  # noqa: E402


def fill(root: Path, cid: str, day: str, kind: str, side: str, qty: int, price: float, ticker: str = "AAA",
         comp: str = "s1", **kw) -> bool:
    return jr.append_fill(root, session_date=day, signal_date=kw.pop("signal", "2024-01-01"), component=comp,
                          ticker=ticker, side=side, qty=qty, fill_price=price, ref_price=kw.pop("ref", price),
                          client_order_id=cid, kind=kind, **kw)


def test_empty_journal_reads_as_empty_table(tmp_path: Path) -> None:
    df = jr.read_journal(tmp_path)
    assert df.empty and list(df.columns) == jr.HEADER
    assert jr.closed_trades(df).empty


def test_no_duplicate_client_order_id(tmp_path: Path) -> None:
    assert fill(tmp_path, "c1", "2024-01-02", "entry", "buy", 10, 100.0) is True
    assert fill(tmp_path, "c1", "2024-01-02", "entry", "buy", 10, 100.0) is False
    assert len(jr.read_journal(tmp_path)) == 1


def test_journal_is_append_only_old_rows_stay_identical(tmp_path: Path) -> None:
    fill(tmp_path, "c1", "2024-01-02", "entry", "buy", 10, 100.0)
    before = jr.journal_path(tmp_path).read_bytes()
    fill(tmp_path, "c2", "2024-01-05", "exit", "sell", 10, 110.0)
    after = jr.journal_path(tmp_path).read_bytes()
    assert after.startswith(before) and len(after) > len(before)


def test_rows_have_real_and_reference_price(tmp_path: Path) -> None:
    fill(tmp_path, "c1", "2024-01-02", "entry", "buy", 10, 100.5, ref=100.0)
    row = jr.read_journal(tmp_path).iloc[0]
    assert row["fill_price"] == 100.5 and row["ref_price"] == 100.0


@pytest.mark.parametrize("kw", [dict(side="hold"), dict(kind="other"), dict(qty=0), dict(qty=1.5), dict(price=-1.0),
                                dict(price=float("nan")), dict(cid="")])
def test_invalid_rows_are_refused(tmp_path: Path, kw: dict) -> None:
    args = dict(side="buy", kind="entry", qty=1, price=10.0, cid="x")
    args.update(kw)
    with pytest.raises(jr.JournalError):
        fill(tmp_path, args["cid"], "2024-01-02", args["kind"], args["side"], args["qty"], args["price"])
    assert not jr.journal_path(tmp_path).exists()


def test_closed_trades_hand_calculation(tmp_path: Path) -> None:
    # entry 10 x 100 = 1000 invested; exit 10 x 110; costs 1 + 1 -> profit = 100 - 2 = 98 -> 9.8 % of invested
    fill(tmp_path, "e1", "2024-01-03", "entry", "buy", 10, 100.0, costs=1.0)
    fill(tmp_path, "x1", "2024-01-10", "exit", "sell", 10, 110.0, costs=1.0)
    snaps = pd.DataFrame({"date": ["2024-01-02", "2024-01-03"], "equity": [10_000.0, 10_100.0]})
    trades = jr.closed_trades(jr.read_journal(tmp_path), snaps)
    assert len(trades) == 1 and list(trades.columns) == jr.TRADE_COLUMNS
    t = trades.iloc[0]
    assert t["net_profit"] == pytest.approx(98.0) and t["net_return_pct"] == pytest.approx(9.8)
    assert t["account_return_pct"] == pytest.approx(100 * 98.0 / 10_000.0)   # equity of the snapshot BEFORE the entry
    assert t["exit_reason"] == "exit" and t["costs"] == pytest.approx(2.0)


def test_closed_trades_stop_and_open_positions(tmp_path: Path) -> None:
    fill(tmp_path, "e1", "2024-01-03", "entry", "buy", 10, 100.0)
    fill(tmp_path, "s1", "2024-01-04", "stop", "sell", 10, 95.0)
    fill(tmp_path, "e2", "2024-01-08", "entry", "buy", 5, 50.0, ticker="BBB")   # still open: not a closed trade
    trades = jr.closed_trades(jr.read_journal(tmp_path))
    assert len(trades) == 1
    assert trades.iloc[0]["exit_reason"] == "stop" and trades.iloc[0]["net_return_pct"] == pytest.approx(-5.0)
    assert pd.isna(trades.iloc[0]["account_return_pct"])   # no snapshot: not computable, not zero


def test_partial_exits_consume_the_entry_in_order(tmp_path: Path) -> None:
    fill(tmp_path, "e1", "2024-01-03", "entry", "buy", 10, 100.0)
    fill(tmp_path, "x1", "2024-01-05", "exit", "sell", 4, 110.0)
    fill(tmp_path, "x2", "2024-01-08", "exit", "sell", 6, 90.0)
    trades = jr.closed_trades(jr.read_journal(tmp_path))
    assert list(trades["shares"]) == [4, 6]
    assert list(trades["net_profit"]) == [pytest.approx(40.0), pytest.approx(-60.0)]


def test_reference_close_uses_the_last_close_not_after_the_signal(tmp_path: Path) -> None:
    from tsystem.data.operational import save_operational
    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    df = pd.DataFrame({"open": [1.0, 2.0, 3.0], "high": [1.0, 2.0, 3.0], "low": [1.0, 2.0, 3.0],
                       "close": [10.0, 20.0, 30.0], "volume": [1.0, 1.0, 1.0]}, index=idx)
    save_operational(df, "AAA", tmp_path)
    assert jr.reference_close(tmp_path, "AAA", "2024-01-03") == 20.0
    assert jr.reference_close(tmp_path, "AAA", "2023-01-01") is None
    assert jr.reference_close(tmp_path, "ZZZ", "2024-01-03") is None   # missing data: None, never an invented price
    assert jr.reference_close(tmp_path, "AAA", None) is None
