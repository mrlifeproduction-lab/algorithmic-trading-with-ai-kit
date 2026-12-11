"""Generic tools for self-contained HTML reports (prompt 6.2; reused by the later reports).

A report is ONE single HTML file: internal style, charts embedded as PNG images
encoded in the text (base64), no resource loaded from the internet.
"""
from __future__ import annotations

import base64
import html
import io
from typing import Any, Callable

import matplotlib

matplotlib.use("Agg")  # graphics engine without on-screen windows
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

COLORS = {"navy": "#1f3a5f", "blue": "#4a90c2", "green": "#3c8d5a", "grey": "#6b7280",
          "light": "#eef3f8", "warning": "#fff4e5"}

STYLE = f"""
body {{ font-family: Arial, Helvetica, sans-serif; color: #1f2933; max-width: 1100px;
       margin: 24px auto; padding: 0 16px; line-height: 1.5; }}
h1 {{ color: {COLORS['navy']}; border-bottom: 3px solid {COLORS['blue']}; padding-bottom: 6px; }}
h2 {{ color: {COLORS['navy']}; margin-top: 36px; }}
nav ul {{ padding-left: 18px; }} nav a {{ color: {COLORS['blue']}; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; margin: 8px 0 16px; }}
th {{ background: {COLORS['navy']}; color: white; text-align: left; padding: 6px; }}
td {{ border-bottom: 1px solid #d9e2ec; padding: 5px 6px; }}
tr:nth-child(even) td {{ background: {COLORS['light']}; }}
td.insufficient {{ background: {COLORS['warning']} !important; font-weight: bold; color: #8a4b00; }}
figure {{ margin: 12px 0 24px; }} figure img {{ max-width: 100%; border: 1px solid #d9e2ec; }}
figcaption {{ color: {COLORS['grey']}; font-size: 13px; }}
.box {{ padding: 10px 14px; border-radius: 6px; margin: 12px 0; }}
.warning {{ background: {COLORS['warning']}; border-left: 5px solid #d97706; }}
.guide {{ background: {COLORS['light']}; border-left: 5px solid {COLORS['blue']}; }}
footer {{ color: {COLORS['grey']}; font-size: 12px; margin-top: 40px; }}
"""

INSUFFICIENT_TEXT = "insufficient data"


def _anchor(title: str) -> str:
    """Section identifier built from the title."""
    return "s-" + "".join(c.lower() if c.isalnum() else "-" for c in title).strip("-")


def build_page(title: str, sections: list[tuple[str, str]], footer_notes: str = "") -> str:
    """Complete HTML page: table of contents at the top, one section per (title, HTML content)."""
    toc = "".join(f'<li><a href="#{_anchor(t)}">{html.escape(t)}</a></li>' for t, _ in sections)
    body = "".join(f'<section id="{_anchor(t)}"><h2>{html.escape(t)}</h2>{c}</section>' for t, c in sections)
    return (f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<title>{html.escape(title)}</title><style>{STYLE}</style></head><body>"
            f"<h1>{html.escape(title)}</h1><nav><ul>{toc}</ul></nav>{body}"
            f"<footer>{html.escape(footer_notes)}</footer></body></html>")


def table_to_html(df: pd.DataFrame, formats: dict[str, Callable[[Any], str]] | None = None,
                  index: bool = True) -> str:
    """HTML table; the «insufficient data» cells are highlighted."""
    formats = formats or {}
    data = df.reset_index() if index else df
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in data.columns)
    rows = []
    for _, row in data.iterrows():
        cells = []
        for col, value in row.items():
            if col in formats and not (isinstance(value, float) and pd.isna(value)):
                text = formats[col](value)
            elif isinstance(value, float):
                text = "—" if pd.isna(value) else f"{value:.3f}"
            else:
                text = str(value)
            css = ' class="insufficient"' if INSUFFICIENT_TEXT in text else ""
            cells.append(f"<td{css}>{html.escape(text)}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"


def figure_to_html(figure: plt.Figure, caption: str) -> str:
    """Converts a matplotlib chart into an embedded PNG image, with a caption."""
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=110, bbox_inches="tight")
    plt.close(figure)
    code = base64.b64encode(buffer.getvalue()).decode("ascii")
    return (f'<figure><img alt="{html.escape(caption)}" src="data:image/png;base64,{code}">'
            f"<figcaption>{html.escape(caption)}</figcaption></figure>")


def warning_box(text: str) -> str:
    """Orange box for warnings."""
    return f'<div class="box warning">{html.escape(text)}</div>'


def guide_box(text: str) -> str:
    """Blue box for explanations."""
    return f'<div class="box guide">{html.escape(text)}</div>'
