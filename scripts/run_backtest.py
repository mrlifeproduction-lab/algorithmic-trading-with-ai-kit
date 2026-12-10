"""Backtest dei componenti attivi sulla finestra di selezione (prompt 11.1).

Uso:  python scripts/run_backtest.py [--esempio]
Componenti: il core (se ha engine e safe) e i satelliti con enabled: true. Se mancano tutti,
si procede dal prompt 13.1 (ricerca del core). --esempio usa il core e il satellite di esempio
del libro (valori ESEMPIO). I dati del riscaldamento servono solo ai segnali: il conto parte dal
primo giorno della finestra di selezione.
Salva reports/backtest_equity.csv, reports/backtest_trades.csv e reports/backtest_metrics.csv,
stampa la tabella delle metriche (prompt 11.2) e aggiunge una riga a docs/experiments.csv.
ATTENZIONE: finché il collaudo (prompt 11.3) non è superato, questi numeri non sono affidabili.
"""
from __future__ import annotations

import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "scripts"))

from show_weights import calcola_pesi  # noqa: E402
from tsystem.backtest.engine import Component, run_backtest  # noqa: E402
from tsystem.backtest.metrics import metrics_table  # noqa: E402
from tsystem.config.config import ConfigError, fingerprint, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, in_selection_mask  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402


def esegui(cfg: dict, esempio: bool):
    """Costruisce i componenti e lancia il backtest. Restituisce (risultato, componenti) o None."""
    core, satelliti = load_strategies(cfg)
    calcolo = calcola_pesi(cfg, core, satelliti, esempio)
    if calcolo is None:
        return None
    r, _, ct, dati, _, schede_sat = calcolo
    componenti = []
    if ct is not None:
        componenti.append(Component("core", r["core"], None))
    stop = {s["id"]: s.get("stop_pct") for s in schede_sat}
    for ident, pesi in r["sleeves"].items():
        componenti.append(Component(ident, pesi, stop[ident]))
    tickers = {t for c in componenti for t in c.weights.columns}
    riferimento = dati[sorted(tickers)[0]]
    maschera = in_selection_mask(riferimento, cfg)
    inizio, fine = riferimento.index[maschera][0], riferimento.index[maschera][-1]
    risultato = run_backtest(componenti, {t: dati[t] for t in tickers}, cfg, start=inizio, end=fine)
    return risultato, componenti


def registra_tentativo(cfg: dict, esempio: bool, n_trade: int) -> None:
    """Aggiunge una riga a docs/experiments.csv: anche un backtest è un tentativo."""
    percorso = RADICE / "docs" / "experiments.csv"
    with percorso.open(encoding="utf-8") as f:
        nuovo_id = len(list(csv.reader(f)))
    costi = cfg["settings"]["costs"]["cost_per_side_pct"]
    with percorso.open("a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow([nuovo_id, datetime.now().isoformat(timespec="seconds"),
                                "backtest dei componenti attivi" + (" (esempio)" if esempio else ""), "selezione",
                                f"costo per lato {costi}%", fingerprint(cfg, RADICE), "eseguito", f"{n_trade} trade"])


def main() -> int:
    parser = argparse.ArgumentParser(description="Backtest sulla finestra di selezione")
    parser.add_argument("--esempio", action="store_true", help="usa core e satellite di esempio")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        esito = esegui(cfg, args.esempio)
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    if esito is None:
        print("Nessun componente da simulare: il core non ha ancora motore e rifugio e nessun satellite è attivo.")
        print("Si procede dal prompt 13.1 (ricerca del core). Per vedere il motore in azione: --esempio.")
        return 0
    r, componenti = esito
    cartella = RADICE / "reports"
    cartella.mkdir(exist_ok=True)
    pd.DataFrame({"equity": r.equity, "liquidita": r.cash}).to_csv(cartella / "backtest_equity.csv")
    r.trades.to_csv(cartella / "backtest_trades.csv", index=False)
    tabella = metrics_table(r, cfg)
    tabella.to_csv(cartella / "backtest_metrics.csv", index=False)
    registra_tentativo(cfg, args.esempio, len(r.trades))
    print(f"Componenti: {', '.join(c.id for c in componenti)}" + ("   (MODALITÀ ESEMPIO)" if args.esempio else ""))
    print(f"Periodo: {r.equity.index[0].date()} → {r.equity.index[-1].date()}   giorni: {len(r.equity)}")
    print(f"Trade: {len(r.trades)}   costi totali: {r.total_costs:,.2f}   ordini pendenti: {len(r.pending_orders)}")
    for m in r.messages:
        print(f"Nota: {m}")
    colonne = ["data_entrata", "data_uscita", "componente", "ticker", "azioni", "prezzo_entrata",
               "prezzo_uscita", "motivo_uscita"]
    with pd.option_context("display.width", 160):
        print("\nPrimi 10 trade:")
        print(r.trades[colonne].head(10).to_string(index=False) if len(r.trades) else "  nessuno")
    print("\nMetriche:")
    with pd.option_context("display.width", 200, "display.max_colwidth", 70):
        vista = tabella.copy()
        vista["valore"] = [f"{v:,.3f}" if isinstance(v, float) else v for v in vista["valore"]]
        print(vista.to_string(index=False))
    print("\nSalvati reports/backtest_equity.csv, backtest_trades.csv e backtest_metrics.csv; "
          "riga aggiunta a docs/experiments.csv.")
    print("Backtester NON ancora collaudato (prompt 11.3): non trarre conclusioni da questi numeri.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
