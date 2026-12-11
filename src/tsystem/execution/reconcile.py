"""Riconciliazione tra lo stato del sistema e il broker (prompt 14.3).

Confronta ciò che il sistema CREDE di possedere (file di stato) con ciò che il broker DICE che
possiedi. Principio: nel dubbio non si opera e si avvisa. La riconciliazione NON modifica né lo
stato né il broker: descrive le differenze e dà un esito:
- «ok»: tutto coincide e gli stop richiesti ci sono;
- «avviso»: solo ticker presenti presso il broker ma fuori dall'universo del sistema (non gestiti:
  il sistema non li tocca mai, ma possono falsare l'equity);
- «blocco»: qualsiasi differenza di quantità, ordine sconosciuto o sparito, stato d'ordine diverso,
  stop mancante, broker o stato non leggibili.

Note di progetto:
- lo stato non memorizza la liquidità, quindi non c'è un confronto sulla liquidità;
- un ordine d'entrata ancora in coda non è una differenza; una differenza di STATO dell'ordine
  (per esempio «accettato» nello stato, «eseguito» presso il broker) sì: per questo il controllo
  mattutino va eseguito PRIMA della riconciliazione serale;
- un errore di AUTENTICAZIONE non viene inghiottito: si rilancia con il suo messaggio.

Il riallineamento dello stato al broker è un'azione umana esplicita: ``plan_alignment`` descrive
le sole correzioni non ambigue e ``apply_alignment`` le applica a uno stato; lo script
scripts/reconcile_apply.py chiede la frase di conferma e fa la copia di sicurezza.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from tsystem.execution.broker_base import AccountInfo, Broker, BrokerAuthError, BrokerError, Position
from tsystem.execution.state import find_order

ESITI = ("ok", "avviso", "blocco")
# Stati interni di ordini che il sistema considera inviati e ancora vivi.
_INVIATI_VIVI = frozenset({"nuovo", "accettato", "parzialmente_eseguito"})


@dataclass
class ReconcileReport:
    """Rapporto della riconciliazione (sola descrizione)."""

    as_of: str
    positions: list[dict[str, Any]] = field(default_factory=list)
    unmanaged: list[dict[str, Any]] = field(default_factory=list)
    orders: list[dict[str, Any]] = field(default_factory=list)
    stops: list[dict[str, Any]] = field(default_factory=list)
    account: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    broker_positions: dict[str, dict[str, Any]] = field(default_factory=dict)
    outcome: str = "ok"

    @property
    def blocking_reasons(self) -> list[str]:
        """Elenco breve dei motivi di blocco."""
        motivi = list(self.errors)
        motivi += [f"{p['ticker']}: {p['outcome']}" for p in self.positions if p["outcome"] != "coincide"]
        motivi += [f"{o['client_order_id']}: {o['outcome']}" for o in self.orders if o["outcome"] != "coincide"]
        motivi += [f"{s['component']}/{s['ticker']}: {s['outcome']}" for s in self.stops
                   if s["outcome"] == "stop mancante"]
        return motivi


def universe_tickers(cfg: dict[str, Any], state: dict[str, Any]) -> set[str]:
    """Ticker gestiti dal sistema: universo della configurazione, registro e stato."""
    u = cfg["settings"].get("universe") or {}
    tickers = {str(t).upper() for chiave in ("study_tickers", "engine_candidates", "safe_candidates",
                                             "sleeve_tickers") for t in u.get(chiave) or []}
    reg = cfg.get("strategies") or {}
    for s in [reg.get("core") or {}, *(reg.get("sleeves") or [])]:
        for chiave in ("tickers", "engine", "safe"):
            valore = s.get(chiave) if isinstance(s, dict) else None
            if isinstance(valore, str):
                tickers.add(valore.upper())
            elif isinstance(valore, list):
                tickers |= {str(t).upper() for t in valore}
    tickers |= {str(p["ticker"]).upper() for p in state["positions"]}
    return tickers


def reconcile(state: dict[str, Any], broker: Broker, cfg: dict[str, Any], as_of: date) -> ReconcileReport:
    """Confronta stato e broker. Non modifica né lo stato né il broker."""
    rapporto = ReconcileReport(as_of=as_of.isoformat())
    try:
        posizioni: list[Position] = broker.get_positions()
        aperti = broker.get_open_orders()
        conto: AccountInfo = broker.get_account()
    except BrokerAuthError:
        raise
    except BrokerError as exc:
        rapporto.errors.append(f"broker non leggibile: {exc}")
        rapporto.outcome = "blocco"
        return rapporto

    universo = universe_tickers(cfg, state)
    presso_broker = {p.ticker.upper(): p for p in posizioni}
    rapporto.broker_positions = {t: {"qty": p.qty, "avg_price": p.avg_price} for t, p in presso_broker.items()}

    # Posizioni: lo stato conta le azioni «aperta» e «in_uscita» (ancora possedute finché
    # l'uscita non è eseguita); «in_ingresso» vale zero finché l'entrata non è confermata.
    attese: dict[str, int] = {}
    for p in state["positions"]:
        t = str(p["ticker"]).upper()
        attese[t] = attese.get(t, 0) + (int(p["shares"]) if p["status"] in ("aperta", "in_uscita") else 0)
    for ticker in sorted(set(attese) | set(presso_broker)):
        if ticker not in universo:
            rapporto.unmanaged.append({"ticker": ticker, "qty_broker": presso_broker[ticker].qty})
            continue
        q_stato = attese.get(ticker, 0)
        q_broker = presso_broker[ticker].qty if ticker in presso_broker else 0
        if q_stato == q_broker:
            esito = "coincide"
        elif q_broker == 0:
            esito = "mancante presso il broker"
        elif q_stato == 0:
            esito = "extra presso il broker"
        else:
            esito = "quantità diversa"
        if q_stato == 0 and q_broker == 0:
            continue
        in_ingresso = any(str(p["ticker"]).upper() == ticker and p["status"] == "in_ingresso"
                          for p in state["positions"])
        rapporto.positions.append({"ticker": ticker, "qty_state": q_stato, "qty_broker": q_broker,
                                   "outcome": esito, "entry_pending": in_ingresso})

    # Ordini: quelli aperti presso il broker devono essere noti allo stato.
    aperti_per_id = {o.client_order_id: o for o in aperti}
    for cid, o in sorted(aperti_per_id.items()):
        voce = find_order(state, cid)
        if voce is None:
            rapporto.orders.append({"client_order_id": cid, "ticker": o.ticker, "outcome": "ordine sconosciuto",
                                    "state_status": None, "broker_status": o.status})
    # Ordini che lo stato dà per inviati e vivi: il broker deve averli, nello stesso stato.
    for voce in state["pending_orders"]:
        cid, stato_interno = voce["client_order_id"], voce["status"]
        if stato_interno in _INVIATI_VIVI or (stato_interno in ("da_inviare", "da_ripetere") and cid in aperti_per_id):
            presso = aperti_per_id.get(cid)
            if presso is None:
                try:
                    presso = broker.get_order_by_client_id(cid)
                except BrokerAuthError:
                    raise
                except BrokerError as exc:
                    rapporto.errors.append(f"ordine {cid} non verificabile: {exc}")
                    continue
            if presso is None:
                esito, stato_broker = "ordine sparito", None
            elif presso.status != stato_interno:
                esito, stato_broker = "stato diverso", presso.status
            else:
                esito, stato_broker = "coincide", presso.status
            rapporto.orders.append({"client_order_id": cid, "ticker": voce.get("ticker"), "outcome": esito,
                                    "state_status": stato_interno, "broker_status": stato_broker})

    # Stop: ogni posizione aperta che lo richiede deve avere lo stop vivo presso il broker.
    for p in state["positions"]:
        richiesto = p.get("stop_pct") is not None and p["status"] == "aperta"
        sid = p.get("stop_order_id")
        if not richiesto and not sid:
            continue
        presente = bool(sid) and sid in aperti_per_id and aperti_per_id[sid].vivo
        if richiesto:
            esito = "stop presente" if presente else "stop mancante"
        else:
            esito = "stop presente (non richiesto)" if presente else "nessuno stop richiesto"
        rapporto.stops.append({"component": p["component"], "ticker": p["ticker"], "stop_order_id": sid,
                               "outcome": esito})

    massimo = state.get("max_equity")
    rapporto.account = {"equity": conto.equity, "cash": conto.cash, "last_equity": conto.last_equity,
                        "max_equity": massimo,
                        "drawdown_pct": (round((massimo - conto.equity) / massimo * 100, 4)
                                         if massimo else None)}
    if rapporto.blocking_reasons:
        rapporto.outcome = "blocco"
    elif rapporto.unmanaged:
        rapporto.outcome = "avviso"
    else:
        rapporto.outcome = "ok"
    return rapporto


def explain(report: ReconcileReport) -> list[str]:
    """Spiegazione in italiano semplice di ogni differenza, con l'azione suggerita. Non esegue nulla."""
    righe: list[str] = []
    for e in report.errors:
        righe.append(f"{e}. Controlla la connessione con scripts/check_broker.py e riprova: nel dubbio non si opera.")
    for p in report.positions:
        t, qs, qb = p["ticker"], p["qty_state"], p["qty_broker"]
        if p["outcome"] == "coincide":
            continue
        if p["outcome"] == "extra presso il broker" and p["entry_pending"]:
            righe.append(f"{t}: il broker ha {qb} azioni, lo stato attende ancora la conferma dell'entrata. "
                         "Probabile entrata eseguita: esegui prima il controllo mattutino; se resta, usa "
                         "scripts/reconcile_apply.py.")
        elif p["outcome"] == "extra presso il broker":
            righe.append(f"{t}: il broker ha {qb} azioni che lo stato non conosce. Possibile operazione a mano o "
                         "ordine eseguito non registrato: verifica nello storico ordini del broker.")
        elif p["outcome"] == "mancante presso il broker":
            righe.append(f"{t}: lo stato crede di avere {qs} azioni, il broker nessuna. Possibile stop eseguito o "
                         "vendita a mano: verifica nello storico del broker e usa scripts/reconcile_apply.py.")
        else:
            differenza = qb - qs
            righe.append(f"{t}: il broker ha {abs(differenza)} azioni in {'più' if differenza > 0 else 'meno'} "
                         f"({qb} contro {qs}). Probabile esecuzione parziale o operazione a mano: verifica nello "
                         "storico ordini del broker e usa scripts/reconcile_apply.py.")
    for o in report.orders:
        cid = o["client_order_id"]
        if o["outcome"] == "ordine sconosciuto":
            righe.append(f"Ordine {cid} ({o['ticker']}) aperto presso il broker ma sconosciuto al sistema: "
                         "probabile ordine inserito a mano. Annullalo dal sito del broker se non serve.")
        elif o["outcome"] == "ordine sparito":
            righe.append(f"Ordine {cid} ({o['ticker']}): lo stato lo dà in coda, il broker non lo conosce. "
                         "Verifica nello storico del broker; poi scripts/reconcile_apply.py lo segna annullato.")
        elif o["outcome"] == "stato diverso":
            righe.append(f"Ordine {cid} ({o['ticker']}): stato «{o['state_status']}» nel sistema, «{o['broker_status']}» "
                         "presso il broker. Esegui il controllo mattutino prima della riconciliazione serale.")
    for s in report.stops:
        if s["outcome"] == "stop mancante":
            righe.append(f"{s['component']}/{s['ticker']}: la posizione non ha lo stop vivo presso il broker. "
                         "La posizione è senza protezione: lo stop va ripiazzato (controllo mattutino o tick).")
    for u in report.unmanaged:
        righe.append(f"{u['ticker']}: {u['qty_broker']} azioni presso il broker fuori dall'universo del sistema. "
                     "Non gestite e mai toccate dal sistema, ma pesano sull'equity del conto.")
    if not righe:
        righe.append("Nessuna differenza: stato e broker coincidono.")
    return righe


# ---------------------------------------------------------------- riallineamento (azione umana)
def plan_alignment(report: ReconcileReport, state: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Descrive le correzioni NON ambigue dello stato verso il broker e quelle da fare a mano.

    Restituisce (azioni applicabili, casi da decidere a mano). Non modifica nulla.
    """
    azioni: list[dict[str, Any]] = []
    a_mano: list[str] = []
    if report.errors:
        a_mano.append("Broker o ordini non leggibili: nessun riallineamento possibile finché non si leggono.")
        return azioni, a_mano
    for p in report.positions:
        if p["outcome"] == "coincide":
            continue
        t = p["ticker"]
        mie = [q for q in state["positions"] if str(q["ticker"]).upper() == t]
        info = report.broker_positions.get(t, {"qty": 0, "avg_price": None})
        if len(mie) == 1:
            azioni.append({"tipo": "posizione", "component": mie[0]["component"], "ticker": mie[0]["ticker"],
                           "da": mie[0]["shares"], "a": info["qty"], "prezzo_medio": info["avg_price"]})
        elif not mie:
            in_coda = [v for v in state["pending_orders"] if str(v.get("ticker", "")).upper() == t
                       and v.get("side") == "buy" and v.get("order_type") == "open" and v["status"] in _INVIATI_VIVI]
            if len(in_coda) == 1 and info["qty"] > 0:
                azioni.append({"tipo": "posizione", "component": in_coda[0]["component"], "ticker": in_coda[0]["ticker"],
                               "da": 0, "a": info["qty"], "prezzo_medio": info["avg_price"]})
                a_mano.append(f"{t}: la posizione viene registrata senza dati di stop; controlla lo stop prima "
                              "del prossimo ciclo.")
            else:
                a_mano.append(f"{t}: azioni presso il broker non attribuibili a un componente: decidi a mano "
                              "(il sistema non adotta posizioni che non ha aperto).")
        else:
            a_mano.append(f"{t}: più componenti nello stato; ripartizione ambigua, decidi a mano.")
    for o in report.orders:
        if o["outcome"] == "ordine sparito":
            azioni.append({"tipo": "ordine", "client_order_id": o["client_order_id"], "da": o["state_status"],
                           "a": "annullato"})
        elif o["outcome"] == "stato diverso":
            azioni.append({"tipo": "ordine", "client_order_id": o["client_order_id"], "da": o["state_status"],
                           "a": o["broker_status"]})
        elif o["outcome"] == "ordine sconosciuto":
            a_mano.append(f"Ordine {o['client_order_id']}: sconosciuto al sistema; annullalo dal sito del broker se "
                          "non serve. Il sistema non adotta ordini altrui.")
    for s in report.stops:
        if s["outcome"] == "stop mancante":
            a_mano.append(f"{s['component']}/{s['ticker']}: stop mancante; non si ripiazza da qui (nessun ordine "
                          "viene inviato dal riallineamento).")
    return azioni, a_mano


def apply_alignment(state: dict[str, Any], azioni: list[dict[str, Any]]) -> dict[str, Any]:
    """Restituisce una COPIA dello stato con le sole azioni indicate applicate. Nessun ordine inviato."""
    nuovo = copy.deepcopy(state)
    for a in azioni:
        if a["tipo"] == "posizione":
            pos = next((p for p in nuovo["positions"] if p["component"] == a["component"]
                        and p["ticker"] == a["ticker"]), None)
            if a["a"] <= 0:
                if pos is not None:
                    nuovo["positions"].remove(pos)
                continue
            if pos is None:
                pos = {"component": a["component"], "ticker": a["ticker"], "shares": a["a"], "entry_date": None,
                       "entry_price": None, "stop_pct": None, "stop_price": None, "stop_order_id": None,
                       "status": "aperta"}
                nuovo["positions"].append(pos)
            pos["shares"] = int(a["a"])
            if pos["status"] == "in_ingresso":
                pos["status"] = "aperta"
            if pos.get("entry_price") is None and a.get("prezzo_medio"):
                pos["entry_price"] = float(a["prezzo_medio"])
        elif a["tipo"] == "ordine":
            voce = find_order(nuovo, a["client_order_id"])
            if voce is not None:
                voce["status"] = a["a"]
                voce["detail"] = f"riallineato a mano al broker (era «{a['da']}»)"
    return nuovo
