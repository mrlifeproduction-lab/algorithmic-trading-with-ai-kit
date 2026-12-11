"""MECHANICAL strategy–asset pairing (prompt 8.2).

It uses only the results already computed by the asset study (reports/asset_study.csv):
no price data. It narrows the trials, it does not judge them: «compatible» only means
«not excluded by the descriptive study», not «promising».

Compatibility rules:
- dip_buy: compatible if «rebounds after a quick drop» = «yes»; «weak» if «uncertain» and
  pairing.allow_uncertain is true; otherwise not compatible.
- breakout: same rule with «continues after a new high».
- screener: compatible with the whole closed list it declares, with no label filter,
  but ONLY if its rules exist in signals/rules.py; otherwise no ticker is compatible.
- «insufficient data»: never compatible («exclude: insufficient data»).
- the benchmark is not a candidate, unless `allow_benchmark: true` is written in the card.
- beyond pairing.max_assets_per_sleeve the highest ratios are kept; the others are
  «discarded by the trial limit» (it is not a judgement of their value).
Candidates for dip_buy and breakout: universe.sleeve_tickers.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.strategies.sleeves import SIGNAL_FUNCTIONS

LABEL_COLUMNS = {"dip_buy": ("rev_label", "rev_n", "rev_ratio", "rebounds after a quick drop"),
                 "breakout": ("mom_label", "mom_n", "mom_ratio", "continues after a new high")}


def _evaluate(label: str, allow_uncertain: bool) -> tuple[str, str]:
    if label == "insufficient data":
        return "exclude: insufficient data", "too few events in the study"
    if label == "yes":
        return "compatible", "label «yes» in the study"
    if label == "uncertain" and allow_uncertain:
        return "weak", "label «uncertain» allowed by allow_uncertain"
    return "not compatible", f"label «{label}» in the study"


def build_pairing(cfg: dict[str, Any], study: pd.DataFrame | None = None,
                  root: Path | None = None) -> pd.DataFrame:
    """Table strategy, ticker, compatibility, label, events, ratio, reason."""
    if study is None:
        path = (root or Path.cwd()) / "reports" / "asset_study.csv"
        if not path.exists():
            raise FileNotFoundError("reports/asset_study.csv is missing: run scripts/run_asset_study.py first.")
        study = pd.read_csv(path, index_col=0)
    s = cfg["settings"]
    limit = int(s["pairing"]["max_assets_per_sleeve"])
    allow = bool(s["pairing"]["allow_uncertain"])
    benchmark = str(s["asset_study"]["benchmark"]).upper()
    candidates = [str(t).upper() for t in s["universe"]["sleeve_tickers"]]

    rows: list[dict[str, Any]] = []
    for sl in (cfg.get("strategies") or {}).get("sleeves") or []:
        ident, kind = sl["id"], sl["type"]
        if kind == "screener":
            implemented = kind in SIGNAL_FUNCTIONS
            for t in sl.get("tickers") or []:
                rows.append({"strategy": ident, "ticker": str(t).upper(),
                             "compatibility": "compatible" if implemented else "not compatible",
                             "label": "closed list of the screener", "events": math.nan, "ratio": math.nan,
                             "reason": "declared closed list" if implemented
                             else "screener rules not yet written (prompt 9.1, part 2d)"})
            continue
        if kind not in LABEL_COLUMNS:
            continue
        col_label, col_n, col_r, description = LABEL_COLUMNS[kind]
        own = []
        for t in candidates:
            if t == benchmark and not sl.get("allow_benchmark", False):
                rows.append({"strategy": ident, "ticker": t, "compatibility": "not compatible",
                             "label": "benchmark", "events": math.nan, "ratio": math.nan,
                             "reason": "the benchmark is not a candidate unless stated in the card"})
                continue
            if t not in study.index:
                rows.append({"strategy": ident, "ticker": t, "compatibility": "exclude: insufficient data",
                             "label": "missing from the study", "events": math.nan, "ratio": math.nan,
                             "reason": "ticker without results in the asset study"})
                continue
            lab = str(study.loc[t, col_label])
            outcome, reason = _evaluate(lab, allow)
            row = {"strategy": ident, "ticker": t, "compatibility": outcome, "label": f"{description} = {lab}",
                   "events": study.loc[t, col_n], "ratio": float(study.loc[t, col_r]), "reason": reason}
            rows.append(row)
            if outcome in ("compatible", "weak"):
                own.append(row)
        own.sort(key=lambda r: (-(r["ratio"] if not math.isnan(r["ratio"]) else -math.inf), r["ticker"]))
        for row in own[limit:]:
            row["compatibility"] = "discarded by the trial limit"
            row["reason"] = f"beyond the limit of {limit} trials per sleeve (not a judgement)"
    return pd.DataFrame(rows, columns=["strategy", "ticker", "compatibility", "label", "events",
                                       "ratio", "reason"])
