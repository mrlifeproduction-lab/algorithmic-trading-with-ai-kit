"""Applies the risk limits to the weights of the last date of the selection window (prompt 10.2).

Usage:  python scripts/show_limits.py --equity 9600 --prev-equity 10000 --peak-equity 10000 [--example]
The CURRENT positions are considered empty (test account just opened), unless --current-equal,
which sets them equal to the requested weights. The risk module only decides: it creates no pause
file and sends no orders.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from show_weights import compute_weights  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402
from tsystem.risk.limits import apply_limits  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402


def _date_row(tab, day) -> dict[str, float]:
    return {t: float(w) for t, w in tab.loc[day].items() if w > 0}


def main() -> int:
    parser = argparse.ArgumentParser(description="Risk limits on the weights of the last date")
    parser.add_argument("--equity", type=float, required=True, help="account value today")
    parser.add_argument("--prev-equity", type=float, required=True, help="account value at the previous close")
    parser.add_argument("--peak-equity", type=float, required=True, help="all-time high of the account")
    parser.add_argument("--example", action="store_true", help="adds the example core and sleeve")
    parser.add_argument("--current-equal", action="store_true",
                        help="current positions equal to the requested weights (instead of empty)")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        core, sleeves = load_strategies(cfg)
        calc = compute_weights(cfg, core, sleeves, args.example)
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError) as exc:
        print(f"ERROR: {exc}")
        return 1
    if calc is None:
        print("No core and no active sleeve in the registry: there are no weights to check.")
        print("Write the cards with prompt 8.1 or use --example.")
        return 0
    r, day, *_ = calc
    requested = {"core": _date_row(r["core"], day),
                 "sleeves": {i: _date_row(t, day) for i, t in r["sleeves"].items()}}
    current = requested if args.current_equal else {"core": {}, "sleeves": {}}
    state = {"equity_today": args.equity, "equity_previous_close": args.prev_equity,
             "equity_account_peak": args.peak_equity}
    outcome = apply_limits(requested, current, state, cfg)

    print(f"Date: {day.date()}" + ("   (EXAMPLE MODE)" if args.example else ""))
    m = outcome.metrics
    if m["daily_loss_pct"] is not None:
        print(f"Daily loss: {m['daily_loss_pct']:.2f}%   drawdown: {m['drawdown_pct']:.2f}%")
    print(f"Decision: {outcome.decision}")
    print("Requested → approved weights:")
    for name, d in [("core", requested["core"]), *requested["sleeves"].items()]:
        app = outcome.approved["core"] if name == "core" else outcome.approved["sleeves"][name]
        for t, w in d.items():
            print(f"  {name:<18} {t:<6} {w:.4f} → {app[t]:.4f}")
    if not any([requested["core"], *requested["sleeves"].values()]):
        print("  no weight requested (everything in cash)")
    print("Reasons:" if outcome.reasons else "Reasons: no limit applied.")
    for code, text in outcome.reasons:
        print(f"  [{code}] {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
