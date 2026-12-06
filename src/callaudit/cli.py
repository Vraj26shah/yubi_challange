"""Command line entry point: python -m callaudit <command>."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import console as con
from .classifier import IntentModel
from .evaluate import full_report
from .policy import DEFAULT_POLICY, load_policy
from .service import AuditService
from .store import Store
from .synth.generator import GenConfig, generate

ROOT = Path(__file__).resolve().parents[2]   # repo root locally, /app in the image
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


def cmd_audit(a, quiet: bool = False) -> tuple[dict, float]:
    svc = _service(a, fresh=a.fresh)
    t = time.perf_counter()
    rep = svc.ingest(read_jsonl(Path(a.input)), source=f"cli: {Path(a.input).name}")
    dt = time.perf_counter() - t
    d = rep.to_dict()
    if not quiet and getattr(a, "json", False):
        print(json.dumps(d, indent=2))
    elif not quiet:
        v = d["verdicts"]
        print(f"audited {d['received']:,} calls in {dt:.2f}s ({d['received'] / max(dt, 1e-9):,.0f} calls/s)")
        npass, nrev, nfail = v.get("pass", 0), v.get("review", 0), v.get("fail", 0)
        print(f"  verdicts   {con.green(f'pass {npass:,}')}   {con.yellow(f'review {nrev:,}')}   {con.red(f'fail {nfail:,}')}")
        print(f"  stored     {d['written']:,} new, {d['already_stored']:,} already stored, {d['amended']:,} earlier verdicts amended")
        print(f"  skipped    {d['rejected']:,} rejected (no call_id), {d['duplicates_in_batch']:,} duplicates, "
              f"{d['conflicts']:,} conflicting")
    if a.out:
        rows = [{"call_id": r["call_id"], "verdict": r["verdict"], "rules": r["rules"]}
                for r in svc.store.list_calls(limit=10**9)["items"]]
        write_jsonl(Path(a.out), rows)
        if not quiet:
            print(f"verdicts written to {a.out}")
    svc.store.close()
    return rep.to_dict(), dt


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


def cmd_evaluate(a, quiet: bool = False) -> dict:
    policy = load_policy(a.policy)
    model = IntentModel.train()
    model_path = OUT / "model.joblib"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    model.save(model_path)
    rep = full_report(policy, model, n_calls=a.calls, workers=_workers(a.workers),
                      policy_path=str(a.policy), model_path=str(model_path))
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(rep, indent=2), encoding="utf-8")
    if not quiet:
        _print_report(rep)
        print(f"\nfull report: {REPORT}")
    return rep


def _public_url(port: int) -> str:
    """The address a person types. In Docker the host port can differ from the container's."""
    return f"http://localhost:{os.environ.get('CALLAUDIT_PUBLIC_PORT') or port}"


def cmd_serve(a, announce: bool = True) -> None:
    import uvicorn
    from .api import create_app
    svc = _service(a, fresh=False)
    if announce:
        url = _public_url(a.port)
        print(f"dashboard: {url}   api docs: {url}/api/docs", flush=True)
    uvicorn.run(create_app(svc, REPORT), host=a.host, port=a.port, log_level="warning")


# ---------------------------------------------------------------- run

_SAC = "Application Control policy"   # Windows Smart App Control blocking hypothesis' native DLL


def _pytest(extra: list[str]) -> tuple[int, str, float]:
    """Run the suite in a subprocess, echoing pytest's progress lines as they arrive."""
    cmd = [sys.executable, "-m", "pytest", str(ROOT / "tests"), "-o", "addopts=", "-q", "-rx",
           "-p", "no:cacheprovider", "--color=no", *extra]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [str(ROOT / "src"), os.environ.get("PYTHONPATH")])))
    t = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")
    lines = []
    assert proc.stdout is not None
    for line in proc.stdout:
        lines.append(line)
        line = line.rstrip()
        if re.match(r"^[.sxXFE]+\s*(\[\s*\d+%\])?$", line):   # progress dots
            con.info(con.dim(line))
        elif line.startswith("XFAIL"):   # known limitation, documented in the test
            m = re.match(r"XFAIL \S+?\[(?:set\d+-)?(.+?)\](?: - (.*))?$", line)
            con.info(con.dim(f"known limit ({m.group(1)}): {m.group(2) or 'see test'}" if m else line))
        elif line.startswith(("FAILED", "ERROR")):
            con.info(line[:160])
    proc.wait()
    return proc.returncode, "".join(lines), time.perf_counter() - t


def pytest_counts(out: str) -> str | None:
    """'150 passed, 3 xfailed in 28.84s' -> '150 passed, 3 expected failures (known limits)'."""
    tail = [ln for ln in out.splitlines() if re.search(r"\d+ (passed|failed|errors?)", ln)]
    if not tail:
        return None
    counts = re.sub(r" in [\d.]+s.*$", "", tail[-1].strip(" ="))
    return counts.replace("xfailed", "expected failures (known limits)")


def run_tests() -> tuple[bool | None, str]:
    if not (ROOT / "tests").is_dir():
        return None, "tests/ not found next to the package"
    try:
        import pytest  # noqa: F401
    except ImportError:
        return None, "pytest is not installed"
    code, out, dt = _pytest([])
    note = ""
    if code != 0 and _SAC in out:
        con.info("Windows Smart App Control blocked hypothesis; re-running without the property tests")
        code, out, dt = _pytest(["-p", "no:hypothesispytest", "--ignore", str(ROOT / "tests" / "test_invariants.py")])
        note = ", property tests skipped (Smart App Control)"
    counts = pytest_counts(out)
    if counts is None:
        counts = f"pytest exit code {code}"
        if code != 0:
            print(out[-3000:])
    return code == 0, f"{counts}{note}  ({dt:.0f}s)"


def cmd_run(a) -> None:
    t0 = time.perf_counter()
    total = 4 if a.skip_tests else 5
    checks: list[tuple[bool | None, str, str]] = []
    base_url = None if a.no_serve else _public_url(a.port)

    con.step(1, total, "Generating sample traffic")
    a.out, a.families, a.adversarial = str(SAMPLE), ["a", "b", "c"], 0.15
    cfg = GenConfig(n_calls=a.calls, n_customers=max(1, a.calls // 3), seed=a.seed,
                    families=tuple(a.families), adversarial_rate=a.adversarial)
    rows = generate(cfg)
    write_jsonl(Path(a.out), rows)
    con.info(f"{len(rows):,} synthetic calls with ground-truth labels -> {a.out}")

    con.step(2, total, "Auditing the sample traffic against the policy")
    a.input, a.fresh, a.out = str(SAMPLE), True, str(OUT / "verdicts.jsonl")
    rep, dt = cmd_audit(a, quiet=True)
    v = rep["verdicts"]
    attention = v.get("fail", 0) + v.get("review", 0)
    ok = rep["written"] + rep["already_stored"] == rep["received"] - rep["rejected"] and rep["received"] == len(rows)
    con.info(f"{rep['received']:,} calls in {dt:.1f}s ({rep['received'] / dt:,.0f} calls/s), verdicts -> {a.out}")
    con.info(f"pass {v.get('pass', 0):,}   review {v.get('review', 0):,}   fail {v.get('fail', 0):,}"
             f"   (rejected {rep['rejected']}, duplicates {rep['duplicates_in_batch']})")
    checks.append((ok, "Sample audit", f"{rep['received']:,} calls: {v.get('pass', 0):,} pass, "
                                       f"{v.get('review', 0):,} review, {v.get('fail', 0):,} fail"))

    con.step(3, total, "Measuring accuracy against ground truth, and benchmarking")
    a.calls = a.eval_calls
    r = cmd_evaluate(a, quiet=True)
    gates = {"in_distribution": (0.98, 0.95), "held_out": (0.98, 0.95), "adversarial": (0.98, 0.93)}
    acc_ok = True
    for suite, (pmin, rmin) in gates.items():
        m = r[suite]["micro"]
        good = m["precision"] >= pmin and m["recall"] >= rmin
        acc_ok &= good
        con.check(good, suite.replace("_", "-"), f"precision {m['precision']:.3f}  recall {m['recall']:.3f}"
                                                 f"   {con.dim(f'(gate: P>={pmin}, R>={rmin})')}")
    cal = r["calibration_held_out"]
    cal_ok = cal["ece"] < 0.10
    con.check(cal_ok, "calibration", f"ECE {cal['ece']}  Brier {cal['brier']}   {con.dim('(gate: ECE<0.10)')}")
    b = r["benchmark"]
    lat = b["latency_ms"]
    best = b.get("parallel", b["single_process"])
    perf_ok = lat["p99"] < 60 and b["headroom_vs_100k_per_day"] > 10
    con.check(perf_ok, "speed", f"{best['calls_per_sec']:,} calls/s, p99 {lat['p99']} ms, "
                                f"{b['headroom_vs_100k_per_day']}x the 100k/day target")
    adv = r["adversarial"]["micro"]
    checks.append((acc_ok and cal_ok, "Accuracy", f"adversarial P={adv['precision']:.3f} R={adv['recall']:.3f}, "
                                                  f"held-out R={r['held_out']['micro']['recall']:.3f}, ECE {cal['ece']}"))
    checks.append((perf_ok, "Speed", f"{best['calls_per_sec']:,} calls/s, p99 {lat['p99']} ms, "
                                     f"{b['headroom_vs_100k_per_day']}x the 100k/day target"))
    con.info(con.dim(f"per-rule breakdown: {REPORT}" + (f" or {base_url}/#/evaluation" if base_url else "")))

    con.step(4, total, "Verifying the tamper-evident audit ledger")
    store = Store(a.db)
    res = store.verify_chain()
    store.close()
    if res["ok"]:
        con.check(True, "hash chain", f"{res['entries']:,} entries intact, head {res['head'][:16]}...")
        checks.append((True, "Audit ledger", f"{res['entries']:,} entries, hash chain intact"))
    else:
        where = f"broken at seq {res['broken_at']}" if "broken_at" in res else f"mismatch on {res.get('mismatch')}"
        con.check(False, "hash chain", where)
        checks.append((False, "Audit ledger", where))

    if a.skip_tests:
        checks.insert(0, (None, "Test suite", "skipped (--skip-tests)"))
    else:
        con.step(5, total, "Running the test suite (unit, edge cases, invariants, API, quality gate)")
        ok, detail = run_tests()
        con.check(ok, "pytest", detail)
        checks.insert(0, (ok, "Test suite", detail))

    extras = {"queue": f"{attention:,} calls need attention, worst first"}
    con.summary(checks, base_url, extras, time.perf_counter() - t0)
    if a.no_serve:
        sys.exit(0 if all(c[0] is not False for c in checks) else 1)
    cmd_serve(a, announce=False)


# ---------------------------------------------------------------- check

EXAMPLES = ROOT / "examples" / "transcripts"


def _expected(rec: dict) -> tuple[str | None, set[str] | None]:
    verdict = rec.get("expect_verdict")
    rules = rec.get("expect_rules")
    if rules is not None:
        rules = set() if rules.strip().lower() in ("", "none", "-") else {r.strip() for r in rules.split(",") if r.strip()}
    return (verdict.strip().lower() if verdict else None), rules


def transcript_files(paths: list[str]) -> list[Path]:
    """Files and folders as given; folders contribute their *.txt files (PowerShell does not expand globs)."""
    out: list[Path] = []
    for raw in paths or [str(EXAMPLES)]:
        p = Path(raw)
        if p.is_dir():
            out.extend(sorted(p.glob("*.txt")))
        elif p.is_file():
            out.append(p)
        else:
            raise SystemExit(f"callaudit check: no such file or folder: {raw}")
    if not out:
        raise SystemExit("callaudit check: no .txt transcripts found")
    return out


def check_transcripts(files: list[Path], policy, model) -> list[dict]:
    """Audit each transcript on its own (no cross-call history) and compare with its expect_* headers."""
    from .pipeline import audit_records
    from .script import ScriptError, script_to_record
    results = []
    for f in files:
        row = {"file": f.name, "path": str(f)}
        try:
            rec = script_to_record(f.read_text(encoding="utf-8"))
        except (ScriptError, UnicodeDecodeError) as exc:
            row.update(error=str(exc), matched=False)
            results.append(row)
            continue
        rec["call_id"] = f.stem
        (_, res), = audit_records([rec], policy, model)[0]
        exp_v, exp_r = _expected(rec)
        got = {x.rule_id for x in res.findings if x.severity.value != "low"}   # low = redaction notes only
        matched = None if exp_v is None and exp_r is None else (
            (exp_v is None or exp_v == res.verdict.value) and (exp_r is None or exp_r == got))
        row.update(verdict=res.verdict.value, rules=sorted(got), findings=[x.to_dict() for x in res.findings],
                   turns=[t["text"] for t in rec["turns"]], expect_verdict=exp_v,
                   expect_rules=None if exp_r is None else sorted(exp_r), matched=matched, record=rec)
        results.append(row)
    return results


def _verdict_colour(v: str) -> str:
    return {"pass": con.green, "review": con.yellow, "fail": con.red}.get(v, str)(f"{v:<6s}")


def cmd_check(a) -> None:
    files = transcript_files(a.paths)
    model_path = OUT / "model.joblib"
    model = IntentModel.load(model_path) if model_path.exists() else IntentModel.train()
    policy = load_policy(a.policy)
    results = check_transcripts(files, policy, model)
    if a.json:
        print(json.dumps([{k: v for k, v in r.items() if k not in ("record", "turns")} for r in results], indent=2))
    else:
        print(f"\n{con.bold('callaudit check')}  {len(files)} transcript(s), policy {policy.version}@{policy.digest}\n")
        width = max(len(r["file"]) for r in results) + 2
        for r in results:
            if "error" in r:
                print(f"  {r['file']:<{width}s}{con.red('ERROR ')}  {r['error']}")
                continue
            rules = ", ".join(r["rules"]) or con.dim("no findings")
            mark = {True: con.green("as expected"), False: con.red("MISMATCH"), None: ""}[r["matched"]]
            print(f"  {r['file']:<{width}s}{_verdict_colour(r['verdict'])}  {rules}   {mark}")
            if r["matched"] is False:
                print(con.red(f"      expected {r['expect_verdict'] or 'any verdict'} with "
                              f"{', '.join(r['expect_rules']) if r['expect_rules'] is not None else 'any rules'}"))
            if not a.brief:
                for f in r["findings"]:
                    if f["severity"] == "low":
                        continue
                    where = f"turn {f['turn_index']}" if f["turn_index"] is not None else "whole call"
                    ti = f["turn_index"]
                    quote = f["evidence"] or (r["turns"][ti] if ti is not None and 0 <= ti < len(r["turns"]) else "")
                    print(con.dim(f"      {f['rule_id']} ({f['severity']}, {f['certainty']}), {where}: "
                                  f"{quote[:90]}{'...' if len(quote) > 90 else ''}"))
        judged = [r for r in results if r["matched"] is not None]
        good = sum(1 for r in judged if r["matched"])
        print()
        if judged:
            line = f" {good}/{len(judged)} matched their expected verdict and rules."
            print(con.green(line) if good == len(judged) else con.red(line))
        print(con.dim(" See them in the dashboard: paste a transcript into 'Try a transcript' (/#/playground)"))
        print(con.dim(" or upload examples/calls.jsonl on 'Audit a batch' (/#/upload)."))
        print()
    if a.jsonl:
        rows = []
        for r in results:
            if "record" in r:
                rec = {k: v for k, v in r["record"].items() if not k.startswith("expect_")}
                n = r["file"].split("_", 1)[0]
                rec.update(call_id=f"EX-{r['file'].rsplit('.', 1)[0]}", agent_id="example-agent",
                           customer_id=f"EX-CUST-{n}")
                rows.append(rec)
        write_jsonl(Path(a.jsonl), rows)
        print(f"wrote {len(rows)} call records to {a.jsonl}")
    sys.exit(1 if any(r["matched"] is False for r in results) else 0)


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
    au.add_argument("--json", action="store_true", help="print the ingest report as JSON")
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
    rn.add_argument("--no-serve", action="store_true",
                    help="stop after the checks; exit code 1 if any check failed")
    rn.add_argument("--skip-tests", action="store_true", help="do not run the test suite first")
    rn.add_argument("--host", default="0.0.0.0")
    rn.add_argument("--port", type=int, default=8000)
    rn.set_defaults(fn=cmd_run)

    st = sub.add_parser("stress", help="one simulated day of calls through ingest, ledger and dashboard reads")
    st.add_argument("--calls", type=int, default=100_000)
    st.add_argument("--seed", type=int, default=2026)
    st.set_defaults(fn=cmd_stress)

    ck = sub.add_parser("check", help="audit plain-text transcripts and compare with their expected verdicts")
    ck.add_argument("paths", nargs="*", help="transcript files or folders (default: examples/transcripts)")
    ck.add_argument("--brief", action="store_true", help="one line per transcript, no evidence")
    ck.add_argument("--json", action="store_true", help="machine-readable output")
    ck.add_argument("--jsonl", default=None, help="also write the transcripts as call records (for `audit` or upload)")
    ck.set_defaults(fn=cmd_check)

    vf = sub.add_parser("verify-ledger", help="check the hash chain")
    vf.set_defaults(fn=cmd_verify)

    a = p.parse_args(argv)
    a.fn(a)
