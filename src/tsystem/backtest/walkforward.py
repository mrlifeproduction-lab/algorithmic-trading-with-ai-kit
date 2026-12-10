"""Walk-forward a parametri fissi (prompt 12.4, cancello G4).

Un risultato complessivo può nascondere una sola buona stagione. Qui la finestra di selezione si
divide in tratti consecutivi e non sovrapposti di walkforward.test_months mesi e si guarda come va
la strategia, con i parametri GIÀ FISSATI nella scheda, in ciascun tratto. Non si ricalibra nulla
(la ricalibrazione periodica è un altro test: prompt 13.4).

Per ogni tratto:
- i dati precedenti servono solo a riscaldare gli indicatori; il conto parte flat (solo liquidità);
- i segnali nati PRIMA dell'inizio del tratto non aprono posizioni: un segnale già acceso alla
  chiusura del giorno prima dell'inizio resta ignorato finché non torna a 0 (poi un nuovo segnale
  vale normalmente);
- il tratto finisce all'ultima seduta del periodo: le posizioni ancora aperte sono valutate alla
  chiusura («fine test»), senza costo di uscita.
Esito del tratto: «valutabile» se ha almeno min_trades_per_segment trade; «superato» se valutabile
con rendimento netto positivo E profit factor > 1. ECCEZIONE dichiarata: un tratto senza perdite
con rendimento positivo vale come superato (è l'unica eccezione alla regola «non calcolabile =
non superata» del cancello G1). Altrimenti «non superato» o «non valutabile».
G4: superato se i tratti valutabili sono almeno min_segments E i superati sono almeno
min_pass_pct% dei valutabili; con meno di min_segments tratti valutabili: «non superato: dati
insufficienti» (mai ignorato). L'ultimo tratto incompleto si scarta e si dichiara.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

import pandas as pd

from tsystem.backtest.collaudo import require_validated_backtester
from tsystem.backtest.metrics import calcolabile, max_drawdown, profit_factor, total_return
from tsystem.backtest.validation import _funzioni, _scheda, strategy_backtest
from tsystem.learning.experiment_log import log_experiment


def segments(cfg: dict[str, Any]) -> tuple[list[tuple[pd.Timestamp, pd.Timestamp]], str | None]:
    """Tratti consecutivi [inizio, fine] di test_months mesi dentro la finestra di selezione.

    Restituisce (tratti, nota): la nota dichiara l'eventuale ultimo tratto incompleto scartato.
    """
    finestre = cfg["settings"]["windows"]
    inizio = pd.Timestamp(date.fromisoformat(str(finestre["selection_start"])))
    fine_finestra = pd.Timestamp(date.fromisoformat(str(finestre["selection_end"])))
    mesi = int(cfg["settings"]["walkforward"]["test_months"])
    tratti, nota = [], None
    while inizio <= fine_finestra:
        fine = inizio + pd.DateOffset(months=mesi) - pd.Timedelta(days=1)
        if fine > fine_finestra:
            nota = (f"Ultimo tratto incompleto scartato: {inizio.date()} → {fine_finestra.date()} "
                    f"(meno di {mesi} mesi).")
            break
        tratti.append((inizio, fine))
        inizio = fine + pd.Timedelta(days=1)
    return tratti, nota


def _senza_segnali_vecchi(funzione: Callable, inizio: pd.Timestamp) -> Callable:
    """Avvolge una funzione di segnale: un segnale già acceso prima di `inizio` resta spento finché
    non torna a 0. Non guarda il futuro: usa solo il segnale fino a ogni data."""
    def avvolta(df: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
        out = funzione(df, params).copy()
        s = out["signal"].fillna(0)
        prima = s[s.index < inizio]
        if len(prima) and prima.iloc[-1] > 0:
            dopo = s[s.index >= inizio]
            zeri = dopo[dopo <= 0]
            fine_vecchio = zeri.index[0] if len(zeri) else None
            maschera = (s.index >= inizio) & ((s.index < fine_vecchio) if fine_vecchio is not None else True)
            out.loc[maschera, "signal"] = 0.0
        return out
    return avvolta


def _esito_tratto(r: Any, minimo: int) -> dict[str, Any]:
    n = len(r.trades)
    rend = total_return(r.equity, r.initial_capital)
    pf = profit_factor(r.trades)
    dd = float(max_drawdown(r.equity)["valore"])
    nota = ""
    if n < minimo:
        esito = "non valutabile"
    else:
        pf_ok = calcolabile(pf) and pf > 1
        if not calcolabile(pf) and pf.motivo == "nessuna perdita" and rend > 0:
            pf_ok, nota = True, "nessuna perdita con rendimento positivo: vale come superato (eccezione dichiarata)"
        esito = "superato" if (rend > 0 and pf_ok) else "non superato"
    return {"trade": n, "rendimento_netto_pct": rend, "profit_factor": pf if calcolabile(pf) else str(pf),
            "drawdown_max_pct": dd, "esito": esito, "nota": nota}


def walkforward_test(strategy: Any, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                     signal_functions: dict[str, Callable] | None = None, radice=None,
                     log: bool = True) -> dict[str, Any]:
    """Esegue il walk-forward e restituisce tabella dei tratti, esito di G4 e tratto peggiore."""
    require_validated_backtester(radice)
    wf = cfg["settings"]["walkforward"]
    scheda = _scheda(strategy)
    funzioni = _funzioni(signal_functions)
    tratti, nota_scarto = segments(cfg)
    riferimento = data[str(scheda["tickers"][0]).upper()].index
    righe = []
    for inizio, fine in tratti:
        giorni = riferimento[(riferimento >= inizio) & (riferimento <= fine)]
        if len(giorni) < 2:
            righe.append({"inizio": inizio.date(), "fine": fine.date(), "trade": 0, "rendimento_netto_pct": None,
                          "profit_factor": "non calcolabile (nessuna seduta)", "drawdown_max_pct": None,
                          "esito": "non valutabile", "nota": "nessuna seduta nel tratto"})
            continue
        funzioni_tratto = {t: _senza_segnali_vecchi(f, giorni[0]) for t, f in funzioni.items()}
        r = strategy_backtest(scheda, cfg, data, signal_functions=funzioni_tratto, start=giorni[0], end=giorni[-1])
        righe.append({"inizio": inizio.date(), "fine": fine.date(),
                      **_esito_tratto(r, int(wf["min_trades_per_segment"]))})
    tabella = pd.DataFrame(righe)
    valutabili = tabella[tabella["esito"] != "non valutabile"] if len(tabella) else tabella
    n_val = len(valutabili)
    superati = int((valutabili["esito"] == "superato").sum()) if n_val else 0
    pct = superati / n_val * 100 if n_val else 0.0
    if n_val < int(wf["min_segments"]):
        esito = "non superato: dati insufficienti"
    elif pct >= float(wf["min_pass_pct"]):
        esito = "superato"
    else:
        esito = "non superato"
    peggiore = None
    if len(tabella) and tabella["rendimento_netto_pct"].notna().any():
        riga = tabella.loc[tabella["rendimento_netto_pct"].astype(float).idxmin()]
        peggiore = {"inizio": riga["inizio"], "fine": riga["fine"],
                    "rendimento_netto_pct": float(riga["rendimento_netto_pct"])}
    note = [n for n in [nota_scarto] if n]
    if (tabella.get("nota", pd.Series(dtype=str)) != "").any():
        note.append("Almeno un tratto senza perdite è contato come superato (eccezione dichiarata).")
    if log:
        log_experiment(cfg, f"{scheda['id']}:walkforward", "selezione",
                       f"{wf['test_months']} mesi per tratto; parametri fissi", esito,
                       f"{superati}/{n_val} tratti valutabili superati", radice=radice)
    return {"strategia": scheda["id"], "esito": esito, "tabella": tabella, "valutabili": n_val,
            "superati": superati, "pct_superati": pct, "peggiore": peggiore, "note": note,
            "soglie": {"min_segments": wf["min_segments"], "min_pass_pct": wf["min_pass_pct"],
                       "min_trades_per_segment": wf["min_trades_per_segment"]}}
