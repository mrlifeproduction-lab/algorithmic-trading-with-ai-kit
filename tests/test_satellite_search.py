"""Test della ricerca dei satelliti (prompt 13.2).

Tutti i prezzi e le strategie sono SINTETICI e dichiarati tali (backtest/synthetic.py):
- U1: vantaggio piantato (+0,4% al giorno per 5 giorni dopo ogni evento): satellite UTILE;
- U2: stessi eventi e stesso rumore di U1 ma vantaggio minore (+0,3%): satellite CORRELATO con U1;
- RW: passeggiata casuale con eventi casuali: satellite INUTILE;
- V1, V2: vantaggi piantati indipendenti (altri semi e altri eventi): satelliti utili e non correlati.
Cartelle temporanee: il vero docs/experiments.csv, state/ e config/ non vengono toccati.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest import collaudo  # noqa: E402
from tsystem.backtest import funnel  # noqa: E402
from tsystem.backtest import satellite_search as ss  # noqa: E402
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import save_processed  # noqa: E402

N, PRIMO = 2000, 300
EV1 = sy.spaced_events(N, 100, 12, seed=3, first=PRIMO - 50, last_margin=10)
EV2 = sy.spaced_events(N, 100, 12, seed=11, first=PRIMO - 50, last_margin=10)
EV3 = sy.spaced_events(N, 100, 12, seed=17, first=PRIMO - 50, last_margin=10)
U1, S_U1 = sy.planted_edge(N, 0.01, EV1, 5, 0.004, seed=5)       # SINTETICO: utile
U2, S_U2 = sy.planted_edge(N, 0.01, EV1, 5, 0.003, seed=5)       # SINTETICO: correlato con U1
V1, S_V1 = sy.planted_edge(N, 0.01, EV2, 5, 0.004, seed=21)      # SINTETICO: utile indipendente
V2, S_V2 = sy.planted_edge(N, 0.01, EV3, 5, 0.004, seed=23)      # SINTETICO: utile indipendente
RW, S_RW = sy.planted_edge(N, 0.01, EV2, 5, 0.0, seed=31)        # SINTETICO: nessun vantaggio
COLONNA = "profitto_netto"   # colonna dei profitti dei trade usata da metrics.profit_factor
PREZZI = {"U1": U1, "U2": U2, "V1": V1, "V2": V2, "RW": RW}
SEGNALI = [S_U1, S_U2, S_V1, S_V2, S_RW]


def evento(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """SINTETICA: tiene la posizione 5 giorni dopo ogni evento della serie numero p['serie']."""
    s = SEGNALI[int(p["serie"])].reindex(df.index).fillna(0)
    return pd.DataFrame({"signal": s.rolling(5, min_periods=1).max()}, index=df.index)


FUNZIONI = {"evento": evento}


def scheda(nome: str, ticker: str, serie: int) -> dict:
    return {"id": f"{nome}@{ticker}", "strategia": nome, "ticker": ticker, "tickers": [ticker],
            "type": "evento", "params": {"serie": serie}, "stop_pct": 5, "state": "candidata", "enabled": False}


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(RADICE))
    c["settings"]["windows"].update(selection_start=str(U1.index[PRIMO].date()),
                                    selection_end=str(U1.index[-1].date()))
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
    shutil.copytree(RADICE / "config", tmp_path / "config")
    return tmp_path


# ---------------------------------------------------------------- passo B

def test_sceglie_solo_l_utile(cfg, radice):
    """Tre satelliti: utile, correlato con l'utile, inutile → si sceglie solo l'utile."""
    schede = [scheda("utile", "U1", 0), scheda("correlato", "U2", 1), scheda("inutile", "RW", 4)]
    out = ss.sequential_selection(schede, cfg, PREZZI, signal_functions=FUNZIONI, radice=radice)
    assert out["scelti"] == ["utile@U1"]
    assert out["conto_vuoto"] and "VUOTO" in out["note"][0]
    assert out["panchina"]["correlato@U2"] == ss.MOTIVI_PANCHINA["correlazione"]
    assert out["panchina"]["inutile@RW"] == ss.MOTIVI_PANCHINA["miglioramento"]


def test_un_solo_satellite_per_ticker(cfg, radice):
    schede = [scheda("a", "U1", 0), scheda("b", "U1", 0)]
    out = ss.sequential_selection(schede, cfg, PREZZI, signal_functions=FUNZIONI, radice=radice)
    assert len(out["scelti"]) == 1
    escluso = ({"a@U1", "b@U1"} - set(out["scelti"])).pop()
    assert out["panchina"][escluso] == ss.MOTIVI_PANCHINA["ticker"]


def test_stop_al_limite_dei_satelliti(cfg, radice):
    """Tre satelliti utili e indipendenti, max_sleeves = 2 → due scelti, il terzo «posti esauriti»."""
    cfg["settings"]["allocation"]["max_sleeves"] = 2
    schede = [scheda("u", "U1", 0), scheda("v", "V1", 2), scheda("w", "V2", 3)]
    out = ss.sequential_selection(schede, cfg, PREZZI, signal_functions=FUNZIONI, radice=radice)
    assert len(out["scelti"]) == 2 <= cfg["settings"]["allocation"]["max_sleeves"]
    (in_panchina, motivo), = out["panchina"].items()
    assert motivo == ss.MOTIVI_PANCHINA["posti"]
    passi = out["passi"]
    secondo = passi[(passi["giro"] == 2) & (passi["esito"] == "scelto")].iloc[0]
    assert secondo["miglioramento_pct"] >= cfg["settings"]["selection"]["min_improvement_pct"]


def test_correlazione_sul_profitto_giornaliero():
    pnl = pd.DataFrame({"a": [1.0, -2.0, 3.0, 0.5], "b": [2.0, -4.0, 6.0, 1.0], "c": [0.0, 0.0, 0.0, 0.0]})
    assert ss._correlazione_massima(pnl, "b", ["a"]) == pytest.approx(1.0)
    assert math.isnan(ss._correlazione_massima(pnl, "b", ["c"]))   # componente senza variazioni: non definita


def test_tentativi_registrati(cfg, radice):
    schede = [scheda("utile", "U1", 0), scheda("inutile", "RW", 4)]
    out = ss.sequential_selection(schede, cfg, PREZZI, signal_functions=FUNZIONI, radice=radice)
    righe = pd.read_csv(radice / "docs" / "experiments.csv")
    prove = len(out["passi"][out["passi"]["rendimento_drawdown_conto"].notna()])
    assert (righe["idea"].str.endswith(":selezione")).sum() == prove


# ---------------------------------------------------------------- passo A

def test_passo_a_imbuto_senza_finestra_bloccata(cfg, radice, monkeypatch):
    import tsystem.data.store as store

    def vietato(*_a, **_k):
        raise AssertionError("load_lock non deve essere chiamato nei passi A–C")
    monkeypatch.setattr(store, "load_lock", vietato)
    t = ss.funnel_table([scheda("utile", "U1", 0)], cfg, PREZZI, signal_functions=FUNZIONI, radice=radice)
    assert list(t.columns) == ["scheda", "strategia", "ticker", "esito", "uscita", "motivo", "tentativi"]
    assert t.iloc[0]["esito"] in ("ammessa all'imbuto", "scartata") and t.iloc[0]["tentativi"] >= 1
    assert lock_summary(cfg, radice)["letture"] == 0


def test_rifiuto_senza_collaudo(cfg, tmp_path):
    with pytest.raises(BacktesterNonCollaudato):
        ss.sequential_selection([scheda("utile", "U1", 0)], cfg, PREZZI, signal_functions=FUNZIONI, radice=tmp_path)


# ---------------------------------------------------------------- passi C e D

def _finestra(cfg, radice, fine_selezione: int = 1400):
    save_processed(U1.rename_axis("date"), "U1", radice=radice)
    cfg["settings"]["windows"].update(selection_end=str(U1.index[fine_selezione].date()),
                                      lock_start=str(U1.index[fine_selezione + 1].date()))
    cfg["settings"]["lock"]["ledger_path"] = "state/lock_ledger.json"
    return scheda("utile", "U1", 0)


def test_nessuna_lettura_senza_criterio(cfg, radice):
    card = _finestra(cfg, radice)
    with pytest.raises(FileNotFoundError, match="criterio"):
        ss.read_lock_once(card, cfg, radice=radice, signal_functions=FUNZIONI)
    assert lock_summary(cfg, radice)["letture"] == 0


def test_una_lettura_e_poi_bruciata(cfg, radice):
    card = _finestra(cfg, radice)
    ss.write_criterion(card, cfg, radice)
    with pytest.raises(FileExistsError):
        ss.write_criterion(card, cfg, radice)                     # un criterio scritto non si riscrive
    out = ss.read_lock_once(card, cfg, radice=radice, signal_functions=FUNZIONI)
    assert out["esito"] == "superato" and out["misure"]["trade"] >= 10
    assert lock_summary(cfg, radice)["letture"] == 1
    with pytest.raises(LockLedgerError, match="una sola volta"):
        ss.read_lock_once(card, cfg, radice=radice, signal_functions=FUNZIONI)
    ritoccata = {**card, "params": {"serie": 1}}                   # ritocco dopo la lettura
    with pytest.raises(LockLedgerError, match="BRUCIATA"):
        ss.read_lock_once(ritoccata, cfg, radice=radice, signal_functions=FUNZIONI)


def test_non_decidibile_con_pochi_trade(cfg, radice):
    card = _finestra(cfg, radice)
    cfg["settings"]["selection"]["min_trades_lock"] = 10_000
    ss.write_criterion(card, cfg, radice)
    out = ss.read_lock_once(card, cfg, radice=radice, signal_functions=FUNZIONI)
    assert out["esito"] == "non decidibile"


def test_g6_non_legge_e_riporta_la_lettura(cfg, radice, monkeypatch):
    card = _finestra(cfg, radice)
    contesto = {"scheda": card, "cfg": cfg, "radice": radice}
    assert funnel._g6(contesto)["esito"] == "non disponibile"   # nessun gettone, nessuna lettura
    ss.write_criterion(card, cfg, radice)
    ss.read_lock_once(card, cfg, radice=radice, signal_functions=FUNZIONI)
    import tsystem.data.store as store
    monkeypatch.setattr(store, "load_lock", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("letto!")))
    assert funnel._g6(contesto)["esito"] == "superato"
    assert lock_summary(cfg, radice)["letture"] == 1             # G6 non ha consumato letture


def test_criterio_applicato_cosi_come_e(cfg):
    """Rendimento netto e profit factor calcolati a mano sui trade dati."""
    idx = pd.bdate_range("2025-01-01", periods=3)
    cfg["settings"]["selection"]["min_trades_lock"] = 3

    def risultato(finale, profitti):
        return type("R", (), {"equity": pd.Series([100.0, 100.0, finale], index=idx), "initial_capital": 100.0,
                              "trades": pd.DataFrame({COLONNA: profitti})})()
    # +3 +2 −1 → PF 5 / 1 = 5, rendimento +4% → superato
    assert ss.evaluate_lock(risultato(104.0, [3.0, 2.0, -1.0]), cfg)[0] == "superato"
    # +1 +1 −3 → PF 2 / 3 < 1, rendimento −1% → non superato
    assert ss.evaluate_lock(risultato(99.0, [1.0, 1.0, -3.0]), cfg)[0] == "non superato"
    # nessuna perdita e rendimento positivo → vale come PF > 1
    assert ss.evaluate_lock(risultato(103.0, [1.0, 1.0, 1.0]), cfg)[0] == "superato"
    # due soli trade con min 3 → non decidibile
    assert ss.evaluate_lock(risultato(104.0, [3.0, 1.0]), cfg)[0] == "non decidibile"


# ---------------------------------------------------------------- esito in strategies.yaml

@pytest.mark.parametrize("esito,attesi", [
    ("superato", {"state": "attiva", "enabled": True, "bench": False}),
    ("non superato", {"state": "fuori", "enabled": False, "bench": False}),
    ("non decidibile", {"state": "candidata", "enabled": False, "bench": True}),
])
def test_esito_scritto_solo_nel_satellite(radice, esito, attesi):
    percorso = radice / "config" / "strategies.yaml"
    testo = percorso.read_text(encoding="utf-8").replace("tickers: []            # vuoto", 'tickers: ["SPY"]       # vuoto', 1)
    percorso.write_text(testo, encoding="utf-8")
    prima = yaml.safe_load(testo)
    card = {"id": "dip_rsi2_esempio@SPY", "strategia": "dip_rsi2_esempio"}
    ss.apply_outcome(card, esito, radice)
    dopo_testo = percorso.read_text(encoding="utf-8")
    dopo = yaml.safe_load(dopo_testo)
    s = dopo["sleeves"][0]
    assert {k: s.get(k) for k in attesi} == attesi
    assert s["params"] == prima["sleeves"][0]["params"]            # nessun ritocco dei parametri
    assert dopo["sleeves"][1] == prima["sleeves"][1] and dopo["core"] == prima["core"]
    assert "# resta false fino ai test" in dopo_testo               # i commenti restano


def test_esito_rifiutato_con_piu_ticker(radice):
    percorso = radice / "config" / "strategies.yaml"
    testo = percorso.read_text(encoding="utf-8")
    percorso.write_text(testo.replace("tickers: []            # vuoto", 'tickers: ["SPY", "QQQ"] # vuoto', 1),
                        encoding="utf-8")
    with pytest.raises(ValueError, match="più ticker"):
        ss.apply_outcome({"id": "dip_rsi2_esempio@SPY", "strategia": "dip_rsi2_esempio"}, "superato", radice)
