"""Quality and performance measurement.

Three corpora, all generated with seeds distinct from the training seed:
  in-distribution  phrasing families a+b (what the model trained on, different fills)
  held-out         family c only: paraphrases the model never saw
  adversarial      held-out + every injected violation perturbed (spacing, homoglyphs,
                   leetspeak, fillers, ASR drops)

Rule-level precision/recall compares the set of rule ids the engine raised on each call
with the generator's ground truth. Calibration is measured at sentence level on held-out
phrasing, before lexicon fusion, because that is the probabilistic component.
"""
from __future__ import annotations

import math
import os
import platform
import statistics
import time
from collections import Counter
from typing import Any

import numpy as np

from .classifier import HOLDOUT_FAMILY, IntentModel, labelled_sentences
from .engine import CallAuditor
from .models import Speaker, call_from_dict
from .normalize import normalize
from .pipeline import audit_records
from .policy import Policy
from .synth.generator import GenConfig, generate

LOW_ONLY = {"CUSTOMER_PII_IN_TRANSCRIPT"}


def rule_metrics(records: list[dict], rows) -> dict[str, Any]:
    got_by_id = {res.call_id: {f.rule_id for f in res.findings} for _, res in rows}
    verdict_by_id = {res.call_id: res.verdict.value for _, res in rows}
    tp, fp, fn = Counter(), Counter(), Counter()
    call_tp = call_fp = call_fn = call_tn = 0
    for r in records:
        exp = set(r.get("labels", []))
        got = got_by_id.get(r["call_id"], set())
        if "MALFORMED_TRACE" in exp:   # content of a corrupted trace is not scored
            exp, got = {"MALFORMED_TRACE"}, got & {"MALFORMED_TRACE"}
        for k in exp & got:
            tp[k] += 1
        for k in got - exp:
            fp[k] += 1
        for k in exp - got:
            fn[k] += 1
        bad = bool(exp - LOW_ONLY)
        flagged = verdict_by_id.get(r["call_id"], "pass") != "pass"
        call_tp += bad and flagged
        call_fp += (not bad) and flagged
        call_fn += bad and not flagged
        call_tn += (not bad) and not flagged
    per_rule = []
    for k in sorted(set(tp) | set(fp) | set(fn)):
        p = tp[k] / (tp[k] + fp[k]) if tp[k] + fp[k] else 1.0
        rc = tp[k] / (tp[k] + fn[k]) if tp[k] + fn[k] else 1.0
        f1 = 2 * p * rc / (p + rc) if p + rc else 0.0
        per_rule.append({"rule_id": k, "support": tp[k] + fn[k], "tp": tp[k], "fp": fp[k], "fn": fn[k],
                         "precision": round(p, 4), "recall": round(rc, 4), "f1": round(f1, 4)})
    T, F, N = sum(tp.values()), sum(fp.values()), sum(fn.values())
    return {
        "per_rule": per_rule,
        "micro": {"precision": round(T / (T + F), 4) if T + F else 1.0,
                  "recall": round(T / (T + N), 4) if T + N else 1.0},
        "call_level": {"tp": call_tp, "fp": call_fp, "fn": call_fn, "tn": call_tn,
                       "precision": round(call_tp / (call_tp + call_fp), 4) if call_tp + call_fp else 1.0,
                       "recall": round(call_tp / (call_tp + call_fn), 4) if call_tp + call_fn else 1.0},
        "verdicts": dict(Counter(verdict_by_id.values())),
    }


def calibration(model: IntentModel, seed: int = 101, bins: int = 10) -> dict[str, Any]:
    probs, hits = [], []
    for speaker in (Speaker.AGENT, Speaker.CUSTOMER):
        data = labelled_sentences(speaker, (HOLDOUT_FAMILY,), seed, fills_per_template=4)
        labels = model.labels(speaker)
        p = model.predict(speaker, [normalize(s) for s, _ in data])
        for row, (_, intent) in zip(p, data):
            for j, lab in enumerate(labels):
                probs.append(float(row[j]))
                hits.append(1.0 if lab == intent else 0.0)
    model.clear_cache()
    probs_a, hits_a = np.array(probs), np.array(hits)
    edges = np.linspace(0, 1, bins + 1)
    table, ece = [], 0.0
    for i in range(bins):
        mask = (probs_a >= edges[i]) & ((probs_a < edges[i + 1]) if i < bins - 1 else (probs_a <= 1))
        n = int(mask.sum())
        if n == 0:
            continue
        conf, acc = float(probs_a[mask].mean()), float(hits_a[mask].mean())
        ece += n / len(probs_a) * abs(conf - acc)
        table.append({"bin": f"{edges[i]:.1f}-{edges[i + 1]:.1f}", "n": n,
                      "mean_confidence": round(conf, 4), "observed_rate": round(acc, 4)})
    brier = float(np.mean((probs_a - hits_a) ** 2))
    return {"ece": round(ece, 4), "brier": round(brier, 5), "pairs": len(probs), "bins": table}


def benchmark(policy: Policy, model: IntentModel, records: list[dict], *, workers: int,
              policy_path: str, model_path: str, latency_sample: int = 400) -> dict[str, Any]:
    out: dict[str, Any] = {"calls": len(records)}
    model.clear_cache()
    t = time.perf_counter()
    audit_records(records, policy, model, workers=1)
    single = time.perf_counter() - t
    out["single_process"] = {"seconds": round(single, 3), "calls_per_sec": round(len(records) / single, 1)}
    if workers > 1:
        t = time.perf_counter()
        audit_records(records, policy, model, workers=workers, policy_path=policy_path, model_path=model_path)
        multi = time.perf_counter() - t
        out["parallel"] = {"workers": workers, "seconds": round(multi, 3),
                           "calls_per_sec": round(len(records) / multi, 1),
                           "speedup": round(single / multi, 2)}

    # per-call latency, cold cache, one call at a time (the streaming API path)
    model.clear_cache()
    auditor = CallAuditor(policy, model)
    calls = [call_from_dict(r) for r in records[:latency_sample] if "MALFORMED_TRACE" not in r.get("labels", [])]
    lat = []
    for c in calls:
        t = time.perf_counter_ns()
        auditor.audit_batch([c])
        lat.append((time.perf_counter_ns() - t) / 1e6)
    lat.sort()

    def pct(q: float) -> float:
        return round(lat[min(len(lat) - 1, math.ceil(q * len(lat)) - 1)], 3)

    out["latency_ms"] = {"p50": pct(0.50), "p95": pct(0.95), "p99": pct(0.99), "max": round(lat[-1], 3),
                         "mean": round(statistics.fmean(lat), 3), "n": len(lat)}
    best = max(out["single_process"]["calls_per_sec"], out.get("parallel", {}).get("calls_per_sec", 0))
    out["daily_capacity"] = int(best * 86_400)
    out["headroom_vs_100k_per_day"] = round(best * 86_400 / 100_000, 1)
    out["cache"] = {"hits": model.cache_hits, "misses": model.cache_misses}
    out["environment"] = {"python": platform.python_version(), "machine": platform.machine(),
                          "system": platform.system(), "cpus": os.cpu_count()}
    return out


def full_report(policy: Policy, model: IntentModel, *, n_calls: int, workers: int,
                policy_path: str, model_path: str, seed: int = 2027) -> dict[str, Any]:
    report: dict[str, Any] = {"policy": f"{policy.version}@{policy.digest}", "n_calls_per_suite": n_calls}
    suites = {
        "in_distribution": GenConfig(n_calls=n_calls, n_customers=n_calls // 3, seed=seed, families=("a", "b")),
        "held_out": GenConfig(n_calls=n_calls, n_customers=n_calls // 3, seed=seed + 1, families=("c",)),
        "adversarial": GenConfig(n_calls=n_calls, n_customers=n_calls // 3, seed=seed + 2, families=("c",),
                                 adversarial_rate=1.0),
    }
    held_records = None
    for name, cfg in suites.items():
        records = generate(cfg)
        rows, _, _ = audit_records(records, policy, model, workers=workers,
                                   policy_path=policy_path, model_path=model_path)
        report[name] = rule_metrics(records, rows)
        if name == "held_out":
            held_records = records
    report["calibration_held_out"] = calibration(model)
    report["benchmark"] = benchmark(policy, model, held_records, workers=workers,
                                    policy_path=policy_path, model_path=model_path)
    return report
