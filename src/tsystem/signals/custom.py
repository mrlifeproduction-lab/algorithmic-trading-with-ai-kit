"""The door through which a strategy uses the indicators of the indicators/ folder.

    from tsystem.signals.custom import indicator
    adx = indicator("demo_adx", df)                 # a Series, or a DataFrame with several columns
    adx = indicator("demo_adx", df, {"n": 20})      # the numbers of the card can be replaced here

The name must be written as text inside the call. The indicator is checked first (docs/indicator_format.md); one
that did not pass the checks is refused with a clear message. `df` is the table of the strategy (open, high, low,
close, volume): the indicator gets a copy.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

__all__ = ["indicator"]


def indicator(name: str, df: pd.DataFrame, params: dict[str, Any] | None = None) -> pd.Series | pd.DataFrame:
    """Values of the custom indicator <name> on the prices df."""
    from tsystem.strategies.custom_indicators import compute
    return compute(name, df, params)
