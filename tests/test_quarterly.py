"""Tests of the quarterly review (prompt 17.4).

All data are SYNTHETIC and declared as such: daily profits of invented candidates (known mean plus noise), trades in
blocks of 5 days. «good»: positive mean; «fading»: positive until the date D, strongly negative afterwards; «bad»: negative.
The operational data of the real system are never read; the lock window is never opened.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import quarterly_review as qr  # noqa: E402
from tsystem.config.config import load_config  # noqa: E402
from tsystem.learning import kill_lines as kl  # noqa: E402

INDEX = pd.bdate_range("2015-01-01", periods=1500)
D = INDEX[1000]
NOW = datetime(2021, 1, 15, 12, tzinfo=timezone.utc)

STRATEGIES = """core:
  engine: null
  safe: null
  state: candidate
sleeves:
""" + "".join(f"""  - id: {sid}
    type: dip_buy
    tickers: []
    params: {{rsi_period: 2, entry_below: 10, exit_above: 70, trend_sma: 200, max_hold_days: 10}}
    stop_pct: 5
    enabled: true
    state: {state}
""" for sid, state in (("good", "active"), ("fading", "observation"), ("bad", "review"), ("other", "candidate")))


def trades_from(pnl: pd.Series) -> pd.DataFrame:
    blocks = np.arange(len(pnl)) // 5
    g = pnl.groupby(blocks)
    return pd.DataFrame({"exit_date": [pnl.index[i[-1]] for i in g.indices.values()], "net_profit": g.sum().to_numpy()})


def synthetic() -> tuple[pd.DataFrame, dict, dict, dict]:
    spec = {"good@T1": (250.0, 250.0, 1), "good2@T2": (200.0, 200.0, 2), "fading@T3": (260.0, -900.0, 3),
            "bad@T4": (-250.0, -250.0, 4)}
    pnl, trades = {}, {}
    for name, (before, after, seed) in spec.items():
        rng = np.random.default_rng(seed)
        mean = np.where(INDEX <= D, before, after)
        pnl[name] = pd.Series(mean + rng.normal(0, 200.0, len(INDEX)), index=INDEX)
        trades[name] = trades_from(pnl[name])
    tickers = {k: k.split("@")[1] for k in spec}
    strategy_of = {"good@T1": "good", "good2@T2": "good", "fading@T3": "fading", "bad@T4": "bad"}
    return pd.DataFrame(pnl), trades, tickers, strategy_of


@pytest.fixture()
def cfg() -> dict:
    c = copy.deepcopy(load_config(ROOT))
    c["settings"]["windows"].update(selection_start=str(INDEX[0].date()), selection_end=str(INDEX[-1].date()))
    return c


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "config" / "strategies.yaml").write_text(STRATEGIES, encoding="utf-8")
    return tmp_path


def status_of(cfg, tracked=("good", "fading", "bad", "other"), as_of=None) -> dict:
    pnl, trades, tickers, strategy_of = synthetic()
    return qr.reselect_status(cfg, pnl, trades, tickers, None, strategy_of, list(tracked), as_of)


# ---------------------------------------------------------------- the calendar of quarters

def test_quarter_ends_are_complete_quarters_after_the_minimum_history(cfg):
    dates = qr.quarter_ends(INDEX, cfg)
    assert dates and all(d in INDEX for d in dates)
    assert dates[0] >= INDEX[0] + pd.DateOffset(months=cfg["settings"]["reselect"]["min_history_months"])
    assert all(d.month in (3, 6, 9, 12) for d in dates) and dates == sorted(dates)
    assert dates[-1] <= INDEX[-1]


def test_a_running_quarter_is_never_used(cfg):
    cut = INDEX[INDEX <= pd.Timestamp("2019-05-15")]
    assert qr.quarter_ends(cut, cfg)[-1] == pd.Timestamp("2019-03-29")      # 2019-03-31 is a Sunday: last trading day
    assert qr.quarter_ends(INDEX, cfg, as_of=pd.Timestamp("2019-05-15"))[-1] == pd.Timestamp("2019-03-29")


def test_no_quarter_with_too_short_a_history(cfg):
    assert qr.quarter_ends(INDEX[:200], cfg) == [] and qr.quarter_ends(INDEX[:0], cfg) == []


def test_consecutive_excluded_quarters_count_backwards():
    assert qr.trailing_excluded([True, False, False]) == 2
    assert qr.trailing_excluded([False, False, True]) == 0
    assert qr.trailing_excluded([False, True, False, False, False]) == 3
    assert qr.trailing_excluded([]) == 0


# ---------------------------------------------------------------- the status of the reselection

def test_status_has_the_expected_fields_for_every_satellite(cfg):
    out = status_of(cfg)
    assert out["status"] == "ok" and out["schema"] == 1 and out["as_of"] == out["quarter_ends"][-1]
    assert set(out["satellites"]) == {"good", "fading", "bad", "other"}
    for sid in ("good", "fading", "bad"):
        e = out["satellites"][sid]
        assert set(e) >= {"still_selected", "consecutive_excluded_quarters", "quarters_evaluated", "history"}
        assert isinstance(e["still_selected"], bool) and e["quarters_evaluated"] == len(out["quarter_ends"])
        assert list(e["history"]) == out["quarter_ends"]
    assert "consecutive_excluded_quarters" not in out["satellites"]["other"]      # no candidate card: not available
    assert out["satellites"]["other"]["still_selected"] is None and "not available" in out["satellites"]["other"]["note"]


def test_a_good_sleeve_stays_selected_and_a_bad_one_is_excluded(cfg):
    out = status_of(cfg)["satellites"]
    assert out["good"]["still_selected"] is True and out["good"]["consecutive_excluded_quarters"] == 0
    assert out["bad"]["still_selected"] is False
    assert out["bad"]["consecutive_excluded_quarters"] == out["bad"]["quarters_evaluated"]


def test_a_fading_sleeve_counts_its_consecutive_excluded_quarters(cfg):
    e = status_of(cfg)["satellites"]["fading"]
    flags = list(e["history"].values())
    assert flags[0] is True and flags[-1] is False                 # chosen while it was good, excluded after the collapse
    expected = 0
    for f in reversed(flags):
        if f:
            break
        expected += 1
    assert e["consecutive_excluded_quarters"] == expected >= 2


def test_future_data_does_not_change_past_quarters(cfg):
    """Poison test: cutting the data at an earlier quarter gives exactly the same history up to that quarter."""
    pnl, trades, tickers, strategy_of = synthetic()
    full = qr.reselect_status(cfg, pnl, trades, tickers, None, strategy_of, ["good", "fading", "bad"])
    cut_date = pd.Timestamp(full["quarter_ends"][len(full["quarter_ends"]) // 2])
    cut = qr.reselect_status(cfg, pnl.loc[:cut_date], trades, tickers, None, strategy_of, ["good", "fading", "bad"])
    for sid in ("good", "fading", "bad"):
        assert {d: v for d, v in full["satellites"][sid]["history"].items() if d <= cut["as_of"]} == cut["satellites"][sid]["history"]
    again = qr.reselect_status(cfg, pnl, trades, tickers, None, strategy_of, ["good", "fading", "bad"])
    assert again == full                                           # same data, same result


def test_not_available_without_enough_data(cfg):
    pnl, trades, tickers, strategy_of = synthetic()
    out = qr.reselect_status(cfg, pnl.iloc[:150], trades, tickers, None, strategy_of, ["good"])
    assert out["status"] == "not available" and out["satellites"] == {} and "minimum history" in out["reason"]


# ---------------------------------------------------------------- the script

def test_script_writes_both_files_and_17_1_reads_them(root, capsys):
    pnl, trades, tickers, strategy_of = synthetic()
    cfg = load_config(root)
    cfg["settings"]["windows"].update(selection_start=str(INDEX[0].date()), selection_end=str(INDEX[-1].date()))
    (root / "config" / "settings.yaml").write_text(
        (ROOT / "config" / "settings.yaml").read_text(encoding="utf-8").replace('selection_start: "2021-01-01"', f'selection_start: "{INDEX[0].date()}"')
        .replace('selection_end: "2024-12-31"', f'selection_end: "{INDEX[-1].date()}"'), encoding="utf-8")
    code = qr.main(["--as-of", "2020-12-31"], root=root, now=NOW, build=lambda *_: (pnl, trades, tickers, strategy_of, None))
    assert code == 0
    status = json.loads((root / "reports" / "reselect_status.json").read_text(encoding="utf-8"))
    quarterly = json.loads((root / "reports" / "quarterly_input.json").read_text(encoding="utf-8"))
    assert status["status"] == "ok" and set(status["satellites"]) == {"good", "fading", "bad"}
    assert quarterly["quarter"] == ["2020-10-01", "2020-12-31"] and "components" in quarterly
    seen = kl.read_reselect(root)                                  # the reader of prompt 17.1 gets the same entries
    assert seen["bad"]["consecutive_excluded_quarters"] == status["satellites"]["bad"]["consecutive_excluded_quarters"]
    assert "Reselection status: ok" in capsys.readouterr().out


def test_script_without_data_says_not_available_and_17_1_does_not_guess(root, capsys):
    code = qr.main([], root=root, now=NOW)                          # the default builder finds no operational data
    assert code == 0
    status = json.loads((root / "reports" / "reselect_status.json").read_text(encoding="utf-8"))
    assert status["status"] == "not available" and status["satellites"] == {} and status["reason"]
    assert kl.read_reselect(root) == {}                             # no entries: the reason «reselection» stays «not available»
    quarterly = json.loads((root / "reports" / "quarterly_input.json").read_text(encoding="utf-8"))
    assert "not available" in str(quarterly["comparison_paper_vs_backtest"])
    assert "not available" in capsys.readouterr().out


def test_quarterly_metrics_use_the_journal_and_flag_missing_pieces(root):
    out = qr.quarter_metrics(load_config(root), root, datetime(2020, 11, 20).date())
    assert out["quarter"] == ["2020-10-01", "2020-12-31"] and out["schema"] == 1
    for name, row in out["components"].items():
        assert row["trades_closed_in_quarter"] == 0 and row["quarter_return_pct"] is None
        assert row["distance_to_threshold_points"] is None


def test_script_never_opens_the_lock_window_or_env(monkeypatch, root):
    from tsystem.data import store
    monkeypatch.setattr(store, "load_lock", lambda *a, **k: (_ for _ in ()).throw(AssertionError("lock window read")))
    pnl, trades, tickers, strategy_of = synthetic()
    qr.main(["--as-of", "2020-12-31"], root=root, now=NOW, build=lambda *_: (pnl, trades, tickers, strategy_of, None))
    source = (ROOT / "scripts" / "quarterly_review.py").read_text(encoding="utf-8")
    assert "load_lock" not in source and ".env" not in source and "dotenv" not in source


def test_the_script_changes_nothing_but_its_two_reports(root):
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    qr.main([], root=root, now=NOW)
    after = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert {k for k in after if k not in before or after[k] != before[k]} == {
        Path("reports/reselect_status.json"), Path("reports/quarterly_input.json")}


# ---------------------------------------------------------------- the documents

def test_reviews_document_and_skill_are_complete():
    doc = (ROOT / "docs" / "REVIEWS.md").read_text(encoding="utf-8")
    for needle in ("weekly", "monthly", "quarterly", "docs/reviews/<date>-", "no changes during the review",
                   "propose_change.py", "17.3", "quarterly_review.py", "lock window", ".env"):
        assert needle in doc, needle
    skill = (ROOT / ".claude" / "skills" / "system-review" / "SKILL.md").read_text(encoding="utf-8")
    assert skill.startswith("---\nname: system-review\n") and "Read-only review of the paper trading system" in skill
    for needle in ("docs/reviews/", "Not to do", ".env", "lock window", "no criterion: do not propose changes", "Limits"):
        assert needle in skill, needle
