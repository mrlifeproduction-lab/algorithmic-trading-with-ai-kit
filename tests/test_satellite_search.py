"""Tests of the sleeve search (prompt 13.2).

All prices and strategies are SYNTHETIC and declared as such (backtest/synthetic.py):
- U1: planted edge (+0.4% per day for 5 days after each event): USEFUL sleeve;
- U2: same events and same noise as U1 but a smaller edge (+0.3%): sleeve CORRELATED with U1;
- RW: random walk with random events: USELESS sleeve;
- V1, V2: independent planted edges (other seeds and other events): useful and uncorrelated sleeves.
Temporary folders: the real docs/experiments.csv, state/ and config/ are not touched.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.backtest import acceptance  # noqa: E402
from tsystem.backtest import funnel  # noqa: E402
from tsystem.backtest import satellite_search as ss  # noqa: E402
from tsystem.backtest import synthetic as sy  # noqa: E402
from tsystem.backtest.acceptance import BacktesterNotValidated  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.data.lock_ledger import LockLedgerError, lock_summary  # noqa: E402
from tsystem.data.store import save_processed  # noqa: E402

N, FIRST = 2000, 300
EV1 = sy.spaced_events(N, 100, 12, seed=3, first=FIRST - 50, last_margin=10)
EV2 = sy.spaced_events(N, 100, 12, seed=11, first=FIRST - 50, last_margin=10)
EV3 = sy.spaced_events(N, 100, 12, seed=17, first=FIRST - 50, last_margin=10)
U1, S_U1 = sy.planted_edge(N, 0.01, EV1, 5, 0.004, seed=5)       # SYNTHETIC: useful
U2, S_U2 = sy.planted_edge(N, 0.01, EV1, 5, 0.003, seed=5)       # SYNTHETIC: correlated with U1
V1, S_V1 = sy.planted_edge(N, 0.01, EV2, 5, 0.004, seed=21)      # SYNTHETIC: useful, independent
V2, S_V2 = sy.planted_edge(N, 0.01, EV3, 5, 0.004, seed=23)      # SYNTHETIC: useful, independent
RW, S_RW = sy.planted_edge(N, 0.01, EV2, 5, 0.0, seed=31)        # SYNTHETIC: no edge
COLUMN = "net_profit"   # column of the trade profits used by metrics.profit_factor
PRICES = {"U1": U1, "U2": U2, "V1": V1, "V2": V2, "RW": RW}
SIGNALS = [S_U1, S_U2, S_V1, S_V2, S_RW]


def event(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """SYNTHETIC: holds the position 5 days after each event of the series number p['series']."""
    s = SIGNALS[int(p["series"])].reindex(df.index).fillna(0)
    return pd.DataFrame({"signal": s.rolling(5, min_periods=1).max()}, index=df.index)


FUNCTIONS = {"event": event}


def card(name: str, ticker: str, series: int) -> dict:
    return {"id": f"{name}@{ticker}", "strategy": name, "ticker": ticker, "tickers": [ticker],
            "type": "event", "params": {"series": series}, "stop_pct": 5, "state": "candidate", "enabled": False}


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["windows"].update(selection_start=str(U1.index[FIRST].date()),
                                    selection_end=str(U1.index[-1].date()))
    return c


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    for rel in acceptance.FINGERPRINTED_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "backtester_validated.json").write_text(
        json.dumps({"passed": True, "fingerprints": acceptance.fingerprints(tmp_path)}), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    shutil.copytree(ROOT / "config", tmp_path / "config")
    return tmp_path


# ---------------------------------------------------------------- step B

def test_chooses_only_the_useful_one(cfg, root):
    """Three sleeves: useful, correlated with the useful one, useless → only the useful one is chosen."""
    cards = [card("useful", "U1", 0), card("correlated", "U2", 1), card("useless", "RW", 4)]
    out = ss.sequential_selection(cards, cfg, PRICES, signal_functions=FUNCTIONS, root=root)
    assert out["chosen"] == ["useful@U1"]
    assert out["empty_account"] and "EMPTY" in out["notes"][0]
    assert out["bench"]["correlated@U2"] == ss.BENCH_REASONS["correlation"]
    assert out["bench"]["useless@RW"] == ss.BENCH_REASONS["improvement"]


def test_only_one_sleeve_per_ticker(cfg, root):
    cards = [card("a", "U1", 0), card("b", "U1", 0)]
    out = ss.sequential_selection(cards, cfg, PRICES, signal_functions=FUNCTIONS, root=root)
    assert len(out["chosen"]) == 1
    excluded = ({"a@U1", "b@U1"} - set(out["chosen"])).pop()
    assert out["bench"][excluded] == ss.BENCH_REASONS["ticker"]


def test_stop_at_the_sleeve_limit(cfg, root):
    """Three useful and independent sleeves, max_sleeves = 2 → two chosen, the third «no seats left»."""
    cfg["settings"]["allocation"]["max_sleeves"] = 2
    cards = [card("u", "U1", 0), card("v", "V1", 2), card("w", "V2", 3)]
    out = ss.sequential_selection(cards, cfg, PRICES, signal_functions=FUNCTIONS, root=root)
    assert len(out["chosen"]) == 2 <= cfg["settings"]["allocation"]["max_sleeves"]
    (on_bench, reason), = out["bench"].items()
    assert reason == ss.BENCH_REASONS["seats"]
    steps = out["steps"]
    second = steps[(steps["round"] == 2) & (steps["outcome"] == "chosen")].iloc[0]
    assert second["improvement_pct"] >= cfg["settings"]["selection"]["min_improvement_pct"]


def test_correlation_on_the_daily_profit():
    pnl = pd.DataFrame({"a": [1.0, -2.0, 3.0, 0.5], "b": [2.0, -4.0, 6.0, 1.0], "c": [0.0, 0.0, 0.0, 0.0]})
    assert ss._max_correlation(pnl, "b", ["a"]) == pytest.approx(1.0)
    assert math.isnan(ss._max_correlation(pnl, "b", ["c"]))   # component without changes: not defined


def test_trials_logged(cfg, root):
    cards = [card("useful", "U1", 0), card("useless", "RW", 4)]
    out = ss.sequential_selection(cards, cfg, PRICES, signal_functions=FUNCTIONS, root=root)
    rows = pd.read_csv(root / "docs" / "experiments.csv")
    trials = len(out["steps"][out["steps"]["account_return_drawdown"].notna()])
    assert (rows["idea"].str.endswith(":selection")).sum() == trials


# ---------------------------------------------------------------- step A

def test_step_a_funnel_without_lock_window(cfg, root, monkeypatch):
    import tsystem.data.store as store

    def forbidden(*_a, **_k):
        raise AssertionError("load_lock must not be called in steps A–C")
    monkeypatch.setattr(store, "load_lock", forbidden)
    t = ss.funnel_table([card("useful", "U1", 0)], cfg, PRICES, signal_functions=FUNCTIONS, root=root)
    assert list(t.columns) == ["card", "strategy", "ticker", "outcome", "exit_gate", "reason", "trials"]
    assert t.iloc[0]["outcome"] in ("admitted to the funnel", "rejected") and t.iloc[0]["trials"] >= 1
    assert lock_summary(cfg, root)["reads"] == 0


def test_refusal_without_acceptance(cfg, tmp_path):
    with pytest.raises(BacktesterNotValidated):
        ss.sequential_selection([card("useful", "U1", 0)], cfg, PRICES, signal_functions=FUNCTIONS, root=tmp_path)


# ---------------------------------------------------------------- steps C and D

def _window(cfg, root, selection_end: int = 1400):
    save_processed(U1.rename_axis("date"), "U1", root=root)
    cfg["settings"]["windows"].update(selection_end=str(U1.index[selection_end].date()),
                                      lock_start=str(U1.index[selection_end + 1].date()))
    cfg["settings"]["lock"]["ledger_path"] = "state/lock_ledger.json"
    return card("useful", "U1", 0)


def test_no_read_without_criterion(cfg, root):
    c = _window(cfg, root)
    with pytest.raises(FileNotFoundError, match="criterion"):
        ss.read_lock_once(c, cfg, root=root, signal_functions=FUNCTIONS)
    assert lock_summary(cfg, root)["reads"] == 0


def test_one_read_and_then_burned(cfg, root):
    c = _window(cfg, root)
    ss.write_criterion(c, cfg, root)
    with pytest.raises(FileExistsError):
        ss.write_criterion(c, cfg, root)                     # a written criterion is not rewritten
    out = ss.read_lock_once(c, cfg, root=root, signal_functions=FUNCTIONS)
    assert out["outcome"] == "passed" and out["measures"]["trades"] >= 10
    assert lock_summary(cfg, root)["reads"] == 1
    with pytest.raises(LockLedgerError, match="only once"):
        ss.read_lock_once(c, cfg, root=root, signal_functions=FUNCTIONS)
    tweaked = {**c, "params": {"series": 1}}                       # tweak after the read
    with pytest.raises(LockLedgerError, match="BURNED"):
        ss.read_lock_once(tweaked, cfg, root=root, signal_functions=FUNCTIONS)


def test_not_decidable_with_few_trades(cfg, root):
    c = _window(cfg, root)
    cfg["settings"]["selection"]["min_trades_lock"] = 10_000
    ss.write_criterion(c, cfg, root)
    out = ss.read_lock_once(c, cfg, root=root, signal_functions=FUNCTIONS)
    assert out["outcome"] == "not decidable"


def test_g6_does_not_read_and_reports_the_read(cfg, root, monkeypatch):
    c = _window(cfg, root)
    context = {"card": c, "cfg": cfg, "root": root}
    assert funnel._g6(context)["outcome"] == "not available"   # no token, no read
    ss.write_criterion(c, cfg, root)
    ss.read_lock_once(c, cfg, root=root, signal_functions=FUNCTIONS)
    import tsystem.data.store as store
    monkeypatch.setattr(store, "load_lock", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("read!")))
    assert funnel._g6(context)["outcome"] == "passed"
    assert lock_summary(cfg, root)["reads"] == 1             # G6 consumed no reads


def test_criterion_applied_as_it_is(cfg):
    """Net return and profit factor computed by hand on the given trades."""
    idx = pd.bdate_range("2025-01-01", periods=3)
    cfg["settings"]["selection"]["min_trades_lock"] = 3

    def result(final, profits):
        return type("R", (), {"equity": pd.Series([100.0, 100.0, final], index=idx), "initial_capital": 100.0,
                              "trades": pd.DataFrame({COLUMN: profits})})()
    # +3 +2 −1 → PF 5 / 1 = 5, return +4% → passed
    assert ss.evaluate_lock(result(104.0, [3.0, 2.0, -1.0]), cfg)[0] == "passed"
    # +1 +1 −3 → PF 2 / 3 < 1, return −1% → failed
    assert ss.evaluate_lock(result(99.0, [1.0, 1.0, -3.0]), cfg)[0] == "failed"
    # no loss and positive return → counts as PF > 1
    assert ss.evaluate_lock(result(103.0, [1.0, 1.0, 1.0]), cfg)[0] == "passed"
    # only two trades with min 3 → not decidable
    assert ss.evaluate_lock(result(104.0, [3.0, 1.0]), cfg)[0] == "not decidable"


# ---------------------------------------------------------------- outcome in strategies.yaml

@pytest.mark.parametrize("outcome,expected", [
    ("passed", {"state": "active", "enabled": True, "bench": False}),
    ("failed", {"state": "out", "enabled": False, "bench": False}),
    ("not decidable", {"state": "candidate", "enabled": False, "bench": True}),
])
def test_outcome_written_only_in_the_sleeve(root, outcome, expected):
    path = root / "config" / "strategies.yaml"
    text = path.read_text(encoding="utf-8").replace("tickers: []            # empty", 'tickers: ["SPY"]       # empty', 1)
    path.write_text(text, encoding="utf-8")
    before = yaml.safe_load(text)
    c = {"id": "dip_rsi2_example@SPY", "strategy": "dip_rsi2_example"}
    ss.apply_outcome(c, outcome, root)
    after_text = path.read_text(encoding="utf-8")
    after = yaml.safe_load(after_text)
    s = after["sleeves"][0]
    assert {k: s.get(k) for k in expected} == expected
    assert s["params"] == before["sleeves"][0]["params"]            # no tweaking of the parameters
    assert after["sleeves"][1] == before["sleeves"][1] and after["core"] == before["core"]
    assert "# stays false until the tests" in after_text            # the comments stay


def test_outcome_refused_with_several_tickers(root):
    path = root / "config" / "strategies.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("tickers: []            # empty", 'tickers: ["SPY", "QQQ"] # empty', 1),
                        encoding="utf-8")
    with pytest.raises(ValueError, match="several tickers"):
        ss.apply_outcome({"id": "dip_rsi2_example@SPY", "strategy": "dip_rsi2_example"}, "passed", root)
