"""Controllo qualità dei dati grezzi (prompt 5.2). Non scrive dati puliti.

Uso:  python scripts/check_data_quality.py
Salva reports/data_quality.json e reports/data_quality.md.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.cleaning import clean_history, read_raw  # noqa: E402
from tsystem.data.validation import count_levels, validate_history  # noqa: E402

SPIEGAZIONI = {
    "salto_calendario": "Mancano barre per più giorni di fila: può essere una festività lunga o un buco nei dati.",
    "variazione_forte": "Il prezzo si è mosso molto in un giorno: verifica su una fonte pubblica se è un evento reale.",
    "volume_zero": "Molti giorni senza scambi: il titolo è poco liquido oppure i volumi mancano.",
    "storico_corto": "Troppe poche barre per studi affidabili.",
    "dati_vecchi": "L'ultima barra non è recente: il download potrebbe essere fallito o il titolo sospeso.",
}


def main() -> int:
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"ERRORE di configurazione: {exc}")
        return 1
    cartella = RADICE / "data" / "raw"
    files = sorted(p for p in cartella.glob("*.csv"))
    if not files:
        print("Nessun file in data/raw: esegui prima scripts/download_data.py")
        return 1

    risultati: dict[str, dict] = {}
    for f in files:
        ticker = f.stem
        df, registro = clean_history(read_raw(f), ticker)
        segnalazioni = validate_history(df, ticker, cfg)
        risultati[ticker] = {
            "righe": len(df),
            "prima": df.index[0].date().isoformat() if len(df) else "-",
            "ultima": df.index[-1].date().isoformat() if len(df) else "-",
            "interventi": registro,
            "conteggi": count_levels(segnalazioni),
            "segnalazioni": [s.to_dict() for s in segnalazioni],
        }

    cartella_rep = RADICE / "reports"
    cartella_rep.mkdir(exist_ok=True)
    (cartella_rep / "data_quality.json").write_text(json.dumps(risultati, indent=2, ensure_ascii=False), encoding="utf-8")

    righe_md = [f"# Controllo qualità dei dati", "", f"Creato il {datetime.now():%Y-%m-%d %H:%M}.", "",
                "Livelli: **BLOCCO** = il ticker non si usa; **AVVISO** = da guardare; **INFO** = informazione.", ""]
    for ticker, r in risultati.items():
        c = r["conteggi"]
        righe_md += [f"## {ticker}", "", f"{r['righe']} barre, dal {r['prima']} al {r['ultima']}. "
                     f"Blocchi: {c['BLOCCO']} · Avvisi: {c['AVVISO']} · Info: {c['INFO']}.", ""]
        righe_md.append("Interventi di pulizia: " + ("; ".join(r["interventi"]) if r["interventi"] else "nessuno") + ".")
        righe_md.append("")
        for s in r["segnalazioni"]:
            spiegazione = SPIEGAZIONI.get(s["codice"], "")
            righe_md.append(f"- **{s['livello']}** · {s['dettaglio']} {spiegazione}".rstrip())
        righe_md.append("")
    (cartella_rep / "data_quality.md").write_text("\n".join(righe_md), encoding="utf-8")

    print(f"{'TICKER':<7}{'RIGHE':>7}  {'PRIMA':<11}{'ULTIMA':<11}{'INFO':>5}{'AVVISI':>7}{'BLOCCHI':>8}")
    for ticker, r in risultati.items():
        c = r["conteggi"]
        print(f"{ticker:<7}{r['righe']:>7}  {r['prima']:<11}{r['ultima']:<11}{c['INFO']:>5}{c['AVVISO']:>7}{c['BLOCCO']:>8}")
    print("Rapporto completo: reports/data_quality.md")
    return 1 if any(r["conteggi"]["BLOCCO"] for r in risultati.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
