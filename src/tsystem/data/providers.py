"""Sources of daily data (prompt 5.1; CsvProvider in prompt 5.3).

Standard format of the project: date index called «date» (no time zone, increasing,
no duplicates) and columns open, high, low, close, volume (float), with prices
ADJUSTED for splits and dividends.

Never invented or filler data: if something is wrong, a clear error is raised.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, timedelta

import pandas as pd

COLUMNS = ["open", "high", "low", "close", "volume"]


class DataError(RuntimeError):
    """Data error, with a clear message."""


def normalize_history(df_raw: pd.DataFrame, ticker: str | None = None) -> pd.DataFrame:
    """Brings a raw table (e.g. from yfinance) to the standard format.

    Handles simple or multi-level columns (yfinance often returns
    (Price, Ticker) pairs), upper/lower case names, index with or without time zone.
    It does not fill missing values and does not correct anything.
    """
    for_ticker = f" for {ticker}" if ticker else ""
    if df_raw is None or len(df_raw) == 0:
        raise DataError(f"No data received{for_ticker}: ticker does not exist or the response is empty.")
    df = df_raw.copy()

    if isinstance(df.columns, pd.MultiIndex):
        # Look for the level that holds the price names (Open, High, ...).
        price_level = None
        for i in range(df.columns.nlevels):
            values = {str(v).strip().lower() for v in df.columns.get_level_values(i)}
            if "close" in values:
                price_level = i
                break
        if price_level is None:
            raise DataError("Multi-level columns without the price names: format not recognized.")
        others = [i for i in range(df.columns.nlevels) if i != price_level]
        for i in others:
            if df.columns.get_level_values(i).nunique() > 1:
                raise DataError("The table contains several tickers together: download them one at a time.")
        df.columns = df.columns.get_level_values(price_level)

    df.columns = [str(c).strip().lower() for c in df.columns]
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise DataError(f"Missing columns{for_ticker}: {', '.join(missing)}.")
    df = df[COLUMNS].astype(float)

    index = pd.to_datetime(df.index)
    if index.tz is not None:
        index = index.tz_localize(None)
    df.index = index.normalize().astype("datetime64[ns]")
    df.index.name = "date"
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.empty:
        raise DataError(f"No usable data{for_ticker}.")
    return df


class DataProvider(ABC):
    """Contract of every data source."""

    name: str = "abstract"

    @abstractmethod
    def get_history(self, ticker: str, start: date, end: date | None) -> pd.DataFrame:
        """Adjusted daily bars from start to end INCLUDED, in the standard format."""


class YahooProvider(DataProvider):
    """Free daily data through yfinance (unofficial source)."""

    name = "yahoo"

    def get_history(self, ticker: str, start: date, end: date | None) -> pd.DataFrame:
        import yfinance as yf

        # In yfinance the «end» date is EXCLUDED: add one day to include it.
        end_excluded = (end or date.today()) + timedelta(days=1)
        try:
            raw = yf.download(
                ticker, start=start.isoformat(), end=end_excluded.isoformat(),
                interval="1d", auto_adjust=True, progress=False, threads=False,
            )
        except Exception as exc:  # no network, service unreachable...
            raise DataError(f"Download of {ticker} failed (network or service): {exc}") from exc
        return normalize_history(raw, ticker)

    @staticmethod
    def library_version() -> str:
        import yfinance as yf

        return str(getattr(yf, "__version__", "unknown"))


# --- Alternative source from CSV files (prompt 5.3) -------------------------------------

import re  # noqa: E402
from pathlib import Path  # noqa: E402

# Column name synonyms: English plus the most common names in other languages.
_SYNONYMS = {
    "date": "date", "data": "date", "datetime": "date", "timestamp": "date",
    "open": "open", "apertura": "open",
    "high": "high", "massimo": "high", "max": "high",
    "low": "low", "minimo": "low", "min": "low",
    "close": "close", "chiusura": "close", "last": "close",
    "adjclose": "adj_close", "adjustedclose": "adj_close", "chiusuraaggiustata": "adj_close",
    "volume": "volume", "vol": "volume",
}


def _standard_name(name: str) -> str:
    key = re.sub(r"[^a-z]", "", str(name).strip().lower())
    return _SYNONYMS.get(key, key)


def _convert_dates(values: pd.Series, fmt: str | None) -> pd.DatetimeIndex:
    """Converts the dates; if the format is ambiguous (e.g. 03/04/2024) it asks to state it."""
    text = values.astype(str).str.strip()
    if fmt:
        return pd.DatetimeIndex(pd.to_datetime(text, format=fmt))
    if text.str.match(r"^\d{4}-\d{2}-\d{2}").all():
        return pd.DatetimeIndex(pd.to_datetime(text.str[:10], format="%Y-%m-%d"))
    parts = text.str.extract(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
    if parts.isna().any().any():
        raise DataError("Date format not recognized: state it with the date_format parameter (e.g. %d/%m/%Y).")
    first, second = parts[0].astype(int), parts[1].astype(int)
    if (first > 12).any() and (second <= 12).all():
        sep = text.iloc[0][len(parts.iloc[0, 0])]
        return pd.DatetimeIndex(pd.to_datetime(text, format=f"%d{sep}%m{sep}%Y"))
    if (second > 12).any() and (first <= 12).all():
        sep = text.iloc[0][len(parts.iloc[0, 0])]
        return pd.DatetimeIndex(pd.to_datetime(text, format=f"%m{sep}%d{sep}%Y"))
    raise DataError("The dates are ambiguous (day/month or month/day?): state the format with date_format, "
                    "for example «%d/%m/%Y». I will not guess it.")


class CsvProvider(DataProvider):
    """Reads CSV files supplied by the user from data/import/<TICKER>.csv and brings them to the standard."""

    name = "csv"

    def __init__(self, folder: Path | None = None, date_format: str | None = None) -> None:
        from tsystem.config.config import ROOT

        self.folder = folder or (ROOT / "data" / "import")
        self.date_format = date_format
        self.last_meta: dict[str, str] = {}

    def get_history(self, ticker: str, start: date | None = None, end: date | None = None) -> pd.DataFrame:
        path = self.folder / f"{ticker}.csv"
        if not path.exists():
            raise DataError(f"File not found: {path}")
        text = path.read_text(encoding="utf-8-sig")
        first_line = text.splitlines()[0] if text else ""
        separator = ";" if first_line.count(";") > first_line.count(",") else ","
        raw = pd.read_csv(path, sep=separator, dtype=str, encoding="utf-8-sig")
        raw.columns = [_standard_name(c) for c in raw.columns]
        if "date" not in raw.columns:
            raise DataError(f"{ticker}: the date column is missing.")

        df = pd.DataFrame(index=_convert_dates(raw["date"], self.date_format))
        for col in [c for c in raw.columns if c != "date"]:
            values = raw[col].astype(str).str.strip()
            if separator == ";":  # European style: 1.234,56
                values = values.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
            df[col] = pd.to_numeric(values.values, errors="coerce")

        if "adj_close" in df.columns:
            if "close" in df.columns and (df["adj_close"] - df["close"]).abs().max() > 1e-9 * df["close"].abs().max():
                raise DataError(
                    f"{ticker}: the file contains different Close and Adj Close. Adj Close is adjusted, but it is not "
                    "clear how to adjust open, high and low: using them as they are would mix adjusted and unadjusted "
                    "prices. Get a file with all prices adjusted."
                )
            df["close"] = df["adj_close"]
            df = df.drop(columns=["adj_close"])
            self.last_meta = {"adjustment": "Adj Close equal to Close: no adjustment needed"}
        else:
            self.last_meta = {"adjustment": "adjustment not verified"}

        result = normalize_history(df, ticker)
        if start is not None:
            result = result[result.index >= pd.Timestamp(start)]
        if end is not None:
            result = result[result.index <= pd.Timestamp(end)]
        return result
