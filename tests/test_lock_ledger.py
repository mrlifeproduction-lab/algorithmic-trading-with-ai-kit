"""Test del registro degli accessi e del registro dei tentativi (prompt 12.1).

Dati SINTETICI e cartelle temporanee: nessuna lettura della finestra bloccata reale e nessuna
modifica a state/ reale.
"""
from __future__ import annotations

import copy
import csv
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest import collaudo  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, complete_read, lock_summary, request_read  # noqa: E402
from tsystem.data.store import LockNotEnabledError, in_lock_mask, load_lock, save_processed  # noqa: E402
from tsystem.learning.experiment_log import experiments_summary, log_experiment, trials_for  # noqa: E402


@pytest.fixture()
def ambiente(tmp_path: Path):
    """Radice temporanea con i file del motore, un collaudo valido simulato e un criterio scritto."""
    for rel in collaudo.FILE_SOTTO_IMPRONTA:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(RADICE / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"superato": True, "impronte": collaudo.impronte(tmp_path)}), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "criterio.md").write_text("Rendimento netto positivo.", encoding="utf-8")
    cfg = copy.deepcopy(load_config(RADICE))
    cfg["settings"]["windows"].update(selection_start="2021-01-01", selection_end="2022-12-30", lock_start="2023-01-02")
    cfg["settings"]["data"]["warmup_days"] = 30
    cfg["settings"]["lock"].update(ledger_path="state/lock_ledger.json", require_validated_backtester=True)
    return cfg, tmp_path


def _richiedi(cfg, radice, decisione="sat1", impronta="p1", criterio="Rendimento netto positivo."):
    return request_read(cfg, decisione, impronta, "prova finale", criterio, "docs/criterio.md", radice=radice)


def _serie() -> pd.DataFrame:
    idx = pd.bdate_range("2022-06-01", "2023-06-30", name="date").astype("datetime64[ns]")
    v = 100 + np.arange(len(idx)) * 0.1
    return pd.DataFrame({"open": v, "high": v + 1, "low": v - 1, "close": v, "volume": 1000.0}, index=idx)


def test_nessuna_lettura_senza_criterio(ambiente):
    cfg, radice = ambiente
    with pytest.raises(LockLedgerError, match="criterio"):
        _richiedi(cfg, radice, criterio="  ")
    with pytest.raises(LockLedgerError, match="non esiste"):
        request_read(cfg, "x", "p", "scopo", "criterio", "docs/manca.md", radice=radice)
    with pytest.raises(LockLedgerError, match="scopo"):
        request_read(cfg, "x", "p", "", "criterio", "docs/criterio.md", radice=radice)


def test_nessuna_lettura_senza_collaudo_valido(ambiente):
    cfg, radice = ambiente
    motore = radice / "src/tsystem/backtest/engine.py"
    motore.write_text(motore.read_text(encoding="utf-8") + "\n# cambiato\n", encoding="utf-8")  # impronta diversa
    with pytest.raises(LockLedgerError, match="collaudato"):
        _richiedi(cfg, radice)


def test_una_sola_lettura_per_decisione_e_bruciata(ambiente):
    cfg, radice = ambiente
    _richiedi(cfg, radice)
    with pytest.raises(LockLedgerError, match="una sola volta"):
        _richiedi(cfg, radice)                       # stessi parametri
    with pytest.raises(LockLedgerError, match="BRUCIATA"):
        _richiedi(cfg, radice, impronta="p2")        # parametri cambiati dopo la lettura
    s = lock_summary(cfg, radice)
    assert s["letture"] == 1 and s["decisioni_bruciate"] == ["sat1"] and s["tentativi_rifiutati"] == 2


def test_criterio_modificato_dopo_la_richiesta(ambiente):
    cfg, radice = ambiente
    save_processed(_serie(), "TST", radice=radice)
    gettone = _richiedi(cfg, radice)
    (radice / "docs" / "criterio.md").write_text("Criterio cambiato dopo.", encoding="utf-8")
    with pytest.raises(LockNotEnabledError, match="modificato"):
        load_lock("TST", cfg, gettone, radice=radice)


def test_gettone_monouso(ambiente):
    cfg, radice = ambiente
    save_processed(_serie(), "TST", radice=radice)
    gettone = _richiedi(cfg, radice)
    load_lock("TST", cfg, gettone, radice=radice)
    complete_read(cfg, gettone, "superato", radice=radice)
    with pytest.raises(LockLedgerError, match="monouso"):
        complete_read(cfg, gettone, "di nuovo", radice=radice)
    save_processed(_serie(), "ALT", radice=radice)
    with pytest.raises(LockNotEnabledError, match="monouso"):
        load_lock("ALT", cfg, gettone, radice=radice)
    assert lock_summary(cfg, radice)["decisioni_lette"][0]["esito"] == "superato"


def test_registro_solo_aggiunte(ambiente):
    cfg, radice = ambiente
    _richiedi(cfg, radice)
    registro = radice / "state" / "lock_ledger.json"
    prima = registro.read_text(encoding="utf-8")
    with pytest.raises(LockLedgerError):
        _richiedi(cfg, radice)
    dopo = registro.read_text(encoding="utf-8")
    assert dopo.startswith(prima) and len(dopo) > len(prima)
    numeri = [json.loads(r)["n"] for r in dopo.splitlines()]
    assert numeri == list(range(1, len(numeri) + 1))


def test_load_lock_dati_e_maschera(ambiente):
    cfg, radice = ambiente
    save_processed(_serie(), "TST", radice=radice)
    df = load_lock("TST", cfg, _richiedi(cfg, radice), radice=radice)
    assert df.index.min() >= pd.Timestamp("2022-12-03")   # nessuna riga prima del riscaldamento
    m = in_lock_mask(df, cfg)
    assert not m[df.index < "2023-01-02"].any() and m[df.index >= "2023-01-02"].all()
    assert df.index.max() == pd.Timestamp("2023-06-30")


def test_load_lock_senza_gettone(ambiente):
    cfg, radice = ambiente
    with pytest.raises(LockNotEnabledError, match="gettone"):
        load_lock("TST", cfg, radice=radice)
    with pytest.raises(LockNotEnabledError, match="sconosciuto"):
        load_lock("TST", cfg, "gettone-inventato", radice=radice)


def test_conteggio_colpi_d_occhio(ambiente):
    cfg, radice = ambiente
    assert lock_summary(cfg, radice)["letture"] == 0
    _richiedi(cfg, radice, "core")
    _richiedi(cfg, radice, "sat1")
    assert lock_summary(cfg, radice)["letture"] == 2


def test_registro_tentativi_e_conteggi(tmp_path: Path):
    cfg = load_config(RADICE)
    (tmp_path / "docs").mkdir()
    with (tmp_path / "docs" / "experiments.csv").open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([["data", "idea", "finestra", "parametri", "esito", "note"],
                                 ["2026-01-01", "dip", "selezione", "a=1", "eseguito", ""]])
    assert log_experiment(cfg, "dip@IWM", "selezione", "a=1", "eseguito", radice=tmp_path) == 2
    log_experiment(cfg, "dip:imbuto", "selezione", "", "in corso", radice=tmp_path)
    log_experiment(cfg, "dipx", "selezione", "", "eseguito", radice=tmp_path)
    righe = list(csv.reader((tmp_path / "docs" / "experiments.csv").open(encoding="utf-8")))
    assert righe[0][:2] == ["id", "data"] and righe[1][0] == "1"       # intestazione estesa, righe conservate
    assert trials_for(cfg, "dip", radice=tmp_path) == 3                # «dipx» è un'altra idea
    riassunto = experiments_summary(cfg, radice=tmp_path)
    assert int(riassunto["tentativi"].sum()) == 4
