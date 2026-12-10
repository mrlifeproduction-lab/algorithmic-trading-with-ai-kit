"""Collaudo del backtester su prezzi sintetici (prompt 11.3).

Gli intervalli di riuscita sono in docs/collaudo_backtester.md, scritti PRIMA di eseguire i test.
Unico punto di verità dei parametri: la costante PARAMETRI qui sotto, citata nel documento.
Se un test fallisce si corregge il backtester, MAI l'intervallo.

«Collaudato» significa che il motore calcola ciò che dichiara, NON che le strategie funzionano.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from tsystem.backtest.engine import Component, run_backtest
from tsystem.backtest.metrics import NonCalcolabile, profit_factor
from tsystem.backtest.synthetic import hold_weights, planted_edge, random_walk, spaced_events

RADICE = Path(__file__).resolve().parents[3]

PARAMETRI: dict[str, Any] = {
    "n_days": 4000, "daily_vol": 0.01, "hold_days": 5, "extra_daily_return": 0.004, "n_events": 200,
    "peso": 0.9, "cost_per_side_pct": 0.05, "capitale": 100_000.0,
    "seme_a": 11, "semi_b": list(range(1000, 1030)), "seme_c": 7,
    "max_quota_pf_alto_b": 0.10, "soglia_pf_b": 1.5, "z_minimo_c": 10.0,
}

# Intervalli derivati nel documento (stessi numeri, calcolati qui dalle stesse formule)
_c = PARAMETRI["cost_per_side_pct"] / 100
_lordo_a = (1 + PARAMETRI["extra_daily_return"]) ** PARAMETRI["hold_days"] - 1
_se = PARAMETRI["daily_vol"] * math.sqrt(PARAMETRI["hold_days"]) / math.sqrt(PARAMETRI["n_events"])
ATTESO_A = 100 * (_lordo_a - _c * (2 + _lordo_a))
INTERVALLO_A = (ATTESO_A - 300 * _se, ATTESO_A + 300 * _se)
ATTESO_B = -100 * 2 * _c
_se_b = _se / math.sqrt(len(PARAMETRI["semi_b"]))
INTERVALLO_B = (ATTESO_B - 300 * _se_b, ATTESO_B + 300 * _se_b)

FILE_SOTTO_IMPRONTA = ["src/tsystem/backtest/engine.py", "src/tsystem/backtest/costs.py",
                       "src/tsystem/backtest/metrics.py", "src/tsystem/signals/rules.py"]
MSG_NON_COLLAUDATO = ("Il backtester non è stato collaudato o è cambiato dopo il collaudo: esegui il prompt 11.3 "
                      "(python scripts/run_collaudo.py).")


class BacktesterNonCollaudato(RuntimeError):
    """Il collaudo manca, è fallito o i file del motore sono cambiati."""


def _cfg_collaudo(cfg: dict[str, Any]) -> dict[str, Any]:
    c = copy.deepcopy(cfg)
    c["settings"]["costs"]["cost_per_side_pct"] = PARAMETRI["cost_per_side_pct"]
    c["settings"]["backtest"]["whole_shares"] = False
    c["settings"]["account"]["starting_capital"] = PARAMETRI["capitale"]
    return c


def _eventi(seme: int) -> np.ndarray:
    p = PARAMETRI
    return spaced_events(p["n_days"], p["n_events"], p["hold_days"] + 2, seme, first=1,
                         last_margin=p["hold_days"] + 2)


def _serie_a() -> tuple[pd.DataFrame, np.ndarray, pd.DataFrame]:
    p = PARAMETRI
    eventi = _eventi(p["seme_a"])
    prezzi, segnali = planted_edge(p["n_days"], p["daily_vol"], eventi, p["hold_days"],
                                   p["extra_daily_return"], p["seme_a"])
    pesi = hold_weights(segnali, p["hold_days"], p["peso"]).to_frame("SINT")
    return prezzi, eventi, pesi


def test_a(cfg: dict[str, Any]) -> dict[str, Any]:
    """Vantaggio piantato: la media di rend_netto_pct deve cadere nell'intervallo A."""
    c = _cfg_collaudo(cfg)
    prezzi, _, pesi = _serie_a()
    r = run_backtest([Component("a", pesi)], {"SINT": prezzi}, c)
    media = float(r.trades["rend_netto_pct"].mean())
    motivi_ok = bool((r.trades["motivo_uscita"] == "segnale").all())
    ok = INTERVALLO_A[0] <= media <= INTERVALLO_A[1] and len(r.trades) == PARAMETRI["n_events"] and motivi_ok
    return {"test": "A", "nome": "vantaggio piantato", "superato": ok, "valore": media,
            "atteso": ATTESO_A, "intervallo": list(INTERVALLO_A), "n_trade": len(r.trades),
            "tutti_chiusi_per_segnale": motivi_ok}


def test_b(cfg: dict[str, Any]) -> dict[str, Any]:
    """Rumore puro su 30 semi: media delle medie nell'intervallo B, pochi profit factor alti."""
    c = _cfg_collaudo(cfg)
    p = PARAMETRI
    medie, pf_alti = [], 0
    for seme in p["semi_b"]:
        prezzi = random_walk(p["n_days"], p["daily_vol"], seme)
        segnali = pd.Series(0, index=prezzi.index)
        segnali.iloc[_eventi(seme + 5000)] = 1
        pesi = hold_weights(segnali, p["hold_days"], p["peso"]).to_frame("SINT")
        r = run_backtest([Component("b", pesi)], {"SINT": prezzi}, c)
        medie.append(float(r.trades["rend_netto_pct"].mean()))
        pf = profit_factor(r.trades)
        if not isinstance(pf, NonCalcolabile) and pf > p["soglia_pf_b"]:
            pf_alti += 1
    media = float(np.mean(medie))
    quota = pf_alti / len(p["semi_b"])
    ok = INTERVALLO_B[0] <= media <= INTERVALLO_B[1] and quota <= p["max_quota_pf_alto_b"]
    return {"test": "B", "nome": "rumore puro (30 semi)", "superato": ok, "valore": media, "atteso": ATTESO_B,
            "intervallo": list(INTERVALLO_B), "semi_con_pf_alto": pf_alti,
            "limite_semi_pf_alto": int(p["max_quota_pf_alto_b"] * len(p["semi_b"]))}


def _segnale_truffaldino(df: pd.DataFrame) -> pd.Series:
    """Peso 0,9 alla chiusura di t se la chiusura di t+1 sarà maggiore: USA IL FUTURO (di proposito)."""
    sale = (df["close"].shift(-1) > df["close"]).astype(float)
    return sale * PARAMETRI["peso"]


def _guardia() -> Callable[..., None]:
    percorso = RADICE / "tests" / "helpers.py"
    spec = importlib.util.spec_from_file_location("helpers_collaudo", percorso)
    modulo = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(modulo)
    return modulo.assert_no_lookahead


def test_c(cfg: dict[str, Any]) -> dict[str, Any]:
    """Segnale truffaldino: risultato troppo bello (z >= soglia) E rifiutato dalla guardia anti look-ahead."""
    c = _cfg_collaudo(cfg)
    p = PARAMETRI
    prezzi = random_walk(p["n_days"], p["daily_vol"], p["seme_c"])
    pesi = _segnale_truffaldino(prezzi).to_frame("SINT")
    r = run_backtest([Component("c", pesi)], {"SINT": prezzi}, c)
    t = r.trades
    posizione = {d: i for i, d in enumerate(prezzi.index)}
    durata = np.array([posizione[u] - posizione[e] for e, u in zip(t["data_entrata"], t["data_uscita"])])
    durata = np.maximum(durata, 1)
    media = float(t["rend_netto_pct"].mean())
    z = media / (100 * p["daily_vol"] * math.sqrt(durata.mean()) / math.sqrt(len(t)))
    try:
        date = prezzi.index[np.linspace(300, p["n_days"] - 10, 40).astype(int)]
        _guardia()(_segnale_truffaldino, prezzi, date)
        rifiutato = False
    except AssertionError:
        rifiutato = True
    ok = z >= p["z_minimo_c"] and rifiutato
    return {"test": "C", "nome": "segnale truffaldino", "superato": ok, "valore_z": z, "soglia_z": p["z_minimo_c"],
            "media_netta_pct": media, "n_trade": len(t), "guardia_lo_rifiuta": rifiutato}


def test_d(cfg: dict[str, Any]) -> dict[str, Any]:
    """Identità contabile, scala dei prezzi, costi raddoppiati, nessun segnale."""
    c = _cfg_collaudo(cfg)
    prezzi, eventi, pesi = _serie_a()
    base = run_backtest([Component("a", pesi)], {"SINT": prezzi}, c)
    identita = bool(abs(base.equity.iloc[-1] - (base.initial_capital + base.trades["profitto_netto"].sum())) < 1e-6)

    scalati = prezzi.copy()
    scalati[["open", "high", "low", "close"]] *= 10
    r10 = run_backtest([Component("a", pesi)], {"SINT": scalati}, c)
    scala = (np.allclose(r10.equity / r10.initial_capital, base.equity / base.initial_capital, rtol=1e-9, atol=0)
             and np.allclose(r10.trades["rend_netto_pct"], base.trades["rend_netto_pct"], rtol=1e-9, atol=1e-12))

    cc = PARAMETRI["cost_per_side_pct"] / 100
    uno_peso = pd.DataFrame({"SINT": 0.0}, index=prezzi.index)
    e0 = int(eventi[0])
    uno_peso.iloc[e0:e0 + PARAMETRI["hold_days"], 0] = PARAMETRI["peso"]
    r1 = run_backtest([Component("a", uno_peso)], {"SINT": prezzi}, c).trades.iloc[0]
    r2 = run_backtest([Component("a", uno_peso)], {"SINT": prezzi}, c, cost_multiplier=2).trades.iloc[0]
    lordo = r1["prezzo_uscita"] / r1["prezzo_entrata"] - 1
    costo_atteso_2 = cc * 2 * r2["azioni"] * (r2["prezzo_entrata"] + r2["prezzo_uscita"])
    calo = (r1["rend_netto_pct"] - r2["rend_netto_pct"]) / 100
    costi_doppi_uno = bool(abs(r2["costi"] - costo_atteso_2) < 1e-9 * max(1.0, costo_atteso_2)
                       and abs(calo - cc * (2 + lordo)) < 1e-9)
    r_doppio = run_backtest([Component("a", pesi)], {"SINT": prezzi}, c, cost_multiplier=2)
    rapporto_costi = r_doppio.total_costs / base.total_costs
    costi_non_esattamente_doppi = abs(rapporto_costi - 2) > 1e-9

    piatto = run_backtest([Component("a", pesi * 0)], {"SINT": prezzi}, c)
    nessun_segnale = bool((piatto.equity == piatto.initial_capital).all() and piatto.trades.empty
                          and piatto.total_costs == 0)
    ok = identita and scala and costi_doppi_uno and costi_non_esattamente_doppi and nessun_segnale
    return {"test": "D", "nome": "identità e invarianze", "superato": ok, "identita_contabile": identita,
            "scala_prezzi_x10": scala, "costi_doppi_un_trade": costi_doppi_uno,
            "rapporto_costi_totali_x2": rapporto_costi, "costi_totali_non_esattamente_doppi": costi_non_esattamente_doppi,
            "nessun_segnale_equity_piatta": nessun_segnale}


def test_e(cfg: dict[str, Any]) -> dict[str, Any]:
    """Tempistica: entrata all'apertura del giorno dopo l'evento, uscita all'apertura del giorno evento+h+1."""
    c = _cfg_collaudo(cfg)
    prezzi, eventi, pesi = _serie_a()
    r = run_backtest([Component("a", pesi)], {"SINT": prezzi}, c)
    h = PARAMETRI["hold_days"]
    sbagliati = 0
    for e, (_, t) in zip(sorted(eventi), r.trades.sort_values("data_entrata").iterrows()):
        attesa_in, attesa_out = prezzi.index[e + 1], prezzi.index[e + h + 1]
        if not (t["data_entrata"] == attesa_in and t["prezzo_entrata"] == prezzi.at[attesa_in, "open"]
                and t["data_uscita"] == attesa_out and t["prezzo_uscita"] == prezzi.at[attesa_out, "open"]):
            sbagliati += 1
    ok = sbagliati == 0 and len(r.trades) == len(eventi)
    return {"test": "E", "nome": "tempistica", "superato": ok, "trade_controllati": len(r.trades),
            "trade_con_tempi_sbagliati": sbagliati}


def impronte(radice: Path | None = None) -> dict[str, str]:
    """SHA-256 dei file del motore e dei segnali."""
    radice = radice or RADICE
    risultato = {}
    for rel in FILE_SOTTO_IMPRONTA:
        percorso = radice / rel
        if not percorso.exists():
            raise BacktesterNonCollaudato(f"File mancante: {rel}. {MSG_NON_COLLAUDATO}")
        risultato[rel] = hashlib.sha256(percorso.read_bytes()).hexdigest()
    return risultato


def _scrivi_rapporto_md(esiti: list[dict[str, Any]], tutto_ok: bool, imp: dict[str, str]) -> str:
    righe = ["# Rapporto del collaudo del backtester", "",
             f"Data (UTC): {datetime.now(timezone.utc):%Y-%m-%d %H:%M}", "",
             f"**Esito complessivo: {'COLLAUDATO' if tutto_ok else 'NON COLLAUDATO'}**", "",
             "Prezzi sintetici; intervalli scritti prima in docs/collaudo_backtester.md.", "",
             "| Test | Nome | Esito | Valori |", "|---|---|---|---|"]
    for e in esiti:
        valori = "; ".join(f"{k}: {v:.4f}" if isinstance(v, float) else f"{k}: {v}"
                           for k, v in e.items() if k not in ("test", "nome", "superato"))
        righe.append(f"| {e['test']} | {e['nome']} | {'superato' if e['superato'] else 'NON superato'} | {valori} |")
    righe += ["", "Impronte SHA-256 dei file collaudati:", ""]
    righe += [f"- `{k}`: `{v}`" for k, v in imp.items()]
    righe += ["", "«Collaudato» significa che il motore calcola ciò che dichiara, non che le strategie funzionano."]
    return "\n".join(righe) + "\n"


def run_collaudo(cfg: dict[str, Any], radice: Path | None = None) -> dict[str, Any]:
    """Esegue A–E, salva i rapporti in reports/ e lo stato in state/backtester_validated.json."""
    radice = radice or RADICE
    esiti = [test_a(cfg), test_b(cfg), test_c(cfg), test_d(cfg), test_e(cfg)]
    tutto_ok = all(e["superato"] for e in esiti)
    imp = impronte(radice)
    rapporto = {"data_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "superato": tutto_ok,
                "parametri": PARAMETRI, "esiti": esiti, "impronte": imp}
    (radice / "reports").mkdir(exist_ok=True)
    (radice / "state").mkdir(exist_ok=True)
    testo = json.dumps(rapporto, indent=2, ensure_ascii=False, default=str)
    (radice / "reports" / "collaudo_backtester.json").write_text(testo, encoding="utf-8")
    (radice / "reports" / "collaudo_backtester.md").write_text(_scrivi_rapporto_md(esiti, tutto_ok, imp),
                                                               encoding="utf-8")
    (radice / "state" / "backtester_validated.json").write_text(testo, encoding="utf-8")
    return rapporto


def require_validated_backtester(radice: Path | None = None) -> None:
    """Errore chiaro se il collaudo manca, è fallito o i file sono cambiati dopo il collaudo."""
    radice = radice or RADICE
    stato = radice / "state" / "backtester_validated.json"
    if not stato.exists():
        raise BacktesterNonCollaudato(MSG_NON_COLLAUDATO)
    try:
        dati = json.loads(stato.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BacktesterNonCollaudato(f"Stato del collaudo illeggibile. {MSG_NON_COLLAUDATO}") from exc
    if not dati.get("superato"):
        raise BacktesterNonCollaudato(f"L'ultimo collaudo NON è stato superato. {MSG_NON_COLLAUDATO}")
    if dati.get("impronte") != impronte(radice):
        raise BacktesterNonCollaudato(MSG_NON_COLLAUDATO)


def backtester_validated(radice: Path | None = None) -> bool:
    """Vero se il collaudo è valido per la versione attuale del codice."""
    try:
        require_validated_backtester(radice)
        return True
    except BacktesterNonCollaudato:
        return False
