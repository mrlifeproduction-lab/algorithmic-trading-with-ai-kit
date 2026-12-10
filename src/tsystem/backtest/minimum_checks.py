"""Le sette verifiche minime (prompt 12.2, cancello G1 dell'imbuto del 12.3).

Si applicano al backtest di UNA strategia sulla finestra di selezione, costi inclusi. Le soglie
stanno in config/settings.yaml → validation (valori ESEMPIO decisi prima di vedere i risultati):
la funzione non ne usa altre.

  1) trade: numero di trade >= validation.min_trades (con pochi trade il risultato è rumore);
  2) rendimento netto dei costi positivo;
  3) profit factor > 1 (si guadagna più di quanto si perde);
  4) rendimento/drawdown >= validation.min_return_over_drawdown;
  5) drawdown massimo, in valore assoluto, <= validation.max_drawdown_pct;
  6) concentrazione: miglior trade <= validation.max_best_trade_share_pct del profitto totale
     E nessun anno di calendario con profitto netto >= 100% del profitto totale;
  7) coerenza nel tempo: % di anni (con trade) chiusi in positivo >= validation.min_positive_years_pct.

«Non calcolabile» vale come NON superata. Unica eccezione: profit factor senza perdite e con
profitto positivo vale come maggiore di 1.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from tsystem.backtest import metrics as m

SUPERATA = "superata"
NON_SUPERATA = "non superata"
NON_CALCOLABILE = "non calcolabile"


def _riga(nome: str, valore: Any, soglia: str, esito: str, nota: str = "") -> dict[str, Any]:
    return {"verifica": nome, "valore": valore, "soglia": soglia, "esito": esito, "nota": nota}


def _anni_con_trade(trades: pd.DataFrame) -> set[int]:
    """Anni di calendario in cui almeno un trade era aperto (dall'entrata all'uscita)."""
    anni: set[int] = set()
    for _, t in trades.iterrows():
        anni.update(range(pd.Timestamp(t["data_entrata"]).year, pd.Timestamp(t["data_uscita"]).year + 1))
    return anni


def minimum_checks(result: Any, cfg: dict[str, Any]) -> pd.DataFrame:
    """Applica le sette verifiche a un BacktestResult. Colonne: verifica, valore, soglia, esito, nota.

    L'attributo attrs["tutte_superate"] dice se TUTTE e sette sono superate.
    """
    v = cfg["settings"]["validation"]
    ppy = int(cfg["settings"]["metrics"]["periods_per_year"])
    capitale = float(result.initial_capital)
    equity, trades = result.equity, result.trades
    righe = []

    # 1) numero di trade
    n = m.n_trades(trades)
    righe.append(_riga("1 numero di trade", n, f">= {v['min_trades']}",
                       SUPERATA if n >= v["min_trades"] else NON_SUPERATA))

    # 2) rendimento netto
    rend = m.total_return(equity, capitale)
    if not m.calcolabile(rend):
        righe.append(_riga("2 rendimento netto (%)", str(rend), "> 0", NON_CALCOLABILE, rend.motivo))
    else:
        righe.append(_riga("2 rendimento netto (%)", rend, "> 0", SUPERATA if rend > 0 else NON_SUPERATA))
    profitto_totale = float(equity.iloc[-1]) - capitale

    # 3) profit factor
    pf = m.profit_factor(trades)
    if m.calcolabile(pf):
        righe.append(_riga("3 profit factor", pf, "> 1", SUPERATA if pf > 1 else NON_SUPERATA))
    elif pf.motivo == "nessuna perdita" and float(trades["profitto_netto"].sum()) > 0:
        righe.append(_riga("3 profit factor", str(pf), "> 1", SUPERATA,
                           "nessuna perdita con profitto positivo: vale come maggiore di 1"))
    else:
        righe.append(_riga("3 profit factor", str(pf), "> 1", NON_CALCOLABILE, pf.motivo))

    # 4) rendimento / drawdown
    rdd = m.return_over_drawdown(equity, ppy, capitale)
    soglia_rdd = f">= {v['min_return_over_drawdown']}"
    if m.calcolabile(rdd):
        righe.append(_riga("4 rendimento/drawdown", rdd, soglia_rdd,
                           SUPERATA if rdd >= v["min_return_over_drawdown"] else NON_SUPERATA))
    else:
        righe.append(_riga("4 rendimento/drawdown", str(rdd), soglia_rdd, NON_CALCOLABILE, rdd.motivo))

    # 5) drawdown massimo
    dd = abs(float(m.max_drawdown(equity)["valore"]))
    righe.append(_riga("5 drawdown massimo (%)", -dd, f"|dd| <= {v['max_drawdown_pct']}",
                       SUPERATA if dd <= v["max_drawdown_pct"] else NON_SUPERATA))

    # 6) concentrazione: miglior trade e anno dominante
    quota = m.best_trade_share(trades)
    soglia6 = f"miglior trade <= {v['max_best_trade_share_pct']}%; nessun anno >= 100% del profitto"
    if not m.calcolabile(quota) or profitto_totale <= 0:
        motivo = quota.motivo if not m.calcolabile(quota) else "profitto totale non positivo"
        righe.append(_riga("6 concentrazione", str(quota), soglia6, NON_CALCOLABILE, motivo))
    else:
        fine_anno = equity.groupby(equity.index.year).last()
        profitti_anno = fine_anno.diff()
        profitti_anno.iloc[0] = fine_anno.iloc[0] - capitale
        anno_max = float(profitti_anno.max()) / profitto_totale * 100
        ok = quota <= v["max_best_trade_share_pct"] and anno_max < 100
        righe.append(_riga("6 concentrazione", quota, soglia6, SUPERATA if ok else NON_SUPERATA,
                           f"anno migliore = {anno_max:.1f}% del profitto totale"))

    # 7) coerenza negli anni
    anni = sorted(_anni_con_trade(trades)) if len(trades) else []
    soglia7 = f">= {v['min_positive_years_pct']}%"
    if not anni:
        righe.append(_riga("7 anni positivi (%)", "non calcolabile", soglia7, NON_CALCOLABILE, "nessun trade"))
    else:
        annuali = m.yearly_returns(equity, capitale)
        valutati = [a for a in anni if a in annuali.index]
        positivi = sum(1 for a in valutati if annuali[a] > 0)
        pct = positivi / len(valutati) * 100 if valutati else 0.0
        righe.append(_riga("7 anni positivi (%)", pct, soglia7,
                           SUPERATA if pct >= v["min_positive_years_pct"] else NON_SUPERATA,
                           f"{positivi} su {len(valutati)} anni con trade"))

    tabella = pd.DataFrame(righe)
    tabella.attrs["tutte_superate"] = bool((tabella["esito"] == SUPERATA).all())
    return tabella


def all_passed(tabella: pd.DataFrame) -> bool:
    """Vero solo se tutte e sette le verifiche sono superate («non calcolabile» = non superata)."""
    return bool((tabella["esito"] == SUPERATA).all())
