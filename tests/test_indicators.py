"""Test degli indicatori (prompt 6.1) su serie SINTETICHE brevi calcolate a mano."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.signals.indicators import forward_return, is_new_high, rolling_vol, sma  # noqa: E402

SERIE = pd.Series([10.0, 11.0, 12.0, 11.0, 13.0], index=pd.bdate_range("2022-01-03", periods=5))


def test_sma_a_mano() -> None:
    risultato = sma(SERIE, 3)
    assert risultato.iloc[:2].isna().all()  # riscaldamento: resta mancante
    assert np.allclose(risultato.iloc[2:].to_numpy(), [11.0, 34 / 3, 12.0])


def test_rolling_vol_a_mano() -> None:
    rendimenti = pd.Series([0.01, -0.01, 0.02, 0.0])
    risultato = rolling_vol(rendimenti, 2)
    assert np.isnan(risultato.iloc[0])
    assert np.isclose(risultato.iloc[1], np.std([0.01, -0.01], ddof=1))
    assert np.isclose(risultato.iloc[3], np.std([0.02, 0.0], ddof=1))


def test_is_new_high_a_mano() -> None:
    risultato = is_new_high(SERIE, 3)
    assert risultato.iloc[:2].isna().all()
    assert list(risultato.iloc[2:]) == [True, False, True]


def test_forward_return_guarda_avanti_e_lo_dichiara() -> None:
    risultato = forward_return(SERIE, 2)
    assert np.isclose(risultato.iloc[0], 12 / 10 - 1)
    assert risultato.iloc[-2:].isna().all()  # il futuro non esiste ancora: mancante
    assert "FUTURO" in (forward_return.__doc__ or "")


def test_indicatori_non_cambiano_il_passato() -> None:
    """sma, rolling_vol e is_new_high al giorno t non dipendono dai giorni dopo t."""
    lunga = pd.Series(np.random.default_rng(1).normal(100, 5, 60))
    corta = lunga.iloc[:40]
    for funzione in (lambda s: sma(s, 10), lambda s: rolling_vol(s.pct_change(), 10),
                     lambda s: is_new_high(s, 10).astype(float)):
        assert funzione(lunga).iloc[:40].equals(funzione(corta))
