"""Test di indicatori, segnali, strategie e registro (prompt 9.1).

Serie SINTETICHE scritte a mano: nessun dato di mercato reale.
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

from tsystem.config.config import load_config  # noqa: E402
from tsystem.signals.indicators import atr, ema, roc, rolling_max, rolling_min, rsi  # noqa: E402
from tsystem.signals.rules import breakout_signal, core_target, dip_buy_signal  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402
from tsystem.strategies.sleeves import SleeveStrategy  # noqa: E402


def _df(prezzi: list[float]) -> pd.DataFrame:
    c = pd.Series(prezzi, index=pd.Index(pd.bdate_range("2022-01-03", periods=len(prezzi)), name="date"),
                  dtype=float)
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1e6})


# ------------------------------------------------------------------ indicatori calcolati a mano
def test_rsi_2_giorni_a_mano() -> None:
    # Prezzi 10, 11, 12, 11, 10, 11 → variazioni +1, +1, -1, -1, +1
    # Prima media (variazioni 1 e 2): rialzi (1+1)/2 = 1, ribassi 0 → RSI 100
    # Giorno 3: rialzi 1 + (0-1)/2 = 0.5;  ribassi 0 + (1-0)/2 = 0.5   → RS 1    → RSI 50
    # Giorno 4: rialzi 0.5 + (0-0.5)/2 = 0.25; ribassi 0.5 + (1-0.5)/2 = 0.75 → RS 1/3 → RSI 25
    # Giorno 5: rialzi 0.25 + (1-0.25)/2 = 0.625; ribassi 0.75 + (0-0.75)/2 = 0.375 → RS 5/3 → RSI 62.5
    valori = rsi(pd.Series([10, 11, 12, 11, 10, 11.0]), 2)
    assert valori.iloc[:2].isna().all()
    assert np.allclose(valori.iloc[2:].to_numpy(), [100, 50, 25, 62.5])


def test_ema_a_mano() -> None:
    # n=3, alpha = 2/(3+1) = 0.5. Avvio: media di 10, 11, 12 = 11.
    # 11 + 0.5·(11-11) = 11;  11 + 0.5·(10-11) = 10.5
    valori = ema(pd.Series([10, 11, 12, 11, 10.0]), 3)
    assert valori.iloc[:2].isna().all()
    assert np.allclose(valori.iloc[2:].to_numpy(), [11, 11, 10.5])


def test_atr_a_mano() -> None:
    # Giorno 1: max(12-10, |12-10|, |10-10|) = 2; giorno 2: max(2, |13-11|, |11-11|) = 2;
    # giorno 3: max(12-9, |12-12|, |9-12|) = 3. ATR n=2: avvio (2+2)/2 = 2; poi 2 + (3-2)/2 = 2.5
    high = pd.Series([11, 12, 13, 12.0])
    low = pd.Series([9, 10, 11, 9.0])
    close = pd.Series([10, 11, 12, 10.0])
    valori = atr(high, low, close, 2)
    assert valori.iloc[:2].isna().all()
    assert np.allclose(valori.iloc[2:].to_numpy(), [2, 2.5])


def test_massimo_minimo_roc_a_mano() -> None:
    s = pd.Series([10, 11, 12, 11, 10.0])
    assert rolling_max(s, 3).iloc[2:].tolist() == [12, 12, 12]
    assert rolling_min(s, 3).iloc[2:].tolist() == [10, 11, 10]
    # roc a 2 giorni: 12/10-1 = 0.2; 11/11-1 = 0; 10/12-1 = -1/6
    assert np.allclose(roc(s, 2).iloc[2:].to_numpy(), [0.2, 0.0, -1 / 6])


# ------------------------------------------------------------------ dip_buy
# Salita di 1 al giorno da 100 a 129, poi i valori scritti sotto. RSI(2) e media(10)
# calcolati con le funzioni testate sopra: 14/02 RSI 33.3 (close 127 > media 125.2),
# 15/02 RSI 20.0 (126 > 125.7), 16/02 RSI 69.2, 17/02 RSI 89.2, 24/02 close 130 < media 130.1.
PREZZI_DIP = list(np.arange(100, 130.0)) + [127, 126, 128, 131, 134, 133, 132, 131, 130, 129, 128, 127, 126, 125]
BASE_DIP = {"rsi_period": 2, "entry_below": 25, "exit_above": 70, "trend_sma": 10, "max_hold_days": 20}


def _dip(**modifiche: float) -> pd.DataFrame:
    return dip_buy_signal(_df(PREZZI_DIP), {**BASE_DIP, **modifiche})


def test_dip_buy_entrata_e_uscita_per_rsi() -> None:
    s = _dip()
    assert s.loc["2022-02-15", "entry"] and s.loc["2022-02-15", "signal"] == 1
    assert s.loc["2022-02-16", "signal"] == 1  # RSI 69.2: non ancora sopra 70
    assert s.loc["2022-02-17", "exit"] and s.loc["2022-02-17", "signal"] == 0
    assert "RSI" in s.loc["2022-02-17", "reason"]


def test_dip_buy_uscita_per_giorni() -> None:
    s = _dip(exit_above=99, max_hold_days=2)
    assert s.loc["2022-02-15", "entry"]
    assert s.loc["2022-02-17", "exit"] and "giorni" in s.loc["2022-02-17", "reason"]


def test_dip_buy_uscita_per_trend() -> None:
    s = _dip(exit_above=99)
    assert s.loc["2022-02-24", "exit"] and "media" in s.loc["2022-02-24", "reason"]


def test_dip_buy_senza_trend_nessuna_entrata() -> None:
    # Dal 25/02 l'RSI è sotto 25 ma la chiusura è sotto la media: nessuna entrata.
    s = _dip(exit_above=99)
    assert not s.loc["2022-02-25":, "entry"].any()
    assert (rsi(_df(PREZZI_DIP)["close"], 2).loc["2022-02-25":] < 25).all()


def test_dip_buy_nessun_rientro_lo_stesso_giorno() -> None:
    # Con entry_below 50: entrata il 14/02; uscita per giorni il 15/02, quando le condizioni
    # di entrata sono ancora vere (RSI 20, sopra la media): non si rientra lo stesso giorno.
    s = _dip(entry_below=50, exit_above=99, max_hold_days=1)
    assert s.loc["2022-02-14", "entry"]
    assert s.loc["2022-02-15", "exit"] and not s.loc["2022-02-15", "entry"]
    assert s.loc["2022-02-15", "signal"] == 0


# ------------------------------------------------------------------ breakout
PREZZI_BRK = [10, 10, 10, 10, 10, 11, 12, 12.5, 12.2, 12.4, 11.9, 12.6, 13, 12.8, 12.9, 12.0, 11.0, 10.5]


def test_breakout_entrata_e_uscita_sul_minimo() -> None:
    s = breakout_signal(_df(PREZZI_BRK), {"breakout_lookback": 5, "exit_lookback": 3, "trend_sma": 5})
    assert s.loc["2022-01-10", "entry"]  # 11 = massimo a 5 giorni, sopra la media 10.2
    # 17/01: 11.9 < minimo dei 3 giorni PRECEDENTI (12.2), oggi escluso
    assert s.loc["2022-01-17", "exit"] and "minimo" in s.loc["2022-01-17", "reason"]


def test_breakout_uscita_sul_trend() -> None:
    # Cinque 10 in più davanti, exit_lookback 10: il minimo precedente resta 10, quindi
    # l'uscita arriva dalla media: 11.9 < media a 5 giorni (12.2), il 24/01.
    s = breakout_signal(_df([10.0] * 5 + PREZZI_BRK), {"breakout_lookback": 5, "exit_lookback": 10, "trend_sma": 5})
    assert s.loc["2022-01-17", "entry"]
    assert s.loc["2022-01-24", "exit"] and "media" in s.loc["2022-01-24", "reason"]


def test_breakout_non_entra_senza_livello_di_uscita() -> None:
    s = breakout_signal(_df(PREZZI_BRK), {"breakout_lookback": 5, "exit_lookback": 10, "trend_sma": 5})
    assert not s["entry"].iloc[:10].any()


# ------------------------------------------------------------------ core
@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["strategies"] = {"core": {"engine": None, "safe": None, "trend_sma": 5, "trend_buffer_pct": 0.0,
                                "state": "candidata"}, "sleeves": []}
    return c


def test_core_engine_in_uptrend_safe_in_downtrend(cfg: dict) -> None:
    motore = _df(list(range(100, 115)) + list(range(114, 99, -1)))
    rifugio = _df([50.0] * 30)
    t = core_target(motore, rifugio, cfg)
    assert t["target"].iloc[:4].eq("safe").all() and not t["valid"].iloc[:4].any()  # riscaldamento
    assert t.loc[t.index[10], "target"] == "engine"
    assert t["target"].iloc[-1] == "safe" and t["valid"].iloc[-1]


def test_core_intersezione_delle_date(cfg: dict) -> None:
    motore = _df([float(x) for x in range(100, 120)])
    rifugio = _df([50.0] * 20).iloc[2:]
    t = core_target(motore, rifugio, cfg)
    assert len(t) == 18 and t.attrs["messaggi"]


# ------------------------------------------------------------------ registro
def _satellite(**modifiche) -> dict:
    base = {"id": "dip_spy", "type": "dip_buy", "tickers": ["SPY"], "params": dict(BASE_DIP),
            "stop_pct": 5, "enabled": False, "state": "candidata"}
    return {**base, **modifiche}


@pytest.mark.parametrize("satelliti,messaggio", [
    ([_satellite(), _satellite()], "duplicato"),
    ([_satellite(type="martingala")], "tipo"),
    ([_satellite(state="pronta")], "stato"),
    ([_satellite(tickers=["XYZ"])], "universo"),
    ([_satellite(params={"rsi_period": 2})], "manca"),
    ([_satellite(params={**BASE_DIP, "entry_below": "dieci"})], "numero"),
    ([_satellite(enabled=True, state="candidata")], "accesa"),
    ([_satellite(id=f"s{i}", enabled=True, state="attiva") for i in range(4)], "max_sleeves"),
    ([_satellite(bench="si")], "bench"),
    ([_satellite(bench=True, enabled=True, state="attiva")], "panchina"),
])
def test_registro_rifiuta_errori(cfg: dict, satelliti: list, messaggio: str) -> None:
    cfg["strategies"]["sleeves"] = satelliti
    with pytest.raises(RegistryError, match=messaggio):
        load_strategies(cfg)


def test_registro_valido_e_strategia_spenta_senza_segnali(cfg: dict) -> None:
    cfg["strategies"]["sleeves"] = [_satellite()]
    core, satelliti = load_strategies(cfg)
    assert core is not None and len(satelliti) == 1
    dati = {"SPY": _df(PREZZI_DIP)}
    assert satelliti[0].signals(dati) == {}  # enabled: false → nessun segnale
    assert "SPY" in satelliti[0].signals(dati, force=True)


def test_registro_ammette_panchina(cfg: dict) -> None:
    cfg["strategies"]["sleeves"] = [_satellite(bench=True), _satellite(id="dip_qqq", bench=False)]
    _, satelliti = load_strategies(cfg)
    assert [s.info["bench"] for s in satelliti] == [True, False]


def test_tipo_non_implementato_errore_chiaro() -> None:
    s = SleeveStrategy(info={"id": "scr", "type": "screener", "enabled": True, "tickers": ["SPY"], "params": {}})
    with pytest.raises(NotImplementedError, match="non sono ancora scritte"):
        s.signals({"SPY": _df(PREZZI_DIP)})


def test_core_senza_motore_errore_chiaro(cfg: dict) -> None:
    core, _ = load_strategies(cfg)
    with pytest.raises(ValueError, match="13.1"):
        core.signals({})
