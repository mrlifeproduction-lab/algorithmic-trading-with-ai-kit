"""Test del Monte Carlo sui trade (prompt 12.5). Insiemi di trade SINTETICI dichiarati tali."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "tests"))

from test_neighbors import FUNZIONI, PREZZI, _scheda, cfg, radice  # noqa: E402,F401
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.backtest.funnel import gates  # noqa: E402
from tsystem.backtest.montecarlo import montecarlo_test, path_drawdown_pct, simulate  # noqa: E402


def test_trade_identici_stesso_drawdown():
    # 20 trade da −1%: qualsiasi ordine → drawdown = 1 − 0,99^20 = 18,209…%
    sim = simulate([-1.0] * 20, 200, 1)
    atteso = (1 - 0.99 ** 20) * 100
    assert np.allclose(np.abs(sim["drawdown_pct"]), atteso)


def test_limiti_calcolati_a_mano():
    # +10, +10, −5, −5, −5 (in % del conto). Calcoli a mano:
    #  - caso peggiore, tre perdite di fila: 0,95^3 − 1 = −14,2625%;
    #  - caso migliore, perdite separate da guadagni (L G L G L): ogni calo è un solo −5%.
    sim = simulate([10.0, 10.0, -5.0, -5.0, -5.0], 1000, 7)
    dd = np.abs(sim["drawdown_pct"])
    assert dd.min() >= 5 - 1e-9 and dd.max() <= (1 - 0.95 ** 3) * 100 + 1e-9
    assert np.isclose(dd.min(), 5) and np.isclose(dd.max(), (1 - 0.95 ** 3) * 100)   # entrambi raggiunti
    assert np.isclose(path_drawdown_pct(np.array([-0.05, 0.10, -0.05, 0.10, -0.05])), -5)


def test_finale_uguale_per_ogni_permutazione():
    rng = np.random.default_rng(3)
    sim = simulate(rng.normal(0.3, 2, 60), 300, 11)
    assert np.allclose(sim["finali_permutazioni_pct"], sim["finali_permutazioni_pct"][0])


def test_stesso_seme_stesso_risultato_seme_diverso_vicino():
    trade = np.random.default_rng(5).normal(0.2, 1.5, 80)
    a, b, c = simulate(trade, 1000, 12345), simulate(trade, 1000, 12345), simulate(trade, 1000, 999)
    assert np.array_equal(a["drawdown_pct"], b["drawdown_pct"]) and a["positivi_pct"] == b["positivi_pct"]
    assert not np.array_equal(a["drawdown_pct"], c["drawdown_pct"])
    # «statisticamente vicino»: con 1000 simulazioni i percentili differiscono di poco (tolleranze ampie, semi fissi)
    assert abs(a["dd_p95"] - c["dd_p95"]) < 0.15 * a["dd_p95"]
    # differenza tra due proporzioni stimate su 1000 campioni: errore standard = √2 × √(p(1−p)/1000);
    # tolleranza di 4 errori standard
    p = a["positivi_pct"] / 100
    assert abs(a["positivi_pct"] - c["positivi_pct"]) < 4 * np.sqrt(2 * p * (1 - p) / 1000) * 100


def test_strategia_sintetica_e_peggior_drawdown(cfg, radice):
    out = montecarlo_test(_scheda("collina", {"h": 5}), cfg, {"TST": PREZZI}, FUNZIONI, radice=radice)
    assert out["esito"] == "superato" and out["n_trade"] == 150
    assert out["peggior_dd_testato"] == max(out["dd_backtest"], out["sim"]["dd_p95"])


def test_pochi_trade(cfg, radice):
    cfg["settings"]["validation"]["min_trades"] = 1000
    out = montecarlo_test(_scheda("collina", {"h": 5}), cfg, {"TST": PREZZI}, FUNZIONI, radice=radice)
    assert out["esito"] == "non superato: pochi trade" and out["sim"] is None


def test_rifiuto_senza_collaudo(cfg, tmp_path):
    with pytest.raises(BacktesterNonCollaudato):
        montecarlo_test(_scheda("collina", {"h": 5}), cfg, {"TST": PREZZI}, FUNZIONI, radice=tmp_path)


def test_g5_registrato_nell_imbuto():
    g5 = [g for g in gates() if g.codice == "G5"][0]
    assert g5.funzione.__name__ == "_g5"
