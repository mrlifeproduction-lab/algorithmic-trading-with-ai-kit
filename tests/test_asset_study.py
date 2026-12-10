"""Test dello studio degli asset (prompt 6.1).

Tutte le serie sono SINTETICHE, generate qui con semi fissi: nessun dato di mercato reale.
I parametri sono ridotti rispetto alla configurazione per avere serie brevi e test veloci.
"""
from __future__ import annotations

import copy
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.analysis import asset_study as st  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.signals.indicators import sma  # noqa: E402

P: dict[str, Any] = {
    "trend_sma": 20, "vol_lookback": 10, "vol_baseline_lookback": 40,
    "benchmark": "BEN", "high_lookback": 10, "momentum_horizon": 5, "drop_days": 3,
    "drop_vol_lookback": 20, "drop_vol_mult": 1.5, "reversion_horizon": 3,
    "min_events_momentum": 10, "min_events_reversion": 10, "min_ratio": 1.0,
    "min_days_per_regime": 30, "defensive_max_corr": 0.5, "periods_per_year": 252,
}
N = 1500
DATE = pd.bdate_range("2015-01-01", periods=N)


def _df(close: np.ndarray, date: pd.DatetimeIndex = DATE) -> pd.DataFrame:
    """Barre sintetiche: open/high/low coerenti con la chiusura, volume costante."""
    c = pd.Series(close, index=date, name="close")
    return pd.DataFrame({"open": c, "high": c * 1.001, "low": c * 0.999, "close": c, "volume": 1e6},
                        index=pd.Index(date, name="date"))


def _tutta(df: pd.DataFrame) -> pd.Series:
    return pd.Series(True, index=df.index)


def _serie_piantata(seme: int, tipo: str, P: dict[str, Any] = P) -> np.ndarray:
    """Prezzo costruito giorno per giorno; con tipo 'momentum' o 'rimbalzo' si pianta un effetto."""
    rng = np.random.default_rng(seme)
    prezzi = [100.0]
    extra = np.zeros(N + 10)
    for t in range(1, N):
        prezzi.append(prezzi[-1] * (1 + 0.0004 + rng.normal(0, 0.01) + extra[t]))
        serie = np.array(prezzi)
        if len(serie) <= P["trend_sma"]:
            continue
        sopra = serie[-1] > serie[-P["trend_sma"]:].mean()
        if tipo == "momentum" and sopra and serie[-1] >= serie[-P["high_lookback"]:].max():
            extra[t + 1: t + 1 + P["momentum_horizon"]] = 0.004
        if tipo == "rimbalzo" and sopra and len(serie) > P["drop_vol_lookback"] + 1:
            rend = np.diff(serie[-P["drop_vol_lookback"] - 1:]) / serie[-P["drop_vol_lookback"] - 1:-1]
            soglia = -P["drop_vol_mult"] * rend.std(ddof=1) * math.sqrt(P["drop_days"])
            if serie[-1] / serie[-1 - P["drop_days"]] - 1 <= soglia:
                extra[t + 1: t + 1 + P["reversion_horizon"]] = 0.008
    return np.array(prezzi)


def test_momentum_piantato_riconosciuto() -> None:
    df = _df(_serie_piantata(7, "momentum"))
    assert st.momentum_behavior(df["close"], _tutta(df), P)["etichetta"] == "sì"


def test_rimbalzo_piantato_riconosciuto() -> None:
    # soglia del calo più bassa solo in questo test, per avere abbastanza eventi su 1500 sedute
    p_rev = {**P, "drop_vol_mult": 1.0}
    df = _df(_serie_piantata(11, "rimbalzo", p_rev))
    ris = st.reversion_behavior(df["close"], _tutta(df), p_rev)
    assert ris["etichetta"] == "sì", ris


def test_rumore_puro_raramente_da_si() -> None:
    """Test STATISTICO (non deterministico per natura), reso ripetibile con 20 semi fissi.

    Su puro rumore la quota di «sì» deve restare contenuta: al massimo il 30% dei semi.
    """
    semi = range(100, 120)
    si_mom = si_rev = 0
    for seme in semi:
        df = _df(_serie_piantata(seme, "nessuno"))
        si_mom += st.momentum_behavior(df["close"], _tutta(df), P)["etichetta"] == "sì"
        si_rev += st.reversion_behavior(df["close"], _tutta(df), P)["etichetta"] == "sì"
    assert si_mom / len(semi) <= 0.30
    assert si_rev / len(semi) <= 0.30


def test_eventi_ravvicinati_eliminati() -> None:
    eventi = pd.Series([True, True, True, False, False, False, True, True, False, True])
    tenuti = st.thin_events(eventi, 3)
    assert list(tenuti[tenuti].index) == [0, 6]  # 1,2 entro 3 sedute da 0; 7,9 entro 3 da 6


def test_dati_insufficienti_con_pochi_eventi() -> None:
    df = _df(_serie_piantata(3, "momentum")[:60], DATE[:60])
    assert st.momentum_behavior(df["close"], _tutta(df), P)["etichetta"] == "dati insufficienti"
    assert st.label_behavior(5, 0.1, 9.0, 10, 1.0) == "dati insufficienti"
    assert st.label_behavior(20, 0.1, 0.5, 10, 1.0) == "incerto"
    assert st.label_behavior(20, -0.1, 9.0, 10, 1.0) == "no"


def test_stato_di_trend_applicato_al_giorno_successivo() -> None:
    """Il rendimento di DOMANI dipende dallo stato di OGGI: il divario deve vederlo.

    Se lo studio usasse per errore il rendimento dello stesso giorno, i segni non
    sarebbero quelli piantati; verifichiamo anche il valore con un calcolo a mano.
    """
    rng = np.random.default_rng(5)
    prezzi = [100.0 + rng.normal(0, 1) for _ in range(P["trend_sma"])]
    for _ in range(N - P["trend_sma"]):
        sopra = prezzi[-1] > np.mean(prezzi[-P["trend_sma"]:])
        prezzi.append(prezzi[-1] * (1 + (0.004 if sopra else -0.004) + rng.normal(0, 0.01)))
    df = _df(np.array(prezzi))
    ris = st.trend_gap(df["close"], _tutta(df), P)
    assert ris["rend_ann_sopra"] > 0 > ris["rend_ann_sotto"]

    close = df["close"]
    media = sma(close, P["trend_sma"])
    domani = close.pct_change().shift(-1)
    validi = media.notna() & domani.notna()
    atteso = domani[validi & (close > media)].mean() * 252
    assert math.isclose(ris["rend_ann_sopra"], atteso)


def test_asset_difensivo_costruito_ad_hoc() -> None:
    rng = np.random.default_rng(21)
    r_ben = rng.normal(0, 0.01, N)
    r_asset = -0.6 * r_ben + 0.002 + rng.normal(0, 0.003, N)
    ben = _df(100 * np.cumprod(1 + r_ben))
    asset = _df(100 * np.cumprod(1 + r_asset))
    ris = st.defensive_behavior(asset["close"], ben["close"], _tutta(asset), P)
    assert ris["difensivo"] == "difensivo"
    assert ris["corr_benchmark_giu"] < 0
    ris_ben = st.defensive_behavior(ben["close"], ben["close"], _tutta(ben), P)
    assert ris_ben["difensivo"] == "non difensivo"  # correlazione 1 con se stesso


# ------------------------------------------------------------ studio completo e futuro avvelenato
def _cfg_sintetica() -> dict[str, Any]:
    cfg = copy.deepcopy(load_config(RADICE))
    s = cfg["settings"]
    s["universe"]["study_tickers"] = ["BEN", "AAA", "BBB"]
    s["windows"].update(selection_start=str(DATE[300].date()), selection_end=str(DATE[1200].date()),
                        lock_start=str(DATE[1201].date()))
    s["regimes"] = {k: P[k] for k in ("trend_sma", "vol_lookback", "vol_baseline_lookback")}
    s["asset_study"] = {k: v for k, v in P.items() if k not in s["regimes"]}
    return cfg


def _dati_sintetici(avvelena: bool) -> dict[str, pd.DataFrame]:
    dati = {"BEN": _serie_piantata(31, "nessuno"), "AAA": _serie_piantata(32, "momentum"),
            "BBB": _serie_piantata(33, "rimbalzo")}
    if avvelena:  # valori ASSURDI dopo selection_end: non devono cambiare nulla
        for nome in dati:
            dati[nome] = dati[nome].copy()
            dati[nome][1201:] = np.where(np.arange(N - 1201) % 2, 1e9, 1e-3)
    return {t: _df(v) for t, v in dati.items()}


def _maschera(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.Series:
    w = cfg["settings"]["windows"]
    return pd.Series((df.index >= pd.Timestamp(w["selection_start"])) &
                     (df.index <= pd.Timestamp(w["selection_end"])), index=df.index)


def _esegui(avvelena: bool):
    dati = _dati_sintetici(avvelena)
    return st.run_asset_study(_cfg_sintetica(), loader=lambda t, c: dati[t], mask_fn=_maschera)


def test_nessuna_lettura_del_futuro_con_valori_avvelenati() -> None:
    puliti, corr_p, giu_p, _ = _esegui(avvelena=False)
    avvelenati, corr_a, giu_a, _ = _esegui(avvelena=True)
    pd.testing.assert_frame_equal(puliti, avvelenati)
    pd.testing.assert_frame_equal(corr_p, corr_a)
    pd.testing.assert_frame_equal(giu_p, giu_a)


def test_studio_completo_struttura() -> None:
    tabella, corr, corr_giu, avvisi = _esegui(avvelena=False)
    assert list(tabella.index) == ["BEN", "AAA", "BBB"]
    assert tabella.loc["BEN", "difensivo"] == "benchmark"
    assert tabella["etichetta"].notna().all()
    assert tabella["descrizione"].str.startswith("Nella finestra di selezione:").all()
    assert np.allclose(np.diag(corr.to_numpy()), 1.0)
    assert corr_giu.shape == corr.shape
    assert avvisi == []


def test_ticker_senza_dati_saltato_con_avviso() -> None:
    dati = _dati_sintetici(False)
    del dati["BBB"]

    def loader(t: str, c: dict) -> pd.DataFrame:
        if t not in dati:
            raise FileNotFoundError(f"{t}.csv")
        return dati[t]

    tabella, _, _, avvisi = st.run_asset_study(_cfg_sintetica(), loader=loader, mask_fn=_maschera)
    assert "BBB" not in tabella.index
    assert any("BBB" in a for a in avvisi)
