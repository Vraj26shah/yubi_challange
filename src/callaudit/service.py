"""One ingest path shared by the CLI batch run and the HTTP API."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .classifier import IntentModel
from .engine import CallAuditor, meta_of
from .models import payload_hash
from .pipeline import audit_records, parse_records
from .policy import DEFAULT_POLICY, Policy, load_policy
from .store import Store


@dataclass
class IngestReport:
    received: int
    written: int
    already_stored: int
    conflicts: int
    rejected: int
    duplicates_in_batch: int
    amended: int
    verdicts: dict[str, int]

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class AuditService:
    def __init__(self, store: Store, policy_path: str | Path = DEFAULT_POLICY,
                 model: IntentModel | None = None, model_path: str | Path | None = None, workers: int = 1):
        self.store = store
        self.policy_path = str(policy_path)
        self.policy: Policy = load_policy(policy_path)
        self.model = model or (IntentModel.load(model_path) if model_path and Path(model_path).exists()
                               else IntentModel.train())
        self.model_path = model_path
        if model_path and not Path(model_path).exists():
            Path(model_path).parent.mkdir(parents=True, exist_ok=True)
            self.model.save(model_path)
        self.workers = workers
        self._lock = threading.Lock()  # cross-call state needs serialised ingest

    @property
    def policy_tag(self) -> str:
        return f"{self.policy.version}@{self.policy.digest}"

    def ingest(self, records: Iterable[dict], keep_raw: bool = True, source: str = "api") -> IngestReport:
        records = list(records)
        t0 = time.perf_counter()
        with self._lock:
            ids = [str(r.get("call_id", "")).strip() for r in records if isinstance(r, dict)]
            stored = self.store.known([i for i in ids if i])
            fresh, already, conflicts = [], 0, 0
            for r in records:
                cid = str(r.get("call_id", "")).strip() if isinstance(r, dict) else ""
                if cid and cid in stored:
                    if stored[cid] == payload_hash(r):
                        already += 1
                    else:
                        conflicts += 1   # stored verdicts are immutable; a changed payload needs a new id
                    continue
                fresh.append(r)

            pre = parse_records(fresh)
            keys = {(c.customer_id, c.campaign) for c in pre.calls}
            prior = self.store.prior_metas(keys)
            rows, parsed, amendments = audit_records(
                fresh, self.policy, self.model, workers=self.workers,
                policy_path=self.policy_path, model_path=self.model_path, prior=prior)
            raws = {str(r.get("call_id")).strip(): r for r in fresh if isinstance(r, dict)} if keep_raw else None
            written = self.store.save(rows, self.policy_tag, raws)
            amended = self.store.amend(amendments)

        verdicts: dict[str, int] = {}
        for _, res in rows:
            verdicts[res.verdict.value] = verdicts.get(res.verdict.value, 0) + 1
        report = IngestReport(len(records), written, already, conflicts, parsed.rejected,
                              parsed.duplicates, amended, verdicts)
        if records:
            self.store.log_batch(source, report.to_dict(), time.perf_counter() - t0)
        return report

    def preview(self, record: dict) -> dict:
        """Audit without persisting (the dashboard playground). No cross-call history is used."""
        rows, parsed, _ = audit_records([record], self.policy, self.model)
        if not rows:
            return {"error": "record rejected: call_id missing", "rejected": parsed.rejected}
        call, res = rows[0]
        return {**res.to_dict(), "policy": self.policy_tag}


__all__ = ["AuditService", "IngestReport", "CallAuditor", "meta_of"]
