"""Tests of the link between the strategies/ folder and the registry/cycle. Prices are SYNTHETIC (invented)."""
from __future__ import annotations

import copy
import importlib.util
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from tsystem.config.config import load_config  # noqa: E402
from tsystem.execution import state as st  # noqa: E402
from tsystem.execution.pipeline import compute_target_weights  # noqa: E402
from tsystem.learning import change_log as cl  # noqa: E402
from tsystem.portfolio.allocation import active_sleeves, assemble_components  # noqa: E402
from tsystem.strategies import plugins as pl  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402
from tsystem.strategies.sleeves import SIGNAL_FUNCTIONS  # noqa: E402

import test_pipeline_consistency as pc  # noqa: E402
from test_plugins import GOOD_CARD, GOOD_CODE  # noqa: E402

spec = importlib.util.spec_from_file_location("adopt_strategy", ROOT / "scripts" / "adopt_strategy.py")
adopt_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adopt_mod)

CARD = {**GOOD_CARD, "id": "mine", "tickers": ["U1"], "params": {"fast": 20}, "stop_pct": 5}


@pytest.fixture()
def project(tmp_path: Path):
    """A temporary project: the shipped config, a strategy folder «mine». Nothing of the real project is touched."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    folder = tmp_path / "strategies" / "mine"
    folder.mkdir(parents=True)
    (folder / "strategy.py").write_text(GOOD_CODE, encoding="utf-8")
    (folder / "card.yaml").write_text(yaml.safe_dump(CARD), encoding="utf-8")
    s = yaml.safe_load((tmp_path / "config" / "settings.yaml").read_text(encoding="utf-8"))
    s["universe"]["sleeve_tickers"] = ["U1"] + list(s["universe"]["sleeve_tickers"])
    (tmp_path / "config" / "settings.yaml").write_text(yaml.safe_dump(s, sort_keys=False), encoding="utf-8")
    pl.use_root(tmp_path)
    yield tmp_path
    pl.use_root(None)


def switch_on(root: Path) -> None:
    """Switches ON only the sleeve «mine» (the book's example sleeves stay off)."""
    path = root / "config" / "strategies.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for s in data["sleeves"]:
        if s["id"] == "mine":
            s.update(enabled=True, state="active")
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_adopt_writes_an_off_candidate_with_the_fingerprint(project: Path) -> None:
    done = adopt_mod.adopt(project, "mine")
    cfg = load_config(project)
    sleeve = next(s for s in cfg["strategies"]["sleeves"] if s["id"] == "mine")
    assert sleeve["type"] == "custom:mine" and sleeve["enabled"] is False and sleeve["state"] == "candidate"
    assert sleeve["code_fingerprint"] == done["fingerprint"] == pl.fingerprint(project / "strategies" / "mine")
    assert sleeve["tickers"] == ["U1"] and sleeve["params"] == {"fast": 20} and sleeve["stop_pct"] == 5
    assert active_sleeves(cfg) == []                         # a candidate that is off does not enter the account
    assert "# EXAMPLE CARDS" in (project / "config" / "strategies.yaml").read_text(encoding="utf-8")  # comments kept
    with pytest.raises(adopt_mod.AdoptError, match="already in the registry"):
        adopt_mod.adopt(project, "mine")


def test_adopt_refuses_bad_folders_and_restores_the_file_on_error(project: Path) -> None:
    (project / "strategies" / "mine" / "strategy.py").write_text("import os\n", encoding="utf-8")
    with pytest.raises(adopt_mod.AdoptError, match="did not pass"):
        adopt_mod.adopt(project, "mine")
    (project / "strategies" / "mine" / "strategy.py").write_text(GOOD_CODE, encoding="utf-8")
    before = (project / "config" / "strategies.yaml").read_text(encoding="utf-8")
    with pytest.raises(RegistryError, match="outside the universe"):
        adopt_mod.adopt(project, "mine", tickers=["ZZZ"])
    assert (project / "config" / "strategies.yaml").read_text(encoding="utf-8") == before
    with pytest.raises(pl.PluginError):
        adopt_mod.adopt(project, "Bad Id")


def test_once_change_control_is_active_adoption_needs_a_configuration_proposal(project: Path) -> None:
    from datetime import date
    cl.record_baseline(project, date(2026, 1, 5))
    with pytest.raises(adopt_mod.AdoptError, match="must be traced"):
        adopt_mod.adopt(project, "mine")
    cfg = load_config(project)
    wrong = cl.create_proposal(cfg, project, date(2026, 1, 6), change_type="state", component="core", new_state="out",
                               description="x", reason="y", criterion_kind="threshold", criterion_ref="r")
    with pytest.raises(adopt_mod.AdoptError, match="«configuration» proposal"):
        adopt_mod.adopt(project, "mine", change=wrong["id"])
    ok = cl.create_proposal(cfg, project, date(2026, 1, 6), change_type="configuration", component="mine",
                            description="adopt mine as a candidate", reason="new idea", criterion_kind="technical error",
                            criterion_ref="r", evidence="e")
    adopt_mod.adopt(project, "mine", change=ok["id"])
    assert cl.drift_status(project)[0] == "drift"           # the edit is now waiting to be registered, never silent


def test_a_switched_on_custom_sleeve_enters_the_account_and_uses_the_folder_code(project: Path) -> None:
    adopt_mod.adopt(project, "mine")
    switch_on(project)
    cfg = load_config(project)
    assert [s["id"] for s in active_sleeves(cfg)] == ["mine"]
    function = SIGNAL_FUNCTIONS["custom:mine"]
    expected = pl.get_plugin("mine", project).signal_function()(pc.DATA["U1"], {"fast": 20})
    pd.testing.assert_frame_equal(function(pc.DATA["U1"], {"fast": 20}), expected)   # the same rules as the folder
    assert "custom:mine" in SIGNAL_FUNCTIONS and "custom:nope" not in SIGNAL_FUNCTIONS


def test_backtest_and_paper_use_the_same_weights_for_a_custom_sleeve(project: Path) -> None:
    adopt_mod.adopt(project, "mine")
    switch_on(project)
    cfg = copy.deepcopy(pc.build_cfg())
    cfg["strategies"]["sleeves"] = load_config(project)["strategies"]["sleeves"]
    components, _ = assemble_components(cfg, pc.DATA)
    from tsystem.portfolio.account import _requested
    seen = 0
    for day in pc.sample_dates(12):
        backtest = _requested(components, day)
        result = compute_target_weights(day, pc.DATA, st.empty_state(), pc.EQUITY_STATE, cfg)
        for t, w in backtest["sleeves"]["mine"].items():
            assert result.requested["sleeves"]["mine"][t] == pytest.approx(0.0 if pd.isna(w) else w, abs=1e-12)
            seen += result.requested["sleeves"]["mine"][t] > 0
    assert seen > 0                                          # not a trivial comparison: the sleeve did ask for a position


def test_changed_files_are_refused_while_switched_on_but_not_while_off(project: Path) -> None:
    adopt_mod.adopt(project, "mine")
    code = project / "strategies" / "mine" / "strategy.py"
    code.write_text(GOOD_CODE + "\n# one more comment\n", encoding="utf-8")
    load_strategies(load_config(project))                    # off: nothing can trade, the system keeps loading
    switch_on(project)
    with pytest.raises(RegistryError, match="NEW strategy"):
        load_strategies(load_config(project))
    code.write_text(GOOD_CODE, encoding="utf-8")             # back to the adopted files: accepted again
    assert load_strategies(load_config(project))[1][-1].info["enabled"] is True


def test_missing_folder_or_failed_checks_or_no_fingerprint_stop_the_sleeve(project: Path) -> None:
    adopt_mod.adopt(project, "mine")
    switch_on(project)
    shutil.rmtree(project / "strategies" / "mine")
    with pytest.raises(RegistryError, match="does not exist"):
        load_strategies(load_config(project))
    path = project / "config" / "strategies.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text("\n".join(l for l in text.splitlines() if "code_fingerprint" not in l) + "\n", encoding="utf-8")
    with pytest.raises(RegistryError, match="code_fingerprint"):
        load_strategies(load_config(project))


def test_non_numeric_params_and_invalid_ids_are_refused(project: Path) -> None:
    adopt_mod.adopt(project, "mine")
    path = project / "config" / "strategies.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("fast: 20", "fast: twenty"), encoding="utf-8")
    with pytest.raises(RegistryError, match="must be a number"):
        load_strategies(load_config(project))
    path.write_text(path.read_text(encoding="utf-8").replace("fast: twenty", "fast: 20").replace("custom:mine", "custom:Bad Id"),
                    encoding="utf-8")
    with pytest.raises(RegistryError, match="valid strategy folder"):
        load_strategies(load_config(project))


def test_the_script_runs_end_to_end(project: Path, capsys) -> None:
    assert adopt_mod.main(["--id", "mine"], root=project) == 0
    assert "CANDIDATE" in capsys.readouterr().out
    assert adopt_mod.main(["--id", "mine"], root=project) == 1
    assert "already in the registry" in capsys.readouterr().out
    assert adopt_mod.main(["--id", "nothere"], root=project) == 1
