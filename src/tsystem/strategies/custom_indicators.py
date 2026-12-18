"""Indicators written by the reader: the «indicators/» folder, its format and its checks.

An indicator is a folder  indicators/<id>/  with TWO files:
  card.yaml      the card: id, name, description, category, params, outputs
  indicator.py   one function  compute(df, params) -> Series or DataFrame  (see docs/indicator_format.md)

It works like the strategies folder (see plugins.py) and uses the same three checks BEFORE accepting it:
  1. the card (required fields, types, the id equals the folder name);
  2. the code, read WITHOUT running it (allowed imports, forbidden calls, shift with a negative number);
  3. the behavior, on SYNTHETIC prices: the result has the same dates as the prices, contains numbers only, is not
     empty, and passes the look-ahead test (the values of the past must not change when the future is cut away).

A strategy uses an indicator of the folder with  indicator("<id>", df)  (module tsystem.signals.custom). The name
must be written as text inside the call, so that the system can see which indicators a strategy depends on: the
fingerprint of a strategy includes the fingerprints of those indicators (see plugins.fingerprint). If an indicator
changes after a strategy was added to the registry, the strategy is refused when switched on (rule 9: a change of
the rules is a new hypothesis).

An indicator that is accepted is only «loadable»: it is NOT validated and it makes no decision. IMPORTANT HONESTY
NOTE: the checks catch mistakes and the most common look-ahead errors; they are NOT a security sandbox. The code of
an indicator runs on your computer: read it, and never load an indicator whose source you do not trust.
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np
import pandas as pd
import yaml

from tsystem.strategies import plugins as _pl

FOLDER = "indicators"
KINDS = ("demo", "user")
CATEGORIES = ("trend", "oscillator", "volatility", "volume", "other")
# An indicator may use the same libraries as a strategy, but NOT call other custom indicators (no chains).
ALLOWED_IMPORTS = _pl.ALLOWED_IMPORTS - {"tsystem.signals.custom"}
CALL_NAME = "indicator"          # the function a strategy calls
FILE_NAME = "indicator.py"
FUNCTION_NAME = "compute"


class IndicatorError(_pl.PluginError):
    """Error in the indicators folder, with a clear message."""


_CACHE: dict[tuple[str, str], tuple[str, "IndicatorPlugin"]] = {}
_FUNCTIONS: dict[tuple[str, str], tuple[str, Callable[..., Any]]] = {}


@dataclass
class IndicatorPlugin:
    """An indicator found in the folder, with the result of the checks."""

    id: str
    folder: Path
    card: dict[str, Any] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    fingerprint: str = ""

    @property
    def loadable(self) -> bool:
        return not self.problems

    @property
    def kind(self) -> str:
        return str(self.card.get("kind", "user"))

    def summary(self) -> dict[str, Any]:
        """Plain data for the interface: no code, no paths outside the folder."""
        return {"id": self.id, "name": self.card.get("name", self.id), "kind": self.kind,
                "category": self.card.get("category", "other"), "description": self.card.get("description", ""),
                "params": dict(self.card.get("params") or {}), "outputs": list(self.card.get("outputs") or []),
                "loadable": self.loadable, "problems": list(self.problems), "fingerprint": self.fingerprint}


# ------------------------------------------------------------------ the card

def _check_card(card: Any, folder_name: str) -> list[str]:
    if not isinstance(card, dict):
        return ["card.yaml must contain a mapping (key: value)."]
    problems: list[str] = []
    if card.get("id") != folder_name:
        problems.append(f"card.yaml: «id» must be «{folder_name}» (the name of the folder), found {card.get('id')!r}.")
    if not _pl.ID_PATTERN.match(str(card.get("id", ""))):
        problems.append("card.yaml: «id» must be 3 to 48 characters: lowercase letters, digits and «_», starting with a letter.")
    for name in ("name", "description"):
        if not isinstance(card.get(name), str) or not card[name].strip():
            problems.append(f"card.yaml: «{name}» is required and must be text.")
    if card.get("kind", "user") not in KINDS:
        problems.append(f"card.yaml: «kind» must be one of {', '.join(KINDS)}.")
    if card.get("category", "other") not in CATEGORIES:
        problems.append(f"card.yaml: «category» must be one of {', '.join(CATEGORIES)}.")
    outputs = card.get("outputs", [])
    if not isinstance(outputs, list) or not all(isinstance(v, str) and v.strip() for v in outputs):
        problems.append("card.yaml: «outputs» must be a list of text values (the names of the columns; it can be empty).")
    params = card.get("params", {})
    if not isinstance(params, dict):
        problems.append("card.yaml: «params» must be a mapping.")
    else:
        for k, v in params.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                problems.append(f"card.yaml: the parameter «{k}» must be a number, found {v!r}.")
    return problems


# ------------------------------------------------------------------ the behavior, on synthetic data

def _check_output(out: Any, df: pd.DataFrame) -> list[str]:
    if isinstance(out, pd.Series):
        frame = out.to_frame("value")
    elif isinstance(out, pd.DataFrame):
        frame = out
    else:
        return [f"compute() must return a Series or a DataFrame, it returned {type(out).__name__}."]
    if not frame.index.equals(df.index):
        return ["the result must have the same index (dates) as the input prices."]
    if frame.shape[1] == 0:
        return ["the result has no columns."]
    if not all(pd.api.types.is_numeric_dtype(dtype) and not pd.api.types.is_bool_dtype(dtype) for dtype in frame.dtypes):
        return ["the result must contain numbers only."]
    values = frame.to_numpy(dtype=float)
    if np.isinf(values).any():
        return ["the result contains infinite values (a division by zero?): use NaN for «not computable»."]
    if np.isnan(values).all(axis=0).any():
        return ["a column of the result is entirely missing on the test prices."]
    return []


def _same(a: Any, b: Any) -> bool:
    fa = (a.to_frame() if isinstance(a, pd.Series) else a).to_numpy(dtype=float)
    fb = (b.to_frame() if isinstance(b, pd.Series) else b).to_numpy(dtype=float)
    return fa.shape == fb.shape and bool(np.allclose(fa, fb, rtol=1e-9, atol=1e-12, equal_nan=True))


def _check_behavior(function: Callable[..., Any], params: dict[str, Any]) -> list[str]:
    df = _pl.synthetic_prices()
    try:
        full = function(df.copy(), dict(params))
    except Exception as exc:  # noqa: BLE001 - the code of the reader may fail in any way
        return [f"compute() failed on the test prices: {type(exc).__name__}: {exc}"]
    problems = _check_output(full, df)
    if problems:
        return problems
    for cut in _pl.LOOKAHEAD_CUTS:
        try:
            part = function(df.iloc[:cut].copy(), dict(params))
        except Exception as exc:  # noqa: BLE001
            return [f"compute() failed on the first {cut} test rows: {type(exc).__name__}: {exc}"]
        if not isinstance(part, (pd.Series, pd.DataFrame)) or len(part) != cut:
            return [f"compute() on the first {cut} rows must return {cut} rows."]
        head = full.iloc[:cut]
        if not _same(part, head):
            return [f"LOOK-AHEAD: the values of the first {cut} days change when the later days are added. "
                    "The indicator uses information from the future."]
    return []


def _import_function(path: Path, ident: str) -> Callable[..., Any]:
    spec = importlib.util.spec_from_file_location(f"_reader_indicator_{ident}", path)
    if spec is None or spec.loader is None:
        raise IndicatorError(f"Cannot read {path}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # runs the file: this is why the source is read first
    function = getattr(module, FUNCTION_NAME, None)
    if not callable(function):
        raise IndicatorError(f"{path}: the function «{FUNCTION_NAME}» is missing.")
    return function


# ------------------------------------------------------------------ the folder

def fingerprint(folder: Path) -> str:
    """SHA-256 of the two files: it changes when the card or the code changes."""
    digest = hashlib.sha256()
    for name in ("card.yaml", FILE_NAME):
        path = folder / name
        digest.update(name.encode())
        digest.update(path.read_bytes() if path.is_file() else b"")
    return digest.hexdigest()


def load_indicator(folder: Path) -> IndicatorPlugin:
    """Reads and checks ONE indicator folder. Never raises for a problem of the indicator: it is listed in `problems`."""
    plugin = IndicatorPlugin(id=folder.name, folder=folder)
    card_path, code_path = folder / "card.yaml", folder / FILE_NAME
    for path in (card_path, code_path):
        if not path.is_file():
            plugin.problems.append(f"the file {path.name} is missing.")
        elif path.stat().st_size > _pl.MAX_FILE_BYTES:
            plugin.problems.append(f"{path.name} is larger than {_pl.MAX_FILE_BYTES // 1000} KB.")
    if plugin.problems:
        return plugin
    try:
        card = yaml.safe_load(card_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        plugin.problems.append(f"card.yaml cannot be read: {type(exc).__name__}.")
        return plugin
    plugin.problems += _check_card(card, folder.name)
    if isinstance(card, dict):
        plugin.card = card
    try:
        source = code_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        plugin.problems.append(f"{FILE_NAME} cannot be read as UTF-8 text.")
        return plugin
    plugin.problems += _pl._check_source(source, FILE_NAME, FUNCTION_NAME, ALLOWED_IMPORTS)
    plugin.fingerprint = fingerprint(folder)
    if not plugin.problems:  # the code is run ONLY after the reading found nothing wrong
        try:
            function = _import_function(code_path, folder.name)
        except Exception as exc:  # noqa: BLE001
            plugin.problems.append(f"{FILE_NAME} cannot be loaded: {type(exc).__name__}: {exc}")
            return plugin
        plugin.problems += _check_behavior(function, plugin.card.get("params") or {})
    return plugin


def load_indicator_catalog(root: Path) -> list[IndicatorPlugin]:
    """All the indicators of the folder, sorted by id. A missing folder gives an empty list."""
    base = Path(root) / FOLDER
    if not base.is_dir():
        return []
    folders = sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    return [load_indicator(p) for p in folders]


def get_indicator(indicator_id: str, root: Path | None = None) -> IndicatorPlugin:
    """The indicator folder <indicator_id>, checked. The full check is repeated only when the files change."""
    base = Path(root) if root is not None else _pl.project_root()
    if not _pl.ID_PATTERN.match(str(indicator_id)):
        raise IndicatorError(f"«{indicator_id}» is not a valid indicator id (a-z, 0-9, _; 3 to 48 characters).")
    folder = base / FOLDER / indicator_id
    if not folder.is_dir():
        plugin = IndicatorPlugin(id=indicator_id, folder=folder)
        plugin.problems.append(f"the folder {FOLDER}/{indicator_id} does not exist.")
        return plugin
    key = (str(base), indicator_id)
    now = fingerprint(folder)
    cached = _CACHE.get(key)
    if cached and cached[0] == now:
        return cached[1]
    plugin = load_indicator(folder)
    _CACHE[key] = (now, plugin)
    return plugin


# ------------------------------------------------------------------ what a strategy asks for

def referenced_indicators(source: str) -> tuple[list[str], list[str]]:
    """(names, problems): the custom indicators a strategy calls with indicator("name", ...), read without running it.

    The name must be a text written in the call; anything else cannot be traced and is a problem.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [], []   # the syntax error is reported by the source check
    names: list[str] = []
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == CALL_NAME:
            first = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "name"), None)
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                if first.value not in names:
                    names.append(first.value)
            else:
                problems.append(f"strategy.py line {node.lineno}: the name of the indicator must be written as text "
                                f"inside the call, for example {CALL_NAME}(\"my_indicator\", df).")
    return sorted(names), problems


def usage(root: Path) -> dict[str, list[str]]:
    """{indicator id: [strategy ids that call it]}, read from the sources of strategies/ (nothing is run)."""
    out: dict[str, list[str]] = {}
    base = Path(root) / "strategies"
    if not base.is_dir():
        return out
    for folder in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))):
        path = folder / "strategy.py"
        try:
            names, _ = referenced_indicators(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        for name in names:
            out.setdefault(name, []).append(folder.name)
    return out


@contextlib.contextmanager
def using_root(root: Path) -> Iterator[None]:
    """Within the block, indicator() looks in THIS project folder (used by the strategy checks)."""
    previous = _pl._ROOT
    _pl.use_root(root)
    try:
        yield
    finally:
        _pl._ROOT = previous


# ------------------------------------------------------------------ the call used by the strategies

def compute(name: str, df: pd.DataFrame, params: dict[str, Any] | None = None,
            root: Path | None = None) -> pd.Series | pd.DataFrame:
    """Runs the indicator <name> on the prices df (one ticker) and returns its values.

    `params` may override the numbers of the card (only names that exist in the card). Refuses an indicator that
    did not pass the checks. The prices are copied: the indicator cannot change the ones of the strategy.
    """
    base = Path(root) if root is not None else _pl.project_root()
    plugin = get_indicator(name, base)
    if not plugin.loadable:
        raise IndicatorError(f"The indicator «{name}» did not pass the checks: " + "; ".join(plugin.problems))
    merged = dict(plugin.card.get("params") or {})
    for key, value in (params or {}).items():
        if key not in merged:
            raise IndicatorError(f"The indicator «{name}» has no parameter «{key}» (it has: "
                                 f"{', '.join(sorted(merged)) or 'none'}).")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise IndicatorError(f"The parameter «{key}» of the indicator «{name}» must be a number.")
        merged[key] = value
    cache_key = (str(base), name)
    cached = _FUNCTIONS.get(cache_key)
    if cached and cached[0] == plugin.fingerprint:
        function = cached[1]
    else:
        function = _import_function(plugin.folder / FILE_NAME, name)
        _FUNCTIONS[cache_key] = (plugin.fingerprint, function)
    out = function(df.copy(), merged)
    if not isinstance(out, (pd.Series, pd.DataFrame)) or not out.index.equals(df.index):
        raise IndicatorError(f"The indicator «{name}» returned a result that does not match the prices.")
    return out
