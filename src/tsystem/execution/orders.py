"""Dai pesi approvati agli ordini, con identificativi deterministici (prompt 14.2).

Il ciclo serale decide; il broker esegue all'apertura. Il sistema deve poter essere rieseguito
senza danni: lo stesso ordine ha SEMPRE lo stesso identificativo (client_order_id), quindi un
secondo invio viene rifiutato dal broker come doppione e riconosciuto come «già inviato».

Funzioni:
- make_client_order_id: identificativo leggibile e ripetibile, senza dati personali;
- build_orders: confronta pesi approvati e stato; uscite prima delle entrate; azioni intere;
- build_stop_orders: ordini stop sulle entrate eseguite, al prezzo REALE di esecuzione;
- queue_orders: scrive nello stato PRIMA di inviare (write-ahead) e invia uno alla volta;
- cancel_stop_before_exit: annulla lo stop di una posizione prima di accodarne l'uscita.

Nessuna funzione ritenta un invio: dopo un errore di rete si interroga il broker con il
client_order_id e si decide.
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any

from tsystem.execution.broker_base import (
    AccountInfo,
    Broker,
    BrokerAuthError,
    BrokerError,
    BrokerRejected,
    BrokerUnavailable,
    OrderRequest,
    OrderStatus,
)
from tsystem.execution.state import (
    STATI_IN_CODA,
    find_order,
    find_position,
    save_state,
    stop_is_triggered,
)

PREFISSO = "ts"
MOTIVO_PICCOLA = "posizione troppo piccola per questo conto"
_SIGLA_LATO = {"buy": "b", "sell": "s"}
_SIGLA_TIPO = {"open": "op", "stop": "st"}


def make_client_order_id(giorno: date, componente: str, ticker: str, lato: str, tipo: str) -> str:
    """Identificativo deterministico: ts-AAAAMMGG-componente-TICKER-lato-tipo-controllo.

    Lo stesso insieme di argomenti produce sempre la stessa stringa; cambiare uno qualsiasi degli
    argomenti la cambia (il «controllo» di 6 caratteri è un'impronta di tutti i campi, così due
    componenti con nomi simili restano distinti anche dopo l'accorciamento). Solo lettere, cifre e
    trattini; lunghezza ben sotto i 128 caratteri documentati dal broker. Nessun dato personale.
    """
    if lato not in _SIGLA_LATO or tipo not in _SIGLA_TIPO:
        raise ValueError(f"Lato o tipo non validi: {lato!r}, {tipo!r}.")
    if not componente or not ticker:
        raise ValueError("Componente e ticker sono obbligatori per l'identificativo.")
    comp = re.sub(r"[^A-Za-z0-9]", "", componente)[:24] or "x"
    tick = re.sub(r"[^A-Za-z0-9]", "", ticker.upper())[:10] or "x"
    impronta = hashlib.sha256(
        f"{giorno.isoformat()}|{componente}|{ticker.upper()}|{lato}|{tipo}".encode("utf-8")).hexdigest()[:6]
    return f"{PREFISSO}-{giorno:%Y%m%d}-{comp}-{tick}-{_SIGLA_LATO[lato]}-{_SIGLA_TIPO[tipo]}-{impronta}"


@dataclass(frozen=True)
class PlannedOrder:
    """Ordine costruito dal sistema, con il motivo leggibile."""

    component: str
    ticker: str
    side: str
    qty: int
    order_type: str
    client_order_id: str
    reason: str
    ref_price: float | None = None
    stop_price: float | None = None
    stop_pct: float | None = None

    @property
    def est_value(self) -> float | None:
        """Valore stimato all'ultima chiusura (o al prezzo di stop)."""
        prezzo = self.ref_price if self.ref_price is not None else self.stop_price
        return None if prezzo is None else round(self.qty * prezzo, 2)

    def to_request(self) -> OrderRequest:
        return OrderRequest(client_order_id=self.client_order_id, ticker=self.ticker, side=self.side,
                            qty=self.qty, order_type=self.order_type, stop_price=self.stop_price)


@dataclass
class OrderPlan:
    """Risultato di build_orders."""

    orders: list[PlannedOrder] = field(default_factory=list)
    discarded: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    stop_flags_to_clear: list[tuple[str, str]] = field(default_factory=list)


def _componenti(pesi: dict[str, Any]) -> dict[str, dict[str, float]]:
    """{componente: {ticker: peso}} da {"core": {...}, "sleeves": {id: {...}}}."""
    risultato = {"core": dict(pesi.get("core") or {})}
    for ident, d in (pesi.get("sleeves") or {}).items():
        if ident == "core":
            raise ValueError("Un satellite non può chiamarsi «core».")
        risultato[str(ident)] = dict(d or {})
    return risultato


def _stop_pct(cfg: dict[str, Any], componente: str) -> float | None:
    """Percentuale di stop del satellite dal registro; il core non ha stop."""
    if componente == "core":
        return None
    for scheda in (cfg.get("strategies") or {}).get("sleeves") or []:
        if scheda.get("id") == componente:
            valore = scheda.get("stop_pct")
            return None if valore is None else float(valore)
    raise ValueError(f"Satellite «{componente}» non presente nel registro delle strategie.")


def build_orders(approved_weights: dict[str, Any], state: dict[str, Any], prices: dict[str, float],
                 account: AccountInfo, cfg: dict[str, Any], data_decisione: date) -> OrderPlan:
    """Costruisce gli ordini della sera. Funzione pura: non modifica lo stato e non chiama il broker.

    - USCITE: target 0 (o componente assente) con posizione «aperta» → tutte le azioni.
    - ENTRATE: target > 0, nessuna posizione, nessuno stop attivato →
      azioni = parte intera di (peso × equity × (1 − cash_buffer_pct/100) / ultima chiusura).
      Il prezzo di riferimento è l'ULTIMA CHIUSURA: l'apertura di domani non si conosce.
    - Nessun ridimensionamento delle posizioni aperte.
    - Liquidità: cassa + incasso STIMATO delle uscite della stessa sera (alla ultima chiusura,
      scontato della riserva). Uscite ed entrate si eseguono alla stessa apertura, quindi gli
      incassi finanziano le entrate. Un'entrata che supera la liquidità si riduce; se diventa
      troppo piccola si scarta con il motivo.
    """
    ex = cfg["settings"]["execution"]
    riserva = float(ex["cash_buffer_pct"]) / 100
    minimo = float(cfg["settings"]["sizing"]["min_order_value"])
    equity = float(account.equity)
    if not math.isfinite(equity) or equity <= 0:
        raise ValueError("Equity del conto non valida: nel dubbio non si costruiscono ordini.")
    piano = OrderPlan()
    target = _componenti(approved_weights)
    for p in state["positions"]:
        target.setdefault(p["component"], {})

    def scarta(comp: str, ticker: str, lato: str, motivo: str) -> None:
        piano.discarded.append({"component": comp, "ticker": ticker, "side": lato, "reason": motivo})

    def prezzo_di(ticker: str) -> float | None:
        v = prices.get(ticker)
        if v is None or isinstance(v, bool):
            return None
        v = float(v)
        return v if math.isfinite(v) and v > 0 else None

    uscite: list[PlannedOrder] = []
    entrate: list[PlannedOrder] = []
    for comp in sorted(target, key=lambda c: (c != "core", c)):
        pesi = target[comp]
        tickers = sorted(set(pesi) | {p["ticker"] for p in state["positions"] if p["component"] == comp})
        for ticker in tickers:
            peso = float(pesi.get(ticker, 0.0) or 0.0)
            if peso < 0:
                raise ValueError(f"{comp}/{ticker}: peso negativo, il sistema non apre posizioni corte.")
            pos = find_position(state, comp, ticker)
            if peso <= 0:
                if stop_is_triggered(state, comp, ticker):
                    piano.stop_flags_to_clear.append((comp, ticker))
                if pos is None:
                    continue
                if pos["status"] == "in_uscita":
                    piano.notes.append(f"{comp}/{ticker}: uscita già accodata.")
                    continue
                if pos["status"] == "in_ingresso":
                    scarta(comp, ticker, "sell", "ingresso non ancora confermato: nessuna uscita su azioni "
                                                 "non verificate")
                    continue
                uscite.append(PlannedOrder(
                    component=comp, ticker=ticker, side="sell", qty=int(pos["shares"]), order_type="open",
                    client_order_id=make_client_order_id(data_decisione, comp, ticker, "sell", "open"),
                    reason="target a zero: uscita", ref_price=prezzo_di(ticker)))
                continue
            if pos is not None:
                continue  # posizione già presente: nessun ridimensionamento
            if stop_is_triggered(state, comp, ticker):
                scarta(comp, ticker, "buy", "stop scattato: nessun rientro finché il target non torna a zero")
                continue
            prezzo = prezzo_di(ticker)
            if prezzo is None:
                scarta(comp, ticker, "buy", "prezzo di riferimento mancante: nel dubbio non si entra")
                continue
            azioni = math.floor(peso * equity * (1 - riserva) / prezzo)
            if azioni <= 0 or azioni * prezzo < minimo:
                scarta(comp, ticker, "buy", MOTIVO_PICCOLA)
                continue
            entrate.append(PlannedOrder(
                component=comp, ticker=ticker, side="buy", qty=azioni, order_type="open",
                client_order_id=make_client_order_id(data_decisione, comp, ticker, "buy", "open"),
                reason=f"target {peso:.2%}: entrata", ref_price=prezzo, stop_pct=_stop_pct(cfg, comp)))

    incassi = sum(o.qty * o.ref_price for o in uscite if o.ref_price is not None)
    if any(o.ref_price is None for o in uscite):
        piano.notes.append("Incasso di un'uscita non stimabile (prezzo mancante): non conteggiato nella liquidità.")
    disponibile = float(account.cash) + incassi * (1 - riserva)
    if incassi:
        piano.notes.append(f"Liquidità per le entrate: cassa {account.cash:,.2f} + incasso STIMATO delle uscite "
                           f"{incassi:,.2f} all'ultima chiusura, scontato del {riserva:.0%}.")
    approvate: list[PlannedOrder] = []
    for o in entrate:
        assert o.ref_price is not None
        costo = o.qty * o.ref_price
        if costo > disponibile:
            ridotte = math.floor(max(disponibile, 0.0) / o.ref_price)
            if ridotte <= 0 or ridotte * o.ref_price < minimo:
                scarta(o.component, o.ticker, "buy", f"{MOTIVO_PICCOLA} (liquidità insufficiente)")
                continue
            o = PlannedOrder(**{**o.__dict__, "qty": ridotte,
                                "reason": o.reason + f"; ridotta da {o.qty} a {ridotte} azioni per liquidità"})
            costo = ridotte * o.ref_price
        disponibile -= costo
        approvate.append(o)
    piano.orders = uscite + approvate
    return piano


def _arrotonda_stop(prezzo: float) -> float:
    """Arrotonda il prezzo di stop al centesimo VERSO L'ALTO: la perdita non supera mai stop_pct.

    Si usa il centesimo perché la documentazione consultata non indica un'altra regola di tick.
    """
    return float(Decimal(str(prezzo)).quantize(Decimal("0.01"), rounding=ROUND_CEILING))


def build_stop_orders(state: dict[str, Any], fills: list[OrderStatus], cfg: dict[str, Any],
                      data: date) -> list[PlannedOrder]:
    """Ordini stop per le entrate appena eseguite (anche in parte), al prezzo REALE di esecuzione.

    Ogni esecuzione si collega alla posizione tramite il registro degli ordini dello stato. Il core
    non ha stop. Le azioni protette sono quelle davvero eseguite.
    """
    stop: list[PlannedOrder] = []
    for fill in fills:
        if fill.status not in ("eseguito", "parzialmente_eseguito") or fill.qty_filled <= 0:
            continue
        voce = find_order(state, fill.client_order_id)
        if voce is None or voce.get("side") != "buy" or voce.get("order_type") != "open":
            continue
        comp, ticker = voce["component"], voce["ticker"]
        pct = _stop_pct(cfg, comp)
        if pct is None:
            continue
        if fill.avg_fill_price is None or fill.avg_fill_price <= 0:
            raise BrokerError(f"{comp}/{ticker}: esecuzione senza prezzo medio: impossibile calcolare lo stop.")
        prezzo_stop = _arrotonda_stop(fill.avg_fill_price * (1 - pct / 100))
        stop.append(PlannedOrder(
            component=comp, ticker=ticker, side="sell", qty=int(fill.qty_filled), order_type="stop",
            client_order_id=make_client_order_id(data, comp, ticker, "sell", "stop"),
            reason=f"stop al {pct:g}% sotto l'esecuzione a {fill.avg_fill_price:.2f}",
            stop_price=prezzo_stop, stop_pct=pct))
    return stop


@dataclass(frozen=True)
class QueueResult:
    """Esito dell'accodamento di un ordine."""

    client_order_id: str
    outcome: str        # "accettato", "gia_inviato", "rifiutato", "da_ripetere", "non_inviato"
    detail: str = ""


def _coincide(trovato: OrderStatus, ordine: PlannedOrder) -> bool:
    return (trovato.ticker == ordine.ticker and trovato.side == ordine.side
            and trovato.qty_requested == ordine.qty and trovato.order_type == ordine.order_type)


def cancel_stop_before_exit(broker: Broker, posizione: dict[str, Any], state: dict[str, Any]) -> tuple[bool, str]:
    """Annulla lo stop di una posizione prima dell'uscita: il broker non accetta due ordini che
    impegnano le stesse azioni.

    Restituisce (si può inviare l'uscita?, spiegazione). Se l'annullamento fallisce, o se lo stop
    risulta già eseguito, l'uscita NON va inviata.
    """
    stop_id = posizione.get("stop_order_id")
    if not stop_id:
        return True, "nessuno stop da annullare"
    trovato = broker.get_order_by_client_id(stop_id)
    if trovato is None:
        return False, f"stop {stop_id} non trovato presso il broker: verifica con la riconciliazione"
    if trovato.status in ("eseguito", "parzialmente_eseguito"):
        return False, f"stop {stop_id} già eseguito: la posizione potrebbe non esistere più"
    if trovato.vivo:
        try:
            broker.cancel_order(trovato.broker_order_id)
        except BrokerError as exc:
            return False, f"annullamento dello stop {stop_id} fallito: {exc}"
    voce = find_order(state, stop_id)
    if voce is not None:
        voce["status"] = "annullato"
    posizione["stop_order_id"] = None
    posizione["stop_price"] = None
    return True, f"stop {stop_id} annullato prima dell'uscita"


def _registra(state: dict[str, Any], ordine: PlannedOrder, data: date) -> dict[str, Any]:
    voce = find_order(state, ordine.client_order_id)
    if voce is None:
        voce = {"client_order_id": ordine.client_order_id, "status": "da_inviare", "component": ordine.component,
                "ticker": ordine.ticker, "side": ordine.side, "qty": ordine.qty, "order_type": ordine.order_type,
                "stop_price": ordine.stop_price, "decision_date": data.isoformat(), "broker_order_id": None,
                "detail": ordine.reason}
        state["pending_orders"].append(voce)
    return voce


def _dopo_accettazione(state: dict[str, Any], ordine: PlannedOrder, data: date) -> None:
    """Aggiorna le posizioni quando un ordine risulta accettato presso il broker."""
    pos = find_position(state, ordine.component, ordine.ticker)
    if ordine.order_type == "open" and ordine.side == "buy" and pos is None:
        state["positions"].append({
            "component": ordine.component, "ticker": ordine.ticker, "shares": ordine.qty,
            "entry_date": data.isoformat(), "entry_price": None, "stop_pct": ordine.stop_pct,
            "stop_price": None, "stop_order_id": None, "status": "in_ingresso"})
    elif ordine.order_type == "open" and ordine.side == "sell" and pos is not None:
        pos["status"] = "in_uscita"
    elif ordine.order_type == "stop" and pos is not None:
        pos["stop_order_id"] = ordine.client_order_id
        pos["stop_price"] = ordine.stop_price


def queue_orders(broker: Broker, ordini: list[PlannedOrder], state: dict[str, Any],
                 state_path: Path | None = None, data: date | None = None) -> list[QueueResult]:
    """Accoda gli ordini: prima li scrive nello stato (write-ahead), poi li invia UNO alla volta.

    - già accettato nel registro → non si reinvia;
    - voce «da_inviare»/«da_ripetere» (programma interrotto o rete caduta) → prima si chiede al
      broker se l'ordine esiste; solo se non esiste si invia;
    - doppione o altro rifiuto → si interroga il broker: se l'ordine esiste e coincide, è già inviato;
    - rete non disponibile → NESSUN secondo invio: si interroga il broker; se l'ordine esiste è
      inviato, altrimenti «da_ripetere» (lo gestirà il ciclo successivo);
    - chiavi rifiutate → si salva lo stato e si rilancia l'errore: il ciclo si ferma.
    Con ``state_path`` lo stato è salvato su disco prima di ogni invio e dopo ogni esito.
    """
    giorno = data or date.today()

    def salva() -> None:
        if state_path is not None:
            save_state(state, state_path)

    voci = {o.client_order_id: _registra(state, o, giorno) for o in ordini}
    salva()  # write-ahead: tutto è scritto prima del primo invio
    esiti: list[QueueResult] = []
    for ordine in ordini:
        voce = voci[ordine.client_order_id]
        if voce["status"] not in ("da_inviare", "da_ripetere"):
            esiti.append(QueueResult(ordine.client_order_id, "gia_inviato", f"stato nel registro: {voce['status']}"))
            continue
        try:
            esistente = broker.get_order_by_client_id(ordine.client_order_id)
        except BrokerAuthError:
            salva()
            raise
        except BrokerError as exc:
            esiti.append(QueueResult(ordine.client_order_id, "non_inviato",
                                     f"broker non interrogabile prima dell'invio: {exc}"))
            voce["status"] = "da_ripetere"
            salva()
            continue
        if esistente is not None:
            esito = _accetta(state, voce, ordine, esistente, giorno, "gia_inviato")
            esiti.append(esito)
            salva()
            continue
        if ordine.side == "sell" and ordine.order_type == "open":
            pos = find_position(state, ordine.component, ordine.ticker)
            if pos is not None and pos.get("stop_order_id"):
                ok, spiegazione = cancel_stop_before_exit(broker, pos, state)
                salva()
                if not ok:
                    voce["status"] = "da_ripetere"
                    voce["detail"] = spiegazione
                    esiti.append(QueueResult(ordine.client_order_id, "non_inviato", spiegazione))
                    salva()
                    continue
        try:
            risposta = broker.submit_order(ordine.to_request())
            esiti.append(_accetta(state, voce, ordine, risposta, giorno, "accettato"))
        except BrokerAuthError:
            salva()
            raise
        except BrokerRejected as exc:
            esiti.append(_dopo_errore(broker, state, voce, ordine, giorno, f"rifiutato: {exc.motivo}",
                                      se_assente="rifiutato"))
        except BrokerUnavailable as exc:
            esiti.append(_dopo_errore(broker, state, voce, ordine, giorno, f"rete: {exc}", se_assente="da_ripetere"))
        salva()
    return esiti


def _accetta(state: dict[str, Any], voce: dict[str, Any], ordine: PlannedOrder, stato: OrderStatus,
             giorno: date, esito: str) -> QueueResult:
    if not _coincide(stato, ordine):
        voce["status"] = "rifiutato"
        voce["detail"] = "presso il broker esiste un ordine con lo stesso identificativo ma diverso: verifica a mano"
        return QueueResult(ordine.client_order_id, "rifiutato", voce["detail"])
    voce["status"] = stato.status
    voce["broker_order_id"] = stato.broker_order_id
    if stato.status in ("rifiutato", "annullato", "scaduto"):
        voce["detail"] = f"ordine presente presso il broker ma in stato «{stato.status}»"
        return QueueResult(ordine.client_order_id, "rifiutato", voce["detail"])
    _dopo_accettazione(state, ordine, giorno)
    return QueueResult(ordine.client_order_id, esito, f"stato presso il broker: {stato.status}")


def _dopo_errore(broker: Broker, state: dict[str, Any], voce: dict[str, Any], ordine: PlannedOrder,
                 giorno: date, dettaglio: str, se_assente: str) -> QueueResult:
    """Dopo un rifiuto o un errore di rete: NON si reinvia; si chiede al broker se l'ordine esiste."""
    try:
        trovato = broker.get_order_by_client_id(ordine.client_order_id)
    except BrokerError as exc:
        voce["status"] = "da_ripetere"
        voce["detail"] = f"{dettaglio}; verifica impossibile ({exc})"
        return QueueResult(ordine.client_order_id, "da_ripetere", voce["detail"])
    if trovato is not None:
        return _accetta(state, voce, ordine, trovato, giorno, "gia_inviato")
    voce["status"] = se_assente
    voce["detail"] = dettaglio
    return QueueResult(ordine.client_order_id, se_assente, dettaglio)
