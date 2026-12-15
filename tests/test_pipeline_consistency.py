"""Single-source test (prompt 14.4): the operating weights equal those of the backtest.

All data are SYNTHETIC and declared as such (same construction as tests/test_account.py): invented prices,
a planted «event» signal for the sleeve. Temporary state only: nothing real is read or written.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.pipeline import DataNotFresh, check_freshness, compute_target_weights  # noqa: E402
from tsystem.portfolio.account import _requested  # noqa: E402
from tsystem.portfolio.allocation import assemble_components  # noqa: E402
from tsystem.risk.limits import apply_limits  # noqa: E402

N, FIRST = 1500, 300


def series(rets, seed: int, vol: float) -> pd.DataFrame:
    """SYNTHETIC prices: given returns + noise; open = previous close."""
    rng = np.random.default_rng(seed)
    r = np.asarray(rets, dtype=float) + rng.normal(0, vol, len(rets))
    close = 100 * np.cumprod(1 + r)
    open_ = np.r_[100.0, close[:-1]]
    idx = pd.bdate_range("2000-01-03", periods=len(rets), name="date")
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * 1.002,
                         "low": np.minimum(open_, close) * 0.998, "close": close, "volume": 1e6}, index=idx)


ENG = series([0.0008] * 700 + [-0.003] * 150 + [0.0008] * 650, 1, 0.004)
SAF = series([0.0001] * N, 2, 0.001)
EVENTS = sy.spaced_events(N, 80, 12, seed=3, first=FIRST - 50, last_margin=10)
U1, S_U1 = sy.planted_edge(N, 0.01, EVENTS, 5, 0.004, seed=5)
U1 = U1.set_axis(ENG.index)
S_U1 = S_U1.set_axis(ENG.index)
DATA = {"ENG": ENG, "SAF": SAF, "U1": U1}
PARAMS = {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10}


def event(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    s = S_U1.reindex(df.index).fillna(0)
    return pd.DataFrame({"signal": s.rolling(5, min_periods=1).max()}, index=df.index)


FUNCTIONS = {"dip_buy": event}
EQUITY_STATE = {"equity_today": 100_000.0, "equity_previous_close": 100_000.0, "equity_account_peak": 100_000.0}


def build_cfg() -> dict:
    """Configuration of the synthetic account (also used by tests/test_integration.py)."""
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["windows"].update(selection_start=str(ENG.index[FIRST].date()),
                                    selection_end=str(ENG.index[-1].date()))
    c["settings"]["regimes"]["vol_baseline_lookback"] = 60
    c["settings"]["universe"].update(engine_candidates=["ENG"], safe_candidates=["SAF"], sleeve_tickers=["U1"])
    c["strategies"]["core"].update(engine="ENG", safe="SAF", trend_sma=100, trend_buffer_pct=1.0, state="active")
    c["strategies"]["sleeves"] = [{"id": "s1", "type": "dip_buy", "tickers": ["U1"], "params": dict(PARAMS),
                                   "stop_pct": 5, "enabled": True, "state": "active"}]
    return c


@pytest.fixture()
def cfg() -> dict:
    return build_cfg()


def sample_dates(count: int = 40) -> list[pd.Timestamp]:
    """Sample dates spread over the whole usable history (declared: evenly spaced, fixed, not chosen by results)."""
    positions = np.linspace(FIRST, N - 1, count).astype(int)
    return [ENG.index[i] for i in positions]


def test_operating_weights_equal_backtest_weights(cfg: dict) -> None:
    """On 40 sample dates the weights of compute_target_weights equal those the backtest uses for that date."""
    components, _ = assemble_components(cfg, DATA, FUNCTIONS)
    dates = sample_dates(40)
    assert len(dates) >= 30
    seen_core_on = seen_core_off = seen_sleeve = 0
    for day in dates:
        backtest = _requested(components, day)
        result = compute_target_weights(day, DATA, st.empty_state(), EQUITY_STATE, cfg, FUNCTIONS)
        for t, w in backtest["core"].items():
            assert result.requested["core"][t] == pytest.approx(0.0 if np.isnan(w) else w, abs=1e-12), (day, t)
        for ident, row in backtest["sleeves"].items():
            for t, w in row.items():
                assert result.requested["sleeves"][ident][t] == pytest.approx(0.0 if np.isnan(w) else w,
                                                                               abs=1e-12), (day, ident, t)
        seen_core_on += result.requested["core"]["ENG"] > 0
        seen_core_off += result.requested["core"]["SAF"] > 0
        seen_sleeve += result.requested["sleeves"]["s1"]["U1"] > 0
    # the comparison is not trivial: core in the engine, core in the safe asset and the sleeve all occur
    assert seen_core_on > 0 and seen_core_off > 0 and seen_sleeve > 0


def test_approved_weights_are_the_risk_module_applied_to_the_same_requests(cfg: dict) -> None:
    """Approved = risk/limits.apply_limits on the weights of the backtest path: no second implementation."""
    components, _ = assemble_components(cfg, DATA, FUNCTIONS)
    for day in sample_dates(30):
        expected = apply_limits(_requested(components, day), {"core": {}, "sleeves": {}}, EQUITY_STATE, cfg)
        result = compute_target_weights(day, DATA, st.empty_state(), EQUITY_STATE, cfg, FUNCTIONS)
        assert result.decision == expected.decision
        for t, w in expected.approved["core"].items():
            assert result.approved["core"][t] == pytest.approx(w, abs=1e-12)
        for ident, row in expected.approved["sleeves"].items():
            for t, w in row.items():
                assert result.approved["sleeves"][ident][t] == pytest.approx(w, abs=1e-12)


def test_poison_future_data_does_not_change_the_result(cfg: dict) -> None:
    """Test of the poison: absurd values AFTER the decision date must not change the weights."""
    day = sample_dates(10)[6]
    clean = compute_target_weights(day, DATA, st.empty_state(), EQUITY_STATE, cfg, FUNCTIONS)
    poisoned: dict[str, pd.DataFrame] = {}
    for t, df in DATA.items():
        p = df.copy()
        p.loc[p.index > day, ["open", "high", "low", "close"]] = 1e6   # SYNTHETIC poison
        poisoned[t] = p
    dirty = compute_target_weights(day, poisoned, st.empty_state(), EQUITY_STATE, cfg, FUNCTIONS)
    assert dirty.requested == clean.requested
    assert dirty.approved == clean.approved
    assert dirty.regimes == clean.regimes


def test_function_is_pure(cfg: dict) -> None:
    """It does not modify the inputs (data, state, configuration)."""
    state = st.empty_state()
    before = (copy.deepcopy(state), copy.deepcopy(cfg), {t: df.copy() for t, df in DATA.items()})
    compute_target_weights(sample_dates(10)[5], DATA, state, EQUITY_STATE, cfg, FUNCTIONS)
    assert state == before[0] and cfg == before[1]
    for t, df in DATA.items():
        pd.testing.assert_frame_equal(df, before[2][t])


def test_missing_equity_means_pause(cfg: dict) -> None:
    """Account data not available: the risk module pauses (when in doubt, no increase)."""
    result = compute_target_weights(sample_dates(10)[5], DATA, st.empty_state(), None, cfg, FUNCTIONS)
    assert result.decision == "pause"
    assert all(w == 0.0 for w in result.approved["core"].values())


def test_data_ending_before_the_decision_date_is_refused(cfg: dict) -> None:
    short = {t: df.iloc[:-5] for t, df in DATA.items()}
    with pytest.raises(DataNotFresh):
        compute_target_weights(ENG.index[-1], short, st.empty_state(), EQUITY_STATE, cfg, FUNCTIONS)


def test_check_freshness() -> None:
    check_freshness(DATA, ENG.index[-1])
    stale = {**DATA, "U1": U1.iloc[:-1]}
    with pytest.raises(DataNotFresh, match="U1"):
        check_freshness(stale, ENG.index[-1])
    with pytest.raises(DataNotFresh, match="no data"):
        check_freshness({}, ENG.index[-1], ["ENG"])
