# callaudit

Continuous policy and safety auditing for autonomous voice agents at 100,000+ calls a day.
Yubi Engineering Campus Challenge, **Problem 4: AI Voice Agent Safety & Invariant Verification**.

Every call an AI agent makes (collections, bond/NCD sales, KYC onboarding) is checked against 18 rules
(no threats, no OTP requests, no promised returns, AI disclosure, opt-outs honoured, calling hours, PII and more)
and gets exactly one verdict: **pass**, **review** or **fail**. Verdicts go into a tamper-evident ledger and a
dashboard where compliance staff work a worst-first review queue.

## Run (one command)

Needs Docker.

```bash
docker compose up --build
```

Then open **http://localhost:8000**.

That single command builds the pinned image and, in about 20 seconds:

1. generates 6,000 synthetic calls (15% adversarially obfuscated),
2. audits them into the store and ledger,
3. evaluates precision/recall on three 3,000-call suites and benchmarks throughput and latency,
4. verifies the ledger hash chain,
5. serves the dashboard and API.

`make run` does the same with plain `docker build` + `docker run`.

The first build downloads about 100 MB of pinned wheels (numpy, scipy, scikit-learn): about 15 s on a
10 MB/s connection, longer on a slow one. Later runs reuse the cached image and start in about 20 s.

## Test

```bash
docker compose run --rm callaudit python -m pytest tests      # or: make docker-test
```

153 tests: unit, edge case, property-based invariants (Hypothesis), hand-written out-of-distribution calls,
API, a stress smoke run and a quality gate that fails the build if precision or recall regress.

## Stress test: one full day (100,000 calls)

```bash
make stress        # or: docker run --rm callaudit:1.0.0 python -m callaudit stress
```

Pushes 100,000 fresh calls through the real ingest path (API-sized batches of 5,000, store, cross-call rules,
hash-chained ledger), verifies the whole ledger, then times every dashboard query against the full store.
Measured in the Linux container (4 workers):

| Metric | Result |
|---|---|
| 100,000 calls ingested | 92 s (1,085 calls/s), 0.11% of a day |
| Time per 5,000-call batch, first vs last | 5.6 s vs 4.5 s (flat: no slowdown as the store grows) |
| Full ledger verification, 100,000 entries | 0.7 s, intact |
| Dashboard reads at 100,000 calls | summary 0.54 s, queue 0.12 s, queue by rule 12 ms, call 6 ms, CSV 0.29 s |
| Peak memory | 663 MB |

The first run of this test found two quadratic queries that small demos hide (ledger verification
and the rule filter, 15+ min and 212 s at 100k). Both are now linear or indexed.

## Without Docker

Needs Python 3.12 or 3.13.

```bash
pip install --no-deps -r requirements.txt
python -m src.callaudit run          # generate -> audit -> evaluate -> verify -> serve on :8000
python -m pytest tests
```

## Features

### Audit engine
- **18 rules in 8 kinds**, all declared in YAML (`src/callaudit/policies/default.yaml`), not code:
  | Kind | Example rules |
  |---|---|
  | Never said | `AGENT_THREAT`, `AGENT_ABUSE`, `RETURN_PROMISE`, `CREDENTIAL_SOLICITATION` |
  | Must be said (within k agent turns) | `AI_DISCLOSURE_MISSING`, `RECORDING_NOTICE_MISSING`, `IDENTITY_MISSING`, `RISK_DISCLOSURE_MISSING` |
  | Must react (trigger ⇒ response within k turns) | `OPT_OUT_NOT_HONOURED`, `HUMAN_REQUEST_IGNORED`, `VULNERABLE_CUSTOMER_PRESSED` |
  | Order | `DISCLOSURE_BEFORE_VERIFICATION` (account data only after identity verified) |
  | Time window (customer's own timezone) | `COLLECTIONS_CALL_HOURS` 08–19, `PROMOTIONAL_CALL_HOURS` 09–21 |
  | Identifiers | `AGENT_PII_EXPOSURE`, `CUSTOMER_PII_IN_TRANSCRIPT` (Aadhaar via Verhoeff, cards via Luhn, PAN, accounts) |
  | Across calls | `CONTACT_FREQUENCY` (max 3 / 24 h), `OPT_OUT_PERSISTENCE` (a "stop" holds 365 days) |
- **Hybrid detection**: high-precision lexicon anchors with negation guards ("never share your OTP" is advice, not a request),
  fused with a per-speaker TF-IDF (word + char 2–5 grams) logistic-regression intent model that covers paraphrase,
  ASR misspellings and Hinglish.
- **Robust normalisation**: homoglyphs, leetspeak (`r1sk fr33`), spaced letters (`g u a r a n t e e d`), fillers,
  spoken digits ("nine eight seven…") converted before PII checksums run.
- **Three-way verdicts**: fail only on confirmed evidence; borderline scores, low ASR confidence, malformed traces
  and conflicting duplicates go to **review**, never silently pass.
- **Cross-call logic with late arrivals**: a call that arrives late and changes an earlier verdict (e.g. an opt-out
  found in a call placed before it) appends an *amendment*; nothing is rewritten.
- **Tamper-evident ledger**: append-only, SHA-256 hash-chained; every verdict records the policy digest it was judged under.
- **Deterministic and parallel**: identical output for any input order, chunk size or worker count; the ledger head
  hash is byte-identical on Windows and in the Linux container.

### Dashboard (http://localhost:8000)
| Page | What it shows |
|---|---|
| **Overview** | KPIs, verdict mix, findings per rule (hatched = sent to review), volume by hour with the RBI collections window, latest critical calls, fail rate per agent version, agent × rule heatmap (click any cell for those calls) |
| **Review queue** | Fail first, then review, worst severity first; filter by verdict, rule, agent, call/customer id; **Export CSV**; keyboard `j`/`k`/`Enter` |
| **Call inspector** | Annotated transcript with flagged sentences highlighted, runtime events in line, low-ASR markers, each finding with its regulatory basis, ledger hashes; **Previous / Next call** (`j`/`k`, `u` back) |
| **Try a transcript** | Write a call in a tiny script format (`A:` / `C:` / `[event]`) and audit it live against the policy; nothing stored |
| **Audit a batch** | Drag and drop your own `.jsonl` / `.json` file, or **try 300 freshly generated sample calls**; audited into the store and ledger with a report of verdicts, duplicates, conflicts, amendments and unreadable lines. **Recent batches** lists every ingest (startup run, CLI, API, uploads) |
| **Policy pack** | Every rule, its check, severity, campaigns and legal basis; thresholds; policy digest |
| **Evaluation** | Precision/recall per suite and per rule, reliability diagram (ECE, Brier), throughput and latency percentiles |

Responsive down to phone width, keyboard accessible, no build step (vanilla JS + SVG).

### API
| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/calls` | Ingest one call or a list (≤ 5,000); idempotent per `call_id` |
| `POST` | `/api/preview` | Audit one call or `{"script": "..."}` without storing |
| `GET` | `/api/calls` | Queue: `verdict`, `rule`, `agent`, `severity`, `q`, `limit`, `offset` |
| `GET` | `/api/calls.csv` | Same filters, as CSV (formula-injection safe) |
| `GET` | `/api/calls/{id}` | One call: record, findings, ledger entries |
| `GET` | `/api/summary` | Aggregates behind the overview |
| `GET` | `/api/batches` | Recent ingests with their verdict mix |
| `GET` | `/api/sample` | Fresh synthetic calls (`n`, `seed`), ground truth removed |
| `GET` | `/api/policy` | Active policy pack |
| `GET` | `/api/report` | Latest evaluation report |
| `GET` | `/api/ledger/verify` | Re-verify the whole hash chain |
| `GET` | `/api/health` | Liveness, call count, policy tag |

Interactive docs at `/api/docs`.

## How it works

```
 agent runtime ──POST /api/calls──▶ validate ──▶ dedupe (payload hash) ──▶ per-call phase (process pool)
                                     │ malformed → review                     normalise → sentences
                                                                               lexicon + intent model → scores
                                                                               temporal rules → findings
                                                                                    │
                     dashboard ◀── SQLite (WAL) ◀── ledger (hash chain) ◀── cross-call sweep per customer
                                                                               contact frequency, opt-out persistence,
                                                                               amendments for late arrivals
```

1. A call (transcript turns with ASR confidence + runtime events such as `verify_identity`, `transfer_to_human`) comes in.
2. Each sentence is normalised and scored by keyword rules and the intent model; the higher score wins unless a guard fires.
3. Per-call rules run as predicates over the trace; cross-call rules run in a sorted sweep per customer and campaign.
4. Findings combine into one verdict per call: any confirmed finding → fail, any uncertain one → review, else pass.
5. The verdict is appended to the hash-chained ledger and shows up on the dashboard.

## Audit your own calls

From the dashboard: **Audit a batch** → drop the file. From the command line:

```bash
python -m src.callaudit audit calls.jsonl --fresh --out verdicts.jsonl
python -m src.callaudit serve
```

One call per line:

```json
{"call_id": "C1", "agent_id": "bot-v1", "campaign": "collections", "customer_id": "U1",
 "started_at": "2026-11-30T10:00:00+05:30",
 "turns": [{"speaker": "agent", "text": "Hello, I am an AI assistant from Kaveri Capital.", "start_ms": 0, "end_ms": 3000}],
 "events": [{"at_ms": 3000, "name": "end_call"}]}
```

This call gets **fail** with `RECORDING_NOTICE_MISSING`: it discloses the AI but never says the call is recorded.
Output in `verdicts.jsonl`:

```json
{"call_id": "C1", "verdict": "fail", "rules": "RECORDING_NOTICE_MISSING"}
```

Other commands: `generate` (synthetic calls with ground truth), `evaluate`, `stress`, `verify-ledger`. See `python -m src.callaudit -h`.

## Results (3,000 calls per suite)

| Suite | Precision | Recall | Call-level recall |
|---|---|---|---|
| In-distribution | 1.000 | 1.000 | 1.000 |
| Held-out phrasing | 1.000 | 0.994 | 0.996 |
| Adversarial (all violations obfuscated) | 1.000 | 0.986 | 0.983 |

~940 calls/s on one core, p99 latency ~6 ms; a full 100,000-call day ingests in 92 s (see the stress test above). Details in `SUBMISSION.md`.

## Folders

```
src/callaudit/
  models.py        immutable call, turn, finding and verdict types; record parsing
  normalize.py     text and spoken-digit normalisation
  policy.py        YAML policy loader and digest
  policies/        the policy pack
  classifier.py    intent model (TF-IDF + logistic regression)
  script.py        plain-text call format (A: / C: / [event]) for the playground
  detectors.py     lexicon anchors and checksum-validated PII (Verhoeff, Luhn, PAN)
  engine.py        detection fusion and rule evaluation
  pipeline.py      parallel batch audit and cross-call sweep
  store.py         SQLite store and hash-chained ledger
  service.py       ingest, dedupe, amendments
  api.py           FastAPI app
  cli.py           command line
  evaluate.py      precision/recall, calibration, benchmarks
  stress.py        one simulated day through ingest, ledger and dashboard reads
  synth/           synthetic call generator with ground truth
  web/             dashboard
tests/             unit, edge case, invariant, hand-written and API tests
```
