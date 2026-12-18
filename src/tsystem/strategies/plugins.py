"""Strategies written by the reader: the «strategies/» folder, its format and its checks.

A strategy is a folder  strategies/<id>/  with TWO files:
  card.yaml    the card: id, name, description, indicators, tickers, params, stop_pct
  strategy.py  one function  signal(df, params) -> DataFrame  (see docs/strategy_format.md)

The loader reads the folder and runs three kinds of checks on every strategy BEFORE accepting it:
  1. the card (required fields, types, the id equals the folder name);
  2. the code, read WITHOUT running it (allowed imports, forbidden calls, shift with a negative number);
  3. the behavior, on SYNTHETIC data: output format and the look-ahead test (the signals of the past
     must not change when the future is cut away).

A strategy that passes is only «loadable»: it is NOT validated and it does not trade. The validation
funnel of chapter 12 decides everything else. IMPORTANT HONESTY NOTE: these checks catch mistakes and
the most common look-ahead errors; they are NOT a security sandbox. The code of a strategy runs on your
computer: read it, and never load a strategy whose source you do not trust.
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
import yaml

ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,47}$")
KINDS = ("demo", "user")
SIGNAL_COLUMNS = ("signal", "entry", "exit", "reason")
ALLOWED_IMPORTS = {"pandas", "numpy", "math", "typing", "__future__",
                   "tsystem.signals.indicators", "tsystem.signals.library", "tsystem.signals.custom"}
FORBIDDEN_CALLS = {"open", "exec", "eval", "compile", "__import__", "input", "getattr", "setattr", "delattr",
                   "globals", "locals", "vars", "breakpoint"}
SYNTHETIC_ROWS = 420
LOOKAHEAD_CUTS = (260, 300, 340, 380)
MAX_FILE_BYTES = 100_000


class PluginError(ValueError):
    """Error in the strategies folder, with a clear message."""


CUSTOM_PREFIX = "custom:"      # a registry sleeve of type «custom:<folder id>» runs the folder strategy <folder id>
FINGERPRINT_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_ROOT: Path | None = None
_CACHE: dict[tuple[str, str], tuple[str, "Plugin"]] = {}


def use_root(root: Path | None) -> None:
    """Tells the system which project folder holds strategies/ (default: the folder of the kit)."""
    global _ROOT
    _ROOT = Path(root) if root is not None else None


def project_root() -> Path:
    from tsystem.config.config import ROOT
    return _ROOT or ROOT


def get_plugin(strategy_id: str, root: Path | None = None) -> "Plugin":
    """The strategy folder <strategy_id>, checked. The full check (it runs the code on synthetic prices) is repeated
    only when the files change: the result is kept by fingerprint. A missing folder gives a Plugin with a problem."""
    base = Path(root) if root is not None else project_root()
    if not ID_PATTERN.match(str(strategy_id)):
        raise PluginError(f"«{strategy_id}» is not a valid strategy id (a-z, 0-9, _; 3 to 48 characters).")
    folder = base / "strategies" / strategy_id
    if not folder.is_dir():
        plugin = Plugin(id=strategy_id, folder=folder)
        plugin.problems.append(f"the folder strategies/{strategy_id} does not exist.")
        return plugin
    key = (str(base), strategy_id)
    now = fingerprint(folder)
    cached = _CACHE.get(key)
    if cached and cached[0] == now:
        return cached[1]
    plugin = load_plugin(folder)
    _CACHE[key] = (plugin.fingerprint or now, plugin)
    return plugin


@dataclass
class Plugin:
    """A strategy found in the folder, with the result of the checks."""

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
                "description": self.card.get("description", ""), "indicators": list(self.card.get("indicators") or []),
                "tickers": list(self.card.get("tickers") or []), "params": dict(self.card.get("params") or {}),
                "stop_pct": self.card.get("stop_pct"), "loadable": self.loadable, "problems": list(self.problems),
                "fingerprint": self.fingerprint}

    def signal_function(self) -> Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]:
        """The function signal() of the strategy. Refuses a strategy that did not pass the checks."""
        if not self.loadable:
            raise PluginError(f"The strategy «{self.id}» did not pass the checks: " + "; ".join(self.problems))
        return _import_signal(self.folder / "strategy.py", self.id)


# ------------------------------------------------------------------ the card

def _check_card(card: Any, folder_name: str) -> list[str]:
    if not isinstance(card, dict):
        return ["card.yaml must contain a mapping (key: value)."]
    problems: list[str] = []
    if card.get("id") != folder_name:
        problems.append(f"card.yaml: «id» must be «{folder_name}» (the name of the folder), found {card.get('id')!r}.")
    if not ID_PATTERN.match(str(card.get("id", ""))):
        problems.append("card.yaml: «id» must be 3 to 48 characters: lowercase letters, digits and «_», starting with a letter.")
    for name in ("name", "description"):
        if not isinstance(card.get(name), str) or not card[name].strip():
            problems.append(f"card.yaml: «{name}» is required and must be text.")
    if card.get("kind", "user") not in KINDS:
        problems.append(f"card.yaml: «kind» must be one of {', '.join(KINDS)}.")
    for name in ("indicators", "tickers"):
        value = card.get(name, [])
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            problems.append(f"card.yaml: «{name}» must be a list of text values (it can be empty).")
    if not card.get("tickers"):
        problems.append("card.yaml: «tickers» must list at least one ticker (a closed list, written by you).")
    params = card.get("params", {})
    if not isinstance(params, dict):
        problems.append("card.yaml: «params» must be a mapping.")
    else:
        for k, v in params.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                problems.append(f"card.yaml: the parameter «{k}» must be a number, found {v!r}.")
    stop = card.get("stop_pct")
    if stop is not None and (isinstance(stop, bool) or not isinstance(stop, (int, float)) or not 0 < stop <= 50):
        problems.append("card.yaml: «stop_pct» must be a number greater than 0 and not above 50 (or absent).")
    return problems


# ------------------------------------------------------------------ the code, read without running it

def _check_source(source: str, filename: str = "strategy.py", function: str = "signal",
                  allowed: set[str] | None = None) -> list[str]:
    """Reads the code WITHOUT running it. The same reading serves strategies (signal) and indicators (compute)."""
    allowed = ALLOWED_IMPORTS if allowed is None else allowed
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"{filename}: syntax error at line {exc.lineno}: {exc.msg}."]
    problems: list[str] = []
    has_signal = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in allowed:
                    problems.append(f"{filename} line {node.lineno}: import of «{alias.name}» is not allowed "
                                    f"(allowed: {', '.join(sorted(allowed - {'__future__'}))}).")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level or module not in allowed:
                problems.append(f"{filename} line {node.lineno}: import from «{'.' * node.level}{module}» is not allowed.")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_CALLS:
                problems.append(f"{filename} line {node.lineno}: the call «{func.id}()» is not allowed.")
            if isinstance(func, ast.Attribute) and func.attr in ("shift", "diff", "pct_change") and node.args:
                first = node.args[0]
                number = first.operand if isinstance(first, ast.UnaryOp) and isinstance(first.op, ast.USub) else None
                if number is not None and isinstance(number, ast.Constant):
                    problems.append(f"{filename} line {node.lineno}: «{func.attr}» with a negative number looks at the "
                                    "FUTURE (look-ahead).")
            for kw in node.keywords:
                if kw.arg == "center" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    problems.append(f"{filename} line {node.lineno}: «center=True» uses future rows (look-ahead).")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            problems.append(f"{filename} line {node.lineno}: access to «{node.attr}» is not allowed.")
        elif isinstance(node, ast.FunctionDef) and node.name == function:
            has_signal = True
            args = [a.arg for a in node.args.args]
            if args != ["df", "params"]:
                problems.append(f"{filename} line {node.lineno}: the function must be «def {function}(df, params)», found ({', '.join(args)}).")
    if not has_signal:
        problems.append(f"{filename}: the function «{function}(df, params)» is missing.")
    return problems


# ------------------------------------------------------------------ the behavior, on synthetic data

def synthetic_prices(rows: int = SYNTHETIC_ROWS, seed: int = 7) -> pd.DataFrame:
    """Deterministic SYNTHETIC prices (a random walk with volume) used only for the checks. Not market data."""
    rng = np.random.default_rng(seed)
    returns = rng.normal(0.0003, 0.012, rows)
    close = 100 * np.exp(np.cumsum(returns))
    open_ = np.concatenate([[100.0], close[:-1]]) * (1 + rng.normal(0, 0.002, rows))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.004, rows)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.004, rows)))
    volume = rng.integers(1_000_000, 5_000_000, rows).astype(float)
    index = pd.bdate_range("2020-01-01", periods=rows, name="date")
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": volume}, index=index)


def _import_signal(path: Path, ident: str) -> Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame]:
    spec = importlib.util.spec_from_file_location(f"_reader_strategy_{ident}", path)
    if spec is None or spec.loader is None:
        raise PluginError(f"Cannot read {path}.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # runs the file: this is why the source is read first
    function = getattr(module, "signal", None)
    if not callable(function):
        raise PluginError(f"{path}: the function «signal» is missing.")
    return function


def _check_output(out: Any, df: pd.DataFrame) -> list[str]:
    if not isinstance(out, pd.DataFrame):
        return [f"signal() must return a DataFrame, it returned {type(out).__name__}."]
    missing = [c for c in SIGNAL_COLUMNS if c not in out.columns]
    if missing:
        return [f"the result lacks the columns: {', '.join(missing)} (needed: {', '.join(SIGNAL_COLUMNS)})."]
    if not out.index.equals(df.index):
        return ["the result must have the same index (dates) as the input prices."]
    problems: list[str] = []
    if out["signal"].isna().any() or not set(out["signal"].astype(int).unique()) <= {0, 1}:
        problems.append("the column «signal» must contain only 0 or 1, with no missing values.")
    for col in ("entry", "exit"):
        if out[col].isna().any():
            problems.append(f"the column «{col}» must not contain missing values.")
    if not problems:
        sig = out["signal"].astype(int)
        change = sig.diff().fillna(sig.iloc[0] if len(sig) else 0)
        if (out["entry"].astype(bool) != (change == 1)).any() or (out["exit"].astype(bool) != (change == -1)).any():
            problems.append("«entry» must be true exactly when «signal» goes from 0 to 1 and «exit» when it goes from 1 to 0.")
    return problems


def _check_behavior(function: Callable[[pd.DataFrame, dict[str, Any]], pd.DataFrame],
                    params: dict[str, Any]) -> list[str]:
    df = synthetic_prices()
    try:
        full = function(df.copy(), dict(params))
    except Exception as exc:  # noqa: BLE001 - the code of the reader may fail in any way
        return [f"signal() failed on the test prices: {type(exc).__name__}: {exc}"]
    problems = _check_output(full, df)
    if problems:
        return problems
    for cut in LOOKAHEAD_CUTS:
        try:
            part = function(df.iloc[:cut].copy(), dict(params))
        except Exception as exc:  # noqa: BLE001
            return [f"signal() failed on the first {cut} test rows: {type(exc).__name__}: {exc}"]
        if not isinstance(part, pd.DataFrame) or len(part) != cut:
            return [f"signal() on the first {cut} rows must return {cut} rows."]
        same = (part["signal"].astype(int).to_numpy() == full["signal"].astype(int).to_numpy()[:cut]).all()
        if not same:
            return [f"LOOK-AHEAD: the signals of the first {cut} days change when the later days are added. "
                    "The strategy uses information from the future."]
    return []


# ------------------------------------------------------------------ the folder

def _indicator_names(folder: Path) -> list[str]:
    """The custom indicators the strategy calls with indicator("name", ...), read without running the code."""
    from tsystem.strategies.custom_indicators import referenced_indicators
    try:
        return referenced_indicators((folder / "strategy.py").read_text(encoding="utf-8"))[0]
    except (OSError, UnicodeDecodeError):
        return []


def fingerprint(folder: Path) -> str:
    """SHA-256 of the two files, plus the fingerprint of every custom indicator the strategy calls.

    It changes when the card, the code or one of those indicators changes. A strategy that calls no custom
    indicator has exactly the fingerprint of its two files (so the ones recorded before indicators existed hold).
    """
    from tsystem.strategies.custom_indicators import FOLDER as INDICATORS, fingerprint as indicator_fingerprint
    digest = hashlib.sha256()
    for name in ("card.yaml", "strategy.py"):
        path = folder / name
        digest.update(name.encode())
        digest.update(path.read_bytes() if path.is_file() else b"")
    root = folder.parent.parent
    for ind in _indicator_names(folder):
        ind_folder = root / INDICATORS / ind
        digest.update(f"|indicator:{ind}:".encode())
        digest.update((indicator_fingerprint(ind_folder) if ind_folder.is_dir() else "missing").encode())
    return digest.hexdigest()


def load_plugin(folder: Path) -> Plugin:
    """Reads and checks ONE strategy folder. Never raises for a problem of the strategy: it is listed in `problems`."""
    plugin = Plugin(id=folder.name, folder=folder)
    card_path, code_path = folder / "card.yaml", folder / "strategy.py"
    for path in (card_path, code_path):
        if not path.is_file():
            plugin.problems.append(f"the file {path.name} is missing.")
        elif path.stat().st_size > MAX_FILE_BYTES:
            plugin.problems.append(f"{path.name} is larger than {MAX_FILE_BYTES // 1000} KB.")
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
        plugin.problems.append("strategy.py cannot be read as UTF-8 text.")
        return plugin
    plugin.problems += _check_source(source)
    plugin.fingerprint = fingerprint(folder)
    root = folder.parent.parent
    from tsystem.strategies.custom_indicators import get_indicator, referenced_indicators, using_root
    names, name_problems = referenced_indicators(source)
    plugin.problems += name_problems
    for name in names:   # the indicators the strategy depends on must pass THEIR checks
        try:
            ind = get_indicator(name, root)
        except PluginError as exc:
            plugin.problems.append(f"strategy.py uses the indicator «{name}»: {exc}")
            continue
        if not ind.loadable:
            plugin.problems.append(f"strategy.py uses the indicator «{name}», which did not pass the checks: "
                                   + "; ".join(ind.problems))
    if not plugin.problems:  # the code is run ONLY after the reading found nothing wrong
        try:
            function = _import_signal(code_path, folder.name)
        except Exception as exc:  # noqa: BLE001
            plugin.problems.append(f"strategy.py cannot be loaded: {type(exc).__name__}: {exc}")
            return plugin
        with using_root(root):
            plugin.problems += _check_behavior(function, plugin.card.get("params") or {})
    return plugin


def load_catalog(root: Path, folder_name: str = "strategies") -> list[Plugin]:
    """All the strategies of the folder, sorted by id. A missing folder gives an empty list."""
    base = root / folder_name
    if not base.is_dir():
        return []
    folders = sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    return [load_plugin(p) for p in folders]
