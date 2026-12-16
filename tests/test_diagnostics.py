"""Tests of the diagnostic package (prompt 18.1).

All secrets below are SYNTHETIC strings invented for the tests, declared as such: none is a real key.
The .env file is never opened: a spy on open/read_text/read_bytes proves it.
"""
from __future__ import annotations

import builtins
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import diagnostics as dg  # noqa: E402

NOW = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
# SYNTHETIC secrets (invented, not real keys)
FAKE_KEY_ID = "PKTESTSYNTHETIC123456"
FAKE_LONG = "a9F3kQ7zXw2LmN8pR4tY6uV1bC5dE0gH"
FAKE_BOT = "123456789:AAFsyntheticTokenForTestsOnly_1234567"
FAKE_SK = "sk-syntheticKeyForTests1234567890"
FAKE_PASSWORD = "S3cretSynthetic!"
FAKE_EMAIL = "someone.synthetic@example.com"
FAKE_IBAN = "IT60X0542811101000000123456"
SYNTHETIC = [FAKE_KEY_ID, FAKE_LONG, FAKE_BOT, FAKE_SK, FAKE_PASSWORD, FAKE_EMAIL, FAKE_IBAN]


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "config", tmp_path / "config")
    return tmp_path


def run(root: Path, environ: dict[str, str] | None = None) -> str:
    assert dg.main([], root=root, now=NOW, environ=environ if environ is not None else {}) == 0
    return (root / "reports" / "diagnostics_2026-03-10.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- the cleaning
@pytest.mark.parametrize("text,secret", [
    (f"key id {FAKE_KEY_ID} used", FAKE_KEY_ID),
    (f"token {FAKE_LONG} sent", FAKE_LONG),
    (f"POST /bot{FAKE_BOT}/sendMessage", FAKE_BOT),
    (f"bot {FAKE_BOT} failed", FAKE_BOT),
    (f"using {FAKE_SK} for the call", FAKE_SK),
    ("Authorization: Bearer abcDEF123456789xyz", "abcDEF123456789xyz"),
    (f"password={FAKE_PASSWORD}", FAKE_PASSWORD),
    (f'{{"secret": "{FAKE_PASSWORD}"}}', FAKE_PASSWORD),
    (f"APCA-API-SECRET-KEY: {FAKE_LONG}", FAKE_LONG),
    (f"mail {FAKE_EMAIL} sent", FAKE_EMAIL),
    (f"iban {FAKE_IBAN}", FAKE_IBAN),
    ("account number: 123456789012", "123456789012"),
    ("https://user:pw-synthetic@example.com/path", "pw-synthetic"),
])
def test_sanitize_removes_typical_secrets(text: str, secret: str) -> None:
    out = dg.sanitize(text, environ={})
    assert secret not in out
    if not text.startswith("https://user:"):            # an address is cut to its host: nothing is left to mask
        assert dg.MASK in out


def test_sanitize_removes_the_values_of_sensitive_variables() -> None:
    env = {"BROKER_API_KEY": "valueOfTheKey-xyz", "SOMETHING_TOKEN": "tok-synthetic-9", "HARMLESS": "visible-text",
           "ALERT_CHAT_ID": "998877"}
    out = dg.sanitize("a valueOfTheKey-xyz b tok-synthetic-9 c visible-text d 998877", environ=env)
    assert "valueOfTheKey-xyz" not in out and "tok-synthetic-9" not in out and "998877" not in out
    assert "visible-text" in out


def test_sanitize_keeps_what_the_diagnosis_needs() -> None:
    kept = ("client_order_id 2026-03-10-SPY-buy-core status filled qty 12 price 101.25 reason: pause active "
            "order id 7c9e6679-7425-40de-944b-e07fc1f90ae7")
    assert dg.sanitize(kept, environ={}) == kept


def test_web_addresses_keep_only_the_host() -> None:
    out = dg.sanitize("see https://paper-api.example.com/v2/orders?id=abc123&x=1 now", environ={})
    assert out == "see https://paper-api.example.com/… now"


def test_sensitive_fields_are_dropped_by_name() -> None:
    state = {"positions": [{"ticker": "SPY", "account_number": "123"}], "api_key": "x", "counters": {"a": 1},
             "notify": {"chat_id": "9", "ok": True}}
    assert dg.strip_sensitive_fields(state) == {"positions": [{"ticker": "SPY"}], "counters": {"a": 1}, "notify": {"ok": True}}


# ---------------------------------------------------------------- the package
def test_empty_logs_still_give_a_complete_package(root: Path) -> None:
    text = run(root)
    for title in ("Environment and packages", "Preflight", "Health check", "State", "Pause and lock", "Last run of a cycle",
                  "Last 200 events", "Last 50 journal rows", "Last reconciliation", "Last paper / backtest comparison",
                  "Configuration fingerprints"):
        assert f". {title}" in text, title
    assert "no events" in text and "no journal rows yet" in text and "no pause" in text and "absent" in text
    assert "not run by this script" in text and "KEY, SECRET, TOKEN, PASSWORD" in text


def test_the_package_reports_state_pause_events_and_journal(root: Path) -> None:
    (root / "state").mkdir()
    (root / "logs").mkdir()
    (root / "state" / "state.json").write_text(json.dumps({"schema_version": 1, "last_evening_run": "2026-03-09",
                                                           "positions": [], "api_key": "dropped-value-xyz"}), encoding="utf-8")
    (root / "state" / "PAUSE").write_text(json.dumps({"reason": "manual test pause", "origin": "manual", "details": {}}),
                                          encoding="utf-8")
    events = [{"time_utc": f"2026-03-09T20:{i % 60:02d}:00+00:00", "level": "INFO", "code": "EVE_01_BLOCK",
               "message": f"event {i}", "details": {}} for i in range(250)]
    (root / "logs" / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\nnot json at all\n", encoding="utf-8")
    header = "session_date,signal_date,component,ticker,side,qty,fill_price,ref_price,client_order_id,kind,costs,note"
    rows = [f"2026-03-{d:02d},2026-03-{d - 1:02d},core,SPY,buy,1,100,100,id-{d},entry,," for d in range(1, 9)]
    (root / "logs" / "journal.csv").write_text("\n".join([header] + rows) + "\n", encoding="utf-8")
    text = run(root)
    assert '"last_evening_run": "2026-03-09"' in text and "dropped-value-xyz" not in text
    assert "PAUSE ON" in text and "manual test pause" in text
    assert "event 249" in text and "event 49" not in text and "UNREADABLE_LINE" in text      # last 200 only
    assert "id-8" in text and "session_date,signal_date" in text


def test_a_damaged_state_is_declared_not_hidden(root: Path) -> None:
    (root / "state").mkdir()
    (root / "state" / "state.json").write_text('{"schema_version": 1, "positions": [', encoding="utf-8")
    assert "UNREADABLE state file" in run(root)


def test_a_broken_configuration_still_gives_a_package(root: Path) -> None:
    (root / "config" / "settings.yaml").write_text("not: [valid", encoding="utf-8")
    text = run(root)
    assert "Configuration problem" in text and "not available: configuration unreadable" in text


def test_secrets_in_the_logs_never_reach_the_package(root: Path) -> None:
    (root / "logs").mkdir()
    leaky = {"time_utc": "2026-03-09T20:00:00+00:00", "level": "CRITICAL", "code": "BROKER_AUTH",
             "message": f"keys refused: {FAKE_KEY_ID} {FAKE_LONG} password={FAKE_PASSWORD} {FAKE_EMAIL}",
             "details": {"url": f"https://user:{FAKE_PASSWORD}@host.example.com/x?token={FAKE_SK}", "iban": FAKE_IBAN,
                         "bot": FAKE_BOT}}
    (root / "logs" / "events.jsonl").write_text(json.dumps(leaky) + "\n", encoding="utf-8")
    (root / "logs" / "last_run.json").write_text(json.dumps({"message": f"error with {FAKE_SK}"}), encoding="utf-8")
    text = run(root, environ={"BROKER_API_SECRET": "environment-secret-value"})
    for secret in SYNTHETIC + ["environment-secret-value"]:
        assert secret not in text, secret
    assert "BROKER_AUTH" in text and "keys refused" in text            # the rest stays readable


def test_the_fingerprints_are_the_real_hashes_and_stay_readable(root: Path) -> None:
    import hashlib
    text = run(root)
    for name in ("strategies", "settings"):
        digest = hashlib.sha256((root / "config" / f"{name}.yaml").read_bytes()).hexdigest()
        assert digest in text


def test_a_second_run_on_the_same_day_does_not_overwrite(root: Path) -> None:
    run(root)
    assert dg.main([], root=root, now=NOW, environ={}) == 0
    assert sorted(p.name for p in (root / "reports").glob("diagnostics_*")) == [
        "diagnostics_2026-03-10-2.md", "diagnostics_2026-03-10.md"]


# ---------------------------------------------------------------- what it must never do
def test_the_env_file_is_never_opened(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (root / ".env").write_text("BROKER_API_KEY=file-secret-value-123\nBROKER_API_SECRET=file-secret-value-456\n", encoding="utf-8")
    touched: list[str] = []
    real_open, real_text, real_bytes = builtins.open, Path.read_text, Path.read_bytes

    def spy_open(file, *a, **k):
        touched.append(str(file))
        return real_open(file, *a, **k)

    def spy_text(self, *a, **k):
        touched.append(str(self))
        return real_text(self, *a, **k)

    def spy_bytes(self, *a, **k):
        touched.append(str(self))
        return real_bytes(self, *a, **k)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(Path, "read_text", spy_text)
    monkeypatch.setattr(Path, "read_bytes", spy_bytes)
    text = run(root)
    monkeypatch.undo()
    assert touched and not [p for p in touched if p.endswith(".env") or "/.env" in p]
    assert "file-secret-value" not in text


def test_it_changes_nothing_but_the_package(root: Path) -> None:
    (root / "state").mkdir()
    (root / "state" / "state.json").write_text('{"schema_version": 1, "positions": []}', encoding="utf-8")
    (root / "state" / "PAUSE").write_text('{"reason": "r", "origin": "manual", "details": {}}', encoding="utf-8")
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    run(root)
    after = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert {k for k in after if k not in before or after[k] != before[k]} == {Path("reports/diagnostics_2026-03-10.md")}


def test_the_script_has_no_network_and_no_state_writing_code() -> None:
    source = (ROOT / "scripts" / "diagnostics.py").read_text(encoding="utf-8")
    for forbidden in ("import requests", "import urllib", "from urllib", "import socket", "from_environment", "load_dotenv",
                      "save_state", "killswitch.pause(", "load_lock", "subprocess", "unlink"):
        assert forbidden not in source, forbidden


# ---------------------------------------------------------------- the documents
def test_the_documents_have_the_required_points() -> None:
    guide = (ROOT / "docs" / "GUIDED_DIAGNOSIS.md").read_text(encoding="utf-8")
    for needle in ("at least THREE hypotheses", "READ ONLY", "WAIT for my explicit confirmation", "docs/incidents/<date>-<slug>.md", "Symptom",
                   "Regression test", "FAIL before the fix", "RESUME OPERATIONS", "KEY, SECRET, TOKEN, PASSWORD", "Reply to me in the language I write in."):
        assert needle in guide, needle
    inc = (ROOT / "docs" / "INCIDENTS.md").read_text(encoding="utf-8")
    assert 'python scripts/pause.py --reason "<short reason>"' in inc
    for needle in ("python scripts/diagnostics.py", "NEW Claude session", "FAILS before and PASSES after", "RESUME OPERATIONS",
                   "propose_change.py", "1.", "6."):
        assert needle in inc, needle
    assert (ROOT / "docs" / "incidents").is_dir()
