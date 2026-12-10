"""Controllo della PRESENZA delle chiavi nel file .env (prompt 4.3).

Non mostra mai i valori, né la loro lunghezza, né parti di essi.
Esegui con l'ambiente attivo:  python scripts/check_env.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

SEGNAPOSTO = "INSERISCI_QUI"
CHIAVI = ["BROKER_API_KEY", "BROKER_API_SECRET", "BROKER_PAPER", "ALERT_BOT_TOKEN", "ALERT_CHAT_ID"]


def stato_chiave(valori: dict[str, str | None], chiave: str) -> str:
    """Restituisce «presente», «mancante» o «da compilare», senza esporre il valore."""
    valore = valori.get(chiave)
    if valore is None or str(valore).strip() == "":
        return "mancante"
    if str(valore).strip() == SEGNAPOSTO:
        return "da compilare"
    return "presente"


def controlla_git(radice: Path) -> str:
    """Verifica con «git check-ignore» che .env sia ignorato, se git è disponibile."""
    if shutil.which("git") is None:
        return "git non disponibile: controllo saltato"
    if not (radice / ".git").exists():
        return "nessun repository git nella cartella: controllo saltato"
    esito = subprocess.run(
        ["git", "check-ignore", "-q", ".env"], cwd=radice, capture_output=True, check=False
    )
    return ".env è ignorato da git: OK" if esito.returncode == 0 else "ATTENZIONE: .env NON è ignorato da git"


def main(radice: Path | None = None) -> int:
    """Esegue i controlli e restituisce il codice di uscita (0 = tutto a posto)."""
    radice = radice or Path(__file__).resolve().parent.parent
    percorso = radice / ".env"
    if not percorso.exists():
        print(
            "Il file .env non esiste. Crealo copiando .env.example in .env "
            "(da Esplora file o Finder) e inserisci i valori a mano."
        )
        return 2

    valori = dotenv_values(percorso)
    for chiave in CHIAVI:
        print(f"{chiave}: {stato_chiave(valori, chiave)}")

    codice = 0
    paper = str(valori.get("BROKER_PAPER") or "").strip().lower()
    if paper != "true":
        print("ERRORE: BROKER_PAPER deve essere «true». Il sistema funziona solo in paper trading.")
        codice = 1

    print(controlla_git(radice))
    return codice


if __name__ == "__main__":
    sys.exit(main())
