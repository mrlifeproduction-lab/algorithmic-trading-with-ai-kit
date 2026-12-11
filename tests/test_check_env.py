"""Tests of scripts/check_env.py on TEMPORARY .env files (never the real one)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_env", ROOT / "scripts" / "check_env.py")
check_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_env)  # type: ignore[union-attr]

SECRET_VALUE = "secret-test-value-123"


def _write_env(folder: Path, lines: list[str]) -> None:
    """Creates a temporary .env in the given folder."""
    (folder / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_key_states() -> None:
    values = {"A": SECRET_VALUE, "B": "PUT_YOUR_KEY_HERE", "C": "", "E": "INSERISCI_QUI"}
    assert check_env.key_status(values, "A") == "present"
    assert check_env.key_status(values, "B") == "to fill in"
    assert check_env.key_status(values, "E") == "to fill in"   # placeholder of older copies
    assert check_env.key_status(values, "C") == "missing"
    assert check_env.key_status(values, "D") == "missing"


def test_env_missing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_env.main(tmp_path) == 2
    assert "does not exist" in capsys.readouterr().out


def test_full_env_does_not_show_values(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_env(tmp_path, [
        f"BROKER_API_KEY={SECRET_VALUE}",
        f"BROKER_API_SECRET={SECRET_VALUE}",
        "BROKER_PAPER=true",
        "ALERT_BOT_TOKEN=PUT_YOUR_KEY_HERE",
        "",
    ])
    code = check_env.main(tmp_path)
    out = capsys.readouterr().out
    assert code == 0
    assert SECRET_VALUE not in out
    assert str(len(SECRET_VALUE)) not in out
    assert "BROKER_API_KEY: present" in out
    assert "ALERT_BOT_TOKEN: to fill in" in out
    assert "ALERT_CHAT_ID: missing" in out


@pytest.mark.parametrize("value", ["false", "", "TRUEE", "0"])
def test_paper_other_than_true_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str], value: str) -> None:
    _write_env(tmp_path, [f"BROKER_PAPER={value}"])
    assert check_env.main(tmp_path) == 1
    assert "BROKER_PAPER" in capsys.readouterr().out
