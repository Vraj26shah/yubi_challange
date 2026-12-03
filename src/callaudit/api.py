"""HTTP API and dashboard host."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .script import ScriptError, script_to_record
from .service import AuditService

WEB = Path(__file__).parent / "web"
MAX_BATCH = 5_000


def create_app(service: AuditService, report_path: str | Path | None = None) -> FastAPI:
    app = FastAPI(title="callaudit", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "calls": service.store.count(), "policy": service.policy_tag}

    @app.post("/api/calls")
    def ingest(payload: Any = Body(...)) -> dict[str, Any]:
        records = payload if isinstance(payload, list) else [payload]
        if len(records) > MAX_BATCH:
            raise HTTPException(413, f"at most {MAX_BATCH} calls per request")
        return service.ingest(records).to_dict()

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
