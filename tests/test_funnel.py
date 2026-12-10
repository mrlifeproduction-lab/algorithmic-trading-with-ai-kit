"""Test dell'imbuto di validazione (prompt 12.3). Dati e strategie SINTETICI dichiarati tali."""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "tests"))

from test_neighbors import FUNZIONI, PREZZI, _scheda, cfg, radice  # noqa: E402,F401  (fixture SINTETICHE)
from tsystem.backtest import funnel  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.backtest.funnel import Gate, ORDINE, gates, record_validation, register_gate, run_funnel  # noqa: E402


@pytest.fixture()
def cancelli_originali():
    """Ripristina il registro dei cancelli dopo i test che lo modificano."""
    copia = dict(funnel._CANCELLI)
    yield
    funnel._CANCELLI.clear()
    funnel._CANCELLI.update(copia)


def _esegui(cfg, radice, tipo="collina", params=None, **kw):
    scheda = _scheda(tipo, params or {"h": 5})
    return run_funnel(tipo, cfg, strategy=scheda, data={"TST": PREZZI}, signal_functions=FUNZIONI,
                      radice=radice, **kw)


def test_cancelli_in_ordine():
    assert [g.codice for g in gates()] == ORDINE


def test_non_disponibile_non_vale_superato(cfg, radice, cancelli_originali):
    for codice in ("G3", "G4", "G5", "G6"):
        register_gate(Gate(codice, "non ancora implementato", True, funnel._non_disponibile("prova")))
    r = _esegui(cfg, radice)
    esiti = {c["codice"]: c["esito"] for c in r.cancelli}
    assert esiti == {"G1": "superato", "G2": "superato", "G3": "non disponibile", "G4": "non disponibile",
                     "G5": "non disponibile", "G6": "non disponibile"}
    assert r.esito == "in corso"               # mai «ammessa» con cancelli mancanti


def test_arresto_al_primo_non_superato(cfg, radice):
    r = _esegui(cfg, radice, "picco", {"k": 10})       # G1 superato, G2 «picco»
    assert [c["codice"] for c in r.cancelli] == ["G1", "G2"]
    assert r.esito == "scartata" and r.uscita == "G2"


def test_up_to(cfg, radice):
    r = _esegui(cfg, radice, up_to="G1")
    assert [c["codice"] for c in r.cancelli] == ["G1"] and r.esito == "in corso"


def test_cancello_finto_registrato(cfg, radice, cancelli_originali):
    chiamate = []

    def finto(contesto):
        chiamate.append(contesto["scheda"]["id"])
        return {"esito": "non superato", "valori": {"x": 1}, "soglie": {"x": 0}, "motivo": "finto"}

    register_gate(Gate("G3", "finto", True, finto))
    r = _esegui(cfg, radice)
    assert chiamate == ["collina"]
    assert r.uscita == "G3" and r.esito == "scartata" and r.motivo == "finto"
    assert [c["codice"] for c in r.cancelli] == ["G1", "G2", "G3"]


def test_ammessa_solo_con_g1_g5_superati(cfg, radice, cancelli_originali):
    superato = lambda _c: {"esito": "superato", "valori": {}, "soglie": {}, "motivo": "ok"}  # noqa: E731
    for codice in ("G3", "G4", "G5"):
        register_gate(Gate(codice, "finto", True, superato))
    r = _esegui(cfg, radice)
    assert r.esito == "ammessa all'imbuto"     # G6 non disponibile: ammessa, NON validata


def test_conteggio_tentativi(cfg, radice):
    primo = _esegui(cfg, radice)
    secondo = _esegui(cfg, radice)
    righe = list(csv.reader((radice / "docs" / "experiments.csv").open(encoding="utf-8")))
    imbuti = [r for r in righe[1:] if r[2] == "collina:imbuto"]
    assert len(imbuti) == 2
    assert secondo.tentativi == 2 * primo.tentativi      # ogni esecuzione aggiunge le stesse righe (imbuto + cancelli)
    assert primo.tentativi == len(righe[1:]) // 2


def test_nessuna_lettura_della_finestra_bloccata(cfg, radice, monkeypatch):
    import tsystem.data.store as store

    def vietato(*_a, **_k):
        raise AssertionError("load_lock non deve mai essere chiamato dall'imbuto")

    monkeypatch.setattr(store, "load_lock", vietato)
    _esegui(cfg, radice)


def test_rifiuto_senza_collaudo(cfg, tmp_path):
    with pytest.raises(BacktesterNonCollaudato):
        _esegui(cfg, tmp_path)


def test_registro_validazione(cfg, radice):
    r = _esegui(cfg, radice, up_to="G1")
    p = record_validation(r, radice)
    record_validation(r, radice)
    righe = [x for x in p.read_text(encoding="utf-8").splitlines() if x.startswith("| 20")]
    assert len(righe) == 2 and "collina" in righe[0]
