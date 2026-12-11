"""Controllo di connessione al conto PAPER (prompt 14.1). Sola lettura: non invia ordini.

Uso:  python scripts/check_broker.py

Prima esegue il controllo di presenza delle chiavi (scripts/check_env.py), poi si collega al
conto paper e stampa SOLO: esito della connessione, equity e liquidità del conto paper, numero di
posizioni, stato dell'orologio di borsa. Non stampa mai chiavi né parti di esse.

Codici di uscita: 0 collegato; 1 configurazione non valida; 2 chiavi assenti o .env non valido;
3 chiavi rifiutate dal broker; 4 rete o servizio non disponibili; 5 altro errore del broker.
"""
from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import (  # noqa: E402
    Broker,
    BrokerAuthError,
    BrokerError,
    BrokerUnavailable,
)


def _controllo_chiavi(radice: Path) -> int:
    """Esegue scripts/check_env.py (solo presenza delle chiavi, mai i valori)."""
    percorso = Path(__file__).resolve().parent / "check_env.py"
    spec = importlib.util.spec_from_file_location("check_env", percorso)
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return int(modulo.main(radice))


def main(radice: Path = RADICE,
         fabbrica: Callable[[dict[str, Any], Path], Broker] | None = None) -> int:
    """Esegue il controllo. ``fabbrica`` serve ai test per usare un broker simulato."""
    print("1) Presenza delle chiavi (check_env)")
    if _controllo_chiavi(radice) != 0:
        print("Connessione non provata: sistema prima il file .env (guida nel Capitolo 19).")
        return 2
    try:
        cfg = load_config(radice)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"ERRORE di configurazione: {exc}")
        return 1
    print("2) Connessione al conto paper")
    try:
        broker = (fabbrica or AlpacaPaperBroker.from_environment)(cfg, radice)
        conto = broker.get_account()
        posizioni = broker.get_positions()
        orologio = broker.get_clock()
    except BrokerAuthError as exc:
        print(f"ERRORE: chiavi rifiutate o mancanti. {exc}")
        return 3
    except BrokerUnavailable as exc:
        print(f"ERRORE: broker non raggiungibile. {exc}")
        return 4
    except BrokerError as exc:
        print(f"ERRORE del broker: {exc}")
        return 5
    print("Connessione: OK (conto paper)")
    print(f"Equity del conto paper: {conto.equity:,.2f}")
    print(f"Liquidità del conto paper: {conto.cash:,.2f}")
    print(f"Posizioni aperte: {len(posizioni)}")
    stato = "APERTO" if orologio.is_open else "CHIUSO"
    print(f"Mercato: {stato} · prossima apertura {orologio.next_open.isoformat()} · "
          f"prossima chiusura {orologio.next_close.isoformat()}")
    print("Nessun ordine inviato.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
