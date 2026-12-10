"""Test del report HTML (prompt 6.2) con risultati SINTETICI, senza finestre grafiche e senza rete."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.analysis.asset_report import build_asset_report  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402

SEZIONI = ["Cosa stai guardando", "Dati usati", "Etichette per asset", "Divario di trend",
           "Giorni calmi e volatili", "Con chi si muove ciascun asset", "Come leggere questo report", "Limiti"]


def _risultati(ticker: list[str]) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Risultati inventati per il test (sintetici, non di mercato)."""
    n = len(ticker)
    tabella = pd.DataFrame({
        "mom_n": [12] * n, "mom_etichetta": ["sì"] + ["dati insufficienti"] * (n - 1),
        "mom_rapporto": [1.5] * n, "rev_n": [3] * n, "rev_etichetta": ["dati insufficienti"] * n,
        "rev_rapporto": [np.nan] * n, "rend_ann_sopra": [0.1] * n, "rend_ann_sotto": [-0.05] * n,
        "rapporto_volatile_calmo": [1.2] * n, "difensivo": ["benchmark"] + ["non difensivo"] * (n - 1),
        "etichetta": ["momentum"] + ["nessun comportamento chiaro"] * (n - 1),
        "descrizione": ["Nella finestra di selezione: ..."] * n,
    }, index=pd.Index(ticker, name="ticker"))
    corr = pd.DataFrame(np.eye(n), index=ticker, columns=ticker)
    return tabella, corr, corr.copy()


def _html(ticker: list[str]) -> str:
    tabella, corr, giu = _risultati(ticker)
    return build_asset_report(tabella, corr, giu, load_config(RADICE), "abc123def456")


def test_tutte_le_sezioni_presenti() -> None:
    pagina = _html(["AAA", "BBB", "CCC"])
    for sezione in SEZIONI:
        assert f"<h2>{sezione}</h2>" in pagina


def test_righe_della_tabella() -> None:
    pagina = _html(["AAA", "BBB", "CCC"])
    tabella = pagina.split("<h2>Etichette per asset</h2>")[1].split("</table>")[0]
    assert tabella.count("<tr>") == 1 + 3  # intestazione + una riga per ticker


def test_immagini_incorporate() -> None:
    pagina = _html(["AAA", "BBB"])
    assert pagina.count('src="data:image/png;base64,') == 4  # trend, volatilità, due mappe


def test_dati_insufficienti_evidenziati() -> None:
    assert 'class="insufficiente">dati insufficienti' in _html(["AAA", "BBB"])


def test_nessuna_risorsa_esterna() -> None:
    pagina = _html(["AAA", "BBB"])
    assert not re.search(r"https?://", pagina)


def test_report_con_un_solo_ticker() -> None:
    pagina = _html(["AAA"])
    assert "<h2>Limiti</h2>" in pagina
    assert "abc123def456" in pagina
