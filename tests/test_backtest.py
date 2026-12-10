"""Test del backtester (prompt 11.1). Serie SINTETICHE scritte a mano, calcoli mostrati nei commenti.

Costo per lato di esempio: 0,05% (cfg). Capitale di prova: 10.000.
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

from tsystem.backtest.costs import trade_cost  # noqa: E402
from tsystem.backtest.engine import Component, run_backtest  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402

DATE = pd.bdate_range("2023-01-02", periods=8)


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["settings"]["costs"]["cost_per_side_pct"] = 0.05
    c["settings"]["backtest"]["whole_shares"] = True
    c["settings"]["account"]["starting_capital"] = 10_000
    return c


def _prezzi(open_, high=None, low=None, close=None) -> pd.DataFrame:
    o = np.array(open_, dtype=float)
    c = np.array(close if close is not None else open_, dtype=float)
    h = np.array(high if high is not None else np.maximum(o, c) * 1.01)
    lo = np.array(low if low is not None else np.minimum(o, c) * 0.99)
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c}, index=DATE[:len(o)])


def _pesi(valori, ticker="AAA") -> pd.DataFrame:
    return pd.DataFrame({ticker: valori}, index=DATE[:len(valori)], dtype=float)


def test_costo(cfg):
    # 10.000 × 0,05 / 100 = 5 ; con moltiplicatore 2 → 10
    assert trade_cost(10_000, cfg) == pytest.approx(5.0)
    assert trade_cost(10_000, cfg, 2) == pytest.approx(10.0)


def test_nessun_segnale_equity_costante(cfg):
    r = run_backtest([Component("s", _pesi([0] * 8))], {"AAA": _prezzi([100] * 8)}, cfg)
    assert (r.equity == 10_000).all() and r.trades.empty and r.total_costs == 0


def test_entrata_all_apertura_successiva(cfg):
    # Segnale alla chiusura del giorno 1 (indice 1) → entrata all'APERTURA del giorno 2 (= 101)
    pesi = _pesi([0, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5])
    aperture = [100, 100, 101, 102, 103, 104, 105, 106]
    chiusure_a = [100, 100, 150, 102, 103, 104, 105, 106]
    chiusure_b = [100, 100, 60, 102, 103, 104, 105, 106]   # cambio la chiusura del giorno 2
    for ch in (chiusure_a, chiusure_b):
        p = _prezzi(aperture, high=[200] * 8, low=[50] * 8, close=ch)
        r = run_backtest([Component("s", pesi)], {"AAA": p}, cfg)
        t = r.trades.iloc[0]
        assert t["data_entrata"] == DATE[2] and t["prezzo_entrata"] == 101
        # azioni = floor(0,5 × 10.000 / 101) = floor(49,50) = 49
        assert t["azioni"] == 49


def test_costi_esatti_entrata_e_uscita(cfg):
    # entra il giorno 2 a 100 (peso 0,5 → 50 azioni = 5.000, costo 2,5); esce il giorno 5 a 110
    # (5.500, costo 2,75). Profitto netto = 50 × 10 − 2,5 − 2,75 = 494,75
    pesi = _pesi([0, 0.5, 0.5, 0.5, 0, 0, 0, 0])
    p = _prezzi([100, 100, 100, 105, 108, 110, 110, 110])
    r = run_backtest([Component("s", pesi)], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["data_uscita"] == DATE[5] and t["prezzo_uscita"] == 110
    assert t["costi"] == pytest.approx(2.5 + 2.75)
    assert t["profitto_netto"] == pytest.approx(494.75)
    assert r.equity.iloc[-1] == pytest.approx(10_000 + 494.75)
    # rendimento netto sul valore investito: 494,75 / 5.000 = 9,895%
    assert t["rend_netto_pct"] == pytest.approx(9.895)
    assert t["rend_conto_pct"] == pytest.approx(4.9475)


def test_azioni_intere_e_resto_liquido(cfg):
    # peso 0,5, apertura 333 → floor(5.000 / 333) = 15 azioni = 4.995 ; costo 2,4975
    p = _prezzi([333] * 8)
    r = run_backtest([Component("s", _pesi([0.5] * 8))], {"AAA": p}, cfg)
    assert r.trades.iloc[0]["azioni"] == 15
    assert r.cash.iloc[1] == pytest.approx(10_000 - 4_995 - 2.4975)


def test_acquisto_limitato_dalla_liquidita(cfg):
    # due componenti da 0,6 sullo stesso giorno: il secondo trova solo ~3.997 di liquidità
    p = {"AAA": _prezzi([100] * 8), "BBB": _prezzi([100] * 8)}
    comps = [Component("a", _pesi([0.6] * 8, "AAA")), Component("b", _pesi([0.6] * 8, "BBB"))]
    r = run_backtest(comps, p, cfg)
    b = r.trades[r.trades.componente == "b"].iloc[0]
    # liquidità dopo a: 10.000 − 6.000 − 3 = 3.997 ; per azione 100,05 → floor(39,95) = 39
    assert b["azioni"] == 39 and "liquidità" in b["note"]
    assert (r.cash >= -1e-9).all()


def test_stop_intraday(cfg):
    # entrata giorno 2 a 100, stop 5% → 95; il giorno 3 il minimo è 94 → uscita a 95
    p = _prezzi([100, 100, 100, 99, 99, 99, 99, 99], low=[99, 99, 99, 94, 98, 98, 98, 98])
    r = run_backtest([Component("s", _pesi([0, 1, 1, 1, 1, 1, 1, 1]) * 0.5, stop_pct=5)], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["motivo_uscita"] == "stop" and t["prezzo_uscita"] == pytest.approx(95.0) and t["data_uscita"] == DATE[3]


def test_stop_con_gap(cfg):
    # il giorno 3 apre a 90, sotto lo stop 95 → uscita all'apertura 90
    p = _prezzi([100, 100, 100, 90, 90, 90, 90, 90])
    r = run_backtest([Component("s", _pesi([0.5] * 8), stop_pct=5)], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["motivo_uscita"] == "stop" and t["prezzo_uscita"] == 90 and t["data_uscita"] == DATE[3]


def test_stop_nel_giorno_di_entrata(cfg):
    p = _prezzi([100] * 8, low=[99, 94, 94, 99, 99, 99, 99, 99])
    r = run_backtest([Component("s", _pesi([0.5] * 8), stop_pct=5)], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["data_entrata"] == DATE[1] and t["data_uscita"] == DATE[1] and t["prezzo_uscita"] == 95


def test_nessun_rientro_dopo_stop(cfg):
    # stop il giorno 2; il segnale resta 1 fino al giorno 3, torna 0 il giorno 4, poi 1 dal giorno 5
    pesi = _pesi([0.5, 0.5, 0.5, 0.5, 0, 0.5, 0.5, 0.5])
    p = _prezzi([100] * 8, low=[99, 99, 90, 99, 99, 99, 99, 99])
    r = run_backtest([Component("s", pesi, stop_pct=5)], {"AAA": p}, cfg)
    assert list(r.trades["data_entrata"]) == [DATE[1], DATE[6]]
    assert r.trades.iloc[0]["motivo_uscita"] == "stop"


def test_posizione_aperta_a_fine_test(cfg):
    p = _prezzi([100, 100, 100, 100, 100, 100, 100, 120], close=[100] * 7 + [120])
    r = run_backtest([Component("s", _pesi([0.5] * 8))], {"AAA": p}, cfg)
    t = r.trades.iloc[0]
    assert t["motivo_uscita"] == "fine test" and t["prezzo_uscita"] == 120
    assert t["costi"] == pytest.approx(2.5)   # solo il costo di entrata, nessuna uscita fittizia
    assert r.pending_orders == []
    # ultimo peso diverso: ordine pendente di uscita
    r = run_backtest([Component("s", _pesi([0.5] * 7 + [0]))], {"AAA": p}, cfg)
    assert r.pending_orders[0]["azione"] == "uscita"


def test_due_componenti_e_componente_a_peso_zero(cfg):
    p = {"AAA": _prezzi([100, 101, 102, 103, 102, 104, 105, 106]),
         "BBB": _prezzi([50, 51, 50, 52, 53, 52, 54, 55])}
    a = Component("a", _pesi([0.6] * 8, "AAA"))
    b = Component("b", _pesi([0.4] * 8, "BBB"))
    base = run_backtest([a, b], p, cfg)
    con_zero = run_backtest([a, b, Component("z", _pesi([0.0] * 8, "BBB"))], p, cfg)
    pd.testing.assert_series_equal(base.equity, con_zero.equity)
    pd.testing.assert_frame_equal(base.pnl_by_component[["a", "b"]], con_zero.pnl_by_component[["a", "b"]])
    assert (con_zero.pnl_by_component["z"] == 0).all()


def test_identita_contabile(cfg):
    rng = np.random.default_rng(3)
    aperture = 100 * np.cumprod(1 + rng.normal(0, 0.02, 8))
    p = _prezzi(aperture, close=aperture * (1 + rng.normal(0, 0.01, 8)))
    pesi = _pesi([0, 0.5, 0, 0.5, 0.5, 0, 0.5, 0.5])
    r = run_backtest([Component("s", pesi)], {"AAA": p}, cfg)
    assert len(r.trades) >= 2
    # equity finale = capitale + profitti dei trade chiusi + non realizzato − costi (già nei profitti netti)
    assert r.equity.iloc[-1] == pytest.approx(10_000 + r.trades["profitto_netto"].sum())
    # la somma dei profitti per componente coincide con la variazione dell'equity
    assert r.pnl_by_component.sum().sum() == pytest.approx(r.equity.iloc[-1] - 10_000)


def test_determinismo(cfg):
    p = _prezzi([100, 102, 101, 103, 104, 102, 105, 106])
    comps = [Component("s", _pesi([0, 0.5, 0.5, 0, 0.5, 0.5, 0, 0]), stop_pct=3)]
    a, b = run_backtest(comps, {"AAA": p}, cfg), run_backtest(comps, {"AAA": p}, cfg)
    pd.testing.assert_series_equal(a.equity, b.equity)
    pd.testing.assert_frame_equal(a.trades, b.trades)


def test_moltiplicatore_costi(cfg):
    # stesso controvalore (peso piccolo, azioni identiche): il costo di ogni operazione raddoppia
    pesi = _pesi([0, 0.3, 0.3, 0, 0, 0, 0, 0])
    p = _prezzi([100] * 8)
    uno = run_backtest([Component("s", pesi)], {"AAA": p}, cfg)
    due = run_backtest([Component("s", pesi)], {"AAA": p}, cfg, cost_multiplier=2)
    assert uno.trades.iloc[0]["azioni"] == due.trades.iloc[0]["azioni"]
    assert due.trades.iloc[0]["costi"] == pytest.approx(2 * uno.trades.iloc[0]["costi"])


def test_calendari_diversi(cfg):
    p = {"AAA": _prezzi([100] * 8), "BBB": _prezzi([50] * 6)}
    r = run_backtest([Component("a", _pesi([0.2] * 8, "AAA")), Component("b", _pesi([0.2] * 8, "BBB"))], p, cfg)
    assert len(r.equity) == 6 and any("date comuni" in m for m in r.messages)


def test_errori_chiari(cfg):
    with pytest.raises(ValueError, match="Prezzi mancanti"):
        run_backtest([Component("s", _pesi([0.5] * 8))], {}, cfg)
    with pytest.raises(ValueError, match="stop_pct"):
        run_backtest([Component("s", _pesi([0.5] * 8), stop_pct=0)], {"AAA": _prezzi([100] * 8)}, cfg)
