"""Strumenti comuni per i test (prompt 7.1; riusati nel prompt 9.2)."""
from __future__ import annotations

from typing import Any, Callable, Iterable

import pandas as pd


def _uguali(a: Any, b: Any) -> bool:
    """Confronto che considera uguali due valori mancanti."""
    if isinstance(a, pd.Series) and isinstance(b, pd.Series):
        return all(_uguali(x, y) for x, y in zip(a.tolist(), b.tolist())) and len(a) == len(b)
    if pd.isna(a) and pd.isna(b):
        return True
    return a == b


def assert_no_lookahead(funzione: Callable[[pd.DataFrame], pd.Series | pd.DataFrame],
                        df: pd.DataFrame, date_campione: Iterable[pd.Timestamp]) -> None:
    """Verifica che la funzione non usi informazioni future.

    Per ogni data del campione calcola il risultato sull'intera serie e sulla serie
    TAGLIATA a quella data: il valore alla data deve essere identico. Se differisce,
    la funzione ha usato dati successivi (look-ahead).
    """
    completo = funzione(df)
    for data in date_campione:
        tagliato = funzione(df.loc[:data])
        a, b = completo.loc[data], tagliato.loc[data]
        if not _uguali(a, b):
            raise AssertionError(
                f"Look-ahead alla data {data.date()}: con la serie intera vale {a!r}, tagliata a quella data "
                f"vale {b!r}. La funzione usa informazioni successive alla data."
            )
