"""Test of the quarterly reselection (prompt 13.4).

Usage: python scripts/run_reselect.py
Saves reports/reselect.csv and reports/reselect.html. It does not read the lock window.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import reselect as rs  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.backtest.satellite_search import work_cards  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import build_page, figure_to_html, guide_box, table_to_html, warning_box  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402

CONCLUSIONS = ("What can be concluded: if the method beats most of the random choices, it is a hint that "
               "the selection procedure adds information about the PAST, with a small sample. What can NOT be "
               "concluded: that it will work in the future, or what return it will give. Approximations: backtest "
               "profits taken as independent; switches in the middle of a trade not simulated; conservative "
               "switching cost per slot.")


def _fixed() -> list[str] | None:
    """The final choice of 13.2 (reports/satellite_search_stepB.json), if it exists."""
    try:
        from tsystem.backtest.satellite_search import load_state
        return load_state("B")["chosen"] or None
    except FileNotFoundError:
        return None


def main() -> int:
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        cards = work_cards(cfg)
        tickers = {c["ticker"] for c in cards}
        core = cfg["strategies"].get("core") or {}
        if core.get("state") in ("active", "observation"):
            tickers |= {str(core[k]).upper() for k in ("engine", "safe") if core.get(k)}
        data = {t: load_selection(t, cfg) for t in sorted(tickers)}
        out = rs.reselect_test(cfg, data, cards=cards, fixed=_fixed())
        folder = ROOT / "reports"
        folder.mkdir(exist_ok=True)
        out["selections"].to_csv(folder / "reselect.csv", index=False)
        sections = [("What you are looking at", guide_box(
            "At the end of every period the choice of the sleeves is made again with only the data up to that date "
            "and kept for the next period; the account obtained this way is compared with choices made at random "
            "among the same candidates.")), ("Outcome", warning_box(f"{out['outcome']}: {out['reason']}"))]
        if len(out["selections"]):
            fig, (a, b) = plt.subplots(1, 2, figsize=(10, 3.5))
            a.plot(out["method_equity"].index, out["method_equity"].values)
            a.set_title("Reselected account")
            valid = [x for x in out["random_rdds"] if not math.isnan(x)]
            b.hist(valid, bins=30, color="#9bb")
            b.axvline(out["method_rdd"], color="#123", label=f"method (percentile {out['percentile']:.1f}%)")
            b.set_title("Return/drawdown of the random choices")
            b.legend()
            fig.tight_layout()
            comparison = pd.DataFrame([{"who": "method", "return_drawdown": out["method_rdd"]},
                                       {"who": "fixed selection (13.2)", "return_drawdown": out["fixed_rdd"]},
                                       {"who": "core only", "return_drawdown": out["core_only_rdd"]}])
            sections += [("Comparison", table_to_html(comparison, index=False) + figure_to_html(
                             fig, "On the left the reselected account; on the right the distribution of the random choices.")),
                         ("Selections", guide_box(f"Sleeve switches: {out['switches']}; periods without sleeves: "
                                                  f"{out['periods_without_sleeves']}.")
                          + table_to_html(out["selections"], index=False))]
        sections.append(("What can and cannot be concluded", warning_box(CONCLUSIONS)))
        (folder / "reselect.html").write_text(build_page("Reselection test", sections), encoding="utf-8")
        print(f"OUTCOME: {out['outcome']} — {out['reason']}")
        if len(out["selections"]):
            print(f"Percentile of the method: {out['percentile']:.1f}%; switches: {out['switches']}; "
                  f"periods without sleeves: {out['periods_without_sleeves']}")
            print(out["selections"].head(10).to_string(index=False))
        print("Report: reports/reselect.html")
        return 0
    except (BacktesterNotValidated, ConfigError, RegistryError, DataIntegrityError, FileNotFoundError,
            ValueError, KeyError) as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
