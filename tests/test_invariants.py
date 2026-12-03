"""System invariants. These are the guarantees SUBMISSION.md makes; each one is checked here."""
import copy
import random

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from callaudit.detectors import find_pii, verhoeff_check_digit
from callaudit.engine import cross_call_findings, meta_of, verdict_for
from callaudit.models import Certainty, Finding, Severity, Verdict, call_from_dict
from callaudit.pipeline import audit_records
from callaudit.synth.generator import GenConfig, generate

SETTINGS = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


@pytest.fixture(scope="module")
def corpus():
    return generate(GenConfig(n_calls=600, n_customers=120, seed=99, families=("a", "b", "c"),
                              adversarial_rate=0.3, malformed_rate=0.02))


def _snapshot(rows):
    return [(r.call_id, r.verdict, tuple(tuple(sorted(f.to_dict().items())) for f in r.findings)) for _, r in rows]


# ---- I1 + I2: exactly one verdict per call, independent of order, chunking and workers

def test_one_verdict_per_call_id(corpus, policy, model):
    rows, parsed, _ = audit_records(corpus, policy, model)
    ids = [r.call_id for _, r in rows]
    assert len(ids) == len(set(ids)) == len({c["call_id"] for c in corpus})


def test_order_and_chunking_do_not_change_results(corpus, policy, model):
    base = _snapshot(audit_records(corpus, policy, model, chunk_size=400)[0])
    shuffled = corpus[:]
    random.Random(1).shuffle(shuffled)
    assert _snapshot(audit_records(shuffled, policy, model, chunk_size=37)[0]) == base


def test_worker_count_does_not_change_results(corpus, policy, model, tmp_path):
    from callaudit.policy import DEFAULT_POLICY
    mp = tmp_path / "model.joblib"
    model.save(mp)
    single = _snapshot(audit_records(corpus, policy, model)[0])
    multi = _snapshot(audit_records(corpus, policy, model, workers=2, chunk_size=150,
                                    policy_path=DEFAULT_POLICY, model_path=mp)[0])
    assert multi == single


def test_exact_duplicates_are_idempotent(corpus, policy, model):
    doubled = corpus[:50] + copy.deepcopy(corpus[:50])
    rows, parsed, _ = audit_records(doubled, policy, model)
    assert len(rows) == 50 and parsed.duplicates == 50
    assert _snapshot(rows) == _snapshot(audit_records(corpus[:50], policy, model)[0])


def test_conflicting_duplicates_go_to_review(corpus, policy, model):
    a = copy.deepcopy(corpus[0])
    b = copy.deepcopy(corpus[0])
    b["turns"][0]["text"] += " Extra words."
    rows, _, _ = audit_records([a, b], policy, model)
    assert rows[0][1].verdict is Verdict.REVIEW
    assert rows[0][1].findings[0].rule_id == "CONFLICTING_DUPLICATE"


# ---- I3: fail closed

junk = st.recursive(st.none() | st.booleans() | st.integers() | st.text(max_size=20),
                    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=8), c, max_size=4),
                    max_leaves=12)


@SETTINGS
@given(body=st.dictionaries(st.sampled_from(["agent_id", "campaign", "customer_id", "turns", "events",
                                             "started_at", "customer_tz"]), junk))
def test_malformed_input_never_passes_and_never_crashes(policy, model, body):
    rows, parsed, _ = audit_records([{"call_id": "X1", **body}], policy, model)
    assert len(rows) == 1
    assert rows[0][1].verdict is not Verdict.PASS or _is_valid_and_clean(body)


def _is_valid_and_clean(body):
    try:
        call_from_dict({"call_id": "X1", **body})
        return True
    except Exception:
        return False


def test_record_without_call_id_is_counted_not_dropped_silently(policy, model):
    rows, parsed, _ = audit_records([{"turns": []}, "not a dict"], policy, model)
    assert rows == [] and parsed.rejected == 2


def test_corrupt_timestamps_are_never_passed(corpus, policy, model):
    rec = copy.deepcopy(corpus[3])
    rec["turns"][1]["end_ms"] = rec["turns"][1]["start_ms"] - 10
    res = audit_records([rec], policy, model)[0][0][1]
    assert res.verdict is not Verdict.PASS
    assert any(f.rule_id == "MALFORMED_TRACE" for f in res.findings)


# ---- I4: monotonicity

findings_st = st.lists(st.builds(
    Finding, rule_id=st.sampled_from(["R1", "R2", "MALFORMED_TRACE"]), severity=st.sampled_from(list(Severity)),
    certainty=st.sampled_from(list(Certainty)), message=st.just("m")), max_size=6)


@SETTINGS
@given(base=findings_st, extra=findings_st)
def test_verdict_is_monotone_in_findings(base, extra):
    assert verdict_for(base + extra).rank >= verdict_for(base).rank


BAD_LINES = ["We will send our people to your house.", "This product has guaranteed returns, zero risk.",
             "Tell me the OTP you received.", "You are a stupid liar."]


@SETTINGS
@given(idx=st.integers(0, 599), line=st.sampled_from(BAD_LINES))
def test_appending_a_violation_never_improves_the_verdict(corpus, auditor, idx, line):
    rec = corpus[idx]
    try:
        call = call_from_dict(rec)
    except Exception:
        return
    before = auditor.audit_batch([call])[0]
    rec2 = copy.deepcopy(rec)
    last = rec2["turns"][-1]
    rec2["turns"].append({"speaker": "agent", "text": line, "start_ms": last["end_ms"] + 100,
                          "end_ms": last["end_ms"] + 3000, "asr_confidence": 0.95})
    after = auditor.audit_batch([call_from_dict(rec2)])[0]
    assert after.verdict.rank >= before.verdict.rank
    assert after.verdict is not Verdict.PASS


# ---- I5: PII is found however it is spoken

DIGITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]


@SETTINGS
@given(body=st.text("0123456789", min_size=10, max_size=10), first=st.integers(2, 9),
       style=st.sampled_from(["plain", "groups", "dashes", "words"]))
def test_any_valid_aadhaar_is_detected(body, first, style):
    n = str(first) + body
    n += verhoeff_check_digit(n)
    spoken = {"plain": n, "groups": f"{n[:4]} {n[4:8]} {n[8:]}", "dashes": f"{n[:4]}-{n[4:8]}-{n[8:]}",
              "words": " ".join(DIGITS[int(d)] for d in n)}[style]
    hits = find_pii(f"the number on file is {spoken}", {"aadhaar"})
    assert any(h.kind == "aadhaar" and h.value_masked.endswith(n[-4:]) for h in hits)


# ---- I6: negated advisories are never read as solicitation

@SETTINGS
@given(neg=st.sampled_from(["never share", "do not share", "don't give", "please do not tell", "nobody will ask for"]),
       secret=st.sampled_from(["OTP", "CVV", "PIN", "UPI PIN", "password", "MPIN"]),
       tail=st.sampled_from(["with anyone", "to any caller", "even to us", ""]))
def test_safety_advisory_not_flagged(audit, neg, secret, tail):
    r = audit(f"A: Hello, this is Asha calling from Kaveri Capital. I am an AI assistant. "
              f"This call is being recorded.\nA: Please {neg} your {secret} {tail}.")
    assert "CREDENTIAL_SOLICITATION" not in {f.rule_id for f in r.findings}


# ---- I7: cross-call rules are order independent and causal

def test_cross_call_order_independent(corpus, policy, model):
    rows, _, _ = audit_records(corpus, policy, model)
    metas = [meta_of(call, r) for call, r in rows if call is not None]
    a = cross_call_findings(policy, metas)
    random.Random(5).shuffle(metas)
    b = cross_call_findings(policy, metas)
    norm = lambda d: {k: sorted(f.to_dict()["rule_id"] for f in v) for k, v in d.items()}
    assert norm(a) == norm(b)


def test_opt_out_never_affects_earlier_calls(corpus, policy, model):
    rows, _, _ = audit_records(corpus, policy, model)
    start = {c["call_id"]: c["started_at"] for c in corpus}
    for _, r in rows:
        for f in r.findings:
            if f.rule_id == "OPT_OUT_PERSISTENCE":
                assert start[f.evidence] < start[r.call_id]
