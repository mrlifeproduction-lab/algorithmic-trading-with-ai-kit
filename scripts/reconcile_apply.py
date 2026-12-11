"""Riallineamento ESPLICITO dello stato al broker (prompt 14.3). Unico modo per farlo.

Uso:
  python scripts/reconcile_apply.py --dry-run   # mostra cosa farebbe, non cambia nulla
  python scripts/reconcile_apply.py             # chiede la frase di conferma

Passi: riconciliazione → elenco delle differenze e delle correzioni NON ambigue → frase di
conferma «ALLINEA LO STATO AL BROKER» → copia del file di stato in state/backups/ con data e ora →
applicazione delle sole correzioni descritte → riga nel log (logs/reconcile_apply.log) e in
docs/change_log.md. Non invia, non annulla e non modifica mai ordini presso il broker.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "scripts"))

from reconcile import print_report  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution.alpaca_adapter import AlpacaPaperBroker  # noqa: E402
from tsystem.execution.broker_base import Broker, BrokerAuthError, BrokerError  # noqa: E402
from tsystem.execution.reconcile import apply_alignment, plan_alignment, reconcile  # noqa: E402
from tsystem.execution.state import StateError, load_state, save_state  # noqa: E402

FRASE = "ALLINEA LO STATO AL BROKER"


def _descrivi(a: dict[str, Any]) -> str:
    if a["tipo"] == "posizione":
        return f"posizione {a['component']}/{a['ticker']}: azioni {a['da']} → {a['a']}"
    return f"ordine {a['client_order_id']}: stato «{a['da']}» → «{a['a']}»"


def main(argv: list[str] | None = None, radice: Path = RADICE,
         fabbrica: Callable[[dict[str, Any], Path], Broker] | None = None,
         chiedi: Callable[[str], str] = input, oggi: date | None = None) -> int:
    parser = argparse.ArgumentParser(description="Riallinea lo stato al broker, con conferma.")
    parser.add_argument("--dry-run", action="store_true", help="mostra cosa farebbe senza cambiare nulla")
    args = parser.parse_args(argv)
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
        print(f"Stato non leggibile: {exc}\nIl riallineamento non ripara un file corrotto: va deciso a mano.")
        return 2
    try:
        broker = (fabbrica or AlpacaPaperBroker.from_environment)(cfg, radice)
        rapporto = reconcile(stato, broker, cfg, oggi or date.today())
    except BrokerAuthError as exc:
        print(f"ERRORE DI AUTENTICAZIONE del broker: {exc}")
        return 3
    except BrokerError as exc:
        print(f"Broker non utilizzabile: {exc}")
        return 2
    print_report(rapporto)
    azioni, a_mano = plan_alignment(rapporto, stato)
    print("\nCorrezioni che verrebbero applicate allo STATO (il broker non viene toccato):")
    for a in azioni or []:
        print(f"  - {_descrivi(a)}")
    if not azioni:
        print("  (nessuna)")
    if a_mano:
        print("Da decidere a mano:")
        for riga in a_mano:
            print(f"  - {riga}")
    if not azioni:
        return 0
    if args.dry_run:
        print("\n--dry-run: nessuna modifica eseguita.")
        return 0
    risposta = chiedi(f"\nPer applicare digita esattamente: {FRASE}\n> ")
    if risposta.strip() != FRASE:
        print("Frase non corrispondente: nessuna modifica.")
        return 1
    istante = datetime.now(timezone.utc)
    copie = percorso.parent / "backups"
    copie.mkdir(parents=True, exist_ok=True)
    if percorso.exists():
        copia = copie / f"{percorso.stem}_{istante:%Y%m%d_%H%M%S}.json"
        shutil.copy2(percorso, copia)
        print(f"Copia di sicurezza: {copia.relative_to(radice)}")
    save_state(apply_alignment(stato, azioni), percorso)
    descrizione = "; ".join(_descrivi(a) for a in azioni)
    log = radice / "logs" / "reconcile_apply.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(f"{istante.isoformat()} riallineamento stato→broker: {descrizione}\n")
    registro = radice / "docs" / "change_log.md"
    registro.parent.mkdir(parents=True, exist_ok=True)
    with registro.open("a", encoding="utf-8") as f:
        f.write(f"| {istante:%Y-%m-%d} | Riallineamento dello stato al broker: {descrizione} | Differenze della "
                f"riconciliazione confermate a mano con la frase «{FRASE}» | scripts/reconcile.py |\n")
    print("Stato riallineato. Riesegui scripts/reconcile.py per verificare.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
