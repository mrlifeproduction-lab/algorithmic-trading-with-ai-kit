"""Test del modulo dati (prompt 5.1). Nessuna chiamata di rete: dati SINTETICI."""
from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.providers import DataError, DataProvider, normalize_history  # noqa: E402

_spec = importlib.util.spec_from_file_location("download_data", RADICE / "scripts" / "download_data.py")
download_data = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(download_data)  # type: ignore[union-attr]


def _sintetica(n: int = 5) -> pd.DataFrame:
    """Serie SINTETICA con nomi in stile yfinance."""
    indice = pd.date_range("2024-01-02", periods=n, freq="B", name="Date")
    base = np.linspace(100, 104, n)
    return pd.DataFrame({"Open": base, "High": base + 1, "Low": base - 1, "Close": base + 0.5,
                         "Volume": np.arange(n) * 1000.0}, index=indice)


def test_colonne_semplici() -> None:
    df = normalize_history(_sintetica())
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.name == "date"
    assert df.index.tz is None


def test_colonne_a_piu_livelli() -> None:
    grezzo = _sintetica()
    grezzo.columns = pd.MultiIndex.from_tuples([(c, "SPY") for c in grezzo.columns], names=["Price", "Ticker"])
    df = normalize_history(grezzo)
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]


def test_indice_con_fuso_orario() -> None:
    grezzo = _sintetica()
    grezzo.index = grezzo.index.tz_localize("America/New_York")
    df = normalize_history(grezzo)
    assert df.index.tz is None
    assert df.index[0] == pd.Timestamp("2024-01-02")


def test_colonne_in_ordine_diverso() -> None:
    grezzo = _sintetica()[["Volume", "Close", "Low", "High", "Open"]]
    assert list(normalize_history(grezzo).columns) == ["open", "high", "low", "close", "volume"]


def test_colonne_mancanti() -> None:
    with pytest.raises(DataError, match="Colonne mancanti"):
        normalize_history(_sintetica().drop(columns=["Volume"]))


def test_tabella_vuota() -> None:
    with pytest.raises(DataError, match="Nessun dato"):
        normalize_history(pd.DataFrame())


def test_ordine_e_duplicati() -> None:
    grezzo = _sintetica()
    grezzo = pd.concat([grezzo.iloc[[3]], grezzo, grezzo.iloc[[1]]])
    df = normalize_history(grezzo)
    assert df.index.is_monotonic_increasing
    assert not df.index.duplicated().any()
    assert len(df) == 5


class FintoProvider(DataProvider):
    """Provider finto: nessuna rete. Fallisce per i ticker indicati."""

    name = "finto"

    def __init__(self, falliti: set[str]) -> None:
        self.falliti = falliti
        self.chiamate: list[str] = []

    def get_history(self, ticker: str, start: date, end: date | None) -> pd.DataFrame:
        self.chiamate.append(ticker)
        if ticker in self.falliti:
            raise DataError("risposta vuota (simulata)")
        return normalize_history(_sintetica(), ticker)


def test_download_continua_e_non_sovrascrive(tmp_path: Path) -> None:
    cfg = load_config(RADICE)
    cfg["settings"]["universe"] = {"study_tickers": ["AAA", "BBB"], "engine_candidates": ["AAA"],
                                   "safe_candidates": ["CCC"], "sleeve_tickers": ["BBB"]}
    provider = FintoProvider({"BBB"})
    riepilogo = download_data.download_all(cfg, provider, tmp_path, overwrite=False, pausa=0)
    esiti = {r["ticker"]: r["esito"] for r in riepilogo}
    assert esiti["AAA"] == "OK" and esiti["CCC"] == "OK"
    assert esiti["BBB"].startswith("ERRORE")
    assert provider.chiamate.count("BBB") == 1 + cfg["settings"]["data"]["download_retries"]
    assert (tmp_path / "AAA.meta.json").exists()
    # Seconda esecuzione senza --overwrite: nessuna sovrascrittura silenziosa.
    riepilogo2 = download_data.download_all(cfg, FintoProvider(set()), tmp_path, overwrite=False, pausa=0)
    assert {r["ticker"]: r["esito"] for r in riepilogo2}["AAA"].startswith("già presente")
