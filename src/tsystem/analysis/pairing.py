"""Abbinamento MECCANICO strategia–asset (prompt 8.2).

Usa solo i risultati già calcolati dello studio degli asset (reports/asset_study.csv):
nessun dato di prezzo. Restringe i tentativi, non li giudica: «compatibile» significa
soltanto «non escluso dallo studio descrittivo», non «promettente».

Regole di compatibilità:
- dip_buy: compatibile se «rimbalza dopo un calo rapido» = «sì»; «debole» se «incerto» e
  pairing.allow_uncertain è vero; altrimenti non compatibile.
- breakout: stessa regola con «continua dopo un nuovo massimo».
- screener: compatibile con l'intero elenco chiuso che dichiara, senza filtro delle etichette,
  ma SOLO se le sue regole esistono in signals/rules.py; altrimenti nessun ticker è compatibile.
- «dati insufficienti»: mai compatibile («da escludere: dati insufficienti»).
- il benchmark non è candidato, salvo `allow_benchmark: true` scritto nella scheda.
- oltre pairing.max_assets_per_sleeve si tengono i rapporti più alti; gli altri sono
  «scartato per limite di tentativi» (non è un giudizio sul loro valore).
Candidati per dip_buy e breakout: universe.sleeve_tickers.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.strategies.sleeves import FUNZIONI_SEGNALE

COLONNE_ETICHETTA = {"dip_buy": ("rev_etichetta", "rev_n", "rev_rapporto", "rimbalza dopo un calo rapido"),
                     "breakout": ("mom_etichetta", "mom_n", "mom_rapporto", "continua dopo un nuovo massimo")}


def _valuta(etichetta: str, allow_uncertain: bool) -> tuple[str, str]:
    if etichetta == "dati insufficienti":
        return "da escludere: dati insufficienti", "troppo pochi eventi nello studio"
    if etichetta == "sì":
        return "compatibile", "etichetta «sì» nello studio"
    if etichetta == "incerto" and allow_uncertain:
        return "debole", "etichetta «incerto» ammessa da allow_uncertain"
    return "non compatibile", f"etichetta «{etichetta}» nello studio"


def build_pairing(cfg: dict[str, Any], studio: pd.DataFrame | None = None,
                  radice: Path | None = None) -> pd.DataFrame:
    """Tabella strategia, ticker, compatibilità, etichetta, eventi, rapporto, motivo."""
    if studio is None:
        percorso = (radice or Path.cwd()) / "reports" / "asset_study.csv"
        if not percorso.exists():
            raise FileNotFoundError("Manca reports/asset_study.csv: esegui prima scripts/run_asset_study.py.")
        studio = pd.read_csv(percorso, index_col=0)
    s = cfg["settings"]
    limite = int(s["pairing"]["max_assets_per_sleeve"])
    allow = bool(s["pairing"]["allow_uncertain"])
    benchmark = str(s["asset_study"]["benchmark"]).upper()
    candidati = [str(t).upper() for t in s["universe"]["sleeve_tickers"]]

    righe: list[dict[str, Any]] = []
    for sat in (cfg.get("strategies") or {}).get("sleeves") or []:
        ident, tipo = sat["id"], sat["type"]
        if tipo == "screener":
            implementato = tipo in FUNZIONI_SEGNALE
            for t in sat.get("tickers") or []:
                righe.append({"strategia": ident, "ticker": str(t).upper(),
                              "compatibilita": "compatibile" if implementato else "non compatibile",
                              "etichetta": "elenco chiuso dello screener", "eventi": math.nan, "rapporto": math.nan,
                              "motivo": "elenco chiuso dichiarato" if implementato
                              else "regole dello screener non ancora scritte (prompt 9.1, parte 2d)"})
            continue
        if tipo not in COLONNE_ETICHETTA:
            continue
        col_et, col_n, col_r, descrizione = COLONNE_ETICHETTA[tipo]
        proprie = []
        for t in candidati:
            if t == benchmark and not sat.get("allow_benchmark", False):
                righe.append({"strategia": ident, "ticker": t, "compatibilita": "non compatibile",
                              "etichetta": "benchmark", "eventi": math.nan, "rapporto": math.nan,
                              "motivo": "il benchmark non è candidato salvo indicazione nella scheda"})
                continue
            if t not in studio.index:
                righe.append({"strategia": ident, "ticker": t, "compatibilita": "da escludere: dati insufficienti",
                              "etichetta": "assente dallo studio", "eventi": math.nan, "rapporto": math.nan,
                              "motivo": "ticker senza risultati nello studio degli asset"})
                continue
            et = str(studio.loc[t, col_et])
            esito, motivo = _valuta(et, allow)
            riga = {"strategia": ident, "ticker": t, "compatibilita": esito, "etichetta": f"{descrizione} = {et}",
                    "eventi": studio.loc[t, col_n], "rapporto": float(studio.loc[t, col_r]), "motivo": motivo}
            righe.append(riga)
            if esito in ("compatibile", "debole"):
                proprie.append(riga)
        proprie.sort(key=lambda r: (-(r["rapporto"] if not math.isnan(r["rapporto"]) else -math.inf), r["ticker"]))
        for riga in proprie[limite:]:
            riga["compatibilita"] = "scartato per limite di tentativi"
            riga["motivo"] = f"oltre il limite di {limite} tentativi per satellite (non è un giudizio)"
    return pd.DataFrame(righe, columns=["strategia", "ticker", "compatibilita", "etichetta", "eventi",
                                        "rapporto", "motivo"])
