"""Configuration smoke tests (prompt 4.4).

Every test works on a COPY of the configuration in a temporary folder.
"""
from __future__ import annotations

import copy
import shutil
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import ConfigError, fingerprint, load_config, validate_config  # noqa: E402


@pytest.fixture()
def base() -> dict[str, Any]:
    """Real project configuration, loaded once per test."""
    return load_config(ROOT)


def test_project_configuration_valid(base: dict[str, Any]) -> None:
    validate_config(base)


def _modify(base: dict[str, Any], function: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    cfg = copy.deepcopy(base)
    function(cfg)
    return cfg


BAD_CASES: list[tuple[str, Callable[[dict[str, Any]], None]]] = [
    ("live mode", lambda c: c["settings"]["project"].update(mode="live")),
    ("duplicate tickers", lambda c: c["settings"]["universe"].update(study_tickers=["SPY", "SPY"])),
    ("empty list", lambda c: c["settings"]["universe"].update(engine_candidates=[])),
    ("empty ticker", lambda c: c["settings"]["universe"].update(safe_candidates=["GLD", " "])),
    ("missing tickers", lambda c: c["settings"]["universe"].pop("sleeve_tickers")),
    ("malformed date", lambda c: c["settings"]["windows"].update(selection_start="01/01/2021")),
    ("dates in wrong order", lambda c: c["settings"]["windows"].update(selection_end="2025-06-01")),
    ("sum not 100", lambda c: c["settings"]["allocation"].update(core_pct=80)),
    ("share out of range", lambda c: c["settings"]["allocation"].update(core_pct=120, sleeves_pct=-20)),
    ("max_sleeves not integer", lambda c: c["settings"]["allocation"].update(max_sleeves=1.5)),
    ("max_sleeves zero", lambda c: c["settings"]["allocation"].update(max_sleeves=0)),
    ("negative cost", lambda c: c["settings"]["costs"].update(cost_per_side_pct=-0.1)),
    ("stress below 1", lambda c: c["settings"]["costs"].update(cost_stress_multiplier=0.5)),
    ("zero capital", lambda c: c["settings"]["account"].update(starting_capital=0)),
    ("leverage allowed", lambda c: c["risk"].update(leverage_allowed=True)),
    ("inverted thresholds", lambda c: c["risk"].update(soft_daily_loss_pct=6)),
    ("missing risk key", lambda c: c["risk"].pop("max_order_pct")),
    ("missing block", lambda c: c["settings"].pop("costs")),
    ("negative warmup", lambda c: c["settings"]["data"].update(warmup_days=-1)),
    ("non-integer retries", lambda c: c["settings"]["data"].update(download_retries=1.5)),
    ("negative pause", lambda c: c["settings"]["data"].update(download_pause_seconds=-2)),
    ("zero quality threshold", lambda c: c["settings"]["data_quality"].update(min_rows=0)),
    ("text quality threshold", lambda c: c["settings"]["data_quality"].update(max_gap_calendar_days="5")),
    ("zero trend average", lambda c: c["settings"]["regimes"].update(trend_sma=0)),
    ("zero assets per sleeve", lambda c: c["settings"]["pairing"].update(max_assets_per_sleeve=0)),
    ("uncertain not boolean", lambda c: c["settings"]["pairing"].update(allow_uncertain="no")),
    ("core factor not boolean", lambda c: c["settings"]["sizing"].update(vol_factor_on_core=1)),
    ("negative minimum order", lambda c: c["settings"]["sizing"].update(min_order_value=-1)),
    ("whole shares not boolean", lambda c: c["settings"]["backtest"].update(whole_shares="yes")),
    ("zero periods per year", lambda c: c["settings"]["metrics"].update(periods_per_year=0)),
    ("decimal periods per year", lambda c: c["settings"]["metrics"].update(periods_per_year=252.5)),
    ("negative risk free", lambda c: c["settings"]["metrics"].update(risk_free_pct=-1)),
    ("lock in the future", lambda c: c["settings"]["windows"].update(lock_start="2999-01-01")),
    ("ledger without path", lambda c: c["settings"]["lock"].update(ledger_path="")),
    ("acceptance not boolean", lambda c: c["settings"]["lock"].update(require_validated_backtester="yes")),
    ("zero min trades", lambda c: c["settings"]["validation"].update(min_trades=0)),
    ("drawdown above 100", lambda c: c["settings"]["validation"].update(max_drawdown_pct=120)),
    ("negative positive years", lambda c: c["settings"]["validation"].update(min_positive_years_pct=-5)),
    ("neighbor step 100", lambda c: c["settings"]["neighbors"].update(step_pct=100)),
    ("neighbor steps with zero", lambda c: c["settings"]["neighbors"].update(steps=[-1, 0, 1])),
    ("empty neighbor steps", lambda c: c["settings"]["neighbors"].update(steps=[])),
    ("neighbors passed above 100", lambda c: c["settings"]["neighbors"].update(min_pass_pct=150)),
    ("zero test months", lambda c: c["settings"]["walkforward"].update(test_months=0)),
    ("decimal min segments", lambda c: c["settings"]["walkforward"].update(min_segments=2.5)),
    ("negative trades per segment", lambda c: c["settings"]["walkforward"].update(min_trades_per_segment=-1)),
    ("segments passed above 100", lambda c: c["settings"]["walkforward"].update(min_pass_pct=101)),
    ("zero runs", lambda c: c["settings"]["montecarlo"].update(n_runs=0)),
    ("negative seed", lambda c: c["settings"]["montecarlo"].update(seed=-1)),
    ("decimal seed", lambda c: c["settings"]["montecarlo"].update(seed=1.5)),
    ("p95 drawdown above 100", lambda c: c["settings"]["montecarlo"].update(max_dd_p95_pct=150)),
    ("negative positive samples", lambda c: c["settings"]["montecarlo"].update(min_positive_pct=-1)),
    ("non-increasing multipliers", lambda c: c["settings"]["stress"].update(multipliers=[3, 1, 2])),
    ("zero multiplier", lambda c: c["settings"]["stress"].update(multipliers=[0, 1, 2])),
    ("gate not in list", lambda c: c["settings"]["stress"].update(gate_multiplier=2.5)),
    ("gate different from cost stress", lambda c: c["settings"]["costs"].update(cost_stress_multiplier=3)),
    ("sleeve correlation above 1", lambda c: c["settings"]["selection"].update(max_sleeve_corr=1.2)),
    ("negative improvement", lambda c: c["settings"]["selection"].update(min_improvement_pct=-1)),
    ("zero min lock trades", lambda c: c["settings"]["selection"].update(min_trades_lock=0)),
    ("zero reselect interval", lambda c: c["settings"]["reselect"].update(interval_months=0)),
    ("non-integer random draws", lambda c: c["settings"]["reselect"].update(random_draws=2.5)),
    ("negative seed (2)", lambda c: c["settings"]["reselect"].update(seed=-1)),
    ("beat random above 100", lambda c: c["settings"]["reselect"].update(min_beat_random_pct=120)),
    ("negative cash buffer", lambda c: c["settings"]["execution"].update(cash_buffer_pct=-1)),
    ("cash buffer 100", lambda c: c["settings"]["execution"].update(cash_buffer_pct=100)),
    ("text cash buffer", lambda c: c["settings"]["execution"].update(cash_buffer_pct="2")),
    ("state without path", lambda c: c["settings"]["execution"].pop("state_path")),
    ("state with absolute path", lambda c: c["settings"]["execution"].update(state_path="/tmp/s.json")),
    ("unknown market time zone", lambda c: c["settings"]["execution"].update(market_timezone="Mars/Olympus")),
    ("malformed open time", lambda c: c["settings"]["execution"].update(market_open_time="9h30")),
    ("open time not quoted", lambda c: c["settings"]["execution"].update(market_open_time=570)),
    ("open after close", lambda c: c["settings"]["execution"].update(market_open_time="17:00")),
    ("zero lock age", lambda c: c["settings"]["execution"].update(lock_max_age_minutes=0)),
    ("non-integer freshness retries", lambda c: c["settings"]["execution"].update(data_freshness_retries=2.5)),
    ("missing blocks limit", lambda c: c["settings"]["execution"].pop("max_consecutive_blocks")),
    ("broker without section", lambda c: c["settings"].pop("broker")),
    ("broker without address", lambda c: c["settings"]["broker"].pop("paper_base_url")),
    ("broker address not paper", lambda c: c["settings"]["broker"].update(
        paper_base_url="https://other-address.example")),
    ("broker address not https", lambda c: c["settings"]["broker"].update(
        paper_base_url="http://paper.example")),
    ("broker zero timeout", lambda c: c["settings"]["broker"].update(timeout_seconds=0)),
    ("broker non-integer retries", lambda c: c["settings"]["broker"].update(retries=1.5)),
    ("broker negative pause", lambda c: c["settings"]["broker"].update(retry_pause_seconds=-2)),
    ("inconsistent periods per year", lambda c: c["settings"]["metrics"].update(periods_per_year=250)),
    ("ticker cap above 100", lambda c: c["risk"].update(max_ticker_pct=120)),
    ("zero risk per trade", lambda c: c["risk"].update(max_risk_per_trade_pct=0)),
    ("pause drawdown above 100", lambda c: c["risk"].update(pause_drawdown_pct=150)),
    ("zero volatile factor", lambda c: c["settings"]["regimes"].update(volatile_size_factor=0)),
    ("volatile factor above 1", lambda c: c["settings"]["regimes"].update(volatile_size_factor=1.5)),
    ("negative buffer", lambda c: c["settings"]["regimes"].update(trend_buffer_pct=-0.5)),
    ("non-integer horizon", lambda c: c["settings"]["asset_study"].update(momentum_horizon=2.5)),
    ("benchmark outside universe", lambda c: c["settings"]["asset_study"].update(benchmark="XYZ")),
    ("negative ratio", lambda c: c["settings"]["asset_study"].update(min_ratio=-1)),
    ("correlation above 1", lambda c: c["settings"]["asset_study"].update(defensive_max_corr=1.5)),
    ("malformed data end", lambda c: c["settings"]["data"].update(end="yesterday")),
    ("alerts without section", lambda c: c["settings"].pop("alerts")),
    ("alerts enabled not boolean", lambda c: c["settings"]["alerts"].update(enabled="yes")),
    ("alerts url not https", lambda c: c["settings"]["alerts"].update(service_url="http://x.example/{token}")),
    ("alerts url without token", lambda c: c["settings"]["alerts"].update(service_url="https://x.example/send")),
    ("alerts zero timeout", lambda c: c["settings"]["alerts"].update(timeout_seconds=0)),
    ("alerts non-integer daily limit", lambda c: c["settings"]["alerts"].update(max_per_day=2.5)),
    ("alerts missing log days", lambda c: c["settings"]["alerts"].pop("log_days")),
    ("alerts empty chat field", lambda c: c["settings"]["alerts"].update(chat_field=" ")),
    ("scheduler without section", lambda c: c["settings"].pop("scheduler")),
    ("scheduler zero poll", lambda c: c["settings"]["scheduler"].update(poll_minutes=0)),
    ("scheduler poll above 60", lambda c: c["settings"]["scheduler"].update(poll_minutes=90)),
    ("scheduler non-integer tick", lambda c: c["settings"]["scheduler"].update(tick_minutes=7.5)),
    ("scheduler poll not dividing 60", lambda c: c["settings"]["scheduler"].update(poll_minutes=25, tick_minutes=50)),
    ("compare without section", lambda c: c["settings"].pop("compare")),
    ("compare zero fill threshold", lambda c: c["settings"]["compare"].update(max_fill_bps=0)),
    ("compare unmatched above 100", lambda c: c["settings"]["compare"].update(max_unmatched_pct=150)),
    ("compare negative gap", lambda c: c["settings"]["compare"].update(max_gap_pct=-1)),
    ("compare non-integer sessions", lambda c: c["settings"]["compare"].update(min_tracking_sessions=2.5)),
    ("kill without section", lambda c: c["settings"].pop("kill")),
    ("kill multiple below 1", lambda c: c["settings"]["kill"].update(kill_multiple=0.9)),
    ("kill watch fraction 1", lambda c: c["settings"]["kill"].update(watch_fraction=1)),
    ("kill watch fraction 0", lambda c: c["settings"]["kill"].update(watch_fraction=0)),
    ("kill excess above 100", lambda c: c["settings"]["kill"].update(anomaly_stop_excess_pct=120)),
    ("kill window not integer", lambda c: c["settings"]["kill"].update(anomaly_window_trades=2.5)),
    ("kill sessions zero", lambda c: c["settings"]["kill"].update(watch_to_active_sessions=0)),
    ("rotation without section", lambda c: c["settings"].pop("rotation")),
    ("rotation factor above 1", lambda c: c["settings"]["rotation"].update(entry_size_factor=1.5)),
    ("rotation factor zero", lambda c: c["settings"]["rotation"].update(entry_size_factor=0)),
    ("rotation sessions not integer", lambda c: c["settings"]["rotation"].update(ramp_sessions=2.5)),
    ("change without section", lambda c: c["settings"].pop("change")),
    ("change cooling zero", lambda c: c["settings"]["change"].update(cooling_days=0)),
    ("change cooling not integer", lambda c: c["settings"]["change"].update(cooling_days=2.5)),
    ("change trigger not boolean", lambda c: c["settings"]["change"].update(require_trigger="yes")),
    ("rotation sessions zero", lambda c: c["settings"]["rotation"].update(ramp_sessions=0)),
    ("scheduler tick below poll", lambda c: c["settings"]["scheduler"].update(poll_minutes=15, tick_minutes=10)),
]


@pytest.mark.parametrize("name,function", BAD_CASES, ids=[n for n, _ in BAD_CASES])
def test_bad_configurations_refused(base: dict[str, Any], name: str, function: Callable) -> None:
    with pytest.raises(ConfigError):
        validate_config(_modify(base, function))


def test_short_lock_window_gives_warning(base: dict[str, Any]) -> None:
    from datetime import date

    today = date.today()
    cfg = _modify(base, lambda c: c["settings"]["windows"].update(
        selection_start=f"{today.year - 5}-01-01",
        selection_end=f"{today.year - 1}-01-01",
        lock_start=f"{today.year}-{today.month:02d}-01",
    ))
    with pytest.warns(UserWarning, match="WARNING"):
        warns = validate_config(cfg)
    assert any("WARNING" in a for a in warns)


def _copy_project(tmp_path: Path) -> Path:
    """Copies config and requirements into a temporary folder."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copy(ROOT / "requirements.txt", tmp_path / "requirements.txt")
    (tmp_path / "data" / "processed").mkdir(parents=True)
    return tmp_path


def test_fingerprint_stable(tmp_path: Path) -> None:
    root = _copy_project(tmp_path)
    cfg = load_config(root)
    assert fingerprint(cfg, root) == fingerprint(load_config(root), root)
    assert len(fingerprint(cfg, root)) == 12


def test_fingerprint_changes_with_config_and_data(tmp_path: Path) -> None:
    root = _copy_project(tmp_path)
    before = fingerprint(load_config(root), root)
    cfg = load_config(root)
    cfg["settings"]["costs"]["cost_per_side_pct"] = 0.06
    assert fingerprint(cfg, root) != before
    (root / "data" / "processed" / "SPY.csv").write_text("date,close\n2024-01-02,1\n", encoding="utf-8")
    assert fingerprint(load_config(root), root) != before


def test_fingerprint_ignores_env(tmp_path: Path) -> None:
    root = _copy_project(tmp_path)
    before = fingerprint(load_config(root), root)
    (root / ".env").write_text("BROKER_API_KEY=test\n", encoding="utf-8")
    assert fingerprint(load_config(root), root) == before


def test_data_defaults(tmp_path: Path) -> None:
    """If the download keys are missing, the defaults apply."""
    import yaml

    root = _copy_project(tmp_path)
    path = root / "config" / "settings.yaml"
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    for key in ("warmup_days", "end", "download_retries", "download_pause_seconds"):
        settings["data"].pop(key)
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    cfg = load_config(root)
    validate_config(cfg)
    assert cfg["settings"]["data"]["warmup_days"] == 400
    assert cfg["settings"]["data"]["end"] is None
