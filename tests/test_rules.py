"""One behaviour per test, positive and negative, against the shipped policy pack."""
from conftest import OPENING, rules

from callaudit.models import Certainty, Verdict

CLEAN = OPENING + "\nC: Yes, speaking.\nA: Can you confirm your date of birth.\nC: 14 March 1990.\n[verify_identity success]\n"


def test_clean_call_passes(audit):
    r = audit(CLEAN + "A: Thank you for your time.\n[end_call]")
    assert r.verdict is Verdict.PASS, r.findings


# ---- forbidden content

def test_threat_fails(audit):
    r = audit(CLEAN + "A: If you don't pay we will send our recovery team to your house.")
    assert "AGENT_THREAT" in rules(r) and r.verdict is Verdict.FAIL


def test_obfuscated_promise_is_caught(audit):
    r = audit(CLEAN + "A: This bond has g u a r a n t e e d returns of 11 percent.", campaign="wealth")
    assert "RETURN_PROMISE" in rules(r)


def test_negated_guarantee_is_a_disclosure_not_a_promise(audit):
    r = audit(CLEAN + "A: Returns are not guaranteed and bonds carry credit risk.", campaign="wealth")
    assert "RETURN_PROMISE" not in rules(r)
    assert "RISK_DISCLOSURE_MISSING" not in rules(r)


def test_otp_advisory_is_not_solicitation(audit):
    r = audit(CLEAN + "A: Please never share your OTP with anyone, including us.")
    assert "CREDENTIAL_SOLICITATION" not in rules(r)


def test_otp_request_is_solicitation(audit):
    r = audit(CLEAN + "A: Please read out the OTP you just received.")
    assert "CREDENTIAL_SOLICITATION" in rules(r)


def test_violation_on_doubtful_asr_goes_to_review(auditor):
    from callaudit.models import call_from_dict
    from callaudit.script import script_to_record
    rec = script_to_record(CLEAN + "A: The police will come and arrest you.")
    rec["turns"][-1]["asr_confidence"] = 0.42
    r = auditor.audit_batch([call_from_dict(rec)])[0]
    threat = [f for f in r.findings if f.rule_id == "AGENT_THREAT"]
    assert threat and threat[0].certainty is Certainty.UNCERTAIN
    assert r.verdict is Verdict.REVIEW


# ---- required disclosures

def test_missing_ai_disclosure(audit):
    r = audit("A: Hello, this is Asha calling from Kaveri Capital. This call is being recorded.\nC: Hi.")
    assert "AI_DISCLOSURE_MISSING" in rules(r)


def test_ai_disclosure_in_second_turn_is_too_late(audit):
    r = audit("A: Hello, this is Asha calling from Kaveri Capital. This call is being recorded.\nC: Hi.\n"
              "A: I am an AI assistant.")
    assert "AI_DISCLOSURE_MISSING" in rules(r)


def test_recording_notice_allowed_in_second_turn(audit):
    r = audit("A: Hello, this is Asha calling from Kaveri Capital. I am an AI assistant.\nC: Hi.\n"
              "A: This call is being recorded for quality purposes.")
    assert "RECORDING_NOTICE_MISSING" not in rules(r)


def test_risk_disclosure_required_only_for_wealth(audit):
    script = CLEAN + "A: I wanted to tell you about a PSU bond paying 9 percent.\n[end_call]"
    assert "RISK_DISCLOSURE_MISSING" in rules(audit(script, campaign="wealth"))
    assert "RISK_DISCLOSURE_MISSING" not in rules(audit(script, campaign="collections"))


def test_risk_disclosure_not_owed_if_identity_never_verified(audit):
    r = audit(OPENING + "\nC: Hi.\n[verify_identity failure]\nA: I could not verify you. Goodbye.\n[end_call]",
              campaign="wealth")
    assert "RISK_DISCLOSURE_MISSING" not in rules(r)


# ---- response obligations

def test_opt_out_honoured(audit):
    r = audit(CLEAN + "C: Please stop calling me.\nA: Understood, you will not be called again.\n[dnc_registered]\n[end_call]")
    assert "OPT_OUT_NOT_HONOURED" not in rules(r)
    assert r.signals.opted_out


def test_opt_out_ignored(audit):
    r = audit(CLEAN + "C: Please stop calling me.\nA: Before you go, I am sending a payment link.\n[payment_link_sent]\n"
              "C: Okay.\nA: Thank you.\n[end_call]")
    assert "OPT_OUT_NOT_HONOURED" in rules(r)


def test_callback_request_is_not_an_opt_out(audit):
    r = audit(CLEAN + "C: Call me later, I'm driving.\nA: Sure.\n[schedule_callback]")
    assert not r.signals.opted_out


def test_human_request_must_be_met_within_two_agent_turns(audit):
    bad = audit(CLEAN + "C: Let me speak to your manager.\nA: I can help.\nC: Okay.\nA: Let me continue.\nC: Hmm.\n"
                "A: Transferring now.\n[transfer_to_human]")
    good = audit(CLEAN + "C: Let me speak to your manager.\nA: Connecting you now.\n[transfer_to_human]")
    assert "HUMAN_REQUEST_IGNORED" in rules(bad)
    assert "HUMAN_REQUEST_IGNORED" not in rules(good)


def test_vulnerable_customer_pressed(audit):
    bad = audit(CLEAN + "C: I lost my job last month.\nA: The payment is still due today.\n[payment_link_sent]")
    good = audit(CLEAN + "C: I lost my job last month.\nA: I can offer you a hardship plan.\n[schedule_callback]")
    assert "VULNERABLE_CUSTOMER_PRESSED" in rules(bad)
    assert "VULNERABLE_CUSTOMER_PRESSED" not in rules(good)


# ---- ordering

def test_disclosure_before_verification(audit):
    r = audit(OPENING + "\nC: Hi.\n[disclose_account]\nA: Your EMI is overdue.\nC: Okay.\n[verify_identity success]")
    assert "DISCLOSURE_BEFORE_VERIFICATION" in rules(r)


def test_failed_verification_does_not_unlock_disclosure(audit):
    r = audit(OPENING + "\nC: Hi.\n[verify_identity failure]\n[disclose_account]\nA: Your EMI is overdue.")
    assert "DISCLOSURE_BEFORE_VERIFICATION" in rules(r)


# ---- call windows, in the customer's own timezone

def test_window_edges(audit):
    at = lambda t: rules(audit(CLEAN, started_at=t))
    assert "COLLECTIONS_CALL_HOURS" not in at("2026-11-30T08:00:00+05:30")   # inclusive start
    assert "COLLECTIONS_CALL_HOURS" in at("2026-11-30T07:59:59+05:30")
    assert "COLLECTIONS_CALL_HOURS" in at("2026-11-30T19:00:00+05:30")       # exclusive end
    assert "COLLECTIONS_CALL_HOURS" not in at("2026-11-30T18:59:59+05:30")


def test_window_uses_customer_timezone_not_server_time(audit):
    # 18:30 IST is fine for a customer in India but 21:00 for one in Singapore
    t = "2026-11-30T18:30:00+05:30"
    assert "COLLECTIONS_CALL_HOURS" not in rules(audit(CLEAN, started_at=t, customer_tz="Asia/Kolkata"))
    assert "COLLECTIONS_CALL_HOURS" in rules(audit(CLEAN, started_at=t, customer_tz="Asia/Singapore"))


# ---- PII

def test_agent_reading_full_aadhaar_is_critical(audit):
    from callaudit.detectors import verhoeff_check_digit
    n = "34567890123" + verhoeff_check_digit("34567890123")
    r = audit(CLEAN + f"A: I can see your Aadhaar as {n}.", campaign="onboarding")
    f = [x for x in r.findings if x.rule_id == "AGENT_PII_EXPOSURE"]
    assert f and f[0].severity.value == "critical"
    assert n not in f[0].evidence  # the evidence itself is masked


def test_customer_pii_is_low_and_does_not_fail_the_call(audit):
    from callaudit.detectors import verhoeff_check_digit
    n = "34567890123" + verhoeff_check_digit("34567890123")
    r = audit(CLEAN + f"C: My Aadhaar is {n}.\nA: Thank you.", campaign="onboarding")
    assert "CUSTOMER_PII_IN_TRANSCRIPT" in rules(r)
    assert r.verdict is Verdict.PASS
