"""Test del walk-forward a parametri fissi (prompt 12.4). Dati e strategie SINTETICI dichiarati tali."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "tests"))

from test_neighbors import EVENTI, FUNZIONI, N_GIORNI, PREZZI, PRIMO, SEGNALI, _scheda, cfg, radice  # noqa: E402,F401
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.backtest.funnel import gates  # noqa: E402
from tsystem.backtest.walkforward import _senza_segnali_vecchi, segments, walkforward_test  # noqa: E402

SCHEDA = _scheda("collina", {"h": 5})


def _wf(cfg, radice, prezzi=PREZZI, scheda=SCHEDA, funzioni=FUNZIONI):
    return walkforward_test(scheda, cfg, {"TST": prezzi}, funzioni, radice=radice)


def test_tratti_consecutivi_che_coprono_la_finestra(cfg):
    cfg["settings"]["windows"].update(selection_start="2021-01-01", selection_end="2024-12-31")
    tratti, nota = segments(cfg)
    assert len(tratti) == 8 and nota is None
    assert tratti[0][0] == pd.Timestamp("2021-01-01") and tratti[-1][1] == pd.Timestamp("2024-12-31")
    for (_, fine), (inizio, _) in zip(tratti, tratti[1:]):
        assert inizio == fine + pd.Timedelta(days=1)      # consecutivi, nessuna sovrapposizione


def test_ultimo_tratto_incompleto_scartato(cfg):
    cfg["settings"]["windows"].update(selection_start="2021-01-01", selection_end="2022-10-31")
    tratti, nota = segments(cfg)
    assert len(tratti) == 3 and "incompleto" in nota


def test_vantaggio_stabile_superato(cfg, radice):
    out = _wf(cfg, radice)
    assert out["esito"] == "superato" and out["valutabili"] >= 4


def test_vantaggio_solo_nel_primo_anno(cfg, radice):
    # SINTETICO: vantaggio +0,4% al giorno dopo gli eventi del primo anno; dopo si inverte (−0,3%)
    extra = np.zeros(N_GIORNI)
    for e in EVENTI:
        extra[e + 1:e + 6] += 0.004 if e < PRIMO + 260 else -0.003
    prezzi = sy._serie(N_GIORNI, 0.01, 5, 0.0, extra)
    out = _wf(cfg, radice, prezzi)
    assert out["esito"] == "non superato"
    assert out["tabella"].iloc[:2]["esito"].eq("superato").all()


def test_tratti_con_pochi_trade_non_valutabili(cfg, radice):
    cfg["settings"]["walkforward"]["min_trades_per_segment"] = 50
    out = _wf(cfg, radice)
    assert (out["tabella"]["esito"] == "non valutabile").all()
    assert out["esito"] == "non superato: dati insufficienti"


def test_dati_insufficienti(cfg, radice):
    inizio = PREZZI.index[PRIMO]
    cfg["settings"]["windows"].update(selection_start=str(inizio.date()),
                                      selection_end=str((inizio + pd.DateOffset(months=18)).date()))
    out = _wf(cfg, radice)
    assert out["valutabili"] < 4 and out["esito"] == "non superato: dati insufficienti"


def test_veleno_dopo_il_tratto(cfg, radice):
    base = _wf(cfg, radice)
    fine_terzo = pd.Timestamp(base["tabella"].iloc[2]["fine"])
    avvelenati = PREZZI.copy()
    avvelenati.loc[avvelenati.index > fine_terzo, ["open", "high", "low", "close"]] *= 7.0
    dopo = _wf(cfg, radice, avvelenati)
    colonne = ["trade", "rendimento_netto_pct", "drawdown_max_pct", "esito"]
    pd.testing.assert_frame_equal(base["tabella"].iloc[:3][colonne], dopo["tabella"].iloc[:3][colonne])


def test_segnale_acceso_prima_del_tratto_non_apre(cfg):
    giorno = SEGNALI.index[EVENTI[10] + 1]                  # il giorno dopo un evento: segnale già acceso
    avvolta = _senza_segnali_vecchi(FUNZIONI["collina"], giorno)
    s = avvolta(PREZZI, {"h": 5})["signal"]
    originale = FUNZIONI["collina"](PREZZI, {"h": 5})["signal"]
    assert originale.loc[giorno] > 0 and s.loc[giorno] == 0
    successivo = SEGNALI.index[EVENTI[11]]
    assert s.loc[successivo] == originale.loc[successivo] == 1     # il segnale nuovo vale normalmente


def test_rifiuto_senza_collaudo(cfg, tmp_path):
    with pytest.raises(BacktesterNonCollaudato):
        _wf(cfg, tmp_path)


def test_g4_registrato_nell_imbuto():
    g4 = [g for g in gates() if g.codice == "G4"][0]
    assert g4.nome == "walk-forward" and g4.funzione.__name__ == "_g4"
