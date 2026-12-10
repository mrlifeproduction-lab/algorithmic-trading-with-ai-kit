"""Test delle metriche (prompt 11.2). Equity e trade SINTETICI di poche righe, calcoli nei commenti."""
from __future__ import annotations

import copy
import math
import sys
from pathlib import Path

import pandas as pd
import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.backtest.engine import BacktestResult  # noqa: E402
from tsystem.backtest.metrics import (NonCalcolabile, best_trade_share, cagr, exposure_pct,  # noqa: E402
                                      expectancy, max_drawdown, metrics_table, profit_factor,
                                      return_over_drawdown, total_return, win_rate, yearly_returns)
from tsystem.config.config import load_config  # noqa: E402


def _eq(valori, inizio="2023-01-02"):
    return pd.Series(valori, index=pd.bdate_range(inizio, periods=len(valori)), dtype=float)


def _trade(profitti, rend=None):
    rend = rend if rend is not None else [p / 100 for p in profitti]
    return pd.DataFrame({"profitto_netto": profitti, "rend_conto_pct": rend, "costi": [1.0] * len(profitti),
                         "data_entrata": pd.Timestamp("2023-01-02"), "data_uscita": pd.Timestamp("2023-01-05"),
                         "azioni": 1, "prezzo_entrata": 100.0, "prezzo_uscita": 100.0,
                         "motivo_uscita": "segnale"})


def test_rendimento_totale_sul_capitale():
    # capitale 10.000, equity finale 11.000 → 10% ; sul primo punto (10.100) → 8,91%
    e = _eq([10_100, 10_500, 11_000])
    assert total_return(e, 10_000) == pytest.approx(10.0)
    assert total_return(e) == pytest.approx((11_000 / 10_100 - 1) * 100)


def test_drawdown_con_date():
    # 100 → 120 → 90 → 130: (90/120 − 1) = −25%; inizio al 120, minimo al 90, recupero al 130
    e = _eq([100, 120, 90, 130])
    dd = max_drawdown(e)
    assert dd["valore"] == pytest.approx(-25.0)
    assert dd["inizio"] == e.index[1] and dd["minimo"] == e.index[2] and dd["recupero"] == e.index[3]
    assert max_drawdown(_eq([100, 120, 90, 110]))["recupero"] == "non recuperato"


def test_drawdown_zero_e_rapporto_non_calcolabile():
    e = pd.Series([100.0 * 1.001 ** i for i in range(300)], index=pd.bdate_range("2020-01-01", periods=300))
    assert max_drawdown(e)["valore"] == 0.0
    r = return_over_drawdown(e, 252)
    assert isinstance(r, NonCalcolabile) and "drawdown zero" in r.motivo


def test_cagr_un_anno_esatto():
    # dal 2020-01-01 al 2020-12-31 sono 365 giorni → 0,99932 anni; 10.000 → 11.000
    idx = pd.date_range("2020-01-01", "2020-12-31", periods=260)
    e = pd.Series([10_000.0] * 259 + [11_000.0], index=idx)
    anni = 365 / 365.25
    assert cagr(e, 252) == pytest.approx(((11_000 / 10_000) ** (1 / anni) - 1) * 100)


def test_periodo_breve():
    r = cagr(_eq([100, 101, 102]), 252)
    assert isinstance(r, NonCalcolabile) and "periodo breve" in r.motivo


def test_profit_factor():
    # +300, +200, −250 → 500 / 250 = 2
    assert profit_factor(_trade([300, 200, -250])) == pytest.approx(2.0)
    assert isinstance(profit_factor(_trade([100, 50])), NonCalcolabile)      # nessuna perdita
    assert isinstance(profit_factor(_trade([])), NonCalcolabile)             # nessun trade


def test_win_rate_wilson():
    # 6 vincenti su 10: p = 0,6, z = 1,96, z² = 3,8415
    # centro = (0,6 + 0,19207) / 1,38415 = 0,57224 ; ampiezza = 1,96 × radice(0,024 + 0,0096037) / 1,38415
    #        = 1,96 × 0,183313 / 1,38415 = 0,259579 → intervallo 31,27% – 83,18%
    w = win_rate(_trade([1] * 6 + [-1] * 4))
    assert w["valore"] == pytest.approx(60.0)
    assert w["basso"] == pytest.approx(31.27, abs=0.01)
    assert w["alto"] == pytest.approx(83.18, abs=0.01)


def test_aspettativa():
    # +1%, −0,5%, +0,4% → 0,3%
    assert expectancy(_trade([1, -1, 1], rend=[1.0, -0.5, 0.4])) == pytest.approx(0.3)
    assert isinstance(expectancy(_trade([])), NonCalcolabile)


def test_esposizione():
    pos = pd.DataFrame({"a:X": [0, 5, 5, 0], "b:Y": [0, 0, 3, 0]})
    assert exposure_pct(pos) == pytest.approx(50.0)   # 2 giorni su 4


def test_quota_miglior_trade():
    # +800, +100, +100, −200 → totale 800 → 800/800 = 100%
    assert best_trade_share(_trade([800, 100, 100, -200])) == pytest.approx(100.0)
    assert isinstance(best_trade_share(_trade([-5, -1])), NonCalcolabile)


def test_rendimenti_per_anno():
    idx = pd.to_datetime(["2022-06-01", "2022-12-30", "2023-06-01", "2023-12-29"])
    e = pd.Series([10_200.0, 11_000.0, 10_000.0, 9_900.0], index=idx)
    r = yearly_returns(e, 10_000)
    # 2022: 11.000/10.000 − 1 = 10% ; 2023: 9.900/11.000 − 1 = −10%
    assert r[2022] == pytest.approx(10.0) and r[2023] == pytest.approx(-10.0)


def test_tabella_con_note():
    cfg = copy.deepcopy(load_config(RADICE))
    eq = _eq([10_000, 10_100, 10_050])
    res = BacktestResult(eq, eq, _trade([]), pd.DataFrame(index=eq.index), pd.DataFrame(), [], 10_000, 0.0)
    t = metrics_table(res, cfg).set_index("metrica")
    assert "non calcolabile" in t.at["Profit factor", "valore"]
    assert "campione piccolo" in t.at["Numero di trade", "nota"]
    assert "periodo breve" in t.at["CAGR", "valore"]
    assert not any(isinstance(v, float) and math.isnan(v) for v in t["valore"])
