"""Tests of the complete account (prompt 13.3).

SYNTHETIC prices and strategies, declared as such:
- ENG: engine with a long crash halfway through the history; SAF: calm safe asset (for the core);
- U1, U1B: two IDENTICAL copies of a series with a planted edge (backtest/synthetic.py);
- the «event» signal function holds the position 5 days after each planted event.
Temporary folders: the real state/ and the real access ledger are not touched.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import acceptance  # noqa: E402
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.portfolio import account as ac  # noqa: E402
from tsystem.portfolio.allocation import EmptyAccount, assemble_components  # noqa: E402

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
DATA = {"ENG": ENG, "SAF": SAF, "U1": U1, "U1B": U1.copy()}


def event(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    s = S_U1.reindex(df.index).fillna(0)
    return pd.DataFrame({"signal": s.rolling(5, min_periods=1).max()}, index=df.index)


FUNCTIONS = {"dip_buy": event}
PARAMS = {"rsi_period": 2, "entry_below": 10, "exit_above": 70, "trend_sma": 200, "max_hold_days": 10}


def sleeve(ident: str, ticker: str, active: bool = True) -> dict:
    return {"id": ident, "type": "dip_buy", "tickers": [ticker], "params": dict(PARAMS), "stop_pct": 5,
            "enabled": active, "state": "active" if active else "candidate"}


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["windows"].update(selection_start=str(ENG.index[FIRST].date()),
                                    selection_end=str(ENG.index[-1].date()))
    c["settings"]["regimes"]["vol_baseline_lookback"] = 60
    c["settings"]["universe"].update(engine_candidates=["ENG"], safe_candidates=["SAF"],
                                     sleeve_tickers=["U1", "U1B"])
    c["strategies"]["core"].update(engine="ENG", safe="SAF", trend_sma=100, trend_buffer_pct=1.0, state="active")
    c["strategies"]["sleeves"] = [sleeve("s1", "U1"), sleeve("off", "U1B", active=False)]
    return c


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    for rel in acceptance.FINGERPRINTED_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"passed": True, "fingerprints": acceptance.fingerprints(tmp_path)}), encoding="utf-8")
    return tmp_path


def _account(cfg, root, **kw):
    return ac.run_account(cfg, data=DATA, signal_functions=FUNCTIONS, root=root, **kw)


def test_only_the_active_ones_assembled(cfg):
    components, _ = assemble_components(cfg, DATA, FUNCTIONS)
    assert [c.id for c in components] == ["core", "s1"]


def test_core_plus_sleeve_weights_not_above_1(cfg):
    components, _ = assemble_components(cfg, DATA, FUNCTIONS)
    total = sum(c.weights.reindex(columns=["ENG", "SAF", "U1"], fill_value=0.0) for c in components).sum(axis=1)
    assert (total <= 1 + 1e-12).all() and (total > 0.69).any()


def test_contributions_add_up_to_the_profit(cfg, root):
    rep = _account(cfg, root)
    c = rep.contributions.set_index("component")["profit"]
    profit = rep.result.equity.iloc[-1] - rep.result.initial_capital
    assert c.drop("TOTAL").sum() == pytest.approx(profit, rel=1e-9, abs=1e-6)   # accounting identity
    assert rep.benchmarks["engine only"] is not None and rep.benchmarks["core only"] is not None


def test_correlation_of_two_identical_components(cfg, root):
    cfg["strategies"]["sleeves"] = [sleeve("s1", "U1"), sleeve("s2", "U1B")]
    rep = _account(cfg, root)
    assert rep.correlations.loc["s1", "s2"] == pytest.approx(1.0)


def test_small_account_does_not_open_orders(cfg, root):
    cfg["settings"]["account"]["starting_capital"] = 200      # 10% of 200 = 20 < minimum value 50
    rep = _account(cfg, root)
    small = rep.small_account
    assert len(small) == 3 and (small["entry_orders"] > 0).all()
    # the sleeve (weight <= 0.1) can never open: at least its entries are not opened
    assert (small["not_opened"] > 0).all()
    assert list(small["not_opened"]) == sorted(small["not_opened"])   # less capital → no fewer orders lost


def test_risk_interventions_counted(cfg, root):
    cfg["risk"]["pause_drawdown_pct"] = 0.5                  # tiny pause threshold (ONLY for the test)
    rep = _account(cfg, root)
    assert len(rep.risk_interventions) > 0 and "pause" in set(rep.risk_interventions["decision"])
    assert 1 <= rep.iterations <= ac.MAX_ITERATIONS
    without = copy.deepcopy(cfg)
    without["risk"]["pause_drawdown_pct"] = 99
    rep_free = _account(without, root)
    # the limits can only reduce: with the pause there are no more trades than without
    assert len(rep.result.trades) <= len(rep_free.result.trades)


def test_empty_account(cfg, root):
    cfg["strategies"]["core"]["state"] = "candidate"
    cfg["strategies"]["sleeves"] = []
    with pytest.raises(EmptyAccount):
        _account(cfg, root)


def test_market_filter(cfg, root):
    with pytest.raises(ValueError, match="7.2"):
        _account(cfg, root, with_market_filter=True)
    cfg["settings"]["market_filter"] = {"enabled": False}
    rep = _account(cfg, root, with_market_filter=True)
    assert any("NOT applied" in n for n in rep.notes)


def test_no_read_of_the_lock_window(cfg, root, monkeypatch):
    import tsystem.data.store as store
    monkeypatch.setattr(store, "load_lock", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("read!")))
    _account(cfg, root)
    with pytest.raises(ValueError, match="token"):
        ac.run_account(cfg, window="lock", signal_functions=FUNCTIONS, root=root)


def test_refusal_without_acceptance(cfg, tmp_path):
    with pytest.raises(BacktesterNotValidated):
        ac.run_account(cfg, data=DATA, signal_functions=FUNCTIONS, root=tmp_path)


def test_account_criterion(cfg, root):
    rep = _account(cfg, root)
    outcome, reason = ac.evaluate_lock(rep)
    r, bench = rep.result, rep.benchmarks["engine only"]
    ret = r.equity.iloc[-1] / r.initial_capital - 1
    dd = (r.equity / r.equity.cummax() - 1).min()                 # drawdown computed here, separately
    dd_bench = (bench.equity / bench.equity.cummax() - 1).min()
    assert outcome in ("passed", "failed") and "engine only" in reason
    assert (outcome == "passed") == bool(ret > 0 and abs(dd) <= abs(dd_bench))
    short = copy.copy(rep)
    short.result = copy.copy(rep.result)
    short.result.equity = rep.result.equity.iloc[:10]
    assert ac.evaluate_lock(short)[0] == "not decidable"


def test_lock_read_only_once(cfg, root):
    from tsystem.data.lock_ledger import LockLedgerError, lock_summary
    from tsystem.data.store import save_processed
    for t, df in DATA.items():
        save_processed(df, t, root=root)
    cfg["settings"]["windows"].update(selection_end=str(ENG.index[999].date()), lock_start=str(ENG.index[1000].date()))
    cfg["settings"]["lock"]["ledger_path"] = "state/lock_ledger.json"
    (root / "docs").mkdir(exist_ok=True)
    with pytest.raises(FileNotFoundError, match="criterion"):
        ac.read_lock_once(cfg, root=root, signal_functions=FUNCTIONS)
    ac.write_criterion(root)
    with pytest.raises(FileExistsError):
        ac.write_criterion(root)
    out = ac.read_lock_once(cfg, root=root, signal_functions=FUNCTIONS)
    assert out["outcome"] in ("passed", "failed", "not decidable")
    assert out["report"].result.equity.index[0] == ENG.index[1000]   # the account starts from the lock window
    assert lock_summary(cfg, root)["reads"] == 1
    with pytest.raises(LockLedgerError, match="only once"):
        ac.read_lock_once(cfg, root=root, signal_functions=FUNCTIONS)
