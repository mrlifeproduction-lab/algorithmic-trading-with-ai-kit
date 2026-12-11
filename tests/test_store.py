"""Tests of the store and of CsvProvider (prompt 5.3). SYNTHETIC series, declared as such."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.providers import CsvProvider, DataError  # noqa: E402
from tsystem.data.store import (  # noqa: E402
    DataIntegrityError, LockNotEnabledError, freeze_to_operational, in_selection_mask,
    load_lock, load_processed, load_selection, save_processed,
)

POISON = 1e9  # absurd value placed AFTER selection_end: it must never appear


@pytest.fixture()
def cfg() -> dict:
    c = load_config(ROOT)
    c["settings"]["windows"].update(selection_start="2021-01-01", selection_end="2022-12-30", lock_start="2023-01-02")
    c["settings"]["data"]["warmup_days"] = 30
    return c


def synthetic() -> pd.DataFrame:
    """SYNTHETIC series from 2020 to 2023, with «poisoned» values after 2022-12-30."""
    idx = pd.bdate_range("2020-10-01", "2023-06-30", name="date").astype("datetime64[ns]")
    base = 100 + np.arange(len(idx)) * 0.01
    df = pd.DataFrame({"open": base, "high": base + 1, "low": base - 1, "close": base + 0.5,
                       "volume": np.full(len(idx), 1000.0)}, index=idx)
    df.loc[df.index > "2022-12-30", ["open", "high", "low", "close"]] = POISON
    return df


def test_save_and_read_back_identical(tmp_path: Path) -> None:
    df = synthetic()
    save_processed(df, "TST", {"provider": "synthetic"}, root=tmp_path)
    read = load_processed("TST", root=tmp_path)
    pd.testing.assert_frame_equal(read, df, check_freq=False)


def test_refuses_non_standard_series(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        save_processed(synthetic().drop(columns=["volume"]), "TST", root=tmp_path)
    with pytest.raises(ValueError):
        save_processed(synthetic().iloc[::-1], "TST", root=tmp_path)


def test_tampering_detected(tmp_path: Path) -> None:
    csv_file = save_processed(synthetic(), "TST", root=tmp_path)
    lines = csv_file.read_text(encoding="utf-8").splitlines()
    lines[5] = lines[5].replace("100", "101", 1)
    csv_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(DataIntegrityError, match="altered"):
        load_processed("TST", root=tmp_path)


def test_selection_never_beyond_the_end(tmp_path: Path, cfg: dict) -> None:
    save_processed(synthetic(), "TST", root=tmp_path)
    df = load_selection("TST", cfg, root=tmp_path)
    assert df.index.max() <= pd.Timestamp("2022-12-30")
    assert (df[["open", "high", "low", "close"]] < POISON).all().all()


def test_selection_includes_warmup(tmp_path: Path, cfg: dict) -> None:
    save_processed(synthetic(), "TST", root=tmp_path)
    df = load_selection("TST", cfg, root=tmp_path)
    assert df.index.min() < pd.Timestamp("2021-01-01")
    assert df.index.min() >= pd.Timestamp("2020-12-02")  # 30 days earlier


def test_selection_mask(tmp_path: Path, cfg: dict) -> None:
    save_processed(synthetic(), "TST", root=tmp_path)
    df = load_selection("TST", cfg, root=tmp_path)
    m = in_selection_mask(df, cfg)
    assert not m[df.index < "2021-01-01"].any()
    assert m[df.index >= "2021-01-01"].all()


def test_lock_window_without_token(cfg: dict) -> None:
    # Changed in prompt 12.1: before, load_lock was always closed; now without a token it stays closed.
    with pytest.raises(LockNotEnabledError, match="token"):
        load_lock("SPY", cfg)


def test_lock_window_with_token_once(tmp_path: Path, cfg: dict) -> None:
    # Changed in prompt 12.1: with a valid token it is read ONCE per ticker.
    from tsystem.data.lock_ledger import request_read
    cfg["settings"]["lock"].update(ledger_path="state/lock_ledger.json", require_validated_backtester=False)
    save_processed(synthetic(), "TST", root=tmp_path)
    (tmp_path / "criterion.md").write_text("test criterion", encoding="utf-8")
    token = request_read(cfg, "test", "abc", "test", "test criterion", "criterion.md", root=tmp_path)
    df = load_lock("TST", cfg, token, root=tmp_path)
    assert df.index.min() >= pd.Timestamp("2022-12-03")      # lock_start − 30 days of warm-up
    assert df.index.max() == pd.Timestamp("2023-06-30")
    with pytest.raises(LockNotEnabledError, match="already been read"):
        load_lock("TST", cfg, token, root=tmp_path)


def test_operational_copy(tmp_path: Path) -> None:
    save_processed(synthetic(), "TST", root=tmp_path)
    copy = freeze_to_operational("TST", root=tmp_path)
    assert copy.read_bytes() == (tmp_path / "data" / "processed" / "TST.csv").read_bytes()


def _write(folder: Path, name: str, text: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.csv").write_text(text, encoding="utf-8")


def test_csv_american_style(tmp_path: Path) -> None:
    _write(tmp_path, "AAA", "Date,Open,High,Low,Close,Volume\n2024-01-03,10,11,9,10.5,100\n2024-01-02,9,10,8,9.5,90\n")
    p = CsvProvider(tmp_path)
    df = p.get_history("AAA")
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index[0] == pd.Timestamp("2024-01-02")
    assert p.last_meta["adjustment"] == "adjustment not verified"


def test_csv_european_style(tmp_path: Path) -> None:
    # Italian-style headers and number format: the provider recognizes them.
    _write(tmp_path, "BBB", "Data;Apertura;Massimo;Minimo;Chiusura;Volume\n"
           "15/01/2024;1.234,50;1.240,00;1.230,00;1.238,25;1.000\n16/01/2024;1.238,00;1.245,00;1.236,00;1.244,00;2.000\n")
    df = CsvProvider(tmp_path).get_history("BBB")
    assert df.loc["2024-01-15", "close"] == pytest.approx(1238.25)
    assert df.loc["2024-01-16", "volume"] == 2000


def test_csv_ambiguous_dates_refused(tmp_path: Path) -> None:
    _write(tmp_path, "CCC", "Date,Open,High,Low,Close,Volume\n03/04/2024,10,11,9,10,1\n04/05/2024,10,11,9,10,1\n")
    with pytest.raises(DataError, match="ambiguous"):
        CsvProvider(tmp_path).get_history("CCC")
    df = CsvProvider(tmp_path, date_format="%d/%m/%Y").get_history("CCC")
    assert df.index[0] == pd.Timestamp("2024-04-03")


def test_csv_different_adj_close_refused(tmp_path: Path) -> None:
    _write(tmp_path, "DDD", "Date,Open,High,Low,Close,Adj Close,Volume\n2024-01-02,10,11,9,10,9.5,1\n")
    with pytest.raises(DataError, match="open, high and low"):
        CsvProvider(tmp_path).get_history("DDD")


def test_csv_equal_adj_close_accepted(tmp_path: Path) -> None:
    _write(tmp_path, "EEE", "Date,Open,High,Low,Close,Adj Close,Volume\n2024-01-02,10,11,9,10,10,1\n")
    assert CsvProvider(tmp_path).get_history("EEE").loc["2024-01-02", "close"] == 10
