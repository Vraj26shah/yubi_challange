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


def test_api_rejects_oversized_batch(service):
    client = TestClient(create_app(service))
    assert client.post("/api/calls", json=[{}] * 5001).status_code == 413
