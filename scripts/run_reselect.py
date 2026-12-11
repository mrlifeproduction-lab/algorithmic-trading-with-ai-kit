"""Test della ri-selezione trimestrale (prompt 13.4).

Uso: python scripts/run_reselect.py
Salva reports/reselect.csv e reports/reselect.html. Non legge la finestra bloccata.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest import reselect as rs  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.backtest.satellite_search import work_cards  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError, load_selection  # noqa: E402
from tsystem.monitoring.report import box_avvertenza, box_guida, build_page, figure_to_html, table_to_html  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402

CONCLUSIONI = ("Cosa si può concludere: se il metodo batte la maggior parte delle scelte casuali, è un indizio che "
               "il procedimento di scelta aggiunge informazione sul PASSATO, con un campione piccolo. Cosa NON si può "
               "concludere: che funzionerà in futuro, o quale rendimento darà. Approssimazioni: profitti da backtest "
               "indipendenti; cambi a metà trade non simulati; costo di cambio conservativo per slot.")


def _fisso() -> list[str] | None:
    """La scelta finale del 13.2 (reports/satellite_search_passoB.json), se esiste."""
    try:
        from tsystem.backtest.satellite_search import load_state
        return load_state("B")["scelti"] or None
    except FileNotFoundError:
        return None


def main() -> int:
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        cards = work_cards(cfg)
        tickers = {c["ticker"] for c in cards}
        core = cfg["strategies"].get("core") or {}
        if core.get("state") in ("attiva", "in_osservazione"):
            tickers |= {str(core[k]).upper() for k in ("engine", "safe") if core.get(k)}
        dati = {t: load_selection(t, cfg) for t in sorted(tickers)}
        out = rs.reselect_test(cfg, dati, cards=cards, fixed=_fisso())
        cartella = RADICE / "reports"
        cartella.mkdir(exist_ok=True)
        out["selezioni"].to_csv(cartella / "reselect.csv", index=False)
        sezioni = [("Cosa stai guardando", box_guida(
            "A ogni fine periodo si rifà la scelta dei satelliti con i soli dati fino a quella data e la si tiene "
            "per il periodo dopo; il conto così ottenuto si confronta con scelte fatte a caso tra gli stessi "
            "candidati.")), ("Esito", box_avvertenza(f"{out['esito']}: {out['motivo']}"))]
        if len(out["selezioni"]):
            fig, (a, b) = plt.subplots(1, 2, figsize=(10, 3.5))
            a.plot(out["equity_metodo"].index, out["equity_metodo"].values)
            a.set_title("Conto ri-selezionato")
            validi = [x for x in out["rdd_casuali"] if not math.isnan(x)]
            b.hist(validi, bins=30, color="#9bb")
            b.axvline(out["rdd_metodo"], color="#123", label=f"metodo (percentile {out['percentile']:.1f}%)")
            b.set_title("Rendimento/drawdown delle scelte casuali")
            b.legend()
            fig.tight_layout()
            confronto = pd.DataFrame([{"chi": "metodo", "rendimento_drawdown": out["rdd_metodo"]},
                                      {"chi": "selezione fissa (13.2)", "rendimento_drawdown": out["rdd_fisso"]},
                                      {"chi": "solo core", "rendimento_drawdown": out["rdd_solo_core"]}])
            sezioni += [("Confronto", table_to_html(confronto, indice=False) + figure_to_html(
                            fig, "A sinistra il conto ri-selezionato; a destra la distribuzione delle scelte casuali.")),
                        ("Selezioni", box_guida(f"Cambi di satelliti: {out['cambi']}; periodi senza satelliti: "
                                                f"{out['periodi_senza_satelliti']}.")
                         + table_to_html(out["selezioni"], indice=False))]
        sezioni.append(("Cosa si può e non si può concludere", box_avvertenza(CONCLUSIONI)))
        (cartella / "reselect.html").write_text(build_page("Test della ri-selezione", sezioni), encoding="utf-8")
        print(f"ESITO: {out['esito']} — {out['motivo']}")
        if len(out["selezioni"]):
            print(f"Percentile del metodo: {out['percentile']:.1f}%; cambi: {out['cambi']}; "
                  f"periodi senza satelliti: {out['periodi_senza_satelliti']}")
            print(out["selezioni"].head(10).to_string(index=False))
        print("Rapporto: reports/reselect.html")
        return 0
    except (BacktesterNonCollaudato, ConfigError, RegistryError, DataIntegrityError, FileNotFoundError,
            ValueError, KeyError) as exc:
        print(f"ERRORE: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
