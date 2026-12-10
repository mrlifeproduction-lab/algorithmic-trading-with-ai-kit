"""Test della ricerca del core (prompt 13.1). Serie SINTETICHE dichiarate tali, cartelle temporanee:
nessuna lettura della finestra bloccata reale e nessuna modifica dei file reali."""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest import collaudo  # noqa: E402
from tsystem.backtest import core_search as cs  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import save_processed  # noqa: E402

N = 1250


def serie(rend, seed: int, vol: float) -> pd.DataFrame:
    """Prezzi SINTETICI: rendimenti giornalieri dati + rumore; apertura = chiusura precedente."""
    rng = np.random.default_rng(seed)
    r = np.asarray(rend, dtype=float) + rng.normal(0, vol, len(rend))
    close = 100 * np.cumprod(1 + r)
    apertura = np.r_[100.0, close[:-1]]
    idx = pd.bdate_range("2010-01-04", periods=len(rend), name="date").astype("datetime64[ns]")
    return pd.DataFrame({"open": apertura, "high": np.maximum(apertura, close) * 1.002,
                         "low": np.minimum(apertura, close) * 0.998, "close": close, "volume": 1e6}, index=idx)


# SINTETICI: motore con un crollo lungo (il core lo evita), motore «ondulato» con periodo pari alla media
# (il core compra in alto e vende in basso), motore in salita regolare (non attraversa mai la media), rifugio calmo.
CROLLO = serie([0.0008] * 600 + [-0.003] * 150 + [0.0008] * 500, 1, 0.004)
_t = np.arange(N)
_livello = 100 * (1 + 0.15 * np.sin(2 * np.pi * _t / 100))
ONDE = serie(np.r_[0, np.diff(_livello) / _livello[:-1]], 3, 0.002)
SALITA = serie([0.0006] * N, 4, 0.002)
RIFUGIO = serie([0.0001] * N, 2, 0.001)


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["settings"]["windows"].update(selection_start=str(CROLLO.index[300].date()),
                                    selection_end=str(CROLLO.index[-1].date()))
    c["settings"]["regimes"]["vol_baseline_lookback"] = 60
    c["settings"]["universe"].update(engine_candidates=["ENG"], safe_candidates=["SAF", "BAD"])
    c["strategies"]["core"].update(trend_sma=100, trend_buffer_pct=1.0)
    return c


@pytest.fixture()
def radice(tmp_path: Path) -> Path:
    for rel in collaudo.FILE_SOTTO_IMPRONTA:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(RADICE / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"superato": True, "impronte": collaudo.impronte(tmp_path)}), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "config").mkdir()
    shutil.copy(RADICE / "config" / "strategies.yaml", tmp_path / "config" / "strategies.yaml")
    return tmp_path


def _coppie(cfg):
    studio = pd.DataFrame({"ticker": ["SAF", "BAD"], "difensivo": ["difensivo", "non difensivo"]})
    return cs.candidate_pairs(cfg, studio)


def test_passo1_esclude_rifugi_non_difensivi(cfg):
    p = _coppie(cfg)
    assert p[["engine", "safe", "inclusa"]].values.tolist() == [["ENG", "SAF", True], ["ENG", "BAD", False]]
    assert "non difensivo" in p.iloc[1]["motivo"]


def test_core_che_riduce_il_drawdown_passa(cfg, radice):
    out = cs.search_pairs(_coppie(cfg), cfg, {"ENG": CROLLO, "SAF": RIFUGIO}, radice=radice)
    riga = out["tabella"].iloc[0]
    assert riga["passa"] and abs(riga["core_drawdown_max_pct"]) < abs(riga["rif_drawdown_max_pct"])
    assert out["scelta"]["safe"] == "SAF"


def test_core_che_non_riduce_il_drawdown_non_passa(cfg, radice):
    out = cs.search_pairs(_coppie(cfg), cfg, {"ENG": ONDE, "SAF": RIFUGIO}, radice=radice)
    assert not out["tabella"].iloc[0]["passa"] and out["scelta"] is None
    assert "drawdown" in out["tabella"].iloc[0]["motivo"]


def test_vicini_collina_e_picco(cfg, radice):
    dati = {"ENG": CROLLO, "SAF": RIFUGIO}
    scelta = cs.search_pairs(_coppie(cfg), cfg, dati, radice=radice)["scelta"]
    vicini = cs.core_neighbors(scelta, cfg, dati, radice=radice)
    assert vicini["esito"] == "collina" and len(vicini["tabella"]) == 4    # sma 80 e 120; fascia 0 e 2
    # «picco» costruito: una base con rendimento/drawdown irraggiungibile dai vicini → non ammesso
    finta = {**scelta, "core_rendimento_drawdown": 1000.0}
    assert cs.core_neighbors(finta, cfg, dati, radice=radice)["esito"] == "picco"


def test_passi_1_3_non_leggono_la_finestra_bloccata(cfg, radice, monkeypatch):
    import tsystem.data.store as store
    monkeypatch.setattr(store, "load_lock", lambda *a, **k: (_ for _ in ()).throw(AssertionError("vietato")))
    dati = {"ENG": CROLLO, "SAF": RIFUGIO}
    scelta = cs.search_pairs(_coppie(cfg), cfg, dati, radice=radice)["scelta"]
    cs.core_neighbors(scelta, cfg, dati, radice=radice)


def test_rifiuto_senza_collaudo(cfg, tmp_path):
    with pytest.raises(BacktesterNonCollaudato):
        cs.search_pairs(_coppie(cfg), cfg, {"ENG": CROLLO, "SAF": RIFUGIO}, radice=tmp_path)


def _prepara_finestra(cfg, radice, motore: pd.DataFrame, fine_selezione: int = 900):
    save_processed(motore, "ENG", radice=radice)
    save_processed(RIFUGIO, "SAF", radice=radice)
    cfg["settings"]["windows"].update(selection_end=str(motore.index[fine_selezione].date()),
                                      lock_start=str(motore.index[fine_selezione + 1].date()))
    cfg["settings"]["lock"]["ledger_path"] = "state/lock_ledger.json"
    return {"engine": "ENG", "safe": "SAF", "trend_sma": 100, "trend_buffer_pct": 1.0}


def test_nessuna_lettura_senza_criterio_scritto(cfg, radice):
    scelta = _prepara_finestra(cfg, radice, CROLLO)
    with pytest.raises(FileNotFoundError, match="criterio"):
        cs.read_lock_once(scelta, cfg, radice=radice)
    assert lock_summary(cfg, radice)["letture"] == 0


def test_una_sola_lettura_e_esito(cfg, radice):
    scelta = _prepara_finestra(cfg, radice, CROLLO, fine_selezione=550)   # il crollo cade nella finestra bloccata
    cs.write_criterion(scelta, cfg, radice)
    out = cs.read_lock_once(scelta, cfg, radice=radice)
    assert out["esito"] == "superato" and out["cambi"] >= 1
    assert lock_summary(cfg, radice)["letture"] == 1
    with pytest.raises(LockLedgerError, match="una sola volta"):
        cs.read_lock_once(scelta, cfg, radice=radice)


def test_non_decidibile_se_il_motore_non_attraversa_mai_la_media(cfg, radice):
    scelta = _prepara_finestra(cfg, radice, SALITA)
    cs.write_criterion(scelta, cfg, radice)
    out = cs.read_lock_once(scelta, cfg, radice=radice)
    assert out["cambi"] == 0 and out["esito"] == "non decidibile"


def test_criterio_applicato_cosi_come_e():
    core, rif = {"drawdown_max_pct": -5.0, "rendimento_netto_pct": 2.0}, {"drawdown_max_pct": -10.0}
    assert cs.evaluate_lock(core, rif, 3)[0] == "superato"
    assert cs.evaluate_lock({**core, "rendimento_netto_pct": -0.1}, rif, 3)[0] == "non superato"
    assert cs.evaluate_lock({**core, "drawdown_max_pct": -10.0}, rif, 3)[0] == "non superato"
    assert cs.evaluate_lock(core, rif, 0)[0] == "non decidibile"


@pytest.mark.parametrize("esito,stato,engine", [("superato", "attiva", "SPY"), ("non superato", "fuori", None),
                                                 ("non decidibile", "in_osservazione", "SPY")])
def test_esito_scritto_solo_nel_blocco_core(radice, esito, stato, engine):
    percorso = radice / "config" / "strategies.yaml"
    prima = yaml.safe_load(percorso.read_text(encoding="utf-8"))
    cs.apply_outcome(esito, {"engine": "SPY", "safe": "GLD", "trend_sma": 200, "trend_buffer_pct": 0.0}, radice)
    testo = percorso.read_text(encoding="utf-8")
    dopo = yaml.safe_load(testo)
    assert dopo["core"]["state"] == stato and dopo["core"]["engine"] == engine
    assert dopo["sleeves"] == prima["sleeves"]                    # i satelliti non cambiano
    assert "# ticker del motore" in testo                         # i commenti restano
    if esito == "non superato":
        assert dopo["core"]["trend_sma"] == prima["core"]["trend_sma"]   # nessun ritocco dei parametri
