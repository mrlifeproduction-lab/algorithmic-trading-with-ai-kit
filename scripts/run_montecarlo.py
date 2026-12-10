"""Monte Carlo sui trade (prompt 12.5).

Uso:  python scripts/run_montecarlo.py --strategy ID   (oppure --esempio: scheda d'esempio su IWM)
Salva reports/montecarlo_<ID>.json e reports/montecarlo_<ID>.html. Stesso seme, stesso risultato.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "scripts"))

from run_neighbors import ESEMPIO  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.backtest.montecarlo import montecarlo_test  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import (COLORI, box_avvertenza, box_guida, build_page,  # noqa: E402
                                       figure_to_html, table_to_html)
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

CHIAVI = ["dd_mediana", "dd_p95", "dd_massimo", "positivi_pct", "finale_p5", "finale_p50", "finale_p95"]


def riepilogo(out: dict) -> dict:
    sim = out["sim"] or {}
    return {"strategia": out["strategia"], "esito": out["esito"], "n_trade": out["n_trade"],
            "drawdown_backtest_pct": out["dd_backtest"], "peggior_drawdown_testato_pct": out["peggior_dd_testato"],
            **{k: sim.get(k) for k in CHIAVI}, "soglie": out["soglie"], "n_runs": out["n_runs"], "seed": out["seed"],
            "ipotesi": out["ipotesi"]}


def build_html(out: dict) -> str:
    sezioni = [("Cosa stai guardando", box_guida(
        f"Strategia {out['strategia']}: {out['n_trade']} trade della finestra di selezione rimescolati "
        f"{out['n_runs']} volte (seme {out['seed']}). Simulazione 1: stessi trade in ordine diverso → distribuzione "
        "del drawdown massimo. Simulazione 2: trade estratti a caso con reinserimento → distribuzione del "
        "rendimento finale. Il drawdown del backtest è solo l'ordine che è capitato."))]
    r = riepilogo(out)
    sezioni.append(("Esito del cancello G5", table_to_html(pd.DataFrame([{k: r[k] for k in [
        "esito", "n_trade", "drawdown_backtest_pct", "dd_p95", "peggior_drawdown_testato_pct", "positivi_pct"]}]),
        {k: (lambda v: "—" if v is None else f"{v:,.2f}") for k in
         ["drawdown_backtest_pct", "dd_p95", "peggior_drawdown_testato_pct", "positivi_pct"]}, indice=False)))
    if out["sim"]:
        sim = out["sim"]
        fig, ax = plt.subplots(figsize=(8, 3))
        ax.hist(-sim["drawdown_pct"], bins=40, color=COLORI["azzurro"])
        ax.axvline(out["dd_backtest"], color=COLORI["navy"], linewidth=2, label="backtest")
        ax.axvline(sim["dd_p95"], color=COLORI["verde"], linestyle="--", linewidth=2, label="95° percentile")
        ax.set_xlabel("drawdown massimo (%, valore assoluto)")
        ax.legend()
        sezioni.append(("Drawdown (simulazione 1)", figure_to_html(fig, "Drawdown massimo per ciascun ordine dei trade.")))
        fig, ax = plt.subplots(figsize=(8, 3))
        ax.hist(sim["finali_bootstrap_pct"], bins=40, color=COLORI["azzurro"])
        ax.axvline(0, color="black", linewidth=1)
        ax.set_xlabel("rendimento finale (%)")
        sezioni.append(("Rendimento finale (simulazione 2)", figure_to_html(fig, "Rendimento finale dei campioni.")))
    sezioni.append(("Ipotesi e limiti", box_avvertenza(
        out["ipotesi"] + " La simulazione non crea informazione che non c'è: con pochi trade dice poco.")))
    return build_page(f"Monte Carlo — {out['strategia']} — {datetime.now():%Y-%m-%d %H:%M}", sezioni)


def main() -> int:
    parser = argparse.ArgumentParser(description="Monte Carlo sui trade")
    gruppo = parser.add_mutually_exclusive_group(required=True)
    gruppo.add_argument("--strategy", help="id della strategia")
    gruppo.add_argument("--esempio", action="store_true", help="scheda di esempio del libro su IWM")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        if args.esempio:
            scheda = ESEMPIO
        else:
            _, satelliti = load_strategies(cfg)
            trovate = [s.info for s in satelliti if s.info["id"] == args.strategy]
            if not trovate:
                print(f"ERRORE: la strategia «{args.strategy}» non è nel registro.")
                return 1
            scheda = trovate[0]
            if not scheda.get("tickers"):
                print(f"La strategia «{args.strategy}» non ha ticker compilati: il Monte Carlo non si esegue.")
                return 0
        out = montecarlo_test(scheda, cfg, {t: load_selection(t, cfg) for t in scheda["tickers"]})
    except BacktesterNonCollaudato as exc:
        print(f"ERRORE: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    cartella = RADICE / "reports"
    cartella.mkdir(exist_ok=True)
    r = riepilogo(out)
    (cartella / f"montecarlo_{out['strategia']}.json").write_text(json.dumps(r, indent=2, ensure_ascii=False),
                                                                encoding="utf-8")
    (cartella / f"montecarlo_{out['strategia']}.html").write_text(build_html(out), encoding="utf-8")
    print(f"Strategia: {out['strategia']}" + ("   (MODALITÀ ESEMPIO)" if args.esempio else ""))
    for k, v in r.items():
        if k not in ("ipotesi",):
            print(f"  {k}: {f'{v:,.3f}' if isinstance(v, float) else v}")
    print(f"Ipotesi: {out['ipotesi']}")
    print(f"Salvati reports/montecarlo_{out['strategia']}.json e .html.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
