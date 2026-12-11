"""L'imbuto di validazione (prompt 12.3): una sequenza di cancelli, nell'ordine.

  G1 verifiche minime (sette verifiche, 12.2)
  G2 test dei vicini (12.2)
  G3 costi raddoppiati (12.6)
  G4 walk-forward (12.4)
  G5 Monte Carlo (12.5)
  G6 finestra bloccata (13.x, una lettura registrata)

Una strategia passa dal primo all'ultimo; al primo cancello NON superato esce («scartata»), con
il motivo scritto. Un cancello non ancora implementato risulta «non disponibile» e NON vale come
superato: finché ce n'è uno, l'esito è «in corso», mai «ammessa».
«Ammessa all'imbuto» = G1–G5 superati e G6 non ancora letto: NON significa «validata».
L'imbuto non legge MAI la finestra bloccata.
I prompt successivi aggiungono i loro cancelli con register_gate, senza toccare il resto.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from tsystem.backtest.collaudo import require_validated_backtester
from tsystem.backtest.minimum_checks import SUPERATA, all_passed, minimum_checks
from tsystem.backtest.validation import neighbors_test, strategy_backtest
from tsystem.config.config import RADICE
from tsystem.learning.experiment_log import log_experiment, trials_for

ORDINE = ["G1", "G2", "G3", "G4", "G5", "G6"]
ESITI = ("superato", "non superato", "non disponibile")


@dataclass
class Gate:
    """Un cancello: codice (G1…G6), nome, se è obbligatorio e la funzione che lo valuta.

    La funzione riceve il contesto (dizionario con scheda, cfg, dati, radice…) e restituisce
    {"esito": uno di ESITI, "valori": {...}, "soglie": {...}, "motivo": testo}.
    """
    codice: str
    nome: str
    obbligatorio: bool
    funzione: Callable[[dict[str, Any]], dict[str, Any]] | None = None


_CANCELLI: dict[str, Gate] = {}


def register_gate(gate: Gate) -> None:
    """Registra (o sostituisce) un cancello. L'ordine resta sempre G1 → G6."""
    if gate.codice not in ORDINE:
        raise ValueError(f"Codice di cancello sconosciuto: «{gate.codice}». Ammessi: {', '.join(ORDINE)}.")
    _CANCELLI[gate.codice] = gate


def gates() -> list[Gate]:
    """Cancelli registrati, nell'ordine dell'imbuto."""
    return [_CANCELLI[c] for c in ORDINE if c in _CANCELLI]


def _non_disponibile(motivo: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def funzione(_contesto: dict[str, Any]) -> dict[str, Any]:
        return {"esito": "non disponibile", "valori": {}, "soglie": {}, "motivo": motivo}
    return funzione


# ---------- G1 e G2 ----------

def _g1(contesto: dict[str, Any]) -> dict[str, Any]:
    r = strategy_backtest(contesto["scheda"], contesto["cfg"], contesto["dati"],
                          signal_functions=contesto.get("signal_functions"))
    tab = minimum_checks(r, contesto["cfg"])
    contesto["backtest"] = r
    falliti = tab[tab["esito"] != SUPERATA]
    return {"esito": "superato" if all_passed(tab) else "non superato",
            "valori": {row["verifica"]: (row["valore"] if not isinstance(row["valore"], float)
                                         else round(row["valore"], 4)) for _, row in tab.iterrows()},
            "soglie": dict(zip(tab["verifica"], tab["soglia"])),
            "motivo": "tutte e sette superate" if falliti.empty else
            "; ".join(f"{r['verifica']}: {r['esito']}" for _, r in falliti.iterrows())}


def _g2(contesto: dict[str, Any]) -> dict[str, Any]:
    out = neighbors_test(contesto["scheda"], contesto["cfg"], contesto["dati"],
                         signal_functions=contesto.get("signal_functions"), radice=contesto.get("radice"))
    return {"esito": "superato" if out["esito"] == "collina" else "non superato",
            "valori": {"esito vicini": out["esito"], "vicini superati (%)": round(out["pct_vicini_superati"], 2),
                       "mediana rendimento/drawdown (% base)": None if pd.isna(out["mediana_rapporto_pct"])
                       else round(out["mediana_rapporto_pct"], 2), "vicini provati": out["tentativi"]},
            "soglie": out["soglie"],
            "motivo": out["esito"] + ("" if not out["note"] else " — " + " ".join(out["note"]))}


def _g4(contesto: dict[str, Any]) -> dict[str, Any]:
    """G4 walk-forward (prompt 12.4)."""
    from tsystem.backtest.walkforward import walkforward_test
    out = walkforward_test(contesto["scheda"], contesto["cfg"], contesto["dati"],
                           signal_functions=contesto.get("signal_functions"), radice=contesto.get("radice"))
    peggiore = out["peggiore"]
    return {"esito": "superato" if out["esito"] == "superato" else "non superato",
            "valori": {"tratti valutabili": out["valutabili"], "tratti superati": out["superati"],
                       "superati (%)": round(out["pct_superati"], 2),
                       "tratto peggiore": None if peggiore is None else
                       f"{peggiore['inizio']}→{peggiore['fine']}: {peggiore['rendimento_netto_pct']:.2f}%"},
            "soglie": out["soglie"], "motivo": out["esito"]}


def _g5(contesto: dict[str, Any]) -> dict[str, Any]:
    """G5 Monte Carlo (prompt 12.5)."""
    from tsystem.backtest.montecarlo import montecarlo_test
    out = montecarlo_test(contesto["scheda"], contesto["cfg"], contesto["dati"],
                          signal_functions=contesto.get("signal_functions"), radice=contesto.get("radice"))
    sim = out["sim"] or {}
    return {"esito": "superato" if out["esito"] == "superato" else "non superato",
            "valori": {"trade": out["n_trade"], "drawdown p95 (%)": round(sim.get("dd_p95", float("nan")), 2),
                       "campioni positivi (%)": round(sim.get("positivi_pct", float("nan")), 2),
                       "peggior drawdown testato (%)": round(out["peggior_dd_testato"], 2)},
            "soglie": out["soglie"], "motivo": out["esito"] + " — " + out["ipotesi"]}


def _g3(contesto: dict[str, Any]) -> dict[str, Any]:
    """G3 costi raddoppiati (prompt 12.6)."""
    from tsystem.backtest.stress import cost_stress_test
    out = cost_stress_test(contesto["scheda"], contesto["cfg"], contesto["dati"],
                           signal_functions=contesto.get("signal_functions"), radice=contesto.get("radice"))
    pareggio = out["pareggio_moltiplicatore"]
    return {"esito": out["esito"],
            "valori": {"costo di pareggio (moltiplicatore)": round(pareggio, 3) if isinstance(pareggio, float)
                       else pareggio, "stesso numero di trade": out["stessi_trade"]},
            "soglie": out["soglie"], "motivo": out["motivo"]}


register_gate(Gate("G1", "verifiche minime", True, _g1))
register_gate(Gate("G2", "test dei vicini", True, _g2))
register_gate(Gate("G3", "costi raddoppiati", True, _g3))
register_gate(Gate("G4", "walk-forward", True, _g4))
register_gate(Gate("G5", "Monte Carlo", True, _g5))
def _g6(contesto: dict[str, Any]) -> dict[str, Any]:
    """G6 finestra bloccata (prompt 13.2). NON legge mai la finestra bloccata.

    Riporta soltanto l'esito di una lettura GIÀ registrata nel registro degli accessi (la lettura
    si fa con scripts/run_satellite_search.py --step D, dopo il criterio e il consenso). Se nessuna
    lettura è registrata, G6 resta «non disponibile»: altrimenti ogni esecuzione dell'imbuto
    consumerebbe una lettura.
    """
    from tsystem.backtest.satellite_search import lock_outcome
    testo = lock_outcome(contesto["cfg"], contesto["scheda"]["id"], contesto.get("radice"))
    if testo is None or testo == "in corso":
        return {"esito": "non disponibile", "valori": {}, "soglie": {},
                "motivo": "nessuna lettura registrata della finestra bloccata (si legge una volta, nel 13.2)"}
    if testo.startswith("superato"):
        esito = "superato"
    elif testo.startswith("non superato"):
        esito = "non superato"
    else:
        esito = "non disponibile"  # «non decidibile»: resta in panchina
    return {"esito": esito, "valori": {"lettura registrata": testo}, "soglie": {}, "motivo": testo}


register_gate(Gate("G6", "finestra bloccata", True, _g6))


# ---------- esecuzione ----------

@dataclass
class FunnelReport:
    strategia: str
    cancelli: list[dict[str, Any]] = field(default_factory=list)
    esito: str = "in corso"
    uscita: str | None = None
    motivo: str = ""
    tentativi: int = 0
    data: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"strategia": self.strategia, "data": self.data, "esito": self.esito, "uscita": self.uscita,
                "motivo": self.motivo, "tentativi": self.tentativi, "cancelli": self.cancelli}


def _esito_finale(cancelli: list[dict[str, Any]]) -> tuple[str, str | None, str]:
    """Esito dell'imbuto dalle righe dei cancelli eseguiti."""
    for c in cancelli:
        if c["esito"] == "non superato":
            return "scartata", c["codice"], c["motivo"]
    esiti = {c["codice"]: c["esito"] for c in cancelli}
    obbligatori = [g.codice for g in gates() if g.obbligatorio]
    prima_g6 = [c for c in obbligatori if c != "G6"]
    if all(esiti.get(c) == "superato" for c in prima_g6):
        if esiti.get("G6") == "superato":
            return "validata (G1–G6 superati)", None, "tutti i cancelli superati, finestra bloccata compresa"
        return "ammessa all'imbuto", None, "G1–G5 superati; G6 (finestra bloccata) non ancora letto"
    mancanti = [c for c in prima_g6 if esiti.get(c) != "superato"]
    return "in corso", None, f"cancelli non disponibili o non eseguiti: {', '.join(mancanti)}"


def run_funnel(strategy_id: str, cfg: dict[str, Any], up_to: str | None = None, *,
               strategy: dict[str, Any] | None = None, data: dict[str, pd.DataFrame] | None = None,
               signal_functions: dict[str, Callable] | None = None, radice: Path | None = None,
               log: bool = True) -> FunnelReport:
    """Esegue i cancelli registrati nell'ordine, fermandosi al primo non superato.

    strategy: la scheda (se manca si cerca strategy_id nel registro). data: prezzi per ticker
    (se mancano si leggono con store.load_selection: mai la finestra bloccata). up_to: ultimo
    cancello da eseguire (per esempio "G2"). Richiede il collaudo del backtester.
    """
    require_validated_backtester(radice)
    if up_to is not None and up_to not in ORDINE:
        raise ValueError(f"up_to deve essere uno di {', '.join(ORDINE)}.")
    if strategy is None:
        from tsystem.strategies.registry import load_strategies
        _, satelliti = load_strategies(cfg)
        trovate = [s.info for s in satelliti if s.info["id"] == strategy_id]
        if not trovate:
            raise ValueError(f"La strategia «{strategy_id}» non è nel registro.")
        strategy = trovate[0]
    if not strategy.get("tickers"):
        raise ValueError(f"La strategia «{strategy_id}» non ha ticker compilati: l'imbuto non si esegue.")
    if data is None:
        from tsystem.data.store import load_selection
        data = {t: load_selection(t, cfg, radice=radice) for t in strategy["tickers"]}
    contesto = {"scheda": strategy, "cfg": cfg, "dati": data, "signal_functions": signal_functions,
                "radice": radice}
    rapporto = FunnelReport(strategia=strategy_id, data=datetime.now().isoformat(timespec="seconds"))
    for gate in gates():
        esito = gate.funzione(contesto) if gate.funzione else _non_disponibile("non implementato")(contesto)
        if esito["esito"] not in ESITI:
            raise ValueError(f"{gate.codice}: esito non ammesso «{esito['esito']}».")
        rapporto.cancelli.append({"codice": gate.codice, "nome": gate.nome, "obbligatorio": gate.obbligatorio,
                                  **esito})
        if esito["esito"] == "non superato" or gate.codice == up_to:
            break
    rapporto.esito, rapporto.uscita, rapporto.motivo = _esito_finale(rapporto.cancelli)
    if log:
        log_experiment(cfg, f"{strategy_id}:imbuto", "selezione", f"fino a {up_to or 'G6'}", rapporto.esito,
                       rapporto.motivo[:200], radice=radice)
    rapporto.tentativi = trials_for(cfg, strategy_id, radice=radice)
    return rapporto


def record_validation(rapporto: FunnelReport, radice: Path | None = None) -> Path:
    """Aggiunge una riga a docs/validazione.md (crea il file con l'intestazione se manca)."""
    percorso = (radice or RADICE) / "docs" / "validazione.md"
    if not percorso.exists():
        percorso.parent.mkdir(parents=True, exist_ok=True)
        percorso.write_text(INTESTAZIONE_VALIDAZIONE, encoding="utf-8")
    motivo = rapporto.motivo.replace("|", "/").replace("\n", " ")
    with percorso.open("a", encoding="utf-8") as f:
        f.write(f"| {rapporto.data} | {rapporto.strategia} | {rapporto.esito} | {rapporto.uscita or '—'} | "
                f"{motivo} | {rapporto.tentativi} |\n")
    return percorso


def save_json(rapporto: FunnelReport, percorso: Path) -> None:
    percorso.write_text(json.dumps(rapporto.to_dict(), indent=2, ensure_ascii=False, default=str), encoding="utf-8")


INTESTAZIONE_VALIDAZIONE = """# Registro della validazione

Una riga per ogni esecuzione dell'imbuto (prompt 12.3), aggiunta da `scripts/run_funnel.py`.
«Ammessa all'imbuto» significa G1–G5 superati e finestra bloccata non ancora letta: NON significa
«validata». Più tentativi si fanno, più è facile trovare per caso un risultato che sembra buono.

| Data | Strategia | Esito | Cancello di uscita | Motivo | Tentativi |
|---|---|---|---|---|---|
"""
