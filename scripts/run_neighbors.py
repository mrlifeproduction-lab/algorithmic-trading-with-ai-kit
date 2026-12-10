"""Test dei vicini su una strategia del registro (prompt 12.2).

Uso:  python scripts/run_neighbors.py --strategy ID [--esempio]
Cambia UN parametro alla volta del ±neighbors.step_pct% e controlla se il risultato regge
(«collina») o crolla («picco»). Dati: store.load_selection (mai la finestra bloccata).
Salva reports/neighbors_<ID>.csv e reports/neighbors_<ID>.html; ogni vicino è registrato in
docs/experiments.csv. Richiede il collaudo del backtester (prompt 11.3).
--esempio: usa la scheda di esempio del libro su IWM (dip_buy, valori ESEMPIO, non una scelta)
per vedere il test in azione quando nel registro non ci sono ancora ticker compilati.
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

from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.backtest.validation import neighbors_test  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import (COLORI, box_avvertenza, box_guida, build_page,  # noqa: E402
                                       figure_to_html, table_to_html)
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

ESEMPIO = {"id": "esempio_dip_buy_IWM", "type": "dip_buy", "tickers": ["IWM"], "stop_pct": 5,
           "enabled": False, "state": "candidata",
           "params": {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10}}


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def build_html(out: dict, cfg: dict) -> str:
    tab = out["tabella"]
    sezioni = [("Cosa stai guardando", box_guida(
        f"Strategia {out['strategia']}. Ogni riga è un backtest sulla finestra di selezione, costi inclusi: la "
        "prima riga è la scheda così com'è (base), le altre cambiano UN parametro alla volta del "
        f"±{cfg['settings']['neighbors']['step_pct']}%. «Collina»: i vicini danno risultati simili, il risultato "
        "non dipende da un valore magico. «Picco»: il risultato vale solo per quel valore esatto, quasi certamente "
        "un caso. «Collina» NON è una garanzia."))]
    sezioni.append(("Esito", table_to_html(pd.DataFrame([{
        "esito": out["esito"], "vicini che superano le 7 verifiche (%)": out["pct_vicini_superati"],
        "soglia (%)": out["soglie"]["min_pass_pct"],
        "mediana rendimento/drawdown dei vicini (% della base)": out["mediana_rapporto_pct"],
        "soglia (% della base)": out["soglie"]["min_median_ratio_pct"], "tentativi registrati": out["tentativi"]}]),
        {c: _fmt for c in ["vicini che superano le 7 verifiche (%)",
                           "mediana rendimento/drawdown dei vicini (% della base)"]}, indice=False)))
    sezioni.append(("Base e vicini", table_to_html(tab, {"rendimento_drawdown": _fmt}, indice=False)))
    sezioni.append(("Sette verifiche della base", table_to_html(out["verifiche_base"], {"valore": _fmt}, indice=False)))
    grafici = ""
    for nome in [p for p in tab["parametro"].unique() if p != "(base)"]:
        righe = tab[tab["parametro"] == nome]
        base_val = None
        valori = list(righe["valore"])
        fig, ax = plt.subplots(figsize=(6, 3))
        ax.plot(valori, righe["rendimento_drawdown"], "o-", color=COLORI["azzurro"], label="vicini")
        base_val = (righe["valore"].iloc[0] + righe["valore"].iloc[-1]) / 2 if len(righe) > 1 else None
        if base_val is not None:
            ax.scatter([base_val], [tab.iloc[0]["rendimento_drawdown"]], color=COLORI["navy"], s=80, zorder=3,
                       label="base")
        ax.set_xlabel(nome)
        ax.set_ylabel("rendimento/drawdown")
        ax.grid(alpha=0.3)
        ax.legend()
        grafici += figure_to_html(fig, f"Rendimento/drawdown al variare di «{nome}»; il punto scuro è la base "
                                       "(posizione indicativa a metà tra i vicini). Una collina è piatta; un picco "
                                       "crolla appena ci si sposta.")
    if grafici:
        sezioni.append(("Grafici", grafici))
    note = out["note"] + ["Più tentativi si fanno, più è facile trovare per caso un risultato che sembra buono."]
    sezioni.append(("Limiti", box_avvertenza(" ".join(note))))
    return build_page(f"Test dei vicini — {out['strategia']} — {datetime.now():%Y-%m-%d %H:%M}", sezioni)


def main() -> int:
    parser = argparse.ArgumentParser(description="Test dei vicini")
    parser.add_argument("--strategy", help="id della strategia nel registro")
    parser.add_argument("--esempio", action="store_true", help="scheda di esempio del libro su IWM")
    args = parser.parse_args()
    if not args.strategy and not args.esempio:
        parser.error("indica --strategy ID oppure --esempio")
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        if args.esempio:
            scheda = ESEMPIO
        else:
            _, satelliti = load_strategies(cfg)
            trovate = [s.info for s in satelliti if s.info["id"] == args.strategy]
            if not trovate:
                print(f"ERRORE: la strategia «{args.strategy}» non è nel registro (config/strategies.yaml).")
                return 1
            scheda = trovate[0]
            if not scheda.get("tickers"):
                print(f"La strategia «{args.strategy}» non ha ticker compilati: il test dei vicini non si esegue. "
                      "I ticker si compilano dopo l'abbinamento (prompt 8.2).")
                return 0
        dati = {t: load_selection(t, cfg) for t in scheda["tickers"]}
        out = neighbors_test(scheda, cfg, dati)
    except BacktesterNonCollaudato as exc:
        print(f"ERRORE: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    cartella = RADICE / "reports"
    cartella.mkdir(exist_ok=True)
    out["tabella"].to_csv(cartella / f"neighbors_{out['strategia']}.csv", index=False)
    (cartella / f"neighbors_{out['strategia']}.html").write_text(build_html(out, cfg), encoding="utf-8")
    print(f"Strategia: {out['strategia']}" + ("   (MODALITÀ ESEMPIO)" if args.esempio else ""))
    with pd.option_context("display.width", 160):
        print(out["tabella"].to_string(index=False))
    print(f"\nVicini che superano tutte le 7 verifiche: {out['pct_vicini_superati']:.0f}% "
          f"(soglia {out['soglie']['min_pass_pct']}%)")
    print(f"Mediana rendimento/drawdown dei vicini: {out['mediana_rapporto_pct']:.0f}% della base "
          f"(soglia {out['soglie']['min_median_ratio_pct']}%)")
    print(f"ESITO: {out['esito']}   tentativi registrati: {out['tentativi']}")
    for n in out["note"]:
        print(f"Nota: {n}")
    print(f"Salvati reports/neighbors_{out['strategia']}.csv e .html.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
