"""Tests of the audit facts collector (prompt 18.2).

Logs, ledgers and reports below are SYNTHETIC and declared as such, in temporary folders. The real ones are never touched.
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import audit_collect as ac  # noqa: E402

NOW = datetime(2026, 3, 10, 12, 30, 5, tzinfo=timezone.utc)


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "docs").mkdir()
    (tmp_path / "src" / "tsystem").mkdir(parents=True)
    (tmp_path / "scripts").mkdir()
    return tmp_path


def run(root: Path, now: datetime = NOW) -> dict:
    assert ac.main([], root=root, now=now) == 0
    path = root / "reports" / f"audit_facts_{now:%Y-%m-%d_%H%M%S}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def facts(report: dict, trap: str) -> dict[str, dict]:
    return {f["fact"]: f for f in report["traps"][trap]["facts"]}


# ---------------------------------------------------------------- structure and sources
def test_every_fact_has_a_source_and_a_status(root: Path) -> None:
    report = run(root)
    assert set(report["traps"]) == {str(i) for i in range(1, 11)}
    for key, trap in report["traps"].items():
        assert trap["facts"], key
        for f in trap["facts"]:
            assert f["source"] and f["status"] in (ac.FOUND, ac.NOT_VERIFIABLE), f
            assert "verdict" not in f
            if f["status"] == ac.NOT_VERIFIABLE:
                assert f["value"] is None and f["why"]


def test_the_configuration_facts_carry_file_and_line(root: Path) -> None:
    got = facts(run(root), "4")
    cost = got["cost per side (%)"]
    assert cost["status"] == ac.FOUND and cost["value"] == 0.05
    rel, line = cost["source"].rsplit(":", 1)
    assert rel == "config/settings.yaml" and "cost_per_side_pct" in (root / rel).read_text().splitlines()[int(line) - 1]


def test_missing_registers_are_not_verifiable_never_zero(root: Path) -> None:
    report = run(root)
    assert facts(report, "2")["reads of the lock window recorded"]["status"] == ac.NOT_VERIFIABLE
    assert facts(report, "10")["changes recorded"]["status"] == ac.NOT_VERIFIABLE
    assert facts(report, "6")["closed trades per component in the account backtest"]["status"] == ac.NOT_VERIFIABLE
    assert facts(report, "1")["trials recorded in the experiment log"]["status"] == ac.NOT_VERIFIABLE
    assert facts(report, "5")["backtester acceptance record"]["status"] == ac.NOT_VERIFIABLE
    assert "proposals recorded" not in facts(report, "10")                 # a zero would be a false statement
    assert any(f["status"] == ac.NOT_VERIFIABLE for f in report["traps"]["7"]["facts"])
    assert any("real money" in f["fact"] for f in report["traps"]["9"]["facts"])


# ---------------------------------------------------------------- facts read from synthetic registers
def test_lock_ledger_facts(root: Path) -> None:
    (root / "state").mkdir()
    lines = [{"n": 1, "type": "request", "decision_id": "dec-a", "date_utc": "2026-03-01T10:00:00+00:00", "token_sha256": "t1"},
             {"n": 2, "type": "outcome", "token_sha256": "t1", "outcome": "passed"},
             {"n": 3, "type": "refusal", "decision_id": "dec-b", "burned": True, "date_utc": "2026-03-02T10:00:00+00:00"}]
    (root / "state" / "lock_ledger.json").write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
    got = facts(run(root), "2")
    assert got["reads of the lock window (peeks)"]["value"] == 1
    assert got["decisions «burned»"]["value"] == ["dec-b"]
    assert got["refused attempts to read the lock window"]["value"] == 1
    assert got["decisions read, with date and outcome"]["value"][0]["outcome"] == "passed"


def test_a_damaged_ledger_is_not_verifiable(root: Path) -> None:
    (root / "state").mkdir()
    (root / "state" / "lock_ledger.json").write_text("{broken\n", encoding="utf-8")
    assert facts(run(root), "2")["reads of the lock window recorded"]["status"] == ac.NOT_VERIFIABLE


def test_experiment_counts(root: Path) -> None:
    header = "id,date,idea,window,parameters,fingerprint,outcome,notes"
    rows = ["1,d,dip_rsi2_example,selection,p,f,done,", "2,d,dip_rsi2_example:neighbor,selection,rsi=3,f,done,",
            "3,d,dip_rsi2_example:neighbor,selection,rsi=4,f,done,", "4,d,other_idea,selection,p,f,done,"]
    (root / "docs" / "experiments.csv").write_text("\n".join([header] + rows) + "\n", encoding="utf-8")
    got = facts(run(root), "1")
    assert got["trials recorded in the experiment log (all ideas)"]["value"] == 4
    assert got["dip_rsi2_example: trials in the experiment log (idea and variants)"]["value"] == 3
    assert got["dip_rsi2_example: neighbor trials recorded"]["value"] == 2


def test_change_log_facts(root: Path) -> None:
    (root / "state").mkdir()
    entries = [{"kind": "proposal", "id": "CH-0001", "date": "2026-03-02", "criterion": {"kind": "threshold", "reference": "x"}},
               {"kind": "proposal", "id": "CH-0002", "date": "2026-03-03", "criterion": {"kind": "bad week", "reference": ""}},
               {"kind": "applied", "id": "CH-0001", "date": "2026-03-09", "fingerprints": {}}]
    (root / "state" / "changes.json").write_text(json.dumps({"schema": 1, "entries": entries}), encoding="utf-8")
    (root / "logs").mkdir()
    events = [{"time_utc": "2026-03-04T10:00:00+00:00", "code": "PAUSE_ON"}, {"time_utc": "2026-03-05T10:00:00+00:00", "code": "EVENING_ERROR"},
              {"time_utc": "2026-03-06T10:00:00+00:00", "code": "EVE_01_BLOCK"}]
    (root / "logs" / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\nnot json\n", encoding="utf-8")
    got = facts(run(root), "10")
    assert got["proposals recorded"]["value"] == 2 and got["changes applied"]["value"] == 1
    assert got["proposals WITHOUT a criterion written in advance"]["value"] == 1
    assert got["dates of applied changes"]["value"] == ["2026-03-09"]
    assert got["pauses switched on (PAUSE_ON events), with time"]["value"] == ["2026-03-04T10:00:00+00:00"]
    assert got["interruptions (stale lock, cycle errors, refused keys), with time"]["value"] == [["EVENING_ERROR", "2026-03-05T10:00:00+00:00"]]


def test_order_creation_points_and_ai_layer(root: Path) -> None:
    (root / "src" / "tsystem" / "orders.py").write_text("x = 1\nresponse = broker.submit_order(req)\n", encoding="utf-8")
    (root / "src" / "tsystem" / "broker.py").write_text("class B:\n    def submit_order(self, r):\n        pass\n", encoding="utf-8")
    got = facts(run(root), "8")
    assert got["places where the code can SEND an order (calls of .submit_order)"]["value"] == ["src/tsystem/orders.py:2"]
    assert got["places where submit_order is defined (broker implementations)"]["value"] == ["src/tsystem/broker.py:2"]
    assert got["AI layer module present"]["value"] is False
    assert got["ai_layer.enabled in the configuration"]["value"] == "section absent"


def test_risk_arithmetic_is_labelled_derived(root: Path) -> None:
    got = facts(run(root), "9")
    derived = next(f for k, f in got.items() if k.startswith("largest single order allowed (derived"))
    assert derived["value"] == pytest.approx(100000 * 75 / 100) and derived["source"].startswith("computed")
    assert got["risk limit leverage_allowed"]["value"] is False


def test_acceptance_facts(root: Path) -> None:
    from tsystem.backtest import acceptance
    for rel in acceptance.FINGERPRINTED_FILES:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, root / rel)
    (root / "state").mkdir()
    record = {"date_utc": "2026-03-01T00:00:00+00:00", "passed": True, "fingerprints": acceptance.fingerprints(root),
              "outcomes": [{"test": "C", "passed": True}, {"test": "E", "passed": True}]}
    (root / "state" / "backtester_validated.json").write_text(json.dumps(record), encoding="utf-8")
    report = run(root)
    five = facts(report, "5")
    assert five["last acceptance run passed"]["value"] is True
    guard = next(f for k, f in five.items() if k.startswith("fingerprints recorded equal"))
    assert guard["value"] is True
    (root / acceptance.FINGERPRINTED_FILES[0]).write_text("# changed after the acceptance test\n", encoding="utf-8")
    again = run(root, datetime(2026, 3, 10, 12, 30, 6, tzinfo=timezone.utc))
    assert next(f for k, f in facts(again, "5").items() if k.startswith("fingerprints recorded equal"))["value"] is False


# ---------------------------------------------------------------- what the script must not do
def test_the_script_skips_itself_when_it_searches_the_code() -> None:
    report = json.loads(json.dumps(ac.collect(ac._load_cfg(ROOT), ROOT, NOW), default=str))
    cited = json.dumps(report)
    assert "audit_collect.py" not in cited
    assert ac.scan_code(ROOT, r"submit_order") and not any(h.startswith("scripts/audit_collect.py") for h in ac.scan_code(ROOT, r"submit_order"))


def test_it_never_calls_the_lock_window_nor_changes_files(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tsystem.data import store
    monkeypatch.setattr(store, "load_lock", lambda *a, **k: (_ for _ in ()).throw(AssertionError("lock window read")))
    (root / "logs").mkdir()
    (root / "logs" / "events.jsonl").write_text("{}\n", encoding="utf-8")
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    run(root)
    after = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    changed = {k for k in after if k not in before or after[k] != before[k]}
    assert changed == {Path("reports/audit_facts_2026-03-10_123005.json")}
    source = (ROOT / "scripts" / "audit_collect.py").read_text(encoding="utf-8")
    for forbidden in ("load_lock(", "load_dotenv", "from_environment", "subprocess", "import requests", "unlink", "save_state"):
        assert forbidden not in source, forbidden


def test_same_data_same_facts_and_a_new_file_each_time(root: Path) -> None:
    first = run(root)
    second = run(root, datetime(2026, 3, 10, 12, 31, 0, tzinfo=timezone.utc))
    assert first["traps"] == second["traps"]
    assert first["generated_utc"] != second["generated_utc"]
    assert len(list((root / "reports").glob("audit_facts_*.json"))) == 2


def test_a_collector_failure_becomes_a_not_verifiable_fact(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ac.COLLECTORS, "4", lambda cfg, r: (_ for _ in ()).throw(RuntimeError("boom")))
    only = run(root)["traps"]["4"]["facts"]
    assert len(only) == 1 and only[0]["status"] == ac.NOT_VERIFIABLE and "boom" in only[0]["why"]


def test_a_configuration_error_gives_exit_3(root: Path) -> None:
    (root / "config" / "settings.yaml").write_text("not: [valid", encoding="utf-8")
    assert ac.main([], root=root, now=NOW) == 3


def test_the_audit_document_has_the_required_points() -> None:
    doc = (ROOT / "docs" / "AUDIT.md").read_text(encoding="utf-8")
    for needle in ("TEN traps", "under control", "to watch", "problem", "not verifiable", "write ONLY the file reports/audit_<date>.md",
                   "NEW Claude session", "Why a new session", "Reply to me in the language I write in.", "THREE most important things", "propose_change.py", "independent and skeptical reviewer"):
        assert needle in doc, needle


def test_the_pasted_texts_are_language_independent() -> None:
    """The three texts to paste are in English and tell Claude to answer in the reader's language (no Italian left)."""
    import re
    italian = re.compile(r"\b(Agisci|Scrivi|Leggi|Regole|trappole|ipotesi|italiano|verdetto|fatti a supporto)\b")
    for name in ("AUDIT.md", "GUIDED_DIAGNOSIS.md", "WEEKLY_REVIEW.md"):
        text = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert not italian.search(text), name
        assert "Reply to me in the language I write in." in text, name
