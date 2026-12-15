"""Tests of the daily snapshots (prompt 16.1). All data are SYNTHETIC and declared as such."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.monitoring import snapshots as sn  # noqa: E402


def snap(root: Path, day: str, equity: float, peak: float | None = None, **kw) -> bool:
    args = dict(day=day, equity=equity, cash=equity / 2, positions_count=1, max_equity=peak or equity, status="ok",
                orders_queued=2, orders_filled=1)
    args.update(kw)
    return sn.append_snapshot(root, **args)


def test_empty_reads_as_empty_table(tmp_path: Path) -> None:
    df = sn.read_snapshots(tmp_path)
    assert df.empty and list(df.columns) == sn.HEADER


def test_one_row_per_date(tmp_path: Path) -> None:
    assert snap(tmp_path, "2024-01-02", 10_000.0) is True
    assert snap(tmp_path, "2024-01-02", 9_000.0) is False
    df = sn.read_snapshots(tmp_path)
    assert len(df) == 1 and df.iloc[0]["equity"] == 10_000.0


def test_drawdown_and_positions_value_by_hand(tmp_path: Path) -> None:
    snap(tmp_path, "2024-01-02", 9_000.0, peak=10_000.0, cash=4_000.0)
    row = sn.read_snapshots(tmp_path).iloc[0]
    assert row["drawdown_pct"] == pytest.approx(10.0) and row["positions_value"] == pytest.approx(5_000.0)
    assert row["max_equity"] == 10_000.0


def test_peak_is_never_below_the_equity(tmp_path: Path) -> None:
    snap(tmp_path, "2024-01-02", 10_500.0, peak=10_000.0)
    row = sn.read_snapshots(tmp_path).iloc[0]
    assert row["max_equity"] == 10_500.0 and row["drawdown_pct"] == 0.0


def test_old_rows_stay_identical(tmp_path: Path) -> None:
    snap(tmp_path, "2024-01-02", 10_000.0)
    before = sn.snapshots_path(tmp_path).read_bytes()
    snap(tmp_path, "2024-01-03", 10_100.0)
    assert sn.snapshots_path(tmp_path).read_bytes().startswith(before)


@pytest.mark.parametrize("kw", [dict(status="weird"), dict(equity=0.0), dict(equity=float("nan")),
                                dict(cash=float("inf"))])
def test_invalid_snapshots_are_refused(tmp_path: Path, kw: dict) -> None:
    with pytest.raises(sn.SnapshotError):
        snap(tmp_path, "2024-01-02", kw.pop("equity", 10_000.0), **kw)
    assert not sn.snapshots_path(tmp_path).exists()
