"""File di stato del sistema operativo (prompt 14.2).

Il file ``state/state.json`` ricorda ciò che il sistema CREDE di possedere: posizioni per
componente, stop, ordini in coda, flag «stop attivato» ed equity massima. È un file di testo
leggibile con il Blocco note.

Regole:
- scrittura ATOMICA: si scrive su un file temporaneo nella stessa cartella e poi lo si rinomina;
  un'interruzione a metà lascia intatto il file precedente;
- prima di sostituirlo, il file precedente viene copiato in ``state.json.bak``;
- file assente = conto vuoto; file corrotto = errore chiaro e NESSUN ripristino automatico:
  si guarda e si decide a mano (anche la copia .bak si ripristina solo a mano).

Termini:
- componente: «core» oppure l'identificativo di un satellite;
- in_ingresso: ordine d'entrata accodato, esecuzione non ancora confermata;
- aperta: esecuzione confermata con il prezzo reale;
- in_uscita: ordine d'uscita accodato.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

SCHEMA_VERSIONE = 1
STATI_POSIZIONE: tuple[str, ...] = ("in_ingresso", "aperta", "in_uscita")
# Stati di un ordine nel registro interno. «da_inviare» = scritto prima dell'invio (write-ahead);
# «da_ripetere» = invio non riuscito per rete e ordine non trovato presso il broker.
STATI_ORDINE_INTERNI: tuple[str, ...] = (
    "da_inviare", "da_ripetere", "nuovo", "accettato", "parzialmente_eseguito", "eseguito",
    "annullato", "rifiutato", "scaduto",
)
# Ordini ancora «in volo»: inviati o da inviare, non ancora in uno stato finale.
STATI_IN_CODA: frozenset[str] = frozenset({"da_inviare", "da_ripetere", "nuovo", "accettato",
                                           "parzialmente_eseguito"})


class StateError(ValueError):
    """File di stato illeggibile o incoerente: si decide a mano, mai in automatico."""


def empty_state() -> dict[str, Any]:
    """Stato di un conto vuoto."""
    return {
        "schema_version": SCHEMA_VERSIONE,
        "last_evening_run": None,     # data (AAAA-MM-GG) dell'ultimo ciclo serale completato
        "last_morning_check": None,   # data dell'ultimo controllo mattutino completato
        "positions": [],
        "stop_triggered": [],         # [{"component", "ticker"}]: nessun rientro finché il target non torna a 0
        "max_equity": None,           # equity massima raggiunta dal conto
        "pending_orders": [],         # registro degli ordini (write-ahead)
        "counters": {},               # contatori dei prompt 15.x (blocchi consecutivi, errori)
    }


def _migrate(stato: dict[str, Any]) -> dict[str, Any]:
    """Migrazione banale: un file senza versione (0) riceve i campi mancanti con i valori vuoti."""
    versione = stato.get("schema_version", 0)
    if versione == SCHEMA_VERSIONE:
        return stato
    if versione == 0:
        nuovo = empty_state()
        nuovo.update({k: v for k, v in stato.items() if k != "schema_version"})
        nuovo["schema_version"] = SCHEMA_VERSIONE
        return nuovo
    raise StateError(f"Versione del file di stato non riconosciuta: {versione!r} (attesa {SCHEMA_VERSIONE}).")


def _intero_non_negativo(valore: Any) -> bool:
    return isinstance(valore, int) and not isinstance(valore, bool) and valore >= 0


def validate_state(stato: Any) -> dict[str, Any]:
    """Controlla struttura e coerenza. Solleva StateError con un messaggio in italiano."""
    if not isinstance(stato, dict):
        raise StateError("Il file di stato deve contenere un oggetto JSON (coppie chiave: valore).")
    for chiave, tipo in (("positions", list), ("stop_triggered", list), ("pending_orders", list),
                         ("counters", dict)):
        if not isinstance(stato.get(chiave), tipo):
            raise StateError(f"Campo «{chiave}» mancante o del tipo sbagliato nel file di stato.")
    if stato.get("schema_version") != SCHEMA_VERSIONE:
        raise StateError("Versione del file di stato errata.")
    viste: set[tuple[str, str]] = set()
    for i, p in enumerate(stato["positions"]):
        if not isinstance(p, dict):
            raise StateError(f"Posizione n. {i + 1} non valida.")
        for campo in ("component", "ticker", "shares", "status"):
            if campo not in p:
                raise StateError(f"Posizione n. {i + 1}: manca il campo «{campo}».")
        chiave = (str(p["component"]), str(p["ticker"]))
        if chiave in viste:
            raise StateError(f"Posizione doppia per {chiave[0]}/{chiave[1]}.")
        viste.add(chiave)
        if not _intero_non_negativo(p["shares"]) or p["shares"] == 0:
            raise StateError(f"Posizione {chiave[0]}/{chiave[1]}: le azioni devono essere un intero positivo.")
        if p["status"] not in STATI_POSIZIONE:
            raise StateError(f"Posizione {chiave[0]}/{chiave[1]}: stato «{p['status']}» non valido.")
        for campo in ("entry_price", "stop_pct", "stop_price"):
            v = p.get(campo)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0):
                raise StateError(f"Posizione {chiave[0]}/{chiave[1]}: «{campo}» deve essere positivo o nullo.")
    ids: set[str] = set()
    for i, o in enumerate(stato["pending_orders"]):
        if not isinstance(o, dict) or "client_order_id" not in o or "status" not in o:
            raise StateError(f"Ordine n. {i + 1} del registro non valido (servono client_order_id e status).")
        if o["client_order_id"] in ids:
            raise StateError(f"Ordine doppio nel registro: {o['client_order_id']}.")
        ids.add(o["client_order_id"])
        if o["status"] not in STATI_ORDINE_INTERNI:
            raise StateError(f"Ordine {o['client_order_id']}: stato «{o['status']}» non valido.")
        if "qty" in o and (not _intero_non_negativo(o["qty"]) or o["qty"] == 0):
            raise StateError(f"Ordine {o['client_order_id']}: quantità non valida.")
    flag: set[tuple[str, str]] = set()
    for f in stato["stop_triggered"]:
        if not isinstance(f, dict) or "component" not in f or "ticker" not in f:
            raise StateError("Voce di «stop_triggered» non valida (servono component e ticker).")
        k = (str(f["component"]), str(f["ticker"]))
        if k in flag:
            raise StateError(f"Flag «stop attivato» doppio per {k[0]}/{k[1]}.")
        flag.add(k)
    me = stato.get("max_equity")
    if me is not None and (isinstance(me, bool) or not isinstance(me, (int, float)) or me <= 0):
        raise StateError("«max_equity» deve essere un numero positivo o nullo.")
    return stato


def load_state(percorso: Path) -> dict[str, Any]:
    """Legge il file di stato. Assente → conto vuoto; corrotto → StateError (nessun ripristino)."""
    percorso = Path(percorso)
    if not percorso.exists():
        return empty_state()
    try:
        grezzo = json.loads(percorso.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StateError(f"Il file di stato {percorso.name} è corrotto ({exc}). Nessun ripristino automatico: "
                         f"aprilo, confrontalo con {percorso.name}.bak e con il broker, e decidi a mano.") from exc
    if not isinstance(grezzo, dict):
        raise StateError(f"Il file di stato {percorso.name} non contiene un oggetto JSON.")
    return validate_state(_migrate(grezzo))


def save_state(stato: dict[str, Any], percorso: Path) -> None:
    """Scrive lo stato in modo atomico, dopo averlo validato, con copia del precedente in .bak."""
    percorso = Path(percorso)
    validate_state(stato)
    percorso.parent.mkdir(parents=True, exist_ok=True)
    testo = json.dumps(stato, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    descrittore, temporaneo = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=percorso.parent)
    try:
        with os.fdopen(descrittore, "w", encoding="utf-8") as f:
            f.write(testo + "\n")
            f.flush()
            os.fsync(f.fileno())
        if percorso.exists():
            shutil.copy2(percorso, percorso.with_name(percorso.name + ".bak"))
        os.replace(temporaneo, percorso)
    except BaseException:
        if os.path.exists(temporaneo):
            os.remove(temporaneo)
        raise


def find_position(stato: dict[str, Any], componente: str, ticker: str) -> dict[str, Any] | None:
    """Restituisce la posizione di quel componente e ticker, se esiste."""
    for p in stato["positions"]:
        if p["component"] == componente and p["ticker"] == ticker:
            return p
    return None


def find_order(stato: dict[str, Any], client_order_id: str) -> dict[str, Any] | None:
    """Restituisce la voce del registro ordini con quell'identificativo, se esiste."""
    for o in stato["pending_orders"]:
        if o["client_order_id"] == client_order_id:
            return o
    return None


def stop_is_triggered(stato: dict[str, Any], componente: str, ticker: str) -> bool:
    """Vero se uno stop è scattato per quel componente e ticker e il target non è ancora tornato a 0."""
    return any(f["component"] == componente and f["ticker"] == ticker for f in stato["stop_triggered"])


def copy_state(stato: dict[str, Any]) -> dict[str, Any]:
    """Copia profonda (per lavorare su una copia senza toccare l'originale)."""
    return copy.deepcopy(stato)
