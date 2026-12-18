"""Tests of the indicators/ folder, the Indicators catalog and the link with strategies. Prices are SYNTHETIC (invented)."""
from __future__ import annotations

import hashlib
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
from tsystem.signals import library  # noqa: E402
from tsystem.signals.catalog import BUILTIN, builtin_indicators  # noqa: E402
from tsystem.strategies import custom_indicators as ci  # noqa: E402
from tsystem.strategies import plugins as pl  # noqa: E402
from tsystem.strategies.registry import RegistryError, load_strategies  # noqa: E402
from tsystem.web import data as web_data  # noqa: E402

import test_pipeline_consistency as pc  # noqa: E402

spec = importlib.util.spec_from_file_location("adopt_strategy", ROOT / "scripts" / "adopt_strategy.py")
adopt_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adopt_mod)

CARD = {"id": "my_ind", "name": "My indicator", "description": "Distance of the close from its average.",
        "kind": "user", "category": "trend", "params": {"n": 10}, "outputs": []}
CODE = '''from __future__ import annotations

import pandas as pd


def compute(df, params):
    n = int(params["n"])
    return df["close"] / df["close"].rolling(n, min_periods=n).mean() - 1.0
'''
STRATEGY_CARD = {"id": "uses_ind", "name": "Uses my indicator", "description": "Buys above the average.", "kind": "user",
                 "indicators": ["my_ind"], "tickers": ["U1"], "params": {"n": 10}, "stop_pct": 5}
STRATEGY_CODE = '''from __future__ import annotations

from tsystem.signals.custom import indicator
from tsystem.signals.library import signals_frame


def signal(df, params):
    value = indicator("my_ind", df, {"n": params["n"]})
    position = [int(v > 0) if v == v else 0 for v in value.to_numpy()]
    return signals_frame(df.index, position)
'''


def write_indicator(root: Path, ident: str = "my_ind", code: str = CODE, card: dict | None = None) -> Path:
    folder = root / "indicators" / ident
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "indicator.py").write_text(code, encoding="utf-8")
    (folder / "card.yaml").write_text(yaml.safe_dump({**CARD, "id": ident, **(card or {})}), encoding="utf-8")
    return folder


def write_strategy(root: Path, ident: str = "uses_ind", code: str = STRATEGY_CODE) -> Path:
    folder = root / "strategies" / ident
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "strategy.py").write_text(code, encoding="utf-8")
    (folder / "card.yaml").write_text(yaml.safe_dump({**STRATEGY_CARD, "id": ident}), encoding="utf-8")
    return folder


@pytest.fixture()
def project(tmp_path: Path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    s = yaml.safe_load((tmp_path / "config" / "settings.yaml").read_text(encoding="utf-8"))
    s["universe"]["sleeve_tickers"] = ["U1"] + list(s["universe"]["sleeve_tickers"])
    (tmp_path / "config" / "settings.yaml").write_text(yaml.safe_dump(s, sort_keys=False), encoding="utf-8")
    pl.use_root(tmp_path)
    yield tmp_path
    pl.use_root(None)


# ---------------------------------------------------------------- the shipped demo and the built-in catalog

def test_the_shipped_demo_indicator_and_demo_strategy_load() -> None:
    plugin = ci.load_indicator(ROOT / "indicators" / "demo_adx")
    assert plugin.loadable, plugin.problems
    assert plugin.kind == "demo" and plugin.card["category"] == "trend"
    strategy = pl.load_plugin(ROOT / "strategies" / "demo_adx_trend")
    assert strategy.loadable, strategy.problems


def test_demo_adx_is_a_bounded_indicator_that_uses_only_the_past() -> None:
    df = pl.synthetic_prices()
    full = ci.compute("demo_adx", df, root=ROOT)
    assert list(full.columns) == ["adx", "plus_di", "minus_di"]
    valid = full.dropna()
    assert len(valid) > 300 and ((valid >= 0) & (valid <= 100)).all().all()
    assert full.iloc[:13].isna().all().all()                 # warm-up: nothing before n rows
    part = ci.compute("demo_adx", df.iloc[:300], root=ROOT)
    pd.testing.assert_frame_equal(part, full.iloc[:300])     # the past does not change when the future is added


def test_the_builtin_catalog_lists_every_indicator_of_the_library() -> None:
    names = {i["id"] for i in builtin_indicators()}
    assert len(names) == 18
    exported = set(library.__all__) - {"signals_frame"}
    assert exported <= names                                 # nothing added to the library stays out of the list
    assert {i["category"] for i in builtin_indicators()} <= set(ci.CATEGORIES)
    macd = next(i for i in builtin_indicators() if i["id"] == "macd")
    assert macd["inputs"] == ["close"] and macd["params"] == {"fast": 12, "slow": 26, "signal": 9}
    assert macd["description"] and macd["import"].endswith("import macd")
    sma = next(i for i in builtin_indicators() if i["id"] == "sma")
    assert sma["inputs"] == ["series"] and sma["params"] == {"n": None}      # the window has no default: you choose it
    atr = next(i for i in builtin_indicators() if i["id"] == "atr")
    assert atr["inputs"] == ["high", "low", "close"] and atr["params"] == {"n": None}
    assert "forward_return" not in names and set(BUILTIN) == names


# ---------------------------------------------------------------- the checks

def test_a_good_indicator_is_accepted(project: Path) -> None:
    plugin = ci.load_indicator(write_indicator(project))
    assert plugin.loadable, plugin.problems
    assert len(plugin.fingerprint) == 64
    assert plugin.summary()["category"] == "trend"


@pytest.mark.parametrize("code, message", [
    ("import os\ndef compute(df, params):\n    return df['close']\n", "import of «os» is not allowed"),
    ("def compute(df, params):\n    return df['close'].shift(-1)\n", "FUTURE"),
    ("def compute(df, params):\n    return df['close'].rolling(5, center=True).mean()\n", "center=True"),
    ("def compute(df, params):\n    return open('x')\n", "«open()» is not allowed"),
    ("from tsystem.signals.custom import indicator\ndef compute(df, params):\n    return df['close']\n", "not allowed"),
    ("def other(df, params):\n    return df['close']\n", "the function «compute(df, params)» is missing"),
    ("def compute(df, params):\n    return df['close'] / df['close'].iloc[-1]\n", "LOOK-AHEAD"),
    ("def compute(df, params):\n    return 1.0 / (df['close'] - df['close'])\n", "infinite"),
    ("def compute(df, params):\n    return df['close'] * float('nan')\n", "entirely missing"),
    ("def compute(df, params):\n    return df['close'].iloc[5:]\n", "same index"),
    ("def compute(df, params):\n    return 42\n", "Series or a DataFrame"),
    ("def compute(df, params):\n    raise ValueError('boom')\n", "failed on the test prices"),
    ("def compute(df, params):\n    return df['close'].astype(str)\n", "numbers only"),
])
def test_bad_indicators_are_rejected_with_a_reason(project: Path, code: str, message: str) -> None:
    plugin = ci.load_indicator(write_indicator(project, code=code))
    assert not plugin.loadable
    assert any(message in p for p in plugin.problems), plugin.problems


def test_bad_cards_are_rejected(project: Path) -> None:
    for card, message in [({"category": "magic"}, "category"), ({"params": {"n": "ten"}}, "must be a number"),
                          ({"kind": "pro"}, "kind"), ({"description": ""}, "description"), ({"outputs": "adx"}, "outputs")]:
        plugin = ci.load_indicator(write_indicator(project, card=card))
        assert any(message in p for p in plugin.problems), (card, plugin.problems)
    folder = write_indicator(project, "other_name")
    (folder / "card.yaml").write_text(yaml.safe_dump({**CARD, "id": "different"}), encoding="utf-8")
    assert any("must be «other_name»" in p for p in ci.load_indicator(folder).problems)
    (folder / "indicator.py").unlink()
    assert ci.load_indicator(folder).problems == ["the file indicator.py is missing."]


def test_the_catalog_of_the_folder_and_the_missing_folder(project: Path) -> None:
    assert ci.load_indicator_catalog(project) == []
    write_indicator(project, "b_ind")
    write_indicator(project, "a_ind")
    (project / "indicators" / ".hidden").mkdir()
    assert [p.id for p in ci.load_indicator_catalog(project)] == ["a_ind", "b_ind"]


# ---------------------------------------------------------------- the call used by strategies

def test_compute_replaces_parameters_only_by_name_and_only_with_numbers(project: Path) -> None:
    write_indicator(project)
    df = pl.synthetic_prices()
    base = ci.compute("my_ind", df, root=project)
    other = ci.compute("my_ind", df, {"n": 30}, root=project)
    assert base.first_valid_index() != other.first_valid_index()
    with pytest.raises(ci.IndicatorError, match="no parameter «m»"):
        ci.compute("my_ind", df, {"m": 3}, root=project)
    with pytest.raises(ci.IndicatorError, match="must be a number"):
        ci.compute("my_ind", df, {"n": "3"}, root=project)
    with pytest.raises(ci.IndicatorError, match="does not exist"):
        ci.compute("nothing", df, root=project)
    write_indicator(project, "bad_ind", code="import os\n")
    with pytest.raises(ci.IndicatorError, match="did not pass the checks"):
        ci.compute("bad_ind", df, root=project)


def test_the_indicator_gets_a_copy_of_the_prices(project: Path) -> None:
    write_indicator(project, code=CODE.replace("n = int", 'df["volume"] = 0.0\n    n = int'))
    df = pl.synthetic_prices()
    before = df["volume"].copy()
    ci.compute("my_ind", df, root=project)
    pd.testing.assert_series_equal(df["volume"], before)     # the indicator zeroed ITS copy, not the strategy's table


# ---------------------------------------------------------------- strategies that use indicators

def test_a_strategy_can_use_an_indicator_of_the_folder(project: Path) -> None:
    write_indicator(project)
    strategy = pl.load_plugin(write_strategy(project))
    assert strategy.loadable, strategy.problems
    out = pl.get_plugin("uses_ind", project).signal_function()(pl.synthetic_prices(), {"n": 10})
    assert out["signal"].sum() > 0


def test_a_strategy_that_uses_a_missing_or_rejected_indicator_is_rejected(project: Path) -> None:
    plugin = pl.load_plugin(write_strategy(project))
    assert any("uses the indicator «my_ind»" in p and "does not exist" in p for p in plugin.problems), plugin.problems
    write_indicator(project, code="import os\n")
    plugin = pl.load_plugin(project / "strategies" / "uses_ind")
    assert any("did not pass the checks" in p for p in plugin.problems), plugin.problems


def test_the_name_of_the_indicator_must_be_written_in_the_call(project: Path) -> None:
    write_indicator(project)
    code = STRATEGY_CODE.replace('indicator("my_ind", df', 'indicator(params_name, df').replace(
        "def signal(df, params):", 'def signal(df, params):\n    params_name = "my_ind"')
    plugin = pl.load_plugin(write_strategy(project, code=code))
    assert any("must be written as text" in p for p in plugin.problems), plugin.problems
    names, problems = ci.referenced_indicators(STRATEGY_CODE)
    assert names == ["my_ind"] and problems == []
    assert ci.referenced_indicators("def signal(:") == ([], [])


def test_the_fingerprint_follows_the_indicators_a_strategy_uses(project: Path) -> None:
    ind = write_indicator(project)
    folder = write_strategy(project)
    first = pl.fingerprint(folder)
    assert first == pl.fingerprint(folder)
    (ind / "indicator.py").write_text(CODE + "\n# one more comment\n", encoding="utf-8")
    assert pl.fingerprint(folder) != first                  # a changed indicator changes the strategy that uses it
    assert pl.get_plugin("uses_ind", project).fingerprint == pl.fingerprint(folder)


def test_a_strategy_without_custom_indicators_keeps_the_old_fingerprint() -> None:
    folder = ROOT / "strategies" / "demo_rsi2_dip"
    digest = hashlib.sha256()
    for name in ("card.yaml", "strategy.py"):
        digest.update(name.encode())
        digest.update((folder / name).read_bytes())
    assert pl.fingerprint(folder) == digest.hexdigest()      # the fingerprints recorded before indicators existed hold


def test_a_changed_indicator_makes_the_registry_refuse_the_strategy_when_switched_on(project: Path) -> None:
    ind = write_indicator(project)
    write_strategy(project)
    adopt_mod.adopt(project, "uses_ind")
    load_strategies(load_config(project))                    # candidate, off: loads
    path = project / "config" / "strategies.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for s in data["sleeves"]:
        if s["id"] == "uses_ind":
            s.update(enabled=True, state="active")
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    load_strategies(load_config(project))                    # switched on and unchanged: accepted
    (ind / "indicator.py").write_text(CODE.replace("- 1.0", "- 2.0"), encoding="utf-8")
    with pytest.raises(RegistryError, match="NEW strategy"):
        load_strategies(load_config(project))


def test_usage_lists_the_strategies_that_call_each_indicator(project: Path) -> None:
    write_indicator(project)
    write_strategy(project, "first")
    write_strategy(project, "second")
    (project / "strategies" / "plain").mkdir()
    (project / "strategies" / "plain" / "strategy.py").write_text("def signal(df, params):\n    return df\n", encoding="utf-8")
    assert ci.usage(project) == {"my_ind": ["first", "second"]}


# ---------------------------------------------------------------- the interface data

def test_the_indicators_page_data(project: Path) -> None:
    write_indicator(project)
    write_indicator(project, "bad_ind", code="import os\n")
    write_strategy(project)
    out = web_data.indicators(project)
    assert out["folder"] == "indicators" and len(out["builtin"]) == 18 and len(out["custom"]) == 2
    assert out["count"] == 20 and out["custom_loadable"] == 1
    mine = next(i for i in out["custom"] if i["id"] == "my_ind")
    assert mine["loadable"] and mine["used_by"] == ["uses_ind"]
    bad = next(i for i in out["custom"] if i["id"] == "bad_ind")
    assert not bad["loadable"] and bad["problems"] and bad["used_by"] == []
    assert web_data.indicators(ROOT)["custom"][0]["id"] == "demo_adx"


def test_pipeline_data_fixture_is_still_available() -> None:
    assert "U1" in pc.DATA
