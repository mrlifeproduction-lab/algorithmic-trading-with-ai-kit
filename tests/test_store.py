"""Test dell'archivio e del CsvProvider (prompt 5.3). Serie SINTETICHE dichiarate tali."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.providers import CsvProvider, DataError  # noqa: E402
from tsystem.data.store import (  # noqa: E402
    DataIntegrityError, LockNotEnabledError, freeze_to_operational, in_selection_mask,
    load_lock, load_processed, load_selection, save_processed,
)

VELENO = 1e9  # valore assurdo messo DOPO selection_end: non deve mai comparire


@pytest.fixture()
def cfg() -> dict:
    c = load_config(RADICE)
    c["settings"]["windows"].update(selection_start="2021-01-01", selection_end="2022-12-30", lock_start="2023-01-02")
    c["settings"]["data"]["warmup_days"] = 30
    return c


def sintetica() -> pd.DataFrame:
    """Serie SINTETICA dal 2020 al 2023, con valori «avvelenati» dopo il 2022-12-30."""
    idx = pd.bdate_range("2020-10-01", "2023-06-30", name="date").astype("datetime64[ns]")
    base = 100 + np.arange(len(idx)) * 0.01
    df = pd.DataFrame({"open": base, "high": base + 1, "low": base - 1, "close": base + 0.5,
                       "volume": np.full(len(idx), 1000.0)}, index=idx)
    df.loc[df.index > "2022-12-30", ["open", "high", "low", "close"]] = VELENO
    return df


def test_salva_e_rileggi_identico(tmp_path: Path) -> None:
    df = sintetica()
    save_processed(df, "TST", {"provider": "sintetico"}, radice=tmp_path)
    letto = load_processed("TST", radice=tmp_path)
    pd.testing.assert_frame_equal(letto, df, check_freq=False)


def test_rifiuta_serie_fuori_standard(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        save_processed(sintetica().drop(columns=["volume"]), "TST", radice=tmp_path)
    with pytest.raises(ValueError):
        save_processed(sintetica().iloc[::-1], "TST", radice=tmp_path)


def test_manomissione_rilevata(tmp_path: Path) -> None:
    file_csv = save_processed(sintetica(), "TST", radice=tmp_path)
    righe = file_csv.read_text(encoding="utf-8").splitlines()
    righe[5] = righe[5].replace("100", "101", 1)
    file_csv.write_text("\n".join(righe) + "\n", encoding="utf-8")
    with pytest.raises(DataIntegrityError, match="alterati"):
        load_processed("TST", radice=tmp_path)


def test_selezione_mai_oltre_la_fine(tmp_path: Path, cfg: dict) -> None:
    save_processed(sintetica(), "TST", radice=tmp_path)
    df = load_selection("TST", cfg, radice=tmp_path)
    assert df.index.max() <= pd.Timestamp("2022-12-30")
    assert (df[["open", "high", "low", "close"]] < VELENO).all().all()


def test_selezione_include_riscaldamento(tmp_path: Path, cfg: dict) -> None:
    save_processed(sintetica(), "TST", radice=tmp_path)
    df = load_selection("TST", cfg, radice=tmp_path)
    assert df.index.min() < pd.Timestamp("2021-01-01")
    assert df.index.min() >= pd.Timestamp("2020-12-02")  # 30 giorni prima


def test_maschera_di_selezione(tmp_path: Path, cfg: dict) -> None:
    save_processed(sintetica(), "TST", radice=tmp_path)
    df = load_selection("TST", cfg, radice=tmp_path)
    m = in_selection_mask(df, cfg)
    assert not m[df.index < "2021-01-01"].any()
    assert m[df.index >= "2021-01-01"].all()


def test_finestra_bloccata_senza_gettone(cfg: dict) -> None:
    # Modificato nel prompt 12.1: prima load_lock era sempre chiusa; ora senza gettone resta chiusa.
    with pytest.raises(LockNotEnabledError, match="gettone"):
        load_lock("SPY", cfg)


def test_finestra_bloccata_con_gettone_una_volta(tmp_path: Path, cfg: dict) -> None:
    # Modificato nel prompt 12.1: con un gettone valido si legge UNA volta per ticker.
    from tsystem.data.lock_ledger import request_read
    cfg["settings"]["lock"].update(ledger_path="state/lock_ledger.json", require_validated_backtester=False)
    save_processed(sintetica(), "TST", radice=tmp_path)
    (tmp_path / "criterio.md").write_text("criterio di prova", encoding="utf-8")
    gettone = request_read(cfg, "prova", "abc", "test", "criterio di prova", "criterio.md", radice=tmp_path)
    df = load_lock("TST", cfg, gettone, radice=tmp_path)
    assert df.index.min() >= pd.Timestamp("2022-12-03")      # lock_start − 30 giorni di riscaldamento
    assert df.index.max() == pd.Timestamp("2023-06-30")
    with pytest.raises(LockNotEnabledError, match="già stato letto"):
        load_lock("TST", cfg, gettone, radice=tmp_path)


def test_copia_operativa(tmp_path: Path) -> None:
    save_processed(sintetica(), "TST", radice=tmp_path)
    copia = freeze_to_operational("TST", radice=tmp_path)
    assert copia.read_bytes() == (tmp_path / "data" / "processed" / "TST.csv").read_bytes()


def _scrivi(cartella: Path, nome: str, testo: str) -> None:
    cartella.mkdir(parents=True, exist_ok=True)
    (cartella / f"{nome}.csv").write_text(testo, encoding="utf-8")


def test_csv_stile_americano(tmp_path: Path) -> None:
    _scrivi(tmp_path, "AAA", "Date,Open,High,Low,Close,Volume\n2024-01-03,10,11,9,10.5,100\n2024-01-02,9,10,8,9.5,90\n")
    p = CsvProvider(tmp_path)
    df = p.get_history("AAA")
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index[0] == pd.Timestamp("2024-01-02")
    assert p.last_meta["adjustment"] == "aggiustamento non verificato"


def test_csv_stile_europeo(tmp_path: Path) -> None:
    _scrivi(tmp_path, "BBB", "Data;Apertura;Massimo;Minimo;Chiusura;Volume\n"
            "15/01/2024;1.234,50;1.240,00;1.230,00;1.238,25;1.000\n16/01/2024;1.238,00;1.245,00;1.236,00;1.244,00;2.000\n")
    df = CsvProvider(tmp_path).get_history("BBB")
    assert df.loc["2024-01-15", "close"] == pytest.approx(1238.25)
    assert df.loc["2024-01-16", "volume"] == 2000


def test_csv_date_ambigue_rifiutate(tmp_path: Path) -> None:
    _scrivi(tmp_path, "CCC", "Date,Open,High,Low,Close,Volume\n03/04/2024,10,11,9,10,1\n04/05/2024,10,11,9,10,1\n")
    with pytest.raises(DataError, match="ambigue"):
        CsvProvider(tmp_path).get_history("CCC")
    df = CsvProvider(tmp_path, date_format="%d/%m/%Y").get_history("CCC")
    assert df.index[0] == pd.Timestamp("2024-04-03")


def test_csv_adj_close_diverso_rifiutato(tmp_path: Path) -> None:
    _scrivi(tmp_path, "DDD", "Date,Open,High,Low,Close,Adj Close,Volume\n2024-01-02,10,11,9,10,9.5,1\n")
    with pytest.raises(DataError, match="open, high e low"):
        CsvProvider(tmp_path).get_history("DDD")


def test_csv_adj_close_uguale_accettato(tmp_path: Path) -> None:
    _scrivi(tmp_path, "EEE", "Date,Open,High,Low,Close,Adj Close,Volume\n2024-01-02,10,11,9,10,10,1\n")
    assert CsvProvider(tmp_path).get_history("EEE").loc["2024-01-02", "close"] == 10
