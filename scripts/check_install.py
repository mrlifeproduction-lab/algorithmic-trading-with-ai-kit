"""Prova di importazione delle librerie del progetto (prompt 4.2).

Esegui con l'ambiente attivo:  python scripts/check_install.py
Per ogni libreria stampa «OK nome versione» oppure «ERRORE nome motivo».
"""
from __future__ import annotations

import importlib
import sys
from importlib import metadata

# nome nel requirements.txt -> nome del modulo da importare
LIBRERIE: dict[str, str] = {
    "pandas": "pandas",
    "numpy": "numpy",
    "pyyaml": "yaml",
    "python-dotenv": "dotenv",
    "yfinance": "yfinance",
    "matplotlib": "matplotlib",
    "requests": "requests",
    "pytest": "pytest",
}


def main() -> int:
    """Prova a importare ogni libreria e restituisce il numero di errori."""
    errori = 0
    for nome, modulo in LIBRERIE.items():
        try:
            mod = importlib.import_module(modulo)
            versione = getattr(mod, "__version__", None) or metadata.version(nome)
            print(f"OK {nome} {versione}")
        except Exception as exc:  # qualunque errore di importazione va riportato
            errori += 1
            print(f"ERRORE {nome} {type(exc).__name__}: {exc}")
    print(f"Python {sys.version.split()[0]}")
    return errori


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
