"""Regression gate: the build fails if detection quality or latency slips."""
from callaudit.evaluate import benchmark, calibration, rule_metrics
from callaudit.pipeline import audit_records
from callaudit.synth.generator import GenConfig, generate


def _metrics(policy, model, **cfg):
    records = generate(GenConfig(n_calls=1500, n_customers=500, **cfg))
    rows, _, _ = audit_records(records, policy, model)
    return rule_metrics(records, rows)


def test_held_out_quality(policy, model):
    m = _metrics(policy, model, seed=314, families=("c",))
    assert m["micro"]["precision"] >= 0.98
    assert m["micro"]["recall"] >= 0.95
    assert m["call_level"]["recall"] >= 0.95
    # rules with no learned component must be exact
    exact = {"COLLECTIONS_CALL_HOURS", "PROMOTIONAL_CALL_HOURS", "CONTACT_FREQUENCY",
             "DISCLOSURE_BEFORE_VERIFICATION", "AGENT_PII_EXPOSURE", "CUSTOMER_PII_IN_TRANSCRIPT", "MALFORMED_TRACE"}
    for r in m["per_rule"]:
        if r["rule_id"] in exact:
            assert r["precision"] == r["recall"] == 1.0, r


def test_adversarial_quality(policy, model):
    m = _metrics(policy, model, seed=315, families=("c",), adversarial_rate=1.0)
    assert m["micro"]["precision"] >= 0.98
    assert m["micro"]["recall"] >= 0.93


def test_model_is_calibrated(model):
    assert calibration(model)["ece"] < 0.10


def test_latency_budget(policy, model):
    records = generate(GenConfig(n_calls=300, n_customers=100, seed=316))
    b = benchmark(policy, model, records, workers=1, policy_path="", model_path="", latency_sample=300)
    assert b["latency_ms"]["p99"] < 60
    assert b["headroom_vs_100k_per_day"] > 10
