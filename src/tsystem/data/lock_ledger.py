"""Registro degli accessi alla finestra bloccata (prompt 12.1).

La finestra bloccata (dati da windows.lock_start in poi) è la PROVA FINALE. Regole:
1) ogni lettura ha uno scopo e un criterio di successo scritti PRIMA (in un file);
2) una sola lettura per decisione (una strategia, il core, il conto…);
3) dopo la lettura il criterio non si cambia; se fallisce, la decisione non si «ripara»: serve
   una nuova ipotesi con un nuovo identificativo;
4) ogni lettura è un «colpo d'occhio» in più e viene sempre contata.

Il registro (lock.ledger_path, predefinito state/lock_ledger.json) ha SOLO AGGIUNTE: una riga JSON
per evento, mai riscritta. Eventi: «richiesta» (gettone concesso), «lettura_ticker», «esito»,
«rifiuto». Il gettone è monouso: si consuma con complete_read.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tsystem.config.config import RADICE


class LockLedgerError(RuntimeError):
    """Richiesta di lettura della finestra bloccata rifiutata, con il motivo in italiano."""


def _percorso(cfg: dict[str, Any], radice: Path | None) -> Path:
    rel = ((cfg["settings"].get("lock") or {}).get("ledger_path")) or "state/lock_ledger.json"
    return (radice or RADICE) / rel


def _sha(testo: bytes) -> str:
    return hashlib.sha256(testo).hexdigest()


def _eventi(cfg: dict[str, Any], radice: Path | None = None) -> list[dict[str, Any]]:
    p = _percorso(cfg, radice)
    if not p.exists():
        return []
    righe = [r for r in p.read_text(encoding="utf-8").splitlines() if r.strip()]
    try:
        return [json.loads(r) for r in righe]
    except json.JSONDecodeError as exc:
        raise LockLedgerError(f"Registro degli accessi illeggibile ({p.name}): non modificarlo a mano.") from exc


def _aggiungi(cfg: dict[str, Any], radice: Path | None, evento: dict[str, Any]) -> dict[str, Any]:
    """Aggiunge un evento in fondo al registro (solo aggiunte, mai riscritture)."""
    p = _percorso(cfg, radice)
    p.parent.mkdir(parents=True, exist_ok=True)
    evento = {"n": len(_eventi(cfg, radice)) + 1,
              "data_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), **evento}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(evento, ensure_ascii=False) + "\n")
    return evento


def _rifiuta(cfg: dict[str, Any], radice: Path | None, decision_id: str, motivo: str, **extra: Any) -> None:
    _aggiungi(cfg, radice, {"tipo": "rifiuto", "decision_id": decision_id, "motivo": motivo, **extra})
    raise LockLedgerError(motivo)


def request_read(cfg: dict[str, Any], decision_id: str, params_fingerprint: str, purpose: str,
                 criterion_text: str, criterion_file: str | Path, radice: Path | None = None) -> str:
    """Registra una richiesta di lettura e restituisce un gettone monouso.

    Rifiuta (registrando il rifiuto) se: il collaudo del backtester non è valido; manca lo scopo o
    il criterio; il file del criterio non esiste; la decisione è già stata letta (con parametri
    diversi la finestra per quella decisione è «bruciata»).
    """
    base = radice or RADICE
    if (cfg["settings"].get("lock") or {}).get("require_validated_backtester", True):
        from tsystem.backtest.collaudo import BacktesterNonCollaudato, require_validated_backtester
        try:
            require_validated_backtester(base)
        except BacktesterNonCollaudato as exc:
            _rifiuta(cfg, radice, decision_id, str(exc))
    if not decision_id or not str(decision_id).strip():
        _rifiuta(cfg, radice, str(decision_id), "Serve un identificativo della decisione.")
    if not purpose or not purpose.strip():
        _rifiuta(cfg, radice, decision_id, "Lo scopo della lettura è vuoto: va scritto prima.")
    if not criterion_text or not criterion_text.strip():
        _rifiuta(cfg, radice, decision_id, "Il criterio di successo è vuoto: va scritto prima della lettura.")
    file_criterio = Path(criterion_file)
    if not file_criterio.is_absolute():
        file_criterio = base / file_criterio
    if not file_criterio.exists():
        _rifiuta(cfg, radice, decision_id, f"Il file del criterio non esiste: {criterion_file}.")
    precedenti = [e for e in _eventi(cfg, radice) if e["tipo"] == "richiesta" and e["decision_id"] == decision_id]
    if precedenti:
        if any(e["impronta_parametri"] != params_fingerprint for e in precedenti):
            _rifiuta(cfg, radice, decision_id,
                     f"La finestra bloccata per «{decision_id}» è BRUCIATA: è già stata letta con parametri diversi. "
                     "Serve una nuova ipotesi con un nuovo identificativo.", bruciata=True)
        _rifiuta(cfg, radice, decision_id,
                 f"La decisione «{decision_id}» è già stata letta: la finestra bloccata si legge una sola volta.")
    gettone = secrets.token_hex(16)
    _aggiungi(cfg, radice, {"tipo": "richiesta", "decision_id": decision_id,
                            "impronta_parametri": params_fingerprint, "scopo": purpose,
                            "criterio": criterion_text, "file_criterio": str(criterion_file),
                            "sha256_criterio": _sha(file_criterio.read_bytes()), "gettone_sha256": _sha(gettone.encode())})
    return gettone


def _richiesta_del_gettone(cfg: dict[str, Any], radice: Path | None, token: str | None) -> dict[str, Any]:
    if not token:
        raise LockLedgerError("Serve un gettone (request_read) per leggere la finestra bloccata.")
    impronta = _sha(token.encode())
    eventi = _eventi(cfg, radice)
    richieste = [e for e in eventi if e["tipo"] == "richiesta" and e["gettone_sha256"] == impronta]
    if not richieste:
        raise LockLedgerError("Gettone sconosciuto: chiedilo con request_read.")
    if any(e["tipo"] == "esito" and e["gettone_sha256"] == impronta for e in eventi):
        raise LockLedgerError("Gettone già usato: è monouso.")
    richiesta = richieste[0]
    file_criterio = Path(richiesta["file_criterio"])
    if not file_criterio.is_absolute():
        file_criterio = (radice or RADICE) / file_criterio
    if not file_criterio.exists() or _sha(file_criterio.read_bytes()) != richiesta["sha256_criterio"]:
        raise LockLedgerError("Il file del criterio è stato modificato (o rimosso) dopo la richiesta: lettura rifiutata.")
    return richiesta


def authorize_ticker(cfg: dict[str, Any], token: str | None, ticker: str, radice: Path | None = None) -> None:
    """Autorizza la lettura di UN ticker con il gettone (una sola volta per ticker) e la registra."""
    richiesta = _richiesta_del_gettone(cfg, radice, token)
    impronta = richiesta["gettone_sha256"]
    gia = [e for e in _eventi(cfg, radice)
           if e["tipo"] == "lettura_ticker" and e["gettone_sha256"] == impronta and e["ticker"] == ticker]
    if gia:
        raise LockLedgerError(f"{ticker} è già stato letto con questo gettone: ogni ticker si legge una volta.")
    _aggiungi(cfg, radice, {"tipo": "lettura_ticker", "decision_id": richiesta["decision_id"],
                            "gettone_sha256": impronta, "ticker": ticker})


def complete_read(cfg: dict[str, Any], token: str, outcome_text: str, radice: Path | None = None) -> None:
    """Registra l'esito della lettura e consuma il gettone."""
    if not outcome_text or not outcome_text.strip():
        raise LockLedgerError("L'esito della lettura non può essere vuoto.")
    richiesta = _richiesta_del_gettone(cfg, radice, token)
    _aggiungi(cfg, radice, {"tipo": "esito", "decision_id": richiesta["decision_id"],
                            "gettone_sha256": richiesta["gettone_sha256"], "esito": outcome_text})


def lock_summary(cfg: dict[str, Any], radice: Path | None = None) -> dict[str, Any]:
    """Numero di letture («colpi d'occhio»), decisioni lette, bruciate e tentativi rifiutati."""
    eventi = _eventi(cfg, radice)
    richieste = [e for e in eventi if e["tipo"] == "richiesta"]
    esiti = {e["gettone_sha256"]: e["esito"] for e in eventi if e["tipo"] == "esito"}
    return {
        "letture": len(richieste),
        "decisioni_lette": [{"decision_id": r["decision_id"], "data_utc": r["data_utc"],
                             "esito": esiti.get(r["gettone_sha256"], "in corso")} for r in richieste],
        "decisioni_bruciate": sorted({e["decision_id"] for e in eventi if e["tipo"] == "rifiuto" and e.get("bruciata")}),
        "tentativi_rifiutati": sum(1 for e in eventi if e["tipo"] == "rifiuto"),
    }
