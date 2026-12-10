"""Test dei limiti di rischio (prompt 10.2). Casi calcolati a mano con valori ESEMPIO.

Soglie usate: ordine 75%, ticker 80%, esposizione 100%, soft 3%, pausa 5%, drawdown 15%.
"""
from __future__ import annotations

import copy
import math
import random
import sys
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.risk.limits import apply_limits  # noqa: E402


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["risk"].update({"max_order_pct": 75, "max_ticker_pct": 80, "max_total_exposure_pct": 100,
                      "soft_daily_loss_pct": 3, "pause_daily_loss_pct": 5, "pause_drawdown_pct": 15})
    return c


def _stato(oggi=10_000, ieri=10_000, massimo=10_000):
    return {"equity_oggi": oggi, "equity_chiusura_precedente": ieri, "equity_massimo_storico_del_conto": massimo}


RICHIESTA = {"core": {"SPY": 0.70}, "sleeves": {"dip": {"IWM": 0.10}, "brk": {"QQQ": 0.10}}}
ATTUALI = {"core": {"SPY": 0.70}, "sleeves": {"dip": {"IWM": 0.0}, "brk": {"QQQ": 0.05}}}


def test_nessuna_regola(cfg):
    e = apply_limits(RICHIESTA, ATTUALI, _stato(), cfg)
    assert e.decision == "ok" and e.approved == RICHIESTA and e.reasons == []


def test_soglia_soft(cfg):
    # (10.000 − 9.600) / 10.000 = 4% > 3% e < 5% → satelliti congelati ai pesi attuali, core libero
    e = apply_limits(RICHIESTA, ATTUALI, _stato(oggi=9_600), cfg)
    assert e.decision == "solo_riduzioni"
    assert e.metrics["perdita_giornaliera_pct"] == pytest.approx(4.0)
    assert e.approved["core"]["SPY"] == 0.70
    assert e.approved["sleeves"]["dip"]["IWM"] == 0.0
    assert e.approved["sleeves"]["brk"]["QQQ"] == 0.05


def test_soglia_soft_core_puo_aumentare(cfg):
    e = apply_limits({"core": {"SPY": 0.70}, "sleeves": {}}, {"core": {"SPY": 0.0}}, _stato(oggi=9_600), cfg)
    assert e.approved["core"]["SPY"] == 0.70


def test_pausa_perdita(cfg):
    # 6% > 5% → pausa: SPY richiesto 0,70, attuale 0,50 → resta 0,50
    e = apply_limits({"core": {"SPY": 0.70}, "sleeves": {}}, {"core": {"SPY": 0.50}}, _stato(oggi=9_400), cfg)
    assert e.decision == "pausa" and e.approved["core"]["SPY"] == 0.50


def test_pausa_drawdown(cfg):
    # (12.000 − 10.000) / 12.000 = 16,7% > 15% → pausa anche senza perdita giornaliera
    e = apply_limits(RICHIESTA, ATTUALI, _stato(oggi=10_000, ieri=10_000, massimo=12_000), cfg)
    assert e.decision == "pausa"
    assert e.metrics["drawdown_pct"] == pytest.approx(16.6667, rel=1e-4)
    assert e.approved["sleeves"]["dip"]["IWM"] == 0.0


def test_uscita_sempre_consentita(cfg):
    e = apply_limits({"core": {"SPY": 0.0}, "sleeves": {}}, {"core": {"SPY": 0.70}}, _stato(oggi=9_000), cfg)
    assert e.decision == "pausa" and e.approved["core"]["SPY"] == 0.0


def test_ordine_troppo_grande(cfg):
    # aumento 0 → 0,80 = 80% > 75% → approvato 0,75
    e = apply_limits({"core": {"SPY": 0.80}, "sleeves": {}}, {"core": {"SPY": 0.0}}, _stato(), cfg)
    assert e.decision == "ridotto" and e.approved["core"]["SPY"] == pytest.approx(0.75)
    assert e.reasons[0][0] == "TETTO_ORDINE"


def test_ticker_oltre_tetto(cfg):
    # SPY: core 0,70 + satellite 0,20 = 0,90 > 0,80 → fattore 0,80/0,90: 0,6222 e 0,1778
    e = apply_limits({"core": {"SPY": 0.70}, "sleeves": {"s": {"SPY": 0.20}}},
                     {"core": {"SPY": 0.70}, "sleeves": {"s": {"SPY": 0.20}}}, _stato(), cfg)
    assert e.approved["core"]["SPY"] == pytest.approx(0.70 * 0.8 / 0.9)
    assert e.approved["sleeves"]["s"]["SPY"] == pytest.approx(0.20 * 0.8 / 0.9)
    assert ("TETTO_TICKER" in [c for c, _ in e.reasons])


def test_esposizione_oltre_tetto(cfg):
    # 0,70 + 0,20 + 0,20 = 1,10 > 1 → tutto × 1/1,10
    richiesta = {"core": {"SPY": 0.70}, "sleeves": {"a": {"IWM": 0.20}, "b": {"QQQ": 0.20}}}
    e = apply_limits(richiesta, richiesta, _stato(), cfg)
    assert sum([e.approved["core"]["SPY"], e.approved["sleeves"]["a"]["IWM"],
                e.approved["sleeves"]["b"]["QQQ"]]) == pytest.approx(1.0)
    assert e.approved["core"]["SPY"] == pytest.approx(0.70 / 1.10)


@pytest.mark.parametrize("stato", [None, {}, _stato(oggi=None), _stato(ieri=math.nan), _stato(massimo=0)])
def test_dati_mancanti_pausa(cfg, stato):
    e = apply_limits(RICHIESTA, ATTUALI, stato, cfg)
    assert e.decision == "pausa"
    assert e.reasons[0][0] == "DATI_MANCANTI"
    assert e.approved["sleeves"]["dip"]["IWM"] == 0.0


def test_holdings_mancanti_pausa(cfg):
    e = apply_limits(RICHIESTA, None, _stato(), cfg)
    assert e.decision == "pausa"


def test_holdings_per_ticker(cfg):
    # holdings solo per ticker: SPY 0,70 attuale → nessun aumento oltre, soglia soft non tocca il core
    e = apply_limits(RICHIESTA, {"SPY": 0.70, "QQQ": 0.05}, _stato(oggi=9_600), cfg)
    assert e.approved["sleeves"]["brk"]["QQQ"] == pytest.approx(0.05)
    assert e.approved["sleeves"]["dip"]["IWM"] == 0.0


def test_peso_negativo_errore(cfg):
    with pytest.raises(ValueError, match="non valido"):
        apply_limits({"core": {"SPY": -0.1}, "sleeves": {}}, {}, _stato(), cfg)


def test_proprieta_2000_casi(cfg):
    """TEST CASUALE RIPETIBILE (seme 2026): 2.000 strutture e valori casuali, anche estremi."""
    rng = random.Random(2026)
    tickers = ["SPY", "QQQ", "IWM", "DIA", "GLD", "IEF"]
    for _ in range(2000):
        c = copy.deepcopy(cfg)
        c["risk"].update({"max_order_pct": rng.choice([1, 10, 30, 75, 100]),
                          "max_ticker_pct": rng.choice([5, 50, 80, 100]),
                          "max_total_exposure_pct": rng.choice([10, 60, 100]),
                          "soft_daily_loss_pct": 3, "pause_daily_loss_pct": 5,
                          "pause_drawdown_pct": rng.choice([1, 15, 100])})

        def pesi():
            return {t: rng.choice([0.0, rng.random(), rng.random() * 3]) for t in rng.sample(tickers, rng.randint(0, 3))}

        richiesta = {"core": pesi(), "sleeves": {f"s{i}": pesi() for i in range(rng.randint(0, 4))}}
        attuali = rng.choice([None, {t: rng.random() for t in tickers},
                              {"core": pesi(), "sleeves": {f"s{i}": pesi() for i in range(3)}}])
        stato = rng.choice([None, _stato(oggi=rng.choice([None, 1, 5_000, 10_000, 20_000]),
                                         ieri=rng.choice([0, 10_000, 1e9]), massimo=rng.choice([1, 10_000, 1e12]))])
        e = apply_limits(richiesta, attuali, stato, c)
        totale = 0.0
        for chiave, d in [("core", e.approved["core"]), *e.approved["sleeves"].items()]:
            orig = richiesta["core"] if chiave == "core" else richiesta["sleeves"][chiave]
            assert d.keys() == orig.keys()
            for t, w in d.items():
                assert -1e-12 <= w <= orig[t] + 1e-9
                totale += w
        assert totale <= c["risk"]["max_total_exposure_pct"] / 100 + 1e-9
        assert e.decision in ("ok", "ridotto", "solo_riduzioni", "pausa")
