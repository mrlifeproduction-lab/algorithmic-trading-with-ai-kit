"""Ricerca del core in cinque passi (prompt 13.1). Un passo alla volta, con due approvazioni.

Uso:
  python scripts/run_core_search.py --step 1                 coppie candidate (poi: approvazione)
  python scripts/run_core_search.py --step 2 --approvato     backtest delle coppie (dopo il tuo «va bene»)
  python scripts/run_core_search.py --step 3                 vicini dell'interruttore
  python scripts/run_core_search.py --step 4                 scrive docs/criteri_blocco_core.md (poi: approvazione)
  python scripts/run_core_search.py --step 5 --approvato     UNA lettura della finestra bloccata
I passi 1–4 usano solo la finestra di selezione. Il passo 5 legge la finestra bloccata UNA volta
(registro degli accessi) e scrive l'esito nel blocco core di config/strategies.yaml.
Ogni passo aggiorna reports/core_search.md e reports/core_search.html.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest import core_search as cs  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import DataIntegrityError, LockNotEnabledError, load_selection  # noqa: E402
from tsystem.learning.experiment_log import trials_for  # noqa: E402
from tsystem.monitoring.report import box_avvertenza, box_guida, build_page, table_to_html  # noqa: E402

COLONNE = ["engine", "safe", "trend_sma", "trend_buffer_pct", "core_rendimento_netto_pct", "core_drawdown_max_pct",
           "core_rendimento_drawdown", "rif_rendimento_netto_pct", "rif_drawdown_max_pct", "cambi", "cambi_per_anno",
           "core_costi", "passa", "motivo"]


def _stato(passo: str):
    try:
        return cs.load_state(passo)
    except FileNotFoundError:
        return None


def _fmt(v):
    return f"{v:,.3f}" if isinstance(v, float) else str(v)


def scrivi_rapporto(cfg: dict) -> None:
    """reports/core_search.md e .html con ciò che è stato eseguito finora."""
    s1, s2, s3, s5 = _stato("passo1"), _stato("passo2"), _stato("passo3"), _stato("passo5")
    colpi = lock_summary(cfg)["letture"]
    tentativi = trials_for(cfg, "core")
    md = [f"# Ricerca del core — {datetime.now():%Y-%m-%d %H:%M}", "",
          "Il core si valuta contro il «riferimento»: sempre investiti nel motore alla stessa esposizione. "
          "Nessuna promessa: è il passato, con costi di esempio.", ""]
    sezioni = [("Cosa stai guardando", box_guida(md[2]))]
    if s1:
        t = pd.DataFrame(s1["coppie"])
        md += ["## Passo 1 — coppie", t.to_markdown(index=False) if hasattr(t, "to_markdown") else t.to_string(), ""]
        sezioni.append(("Passo 1 — coppie candidate", table_to_html(t, indice=False)))
    if s2:
        t = pd.DataFrame(s2["tabella"])
        md += ["## Passo 2 — backtest delle coppie (finestra di selezione)", t.to_string(index=False),
               f"Scelta: {s2['scelta']['engine']}/{s2['scelta']['safe']}" if s2["scelta"] else
               "Nessuna coppia supera la preselezione.", ""]
        sezioni.append(("Passo 2 — coppie", table_to_html(t[[c for c in COLONNE if c in t]],
                                                          {c: _fmt for c in COLONNE}, indice=False)))
    if s3:
        t = pd.DataFrame(s3["tabella"])
        md += [f"## Passo 3 — vicini: {s3['esito']}", t.to_string(index=False), ""]
        sezioni.append((f"Passo 3 — vicini: {s3['esito']}", table_to_html(
            t[[c for c in COLONNE + ["vicino_ok"] if c in t]], {c: _fmt for c in COLONNE}, indice=False)))
    if s5:
        md += [f"## Passo 5 — finestra bloccata: {s5['esito']}", s5["motivo"], json.dumps(s5["core"]),
               json.dumps(s5["riferimento"]), ""]
        sezioni.append((f"Passo 5 — finestra bloccata: {s5['esito']}", table_to_html(pd.DataFrame(
            [{"chi": "core", **s5["core"]}, {"chi": "riferimento", **s5["riferimento"]}]), indice=False)))
    md += [f"Tentativi registrati per il core: {tentativi}. Letture della finestra bloccata (colpi d'occhio): {colpi}.",
           "Più tentativi si fanno, più è facile trovare per caso un risultato che sembra buono."]
    sezioni.append(("Tentativi e colpi d'occhio", box_avvertenza(md[-2] + " " + md[-1])))
    cartella = RADICE / "reports"
    (cartella / "core_search.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (cartella / "core_search.html").write_text(build_page("Ricerca del core", sezioni), encoding="utf-8")


def _dati(cfg, coppie: pd.DataFrame) -> dict:
    tickers = sorted(set(coppie["engine"]) | set(coppie["safe"]))
    return {t: load_selection(t, cfg) for t in tickers}


def main() -> int:
    parser = argparse.ArgumentParser(description="Ricerca del core (prompt 13.1)")
    parser.add_argument("--step", required=True, choices=["1", "2", "3", "4", "5"])
    parser.add_argument("--approvato", action="store_true",
                        help="conferma esplicita del tuo «va bene» (obbligatoria per i passi 2 e 5)")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        if args.step == "1":
            coppie = cs.candidate_pairs(cfg)
            cs.save_state("passo1", {"coppie": coppie.to_dict(orient="records")})
            print(coppie.to_string(index=False))
            n = int(coppie["inclusa"].sum())
            print(f"\nCoppie incluse: {n} su {len(coppie)} → il passo 2 comporta {n} tentativi (uno per coppia).")
            print("FERMATI QUI: il passo 2 si esegue solo dopo il tuo «va bene» (--step 2 --approvato).")
        elif args.step == "2":
            if not args.approvato:
                print("Il passo 2 richiede il tuo «va bene» sulle coppie: rilancia con --approvato.")
                return 1
            coppie = pd.DataFrame(cs.load_state("passo1")["coppie"])
            out = cs.search_pairs(coppie, cfg, _dati(cfg, coppie[coppie["inclusa"]]))
            cs.save_state("passo2", {"tabella": out["tabella"].to_dict(orient="records"), "scelta": out["scelta"]})
            with pd.option_context("display.width", 220, "display.max_colwidth", 60):
                print(out["tabella"][[c for c in COLONNE if c in out["tabella"]]].to_string(index=False))
            print("\nScelta: " + (f"{out['scelta']['engine']}/{out['scelta']['safe']}" if out["scelta"] else
                                  "nessuna coppia supera la preselezione: il core non è ammesso."))
        elif args.step == "3":
            scelta = cs.load_state("passo2")["scelta"]
            if not scelta:
                print("Nessuna coppia scelta al passo 2: il passo 3 non si esegue.")
                return 0
            out = cs.core_neighbors(scelta, cfg, _dati(cfg, pd.DataFrame([scelta])))
            cs.save_state("passo3", {"tabella": out["tabella"].to_dict(orient="records"), "esito": out["esito"],
                                     "scelta": scelta})
            with pd.option_context("display.width", 220):
                print(out["tabella"][[c for c in COLONNE + ["vicino_ok"] if c in out["tabella"]]].to_string(index=False))
            print(f"\nESITO vicini: {out['esito']}" + ("" if out["esito"] == "collina" else
                                                       " → il core NON è ammesso: fermati, senza cercare altri parametri."))
        elif args.step == "4":
            s3 = cs.load_state("passo3")
            if s3["esito"] != "collina":
                print("Il core è «picco» al passo 3: non è ammesso e il criterio non si scrive.")
                return 0
            percorso = cs.write_criterion(s3["scelta"], cfg)
            print(percorso.read_text(encoding="utf-8"))
            print("FERMATI QUI: la finestra bloccata si legge solo dopo il tuo «va bene» (--step 5 --approvato).")
        else:
            if not args.approvato:
                print("Il passo 5 legge la finestra bloccata UNA volta e richiede il tuo «va bene» sul criterio: "
                      "rilancia con --approvato.")
                return 1
            scelta = cs.load_state("passo3")["scelta"]
            out = cs.read_lock_once(scelta, cfg)
            stato = cs.apply_outcome(out["esito"], scelta)
            cs.save_state("passo5", {**out, "scelta": scelta, "stato": stato})
            riga = (f"| {datetime.now().isoformat(timespec='seconds')} | core {cs.params_fingerprint(scelta)} | "
                    f"{out['esito']} | G6 | {out['motivo']} | {trials_for(cfg, 'core')} |\n")
            with (RADICE / "docs" / "validazione.md").open("a", encoding="utf-8") as f:
                f.write(riga)
            etichetta = "VALIDATA" if out["esito"] == "superato" else "NON VALIDATA"
            with (RADICE / "docs" / "ipotesi.md").open("a", encoding="utf-8") as f:
                f.write(f"\n- Core {cs.params_fingerprint(scelta)}: {etichetta} il {datetime.now():%Y-%m-%d} "
                        f"({out['esito']}: {out['motivo']}).\n")
            print(f"ESITO finestra bloccata: {out['esito']} — {out['motivo']}")
            print(f"config/strategies.yaml: core.state = {stato}")
        scrivi_rapporto(cfg)
        print(f"\nTentativi registrati per il core: {trials_for(cfg, 'core')}   "
              f"letture della finestra bloccata: {lock_summary(cfg)['letture']}")
        print("Aggiornati reports/core_search.md e .html.")
    except BacktesterNonCollaudato as exc:
        print(f"ERRORE: {exc}")
        return 1
    except (ConfigError, FileNotFoundError, DataIntegrityError, KeyError, ValueError, LockLedgerError,
            LockNotEnabledError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
