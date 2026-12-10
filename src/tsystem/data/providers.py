"""Fonti dei dati giornalieri (prompt 5.1; CsvProvider nel prompt 5.3).

Formato standard del progetto: indice di date chiamato «date» (senza fuso orario,
crescente, senza duplicati) e colonne open, high, low, close, volume (float),
con prezzi AGGIUSTATI per split e dividendi.

Mai dati inventati o di riempimento: se qualcosa non va, si solleva un errore chiaro.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, timedelta

import pandas as pd

COLONNE = ["open", "high", "low", "close", "volume"]


class DataError(RuntimeError):
    """Errore sui dati, con messaggio in italiano."""


def normalize_history(df_grezzo: pd.DataFrame, ticker: str | None = None) -> pd.DataFrame:
    """Porta una tabella grezza (es. da yfinance) al formato standard.

    Gestisce colonne semplici o a più livelli (yfinance restituisce spesso
    coppie (Prezzo, Ticker)), nomi in maiuscolo/minuscolo, indice con o senza fuso orario.
    Non riempie valori mancanti e non corregge nulla.
    """
    if df_grezzo is None or len(df_grezzo) == 0:
        raise DataError(f"Nessun dato ricevuto{f' per {ticker}' if ticker else ''}: ticker inesistente o risposta vuota.")
    df = df_grezzo.copy()

    if isinstance(df.columns, pd.MultiIndex):
        # Cerco il livello che contiene i nomi dei prezzi (Open, High, ...).
        livello_prezzi = None
        for i in range(df.columns.nlevels):
            valori = {str(v).strip().lower() for v in df.columns.get_level_values(i)}
            if "close" in valori:
                livello_prezzi = i
                break
        if livello_prezzi is None:
            raise DataError("Colonne a più livelli senza i nomi dei prezzi: formato non riconosciuto.")
        altri = [i for i in range(df.columns.nlevels) if i != livello_prezzi]
        for i in altri:
            if df.columns.get_level_values(i).nunique() > 1:
                raise DataError("La tabella contiene più ticker insieme: scaricane uno alla volta.")
        df.columns = df.columns.get_level_values(livello_prezzi)

    df.columns = [str(c).strip().lower() for c in df.columns]
    mancanti = [c for c in COLONNE if c not in df.columns]
    if mancanti:
        raise DataError(f"Colonne mancanti{f' per {ticker}' if ticker else ''}: {', '.join(mancanti)}.")
    df = df[COLONNE].astype(float)

    indice = pd.to_datetime(df.index)
    if indice.tz is not None:
        indice = indice.tz_localize(None)
    df.index = indice.normalize().astype("datetime64[ns]")
    df.index.name = "date"
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.empty:
        raise DataError(f"Nessun dato utilizzabile{f' per {ticker}' if ticker else ''}.")
    return df


class DataProvider(ABC):
    """Contratto di ogni fonte dati."""

    name: str = "astratto"

    @abstractmethod
    def get_history(self, ticker: str, start: date, end: date | None) -> pd.DataFrame:
        """Barre giornaliere aggiustate da start a end COMPRESA, nel formato standard."""


class YahooProvider(DataProvider):
    """Dati giornalieri gratuiti tramite yfinance (fonte non ufficiale)."""

    name = "yahoo"

    def get_history(self, ticker: str, start: date, end: date | None) -> pd.DataFrame:
        import yfinance as yf

        # In yfinance la data «end» è ESCLUSA: aggiungo un giorno per includerla.
        fine_esclusa = (end or date.today()) + timedelta(days=1)
        try:
            grezzo = yf.download(
                ticker, start=start.isoformat(), end=fine_esclusa.isoformat(),
                interval="1d", auto_adjust=True, progress=False, threads=False,
            )
        except Exception as exc:  # rete assente, servizio non raggiungibile...
            raise DataError(f"Download di {ticker} non riuscito (rete o servizio): {exc}") from exc
        return normalize_history(grezzo, ticker)

    @staticmethod
    def library_version() -> str:
        import yfinance as yf

        return str(getattr(yf, "__version__", "sconosciuta"))


# --- Fonte alternativa da file CSV (prompt 5.3) -----------------------------------------

import re  # noqa: E402
from pathlib import Path  # noqa: E402

_SINONIMI = {
    "date": "date", "data": "date", "datetime": "date", "timestamp": "date",
    "open": "open", "apertura": "open",
    "high": "high", "massimo": "high", "max": "high",
    "low": "low", "minimo": "low", "min": "low",
    "close": "close", "chiusura": "close", "last": "close",
    "adjclose": "adj_close", "adjustedclose": "adj_close", "chiusuraaggiustata": "adj_close",
    "volume": "volume", "vol": "volume",
}


def _nome_standard(nome: str) -> str:
    chiave = re.sub(r"[^a-z]", "", str(nome).strip().lower())
    return _SINONIMI.get(chiave, chiave)


def _converti_date(valori: pd.Series, formato: str | None) -> pd.DatetimeIndex:
    """Converte le date; se il formato è ambiguo (es. 03/04/2024) chiede di indicarlo."""
    testo = valori.astype(str).str.strip()
    if formato:
        return pd.DatetimeIndex(pd.to_datetime(testo, format=formato))
    if testo.str.match(r"^\d{4}-\d{2}-\d{2}").all():
        return pd.DatetimeIndex(pd.to_datetime(testo.str[:10], format="%Y-%m-%d"))
    parti = testo.str.extract(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
    if parti.isna().any().any():
        raise DataError("Formato delle date non riconosciuto: indicalo con il parametro date_format (es. %d/%m/%Y).")
    primo, secondo = parti[0].astype(int), parti[1].astype(int)
    if (primo > 12).any() and (secondo <= 12).all():
        sep = testo.iloc[0][len(parti.iloc[0, 0])]
        return pd.DatetimeIndex(pd.to_datetime(testo, format=f"%d{sep}%m{sep}%Y"))
    if (secondo > 12).any() and (primo <= 12).all():
        sep = testo.iloc[0][len(parti.iloc[0, 0])]
        return pd.DatetimeIndex(pd.to_datetime(testo, format=f"%m{sep}%d{sep}%Y"))
    raise DataError("Le date sono ambigue (giorno/mese o mese/giorno?): indica il formato con date_format, "
                    "per esempio «%d/%m/%Y». Non lo indovino.")


class CsvProvider(DataProvider):
    """Legge file CSV forniti dall'utente da data/import/<TICKER>.csv e li porta allo standard."""

    name = "csv"

    def __init__(self, cartella: Path | None = None, date_format: str | None = None) -> None:
        from tsystem.config.config import RADICE

        self.cartella = cartella or (RADICE / "data" / "import")
        self.date_format = date_format
        self.last_meta: dict[str, str] = {}

    def get_history(self, ticker: str, start: date | None = None, end: date | None = None) -> pd.DataFrame:
        percorso = self.cartella / f"{ticker}.csv"
        if not percorso.exists():
            raise DataError(f"File non trovato: {percorso}")
        testo = percorso.read_text(encoding="utf-8-sig")
        prima_riga = testo.splitlines()[0] if testo else ""
        separatore = ";" if prima_riga.count(";") > prima_riga.count(",") else ","
        grezzo = pd.read_csv(percorso, sep=separatore, dtype=str, encoding="utf-8-sig")
        grezzo.columns = [_nome_standard(c) for c in grezzo.columns]
        if "date" not in grezzo.columns:
            raise DataError(f"{ticker}: manca la colonna delle date.")

        df = pd.DataFrame(index=_converti_date(grezzo["date"], self.date_format))
        for col in [c for c in grezzo.columns if c != "date"]:
            valori = grezzo[col].astype(str).str.strip()
            if separatore == ";":  # stile europeo: 1.234,56
                valori = valori.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
            df[col] = pd.to_numeric(valori.values, errors="coerce")

        if "adj_close" in df.columns:
            if "close" in df.columns and (df["adj_close"] - df["close"]).abs().max() > 1e-9 * df["close"].abs().max():
                raise DataError(
                    f"{ticker}: il file contiene Close e Adj Close diversi. Adj Close è aggiustato, ma non è chiaro "
                    "come aggiustare open, high e low: usarli così mescolerebbe prezzi aggiustati e non aggiustati. "
                    "Procurati un file con tutti i prezzi aggiustati."
                )
            df["close"] = df["adj_close"]
            df = df.drop(columns=["adj_close"])
            self.last_meta = {"adjustment": "Adj Close uguale a Close: nessun aggiustamento necessario"}
        else:
            self.last_meta = {"adjustment": "aggiustamento non verificato"}

        risultato = normalize_history(df, ticker)
        if start is not None:
            risultato = risultato[risultato.index >= pd.Timestamp(start)]
        if end is not None:
            risultato = risultato[risultato.index <= pd.Timestamp(end)]
        return risultato
