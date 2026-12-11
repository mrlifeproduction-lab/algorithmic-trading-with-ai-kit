"""Test della riconciliazione e del riallineamento esplicito (prompt 14.3).

Stato e broker sono SINTETICI e dichiarati tali: posizioni e ordini inventati nel FakeBroker.
Nessuna rete.
"""
from __future__ import annotations

import copy
import shutil
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "scripts"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import reconcile as rc  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.broker_base import BrokerAuthError, OrderRequest  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402

OGGI = date(2026, 12, 10)
STOP_ID = "ts-20261202-sat1-XLK-s-st-aaaaaa"


@pytest.fixture()
def cfg() -> dict[str, Any]:
    c = copy.deepcopy(load_config(RADICE))
    c["strategies"]["sleeves"] = [{"id": "sat1", "tickers": ["XLK"], "stop_pct": 5}]
    return c


def _scenario() -> tuple[FakeBroker, dict[str, Any]]:
    """Conto coerente: core 100 SPY, satellite 10 XLK con stop vivo (SINTETICO)."""
    fb = FakeBroker(capitale=100_000)
    fb.submit_order(OrderRequest("c-spy", "SPY", "buy", 100, "open"))
    fb.submit_order(OrderRequest("c-xlk", "XLK", "buy", 10, "open"))
    fb.set_open_prices({"SPY": 500.0, "XLK": 200.0})
    fb.submit_order(OrderRequest(STOP_ID, "XLK", "sell", 10, "stop", stop_price=190.0))
    stato = st.empty_state()
    stato["max_equity"] = 101_000.0
    stato["positions"] = [
        {"component": "core", "ticker": "SPY", "shares": 100, "entry_date": "2026-12-01", "entry_price": 500.0,
         "stop_pct": None, "stop_price": None, "stop_order_id": None, "status": "aperta"},
        {"component": "sat1", "ticker": "XLK", "shares": 10, "entry_date": "2026-12-01", "entry_price": 200.0,
         "stop_pct": 5, "stop_price": 190.0, "stop_order_id": STOP_ID, "status": "aperta"},
    ]
    stato["pending_orders"] = [
        {"client_order_id": "c-spy", "status": "eseguito", "ticker": "SPY"},
        {"client_order_id": "c-xlk", "status": "eseguito", "ticker": "XLK"},
        {"client_order_id": STOP_ID, "status": "accettato", "ticker": "XLK", "component": "sat1", "side": "sell",
         "order_type": "stop", "qty": 10},
    ]
    return fb, stato


def _riconcilia(stato: dict[str, Any], fb: FakeBroker, cfg: dict[str, Any]) -> rc.ReconcileReport:
    prima_stato, prima_ordini = copy.deepcopy(stato), copy.deepcopy(fb.ordini)
    prima_pos, prima_cash = dict(fb.posizioni), fb.cash
    inizio = len(fb.chiamate)
    r = rc.reconcile(stato, fb, cfg, OGGI)
    nuove = fb.chiamate[inizio:]
    # la riconciliazione non modifica mai né lo stato né il broker
    assert stato == prima_stato and fb.ordini == prima_ordini
    assert fb.posizioni == prima_pos and fb.cash == prima_cash
    assert "submit_order" not in nuove and "cancel_order" not in nuove
    return r


def test_tutto_coincide(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "ok" and r.blocking_reasons == []
    assert r.account["drawdown_pct"] == pytest.approx((101_000 - 100_000) / 101_000 * 100, rel=1e-6)
    assert {s["outcome"] for s in r.stops} == {"stop presente"}


def test_conto_vuoto_stato_vuoto_ok(cfg: dict[str, Any]) -> None:
    r = _riconcilia(st.empty_state(), FakeBroker(), cfg)
    assert r.outcome == "ok"


def test_quantita_diversa(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    stato["positions"][0]["shares"] = 90
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "blocco" and r.positions[0]["outcome"] == "quantità diversa"
    assert any("10 azioni in più" in riga for riga in rc.explain(r))


def test_posizione_mancante_presso_il_broker(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.posizioni.pop("SPY")
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "blocco"
    assert next(p for p in r.positions if p["ticker"] == "SPY")["outcome"] == "mancante presso il broker"


def test_extra_presso_il_broker(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.posizioni["QQQ"] = (1, 400.0)  # azione comprata a mano dal sito (SINTETICO)
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "blocco"
    assert next(p for p in r.positions if p["ticker"] == "QQQ")["outcome"] == "extra presso il broker"


def test_ticker_fuori_universo_solo_avviso(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.posizioni["ZZZZ"] = (3, 10.0)
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "avviso" and r.unmanaged == [{"ticker": "ZZZZ", "qty_broker": 3}]


def test_ordine_sconosciuto(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.submit_order(OrderRequest("manuale-1", "SPY", "sell", 5, "open"))
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "blocco" and any(o["outcome"] == "ordine sconosciuto" for o in r.orders)


def test_ordine_sparito(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    stato["pending_orders"].append({"client_order_id": "fantasma", "status": "accettato", "ticker": "IWM"})
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "blocco" and any(o["outcome"] == "ordine sparito" for o in r.orders)


def test_stop_mancante(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.ordini[next(k for k, o in fb.ordini.items() if o["client_order_id"] == STOP_ID)]["status"] = "annullato"
    stato["pending_orders"][2]["status"] = "annullato"
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "blocco" and any(s["outcome"] == "stop mancante" for s in r.stops)


def test_stop_del_core_non_richiesto_ok(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.submit_order(OrderRequest("stop-core", "SPY", "sell", 100, "stop", stop_price=400.0))
    stato["positions"][0]["stop_order_id"] = "stop-core"
    stato["pending_orders"].append({"client_order_id": "stop-core", "status": "accettato", "ticker": "SPY"})
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "ok"
    assert any(s["outcome"] == "stop presente (non richiesto)" for s in r.stops)


def test_entrata_in_coda_non_e_differenza(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.submit_order(OrderRequest("c-iwm", "IWM", "buy", 5, "open"))
    stato["positions"].append({"component": "core", "ticker": "IWM", "shares": 5, "entry_date": "2026-12-10",
                               "entry_price": None, "stop_pct": None, "stop_price": None, "stop_order_id": None,
                               "status": "in_ingresso"})
    stato["pending_orders"].append({"client_order_id": "c-iwm", "status": "accettato", "ticker": "IWM"})
    assert _riconcilia(stato, fb, cfg).outcome == "ok"


def test_esecuzione_parziale_riconosciuta(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.frazione_parziale["IWM"] = 0.6
    fb.submit_order(OrderRequest("c-iwm", "IWM", "buy", 10, "open"))
    fb.set_open_prices({"IWM": 200.0})
    stato["positions"].append({"component": "core", "ticker": "IWM", "shares": 10, "entry_date": "2026-12-10",
                               "entry_price": None, "stop_pct": None, "stop_price": None, "stop_order_id": None,
                               "status": "in_ingresso"})
    stato["pending_orders"].append({"client_order_id": "c-iwm", "status": "accettato", "ticker": "IWM",
                                    "component": "core", "side": "buy", "order_type": "open", "qty": 10})
    r = _riconcilia(stato, fb, cfg)
    assert r.outcome == "blocco"
    iwm = next(p for p in r.positions if p["ticker"] == "IWM")
    assert (iwm["qty_state"], iwm["qty_broker"], iwm["entry_pending"]) == (0, 6, True)
    assert any(o["outcome"] == "stato diverso" and o["broker_status"] == "parzialmente_eseguito" for o in r.orders)
    assert any("controllo mattutino" in riga for riga in rc.explain(r))


def test_broker_non_leggibile_e_autenticazione(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.rete_assente = True
    r = rc.reconcile(stato, fb, cfg, OGGI)
    assert r.outcome == "blocco" and "non leggibile" in r.errors[0]
    fb.rete_assente, fb.chiavi_errate = False, True
    with pytest.raises(BrokerAuthError):  # non viene inghiottito
        rc.reconcile(stato, fb, cfg, OGGI)


# ---------------------------------------------------------------- script
def _progetto(tmp_path: Path, stato: dict[str, Any]) -> Path:
    shutil.copytree(RADICE / "config", tmp_path / "config")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "change_log.md").write_text("# Registro\n", encoding="utf-8")
    st.save_state(stato, tmp_path / "state" / "state.json")
    return tmp_path


def _con_satellite(radice: Path) -> None:
    p = radice / "config" / "strategies.yaml"
    testo = p.read_text(encoding="utf-8")
    p.write_text(testo.replace("id: breakout_50_20_esempio", "id: sat1"), encoding="utf-8")


def test_script_reconcile_codici(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import reconcile as script

    fb, stato = _scenario()
    radice = _progetto(tmp_path, stato)
    _con_satellite(radice)
    assert script.main(radice, fabbrica=lambda c, r: fb, oggi=OGGI) == 0
    fb.posizioni["QQQ"] = (1, 400.0)
    assert script.main(radice, fabbrica=lambda c, r: fb, oggi=OGGI) == 2
    fb.chiavi_errate = True
    assert script.main(radice, fabbrica=lambda c, r: fb, oggi=OGGI) == 3
    assert "AUTENTICAZIONE" in capsys.readouterr().out


def test_reconcile_apply_conferma_copia_e_dry_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import reconcile_apply as script

    fb, stato = _scenario()
    fb.posizioni["SPY"] = (90, 500.0)  # 10 azioni vendute a mano (SINTETICO)
    radice = _progetto(tmp_path, stato)
    _con_satellite(radice)
    percorso = radice / "state" / "state.json"
    originale = percorso.read_bytes()
    log_prima = (radice / "docs" / "change_log.md").read_text(encoding="utf-8")
    # --dry-run: nessuna modifica
    assert script.main(["--dry-run"], radice, fabbrica=lambda c, r: fb, oggi=OGGI) == 0
    assert percorso.read_bytes() == originale
    # senza frase: nessuna modifica
    assert script.main([], radice, fabbrica=lambda c, r: fb, chiedi=lambda _: "si", oggi=OGGI) == 1
    assert percorso.read_bytes() == originale and not (radice / "state" / "backups").exists()
    # con la frase: cambia solo la quantità di SPY, copia di sicurezza, change_log aggiornato
    ordini_broker = copy.deepcopy(fb.ordini)
    codice = script.main([], radice, fabbrica=lambda c, r: fb, chiedi=lambda _: script.FRASE, oggi=OGGI)
    assert codice == 0
    nuovo = st.load_state(percorso)
    assert st.find_position(nuovo, "core", "SPY")["shares"] == 90  # type: ignore[index]
    vecchio = st.load_state(radice / "state" / "state.json.bak")
    nuovo_senza = copy.deepcopy(nuovo)
    st.find_position(nuovo_senza, "core", "SPY")["shares"] = 100  # type: ignore[index]
    assert nuovo_senza == vecchio  # nient'altro è cambiato
    assert len(list((radice / "state" / "backups").glob("state_*.json"))) == 1
    log_dopo = (radice / "docs" / "change_log.md").read_text(encoding="utf-8")
    assert log_dopo.startswith(log_prima) and "Riallineamento" in log_dopo
    assert (radice / "logs" / "reconcile_apply.log").exists()
    assert fb.ordini == ordini_broker
    assert rc.reconcile(nuovo, fb, load_config(radice), OGGI).outcome == "ok"


def test_piano_non_adotta_posizioni_altrui(cfg: dict[str, Any]) -> None:
    fb, stato = _scenario()
    fb.posizioni["QQQ"] = (1, 400.0)
    fb.submit_order(OrderRequest("manuale-1", "SPY", "sell", 5, "open"))
    r = rc.reconcile(stato, fb, cfg, OGGI)
    azioni, a_mano = rc.plan_alignment(r, stato)
    assert azioni == []
    assert any("QQQ" in riga for riga in a_mano) and any("manuale-1" in riga for riga in a_mano)
