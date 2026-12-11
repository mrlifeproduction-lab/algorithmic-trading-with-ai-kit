"""Ricerca dei satelliti (prompt 13.2). Un passo alla volta, con le approvazioni.

Uso:
  python scripts/run_satellite_search.py --step A                imbuto G1–G5 per ogni (strategia, ticker)
  python scripts/run_satellite_search.py --step A --approvato    in più: le strategie scartate su TUTTI i loro
                                                                 ticker passano a state: fuori (dopo il tuo «va bene»)
  python scripts/run_satellite_search.py --step B                selezione sequenziale e panchina
  python scripts/run_satellite_search.py --step C                scrive i criteri docs/criteri_blocco_<ID>.md
                                                                 (poi: approvazione)
  python scripts/run_satellite_search.py --step D --approvato    UNA lettura della finestra bloccata per ogni
                                                                 satellite scelto, e l'esito in strategies.yaml
I passi A–C usano solo la finestra di selezione. Ogni passo aggiorna reports/satellites_selection.*.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest import satellite_search as ss  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import DataIntegrityError, LockNotEnabledError, load_selection  # noqa: E402
from tsystem.monitoring.report import box_avvertenza, box_guida, build_page, table_to_html  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402

GUIDA = ("Ogni riga è una coppia (strategia, ticker). Un satellite si sceglie se MIGLIORA IL CONTO "
         "(rendimento/drawdown) e non è un doppione dei satelliti già scelti. Chi supera l'imbuto ma non trova "
         "posto va in panchina, con il motivo. Nessuna promessa: è il passato, con costi di esempio.")


def _stato(passo: str):
    try:
        return ss.load_state(passo)
    except FileNotFoundError:
        return None


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def scrivi_rapporto(cfg: dict) -> None:
    """reports/satellites_selection.csv e .html con ciò che è stato eseguito finora."""
    sa, sb, sc, sd = _stato("A"), _stato("B"), _stato("C"), _stato("D")
    sezioni = [("Cosa stai guardando", box_guida(GUIDA))]
    righe_csv = []
    if sa:
        t = pd.DataFrame(sa["tabella"])
        sezioni.append(("Passo A — imbuto G1–G5", table_to_html(t, indice=False) if len(t) else
                        box_avvertenza(sa.get("nota", "nessuna scheda"))))
    if sb:
        passi = pd.DataFrame(sb["passi"])
        testo = " ".join(sb["note"]) + f" Scelti: {', '.join(sb['scelti']) or 'nessuno'}."
        sezioni.append(("Passo B — selezione sequenziale", box_guida(testo) +
                        (table_to_html(passi, {c: _fmt for c in passi.columns}, indice=False) if len(passi) else "")))
        panchina = pd.DataFrame([{"scheda": k, "motivo": v} for k, v in sb["panchina"].items()])
        if len(panchina):
            sezioni.append(("Panchina", table_to_html(panchina, indice=False)))
        righe_csv = passi.to_dict(orient="records")
    if sc:
        sezioni.append(("Passo C — criteri scritti", box_guida("File: " + ", ".join(sc["file"]))))
    if sd:
        sezioni.append(("Passo D — finestra bloccata", table_to_html(pd.DataFrame(sd["esiti"]), indice=False)))
    colpi = lock_summary(cfg)["letture"]
    sezioni.append(("Tentativi e colpi d'occhio", box_avvertenza(
        f"Letture della finestra bloccata (colpi d'occhio) in totale: {colpi}. Ogni prova del passo B è un "
        "tentativo registrato in docs/experiments.csv. Più tentativi si fanno, più è facile trovare per caso un "
        "risultato che sembra buono.")))
    cartella = RADICE / "reports"
    cartella.mkdir(exist_ok=True)
    pd.DataFrame(righe_csv).to_csv(cartella / "satellites_selection.csv", index=False)
    (cartella / "satellites_selection.html").write_text(build_page("Ricerca dei satelliti", sezioni), encoding="utf-8")


def _dati(cfg, schede: list[dict]) -> dict:
    tickers = {c["ticker"] for c in schede}
    core = (cfg.get("strategies") or {}).get("core") or {}
    if core.get("state") in ("attiva", "in_osservazione"):
        tickers |= {str(core[k]).upper() for k in ("engine", "safe") if core.get(k)}
    return {t: load_selection(t, cfg) for t in sorted(tickers)}


def _schede_per_id(cfg, ids: list[str]) -> list[dict]:
    tutte = {c["id"]: c for c in ss.work_cards(cfg)}
    mancanti = [i for i in ids if i not in tutte]
    if mancanti:
        raise ValueError(f"Schede non più nel registro: {', '.join(mancanti)}. Riesegui dal passo A.")
    return [tutte[i] for i in ids]


def main() -> int:
    parser = argparse.ArgumentParser(description="Ricerca dei satelliti (prompt 13.2)")
    parser.add_argument("--step", required=True, choices=["A", "B", "C", "D"])
    parser.add_argument("--approvato", action="store_true",
                        help="conferma esplicita del tuo «va bene» (passo A: scartate → fuori; passo D: obbligatoria)")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        if args.step == "A":
            schede = ss.work_cards(cfg)
            if not schede:
                nota = ("Nessuna strategia satellite ha ticker compilati (prompt 8.2): non c'è nulla da far passare "
                        "dall'imbuto.")
                ss.save_state("A", {"tabella": [], "nota": nota})
                print(nota)
            else:
                t = ss.funnel_table(schede, cfg, _dati(cfg, schede))
                ss.save_state("A", {"tabella": t.to_dict(orient="records")})
                with pd.option_context("display.width", 220, "display.max_colwidth", 70):
                    print(t.to_string(index=False))
                scartate = sorted(set(t["strategia"]) - set(t.loc[t["esito"] != "scartata", "strategia"]))
                print(f"\nTentativi totali registrati: {int(t['tentativi'].sum())}.")
                if scartate:
                    if args.approvato:
                        for sid in scartate:
                            ss.set_sleeve_fields(sid, {"state": "fuori"})
                        print(f"Scartate su tutti i ticker → state: fuori: {', '.join(scartate)}.")
                    else:
                        print(f"Scartate su tutti i ticker: {', '.join(scartate)}. Passano a «fuori» solo dopo il "
                              "tuo «va bene» (--step A --approvato).")
        elif args.step == "B":
            sa = ss.load_state("A")
            ammesse = [r["scheda"] for r in sa["tabella"] if r["esito"] == "ammessa all'imbuto"]
            if not ammesse:
                nota = "Nessuna scheda «ammessa all'imbuto» al passo A: nessun satellite da scegliere."
                ss.save_state("B", {"scelti": [], "panchina": {}, "passi": [], "note": [nota], "conto_vuoto": True})
                print(nota)
            else:
                schede = _schede_per_id(cfg, ammesse)
                dati = _dati(cfg, schede)
                out = ss.sequential_selection(schede, cfg, dati, core=ss.core_component(cfg, dati))
                ss.save_state("B", {"scelti": out["scelti"], "panchina": out["panchina"],
                                    "passi": out["passi"].to_dict(orient="records"), "note": out["note"],
                                    "conto_vuoto": out["conto_vuoto"]})
                print("\n".join(out["note"]))
                with pd.option_context("display.width", 220):
                    print(out["passi"].to_string(index=False))
                print(f"\nScelti: {', '.join(out['scelti']) or 'nessuno'}")
                for k, v in out["panchina"].items():
                    print(f"Panchina: {k} — {v}")
        elif args.step == "C":
            scelti = ss.load_state("B")["scelti"]
            if not scelti:
                print("Nessun satellite scelto al passo B: nessun criterio da scrivere.")
                ss.save_state("C", {"file": []})
            else:
                file = []
                for card in _schede_per_id(cfg, scelti):
                    percorso = ss.write_criterion(card, cfg)
                    file.append(str(percorso.relative_to(RADICE)))
                    print(percorso.read_text(encoding="utf-8"))
                ss.save_state("C", {"file": file})
                print("FERMATI QUI: la finestra bloccata si legge solo dopo il tuo «va bene» (--step D --approvato).")
        else:
            if not args.approvato:
                print("Il passo D legge la finestra bloccata UNA volta per satellite e richiede il tuo «va bene» sui "
                      "criteri: rilancia con --approvato.")
                return 1
            scelti = ss.load_state("B")["scelti"]
            esiti = []
            for card in _schede_per_id(cfg, scelti):
                out = ss.read_lock_once(card, cfg)
                campi = ss.apply_outcome(card, out["esito"])
                esiti.append({"scheda": card["id"], "esito": out["esito"], "motivo": out["motivo"],
                              "campi scritti": str(campi)})
                with (RADICE / "docs" / "validazione.md").open("a", encoding="utf-8") as f:
                    f.write(f"| {datetime.now().isoformat(timespec='seconds')} | {card['id']} | {out['esito']} | G6 | "
                            f"{out['motivo']} | — |\n")
                parola = {"superato": "VALIDATA", "non superato": "NON VALIDATA"}.get(out["esito"], "NON DECIDIBILE")
                with (RADICE / "docs" / "ipotesi.md").open("a", encoding="utf-8") as f:
                    f.write(f"\n- {datetime.now():%Y-%m-%d} — {card['id']}: {parola} (finestra bloccata: "
                            f"{out['motivo']})\n")
                print(f"{card['id']}: {out['esito']} — {out['motivo']}")
            ss.save_state("D", {"esiti": esiti})
            print(f"Colpi d'occhio alla finestra bloccata in totale: {lock_summary(cfg)['letture']}.")
        scrivi_rapporto(cfg)
        print("Rapporto: reports/satellites_selection.html")
        return 0
    except (BacktesterNonCollaudato, ConfigError, RegistryError, LockLedgerError, LockNotEnabledError,
            DataIntegrityError, FileNotFoundError, FileExistsError, ValueError, KeyError) as exc:
        print(f"ERRORE: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
