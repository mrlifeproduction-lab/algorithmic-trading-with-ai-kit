"""Scarica lo storico giornaliero dell'universo in data/raw (prompt 5.1).

Uso:  python scripts/download_data.py [--overwrite]
I dati grezzi non vengono mai modificati: la pulizia avviene in un passaggio successivo.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.providers import DataError, DataProvider, YahooProvider  # noqa: E402


def universe_tickers(cfg: dict) -> list[str]:
    """Unione senza duplicati dei ticker dell'universo, nell'ordine in cui compaiono."""
    universo = cfg["settings"]["universe"]
    elenco: list[str] = []
    for nome in ("study_tickers", "engine_candidates", "safe_candidates", "sleeve_tickers"):
        for t in universo[nome]:
            t = str(t).strip().upper()
            if t not in elenco:
                elenco.append(t)
    return elenco


def download_all(cfg: dict, provider: DataProvider, cartella: Path, overwrite: bool,
                 pausa: float | None = None, fine_forzata: date | None = None) -> list[dict]:
    """Scarica ogni ticker; continua anche se qualcuno fallisce. Restituisce il riepilogo."""
    dati = cfg["settings"]["data"]
    inizio = date.fromisoformat(str(cfg["settings"]["windows"]["selection_start"])) - timedelta(days=dati["warmup_days"])
    fine = fine_forzata or (date.fromisoformat(str(dati["end"])) if dati.get("end") else None)
    tentativi = 1 + int(dati["download_retries"])
    pausa = float(dati["download_pause_seconds"]) if pausa is None else pausa
    cartella.mkdir(parents=True, exist_ok=True)

    riepilogo: list[dict] = []
    for ticker in universe_tickers(cfg):
        file_csv = cartella / f"{ticker}.csv"
        if file_csv.exists() and not overwrite:
            riepilogo.append({"ticker": ticker, "righe": "-", "prima": "-", "ultima": "-",
                              "esito": "già presente (usa --overwrite per sostituire)"})
            continue
        errore = ""
        df = None
        for n in range(tentativi):
            try:
                df = provider.get_history(ticker, inizio, fine)
                break
            except DataError as exc:
                errore = str(exc)
                if n < tentativi - 1:
                    time.sleep(pausa)
        if df is None:
            riepilogo.append({"ticker": ticker, "righe": 0, "prima": "-", "ultima": "-", "esito": f"ERRORE: {errore}"})
            continue
        df.to_csv(file_csv, index_label="date")
        meta = {
            "ticker": ticker,
            "provider": provider.name,
            "downloaded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "requested_start": inizio.isoformat(),
            "requested_end": fine.isoformat() if fine else "oggi",
            "rows": int(len(df)),
            "library_version": YahooProvider.library_version() if isinstance(provider, YahooProvider) else "n/d",
            "adjusted": True,
        }
        (cartella / f"{ticker}.meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        riepilogo.append({"ticker": ticker, "righe": len(df), "prima": df.index[0].date().isoformat(),
                          "ultima": df.index[-1].date().isoformat(), "esito": "OK"})
    return riepilogo


def main() -> int:
    parser = argparse.ArgumentParser(description="Scarica i dati giornalieri in data/raw")
    parser.add_argument("--overwrite", action="store_true", help="sostituisce i file già presenti")
    parser.add_argument("--end", help="data finale AAAA-MM-GG, solo per questa esecuzione (es. l'ultima seduta "
                        "chiusa: la barra di oggi può essere provvisoria per qualche ora dopo la chiusura)")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"ERRORE di configurazione: {exc}")
        return 1
    try:
        fine_forzata = date.fromisoformat(args.end) if args.end else None
    except ValueError:
        print("ERRORE: --end deve essere una data nel formato AAAA-MM-GG.")
        return 1
    riepilogo = download_all(cfg, YahooProvider(), RADICE / "data" / "raw", args.overwrite, fine_forzata=fine_forzata)
    print(f"{'TICKER':<7}{'RIGHE':>7}  {'PRIMA':<11}{'ULTIMA':<11}ESITO")
    for r in riepilogo:
        print(f"{r['ticker']:<7}{str(r['righe']):>7}  {r['prima']:<11}{r['ultima']:<11}{r['esito']}")
    falliti = [r for r in riepilogo if r["esito"].startswith("ERRORE")]
    return 1 if falliti else 0


if __name__ == "__main__":
    sys.exit(main())
