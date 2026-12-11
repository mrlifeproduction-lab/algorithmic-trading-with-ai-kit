"""Adattatore di riferimento per il conto PAPER di Alpaca (prompt 14.1).

Usa solo la libreria ``requests`` (nessun SDK). Tutto ciò che è specifico del broker vive in
questo file: indirizzo, intestazioni, percorsi, nomi dei campi e mappa degli stati.

FONTE dei dettagli tecnici: documentazione ufficiale Alpaca (docs.alpaca.markets), consultata
l'11/12/2026:
- «Authentication»: intestazioni APCA-API-KEY-ID e APCA-API-SECRET-KEY; conto paper su
  paper-api.alpaca.markets; credenziali paper e reali separate;
- definizioni OpenAPI della Trading API: GET /v2/account (equity, cash, last_equity come testo),
  GET /v2/positions (symbol, qty, avg_entry_price, side), GET /v2/orders (status=open, limit
  massimo 500), POST /v2/orders (symbol, qty, side, type, time_in_force, stop_price,
  client_order_id di al massimo 128 caratteri), DELETE /v2/orders/{order_id} (204; 422 se non
  annullabile), GET /v2/orders:by_client_order_id, GET /v2/clock (timestamp, is_open, next_open,
  next_close), GET /v2/calendar (start, end; date, open, close);
- «Orders at Alpaca»: elenco degli stati del ciclo di vita; «accepted» è tipico fuori orario;
  gli ordini OPG inviati tra le 9:28 e le 19:00 (ora di New York) sono rifiutati; gli ordini GTC
  sono annullati automaticamente dopo 90 giorni.
Questi dettagli cambiano nel tempo: vanno riverificati alla data di uso (prompt G.1).

Sicurezza:
- le chiavi si leggono SOLO dalle variabili d'ambiente (caricate da python-dotenv con
  ``from_environment``) e non compaiono mai in log, messaggi o file;
- ``assert_paper_only`` impedisce la partenza se la modalità non è «paper», se BROKER_PAPER non è
  «true» o se l'indirizzo non è quello del conto paper; in questo file non esiste alcun indirizzo
  del conto reale;
- le letture e gli annullamenti si ritentano; un invio ordine MAI.
"""
from __future__ import annotations

import itertools
import logging
import os
import time
from collections.abc import Callable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

import requests

from tsystem.execution.broker_base import (
    AccountInfo,
    Broker,
    BrokerAuthError,
    BrokerError,
    BrokerRejected,
    BrokerUnavailable,
    MarketClock,
    OrderRequest,
    OrderStatus,
    Position,
)

LOG = logging.getLogger(__name__)

# Unico indirizzo noto a questo file: quello del conto SIMULATO (fonte: pagina «Authentication»).
PAPER_BASE_URL = "https://paper-api.alpaca.markets"

VARIABILI_SEGRETE: tuple[str, ...] = ("BROKER_API_KEY", "BROKER_API_SECRET")
LIMITE_ORDINI_APERTI = 500  # massimo documentato del parametro «limit» di GET /v2/orders

# Mappa ESPLICITA stato Alpaca → stato del sistema. Nessun ramo «altrimenti».
MAPPA_STATI: dict[str, str] = {
    "new": "nuovo",
    "pending_new": "nuovo",
    "accepted": "accettato",              # ricevuto ma non ancora instradato: vivo, tipico la sera
    "accepted_for_bidding": "accettato",
    "pending_review": "accettato",
    "held": "accettato",
    "pending_cancel": "accettato",        # annullamento in corso: ancora vivo finché non è annullato
    "done_for_day": "accettato",          # nessun aggiornamento fino alla prossima seduta: ancora vivo
    "partially_filled": "parzialmente_eseguito",
    "filled": "eseguito",
    "canceled": "annullato",
    "expired": "scaduto",
    "rejected": "rifiutato",
}
# Stati documentati che il sistema non sa interpretare in modo sicuro: si ferma e chiede a te.
STATI_NON_GESTITI: frozenset[str] = frozenset({
    "replaced", "pending_replace", "stopped", "suspended", "calculated",
})

# Traduzione delle forme d'ordine del sistema nei campi del broker.
FORME: dict[str, dict[str, str]] = {
    "open": {"type": "market", "time_in_force": "opg"},
    "stop": {"type": "stop", "time_in_force": "gtc"},
}


def normalize_status(stato_broker: str) -> str:
    """Traduce uno stato del broker in uno stato del sistema.

    Uno stato non gestito o non documentato solleva BrokerError con il suo nome: tradurlo
    «a caso» in uno noto significherebbe far decidere il caso.
    """
    if stato_broker in MAPPA_STATI:
        return MAPPA_STATI[stato_broker]
    if stato_broker in STATI_NON_GESTITI:
        raise BrokerError(f"Stato d'ordine «{stato_broker}» non gestito dal sistema: verifica l'ordine "
                          "a mano sul sito del broker.")
    raise BrokerError(f"Stato d'ordine sconosciuto ricevuto dal broker: «{stato_broker}». Nel dubbio "
                      "il sistema non opera: aggiorna la mappa degli stati dopo aver letto la documentazione.")


def assert_paper_only(cfg: dict[str, Any], env: Mapping[str, str]) -> None:
    """Rifiuta la partenza se qualcosa non indica, senza ambiguità, il conto paper."""
    settings = cfg.get("settings", cfg)
    modo = (settings.get("project") or {}).get("mode")
    if modo != "paper":
        raise BrokerError(f"Modalità «{modo}» rifiutata: il sistema opera solo in paper trading.")
    paper = str(env.get("BROKER_PAPER", "")).strip().lower()
    if paper != "true":
        raise BrokerError("BROKER_PAPER non vale «true»: l'adattatore si rifiuta di partire. Il sistema "
                          "opera solo con il conto paper.")
    configurato = str((settings.get("broker") or {}).get("paper_base_url") or "").strip().rstrip("/")
    if configurato != PAPER_BASE_URL:
        raise BrokerError("L'indirizzo configurato in broker.paper_base_url non è quello del conto paper "
                          "documentato: l'adattatore si rifiuta di partire.")


def _redact(testo: str, segreti: list[str]) -> str:
    """Sostituisce con *** ogni segreto presente nel testo."""
    for segreto in segreti:
        if segreto:
            testo = testo.replace(segreto, "***")
    return testo


def _campo(dati: Any, nome: str) -> Any:
    """Restituisce un campo obbligatorio della risposta; se manca, BrokerError con il nome."""
    if not isinstance(dati, dict) or nome not in dati:
        raise BrokerError(f"Risposta del broker senza il campo atteso «{nome}»: nel dubbio non si opera.")
    return dati[nome]


def _decimale(valore: Any, nome: str, ammetti_nullo: bool = False) -> float | None:
    """Converte un numero arrivato come testo; errore chiaro se non è convertibile."""
    if valore is None:
        if ammetti_nullo:
            return None
        raise BrokerError(f"Campo «{nome}» vuoto nella risposta del broker.")
    if isinstance(valore, bool):
        raise BrokerError(f"Campo «{nome}» non numerico: {valore!r}.")
    try:
        return float(valore)
    except (TypeError, ValueError) as exc:
        raise BrokerError(f"Campo «{nome}» non numerico: {valore!r}.") from exc


def _intero(valore: Any, nome: str) -> int:
    """Converte una quantità in azioni intere; una quantità frazionaria è segnalata, non arrotondata."""
    numero = _decimale(valore, nome)
    assert numero is not None
    if not numero.is_integer():
        raise BrokerError(f"Quantità frazionaria in «{nome}» ({valore}): il sistema gestisce solo azioni "
                          "intere. Verifica il conto a mano: non arrotondo.")
    return int(numero)


def _istante(valore: Any, nome: str, ammetti_nullo: bool = False) -> datetime | None:
    """Legge un istante ISO 8601 (con «Z» o fuso) e lo restituisce con fuso orario."""
    if valore is None and ammetti_nullo:
        return None
    if not isinstance(valore, str):
        raise BrokerError(f"Campo «{nome}» non è un istante valido: {valore!r}.")
    testo = valore.strip().replace("Z", "+00:00")
    # Alcune risposte hanno più di 6 cifre decimali nei secondi: si taglia a 6.
    if "." in testo:
        testa, resto = testo.split(".", 1)
        cifre = "".join(itertools.takewhile(str.isdigit, resto))
        fuso = resto[len(cifre):]
        testo = f"{testa}.{cifre[:6]}{fuso}"
    try:
        risultato = datetime.fromisoformat(testo)
    except ValueError as exc:
        raise BrokerError(f"Campo «{nome}» non è un istante valido: {valore!r}.") from exc
    if risultato.tzinfo is None:
        raise BrokerError(f"Campo «{nome}» senza fuso orario: {valore!r}.")
    return risultato


def _forma_del_sistema(tipo: Any, validita: Any) -> str:
    """Riconosce le due forme d'ordine del sistema; tutto il resto è «altro»."""
    for forma, campi in FORME.items():
        if tipo == campi["type"] and validita == campi["time_in_force"]:
            return forma
    return "altro"


def parse_order(dati: Any) -> OrderStatus:
    """Traduce un oggetto Order del broker in OrderStatus, validando i campi usati."""
    qty = _campo(dati, "qty")
    return OrderStatus(
        broker_order_id=str(_campo(dati, "id")),
        client_order_id=str(_campo(dati, "client_order_id")),
        status=normalize_status(str(_campo(dati, "status"))),
        qty_requested=_intero(qty, "qty") if qty is not None else 0,
        qty_filled=_intero(_campo(dati, "filled_qty"), "filled_qty"),
        avg_fill_price=_decimale(_campo(dati, "filled_avg_price"), "filled_avg_price", ammetti_nullo=True),
        reason=None,
        ticker=str(_campo(dati, "symbol")),
        side=str(_campo(dati, "side")),
        order_type=_forma_del_sistema(_campo(dati, "type"), _campo(dati, "time_in_force")),
        stop_price=_decimale(dati.get("stop_price"), "stop_price", ammetti_nullo=True),
        created_at=_istante(dati.get("created_at"), "created_at", ammetti_nullo=True),
    )


class AlpacaPaperBroker(Broker):
    """Implementazione dell'interfaccia Broker per il conto paper di Alpaca."""

    def __init__(self, cfg: dict[str, Any], env: Mapping[str, str] | None = None,
                 session: Any = None, sleep: Callable[[float], None] = time.sleep) -> None:
        ambiente = os.environ if env is None else env
        assert_paper_only(cfg, ambiente)
        chiave = str(ambiente.get("BROKER_API_KEY") or "").strip()
        segreto = str(ambiente.get("BROKER_API_SECRET") or "").strip()
        if not chiave or not segreto or "INSERISCI_QUI" in (chiave, segreto):
            raise BrokerAuthError("Chiavi del broker mancanti o da compilare nel file .env "
                                  "(BROKER_API_KEY, BROKER_API_SECRET). Controlla con scripts/check_env.py.")
        settings = cfg.get("settings", cfg)
        br = settings["broker"]
        self._base = PAPER_BASE_URL
        self._timeout = int(br["timeout_seconds"])
        self._tentativi = int(br["retries"])
        self._pausa = int(br["retry_pause_seconds"])
        self._intestazioni = {"APCA-API-KEY-ID": chiave, "APCA-API-SECRET-KEY": segreto}
        self._segreti = [chiave, segreto]
        self._session = session if session is not None else requests.Session()
        self._sleep = sleep

    @classmethod
    def from_environment(cls, cfg: dict[str, Any], radice: Path) -> "AlpacaPaperBroker":
        """Carica le variabili da .env con python-dotenv (senza mostrarle) e crea l'adattatore."""
        from dotenv import load_dotenv

        load_dotenv(radice / ".env", override=False)
        return cls(cfg)

    # ------------------------------------------------------------------ chiamate HTTP
    def _pulisci(self, testo: str) -> str:
        return _redact(testo, self._segreti)

    def _messaggio_broker(self, risposta: Any) -> str:
        """Estrae il messaggio d'errore del broker, ripulito e accorciato."""
        try:
            corpo = risposta.json()
            testo = str(corpo.get("message", "")) if isinstance(corpo, dict) else str(corpo)
        except ValueError:
            testo = str(getattr(risposta, "text", ""))
        return self._pulisci(testo)[:200] or "nessun dettaglio"

    def _request(self, metodo: str, percorso: str, params: dict[str, Any] | None = None,
                 corpo: dict[str, Any] | None = None, ritenta: bool = True) -> Any:
        """Esegue una chiamata. Con ``ritenta`` falso (invio ordini) c'è un solo tentativo."""
        invio = not ritenta
        tentativi = 1 + (self._tentativi if ritenta else 0)
        ultimo = ""
        for numero in range(1, tentativi + 1):
            try:
                risposta = self._session.request(metodo, self._base + percorso, headers=self._intestazioni,
                                                 params=params, json=corpo, timeout=self._timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                ultimo = f"rete non disponibile ({type(exc).__name__})"
                if invio:
                    raise BrokerUnavailable(f"{metodo} {percorso}: {ultimo} durante l'invio: l'ordine "
                                            "potrebbe essere arrivato. Non ritento: verifica con il "
                                            "client_order_id.", esito_incerto=True) from None
                LOG.warning("%s %s: %s (tentativo %d di %d)", metodo, percorso, ultimo, numero, tentativi)
                if numero < tentativi:
                    self._sleep(self._pausa)
                continue
            codice = int(risposta.status_code)
            if 200 <= codice < 300:
                if codice == 204 or not getattr(risposta, "content", b"x"):
                    return None
                try:
                    return risposta.json()
                except ValueError as exc:
                    raise BrokerError(f"{metodo} {percorso}: risposta non leggibile (JSON non valido).") from exc
            dettaglio = self._messaggio_broker(risposta)
            if codice == 401 or (codice == 403 and not invio):
                raise BrokerAuthError(f"{metodo} {percorso}: chiavi non valide o non autorizzate "
                                      f"(codice {codice}). Controlla le chiavi del conto paper.")
            if codice == 403 and invio:
                raise BrokerRejected(f"ordine rifiutato (codice 403): {dettaglio}")
            if codice == 404:
                return _NON_TROVATO
            if codice == 422:
                raise BrokerRejected(f"richiesta rifiutata dal broker (codice 422): {dettaglio}")
            if codice == 429 or codice >= 500:
                ultimo = f"servizio non disponibile (codice {codice})"
                if invio:
                    raise BrokerUnavailable(f"{metodo} {percorso}: {ultimo} durante l'invio: esito incerto. "
                                            "Non ritento: verifica con il client_order_id.", esito_incerto=True)
                LOG.warning("%s %s: %s (tentativo %d di %d)", metodo, percorso, ultimo, numero, tentativi)
                if numero < tentativi:
                    self._sleep(self._pausa)
                continue
            raise BrokerError(f"{metodo} {percorso}: risposta inattesa (codice {codice}): {dettaglio}")
        raise BrokerUnavailable(f"{metodo} {percorso}: {ultimo} dopo {tentativi} tentativi.")

    def _leggi(self, percorso: str, params: dict[str, Any] | None = None) -> Any:
        dati = self._request("GET", percorso, params=params)
        if dati is _NON_TROVATO:
            raise BrokerError(f"GET {percorso}: risorsa non trovata (codice 404).")
        return dati

    # ------------------------------------------------------------------ le otto operazioni
    def get_account(self) -> AccountInfo:
        dati = self._leggi("/v2/account")
        return AccountInfo(
            equity=float(_decimale(_campo(dati, "equity"), "equity")),
            cash=float(_decimale(_campo(dati, "cash"), "cash")),
            last_equity=float(_decimale(_campo(dati, "last_equity"), "last_equity")),
        )

    def get_positions(self) -> list[Position]:
        dati = self._leggi("/v2/positions")
        if not isinstance(dati, list):
            raise BrokerError("GET /v2/positions: attesa una lista di posizioni.")
        posizioni = []
        for riga in dati:
            qty = _intero(_campo(riga, "qty"), "qty")
            lato = _campo(riga, "side")
            if lato not in ("long", "short"):
                raise BrokerError(f"Lato di posizione sconosciuto: «{lato}».")
            if lato == "short":
                qty = -abs(qty)
            posizioni.append(Position(ticker=str(_campo(riga, "symbol")), qty=qty,
                                      avg_price=float(_decimale(_campo(riga, "avg_entry_price"),
                                                                "avg_entry_price"))))
        return posizioni

    def get_open_orders(self) -> list[OrderStatus]:
        dati = self._leggi("/v2/orders", params={"status": "open", "limit": LIMITE_ORDINI_APERTI,
                                                 "nested": "false"})
        if not isinstance(dati, list):
            raise BrokerError("GET /v2/orders: attesa una lista di ordini.")
        if len(dati) >= LIMITE_ORDINI_APERTI:
            raise BrokerError(f"Il broker ha restituito {len(dati)} ordini aperti, il massimo per una "
                              "richiesta: l'elenco potrebbe essere incompleto. Nel dubbio non si opera.")
        return [parse_order(riga) for riga in dati]

    def submit_order(self, request: OrderRequest) -> OrderStatus:
        corpo: dict[str, Any] = {
            "symbol": request.ticker,
            "qty": str(request.qty),
            "side": request.side,
            **FORME[request.order_type],
            "client_order_id": request.client_order_id,
        }
        if request.order_type == "stop":
            corpo["stop_price"] = f"{request.stop_price:.2f}"
        dati = self._request("POST", "/v2/orders", corpo=corpo, ritenta=False)
        if dati is _NON_TROVATO:
            raise BrokerError("POST /v2/orders: risposta 404 inattesa.")
        return parse_order(dati)

    def cancel_order(self, broker_order_id: str) -> None:
        if not broker_order_id or "/" in broker_order_id:
            raise ValueError("Identificativo dell'ordine del broker non valido.")
        esito = self._request("DELETE", f"/v2/orders/{broker_order_id}")
        if esito is _NON_TROVATO:
            raise BrokerRejected("annullamento impossibile: ordine non trovato presso il broker (codice 404).")

    def get_order_by_client_id(self, client_order_id: str) -> OrderStatus | None:
        dati = self._request("GET", "/v2/orders:by_client_order_id",
                             params={"client_order_id": client_order_id})
        if dati is _NON_TROVATO:
            return None
        return parse_order(dati)

    def get_clock(self) -> MarketClock:
        dati = self._leggi("/v2/clock")
        aperto = _campo(dati, "is_open")
        if not isinstance(aperto, bool):
            raise BrokerError(f"Campo «is_open» non booleano: {aperto!r}.")
        return MarketClock(
            is_open=aperto,
            next_open=_istante(_campo(dati, "next_open"), "next_open"),
            next_close=_istante(_campo(dati, "next_close"), "next_close"),
            timestamp=_istante(_campo(dati, "timestamp"), "timestamp"),
        )

    def is_trading_day(self, giorno: date) -> bool:
        testo = giorno.isoformat()
        dati = self._leggi("/v2/calendar", params={"start": testo, "end": testo})
        if not isinstance(dati, list):
            raise BrokerError("GET /v2/calendar: attesa una lista di giorni.")
        return any(str(_campo(riga, "date")) == testo for riga in dati)


class _NonTrovato:
    """Segnaposto interno per una risposta 404."""


_NON_TROVATO = _NonTrovato()
