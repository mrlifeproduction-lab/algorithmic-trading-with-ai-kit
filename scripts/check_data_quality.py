"""Quality check of the raw data (prompt 5.2). It writes no clean data.

Usage:  python scripts/check_data_quality.py
Saves reports/data_quality.json and reports/data_quality.md.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.cleaning import clean_history, read_raw  # noqa: E402
from tsystem.data.validation import count_levels, validate_history  # noqa: E402

EXPLANATIONS = {
    "calendar_gap": "Bars are missing for several days in a row: it can be a long holiday or a hole in the data.",
    "strong_move": "The price moved a lot in one day: check on a public source whether it is a real event.",
    "zero_volume": "Many days without trading: the security is illiquid or the volumes are missing.",
    "short_history": "Too few bars for reliable studies.",
    "stale_data": "The last bar is not recent: the download may have failed or the security may be suspended.",
}


def main() -> int:
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
    except ConfigError as exc:
        print(f"Configuration ERROR: {exc}")
        return 1
    folder = ROOT / "data" / "raw"
    files = sorted(p for p in folder.glob("*.csv"))
    if not files:
        print("No file in data/raw: run scripts/download_data.py first")
        return 1

    results: dict[str, dict] = {}
    for f in files:
        ticker = f.stem
        df, log = clean_history(read_raw(f), ticker)
        findings = validate_history(df, ticker, cfg)
        results[ticker] = {
            "rows": len(df),
            "first": df.index[0].date().isoformat() if len(df) else "-",
            "last": df.index[-1].date().isoformat() if len(df) else "-",
            "interventions": log,
            "counts": count_levels(findings),
            "findings": [s.to_dict() for s in findings],
        }

    rep_folder = ROOT / "reports"
    rep_folder.mkdir(exist_ok=True)
    (rep_folder / "data_quality.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    md = ["# Data quality check", "", f"Created on {datetime.now():%Y-%m-%d %H:%M}.", "",
          "Levels: **BLOCK** = the ticker is not used; **WARNING** = to look at; **INFO** = information.", ""]
    for ticker, r in results.items():
        c = r["counts"]
        md += [f"## {ticker}", "", f"{r['rows']} bars, from {r['first']} to {r['last']}. "
               f"Blocks: {c['BLOCK']} · Warnings: {c['WARNING']} · Info: {c['INFO']}.", ""]
        md.append("Cleaning interventions: " + ("; ".join(r["interventions"]) if r["interventions"] else "none") + ".")
        md.append("")
        for s in r["findings"]:
            explanation = EXPLANATIONS.get(s["code"], "")
            md.append(f"- **{s['level']}** · {s['detail']} {explanation}".rstrip())
        md.append("")
    (rep_folder / "data_quality.md").write_text("\n".join(md), encoding="utf-8")

    print(f"{'TICKER':<7}{'ROWS':>7}  {'FIRST':<11}{'LAST':<11}{'INFO':>5}{'WARN':>7}{'BLOCKS':>8}")
    for ticker, r in results.items():
        c = r["counts"]
        print(f"{ticker:<7}{r['rows']:>7}  {r['first']:<11}{r['last']:<11}{c['INFO']:>5}{c['WARNING']:>7}{c['BLOCK']:>8}")
    print("Full report: reports/data_quality.md")
    return 1 if any(r["counts"]["BLOCK"] for r in results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
