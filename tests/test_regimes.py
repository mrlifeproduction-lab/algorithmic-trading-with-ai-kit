"""Test dei regimi (prompt 7.1). Serie SINTETICHE generate qui, con semi fissi."""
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
from tsystem.analysis.asset_study import volatility_state  # noqa: E402
from tsystem.analysis.regimes import (build_regimes, regime_summary, regime_table,  # noqa: E402
                                      trend_regime, volatility_regime)
from tsystem.config.config import load_config  # noqa: E402

N_MEDIA, VOL, BASE = 20, 10, 40


def _df(close: np.ndarray) -> pd.DataFrame:
    date = pd.bdate_range("2018-01-01", periods=len(close))
    c = pd.Series(close, index=pd.Index(date, name="date"))
    return pd.DataFrame({"open": c, "high": c * 1.001, "low": c * 0.999, "close": c, "volume": 1e6})


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["settings"]["regimes"].update(trend_sma=N_MEDIA, vol_lookback=VOL, vol_baseline_lookback=BASE,
                                    volatile_size_factor=0.5, trend_buffer_pct=0.0)
    return c


def _rumore(seme: int = 4, n: int = 600) -> pd.DataFrame:
    rng = np.random.default_rng(seme)
    return _df(100 * np.cumprod(1 + rng.normal(0.0003, 0.012, n)))


def test_serie_crescente_up_e_decrescente_down() -> None:
    su = trend_regime(pd.Series(np.linspace(50, 150, 100)), N_MEDIA)
    giu = trend_regime(pd.Series(np.linspace(150, 50, 100)), N_MEDIA)
    assert su.iloc[:N_MEDIA - 1].isna().all()  # riscaldamento mancante
    assert (su.iloc[N_MEDIA:] == "up").all()
    assert (giu.iloc[N_MEDIA:] == "down").all()


def test_passaggio_sopra_e_sotto_la_media() -> None:
    prezzi = np.r_[np.linspace(100, 120, 60), np.linspace(120, 90, 60)]
    stato = trend_regime(pd.Series(prezzi), N_MEDIA)
    assert stato.iloc[59] == "up" and stato.iloc[-1] == "down"
    assert (stato.dropna() != stato.dropna().shift()).iloc[1:].sum() == 1  # un solo cambio


def test_fascia_riduce_i_cambi() -> None:
    oscillante = pd.Series(100 + 2 * np.sin(np.arange(400) / 3) + np.random.default_rng(2).normal(0, 0.5, 400))

    def cambi(s: pd.Series) -> int:
        s = s.dropna()
        return int((s != s.shift()).iloc[1:].sum())

    senza = cambi(trend_regime(oscillante, N_MEDIA, 0.0))
    con = cambi(trend_regime(oscillante, N_MEDIA, 1.0))
    assert con < senza


def test_da_calmo_a_volatile() -> None:
    rng = np.random.default_rng(8)
    rendimenti = np.r_[rng.normal(0, 0.003, 200), rng.normal(0, 0.03, 60)]
    stato = volatility_regime(pd.Series(100 * np.cumprod(1 + rendimenti)), VOL, BASE)
    assert stato.iloc[: VOL + BASE].isna().all()  # riscaldamento
    assert stato.iloc[190] == "calm" or stato.iloc[150] == "calm"
    assert stato.iloc[215] == "volatile"


def test_size_factor_e_valid(cfg: dict) -> None:
    tab = regime_table(_rumore(), cfg)
    assert set(tab["size_factor"].dropna().unique()) <= {0.5, 1.0}
    assert (tab.loc[tab["vol"] == "volatile", "size_factor"] == 0.5).all()
    assert (tab.loc[tab["vol"] == "calm", "size_factor"] == 1.0).all()
    assert (tab["valid"] == (tab["trend"].notna() & tab["vol"].notna())).all()


def test_coerenza_con_lo_studio_degli_asset() -> None:
    close = _rumore()["close"]
    regime = volatility_regime(close, VOL, BASE)
    studio = volatility_state(close, VOL, BASE)
    noto = studio.notna().to_numpy()
    assert (regime.notna().to_numpy() == noto).all()
    assert ((regime[noto] == "volatile").to_numpy() == studio[noto].astype(bool).to_numpy()).all()


def test_riepilogo(cfg: dict) -> None:
    tab = regime_table(_rumore(), cfg)
    ris = regime_summary(tab, pd.Series(True, index=tab.index))
    assert ris["pct_up"] + ris["pct_down"] == pytest.approx(100)
    assert ris["pct_calm"] + ris["pct_volatile"] == pytest.approx(100)
    assert ris["cambi_trend_anno"] >= 0


# ------------------------------------------------------------------ assenza di look-ahead
DATE_CAMPIONE = slice(60, 600, 15)  # 36 date, oltre il riscaldamento


def test_trend_senza_lookahead() -> None:
    df = _rumore()
    assert_no_lookahead(lambda d: trend_regime(d["close"], N_MEDIA, 0.5), df, df.index[DATE_CAMPIONE])


def test_volatilita_senza_lookahead() -> None:
    df = _rumore()
    assert_no_lookahead(lambda d: volatility_regime(d["close"], VOL, BASE), df, df.index[DATE_CAMPIONE])


def test_tabella_senza_lookahead(cfg: dict) -> None:
    df = _rumore()
    assert_no_lookahead(lambda d: regime_table(d, cfg), df, df.index[DATE_CAMPIONE])


def test_il_controllo_scopre_il_lookahead() -> None:
    """Il controllo stesso deve fallire su una funzione che guarda avanti."""
    df = _rumore()
    with pytest.raises(AssertionError, match="Look-ahead"):
        assert_no_lookahead(lambda d: d["close"].shift(-1), df, df.index[DATE_CAMPIONE])


def test_build_regimes_non_supera_selection_end(cfg: dict) -> None:
    df = _rumore(n=700)
    cfg["settings"]["universe"]["study_tickers"] = ["AAA"]
    cfg["settings"]["windows"].update(selection_start=str(df.index[100].date()),
                                      selection_end=str(df.index[500].date()),
                                      lock_start=str(df.index[501].date()))

    def maschera(d: pd.DataFrame, c: dict) -> pd.Series:
        return pd.Series(d.index >= df.index[100], index=d.index)

    tabelle, sintesi, recenti = build_regimes(cfg, loader=lambda t, c: df, mask_fn=maschera)
    assert tabelle["AAA"].index.max() == df.index[500]
    assert recenti.loc["AAA", "data"] == df.index[500].date()
