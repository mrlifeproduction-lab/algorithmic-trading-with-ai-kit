"""Carica e valida la configurazione, poi stampa e salva l'impronta (prompt 4.4).

Esegui con l'ambiente attivo:  python scripts/show_fingerprint.py
Salva l'impronta in reports/fingerprint.txt.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import ConfigError, fingerprint, load_config, validate_config  # noqa: E402


def main() -> int:
    """Restituisce 0 se la configurazione è valida, 1 altrimenti."""
    try:
        config = load_config(RADICE)
        avvisi = validate_config(config)
    except ConfigError as exc:
        print(f"ERRORE di configurazione: {exc}")
        return 1
    for avviso in avvisi:
        print(avviso)
    impronta = fingerprint(config, RADICE)
    cartella = RADICE / "reports"
    cartella.mkdir(exist_ok=True)
    (cartella / "fingerprint.txt").write_text(
        f"{impronta}  {datetime.now().isoformat(timespec='seconds')}\n", encoding="utf-8"
    )
    print("Configurazione valida.")
    print(f"Impronta: {impronta}  (salvata in reports/fingerprint.txt)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
