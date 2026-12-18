"""The dry run with real data must explain an empty account, not fail with a cryptic max() error."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def load_script():
    sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("dry_run_script", ROOT / "scripts" / "dry_run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_empty_account_gives_a_clear_message(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    script = load_script()
    monkeypatch.setattr(script, "real_setup", lambda cfg: (cfg, {}, object()))
    monkeypatch.setattr(script, "needed_tickers", lambda cfg: [])
    monkeypatch.setattr(sys, "argv", ["dry_run.py"])
    assert script.main() == 1
    out = capsys.readouterr().out
    assert "The account is empty" in out
    assert "max()" not in out
