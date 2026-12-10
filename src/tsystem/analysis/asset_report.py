"""Report HTML dello studio degli asset (prompt 6.2).

Solo misure, nessuna conclusione sulla «bontà» degli asset e nessuna previsione.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from tsystem.monitoring.report import (COLORI, box_avvertenza, box_guida, build_page, figure_to_html,
                                       table_to_html)

COLONNE_TABELLA = {
    "etichetta": "Etichetta complessiva", "mom_etichetta": "Continua dopo nuovi massimi",
    "mom_n": "Eventi (massimi)", "mom_rapporto": "Rapporto (massimi)",
    "rev_etichetta": "Rimbalza dopo cali rapidi", "rev_n": "Eventi (cali)", "rev_rapporto": "Rapporto (cali)",
    "difensivo": "Difensivo", "descrizione": "Descrizione",
}

COSA_STAI_GUARDANDO = (
    "Questo è uno studio DESCRITTIVO: mostra come ogni asset si è comportato nella finestra di selezione. "
    "Non è un backtest e non dice nulla di certo sul futuro. "
    "Le etichette riassumono misure calcolate su eventi del passato, spesso pochi. "
    "«Dati insufficienti» significa che gli eventi erano troppo pochi per giudicare. "
    "Nessun dato della finestra bloccata è stato usato. "
    "Usa il report per capire gli asset, non per scegliere dove investire."
)

COME_LEGGERE = (
    "Parti dalla tabella delle etichette: «sì» vuol dire che dopo l'evento il rendimento medio è stato più "
    "alto del confronto alla pari con un rapporto almeno pari alla soglia; «incerto» che era più alto ma "
    "con poca evidenza; «no» che non era più alto. Poi guarda i grafici: il divario di trend confronta i "
    "giorni sopra e sotto la media, il rapporto volatile/calmo dice quanto si muove l'asset dopo i giorni "
    "agitati. Infine le mappe di correlazione mostrano quali asset si muovono insieme."
)

LIMITI = (
    "Campioni piccoli: con poche decine di eventi una media cambia molto per pochi giorni diversi. "
    "Finestra unica: un altro periodo potrebbe dare etichette diverse. "
    "L'errore standard è una semplificazione che ignora la dipendenza tra giorni vicini. "
    "Nessuna di queste misure è una prova di cosa accadrà."
)


def _grafico_trend(tabella: pd.DataFrame) -> plt.Figure:
    fig, ax = plt.subplots(figsize=(10, 4))
    x = np.arange(len(tabella))
    ax.bar(x - 0.2, tabella["rend_ann_sopra"] * 100, 0.4, label="giorni sopra la media", color=COLORI["navy"])
    ax.bar(x + 0.2, tabella["rend_ann_sotto"] * 100, 0.4, label="giorni sotto la media", color=COLORI["azzurro"])
    ax.axhline(0, color=COLORI["grigio"], linewidth=0.8)
    ax.set_xticks(x, tabella.index)
    ax.set_ylabel("rendimento annualizzato del giorno dopo (%)")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    return fig


def _grafico_volatilita(tabella: pd.DataFrame) -> plt.Figure:
    fig, ax = plt.subplots(figsize=(10, 3.5))
    ax.bar(tabella.index, tabella["rapporto_volatile_calmo"], color=COLORI["verde"])
    ax.axhline(1, color=COLORI["grigio"], linewidth=0.8, linestyle="--")
    ax.set_ylabel("movimento dopo giorni volatili / calmi")
    ax.spines[["top", "right"]].set_visible(False)
    return fig


def _mappa(corr: pd.DataFrame, titolo: str) -> plt.Figure:
    n = len(corr)
    fig, ax = plt.subplots(figsize=(max(4, 0.6 * n + 2), max(3.5, 0.55 * n + 1.5)))
    img = ax.imshow(corr.to_numpy(dtype=float), cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(n), corr.columns, rotation=90)
    ax.set_yticks(range(n), corr.index)
    for i in range(n):
        for j in range(n):
            valore = corr.iat[i, j]
            if pd.notna(valore):
                ax.text(j, i, f"{valore:.2f}", ha="center", va="center", fontsize=7,
                        color="white" if abs(valore) > 0.6 else "#1f2933")
    ax.set_title(titolo, fontsize=10)
    fig.colorbar(img, ax=ax, fraction=0.046, pad=0.04)
    return fig


def build_asset_report(tabella: pd.DataFrame, corr: pd.DataFrame, corr_giu: pd.DataFrame,
                       cfg: dict[str, Any], impronta: str) -> str:
    """Restituisce l'HTML completo del report."""
    finestre = cfg["settings"]["windows"]
    t = tabella.copy()
    t.index.name = "ticker"
    t = t.reset_index().sort_values(["etichetta", "ticker"]).set_index("ticker")
    presenti = [c for c in COLONNE_TABELLA if c in t.columns]
    tab = t[presenti].rename(columns=COLONNE_TABELLA)
    intero = {COLONNE_TABELLA["mom_n"]: lambda v: f"{int(v)}", COLONNE_TABELLA["rev_n"]: lambda v: f"{int(v)}"}

    dati_usati = table_to_html(pd.DataFrame({
        "Voce": ["Finestra di selezione", "Numero di ticker", "Impronta di riproducibilità", "Report creato il"],
        "Valore": [f"{finestre['selection_start']} → {finestre['selection_end']}", str(len(t)), impronta,
                   datetime.now().strftime("%Y-%m-%d %H:%M")],
    }), indice=False)

    sezioni = [
        ("Cosa stai guardando", box_avvertenza(COSA_STAI_GUARDANDO)),
        ("Dati usati", dati_usati),
        ("Etichette per asset", table_to_html(tab, intero)),
        ("Divario di trend", figure_to_html(_grafico_trend(t),
            "Per ogni ticker: rendimento medio del giorno DOPO, annualizzato, quando alla chiusura il prezzo era "
            "sopra (blu scuro) o sotto (azzurro) la sua media mobile. Barre assenti = dati mancanti.")),
        ("Giorni calmi e volatili", figure_to_html(_grafico_volatilita(t),
            "Rapporto tra il movimento assoluto medio del giorno dopo nei giorni volatili e in quelli calmi. "
            "Sopra la linea tratteggiata (1) l'asset si è mosso di più dopo i giorni agitati.")),
        ("Con chi si muove ciascun asset",
            figure_to_html(_mappa(corr, "Tutta la finestra di selezione"),
                "Correlazione dei rendimenti giornalieri: 1 = si muovono sempre insieme, 0 = nessun legame "
                "lineare, -1 = sempre in direzioni opposte. Scala fissa da -1 a +1.")
            + figure_to_html(_mappa(corr_giu, "Solo giorni dopo una chiusura del benchmark sotto la media"),
                "Stessa misura, ma solo nei giorni in cui il benchmark aveva chiuso sotto la sua media il giorno "
                "prima: mostra chi si è mosso insieme al mercato nelle fasi deboli.")),
        ("Come leggere questo report", box_guida(COME_LEGGERE)),
        ("Limiti", box_avvertenza(LIMITI)),
    ]
    return build_page("Studio degli asset — finestra di selezione", sezioni,
                      "Studio descrittivo del passato. Non è una raccomandazione né una previsione.")


def write_asset_report(radice: Path, cfg: dict[str, Any], impronta: str) -> Path:
    """Legge i risultati del 6.1 da reports/ e scrive reports/asset_study.html."""
    cartella = radice / "reports"
    file_attesi = ["asset_study.csv", "asset_correlation.csv", "asset_correlation_benchmark_down.csv"]
    mancanti = [f for f in file_attesi if not (cartella / f).exists()]
    if mancanti:
        raise FileNotFoundError(f"Mancano {', '.join(mancanti)}: esegui prima scripts/run_asset_study.py.")
    tabella = pd.read_csv(cartella / file_attesi[0], index_col=0)
    corr = pd.read_csv(cartella / file_attesi[1], index_col=0)
    corr_giu = pd.read_csv(cartella / file_attesi[2], index_col=0)
    percorso = cartella / "asset_study.html"
    percorso.write_text(build_asset_report(tabella, corr, corr_giu, cfg, impronta), encoding="utf-8")
    return percorso
