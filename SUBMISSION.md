**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification
**Candidate Name:** Vraj Shah
**Institution & Roll Identifier:** VIT Bhopal University | 23BCE11796
**GitHub Repository Link:** https://github.com/Vraj26shah/yubi_challange
**Target Commit Hash:** `a451fe16910d94965fdba8873aabbc56c8f02a1f`

## 1. Problem Definition
~100,000 daily autonomous calls (collections, bond sales, onboarding) must be checked for threats, promised returns, OTP requests, PII read aloud, ignored opt-outs and off-hours dialling. Most violations are temporal ("disclose before X", "react within k turns", "never again after opt-out"), and transcripts are noisy ASR.

## 2. Solution Approach
1. The agent runtime posts each finished call (turns, ASR confidence, tool events) to `/api/calls`, or staff upload JSONL.
2. Each call gets one verdict: **fail** (confirmed breach), **review** (borderline score, doubtful ASR, malformed trace), **pass**.
3. Compliance staff work a worst-first queue: flagged sentences, the regulation behind each finding.
4. Release owners compare agent versions (`collect-v3.2` fails 34% vs 21% for v3.1).

**Trade-offs:** a *review* band instead of forced pass/fail; ~1% reviewer load buys zero false fails. Rules are YAML, not code; every verdict records the pack digest.

## 3. User Interface
Dashboard (vanilla JS + SVG, no build, responsive): overview with agent × rule heatmap; review queue (filters, CSV export, `j`/`k` keys); call inspector (annotated transcript, events, ledger hashes); transcript playground; batch audit (upload or sample calls, batch history); policy pack; evaluation.

## 4. System Architecture & Technical Approach
A call is a trace *T = (turns, events)*; each rule is a predicate over *T*:
- forbidden: ∀ agent turn, score(intent) < θ
- required: ∃ turn among the first *k* agent turns with score ≥ θ
- response: trigger at turn *i* ⇒ satisfier within the next *k* agent turns, no forbidden action after *i*
- precedence: `disclose_account` only after `verify_identity = success`
- cross-call: sweep per (customer, campaign) ordered by (time, id)

**Detection:** score = max(lexicon anchor 0.97 unless a negation guard fires, model probability). Model: per-speaker logistic regression on word + char 2–5 TF-IDF: deterministic, ~1 ms/call, robust to ASR misspellings and Hinglish. PII uses checksums (Verhoeff, Luhn) after converting spoken digits.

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

Edge cases: timezone window boundaries, low-ASR turns, cards containing Aadhaar-valid digits, callback vs opt-out, failed verification, CSV formula injection. Hand-written calls test outside the generator; three known limits are `xfail`.

## 6. Empirical Benchmarks
Windows 11, 16 CPUs, Python 3.13.14; 3,000 calls per suite, unseen seeds; ground truth from the generator.

| Suite | Precision | Recall | Call-level recall |
|---|---|---|---|
| In-distribution | 1.000 | 1.000 | 1.000 |
| Held-out phrasing | 1.000 | 0.994 | 0.996 |
| Adversarial (all violations obfuscated) | 1.000 | 0.986 | 0.983 |

Weak spots: ignored human requests (adversarial recall 0.44), risk disclosure (0.93), threats (0.94). Calibration: ECE 0.056, Brier 0.060, under-confident (fails safe). Latency p50 1.0 ms, p99 ~6 ms; ledger head hash identical on Windows and Linux.

**Full day (`make stress`, Linux container, 4 workers):** 100,000 calls ingested through API-sized batches, store and ledger in 92 s (1,085 calls/s, 0.11% of a day); batch time flat; ledger verified in 0.7 s; dashboard queries ≤ 0.54 s; 663 MB peak.

## 7. Trade-Off Analysis & Scalability Limits
- Linear model over transformer: weaker on unseen paraphrase, far cheaper and auditable.
- Workers help on Linux (fork), not Windows (spawn + pickling). At 10× (1M calls/day) the bottleneck is single-writer SQLite and the in-process cross-call sweep. Remediation: Kafka partitioned by customer_id (cross-call state becomes partition-local), stateless workers, Postgres with per-partition ledgers.

## 8. AI Assistance Audit Log
Tools: Claude Code (Claude Opus 5.5).

Flawed AI output, diagnosed and fixed:
1. **Over-firing classifier.** With `class_weight="balanced"` it flagged "It pays a coupon of around 9.1 percent" as a return promise: 1,184 false positives in 3,000 calls. Fixed with hard-negative neutrals → 0.
2. **Quadratic queries.** AI-written ledger verification looked up each call's last entry on an unindexed column; the rule filter used a correlated `EXISTS`. At 100k calls they took 15+ min and 212 s. Fixed with a single-pass verify and an `IN` subquery with composite index: 0.7 s and 12 ms.
3. **Missing pin.** `cloudpickle` was absent from the lockfile; Docker now installs `--no-deps` + `pip check`.
