"""Metriche del backtest (prompt 11.2). Funzioni pure.

Un numero solo non basta: un rendimento alto con un drawdown enorme è fragile; un win rate alto
con perdite grandi è una trappola. Le metriche si confrontano solo sullo STESSO periodo e con gli
STESSI costi. Quando i dati non bastano, il valore è NonCalcolabile con il motivo: mai zero,
mai un numero inventato.

Le metriche sui trade includono le eventuali posizioni ancora aperte a fine test, valutate alla
chiusura dell'ultimo giorno (motivo «fine test»).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

Z_95 = 1.959963984540054   # quantile della normale per un intervallo al 95%


@dataclass(frozen=True)
class NonCalcolabile:
    """Valore che non si può calcolare con i dati disponibili; `motivo` spiega perché."""
    motivo: str

    def __str__(self) -> str:
        return f"non calcolabile ({self.motivo})"


Valore = float | NonCalcolabile


def calcolabile(v: Any) -> bool:
    return not isinstance(v, NonCalcolabile)


def _equity(equity: pd.Series) -> pd.Series:
    e = pd.Series(equity, dtype=float).dropna()
    if (e <= 0).any():
        raise ValueError("L'equity deve essere positiva in ogni giorno.")
    return e


def total_return(equity: pd.Series, initial_capital: float | None = None) -> Valore:
    """Rendimento totale in %, calcolato sul CAPITALE INIZIALE quando è noto.

    A cosa serve: dice quanto è cresciuto il conto. Formula: (equity finale / capitale − 1) × 100.
    Esempio: capitale 10.000, equity finale 11.000 → 10%. Senza capitale si usa il primo punto
    della curva (si perde il primo giorno: il valore non coincide con profitto / capitale).
    """
    e = _equity(equity)
    if len(e) == 0:
        return NonCalcolabile("curva vuota")
    base = float(initial_capital) if initial_capital else float(e.iloc[0])
    return (float(e.iloc[-1]) / base - 1) * 100


def _anni(e: pd.Series) -> float:
    return (e.index[-1] - e.index[0]).days / 365.25


def cagr(equity: pd.Series, periods_per_year: int = 252, initial_capital: float | None = None) -> Valore:
    """Rendimento composto annuo (CAGR) in %.

    A cosa serve: confronta periodi di lunghezza diversa. Formula: (finale / iniziale)^(1/anni) − 1,
    con anni = giorni di calendario / 365,25. Esempio: da 10.000 a 12.100 in due anni → 10%.
    Con meno di periods_per_year giorni di borsa: «periodo breve: CAGR poco significativo».
    """
    e = _equity(equity)
    if len(e) < periods_per_year:
        return NonCalcolabile("periodo breve: CAGR poco significativo")
    anni = _anni(e)
    base = float(initial_capital) if initial_capital else float(e.iloc[0])
    return ((float(e.iloc[-1]) / base) ** (1 / anni) - 1) * 100


def _rendimenti(e: pd.Series) -> pd.Series:
    return e.pct_change().dropna()


def annual_volatility(equity: pd.Series, periods_per_year: int = 252) -> Valore:
    """Volatilità annua in %: deviazione standard dei rendimenti giornalieri × radice(periodi annui).

    A cosa serve: misura quanto oscilla il conto. Esempio: 1% al giorno → circa 15,9% l'anno.
    """
    r = _rendimenti(_equity(equity))
    if len(r) < 2:
        return NonCalcolabile("meno di due rendimenti giornalieri")
    return float(r.std(ddof=1)) * math.sqrt(periods_per_year) * 100


def sharpe(equity: pd.Series, periods_per_year: int = 252, risk_free_pct: float = 0.0) -> Valore:
    """Indice di Sharpe: rendimento medio in eccesso / deviazione standard, annualizzato.

    A cosa serve: rendimento per unità di oscillazione. Formula: media(r − rf/periodi) / dev.std(r)
    × radice(periodi). Esempio: media 0,05% al giorno, dev.std 1% → 0,05 × radice(252) ≈ 0,79.
    """
    r = _rendimenti(_equity(equity))
    if len(r) < 2:
        return NonCalcolabile("meno di due rendimenti giornalieri")
    dev = float(r.std(ddof=1))
    if dev == 0:
        return NonCalcolabile("nessuna oscillazione")
    eccesso = r - risk_free_pct / 100 / periods_per_year
    return float(eccesso.mean()) / dev * math.sqrt(periods_per_year)


def drawdown_series(equity: pd.Series) -> pd.Series:
    """Calo percentuale (negativo o zero) dal massimo precedente, per ogni giorno."""
    e = _equity(equity)
    return (e / e.cummax() - 1) * 100


def max_drawdown(equity: pd.Series) -> dict[str, Any]:
    """Drawdown massimo in % (negativo) con data di inizio (massimo precedente), minimo e recupero.

    A cosa serve: la perdita peggiore subita da un massimo. Esempio: 100 → 120 → 90 → 130:
    (90 / 120 − 1) = −25%, inizio al 120, minimo al 90, recupero quando si torna sopra 120.
    """
    e = _equity(equity)
    dd = drawdown_series(e)
    valore = float(dd.min()) if len(dd) else 0.0
    if valore >= 0:
        return {"valore": 0.0, "inizio": None, "minimo": None, "recupero": None}
    minimo = dd.idxmin()
    inizio = e.loc[:minimo].idxmax()
    dopo = e.loc[minimo:]
    recuperati = dopo[dopo >= e.loc[inizio]]
    recupero = recuperati.index[0] if len(recuperati) else "non recuperato"
    return {"valore": valore, "inizio": inizio, "minimo": minimo, "recupero": recupero}


def return_over_drawdown(equity: pd.Series, periods_per_year: int = 252,
                         initial_capital: float | None = None) -> Valore:
    """CAGR / valore assoluto del drawdown massimo.

    A cosa serve: quanto rende il conto per ogni punto di calo sopportato. Esempio: CAGR 10%,
    drawdown −20% → 0,5. Non calcolabile se il drawdown è zero o il CAGR non è calcolabile.
    """
    c = cagr(equity, periods_per_year, initial_capital)
    if not calcolabile(c):
        return c
    dd = max_drawdown(equity)["valore"]
    if dd == 0:
        return NonCalcolabile("drawdown zero")
    return c / abs(dd)


def _profitti(trades: pd.DataFrame) -> pd.Series:
    return pd.Series(trades["profitto_netto"], dtype=float) if len(trades) else pd.Series(dtype=float)


def profit_factor(trades: pd.DataFrame) -> Valore:
    """Somma dei profitti netti / valore assoluto della somma delle perdite nette.

    A cosa serve: >1 significa che si è guadagnato più di quanto perso. Esempio: +300, +200, −250
    → 500 / 250 = 2. Non calcolabile senza trade o senza perdite.
    """
    p = _profitti(trades)
    if len(p) == 0:
        return NonCalcolabile("nessun trade")
    perdite = -p[p < 0].sum()
    if perdite == 0:
        return NonCalcolabile("nessuna perdita")
    return float(p[p > 0].sum()) / float(perdite)


def win_rate(trades: pd.DataFrame) -> dict[str, Valore]:
    """Percentuale di trade vincenti con intervallo di Wilson al 95%.

    Formula di Wilson (n trade, p quota di vincenti, z = 1,96):
      centro = (p + z²/(2n)) / (1 + z²/n)
      ampiezza = z × radice(p(1−p)/n + z²/(4n²)) / (1 + z²/n)
      intervallo = centro ± ampiezza.
    Esempio: 6 vincenti su 10 → 60%, intervallo circa 31%–83%: con pochi trade l'incertezza è enorme.
    """
    p = _profitti(trades)
    n = len(p)
    if n == 0:
        nc = NonCalcolabile("nessun trade")
        return {"valore": nc, "basso": nc, "alto": nc}
    q = float((p > 0).sum()) / n
    z2 = Z_95 ** 2
    centro = (q + z2 / (2 * n)) / (1 + z2 / n)
    ampiezza = Z_95 * math.sqrt(q * (1 - q) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return {"valore": q * 100, "basso": (centro - ampiezza) * 100, "alto": (centro + ampiezza) * 100}


def expectancy(trades: pd.DataFrame) -> Valore:
    """Aspettativa: rendimento netto medio per trade, in % del conto. Esempio: +1%, −0,5%, +0,4% → 0,3%."""
    if len(trades) == 0:
        return NonCalcolabile("nessun trade")
    return float(pd.Series(trades["rend_conto_pct"], dtype=float).mean())


def avg_win(trades: pd.DataFrame) -> Valore:
    """Vincita media per trade vincente, in % del conto."""
    r = pd.Series(trades["rend_conto_pct"], dtype=float) if len(trades) else pd.Series(dtype=float)
    v = r[pd.Series(_profitti(trades).values, index=r.index) > 0] if len(r) else r
    return float(v.mean()) if len(v) else NonCalcolabile("nessun trade vincente")


def avg_loss(trades: pd.DataFrame) -> Valore:
    """Perdita media per trade perdente, in % del conto (negativa)."""
    r = pd.Series(trades["rend_conto_pct"], dtype=float) if len(trades) else pd.Series(dtype=float)
    v = r[pd.Series(_profitti(trades).values, index=r.index) < 0] if len(r) else r
    return float(v.mean()) if len(v) else NonCalcolabile("nessuna perdita")


def n_trades(trades: pd.DataFrame) -> int:
    """Numero di trade (compresi quelli aperti a fine test)."""
    return int(len(trades))


def avg_holding_days(trades: pd.DataFrame) -> Valore:
    """Durata media dei trade in giorni di calendario."""
    if len(trades) == 0:
        return NonCalcolabile("nessun trade")
    durata = pd.to_datetime(trades["data_uscita"]) - pd.to_datetime(trades["data_entrata"])
    return float(durata.dt.days.mean())


def exposure_pct(positions: pd.DataFrame) -> Valore:
    """Percentuale dei giorni con almeno una posizione aperta. Esempio: 50 giorni su 200 → 25%."""
    if len(positions) == 0:
        return NonCalcolabile("nessun giorno simulato")
    if positions.shape[1] == 0:
        return 0.0
    return float((positions.abs().sum(axis=1) > 0).mean()) * 100


def turnover(trades: pd.DataFrame, equity: pd.Series) -> Valore:
    """Rotazione annua: controvalore scambiato / 2 / equity media / anni.

    A cosa serve: quante volte all'anno il conto viene «girato»; più rotazione = più costi.
    Esempio: 200.000 scambiati (100.000 acquisti + 100.000 vendite) in un anno su un conto medio di
    50.000 → 2 volte. Le posizioni aperte a fine test contano solo per l'acquisto.
    """
    e = _equity(equity)
    anni = _anni(e)
    if anni <= 0:
        return NonCalcolabile("periodo nullo")
    if len(trades) == 0:
        return 0.0
    acquisti = (trades["azioni"] * trades["prezzo_entrata"]).sum()
    chiusi = trades["motivo_uscita"] != "fine test"
    vendite = (trades.loc[chiusi, "azioni"] * trades.loc[chiusi, "prezzo_uscita"]).sum()
    return float((acquisti + vendite) / 2 / e.mean() / anni)


def total_costs(trades: pd.DataFrame) -> float:
    """Costi totali pagati (commissioni + slippage di esempio)."""
    return float(trades["costi"].sum()) if len(trades) else 0.0


def costs_pct_of_gross(trades: pd.DataFrame) -> Valore:
    """Costi in % del profitto lordo (profitto prima dei costi). Esempio: lordo 1.000, costi 150 → 15%."""
    if len(trades) == 0:
        return NonCalcolabile("nessun trade")
    lordo = float((trades["profitto_netto"] + trades["costi"]).sum())
    if lordo <= 0:
        return NonCalcolabile("profitto lordo non positivo")
    return total_costs(trades) / lordo * 100


def best_trade_share(trades: pd.DataFrame) -> Valore:
    """Quota del profitto totale dovuta al miglior trade, in %.

    A cosa serve: se un solo trade fa quasi tutto il risultato, il risultato è fragile.
    Esempio: profitti +800, +100, +100, −200 → totale 800 → 800 / 800 = 100%.
    """
    p = _profitti(trades)
    if len(p) == 0:
        return NonCalcolabile("nessun trade")
    totale = float(p.sum())
    if totale <= 0:
        return NonCalcolabile("profitto totale non positivo")
    return float(p.max()) / totale * 100


def yearly_returns(equity: pd.Series, initial_capital: float | None = None) -> pd.Series:
    """Rendimento in % per anno di calendario (il primo anno parte dal capitale iniziale se noto)."""
    e = _equity(equity)
    fine_anno = e.groupby(e.index.year).last()
    inizio = float(initial_capital) if initial_capital else float(e.iloc[0])
    precedenti = fine_anno.shift(1)
    precedenti.iloc[0] = inizio
    return (fine_anno / precedenti - 1) * 100


def metrics_table(result: Any, cfg: dict[str, Any]) -> pd.DataFrame:
    """Tabella ordinata di tutte le metriche, con unità e note (BacktestResult del prompt 11.1)."""
    m = cfg["settings"]["metrics"]
    ppy, rf = int(m["periods_per_year"]), float(m["risk_free_pct"])
    minimo = int(((cfg["settings"].get("validation") or {}).get("min_trades")) or 30)
    eq, tr, cap = result.equity, result.trades, result.initial_capital
    dd = max_drawdown(eq)
    wr = win_rate(tr)
    nota_campione = f"campione piccolo: meno di {minimo} trade" if len(tr) < minimo else ""

    def data(x: Any) -> str:
        return x.date().isoformat() if isinstance(x, pd.Timestamp) else ("—" if x is None else str(x))

    righe = [
        ("Rendimento totale", total_return(eq, cap), "%", "sul capitale iniziale, costi inclusi"),
        ("CAGR", cagr(eq, ppy, cap), "%", ""),
        ("Volatilità annua", annual_volatility(eq, ppy), "%", ""),
        ("Sharpe", sharpe(eq, ppy, rf), "", f"rendimento senza rischio {rf}%"),
        ("Drawdown massimo", dd["valore"], "%",
         f"inizio {data(dd['inizio'])}, minimo {data(dd['minimo'])}, recupero {data(dd['recupero'])}"),
        ("Rendimento / drawdown", return_over_drawdown(eq, ppy, cap), "", ""),
        ("Numero di trade", n_trades(tr), "", nota_campione),
        ("Profit factor", profit_factor(tr), "", nota_campione),
        ("Win rate", wr["valore"], "%",
         (f"intervallo 95% {wr['basso']:.1f}–{wr['alto']:.1f}%" if calcolabile(wr["basso"]) else "")
         + (f"; {nota_campione}" if nota_campione else "")),
        ("Aspettativa per trade", expectancy(tr), "% del conto", ""),
        ("Vincita media", avg_win(tr), "% del conto", ""),
        ("Perdita media", avg_loss(tr), "% del conto", ""),
        ("Durata media dei trade", avg_holding_days(tr), "giorni", "giorni di calendario"),
        ("Esposizione", exposure_pct(result.positions), "% dei giorni", ""),
        ("Rotazione annua", turnover(tr, eq), "volte", ""),
        ("Costi totali", total_costs(tr), "valuta", f"costo per lato {cfg['settings']['costs']['cost_per_side_pct']}%"),
        ("Costi / profitto lordo", costs_pct_of_gross(tr), "%", ""),
        ("Quota del miglior trade", best_trade_share(tr), "%", ""),
    ]
    tabella = pd.DataFrame([{"metrica": n, "valore": v if calcolabile(v) else str(v), "unita": u, "nota": no}
                            for n, v, u, no in righe])
    return tabella


def is_number(v: Any) -> bool:
    return isinstance(v, (int, float, np.floating)) and not isinstance(v, bool) and math.isfinite(float(v))
