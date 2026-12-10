"""Strumenti generici per report HTML autonomi (prompt 6.2; riusati dai report successivi).

Un report è UN SOLO file HTML: stile interno, grafici incorporati come immagini PNG
codificate nel testo (base64), nessuna risorsa caricata da internet.
"""
from __future__ import annotations

import base64
import html
import io
from typing import Any, Callable

import matplotlib

matplotlib.use("Agg")  # motore grafico senza finestre a schermo
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

COLORI = {"navy": "#1f3a5f", "azzurro": "#4a90c2", "verde": "#3c8d5a", "grigio": "#6b7280",
          "chiaro": "#eef3f8", "avviso": "#fff4e5"}

STILE = f"""
body {{ font-family: Arial, Helvetica, sans-serif; color: #1f2933; max-width: 1100px;
       margin: 24px auto; padding: 0 16px; line-height: 1.5; }}
h1 {{ color: {COLORI['navy']}; border-bottom: 3px solid {COLORI['azzurro']}; padding-bottom: 6px; }}
h2 {{ color: {COLORI['navy']}; margin-top: 36px; }}
nav ul {{ padding-left: 18px; }} nav a {{ color: {COLORI['azzurro']}; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; margin: 8px 0 16px; }}
th {{ background: {COLORI['navy']}; color: white; text-align: left; padding: 6px; }}
td {{ border-bottom: 1px solid #d9e2ec; padding: 5px 6px; }}
tr:nth-child(even) td {{ background: {COLORI['chiaro']}; }}
td.insufficiente {{ background: {COLORI['avviso']} !important; font-weight: bold; color: #8a4b00; }}
figure {{ margin: 12px 0 24px; }} figure img {{ max-width: 100%; border: 1px solid #d9e2ec; }}
figcaption {{ color: {COLORI['grigio']}; font-size: 13px; }}
.box {{ padding: 10px 14px; border-radius: 6px; margin: 12px 0; }}
.avvertenza {{ background: {COLORI['avviso']}; border-left: 5px solid #d97706; }}
.guida {{ background: {COLORI['chiaro']}; border-left: 5px solid {COLORI['azzurro']}; }}
footer {{ color: {COLORI['grigio']}; font-size: 12px; margin-top: 40px; }}
"""

TESTO_INSUFFICIENTE = "dati insufficienti"


def _ancora(titolo: str) -> str:
    """Identificativo di sezione a partire dal titolo."""
    return "s-" + "".join(c.lower() if c.isalnum() else "-" for c in titolo).strip("-")


def build_page(titolo: str, sezioni: list[tuple[str, str]], note_finali: str = "") -> str:
    """Pagina HTML completa: indice in alto, una sezione per (titolo, contenuto HTML)."""
    indice = "".join(f'<li><a href="#{_ancora(t)}">{html.escape(t)}</a></li>' for t, _ in sezioni)
    corpo = "".join(f'<section id="{_ancora(t)}"><h2>{html.escape(t)}</h2>{c}</section>' for t, c in sezioni)
    return (f"<!DOCTYPE html><html lang=\"it\"><head><meta charset=\"utf-8\">"
            f"<title>{html.escape(titolo)}</title><style>{STILE}</style></head><body>"
            f"<h1>{html.escape(titolo)}</h1><nav><ul>{indice}</ul></nav>{corpo}"
            f"<footer>{html.escape(note_finali)}</footer></body></html>")


def table_to_html(df: pd.DataFrame, formati: dict[str, Callable[[Any], str]] | None = None,
                  indice: bool = True) -> str:
    """Tabella HTML; le celle «dati insufficienti» sono evidenziate."""
    formati = formati or {}
    dati = df.reset_index() if indice else df
    testa = "".join(f"<th>{html.escape(str(c))}</th>" for c in dati.columns)
    righe = []
    for _, riga in dati.iterrows():
        celle = []
        for col, valore in riga.items():
            if col in formati and not (isinstance(valore, float) and pd.isna(valore)):
                testo = formati[col](valore)
            elif isinstance(valore, float):
                testo = "—" if pd.isna(valore) else f"{valore:.3f}"
            else:
                testo = str(valore)
            classe = ' class="insufficiente"' if TESTO_INSUFFICIENTE in testo else ""
            celle.append(f"<td{classe}>{html.escape(testo)}</td>")
        righe.append("<tr>" + "".join(celle) + "</tr>")
    return f"<table><thead><tr>{testa}</tr></thead><tbody>{''.join(righe)}</tbody></table>"


def figure_to_html(figura: plt.Figure, didascalia: str) -> str:
    """Converte un grafico matplotlib in immagine PNG incorporata, con didascalia."""
    buffer = io.BytesIO()
    figura.savefig(buffer, format="png", dpi=110, bbox_inches="tight")
    plt.close(figura)
    codice = base64.b64encode(buffer.getvalue()).decode("ascii")
    return (f'<figure><img alt="{html.escape(didascalia)}" src="data:image/png;base64,{codice}">'
            f"<figcaption>{html.escape(didascalia)}</figcaption></figure>")


def box_avvertenza(testo: str) -> str:
    """Riquadro arancione per le avvertenze."""
    return f'<div class="box avvertenza">{html.escape(testo)}</div>'


def box_guida(testo: str) -> str:
    """Riquadro azzurro per le spiegazioni."""
    return f'<div class="box guida">{html.escape(testo)}</div>'
