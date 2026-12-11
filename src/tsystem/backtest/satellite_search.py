"""Ricerca dei satelliti (prompt 13.2) in quattro passi.

I satelliti sono strategie brevi e sostituibili che affiancano il core. Non basta che ciascuno
«funzioni»: deve MIGLIORARE IL CONTO e non essere un doppione degli altri. I posti sono limitati
(allocation.max_sleeves): chi supera l'imbuto ma non trova posto va in PANCHINA, con il motivo.

Schede di lavoro. L'imbuto e il registro lavorano per STRATEGIA; qui si valutano COPPIE
(strategia, ticker). Ogni coppia ha una scheda di lavoro con identificativo «<id>@<TICKER>»,
usata solo in questo prompt e nei rapporti: il registro non riceve voci nuove.

PASSO A imbuto G1–G5 per ogni scheda (finestra di selezione).
PASSO B selezione sequenziale sul conto (finestra di selezione). A ogni giro si prova ad aggiungere
        ogni scheda «ammessa all'imbuto» non ancora scelta e si misura il rendimento/drawdown del
        CONTO. Si sceglie quella che lo migliora di più, se il miglioramento relativo è almeno
        selection.min_improvement_pct; un solo satellite per ticker; correlazione dei profitti
        giornalieri con i satelliti già scelti non oltre selection.max_sleeve_corr. Ci si ferma a
        allocation.max_sleeves o quando nessuno soddisfa le regole. Gli altri vanno in panchina.
        Se il core non è ammesso (13.1), si parte da un CONTO VUOTO (sola liquidità): il rapporto di
        base non esiste, il primo satellite «migliora per definizione» e si decide guardando le
        metriche assolute (il rendimento/drawdown del conto con quel solo satellite).
PASSO C un criterio per la finestra bloccata per ogni satellite scelto, SCRITTO PRIMA
        (docs/criteri_blocco_<ID>.md) → approvazione.
PASSO D UNA lettura della finestra bloccata per ogni satellite scelto (cancello G6). La panchina
        non legge nulla ora: la leggerà solo se un giorno verrà promossa (prompt 17.2).
"""
from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from tsystem.analysis.regimes import regime_table
from tsystem.backtest.collaudo import require_validated_backtester
from tsystem.backtest.engine import BacktestResult, Component, run_backtest
from tsystem.backtest.metrics import (calcolabile, max_drawdown, profit_factor, return_over_drawdown,
                                      total_return)
from tsystem.config.config import RADICE
from tsystem.data.store import in_selection_mask
from tsystem.learning.experiment_log import log_experiment
from tsystem.portfolio.sizing import target_weights

FunzioniSegnale = dict[str, Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]]

PREFISSO_DECISIONE = "satellite:"   # identificativo nel registro degli accessi: «satellite:<id>@<TICKER>»

MOTIVI_PANCHINA = {
    "ticker": "un solo satellite per ticker",
    "correlazione": "correlazione con un satellite già scelto",
    "miglioramento": "nessun miglioramento sufficiente",
    "posti": "posti esauriti",
}


# ---------------------------------------------------------------- schede di lavoro

def work_cards(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Una scheda «<id>@<TICKER>» per ogni coppia (satellite, ticker) del registro con ticker compilati.

    Le strategie con stato «fuori» non si considerano più.
    """
    from tsystem.strategies.registry import load_strategies
    _, satelliti = load_strategies(cfg)
    schede = []
    for s in satelliti:
        info = s.info
        if info.get("state") == "fuori":
            continue
        for t in info.get("tickers") or []:
            scheda = copy.deepcopy(info)
            scheda.update(id=f"{info['id']}@{t}", strategia=info["id"], ticker=t, tickers=[t])
            schede.append(scheda)
    return schede


def _funzioni(signal_functions: FunzioniSegnale | None) -> FunzioniSegnale:
    if signal_functions is not None:
        return signal_functions
    from tsystem.strategies.sleeves import FUNZIONI_SEGNALE
    return FUNZIONI_SEGNALE


def sleeve_component(card: dict[str, Any], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                     signal_functions: FunzioniSegnale | None = None) -> Component:
    """Il componente del motore per una scheda: STESSO percorso del sistema (regole, regimi, sizing)."""
    funzioni = _funzioni(signal_functions)
    t = card["tickers"][0]
    if t not in data:
        raise KeyError(f"Mancano i prezzi di {t} per la scheda {card['id']}.")
    segnali = {card["id"]: {t: funzioni[card["type"]](data[t], card["params"])}}
    cfg_calc = copy.deepcopy(cfg)
    cfg_calc["strategies"] = {"core": None, "sleeves": [card]}
    pesi = target_weights(None, segnali, {t: regime_table(data[t], cfg)}, cfg_calc)
    return Component(card["id"], pesi["sleeves"][card["id"]], card.get("stop_pct"))


def core_component(cfg: dict[str, Any], data: dict[str, pd.DataFrame]) -> Component | None:
    """Il core del registro come componente, se è «attiva» o «in_osservazione» con motore e rifugio.

    Altrimenti None: la selezione parte dal conto vuoto (13.1 senza core ammesso).
    """
    from tsystem.signals.rules import core_target
    core = (cfg.get("strategies") or {}).get("core") or {}
    if core.get("state") not in ("attiva", "in_osservazione") or not core.get("engine") or not core.get("safe"):
        return None
    e, s = str(core["engine"]).upper(), str(core["safe"]).upper()
    ct = core_target(data[e], data[s], cfg)
    regimi = {e: regime_table(data[e], cfg), s: regime_table(data[s], cfg)}
    return Component("core", target_weights(ct, {}, regimi, cfg)["core"], None)


def _finestra(data: dict[str, pd.DataFrame], cfg: dict[str, Any]) -> tuple[pd.Timestamp, pd.Timestamp]:
    riferimento = next(iter(data.values()))
    maschera = in_selection_mask(riferimento, cfg)
    if not maschera.any():
        raise ValueError("I dati non coprono la finestra di selezione.")
    return riferimento.index[maschera][0], riferimento.index[maschera][-1]


def account_backtest(components: list[Component], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                     start: pd.Timestamp | None = None, end: pd.Timestamp | None = None) -> BacktestResult:
    """Backtest del conto con più componenti (liquidità condivisa) sulla finestra di selezione."""
    tickers = sorted({t for c in components for t in c.weights.columns})
    inizio, fine = _finestra({t: data[t] for t in tickers}, cfg)
    return run_backtest(components, {t: data[t] for t in tickers}, cfg,
                        start=start if start is not None else inizio, end=end if end is not None else fine)


def _rdd(r: BacktestResult, cfg: dict[str, Any]) -> float:
    v = return_over_drawdown(r.equity, int(cfg["settings"]["metrics"]["periods_per_year"]), r.initial_capital)
    return float(v) if calcolabile(v) else math.nan


def _misure(r: BacktestResult, cfg: dict[str, Any]) -> dict[str, Any]:
    return {"rendimento_netto_pct": float(total_return(r.equity, r.initial_capital)),
            "drawdown_max_pct": float(max_drawdown(r.equity)["valore"]),
            "rendimento_drawdown": _rdd(r, cfg), "trade": int(len(r.trades))}


# ---------------------------------------------------------------- passo A

def funnel_table(cards: list[dict[str, Any]], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                 signal_functions: FunzioniSegnale | None = None, radice: Path | None = None,
                 log: bool = True) -> pd.DataFrame:
    """PASSO A: imbuto fino a G5 per ogni scheda. Non legge la finestra bloccata."""
    from tsystem.backtest.funnel import run_funnel
    require_validated_backtester(radice)
    righe = []
    for card in cards:
        r = run_funnel(card["id"], cfg, up_to="G5", strategy=card, data={card["ticker"]: data[card["ticker"]]},
                       signal_functions=signal_functions, radice=radice, log=log)
        righe.append({"scheda": card["id"], "strategia": card["strategia"], "ticker": card["ticker"],
                      "esito": r.esito, "uscita": r.uscita or "", "motivo": r.motivo, "tentativi": r.tentativi})
    return pd.DataFrame(righe, columns=["scheda", "strategia", "ticker", "esito", "uscita", "motivo", "tentativi"])


# ---------------------------------------------------------------- passo B

def _correlazione_massima(pnl: pd.DataFrame, candidato: str, scelti: list[str]) -> float:
    """Correlazione più alta tra i profitti giornalieri del candidato e quelli dei già scelti."""
    valori = []
    for s in scelti:
        a, b = pnl[candidato], pnl[s]
        if a.std() == 0 or b.std() == 0:
            continue  # un componente senza variazioni non ha correlazione definita
        valori.append(float(a.corr(b)))
    return max(valori) if valori else math.nan


def sequential_selection(cards: list[dict[str, Any]], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                         core: Component | None = None, signal_functions: FunzioniSegnale | None = None,
                         radice: Path | None = None, log: bool = True) -> dict[str, Any]:
    """PASSO B: selezione sequenziale. `cards` = schede «ammesse all'imbuto».

    Restituisce {"scelti", "panchina" (scheda → motivo), "passi" (tabella di ogni prova),
    "conto_vuoto", "base_rdd", "note"}.
    """
    require_validated_backtester(radice)
    sel = cfg["settings"]["selection"]
    massimo = int(cfg["settings"]["allocation"]["max_sleeves"])
    soglia = float(sel["min_improvement_pct"])
    corr_max = float(sel["max_sleeve_corr"])
    componenti = {c["id"]: sleeve_component(c, cfg, data, signal_functions) for c in cards}
    per_id = {c["id"]: c for c in cards}
    conto_vuoto = core is None
    note = ["Conto di partenza: VUOTO (sola liquidità): il core non è ammesso. Il primo satellite migliora "
            "per definizione: si sceglie guardando il rendimento/drawdown del conto con quel solo satellite."
            ] if conto_vuoto else ["Conto di partenza: il solo core."]
    base = [core] if core is not None else []
    base_rdd = _rdd(account_backtest(base, cfg, data), cfg) if base else math.nan
    scelti: list[str] = []
    ultimo_motivo: dict[str, str] = {}
    passi = []
    giro = 0
    while len(scelti) < massimo:
        giro += 1
        ticker_presi = {per_id[s]["ticker"] for s in scelti}
        migliori = []
        for cid in per_id:
            if cid in scelti:
                continue
            if per_id[cid]["ticker"] in ticker_presi:
                ultimo_motivo[cid] = MOTIVI_PANCHINA["ticker"]
                passi.append({"giro": giro, "scheda": cid, "rendimento_drawdown_conto": math.nan,
                              "miglioramento_pct": math.nan, "correlazione_max": math.nan, "esito": ultimo_motivo[cid]})
                continue
            r = account_backtest(base + [componenti[s] for s in scelti] + [componenti[cid]], cfg, data)
            rdd = _rdd(r, cfg)
            corr = _correlazione_massima(r.pnl_by_component, cid, scelti)
            if conto_vuoto and not scelti:
                migl = math.inf if (not math.isnan(rdd) and rdd > 0) else math.nan
            elif math.isnan(base_rdd) or base_rdd <= 0 or math.isnan(rdd):
                migl = math.nan
            else:
                migl = (rdd - base_rdd) / abs(base_rdd) * 100
            if not math.isnan(corr) and corr > corr_max:
                esito = MOTIVI_PANCHINA["correlazione"]
            elif math.isnan(migl) or migl < soglia:
                esito = MOTIVI_PANCHINA["miglioramento"]
            else:
                esito = "idoneo"
                migliori.append((rdd, cid))
            ultimo_motivo[cid] = esito
            passi.append({"giro": giro, "scheda": cid, "rendimento_drawdown_conto": rdd, "miglioramento_pct": migl,
                          "correlazione_max": corr, "esito": esito})
            if log:
                log_experiment(cfg, f"{cid}:selezione", "selezione", f"giro {giro}; base {base_rdd:.4g}",
                               esito, f"rendimento/drawdown del conto {rdd:.4g}", radice=radice)
        if not migliori:
            break
        rdd_scelto, cid_scelto = max(migliori)
        scelti.append(cid_scelto)
        for p in passi:
            if p["giro"] == giro and p["scheda"] == cid_scelto:
                p["esito"] = "scelto"
        base_rdd = rdd_scelto
    panchina = {cid: (MOTIVI_PANCHINA["posti"] if ultimo_motivo.get(cid, "idoneo") == "idoneo"
                      else ultimo_motivo[cid]) for cid in per_id if cid not in scelti}
    if len(scelti) == massimo:
        note.append(f"Selezione fermata: raggiunto allocation.max_sleeves = {massimo}.")
    return {"scelti": scelti, "panchina": panchina, "passi": pd.DataFrame(passi), "conto_vuoto": conto_vuoto,
            "base_rdd": base_rdd, "note": note}


# ---------------------------------------------------------------- passo C

def criterion_file(card_id: str) -> str:
    """docs/criteri_blocco_<ID>.md, con «@» sostituito da «-» per avere un nome di file semplice."""
    return f"docs/criteri_blocco_{card_id.replace('@', '-')}.md"


def criterion_text(card: dict[str, Any], cfg: dict[str, Any]) -> str:
    n = int(cfg["settings"]["selection"]["min_trades_lock"])
    return (f"Nella finestra bloccata il satellite {card['id']} ha rendimento netto positivo E profit factor "
            f"maggiore di 1 (un profit factor senza perdite con rendimento positivo vale maggiore di 1). "
            f"L'esito è valutabile solo con almeno {n} trade; con meno trade è «non decidibile» e il satellite "
            f"resta in panchina.")


def params_fingerprint(card: dict[str, Any]) -> str:
    return json.dumps({"id": card["id"], "type": card["type"], "params": card.get("params") or {},
                       "stop_pct": card.get("stop_pct")}, sort_keys=True)


def write_criterion(card: dict[str, Any], cfg: dict[str, Any], radice: Path | None = None) -> Path:
    """Scrive il criterio PRIMA della lettura. Non sovrascrive un criterio già scritto."""
    percorso = (radice or RADICE) / criterion_file(card["id"])
    if percorso.exists():
        raise FileExistsError(f"{percorso.name} esiste già: un criterio scritto non si riscrive.")
    percorso.parent.mkdir(parents=True, exist_ok=True)
    testo = "\n".join([
        f"# Criterio per la finestra bloccata — satellite {card['id']}", "",
        "## Scopo",
        "Prova finale del satellite scelto dalla selezione sequenziale (prompt 13.2, cancello G6), "
        "letta UNA sola volta.", "",
        "## Satellite e parametri",
        f"- strategia: {card['strategia']} ({card['type']}), ticker: {card['ticker']}",
        f"- parametri: {json.dumps(card.get('params') or {}, ensure_ascii=False)}; stop: {card.get('stop_pct')}%", "",
        "## Criterio di successo (valori ESEMPIO, decisi prima)", criterion_text(card, cfg), "",
        "## Esiti",
        "- superato → state: attiva, enabled: true, bench: false;",
        "- non superato → state: fuori; la finestra per questo satellite è «bruciata»: nessun ritocco dei "
        "parametri, serve una nuova ipotesi con un nuovo identificativo;",
        "- non decidibile → bench: true, enabled: false.", "",
        "**Questo criterio non si cambia dopo la lettura.** Il file è fissato da un'impronta SHA-256 nel "
        "registro degli accessi.", ""])
    percorso.write_text(testo, encoding="utf-8")
    return percorso


# ---------------------------------------------------------------- passo D

def evaluate_lock(result: BacktestResult, cfg: dict[str, Any]) -> tuple[str, str]:
    """Applica il criterio così com'è: superato / non superato / non decidibile."""
    n_min = int(cfg["settings"]["selection"]["min_trades_lock"])
    n = len(result.trades)
    if n < n_min:
        return "non decidibile", f"{n} trade nella finestra bloccata, servono almeno {n_min}"
    rend = float(total_return(result.equity, result.initial_capital))
    pf = profit_factor(result.trades)
    pf_ok = (float(pf) > 1) if calcolabile(pf) else rend > 0
    pf_txt = f"{float(pf):.3f}" if calcolabile(pf) else "non calcolabile (nessuna perdita)"
    if rend > 0 and pf_ok:
        return "superato", f"rendimento netto {rend:.2f}%, profit factor {pf_txt}, {n} trade"
    return "non superato", f"rendimento netto {rend:.2f}%, profit factor {pf_txt}, {n} trade"


def read_lock_once(card: dict[str, Any], cfg: dict[str, Any], radice: Path | None = None,
                   signal_functions: FunzioniSegnale | None = None) -> dict[str, Any]:
    """UNA lettura della finestra bloccata per un satellite scelto, con il criterio già scritto."""
    from tsystem.backtest.validation import strategy_backtest
    from tsystem.data.lock_ledger import complete_read, request_read
    from tsystem.data.store import in_lock_mask, load_lock
    require_validated_backtester(radice)
    base = radice or RADICE
    file_crit = criterion_file(card["id"])
    if not (base / file_crit).exists():
        raise FileNotFoundError(f"Manca {file_crit}: il criterio si scrive PRIMA (passo C).")
    gettone = request_read(cfg, PREFISSO_DECISIONE + card["id"], params_fingerprint(card),
                           f"prova finale del satellite {card['id']}", criterion_text(card, cfg), file_crit,
                           radice=radice)
    dati = {card["ticker"]: load_lock(card["ticker"], cfg, gettone, radice=radice)}
    df = dati[card["ticker"]]
    maschera = in_lock_mask(df, cfg)
    if not maschera.any():
        complete_read(cfg, gettone, "non decidibile: nessun dato nella finestra bloccata", radice=radice)
        return {"esito": "non decidibile", "motivo": "nessun dato nella finestra bloccata", "misure": {}}
    r = strategy_backtest(card, cfg, dati, signal_functions=signal_functions,
                          start=df.index[maschera][0], end=df.index[maschera][-1])
    esito, motivo = evaluate_lock(r, cfg)
    complete_read(cfg, gettone, f"{esito}: {motivo}", radice=radice)
    log_experiment(cfg, f"{card['id']}:finestra_bloccata", "bloccata", params_fingerprint(card), esito, motivo,
                   radice=radice)
    return {"esito": esito, "motivo": motivo, "misure": _misure(r, cfg)}


CAMPI_PER_ESITO = {"superato": {"state": "attiva", "enabled": "true", "bench": "false"},
                   "non superato": {"state": "fuori", "enabled": "false", "bench": "false"},
                   "non decidibile": {"enabled": "false", "bench": "true"}}


def set_sleeve_fields(strategy_id: str, campi: dict[str, str], radice: Path | None = None) -> None:
    """Scrive alcuni campi (state, enabled, bench) di UN satellite in config/strategies.yaml.

    Tocca solo il blocco «- id: <strategy_id>» e conserva i commenti. Il registro viene
    rivalidato subito dopo: se la modifica lo rendesse non valido, il file torna com'era.
    """
    ammessi = {"state", "enabled", "bench"}
    if not set(campi) <= ammessi:
        raise ValueError(f"Si possono scrivere solo {', '.join(sorted(ammessi))}.")
    percorso = (radice or RADICE) / "config" / "strategies.yaml"
    originale = percorso.read_text(encoding="utf-8")
    righe = originale.splitlines(keepends=True)
    inizio = next((i for i, r in enumerate(righe) if re.match(rf"^\s*-\s+id:\s*{re.escape(strategy_id)}\s*(#.*)?$",
                                                             r.rstrip("\n"))), None)
    if inizio is None:
        raise ValueError(f"Satellite «{strategy_id}» non trovato in config/strategies.yaml.")
    rientro = len(righe[inizio]) - len(righe[inizio].lstrip(" -"))
    fine = next((i for i in range(inizio + 1, len(righe))
                 if righe[i].strip() and (re.match(r"^\s*-\s", righe[i]) or not righe[i].startswith(" "))), len(righe))
    while fine > inizio + 1 and not righe[fine - 1].strip():
        fine -= 1
    nuovi = dict(campi)
    for i in range(inizio + 1, fine):
        m = re.match(r"^(\s+)(\w+):(\s*)([^#\n]*?)(\s*#.*)?(\n?)$", righe[i])
        if m and m.group(2) in nuovi:
            commento = (m.group(5) or "").strip()
            righe[i] = f"{m.group(1)}{m.group(2)}: {nuovi.pop(m.group(2))}{'  ' + commento if commento else ''}{m.group(6)}"
    for chiave, valore in nuovi.items():
        righe.insert(fine, f"{' ' * rientro}{chiave}: {valore}\n")
    percorso.write_text("".join(righe), encoding="utf-8")
    try:
        from tsystem.config.config import load_config
        from tsystem.strategies.registry import load_strategies
        load_strategies(load_config(radice or RADICE))
    except Exception:
        percorso.write_text(originale, encoding="utf-8")
        raise


def apply_outcome(card: dict[str, Any], esito: str, radice: Path | None = None) -> dict[str, str]:
    """Scrive l'esito della finestra bloccata nel satellite della scheda.

    Se la strategia ha più di un ticker, l'esito di UNA scheda non decide la strategia intera: il
    prompt non lo prevede, quindi si rifiuta con un errore chiaro e si decide a mano.
    """
    if esito not in CAMPI_PER_ESITO:
        raise ValueError(f"Esito sconosciuto: «{esito}».")
    from tsystem.config.config import load_config
    from tsystem.strategies.registry import load_strategies
    _, satelliti = load_strategies(load_config(radice or RADICE))
    info = next((s.info for s in satelliti if s.info["id"] == card["strategia"]), None)
    if info is None:
        raise ValueError(f"Satellite «{card['strategia']}» non trovato nel registro.")
    if len(info.get("tickers") or []) > 1:
        raise ValueError(f"«{card['strategia']}» ha più ticker: l'esito di {card['id']} non decide la strategia "
                         "intera. Decidi a mano (per esempio separando la strategia per ticker).")
    campi = CAMPI_PER_ESITO[esito]
    set_sleeve_fields(card["strategia"], campi, radice)
    return campi


# ---------------------------------------------------------------- cancello G6 e stato dei passi

def lock_outcome(cfg: dict[str, Any], card_id: str, radice: Path | None = None) -> str | None:
    """Esito (testo) di una lettura GIÀ registrata per la scheda, oppure None. Non legge mai i dati."""
    from tsystem.data.lock_ledger import lock_summary
    lette = [d for d in lock_summary(cfg, radice)["decisioni_lette"]
             if d["decision_id"] == PREFISSO_DECISIONE + card_id]
    return lette[-1]["esito"] if lette else None


def save_state(passo: str, contenuto: dict[str, Any], radice: Path | None = None) -> Path:
    cartella = (radice or RADICE) / "reports"
    cartella.mkdir(parents=True, exist_ok=True)
    percorso = cartella / f"satellite_search_passo{passo}.json"
    percorso.write_text(json.dumps(contenuto, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return percorso


def load_state(passo: str, radice: Path | None = None) -> dict[str, Any]:
    percorso = (radice or RADICE) / "reports" / f"satellite_search_passo{passo}.json"
    if not percorso.exists():
        raise FileNotFoundError(f"Manca il risultato del passo {passo}: eseguilo prima.")
    return json.loads(percorso.read_text(encoding="utf-8"))
