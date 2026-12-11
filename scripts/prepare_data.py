"""Prepares the research copy of the data (prompt 5.3).

Usage:  python scripts/prepare_data.py [--from-import] [--date-format %d/%m/%Y]
For each ticker: cleaning → quality check → if there are no BLOCKS, saving in data/processed.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.cleaning import clean_history, read_raw  # noqa: E402
from tsystem.data.providers import CsvProvider, DataError  # noqa: E402
from tsystem.data.store import save_processed  # noqa: E402
from tsystem.data.validation import count_levels, validate_history  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepares the research data in data/processed")
    parser.add_argument("--from-import", action="store_true", help="uses the CSVs of data/import instead of data/raw")
    parser.add_argument("--date-format", help="date format in the imported CSVs, if ambiguous (e.g. %%d/%%m/%%Y)")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1

    folder = ROOT / "data" / ("import" if args.from_import else "raw")
    files = sorted(p for p in folder.glob("*.csv"))
    if not files:
        print(f"No CSV file in {folder.relative_to(ROOT)}.")
        return 1

    rows: list[dict] = []
    csv_provider = CsvProvider(folder, args.date_format) if args.from_import else None
    for f in files:
        ticker = f.stem
        try:
            if csv_provider:
                raw = csv_provider.get_history(ticker)
                source_meta = {"provider": "csv", **csv_provider.last_meta}
            else:
                raw = read_raw(f)
                meta_file = f.with_suffix(".meta.json")
                origin = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
                source_meta = {"provider": origin.get("provider", "unknown"),
                               "raw_downloaded_at_utc": origin.get("downloaded_at_utc", "unknown")}
        except (DataError, OSError, ValueError) as exc:
            rows.append({"ticker": ticker, "outcome": f"DISCARDED: {exc}", "rows": 0, "first": "-", "last": "-",
                         "warnings": 0})
            continue
        df, interventions = clean_history(raw, ticker)
        findings = validate_history(df, ticker, cfg)
        counts = count_levels(findings)
        base = {"ticker": ticker, "rows": len(df), "warnings": counts["WARNING"],
                "first": df.index[0].date().isoformat() if len(df) else "-",
                "last": df.index[-1].date().isoformat() if len(df) else "-"}
        if counts["BLOCK"]:
            reasons = "; ".join(s.detail for s in findings if s.level == "BLOCK")
            rows.append({**base, "outcome": f"DISCARDED: {reasons}"})
            continue
        save_processed(df, ticker, {**source_meta, "cleaning_log": interventions}, root=ROOT)
        rows.append({**base, "outcome": "OK"})

    header = f"{'TICKER':<7}{'ROWS':>7}  {'FIRST':<11}{'LAST':<11}{'WARN':>7}  OUTCOME"
    text = [header] + [
        f"{r['ticker']:<7}{r['rows']:>7}  {r['first']:<11}{r['last']:<11}{r['warnings']:>7}  {r['outcome']}" for r in rows
    ]
    print("\n".join(text))
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "prepare_data.md").write_text(
        f"# Data preparation\n\nCreated on {datetime.now():%Y-%m-%d %H:%M}.\n\n```\n" + "\n".join(text) + "\n```\n",
        encoding="utf-8",
    )
    return 1 if any(r["outcome"] != "OK" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
