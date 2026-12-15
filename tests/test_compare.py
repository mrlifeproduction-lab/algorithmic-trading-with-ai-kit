"""Tests of the paper-against-backtest comparison (prompt 16.2).

Everything is SYNTHETIC and declared as such: the synthetic prices of tests/test_pipeline_consistency.py are saved as
operational data; the backtest is run on them and the journal and the snapshots are WRITTEN FROM ITS TRADES, then
altered one group at a time. No broker, no network, no lock window.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from test_integration import ALWAYS_ON  # noqa: E402
from test_pipeline_consistency import DATA, build_cfg  # noqa: E402
from tsystem.data import store  # noqa: E402
from tsystem.data.operational import save_operational  # noqa: E402
from tsystem.monitoring import compare as cp  # noqa: E402
from tsystem.monitoring import journal as jr  # noqa: E402
from tsystem.monitoring import snapshots as sn  # noqa: E402

START, END = "2002-06-03", "2004-06-30"


@pytest.fixture(autouse=True)
def no_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """The acceptance guard is tested separately; here it is switched off, as the other synthetic tests do."""
    monkeypatch.setattr(cp, "require_validated_backtester", lambda root=None: None)

    def forbidden(*a, **k):
        raise AssertionError("the comparison must never read the lock window")
    monkeypatch.setattr(store, "load_lock", forbidden, raising=False)


def cfg_for(tmp_path: Path) -> dict:
    cfg = build_cfg()
    cfg["settings"]["compare"] = {"max_fill_bps": 15, "max_unmatched_pct": 10, "max_gap_pct": 2,
                                  "min_tracking_sessions": 20}
    return cfg


def make_world(tmp_path: Path, *, fill_bps: dict | None = None, qty_delta: dict | None = None,
               late_exit: set | None = None, drop: set | None = None, extra_real: bool = False,
               snapshots: bool = True):
    """Operational data + journal + snapshots written from the backtest trades. Returns (cfg, bt_trades)."""
    for t, df in DATA.items():
        save_operational(df, t, tmp_path)
    cfg = cfg_for(tmp_path)
    result, data = cp._backtest(cfg, tmp_path, pd.Timestamp(START), pd.Timestamp(END), ALWAYS_ON)
    index = data["ENG"].index
    bt = result.trades
    fill_bps, qty_delta, late_exit, drop = fill_bps or {}, qty_delta or {}, late_exit or set(), drop or set()
    for r in bt.itertuples():
        key = (r.component, r.ticker)
        if key in drop:
            continue
        sig_in = cp._signal_day(index, r.entry_date)
        qty = int(r.shares) + qty_delta.get(key, 0)
        entry_px = r.entry_price * (1 + fill_bps.get(key, 0.0) / 1e4)
        jr.append_fill(tmp_path, session_date=cp._day(r.entry_date), signal_date=sig_in, component=r.component,
                       ticker=r.ticker, side="buy", qty=qty, fill_price=entry_px,
                       ref_price=float(data[r.ticker].at[pd.Timestamp(sig_in), "close"]),
                       client_order_id=f"in-{r.component}-{r.ticker}-{sig_in}", kind="entry")
        if r.exit_reason == cp.END_OF_TEST:
            continue
        sig_out = cp._signal_day(index, r.exit_date)
        exit_day = index[index > pd.Timestamp(r.exit_date)][0] if key in late_exit else pd.Timestamp(r.exit_date)
        jr.append_fill(tmp_path, session_date=cp._day(exit_day), signal_date=sig_out, component=r.component,
                       ticker=r.ticker, side="sell", qty=qty, fill_price=r.exit_price,
                       ref_price=float(data[r.ticker].at[pd.Timestamp(sig_out), "close"]),
                       client_order_id=f"out-{r.component}-{r.ticker}-{sig_out}", kind="exit")
    if extra_real:   # a paper trade the backtest does not have
        jr.append_fill(tmp_path, session_date="2003-01-08", signal_date="2003-01-07", component="s2", ticker="U1",
                       side="buy", qty=3, fill_price=100.0, ref_price=float(DATA["U1"].at[pd.Timestamp("2003-01-07"), "close"]),
                       client_order_id="x-in", kind="entry")
        jr.append_fill(tmp_path, session_date="2003-01-10", signal_date="2003-01-09", component="s2", ticker="U1",
                       side="sell", qty=3, fill_price=101.0, ref_price=101.0, client_order_id="x-out", kind="exit")
    if snapshots:
        eq = result.equity
        pd.DataFrame({"date": [str(d.date()) for d in eq.index], "equity": eq.values, "cash": eq.values * 0.1,
                      "positions_value": eq.values * 0.9, "positions_count": 1, "max_equity": eq.cummax().values,
                      "drawdown_pct": 0.0, "status": "ok", "orders_queued": 0, "orders_filled": 0}
                     ).to_csv(sn.snapshots_path(tmp_path), index=False) if sn.snapshots_path(tmp_path).parent.mkdir(
                         parents=True, exist_ok=True) is None else None
    return cfg, bt


def run(tmp_path: Path, cfg: dict) -> cp.CompareResult:
    return cp.compare_paper_backtest(cfg, START, END, root=tmp_path, signal_functions=ALWAYS_ON)


def effect(res: cp.CompareResult, group: str) -> tuple[int, float]:
    row = res.groups[res.groups["group"] == group].iloc[0]
    return int(row["cases"]), float(row["effect_bps"])


# ---------------------------------------------------------------------------------------- identical world
def test_identical_paper_and_backtest_is_in_line(tmp_path: Path) -> None:
    res = run(tmp_path, make_world(tmp_path)[0])
    assert res.judgement == cp.IN_LINE
    assert res.summary["matched"] == 2 and res.summary["backtest_only"] == 0 and res.summary["paper_only"] == 0
    assert res.summary["matched_pct"] == 100.0
    assert all(effect(res, g)[0] == 0 for g in cp.GROUPS)
    assert abs(res.summary["cumulative_gap_pct"]) < 1e-9
    assert isinstance(res.summary["tracking_error_pct"], float) and res.summary["tracking_error_pct"] < 1e-9


def test_default_period_starts_on_the_first_decision_day(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path)
    res = cp.compare_paper_backtest(cfg, root=tmp_path, signal_functions=ALWAYS_ON)
    assert res.start == START and res.end == END and res.judgement == cp.IN_LINE


# ---------------------------------------------------------------------------------------- the six groups
def test_group1_fill_with_exact_bps(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path, fill_bps={("core", "ENG"): 10.0})
    res = run(tmp_path, cfg)
    pair = res.pairs[res.pairs["ticker"] == "ENG"].iloc[0]
    assert pair["entry_bps"] == pytest.approx(10.0, abs=1e-6) and pair["group"] == "FILL"
    cases, fx = effect(res, "FILL")
    assert cases == 1 and fx < 0       # a higher entry price lowers the profit
    assert res.judgement == cp.IN_LINE  # 10 bps is below the 15 bps threshold


def test_fill_above_threshold_is_to_watch(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path, fill_bps={("core", "ENG"): 40.0})
    res = run(tmp_path, cfg)
    assert res.judgement == cp.TO_WATCH and any("bps" in r for r in res.reasons)


def test_group2_timing_exit_one_day_later(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path, late_exit={("core", "ENG")})
    res = run(tmp_path, cfg)
    pair = res.pairs[res.pairs["ticker"] == "ENG"].iloc[0]
    assert pair["group"] == "TIMING" and pair["exit_date_real"] > pair["exit_date_bt"]
    assert effect(res, "TIMING")[0] == 1


def test_group3_data_bar_changed_in_operational_data(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path, extra_real=True)
    # the journal remembers the close seen at the time; the operational bar of that signal day is revised now
    df = DATA["U1"].copy()
    df.loc[pd.Timestamp("2003-01-07"), "close"] = float(df.loc[pd.Timestamp("2003-01-07"), "close"]) * 1.2
    save_operational(df, "U1", tmp_path)
    jr_rows = jr.read_journal(tmp_path)
    assert (jr_rows["client_order_id"] == "x-in").any()
    res = run(tmp_path, cfg)
    row = res.unmatched[res.unmatched["ticker"] == "U1"]
    row = row[row["side"] == "paper only"]
    assert len(row) == 1 and row.iloc[0]["group"] == "DATA" and "now" in row.iloc[0]["cause"]


def test_group4_rounding_quantity_difference(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path, qty_delta={("core", "ENG"): -5})
    res = run(tmp_path, cfg)
    pair = res.pairs[res.pairs["ticker"] == "ENG"].iloc[0]
    assert pair["qty_diff"] == -5 and pair["group"] == "ROUNDING"
    assert effect(res, "ROUNDING")[0] == 1 and effect(res, "FILL")[0] == 0


def test_group5_limits_trade_missing_with_reconciliation_block_in_the_log(tmp_path: Path) -> None:
    cfg, bt = make_world(tmp_path, drop={("core", "SAF")})
    saf = bt[bt["ticker"] == "SAF"].iloc[0]
    day = pd.Timestamp(saf.entry_date).date().isoformat()
    log = tmp_path / "logs" / "events.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"time_utc": f"{day}T08:00:00+00:00", "level": "CRITICAL", "code": "MOR_04_RECONCILE",
                               "message": "reconciliation in BLOCK: synthetic"}) + "\n", encoding="utf-8")
    res = run(tmp_path, cfg)
    row = res.unmatched[res.unmatched["ticker"] == "SAF"].iloc[0]
    assert row["side"] == "backtest only" and row["group"] == "LIMITS" and "reconciliation" in row["cause"]
    assert effect(res, "LIMITS")[0] == 1 and res.judgement != cp.NOT_EXPLAINED or effect(res, "UNCLEAR RULES")[0] == 0


def test_group6_unclear_rules_and_not_explained(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path, drop={("core", "SAF")})
    res = run(tmp_path, cfg)          # no log at all: no cause can be found
    row = res.unmatched[res.unmatched["ticker"] == "SAF"].iloc[0]
    assert row["group"] == "UNCLEAR RULES" and effect(res, "UNCLEAR RULES")[0] == 1
    assert res.judgement == cp.NOT_EXPLAINED


def test_paper_trade_without_backtest_counterpart_and_no_cause_is_unclear(tmp_path: Path) -> None:
    res = run(tmp_path, make_world(tmp_path, extra_real=True)[0])
    row = res.unmatched[res.unmatched["side"] == "paper only"].iloc[0]
    assert row["group"] == "UNCLEAR RULES" and res.judgement == cp.NOT_EXPLAINED


# ---------------------------------------------------------------------------------------- measures and rules
def test_end_of_test_trades_are_excluded(tmp_path: Path) -> None:
    res = run(tmp_path, make_world(tmp_path)[0])
    assert res.summary["backtest_only"] == 0     # the open s1 and ENG trades are closed by the test, not by the system


def test_dates_are_normalised_to_text(tmp_path: Path) -> None:
    res = run(tmp_path, make_world(tmp_path)[0])
    assert res.summary["matched"] == 2           # timestamps against text would have matched nothing
    assert all(len(str(d)) == 10 for d in res.pairs["entry_date_bt"])


def test_tracking_error_not_computable_with_few_sessions(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path)
    short = cp.compare_paper_backtest(cfg, START, "2002-06-20", root=tmp_path, signal_functions=ALWAYS_ON)
    assert short.summary["tracking_error_pct"] == "not computable: too few data"


def test_overlap_with_the_lock_window_is_warned(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path)
    ledger = tmp_path / cfg["settings"]["lock"]["ledger_path"]
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(json.dumps({"type": "request", "decision_id": "d1", "token_sha256": "t",
                                  "date_utc": "2003-01-01T10:00:00+00:00"}) + "\n", encoding="utf-8")
    assert cp.OVERLAP_WARNING in run(tmp_path, cfg).warnings
    ledger.unlink()
    assert cp.OVERLAP_WARNING not in run(tmp_path, cfg).warnings


def test_gap_above_threshold_not_explained_by_groups(tmp_path: Path) -> None:
    cfg, _ = make_world(tmp_path)
    snaps = pd.read_csv(sn.snapshots_path(tmp_path))
    snaps.loc[snaps.index[len(snaps) // 2:], "equity"] *= 0.9   # SYNTHETIC: paper loses 10 % no group explains
    snaps.to_csv(sn.snapshots_path(tmp_path), index=False)
    res = run(tmp_path, cfg)
    assert res.judgement == cp.NOT_EXPLAINED and res.summary["cumulative_gap_pct"] < -2


def test_no_paper_data_yet(tmp_path: Path) -> None:
    for t, df in DATA.items():
        save_operational(df, t, tmp_path)
    res = cp.compare_paper_backtest(cfg_for(tmp_path), root=tmp_path, signal_functions=ALWAYS_ON)
    assert res.start is None and res.judgement == cp.TO_WATCH and "no paper trade yet" in res.reasons[0]


def test_acceptance_guard_is_called(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    from tsystem.backtest.acceptance import BacktesterNotValidated
    with pytest.raises(BacktesterNotValidated):
        cp.compare_paper_backtest(cfg_for(tmp_path), root=tmp_path)


def test_script_writes_csv_and_html(tmp_path: Path) -> None:
    import compare_paper_backtest as script
    cfg, _ = make_world(tmp_path, fill_bps={("core", "ENG"): 10.0})
    shutil.copytree(ROOT / "config", tmp_path / "config")
    import yaml   # the copied configuration gets the synthetic account of the test (core and sleeve active)
    (tmp_path / "config" / "strategies.yaml").write_text(yaml.safe_dump(cfg["strategies"]), encoding="utf-8")
    (tmp_path / "config" / "settings.yaml").write_text(yaml.safe_dump(cfg["settings"]), encoding="utf-8")
    assert script.main(["--start", START, "--end", END], root=tmp_path, signal_functions=ALWAYS_ON) == 0
    html = (tmp_path / "reports" / f"compare_{END}.html").read_text(encoding="utf-8")
    assert "Six groups" in html and "Trade by trade" in html and "Judgement" in html and "<script" not in html
    csv = pd.read_csv(tmp_path / "reports" / f"compare_{END}.csv")
    assert {"group", "cause", "entry_bps"} <= set(csv.columns)


def test_script_without_paper_data_exits_2(tmp_path: Path) -> None:
    import compare_paper_backtest as script
    shutil.copytree(ROOT / "config", tmp_path / "config")
    for t, df in DATA.items():
        save_operational(df, t, tmp_path)
    assert script.main([], root=tmp_path, signal_functions=ALWAYS_ON) == 2
