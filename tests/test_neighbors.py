"""Test delle sette verifiche minime e del test dei vicini (prompt 12.2).

Tutti i dati e le strategie sono SINTETICI e dichiarati tali: prezzi con un vantaggio piantato
(backtest/synthetic.py) e funzioni di segnale costruite per i test. Cartelle temporanee: il vero
docs/experiments.csv non viene toccato.
"""
from __future__ import annotations

import copy
import csv
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest import collaudo  # noqa: E402
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.backtest.minimum_checks import NON_CALCOLABILE, SUPERATA, all_passed, minimum_checks  # noqa: E402
from tsystem.backtest.validation import build_neighbors, neighbors_test, strategy_backtest  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402

N_GIORNI, PRIMO = 3000, 300
EVENTI = sy.spaced_events(N_GIORNI, 150, 12, seed=3, first=PRIMO, last_margin=10)
PREZZI, SEGNALI = sy.planted_edge(N_GIORNI, 0.01, EVENTI, 5, 0.004, seed=5)   # SINTETICI


def _segnale_tenuto(df: pd.DataFrame, giorni: int, ritardo: int = 0) -> pd.DataFrame:
    s = SEGNALI.reindex(df.index).fillna(0).shift(ritardo).fillna(0)
    return pd.DataFrame({"signal": s.rolling(giorni, min_periods=1).max()}, index=df.index)


def collina(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """SINTETICA: tiene la posizione h giorni dopo l'evento; h vicini catturano quasi lo stesso vantaggio."""
    return _segnale_tenuto(df, int(p["h"]))


def picco(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """SINTETICA: allineata agli eventi SOLO con k = 10 esatto; ogni altro valore li sfasa di 40 giorni."""
    return _segnale_tenuto(df, 5, 0 if int(p["k"]) == 10 else 40)


FUNZIONI = {"collina": collina, "picco": picco}


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["settings"]["windows"].update(selection_start=str(PREZZI.index[PRIMO].date()),
                                    selection_end=str(PREZZI.index[-1].date()))
    return c


@pytest.fixture()
def radice(tmp_path: Path) -> Path:
    """Radice temporanea con collaudo valido simulato e un registro dei tentativi vuoto."""
    for rel in collaudo.FILE_SOTTO_IMPRONTA:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(RADICE / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"superato": True, "impronte": collaudo.impronte(tmp_path)}), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    return tmp_path


def _scheda(tipo: str, params: dict) -> dict:
    return {"id": tipo, "type": tipo, "tickers": ["TST"], "stop_pct": 5, "params": params}


# ---------- test dei vicini ----------

def test_collina_sintetica(cfg, radice):
    out = neighbors_test(_scheda("collina", {"h": 5}), cfg, {"TST": PREZZI}, FUNZIONI, radice=radice)
    assert out["esito"] == "collina"
    assert out["pct_vicini_superati"] == 100.0


def test_picco_sintetico(cfg, radice):
    out = neighbors_test(_scheda("picco", {"k": 10}), cfg, {"TST": PREZZI}, FUNZIONI, radice=radice)
    assert out["esito"] == "picco"
    assert out["mediana_rapporto_pct"] < cfg["settings"]["neighbors"]["min_median_ratio_pct"]


def test_base_uguale_al_backtest_standard(cfg, radice):
    scheda = _scheda("collina", {"h": 5})
    out = neighbors_test(scheda, cfg, {"TST": PREZZI}, FUNZIONI, radice=radice)
    r = strategy_backtest(scheda, cfg, {"TST": PREZZI}, signal_functions=FUNZIONI)
    assert out["tabella"].iloc[0]["trade"] == len(r.trades)


def test_costruzione_dei_vicini(cfg):
    # 200 × 0,8 = 160 e × 1,2 = 240; 2 × 0,8 = 1,6 → 2 (uguale alla base, scartato), 2 × 1,2 = 2,4 → 2 (scartato)
    # 10 (decimale 10.0) → 8.0 e 12.0; i testi non sono parametri numerici
    vicini, messaggi = build_neighbors({"sma": 200, "rsi": 2, "soglia": 10.0, "nome": "x"}, cfg)
    valori = {(v["parametro"], v["passo"]): v["valore"] for v in vicini}
    assert valori == {("sma", -1): 160, ("sma", 1): 240, ("soglia", -1): 8.0, ("soglia", 1): 12.0}
    assert isinstance(valori[("sma", 1)], int)
    assert sum("rsi" in m for m in messaggi) == 2


def test_un_solo_parametro_alla_volta(cfg):
    base = {"a": 100, "b": 50, "c": 20.0}
    vicini, _ = build_neighbors(base, cfg)
    for v in vicini:
        diversi = [k for k in base if v["params"][k] != base[k]]
        assert diversi == [v["parametro"]]
    assert len(vicini) == 6          # 2 passi × 3 parametri, non la griglia completa (26)


def test_tentativi_registrati_esatti(cfg, radice):
    out = neighbors_test(_scheda("collina", {"h": 5}), cfg, {"TST": PREZZI}, FUNZIONI, radice=radice)
    righe = list(csv.reader((radice / "docs" / "experiments.csv").open(encoding="utf-8")))
    assert len(righe) - 1 == out["tentativi"] == 2
    assert all(r[2] == "collina:vicino" for r in righe[1:])


def test_rifiuto_senza_collaudo(cfg, tmp_path):
    with pytest.raises(BacktesterNonCollaudato):
        neighbors_test(_scheda("collina", {"h": 5}), cfg, {"TST": PREZZI}, FUNZIONI, radice=tmp_path)


# ---------- sette verifiche ----------

def _risultato(profitti: list[float], date_uscita: list[str], equity: pd.Series, capitale: float = 1000.0):
    """BacktestResult minimo SINTETICO: solo i campi usati dalle verifiche."""
    trades = pd.DataFrame({"data_entrata": pd.to_datetime(date_uscita), "data_uscita": pd.to_datetime(date_uscita),
                           "profitto_netto": profitti, "rend_conto_pct": [p / capitale * 100 for p in profitti]})
    return SimpleNamespace(equity=equity, trades=trades, initial_capital=capitale)


def _equity_da(profitti_annui: dict[int, float], capitale: float = 1000.0) -> pd.Series:
    """Equity giornaliera SINTETICA che guadagna in modo lineare il profitto di ogni anno."""
    pezzi, livello = [], capitale
    for anno, profitto in profitti_annui.items():
        giorni = pd.bdate_range(f"{anno}-01-01", f"{anno}-12-31")
        pezzi.append(pd.Series(livello + np.linspace(profitto / len(giorni), profitto, len(giorni)), index=giorni))
        livello += profitto
    return pd.concat(pezzi)


def _esiti(tab: pd.DataFrame) -> dict[str, str]:
    return dict(zip(tab["verifica"].str[0], tab["esito"]))


def test_tutte_superate(cfg):
    anni = {2020: 50.0, 2021: 50.0, 2022: 50.0}
    profitti = [10.0] * 36 + [-5.0] * 6                 # 42 trade, PF = 360 / 30 = 12
    date = [f"{2020 + i % 3}-06-15" for i in range(42)]
    equity = _equity_da(anni)
    equity.iloc[100:110] -= 20.0      # piccolo calo (circa 2%): senza drawdown il rapporto non è calcolabile
    tab = minimum_checks(_risultato(profitti, date, equity), cfg)
    assert all_passed(tab) and tab.attrs["tutte_superate"]


def test_ogni_verifica_non_superata(cfg):
    # 1) pochi trade
    pochi = minimum_checks(_risultato([10.0] * 5 + [-1.0], ["2020-06-15"] * 6,
                                      _equity_da({2020: 50.0, 2021: 50.0})), cfg)
    assert _esiti(pochi)["1"] != SUPERATA
    # 2) e 3) rendimento negativo e profit factor < 1
    perde = minimum_checks(_risultato([5.0] * 10 + [-10.0] * 30, ["2020-06-15"] * 40,
                                      _equity_da({2020: -250.0})), cfg)
    assert _esiti(perde)["2"] != SUPERATA and _esiti(perde)["3"] != SUPERATA
    # 5) drawdown oltre il 25%: crollo del 40% e recupero
    giorni = pd.bdate_range("2020-01-01", "2022-12-31")
    valori = np.concatenate([np.full(300, 1000.0), np.full(300, 600.0), np.full(len(giorni) - 600, 1300.0)])
    crollo = minimum_checks(_risultato([10.0] * 40, ["2021-06-15"] * 40, pd.Series(valori, index=giorni)), cfg)
    assert _esiti(crollo)["5"] != SUPERATA
    # 6) concentrazione: un trade fa il 90% del profitto
    concentrato = minimum_checks(_risultato([900.0] + [5.0] * 30 + [-1.0] * 30, ["2020-06-15"] * 61,
                                            _equity_da({2020: 1000.0, 2021: 0.0, 2022: 0.0})), cfg)
    assert _esiti(concentrato)["6"] != SUPERATA
    # 6) un anno fa >= 100% del profitto anche con trade piccoli; 7) un solo anno positivo su tre
    anno_solo = minimum_checks(_risultato([10.0] * 40 + [-1.0] * 5,
                                          [f"{2020 + i % 3}-06-15" for i in range(45)],
                                          _equity_da({2020: 300.0, 2021: -50.0, 2022: -50.0})), cfg)
    assert _esiti(anno_solo)["6"] != SUPERATA and _esiti(anno_solo)["7"] != SUPERATA
    # 4) rendimento/drawdown sotto 0,5: +1% l'anno con un calo del 10%
    giorni = pd.bdate_range("2020-01-01", "2022-12-31")
    lento = pd.Series(np.linspace(1000, 1030, len(giorni)), index=giorni)
    lento.iloc[100:200] = 920.0
    basso = minimum_checks(_risultato([1.0] * 35 + [-0.1] * 5, ["2021-06-15"] * 40, lento), cfg)
    assert _esiti(basso)["4"] != SUPERATA


def test_non_calcolabile_vale_non_superata(cfg):
    piatta = pd.Series(1000.0, index=pd.bdate_range("2020-01-01", "2021-12-31"))
    vuoto = SimpleNamespace(equity=piatta, initial_capital=1000.0,
                            trades=pd.DataFrame(columns=["data_entrata", "data_uscita", "profitto_netto",
                                                         "rend_conto_pct"]))
    tab = minimum_checks(vuoto, cfg)
    esiti = _esiti(tab)
    assert esiti["3"] == NON_CALCOLABILE and esiti["4"] == NON_CALCOLABILE and esiti["7"] == NON_CALCOLABILE
    assert not all_passed(tab)


def test_profit_factor_senza_perdite_vale_superato(cfg):
    tab = minimum_checks(_risultato([10.0] * 40, [f"{2020 + i % 3}-06-15" for i in range(40)],
                                    _equity_da({2020: 130.0, 2021: 130.0, 2022: 140.0})), cfg)
    riga = tab[tab["verifica"].str.startswith("3")].iloc[0]
    assert riga["esito"] == SUPERATA and "nessuna perdita" in riga["nota"]
