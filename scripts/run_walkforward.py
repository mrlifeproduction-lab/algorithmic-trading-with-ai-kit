"""Walk-forward a parametri fissi (prompt 12.4).

Uso:  python scripts/run_walkforward.py --strategy ID   (oppure --esempio: scheda d'esempio su IWM)
Divide la finestra di selezione in tratti consecutivi e misura la strategia in ciascuno, senza
ricalibrare nulla. Salva reports/walkforward_<ID>.csv e reports/walkforward_<ID>.html.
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
from tsystem.backtest.walkforward import walkforward_test  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import (COLORI, box_avvertenza, box_guida, build_page,  # noqa: E402
                                       figure_to_html, table_to_html)
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def build_html(out: dict, cfg: dict) -> str:
    tab = out["tabella"]
    wf = cfg["settings"]["walkforward"]
    fig, ax = plt.subplots(figsize=(9, 3.2))
    valori = pd.to_numeric(tab["rendimento_netto_pct"], errors="coerce")
    colori = [COLORI["verde"] if e == "superato" else COLORI["grigio"] if e == "non valutabile" else COLORI["navy"]
              for e in tab["esito"]]
    ax.bar([str(d) for d in tab["inizio"]], valori.fillna(0), color=colori)
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_ylabel("rendimento netto del tratto (%)")
    ax.tick_params(axis="x", rotation=45)
    ax.grid(alpha=0.3, axis="y")
    peggiore = out["peggiore"]
    sezioni = [
        ("Cosa stai guardando", box_guida(
            f"Strategia {out['strategia']}. La finestra di selezione è divisa in tratti consecutivi di "
            f"{wf['test_months']} mesi; in ognuno il conto parte dalla sola liquidità e i parametri sono quelli della "
            "scheda, senza ricalibrare nulla. Un tratto è valutabile con almeno "
            f"{wf['min_trades_per_segment']} trade. Verde = superato, blu = non superato, grigio = non valutabile.")),
        ("Esito del cancello G4", table_to_html(pd.DataFrame([{
            "esito": out["esito"], "tratti valutabili": out["valutabili"], "minimo": wf["min_segments"],
            "superati": out["superati"], "superati (%)": out["pct_superati"], "soglia (%)": wf["min_pass_pct"],
            "tratto peggiore": "—" if peggiore is None else
            f"{peggiore['inizio']} → {peggiore['fine']}: {peggiore['rendimento_netto_pct']:.2f}% del conto"}]),
            {"superati (%)": _fmt}, indice=False)),
        ("Rendimento per tratto", figure_to_html(fig, "Rendimento netto di ciascun tratto, costi inclusi.")),
        ("Tratti", table_to_html(tab, {"rendimento_netto_pct": _fmt, "profit_factor": _fmt,
                                       "drawdown_max_pct": _fmt}, indice=False)),
        ("Limiti", box_avvertenza(" ".join(out["note"] + [
            "Pochi trade per tratto significano tanta incertezza. Il walk-forward guarda il passato: non garantisce "
            "nulla sul futuro. Più tentativi si fanno, più è facile trovare per caso un risultato che sembra buono."]))),
    ]
    return build_page(f"Walk-forward — {out['strategia']} — {datetime.now():%Y-%m-%d %H:%M}", sezioni)


def main() -> int:
    parser = argparse.ArgumentParser(description="Walk-forward a parametri fissi")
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
                print(f"La strategia «{args.strategy}» non ha ticker compilati: il walk-forward non si esegue.")
                return 0
        dati = {t: load_selection(t, cfg) for t in scheda["tickers"]}
        out = walkforward_test(scheda, cfg, dati)
    except BacktesterNonCollaudato as exc:
        print(f"ERRORE: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    cartella = RADICE / "reports"
    cartella.mkdir(exist_ok=True)
    out["tabella"].to_csv(cartella / f"walkforward_{out['strategia']}.csv", index=False)
    (cartella / f"walkforward_{out['strategia']}.html").write_text(build_html(out, cfg), encoding="utf-8")
    print(f"Strategia: {out['strategia']}" + ("   (MODALITÀ ESEMPIO)" if args.esempio else ""))
    with pd.option_context("display.width", 200, "display.max_colwidth", 40):
        print(out["tabella"].drop(columns=["nota"]).to_string(index=False))
    print(f"\nTratti valutabili: {out['valutabili']}   superati: {out['superati']} ({out['pct_superati']:.0f}%)")
    if out["peggiore"]:
        p = out["peggiore"]
        print(f"Tratto peggiore: {p['inizio']} → {p['fine']}: {p['rendimento_netto_pct']:.2f}% del conto")
    print(f"ESITO G4: {out['esito']}")
    for n in out["note"]:
        print(f"Nota: {n}")
    print(f"Salvati reports/walkforward_{out['strategia']}.csv e .html.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
