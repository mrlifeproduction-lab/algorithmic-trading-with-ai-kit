"""Test del dimensionamento (prompt 10.1). Casi calcolati a mano, numeri ESEMPIO."""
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

from helpers import assert_no_lookahead  # noqa: E402
from tsystem.analysis.regimes import regime_table  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.portfolio.sizing import (AVVISO_PICCOLA, core_weight, sleeve_weight,  # noqa: E402
                                      target_weights, to_shares)
from tsystem.signals.rules import core_target  # noqa: E402


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    s = c["settings"]
    s["allocation"].update({"core_pct": 70, "sleeves_pct": 30, "max_sleeves": 3})
    s["sizing"].update({"vol_factor_on_core": False, "min_order_value": 50})
    c["risk"].update({"max_ticker_pct": 80, "max_risk_per_trade_pct": 0.5})
    c["strategies"] = {"core": {"id": "core", "state": "attiva",
                                "params": {"engine": "SPY", "safe": "IEF"}},
                       "sleeves": [{"id": "s1", "stop_pct": 5}, {"id": "s2", "stop_pct": 5},
                                   {"id": "s3", "stop_pct": 5}, {"id": "s4", "stop_pct": 5}]}
    return c


def test_core_motore_e_rifugio(cfg):
    # 70 / 100 = 0,70 sul ticker indicato dal target
    assert core_weight({"target": "engine", "valid": True}, cfg) == {"SPY": 0.70}
    assert core_weight({"target": "safe", "valid": True}, cfg) == {"IEF": 0.70}
    assert core_weight({"target": "safe", "valid": False}, cfg) == {}   # riscaldamento: liquidità


def test_core_con_fattore_volatilita(cfg):
    cfg["settings"]["sizing"]["vol_factor_on_core"] = True
    assert core_weight({"target": "engine", "valid": True}, cfg, 0.5) == {"SPY": pytest.approx(0.35)}


def test_satellite_calmo_e_volatile(cfg):
    # 0,30 / 3 × 1 × 1,0 = 0,10 ; tetto 0,5 / 5 = 0,10
    assert sleeve_weight(1, 1.0, 5, cfg) == pytest.approx(0.10)
    # giorno volatile: 0,10 × 0,5 = 0,05
    assert sleeve_weight(1, 0.5, 5, cfg) == pytest.approx(0.05)
    assert sleeve_weight(0, 1.0, 5, cfg) == 0.0
    assert sleeve_weight(1, np.nan, 5, cfg) == 0.0   # regime ignoto: nel dubbio non si opera


def test_tetto_perdita_massima(cfg):
    # stop 10%: tetto = 0,5 / 10 = 0,05 < 0,10
    assert sleeve_weight(1, 1.0, 10, cfg) == pytest.approx(0.05)


@pytest.mark.parametrize("stop", [None, 0, np.nan])
def test_stop_mancante_errore(cfg, stop):
    with pytest.raises(ValueError, match="senza stop"):
        sleeve_weight(1, 1.0, stop, cfg)


def _date(n=3):
    return pd.bdate_range("2023-01-02", periods=n)


def _regimi(tickers, fattore=1.0, n=3):
    return {t: pd.DataFrame({"size_factor": [fattore] * n}, index=_date(n)) for t in tickers}


def test_somma_mai_oltre_uno(cfg):
    # core 0,70 + 4 satelliti × 0,10 = 1,10 → ridotto in proporzione a 1
    ct = pd.DataFrame({"target": ["engine"] * 3, "valid": [True] * 3}, index=_date())
    segnali = {f"s{i}": {t: pd.Series(1, index=_date())} for i, t in enumerate(["QQQ", "IWM", "DIA", "XLK"], 1)}
    r = target_weights(ct, segnali, _regimi(["SPY", "QQQ", "IWM", "DIA", "XLK"]), cfg)
    totale = r["aggregate"].sum(axis=1)
    assert (totale <= 1 + 1e-12).all()
    assert totale.iloc[0] == pytest.approx(1.0)
    assert r["aggregate"].iloc[0]["SPY"] == pytest.approx(0.70 / 1.10)
    assert any("oltre 1" in m for m in r["messaggi"])


def test_ticker_condiviso_e_tetto(cfg):
    # SPY: core 0,70 + satellite 0,10 = 0,80 = tetto (80%) → invariato
    ct = pd.DataFrame({"target": ["engine"] * 3, "valid": [True] * 3}, index=_date())
    segnali = {"s1": {"SPY": pd.Series(1, index=_date())}}
    r = target_weights(ct, segnali, _regimi(["SPY"]), cfg)
    assert r["aggregate"].iloc[0]["SPY"] == pytest.approx(0.80)
    assert any("si sommano" in m for m in r["messaggi"])
    # tetto 60%: 0,80 → 0,60; componenti ridotte in proporzione (0,525 e 0,075)
    cfg["risk"]["max_ticker_pct"] = 60
    r = target_weights(ct, segnali, _regimi(["SPY"]), cfg)
    assert r["aggregate"].iloc[0]["SPY"] == pytest.approx(0.60)
    assert r["core"].iloc[0]["SPY"] == pytest.approx(0.525)
    assert r["sleeves"]["s1"].iloc[0]["SPY"] == pytest.approx(0.075)


def test_satellite_con_due_ticker_resta_nella_quota(cfg):
    segnali = {"s1": {"QQQ": pd.Series(1, index=_date()), "IWM": pd.Series(1, index=_date())}}
    r = target_weights(None, segnali, _regimi(["QQQ", "IWM"]), cfg)
    assert r["sleeves"]["s1"].iloc[0].sum() == pytest.approx(0.10)


def test_azioni_per_difetto(cfg):
    # 0,70 × 10.000 / 400 = 17,5 → 17 azioni, valore 6.800, liquidità 3.200
    t = to_shares({"SPY": 0.70}, {"SPY": 400.0}, 10_000, cfg)
    assert t.loc[0, "azioni"] == 17
    assert t.loc[0, "valore"] == pytest.approx(6800)
    assert t.attrs["liquidita"] == pytest.approx(3200)


def test_esempio_didattico(cfg):
    # satellite calmo 0,10 e volatile 0,05 su 10.000 a prezzo 95: 10 e 5 azioni
    assert to_shares({"X": sleeve_weight(1, 1.0, 5, cfg)}, {"X": 95.0}, 10_000, cfg).loc[0, "azioni"] == 10
    assert to_shares({"X": sleeve_weight(1, 0.5, 5, cfg)}, {"X": 95.0}, 10_000, cfg).loc[0, "azioni"] == 5


def test_posizione_troppo_piccola(cfg):
    # 0,05 × 1.000 = 50 < prezzo 600 → 0 azioni; avviso, nessun arrotondamento per eccesso
    t = to_shares({"XYZ": 0.05}, {"XYZ": 600.0}, 1_000, cfg)
    assert t.loc[0, "azioni"] == 0 and t.loc[0, "avviso"] == AVVISO_PICCOLA
    # 0,05 × 1.000 / 40 = 1,25 → 1 azione = 40 < 50 minimo → non aperta
    t = to_shares({"ABC": 0.05}, {"ABC": 40.0}, 1_000, cfg)
    assert t.loc[0, "azioni"] == 0 and t.loc[0, "avviso"] == AVVISO_PICCOLA
    assert t.attrs["liquidita"] == pytest.approx(1_000)


def test_prezzo_mancante_errore(cfg):
    with pytest.raises(ValueError, match="prezzo mancante"):
        to_shares({"SPY": 0.5}, {}, 10_000, cfg)


def _serie_prezzi(n=400):
    rng = np.random.default_rng(7)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.012, n)))
    idx = pd.bdate_range("2020-01-01", periods=n)
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": 1e6}, index=idx)


def _pipeline(cfg):
    def f(df: pd.DataFrame) -> pd.DataFrame:
        sicuro = df.assign(close=100.0)
        ct = core_target(df, sicuro, cfg)
        reg = regime_table(df, cfg)
        segnale = (df["close"] > df["close"].rolling(20).mean()).astype(int)
        r = target_weights(ct, {"s1": {"SPY": segnale}}, {"SPY": reg, "IEF": regime_table(sicuro, cfg)}, cfg)
        return r["aggregate"]
    return f


def test_invarianza_e_nessun_lookahead(cfg):
    df = _serie_prezzi()
    f = _pipeline(cfg)
    pd.testing.assert_frame_equal(f(df), f(df))
    date = df.index[np.sort(np.random.default_rng(1).choice(len(df), 30, replace=False))]
    assert_no_lookahead(f, df, date)
