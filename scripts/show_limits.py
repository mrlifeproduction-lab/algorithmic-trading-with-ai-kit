"""Applica i limiti di rischio ai pesi dell'ultima data della finestra di selezione (prompt 10.2).

Uso:  python scripts/show_limits.py --equity 9600 --prev-equity 10000 --peak-equity 10000 [--esempio]
Le posizioni ATTUALI sono considerate vuote (conto di prova appena aperto), salvo --attuali-uguali,
che le pone uguali ai pesi richiesti. Il modulo rischio decide soltanto: non crea file di pausa
e non invia ordini.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "scripts"))

from show_weights import calcola_pesi  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402
from tsystem.risk.limits import apply_limits  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402


def _riga_data(tab, giorno) -> dict[str, float]:
    return {t: float(w) for t, w in tab.loc[giorno].items() if w > 0}


def main() -> int:
    parser = argparse.ArgumentParser(description="Limiti di rischio sui pesi dell'ultima data")
    parser.add_argument("--equity", type=float, required=True, help="valore del conto oggi")
    parser.add_argument("--prev-equity", type=float, required=True, help="valore del conto alla chiusura precedente")
    parser.add_argument("--peak-equity", type=float, required=True, help="massimo storico del conto")
    parser.add_argument("--esempio", action="store_true", help="aggiunge core e satellite di esempio")
    parser.add_argument("--attuali-uguali", action="store_true",
                        help="posizioni attuali uguali ai pesi richiesti (invece che vuote)")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        core, satelliti = load_strategies(cfg)
        calcolo = calcola_pesi(cfg, core, satelliti, args.esempio)
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    if calcolo is None:
        print("Nessun core e nessun satellite attivo nel registro: non ci sono pesi da controllare.")
        print("Scrivi le schede con il prompt 8.1 oppure usa --esempio.")
        return 0
    r, giorno, *_ = calcolo
    richiesti = {"core": _riga_data(r["core"], giorno),
                 "sleeves": {i: _riga_data(t, giorno) for i, t in r["sleeves"].items()}}
    attuali = richiesti if args.attuali_uguali else {"core": {}, "sleeves": {}}
    stato = {"equity_oggi": args.equity, "equity_chiusura_precedente": args.prev_equity,
             "equity_massimo_storico_del_conto": args.peak_equity}
    esito = apply_limits(richiesti, attuali, stato, cfg)

    print(f"Data: {giorno.date()}" + ("   (MODALITÀ ESEMPIO)" if args.esempio else ""))
    m = esito.metrics
    if m["perdita_giornaliera_pct"] is not None:
        print(f"Perdita giornaliera: {m['perdita_giornaliera_pct']:.2f}%   drawdown: {m['drawdown_pct']:.2f}%")
    print(f"Decisione: {esito.decision}")
    print("Pesi richiesti → approvati:")
    for nome, d in [("core", richiesti["core"]), *richiesti["sleeves"].items()]:
        app = esito.approved["core"] if nome == "core" else esito.approved["sleeves"][nome]
        for t, w in d.items():
            print(f"  {nome:<18} {t:<6} {w:.4f} → {app[t]:.4f}")
    if not any([richiesti["core"], *richiesti["sleeves"].values()]):
        print("  nessun peso richiesto (tutto in liquidità)")
    print("Motivi:" if esito.reasons else "Motivi: nessun limite applicato.")
    for codice, testo in esito.reasons:
        print(f"  [{codice}] {testo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
