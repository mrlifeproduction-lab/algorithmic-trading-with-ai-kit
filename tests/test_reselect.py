"""Test della ri-selezione trimestrale (prompt 13.4).

Tutti i dati sono SINTETICI e dichiarati tali: profitti giornalieri di candidati costruiti (rumore
normale più una media nota) e trade ricavati a blocchi di 5 giorni dagli stessi profitti.
- «buono»: media positiva stabile; «cattivo»: media negativa;
- «tardivo»: negativo fino alla data D, molto positivo dopo (buono SOLO dopo D).
"""
from __future__ import annotations

import copy
import json
import math
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest import collaudo  # noqa: E402
from tsystem.backtest import reselect as rs  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402

INDICE = pd.bdate_range("2015-01-01", periods=1500)
D = INDICE[900]


def candidato(media_prima: float, media_dopo: float, seed: int, sd: float = 200.0):
    """Profitto giornaliero SINTETICO (in valuta) e trade a blocchi di 5 giorni con lo stesso profitto."""
    rng = np.random.default_rng(seed)
    media = np.where(INDICE <= D, media_prima, media_dopo)
    pnl = pd.Series(media + rng.normal(0, sd, len(INDICE)), index=INDICE)
    return pnl, trade_da(pnl)


def trade_da(pnl: pd.Series) -> pd.DataFrame:
    blocchi = np.arange(len(pnl)) // 5
    g = pnl.groupby(blocchi)
    return pd.DataFrame({"data_uscita": [pnl.index[i[-1]] for i in g.indices.values()],
                         "profitto_netto": g.sum().to_numpy()})


def insieme(spec: dict[str, tuple]):
    pnl, trades = {}, {}
    for nome, args in spec.items():
        pnl[nome], trades[nome] = candidato(*args)
    return pd.DataFrame(pnl), trades


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["settings"]["windows"].update(selection_start=str(INDICE[0].date()), selection_end=str(INDICE[-1].date()))
    c["settings"]["reselect"]["random_draws"] = 100
    return c


def test_date_di_riselezione(cfg):
    date = rs.rebalance_dates(INDICE, cfg)
    assert date[0] >= INDICE[0] + pd.DateOffset(months=24) - pd.Timedelta(days=7)
    salti = pd.Series(date).diff().dt.days.dropna()
    assert salti.between(80, 100).all() and date[-1] < INDICE[-1]


def test_sceglie_il_buono_e_non_il_tardivo_prima_di_d(cfg):
    pnl, trades = insieme({"buono": (30, 30, 1), "cattivo": (-30, -30, 2), "tardivo": (-30, 120, 3)})
    out = rs.reselect_from_pnl(pnl, trades, {k: k for k in pnl}, cfg)
    for d, scelti in out["scelte"].items():
        assert "buono" in scelti and "cattivo" not in scelti
        if d <= D:
            assert "tardivo" not in scelti


def test_veleno_dopo_d_non_cambia_le_scelte_fino_a_d(cfg):
    pnl, trades = insieme({"buono": (30, 30, 1), "cattivo": (-30, -30, 2), "tardivo": (-30, 120, 3)})
    base = rs.reselect_from_pnl(pnl, trades, {k: k for k in pnl}, cfg)
    avvelenato = pnl.copy()
    rng = np.random.default_rng(99)
    avvelenato.loc[avvelenato.index > D] = rng.normal(0, 5000, ((avvelenato.index > D).sum(), 3))
    trades_v = {k: trade_da(avvelenato[k]) for k in avvelenato}
    dopo = rs.reselect_from_pnl(avvelenato, trades_v, {k: k for k in pnl}, cfg)
    prima_di_d = [d for d in base["scelte"] if d <= D]
    assert prima_di_d and all(base["scelte"][d] == dopo["scelte"][d] for d in prima_di_d)


def test_un_solo_satellite_per_ticker(cfg):
    pnl, trades = insieme({"a": (30, 30, 1), "b": (30, 30, 2), "c": (-30, -30, 3)})
    out = rs.reselect_from_pnl(pnl, trades, {"a": "SPY", "b": "SPY", "c": "QQQ"}, cfg)
    assert all(not {"a", "b"} <= set(v) for v in out["scelte"].values())


def test_stesso_seme_stessa_distribuzione(cfg):
    pnl, trades = insieme({"a": (30, 30, 1), "b": (10, 10, 2), "c": (-30, -30, 3)})
    t = {k: k for k in pnl}
    x, y = rs.reselect_from_pnl(pnl, trades, t, cfg), rs.reselect_from_pnl(pnl, trades, t, cfg)
    np.testing.assert_array_equal(x["rdd_casuali"], y["rdd_casuali"])
    cfg["settings"]["reselect"]["seed"] = 7
    z = rs.reselect_from_pnl(pnl, trades, t, cfg)
    assert not np.array_equal(x["rdd_casuali"], z["rdd_casuali"])


def test_candidati_equivalenti_percentile_vicino_al_50(cfg):
    """Test STATISTICO con semi fissi: con candidati tutti uguali il metodo non deve battere il caso.

    Su 5 storie diverse la media dei percentili deve stare tra 25 e 75 (dichiarato: soglia larga
    perché 5 storie sono poche; un metodo che «sbircia» darebbe valori vicini a 100).
    """
    cfg["settings"]["allocation"]["max_sleeves"] = 2
    percentili = []
    for storia in range(5):
        pnl, trades = insieme({f"x{i}": (15, 15, 100 * storia + i) for i in range(6)})
        out = rs.reselect_from_pnl(pnl, trades, {k: k for k in pnl}, cfg)
        percentili.append(out["percentile"])
    assert 25 <= float(np.mean(percentili)) <= 75, percentili


def test_costi_di_cambio_solo_quando_la_scelta_cambia(cfg):
    pnl, _ = insieme({"a": (30, 30, 1), "b": (30, 30, 2)})
    core = pd.Series(0.0, index=INDICE)
    d1, d2 = INDICE[600], INDICE[700]
    cap = 100_000.0
    uguale, n1 = rs._conto({d1: ["a"], d2: ["a"]}, pnl, core, cfg, cap)
    diverso, n2 = rs._conto({d1: ["a"], d2: ["b"]}, pnl, core, cfg, cap)
    s = cfg["settings"]
    costo_unitario = float(s["allocation"]["sleeves_pct"]) / 100 / s["allocation"]["max_sleeves"] * 2 * \
        float(s["costs"]["cost_per_side_pct"]) / 100
    assert n1 == 1 and n2 == 2      # l'ingresso iniziale è un cambio; poi solo se cambia
    atteso = pnl["a"][INDICE > d1].sum() - cap * costo_unitario        # un solo costo, all'ingresso
    assert uguale.sum() == pytest.approx(atteso)
    assert diverso.loc[INDICE[701]] == pytest.approx(pnl["b"][INDICE[701]] - costo_unitario *
                                                     (cap + uguale.loc[:d2].sum()), rel=1e-9)


def test_non_valutabile_con_un_solo_candidato(cfg, tmp_path):
    for rel in collaudo.FILE_SOTTO_IMPRONTA:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(RADICE / rel, tmp_path / rel)
    with pytest.raises(BacktesterNonCollaudato):
        rs.reselect_test(cfg, {}, cards=[], radice=tmp_path)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"superato": True, "impronte": collaudo.impronte(tmp_path)}), encoding="utf-8")
    out = rs.reselect_test(cfg, {}, cards=[], radice=tmp_path, log=False)
    assert out["esito"] == "non valutabile" and math.isnan(out["percentile"])
