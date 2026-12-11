"""Riconciliazione tra file di stato e conto paper (prompt 14.3). Non modifica nulla.

Uso:  python scripts/reconcile.py

Stampa il rapporto spiegato. Codici di uscita: 0 «ok» o «avviso»; 2 «blocco»; 3 chiavi rifiutate
dal broker (l'errore di autenticazione non viene nascosto come «broker non leggibile»);
1 configurazione non valida.
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import Broker, BrokerAuthError, BrokerError  # noqa: E402
from tsystem.execution.reconcile import ReconcileReport, explain, reconcile  # noqa: E402
from tsystem.execution.state import StateError, load_state  # noqa: E402


def print_report(r: ReconcileReport) -> None:
    """Stampa il rapporto in forma leggibile."""
    print(f"RICONCILIAZIONE del {r.as_of} — esito: {r.outcome.upper()}")
    if r.positions:
        print("Posizioni (stato / broker):")
        for p in r.positions:
            print(f"  {p['ticker']}: {p['qty_state']} / {p['qty_broker']} → {p['outcome']}")
    if r.orders:
        print("Ordini:")
        for o in r.orders:
            print(f"  {o['client_order_id']}: {o['outcome']} (stato: {o['state_status']}, broker: {o['broker_status']})")
    if r.stops:
        print("Stop:")
        for s in r.stops:
            print(f"  {s['component']}/{s['ticker']}: {s['outcome']}")
    if r.account:
        a = r.account
        dd = "n.d." if a["drawdown_pct"] is None else f"{a['drawdown_pct']:.2f}%"
        print(f"Conto: equity {a['equity']:,.2f} · liquidità {a['cash']:,.2f} · drawdown dal massimo {dd}")
    print("Spiegazione:")
    for riga in explain(r):
        print(f"  - {riga}")


def main(radice: Path = RADICE, fabbrica: Callable[[dict[str, Any], Path], Broker] | None = None,
         oggi: date | None = None) -> int:
    try:
        cfg = load_config(radice)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"ERRORE di configurazione: {exc}")
        return 1
    percorso = radice / cfg["settings"]["execution"]["state_path"]
    try:
        stato = load_state(percorso)
    except StateError as exc:
        print(f"RICONCILIAZIONE — esito: BLOCCO\nStato non leggibile: {exc}")
        return 2
    try:
        broker = (fabbrica or AlpacaPaperBroker.from_environment)(cfg, radice)
        rapporto = reconcile(stato, broker, cfg, oggi or date.today())
    except BrokerAuthError as exc:
        print(f"ERRORE DI AUTENTICAZIONE del broker: {exc}")
        return 3
    except BrokerError as exc:  # per esempio l'adattatore si rifiuta di partire
        print(f"RICONCILIAZIONE — esito: BLOCCO\nBroker non utilizzabile: {exc}")
        return 2
    print_report(rapporto)
    return 2 if rapporto.outcome == "blocco" else 0


if __name__ == "__main__":
    sys.exit(main())
