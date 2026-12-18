"""Tests of the trading mode (paper by default, live only after a protected activation). Keys are FAKE."""
from __future__ import annotations

import copy
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from tsystem.config.config import ConfigError, load_config, validate_config  # noqa: E402
from tsystem.execution import alpaca_adapter as aa  # noqa: E402
from tsystem.execution import trading_mode as tm  # noqa: E402
from tsystem.execution.broker_base import BrokerAuthError, BrokerError  # noqa: E402
from tsystem.execution.dry_run import DryRunBroker  # noqa: E402
from tsystem.execution.fake_broker import FakeBroker  # noqa: E402

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
PAPER_ENV = {"BROKER_API_KEY": "PKFAKEPAPERKEY001", "BROKER_API_SECRET": "FAKE-PAPER-SECRET-001", "BROKER_PAPER": "true"}
LIVE_ENV = {"LIVE_BROKER_API_KEY": "AKFAKELIVEKEY001", "LIVE_BROKER_API_SECRET": "FAKE-LIVE-SECRET-001"}


@pytest.fixture()
def cfg() -> dict[str, Any]:
    return load_config(ROOT)


def project(tmp_path: Path, live_keys: bool = True, preflight: bool = True, **preflight_kw: Any) -> Path:
    root = tmp_path / "proj"
    (root / "state").mkdir(parents=True)
    shutil.copytree(ROOT / "config", root / "config")          # the switch to live reads the registry (no strategy on trial)
    env = dict(PAPER_ENV, **(LIVE_ENV if live_keys else {}))
    (root / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
    if preflight:
        record = {"time_utc": (NOW - timedelta(hours=2)).isoformat(), "ok": True, "tests_run": True, "mode": "paper"}
        record.update(preflight_kw)
        (root / tm.PREFLIGHT_FILE).write_text(json.dumps(record), encoding="utf-8")
    return root


# ------------------------------------------------------------------ the mode file

def test_default_and_every_doubt_is_paper(tmp_path):
    root = project(tmp_path)
    assert tm.read_mode(root) == "paper"
    f = root / tm.MODE_FILE
    for text in ("", "not json", "[]", '{"mode": "live"}', '{"mode": "LIVE", "phrase_accepted": true}',
                 json.dumps({"mode": "live", "disclaimer_version": "1", "disclaimer_sha256": "x", "phrase_accepted": True})):
        f.write_text(text, encoding="utf-8")
        assert tm.read_mode(root) == "paper", text


def test_activation_needs_everything(tmp_path):
    root = project(tmp_path)
    with pytest.raises(tm.ModeError, match="tick the box"):
        tm.activate_live(root, False, tm.ACCEPT_PHRASE, NOW)
    for bad in ("", "i accept", tm.ACCEPT_PHRASE + "!"):
        with pytest.raises(tm.ModeError, match="exactly"):
            tm.activate_live(root, True, bad, NOW)
    assert tm.read_mode(root) == "paper"
    assert tm.activate_live(root, True, f"  {tm.ACCEPT_PHRASE} ", NOW)["mode"] == "live"
    assert tm.read_mode(root) == "live"


def test_activation_refused_without_live_keys_or_recent_preflight(tmp_path):
    no_keys = project(tmp_path / "a", live_keys=False)
    with pytest.raises(tm.ModeError, match="Live keys") as e:
        tm.activate_live(no_keys, True, tm.ACCEPT_PHRASE, NOW)
    assert [c["id"] for c in e.value.unmet] == ["live_keys"]
    no_pre = project(tmp_path / "b", preflight=False)
    with pytest.raises(tm.ModeError, match="preflight"):
        tm.activate_live(no_pre, True, tm.ACCEPT_PHRASE, NOW)
    placeholder = project(tmp_path / "c")
    (placeholder / ".env").write_text("LIVE_BROKER_API_KEY=PUT_YOUR_KEY_HERE\nLIVE_BROKER_API_SECRET=x12345\n", encoding="utf-8")
    assert not tm.live_keys_present(placeholder)
    for sub in (no_keys, no_pre, placeholder):
        assert tm.read_mode(sub) == "paper"


@pytest.mark.parametrize("kw,why", [
    ({"ok": False}, "did not pass"),
    ({"tests_run": False}, "did not pass"),
    ({"mode": "live"}, "did not pass"),
    ({"time_utc": (NOW - timedelta(hours=25)).isoformat()}, "older than 24 hours"),
    ({"time_utc": (NOW + timedelta(hours=3)).isoformat()}, "older than 24 hours"),
    ({"time_utc": "garbage"}, "not been run"),
])
def test_preflight_must_be_a_recent_complete_pass_in_paper(tmp_path, kw, why):
    root = project(tmp_path, **kw)
    ok, detail = tm.preflight_fresh(root, NOW)
    assert not ok and why in detail


def test_changing_the_disclaimer_cancels_an_old_acceptance(tmp_path, monkeypatch):
    root = project(tmp_path)
    tm.activate_live(root, True, tm.ACCEPT_PHRASE, NOW)
    assert tm.read_mode(root) == "live"
    monkeypatch.setattr(tm, "DISCLAIMER_TEXT", tm.DISCLAIMER_TEXT + "\nNew sentence.")
    assert tm.read_mode(root) == "paper"


def test_going_back_to_paper_and_reset_at_start(tmp_path):
    root = project(tmp_path)
    tm.activate_live(root, True, tm.ACCEPT_PHRASE, NOW)
    assert tm.reset_to_paper_at_start(root) is True
    assert tm.read_mode(root) == "paper" and json.loads((root / tm.MODE_FILE).read_text())["mode"] == "paper"
    assert tm.reset_to_paper_at_start(root) is False
    tm.activate_live(root, True, tm.ACCEPT_PHRASE, NOW)
    tm.set_paper(root, "test")
    assert tm.read_mode(root) == "paper"
    assert tm.reset_to_paper_at_start(project(tmp_path / "x")) is False         # no file: nothing is created
    assert not (tmp_path / "x" / "proj" / tm.MODE_FILE).exists()


# ------------------------------------------------------------------ the limits

def test_live_limits_are_tighter_and_never_looser(cfg):
    live = tm.limits_for_mode(cfg, "live")
    for name in tm.SCALED_LIMITS:
        assert live["risk"][name] == pytest.approx(cfg["risk"][name] * 0.5) and live["risk"][name] < cfg["risk"][name]
    assert live["risk"]["leverage_allowed"] is False
    assert tm.limits_for_mode(cfg, "paper") is cfg and cfg["risk"]["max_order_pct"] == 75   # the original is untouched
    validate_config(live)                                                                    # still a valid configuration


@pytest.mark.parametrize("factor", [0, -1, 1.5, True, "0.5", None])
def test_a_factor_that_would_loosen_the_limits_is_refused(cfg, factor):
    bad = copy.deepcopy(cfg)
    bad["risk"]["live_limit_factor"] = factor
    with pytest.raises(tm.ModeError):
        tm.limits_for_mode(bad, "live")
    with pytest.raises(ConfigError):
        validate_config(bad)


def test_cfg_for_broker_follows_the_mode_of_the_broker(cfg):
    class LiveFake(FakeBroker):
        mode = "live"
    assert tm.cfg_for_broker(cfg, FakeBroker()) is cfg
    assert tm.cfg_for_broker(cfg, LiveFake())["risk"]["max_order_pct"] == 37.5
    assert DryRunBroker(LiveFake()).mode == "live" and DryRunBroker(FakeBroker()).mode == "paper"


# ------------------------------------------------------------------ the adapter

def test_paper_is_the_default_and_uses_paper_keys_and_address(cfg):
    b = aa.AlpacaPaperBroker(cfg, env={**PAPER_ENV, **LIVE_ENV})
    assert b.mode == "paper" and b._base == aa.PAPER_BASE_URL and b._headers["APCA-API-KEY-ID"] == PAPER_ENV["BROKER_API_KEY"]


def test_live_uses_only_live_keys_and_the_live_address(cfg):
    b = aa.AlpacaPaperBroker(cfg, env=LIVE_ENV, mode="live")
    assert b.mode == "live" and b._base == aa.LIVE_BASE_URL and b._headers["APCA-API-KEY-ID"] == LIVE_ENV["LIVE_BROKER_API_KEY"]
    with pytest.raises(BrokerAuthError, match="LIVE_BROKER_API_KEY"):
        aa.AlpacaPaperBroker(cfg, env=PAPER_ENV, mode="live")                 # paper keys never reach the live address
    with pytest.raises(BrokerAuthError, match="BROKER_API_KEY"):
        aa.AlpacaPaperBroker(cfg, env=LIVE_ENV | {"BROKER_PAPER": "true"})    # live keys never reach the paper address
    with pytest.raises(BrokerError, match="Unknown mode"):
        aa.AlpacaPaperBroker(cfg, env=PAPER_ENV, mode="demo")


def test_live_keys_are_redacted_from_messages(cfg):
    b = aa.AlpacaPaperBroker(cfg, env=LIVE_ENV, mode="live")
    assert LIVE_ENV["LIVE_BROKER_API_SECRET"] not in b._clean(f"error {LIVE_ENV['LIVE_BROKER_API_SECRET']} here")


def test_from_environment_reads_the_mode_file(tmp_path, cfg, monkeypatch, capsys):
    for name in (*PAPER_ENV, *LIVE_ENV):
        monkeypatch.delenv(name, raising=False)
    root = project(tmp_path)
    paper = aa.AlpacaPaperBroker.from_environment(cfg, root)
    assert paper.mode == "paper" and "LIVE MODE" not in capsys.readouterr().out
    tm.activate_live(root, True, tm.ACCEPT_PHRASE, NOW)
    live = aa.AlpacaPaperBroker.from_environment(cfg, root)
    assert live.mode == "live" and live._base == aa.LIVE_BASE_URL and "LIVE MODE" in capsys.readouterr().out
    for name in (*PAPER_ENV, *LIVE_ENV):
        monkeypatch.delenv(name, raising=False)
    (root / ".env").write_text("".join(f"{k}={v}\n" for k, v in PAPER_ENV.items()), encoding="utf-8")   # live keys removed
    with pytest.raises(BrokerAuthError):
        aa.AlpacaPaperBroker.from_environment(cfg, root)                       # it does NOT fall back to paper keys
    for name in (*PAPER_ENV, *LIVE_ENV):
        monkeypatch.delenv(name, raising=False)


def test_the_configuration_still_refuses_a_mode_other_than_paper(cfg):
    bad = copy.deepcopy(cfg)
    bad["settings"]["project"]["mode"] = "live"
    with pytest.raises(ConfigError, match="Mode not allowed"):
        validate_config(bad)                  # «live» is NEVER set in the settings: it is an operational state
