"""Studio DESCRITTIVO degli asset nella finestra di selezione (prompt 6.1).

Non è un backtest e non prevede il futuro: descrive come ogni asset si è comportato
nel passato. Usa solo dati ottenuti con store.load_selection (mai load_lock, mai
dati dopo selection_end). Le righe prima di selection_start servono solo al
riscaldamento degli indicatori; le misure si calcolano sulle righe della finestra.

Termini usati:
- evento: un giorno in cui si verifica una condizione (per esempio un nuovo massimo);
- rendimento futuro a h giorni: quanto è cambiato il prezzo h sedute dopo l'evento;
- errore standard: quanto è incerta una media (qui deviazione standard / radice del
  numero di eventi: una SEMPLIFICAZIONE, perché ignora la dipendenza tra i giorni);
- rapporto: differenza divisa per errore standard; più è alto, meno è probabile che
  la differenza sia solo rumore.
"""
from __future__ import annotations

import math
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.config.config import load_config
from tsystem.signals.indicators import forward_return, is_new_high, rolling_vol, sma

Loader = Callable[[str, dict[str, Any]], pd.DataFrame]


# ---------------------------------------------------------------- strumenti comuni
def volatility_state(close: pd.Series, lookback: int, baseline_lookback: int) -> pd.Series:
    """Stato di volatilità alla chiusura di t: True = volatile, False = calmo, NA nel riscaldamento.

    Volatile se la volatilità degli ultimi `lookback` rendimenti supera la MEDIANA delle
    volatilità dei `baseline_lookback` giorni PRECEDENTI (t escluso). Definizione unica,
    riusata da analysis/regimes.py.
    """
    vol = rolling_vol(close.pct_change(), lookback)
    mediana = vol.shift(1).rolling(baseline_lookback, min_periods=baseline_lookback).median()
    stato = (vol > mediana).astype("boolean")
    return stato.mask(vol.isna() | mediana.isna())


def thin_events(eventi: pd.Series, distanza: int) -> pd.Series:
    """Tiene un evento e ignora quelli nelle `distanza` sedute successive (stesso episodio)."""
    tenuti = pd.Series(False, index=eventi.index)
    prossimo_libero = -1
    for pos, valore in enumerate(eventi.to_numpy()):
        if bool(valore) and pos > prossimo_libero:
            tenuti.iloc[pos] = True
            prossimo_libero = pos + distanza
    return tenuti


def label_behavior(n: int, diff: float, ratio: float, min_events: int, min_ratio: float) -> str:
    """Etichetta di un comportamento secondo la regola del prompt 6.1."""
    if n < min_events:
        return "dati insufficienti"
    if diff > 0:
        return "sì" if ratio >= min_ratio else "incerto"
    return "no"


def _confronto(eventi: pd.Series, rend_futuro: pd.Series, base: pd.Series) -> dict[str, float]:
    """Media degli eventi contro media di confronto, con errore standard e rapporto."""
    ev = rend_futuro[eventi].dropna()
    bs = rend_futuro[base].dropna()
    n = int(len(ev))
    media_ev = float(ev.mean()) if n else math.nan
    media_bs = float(bs.mean()) if len(bs) else math.nan
    diff = media_ev - media_bs
    se = float(ev.std(ddof=1) / math.sqrt(n)) if n > 1 else math.nan
    if se and not math.isnan(se):
        ratio = diff / se
    else:
        ratio = math.inf if diff > 0 else math.nan
    return {"n": n, "media_eventi": media_ev, "media_confronto": media_bs,
            "differenza": diff, "errore_standard": se, "rapporto": ratio}


# ---------------------------------------------------------------- misure per un asset
def momentum_behavior(close: pd.Series, mask: pd.Series, p: dict[str, Any]) -> dict[str, Any]:
    """(a) Continua dopo un nuovo massimo? Confronto alla pari con i giorni sopra la media."""
    h = p["momentum_horizon"]
    sopra = (close > sma(close, p["trend_sma"])).fillna(False)
    rf = forward_return(close, h)
    validi = mask & rf.notna()
    eventi = is_new_high(close, p["high_lookback"]).fillna(False).astype(bool) & sopra & validi
    eventi = thin_events(eventi, h)
    risultato = _confronto(eventi, rf, sopra & validi)
    risultato["etichetta"] = label_behavior(risultato["n"], risultato["differenza"], risultato["rapporto"],
                                            p["min_events_momentum"], p["min_ratio"])
    return risultato


def reversion_behavior(close: pd.Series, mask: pd.Series, p: dict[str, Any]) -> dict[str, Any]:
    """(b) Rimbalza dopo un calo rapido? Stesso confronto alla pari."""
    h, k = p["reversion_horizon"], p["drop_days"]
    sopra = (close > sma(close, p["trend_sma"])).fillna(False)
    calo = close / close.shift(k) - 1
    soglia = -p["drop_vol_mult"] * rolling_vol(close.pct_change(), p["drop_vol_lookback"]) * math.sqrt(k)
    rf = forward_return(close, h)
    validi = mask & rf.notna()
    eventi = (calo <= soglia).fillna(False) & sopra & validi
    eventi = thin_events(eventi, h)
    risultato = _confronto(eventi, rf, sopra & validi)
    risultato["etichetta"] = label_behavior(risultato["n"], risultato["differenza"], risultato["rapporto"],
                                            p["min_events_reversion"], p["min_ratio"])
    return risultato


def trend_gap(close: pd.Series, mask: pd.Series, p: dict[str, Any]) -> dict[str, Any]:
    """(c) Rendimento del giorno SUCCESSIVO nei giorni sopra e sotto la media (annualizzato)."""
    media = sma(close, p["trend_sma"])
    domani = close.pct_change().shift(-1)
    validi = mask & media.notna() & domani.notna()
    sopra = validi & (close > media)
    sotto = validi & (close <= media)
    n_su, n_giu = int(sopra.sum()), int(sotto.sum())
    ann = p["periods_per_year"]
    r_su = float(domani[sopra].mean() * ann) if n_su else math.nan
    r_giu = float(domani[sotto].mean() * ann) if n_giu else math.nan
    sufficiente = n_su >= p["min_days_per_regime"] and n_giu >= p["min_days_per_regime"]
    return {"giorni_sopra": n_su, "giorni_sotto": n_giu, "rend_ann_sopra": r_su, "rend_ann_sotto": r_giu,
            "divario_trend": (r_su - r_giu) if sufficiente else math.nan,
            "nota_trend": "" if sufficiente else "dati insufficienti"}


def calm_volatile(close: pd.Series, mask: pd.Series, p: dict[str, Any]) -> dict[str, Any]:
    """(d) Movimento assoluto medio del giorno successivo nei giorni calmi e volatili."""
    stato = volatility_state(close, p["vol_lookback"], p["vol_baseline_lookback"])
    domani = close.pct_change().shift(-1).abs()
    validi = mask & stato.notna().to_numpy() & domani.notna()
    vol = validi & stato.fillna(False).astype(bool)
    calmo = validi & ~stato.fillna(True).astype(bool)
    m_calmo = float(domani[calmo].mean()) if calmo.any() else math.nan
    m_vol = float(domani[vol].mean()) if vol.any() else math.nan
    rapporto = m_vol / m_calmo if m_calmo and not math.isnan(m_calmo) else math.nan
    return {"giorni_calmi": int(calmo.sum()), "giorni_volatili": int(vol.sum()),
            "mov_medio_calmi": m_calmo, "mov_medio_volatili": m_vol, "rapporto_volatile_calmo": rapporto}


def defensive_behavior(close: pd.Series, bench_close: pd.Series, mask: pd.Series,
                       p: dict[str, Any]) -> dict[str, Any]:
    """(e) Come si muove l'asset il giorno dopo che il benchmark ha chiuso sotto la sua media."""
    bench = bench_close.reindex(close.index)
    media_b = sma(bench, p["trend_sma"])
    giu = (bench < media_b) & media_b.notna()
    r_asset = close.pct_change().shift(-1)
    r_bench = bench.pct_change().shift(-1)
    giorni = mask & giu & r_asset.notna() & r_bench.notna()
    n = int(giorni.sum())
    media = float(r_asset[giorni].mean() * p["periods_per_year"]) if n else math.nan
    corr = float(r_asset[giorni].corr(r_bench[giorni])) if n > 2 else math.nan
    if n < p["min_days_per_regime"]:
        etichetta = "dati insufficienti"
    elif media > 0 and corr < p["defensive_max_corr"]:
        etichetta = "difensivo"
    else:
        etichetta = "non difensivo"
    return {"giorni_benchmark_giu": n, "rend_ann_benchmark_giu": media, "corr_benchmark_giu": corr,
            "difensivo": etichetta}


def overall_label(a: str, b: str) -> str:
    """(f) Etichetta complessiva."""
    if a == "sì" and b == "sì":
        return "misto"
    if a == "sì":
        return "momentum"
    if b == "sì":
        return "mean reversion"
    return "nessun comportamento chiaro"


def describe(a: str, b: str, e: str) -> str:
    """Riga di descrizione da MODELLO DI TESTO fisso (nessuna frase libera)."""
    return (f"Nella finestra di selezione: continua dopo i nuovi massimi = {a}; "
            f"rimbalza dopo i cali rapidi = {b}; difensivo = {e}")


def study_one(ticker: str, df: pd.DataFrame, bench_df: pd.DataFrame | None, mask: pd.Series,
              p: dict[str, Any], is_benchmark: bool) -> dict[str, Any]:
    """Tutte le misure per un ticker.

    Per sicurezza la serie viene tagliata all'ultima data della finestra: nessuna misura,
    nemmeno un rendimento futuro, può usare dati successivi a selection_end.
    """
    if not mask.any():
        raise ValueError(f"{ticker}: nessuna riga nella finestra di selezione.")
    fine = mask[mask].index.max()
    df, mask = df.loc[:fine], mask.loc[:fine]
    if bench_df is not None:
        bench_df = bench_df.loc[:fine]
    close = df["close"]
    mom = momentum_behavior(close, mask, p)
    rev = reversion_behavior(close, mask, p)
    riga: dict[str, Any] = {"ticker": ticker, "righe_finestra": int(mask.sum())}
    for prefisso, ris in (("mom", mom), ("rev", rev)):
        for chiave, valore in ris.items():
            riga[f"{prefisso}_{chiave}"] = valore
    riga.update(trend_gap(close, mask, p))
    riga.update(calm_volatile(close, mask, p))
    if is_benchmark or bench_df is None:
        riga.update({"giorni_benchmark_giu": math.nan, "rend_ann_benchmark_giu": math.nan,
                     "corr_benchmark_giu": math.nan,
                     "difensivo": "benchmark" if is_benchmark else "dati insufficienti"})
    else:
        riga.update(defensive_behavior(close, bench_df["close"], mask, p))
    riga["etichetta"] = overall_label(mom["etichetta"], rev["etichetta"])
    riga["descrizione"] = describe(mom["etichetta"], rev["etichetta"], riga["difensivo"])
    return riga


def study_params(cfg: dict[str, Any]) -> dict[str, Any]:
    """Unisce le sezioni regimes e asset_study in un solo dizionario di parametri."""
    s = cfg["settings"]
    return {**s["regimes"], **s["asset_study"]}


def run_asset_study(cfg: dict[str, Any] | None = None, loader: Loader | None = None,
                    mask_fn: Callable[[pd.DataFrame, dict[str, Any]], pd.Series] | None = None,
                    ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[str]]:
    """Esegue lo studio. Restituisce (tabella, correlazione, correlazione con benchmark giù, avvisi)."""
    from tsystem.data import store

    cfg = cfg or load_config()
    loader = loader or store.load_selection
    mask_fn = mask_fn or store.in_selection_mask
    p = study_params(cfg)
    benchmark = str(p["benchmark"]).upper()
    avvisi: list[str] = []
    dati: dict[str, pd.DataFrame] = {}
    for ticker in cfg["settings"]["universe"]["study_tickers"]:
        try:
            dati[ticker] = loader(ticker, cfg)
        except (FileNotFoundError, OSError) as exc:
            avvisi.append(f"AVVISO: {ticker} saltato, dati processati non disponibili ({exc}).")
    if not dati:
        raise FileNotFoundError("Nessun dato processato: esegui prima scripts/prepare_data.py.")
    bench_df = dati.get(benchmark)
    if bench_df is None:
        avvisi.append(f"AVVISO: benchmark {benchmark} senza dati: comportamento difensivo non calcolabile.")

    righe = []
    rendimenti = {}
    fine = pd.Timestamp(cfg["settings"]["windows"]["selection_end"])
    dati = {t: d.loc[d.index <= fine] for t, d in dati.items()}  # mai oltre selection_end
    bench_df = dati.get(benchmark)
    for ticker, df in dati.items():
        mask = mask_fn(df, cfg)
        righe.append(study_one(ticker, df, bench_df, mask, p, ticker.upper() == benchmark))
        rendimenti[ticker] = df["close"].pct_change()[mask]
    tabella = pd.DataFrame(righe).set_index("ticker")

    rend = pd.DataFrame(rendimenti)
    corr = rend.corr()
    if bench_df is not None:
        bc = bench_df["close"]
        giu = (bc < sma(bc, p["trend_sma"])) & sma(bc, p["trend_sma"]).notna()
        # stato del benchmark alla chiusura di t-1, rendimenti del giorno t (stessa logica del punto e)
        giu_ieri = giu.astype(bool).shift(1, fill_value=False)
        corr_giu = rend[giu_ieri.reindex(rend.index).fillna(False).astype(bool)].corr()
    else:
        corr_giu = pd.DataFrame(np.nan, index=corr.index, columns=corr.columns)
    return tabella, corr, corr_giu, avvisi
