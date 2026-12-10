"""Stress dei costi (prompt 12.6).

Uso:  python scripts/run_stress.py --strategy ID   (oppure --esempio: scheda d'esempio su IWM)
Ripete il backtest con i costi moltiplicati per stress.multipliers e stima il costo di pareggio.
Salva reports/stress_<ID>.csv e reports/stress_<ID>.html.
"""
from __future__ import annotations

import argparse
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
from tsystem.backtest.stress import cost_stress_test  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import (COLORI, box_avvertenza, box_guida, build_page,  # noqa: E402
                                       figure_to_html, table_to_html)
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def build_html(out: dict) -> str:
    tab = out["tabella"]
    fig, ax = plt.subplots(figsize=(8, 3.2))
    ax.plot(tab["moltiplicatore"], tab["rendimento_netto_pct"], "o-", color=COLORI["navy"])
    ax.axhline(0, color="black", linewidth=0.8)
    if isinstance(out["pareggio_moltiplicatore"], float):
        ax.axvline(out["pareggio_moltiplicatore"], color=COLORI["verde"], linestyle="--", label="costo di pareggio")
        ax.legend()
    ax.set_xlabel("moltiplicatore dei costi")
    ax.set_ylabel("rendimento netto (%)")
    ax.grid(alpha=0.3)
    pareggio = out["pareggio_moltiplicatore"]
    sezioni = [
        ("Cosa stai guardando", box_guida(
            f"Strategia {out['strategia']}: lo stesso backtest ripetuto con i costi moltiplicati. Il costo di "
            f"partenza è {out['soglie']['cost_per_side_pct']}% per lato (valore di esempio: confrontalo con il costo "
            "reale del tuo broker, da verificare alla data di uso). Il numero di trade dovrebbe restare uguale: i "
            "costi non cambiano i segnali.")),
        ("Esito del cancello G3", table_to_html(pd.DataFrame([{
            "esito": out["esito"], "moltiplicatore del cancello": out["soglie"]["gate_multiplier"],
            "motivo": out["motivo"],
            "costo di pareggio (moltiplicatore)": _fmt(pareggio),
            "costo di pareggio (% per lato)": _fmt(out["pareggio_costo_per_lato_pct"]),
            "stesso numero di trade": out["stessi_trade"]}]), indice=False)),
        ("Rendimento al variare dei costi", figure_to_html(fig, "Rendimento netto per moltiplicatore dei costi.")),
        ("Tabella", table_to_html(tab, {c: _fmt for c in ["costi_totali", "rendimento_netto_pct", "profit_factor",
                                                          "rendimento_drawdown", "costo_per_lato_pct"]},
                                  indice=False)),
        ("Limiti", box_avvertenza(out["nota"] + " I costi reali non sono costanti: per questo si testano più "
                                  "multipli. Più tentativi si fanno, più è facile trovare per caso un risultato che "
                                  "sembra buono.")),
    ]
    return build_page(f"Stress dei costi — {out['strategia']} — {datetime.now():%Y-%m-%d %H:%M}", sezioni)


def main() -> int:
    parser = argparse.ArgumentParser(description="Stress dei costi")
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
                print(f"La strategia «{args.strategy}» non ha ticker compilati: lo stress dei costi non si esegue.")
                return 0
        out = cost_stress_test(scheda, cfg, {t: load_selection(t, cfg) for t in scheda["tickers"]})
    except BacktesterNonCollaudato as exc:
        print(f"ERRORE: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    cartella = RADICE / "reports"
    cartella.mkdir(exist_ok=True)
    out["tabella"].to_csv(cartella / f"stress_{out['strategia']}.csv", index=False)
    (cartella / f"stress_{out['strategia']}.html").write_text(build_html(out), encoding="utf-8")
    print(f"Strategia: {out['strategia']}" + ("   (MODALITÀ ESEMPIO)" if args.esempio else ""))
    with pd.option_context("display.width", 200):
        print(out["tabella"].to_string(index=False))
    print(f"Costo di pareggio: {_fmt(out['pareggio_moltiplicatore'])} (moltiplicatore) = "
          f"{_fmt(out['pareggio_costo_per_lato_pct'])} (% per lato) — {out['nota']}")
    print(f"ESITO G3: {out['esito']} ({out['motivo']})")
    print(f"Salvati reports/stress_{out['strategia']}.csv e .html.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
