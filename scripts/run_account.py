"""Il conto completo (prompt 13.3).

Uso:
  python scripts/run_account.py --window selection          report del conto sulla finestra di selezione
  python scripts/run_account.py --criterio                  scrive docs/criteri_blocco_conto.md (poi: approvazione)
  python scripts/run_account.py --window lock --approvato   UNA lettura della finestra bloccata per il conto
Salva reports/account.html e reports/account_metrics.csv e aggiunge una riga a docs/experiments.csv.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest.collaudo import BacktesterNonCollaudato  # noqa: E402
from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import DataIntegrityError, LockNotEnabledError  # noqa: E402
from tsystem.learning.experiment_log import log_experiment  # noqa: E402
from tsystem.monitoring.report import (box_avvertenza, box_guida, build_page, figure_to_html,  # noqa: E402
                                       table_to_html)
from tsystem.portfolio import account as ac  # noqa: E402
from tsystem.portfolio.allocation import ContoVuoto  # noqa: E402
from tsystem.strategies.registry import RegistryError  # noqa: E402


def _fmt(v):
    if isinstance(v, float):
        return f"{v:,.0f}" if v.is_integer() else f"{v:,.3f}"
    return str(v)


def _grafici(rep: ac.AccountReport) -> str:
    curve = {"conto": rep.risultato.equity}
    curve |= {nome: r.equity for nome, r in rep.riferimenti.items() if r is not None}
    fig, (a, b) = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
    for nome, eq in curve.items():
        a.plot(eq.index, eq.values, label=nome)
        b.plot(eq.index, (eq / eq.cummax() - 1) * 100, label=nome)
    a.set_ylabel("equity")
    b.set_ylabel("drawdown %")
    a.legend()
    fig.tight_layout()
    return figure_to_html(fig, "Equity e drawdown del conto a confronto con i riferimenti alla stessa esposizione.")


def scrivi_rapporto(rep: ac.AccountReport, cfg: dict, esito_lock: tuple[str, str] | None = None) -> None:
    rif = pd.DataFrame([{"chi": nome, "rendimento_netto_pct": float(r.equity.iloc[-1] / r.initial_capital * 100 - 100),
                         "drawdown_max_pct": float((r.equity / r.equity.cummax() - 1).min() * 100),
                         "rendimento_drawdown": ac.return_drawdown(r, cfg)}
                        for nome, r in [("conto", rep.risultato), *rep.riferimenti.items()] if r is not None])
    sezioni = [
        ("Cosa stai guardando", box_guida(
            f"Backtest del conto completo sulla finestra «{rep.finestra}», costi inclusi (costo per lato "
            f"{cfg['settings']['costs']['cost_per_side_pct']}%). È il passato con costi di esempio: non è il "
            "rendimento che otterrai e non è una promessa.")),
        ("Composizione", table_to_html(pd.DataFrame({"componente": rep.risultato.pnl_by_component.columns}),
                                       indice=False)),
        ("Metriche", table_to_html(rep.metriche, {"valore": _fmt}, indice=False)),
        ("Confronto con i riferimenti", table_to_html(rif, {c: _fmt for c in rif.columns}, indice=False)
         + _grafici(rep)),
        ("Contributi", table_to_html(rep.contributi, {c: _fmt for c in ("profitto", "quota_pct")}, indice=False)),
        ("Correlazioni dei profitti giornalieri", table_to_html(rep.correlazioni.round(3))),
        ("Conto piccolo", box_guida("Ordini d'entrata che non si aprirebbero per azioni intere o per valore minimo "
                                    "(prezzo di chiusura del giorno della decisione: approssimazione).")
         + table_to_html(rep.conto_piccolo, {c: _fmt for c in rep.conto_piccolo.columns}, indice=False)),
        ("Interventi del livello rischio", box_guida(
            f"{len(rep.interventi_rischio)} giorni con intervento; passaggi iterati: {rep.iterazioni}"
            + ("" if rep.convergenza else " (massimo raggiunto senza convergenza)") + ".")
         + (table_to_html(rep.interventi_rischio.groupby(["decisione", "motivi"]).size()
                          .reset_index(name="giorni"), indice=False) if len(rep.interventi_rischio) else "")),
    ]
    if esito_lock:
        sezioni.append(("Finestra bloccata", box_avvertenza(f"Esito: {esito_lock[0]} — {esito_lock[1]}")))
    sezioni.append(("Limiti e avvertenze", box_avvertenza(
        " ".join(rep.note) + f" Letture della finestra bloccata (colpi d'occhio) in totale: "
        f"{lock_summary(cfg)['letture']}.")))
    cartella = RADICE / "reports"
    cartella.mkdir(exist_ok=True)
    rep.metriche.to_csv(cartella / "account_metrics.csv", index=False)
    (cartella / "account.html").write_text(build_page("Il conto completo", sezioni), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Il conto completo (prompt 13.3)")
    parser.add_argument("--window", choices=["selection", "lock"], default="selection")
    parser.add_argument("--criterio", action="store_true", help="scrive docs/criteri_blocco_conto.md")
    parser.add_argument("--approvato", action="store_true", help="il tuo «va bene» sul criterio (per --window lock)")
    args = parser.parse_args()
    try:
        cfg = load_config(RADICE)
        validate_config(cfg)
        if args.criterio:
            percorso = ac.write_criterion()
            print(percorso.read_text(encoding="utf-8"))
            print("FERMATI QUI: la finestra bloccata si legge solo dopo il tuo «va bene» "
                  "(--window lock --approvato).")
            return 0
        if args.window == "lock":
            if not args.approvato:
                print("La lettura della finestra bloccata per il conto richiede il tuo «va bene» sul criterio: "
                      "rilancia con --approvato.")
                return 1
            out = ac.read_lock_once(cfg)
            scrivi_rapporto(out["rapporto"], cfg, (out["esito"], out["motivo"]))
            with (RADICE / "docs" / "validazione.md").open("a", encoding="utf-8") as f:
                f.write(f"| {pd.Timestamp.now().isoformat(timespec='seconds')} | conto | {out['esito']} | G6 | "
                        f"{out['motivo']} | — |\n")
            print(f"ESITO conto (finestra bloccata): {out['esito']} — {out['motivo']}")
            print(f"Colpi d'occhio in totale: {lock_summary(cfg)['letture']}.")
            return 0
        rep = ac.run_account(cfg, window="selection")
        scrivi_rapporto(rep, cfg)
        log_experiment(cfg, "conto", "selezione", ac.params_fingerprint(cfg)[:200], "eseguito",
                       f"passaggi dei limiti {rep.iterazioni}")
        print(rep.metriche.to_string(index=False))
        print("\n" + rep.contributi.to_string(index=False))
        print("\n" + rep.conto_piccolo.to_string(index=False))
        print("\n".join(rep.note))
        print("Rapporto: reports/account.html")
        return 0
    except ContoVuoto as exc:
        print(f"{exc} Nessun report da generare: prima servono un core o un satellite attivi.")
        return 0
    except (BacktesterNonCollaudato, ConfigError, RegistryError, LockLedgerError, LockNotEnabledError,
            DataIntegrityError, FileNotFoundError, FileExistsError, ValueError, KeyError,
            NotImplementedError) as exc:
        print(f"ERRORE: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
