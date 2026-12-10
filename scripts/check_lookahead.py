"""Controllo anti look-ahead sui dati REALI della finestra di selezione (prompt 9.2).

Uso:  python scripts/check_lookahead.py [--esempio]
Per ogni strategia del registro (anche spenta) e ogni suo ticker controlla 30 date scelte
con seme fisso. Se il core non ha ancora motore e rifugio (si scelgono nel 13.1), lo controlla
con ogni candidato motore e il primo candidato rifugio.
--esempio aggiunge il core di esempio (se manca) e due satelliti con i parametri ESEMPIO del libro (dip_buy e breakout) sui
sleeve_tickers: utile prima di aver scritto le proprie schede. Non modifica strategies.yaml.
Termina con codice diverso da zero se un controllo fallisce.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "tests"))

from helpers import assert_no_lookahead  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.signals.rules import core_target  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402
from tsystem.strategies.sleeves import SleeveStrategy  # noqa: E402

ESEMPI = [
    {"id": "esempio_dip_buy", "type": "dip_buy",
     "params": {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10}},
    {"id": "esempio_breakout", "type": "breakout",
     "params": {"breakout_lookback": 50, "exit_lookback": 20, "trend_sma": 200}},
]


def _date(df: pd.DataFrame, seme: int) -> pd.DatetimeIndex:
    rng = np.random.default_rng(seme)
    pos = rng.choice(len(df), size=min(30, len(df)), replace=False)
    return df.index[np.sort(pos)]


def _controlla(funzione, df: pd.DataFrame, seme: int) -> str:
    try:
        assert_no_lookahead(funzione, df, _date(df, seme))
        return "ok"
    except AssertionError as exc:
        return f"FALLITO: {exc}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Controllo anti look-ahead su dati reali")
    parser.add_argument("--esempio", action="store_true", help="aggiunge i due satelliti di esempio del libro")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        core, satelliti = load_strategies(cfg)
    except (ConfigError, RegistryError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    u = cfg["settings"]["universe"]
    if args.esempio:
        satelliti += [SleeveStrategy(info={**e, "tickers": list(u["sleeve_tickers"]), "enabled": False})
                      for e in ESEMPI]

    cache: dict[str, pd.DataFrame] = {}

    def dati(ticker: str) -> pd.DataFrame:
        if ticker not in cache:
            cache[ticker] = load_selection(ticker, cfg)
        return cache[ticker]

    righe = []
    try:
        parametri_core = core.info["params"] if core is not None else ({} if args.esempio else None)
        if parametri_core is not None:
            motori = [parametri_core["engine"]] if parametri_core.get("engine") else u["engine_candidates"]
            rifugio = parametri_core.get("safe") or u["safe_candidates"][0]
            for i, motore in enumerate(motori):
                r = dati(rifugio)
                esito = _controlla(lambda d, r=r: core_target(d, r.loc[r.index.intersection(d.index)], cfg),
                                   dati(motore), seme=i)
                righe.append(("core", f"{motore}/{rifugio}", 30, esito))
        for j, s in enumerate(satelliti):
            for k, ticker in enumerate(s.info["tickers"]):
                funzione = s.signal_function()
                esito = _controlla(lambda d, f=funzione, p=s.info["params"]: f(d, p), dati(ticker),
                                   seme=100 + 10 * j + k)
                righe.append((s.info["id"], ticker, 30, esito))
    except (FileNotFoundError, DataIntegrityError) as exc:
        print(f"ERRORE: {exc}")
        return 1

    if not righe:
        print("Nessuna strategia nel registro. Scrivi una scheda (prompt 8.1) o usa --esempio.")
        return 0
    tabella = pd.DataFrame(righe, columns=["strategia", "ticker", "date controllate", "esito"])
    with pd.option_context("display.width", 160, "display.max_colwidth", 80):
        print(tabella.to_string(index=False))
    falliti = (tabella["esito"] != "ok").sum()
    print(f"\nControlli: {len(tabella)}, falliti: {falliti}")
    return 1 if falliti else 0


if __name__ == "__main__":
    sys.exit(main())
