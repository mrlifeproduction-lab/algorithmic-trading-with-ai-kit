"""Tests of the strategies folder (loader and checks). Prices are SYNTHETIC."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.strategies import plugins as pl

GOOD_CODE = '''
from __future__ import annotations
import numpy as np
import pandas as pd
from tsystem.signals.indicators import sma


def signal(df, params):
    n = int(params["fast"])
    close = df["close"]
    want = (close > sma(close, n)).fillna(False).astype(int)
    change = want.diff().fillna(want.iloc[0]).astype(int)
    return pd.DataFrame({"signal": want, "entry": change == 1, "exit": change == -1,
                         "reason": np.where(change == 1, "entry", np.where(change == -1, "exit", ""))},
                        index=df.index)
'''

GOOD_CARD = {"id": "mine", "name": "Mine", "description": "Above the average.", "kind": "user",
             "indicators": ["sma"], "tickers": ["SPY"], "params": {"fast": 20}, "stop_pct": 5}


def make(tmp_path: Path, code: str = GOOD_CODE, card: dict | None = None, name: str = "mine") -> Path:
    folder = tmp_path / "strategies" / name
    folder.mkdir(parents=True)
    (folder / "strategy.py").write_text(code, encoding="utf-8")
    (folder / "card.yaml").write_text(yaml.safe_dump(GOOD_CARD if card is None else card), encoding="utf-8")
    return folder


def test_good_strategy_is_loadable(tmp_path):
    p = pl.load_plugin(make(tmp_path))
    assert p.problems == [] and p.loadable
    out = p.signal_function()(pl.synthetic_prices(), {"fast": 20})
    assert list(out.columns) == list(pl.SIGNAL_COLUMNS)
    assert p.summary()["fingerprint"] == pl.fingerprint(p.folder) and len(p.fingerprint) == 64


def _problems(tmp_path, **kw):
    sub = tmp_path / f"case{len(list(tmp_path.iterdir()))}"
    sub.mkdir()
    return pl.load_plugin(make(sub, **kw)).problems


@pytest.mark.parametrize("bad,text", [
    ("import os\n" + GOOD_CODE, "import of «os»"),
    ("import requests\n" + GOOD_CODE, "import of «requests»"),
    ("from os import path\n" + GOOD_CODE, "import from «os»"),
    (GOOD_CODE.replace("n = int", "open('x'); n = int"), "«open()»"),
    (GOOD_CODE.replace("n = int", "eval('1'); n = int"), "«eval()»"),
    (GOOD_CODE.replace("n = int", "getattr(df, 'x', 0); n = int"), "«getattr()»"),
    (GOOD_CODE.replace('df["close"]', 'df.__class__'), "__class__"),
    (GOOD_CODE.replace(".diff()", ".shift(-1)"), "FUTURE"),
    (GOOD_CODE.replace("sma(close, n)", "close.rolling(n, center=True).mean()"), "center=True"),
    (GOOD_CODE.replace("def signal(df, params)", "def signal(data, params)"), "def signal(df, params)"),
    (GOOD_CODE.replace("def signal", "def other"), "is missing"),
    ("def signal(df, params:\n", "syntax error"),
])
def test_code_is_refused(tmp_path, bad, text):
    assert any(text in p for p in _problems(tmp_path, code=bad))


def test_look_ahead_found_by_the_cut_test(tmp_path):
    # the full-series maximum is only known at the end: the past changes when the future is added
    code = GOOD_CODE.replace("want = (close > sma(close, n))", "want = (close > close.mean())")
    problems = _problems(tmp_path, code=code)
    assert any("LOOK-AHEAD" in p for p in problems)


def test_output_contract(tmp_path):
    two = GOOD_CODE.replace('"signal": want', '"signal": want * 2')
    assert any("only 0 or 1" in p for p in _problems(tmp_path, code=two))
    no_reason = GOOD_CODE.replace('"reason": np.where(change == 1, "entry", np.where(change == -1, "exit", ""))',
                                  '"why": ""')
    assert any("lacks the columns" in p for p in _problems(tmp_path, code=no_reason))
    wrong_entry = GOOD_CODE.replace('"entry": change == 1', '"entry": change == -1')
    assert any("exactly when" in p for p in _problems(tmp_path, code=wrong_entry))
    not_df = GOOD_CODE.replace("return pd.DataFrame(", "return list(").replace(", index=df.index)", ")")
    assert pl.load_plugin(make(tmp_path / "a", code=not_df)).problems


def test_runtime_error_is_reported_not_raised(tmp_path):
    code = GOOD_CODE.replace('int(params["fast"])', 'int(params["missing"])')
    assert any("failed on the test prices" in p and "KeyError" in p for p in _problems(tmp_path, code=code))


@pytest.mark.parametrize("change,text", [
    ({"id": "other"}, "must be «mine»"),
    ({"name": ""}, "«name»"),
    ({"description": 3}, "«description»"),
    ({"kind": "foreign"}, "«kind»"),
    ({"tickers": []}, "at least one ticker"),
    ({"indicators": "sma"}, "«indicators»"),
    ({"params": {"fast": "x"}}, "must be a number"),
    ({"params": {"fast": True}}, "must be a number"),
    ({"stop_pct": 0}, "«stop_pct»"),
    ({"stop_pct": 80}, "«stop_pct»"),
])
def test_card_is_refused(tmp_path, change, text):
    assert any(text in p for p in _problems(tmp_path, card={**GOOD_CARD, **change}))


def test_bad_id_and_card_not_a_mapping(tmp_path):
    assert any("3 to 48" in p for p in _problems(tmp_path, card={**GOOD_CARD, "id": "Bad Name"}, name="Bad Name"))
    folder = make(tmp_path / "b")
    (folder / "card.yaml").write_text("- a\n- b\n", encoding="utf-8")
    assert any("mapping" in p for p in pl.load_plugin(folder).problems)
    (folder / "card.yaml").write_text("a: [unclosed\n", encoding="utf-8")
    assert any("cannot be read" in p for p in pl.load_plugin(folder).problems)


def test_missing_and_oversized_files(tmp_path):
    folder = make(tmp_path)
    (folder / "card.yaml").unlink()
    assert pl.load_plugin(folder).problems == ["the file card.yaml is missing."]
    folder2 = make(tmp_path / "c")
    (folder2 / "strategy.py").write_text("#" * (pl.MAX_FILE_BYTES + 1), encoding="utf-8")
    assert any("larger than" in p for p in pl.load_plugin(folder2).problems)


def test_refused_code_is_never_executed(tmp_path):
    marker = tmp_path / "ran.txt"
    code = f"import os\nopen({str(marker)!r}, 'w').write('x')\n" + GOOD_CODE
    assert pl.load_plugin(make(tmp_path / "d", code=code)).problems and not marker.exists()


def test_not_loadable_refuses_signal_function(tmp_path):
    p = pl.load_plugin(make(tmp_path, code="def signal(df, params):\n    raise ValueError('x')\n"))
    with pytest.raises(pl.PluginError, match="did not pass"):
        p.signal_function()


def test_fingerprint_changes_with_the_code(tmp_path):
    folder = make(tmp_path)
    before = pl.fingerprint(folder)
    (folder / "strategy.py").write_text(GOOD_CODE + "\n# change\n", encoding="utf-8")
    assert pl.fingerprint(folder) != before


def test_catalog(tmp_path):
    assert pl.load_catalog(tmp_path) == []
    make(tmp_path, name="mine")
    make(tmp_path / "x", code="bad(", card={**GOOD_CARD, "id": "zeta"}, name="zeta")
    (tmp_path / "strategies" / "_hidden").mkdir()
    (tmp_path / "strategies" / "file.txt").write_text("x", encoding="utf-8")
    items = pl.load_catalog(tmp_path)
    assert [i.id for i in items] == ["mine"]  # «zeta» was created under another root on purpose
    folder = tmp_path / "strategies" / "zeta"
    folder.mkdir()
    (folder / "strategy.py").write_text("bad(", encoding="utf-8")
    (folder / "card.yaml").write_text(yaml.safe_dump({**GOOD_CARD, "id": "zeta"}), encoding="utf-8")
    items = pl.load_catalog(tmp_path)
    assert [(i.id, i.loadable) for i in items] == [("mine", True), ("zeta", False)]


def test_synthetic_prices_are_deterministic():
    a, b = pl.synthetic_prices(), pl.synthetic_prices()
    assert a.equals(b) and len(a) == pl.SYNTHETIC_ROWS and (a["high"] >= a["low"]).all()
