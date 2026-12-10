"""Costruisce la griglia strategia–asset (prompt 8.2).

Uso:  python scripts/build_pairing.py [--esempio]
Salva reports/pairing.csv e docs/abbinamenti.md e aggiunge a docs/experiments.csv una riga
per ogni abbinamento da testare. NON modifica config/strategies.yaml: i ticker si scrivono
nelle schede solo dopo la tua conferma.
--esempio usa i due satelliti di esempio del libro e mostra soltanto la tabella, senza
scrivere nulla in docs/.
"""
from __future__ import annotations

import argparse
import copy
import csv
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.analysis.pairing import build_pairing  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

ESEMPI = [
    {"id": "esempio_dip_buy", "type": "dip_buy", "tickers": [], "stop_pct": 5, "enabled": False,
     "state": "candidata",
     "params": {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10}},
    {"id": "esempio_breakout", "type": "breakout", "tickers": [], "stop_pct": 8, "enabled": False,
     "state": "candidata", "params": {"breakout_lookback": 50, "exit_lookback": 20, "trend_sma": 200}},
]
DA_TESTARE = ("compatibile", "debole")


def scrivi_markdown(tabella: pd.DataFrame, percorso: Path) -> None:
    righe = ["# Abbinamenti strategia–asset", "",
             f"Creato il {datetime.now():%Y-%m-%d %H:%M}.", "",
             "Regole usate: un satellite dip_buy è compatibile con gli asset che nello studio «rimbalzano dopo un "
             "calo rapido», un breakout con quelli che «continuano dopo un nuovo massimo»; «dati insufficienti» è "
             "sempre escluso; il benchmark non è candidato salvo indicazione; oltre il limite di tentativi restano i "
             "rapporti più alti. **L'abbinamento non prova nulla**: restringe soltanto i tentativi.", "",
             "| Strategia | Ticker | Compatibilità | Etichetta | Eventi | Rapporto | Motivo |",
             "|---|---|---|---|---|---|---|"]
    for _, r in tabella.iterrows():
        eventi = "—" if pd.isna(r["eventi"]) else str(int(r["eventi"]))
        rapporto = "—" if pd.isna(r["rapporto"]) else f"{r['rapporto']:.2f}"
        righe.append(f"| {r['strategia']} | {r['ticker']} | {r['compatibilita']} | {r['etichetta']} | "
                     f"{eventi} | {rapporto} | {r['motivo']} |")
    percorso.write_text("\n".join(righe) + "\n", encoding="utf-8")


def registra(tabella: pd.DataFrame, cfg: dict) -> int:
    percorso = RADICE / "docs" / "experiments.csv"
    with percorso.open(encoding="utf-8") as f:
        prossimo = len(list(csv.reader(f)))
    parametri = {s["id"]: s.get("params", {}) for s in cfg["strategies"].get("sleeves") or []}
    nuove = tabella[tabella["compatibilita"].isin(DA_TESTARE)]
    with percorso.open("a", encoding="utf-8", newline="") as f:
        scrittore = csv.writer(f)
        for i, (_, r) in enumerate(nuove.iterrows()):
            p = "; ".join(f"{k}={v}" for k, v in parametri.get(r["strategia"], {}).items())
            scrittore.writerow([prossimo + i, datetime.now().isoformat(timespec="seconds"),
                                f"{r['strategia']}+{r['ticker']}", "nessuna", p, "", "da testare", r["compatibilita"]])
    return len(nuove)


def main() -> int:
    parser = argparse.ArgumentParser(description="Griglia strategia–asset")
    parser.add_argument("--esempio", action="store_true", help="usa i satelliti di esempio, senza scrivere in docs/")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        if args.esempio:
            cfg = copy.deepcopy(cfg)
            cfg["strategies"] = {**(cfg["strategies"] or {}), "sleeves": ESEMPI}
        load_strategies(cfg)
        tabella = build_pairing(cfg, radice=RADICE)
    except (ConfigError, RegistryError, FileNotFoundError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    if tabella.empty:
        print("Nessun satellite nel registro: scrivi prima una scheda con il prompt 8.1 (oppure usa --esempio).")
        return 0
    with pd.option_context("display.width", 180, "display.max_colwidth", 60):
        print(tabella.drop(columns=["motivo"]).to_string(index=False))
    if args.esempio:
        print("\nModalità esempio: nulla è stato scritto in reports/ o docs/.")
        return 0
    tabella.to_csv(RADICE / "reports" / "pairing.csv", index=False)
    scrivi_markdown(tabella, RADICE / "docs" / "abbinamenti.md")
    n = registra(tabella, cfg)
    print(f"\nSalvati reports/pairing.csv e docs/abbinamenti.md; {n} righe «da testare» in docs/experiments.csv.")
    proposti = tabella[tabella["compatibilita"].isin(DA_TESTARE)].groupby("strategia")["ticker"].apply(list)
    print("Ticker proposti per ogni satellite (da confermare prima di scriverli in strategies.yaml):")
    for strategia, ticker in proposti.items():
        print(f"  {strategia}: {', '.join(ticker)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
