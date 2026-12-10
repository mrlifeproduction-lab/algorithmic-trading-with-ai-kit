"""Imbuto di validazione (prompt 12.3).

Uso:  python scripts/run_funnel.py --strategy ID
      python scripts/run_funnel.py --all        (strategie «candidata» con ticker compilati)
      python scripts/run_funnel.py --esempio    (scheda di esempio del libro su IWM: dimostrazione)
Salva reports/funnel_<ID>.json e reports/funnel_<ID>.html e aggiunge una riga a docs/validazione.md.
Non legge mai la finestra bloccata e NON modifica config/strategies.yaml: propone soltanto.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))
sys.path.insert(0, str(RADICE / "scripts"))

from run_neighbors import ESEMPIO  # noqa: E402
from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.backtest.funnel import FunnelReport, record_validation, run_funnel, save_json  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.store import DataIntegrityError  # noqa: E402
from tsystem.monitoring.report import box_avvertenza, box_guida, build_page, table_to_html  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402

FRASE = "Più tentativi si fanno, più è facile trovare per caso un risultato che sembra buono."


def _tabella(r: FunnelReport) -> pd.DataFrame:
    return pd.DataFrame([{"cancello": c["codice"], "nome": c["nome"], "esito": c["esito"],
                          "valori": "; ".join(f"{k}: {v}" for k, v in c["valori"].items()) or "—",
                          "soglie": "; ".join(f"{k}: {v}" for k, v in c["soglie"].items()) or "—",
                          "motivo": c["motivo"]} for c in r.cancelli])


def build_html(r: FunnelReport) -> str:
    sezioni = [
        ("Cosa stai guardando", box_guida(
            "L'imbuto di validazione: i cancelli G1 (verifiche minime), G2 (vicini), G3 (costi raddoppiati), G4 "
            "(walk-forward), G5 (Monte Carlo) e G6 (finestra bloccata) si superano nell'ordine; al primo non superato "
            "la strategia esce. «Non disponibile» non vale come superato. «Ammessa all'imbuto» NON significa "
            "«validata»: la finestra bloccata non è ancora stata letta.")),
        ("Esito", table_to_html(pd.DataFrame([{"strategia": r.strategia, "esito": r.esito,
                                               "cancello di uscita": r.uscita or "—", "motivo": r.motivo,
                                               "tentativi registrati": r.tentativi}]), indice=False)),
        ("Cancelli", table_to_html(_tabella(r), indice=False)),
        ("Tentativi", box_avvertenza(f"Tentativi registrati per questa strategia: {r.tentativi}. {FRASE}")),
    ]
    return build_page(f"Imbuto di validazione — {r.strategia} — {r.data}", sezioni)


def main() -> int:
    parser = argparse.ArgumentParser(description="Imbuto di validazione")
    gruppo = parser.add_mutually_exclusive_group(required=True)
    gruppo.add_argument("--strategy", help="id della strategia")
    gruppo.add_argument("--all", action="store_true", help="tutte le candidate con ticker compilati")
    gruppo.add_argument("--esempio", action="store_true", help="scheda di esempio del libro su IWM")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        _, satelliti = load_strategies(cfg)
        if args.esempio:
            schede = [ESEMPIO]
        elif args.all:
            schede = [s.info for s in satelliti if s.info["state"] == "candidata" and s.info.get("tickers")]
        else:
            schede = [s.info for s in satelliti if s.info["id"] == args.strategy]
            if not schede:
                print(f"ERRORE: la strategia «{args.strategy}» non è nel registro.")
                return 1
            if not schede[0].get("tickers"):
                print(f"La strategia «{args.strategy}» non ha ticker compilati: l'imbuto non si esegue "
                      "(i ticker si compilano dopo l'abbinamento, prompt 8.2).")
                return 0
        if not schede:
            print("Nessuna strategia «candidata» con ticker compilati: niente da far passare dall'imbuto.")
            print("I ticker si compilano in config/strategies.yaml dopo l'abbinamento (prompt 8.2).")
            return 0
        cartella = RADICE / "reports"
        cartella.mkdir(exist_ok=True)
        for scheda in schede:
            r = run_funnel(scheda["id"], cfg, strategy=scheda)
            save_json(r, cartella / f"funnel_{r.strategia}.json")
            (cartella / f"funnel_{r.strategia}.html").write_text(build_html(r), encoding="utf-8")
            record_validation(r)
            print(f"\nStrategia: {r.strategia}" + ("   (MODALITÀ ESEMPIO)" if args.esempio else ""))
            with pd.option_context("display.width", 200, "display.max_colwidth", 90):
                print(_tabella(r)[["cancello", "nome", "esito", "motivo"]].to_string(index=False))
            print(f"ESITO: {r.esito}" + (f" (uscita a {r.uscita})" if r.uscita else "") +
                  f"   tentativi registrati: {r.tentativi}")
            print(f"Salvati reports/funnel_{r.strategia}.json e .html; riga aggiunta a docs/validazione.md.")
        print(f"\n{FRASE}")
        print("config/strategies.yaml NON è stato modificato: gli stati cambiano solo con il tuo consenso.")
    except BacktesterNonCollaudato as exc:
        print(f"ERRORE: {exc}")
        return 1
    except (ConfigError, RegistryError, FileNotFoundError, DataIntegrityError, KeyError, ValueError,
            NotImplementedError) as exc:
        print(f"ERRORE: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
