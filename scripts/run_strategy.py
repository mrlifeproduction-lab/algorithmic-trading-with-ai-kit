"""Backtest of ONE strategy of the «strategies/» folder on the selection window.

Usage:  python scripts/run_strategy.py --id <strategy id>
The strategy must pass the loader checks (see docs/strategy_format.md). It is simulated alone, with the costs
and the sizing of the system, ONLY on the selection window: the locked window is never read here.
Saves reports/strategy_<id>_equity.csv, _trades.csv, _metrics.csv and the chart _chart.html (price with green
arrows for the entries and red arrows for the exits; daily / weekly / monthly),
prints the metrics and adds a row to docs/experiments.csv (every attempt is logged, rule 10).
WARNING: a result on the selection window proves nothing yet: the strategy stays «candidate» until it has gone
through the validation funnel of chapter 12. Until the backtester acceptance test is passed (prompt 11.3) the
numbers are not reliable either.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest.metrics import metrics_table  # noqa: E402
from tsystem.backtest.trade_chart import ChartError, build_trade_chart  # noqa: E402
from tsystem.backtest.satellite_search import account_backtest, sleeve_component  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, in_selection_mask, load_selection  # noqa: E402
from tsystem.learning.experiment_log import log_experiment  # noqa: E402
from tsystem.strategies.plugins import PluginError, load_catalog  # noqa: E402

TYPE = "custom"


def run_plugin(strategy_id: str, root: Path):
    """Runs the backtest of one strategy. Returns (config, result). Raises PluginError / ConfigError / data errors."""
    cfg = load_config(root)
    validate_config(cfg)
    plugin = next((p for p in load_catalog(root) if p.id == strategy_id), None)
    if plugin is None:
        raise PluginError(f"No strategy «{strategy_id}» in the folder strategies/.")
    if not plugin.loadable:
        raise PluginError("The strategy did not pass the checks:\n  - " + "\n  - ".join(plugin.problems))
    function = plugin.signal_function()
    data = {t: load_selection(t, cfg, root) for t in plugin.card["tickers"]}
    components = []
    for t in plugin.card["tickers"]:
        card = {"id": f"{plugin.id}@{t}", "strategy": plugin.id, "type": TYPE, "tickers": [t], "enabled": True,
                "state": "candidate", "params": dict(plugin.card.get("params") or {}),
                "stop_pct": plugin.card.get("stop_pct")}
        components.append(sleeve_component(card, cfg, data, signal_functions={TYPE: function}))
    return cfg, account_backtest(components, cfg, data), plugin


def data_for_chart(ticker: str, cfg, root: Path) -> pd.DataFrame:
    """Prices to draw: only the rows of the selection window (the locked window is never read)."""
    df = load_selection(ticker, cfg, root)
    return df.loc[in_selection_mask(df, cfg)]


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="Backtest of one strategy of the strategies/ folder")
    parser.add_argument("--id", required=True, help="the id of the strategy (the name of its folder)")
    args = parser.parse_args(argv)
    try:
        cfg, r, plugin = run_plugin(args.id, root)
    except (PluginError, ConfigError, FileNotFoundError, DataIntegrityError, KeyError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1
    folder = root / "reports"
    folder.mkdir(exist_ok=True)
    stem = f"strategy_{plugin.id}"
    pd.DataFrame({"equity": r.equity, "cash": r.cash}).to_csv(folder / f"{stem}_equity.csv")
    r.trades.to_csv(folder / f"{stem}_trades.csv", index=False)
    table = metrics_table(r, cfg)
    table.to_csv(folder / f"{stem}_metrics.csv", index=False)
    try:
        page = build_trade_chart(f"{plugin.card['name']}: entries and exits",
                                 {t: data_for_chart(t, cfg, root) for t in plugin.card["tickers"]}, r.trades)
        (folder / f"{stem}_chart.html").write_text(page, encoding="utf-8")
        chart_note = f"; chart reports/{stem}_chart.html"
    except (ChartError, DataIntegrityError, FileNotFoundError) as exc:
        chart_note = ""
        print(f"Note: the chart was not drawn ({exc}).")
    costs = cfg["settings"]["costs"]["cost_per_side_pct"]
    log_experiment(cfg, f"backtest of the strategy {plugin.id} ({plugin.card.get('kind', 'user')})", "selection",
                   f"cost per side {costs}%; fingerprint {plugin.fingerprint[:12]}", "run", f"{len(r.trades)} trades",
                   root=root)
    print(f"Strategy: {plugin.id} — {plugin.card['name']}   tickers: {', '.join(plugin.card['tickers'])}")
    print(f"Period: {r.equity.index[0].date()} → {r.equity.index[-1].date()}   days: {len(r.equity)}")
    print(f"Trades: {len(r.trades)}   total costs: {r.total_costs:,.2f}")
    for m in r.messages:
        print(f"Note: {m}")
    print("\nMetrics:")
    with pd.option_context("display.width", 200, "display.max_colwidth", 70):
        view = table.copy()
        view["value"] = [f"{v:,.3f}" if isinstance(v, float) else v for v in view["value"]]
        print(view.to_string(index=False))
    print(f"\nSaved reports/{stem}_equity.csv, _trades.csv and _metrics.csv{chart_note}; row added to docs/experiments.csv.")
    print("This is NOT a validation: the strategy stays «candidate». The locked window was NOT read.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
