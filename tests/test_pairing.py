"""Tests of the strategy–asset pairing (prompt 8.2) with synthetic results."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tsystem.analysis.pairing import build_pairing  # noqa: E402


def _cfg(sleeves, tickers, limit=4, allow=False, benchmark="SPY"):
    return {"settings": {"universe": {"sleeve_tickers": tickers},
                         "pairing": {"max_assets_per_sleeve": limit, "allow_uncertain": allow},
                         "asset_study": {"benchmark": benchmark}},
            "strategies": {"core": None, "sleeves": sleeves}}


def _study(rows):
    return pd.DataFrame(rows, columns=["ticker", "rev_label", "rev_n", "rev_ratio",
                                       "mom_label", "mom_n", "mom_ratio"]).set_index("ticker")


DIP = {"id": "dip", "type": "dip_buy"}
BRK = {"id": "brk", "type": "breakout"}
STUDY = _study([
    ("SPY", "yes", 30, 2.5, "no", 30, -1.0),
    ("AAA", "yes", 30, 2.1, "uncertain", 30, 1.2),
    ("BBB", "uncertain", 30, 1.1, "yes", 30, 2.4),
    ("CCC", "insufficient data", 5, 3.0, "insufficient data", 4, 3.0),
    ("DDD", "no", 30, -0.5, "yes", 30, 2.0),
])


def _outcome(tab, strategy, ticker):
    return tab[(tab.strategy == strategy) & (tab.ticker == ticker)]["compatibility"].item()


def test_base_rules():
    tab = build_pairing(_cfg([DIP, BRK], ["SPY", "AAA", "BBB", "CCC", "DDD"]), STUDY)
    assert _outcome(tab, "dip", "AAA") == "compatible"
    assert _outcome(tab, "dip", "BBB") == "not compatible"
    assert _outcome(tab, "dip", "DDD") == "not compatible"
    assert _outcome(tab, "brk", "BBB") == "compatible"
    assert _outcome(tab, "brk", "DDD") == "compatible"
    assert _outcome(tab, "brk", "AAA") == "not compatible"


def test_insufficient_data_always_excluded():
    tab = build_pairing(_cfg([DIP, BRK], ["CCC"], allow=True), STUDY)
    assert set(tab["compatibility"]) == {"exclude: insufficient data"}


def test_uncertain_only_if_allowed():
    tab = build_pairing(_cfg([DIP], ["BBB"], allow=True), STUDY)
    assert _outcome(tab, "dip", "BBB") == "weak"


def test_benchmark_excluded_unless_stated():
    tab = build_pairing(_cfg([DIP], ["SPY"]), STUDY)
    assert _outcome(tab, "dip", "SPY") == "not compatible"
    tab = build_pairing(_cfg([{**DIP, "allow_benchmark": True}], ["SPY"]), STUDY)
    assert _outcome(tab, "dip", "SPY") == "compatible"


def test_limit_keeps_the_highest_ratios():
    study = _study([(t, "yes", 30, r, "no", 30, 0.0) for t, r in
                    [("T1", 1.0), ("T2", 4.0), ("T3", 2.0), ("T4", 3.0)]])
    tab = build_pairing(_cfg([DIP], ["T1", "T2", "T3", "T4"], limit=2), study)
    kept = set(tab[tab.compatibility == "compatible"]["ticker"])
    assert kept == {"T2", "T4"}
    assert set(tab[tab.compatibility == "discarded by the trial limit"]["ticker"]) == {"T1", "T3"}


def test_ticker_missing_from_the_study():
    tab = build_pairing(_cfg([DIP], ["ZZZ"]), STUDY)
    assert _outcome(tab, "dip", "ZZZ") == "exclude: insufficient data"


def test_screener_without_rules_not_compatible():
    tab = build_pairing(_cfg([{"id": "scr", "type": "screener", "tickers": ["AAA", "BBB"]}], []), STUDY)
    assert list(tab["ticker"]) == ["AAA", "BBB"]
    assert set(tab["compatibility"]) == {"not compatible"}


def test_no_sleeve_empty_table():
    assert build_pairing(_cfg([], ["AAA"]), STUDY).empty


def test_study_file_missing(tmp_path):
    with pytest.raises(FileNotFoundError, match="run_asset_study"):
        build_pairing(_cfg([DIP], ["AAA"]), root=tmp_path)
