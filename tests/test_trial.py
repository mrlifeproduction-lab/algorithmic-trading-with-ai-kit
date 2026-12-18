"""Tests of the paper trial (the short road to the PAPER account). Prices and files are SYNTHETIC (invented)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import trading_mode as tm  # noqa: E402
from tsystem.learning import change_log as cl  # noqa: E402
from tsystem.strategies import plugins as pl  # noqa: E402
from tsystem.strategies import trial  # noqa: E402
from tsystem.strategies.registry import load_strategies  # noqa: E402
from tsystem.web import commands as cm  # noqa: E402

from test_plugins import GOOD_CARD, GOOD_CODE  # noqa: E402

spec = importlib.util.spec_from_file_location("adopt_strategy", ROOT / "scripts" / "adopt_strategy.py")
adopt_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adopt_mod)
spec = importlib.util.spec_from_file_location("start_trial", ROOT / "scripts" / "start_trial.py")
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

TODAY = date(2026, 12, 18)
CARD = {**GOOD_CARD, "id": "mine", "tickers": ["U1"], "params": {"fast": 20}, "stop_pct": 5}


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A temporary project with the strategy «mine» ADOPTED (candidate, off), the funnel admitted, the data present."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    folder = tmp_path / "strategies" / "mine"
    folder.mkdir(parents=True)
    (folder / "strategy.py").write_text(GOOD_CODE, encoding="utf-8")
    (folder / "card.yaml").write_text(yaml.safe_dump(CARD), encoding="utf-8")
    s = yaml.safe_load((tmp_path / "config" / "settings.yaml").read_text(encoding="utf-8"))
    s["universe"]["sleeve_tickers"] = ["U1"] + list(s["universe"]["sleeve_tickers"])
    (tmp_path / "config" / "settings.yaml").write_text(yaml.safe_dump(s, sort_keys=False), encoding="utf-8")
    pl.use_root(tmp_path)
    monkeypatch.setattr("tsystem.backtest.acceptance.require_validated_backtester", lambda root=None: None)
    adopt_mod.adopt(tmp_path, "mine")
    write_funnel(tmp_path, "admitted to the funnel")
    (tmp_path / "data" / "processed").mkdir(parents=True)
    (tmp_path / "data" / "processed" / "U1.csv").write_text("date,close\n", encoding="utf-8")
    yield tmp_path
    pl.use_root(None)


def write_funnel(root: Path, outcome: str) -> None:
    (root / "reports").mkdir(exist_ok=True)
    (root / "reports" / "funnel_mine.json").write_text(
        json.dumps({"strategy": "mine", "date": "2026-12-18", "outcome": outcome, "gates": []}), encoding="utf-8")


def sleeve(root: Path) -> dict:
    return next(s for s in yaml.safe_load((root / "config" / "strategies.yaml").read_text(encoding="utf-8"))["sleeves"]
                if s["id"] == "mine")


def test_start_puts_the_strategy_on_trial_and_registers_it(project: Path) -> None:
    out = trial.start_trial(project, "mine", TODAY)
    assert out["state"] == "observation" and out["enabled"] is True
    assert sleeve(project)["state"] == "observation" and sleeve(project)["enabled"] is True
    assert trial.on_trial(load_config(project)) == ["mine"]
    log = (project / "docs" / "change_log.md").read_text(encoding="utf-8")
    assert "paper trial started: mine" in log and "locked window NOT read" in log


def test_the_trial_is_refused_until_every_condition_holds(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_funnel(project, "rejected")
    with pytest.raises(trial.TrialError, match="funnel has not admitted"):
        trial.start_trial(project, "mine", TODAY)
    (project / "reports" / "funnel_mine.json").unlink()
    with pytest.raises(trial.TrialError, match="funnel has not admitted"):
        trial.start_trial(project, "mine", TODAY)
    write_funnel(project, "admitted to the funnel")
    (project / "data" / "processed" / "U1.csv").unlink()
    with pytest.raises(trial.TrialError, match="No prepared data for U1"):
        trial.start_trial(project, "mine", TODAY)
    (project / "data" / "processed" / "U1.csv").write_text("date,close\n", encoding="utf-8")

    def not_validated(root=None):
        from tsystem.backtest.acceptance import BacktesterNotValidated
        raise BacktesterNotValidated("acceptance missing")
    monkeypatch.setattr("tsystem.backtest.acceptance.require_validated_backtester", not_validated)
    with pytest.raises(trial.TrialError, match="acceptance missing"):
        trial.start_trial(project, "mine", TODAY)
    assert sleeve(project)["state"] == "candidate" and sleeve(project)["enabled"] is False     # nothing was touched


def test_refused_if_the_files_changed_after_the_adoption(project: Path) -> None:
    (project / "strategies" / "mine" / "strategy.py").write_text(GOOD_CODE + "\n# changed\n", encoding="utf-8")
    with pytest.raises(trial.TrialError, match="changed after"):
        trial.start_trial(project, "mine", TODAY)
    assert sleeve(project)["enabled"] is False


def test_refused_when_not_a_candidate_that_is_off_or_not_in_the_registry(project: Path) -> None:
    trial.start_trial(project, "mine", TODAY)
    with pytest.raises(trial.TrialError, match="only a candidate"):
        trial.start_trial(project, "mine", TODAY)
    with pytest.raises(trial.TrialError, match="not in the registry"):
        trial.start_trial(project, "nothing_here", TODAY)


def test_stop_goes_back_to_candidate_off(project: Path) -> None:
    with pytest.raises(trial.TrialError, match="not on trial"):
        trial.stop_trial(project, "mine", TODAY)
    trial.start_trial(project, "mine", TODAY)
    out = trial.stop_trial(project, "mine", TODAY)
    assert out == {"id": "mine", "state": "candidate", "enabled": False}
    assert sleeve(project)["state"] == "candidate" and sleeve(project)["enabled"] is False
    assert trial.on_trial(load_config(project)) == []


def test_with_change_control_active_the_trial_keeps_the_drift_detector_quiet(project: Path) -> None:
    cl.record_baseline(project, TODAY)
    assert cl.drift_status(project)[0] == "ok"
    trial.start_trial(project, "mine", TODAY)
    assert cl.drift_status(project)[0] == "ok"                       # recorded: no drift alarm
    entries = cl.load_entries(project)
    assert [e["kind"] for e in entries[-2:]] == ["proposal", "applied"] and entries[-1]["trial"] is True
    assert cl.status_of(entries[-1]["id"], project) == "applied"
    with pytest.raises(cl.ChangeError, match="paper trial"):
        cl.restore(load_config(project), project, entries[-1]["id"], cl.restore_phrase(entries[-1]["id"]), TODAY)
    trial.stop_trial(project, "mine", TODAY)
    assert cl.drift_status(project)[0] == "ok"


def test_without_change_control_nothing_is_written_in_the_change_record(project: Path) -> None:
    trial.start_trial(project, "mine", TODAY)
    assert not (project / "state" / "changes.json").exists()


def test_live_is_closed_while_a_strategy_is_only_on_trial(project: Path) -> None:
    ok, why = tm.no_strategy_on_trial(project)
    assert ok and why == "none"
    trial.start_trial(project, "mine", TODAY)
    ok, why = tm.no_strategy_on_trial(project)
    assert not ok and "mine" in why and "locked window" in why
    names = {c["id"]: c["ok"] for c in tm.conditions(project)}
    assert names["no_trial"] is False
    trial.stop_trial(project, "mine", TODAY)
    assert tm.no_strategy_on_trial(project)[0] is True


def test_live_stays_closed_when_the_registry_cannot_be_read(tmp_path: Path) -> None:
    ok, why = tm.no_strategy_on_trial(tmp_path)                      # no config folder at all
    assert not ok and "live stays closed" in why


def test_script_exit_codes_and_messages(project: Path, capsys: pytest.CaptureFixture) -> None:
    assert script.main(["--id", "mine"], root=project) == 0
    assert "ON TRIAL on the PAPER account" in capsys.readouterr().out
    assert script.main(["--id", "mine"], root=project) == 1
    assert "REFUSED" in capsys.readouterr().out
    assert script.main(["--id", "mine", "--stop"], root=project) == 0
    assert "off trial" in capsys.readouterr().out


def test_the_commands_are_in_the_fixed_list_and_take_only_a_strategy_id() -> None:
    ids = {c.id: c for c in cm.COMMANDS}
    assert ids["strategy_trial"].script == ("scripts/start_trial.py",)
    assert ids["strategy_trial_stop"].script == ("scripts/start_trial.py", "--stop")
    for name in ("strategy_trial", "strategy_trial_stop"):
        assert [p.name for p in ids[name].params] == ["id"] and ids[name].confirm
    assert "locked window" in ids["strategy_trial"].confirm


def test_the_strategy_page_data_tells_whether_the_funnel_admitted_it(project: Path) -> None:
    from tsystem.web import data
    item = next(i for i in data.strategies(project)["items"] if i["id"] == "mine")
    assert item["funnel"]["admitted"] is True and item["registry"]["state"] == "candidate"
    write_funnel(project, "rejected (exit at G1)")
    item = next(i for i in data.strategies(project)["items"] if i["id"] == "mine")
    assert item["funnel"]["admitted"] is False
    assert load_strategies(load_config(project))
