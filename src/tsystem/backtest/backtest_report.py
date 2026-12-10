"""Report HTML del backtest (prompt 11.2). Solo misure, nessun giudizio sui risultati."""
from __future__ import annotations

from datetime import datetime
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from tsystem.backtest.metrics import drawdown_series, metrics_table, yearly_returns  # noqa: E402
from tsystem.monitoring.report import (COLORI, box_avvertenza, box_guida, build_page,  # noqa: E402
                                       figure_to_html, table_to_html)


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:,.0f}" if v.is_integer() and abs(v) >= 1 else f"{v:,.2f}"
    return str(v)


def build_backtest_report(result: Any, cfg: dict[str, Any], titolo_extra: str = "",
                          collaudato: bool = False) -> str:
    """Pagina HTML con metriche, equity, drawdown, rendimenti annui, trade e limiti."""
    costo = cfg["settings"]["costs"]["cost_per_side_pct"]
    inizio, fine = result.equity.index[0].date(), result.equity.index[-1].date()
    cosa = (f"Backtest dal {inizio} al {fine} (finestra di selezione), capitale iniziale "
            f"{result.initial_capital:,.0f}. Costi inclusi: {costo}% per ogni acquisto o vendita (valore di "
            "esempio che comprende commissioni e slippage). Le decisioni si prendono alla chiusura e si eseguono "
            "all'apertura del giorno dopo. È il passato: nessuna garanzia per il futuro. " + titolo_extra)
    tabella = metrics_table(result, cfg)

    fig, ax = plt.subplots(figsize=(9, 3.2))
    ax.plot(result.equity.index, result.equity.values, color=COLORI["navy"], linewidth=1.2)
    ax.set_title("Equity del conto simulato")
    ax.grid(alpha=0.3)
    grafico_equity = figure_to_html(fig, "Valore del conto giorno per giorno, costi inclusi.")

    dd = drawdown_series(result.equity)
    fig, ax = plt.subplots(figsize=(9, 2.6))
    ax.fill_between(dd.index, dd.values, 0, color="#c0392b", alpha=0.4)
    ax.set_title("Drawdown (%)")
    ax.grid(alpha=0.3)
    grafico_dd = figure_to_html(fig, "Calo percentuale dal massimo precedente.")

    annui = yearly_returns(result.equity, result.initial_capital).rename("rendimento %").to_frame()
    annui.index.name = "anno"
    colonne = ["data_entrata", "data_uscita", "componente", "ticker", "azioni", "prezzo_entrata",
               "prezzo_uscita", "costi", "motivo_uscita", "rend_netto_pct"]
    trade = result.trades[colonne].head(50).copy()
    for c in ("data_entrata", "data_uscita"):
        trade[c] = pd.to_datetime(trade[c]).dt.date.astype(str)

    limiti = ("Limiti: una sola storia di mercato; campioni piccoli rendono incerte tutte le metriche; "
              "costi di esempio; " + ("backtester collaudato (prompt 11.3) per questa versione del codice."
                                      if collaudato else
                                      "backtester NON ancora collaudato (prompt 11.3): i numeri non sono affidabili."))
    sezioni = [
        ("Cosa stai guardando", box_guida(cosa)),
        ("Metriche", table_to_html(tabella, {"valore": _fmt}, indice=False)),
        ("Equity", grafico_equity),
        ("Drawdown", grafico_dd),
        ("Rendimenti per anno", table_to_html(annui, {"rendimento %": lambda v: f"{v:.2f}"})),
        ("Trade (primi 50)", table_to_html(trade, {"prezzo_entrata": lambda v: f"{v:.2f}",
                                                   "prezzo_uscita": lambda v: f"{v:.2f}",
                                                   "costi": lambda v: f"{v:.2f}",
                                                   "rend_netto_pct": lambda v: f"{v:.2f}"}, indice=False)
         if len(trade) else "<p>Nessun trade.</p>"),
        ("Limiti", box_avvertenza(limiti)),
    ]
    return build_page("Report del backtest", sezioni, f"Creato il {datetime.now():%Y-%m-%d %H:%M}.")
