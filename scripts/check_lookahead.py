"""Anti look-ahead check on the REAL data of the selection window (prompt 9.2).

Usage:  python scripts/check_lookahead.py [--example]
For each strategy of the registry (even disabled) and each of its tickers it checks 30 dates chosen
with a fixed seed. If the core has no engine and safe asset yet (they are chosen in 13.1), it checks it
with every engine candidate and the first safe candidate.
--example adds the example core (if missing) and two sleeves with the book's EXAMPLE parameters (dip_buy and
breakout) on the sleeve_tickers: useful before writing your own cards. It does not change strategies.yaml.
Exits with a non-zero code if a check fails.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from helpers import assert_no_lookahead  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.signals.rules import core_target  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402
from tsystem.strategies.sleeves import SleeveStrategy  # noqa: E402

EXAMPLES = [
    {"id": "example_dip_buy", "type": "dip_buy",
     "params": {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10}},
    {"id": "example_breakout", "type": "breakout",
     "params": {"breakout_lookback": 50, "exit_lookback": 20, "trend_sma": 200}},
]


def _dates(df: pd.DataFrame, seed: int) -> pd.DatetimeIndex:
    rng = np.random.default_rng(seed)
    pos = rng.choice(len(df), size=min(30, len(df)), replace=False)
    return df.index[np.sort(pos)]


def _check(function, df: pd.DataFrame, seed: int) -> str:
    try:
        assert_no_lookahead(function, df, _dates(df, seed))
        return "ok"
    except AssertionError as exc:
        return f"FAILED: {exc}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Anti look-ahead check on real data")
    parser.add_argument("--example", action="store_true", help="adds the book's two example sleeves")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        core, sleeves = load_strategies(cfg)
    except (ConfigError, RegistryError) as exc:
        print(f"ERROR: {exc}")
        return 1
    u = cfg["settings"]["universe"]
    if args.example:
        sleeves += [SleeveStrategy(info={**e, "tickers": list(u["sleeve_tickers"]), "enabled": False})
                    for e in EXAMPLES]

    cache: dict[str, pd.DataFrame] = {}

    def data(ticker: str) -> pd.DataFrame:
        if ticker not in cache:
            cache[ticker] = load_selection(ticker, cfg)
        return cache[ticker]

    rows = []
    try:
        core_params = core.info["params"] if core is not None else ({} if args.example else None)
        if core_params is not None:
            engines = [core_params["engine"]] if core_params.get("engine") else u["engine_candidates"]
            safe = core_params.get("safe") or u["safe_candidates"][0]
            for i, engine in enumerate(engines):
                r = data(safe)
                outcome = _check(lambda d, r=r: core_target(d, r.loc[r.index.intersection(d.index)], cfg),
                                 data(engine), seed=i)
                rows.append(("core", f"{engine}/{safe}", 30, outcome))
        for j, s in enumerate(sleeves):
            for k, ticker in enumerate(s.info["tickers"]):
                function = s.signal_function()
                outcome = _check(lambda d, f=function, p=s.info["params"]: f(d, p), data(ticker),
                                 seed=100 + 10 * j + k)
                rows.append((s.info["id"], ticker, 30, outcome))
    except (FileNotFoundError, DataIntegrityError) as exc:
        print(f"ERROR: {exc}")
        return 1

    if not rows:
        print("No strategy in the registry. Write a card (prompt 8.1) or use --example.")
        return 0
    table = pd.DataFrame(rows, columns=["strategy", "ticker", "dates checked", "outcome"])
    with pd.option_context("display.width", 160, "display.max_colwidth", 80):
        print(table.to_string(index=False))
    failed = (table["outcome"] != "ok").sum()
    print(f"\nChecks: {len(table)}, failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
