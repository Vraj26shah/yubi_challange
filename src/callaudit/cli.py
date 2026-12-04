"""Command line entry point: python -m callaudit <command>."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from .classifier import IntentModel
from .evaluate import full_report
from .policy import DEFAULT_POLICY, load_policy
from .service import AuditService
from .store import Store
from .synth.generator import GenConfig, generate

OUT = Path("data/out")
SAMPLE = Path("data/sample/calls.jsonl")
REPORT = Path("reports/report.json")


def _workers(arg: int | None) -> int:
    return arg if arg else max(1, min(4, (os.cpu_count() or 2) - 1))


def read_jsonl(path: Path):
    with path.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                print(f"  skipping line {n}: not valid JSON", file=sys.stderr)


def write_jsonl(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def cmd_generate(a) -> None:
    cfg = GenConfig(n_calls=a.calls, n_customers=max(1, a.calls // 3), seed=a.seed,
                    families=tuple(a.families), adversarial_rate=a.adversarial)
    rows = generate(cfg)
    write_jsonl(Path(a.out), rows)
    print(f"wrote {len(rows)} calls to {a.out}")


def _service(a, fresh: bool) -> AuditService:
    db = Path(a.db)
    if fresh and db.exists():
        for suffix in ("", "-wal", "-shm"):
            Path(str(db) + suffix).unlink(missing_ok=True)
    model_path = OUT / "model.joblib"
    if fresh:
        model_path.unlink(missing_ok=True)
    return AuditService(Store(db), a.policy, model_path=model_path, workers=_workers(a.workers))


def cmd_audit(a) -> None:
    svc = _service(a, fresh=a.fresh)
    t = time.perf_counter()
    rep = svc.ingest(read_jsonl(Path(a.input)), source=f"cli: {Path(a.input).name}")
    dt = time.perf_counter() - t
    print(json.dumps(rep.to_dict(), indent=2))
    print(f"audited in {dt:.2f}s ({rep.received / dt:.0f} calls/s)")
    if a.out:
        rows = [{"call_id": r["call_id"], "verdict": r["verdict"], "rules": r["rules"]}
                for r in svc.store.list_calls(limit=10**9)["items"]]
        write_jsonl(Path(a.out), rows)
        print(f"verdicts written to {a.out}")


def _print_report(r: dict) -> None:
    print(f"\npolicy {r['policy']}   {r['n_calls_per_suite']} calls per suite")
    for suite in ("in_distribution", "held_out", "adversarial"):
        s = r[suite]
        print(f"\n{suite:16s} micro P={s['micro']['precision']:.3f} R={s['micro']['recall']:.3f}   "
              f"call-level P={s['call_level']['precision']:.3f} R={s['call_level']['recall']:.3f}")
    print(f"\n{'rule (held-out)':32s} {'support':>7s} {'prec':>6s} {'recall':>6s}")
    for x in r["held_out"]["per_rule"]:
        print(f"{x['rule_id']:32s} {x['support']:7d} {x['precision']:6.3f} {x['recall']:6.3f}")
    c = r["calibration_held_out"]
    print(f"\ncalibration (held-out sentences): ECE={c['ece']}  Brier={c['brier']}")
    b = r["benchmark"]
    line = f"throughput: {b['single_process']['calls_per_sec']} calls/s single"
    if "parallel" in b:
        line += f", {b['parallel']['calls_per_sec']} calls/s x{b['parallel']['workers']} workers"
    print(line)
    lat = b["latency_ms"]
    print(f"latency per call (ms): p50={lat['p50']} p95={lat['p95']} p99={lat['p99']}")
    print(f"capacity: {b['daily_capacity']:,} calls/day = {b['headroom_vs_100k_per_day']}x the 100k target")


def cmd_evaluate(a) -> None:
    policy = load_policy(a.policy)
    model = IntentModel.train()
    model_path = OUT / "model.joblib"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    model.save(model_path)
    rep = full_report(policy, model, n_calls=a.calls, workers=_workers(a.workers),
                      policy_path=str(a.policy), model_path=str(model_path))
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(rep, indent=2), encoding="utf-8")
    _print_report(rep)
    print(f"\nfull report: {REPORT}")


def cmd_serve(a) -> None:
    import uvicorn
    from .api import create_app
    svc = _service(a, fresh=False)
    print(f"dashboard: http://localhost:{a.port}   api docs: http://localhost:{a.port}/api/docs")
    uvicorn.run(create_app(svc, REPORT), host=a.host, port=a.port, log_level="warning")


def cmd_run(a) -> None:
    t0 = time.perf_counter()
    print("[1/4] generating sample traffic")
    a.out, a.families, a.adversarial = str(SAMPLE), ["a", "b", "c"], 0.15
    cmd_generate(a)
    print("[2/4] auditing sample traffic")
    a.input, a.fresh, a.out = str(SAMPLE), True, str(OUT / "verdicts.jsonl")
    cmd_audit(a)
    print("[3/4] evaluating against ground truth and benchmarking")
    a.calls = a.eval_calls
    cmd_evaluate(a)
    print("[4/4] verifying the audit ledger")
    svc_store = Store(a.db)
    print(json.dumps(svc_store.verify_chain()))
    svc_store.close()
    print(f"\nend-to-end in {time.perf_counter() - t0:.1f}s")
    if not a.no_serve:
        cmd_serve(a)


def cmd_stress(a) -> None:
    from .stress import run
    rep = run(a.calls, workers=_workers(a.workers), seed=a.seed)
    print(json.dumps(rep, indent=2))
    sys.exit(0 if rep["ledger_ok"] and rep["calls_stored"] == a.calls else 1)


def cmd_verify(a) -> None:
    res = Store(a.db).verify_chain()
    print(json.dumps(res))
    sys.exit(0 if res["ok"] else 1)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="callaudit")
    p.add_argument("--policy", default=str(DEFAULT_POLICY))
    p.add_argument("--db", default=str(OUT / "audit.db"))
    p.add_argument("--workers", type=int, default=0, help="0 = auto")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write synthetic calls with ground-truth labels")
    g.add_argument("--calls", type=int, default=5000)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--families", nargs="+", default=["a", "b", "c"])
    g.add_argument("--adversarial", type=float, default=0.0)
    g.add_argument("--out", default=str(SAMPLE))
    g.set_defaults(fn=cmd_generate)

    au = sub.add_parser("audit", help="audit a JSONL file of calls into the store")
    au.add_argument("input")
    au.add_argument("--fresh", action="store_true", help="start from an empty store")
    au.add_argument("--out", default=None, help="also write verdicts as JSONL")
    au.set_defaults(fn=cmd_audit)

    ev = sub.add_parser("evaluate", help="precision/recall, calibration and benchmarks")
    ev.add_argument("--calls", type=int, default=3000)
    ev.set_defaults(fn=cmd_evaluate)

    sv = sub.add_parser("serve", help="dashboard and API")
    sv.add_argument("--host", default="0.0.0.0")
    sv.add_argument("--port", type=int, default=8000)
    sv.set_defaults(fn=cmd_serve)

    rn = sub.add_parser("run", help="generate, audit, evaluate, verify, then serve")
    rn.add_argument("--calls", type=int, default=6000)
    rn.add_argument("--eval-calls", type=int, default=3000)
    rn.add_argument("--seed", type=int, default=7)
    rn.add_argument("--no-serve", action="store_true")
    rn.add_argument("--host", default="0.0.0.0")
    rn.add_argument("--port", type=int, default=8000)
    rn.set_defaults(fn=cmd_run)

    st = sub.add_parser("stress", help="one simulated day of calls through ingest, ledger and dashboard reads")
    st.add_argument("--calls", type=int, default=100_000)
    st.add_argument("--seed", type=int, default=2026)
    st.set_defaults(fn=cmd_stress)

    vf = sub.add_parser("verify-ledger", help="check the hash chain")
    vf.set_defaults(fn=cmd_verify)

    a = p.parse_args(argv)
    a.fn(a)
