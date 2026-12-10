"""Test anti look-ahead dei segnali (prompt 9.2).

Look-ahead = usare, senza volerlo, un dato del futuro. Metodo: calcolo sulla serie intera
e sulla serie TAGLIATA a una data; alla data i valori devono essere identici.
Serie SINTETICHE generate qui con semi fissi: con trend e rumore, laterale, con un crollo.

Eccezione dichiarata: forward_return guarda avanti per costruzione (è un RISULTATO futuro
usato solo negli studi descrittivi) e non è mai un segnale: per questo non è testata qui.
"""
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
from tsystem.analysis.regimes import regime_table, trend_regime, volatility_regime  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.signals import indicators as ind  # noqa: E402
from tsystem.signals.rules import breakout_signal, core_target, dip_buy_signal  # noqa: E402
from tsystem.strategies.registry import load_strategies  # noqa: E402

N = 500
DIP = {"rsi_period": 2, "entry_below": 15, "exit_above": 70, "trend_sma": 50, "max_hold_days": 10}
BRK = {"breakout_lookback": 30, "exit_lookback": 15, "trend_sma": 50}


def _ohlc(close: np.ndarray, seme: int) -> pd.DataFrame:
    rng = np.random.default_rng(seme)
    c = pd.Series(close, index=pd.Index(pd.bdate_range("2016-01-04", periods=len(close)), name="date"))
    apertura = c.shift(1).fillna(c.iloc[0]) * (1 + rng.normal(0, 0.003, len(c)))
    alto = np.maximum(c, apertura) * (1 + np.abs(rng.normal(0, 0.004, len(c))))
    basso = np.minimum(c, apertura) * (1 - np.abs(rng.normal(0, 0.004, len(c))))
    return pd.DataFrame({"open": apertura, "high": alto, "low": basso, "close": c, "volume": 1e6})


def _serie(tipo: str) -> pd.DataFrame:
    rng = np.random.default_rng({"trend": 1, "laterale": 2, "crollo": 3}[tipo])
    if tipo == "trend":
        r = rng.normal(0.0006, 0.011, N)
    elif tipo == "laterale":
        r = rng.normal(0, 0.01, N) - 0.05 * (np.sin(np.arange(N) / 15))  * 0.01
    else:
        r = rng.normal(0.0004, 0.01, N)
        r[300:315] = -0.04
    return _ohlc(100 * np.cumprod(1 + r), seme=10)


SERIE = {t: _serie(t) for t in ("trend", "laterale", "crollo")}


def _date(df: pd.DataFrame) -> pd.DatetimeIndex:
    """40 date con seme fisso: vicine al riscaldamento, distribuite lungo la serie e vicine alla fine."""
    rng = np.random.default_rng(42)
    pos = set(rng.choice(np.arange(55, N - 5), size=34, replace=False).tolist())
    pos |= {50, 52, 54, N - 3, N - 2, N - 1}
    return df.index[sorted(pos)]


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["settings"]["regimes"].update(trend_sma=50, vol_lookback=10, vol_baseline_lookback=30)
    c["strategies"] = {
        "core": {"engine": "SPY", "safe": "TLT", "trend_sma": 50, "trend_buffer_pct": 0.5, "state": "candidata"},
        "sleeves": [
            {"id": "dip_prova", "type": "dip_buy", "tickers": ["SPY"], "params": DIP, "stop_pct": 5,
             "enabled": False, "state": "candidata"},
            {"id": "brk_prova", "type": "breakout", "tickers": ["QQQ"], "params": BRK, "stop_pct": 8,
             "enabled": False, "state": "candidata"},
        ]}
    return c


INDICATORI = {
    "sma": lambda d: ind.sma(d["close"], 20),
    "ema": lambda d: ind.ema(d["close"], 20),
    "rsi": lambda d: ind.rsi(d["close"], 14),
    "atr": lambda d: ind.atr(d["high"], d["low"], d["close"], 14),
    "rolling_max": lambda d: ind.rolling_max(d["close"], 20),
    "rolling_min": lambda d: ind.rolling_min(d["close"], 20),
    "roc": lambda d: ind.roc(d["close"], 20),
    "rolling_vol": lambda d: ind.rolling_vol(d["close"].pct_change(), 20),
    "is_new_high": lambda d: ind.is_new_high(d["close"], 20).astype(float),
}


@pytest.mark.parametrize("tipo", SERIE)
@pytest.mark.parametrize("nome", INDICATORI)
def test_indicatori_senza_lookahead(tipo: str, nome: str) -> None:
    df = SERIE[tipo]
    assert_no_lookahead(INDICATORI[nome], df, _date(df))


@pytest.mark.parametrize("tipo", SERIE)
def test_regimi_senza_lookahead(tipo: str, cfg: dict) -> None:
    df = SERIE[tipo]
    assert_no_lookahead(lambda d: trend_regime(d["close"], 50, 0.5), df, _date(df))
    assert_no_lookahead(lambda d: volatility_regime(d["close"], 10, 30), df, _date(df))
    assert_no_lookahead(lambda d: regime_table(d, cfg), df, _date(df))


@pytest.mark.parametrize("tipo", SERIE)
def test_segnali_senza_lookahead(tipo: str, cfg: dict) -> None:
    df = SERIE[tipo]
    rifugio = SERIE["laterale"]
    assert_no_lookahead(lambda d: dip_buy_signal(d, DIP), df, _date(df))
    assert_no_lookahead(lambda d: breakout_signal(d, BRK), df, _date(df))
    assert_no_lookahead(lambda d: core_target(d, rifugio.loc[d.index], cfg), df, _date(df))


def test_strategie_del_registro_senza_lookahead(cfg: dict) -> None:
    core, satelliti = load_strategies(cfg)
    df = SERIE["trend"]
    for s in satelliti:  # anche spente: force=True solo per il test di calcolo
        ticker = s.info["tickers"][0]
        assert_no_lookahead(lambda d, s=s, t=ticker: s.signals({t: d}, force=True)[t], df, _date(df))
    assert_no_lookahead(lambda d: core.signals({"SPY": d, "TLT": SERIE["laterale"].loc[d.index]}), df, _date(df))


# ------------------------------------------------------------------ test della guardia
def _sbagliata_shift(d: pd.DataFrame) -> pd.Series:
    return d["close"].shift(-1)  # usa il prezzo di DOMANI


def _sbagliata_centrata(d: pd.DataFrame) -> pd.Series:
    return d["close"].rolling(11, center=True).mean()  # finestra centrata: metà nel futuro


def _sbagliata_massimo_totale(d: pd.DataFrame) -> pd.Series:
    return (d["close"] >= d["close"].max() * 0.9).astype(int)  # massimo dell'INTERA serie


@pytest.mark.parametrize("funzione", [_sbagliata_shift, _sbagliata_centrata, _sbagliata_massimo_totale])
def test_la_guardia_rifiuta_le_funzioni_sbagliate(funzione) -> None:
    df = SERIE["trend"]
    with pytest.raises(AssertionError, match="Look-ahead"):
        assert_no_lookahead(funzione, df, _date(df))


# ------------------------------------------------------------------ test del veleno
@pytest.mark.parametrize("nome,funzione", [
    ("dip_buy", lambda d: dip_buy_signal(d, DIP)),
    ("breakout", lambda d: breakout_signal(d, BRK)),
])
def test_veleno_dopo_la_data(nome: str, funzione) -> None:
    df = SERIE["crollo"]
    data = df.index[350]
    avvelenata = df.copy()
    avvelenata.loc[avvelenata.index > data, ["open", "high", "low", "close"]] *= 1000
    pd.testing.assert_frame_equal(funzione(df).loc[:data], funzione(avvelenata).loc[:data])


def test_veleno_core(cfg: dict) -> None:
    df, rifugio = SERIE["crollo"], SERIE["laterale"]
    data = df.index[350]
    avvelenata = df.copy()
    avvelenata.loc[avvelenata.index > data, "close"] *= 1000
    pd.testing.assert_frame_equal(core_target(df, rifugio, cfg).loc[:data],
                                  core_target(avvelenata, rifugio, cfg).loc[:data])


# ------------------------------------------------------------------ test di tempistica
def test_segnale_di_t_non_dipende_da_apertura_massimo_minimo_di_t_piu_1() -> None:
    df = SERIE["trend"].copy()
    t = df.index[400]
    domani = df.index[401]
    modificata = df.copy()
    modificata.loc[domani, ["open", "high", "low"]] = [1.0, 9999.0, 0.5]
    for funzione in (lambda d: dip_buy_signal(d, DIP), lambda d: breakout_signal(d, BRK)):
        assert funzione(df).loc[t].equals(funzione(modificata).loc[t])
