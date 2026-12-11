"""The full account (prompt 13.3).

Usage:
  python scripts/run_account.py --window selection          account report on the selection window
  python scripts/run_account.py --criterion                 writes docs/lock_criteria_account.md (then: approval)
  python scripts/run_account.py --window lock --approved    ONE read of the lock window for the account
Saves reports/account.html and reports/account_metrics.csv and adds a row to docs/experiments.csv.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import DataIntegrityError, LockNotEnabledError  # noqa: E402
from tsystem.learning.experiment_log import log_experiment  # noqa: E402
from tsystem.monitoring.report import build_page, figure_to_html, guide_box, table_to_html, warning_box  # noqa: E402
from tsystem.portfolio import account as ac  # noqa: E402
from tsystem.portfolio.allocation import EmptyAccount  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402


def _fmt(v):
    if isinstance(v, float):
        return f"{v:,.0f}" if v.is_integer() else f"{v:,.3f}"
    return str(v)


def _charts(rep: ac.AccountReport) -> str:
    curves = {"account": rep.result.equity}
    curves |= {name: r.equity for name, r in rep.benchmarks.items() if r is not None}
    fig, (a, b) = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
    for name, eq in curves.items():
        a.plot(eq.index, eq.values, label=name)
        b.plot(eq.index, (eq / eq.cummax() - 1) * 100, label=name)
    a.set_ylabel("equity")
    b.set_ylabel("drawdown %")
    a.legend()
    fig.tight_layout()
    return figure_to_html(fig, "Equity and drawdown of the account compared with the benchmarks at the same exposure.")


def write_report(rep: ac.AccountReport, cfg: dict, lock_outcome: tuple[str, str] | None = None) -> None:
    bench = pd.DataFrame([{"who": name, "net_return_pct": float(r.equity.iloc[-1] / r.initial_capital * 100 - 100),
                           "max_drawdown_pct": float((r.equity / r.equity.cummax() - 1).min() * 100),
                           "return_drawdown": ac.return_drawdown(r, cfg)}
                          for name, r in [("account", rep.result), *rep.benchmarks.items()] if r is not None])
    sections = [
        ("What you are looking at", guide_box(
            f"Backtest of the full account on the «{rep.window}» window, costs included (cost per side "
            f"{cfg['settings']['costs']['cost_per_side_pct']}%). It is the past with example costs: it is not the "
            "return you will get and it is not a promise.")),
        ("Composition", table_to_html(pd.DataFrame({"component": rep.result.pnl_by_component.columns}),
                                      index=False)),
        ("Metrics", table_to_html(rep.metrics, {"value": _fmt}, index=False)),
        ("Comparison with the benchmarks", table_to_html(bench, {c: _fmt for c in bench.columns}, index=False)
         + _charts(rep)),
        ("Contributions", table_to_html(rep.contributions, {c: _fmt for c in ("profit", "share_pct")}, index=False)),
        ("Correlations of the daily profits", table_to_html(rep.correlations.round(3))),
        ("Small account", guide_box("Entry orders that would not open because of whole shares or minimum value "
                                    "(closing price of the decision day: approximation).")
         + table_to_html(rep.small_account, {c: _fmt for c in rep.small_account.columns}, index=False)),
        ("Interventions of the risk layer", guide_box(
            f"{len(rep.risk_interventions)} days with an intervention; iterated passes: {rep.iterations}"
            + ("" if rep.converged else " (maximum reached without convergence)") + ".")
         + (table_to_html(rep.risk_interventions.groupby(["decision", "reasons"]).size()
                          .reset_index(name="days"), index=False) if len(rep.risk_interventions) else "")),
    ]
    if lock_outcome:
        sections.append(("Lock window", warning_box(f"Outcome: {lock_outcome[0]} — {lock_outcome[1]}")))
    sections.append(("Limits and warnings", warning_box(
        " ".join(rep.notes) + f" Reads of the lock window («one look» reads) in total: "
        f"{lock_summary(cfg)['reads']}.")))
    folder = ROOT / "reports"
    folder.mkdir(exist_ok=True)
    rep.metrics.to_csv(folder / "account_metrics.csv", index=False)
    (folder / "account.html").write_text(build_page("The full account", sections), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="The full account (prompt 13.3)")
    parser.add_argument("--window", choices=["selection", "lock"], default="selection")
    parser.add_argument("--criterion", action="store_true", help="writes docs/lock_criteria_account.md")
    parser.add_argument("--approved", action="store_true", help="your «go ahead» on the criterion (for --window lock)")
    args = parser.parse_args()
    try:
        cfg = load_config(ROOT)
        validate_config(cfg)
        if args.criterion:
            path = ac.write_criterion()
            print(path.read_text(encoding="utf-8"))
            print("STOP HERE: the lock window is read only after your «go ahead» "
                  "(--window lock --approved).")
            return 0
        if args.window == "lock":
            if not args.approved:
                print("Reading the lock window for the account requires your «go ahead» on the criterion: "
                      "run again with --approved.")
                return 1
            out = ac.read_lock_once(cfg)
            write_report(out["report"], cfg, (out["outcome"], out["reason"]))
            with (ROOT / "docs" / "validation.md").open("a", encoding="utf-8") as f:
                f.write(f"| {pd.Timestamp.now().isoformat(timespec='seconds')} | account | {out['outcome']} | G6 | "
                        f"{out['reason']} | — |\n")
            print(f"Account OUTCOME (lock window): {out['outcome']} — {out['reason']}")
            print(f"«One look» reads in total: {lock_summary(cfg)['reads']}.")
            return 0
        rep = ac.run_account(cfg, window="selection")
        write_report(rep, cfg)
        log_experiment(cfg, "account", "selection", ac.params_fingerprint(cfg)[:200], "run",
                       f"limit passes {rep.iterations}")
        print(rep.metrics.to_string(index=False))
        print("\n" + rep.contributions.to_string(index=False))
        print("\n" + rep.small_account.to_string(index=False))
        print("\n".join(rep.notes))
        print("Report: reports/account.html")
        return 0
    except EmptyAccount as exc:
        print(f"{exc} No report to generate: an active core or sleeve is needed first.")
        return 0
    except (BacktesterNotValidated, ConfigError, RegistryError, LockLedgerError, LockNotEnabledError,
            DataIntegrityError, FileNotFoundError, FileExistsError, ValueError, KeyError,
            NotImplementedError) as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
