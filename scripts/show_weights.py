"""Shows weights and shares at the last date of the selection window (prompt 10.1).

Usage:  python scripts/show_weights.py [--equity 10000] [--example]
It uses only the strategies with enabled: true. --example adds the book's example core and a
dip_buy example sleeve (EXAMPLE values, not recommendations) to see the calculation in action.
The weights here are for teaching: the single source of the operating weights arrives with prompts 13.3 and 15.1.
"""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.analysis.regimes import regime_table  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.portfolio.sizing import target_weights, to_shares  # noqa: E402
from tsystem.signals.rules import core_target  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

EXAMPLE_SLEEVE = {"id": "example_dip_buy", "type": "dip_buy", "tickers": ["IWM", "DIA"], "stop_pct": 5,
                  "enabled": False, "state": "candidate",
                  "params": {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200,
                             "max_hold_days": 10}}


def compute_weights(cfg: dict, core, sleeves: list, example: bool):
    """Requested weights at the last date of the selection window (also used by show_limits.py).

    Returns (result of target_weights, date, core target, data, regimes, sleeve cards)
    or None if there is nothing to compute.
    """
    from tsystem.strategies.sleeves import SIGNAL_FUNCTIONS
    active = [s for s in sleeves if s.info.get("enabled")]
    cfg_calc = copy.deepcopy(cfg)
    u = cfg["settings"]["universe"]
    if example:
        card = dict(cfg_calc["strategies"].get("core") or {"state": "candidate", "trend_sma": 200})
        # in example mode, engine and safe asset not yet chosen (13.1) = first candidates of the universe
        card["engine"] = card.get("engine") or u["engine_candidates"][0]
        card["safe"] = card.get("safe") or u["safe_candidates"][0]
        cfg_calc["strategies"]["core"] = card
        cfg_calc["strategies"]["sleeves"] = [*(cfg["strategies"].get("sleeves") or []), EXAMPLE_SLEEVE]
    core_card = (cfg_calc["strategies"] or {}).get("core")
    sleeve_cards = [s.info for s in active] + ([EXAMPLE_SLEEVE] if example else [])
    if core_card is not None and not (core_card.get("engine") and core_card.get("safe")):
        print("Note: the core has no engine and safe asset yet (they are chosen in prompt 13.1): it stays in cash.")
        core_card = None
    if core_card is None and not sleeve_cards:
        return None
    data: dict[str, pd.DataFrame] = {}

    def load(t: str) -> pd.DataFrame:
        if t not in data:
            data[t] = load_selection(t, cfg)
        return data[t]

    ct = None
    if core_card is not None:
        ct = core_target(load(core_card["engine"]), load(core_card["safe"]), cfg_calc)
    signals = {s["id"]: {t: SIGNAL_FUNCTIONS[s["type"]](load(t), s["params"]) for t in s["tickers"]}
               for s in sleeve_cards}
    regimes = {t: regime_table(df, cfg) for t, df in data.items()}
    r = target_weights(ct, signals, regimes, cfg_calc)
    return r, r["aggregate"].index.max(), ct, data, regimes, sleeve_cards


def main() -> int:
    parser = argparse.ArgumentParser(description="Weights and shares at the last selection date")
    parser.add_argument("--equity", type=float, default=None, help="value of the test account")
    parser.add_argument("--example", action="store_true", help="adds the example core and sleeve")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        core, sleeves = load_strategies(cfg)
    except (ConfigError, RegistryError) as exc:
        print(f"ERROR: {exc}")
        return 1
    equity = args.equity if args.equity is not None else float(cfg["settings"]["account"]["starting_capital"])
    try:
        calc = compute_weights(cfg, core, sleeves, args.example)
    except (FileNotFoundError, DataIntegrityError, KeyError) as exc:
        print(f"ERROR: {exc}")
        return 1
    if calc is None:
        print("No active strategy in the registry (the example cards are disabled): everything in cash.")
        print("Use --example to see the calculation, or enable a strategy after the tests (chapters 11-13).")
        return 0
    r, day, ct, data, regimes, sleeve_cards = calc
    print(f"Date: {day.date()}   test account: {equity:,.0f}" + ("   (EXAMPLE MODE)" if args.example else ""))
    if ct is not None:
        row = ct.loc[day]
        print(f"Core: target «{row['target']}», valid: {bool(row['valid'])}")
    else:
        print("Core: none in the registry.")
    if not sleeve_cards:
        print("No active sleeve (enabled: true) in the registry.")
    rows = []
    for name, tab in [("core", r["core"]), *r["sleeves"].items()]:
        for ticker, weight in tab.loc[day].items():
            if weight > 0:
                rows.append({"component": name, "ticker": ticker, "weight": round(float(weight), 4),
                             "vol_factor": regimes[ticker].at[day, "size_factor"]})
    print("\nWeights by component:")
    print(pd.DataFrame(rows).to_string(index=False) if rows else "  no positive weight: everything in cash")
    weights = r["aggregate"].loc[day]
    weights = weights[weights > 0]
    prices = {t: float(data[t].at[day, "close"]) for t in weights.index}
    shares = to_shares(weights, prices, equity, cfg)
    print("\nShares (whole, rounded down) at the closing price:")
    print(shares.to_string(index=False) if not shares.empty else "  none")
    print(f"Remaining cash: {shares.attrs['cash']:,.2f}")
    for m in r["messages"]:
        print(f"Note: {m}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
