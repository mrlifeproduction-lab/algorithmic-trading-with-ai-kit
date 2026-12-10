"""Mostra i pesi e le azioni all'ultima data della finestra di selezione (prompt 10.1).

Uso:  python scripts/show_weights.py [--equity 10000] [--esempio]
Usa solo le strategie con enabled: true. --esempio aggiunge il core e un satellite dip_buy di
esempio del libro (valori ESEMPIO, non raccomandazioni) per vedere il calcolo in azione.
I pesi qui sono didattici: la fonte unica dei pesi operativi arriverà con i prompt 13.3 e 15.1.
"""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.analysis.regimes import regime_table  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.portfolio.sizing import target_weights, to_shares  # noqa: E402
from tsystem.signals.rules import core_target  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

ESEMPIO_SATELLITE = {"id": "esempio_dip_buy", "type": "dip_buy", "tickers": ["IWM", "DIA"], "stop_pct": 5,
                     "enabled": False, "state": "candidata",
                     "params": {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200,
                                "max_hold_days": 10}}


def calcola_pesi(cfg: dict, core, satelliti: list, esempio: bool):
    """Pesi richiesti all'ultima data della finestra di selezione (usata anche da show_limits.py).

    Restituisce (risultato di target_weights, data, target del core, dati, regimi, schede dei
    satelliti) oppure None se non c'è nulla da calcolare.
    """
    from tsystem.strategies.sleeves import FUNZIONI_SEGNALE
    attivi = [s for s in satelliti if s.info.get("enabled")]
    cfg_calc = copy.deepcopy(cfg)
    u = cfg["settings"]["universe"]
    if esempio:
        scheda = dict(cfg_calc["strategies"].get("core") or {"state": "candidata", "trend_sma": 200})
        # in modalità esempio, motore e rifugio non ancora scelti (13.1) = primi candidati dell'universo
        scheda["engine"] = scheda.get("engine") or u["engine_candidates"][0]
        scheda["safe"] = scheda.get("safe") or u["safe_candidates"][0]
        cfg_calc["strategies"]["core"] = scheda
        cfg_calc["strategies"]["sleeves"] = [*(cfg["strategies"].get("sleeves") or []), ESEMPIO_SATELLITE]
    scheda_core = (cfg_calc["strategies"] or {}).get("core")
    schede_sat = [s.info for s in attivi] + ([ESEMPIO_SATELLITE] if esempio else [])
    if scheda_core is not None and not (scheda_core.get("engine") and scheda_core.get("safe")):
        print("Nota: il core non ha ancora motore e rifugio (si scelgono nel prompt 13.1): resta in liquidità.")
        scheda_core = None
    if scheda_core is None and not schede_sat:
        return None
    dati: dict[str, pd.DataFrame] = {}

    def carica(t: str) -> pd.DataFrame:
        if t not in dati:
            dati[t] = load_selection(t, cfg)
        return dati[t]

    ct = None
    if scheda_core is not None:
        ct = core_target(carica(scheda_core["engine"]), carica(scheda_core["safe"]), cfg_calc)
    segnali = {s["id"]: {t: FUNZIONI_SEGNALE[s["type"]](carica(t), s["params"]) for t in s["tickers"]}
               for s in schede_sat}
    regimi = {t: regime_table(df, cfg) for t, df in dati.items()}
    r = target_weights(ct, segnali, regimi, cfg_calc)
    return r, r["aggregate"].index.max(), ct, dati, regimi, schede_sat


def main() -> int:
    parser = argparse.ArgumentParser(description="Pesi e azioni all'ultima data di selezione")
    parser.add_argument("--equity", type=float, default=None, help="valore del conto di prova")
    parser.add_argument("--esempio", action="store_true", help="aggiunge core e satellite di esempio")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        core, satelliti = load_strategies(cfg)
    except (ConfigError, RegistryError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    equity = args.equity if args.equity is not None else float(cfg["settings"]["account"]["starting_capital"])
    try:
        calcolo = calcola_pesi(cfg, core, satelliti, args.esempio)
    except (FileNotFoundError, DataIntegrityError, KeyError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    if calcolo is None:
        print("Nessuna strategia attiva nel registro (le schede di esempio sono disattivate): tutto in liquidità.")
        print("Usa --esempio per vedere il calcolo, oppure attiva una strategia dopo i test (capitoli 11-13).")
        return 0
    r, giorno, ct, dati, regimi, schede_sat = calcolo
    print(f"Data: {giorno.date()}   conto di prova: {equity:,.0f}" + ("   (MODALITÀ ESEMPIO)" if args.esempio else ""))
    if ct is not None:
        riga = ct.loc[giorno]
        print(f"Core: target «{riga['target']}», valido: {bool(riga['valid'])}")
    else:
        print("Core: nessuno nel registro.")
    if not schede_sat:
        print("Nessun satellite attivo (enabled: true) nel registro.")
    righe = []
    for nome, tab in [("core", r["core"]), *r["sleeves"].items()]:
        for ticker, peso in tab.loc[giorno].items():
            if peso > 0:
                righe.append({"componente": nome, "ticker": ticker, "peso": round(float(peso), 4),
                              "fattore_vol": regimi[ticker].at[giorno, "size_factor"]})
    print("\nPesi per componente:")
    print(pd.DataFrame(righe).to_string(index=False) if righe else "  nessun peso positivo: tutto in liquidità")
    pesi = r["aggregate"].loc[giorno]
    pesi = pesi[pesi > 0]
    prezzi = {t: float(dati[t].at[giorno, "close"]) for t in pesi.index}
    azioni = to_shares(pesi, prezzi, equity, cfg)
    print("\nAzioni (intere, per difetto) al prezzo di chiusura:")
    print(azioni.to_string(index=False) if not azioni.empty else "  nessuna")
    print(f"Liquidità residua: {azioni.attrs['liquidita']:,.2f}")
    for m in r["messaggi"]:
        print(f"Nota: {m}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
