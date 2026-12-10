"""Test di scripts/check_env.py su file .env TEMPORANEI (mai quello reale)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_env", RADICE / "scripts" / "check_env.py")
check_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_env)  # type: ignore[union-attr]

VALORE_SEGRETO = "valore-segreto-di-prova-123"


def _scrivi_env(cartella: Path, righe: list[str]) -> None:
    """Crea un .env temporaneo nella cartella indicata."""
    (cartella / ".env").write_text("\n".join(righe) + "\n", encoding="utf-8")


def test_stati_delle_chiavi() -> None:
    valori = {"A": VALORE_SEGRETO, "B": "INSERISCI_QUI", "C": ""}
    assert check_env.stato_chiave(valori, "A") == "presente"
    assert check_env.stato_chiave(valori, "B") == "da compilare"
    assert check_env.stato_chiave(valori, "C") == "mancante"
    assert check_env.stato_chiave(valori, "D") == "mancante"


def test_env_assente(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert check_env.main(tmp_path) == 2
    assert "non esiste" in capsys.readouterr().out


def test_env_completo_non_mostra_valori(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _scrivi_env(tmp_path, [
        f"BROKER_API_KEY={VALORE_SEGRETO}",
        f"BROKER_API_SECRET={VALORE_SEGRETO}",
        "BROKER_PAPER=true",
        "ALERT_BOT_TOKEN=INSERISCI_QUI",
        "",
    ])
    codice = check_env.main(tmp_path)
    uscita = capsys.readouterr().out
    assert codice == 0
    assert VALORE_SEGRETO not in uscita
    assert str(len(VALORE_SEGRETO)) not in uscita
    assert "BROKER_API_KEY: presente" in uscita
    assert "ALERT_BOT_TOKEN: da compilare" in uscita
    assert "ALERT_CHAT_ID: mancante" in uscita


@pytest.mark.parametrize("valore", ["false", "", "TRUEE", "0"])
def test_paper_diverso_da_true_fallisce(tmp_path: Path, capsys: pytest.CaptureFixture[str], valore: str) -> None:
    _scrivi_env(tmp_path, [f"BROKER_PAPER={valore}"])
    assert check_env.main(tmp_path) == 1
    assert "BROKER_PAPER" in capsys.readouterr().out
