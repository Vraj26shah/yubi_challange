"""HTTP API and dashboard host."""
from __future__ import annotations

import csv
import io
import json
import secrets
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .script import ScriptError, script_to_record
from .service import AuditService
from .synth.generator import GenConfig, generate

WEB = Path(__file__).parent / "web"
MAX_BATCH = 5_000
MAX_EXPORT = 100_000
CSV_COLUMNS = ("call_id", "verdict", "max_severity", "rules", "n_findings",
               "agent_id", "campaign", "customer_id", "started_at")


def _cell(v: Any) -> str:
    """CSV value that a spreadsheet will not run as a formula (call ids come from outside)."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def create_app(service: AuditService, report_path: str | Path | None = None) -> FastAPI:
    app = FastAPI(title="callaudit", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "calls": service.store.count(), "policy": service.policy_tag}

    @app.post("/api/calls")
    def ingest(payload: Any = Body(...), source: str = Query("api", max_length=120)) -> dict[str, Any]:
        records = payload if isinstance(payload, list) else [payload]
        if len(records) > MAX_BATCH:
            raise HTTPException(413, f"at most {MAX_BATCH} calls per request")
        return service.ingest(records, source=source).to_dict()

    @app.get("/api/batches")
    def batches(limit: int = Query(20, ge=1, le=200)) -> list[dict[str, Any]]:
        return service.store.list_batches(limit)

    @app.get("/api/sample")
    def sample(n: int = Query(300, ge=1, le=MAX_BATCH), seed: int | None = None) -> JSONResponse:
        """Fresh synthetic calls (ground-truth labels removed) to try the batch audit with."""
        seed = seed if seed is not None else secrets.randbelow(10**6)
        rows = generate(GenConfig(n_calls=n, n_customers=max(1, n // 3), seed=seed, adversarial_rate=0.15))
        for r in rows:
            r.pop("labels", None)
            r["call_id"] = f"S{seed}-" + str(r["call_id"])
        return JSONResponse(rows, headers={"X-Sample-Seed": str(seed)})

    @app.post("/api/preview")
    def preview(payload: dict = Body(...)) -> dict[str, Any]:
        """Audit one call without storing it. Accepts a call record or {"script": "..."}."""
        record = payload
        if "script" in payload:
            try:
                record = script_to_record(str(payload["script"]))
            except ScriptError as exc:
                raise HTTPException(422, str(exc))
        result = service.preview(record)
        result["record"] = record
        return result

    @app.get("/api/summary")
    def summary() -> dict[str, Any]:
        return {**service.store.summary(), "policy": service.policy_tag}

    @app.get("/api/calls")
    def calls(verdict: str | None = None, rule: str | None = None, agent: str | None = None,
              severity: str | None = None, q: str | None = None,
              limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict[str, Any]:
        return service.store.list_calls(verdict=verdict, rule=rule, agent=agent, severity=severity, q=q,
                                        limit=limit, offset=offset)

    @app.get("/api/calls.csv")
    def calls_csv(verdict: str | None = None, rule: str | None = None, agent: str | None = None,
                  severity: str | None = None, q: str | None = None) -> Response:
        """The queue as CSV, same filters and order as /api/calls, for compliance hand-off."""
        rows = service.store.list_calls(verdict=verdict, rule=rule, agent=agent, severity=severity, q=q,
                                        limit=MAX_EXPORT, offset=0)["items"]
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(CSV_COLUMNS)
        for r in rows:
            w.writerow([_cell(r.get(c)) for c in CSV_COLUMNS])
        return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="callaudit-queue.csv"'})

    @app.get("/api/calls/{call_id}")
    def call(call_id: str) -> dict[str, Any]:
        found = service.store.get_call(call_id)
        if found is None:
            raise HTTPException(404, "unknown call_id")
        return found

    @app.get("/api/policy")
    def policy() -> dict[str, Any]:
        p = service.policy
        return {
            "version": p.version, "name": p.name, "digest": p.digest,
            "thresholds": {"confirm": p.confirm, "review": p.review, "low_asr_confidence": p.low_asr},
            "rules": [{"id": r.id, "type": r.type, "severity": r.severity.value, "campaigns": sorted(r.campaigns),
                       "message": r.message, "source": r.source,
                       "params": {k: (str(v) if not isinstance(v, (int, float, str, list, dict)) else v)
                                  for k, v in r.params.items()}} for r in p.rules],
            "intents": {n: {"speaker": s.speaker.value, "patterns": len(s.patterns), "guards": len(s.guards)}
                        for n, s in sorted(p.intents.items())},
        }

    @app.get("/api/report")
    def report() -> JSONResponse:
        if report_path and Path(report_path).exists():
            return JSONResponse(json.loads(Path(report_path).read_text(encoding="utf-8")))
        return JSONResponse({"error": "no evaluation report yet - run `python -m callaudit evaluate`"}, 404)

    @app.get("/api/ledger/verify")
    def verify() -> dict[str, Any]:
        return service.store.verify_chain()

    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB / "index.html")

    return app
