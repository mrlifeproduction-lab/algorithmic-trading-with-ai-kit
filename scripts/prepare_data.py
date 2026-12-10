"""Prepara la copia di ricerca dei dati (prompt 5.3).

Uso:  python scripts/prepare_data.py [--from-import] [--date-format %d/%m/%Y]
Per ogni ticker: pulizia → controllo qualità → se non ci sono BLOCCHI, salvataggio in data/processed.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.cleaning import clean_history, read_raw  # noqa: E402
from tsystem.data.providers import CsvProvider, DataError  # noqa: E402
from tsystem.data.store import save_processed  # noqa: E402
from tsystem.data.validation import count_levels, validate_history  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepara i dati di ricerca in data/processed")
    parser.add_argument("--from-import", action="store_true", help="usa i CSV di data/import invece di data/raw")
    parser.add_argument("--date-format", help="formato delle date nei CSV importati, se ambiguo (es. %%d/%%m/%%Y)")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"ERRORE di configurazione: {exc}")
        return 1

    cartella = RADICE / "data" / ("import" if args.from_import else "raw")
    files = sorted(p for p in cartella.glob("*.csv"))
    if not files:
        print(f"Nessun file CSV in {cartella.relative_to(RADICE)}.")
        return 1

    righe: list[dict] = []
    csv_provider = CsvProvider(cartella, args.date_format) if args.from_import else None
    for f in files:
        ticker = f.stem
        try:
            if csv_provider:
                grezzo = csv_provider.get_history(ticker)
                meta_origine = {"provider": "csv", **csv_provider.last_meta}
            else:
                grezzo = read_raw(f)
                file_meta = f.with_suffix(".meta.json")
                origine = json.loads(file_meta.read_text(encoding="utf-8")) if file_meta.exists() else {}
                meta_origine = {"provider": origine.get("provider", "sconosciuto"),
                                "raw_downloaded_at_utc": origine.get("downloaded_at_utc", "sconosciuto")}
        except (DataError, OSError, ValueError) as exc:
            righe.append({"ticker": ticker, "esito": f"SCARTATO: {exc}", "righe": 0, "prima": "-", "ultima": "-", "avvisi": 0})
            continue
        df, interventi = clean_history(grezzo, ticker)
        segnalazioni = validate_history(df, ticker, cfg)
        conteggi = count_levels(segnalazioni)
        base = {"ticker": ticker, "righe": len(df), "avvisi": conteggi["AVVISO"],
                "prima": df.index[0].date().isoformat() if len(df) else "-",
                "ultima": df.index[-1].date().isoformat() if len(df) else "-"}
        if conteggi["BLOCCO"]:
            motivi = "; ".join(s.dettaglio for s in segnalazioni if s.livello == "BLOCCO")
            righe.append({**base, "esito": f"SCARTATO: {motivi}"})
            continue
        save_processed(df, ticker, {**meta_origine, "cleaning_log": interventi}, radice=RADICE)
        righe.append({**base, "esito": "OK"})

    intestazione = f"{'TICKER':<7}{'RIGHE':>7}  {'PRIMA':<11}{'ULTIMA':<11}{'AVVISI':>7}  ESITO"
    testo = [intestazione] + [
        f"{r['ticker']:<7}{r['righe']:>7}  {r['prima']:<11}{r['ultima']:<11}{r['avvisi']:>7}  {r['esito']}" for r in righe
    ]
    print("\n".join(testo))
    (RADICE / "reports").mkdir(exist_ok=True)
    (RADICE / "reports" / "prepare_data.md").write_text(
        f"# Preparazione dei dati\n\nCreato il {datetime.now():%Y-%m-%d %H:%M}.\n\n```\n" + "\n".join(testo) + "\n```\n",
        encoding="utf-8",
    )
    return 1 if any(r["esito"] != "OK" for r in righe) else 0


if __name__ == "__main__":
    sys.exit(main())
