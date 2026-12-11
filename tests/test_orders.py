"""Test di ordini, identificativi e file di stato (prompt 14.2).

Tutti i dati sono SINTETICI e dichiarati tali: prezzi, pesi e conti inventati per il test.
Si usa solo il FakeBroker: nessuna rete, nessun broker reale.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import orders as od  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.broker_base import AccountInfo, BrokerAuthError, OrderRequest  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402

GIORNO = date(2026, 12, 10)
PREZZI = {"SPY": 500.0, "TLT": 100.0, "XLK": 200.0}  # SINTETICI


@pytest.fixture()
def cfg() -> dict[str, Any]:
    c = load_config(RADICE)
    c = copy.deepcopy(c)
    c["strategies"]["sleeves"] = [{"id": "sat1", "type": "breakout", "tickers": ["XLK"], "stop_pct": 5,
                                   "enabled": True, "state": "attiva"}]
    return c


def _conto(equity: float = 100_000, cash: float | None = None) -> AccountInfo:
    return AccountInfo(equity=equity, cash=equity if cash is None else cash, last_equity=equity)


def _pos(comp: str, ticker: str, shares: int, status: str = "aperta", **kw: Any) -> dict[str, Any]:
    base = {"component": comp, "ticker": ticker, "shares": shares, "entry_date": "2026-12-01",
            "entry_price": 100.0, "stop_pct": None, "stop_price": None, "stop_order_id": None, "status": status}
    base.update(kw)
    return base


# ---------------------------------------------------------------- identificativo
def test_identificativo_deterministico_e_sensibile() -> None:
    args = (GIORNO, "sat1", "XLK", "buy", "open")
    a = od.make_client_order_id(*args)
    assert a == od.make_client_order_id(*args)
    assert a.startswith("ts-20261210-sat1-XLK-b-op-") and len(a) <= 128
    varianti = [(date(2026, 12, 11), "sat1", "XLK", "buy", "open"), (GIORNO, "sat2", "XLK", "buy", "open"),
                (GIORNO, "sat1", "SPY", "buy", "open"), (GIORNO, "sat1", "XLK", "sell", "open"),
                (GIORNO, "sat1", "XLK", "buy", "stop"), (GIORNO, "sat_1", "XLK", "buy", "open")]
    for v in varianti:
        assert od.make_client_order_id(*v) != a
    OrderRequest(a, "XLK", "buy", 1, "open")  # rispetta lunghezza e caratteri ammessi


# ---------------------------------------------------------------- build_orders
def test_azioni_intere_per_difetto_con_riserva(cfg: dict[str, Any]) -> None:
    piano = od.build_orders({"core": {"SPY": 0.7}, "sleeves": {}}, st.empty_state(), PREZZI, _conto(), cfg, GIORNO)
    (o,) = piano.orders
    # 0.7 × 100 000 × 0.98 / 500 = 137.2 → 137
    assert (o.side, o.qty, o.order_type, o.ref_price) == ("buy", 137, "open", 500.0)
    assert o.stop_pct is None  # il core non ha stop


def test_ordine_troppo_piccolo_scartato(cfg: dict[str, Any]) -> None:
    piano = od.build_orders({"core": {}, "sleeves": {"sat1": {"XLK": 0.1}}}, st.empty_state(), PREZZI,
                            _conto(equity=1_500), cfg, GIORNO)
    assert piano.orders == []
    assert piano.discarded[0]["reason"] == od.MOTIVO_PICCOLA


def test_uscite_prima_delle_entrate_e_incassi(cfg: dict[str, Any]) -> None:
    stato = st.empty_state()
    stato["positions"].append(_pos("core", "SPY", 190))  # conto tutto investito (SINTETICO)
    piano = od.build_orders({"core": {"TLT": 0.95}, "sleeves": {}}, stato, PREZZI, _conto(cash=0), cfg, GIORNO)
    assert [(o.side, o.ticker) for o in piano.orders] == [("sell", "SPY"), ("buy", "TLT")]
    assert piano.orders[0].qty == 190
    # entrata finanziata dall'incasso stimato 190×500 = 95 000 scontato del 2% = 93 100 → 931 azioni
    assert piano.orders[1].qty == 931
    assert any("STIMATO" in n for n in piano.notes)


def test_nessun_ordine_per_posizione_invariata(cfg: dict[str, Any]) -> None:
    stato = st.empty_state()
    stato["positions"].append(_pos("core", "SPY", 100))
    piano = od.build_orders({"core": {"SPY": 0.9}, "sleeves": {}}, stato, PREZZI, _conto(), cfg, GIORNO)
    assert piano.orders == [] and piano.discarded == []


def test_nessun_rientro_con_stop_attivato(cfg: dict[str, Any]) -> None:
    stato = st.empty_state()
    stato["stop_triggered"].append({"component": "sat1", "ticker": "XLK"})
    piano = od.build_orders({"core": {}, "sleeves": {"sat1": {"XLK": 0.1}}}, stato, PREZZI, _conto(), cfg, GIORNO)
    assert piano.orders == [] and "stop scattato" in piano.discarded[0]["reason"]
    piano2 = od.build_orders({"core": {}, "sleeves": {"sat1": {"XLK": 0.0}}}, stato, PREZZI, _conto(), cfg, GIORNO)
    assert piano2.stop_flags_to_clear == [("sat1", "XLK")]


def test_entrata_satellite_con_stop_pct_e_liquidita(cfg: dict[str, Any]) -> None:
    pesi = {"core": {"SPY": 0.7}, "sleeves": {"sat1": {"XLK": 0.1}}}
    piano = od.build_orders(pesi, st.empty_state(), PREZZI, _conto(cash=80_000), cfg, GIORNO)
    core, sat = piano.orders
    assert (core.qty, sat.qty, sat.stop_pct) == (137, 49, 5)  # 68 500 + 9 800 ≤ 80 000
    # cassa 50 000: il core si riduce a 100 azioni e per il satellite non resta nulla
    piano = od.build_orders(pesi, st.empty_state(), PREZZI, _conto(cash=50_000), cfg, GIORNO)
    (core,) = piano.orders
    assert core.qty == 100 and "ridotta" in core.reason
    assert "liquidità insufficiente" in piano.discarded[0]["reason"]
    assert sum(o.qty * o.ref_price for o in piano.orders) <= 50_000


def test_ingresso_non_confermato_non_si_vende(cfg: dict[str, Any]) -> None:
    stato = st.empty_state()
    stato["positions"].append(_pos("sat1", "XLK", 10, status="in_ingresso", entry_price=None))
    piano = od.build_orders({"core": {}, "sleeves": {}}, stato, PREZZI, _conto(), cfg, GIORNO)
    assert piano.orders == [] and "non ancora confermato" in piano.discarded[0]["reason"]


# ---------------------------------------------------------------- queue_orders
def _ordini(cfg: dict[str, Any]) -> list[od.PlannedOrder]:
    return od.build_orders({"core": {"SPY": 0.7}, "sleeves": {"sat1": {"XLK": 0.1}}}, st.empty_state(), PREZZI,
                           _conto(), cfg, GIORNO).orders


def test_esecuzione_ripetuta_senza_doppioni(cfg: dict[str, Any], tmp_path: Path) -> None:
    fb, stato, percorso = FakeBroker(), st.empty_state(), tmp_path / "state.json"
    ordini = _ordini(cfg)
    primo = od.queue_orders(fb, ordini, stato, percorso, GIORNO)
    assert [e.outcome for e in primo] == ["accettato", "accettato"]
    secondo = od.queue_orders(fb, ordini, stato, percorso, GIORNO)
    assert [e.outcome for e in secondo] == ["gia_inviato", "gia_inviato"]
    # stato perso: lo stesso ciclo su uno stato vuoto non crea doppioni (il broker li conosce)
    terzo = od.queue_orders(fb, ordini, st.empty_state(), None, GIORNO)
    assert [e.outcome for e in terzo] == ["gia_inviato", "gia_inviato"]
    assert len(fb.ordini) == 2
    salvato = st.load_state(percorso)
    assert {p["status"] for p in salvato["positions"]} == {"in_ingresso"}


def test_rete_cade_durante_invio(cfg: dict[str, Any]) -> None:
    ordine = _ordini(cfg)[:1]
    # caso 1: l'ordine è arrivato prima della caduta → «gia_inviato», un solo ordine
    fb = FakeBroker()
    fb.rete_cade_dopo_invio = True
    stato = st.empty_state()
    (e,) = od.queue_orders(fb, ordine, stato, None, GIORNO)
    assert e.outcome == "gia_inviato" and len(fb.ordini) == 1
    assert fb.chiamate.count("submit_order") == 1
    # caso 2: rete assente durante l'invio → nessun secondo invio, stato «da_ripetere»
    fb2, stato2 = FakeBroker(), st.empty_state()
    originale = fb2.submit_order

    def invio_fallito(req: OrderRequest) -> Any:
        fb2.chiamate.append("submit_order")
        from tsystem.execution.broker_base import BrokerUnavailable
        raise BrokerUnavailable("rete giù (simulato)", esito_incerto=True)

    fb2.submit_order = invio_fallito  # type: ignore[method-assign]
    (e2,) = od.queue_orders(fb2, ordine, stato2, None, GIORNO)
    assert e2.outcome == "da_ripetere" and fb2.chiamate.count("submit_order") == 1
    assert stato2["pending_orders"][0]["status"] == "da_ripetere" and stato2["positions"] == []
    # il ciclo successivo lo invia una volta sola
    fb2.submit_order = originale  # type: ignore[method-assign]
    (e3,) = od.queue_orders(fb2, ordine, stato2, None, GIORNO)
    assert e3.outcome == "accettato" and len(fb2.ordini) == 1


def test_rifiuto_registrato_e_si_prosegue(cfg: dict[str, Any]) -> None:
    fb, stato = FakeBroker(), st.empty_state()
    fb.rifiuta_prossimo = "titolo non negoziabile (simulato)"
    esiti = od.queue_orders(fb, _ordini(cfg), stato, None, GIORNO)
    assert [e.outcome for e in esiti] == ["rifiutato", "accettato"]
    assert stato["pending_orders"][0]["status"] == "rifiutato"


def test_stop_annullato_prima_dell_uscita(cfg: dict[str, Any]) -> None:
    fb, stato = FakeBroker(), st.empty_state()
    fb.submit_order(OrderRequest("c-in", "XLK", "buy", 10, "open"))
    fb.set_open_prices({"XLK": 200.0})
    stop_id = od.make_client_order_id(date(2026, 12, 2), "sat1", "XLK", "sell", "stop")
    fb.submit_order(OrderRequest(stop_id, "XLK", "sell", 10, "stop", stop_price=190.0))
    stato["positions"].append(_pos("sat1", "XLK", 10, stop_pct=5, stop_price=190.0, stop_order_id=stop_id))
    piano = od.build_orders({"core": {}, "sleeves": {}}, stato, PREZZI, _conto(), cfg, GIORNO)
    (e,) = od.queue_orders(fb, piano.orders, stato, None, GIORNO)
    assert e.outcome == "accettato"
    assert fb.get_order_by_client_id(stop_id).status == "annullato"  # type: ignore[union-attr]
    pos = st.find_position(stato, "sat1", "XLK")
    assert pos is not None and pos["status"] == "in_uscita" and pos["stop_order_id"] is None
    assert fb.chiamate.index("cancel_order") < len(fb.chiamate) - 1 - fb.chiamate[::-1].index("submit_order")


def test_annullamento_fallito_uscita_non_inviata(cfg: dict[str, Any]) -> None:
    fb, stato = FakeBroker(), st.empty_state()
    stop_id = od.make_client_order_id(date(2026, 12, 2), "sat1", "XLK", "sell", "stop")
    fb.submit_order(OrderRequest(stop_id, "XLK", "sell", 10, "stop", stop_price=190.0))
    stato["positions"].append(_pos("sat1", "XLK", 10, stop_pct=5, stop_price=190.0, stop_order_id=stop_id))

    def annulla_male(_id: str) -> None:
        from tsystem.execution.broker_base import BrokerUnavailable
        raise BrokerUnavailable("rete giù (simulato)")

    fb.cancel_order = annulla_male  # type: ignore[method-assign]
    inviati_prima = len(fb.ordini)
    piano = od.build_orders({"core": {}, "sleeves": {}}, stato, PREZZI, _conto(), cfg, GIORNO)
    (e,) = od.queue_orders(fb, piano.orders, stato, None, GIORNO)
    assert e.outcome == "non_inviato" and "fallito" in e.detail
    assert len(fb.ordini) == inviati_prima
    assert st.find_position(stato, "sat1", "XLK")["status"] == "aperta"  # type: ignore[index]


def test_write_ahead_e_ripresa(cfg: dict[str, Any], tmp_path: Path) -> None:
    percorso = tmp_path / "state.json"
    ordini = _ordini(cfg)
    for arrivato in (False, True):
        fb, stato = FakeBroker(), st.empty_state()
        originale = fb.submit_order

        def interrotto(req: OrderRequest) -> Any:
            if arrivato:
                originale(req)  # l'ordine arriva al broker, poi il programma si interrompe
            raise RuntimeError("interruzione simulata")

        fb.submit_order = interrotto  # type: ignore[method-assign]
        with pytest.raises(RuntimeError):
            od.queue_orders(fb, ordini, stato, percorso, GIORNO)
        salvato = st.load_state(percorso)  # scritto PRIMA dell'invio
        assert [o["status"] for o in salvato["pending_orders"]] == ["da_inviare", "da_inviare"]
        fb.submit_order = originale  # type: ignore[method-assign]
        esiti = od.queue_orders(fb, ordini, salvato, percorso, GIORNO)
        assert len(fb.ordini) == 2  # nessun doppione in entrambi i casi
        assert esiti[0].outcome == ("gia_inviato" if arrivato else "accettato")
        percorso.unlink()
        percorso.with_name("state.json.bak").unlink(missing_ok=True)


def test_chiavi_errate_fermano_il_ciclo(cfg: dict[str, Any], tmp_path: Path) -> None:
    fb, stato = FakeBroker(), st.empty_state()
    fb.chiavi_errate = True
    with pytest.raises(BrokerAuthError):
        od.queue_orders(fb, _ordini(cfg), stato, tmp_path / "s.json", GIORNO)
    assert len(st.load_state(tmp_path / "s.json")["pending_orders"]) == 2


# ---------------------------------------------------------------- stop dopo le esecuzioni
def test_stop_dopo_esecuzione_al_prezzo_reale(cfg: dict[str, Any]) -> None:
    fb, stato = FakeBroker(), st.empty_state()
    ordini = _ordini(cfg)
    od.queue_orders(fb, ordini, stato, None, GIORNO)
    fb.frazione_parziale["XLK"] = 0.5
    fb.set_open_prices({"SPY": 501.0, "XLK": 201.37})
    fills = [fb.get_order_by_client_id(o.client_order_id) for o in ordini]
    stop = od.build_stop_orders(stato, [f for f in fills if f], cfg, date(2026, 12, 11))
    (s,) = stop  # nessuno stop per il core
    assert s.ticker == "XLK" and s.order_type == "stop" and s.side == "sell"
    assert s.qty == fills[1].qty_filled  # type: ignore[union-attr]
    # 201.37 × 0.95 = 191.3015 → arrotondato al centesimo verso l'alto: 191.31
    assert s.stop_price == 191.31


# ---------------------------------------------------------------- file di stato
def test_stato_assente_e_vuoto(tmp_path: Path) -> None:
    assert st.load_state(tmp_path / "manca.json") == st.empty_state()


def test_stato_corrotto_nessun_ripristino(tmp_path: Path) -> None:
    p = tmp_path / "state.json"
    p.write_text("{ non è json", encoding="utf-8")
    (tmp_path / "state.json.bak").write_text(json.dumps(st.empty_state()), encoding="utf-8")
    with pytest.raises(st.StateError, match="Nessun ripristino automatico"):
        st.load_state(p)
    assert p.read_text(encoding="utf-8") == "{ non è json"  # il file resta com'era


@pytest.mark.parametrize("guasto", [
    lambda s: s["positions"].append(_pos("core", "SPY", -5)),
    lambda s: s["positions"].extend([_pos("core", "SPY", 5), _pos("core", "SPY", 6)]),
    lambda s: s["pending_orders"].extend([{"client_order_id": "x", "status": "accettato"}] * 2),
    lambda s: s["pending_orders"].append({"client_order_id": "x", "status": "boh"}),
    lambda s: s["positions"].append(_pos("core", "SPY", 5, status="chiusa")),
])
def test_stato_incoerente_rifiutato(guasto: Any) -> None:
    s = st.empty_state()
    guasto(s)
    with pytest.raises(st.StateError):
        st.validate_state(s)


def test_scrittura_atomica_e_copia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path / "state.json"
    primo = st.empty_state()
    primo["max_equity"] = 100_000.0
    st.save_state(primo, p)
    secondo = st.empty_state()
    secondo["max_equity"] = 120_000.0

    def interruzione(*_a: Any) -> None:
        raise OSError("interruzione simulata durante la rinomina")

    monkeypatch.setattr(os, "replace", interruzione)
    with pytest.raises(OSError):
        st.save_state(secondo, p)
    monkeypatch.undo()
    assert st.load_state(p)["max_equity"] == 100_000.0  # il file precedente è intatto
    assert not list(tmp_path.glob(".state-*.tmp"))       # nessun temporaneo lasciato
    st.save_state(secondo, p)
    assert st.load_state(p)["max_equity"] == 120_000.0
    assert json.loads((tmp_path / "state.json.bak").read_text(encoding="utf-8"))["max_equity"] == 100_000.0


def test_migrazione_banale(tmp_path: Path) -> None:
    p = tmp_path / "state.json"
    p.write_text(json.dumps({"positions": [], "pending_orders": []}), encoding="utf-8")
    s = st.load_state(p)
    assert s["schema_version"] == st.SCHEMA_VERSIONE and s["stop_triggered"] == []
    p.write_text(json.dumps({**st.empty_state(), "schema_version": 99}), encoding="utf-8")
    with pytest.raises(st.StateError, match="Versione"):
        st.load_state(p)
