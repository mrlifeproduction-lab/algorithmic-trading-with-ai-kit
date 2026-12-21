"""Tests of the local web interface (src/tsystem/web).

All data are SYNTHETIC and declared as such, in a temporary folder. No network, no broker, no real .env.
The server is started on a free port of 127.0.0.1 and queried with the standard library.
"""
from __future__ import annotations

import http.client
import json
import shutil
import sys
import threading
import time
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tsystem.config.config import load_config, validate_config  # noqa: E402
from tsystem.execution.state import empty_state, save_state  # noqa: E402
from tsystem.learning import change_log  # noqa: E402
from tsystem.monitoring import journal as jr  # noqa: E402
from tsystem.monitoring import snapshots as sn  # noqa: E402
from tsystem.web import commands as cm  # noqa: E402
from tsystem.web import data as wd  # noqa: E402
from tsystem.web import server as srv  # noqa: E402
from tsystem.web import settings_edit as se  # noqa: E402

FAKE_SECRET = "FAKESECRET-WEB-9f2c71"   # recognizable, made up: it must never appear in any answer
NOW = datetime(2024, 3, 15, 12, 0, tzinfo=timezone.utc)


def make_root(tmp_path: Path, with_data: bool = False, with_env: bool = False) -> Path:
    """A temporary project folder: the real configuration, plus (optionally) SYNTHETIC registers."""
    root = tmp_path / "proj"
    shutil.copytree(ROOT / "config", root / "config")
    for folder in ("logs", "state", "reports", "scripts"):
        (root / folder).mkdir()
    if with_env:
        (root / ".env").write_text(f"BROKER_API_KEY={FAKE_SECRET}\nBROKER_API_SECRET=PUT_YOUR_KEY_HERE\n"
                                   f"BROKER_PAPER=true\nALERT_BOT_TOKEN={FAKE_SECRET}-bot\n", encoding="utf-8")
    if with_data:
        equity, peak = 100_000.0, 100_000.0
        for i in range(40):
            equity *= 1 + (0.004 if i % 3 else -0.006)
            peak = max(peak, equity)
            sn.append_snapshot(root, day=date(2024, 1, 2) + timedelta(days=i), equity=equity, cash=equity * 0.4,
                               positions_count=2, max_equity=peak, status="ok", orders_queued=1, orders_filled=1)
        jr.append_fill(root, session_date="2024-02-01", signal_date="2024-01-31", component="core", ticker="SPY",
                       side="buy", qty=10, fill_price=100.5, ref_price=100.0, client_order_id="T-1", kind="entry")
        state = empty_state()
        state["positions"] = [{"component": "core", "ticker": "SPY", "shares": 10, "entry_price": 100.5,
                               "entry_date": "2024-02-01", "stop_price": 95.0, "status": "open"}]
        save_state(state, root / "state" / "state.json")
        (root / "logs" / "events.jsonl").write_text(
            json.dumps({"time_utc": "2024-03-14T10:00:00+00:00", "level": "WARNING", "code": "TEST_WARN",
                        "message": "synthetic <b>warning</b>"}) + "\n", encoding="utf-8")
        (root / "reports" / "backtest_report.html").write_text("<html><body>synthetic report</body></html>", encoding="utf-8")
    return root


def fake_script(root: Path, name: str, body: str) -> None:
    (root / "scripts" / name).write_text(body, encoding="utf-8")


def wait_job(manager: cm.JobManager, job: cm.Job, seconds: float = 15.0) -> cm.Job:
    end = time.monotonic() + seconds
    while job.status == "running" and time.monotonic() < end:
        time.sleep(0.05)
    return job


# ---------------------------------------------------------------- data (read only)

def test_overview_of_an_empty_project_does_not_fail(tmp_path):
    out = wd.overview(make_root(tmp_path), NOW)
    assert out["config_error"] is None and out["mode"] == "paper"
    assert out["series"] == [] and out["positions"] == [] and out["trades"] == [] and out["events"] == []
    assert out["change_control"]["status"] == "no_baseline"
    assert out["pause"] is None
    assert set(out["env"].values()) == {"no .env file"}


def test_overview_with_synthetic_registers(tmp_path):
    out = wd.overview(make_root(tmp_path, with_data=True), NOW)
    assert len(out["series"]) == 40 and out["series"][0]["date"] == "2024-01-02"
    assert out["positions"][0]["ticker"] == "SPY" and out["trades"][0]["ticker"] == "SPY"
    assert out["events"][0]["code"] == "TEST_WARN"
    assert [r["name"] for r in out["reports"]] == ["backtest_report.html"]
    json.dumps(out, allow_nan=False)    # strict JSON: no NaN anywhere


def test_a_mode_other_than_paper_is_reported_not_accepted(tmp_path):
    root = make_root(tmp_path)
    path = root / "config" / "settings.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("mode: paper ", "mode: live  ", 1), encoding="utf-8")
    out = wd.overview(root, NOW)
    assert out["config_error"] and "paper" in out["config_error"]


def test_env_values_are_never_returned(tmp_path):
    root = make_root(tmp_path, with_env=True)
    status = wd.env_presence(root)
    assert status["BROKER_API_KEY"] == "present" and status["BROKER_API_SECRET"] == "to fill in"
    assert status["ALERT_CHAT_ID"] == "missing"
    assert FAKE_SECRET not in json.dumps(wd.overview(root, NOW))


def test_report_names_are_restricted(tmp_path):
    root = make_root(tmp_path, with_data=True)
    assert wd.report_path(root, "backtest_report.html") is not None
    for bad in ("../.env", "..\\x.html", "a/b.html", ".env", "backtest_report.exe", "", "nope.html"):
        assert wd.report_path(root, bad) is None


# ---------------------------------------------------------------- settings

def test_replace_scalar_keeps_the_comment_and_the_alignment():
    text = "account:\n  starting_capital: 100000     # initial simulated capital, example\n  currency: USD\n"
    new = se.replace_scalar(text, "account", "starting_capital", "250000")
    assert new == "account:\n  starting_capital: 250000     # initial simulated capital, example\n  currency: USD\n"
    top = se.replace_scalar("max_order_pct: 75              # note\nother: 1\n", None, "max_order_pct", "50")
    assert top.startswith("max_order_pct: 50") and "# note" in top and "other: 1" in top


def test_replace_scalar_does_not_touch_another_section():
    text = "a:\n  x: 1\nb:\n  x: 2\n"
    assert se.replace_scalar(text, "b", "x", "9") == "a:\n  x: 1\nb:\n  x: 9\n"
    with pytest.raises(se.SettingsError):
        se.replace_scalar(text, "b", "missing", "9")


def test_setup_phase_edit_is_saved_validated_and_backed_up(tmp_path):
    root = make_root(tmp_path)
    before = (root / "config" / "settings.yaml").read_text(encoding="utf-8")
    done = se.apply_changes(root, {"account.starting_capital": 250000, "alerts.enabled": False})
    assert {d["key"] for d in done} == {"account.starting_capital", "alerts.enabled"}
    after = (root / "config" / "settings.yaml").read_text(encoding="utf-8")
    assert "starting_capital: 250000" in after and "enabled: false" in after
    assert after.count("#") == before.count("#")                       # no comment lost
    cfg = load_config(root)
    validate_config(cfg)
    assert cfg["settings"]["account"]["starting_capital"] == 250000 and cfg["settings"]["alerts"]["enabled"] is False
    backups = list((root / "backups" / "web").glob("*/settings.yaml"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == before
    assert "starting_capital: 100000 -> 250000;" in (root / "logs" / "web_actions.csv").read_text(encoding="utf-8")


def test_settings_are_locked_once_change_control_has_a_baseline(tmp_path):
    root = make_root(tmp_path)
    change_log.record_baseline(root, date(2024, 3, 15))
    with pytest.raises(se.SettingsError, match="read only|locked|Change control"):
        se.apply_changes(root, {"account.starting_capital": 250000})
    assert se.apply_changes(root, {"risk.max_order_pct": 50})[0]["new"] == 50      # risk.yaml is not watched
    cfg = load_config(root)
    assert se.describe(root, cfg)["locked"] is True
    editable = {f["key"]: f["editable"] for f in se.describe(root, cfg)["fields"]}
    assert editable["account.starting_capital"] is False and editable["risk.max_order_pct"] is True
    status, _ = change_log.drift_status(root)
    assert status == "ok"        # editing risk.yaml did not create a drift


@pytest.mark.parametrize("changes, message", [
    ({"project.mode": "live"}, "cannot be edited"),
    ({"risk.leverage_allowed": True}, "cannot be edited"),
    ({"windows.lock_start": "2020-01-01"}, "cannot be edited"),
    ({"account.starting_capital": -5}, "between"),
    ({"account.starting_capital": "abc"}, "number"),
    ({"allocation.core_pct": 70.5}, "whole number"),
    ({"allocation.core_pct": 60}, "add up to 100"),
    ({"risk.max_order_pct": 0}, "between"),
    ({"alerts.enabled": "yes"}, "on or off"),
    ({}, "nothing to change"),
    ({"account.starting_capital": 100000}, "same as the current"),
])
def test_invalid_edits_are_refused_and_nothing_is_written(tmp_path, changes, message):
    root = make_root(tmp_path)
    before = {p.name: p.read_text(encoding="utf-8") for p in (root / "config").glob("*.yaml")}
    with pytest.raises(se.SettingsError, match=message):
        se.apply_changes(root, changes)
    assert before == {p.name: p.read_text(encoding="utf-8") for p in (root / "config").glob("*.yaml")}
    assert not (root / "backups").exists()


def test_a_split_that_adds_up_to_100_is_accepted(tmp_path):
    root = make_root(tmp_path)
    se.apply_changes(root, {"allocation.core_pct": 60, "allocation.sleeves_pct": 40})
    assert load_config(root)["settings"]["allocation"]["sleeves_pct"] == 40


def test_validator_failure_leaves_the_files_untouched(tmp_path):
    root = make_root(tmp_path)
    before = (root / "config" / "risk.yaml").read_text(encoding="utf-8")
    with pytest.raises(se.SettingsError, match="Not saved"):
        se.apply_changes(root, {"risk.soft_daily_loss_pct": 9, "risk.pause_daily_loss_pct": 4})
    assert (root / "config" / "risk.yaml").read_text(encoding="utf-8") == before


# ---------------------------------------------------------------- commands

def test_only_listed_commands_run_and_no_shell_is_used(tmp_path):
    manager = cm.JobManager(make_root(tmp_path))
    with pytest.raises(cm.CommandError, match="not in the list"):
        manager.start("rm -rf /", {}, True)
    with pytest.raises(cm.CommandError, match="not in the list"):
        manager.start("check_env && echo hacked", {}, True)
    assert all(c.script[0].startswith("scripts/") or c.module for c in cm.COMMANDS)


def test_confirmation_and_parameters_are_enforced(tmp_path):
    root = make_root(tmp_path)
    fake_script(root, "pause.py", "print('paused')\n")
    manager = cm.JobManager(root)
    with pytest.raises(cm.CommandError, match="confirmation"):
        manager.start("pause", {"reason": "test reason"}, False)
    with pytest.raises(cm.CommandError, match="required"):
        manager.start("pause", {"reason": ""}, True)
    with pytest.raises(cm.CommandError, match="one line"):
        manager.start("pause", {"reason": "a\nb; echo hacked"}, True)
    with pytest.raises(cm.CommandError, match="Unknown field"):
        manager.start("pause", {"reason": "test reason", "extra": "x"}, True)
    argv, stdin = cm.build_argv(cm.BY_ID["pause"], root, {"reason": "--force; rm x"})
    assert argv[-1] == "--reason=--force; rm x" and stdin is None      # one argument: it cannot become an option


def test_a_missing_script_is_reported(tmp_path):
    with pytest.raises(cm.CommandError, match="not found"):
        cm.JobManager(make_root(tmp_path)).start("check_install", {}, True)


def test_a_job_runs_captures_output_masks_secrets_and_is_logged(tmp_path):
    root = make_root(tmp_path)
    fake_script(root, "check_install.py", "import sys\nprint('hello')\nprint('BROKER_API_KEY = ABCDEF123456')\nsys.exit(0)\n")
    manager = cm.JobManager(root)
    job = wait_job(manager, manager.start("check_install", {}, True))
    assert job.status == "ok" and job.exit_code == 0
    assert "hello" in job.output and "ABCDEF123456" not in job.output and "BROKER_API_KEY = ***" in job.output
    log = (root / "logs" / "web_actions.csv").read_text(encoding="utf-8")
    assert "check_install" in log and "ABCDEF123456" not in log


def test_a_failing_job_is_marked_failed_and_the_prompt_text_is_passed(tmp_path):
    root = make_root(tmp_path)
    fake_script(root, "resume.py", "import sys\nprint('got:', input())\nprint('args:', sys.argv[1:])\nsys.exit(2)\n")
    manager = cm.JobManager(root)
    job = wait_job(manager, manager.start("resume", {"note": "checked everything today", "phrase": "RESUME OPERATIONS"}, True))
    assert job.status == "failed" and job.exit_code == 2
    assert "got: RESUME OPERATIONS" in job.output and "--note=checked everything today" in job.output


def test_only_one_job_at_a_time_and_timeout(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    fake_script(root, "check_install.py", "import time\nprint('start', flush=True)\ntime.sleep(60)\n")
    fake_script(root, "check_env.py", "print('x')\n")
    monkeypatch.setitem(cm.BY_ID, "check_install", replace(cm.BY_ID["check_install"], timeout_s=1))
    manager = cm.JobManager(root)
    job = manager.start("check_install", {}, True)
    with pytest.raises(cm.CommandError, match="still running"):
        manager.start("check_env", {}, True)
    wait_job(manager, job, 10)
    assert job.status == "timeout" and "time limit" in job.output


# ---------------------------------------------------------------- the real server

@pytest.fixture
def running(tmp_path):
    root = make_root(tmp_path, with_data=True, with_env=True)
    fake_script(root, "check_install.py", "print('installation ok')\n")
    app = srv.WebApp(root, token="test-token-123")
    server = srv.bind(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield app, server
    server.shutdown()
    server.server_close()


def call(app, method, path, body=None, headers=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    hdrs = {"Host": host or f"127.0.0.1:{app.port}"}
    hdrs.update(headers or {})
    payload = None
    if body is not None:
        payload = json.dumps(body)
        hdrs["Content-Type"] = "application/json"
    conn.request(method, path, body=payload, headers=hdrs)
    resp = conn.getresponse()
    raw = resp.read()
    conn.close()
    return resp.status, dict(resp.getheaders()), raw


def post(app, path, body, token="test-token-123", **kw):
    headers = dict(kw.pop("headers", {}))
    if token is not None:
        headers["X-Session-Token"] = token
    return call(app, "POST", path, body, headers, **kw)


def test_the_server_listens_on_this_computer_only(running):
    app, server = running
    assert server.server_address[0] == "127.0.0.1"


def test_the_page_and_the_static_files(running):
    app, _ = running
    status, headers, raw = call(app, "GET", "/")
    assert status == 200 and b"test-token-123" in raw and b"__SESSION_TOKEN__" not in raw
    assert "script-src 'self'" in headers["Content-Security-Policy"] and headers["Cache-Control"] == "no-store"
    assert call(app, "GET", "/static/app.js")[0] == 200 and call(app, "GET", "/static/app.css")[0] == 200
    assert call(app, "GET", "/static/command.js")[0] == 200
    for bad in ("/static/../server.py", "/static/index.html", "/static/%2e%2e/server.py", "/nope"):
        assert call(app, "GET", bad)[0] == 404


def test_every_get_answer_is_valid_json_and_has_no_secret(running):
    app, _ = running
    for path in ("/api/overview", "/api/command", "/api/commands", "/api/settings", "/api/jobs", "/api/indicators"):
        status, headers, raw = call(app, "GET", path)
        assert status == 200 and "application/json" in headers["Content-Type"], path
        assert FAKE_SECRET.encode() not in raw, path
        json.loads(raw)
    page = call(app, "GET", "/")[2] + call(app, "GET", "/static/app.js")[2]
    assert FAKE_SECRET.encode() not in page
    overview = json.loads(call(app, "GET", "/api/overview")[2])
    assert overview["env"]["BROKER_API_KEY"] == "present"


def test_a_foreign_host_name_is_refused(running):
    app, _ = running
    assert call(app, "GET", "/api/overview", host="evil.example.com")[0] == 403
    assert call(app, "GET", "/api/overview", host=f"evil.example.com:{app.port}")[0] == 403
    assert call(app, "GET", "/api/overview", host=f"localhost:{app.port}")[0] == 200


def test_changes_need_the_session_token_and_a_local_origin(running):
    app, _ = running
    body = {"command": "check_install", "confirmed": True}
    assert post(app, "/api/run", body, token=None)[0] == 403
    assert post(app, "/api/run", body, token="wrong")[0] == 403
    assert post(app, "/api/run", body, headers={"Origin": "http://evil.example.com"})[0] == 403
    assert post(app, "/api/settings", {"changes": {"risk.max_order_pct": 50}}, token=None)[0] == 403
    assert post(app, "/api/run", body, headers={"Origin": f"http://127.0.0.1:{app.port}"})[0] == 202


def test_run_a_command_and_follow_the_job(running):
    app, _ = running
    status, _, raw = post(app, "/api/run", {"command": "check_install", "confirmed": True})
    assert status == 202
    job_id = json.loads(raw)["id"]
    for _ in range(100):
        info = json.loads(call(app, "GET", f"/api/jobs/{job_id}")[2])
        if info["status"] != "running":
            break
        time.sleep(0.1)
    assert info["status"] == "ok" and "installation ok" in info["output"]
    tail = json.loads(call(app, "GET", f"/api/jobs/{job_id}?offset={info['length']}")[2])
    assert tail["output"] == ""
    assert post(app, "/api/run", {"command": "nope", "confirmed": True})[0] == 400
    assert post(app, "/api/run", {"command": "run_evening", "confirmed": False})[0] == 400
    assert call(app, "GET", "/api/jobs/0123456789")[0] == 404


def test_save_settings_through_the_server(running):
    app, _ = running
    status, _, raw = post(app, "/api/settings", {"changes": {"risk.max_order_pct": 50}})
    assert status == 200 and json.loads(raw)["saved"][0]["new"] == 50
    status, _, raw = post(app, "/api/settings", {"changes": {"risk.max_order_pct": 5000}})
    assert status == 400 and "between" in json.loads(raw)["error"]
    assert post(app, "/api/settings", {"changes": {"project.mode": "live"}})[0] == 400
    overview = json.loads(call(app, "GET", "/api/settings")[2])
    assert {f["key"]: f["value"] for f in overview["fields"]}["risk.max_order_pct"] == 50


def test_reports_are_served_with_a_strict_policy_and_no_path_escape(running):
    app, _ = running
    status, headers, raw = call(app, "GET", "/reports/backtest_report.html")
    assert status == 200 and b"synthetic report" in raw and "default-src 'none'" in headers["Content-Security-Policy"]
    for bad in ("/reports/../.env", "/reports/%2e%2e/.env", "/reports/..%2f.env", "/reports/.env", "/reports/x/../../.env",
                "/reports/state.json"):
        status, _, raw = call(app, "GET", bad)
        assert status == 404 and FAKE_SECRET.encode() not in raw, bad


def test_a_broken_request_does_not_stop_the_server(running):
    app, _ = running
    assert post(app, "/api/run", None)[0] == 400
    conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=10)
    conn.request("POST", "/api/run", body="{not json", headers={"Host": f"127.0.0.1:{app.port}", "X-Session-Token": "test-token-123", "Content-Length": "9"})
    assert conn.getresponse().status == 400
    assert call(app, "GET", "/api/overview")[0] == 200


# ---------------------------------------------------------------- start-up files

def test_run_web_refuses_a_bad_port():
    sys.path.insert(0, str(ROOT / "scripts"))
    import run_web
    assert run_web.main(["--port", "80", "--no-browser"]) == 1
    assert run_web.main(["--port", "70000", "--no-browser"]) == 1


def test_launchers_exist_and_are_well_formed():
    bat = (ROOT / "Start-Trading-System.bat").read_bytes()
    assert b"\r\n" in bat and b"\n" not in bat.replace(b"\r\n", b""), "the Windows launcher must use CRLF line ends"
    text = bat.decode("utf-8")
    assert "scripts\\run_web.py" in text and ".venv\\Scripts\\python.exe" in text and "pause" in text
    assert "-m venv .venv" in text and "pip install -r requirements.txt" in text     # first start prepares everything
    sh = ROOT / "Start-Trading-System.command"
    body = sh.read_text(encoding="utf-8")
    assert body.startswith("#!/bin/bash") and "scripts/run_web.py" in body and "\r" not in body
    assert "-m venv .venv" in body and "pip install -r requirements.txt" in body
    if os.name != "nt":   # a zip file extracted on Windows has no execute bit; Git keeps it (mode 100755) for Mac and Linux
        assert sh.stat().st_mode & 0o111, "the Mac launcher must be executable"


def test_the_page_files_ship_with_the_package_and_use_no_external_resource():
    for name in ("index.html", "app.css", "app.js", "command.js"):
        text = (srv.STATIC_DIR / name).read_text(encoding="utf-8")
        # The only address allowed is the book's page, opened by a click on a link (never loaded by the page itself).
        text = text.replace("http://www.w3.org/2000/svg", "").replace("https://amzn.eu/d/03Y6cxYW", "")
        assert "http://" not in text and "https://" not in text, name
    assert "__SESSION_TOKEN__" in (srv.STATIC_DIR / "index.html").read_text(encoding="utf-8")


def test_the_book_link_is_a_plain_link_and_not_a_loaded_resource():
    js = (srv.STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert js.count("https://amzn.eu/d/03Y6cxYW") == 1
    assert 'rel: "noopener noreferrer"' in js and "fetch(BOOK" not in js and "src: BOOK" not in js


def test_page_script_never_inserts_server_text_as_html():
    js = (srv.STATIC_DIR / "app.js").read_text(encoding="utf-8") + (srv.STATIC_DIR / "command.js").read_text(encoding="utf-8")
    uses = [line for line in js.splitlines() if "html:" in line or "innerHTML" in line or "insertAdjacentHTML" in line]
    allowed = ("ICONS", "refresh", "// only constant icon strings")
    assert all(any(a in line for a in allowed) for line in uses), uses


# ---------------------------------------------------------------- the Broker page (paper keys)

NEW_KEY, NEW_SECRET = "PKTESTKEYID1234", "SecretValue-ABCDEF-9876"


def test_broker_page_never_returns_a_value(running):
    app, _ = running
    status, _, raw = call(app, "GET", "/api/broker")
    body = json.loads(raw)
    assert status == 200 and body["mode"] == "paper" and body["endpoint"].startswith("https://paper-api.")
    assert FAKE_SECRET.encode() not in raw
    states = {f["key"]: f["status"] for f in body["fields"]}
    assert states["BROKER_API_KEY"] == "present" and states["BROKER_API_SECRET"] == "to fill in"
    assert body["ready"] is False


def test_broker_save_writes_only_the_given_keys_and_forces_paper(running):
    app, _ = running
    env = app.root / ".env"
    env.write_text("# my note\nBROKER_API_KEY=PUT_YOUR_KEY_HERE\nBROKER_API_SECRET=PUT_YOUR_KEY_HERE\nBROKER_PAPER=false\n"
                   "ALERT_CHAT_ID=424242\nOTHER=keep-me\n", encoding="utf-8")
    status, _, raw = post(app, "/api/broker", {"changes": {"BROKER_API_KEY": NEW_KEY, "BROKER_API_SECRET": NEW_SECRET,
                                                           "ALERT_BOT_TOKEN": ""}})
    assert status == 200 and json.loads(raw)["saved"] == ["BROKER_API_KEY", "BROKER_API_SECRET"]
    assert NEW_KEY.encode() not in raw and NEW_SECRET.encode() not in raw
    lines = env.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# my note" and "OTHER=keep-me" in lines and "ALERT_CHAT_ID=424242" in lines
    assert f"BROKER_API_KEY={NEW_KEY}" in lines and f"BROKER_API_SECRET={NEW_SECRET}" in lines
    assert "BROKER_PAPER=true" in lines and "BROKER_PAPER=false" not in lines
    assert not any(l.startswith("ALERT_BOT_TOKEN") for l in lines)      # an empty field adds nothing
    after = call(app, "GET", "/api/broker")[2]
    assert json.loads(after)["ready"] is True and NEW_SECRET.encode() not in after
    assert NEW_SECRET not in (app.root / "logs" / "web_actions.csv").read_text(encoding="utf-8")
    assert "BROKER_API_KEY" in (app.root / "logs" / "web_actions.csv").read_text(encoding="utf-8")
    import os
    if os.name == "posix":
        assert (env.stat().st_mode & 0o077) == 0
    assert not [p for p in app.root.iterdir() if p.name.startswith(".env.")]      # no temporary copy left


def test_broker_save_creates_the_file_and_keeps_other_keys(running):
    app, _ = running
    (app.root / ".env").unlink()
    assert post(app, "/api/broker", {"changes": {"BROKER_API_KEY": NEW_KEY}})[0] == 200
    assert (app.root / ".env").read_text(encoding="utf-8").splitlines() == [f"BROKER_API_KEY={NEW_KEY}", "BROKER_PAPER=true"]
    assert post(app, "/api/broker", {"changes": {"BROKER_API_SECRET": NEW_SECRET}})[0] == 200
    text = (app.root / ".env").read_text(encoding="utf-8")
    assert f"BROKER_API_KEY={NEW_KEY}" in text and text.count("BROKER_PAPER") == 1


@pytest.mark.parametrize("changes,text", [
    ({"BROKER_API_KEY": "AKLIVEKEY123456"}, "LIVE account"),
    ({"BROKER_API_KEY": "has space 12345"}, "use only letters"),
    ({"BROKER_API_KEY": "a\\nb=c1234567"}, "use only letters"),
    ({"BROKER_API_KEY": "x" * 300}, "use only letters"),
    ({"BROKER_API_KEY": "abc"}, "too short"),
    ({"BROKER_PAPER": "false"}, "Unknown field"),
    ({"BROKER_LIVE_KEY": "PKTESTKEYID1234"}, "Unknown field"),
    ({"BROKER_API_KEY": ""}, "Nothing to save"),
    ({}, "Nothing to save"),
])
def test_broker_save_refuses_bad_input_without_echoing_it(running, changes, text):
    app, _ = running
    before = (app.root / ".env").read_text(encoding="utf-8")
    status, _, raw = post(app, "/api/broker", {"changes": changes})
    assert status == 400 and text in json.loads(raw)["error"]
    for v in changes.values():
        if len(str(v)) > 5:
            assert str(v).encode() not in raw
    assert (app.root / ".env").read_text(encoding="utf-8") == before


def test_broker_save_needs_the_session_token(running):
    app, _ = running
    assert post(app, "/api/broker", {"changes": {"BROKER_API_KEY": NEW_KEY}}, token=None)[0] == 403
    assert post(app, "/api/broker", {"changes": {"BROKER_API_KEY": NEW_KEY}}, token="wrong")[0] == 403


def test_status_words_of_check_env_are_not_masked_but_values_are():
    text = "BROKER_API_KEY: present\nBROKER_API_SECRET: to fill in\nALERT_BOT_TOKEN: missing\nBROKER_API_KEY=abc123SECRET\n"
    out = cm.mask_secrets(text)
    assert "BROKER_API_KEY: present" in out and "BROKER_API_SECRET: to fill in" in out and "ALERT_BOT_TOKEN: missing" in out
    assert "abc123SECRET" not in out and "BROKER_API_KEY=***" in out


# ---------------------------------------------------------------- the mode switch (PAPER TRADING / GO LIVE)

LIVE_ENV_LINES = "LIVE_BROKER_API_KEY=AKFAKELIVEKEY001\nLIVE_BROKER_API_SECRET=FAKE-LIVE-SECRET-001\n"


def _ready_for_live(app):
    from tsystem.execution import trading_mode as tm
    with (app.root / ".env").open("a", encoding="utf-8") as f:
        f.write(LIVE_ENV_LINES)
    (app.root / "state").mkdir(exist_ok=True)
    (app.root / tm.PREFLIGHT_FILE).write_text(json.dumps(
        {"time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": True, "tests_run": True, "mode": "paper"}),
        encoding="utf-8")
    return tm


def test_mode_page_starts_in_paper_and_lists_what_is_missing(running):
    app, _ = running
    body = json.loads(call(app, "GET", "/api/mode")[2])
    assert body["mode"] == "paper" and body["phrase"] == "I ACCEPT THE RISK OF LIVE TRADING"
    assert "REAL MONEY" in body["disclaimer"]["text"] and body["live_limit_factor"] == 0.5
    assert [c["ok"] for c in body["conditions"]] == [False, False, True]   # keys, preflight; no strategy on trial
    assert FAKE_SECRET.encode() not in call(app, "GET", "/api/mode")[2]


def test_going_live_is_refused_step_by_step_and_needs_the_session_token(running):
    app, _ = running
    live = {"action": "live", "accepted": True, "phrase": "I ACCEPT THE RISK OF LIVE TRADING"}
    assert post(app, "/api/mode", live, token=None)[0] == 403
    status, _, raw = post(app, "/api/mode", live)
    assert status == 400 and "Live keys" in json.loads(raw)["error"]               # keys and preflight missing
    tm = _ready_for_live(app)
    assert post(app, "/api/mode", {**live, "accepted": False})[0] == 400
    assert post(app, "/api/mode", {**live, "phrase": "yes"})[0] == 400
    assert post(app, "/api/mode", {"action": "dance"})[0] == 400
    assert tm.read_mode(app.root) == "paper"
    status, _, raw = post(app, "/api/mode", live)
    assert status == 200 and json.loads(raw)["mode"] == "live" and tm.read_mode(app.root) == "live"
    assert json.loads(call(app, "GET", "/api/overview")[2])["mode"] == "live"
    assert "LIVE" in (app.root / "logs" / "web_actions.csv").read_text(encoding="utf-8")
    status, _, raw = post(app, "/api/mode", {"action": "paper"})
    assert status == 200 and tm.read_mode(app.root) == "paper"


def test_live_keys_go_to_their_own_fields_and_are_never_mixed(running):
    app, _ = running
    assert post(app, "/api/broker", {"changes": {"LIVE_BROKER_API_KEY": "PKPAPERLOOKING001"}})[0] == 400
    assert post(app, "/api/broker", {"changes": {"BROKER_API_KEY": "AKLIVELOOKING0001"}})[0] == 400
    status, _, raw = post(app, "/api/broker", {"changes": {"LIVE_BROKER_API_KEY": "AKFAKELIVEKEY001",
                                                           "LIVE_BROKER_API_SECRET": "FAKE-LIVE-SECRET-001"}})
    assert status == 200 and b"FAKE-LIVE-SECRET-001" not in raw
    lines = (app.root / ".env").read_text(encoding="utf-8").splitlines()
    assert "LIVE_BROKER_API_KEY=AKFAKELIVEKEY001" in lines and "BROKER_PAPER=true" in lines
    assert any(l.startswith("BROKER_API_KEY=") and "AK" not in l.split("=")[1][:2] for l in lines)
    body = call(app, "GET", "/api/broker")[2]
    assert b"FAKE-LIVE-SECRET-001" not in body and {f["group"] for f in json.loads(body)["fields"]} == {"broker", "alerts", "live"}


def test_an_interface_restart_switches_live_off(running):
    app, _ = running
    tm = _ready_for_live(app)
    tm.activate_live(app.root, True, tm.ACCEPT_PHRASE)
    assert tm.reset_to_paper_at_start(app.root) is True and tm.read_mode(app.root) == "paper"


# ---------------------------------------------------------------- the Command center page

def write_prices(root: Path, ticker: str, drift: float, sessions: int = 300) -> None:
    """SYNTHETIC daily closes, in the file format of data/processed (made up for the test)."""
    folder = root / "data" / "processed"
    folder.mkdir(parents=True, exist_ok=True)
    rows, price = ["date,open,high,low,close,volume"], 100.0
    for i in range(sessions):
        price *= 1 + drift + (0.002 if i % 2 else -0.002)
        rows.append(f"{(date(2023, 1, 2) + timedelta(days=i)).isoformat()},{price},{price},{price},{price},1000")
    (folder / f"{ticker}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")


def test_command_center_with_no_data_says_so_and_invents_nothing(tmp_path):
    out = wd.command_center(make_root(tmp_path), NOW)
    assert out["flow"]["available"] is False and out["flow"]["tickers"] == []
    assert out["account"]["equity"] is None and out["account"]["series"] == [] and out["log"] == []
    assert [s["id"] for s in out["pipeline"]] == ["data", "regime", "signal", "sizing", "risk", "orders", "logger"]
    assert out["pipeline"][0]["value"].startswith("0/")


def test_command_center_reads_real_files_and_computes_the_flow(tmp_path):
    root = make_root(tmp_path, with_data=True)
    write_prices(root, "SPY", 0.002)
    write_prices(root, "QQQ", -0.002)
    out = wd.command_center(root, NOW)
    flow = out["flow"]
    assert flow["available"] is True and {t["ticker"] for t in flow["tickers"]} == {"SPY", "QQQ"}
    spy = next(t for t in flow["tickers"] if t["ticker"] == "SPY")
    assert len(spy["series"]) == wd.FLOW_SESSIONS and spy["series"][-1] == 0 and spy["series"][0] < 0   # rebased to now, rising
    assert spy["trend"] == "up" and next(t for t in flow["tickers"] if t["ticker"] == "QQQ")["trend"] == "down"
    assert flow["breadth"] == 50 and flow["trend_sma"] == load_config(root)["settings"]["regimes"]["trend_sma"]
    assert out["account"]["equity"] > 0 and len(out["account"]["series"]) == 40
    assert out["log"][0]["ticker"] == "SPY" and out["pipeline"][3]["value"] == "1"   # one open position
    assert out["pipeline"][0]["value"] == f"2/{flow['expected']}"


def test_command_center_skips_a_broken_price_file_without_failing(tmp_path):
    root = make_root(tmp_path)
    write_prices(root, "SPY", 0.001)
    (root / "data" / "processed" / "QQQ.csv").write_text("not,a,price,file\n1,2,3,4\n", encoding="utf-8")
    out = wd.command_center(root, NOW)
    assert [t["ticker"] for t in out["flow"]["tickers"]] == ["SPY"]


def test_command_center_page_labels_demo_data_and_respects_reduced_motion():
    js = (srv.STATIC_DIR / "command.js").read_text(encoding="utf-8")
    assert "DEMO" in js and "DEMO DATA" in js and "not financial advice" in js
    assert "prefers-reduced-motion" in js and "captureStream" in js and "MediaRecorder" in js
    assert "fetch(" not in js and "XMLHttpRequest" not in js      # the page draws what app.js gives it, nothing else
    assert "prefers-reduced-motion" in (srv.STATIC_DIR / "app.css").read_text(encoding="utf-8")
