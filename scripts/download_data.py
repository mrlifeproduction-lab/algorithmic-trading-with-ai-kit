"""Downloads the daily history of the universe into data/raw (prompt 5.1).

Usage:  python scripts/download_data.py [--overwrite]
The raw data are never modified: the cleaning happens in a later step.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.providers import DataError, DataProvider, YahooProvider  # noqa: E402


def universe_tickers(cfg: dict) -> list[str]:
    """Union without duplicates of the universe tickers, in the order they appear."""
    universe = cfg["settings"]["universe"]
    tickers: list[str] = []
    for name in ("study_tickers", "engine_candidates", "safe_candidates", "sleeve_tickers"):
        for t in universe[name]:
            t = str(t).strip().upper()
            if t not in tickers:
                tickers.append(t)
    return tickers


def download_all(cfg: dict, provider: DataProvider, folder: Path, overwrite: bool,
                 pause: float | None = None, forced_end: date | None = None) -> list[dict]:
    """Downloads every ticker; it goes on even if some fail. Returns the summary."""
    d = cfg["settings"]["data"]
    start = date.fromisoformat(str(cfg["settings"]["windows"]["selection_start"])) - timedelta(days=d["warmup_days"])
    end = forced_end or (date.fromisoformat(str(d["end"])) if d.get("end") else None)
    attempts = 1 + int(d["download_retries"])
    pause = float(d["download_pause_seconds"]) if pause is None else pause
    folder.mkdir(parents=True, exist_ok=True)

    summary: list[dict] = []
    for ticker in universe_tickers(cfg):
        csv_file = folder / f"{ticker}.csv"
        if csv_file.exists() and not overwrite:
            summary.append({"ticker": ticker, "rows": "-", "first": "-", "last": "-",
                            "outcome": "already present (use --overwrite to replace)"})
            continue
        error = ""
        df = None
        for n in range(attempts):
            try:
                df = provider.get_history(ticker, start, end)
                break
            except DataError as exc:
                error = str(exc)
                if n < attempts - 1:
                    time.sleep(pause)
        if df is None:
            summary.append({"ticker": ticker, "rows": 0, "first": "-", "last": "-", "outcome": f"ERROR: {error}"})
            continue
        df.to_csv(csv_file, index_label="date")
        meta = {
            "ticker": ticker,
            "provider": provider.name,
            "downloaded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "requested_start": start.isoformat(),
            "requested_end": end.isoformat() if end else "today",
            "rows": int(len(df)),
            "library_version": YahooProvider.library_version() if isinstance(provider, YahooProvider) else "n/a",
            "adjusted": True,
        }
        (folder / f"{ticker}.meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        summary.append({"ticker": ticker, "rows": len(df), "first": df.index[0].date().isoformat(),
                        "last": df.index[-1].date().isoformat(), "outcome": "OK"})
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Downloads the daily data into data/raw")
    parser.add_argument("--overwrite", action="store_true", help="replaces the files already present")
    parser.add_argument("--end", help="end date YYYY-MM-DD, only for this run (e.g. the last closed "
                        "session: today's bar can be provisional for a few hours after the close)")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    try:
        forced_end = date.fromisoformat(args.end) if args.end else None
    except ValueError:
        print("ERROR: --end must be a date in the format YYYY-MM-DD.")
        return 1
    summary = download_all(cfg, YahooProvider(), ROOT / "data" / "raw", args.overwrite, forced_end=forced_end)
    print(f"{'TICKER':<7}{'ROWS':>7}  {'FIRST':<11}{'LAST':<11}OUTCOME")
    for r in summary:
        print(f"{r['ticker']:<7}{str(r['rows']):>7}  {r['first']:<11}{r['last']:<11}{r['outcome']}")
    failed = [r for r in summary if r["outcome"].startswith("ERROR")]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
