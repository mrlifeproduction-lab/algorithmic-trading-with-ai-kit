"""Broker simulato IN MEMORIA, per i test e le prove a vuoto (prompt 14.1).

Implementa la stessa interfaccia ``Broker`` senza rete e senza denaro, nemmeno simulato presso
un broker vero. Gli ordini si eseguono solo quando il test lo chiede:
- ``set_open_prices({ticker: prezzo})`` esegue gli ordini «open» all'apertura;
- ``set_day_range(ticker, minimo, massimo, apertura)`` esegue gli ordini «stop» colpiti.

Si possono simulare: rifiuto, esecuzione parziale, rete non disponibile (anche a metà invio),
chiavi errate e giorni festivi. Ogni chiamata è registrata in ``chiamate`` per i test.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from tsystem.execution.broker_base import (
    AccountInfo,
    Broker,
    BrokerAuthError,
    BrokerRejected,
    BrokerUnavailable,
    MarketClock,
    OrderRequest,
    OrderStatus,
    Position,
)


class FakeBroker(Broker):
    """Broker finto in memoria. Tutti gli importi sono in valuta del conto."""

    def __init__(self, capitale: float = 100_000.0, festivi: set[date] | None = None) -> None:
        self.cash = float(capitale)
        self.last_equity = float(capitale)
        self.posizioni: dict[str, tuple[int, float]] = {}   # ticker -> (azioni, prezzo medio)
        self.ultimi_prezzi: dict[str, float] = {}
        self.ordini: dict[str, dict] = {}                     # id del broker -> ordine
        self.festivi: set[date] = set(festivi or set())
        self.orologio: MarketClock | None = None
        self.chiamate: list[str] = []
        # Interruttori di simulazione
        self.rete_assente = False          # ogni chiamata solleva BrokerUnavailable
        self.rete_cade_dopo_invio = False  # l'ordine arriva, poi la rete cade (esito incerto)
        self.chiavi_errate = False         # ogni chiamata solleva BrokerAuthError
        self.rifiuta_prossimo: str | None = None   # motivo del prossimo rifiuto
        self.frazione_parziale: dict[str, float] = {}  # ticker -> frazione eseguita (0..1)
        self._contatore = 0

    # ------------------------------------------------------------------ simulazione
    def _ingresso(self, nome: str) -> None:
        self.chiamate.append(nome)
        if self.chiavi_errate:
            raise BrokerAuthError("chiavi non valide (simulato)")
        if self.rete_assente:
            raise BrokerUnavailable("rete non disponibile (simulato)")

    def _stato(self, ordine: dict) -> OrderStatus:
        return OrderStatus(
            broker_order_id=ordine["id"], client_order_id=ordine["client_order_id"],
            status=ordine["status"], qty_requested=ordine["qty"], qty_filled=ordine["filled"],
            avg_fill_price=ordine["prezzo"], reason=ordine["motivo"], ticker=ordine["ticker"],
            side=ordine["side"], order_type=ordine["order_type"], stop_price=ordine["stop_price"],
            created_at=ordine["creato"],
        )

    def _esegui(self, ordine: dict, prezzo: float) -> None:
        """Esegue (tutto o in parte) un ordine al prezzo indicato e aggiorna conto e posizioni."""
        frazione = self.frazione_parziale.pop(ordine["ticker"], 1.0)
        quantita = math.floor(ordine["qty"] * frazione)
        ticker = ordine["ticker"]
        azioni, medio = self.posizioni.get(ticker, (0, 0.0))
        if ordine["side"] == "sell" and quantita > azioni:
            ordine.update(status="rifiutato", motivo="azioni insufficienti (simulato)")
            return
        if ordine["side"] == "buy":
            nuove = azioni + quantita
            medio = (azioni * medio + quantita * prezzo) / nuove if nuove else 0.0
            self.cash -= quantita * prezzo
            azioni = nuove
        else:
            self.cash += quantita * prezzo
            azioni -= quantita
        if azioni:
            self.posizioni[ticker] = (azioni, medio)
        else:
            self.posizioni.pop(ticker, None)
        self.ultimi_prezzi[ticker] = prezzo
        ordine["filled"] = quantita
        ordine["prezzo"] = prezzo if quantita else None
        ordine["status"] = "eseguito" if quantita == ordine["qty"] else "parzialmente_eseguito"

    def set_open_prices(self, prezzi: dict[str, float]) -> None:
        """Esegue all'apertura gli ordini «open» vivi dei ticker indicati (prima le vendite)."""
        vivi = [o for o in self.ordini.values() if o["order_type"] == "open"
                and o["status"] in ("nuovo", "accettato") and o["ticker"] in prezzi]
        for ordine in sorted(vivi, key=lambda o: o["side"] != "sell"):
            self._esegui(ordine, float(prezzi[ordine["ticker"]]))
        self.ultimi_prezzi.update({t: float(p) for t, p in prezzi.items()})

    def set_day_range(self, ticker: str, minimo: float, massimo: float, apertura: float) -> None:
        """Esegue gli ordini «stop» colpiti nella seduta: al prezzo di apertura se c'è un salto."""
        for ordine in list(self.ordini.values()):
            if ordine["order_type"] != "stop" or ordine["ticker"] != ticker or ordine["status"] not in (
                    "nuovo", "accettato"):
                continue
            stop = ordine["stop_price"]
            if ordine["side"] == "sell":
                if apertura <= stop:
                    self._esegui(ordine, apertura)
                elif minimo <= stop:
                    self._esegui(ordine, stop)
            else:
                if apertura >= stop:
                    self._esegui(ordine, apertura)
                elif massimo >= stop:
                    self._esegui(ordine, stop)

    def chiudi_seduta(self) -> None:
        """Fissa l'equity di fine seduta come «equity della chiusura precedente»."""
        self.last_equity = self.get_account().equity

    # ------------------------------------------------------------------ le otto operazioni
    def get_account(self) -> AccountInfo:
        self._ingresso("get_account")
        valore = sum(q * self.ultimi_prezzi.get(t, m) for t, (q, m) in self.posizioni.items())
        return AccountInfo(equity=self.cash + valore, cash=self.cash, last_equity=self.last_equity)

    def get_positions(self) -> list[Position]:
        self._ingresso("get_positions")
        return [Position(ticker=t, qty=q, avg_price=m) for t, (q, m) in sorted(self.posizioni.items())]

    def get_open_orders(self) -> list[OrderStatus]:
        self._ingresso("get_open_orders")
        return [self._stato(o) for o in self.ordini.values() if o["status"] in ("nuovo", "accettato")]

    def submit_order(self, request: OrderRequest) -> OrderStatus:
        self._ingresso("submit_order")
        if any(o["client_order_id"] == request.client_order_id for o in self.ordini.values()):
            raise BrokerRejected(f"duplicato: client_order_id «{request.client_order_id}» già usato")
        if self.rifiuta_prossimo is not None:
            motivo, self.rifiuta_prossimo = self.rifiuta_prossimo, None
            raise BrokerRejected(motivo)
        self._contatore += 1
        ordine = {
            "id": f"finto-{self._contatore:06d}", "client_order_id": request.client_order_id,
            "ticker": request.ticker, "side": request.side, "qty": request.qty,
            "order_type": request.order_type, "stop_price": request.stop_price, "status": "accettato",
            "filled": 0, "prezzo": None, "motivo": None, "creato": datetime.now(timezone.utc),
        }
        self.ordini[ordine["id"]] = ordine
        if self.rete_cade_dopo_invio:
            raise BrokerUnavailable("connessione caduta dopo l'invio (simulato)", esito_incerto=True)
        return self._stato(ordine)

    def cancel_order(self, broker_order_id: str) -> None:
        self._ingresso("cancel_order")
        ordine = self.ordini.get(broker_order_id)
        if ordine is None:
            raise BrokerRejected("annullamento impossibile: ordine non trovato")
        if ordine["status"] not in ("nuovo", "accettato"):
            raise BrokerRejected(f"ordine non annullabile: stato «{ordine['status']}»")
        ordine["status"] = "annullato"

    def get_order_by_client_id(self, client_order_id: str) -> OrderStatus | None:
        self._ingresso("get_order_by_client_id")
        for ordine in self.ordini.values():
            if ordine["client_order_id"] == client_order_id:
                return self._stato(ordine)
        return None

    def get_clock(self) -> MarketClock:
        self._ingresso("get_clock")
        if self.orologio is not None:
            return self.orologio
        adesso = datetime.now(timezone.utc)
        return MarketClock(is_open=False, next_open=adesso + timedelta(hours=12),
                           next_close=adesso + timedelta(hours=18), timestamp=adesso)

    def is_trading_day(self, giorno: date) -> bool:
        self._ingresso("is_trading_day")
        return giorno.weekday() < 5 and giorno not in self.festivi
