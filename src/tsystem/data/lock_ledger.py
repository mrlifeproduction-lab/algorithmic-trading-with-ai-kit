"""Access ledger of the lock window (prompt 12.1).

The lock window (data from windows.lock_start onward) is the FINAL EXAM. Rules:
1) every read has a purpose and a success criterion written BEFORE (in a file);
2) one read per decision (a strategy, the core, the account…);
3) after the read the criterion does not change; if it fails, the decision is not «repaired»:
   a new hypothesis with a new identifier is needed;
4) every read is one more «peek» and is always counted.

The ledger (lock.ledger_path, default state/lock_ledger.json) is APPEND ONLY: one JSON line
per event, never rewritten. Events: «request» (token granted), «ticker_read», «outcome»,
«refusal». The token is single-use: it is consumed by complete_read.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tsystem.config.config import ROOT


class LockLedgerError(RuntimeError):
    """Request to read the lock window refused, with the reason."""


def _path(cfg: dict[str, Any], root: Path | None) -> Path:
    rel = ((cfg["settings"].get("lock") or {}).get("ledger_path")) or "state/lock_ledger.json"
    return (root or ROOT) / rel


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _events(cfg: dict[str, Any], root: Path | None = None) -> list[dict[str, Any]]:
    p = _path(cfg, root)
    if not p.exists():
        return []
    lines = [r for r in p.read_text(encoding="utf-8").splitlines() if r.strip()]
    try:
        return [json.loads(r) for r in lines]
    except json.JSONDecodeError as exc:
        raise LockLedgerError(f"Access ledger unreadable ({p.name}): do not edit it by hand.") from exc


def _append(cfg: dict[str, Any], root: Path | None, event: dict[str, Any]) -> dict[str, Any]:
    """Appends an event at the end of the ledger (append only, never rewritten)."""
    p = _path(cfg, root)
    p.parent.mkdir(parents=True, exist_ok=True)
    event = {"n": len(_events(cfg, root)) + 1,
             "date_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), **event}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def _refuse(cfg: dict[str, Any], root: Path | None, decision_id: str, reason: str, **extra: Any) -> None:
    _append(cfg, root, {"type": "refusal", "decision_id": decision_id, "reason": reason, **extra})
    raise LockLedgerError(reason)


def request_read(cfg: dict[str, Any], decision_id: str, params_fingerprint: str, purpose: str,
                 criterion_text: str, criterion_file: str | Path, root: Path | None = None) -> str:
    """Records a read request and returns a single-use token.

    Refuses (recording the refusal) if: the backtester acceptance is not valid; the purpose or
    the criterion is missing; the criterion file does not exist; the decision has already been read
    (with different parameters the window for that decision is «burned»).
    """
    base = root or ROOT
    if (cfg["settings"].get("lock") or {}).get("require_validated_backtester", True):
        from tsystem.backtest.acceptance import BacktesterNotValidated, require_validated_backtester
        try:
            require_validated_backtester(base)
        except BacktesterNotValidated as exc:
            _refuse(cfg, root, decision_id, str(exc))
    if not decision_id or not str(decision_id).strip():
        _refuse(cfg, root, str(decision_id), "A decision identifier is required.")
    if not purpose or not purpose.strip():
        _refuse(cfg, root, decision_id, "The purpose of the read is empty: it must be written first.")
    if not criterion_text or not criterion_text.strip():
        _refuse(cfg, root, decision_id, "The success criterion is empty: it must be written before the read.")
    crit_file = Path(criterion_file)
    if not crit_file.is_absolute():
        crit_file = base / crit_file
    if not crit_file.exists():
        _refuse(cfg, root, decision_id, f"The criterion file does not exist: {criterion_file}.")
    previous = [e for e in _events(cfg, root) if e["type"] == "request" and e["decision_id"] == decision_id]
    if previous:
        if any(e["params_fingerprint"] != params_fingerprint for e in previous):
            _refuse(cfg, root, decision_id,
                    f"The lock window for «{decision_id}» is BURNED: it was already read with different parameters. "
                    "A new hypothesis with a new identifier is needed.", burned=True)
        _refuse(cfg, root, decision_id,
                f"The decision «{decision_id}» has already been read: the lock window is read only once.")
    token = secrets.token_hex(16)
    _append(cfg, root, {"type": "request", "decision_id": decision_id,
                        "params_fingerprint": params_fingerprint, "purpose": purpose,
                        "criterion": criterion_text, "criterion_file": str(criterion_file),
                        "criterion_sha256": _sha(crit_file.read_bytes()), "token_sha256": _sha(token.encode())})
    return token


def _request_of_token(cfg: dict[str, Any], root: Path | None, token: str | None) -> dict[str, Any]:
    if not token:
        raise LockLedgerError("A token (request_read) is required to read the lock window.")
    digest = _sha(token.encode())
    events = _events(cfg, root)
    requests = [e for e in events if e["type"] == "request" and e["token_sha256"] == digest]
    if not requests:
        raise LockLedgerError("Unknown token: ask for one with request_read.")
    if any(e["type"] == "outcome" and e["token_sha256"] == digest for e in events):
        raise LockLedgerError("Token already used: it is single-use.")
    request = requests[0]
    crit_file = Path(request["criterion_file"])
    if not crit_file.is_absolute():
        crit_file = (root or ROOT) / crit_file
    if not crit_file.exists() or _sha(crit_file.read_bytes()) != request["criterion_sha256"]:
        raise LockLedgerError("The criterion file was modified (or removed) after the request: read refused.")
    return request


def authorize_ticker(cfg: dict[str, Any], token: str | None, ticker: str, root: Path | None = None) -> None:
    """Authorizes the read of ONE ticker with the token (only once per ticker) and records it."""
    request = _request_of_token(cfg, root, token)
    digest = request["token_sha256"]
    already = [e for e in _events(cfg, root)
               if e["type"] == "ticker_read" and e["token_sha256"] == digest and e["ticker"] == ticker]
    if already:
        raise LockLedgerError(f"{ticker} has already been read with this token: each ticker is read once.")
    _append(cfg, root, {"type": "ticker_read", "decision_id": request["decision_id"],
                        "token_sha256": digest, "ticker": ticker})


def complete_read(cfg: dict[str, Any], token: str, outcome_text: str, root: Path | None = None) -> None:
    """Records the outcome of the read and consumes the token."""
    if not outcome_text or not outcome_text.strip():
        raise LockLedgerError("The outcome of the read cannot be empty.")
    request = _request_of_token(cfg, root, token)
    _append(cfg, root, {"type": "outcome", "decision_id": request["decision_id"],
                        "token_sha256": request["token_sha256"], "outcome": outcome_text})


def lock_summary(cfg: dict[str, Any], root: Path | None = None) -> dict[str, Any]:
    """Number of reads («peeks»), decisions read, burned and refused attempts."""
    events = _events(cfg, root)
    requests = [e for e in events if e["type"] == "request"]
    outcomes = {e["token_sha256"]: e["outcome"] for e in events if e["type"] == "outcome"}
    return {
        "reads": len(requests),
        "decisions_read": [{"decision_id": r["decision_id"], "date_utc": r["date_utc"],
                            "outcome": outcomes.get(r["token_sha256"], "in progress")} for r in requests],
        "decisions_burned": sorted({e["decision_id"] for e in events if e["type"] == "refusal" and e.get("burned")}),
        "refused_attempts": sum(1 for e in events if e["type"] == "refusal"),
    }
