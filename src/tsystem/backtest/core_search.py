"""Ricerca del core (prompt 13.1) in cinque passi.

Il core tiene il «motore» quando è in uptrend (sopra la media a trend_sma giorni, con la fascia
trend_buffer_pct) e passa al «rifugio» quando non lo è. Non serve a «battere il mercato»: serve a
ridurre le perdite profonde mantenendo gran parte dei guadagni. Si valuta CONFRONTANDOLO con il
«riferimento»: restare sempre investiti nello stesso motore, con la stessa esposizione
(allocation.core_pct / 100 del conto).

PASSO 1 coppie candidate (motore × rifugio «difensivo» nello studio degli asset) → approvazione.
PASSO 2 backtest delle coppie sulla finestra di selezione e preselezione (valori ESEMPIO):
        |drawdown core| < |drawdown riferimento| E cambi >= 2 E cambi <= 8 per anno.
        Si sceglie la coppia con il rendimento/drawdown più alto.
PASSO 3 vicini dell'interruttore: trend_sma × 0,8 e × 1,2 (arrotondati), trend_buffer_pct in
        [0, 1, 2]. «Collina» se TUTTI i vicini hanno drawdown minore del riferimento e
        rendimento/drawdown >= neighbors.min_median_ratio_pct% della base. «Picco» → non ammesso.
PASSO 4 criterio per la finestra bloccata, SCRITTO PRIMA (docs/criteri_blocco_core.md) → approvazione.
PASSO 5 UNA lettura della finestra bloccata (gettone del registro degli accessi) e applicazione
        del criterio così com'è.
Nota sulla soglia dei cambi: è tarata sui mercati reali, dove un indice attraversa la media a 200
giorni poche volte l'anno; su serie molto rumorose (anche sintetiche) i cambi sono molti di più e
tutte le coppie vengono scartate: è un esito corretto del criterio, non un errore.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from tsystem.analysis.regimes import regime_table
from tsystem.backtest.collaudo import require_validated_backtester
from tsystem.backtest.engine import BacktestResult, Component, run_backtest
from tsystem.backtest.metrics import calcolabile, max_drawdown, return_over_drawdown, total_return
from tsystem.config.config import RADICE
from tsystem.learning.experiment_log import log_experiment
from tsystem.portfolio.sizing import target_weights
from tsystem.signals.rules import core_target

# Criteri del passo 2 e del passo 3 (valori ESEMPIO, scritti prima di vedere i risultati)
MIN_CAMBI = 2
MAX_CAMBI_ANNO = 8
VICINI_SMA = (0.8, 1.2)
VICINI_FASCIA = (0.0, 1.0, 2.0)
DECISIONE = "core"
FILE_CRITERIO = "docs/criteri_blocco_core.md"


# ---------- passo 1 ----------

def candidate_pairs(cfg: dict[str, Any], studio: pd.DataFrame | None = None,
                    radice: Path | None = None) -> pd.DataFrame:
    """Coppie (motore, rifugio) dai candidati dell'universo; esclude i rifugi non «difensivo».

    Colonne: engine, safe, inclusa, motivo.
    """
    u = cfg["settings"]["universe"]
    if studio is None:
        percorso = (radice or RADICE) / "reports" / "asset_study.csv"
        if not percorso.exists():
            raise FileNotFoundError("Manca reports/asset_study.csv: esegui prima lo studio degli asset (prompt 6.1).")
        studio = pd.read_csv(percorso)
    etichette = dict(zip(studio["ticker"].astype(str).str.upper(), studio["difensivo"].astype(str)))
    righe = []
    for motore in u["engine_candidates"]:
        for rifugio in u["safe_candidates"]:
            etichetta = etichette.get(str(rifugio).upper(), "assente dallo studio")
            inclusa = etichetta == "difensivo"
            righe.append({"engine": str(motore).upper(), "safe": str(rifugio).upper(), "inclusa": inclusa,
                          "motivo": "rifugio difensivo" if inclusa else f"rifugio escluso: «{etichetta}»"})
    return pd.DataFrame(righe)


# ---------- backtest del core e del riferimento ----------

def _cfg_core(cfg: dict[str, Any], engine: str, safe: str, trend_sma: int, buffer_pct: float) -> dict[str, Any]:
    c = copy.deepcopy(cfg)
    c["strategies"] = {"core": {"engine": engine, "safe": safe, "trend_sma": int(trend_sma),
                                "trend_buffer_pct": float(buffer_pct), "state": "candidata"}, "sleeves": []}
    return c


def _periodo(indice: pd.DatetimeIndex, inizio: str | date) -> tuple[pd.Timestamp, pd.Timestamp]:
    giorni = indice[indice >= pd.Timestamp(str(inizio))]
    if len(giorni) < 2:
        raise ValueError("I dati non coprono il periodo da simulare.")
    return giorni[0], giorni[-1]


def core_backtest(engine: str, safe: str, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                  trend_sma: int, buffer_pct: float, start: str | date | None = None,
                  end: pd.Timestamp | None = None) -> dict[str, Any]:
    """Backtest del core e del riferimento «sempre investiti nel motore» alla stessa esposizione.

    Il conto parte da `start` (predefinito: selection_start); i dati prima servono al riscaldamento.
    Restituisce {"core": BacktestResult, "riferimento": BacktestResult, "cambi": int, "anni": float}.
    """
    c = _cfg_core(cfg, engine, safe, trend_sma, buffer_pct)
    e_df, s_df = data[engine], data[safe]
    ct = core_target(e_df, s_df, c)
    regimi = {engine: regime_table(e_df, cfg), safe: regime_table(s_df, cfg)}
    pesi = target_weights(ct, {}, regimi, c)["core"]
    inizio, fine = _periodo(ct.index, start or cfg["settings"]["windows"]["selection_start"])
    if end is not None:
        fine = min(fine, end)
    prezzi = {engine: e_df, safe: s_df}
    r_core = run_backtest([Component("core", pesi, None)], prezzi, cfg, start=inizio, end=fine)
    quota = float(cfg["settings"]["allocation"]["core_pct"]) / 100
    pesi_rif = pd.DataFrame({engine: quota}, index=ct.index)
    r_rif = run_backtest([Component("riferimento", pesi_rif, None)], {engine: e_df}, cfg, start=inizio, end=fine)
    obiettivi = ct.loc[(ct.index >= inizio) & (ct.index <= fine) & ct["valid"], "target"]
    cambi = int((obiettivi != obiettivi.shift()).iloc[1:].sum()) if len(obiettivi) > 1 else 0
    anni = (fine - inizio).days / 365.25
    return {"core": r_core, "riferimento": r_rif, "cambi": cambi, "anni": anni}


def _misure(r: BacktestResult, cfg: dict[str, Any]) -> dict[str, Any]:
    ppy = int(cfg["settings"]["metrics"]["periods_per_year"])
    rdd = return_over_drawdown(r.equity, ppy, r.initial_capital)
    return {"rendimento_netto_pct": float(total_return(r.equity, r.initial_capital)),
            "drawdown_max_pct": float(max_drawdown(r.equity)["valore"]),
            "rendimento_drawdown": float(rdd) if calcolabile(rdd) else float("nan"),
            "costi": float(r.total_costs)}


def evaluate_pair(engine: str, safe: str, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                  trend_sma: int, buffer_pct: float) -> dict[str, Any]:
    """Una riga di confronto core / riferimento con l'esito della preselezione del passo 2."""
    b = core_backtest(engine, safe, cfg, data, trend_sma, buffer_pct)
    core, rif = _misure(b["core"], cfg), _misure(b["riferimento"], cfg)
    per_anno = b["cambi"] / b["anni"] if b["anni"] > 0 else float("inf")
    motivi = []
    if not abs(core["drawdown_max_pct"]) < abs(rif["drawdown_max_pct"]):
        motivi.append("il drawdown del core non è minore di quello del riferimento")
    if b["cambi"] < MIN_CAMBI:
        motivi.append(f"meno di {MIN_CAMBI} cambi nella finestra")
    if per_anno > MAX_CAMBI_ANNO:
        motivi.append(f"più di {MAX_CAMBI_ANNO} cambi per anno")
    return {"engine": engine, "safe": safe, "trend_sma": int(trend_sma), "trend_buffer_pct": float(buffer_pct),
            **{f"core_{k}": v for k, v in core.items()}, **{f"rif_{k}": v for k, v in rif.items()},
            "cambi": b["cambi"], "cambi_per_anno": per_anno, "passa": not motivi,
            "motivo": "; ".join(motivi) or "preselezione superata"}


# ---------- passo 2 ----------

def search_pairs(pairs: pd.DataFrame, cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                 radice: Path | None = None, log: bool = True) -> dict[str, Any]:
    """Backtest di ogni coppia inclusa e scelta della migliore tra quelle che passano."""
    require_validated_backtester(radice)
    scheda = (cfg.get("strategies") or {}).get("core") or {}
    sma = int(scheda.get("trend_sma") or cfg["settings"]["regimes"]["trend_sma"])
    fascia = float(scheda.get("trend_buffer_pct") or 0.0)
    righe = []
    for _, p in pairs[pairs["inclusa"]].iterrows():
        riga = evaluate_pair(p["engine"], p["safe"], cfg, data, sma, fascia)
        righe.append(riga)
        if log:
            log_experiment(cfg, "core:coppia", "selezione", f"{p['engine']}/{p['safe']} sma={sma} fascia={fascia}",
                           "passa" if riga["passa"] else "scartata", riga["motivo"], radice=radice)
    tabella = pd.DataFrame(righe)
    scelta = None
    if len(tabella) and tabella["passa"].any():
        candidati = tabella[tabella["passa"]].sort_values("core_rendimento_drawdown", ascending=False)
        scelta = candidati.iloc[0].to_dict()
    return {"tabella": tabella, "scelta": scelta}


# ---------- passo 3 ----------

def core_neighbors(scelta: dict[str, Any], cfg: dict[str, Any], data: dict[str, pd.DataFrame],
                   radice: Path | None = None, log: bool = True) -> dict[str, Any]:
    """Vicini dell'interruttore della coppia scelta: «collina» o «picco»."""
    require_validated_backtester(radice)
    base_sma, base_fascia = int(scelta["trend_sma"]), float(scelta["trend_buffer_pct"])
    varianti = []
    for f in VICINI_SMA:
        v = int(round(base_sma * f))
        if v != base_sma:
            varianti.append((v, base_fascia))
    for fascia in VICINI_FASCIA:
        if fascia != base_fascia:
            varianti.append((base_sma, fascia))
    soglia = float(cfg["settings"]["neighbors"]["min_median_ratio_pct"]) / 100
    base_rdd = float(scelta["core_rendimento_drawdown"])
    righe = []
    for sma, fascia in varianti:
        r = evaluate_pair(scelta["engine"], scelta["safe"], cfg, data, sma, fascia)
        dd_ok = abs(r["core_drawdown_max_pct"]) < abs(r["rif_drawdown_max_pct"])
        rdd_ok = base_rdd > 0 and r["core_rendimento_drawdown"] >= soglia * base_rdd
        r.update(drawdown_ok=dd_ok, rapporto_ok=bool(rdd_ok), vicino_ok=bool(dd_ok and rdd_ok))
        righe.append(r)
        if log:
            log_experiment(cfg, "core:vicino", "selezione", f"{scelta['engine']}/{scelta['safe']} sma={sma} "
                           f"fascia={fascia}", "ok" if r["vicino_ok"] else "no", "", radice=radice)
    tabella = pd.DataFrame(righe)
    esito = "collina" if len(tabella) and tabella["vicino_ok"].all() and base_rdd > 0 else "picco"
    return {"tabella": tabella, "esito": esito, "base_rdd": base_rdd, "soglia_pct": soglia * 100}


# ---------- passo 4 ----------

def criterion_text(scelta: dict[str, Any]) -> str:
    """Il criterio di successo ESATTO e decidibile (valori ESEMPIO)."""
    return ("Nella finestra bloccata il drawdown massimo del core è minore, in valore assoluto, di quello del "
            "riferimento «sempre investiti nel motore» alla stessa esposizione E il rendimento netto del core è "
            "positivo. Se nella finestra bloccata il motore non cambia mai stato rispetto alla sua media (zero "
            "cambi tra motore e rifugio), l'esito è «non decidibile».")


def write_criterion(scelta: dict[str, Any], cfg: dict[str, Any], radice: Path | None = None) -> Path:
    """Scrive docs/criteri_blocco_core.md PRIMA di qualsiasi lettura della finestra bloccata."""
    percorso = (radice or RADICE) / FILE_CRITERIO
    testo = f"""# Criterio per la finestra bloccata — core

Scritto il {datetime.now():%Y-%m-%d %H:%M}, PRIMA di leggere la finestra bloccata.

## Scopo
Verificare una sola volta, su dati mai usati per scegliere, se il core scelto sulla finestra di selezione
riduce le perdite profonde rispetto al restare sempre investiti nel motore.

## Coppia e parametri (fissati)
- motore (engine): {scelta['engine']}
- rifugio (safe): {scelta['safe']}
- trend_sma: {int(scelta['trend_sma'])}
- trend_buffer_pct: {float(scelta['trend_buffer_pct'])}
- esposizione: allocation.core_pct = {cfg['settings']['allocation']['core_pct']}% del conto
- finestra bloccata: da {cfg['settings']['windows']['lock_start']} alla fine dei dati disponibili

## Criterio di successo (valori ESEMPIO)
{criterion_text(scelta)}

## Esiti
- superato → core.engine e core.safe compilati, state: attiva;
- non superato → state: fuori; la finestra bloccata per il core è «bruciata»: nessun ritocco dei parametri,
  serve una nuova ipotesi con un nuovo identificativo;
- non decidibile → state: in_osservazione (il core NON diventa «attiva»).

## Regola
Il criterio non si cambia dopo la lettura. La lettura è una sola e viene contata («colpo d'occhio»).
"""
    percorso.parent.mkdir(parents=True, exist_ok=True)
    percorso.write_text(testo, encoding="utf-8")
    return percorso


# ---------- passo 5 ----------

def evaluate_lock(core: dict[str, Any], rif: dict[str, Any], cambi: int) -> tuple[str, str]:
    """Applica il criterio così com'è. Restituisce (esito, motivo)."""
    if cambi == 0:
        return "non decidibile", "il motore non ha mai cambiato stato rispetto alla sua media"
    motivi = []
    if not abs(core["drawdown_max_pct"]) < abs(rif["drawdown_max_pct"]):
        motivi.append("drawdown del core non minore del riferimento")
    if not core["rendimento_netto_pct"] > 0:
        motivi.append("rendimento netto del core non positivo")
    return ("superato", "criterio soddisfatto") if not motivi else ("non superato", "; ".join(motivi))


def params_fingerprint(scelta: dict[str, Any]) -> str:
    return f"{scelta['engine']}/{scelta['safe']}/sma={int(scelta['trend_sma'])}/fascia={float(scelta['trend_buffer_pct'])}"


def read_lock_once(scelta: dict[str, Any], cfg: dict[str, Any], radice: Path | None = None) -> dict[str, Any]:
    """UNA lettura della finestra bloccata per la decisione «core», con il criterio già scritto.

    Ordine: request_read (gettone) → load_lock per motore e rifugio → backtest dal primo giorno della
    finestra bloccata → complete_read con l'esito.
    """
    from tsystem.data.lock_ledger import complete_read, request_read
    from tsystem.data.store import load_lock
    require_validated_backtester(radice)
    base = radice or RADICE
    file_criterio = base / FILE_CRITERIO
    if not file_criterio.exists():
        raise FileNotFoundError("Manca docs/criteri_blocco_core.md: il criterio si scrive PRIMA (passo 4).")
    gettone = request_read(cfg, DECISIONE, params_fingerprint(scelta), "prova finale del core",
                           criterion_text(scelta), FILE_CRITERIO, radice=radice)
    dati = {t: load_lock(t, cfg, gettone, radice=radice) for t in (scelta["engine"], scelta["safe"])}
    b = core_backtest(scelta["engine"], scelta["safe"], cfg, dati, int(scelta["trend_sma"]),
                      float(scelta["trend_buffer_pct"]), start=cfg["settings"]["windows"]["lock_start"])
    core, rif = _misure(b["core"], cfg), _misure(b["riferimento"], cfg)
    esito, motivo = evaluate_lock(core, rif, b["cambi"])
    complete_read(cfg, gettone, f"{esito}: {motivo}", radice=radice)
    log_experiment(cfg, "core:finestra_bloccata", "bloccata", params_fingerprint(scelta), esito, motivo, radice=radice)
    return {"esito": esito, "motivo": motivo, "core": core, "riferimento": rif, "cambi": b["cambi"]}


STATO_PER_ESITO = {"superato": "attiva", "non superato": "fuori", "non decidibile": "in_osservazione"}


def apply_outcome(esito: str, scelta: dict[str, Any], radice: Path | None = None) -> str:
    """Scrive l'esito nel SOLO blocco core di config/strategies.yaml, conservando i commenti.

    superato → engine/safe compilati e state: attiva; non superato → state: fuori (parametri non
    ritoccati); non decidibile → state: in_osservazione. Restituisce lo stato scritto.
    """
    if esito not in STATO_PER_ESITO:
        raise ValueError(f"Esito sconosciuto: «{esito}».")
    percorso = (radice or RADICE) / "config" / "strategies.yaml"
    righe = percorso.read_text(encoding="utf-8").splitlines(keepends=True)
    inizio = next((i for i, r in enumerate(righe) if r.startswith("core:")), None)
    if inizio is None:
        raise ValueError("Blocco «core:» non trovato in config/strategies.yaml.")
    fine = next((i for i in range(inizio + 1, len(righe)) if righe[i][:1] not in (" ", "\n", "#")), len(righe))
    nuovi = {"state": STATO_PER_ESITO[esito]}
    if esito in ("superato", "non decidibile"):
        nuovi.update(engine=scelta["engine"], safe=scelta["safe"], trend_sma=int(scelta["trend_sma"]),
                     trend_buffer_pct=float(scelta["trend_buffer_pct"]))
    for i in range(inizio + 1, fine):
        m = re.match(r"^(\s+)(\w+):(\s*)([^#\n]*?)(\s*#.*)?(\n?)$", righe[i])
        if m and m.group(2) in nuovi:
            valore = nuovi.pop(m.group(2))
            commento = m.group(5) or ""
            righe[i] = f"{m.group(1)}{m.group(2)}: {valore}{'  ' + commento.strip() if commento else ''}{m.group(6)}"
    for chiave, valore in nuovi.items():
        righe.insert(fine, f"  {chiave}: {valore}\n")
    percorso.write_text("".join(righe), encoding="utf-8")
    return STATO_PER_ESITO[esito]


def save_state(passo: str, contenuto: dict[str, Any], radice: Path | None = None) -> Path:
    """Salva l'esito di un passo in reports/core_search_<passo>.json (serve al passo successivo)."""
    cartella = (radice or RADICE) / "reports"
    cartella.mkdir(parents=True, exist_ok=True)
    percorso = cartella / f"core_search_{passo}.json"
    percorso.write_text(json.dumps(contenuto, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return percorso


def load_state(passo: str, radice: Path | None = None) -> dict[str, Any]:
    percorso = (radice or RADICE) / "reports" / f"core_search_{passo}.json"
    if not percorso.exists():
        raise FileNotFoundError(f"Manca reports/core_search_{passo}.json: esegui prima il passo {passo[-1]}.")
    return json.loads(percorso.read_text(encoding="utf-8"))


__all__ = ["candidate_pairs", "core_backtest", "evaluate_pair", "search_pairs", "core_neighbors",
           "write_criterion", "criterion_text", "evaluate_lock", "read_lock_once", "apply_outcome"]
