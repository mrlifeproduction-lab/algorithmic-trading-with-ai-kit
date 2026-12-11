"""Contratto che ogni broker deve rispettare (prompt 14.1).

Il sistema non conosce nessun broker: conosce le otto operazioni della classe astratta
``Broker``. Un *adattatore* è una classe che le implementa per un broker specifico; cambiare
broker significa scrivere un altro adattatore, senza toccare il resto del sistema.

Termini usati:
- **client_order_id**: identificativo che assegniamo NOI all'ordine prima di inviarlo. Serve a
  chiedere al broker «conosci questo ordine?» dopo un errore di rete (prompt 14.2).
- **stato normalizzato**: uno dei sette stati del sistema (``STATI``), in cui l'adattatore traduce
  gli stati, più numerosi, del broker.

Il sistema opera SOLO in paper trading: nessuna classe di questo modulo abilita altro.
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime

# Stati normalizzati di un ordine, in italiano.
STATI: tuple[str, ...] = ("nuovo", "accettato", "parzialmente_eseguito", "eseguito",
                          "annullato", "rifiutato", "scaduto")
# Stati in cui l'ordine è ancora vivo presso il broker.
STATI_VIVI: frozenset[str] = frozenset({"nuovo", "accettato", "parzialmente_eseguito"})
# Stati finali: l'ordine non cambierà più.
STATI_FINALI: frozenset[str] = frozenset({"eseguito", "annullato", "rifiutato", "scaduto"})

LATI: tuple[str, ...] = ("buy", "sell")
# Forme d'ordine del sistema: «open» = a mercato all'apertura della seduta successiva;
# «stop» = ordine di protezione presso il broker.
TIPI: tuple[str, ...] = ("open", "stop")
# Validità di ciascuna forma: l'apertura per «open», fino ad annullamento per «stop».
VALIDITA: dict[str, str] = {"open": "apertura", "stop": "fino_ad_annullamento"}

LUNGHEZZA_MASSIMA_ID = 128
_CARATTERI_ID = re.compile(r"^[A-Za-z0-9._-]+$")


class BrokerError(Exception):
    """Errore generico del broker: risposta sconosciuta o non valida. Nel dubbio non si opera."""


class BrokerAuthError(BrokerError):
    """Chiavi mancanti, errate o non autorizzate. Non va ritentato: si ferma e si avvisa."""


class BrokerRejected(BrokerError):
    """Il broker ha risposto «no» con un motivo. Si registra e non si ritenta."""

    def __init__(self, motivo: str) -> None:
        super().__init__(motivo)
        self.motivo = motivo


class BrokerUnavailable(BrokerError):
    """Rete o servizio non raggiungibili.

    ``esito_incerto`` è vero quando la connessione è caduta DURANTE l'invio di un ordine: l'ordine
    potrebbe essere arrivato. In quel caso non si ritenta: si interroga il broker con il
    client_order_id (prompt 14.2).
    """

    def __init__(self, messaggio: str, esito_incerto: bool = False) -> None:
        super().__init__(messaggio)
        self.esito_incerto = esito_incerto


def valida_client_order_id(client_order_id: str) -> str:
    """Controlla che l'identificativo sia non vuoto, entro 128 caratteri e con caratteri semplici."""
    if not isinstance(client_order_id, str) or not client_order_id:
        raise ValueError("client_order_id mancante: ogni ordine deve avere il suo identificativo.")
    if len(client_order_id) > LUNGHEZZA_MASSIMA_ID:
        raise ValueError(f"client_order_id troppo lungo ({len(client_order_id)} caratteri, massimo "
                         f"{LUNGHEZZA_MASSIMA_ID}).")
    if not _CARATTERI_ID.match(client_order_id):
        raise ValueError("client_order_id con caratteri non ammessi: usa lettere, cifre, punto, trattino "
                         "e trattino basso.")
    return client_order_id


@dataclass(frozen=True)
class OrderRequest:
    """Richiesta d'ordine del sistema, indipendente dal broker.

    Campi: client_order_id, ticker, lato («buy»/«sell»), quantità intera positiva, tipo
    («open»/«stop»), prezzo di stop (solo per «stop») e validità (ricavata dal tipo).
    """

    client_order_id: str
    ticker: str
    side: str
    qty: int
    order_type: str
    stop_price: float | None = None
    validity: str | None = None

    def __post_init__(self) -> None:
        valida_client_order_id(self.client_order_id)
        if not isinstance(self.ticker, str) or not self.ticker.strip():
            raise ValueError("Ticker mancante nella richiesta d'ordine.")
        if self.side not in LATI:
            raise ValueError(f"Lato non valido: {self.side!r}. Ammessi: buy, sell.")
        if isinstance(self.qty, bool) or not isinstance(self.qty, int) or self.qty <= 0:
            raise ValueError(f"La quantità deve essere un numero intero di azioni maggiore di zero, "
                             f"trovato: {self.qty!r}.")
        if self.order_type not in TIPI:
            raise ValueError(f"Tipo d'ordine non valido: {self.order_type!r}. Ammessi: open, stop.")
        if self.order_type == "stop":
            if self.stop_price is None or isinstance(self.stop_price, bool) or self.stop_price <= 0:
                raise ValueError("Un ordine stop richiede un prezzo di stop maggiore di zero.")
        elif self.stop_price is not None:
            raise ValueError("Il prezzo di stop si indica solo per gli ordini di tipo «stop».")
        attesa = VALIDITA[self.order_type]
        if self.validity is None:
            object.__setattr__(self, "validity", attesa)
        elif self.validity != attesa:
            raise ValueError(f"Validità {self.validity!r} non ammessa per il tipo {self.order_type!r}: "
                             f"il sistema usa {attesa!r}.")


@dataclass(frozen=True)
class OrderStatus:
    """Stato di un ordine presso il broker, tradotto negli stati del sistema.

    ``order_type`` vale «open», «stop» oppure «altro» (un ordine che il sistema non crea, per
    esempio uno inserito a mano dal sito del broker).
    """

    broker_order_id: str
    client_order_id: str
    status: str
    qty_requested: int
    qty_filled: int
    avg_fill_price: float | None
    reason: str | None = None
    ticker: str | None = None
    side: str | None = None
    order_type: str | None = None
    stop_price: float | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.status not in STATI:
            raise ValueError(f"Stato normalizzato sconosciuto: {self.status!r}.")

    @property
    def vivo(self) -> bool:
        """Vero se l'ordine può ancora essere eseguito."""
        return self.status in STATI_VIVI


@dataclass(frozen=True)
class Position:
    """Posizione presso il broker: ticker, quantità (azioni intere) e prezzo medio di carico."""

    ticker: str
    qty: int
    avg_price: float


@dataclass(frozen=True)
class AccountInfo:
    """Conto: equity, liquidità ed equity della chiusura precedente (per la perdita del giorno)."""

    equity: float
    cash: float
    last_equity: float


@dataclass(frozen=True)
class MarketClock:
    """Orologio di borsa: mercato aperto, prossima apertura e prossima chiusura (con fuso orario)."""

    is_open: bool
    next_open: datetime
    next_close: datetime
    timestamp: datetime | None = None


class Broker(ABC):
    """Le otto operazioni che il sistema sa chiedere a un broker.

    Ogni adattatore le implementa tutte e usa le eccezioni di questo modulo con precisione,
    perché il sistema si comporta in modo diverso per ciascuna.
    """

    @abstractmethod
    def get_account(self) -> AccountInfo:
        """Restituisce equity, liquidità ed equity della chiusura precedente del conto paper."""

    @abstractmethod
    def get_positions(self) -> list[Position]:
        """Restituisce le posizioni aperte (azioni intere). Una quantità frazionaria è un errore."""

    @abstractmethod
    def get_open_orders(self) -> list[OrderStatus]:
        """Restituisce gli ordini ancora vivi presso il broker."""

    @abstractmethod
    def submit_order(self, request: OrderRequest) -> OrderStatus:
        """Invia UN ordine. Non viene mai ritentato in automatico: un errore di rete durante
        l'invio produce BrokerUnavailable con esito_incerto=True."""

    @abstractmethod
    def cancel_order(self, broker_order_id: str) -> None:
        """Annulla un ordine tramite l'identificativo del broker. Se non è annullabile solleva
        BrokerRejected con il motivo."""

    @abstractmethod
    def get_order_by_client_id(self, client_order_id: str) -> OrderStatus | None:
        """Cerca un ordine tramite il NOSTRO identificativo. None se il broker non lo conosce."""

    @abstractmethod
    def get_clock(self) -> MarketClock:
        """Restituisce l'orologio di borsa."""

    @abstractmethod
    def is_trading_day(self, giorno: date) -> bool:
        """Vero se il giorno è una seduta di borsa secondo il calendario del broker."""
