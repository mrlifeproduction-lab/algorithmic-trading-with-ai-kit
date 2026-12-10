"""Collaudo del backtester (prompt 11.3): test A–E su prezzi SINTETICI.

Parametri e intervalli: costante PARAMETRI in src/tsystem/backtest/collaudo.py, derivati in
docs/collaudo_backtester.md PRIMA dell'esecuzione. Se un test fallisce si corregge il motore.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest import collaudo  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402


@pytest.fixture(scope="module")
def cfg() -> dict:
    return load_config(RADICE)


def test_intervalli_come_nel_documento():
    testo = (RADICE / "docs" / "collaudo_backtester.md").read_text(encoding="utf-8")
    # il documento usa il segno meno tipografico (−): si confronta il valore assoluto
    for valore in (*collaudo.INTERVALLO_A, *collaudo.INTERVALLO_B):
        assert f"{abs(valore):.4f}".replace(".", ",") in testo, valore


def test_a_vantaggio_piantato(cfg):
    e = collaudo.test_a(cfg)
    assert e["superato"], e


def test_b_rumore_puro(cfg):
    e = collaudo.test_b(cfg)
    assert e["superato"], e


def test_c_segnale_truffaldino(cfg):
    e = collaudo.test_c(cfg)
    assert e["superato"], e
    assert e["guardia_lo_rifiuta"]


def test_d_identita_e_invarianze(cfg):
    e = collaudo.test_d(cfg)
    assert e["superato"], e


def test_e_tempistica(cfg):
    e = collaudo.test_e(cfg)
    assert e["superato"], e


def _radice_finta(tmp_path: Path) -> Path:
    for rel in collaudo.FILE_SOTTO_IMPRONTA:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(RADICE / rel, dest)
    return tmp_path


def test_rifiuto_senza_collaudo(tmp_path):
    radice = _radice_finta(tmp_path)
    with pytest.raises(collaudo.BacktesterNonCollaudato, match="prompt 11.3"):
        collaudo.require_validated_backtester(radice)


def test_rifiuto_dopo_modifica_e_dopo_fallimento(tmp_path):
    radice = _radice_finta(tmp_path)
    (radice / "state").mkdir()
    stato = {"superato": True, "impronte": collaudo.impronte(radice)}
    (radice / "state" / "backtester_validated.json").write_text(json.dumps(stato), encoding="utf-8")
    collaudo.require_validated_backtester(radice)          # valido
    motore = radice / "src/tsystem/backtest/engine.py"
    motore.write_text(motore.read_text(encoding="utf-8") + "\n# modifica\n", encoding="utf-8")
    with pytest.raises(collaudo.BacktesterNonCollaudato):
        collaudo.require_validated_backtester(radice)      # file cambiato
    stato = {"superato": False, "impronte": collaudo.impronte(radice)}
    (radice / "state" / "backtester_validated.json").write_text(json.dumps(stato), encoding="utf-8")
    with pytest.raises(collaudo.BacktesterNonCollaudato, match="NON è stato superato"):
        collaudo.require_validated_backtester(radice)
