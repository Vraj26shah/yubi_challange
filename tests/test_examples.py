"""The example transcripts shipped in examples/ must keep producing the verdict and rules they declare.

Each file carries its own expectation in two header lines, so a reviewer can copy one, change it,
and see the effect with `python -m src.callaudit check <file>`:

    # expect_verdict: fail
    # expect_rules: AGENT_THREAT
"""
import json
from pathlib import Path

import pytest

from callaudit.cli import EXAMPLES, check_transcripts
from callaudit.script import script_to_record

FILES = sorted(EXAMPLES.glob("*.txt"))
BATCH = EXAMPLES.parent / "calls.jsonl"


def test_examples_exist():
    assert len(FILES) >= 10
    verdicts = {script_to_record(f.read_text(encoding="utf-8"))["expect_verdict"] for f in FILES}
    assert verdicts == {"pass", "review", "fail"}, "examples should show all three verdicts"


@pytest.mark.parametrize("path", FILES, ids=[f.stem for f in FILES])
def test_example_matches_its_expectation(policy, model, path: Path):
    (row,) = check_transcripts([path], policy, model)
    assert "error" not in row, row.get("error")
    assert row["expect_verdict"] is not None and row["expect_rules"] is not None, "declare both expect_ headers"
    assert row["verdict"] == row["expect_verdict"], row["findings"]
    assert row["rules"] == row["expect_rules"], row["findings"]
    assert row["matched"] is True


def test_batch_file_is_in_sync_with_transcripts():
    """examples/calls.jsonl is the same calls as records; regenerate with
    `python -m src.callaudit check --jsonl examples/calls.jsonl` after editing a transcript."""
    rows = [json.loads(line) for line in BATCH.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == len(FILES)
    assert len({r["call_id"] for r in rows}) == len(rows)
    assert len({r["customer_id"] for r in rows}) == len(rows), "one customer each, so no cross-call rule fires"
    by_id = {r["call_id"]: r for r in rows}
    for f in FILES:
        rec = script_to_record(f.read_text(encoding="utf-8"))
        row = by_id[f"EX-{f.stem}"]
        assert row["turns"] == rec["turns"] and row["events"] == rec["events"]
        assert row["started_at"] == rec["started_at"] and row["campaign"] == rec["campaign"]
        assert not any(k.startswith("expect_") for k in row)


def test_batch_file_audits_to_the_declared_verdicts(policy, model):
    from callaudit.pipeline import audit_records
    rows = [json.loads(line) for line in BATCH.read_text(encoding="utf-8").splitlines() if line.strip()]
    results, parsed, _ = audit_records(rows, policy, model)
    assert parsed.rejected == 0 and not parsed.preset
    want = {f"EX-{f.stem}": script_to_record(f.read_text(encoding="utf-8"))["expect_verdict"] for f in FILES}
    assert {res.call_id: res.verdict.value for _, res in results} == want
