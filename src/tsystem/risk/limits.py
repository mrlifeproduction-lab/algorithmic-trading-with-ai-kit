"""Limiti di rischio (prompt 10.2): l'ultimo filtro prima degli ordini. PUÒ SOLO RIDURRE.

Per ogni ticker e componente il peso approvato è <= a quello richiesto e >= 0; nessun ticker
nuovo; la somma non supera max_total_exposure_pct / 100. Ogni riduzione ha un motivo scritto.
Vendite e riduzioni sono sempre consentite.

Regole, in quest'ordine:
a) PAUSA: perdita giornaliera > pause_daily_loss_pct oppure drawdown > pause_drawdown_pct
   → nessun aumento: si approvano solo valori non superiori ai pesi attuali.
b) NUOVE ENTRATE BLOCCATE: perdita giornaliera > soft_daily_loss_pct → i satelliti non
   superano i pesi attuali; il core non si tocca.
c) TETTO PER ORDINE: l'aumento di peso di un ticker non supera max_order_pct / 100 del conto
   (il valore di ogni ordine si ricava dai pesi: |variazione di peso| × equity_oggi).
d) TETTO PER TICKER: la somma dei pesi di un ticker non supera max_ticker_pct / 100.
e) TETTO DI ESPOSIZIONE: la somma dei pesi non supera max_total_exposure_pct / 100.
Dati del conto mancanti → «pausa» (fail-safe). Questo modulo DECIDE soltanto: il file di
pausa e l'arresto sicuro sono compito dei prompt 15.x.

Termini. Perdita giornaliera = (equity di ieri − equity di oggi) / equity di ieri, in %.
Drawdown = calo dal massimo storico del conto: (massimo − oggi) / massimo, in %.
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any

Pesi = dict[str, Any]   # {"core": {ticker: peso}, "sleeves": {id: {ticker: peso}}}
EPS = 1e-12


@dataclass
class EsitoRischio:
    """Risultato di apply_limits."""
    approved: Pesi
    decision: str                      # "ok", "ridotto", "solo_riduzioni", "pausa"
    reasons: list[tuple[str, str]] = field(default_factory=list)   # (codice, testo)
    metrics: dict[str, float | None] = field(default_factory=dict)


def _componenti(pesi: Pesi) -> list[tuple[tuple[str, ...], dict[str, float]]]:
    """Elenco (chiave del componente, dizionario dei pesi) per core e satelliti."""
    elenco = [(("core",), pesi.setdefault("core", {}))]
    for ident, d in pesi.setdefault("sleeves", {}).items():
        elenco.append((("sleeves", ident), d))
    return elenco


def _per_ticker(pesi: Pesi) -> dict[str, float]:
    totale: dict[str, float] = {}
    for _, d in _componenti(pesi):
        for t, w in d.items():
            totale[t] = totale.get(t, 0.0) + float(w)
    return totale


def _attuali_per_componente(requested: Pesi, holdings: dict[str, Any] | None) -> Pesi:
    """Pesi attuali nella stessa struttura di requested.

    Se holdings è già separato per componente si usa così; se è solo per ticker, il peso
    attuale di un ticker si ripartisce tra i componenti in proporzione a quanto richiedono.
    holdings mancante → tutto 0 (posizioni ignote: nessun aumento si può giustificare).
    """
    attuali: Pesi = {"core": {t: 0.0 for t in requested["core"]},
                     "sleeves": {i: {t: 0.0 for t in d} for i, d in requested["sleeves"].items()}}
    if not holdings:
        return attuali
    if "core" in holdings or "sleeves" in holdings:
        for chiave, d in _componenti(attuali):
            sorgente = holdings.get("core", {}) if chiave == ("core",) else \
                holdings.get("sleeves", {}).get(chiave[1], {})
            for t in d:
                d[t] = max(0.0, float(sorgente.get(t, 0.0) or 0.0))
        return attuali
    richiesti = _per_ticker(requested)
    for chiave, d in _componenti(attuali):
        origine = requested["core"] if chiave == ("core",) else requested["sleeves"][chiave[1]]
        for t in d:
            tot = richiesti.get(t, 0.0)
            attuale = max(0.0, float(holdings.get(t, 0.0) or 0.0))
            if tot > 0:
                d[t] = attuale * float(origine[t]) / tot
            elif chiave == ("core",):
                d[t] = attuale
    return attuali


def _numero_valido(x: Any) -> bool:
    try:
        return x is not None and math.isfinite(float(x)) and float(x) > 0
    except (TypeError, ValueError):
        return False


def apply_limits(requested: Pesi, holdings: dict[str, Any] | None, equity_state: dict[str, Any] | None,
                 cfg: dict[str, Any]) -> EsitoRischio:
    """Applica i limiti di rischio ai pesi richiesti. Vedi la docstring del modulo."""
    r = cfg["risk"]
    richiesti = copy.deepcopy(requested) if requested else {}
    richiesti.setdefault("core", {})
    richiesti.setdefault("sleeves", {})
    for _, d in _componenti(richiesti):
        for t, w in d.items():
            if w is None or not math.isfinite(float(w)) or float(w) < 0:
                raise ValueError(f"Peso richiesto non valido per {t}: {w!r} (atteso un numero >= 0).")
            d[t] = float(w)
    approvati = copy.deepcopy(richiesti)
    attuali = _attuali_per_componente(richiesti, holdings)
    motivi: list[tuple[str, str]] = []
    decisione = "ok"

    stato = equity_state or {}
    oggi, ieri, massimo = (stato.get("equity_oggi"), stato.get("equity_chiusura_precedente"),
                           stato.get("equity_massimo_storico_del_conto"))
    metriche: dict[str, float | None] = {"perdita_giornaliera_pct": None, "drawdown_pct": None}

    def congela(solo_satelliti: bool) -> bool:
        cambiato = False
        for chiave, d in _componenti(approvati):
            if solo_satelliti and chiave == ("core",):
                continue
            att = attuali["core"] if chiave == ("core",) else attuali["sleeves"][chiave[1]]
            for t in d:
                nuovo = min(d[t], att.get(t, 0.0))
                if nuovo < d[t] - EPS:
                    cambiato = True
                d[t] = nuovo
        return cambiato

    if not (_numero_valido(oggi) and _numero_valido(ieri) and _numero_valido(massimo)) or holdings is None:
        congela(solo_satelliti=False)
        motivi.append(("DATI_MANCANTI", "Dati del conto non disponibili: pausa di sicurezza, nessun aumento."))
        decisione = "pausa"
    else:
        oggi, ieri, massimo = float(oggi), float(ieri), max(float(massimo), float(oggi))
        perdita = max(0.0, (ieri - oggi) / ieri * 100)
        drawdown = max(0.0, (massimo - oggi) / massimo * 100)
        metriche = {"perdita_giornaliera_pct": perdita, "drawdown_pct": drawdown}
        # a) pausa
        if perdita > float(r["pause_daily_loss_pct"]) or drawdown > float(r["pause_drawdown_pct"]):
            congela(solo_satelliti=False)
            motivi.append(("PAUSA", f"Perdita giornaliera {perdita:.2f}% o drawdown {drawdown:.2f}% oltre le soglie "
                                    f"di pausa ({r['pause_daily_loss_pct']}% / {r['pause_drawdown_pct']}%): "
                                    "solo riduzioni e uscite."))
            decisione = "pausa"
        # b) nuove entrate dei satelliti bloccate
        elif perdita > float(r["soft_daily_loss_pct"]):
            congela(solo_satelliti=True)
            motivi.append(("SOLO_RIDUZIONI", f"Perdita giornaliera {perdita:.2f}% oltre {r['soft_daily_loss_pct']}%: "
                                             "nessuna nuova entrata o aumento dei satelliti; core invariato."))
            decisione = "solo_riduzioni"

    # c) tetto per ordine (solo sugli aumenti)
    tetto_ordine = float(r["max_order_pct"]) / 100
    tot_att, tot_app = _per_ticker(attuali), _per_ticker(approvati)
    for t, w in tot_app.items():
        aumento = w - tot_att.get(t, 0.0)
        if aumento > tetto_ordine + EPS:
            f = (tot_att.get(t, 0.0) + tetto_ordine) / w
            for _, d in _componenti(approvati):
                if t in d:
                    d[t] *= f
            motivi.append(("TETTO_ORDINE", f"{t}: ordine di {aumento:.1%} del conto oltre {tetto_ordine:.0%}; "
                                           "aumento ridotto al massimo consentito."))

    # d) tetto per ticker
    tetto_ticker = float(r["max_ticker_pct"]) / 100
    for t, w in _per_ticker(approvati).items():
        if w > tetto_ticker + EPS:
            f = tetto_ticker / w
            for _, d in _componenti(approvati):
                if t in d:
                    d[t] *= f
            motivi.append(("TETTO_TICKER", f"{t}: peso {w:.1%} oltre {tetto_ticker:.0%}; componenti ridotte in "
                                           "proporzione."))

    # e) tetto di esposizione
    tetto_esp = float(r["max_total_exposure_pct"]) / 100
    totale = sum(_per_ticker(approvati).values())
    if totale > tetto_esp + EPS:
        f = tetto_esp / totale
        for _, d in _componenti(approvati):
            for t in d:
                d[t] *= f
        motivi.append(("TETTO_ESPOSIZIONE", f"Esposizione {totale:.1%} oltre {tetto_esp:.0%}; tutto ridotto in "
                                            "proporzione."))

    if decisione == "ok" and motivi:
        decisione = "ridotto"
    _verifica_invarianti(richiesti, approvati, tetto_esp)
    return EsitoRischio(approved=approvati, decision=decisione, reasons=motivi, metrics=metriche)


def _verifica_invarianti(richiesti: Pesi, approvati: Pesi, tetto_esp: float) -> None:
    """Errore interno se il modulo avesse aumentato qualcosa: non deve mai succedere."""
    comp_r = dict(_componenti(richiesti))
    comp_a = dict(_componenti(approvati))
    if comp_r.keys() != comp_a.keys():
        raise AssertionError("Invariante violata: componenti diverse da quelle richieste.")
    for chiave, d in comp_a.items():
        if d.keys() != comp_r[chiave].keys():
            raise AssertionError(f"Invariante violata: ticker nuovi o mancanti in {chiave}.")
        for t, w in d.items():
            if w < -EPS or w > comp_r[chiave][t] + 1e-9:
                raise AssertionError(f"Invariante violata per {t} in {chiave}: approvato {w}, "
                                     f"richiesto {comp_r[chiave][t]}.")
    if sum(_per_ticker(approvati).values()) > tetto_esp + 1e-9:
        raise AssertionError("Invariante violata: esposizione totale oltre il tetto.")
