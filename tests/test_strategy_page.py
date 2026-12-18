"""Tests of the Strategies page (data, command) and of scripts/run_strategy.py. Prices are SYNTHETIC."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import run_strategy as rs  # noqa: E402
from tsystem.data.store import save_processed  # noqa: E402
from tsystem.strategies import plugins as pl  # noqa: E402
from tsystem.web import commands as cm  # noqa: E402
from tsystem.web import data as web_data  # noqa: E402


def make_project(tmp_path: Path, demos: tuple[str, ...] = ("demo_rsi2_dip",)) -> Path:
    root = tmp_path / "proj"
    shutil.copytree(ROOT / "config", root / "config")
    for d in demos:
        shutil.copytree(ROOT / "strategies" / d, root / "strategies" / d)
    (root / "docs").mkdir()
    (root / "state").mkdir()
    # SYNTHETIC prices from 2019 to 2025: they cover the warm-up, the selection window and a bit of the locked window
    for i, t in enumerate(("SPY", "QQQ")):
        df = pl.synthetic_prices(rows=1500, seed=20 + i)
        df.index = pd.bdate_range("2019-06-03", periods=len(df), name="date")
        save_processed(df, t, root=root)
    return root


def test_strategies_data_lists_demos_and_problems(tmp_path):
    root = make_project(tmp_path, ("demo_rsi2_dip", "demo_breakout_50_20"))
    bad = root / "strategies" / "broken"
    bad.mkdir()
    (bad / "card.yaml").write_text("id: broken\nname: B\ndescription: d\ntickers: [SPY]\n", encoding="utf-8")
    (bad / "strategy.py").write_text("import os\ndef signal(df, params):\n    return df\n", encoding="utf-8")
    out = web_data.strategies(root)
    assert out["count"] == 3 and out["loadable"] == 2
    by_id = {i["id"]: i for i in out["items"]}
    assert by_id["demo_rsi2_dip"]["loadable"] and by_id["demo_rsi2_dip"]["kind"] == "demo"
    assert not by_id["broken"]["loadable"] and any("import of «os»" in p for p in by_id["broken"]["problems"])
    assert "code" not in by_id["broken"] and str(root) not in repr(out)   # no source code, no absolute paths


def test_strategies_data_empty_folder(tmp_path):
    assert web_data.strategies(tmp_path) == {"folder": "strategies", "count": 0, "loadable": 0, "items": []}


def test_the_command_accepts_only_a_plain_id(tmp_path):
    cmd = cm.BY_ID["strategy_backtest"]
    argv, _ = cm.build_argv(cmd, tmp_path, {"id": "demo_rsi2_dip"})
    assert argv[-1] == "--id=demo_rsi2_dip" and Path(argv[1]).parts[-2:] == ("scripts", "run_strategy.py")
    for bad in ("../x", "demo_rsi2_dip; rm x", "Demo", "ab", "x" * 60, "a b c"):
        with pytest.raises(cm.CommandError):
            cm.build_argv(cmd, tmp_path, {"id": bad})
    with pytest.raises(cm.CommandError, match="confirmation"):
        cm.JobManager(tmp_path).start("strategy_backtest", {"id": "demo_rsi2_dip"}, False)


def test_run_strategy_selection_window_only_and_logged(tmp_path, capsys):
    root = make_project(tmp_path)
    assert rs.main(["--id", "demo_rsi2_dip"], root=root) == 0
    out = capsys.readouterr().out
    assert "NOT a validation" in out and "locked window was NOT read" in out
    equity = pd.read_csv(root / "reports" / "strategy_demo_rsi2_dip_equity.csv", index_col=0, parse_dates=True)
    assert equity.index[0] >= pd.Timestamp("2021-01-01") and equity.index[-1] <= pd.Timestamp("2024-12-31")
    assert (root / "reports" / "strategy_demo_rsi2_dip_trades.csv").exists()
    assert (root / "reports" / "strategy_demo_rsi2_dip_metrics.csv").exists()
    log = (root / "docs" / "experiments.csv").read_text(encoding="utf-8")
    assert "backtest of the strategy demo_rsi2_dip (demo)" in log and log.count("\n") == 2


def test_run_strategy_refuses_unknown_and_rejected(tmp_path, capsys):
    root = make_project(tmp_path)
    assert rs.main(["--id", "nope_nope"], root=root) == 1
    assert "No strategy" in capsys.readouterr().out
    folder = root / "strategies" / "demo_rsi2_dip"
    (folder / "strategy.py").write_text((folder / "strategy.py").read_text(encoding="utf-8").replace(
        "close = df[\"close\"]", "close = df[\"close\"].shift(-1)", 1), encoding="utf-8")
    assert rs.main(["--id", "demo_rsi2_dip"], root=root) == 1
    assert "did not pass the checks" in capsys.readouterr().out
    assert not (root / "docs" / "experiments.csv").exists()          # a refused strategy is not a test attempt


def test_run_strategy_missing_data_is_a_clear_error(tmp_path, capsys):
    root = make_project(tmp_path)
    shutil.rmtree(root / "data" / "processed")
    assert rs.main(["--id", "demo_rsi2_dip"], root=root) == 1
    assert "data/processed" in capsys.readouterr().out


def test_registry_state_is_shown_and_the_adopt_and_funnel_commands_are_fixed(tmp_path):
    root = make_project(tmp_path)
    pl.use_root(root)
    try:
        assert web_data.strategies(root)["items"][0]["registry"] is None
        import adopt_strategy
        adopt_strategy.adopt(root, "demo_rsi2_dip")
        item = web_data.strategies(root)["items"][0]
        assert item["registry"] == {"sleeve": "demo_rsi2_dip", "state": "candidate", "enabled": False, "in_sync": True}
        (root / "strategies" / "demo_rsi2_dip" / "strategy.py").write_text(
            (root / "strategies" / "demo_rsi2_dip" / "strategy.py").read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
        assert web_data.strategies(root)["items"][0]["registry"]["in_sync"] is False   # shown, never hidden
        assert "fingerprint" not in repr(web_data.strategies(root)["items"][0]["registry"])
    finally:
        pl.use_root(None)
    by_id = {c.id: c for c in cm.COMMANDS}
    for ident, script, flag in (("strategy_adopt", "scripts/adopt_strategy.py", "--id"), ("strategy_funnel", "scripts/run_funnel.py", "--strategy")):
        c = by_id[ident]
        assert c.script == (script,) and c.level == "write" and c.params[0].flag == flag and c.params[0].pattern
        assert (ROOT / script).is_file()
    assert "NEVER reads the locked window" in by_id["strategy_funnel"].confirm
