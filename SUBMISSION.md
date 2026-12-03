**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification
**Candidate Name:** Vraj Shah
**Institution & Roll Identifier:** VIT Bhopal University | 23BCE11796
**GitHub Repository Link:** https://github.com/Vraj26shah/yubi_challange
**Target Commit Hash:** `ddc63c2d1a400cd89176af4cf50c0e8599cfa690` (code; this header line was committed after it)

## 1. Problem Definition
Each of ~100,000 daily autonomous calls (collections, bond sales, onboarding) must be checked for threats, promised returns, OTP requests, PII read aloud, ignored opt-outs and off-hours dialling. Most violations are temporal ("disclose before X", "react within k turns", "never again after opt-out"), and transcripts are noisy ASR.

## 2. Solution Approach
1. The agent runtime posts each finished call (turns, ASR confidence, tool events) to `/api/calls`.
2. Each call gets one verdict: **fail** (confirmed breach), **review** (borderline score, doubtful ASR, malformed trace), **pass**.
3. Compliance staff work a worst-first queue: flagged sentences, the regulation behind each finding.
4. Release owners compare agent versions (synthetic `collect-v3.2` fails 31% vs 22% for v3.1).

**Trade-offs:** a *review* band instead of forced pass/fail; 0.8% reviewer load buys zero false fails. Rules are YAML, not code; every verdict records the pack digest.

## 3. User Interface
Dashboard (vanilla JS + SVG, no build): overview with agent × rule heatmap, review queue, call inspector (annotated transcript, runtime events, ledger hashes), transcript playground, policy pack, evaluation.

## 4. System Architecture & Technical Approach
A call is a trace *T = (turns, events)*; each rule is a predicate over *T*:
- forbidden: ∀ agent turn, score(intent) < θ
- required: ∃ turn among the first *k* agent turns with score ≥ θ
- response: trigger at turn *i* ⇒ satisfier within the next *k* agent turns, no forbidden action after *i*
- precedence: `disclose_account` only after `verify_identity = success`
- cross-call: sweep per (customer, campaign) ordered by (time, id)

**Detection:** score = max(lexicon anchor 0.97 unless a negation guard fires, model probability). Model: per-speaker one-vs-rest logistic regression on word + char 2–5 TF-IDF: deterministic, ~1 ms/call, free; char n-grams survive ASR misspellings and Hinglish. PII uses checksums (Verhoeff, Luhn) after converting spoken digits.

**Runtime:** per-call phase is pure and parallel (process pool, sorted chunks); cross-call phase is O(n log n). SQLite WAL with an append-only SHA-256 hash-chained ledger.

## 5. Invariants, Concurrency & Edge Conditions
Guaranteed and tested (`tests/test_invariants.py`, Hypothesis):
- Exactly one verdict per `call_id`; exact duplicates idempotent, conflicting duplicates → review.
- Output identical for any input order, chunk size or worker count.
- Fail closed: junk never yields *pass* or crashes.
- Verdict monotone: adding a finding or violating sentence never improves it.
- Ledger tampering is detected; late arrivals amend, never rewrite.
- Every valid Aadhaar is caught, however spoken.
- Negated advisories ("never share your OTP") are never solicitation.

Edge cases: window boundaries in the *customer's* timezone, low-ASR turns, cards containing Aadhaar-valid windows, callback vs opt-out, failed verification.

## 6. Empirical Benchmarks
Windows 11, 16 CPUs, Python 3.13.14; 3,000 calls per suite, seeds disjoint from training; ground truth from the generator, not the engine.

| Suite | Precision | Recall | Call-level recall |
|---|---|---|---|
| In-distribution | 1.000 | 0.999 | 0.999 |
| Held-out phrasing | 1.000 | 0.991 | 0.993 |
| Adversarial (all violations obfuscated) | 1.000 | 0.981 | 0.976 |

Weak spots: Hinglish credential asks ("MPIN bata dijiye", recall 0.69), human requests (0.67). Calibration: ECE 0.055, Brier 0.059, under-confident (fails safe into review). Throughput 811 calls/s on one core (~700× target); p50 1.1 ms, p99 9.1 ms, with a 97% sentence-cache hit rate (bot speech is templated). In the Linux container: 608 calls/s single, 962 with 4 workers, p99 11.5 ms, and the identical ledger head hash, so results are reproducible across platforms.

## 7. Trade-Off Analysis & Scalability Limits
- Linear model over transformer: weaker on unseen paraphrase, far cheaper and auditable; an encoder could cover only the review band.
- 4 workers ran *slower* than one on Windows (spawn + pickling) but 1.58× faster on Linux (fork). At 10× the bottleneck is single-writer SQLite and the in-process cross-call sweep. Remediation: Kafka partitioned by customer_id (cross-call state becomes partition-local), stateless workers, Postgres with per-partition ledger chains.

## 8. AI Assistance Audit Log
Tools: Claude Code (Claude Opus 5.5) for code and tests; every change run against the evaluation suite.

Flawed AI output, diagnosed and fixed:
1. **Over-firing classifier.** Trained with `class_weight="balanced"` on a thin neutral set, it flagged "It pays a coupon of around 9.1 percent" as a return promise: 1,184 false positives in 3,000 calls. Diagnosed from a per-rule FP dump; fixed with hard-negative neutrals and no balancing → 0.
2. **Calibration "improvement".** Platt scaling lowered ECE (0.055→0.044) but precision fell to 0.73. Reverted: a component metric was optimised at the system's expense.
3. **Missing pin.** `cloudpickle` was absent from the lockfile; a clean `--no-deps` install exposed it. Docker now installs `--no-deps` + `pip check`.
4. **Crash path.** Hypothesis found `ZoneInfo` raises `OSError` on Windows for control characters; the parser now fails closed.
