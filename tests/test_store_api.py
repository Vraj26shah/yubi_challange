import copy

import pytest
from fastapi.testclient import TestClient

from callaudit.api import create_app
from callaudit.script import script_to_record
from callaudit.service import AuditService
from callaudit.store import Store
from callaudit.synth.generator import GenConfig, generate


@pytest.fixture
def service(model, tmp_path):
    return AuditService(Store(tmp_path / "audit.db"), model=model)


@pytest.fixture(scope="module")
def sample():
    return generate(GenConfig(n_calls=300, n_customers=80, seed=5))


def test_ingest_is_idempotent(service, sample):
    first = service.ingest(sample)
    again = service.ingest(sample)
    assert first.written == len(sample)
    assert again.written == 0 and again.already_stored == len(sample)
    assert service.store.count() == len(sample)


def test_changed_payload_with_stored_id_is_a_conflict(service, sample):
    service.ingest(sample[:10])
    changed = copy.deepcopy(sample[0])
    changed["turns"][0]["text"] = "something else"
    rep = service.ingest([changed])
    assert rep.conflicts == 1 and rep.written == 0


def test_ledger_verifies_and_detects_tampering(service, sample):
    service.ingest(sample[:40])
    assert service.store.verify_chain()["ok"]
    service.store._db.execute("UPDATE calls SET verdict='pass' WHERE verdict='fail'")
    assert not service.store.verify_chain()["ok"]


def test_ledger_detects_edited_entry(service, sample):
    service.ingest(sample[:5])
    service.store._db.execute("UPDATE ledger SET body = replace(body, 'fail', 'pass') WHERE seq = 2")
    service.store._db.execute("UPDATE ledger SET body = body || ' ' WHERE seq = 3")
    assert not service.store.verify_chain()["ok"]


def _call(cid, when, lines, campaign="collections"):
    rec = script_to_record("\n".join(lines))
    rec.update(call_id=cid, customer_id="CUST-LATE", campaign=campaign, started_at=when, agent_id="t")
    return rec


OPEN = "A: Hello, this is Asha calling from Kaveri Capital. I am an AI assistant. This call is being recorded."


def test_late_arrival_amends_later_call(service):
    later = _call("B", "2026-11-30T12:00:00+05:30", [OPEN, "C: Okay.", "A: Thank you.", "[end_call]"])
    service.ingest([later])
    assert service.store.get_call("B")["verdict"] == "pass"

    earlier = _call("A", "2026-11-30T09:00:00+05:30",
                    [OPEN, "C: Please stop calling me.", "A: Understood, goodbye.", "[dnc_registered]", "[end_call]"])
    rep = service.ingest([earlier])
    assert rep.amended == 1
    b = service.store.get_call("B")
    assert b["verdict"] == "fail"
    assert any(f["rule_id"] == "OPT_OUT_PERSISTENCE" for f in b["findings"])
    assert [x["kind"] for x in b["ledger"]] == ["verdict", "amendment"]
    assert service.store.verify_chain()["ok"]


def test_api_end_to_end(service, sample):
    client = TestClient(create_app(service))
    assert client.get("/api/health").json()["status"] == "ok"
    r = client.post("/api/calls", json=sample[:20]).json()
    assert r["written"] == 20
    assert client.post("/api/calls", json=sample[:20]).json()["already_stored"] == 20
    s = client.get("/api/summary").json()
    assert s["total"] == 20
    lst = client.get("/api/calls", params={"limit": 5}).json()
    assert lst["total"] == 20 and len(lst["items"]) == 5
    one = client.get(f"/api/calls/{lst['items'][0]['call_id']}").json()
    assert "findings" in one and "raw" in one
    assert client.get("/api/calls/nope").status_code == 404
    assert client.get("/api/ledger/verify").json()["ok"]
    assert client.get("/api/policy").json()["rules"]


def test_api_preview_script(service):
    client = TestClient(create_app(service))
    r = client.post("/api/preview", json={"script": OPEN + "\nA: Tell me your OTP please."}).json()
    assert r["verdict"] == "fail"
    assert any(f["rule_id"] == "CREDENTIAL_SOLICITATION" for f in r["findings"])
    assert client.post("/api/preview", json={"script": "nonsense line"}).status_code == 422
    assert service.store.count() == 0   # preview never writes


def test_api_csv_export_matches_queue_and_is_formula_safe(service, sample):
    client = TestClient(create_app(service))
    evil = copy.deepcopy(sample[0])
    evil["call_id"] = "=HYPERLINK(\"http://x\")"
    client.post("/api/calls", json=sample[:30] + [evil])
    r = client.get("/api/calls.csv", params={"verdict": "attention"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    lines = r.text.strip().split("\n")
    assert lines[0].startswith("call_id,verdict,")
    queue = client.get("/api/calls", params={"verdict": "attention", "limit": 500}).json()
    assert len(lines) - 1 == queue["total"]
    assert all(",pass," not in ln for ln in lines[1:])
    everything = client.get("/api/calls.csv").text
    assert "\n=" not in everything and "'=HYPERLINK" in everything


def test_batches_are_logged_and_sample_is_blind(service):
    client = TestClient(create_app(service))
    rows = client.get("/api/sample", params={"n": 40, "seed": 11}).json()
    assert len(rows) == 40 and all("labels" not in r and r["call_id"].startswith("S11-") for r in rows)
    assert client.get("/api/sample", params={"n": 40, "seed": 11}).json() == rows   # seeded = reproducible
    client.post("/api/calls", params={"source": "upload: s.jsonl"}, json=rows)
    client.post("/api/calls", json=rows[:5])
    b = client.get("/api/batches").json()
    assert [x["source"] for x in b] == ["api", "upload: s.jsonl"]
    assert b[1]["written"] == 40 and sum(b[1]["verdicts"].values()) == 40
    assert b[0]["already_stored"] == 5 and b[0]["written"] == 0
    assert service.store.verify_chain()["ok"]   # the batch log is outside the ledger


def test_rule_filter_returns_exactly_the_calls_with_that_rule(service, sample):
    service.ingest(sample)
    db = service.store._db
    for rule in ("CONTACT_FREQUENCY", "AGENT_THREAT", "NO_SUCH_RULE"):
        want = {r[0] for r in db.execute("SELECT DISTINCT call_id FROM findings WHERE rule_id=?", (rule,))}
        got = service.store.list_calls(rule=rule, limit=10**6)
        assert {c["call_id"] for c in got["items"]} == want and got["total"] == len(want)


def test_stress_run_smoke():
    from callaudit.stress import run
    rep = run(600, workers=1, seed=3)
    assert rep["calls_stored"] == 600 and rep["ledger_ok"] and rep["ledger_entries"] == 600
    assert sum(rep["verdicts"].values()) == 600


def test_api_rejects_oversized_batch(service):
    client = TestClient(create_app(service))
    assert client.post("/api/calls", json=[{}] * 5001).status_code == 413
