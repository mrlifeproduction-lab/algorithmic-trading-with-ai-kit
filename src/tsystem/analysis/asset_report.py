"""HTML report of the asset study (prompt 6.2).

Measures only, no conclusion on how «good» the assets are and no forecast.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from tsystem.monitoring.report import (COLORS, build_page, figure_to_html, guide_box, table_to_html,
                                       warning_box)

TABLE_COLUMNS = {
    "label": "Overall label", "mom_label": "Continues after new highs",
    "mom_n": "Events (highs)", "mom_ratio": "Ratio (highs)",
    "rev_label": "Rebounds after quick drops", "rev_n": "Events (drops)", "rev_ratio": "Ratio (drops)",
    "defensive": "Defensive", "description": "Description",
}

WHAT_YOU_ARE_LOOKING_AT = (
    "This is a DESCRIPTIVE study: it shows how each asset behaved in the selection window. "
    "It is not a backtest and it says nothing certain about the future. "
    "The labels summarise measures computed on past events, often few of them. "
    "«Insufficient data» means that there were too few events to judge. "
    "No data from the lock window was used. "
    "Use the report to understand the assets, not to choose where to invest."
)

HOW_TO_READ = (
    "Start from the label table: «yes» means that after the event the average return was higher "
    "than the like-for-like comparison with a ratio at least equal to the threshold; «uncertain» that it was higher but "
    "with little evidence; «no» that it was not higher. Then look at the charts: the trend gap compares the "
    "days above and below the average, the volatile/calm ratio says how much the asset moves after "
    "turbulent days. Finally the correlation maps show which assets move together."
)

LIMITS = (
    "Small samples: with a few dozen events an average changes a lot for a few different days. "
    "Single window: another period could give different labels. "
    "The standard error is a simplification that ignores the dependence between nearby days. "
    "None of these measures is proof of what will happen."
)


def _trend_chart(table: pd.DataFrame) -> plt.Figure:
    fig, ax = plt.subplots(figsize=(10, 4))
    x = np.arange(len(table))
    ax.bar(x - 0.2, table["ann_return_above"] * 100, 0.4, label="days above the average", color=COLORS["navy"])
    ax.bar(x + 0.2, table["ann_return_below"] * 100, 0.4, label="days below the average", color=COLORS["blue"])
    ax.axhline(0, color=COLORS["grey"], linewidth=0.8)
    ax.set_xticks(x, table.index)
    ax.set_ylabel("annualised return of the next day (%)")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    return fig


def _volatility_chart(table: pd.DataFrame) -> plt.Figure:
    fig, ax = plt.subplots(figsize=(10, 3.5))
    ax.bar(table.index, table["volatile_calm_ratio"], color=COLORS["green"])
    ax.axhline(1, color=COLORS["grey"], linewidth=0.8, linestyle="--")
    ax.set_ylabel("move after volatile / calm days")
    ax.spines[["top", "right"]].set_visible(False)
    return fig


def _heatmap(corr: pd.DataFrame, title: str) -> plt.Figure:
    n = len(corr)
    fig, ax = plt.subplots(figsize=(max(4, 0.6 * n + 2), max(3.5, 0.55 * n + 1.5)))
    img = ax.imshow(corr.to_numpy(dtype=float), cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(n), corr.columns, rotation=90)
    ax.set_yticks(range(n), corr.index)
    for i in range(n):
        for j in range(n):
            value = corr.iat[i, j]
            if pd.notna(value):
                ax.text(j, i, f"{value:.2f}", ha="center", va="center", fontsize=7,
                        color="white" if abs(value) > 0.6 else "#1f2933")
    ax.set_title(title, fontsize=10)
    fig.colorbar(img, ax=ax, fraction=0.046, pad=0.04)
    return fig


def build_asset_report(table: pd.DataFrame, corr: pd.DataFrame, corr_down: pd.DataFrame,
                       cfg: dict[str, Any], fingerprint: str) -> str:
    """Returns the complete HTML of the report."""
    windows = cfg["settings"]["windows"]
    t = table.copy()
    t.index.name = "ticker"
    t = t.reset_index().sort_values(["label", "ticker"]).set_index("ticker")
    present = [c for c in TABLE_COLUMNS if c in t.columns]
    tab = t[present].rename(columns=TABLE_COLUMNS)
    integer = {TABLE_COLUMNS["mom_n"]: lambda v: f"{int(v)}", TABLE_COLUMNS["rev_n"]: lambda v: f"{int(v)}"}

    data_used = table_to_html(pd.DataFrame({
        "Item": ["Selection window", "Number of tickers", "Reproducibility fingerprint", "Report created on"],
        "Value": [f"{windows['selection_start']} → {windows['selection_end']}", str(len(t)), fingerprint,
                  datetime.now().strftime("%Y-%m-%d %H:%M")],
    }), index=False)

    sections = [
        ("What you are looking at", warning_box(WHAT_YOU_ARE_LOOKING_AT)),
        ("Data used", data_used),
        ("Labels per asset", table_to_html(tab, integer)),
        ("Trend gap", figure_to_html(_trend_chart(t),
            "For each ticker: average return of the NEXT day, annualised, when at the close the price was "
            "above (dark blue) or below (light blue) its moving average. Missing bars = missing data.")),
        ("Calm and volatile days", figure_to_html(_volatility_chart(t),
            "Ratio between the average absolute move of the next day on volatile days and on calm days. "
            "Above the dashed line (1) the asset moved more after turbulent days.")),
        ("What each asset moves with",
            figure_to_html(_heatmap(corr, "Whole selection window"),
                "Correlation of daily returns: 1 = they always move together, 0 = no linear "
                "link, -1 = always in opposite directions. Fixed scale from -1 to +1.")
            + figure_to_html(_heatmap(corr_down, "Only days after a benchmark close below its average"),
                "Same measure, but only on the days when the benchmark had closed below its average the day "
                "before: it shows which assets moved with the market in weak phases.")),
        ("How to read this report", guide_box(HOW_TO_READ)),
        ("Limits", warning_box(LIMITS)),
    ]
    return build_page("Asset study — selection window", sections,
                      "Descriptive study of the past. It is neither a recommendation nor a forecast.")


def write_asset_report(root: Path, cfg: dict[str, Any], fingerprint: str) -> Path:
    """Reads the results of 6.1 from reports/ and writes reports/asset_study.html."""
    folder = root / "reports"
    expected = ["asset_study.csv", "asset_correlation.csv", "asset_correlation_benchmark_down.csv"]
    missing = [f for f in expected if not (folder / f).exists()]
    if missing:
        raise FileNotFoundError(f"{', '.join(missing)} missing: run scripts/run_asset_study.py first.")
    table = pd.read_csv(folder / expected[0], index_col=0)
    corr = pd.read_csv(folder / expected[1], index_col=0)
    corr_down = pd.read_csv(folder / expected[2], index_col=0)
    path = folder / "asset_study.html"
    path.write_text(build_asset_report(table, corr, corr_down, cfg, fingerprint), encoding="utf-8")
    return path
