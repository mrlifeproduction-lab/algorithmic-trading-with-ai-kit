"""Test dello stress dei costi (prompt 12.6). Dati e strategie SINTETICI dichiarati tali."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "tests"))

from test_neighbors import FUNZIONI, N_GIORNI, PREZZI, _scheda, cfg, radice  # noqa: E402,F401
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.backtest.funnel import gates, run_funnel  # noqa: E402
from tsystem.backtest.stress import break_even, cost_stress_test  # noqa: E402
from tsystem.backtest.validation import strategy_backtest  # noqa: E402

SCHEDA = _scheda("collina", {"h": 5})


def test_pareggio_calcolato_a_mano(cfg, radice):
    # Costo alto (0,6% per lato, valore di PROVA) perché il pareggio cada tra ×1 e ×5.
    cfg["settings"]["costs"]["cost_per_side_pct"] = 0.6
    out = cost_stress_test(SCHEDA, cfg, {"TST": PREZZI}, FUNZIONI, radice=radice)
    # A mano, dai trade con costi normali: pareggio ≈ Σ guadagno lordo / Σ costo per unità di moltiplicatore
    # (entrata + uscita; le posizioni «fine test» non pagano l'uscita).
    t = strategy_backtest(SCHEDA, cfg, {"TST": PREZZI}, signal_functions=FUNZIONI).trades
    lordo = (t["azioni"] * (t["prezzo_uscita"] - t["prezzo_entrata"])).sum()
    uscita = t["prezzo_uscita"].where(t["motivo_uscita"] != "fine test", 0.0)
    costo_unitario = (0.006 * t["azioni"] * (t["prezzo_entrata"] + uscita)).sum()
    atteso = lordo / costo_unitario
    assert isinstance(out["pareggio_moltiplicatore"], float)
    assert abs(out["pareggio_moltiplicatore"] - atteso) / atteso < 0.05   # tolleranza dell'interpolazione
    assert np.isclose(out["pareggio_costo_per_lato_pct"], out["pareggio_moltiplicatore"] * 0.6)
    assert out["esito"] == "non superato"                                  # a ×2 il rendimento è negativo


def test_strategia_senza_vantaggio_non_supera(cfg, radice):
    cfg["settings"]["costs"]["cost_per_side_pct"] = 0.6
    rumore = sy.random_walk(N_GIORNI, 0.01, 21)            # SINTETICO: nessun vantaggio
    out = cost_stress_test(SCHEDA, cfg, {"TST": rumore}, FUNZIONI, radice=radice)
    assert out["esito"] == "non superato"


def test_segnali_invariati_e_costi_quasi_lineari(cfg, radice):
    out = cost_stress_test(SCHEDA, cfg, {"TST": PREZZI}, FUNZIONI, radice=radice)
    tab = out["tabella"]
    assert out["stessi_trade"] and (tab["trade"] == tab["trade"].iloc[0]).all()
    per_unita = tab["costi_totali"] / tab["moltiplicatore"]
    # quasi lineari: le dimensioni delle posizioni dipendono dall'equity, quindi non esattamente
    assert (abs(per_unita / per_unita.iloc[0] - 1) < 0.05).all()
    assert tab["costi_totali"].is_monotonic_increasing


def test_oltre_il_massimo_testato(cfg, radice):
    out = cost_stress_test(SCHEDA, cfg, {"TST": PREZZI}, FUNZIONI, radice=radice)
    assert out["pareggio_moltiplicatore"] == "oltre il massimo testato" and out["esito"] == "superato"


def test_interpolazione():
    tab = pd.DataFrame({"moltiplicatore": [1, 2, 3], "rendimento_netto_pct": [4.0, 1.0, -2.0]})
    assert break_even(tab) == pytest.approx(2 + 1 / 3)       # tra 2 (+1) e 3 (−2): 2 + 1/3
    tab["rendimento_netto_pct"] = [-1.0, -2.0, -3.0]
    assert "già" in break_even(tab)


def test_rifiuto_senza_collaudo(cfg, tmp_path):
    with pytest.raises(BacktesterNonCollaudato):
        cost_stress_test(SCHEDA, cfg, {"TST": PREZZI}, FUNZIONI, radice=tmp_path)


def test_imbuto_g1_g5_disponibili_e_ammessa(cfg, radice):
    assert [g.funzione.__name__ for g in gates()][:5] == ["_g1", "_g2", "_g3", "_g4", "_g5"]
    r = run_funnel("collina", cfg, strategy=SCHEDA, data={"TST": PREZZI}, signal_functions=FUNZIONI,
                   radice=radice)
    esiti = {c["codice"]: c["esito"] for c in r.cancelli}
    assert all(esiti[c] == "superato" for c in ("G1", "G2", "G3", "G4", "G5"))
    assert esiti["G6"] == "non disponibile" and r.esito == "ammessa all'imbuto"


def test_scartata_al_primo_non_superato(cfg, radice):
    cfg["settings"]["costs"]["cost_per_side_pct"] = 0.6
    r = run_funnel("collina", cfg, strategy=SCHEDA, data={"TST": PREZZI}, signal_functions=FUNZIONI,
                   radice=radice)
    assert r.esito == "scartata" and r.uscita in ("G1", "G2", "G3")
