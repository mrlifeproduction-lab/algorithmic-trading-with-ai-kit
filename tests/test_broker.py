"""Test dell'interfaccia broker, dell'adattatore paper e del broker finto (prompt 14.1).

Nessuna rete: l'adattatore riceve una SESSIONE SIMULATA che restituisce risposte HTTP costruite
nel test. Le chiavi sono FINTE e riconoscibili, per verificare che non compaiano mai in nessun
testo prodotto (messaggi d'errore, log, output degli script).
"""
from __future__ import annotations

import copy
import logging
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest
import requests

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "scripts"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import alpaca_adapter as aa  # noqa: E402
from tsystem.execution.broker_base import (  # noqa: E402
    STATI,
    BrokerAuthError,
    BrokerError,
    BrokerRejected,
    BrokerUnavailable,
    OrderRequest,
)
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402

CHIAVE_FINTA = "CHIAVEFINTA-K7Q2-RICONOSCIBILE"
SEGRETO_FINTO = "SEGRETOFINTO-Z9X8-RICONOSCIBILE"
ENV = {"BROKER_API_KEY": CHIAVE_FINTA, "BROKER_API_SECRET": SEGRETO_FINTO, "BROKER_PAPER": "true"}


class Risposta:
    """Risposta HTTP simulata."""

    def __init__(self, codice: int, corpo: Any = None) -> None:
        self.status_code = codice
        self._corpo = corpo
        self.content = b"" if corpo is None else b"x"
        self.text = "" if corpo is None else str(corpo)

    def json(self) -> Any:
        if self._corpo is None:
            raise ValueError("vuoto")
        return self._corpo


class Sessione:
    """Sessione simulata: restituisce, in ordine, le risposte o le eccezioni preparate."""

    def __init__(self, *esiti: Any) -> None:
        self.esiti = list(esiti)
        self.chiamate: list[dict[str, Any]] = []

    def request(self, metodo: str, url: str, **kw: Any) -> Risposta:
        self.chiamate.append({"metodo": metodo, "url": url, **kw})
        esito = self.esiti.pop(0)
        if isinstance(esito, BaseException):
            raise esito
        return esito


@pytest.fixture()
def cfg() -> dict[str, Any]:
    return load_config(RADICE)


def _broker(cfg: dict[str, Any], *esiti: Any) -> tuple[aa.AlpacaPaperBroker, Sessione]:
    sessione = Sessione(*esiti)
    pause: list[float] = []
    broker = aa.AlpacaPaperBroker(cfg, env=ENV, session=sessione, sleep=pause.append)
    broker.pause = pause  # type: ignore[attr-defined]
    return broker, sessione


def _ordine(stato: str = "accepted", **extra: Any) -> dict[str, Any]:
    base = {"id": "b-1", "client_order_id": "c-1", "status": stato, "qty": "10", "filled_qty": "0",
            "filled_avg_price": None, "symbol": "SPY", "side": "buy", "type": "market",
            "time_in_force": "opg", "stop_price": None, "created_at": "2026-12-10T23:00:00.123456789Z"}
    base.update(extra)
    return base


def _senza_segreti(testo: str) -> None:
    assert CHIAVE_FINTA not in testo and SEGRETO_FINTO not in testo


# ---------------------------------------------------------------- solo paper
def test_assert_paper_only_rifiuta_modalita_diversa(cfg: dict[str, Any]) -> None:
    c = copy.deepcopy(cfg)
    c["settings"]["project"]["mode"] = "live"
    with pytest.raises(BrokerError, match="solo in paper"):
        aa.AlpacaPaperBroker(c, env=ENV, session=Sessione())


@pytest.mark.parametrize("valore", ["false", "", "TRUE ", "1"])
def test_assert_paper_only_rifiuta_broker_paper_non_true(cfg: dict[str, Any], valore: str) -> None:
    env = {**ENV, "BROKER_PAPER": valore}
    if valore.strip().lower() == "true":
        aa.assert_paper_only(cfg, env)  # «TRUE » ripulito vale true
        return
    with pytest.raises(BrokerError, match="BROKER_PAPER"):
        aa.AlpacaPaperBroker(cfg, env=env, session=Sessione())


def test_assert_paper_only_rifiuta_indirizzo_diverso(cfg: dict[str, Any]) -> None:
    c = copy.deepcopy(cfg)
    c["settings"]["broker"]["paper_base_url"] = "https://altro-indirizzo.example"
    with pytest.raises(BrokerError, match="indirizzo"):
        aa.AlpacaPaperBroker(c, env=ENV, session=Sessione())


def test_nessun_indirizzo_reale_nel_codice() -> None:
    testo = Path(aa.__file__).read_text(encoding="utf-8")
    assert "https://api." not in testo
    assert testo.count("https://") == 1  # il solo indirizzo paper


def test_chiavi_mancanti(cfg: dict[str, Any]) -> None:
    with pytest.raises(BrokerAuthError, match="mancanti"):
        aa.AlpacaPaperBroker(cfg, env={"BROKER_PAPER": "true"}, session=Sessione())


# ---------------------------------------------------------------- autenticazione e intestazioni
def test_intestazioni_e_indirizzo(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, Risposta(200, {"equity": "1000.5", "cash": "200", "last_equity": "990"}))
    conto = broker.get_account()
    assert (conto.equity, conto.cash, conto.last_equity) == (1000.5, 200.0, 990.0)
    chiamata = s.chiamate[0]
    assert chiamata["url"] == "https://paper-api.alpaca.markets/v2/account"
    assert chiamata["headers"] == {"APCA-API-KEY-ID": CHIAVE_FINTA, "APCA-API-SECRET-KEY": SEGRETO_FINTO}
    assert chiamata["timeout"] == 15


@pytest.mark.parametrize("codice", [401, 403])
def test_autenticazione_fallita(cfg: dict[str, Any], codice: int) -> None:
    broker, s = _broker(cfg, Risposta(codice, {"message": f"bad key {CHIAVE_FINTA}"}))
    with pytest.raises(BrokerAuthError) as info:
        broker.get_account()
    _senza_segreti(str(info.value))
    assert len(s.chiamate) == 1  # non si ritenta


# ---------------------------------------------------------------- invio ordini
def test_invio_open_campi_documentati(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, Risposta(200, _ordine()))
    esito = broker.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    corpo = s.chiamate[0]["json"]
    assert corpo == {"symbol": "SPY", "qty": "10", "side": "buy", "type": "market",
                     "time_in_force": "opg", "client_order_id": "c-1"}
    assert esito.status == "accettato" and esito.order_type == "open" and esito.vivo


def test_invio_stop_campi_documentati(cfg: dict[str, Any]) -> None:
    risposta = _ordine("new", type="stop", time_in_force="gtc", side="sell", stop_price="95.12")
    broker, s = _broker(cfg, Risposta(200, risposta))
    esito = broker.submit_order(OrderRequest("c-2", "SPY", "sell", 10, "stop", stop_price=95.123))
    corpo = s.chiamate[0]["json"]
    assert corpo["type"] == "stop" and corpo["time_in_force"] == "gtc" and corpo["stop_price"] == "95.12"
    assert esito.order_type == "stop" and esito.stop_price == 95.12


def test_risposta_di_rifiuto(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, Risposta(422, {"message": "qty must be > 0"}))
    with pytest.raises(BrokerRejected) as info:
        broker.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    assert "qty must be" in info.value.motivo
    assert len(s.chiamate) == 1


def test_rifiuto_403_su_invio_non_e_autenticazione(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Risposta(403, {"message": "insufficient buying power"}))
    with pytest.raises(BrokerRejected):
        broker.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))


@pytest.mark.parametrize("esito", [requests.ConnectionError("giù"), requests.Timeout("lento"),
                                   Risposta(503, {"message": "down"})])
def test_invio_mai_ritentato(cfg: dict[str, Any], esito: Any) -> None:
    broker, s = _broker(cfg, esito, Risposta(200, _ordine()))
    with pytest.raises(BrokerUnavailable) as info:
        broker.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    assert info.value.esito_incerto is True
    assert len(s.chiamate) == 1
    assert broker.pause == []  # type: ignore[attr-defined]


# ---------------------------------------------------------------- letture con tentativi
def test_rete_non_disponibile_con_tentativi(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, requests.ConnectionError("x"), Risposta(503), requests.Timeout("y"))
    with pytest.raises(BrokerUnavailable) as info:
        broker.get_account()
    assert info.value.esito_incerto is False
    assert len(s.chiamate) == 3  # 1 + retries (2)
    assert broker.pause == [2, 2]  # type: ignore[attr-defined]


def test_lettura_riesce_al_secondo_tentativo(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, requests.ConnectionError("x"),
                        Risposta(200, {"equity": "1", "cash": "1", "last_equity": "1"}))
    assert broker.get_account().equity == 1.0
    assert len(s.chiamate) == 2


def test_annullamento_ritentato_e_204(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, requests.ConnectionError("x"), Risposta(204))
    broker.cancel_order("b-1")
    assert [c["metodo"] for c in s.chiamate] == ["DELETE", "DELETE"]
    assert s.chiamate[1]["url"].endswith("/v2/orders/b-1")


def test_annullamento_non_annullabile(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Risposta(422, {"message": "order is not cancelable"}))
    with pytest.raises(BrokerRejected, match="not cancelable"):
        broker.cancel_order("b-1")


# ---------------------------------------------------------------- normalizzazione degli stati
ATTESI = {
    "new": "nuovo", "pending_new": "nuovo", "accepted": "accettato", "accepted_for_bidding": "accettato",
    "pending_review": "accettato", "held": "accettato", "pending_cancel": "accettato",
    "done_for_day": "accettato", "partially_filled": "parzialmente_eseguito", "filled": "eseguito",
    "canceled": "annullato", "expired": "scaduto", "rejected": "rifiutato",
}


@pytest.mark.parametrize("stato,atteso", sorted(ATTESI.items()))
def test_normalizzazione_stati(stato: str, atteso: str) -> None:
    assert aa.normalize_status(stato) == atteso
    assert atteso in STATI


@pytest.mark.parametrize("stato", sorted(aa.STATI_NON_GESTITI) + ["boh", "FILLED"])
def test_stato_non_gestito_o_sconosciuto(stato: str) -> None:
    with pytest.raises(BrokerError, match=stato):
        aa.normalize_status(stato)


def test_tutti_gli_stati_documentati_sono_classificati() -> None:
    documentati = {"new", "partially_filled", "filled", "done_for_day", "canceled", "expired", "replaced",
                   "pending_cancel", "pending_replace", "accepted", "pending_new", "accepted_for_bidding",
                   "pending_review", "stopped", "rejected", "suspended", "calculated", "held"}
    assert documentati == set(aa.MAPPA_STATI) | aa.STATI_NON_GESTITI
    assert not set(aa.MAPPA_STATI) & aa.STATI_NON_GESTITI


# ---------------------------------------------------------------- validazione delle risposte
def test_campo_mancante(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Risposta(200, {"equity": "1", "cash": "1"}))
    with pytest.raises(BrokerError, match="last_equity"):
        broker.get_account()


def test_quantita_frazionaria_segnalata(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Risposta(200, [{"symbol": "SPY", "qty": "1.5", "avg_entry_price": "500",
                                             "side": "long"}]))
    with pytest.raises(BrokerError, match="frazionaria"):
        broker.get_positions()


def test_posizioni_testo_convertito(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Risposta(200, [{"symbol": "SPY", "qty": "7", "avg_entry_price": "501.25",
                                             "side": "long"}]))
    (p,) = broker.get_positions()
    assert (p.ticker, p.qty, p.avg_price) == ("SPY", 7, 501.25)


def test_ordine_per_client_id_e_assente(cfg: dict[str, Any]) -> None:
    broker, s = _broker(cfg, Risposta(200, _ordine("filled", filled_qty="10", filled_avg_price="500.1")),
                        Risposta(404, {"message": "not found"}))
    trovato = broker.get_order_by_client_id("c-1")
    assert trovato is not None and trovato.status == "eseguito" and trovato.avg_fill_price == 500.1
    assert s.chiamate[0]["params"] == {"client_order_id": "c-1"}
    assert broker.get_order_by_client_id("c-zz") is None


def test_ordini_aperti_troppi(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Risposta(200, [_ordine(id=f"b-{i}") for i in range(500)]))
    with pytest.raises(BrokerError, match="incompleto"):
        broker.get_open_orders()


def test_orologio_e_calendario(cfg: dict[str, Any]) -> None:
    orologio = {"timestamp": "2026-12-10T19:00:00.123456789-05:00", "is_open": False,
                "next_open": "2026-12-11T09:30:00-05:00", "next_close": "2026-12-11T16:00:00-05:00"}
    giorno = [{"date": "2026-12-11", "open": "09:30", "close": "16:00", "session_open": "0400",
               "session_close": "2000", "settlement_date": "2026-12-14"}]
    broker, s = _broker(cfg, Risposta(200, orologio), Risposta(200, giorno), Risposta(200, []))
    c = broker.get_clock()
    assert c.is_open is False and c.next_open.utcoffset() is not None
    assert c.next_open == datetime(2026, 12, 11, 14, 30, tzinfo=timezone.utc)
    assert broker.is_trading_day(date(2026, 12, 11)) is True
    assert s.chiamate[1]["params"] == {"start": "2026-12-11", "end": "2026-12-11"}
    assert broker.is_trading_day(date(2026, 12, 12)) is False


def test_orologio_campo_non_booleano(cfg: dict[str, Any]) -> None:
    broker, _ = _broker(cfg, Risposta(200, {"timestamp": "2026-12-10T19:00:00Z", "is_open": "false",
                                            "next_open": "2026-12-11T14:30:00Z",
                                            "next_close": "2026-12-11T21:00:00Z"}))
    with pytest.raises(BrokerError, match="is_open"):
        broker.get_clock()


# ---------------------------------------------------------------- segreti
def test_chiavi_mai_in_messaggi_o_log(cfg: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    eco = {"message": f"key {CHIAVE_FINTA} secret {SEGRETO_FINTO}"}
    testi: list[str] = []
    casi = [
        (lambda b: b.get_account(), [Risposta(401, eco)]),
        (lambda b: b.get_account(), [Risposta(500, eco)] * 3),
        (lambda b: b.get_account(), [requests.ConnectionError(CHIAVE_FINTA)] * 3),
        (lambda b: b.submit_order(OrderRequest("c-1", "SPY", "buy", 1, "open")), [Risposta(422, eco)]),
        (lambda b: b.submit_order(OrderRequest("c-1", "SPY", "buy", 1, "open")),
         [requests.Timeout(SEGRETO_FINTO)]),
        (lambda b: b.get_account(), [Risposta(418, eco)]),
    ]
    for azione, esiti in casi:
        broker, _ = _broker(cfg, *esiti)
        with pytest.raises(BrokerError) as info:
            azione(broker)
        testi.append(str(info.value))
        testi.append(repr(info.value))
    testi.append(caplog.text)
    for testo in testi:
        _senza_segreti(testo)
    assert "***" in " ".join(testi)  # il messaggio del broker è stato ripulito, non scartato


def test_check_broker_non_stampa_chiavi(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                        cfg: dict[str, Any]) -> None:
    import shutil

    import check_broker

    shutil.copytree(RADICE / "config", tmp_path / "config")
    (tmp_path / ".env").write_text(
        f"BROKER_API_KEY={CHIAVE_FINTA}\nBROKER_API_SECRET={SEGRETO_FINTO}\nBROKER_PAPER=true\n"
        "ALERT_BOT_TOKEN=x\nALERT_CHAT_ID=y\n", encoding="utf-8")
    finto = FakeBroker(capitale=50_000)
    codice = check_broker.main(tmp_path, fabbrica=lambda c, r: finto)
    uscita = capsys.readouterr().out
    assert codice == 0 and "Connessione: OK" in uscita and "50,000.00" in uscita
    assert finto.chiamate == ["get_account", "get_positions", "get_clock"]  # nessun invio
    _senza_segreti(uscita)
    # chiavi rifiutate: codice 3; rete assente: codice 4
    finto.chiavi_errate = True
    assert check_broker.main(tmp_path, fabbrica=lambda c, r: finto) == 3
    finto.chiavi_errate, finto.rete_assente = False, True
    assert check_broker.main(tmp_path, fabbrica=lambda c, r: finto) == 4
    _senza_segreti(capsys.readouterr().out)


def test_check_broker_senza_env(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import check_broker

    assert check_broker.main(tmp_path, fabbrica=lambda c, r: FakeBroker()) == 2
    assert "Connessione non provata" in capsys.readouterr().out


# ---------------------------------------------------------------- richiesta d'ordine
@pytest.mark.parametrize("kw", [
    {"qty": 0}, {"qty": 1.5}, {"qty": True}, {"side": "short"}, {"order_type": "limit"},
    {"client_order_id": ""}, {"client_order_id": "x" * 129}, {"client_order_id": "con spazio"},
    {"order_type": "stop"}, {"stop_price": 10.0}, {"validity": "giornaliera"},
])
def test_richiesta_ordine_non_valida(kw: dict[str, Any]) -> None:
    base = {"client_order_id": "c-1", "ticker": "SPY", "side": "buy", "qty": 1, "order_type": "open"}
    base.update(kw)
    with pytest.raises(ValueError):
        OrderRequest(**base)


# ---------------------------------------------------------------- FakeBroker
def test_finto_duplicato_rifiutato() -> None:
    fb = FakeBroker()
    fb.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    with pytest.raises(BrokerRejected, match="duplicato"):
        fb.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    assert len(fb.ordini) == 1


def test_finto_esecuzione_all_apertura() -> None:
    fb = FakeBroker(capitale=10_000)
    fb.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    assert [o.client_order_id for o in fb.get_open_orders()] == ["c-1"]
    fb.set_open_prices({"SPY": 100.0})
    o = fb.get_order_by_client_id("c-1")
    assert o is not None and o.status == "eseguito" and o.qty_filled == 10 and o.avg_fill_price == 100.0
    assert fb.get_positions()[0].qty == 10 and fb.get_account().cash == 9_000
    assert fb.get_open_orders() == []


def test_finto_stop_colpito_e_salto() -> None:
    fb = FakeBroker(capitale=10_000)
    fb.submit_order(OrderRequest("c-1", "SPY", "buy", 10, "open"))
    fb.set_open_prices({"SPY": 100.0})
    fb.submit_order(OrderRequest("s-1", "SPY", "sell", 10, "stop", stop_price=95.0))
    fb.set_day_range("SPY", minimo=96.0, massimo=101.0, apertura=99.0)
    assert fb.get_order_by_client_id("s-1").status == "accettato"  # type: ignore[union-attr]
    fb.set_day_range("SPY", minimo=94.0, massimo=99.0, apertura=98.0)
    o = fb.get_order_by_client_id("s-1")
    assert o is not None and o.status == "eseguito" and o.avg_fill_price == 95.0
    assert fb.get_positions() == []
    # salto sotto lo stop all'apertura: esecuzione al prezzo di apertura
    fb.submit_order(OrderRequest("c-2", "SPY", "buy", 5, "open"))
    fb.set_open_prices({"SPY": 100.0})
    fb.submit_order(OrderRequest("s-2", "SPY", "sell", 5, "stop", stop_price=95.0))
    fb.set_day_range("SPY", minimo=88.0, massimo=91.0, apertura=90.0)
    assert fb.get_order_by_client_id("s-2").avg_fill_price == 90.0  # type: ignore[union-attr]


def test_finto_esecuzione_parziale() -> None:
    fb = FakeBroker()
    fb.frazione_parziale["SPY"] = 0.5
    fb.submit_order(OrderRequest("c-1", "SPY", "buy", 11, "open"))
    fb.set_open_prices({"SPY": 100.0})
    o = fb.get_order_by_client_id("c-1")
    assert o is not None and o.status == "parzialmente_eseguito" and o.qty_filled == 5


def test_finto_rete_chiavi_rifiuto_festivo() -> None:
    fb = FakeBroker(festivi={date(2026, 12, 25)})
    assert fb.is_trading_day(date(2026, 12, 24)) and not fb.is_trading_day(date(2026, 12, 25))
    assert not fb.is_trading_day(date(2026, 12, 26))  # sabato
    fb.rifiuta_prossimo = "titolo non negoziabile"
    with pytest.raises(BrokerRejected, match="non negoziabile"):
        fb.submit_order(OrderRequest("c-1", "SPY", "buy", 1, "open"))
    fb.rete_assente = True
    with pytest.raises(BrokerUnavailable):
        fb.get_positions()
    fb.rete_assente, fb.chiavi_errate = False, True
    with pytest.raises(BrokerAuthError):
        fb.get_account()
    fb.chiavi_errate, fb.rete_cade_dopo_invio = False, True
    with pytest.raises(BrokerUnavailable) as info:
        fb.submit_order(OrderRequest("c-2", "SPY", "buy", 1, "open"))
    assert info.value.esito_incerto and fb.get_order_by_client_id("c-2") is not None


def test_finto_annullamento() -> None:
    fb = FakeBroker()
    stato = fb.submit_order(OrderRequest("s-1", "SPY", "sell", 1, "stop", stop_price=90.0))
    fb.cancel_order(stato.broker_order_id)
    assert fb.get_order_by_client_id("s-1").status == "annullato"  # type: ignore[union-attr]
    with pytest.raises(BrokerRejected, match="non annullabile"):
        fb.cancel_order(stato.broker_order_id)
