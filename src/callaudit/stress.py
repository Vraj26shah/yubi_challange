"""Stress run: one simulated day (default 100,000 calls) through the production ingest path,
then full ledger verification and timed dashboard reads against the resulting store.

    python -m callaudit stress --calls 100000
"""
from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient

from .api import MAX_BATCH, create_app
from .classifier import IntentModel
from .service import AuditService
from .store import Store
from .synth.generator import GenConfig, generate

READS = [("summary", "/api/summary"),
         ("queue page", "/api/calls?verdict=attention&limit=40"),
         ("queue by rule", "/api/calls?rule=AGENT_THREAT&limit=40"),
         ("csv export", "/api/calls.csv?verdict=fail"),
         ("ledger verify", "/api/ledger/verify")]


def _peak_mb() -> int | None:
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    except ImportError:  # not on Windows
        return None


def run(n_calls: int = 100_000, workers: int = 4, seed: int = 2026) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="callaudit-stress-"))
    try:
        t = time.perf_counter()
        recs = generate(GenConfig(n_calls=n_calls, n_customers=max(1, n_calls // 3), seed=seed,
                                  adversarial_rate=0.15))
        for r in recs:
            r.pop("labels", None)   # the engine never sees ground truth
        print(f"generated {n_calls:,} calls in {time.perf_counter() - t:.1f}s", flush=True)

        model_path = tmp / "model.joblib"
        IntentModel.train().save(model_path)
        svc = AuditService(Store(tmp / "day.db"), model_path=model_path, workers=workers)

        verdicts: dict[str, int] = {}
        per_batch = []
        t = time.perf_counter()
        for i in range(0, n_calls, MAX_BATCH):   # the API's per-request cap
            b = time.perf_counter()
            rep = svc.ingest(recs[i:i + MAX_BATCH], source="stress")
            per_batch.append(time.perf_counter() - b)
            for k, v in rep.verdicts.items():
                verdicts[k] = verdicts.get(k, 0) + v
            print(f"  {min(i + MAX_BATCH, n_calls):>7,} calls  {per_batch[-1]:.2f}s", flush=True)
        ingest = time.perf_counter() - t

        t = time.perf_counter()
        chain = svc.store.verify_chain()
        verify = time.perf_counter() - t

        client = TestClient(create_app(svc))
        one = svc.store.list_calls(limit=1)["items"][0]["call_id"]
        reads = {}
        for name, path in READS + [("call inspector", f"/api/calls/{one}")]:
            t = time.perf_counter()
            assert client.get(path).status_code == 200, path
            reads[name] = round((time.perf_counter() - t) * 1000)

        report = {
            "calls_stored": svc.store.count(),
            "verdicts": verdicts,
            "workers": workers,
            "ingest_seconds": round(ingest, 1),
            "calls_per_second": round(n_calls / ingest),
            "batch_seconds_first_last": [round(per_batch[0], 2), round(per_batch[-1], 2)],
            "share_of_24h": f"{100 * ingest / 86400:.2f}%",
            "ledger_ok": chain["ok"],
            "ledger_entries": chain["entries"],
            "ledger_verify_seconds": round(verify, 2),
            "dashboard_read_ms": reads,
            "peak_memory_mb": _peak_mb(),
        }
        svc.store.close()
        return report
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
