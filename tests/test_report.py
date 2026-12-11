"""Tests of the HTML report (prompt 6.2) with SYNTHETIC results, without graphic windows and without network."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.analysis.asset_report import build_asset_report  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402

SECTIONS = ["What you are looking at", "Data used", "Labels per asset", "Trend gap",
            "Calm and volatile days", "What each asset moves with", "How to read this report", "Limits"]


def _results(tickers: list[str]) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Results invented for the test (synthetic, not market data)."""
    n = len(tickers)
    table = pd.DataFrame({
        "mom_n": [12] * n, "mom_label": ["yes"] + ["insufficient data"] * (n - 1),
        "mom_ratio": [1.5] * n, "rev_n": [3] * n, "rev_label": ["insufficient data"] * n,
        "rev_ratio": [np.nan] * n, "ann_return_above": [0.1] * n, "ann_return_below": [-0.05] * n,
        "volatile_calm_ratio": [1.2] * n, "defensive": ["benchmark"] + ["not defensive"] * (n - 1),
        "label": ["momentum"] + ["no clear behavior"] * (n - 1),
        "description": ["In the selection window: ..."] * n,
    }, index=pd.Index(tickers, name="ticker"))
    corr = pd.DataFrame(np.eye(n), index=tickers, columns=tickers)
    return table, corr, corr.copy()


def _html(tickers: list[str]) -> str:
    table, corr, down = _results(tickers)
    return build_asset_report(table, corr, down, load_config(ROOT), "abc123def456")


def test_all_sections_present() -> None:
    page = _html(["AAA", "BBB", "CCC"])
    for section in SECTIONS:
        assert f"<h2>{section}</h2>" in page


def test_page_is_in_english() -> None:
    assert '<html lang="en">' in _html(["AAA"])


def test_table_rows() -> None:
    page = _html(["AAA", "BBB", "CCC"])
    table = page.split("<h2>Labels per asset</h2>")[1].split("</table>")[0]
    assert table.count("<tr>") == 1 + 3  # header + one row per ticker


def test_embedded_images() -> None:
    page = _html(["AAA", "BBB"])
    assert page.count('src="data:image/png;base64,') == 4  # trend, volatility, two maps


def test_insufficient_data_highlighted() -> None:
    assert 'class="insufficient">insufficient data' in _html(["AAA", "BBB"])


def test_no_external_resource() -> None:
    page = _html(["AAA", "BBB"])
    assert not re.search(r"https?://", page)


def test_report_with_a_single_ticker() -> None:
    page = _html(["AAA"])
    assert "<h2>Limits</h2>" in page
    assert "abc123def456" in page
