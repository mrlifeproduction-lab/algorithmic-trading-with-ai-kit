"""Shared test tools (prompt 7.1; reused in prompt 9.2)."""
from __future__ import annotations

from typing import Any, Callable, Iterable

import pandas as pd


def _equal(a: Any, b: Any) -> bool:
    """Comparison that treats two missing values as equal."""
    if isinstance(a, pd.Series) and isinstance(b, pd.Series):
        return all(_equal(x, y) for x, y in zip(a.tolist(), b.tolist())) and len(a) == len(b)
    if pd.isna(a) and pd.isna(b):
        return True
    return a == b


def assert_no_lookahead(function: Callable[[pd.DataFrame], pd.Series | pd.DataFrame],
                        df: pd.DataFrame, sample_dates: Iterable[pd.Timestamp]) -> None:
    """Checks that the function does not use future information.

    For every sample date it computes the result on the whole series and on the series
    CUT at that date: the value at the date must be identical. If it differs,
    the function used later data (look-ahead).
    """
    full = function(df)
    for day in sample_dates:
        cut = function(df.loc[:day])
        a, b = full.loc[day], cut.loc[day]
        if not _equal(a, b):
            raise AssertionError(
                f"Look-ahead at date {day.date()}: with the whole series it is {a!r}, cut at that date "
                f"it is {b!r}. The function uses information after the date."
            )
