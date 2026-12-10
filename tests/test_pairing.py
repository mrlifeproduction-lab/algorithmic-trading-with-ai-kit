"""Test dell'abbinamento strategia–asset (prompt 8.2) con risultati sintetici."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tsystem.analysis.pairing import build_pairing  # noqa: E402


def _cfg(sleeves, tickers, limite=4, allow=False, benchmark="SPY"):
    return {"settings": {"universe": {"sleeve_tickers": tickers},
                         "pairing": {"max_assets_per_sleeve": limite, "allow_uncertain": allow},
                         "asset_study": {"benchmark": benchmark}},
            "strategies": {"core": None, "sleeves": sleeves}}


def _studio(righe):
    return pd.DataFrame(righe, columns=["ticker", "rev_etichetta", "rev_n", "rev_rapporto",
                                        "mom_etichetta", "mom_n", "mom_rapporto"]).set_index("ticker")


DIP = {"id": "dip", "type": "dip_buy"}
BRK = {"id": "brk", "type": "breakout"}
STUDIO = _studio([
    ("SPY", "sì", 30, 2.5, "no", 30, -1.0),
    ("AAA", "sì", 30, 2.1, "incerto", 30, 1.2),
    ("BBB", "incerto", 30, 1.1, "sì", 30, 2.4),
    ("CCC", "dati insufficienti", 5, 3.0, "dati insufficienti", 4, 3.0),
    ("DDD", "no", 30, -0.5, "sì", 30, 2.0),
])


def _esito(tab, strategia, ticker):
    return tab[(tab.strategia == strategia) & (tab.ticker == ticker)]["compatibilita"].item()


def test_regole_base():
    tab = build_pairing(_cfg([DIP, BRK], ["SPY", "AAA", "BBB", "CCC", "DDD"]), STUDIO)
    assert _esito(tab, "dip", "AAA") == "compatibile"
    assert _esito(tab, "dip", "BBB") == "non compatibile"
    assert _esito(tab, "dip", "DDD") == "non compatibile"
    assert _esito(tab, "brk", "BBB") == "compatibile"
    assert _esito(tab, "brk", "DDD") == "compatibile"
    assert _esito(tab, "brk", "AAA") == "non compatibile"


def test_dati_insufficienti_sempre_esclusi():
    tab = build_pairing(_cfg([DIP, BRK], ["CCC"], allow=True), STUDIO)
    assert set(tab["compatibilita"]) == {"da escludere: dati insufficienti"}


def test_incerto_solo_se_ammesso():
    tab = build_pairing(_cfg([DIP], ["BBB"], allow=True), STUDIO)
    assert _esito(tab, "dip", "BBB") == "debole"


def test_benchmark_escluso_salvo_indicazione():
    tab = build_pairing(_cfg([DIP], ["SPY"]), STUDIO)
    assert _esito(tab, "dip", "SPY") == "non compatibile"
    tab = build_pairing(_cfg([{**DIP, "allow_benchmark": True}], ["SPY"]), STUDIO)
    assert _esito(tab, "dip", "SPY") == "compatibile"


def test_limite_tiene_i_rapporti_piu_alti():
    studio = _studio([(t, "sì", 30, r, "no", 30, 0.0) for t, r in
                      [("T1", 1.0), ("T2", 4.0), ("T3", 2.0), ("T4", 3.0)]])
    tab = build_pairing(_cfg([DIP], ["T1", "T2", "T3", "T4"], limite=2), studio)
    tenuti = set(tab[tab.compatibilita == "compatibile"]["ticker"])
    assert tenuti == {"T2", "T4"}
    assert set(tab[tab.compatibilita == "scartato per limite di tentativi"]["ticker"]) == {"T1", "T3"}


def test_ticker_assente_dallo_studio():
    tab = build_pairing(_cfg([DIP], ["ZZZ"]), STUDIO)
    assert _esito(tab, "dip", "ZZZ") == "da escludere: dati insufficienti"


def test_screener_senza_regole_non_compatibile():
    tab = build_pairing(_cfg([{"id": "scr", "type": "screener", "tickers": ["AAA", "BBB"]}], []), STUDIO)
    assert list(tab["ticker"]) == ["AAA", "BBB"]
    assert set(tab["compatibilita"]) == {"non compatibile"}


def test_nessun_satellite_tabella_vuota():
    assert build_pairing(_cfg([], ["AAA"]), STUDIO).empty


def test_file_studio_mancante(tmp_path):
    with pytest.raises(FileNotFoundError, match="run_asset_study"):
        build_pairing(_cfg([DIP], ["AAA"]), radice=tmp_path)
