"""Test della pulizia (prompt 5.2). Serie SINTETICHE dichiarate tali."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tsystem.data.cleaning import clean_history  # noqa: E402


def sintetica(n: int = 6) -> pd.DataFrame:
    """Serie SINTETICA già nel formato standard."""
    idx = pd.date_range("2024-01-02", periods=n, freq="B", name="date")
    base = np.linspace(100.0, 105.0, n)
    return pd.DataFrame({"open": base, "high": base + 1, "low": base - 1, "close": base + 0.5,
                         "volume": np.full(n, 1000.0)}, index=idx)


def test_serie_pulita_nessun_intervento() -> None:
    df, registro = clean_history(sintetica(), "TST")
    assert registro == []
    pd.testing.assert_frame_equal(df, sintetica(), check_index_type=False, check_freq=False)


def test_rinomina_colonne() -> None:
    grezzo = sintetica().rename(columns=str.capitalize)
    df, registro = clean_history(grezzo, "TST")
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert any("minuscolo" in r for r in registro)


def test_fuso_orario() -> None:
    grezzo = sintetica()
    grezzo.index = grezzo.index.tz_localize("UTC")
    df, registro = clean_history(grezzo, "TST")
    assert df.index.tz is None and any("fuso" in r for r in registro)


def test_valori_non_numerici_non_riempiti() -> None:
    grezzo = sintetica().astype(object)
    grezzo.iloc[2, 3] = "n/d"
    df, registro = clean_history(grezzo, "TST")
    assert np.isnan(df.iloc[2]["close"])  # resta mancante: nessun riempimento
    assert any("non numerici" in r for r in registro)


def test_ordinamento() -> None:
    df, registro = clean_history(sintetica().iloc[::-1], "TST")
    assert df.index.is_monotonic_increasing and any("ordinate" in r for r in registro)


def test_duplicati_tiene_ultima() -> None:
    grezzo = sintetica()
    doppia = grezzo.iloc[[2]].copy()
    doppia["close"] = 999.0
    df, registro = clean_history(pd.concat([grezzo.iloc[:3], doppia, grezzo.iloc[3:]]), "TST")
    assert len(df) == 6 and df.loc["2024-01-04", "close"] == 999.0
    assert any("duplicate" in r and "2024-01-04" in r for r in registro)


def test_righe_senza_prezzi_rimosse() -> None:
    grezzo = sintetica()
    grezzo.iloc[1, :4] = np.nan
    df, registro = clean_history(grezzo, "TST")
    assert len(df) == 5 and any("senza alcun prezzo" in r for r in registro)


def test_prezzo_singolo_mancante_resta() -> None:
    grezzo = sintetica()
    grezzo.iloc[1, 0] = np.nan  # manca solo l'apertura: la riga resta, nessun riempimento
    df, _ = clean_history(grezzo, "TST")
    assert len(df) == 6 and np.isnan(df.iloc[1]["open"])
