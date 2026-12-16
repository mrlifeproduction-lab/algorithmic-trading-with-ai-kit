"""State file of the operating system (prompt 14.2).

The file ``state/state.json`` remembers what the system BELIEVES it holds: positions per
component, stops, queued orders, «stop triggered» flags and maximum equity. It is a text file
readable with Notepad.

Rules:
- ATOMIC write: it is written to a temporary file in the same folder and then renamed;
  an interruption halfway leaves the previous file intact;
- before replacing it, the previous file is copied to ``state.json.bak``;
- missing file = empty account; corrupted file = clear error and NO automatic restore:
  look at it and decide by hand (the .bak copy too is restored only by hand).

Terms:
- component: «core» or the identifier of a sleeve;
- entering: entry order queued, fill not yet confirmed;
- open: fill confirmed with the real price;
- exiting: exit order queued.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
POSITION_STATES: tuple[str, ...] = ("entering", "open", "exiting")
# States of an order in the internal ledger. «to_send» = written before submission (write-ahead);
# «to_retry» = submission failed because of the network and order not found at the broker.
INTERNAL_ORDER_STATES: tuple[str, ...] = (
    "to_send", "to_retry", "new", "accepted", "partially_filled", "filled",
    "canceled", "rejected", "expired",
)
# Orders still «in flight»: sent or to be sent, not yet in a final state.
QUEUED_STATES: frozenset[str] = frozenset({"to_send", "to_retry", "new", "accepted",
                                           "partially_filled"})


class StateError(ValueError):
    """State file unreadable or inconsistent: decided by hand, never automatically."""


def empty_state() -> dict[str, Any]:
    """State of an empty account."""
    return {
        "schema_version": SCHEMA_VERSION,
        "last_evening_run": None,     # date (YYYY-MM-DD) of the last completed evening cycle
        "last_morning_check": None,   # date of the last completed morning check
        "positions": [],
        "stop_triggered": [],         # [{"component", "ticker"}]: no re-entry until the target returns to 0
        "max_equity": None,           # maximum equity reached by the account
        "pending_orders": [],         # order ledger (write-ahead)
        "counters": {},               # counters of prompts 15.x (consecutive blocks, errors)
        "suspended_components": [],   # components with no NEW entries (prompt 17.1): added automatically, never removed
        "ramp": {},                   # gradual entry (prompt 17.2): {component: {factor, start_date, sessions}}
    }                                 # automatically: only the manual command of prompt 17.3 may remove one


def _migrate(state: dict[str, Any]) -> dict[str, Any]:
    """Trivial migration: a file without version (0) receives the missing fields with empty values."""
    version = state.get("schema_version", 0)
    if version == SCHEMA_VERSION:
        return state
    if version == 0:
        new = empty_state()
        new.update({k: v for k, v in state.items() if k != "schema_version"})
        new["schema_version"] = SCHEMA_VERSION
        return new
    raise StateError(f"State file version not recognised: {version!r} (expected {SCHEMA_VERSION}).")


def _non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_state(state: Any) -> dict[str, Any]:
    """Checks structure and consistency. Raises StateError with a clear message."""
    if not isinstance(state, dict):
        raise StateError("The state file must contain a JSON object (key: value pairs).")
    for key, kind in (("positions", list), ("stop_triggered", list), ("pending_orders", list),
                      ("counters", dict)):
        if not isinstance(state.get(key), kind):
            raise StateError(f"Field «{key}» missing or of the wrong type in the state file.")
    if state.get("schema_version") != SCHEMA_VERSION:
        raise StateError("Wrong state file version.")
    suspended = state.get("suspended_components", [])
    if not isinstance(suspended, list) or not all(isinstance(x, str) and x for x in suspended):
        raise StateError("Field «suspended_components» must be a list of component names.")
    ramp = state.get("ramp", {})
    if not isinstance(ramp, dict):
        raise StateError("Field «ramp» must be an object {component: {factor, start_date, sessions}}.")
    for comp, r in ramp.items():
        ok = (isinstance(r, dict) and isinstance(r.get("factor"), (int, float)) and not isinstance(r.get("factor"), bool)
              and 0 < r["factor"] <= 1 and _non_negative_int(r.get("sessions")) and r["sessions"] > 0)
        if ok:
            try:
                pd_date = date.fromisoformat(str(r.get("start_date")))
                ok = pd_date is not None
            except ValueError:
                ok = False
        if not ok:
            raise StateError(f"Gradual entry of {comp!r} not valid (factor in (0, 1], sessions > 0 and start_date YYYY-MM-DD).")
    seen: set[tuple[str, str]] = set()
    for i, p in enumerate(state["positions"]):
        if not isinstance(p, dict):
            raise StateError(f"Position no. {i + 1} not valid.")
        for fld in ("component", "ticker", "shares", "status"):
            if fld not in p:
                raise StateError(f"Position no. {i + 1}: the field «{fld}» is missing.")
        key = (str(p["component"]), str(p["ticker"]))
        if key in seen:
            raise StateError(f"Duplicate position for {key[0]}/{key[1]}.")
        seen.add(key)
        if not _non_negative_int(p["shares"]) or p["shares"] == 0:
            raise StateError(f"Position {key[0]}/{key[1]}: the shares must be a positive integer.")
        if p["status"] not in POSITION_STATES:
            raise StateError(f"Position {key[0]}/{key[1]}: state «{p['status']}» not valid.")
        for fld in ("entry_price", "stop_pct", "stop_price"):
            v = p.get(fld)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0):
                raise StateError(f"Position {key[0]}/{key[1]}: «{fld}» must be positive or null.")
    ids: set[str] = set()
    for i, o in enumerate(state["pending_orders"]):
        if not isinstance(o, dict) or "client_order_id" not in o or "status" not in o:
            raise StateError(f"Order no. {i + 1} of the ledger not valid (client_order_id and status are needed).")
        if o["client_order_id"] in ids:
            raise StateError(f"Duplicate order in the ledger: {o['client_order_id']}.")
        ids.add(o["client_order_id"])
        if o["status"] not in INTERNAL_ORDER_STATES:
            raise StateError(f"Order {o['client_order_id']}: state «{o['status']}» not valid.")
        if "qty" in o and (not _non_negative_int(o["qty"]) or o["qty"] == 0):
            raise StateError(f"Order {o['client_order_id']}: quantity not valid.")
    flags: set[tuple[str, str]] = set()
    for f in state["stop_triggered"]:
        if not isinstance(f, dict) or "component" not in f or "ticker" not in f:
            raise StateError("Entry of «stop_triggered» not valid (component and ticker are needed).")
        k = (str(f["component"]), str(f["ticker"]))
        if k in flags:
            raise StateError(f"Duplicate «stop triggered» flag for {k[0]}/{k[1]}.")
        flags.add(k)
    me = state.get("max_equity")
    if me is not None and (isinstance(me, bool) or not isinstance(me, (int, float)) or me <= 0):
        raise StateError("«max_equity» must be a positive number or null.")
    return state


def suspended_components(state: dict[str, Any]) -> list[str]:
    """Components that may not open new positions (prompt 17.1). Missing field = none."""
    return list(state.get("suspended_components") or [])


def suspend_component(state: dict[str, Any], component: str) -> bool:
    """Adds a component to the suspended ones. It can only ADD (the action only reduces risk). Returns True if new."""
    current = suspended_components(state)
    if component in current:
        return False
    state["suspended_components"] = current + [component]
    return True


def set_ramp(state: dict[str, Any], component: str, factor: float, start_date: str, sessions: int) -> None:
    """Records the gradual entry of a component (prompt 17.2). The factor can only REDUCE the size (0 < factor <= 1).

    It is written once, by scripts/apply_rotation.py. The pipeline only READS it: the sessions already used are
    derived from the dates of the data, so nothing is written during the cycles (and a repeated run of the same
    day cannot consume two sessions).
    """
    if not 0 < float(factor) <= 1:
        raise StateError("The gradual-entry factor must be greater than 0 and at most 1: it can only reduce the size.")
    if int(sessions) <= 0:
        raise StateError("The gradual-entry sessions must be a positive integer.")
    date.fromisoformat(start_date)
    state.setdefault("ramp", {})[component] = {"factor": float(factor), "start_date": start_date, "sessions": int(sessions)}


def ramp_factor(entry: dict[str, Any] | None, index: Any, as_of: Any) -> float:
    """Size factor of a component on the decision date as_of: 1.0 when there is no ramp or it is over.

    The ramp applies to the first «sessions» decision dates AFTER start_date (and to the start day itself, to be
    safe). The sessions are counted on the dates of the data (index), so the result is a pure function of the
    state and the data: same inputs, same factor, however many times the cycle runs in a day.
    """
    if not entry:
        return 1.0
    start = str(entry["start_date"])
    used = sum(1 for d in index if start < str(d.date()) <= str(as_of.date()))
    return float(entry["factor"]) if used <= int(entry["sessions"]) else 1.0


def load_state(path: Path) -> dict[str, Any]:
    """Reads the state file. Missing → empty account; corrupted → StateError (no restore)."""
    path = Path(path)
    if not path.exists():
        return empty_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StateError(f"The state file {path.name} is corrupted ({exc}). No automatic restore: "
                         f"open it, compare it with {path.name}.bak and with the broker, and decide by hand.") from exc
    if not isinstance(raw, dict):
        raise StateError(f"The state file {path.name} does not contain a JSON object.")
    return validate_state(_migrate(raw))


def save_state(state: dict[str, Any], path: Path) -> None:
    """Writes the state atomically, after validating it, with a copy of the previous one in .bak."""
    path = Path(path)
    validate_state(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    descriptor, temporary = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as f:
            f.write(text + "\n")
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + ".bak"))
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise


def find_position(state: dict[str, Any], component: str, ticker: str) -> dict[str, Any] | None:
    """Returns the position of that component and ticker, if it exists."""
    for p in state["positions"]:
        if p["component"] == component and p["ticker"] == ticker:
            return p
    return None


def find_order(state: dict[str, Any], client_order_id: str) -> dict[str, Any] | None:
    """Returns the entry of the order ledger with that identifier, if it exists."""
    for o in state["pending_orders"]:
        if o["client_order_id"] == client_order_id:
            return o
    return None


def stop_is_triggered(state: dict[str, Any], component: str, ticker: str) -> bool:
    """True if a stop was triggered for that component and ticker and the target has not yet returned to 0."""
    return any(f["component"] == component and f["ticker"] == ticker for f in state["stop_triggered"])


def copy_state(state: dict[str, Any]) -> dict[str, Any]:
    """Deep copy (to work on a copy without touching the original)."""
    return copy.deepcopy(state)
