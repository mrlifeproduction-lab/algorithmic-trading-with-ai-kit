"""Test del controllo qualità (prompt 5.2). Serie SINTETICHE dichiarate tali.

Per ogni controllo: un caso che deve scattare e uno che non deve scattare.
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.validation import validate_history  # noqa: E402

N = 600
OGGI_OK = date(2026, 5, 5)


@pytest.fixture()
def cfg() -> dict:
    return load_config(RADICE)


def sintetica(n: int = N) -> pd.DataFrame:
    """Serie SINTETICA regolare che termina pochi giorni prima di OGGI_OK."""
    idx = pd.bdate_range(end="2026-05-04", periods=n, name="date")
    base = 100 + np.sin(np.arange(n) / 10)
    return pd.DataFrame({"open": base, "high": base + 1, "low": base - 1, "close": base + 0.2,
                         "volume": np.full(n, 1000.0)}, index=idx)


def codici(cfg: dict, df: pd.DataFrame, oggi: date = OGGI_OK) -> dict[str, str]:
    return {s.codice: s.livello for s in validate_history(df, "TST", cfg, oggi=oggi)}


def test_serie_regolare_solo_info(cfg: dict) -> None:
    assert set(codici(cfg, sintetica()).values()) == {"INFO"}


def test_colonne_mancanti(cfg: dict) -> None:
    assert codici(cfg, sintetica().drop(columns=["volume"]))["colonne_mancanti"] == "BLOCCO"


def test_serie_vuota(cfg: dict) -> None:
    assert codici(cfg, sintetica().iloc[:0])["serie_vuota"] == "BLOCCO"


def test_prezzi_negativi(cfg: dict) -> None:
    df = sintetica()
    df.iloc[10, 2] = -1.0
    assert codici(cfg, df)["prezzi_non_positivi"] == "BLOCCO"


def test_high_minore_low(cfg: dict) -> None:
    df = sintetica()
    df.iloc[10, 1] = df.iloc[10, 2] - 5
    assert codici(cfg, df)["high_minore_low"] == "BLOCCO"


def test_chiusura_fuori_intervallo(cfg: dict) -> None:
    df = sintetica()
    df.iloc[10, 3] = df.iloc[10, 1] + 3
    assert codici(cfg, df)["fuori_intervallo"] == "BLOCCO"


def test_duplicati_e_ordine(cfg: dict) -> None:
    df = sintetica()
    df = pd.concat([df, df.iloc[[5]]])
    c = codici(cfg, df)
    assert c["date_duplicate"] == "BLOCCO" and c["date_non_ordinate"] == "BLOCCO"


def test_salto_calendario(cfg: dict) -> None:
    df = sintetica().drop(sintetica().index[100:106])  # tolte 6 sedute: oltre una settimana
    assert codici(cfg, df)["salto_calendario"] == "AVVISO"
    assert "salto_calendario" not in codici(cfg, sintetica())  # i fine settimana non scattano


def test_split_non_aggiustato(cfg: dict) -> None:
    df = sintetica()
    df.iloc[300:] = df.iloc[300:] / 2  # calo del 50% in un giorno (volume compreso, irrilevante)
    segnalazioni = validate_history(df, "TST", cfg, oggi=OGGI_OK)
    forti = [s for s in segnalazioni if s.codice == "variazione_forte"]
    assert len(forti) == 1 and "split" in forti[0].dettaglio


def test_variazione_forte_senza_split(cfg: dict) -> None:
    df = sintetica()
    df.iloc[300:] = df.iloc[300:] * 1.3
    forti = [s for s in validate_history(df, "TST", cfg, oggi=OGGI_OK) if s.codice == "variazione_forte"]
    assert len(forti) == 1 and "split" not in forti[0].dettaglio


def test_volume_zero(cfg: dict) -> None:
    df = sintetica()
    df.iloc[:20, 4] = 0
    assert codici(cfg, df)["volume_zero"] == "AVVISO"


def test_storico_corto(cfg: dict) -> None:
    assert codici(cfg, sintetica(100))["storico_corto"] == "AVVISO"


def test_dati_vecchi(cfg: dict) -> None:
    assert codici(cfg, sintetica(), oggi=date(2026, 6, 1))["dati_vecchi"] == "AVVISO"
