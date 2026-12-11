"""Test del conto completo (prompt 13.3).

Prezzi e strategie SINTETICI e dichiarati tali:
- ENG: motore con un crollo lungo a metà storia; SAF: rifugio calmo (per il core);
- U1, U1B: due copie IDENTICHE di una serie con vantaggio piantato (backtest/synthetic.py);
- la funzione di segnale «evento» tiene la posizione 5 giorni dopo ogni evento piantato.
Cartelle temporanee: il vero state/ e il vero registro degli accessi non vengono toccati.
"""
from __future__ import annotations

import copy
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
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.portfolio import account as ac  # noqa: E402
from tsystem.portfolio.allocation import ContoVuoto, assemble_components  # noqa: E402

N, PRIMO = 1500, 300


def serie(rend, seed: int, vol: float) -> pd.DataFrame:
    """Prezzi SINTETICI: rendimenti dati + rumore; apertura = chiusura precedente."""
    rng = np.random.default_rng(seed)
    r = np.asarray(rend, dtype=float) + rng.normal(0, vol, len(rend))
    close = 100 * np.cumprod(1 + r)
    apertura = np.r_[100.0, close[:-1]]
    idx = pd.bdate_range("2000-01-03", periods=len(rend), name="date")
    return pd.DataFrame({"open": apertura, "high": np.maximum(apertura, close) * 1.002,
                         "low": np.minimum(apertura, close) * 0.998, "close": close, "volume": 1e6}, index=idx)


ENG = serie([0.0008] * 700 + [-0.003] * 150 + [0.0008] * 650, 1, 0.004)
SAF = serie([0.0001] * N, 2, 0.001)
EVENTI = sy.spaced_events(N, 80, 12, seed=3, first=PRIMO - 50, last_margin=10)
U1, S_U1 = sy.planted_edge(N, 0.01, EVENTI, 5, 0.004, seed=5)
U1 = U1.set_axis(ENG.index)
S_U1 = S_U1.set_axis(ENG.index)
DATI = {"ENG": ENG, "SAF": SAF, "U1": U1, "U1B": U1.copy()}


def evento(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    s = S_U1.reindex(df.index).fillna(0)
    return pd.DataFrame({"signal": s.rolling(5, min_periods=1).max()}, index=df.index)


FUNZIONI = {"dip_buy": evento}
PARAMS = {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10}


def satellite(ident: str, ticker: str, attivo: bool = True) -> dict:
    return {"id": ident, "type": "dip_buy", "tickers": [ticker], "params": dict(PARAMS), "stop_pct": 5,
            "enabled": attivo, "state": "attiva" if attivo else "candidata"}


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["settings"]["windows"].update(selection_start=str(ENG.index[PRIMO].date()),
                                    selection_end=str(ENG.index[-1].date()))
    c["settings"]["regimes"]["vol_baseline_lookback"] = 60
    c["settings"]["universe"].update(engine_candidates=["ENG"], safe_candidates=["SAF"],
                                     sleeve_tickers=["U1", "U1B"])
    c["strategies"]["core"].update(engine="ENG", safe="SAF", trend_sma=100, trend_buffer_pct=1.0, state="attiva")
    c["strategies"]["sleeves"] = [satellite("s1", "U1"), satellite("spento", "U1B", attivo=False)]
    return c


@pytest.fixture()
def radice(tmp_path: Path) -> Path:
    for rel in collaudo.FILE_SOTTO_IMPRONTA:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(RADICE / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"superato": True, "impronte": collaudo.impronte(tmp_path)}), encoding="utf-8")
    return tmp_path


def _conto(cfg, radice, **kw):
    return ac.run_account(cfg, data=DATI, signal_functions=FUNZIONI, radice=radice, **kw)


def test_assemblati_solo_gli_attivi(cfg):
    componenti, _ = assemble_components(cfg, DATI, FUNZIONI)
    assert [c.id for c in componenti] == ["core", "s1"]


def test_pesi_core_piu_satelliti_non_oltre_1(cfg):
    componenti, _ = assemble_components(cfg, DATI, FUNZIONI)
    somma = sum(c.weights.reindex(columns=["ENG", "SAF", "U1"], fill_value=0.0) for c in componenti).sum(axis=1)
    assert (somma <= 1 + 1e-12).all() and (somma > 0.69).any()


def test_contributi_sommano_al_profitto(cfg, radice):
    rep = _conto(cfg, radice)
    c = rep.contributi.set_index("componente")["profitto"]
    profitto = rep.risultato.equity.iloc[-1] - rep.risultato.initial_capital
    assert c.drop("TOTALE").sum() == pytest.approx(profitto, rel=1e-9, abs=1e-6)   # identità contabile
    assert rep.riferimenti["solo motore"] is not None and rep.riferimenti["solo core"] is not None


def test_correlazione_di_due_componenti_identici(cfg, radice):
    cfg["strategies"]["sleeves"] = [satellite("s1", "U1"), satellite("s2", "U1B")]
    rep = _conto(cfg, radice)
    assert rep.correlazioni.loc["s1", "s2"] == pytest.approx(1.0)


def test_conto_piccolo_non_apre_ordini(cfg, radice):
    cfg["settings"]["account"]["starting_capital"] = 200      # 10% di 200 = 20 < valore minimo 50
    rep = _conto(cfg, radice)
    piccolo = rep.conto_piccolo
    assert len(piccolo) == 3 and (piccolo["ordini_di_entrata"] > 0).all()
    # il satellite (peso <= 0,1) non può mai aprirsi: almeno le sue entrate non si aprono
    assert (piccolo["non_aperti"] > 0).all()
    assert list(piccolo["non_aperti"]) == sorted(piccolo["non_aperti"])   # meno capitale → non meno ordini persi


def test_interventi_del_rischio_contati(cfg, radice):
    cfg["risk"]["pause_drawdown_pct"] = 0.5                  # soglia di pausa minuscola (SOLO per il test)
    rep = _conto(cfg, radice)
    assert len(rep.interventi_rischio) > 0 and "pausa" in set(rep.interventi_rischio["decisione"])
    assert 1 <= rep.iterazioni <= ac.ITERAZIONI_MASSIME
    senza = copy.deepcopy(cfg)
    senza["risk"]["pause_drawdown_pct"] = 99
    rep_libero = _conto(senza, radice)
    # i limiti possono solo ridurre: con la pausa non si fanno più trade che senza
    assert len(rep.risultato.trades) <= len(rep_libero.risultato.trades)


def test_conto_vuoto(cfg, radice):
    cfg["strategies"]["core"]["state"] = "candidata"
    cfg["strategies"]["sleeves"] = []
    with pytest.raises(ContoVuoto):
        _conto(cfg, radice)


def test_filtro_di_mercato(cfg, radice):
    with pytest.raises(ValueError, match="7.2"):
        _conto(cfg, radice, with_market_filter=True)
    cfg["settings"]["market_filter"] = {"enabled": False}
    rep = _conto(cfg, radice, with_market_filter=True)
    assert any("NON applicato" in n for n in rep.note)


def test_nessuna_lettura_della_finestra_bloccata(cfg, radice, monkeypatch):
    import tsystem.data.store as store
    monkeypatch.setattr(store, "load_lock", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("letto!")))
    _conto(cfg, radice)
    with pytest.raises(ValueError, match="gettone"):
        ac.run_account(cfg, window="lock", signal_functions=FUNZIONI, radice=radice)


def test_rifiuto_senza_collaudo(cfg, tmp_path):
    with pytest.raises(BacktesterNonCollaudato):
        ac.run_account(cfg, data=DATI, signal_functions=FUNZIONI, radice=tmp_path)


def test_criterio_del_conto(cfg, radice):
    rep = _conto(cfg, radice)
    esito, motivo = ac.evaluate_lock(rep)
    r, rif = rep.risultato, rep.riferimenti["solo motore"]
    rend = r.equity.iloc[-1] / r.initial_capital - 1
    dd = (r.equity / r.equity.cummax() - 1).min()                 # drawdown calcolato qui, a parte
    dd_rif = (rif.equity / rif.equity.cummax() - 1).min()
    assert esito in ("superato", "non superato") and "solo motore" in motivo
    assert (esito == "superato") == bool(rend > 0 and abs(dd) <= abs(dd_rif))
    corto = copy.copy(rep)
    corto.risultato = copy.copy(rep.risultato)
    corto.risultato.equity = rep.risultato.equity.iloc[:10]
    assert ac.evaluate_lock(corto)[0] == "non decidibile"


def test_lettura_bloccata_una_sola_volta(cfg, radice):
    from tsystem.data.lock_ledger import LockLedgerError, lock_summary
    from tsystem.data.store import save_processed
    for t, df in DATI.items():
        save_processed(df, t, radice=radice)
    cfg["settings"]["windows"].update(selection_end=str(ENG.index[999].date()), lock_start=str(ENG.index[1000].date()))
    cfg["settings"]["lock"]["ledger_path"] = "state/lock_ledger.json"
    (radice / "docs").mkdir(exist_ok=True)
    with pytest.raises(FileNotFoundError, match="criterio"):
        ac.read_lock_once(cfg, radice=radice, signal_functions=FUNZIONI)
    ac.write_criterion(radice)
    with pytest.raises(FileExistsError):
        ac.write_criterion(radice)
    out = ac.read_lock_once(cfg, radice=radice, signal_functions=FUNZIONI)
    assert out["esito"] in ("superato", "non superato", "non decidibile")
    assert out["rapporto"].risultato.equity.index[0] == ENG.index[1000]   # il conto parte dalla finestra bloccata
    assert lock_summary(cfg, radice)["letture"] == 1
    with pytest.raises(LockLedgerError, match="una sola volta"):
        ac.read_lock_once(cfg, radice=radice, signal_functions=FUNZIONI)
