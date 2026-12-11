"""Il conto completo (prompt 13.3): core + satelliti attivi, misurato e descritto.

Qui non si sceglie più nulla: si assembla ciò che è stato scelto (13.1, 13.2), si misura con le
stesse metriche e si confronta con due riferimenti alla STESSA esposizione:
- «solo motore»: il motore del core sempre investito con peso allocation.core_pct / 100;
- «solo core»: il core da solo (senza satelliti).

Limiti di rischio a PASSAGGI ITERATI. I limiti (risk/limits.apply_limits) dipendono dallo stato del
conto (perdita del giorno, drawdown, posizioni), che dipende dalla simulazione, che dipende dai pesi.
Si parte dai pesi richiesti, si simula, si ricava lo stato giorno per giorno dalla curva ottenuta,
si riapplicano i limiti ai pesi richiesti e si ripete, al massimo ITERAZIONI_MASSIME volte
(ESEMPIO) o finché i pesi approvati non cambiano più. Il numero di passaggi è dichiarato.

Conto piccolo. Con il capitale iniziale e con 1/2 e 1/4 di esso, si conta quanti ordini d'entrata
del conto non si aprirebbero per azioni intere o per valore minimo (portfolio/sizing.to_shares),
usando l'equity della simulazione a quel capitale nel giorno della decisione e il prezzo di chiusura
(approssimazione dichiarata: l'ordine vero si esegue all'apertura del giorno dopo).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.backtest.engine import BacktestResult, Component, run_backtest
from tsystem.backtest.metrics import calcolabile, max_drawdown, metrics_table, return_over_drawdown, total_return
from tsystem.data.store import in_lock_mask, in_selection_mask
from tsystem.portfolio.allocation import ContoVuoto, active_core, assemble_components
from tsystem.portfolio.sizing import AVVISO_PICCOLA, to_shares
from tsystem.risk.limits import apply_limits

ITERAZIONI_MASSIME = 6           # ESEMPIO, dichiarato
FRAZIONI_CONTO_PICCOLO = (1.0, 0.5, 0.25)


@dataclass
class AccountReport:
    finestra: str
    risultato: BacktestResult
    metriche: pd.DataFrame
    contributi: pd.DataFrame
    correlazioni: pd.DataFrame
    riferimenti: dict[str, BacktestResult | None]
    conto_piccolo: pd.DataFrame
    interventi_rischio: pd.DataFrame
    iterazioni: int
    convergenza: bool
    note: list[str] = field(default_factory=list)


def _periodo(data: dict[str, pd.DataFrame], cfg: dict[str, Any], window: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    riferimento = data[sorted(data)[0]]
    maschera = in_selection_mask(riferimento, cfg) if window == "selection" else in_lock_mask(riferimento, cfg)
    if not maschera.any():
        raise ValueError(f"I dati non coprono la finestra «{window}».")
    return riferimento.index[maschera][0], riferimento.index[maschera][-1]


def _richiesti(componenti: list[Component], giorno: pd.Timestamp) -> dict[str, Any]:
    pesi: dict[str, Any] = {"core": {}, "sleeves": {}}
    for c in componenti:
        riga = {t: float(c.weights.at[giorno, t]) if giorno in c.weights.index else 0.0 for t in c.weights.columns}
        if c.id == "core":
            pesi["core"] = riga
        else:
            pesi["sleeves"][c.id] = riga
    return pesi


def _con_limiti(componenti: list[Component], r: BacktestResult, prices: dict[str, pd.DataFrame],
                cfg: dict[str, Any]) -> tuple[list[Component], list[dict[str, Any]]]:
    """Riapplica i limiti ai pesi RICHIESTI usando lo stato del conto ricavato dalla simulazione r."""
    nuovi = {c.id: c.weights.copy() for c in componenti}
    interventi = []
    massimo = r.equity.cummax()
    precedente = r.initial_capital
    for giorno in r.equity.index:
        oggi = float(r.equity[giorno])
        posizioni = r.positions.loc[giorno] if giorno in r.positions.index else pd.Series(dtype=float)
        holdings: dict[str, Any] = {"core": {}, "sleeves": {}}
        for chiave, azioni in posizioni.items():
            comp, t = str(chiave).split(":", 1)
            peso = float(azioni) * float(prices[t]["close"][giorno]) / oggi
            (holdings["core"] if comp == "core" else holdings["sleeves"].setdefault(comp, {}))[t] = peso
        stato = {"equity_oggi": oggi, "equity_chiusura_precedente": precedente,
                 "equity_massimo_storico_del_conto": float(massimo[giorno])}
        esito = apply_limits(_richiesti(componenti, giorno), holdings, stato, cfg)
        precedente = oggi
        for c in componenti:
            if c.id not in nuovi or giorno not in nuovi[c.id].index:
                continue
            approvati = esito.approved["core"] if c.id == "core" else esito.approved["sleeves"].get(c.id, {})
            for t, w in approvati.items():
                nuovi[c.id].at[giorno, t] = w
        if esito.decision != "ok":
            interventi.append({"data": giorno, "decisione": esito.decision,
                               "motivi": "; ".join(codice for codice, _ in esito.reasons)})
    return [Component(c.id, nuovi[c.id], c.stop_pct) for c in componenti], interventi


def backtest_with_limits(componenti: list[Component], prices: dict[str, pd.DataFrame], cfg: dict[str, Any],
                         start: pd.Timestamp, end: pd.Timestamp, initial_capital: float | None = None,
                         max_iter: int = ITERAZIONI_MASSIME) -> tuple[BacktestResult, pd.DataFrame, int, bool]:
    """Backtest con i limiti di rischio a passaggi iterati. Restituisce (risultato, interventi, passaggi, convergenza)."""
    correnti = componenti
    r = run_backtest(correnti, prices, cfg, start=start, end=end, initial_capital=initial_capital)
    interventi: list[dict[str, Any]] = []
    for passaggio in range(1, max_iter + 1):
        nuovi, interventi = _con_limiti(componenti, r, prices, cfg)
        uguali = all(np.allclose(n.weights.to_numpy(), c.weights.reindex_like(n.weights).to_numpy(), atol=1e-12)
                     for n, c in zip(nuovi, correnti))
        if uguali:
            return r, pd.DataFrame(interventi, columns=["data", "decisione", "motivi"]), passaggio, True
        correnti = nuovi
        r = run_backtest(correnti, prices, cfg, start=start, end=end, initial_capital=initial_capital)
    return r, pd.DataFrame(interventi, columns=["data", "decisione", "motivi"]), max_iter, False


def contributions(r: BacktestResult) -> pd.DataFrame:
    """Contributo di ciascun componente al profitto, in valuta e in % del profitto totale.

    La somma dei contributi coincide con il profitto totale (equity finale − capitale): identità
    contabile, perché il profitto giornaliero per componente comprende i costi pagati.
    """
    totale = float(r.equity.iloc[-1] - r.initial_capital)
    righe = []
    for comp in r.pnl_by_component.columns:
        valore = float(r.pnl_by_component[comp].sum())
        righe.append({"componente": comp, "profitto": valore,
                      "quota_pct": valore / totale * 100 if totale != 0 else float("nan")})
    righe.append({"componente": "TOTALE", "profitto": totale, "quota_pct": 100.0 if totale != 0 else float("nan")})
    return pd.DataFrame(righe)


def small_account(componenti: list[Component], prices: dict[str, pd.DataFrame], cfg: dict[str, Any],
                  start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Ordini d'entrata che NON si aprirebbero con il capitale iniziale, 1/2 e 1/4 (azioni intere, valore minimo)."""
    capitale = float(cfg["settings"]["account"]["starting_capital"])
    righe = []
    for frazione in FRAZIONI_CONTO_PICCOLO:
        cap = capitale * frazione
        r = run_backtest(componenti, prices, cfg, start=start, end=end, initial_capital=cap)
        ordini = non_aperti = 0
        for c in componenti:
            pesi = c.weights.reindex(r.equity.index).fillna(0.0)
            entrate = (pesi > 0) & (pesi.shift(1, fill_value=0.0) <= 0)
            for giorno, riga in entrate.iterrows():
                for t in riga.index[riga.to_numpy()]:
                    ordini += 1
                    q = to_shares({t: float(pesi.at[giorno, t])}, {t: float(prices[t]["close"][giorno])},
                                  float(r.equity[giorno]), cfg)
                    if len(q) == 0 or (q["avviso"] == AVVISO_PICCOLA).any():
                        non_aperti += 1
        righe.append({"capitale": cap, "ordini_di_entrata": ordini, "non_aperti": non_aperti,
                      "non_aperti_pct": non_aperti / ordini * 100 if ordini else float("nan")})
    return pd.DataFrame(righe)


def _riferimento_motore(cfg: dict[str, Any], prices: dict[str, pd.DataFrame], start, end) -> BacktestResult | None:
    core = active_core(cfg)
    if core is None:
        return None
    e = str(core["engine"]).upper()
    quota = float(cfg["settings"]["allocation"]["core_pct"]) / 100
    pesi = pd.DataFrame({e: quota}, index=prices[e].index)
    return run_backtest([Component("solo_motore", pesi, None)], {e: prices[e]}, cfg, start=start, end=end)


def _filtro_mercato(cfg: dict[str, Any], with_market_filter: bool, note: list[str]) -> None:
    if not with_market_filter:
        return
    filtro = cfg["settings"].get("market_filter")
    if filtro is None:
        raise ValueError("Filtro di mercato non definito: esegui il prompt 7.2.")
    if not filtro.get("enabled", False):
        note.append("Filtro di mercato richiesto ma market_filter.enabled è false: NON applicato.")
        return
    raise NotImplementedError("Il filtro di mercato non è ancora collegato (signals/rules.apply_market_filter, "
                              "parte facoltativa del prompt 13.3): va aggiunto e poi va rifatto il collaudo 11.3.")


def run_account(cfg: dict[str, Any], window: str = "selection", with_market_filter: bool = False,
                data: dict[str, pd.DataFrame] | None = None,
                signal_functions: dict[str, Callable] | None = None, radice=None) -> AccountReport:
    """Backtest del conto sulla finestra indicata («selection» o «lock»).

    data: prezzi per ticker. Per «selection», se mancano, si leggono con store.load_selection. Per
    «lock» vanno PASSATI (letti con load_lock e il gettone del registro degli accessi): questa
    funzione non legge mai la finestra bloccata da sola.
    """
    from tsystem.backtest.collaudo import require_validated_backtester
    from tsystem.portfolio.allocation import needed_tickers
    require_validated_backtester(radice)
    if window not in ("selection", "lock"):
        raise ValueError("window deve essere «selection» oppure «lock».")
    note: list[str] = []
    _filtro_mercato(cfg, with_market_filter, note)
    if data is None:
        if window == "lock":
            raise ValueError("Per la finestra bloccata i dati si passano già letti con il gettone (load_lock).")
        from tsystem.data.store import load_selection
        data = {t: load_selection(t, cfg) for t in needed_tickers(cfg)}
    componenti, messaggi = assemble_components(cfg, data, signal_functions)
    note += messaggi
    tickers = sorted({t for c in componenti for t in c.weights.columns})
    prezzi = {t: data[t] for t in tickers}
    inizio, fine = _periodo(prezzi, cfg, window)
    r, interventi, passaggi, converge = backtest_with_limits(componenti, prezzi, cfg, inizio, fine)
    note.append(f"Limiti di rischio applicati in {passaggi} passaggi"
                + ("" if converge else f" (massimo raggiunto senza convergenza: dichiarato)") + ".")
    solo_core = None
    if active_core(cfg) is not None:
        comp_core, _ = assemble_components(cfg, data, signal_functions, only_core=True)
        solo_core = run_backtest(comp_core, {t: data[t] for t in comp_core[0].weights.columns}, cfg,
                                 start=inizio, end=fine)
    else:
        note.append("Nessun core nel conto: i riferimenti «solo motore» e «solo core» non sono disponibili.")
    return AccountReport(
        finestra=window, risultato=r, metriche=metrics_table(r, cfg), contributi=contributions(r),
        correlazioni=r.pnl_by_component.corr(), conto_piccolo=small_account(componenti, prezzi, cfg, inizio, fine),
        riferimenti={"solo motore": _riferimento_motore(cfg, data, inizio, fine), "solo core": solo_core},
        interventi_rischio=interventi, iterazioni=passaggi, convergenza=converge, note=note)


# ---------------------------------------------------------------- finestra bloccata del conto

DECISIONE = "conto"
FILE_CRITERIO = "docs/criteri_blocco_conto.md"
MIN_SESSIONI_LOCK = 60          # ESEMPIO: sotto questa lunghezza la finestra è «troppo corta»


def criterion_text() -> str:
    return ("Nella finestra bloccata il rendimento netto del conto è positivo E il suo drawdown massimo è, in "
            "valore assoluto, non superiore a quello del riferimento «solo motore sempre investito». Se la finestra "
            f"ha meno di {MIN_SESSIONI_LOCK} sessioni o un componente attivo non ha almeno un trade, l'esito è "
            "«non decidibile».")


def evaluate_lock(rep: AccountReport) -> tuple[str, str]:
    """Applica il criterio così com'è."""
    r = rep.risultato
    if len(r.equity) < MIN_SESSIONI_LOCK:
        return "non decidibile", f"finestra di {len(r.equity)} sessioni, ne servono {MIN_SESSIONI_LOCK}"
    senza = [c for c in r.pnl_by_component.columns if (r.trades["componente"] == c).sum() == 0]
    if senza:
        return "non decidibile", f"componenti senza trade: {', '.join(senza)}"
    rif = rep.riferimenti.get("solo motore")
    if rif is None:
        return "non decidibile", "riferimento «solo motore» non disponibile (nessun core)"
    rend = float(total_return(r.equity, r.initial_capital))
    dd, dd_rif = float(max_drawdown(r.equity)["valore"]), float(max_drawdown(rif.equity)["valore"])
    testo = f"rendimento netto {rend:.2f}%, drawdown {dd:.2f}% contro {dd_rif:.2f}% del solo motore"
    return ("superato" if rend > 0 and abs(dd) <= abs(dd_rif) else "non superato"), testo


def return_drawdown(r: BacktestResult, cfg: dict[str, Any]) -> float:
    v = return_over_drawdown(r.equity, int(cfg["settings"]["metrics"]["periods_per_year"]), r.initial_capital)
    return float(v) if calcolabile(v) else float("nan")


def params_fingerprint(cfg: dict[str, Any]) -> str:
    """Impronta della composizione del conto: core e satelliti attivi con i loro parametri."""
    import json
    from tsystem.portfolio.allocation import active_sleeves
    return json.dumps({"core": active_core(cfg), "satelliti": active_sleeves(cfg),
                       "allocazione": cfg["settings"]["allocation"]}, sort_keys=True, default=str)


def write_criterion(radice=None):
    """Scrive docs/criteri_blocco_conto.md PRIMA della lettura. Non sovrascrive un criterio esistente."""
    from tsystem.config.config import RADICE
    percorso = (radice or RADICE) / FILE_CRITERIO
    if percorso.exists():
        raise FileExistsError(f"{percorso.name} esiste già: un criterio scritto non si riscrive.")
    percorso.parent.mkdir(parents=True, exist_ok=True)
    percorso.write_text("\n".join([
        "# Criterio per la finestra bloccata — conto", "",
        "## Scopo",
        "Controllo finale del conto assemblato (core + satelliti attivi), letto UNA sola volta (prompt 13.3).", "",
        "## Criterio di successo (valori ESEMPIO, decisi prima)", criterion_text(), "",
        "## Se fallisce",
        "Non si ritocca nulla: l'esito si registra e si decide con i criteri del capitolo 17.", "",
        "**Questo criterio non si cambia dopo la lettura.** Il file è fissato da un'impronta SHA-256 nel "
        "registro degli accessi.", ""]), encoding="utf-8")
    return percorso


def read_lock_once(cfg: dict[str, Any], radice=None, signal_functions=None) -> dict[str, Any]:
    """UNA lettura della finestra bloccata per il conto, con il criterio già scritto."""
    from tsystem.config.config import RADICE
    from tsystem.data.lock_ledger import complete_read, request_read
    from tsystem.data.store import load_lock
    from tsystem.learning.experiment_log import log_experiment
    from tsystem.portfolio.allocation import needed_tickers
    base = radice or RADICE
    if not (base / FILE_CRITERIO).exists():
        raise FileNotFoundError(f"Manca {FILE_CRITERIO}: il criterio si scrive PRIMA.")
    tickers = needed_tickers(cfg)
    if not tickers:
        raise ContoVuoto("Il conto è vuoto: non c'è nulla da leggere nella finestra bloccata.")
    gettone = request_read(cfg, DECISIONE, params_fingerprint(cfg), "controllo finale del conto",
                           criterion_text(), FILE_CRITERIO, radice=radice)
    dati = {t: load_lock(t, cfg, gettone, radice=radice) for t in tickers}
    rep = run_account(cfg, window="lock", data=dati, signal_functions=signal_functions, radice=radice)
    esito, motivo = evaluate_lock(rep)
    complete_read(cfg, gettone, f"{esito}: {motivo}", radice=radice)
    log_experiment(cfg, "conto:finestra_bloccata", "bloccata", "composizione del conto", esito, motivo, radice=radice)
    return {"esito": esito, "motivo": motivo, "rapporto": rep}
