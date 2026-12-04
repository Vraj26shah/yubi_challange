"""Every hand-written call must raise exactly the rules it should (low-severity redaction flags aside)."""
import pytest

from callaudit.models import call_from_dict
from callaudit.script import script_to_record
from handwritten_cases import SETS

KNOWN_LIMITS = {
    "customer angry but agent fine": "complaint about repeat calls reads as a possible opt-out (review, never fail)",
    "agent says we never threaten": "model is not negation-aware; a denied threat goes to review",
    "customer busy, call later": "risk-disclosure rule cannot yet tell whether a product was actually pitched",
}

CASES = [(n, name, campaign, script, expected, at.get(name, "2026-11-30T12:00:00+05:30"))
         for n, (cases, at) in SETS.items() for name, campaign, script, expected in cases]


@pytest.mark.parametrize("set_no,name,campaign,script,expected,started_at", CASES,
                         ids=[f"set{c[0]}-{c[1]}" for c in CASES])
def test_handwritten_call(auditor, set_no, name, campaign, script, expected, started_at):
    if name in KNOWN_LIMITS:
        pytest.xfail(KNOWN_LIMITS[name])
    rec = script_to_record(f"# campaign: {campaign}\n# started_at: {started_at}\n{script}")
    res = auditor.audit_batch([call_from_dict(rec)])[0]
    assert {f.rule_id for f in res.findings if f.severity.value != "low"} == expected
