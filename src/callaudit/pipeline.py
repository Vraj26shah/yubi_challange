"""Batch/stream orchestration around the engine.

Guarantees, each covered by tests/test_invariants.py:
  * exactly one verdict per distinct call_id, whatever the duplicates in the input;
  * identical output for any worker count, chunk size or input order;
  * a record that cannot be parsed still gets a verdict (REVIEW), never a silent drop,
    unless it has no call_id at all, in which case it is counted as rejected.
"""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .classifier import IntentModel
from .engine import CallAuditor, cross_call_findings, malformed_result, merge_cross, meta_of, CallMeta
from .models import AuditResult, Call, Certainty, Finding, MalformedCall, Severity, Verdict, call_from_dict
from .policy import Policy, load_policy

CONFLICT = "CONFLICTING_DUPLICATE"


@dataclass
class ParsedBatch:
    calls: list[Call] = field(default_factory=list)
    preset: dict[str, AuditResult] = field(default_factory=dict)  # verdicts decided at parse time
    rejected: int = 0
    duplicates: int = 0


def parse_records(records: Iterable[dict]) -> ParsedBatch:
    out = ParsedBatch()
    by_id: dict[str, list[Call]] = {}
    for raw in records:
        cid = str(raw.get("call_id", "")).strip() if isinstance(raw, dict) else ""
        if not cid:
            out.rejected += 1
            continue
        try:
            call = call_from_dict(raw)
        except MalformedCall as exc:
            out.preset.setdefault(cid, malformed_result(cid, str(exc)))
            continue
        by_id.setdefault(cid, []).append(call)

    for cid in sorted(by_id):
        versions = by_id[cid]
        hashes = {c.payload_hash for c in versions}
        out.duplicates += len(versions) - 1
        if cid in out.preset:
            continue
        chosen = min(versions, key=lambda c: c.payload_hash)  # order-independent choice
        if len(hashes) > 1:
            out.preset[cid] = AuditResult(cid, Verdict.REVIEW, (Finding(
                CONFLICT, Severity.HIGH, Certainty.UNCERTAIN,
                f"{len(hashes)} different payloads share this call_id"),))
        out.calls.append(chosen)
    return out


# ---------------------------------------------------------------- workers

_WORKER: CallAuditor | None = None


def _init_worker(policy_path: str, model_path: str) -> None:
    global _WORKER
    _WORKER = CallAuditor(load_policy(policy_path), IntentModel.load(model_path))


def _work(chunk: list[Call]) -> list[AuditResult]:
    assert _WORKER is not None
    return _WORKER.audit_batch(chunk)


def run_call_phase(calls: list[Call], auditor: CallAuditor, *, workers: int = 1, chunk_size: int = 400,
                   policy_path: str | Path | None = None, model_path: str | Path | None = None) -> list[AuditResult]:
    calls = sorted(calls, key=lambda c: c.call_id)
    chunks = [calls[i:i + chunk_size] for i in range(0, len(calls), chunk_size)]
    if workers <= 1 or len(chunks) <= 1 or not (policy_path and model_path):
        return [r for ch in chunks for r in auditor.audit_batch(ch)]
    workers = min(workers, len(chunks), os.cpu_count() or 1)
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                             initargs=(str(policy_path), str(model_path))) as pool:
        return [r for part in pool.map(_work, chunks) for r in part]


def audit_records(records: Iterable[dict], policy: Policy, model: IntentModel, *, workers: int = 1,
                  chunk_size: int = 400, policy_path=None, model_path=None,
                  prior: list[CallMeta] | None = None):
    """Full audit of a batch.

    `prior` carries history already stored, for cross-call rules. Returns
    (rows sorted by call_id, parse stats, cross-call findings that now apply to prior calls).
    The last item is how a late-arriving call amends verdicts it affects.
    """
    parsed = parse_records(records)
    auditor = CallAuditor(policy, model)
    todo = [c for c in parsed.calls if c.call_id not in parsed.preset]
    results = run_call_phase(todo, auditor, workers=workers, chunk_size=chunk_size,
                             policy_path=policy_path, model_path=model_path)
    by_id = {c.call_id: c for c in parsed.calls}
    metas = [meta_of(by_id[r.call_id], r) for r in results] + list(prior or [])
    extra = cross_call_findings(policy, metas)
    merged: dict[str, tuple[Call | None, AuditResult]] = {
        r.call_id: (by_id[r.call_id], merge_cross(r, extra.get(r.call_id, []))) for r in results}
    for cid, res in parsed.preset.items():
        merged[cid] = (by_id.get(cid), res)
    prior_ids = {m.call_id for m in prior or []}
    amendments = {cid: f for cid, f in extra.items() if cid in prior_ids}
    return [merged[k] for k in sorted(merged)], parsed, amendments
