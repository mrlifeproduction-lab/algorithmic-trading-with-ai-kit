"""Test di fumo della configurazione (prompt 4.4).

Ogni test lavora su una COPIA della configurazione in una cartella temporanea.
"""
from __future__ import annotations

import copy
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

RADICE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RADICE / "src"))

from tsystem.config.config import ConfigError, fingerprint, load_config, validate_config  # noqa: E402


@pytest.fixture()
def base() -> dict[str, Any]:
    """Configurazione reale del progetto, caricata una volta per test."""
    return load_config(RADICE)


def test_configurazione_del_progetto_valida(base: dict[str, Any]) -> None:
    validate_config(base)


def _modifica(base: dict[str, Any], funzione: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    cfg = copy.deepcopy(base)
    funzione(cfg)
    return cfg


CASI_ERRATI: list[tuple[str, Callable[[dict[str, Any]], None]]] = [
    ("modalita live", lambda c: c["settings"]["project"].update(mode="live")),
    ("ticker duplicati", lambda c: c["settings"]["universe"].update(study_tickers=["SPY", "SPY"])),
    ("lista vuota", lambda c: c["settings"]["universe"].update(engine_candidates=[])),
    ("ticker vuoto", lambda c: c["settings"]["universe"].update(safe_candidates=["GLD", " "])),
    ("ticker mancanti", lambda c: c["settings"]["universe"].pop("sleeve_tickers")),
    ("data malformata", lambda c: c["settings"]["windows"].update(selection_start="01/01/2021")),
    ("date in ordine errato", lambda c: c["settings"]["windows"].update(selection_end="2025-06-01")),
    ("somma diversa da 100", lambda c: c["settings"]["allocation"].update(core_pct=80)),
    ("quota fuori intervallo", lambda c: c["settings"]["allocation"].update(core_pct=120, sleeves_pct=-20)),
    ("max_sleeves non intero", lambda c: c["settings"]["allocation"].update(max_sleeves=1.5)),
    ("max_sleeves zero", lambda c: c["settings"]["allocation"].update(max_sleeves=0)),
    ("costo negativo", lambda c: c["settings"]["costs"].update(cost_per_side_pct=-0.1)),
    ("stress minore di 1", lambda c: c["settings"]["costs"].update(cost_stress_multiplier=0.5)),
    ("capitale zero", lambda c: c["settings"]["account"].update(starting_capital=0)),
    ("leva consentita", lambda c: c["risk"].update(leverage_allowed=True)),
    ("soglie invertite", lambda c: c["risk"].update(soft_daily_loss_pct=6)),
    ("chiave rischio mancante", lambda c: c["risk"].pop("max_order_pct")),
    ("blocco mancante", lambda c: c["settings"].pop("costs")),
    ("warmup negativo", lambda c: c["settings"]["data"].update(warmup_days=-1)),
    ("tentativi non interi", lambda c: c["settings"]["data"].update(download_retries=1.5)),
    ("pausa negativa", lambda c: c["settings"]["data"].update(download_pause_seconds=-2)),
    ("soglia qualità zero", lambda c: c["settings"]["data_quality"].update(min_rows=0)),
    ("soglia qualità testo", lambda c: c["settings"]["data_quality"].update(max_gap_calendar_days="5")),
    ("media trend zero", lambda c: c["settings"]["regimes"].update(trend_sma=0)),
    ("tentativi zero", lambda c: c["settings"]["pairing"].update(max_assets_per_sleeve=0)),
    ("incerto non booleano", lambda c: c["settings"]["pairing"].update(allow_uncertain="no")),
    ("fattore core non booleano", lambda c: c["settings"]["sizing"].update(vol_factor_on_core=1)),
    ("ordine minimo negativo", lambda c: c["settings"]["sizing"].update(min_order_value=-1)),
    ("azioni intere non booleano", lambda c: c["settings"]["backtest"].update(whole_shares="si")),
    ("periodi annui zero", lambda c: c["settings"]["metrics"].update(periods_per_year=0)),
    ("periodi annui decimali", lambda c: c["settings"]["metrics"].update(periods_per_year=252.5)),
    ("senza rischio negativo", lambda c: c["settings"]["metrics"].update(risk_free_pct=-1)),
    ("lock nel futuro", lambda c: c["settings"]["windows"].update(lock_start="2999-01-01")),
    ("registro senza percorso", lambda c: c["settings"]["lock"].update(ledger_path="")),
    ("collaudo non booleano", lambda c: c["settings"]["lock"].update(require_validated_backtester="si")),
    ("min trade zero", lambda c: c["settings"]["validation"].update(min_trades=0)),
    ("drawdown oltre 100", lambda c: c["settings"]["validation"].update(max_drawdown_pct=120)),
    ("anni positivi negativi", lambda c: c["settings"]["validation"].update(min_positive_years_pct=-5)),
    ("passo vicini 100", lambda c: c["settings"]["neighbors"].update(step_pct=100)),
    ("passi vicini con zero", lambda c: c["settings"]["neighbors"].update(steps=[-1, 0, 1])),
    ("passi vicini vuoti", lambda c: c["settings"]["neighbors"].update(steps=[])),
    ("vicini superati oltre 100", lambda c: c["settings"]["neighbors"].update(min_pass_pct=150)),
    ("mesi di test zero", lambda c: c["settings"]["walkforward"].update(test_months=0)),
    ("tratti minimi decimali", lambda c: c["settings"]["walkforward"].update(min_segments=2.5)),
    ("trade per tratto negativi", lambda c: c["settings"]["walkforward"].update(min_trades_per_segment=-1)),
    ("tratti superati oltre 100", lambda c: c["settings"]["walkforward"].update(min_pass_pct=101)),
    ("simulazioni zero", lambda c: c["settings"]["montecarlo"].update(n_runs=0)),
    ("seme negativo", lambda c: c["settings"]["montecarlo"].update(seed=-1)),
    ("seme decimale", lambda c: c["settings"]["montecarlo"].update(seed=1.5)),
    ("drawdown p95 oltre 100", lambda c: c["settings"]["montecarlo"].update(max_dd_p95_pct=150)),
    ("campioni positivi negativi", lambda c: c["settings"]["montecarlo"].update(min_positive_pct=-1)),
    ("moltiplicatori non crescenti", lambda c: c["settings"]["stress"].update(multipliers=[3, 1, 2])),
    ("moltiplicatore zero", lambda c: c["settings"]["stress"].update(multipliers=[0, 1, 2])),
    ("cancello fuori elenco", lambda c: c["settings"]["stress"].update(gate_multiplier=2.5)),
    ("cancello diverso dallo stress dei costi", lambda c: c["settings"]["costs"].update(cost_stress_multiplier=3)),
    ("correlazione satelliti oltre 1", lambda c: c["settings"]["selection"].update(max_sleeve_corr=1.2)),
    ("miglioramento negativo", lambda c: c["settings"]["selection"].update(min_improvement_pct=-1)),
    ("trade minimi bloccata zero", lambda c: c["settings"]["selection"].update(min_trades_lock=0)),
    ("intervallo di riselezione zero", lambda c: c["settings"]["reselect"].update(interval_months=0)),
    ("scelte casuali non intere", lambda c: c["settings"]["reselect"].update(random_draws=2.5)),
    ("seme negativo", lambda c: c["settings"]["reselect"].update(seed=-1)),
    ("battere il caso oltre 100", lambda c: c["settings"]["reselect"].update(min_beat_random_pct=120)),
    ("riserva di liquidita negativa", lambda c: c["settings"]["execution"].update(cash_buffer_pct=-1)),
    ("riserva di liquidita 100", lambda c: c["settings"]["execution"].update(cash_buffer_pct=100)),
    ("riserva di liquidita testo", lambda c: c["settings"]["execution"].update(cash_buffer_pct="2")),
    ("stato senza percorso", lambda c: c["settings"]["execution"].pop("state_path")),
    ("stato con percorso assoluto", lambda c: c["settings"]["execution"].update(state_path="/tmp/s.json")),
    ("broker senza sezione", lambda c: c["settings"].pop("broker")),
    ("broker senza indirizzo", lambda c: c["settings"]["broker"].pop("paper_base_url")),
    ("broker indirizzo non paper", lambda c: c["settings"]["broker"].update(
        paper_base_url="https://altro-indirizzo.example")),
    ("broker indirizzo non https", lambda c: c["settings"]["broker"].update(
        paper_base_url="http://paper.example")),
    ("broker timeout zero", lambda c: c["settings"]["broker"].update(timeout_seconds=0)),
    ("broker tentativi non interi", lambda c: c["settings"]["broker"].update(retries=1.5)),
    ("broker pausa negativa", lambda c: c["settings"]["broker"].update(retry_pause_seconds=-2)),
    ("periodi annui incoerenti", lambda c: c["settings"]["metrics"].update(periods_per_year=250)),
    ("tetto ticker oltre 100", lambda c: c["risk"].update(max_ticker_pct=120)),
    ("rischio per operazione zero", lambda c: c["risk"].update(max_risk_per_trade_pct=0)),
    ("drawdown pausa oltre 100", lambda c: c["risk"].update(pause_drawdown_pct=150)),
    ("fattore volatile zero", lambda c: c["settings"]["regimes"].update(volatile_size_factor=0)),
    ("fattore volatile oltre 1", lambda c: c["settings"]["regimes"].update(volatile_size_factor=1.5)),
    ("fascia negativa", lambda c: c["settings"]["regimes"].update(trend_buffer_pct=-0.5)),
    ("orizzonte non intero", lambda c: c["settings"]["asset_study"].update(momentum_horizon=2.5)),
    ("benchmark fuori universo", lambda c: c["settings"]["asset_study"].update(benchmark="XYZ")),
    ("rapporto negativo", lambda c: c["settings"]["asset_study"].update(min_ratio=-1)),
    ("correlazione oltre 1", lambda c: c["settings"]["asset_study"].update(defensive_max_corr=1.5)),
    ("fine dati malformata", lambda c: c["settings"]["data"].update(end="ieri")),
]


@pytest.mark.parametrize("nome,funzione", CASI_ERRATI, ids=[n for n, _ in CASI_ERRATI])
def test_configurazioni_errate_rifiutate(base: dict[str, Any], nome: str, funzione: Callable) -> None:
    with pytest.raises(ConfigError):
        validate_config(_modifica(base, funzione))


def test_finestra_bloccata_corta_da_avviso(base: dict[str, Any]) -> None:
    from datetime import date

    oggi = date.today()
    cfg = _modifica(base, lambda c: c["settings"]["windows"].update(
        selection_start=f"{oggi.year - 5}-01-01",
        selection_end=f"{oggi.year - 1}-01-01",
        lock_start=f"{oggi.year}-{oggi.month:02d}-01",
    ))
    with pytest.warns(UserWarning, match="AVVISO"):
        avvisi = validate_config(cfg)
    assert any("AVVISO" in a for a in avvisi)


def _copia_progetto(tmp_path: Path) -> Path:
    """Copia config e requirements in una cartella temporanea."""
    shutil.copytree(RADICE / "config", tmp_path / "config")
    shutil.copy(RADICE / "requirements.txt", tmp_path / "requirements.txt")
    (tmp_path / "data" / "processed").mkdir(parents=True)
    return tmp_path


def test_impronta_stabile(tmp_path: Path) -> None:
    radice = _copia_progetto(tmp_path)
    cfg = load_config(radice)
    assert fingerprint(cfg, radice) == fingerprint(load_config(radice), radice)
    assert len(fingerprint(cfg, radice)) == 12


def test_impronta_cambia_con_config_e_dati(tmp_path: Path) -> None:
    radice = _copia_progetto(tmp_path)
    prima = fingerprint(load_config(radice), radice)
    cfg = load_config(radice)
    cfg["settings"]["costs"]["cost_per_side_pct"] = 0.06
    assert fingerprint(cfg, radice) != prima
    (radice / "data" / "processed" / "SPY.csv").write_text("date,close\n2024-01-02,1\n", encoding="utf-8")
    assert fingerprint(load_config(radice), radice) != prima


def test_impronta_ignora_env(tmp_path: Path) -> None:
    radice = _copia_progetto(tmp_path)
    prima = fingerprint(load_config(radice), radice)
    (radice / ".env").write_text("BROKER_API_KEY=prova\n", encoding="utf-8")
    assert fingerprint(load_config(radice), radice) == prima


def test_predefiniti_dati(tmp_path: Path) -> None:
    """Se le chiavi di download mancano, valgono i predefiniti."""
    import yaml

    radice = _copia_progetto(tmp_path)
    percorso = radice / "config" / "settings.yaml"
    impostazioni = yaml.safe_load(percorso.read_text(encoding="utf-8"))
    for chiave in ("warmup_days", "end", "download_retries", "download_pause_seconds"):
        impostazioni["data"].pop(chiave)
    percorso.write_text(yaml.safe_dump(impostazioni), encoding="utf-8")
    cfg = load_config(radice)
    validate_config(cfg)
    assert cfg["settings"]["data"]["warmup_days"] == 400
    assert cfg["settings"]["data"]["end"] is None

