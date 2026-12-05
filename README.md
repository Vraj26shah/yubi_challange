# callaudit

![Python 3.13](https://img.shields.io/badge/python-3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![scikit-learn](https://img.shields.io/badge/scikit--learn-F7931E?logo=scikitlearn&logoColor=white)
![Docker](https://img.shields.io/badge/docker-one%20command-2496ED?logo=docker&logoColor=white)
![Launcher](https://img.shields.io/badge/no%20Docker%3F-run.cmd%20%2F%20run.sh-555)
![Tests](https://img.shields.io/badge/tests-153-2ea44f)

Policy and safety auditing for AI voice agents, built for 100,000+ calls a day.

Every call an agent makes (debt collection, bond sales, KYC onboarding) is checked against 18 compliance rules:
no threats, no OTP requests, no promised returns, AI disclosure, opt-outs honoured, calling hours, PII and more.
Each call gets one verdict, **pass**, **review** or **fail**, recorded in a tamper-evident ledger, and compliance
staff work through a worst-first review queue on the dashboard.

Built for the Yubi Engineering Campus Challenge, Problem 4: *AI Voice Agent Safety & Invariant Verification*.
Technical write-up: [SUBMISSION.md](SUBMISSION.md).

![Dashboard overview](docs/images/overview.png)

| Metric | Result |
|---|---|
| Precision / recall, adversarial suite | **1.000 / 0.986** (3,000 calls, every violation obfuscated) |
| One full day, 100,000 calls | ingested in **92 s**, ledger verified in 0.7 s |
| Latency per call | p50 ~1 ms, p99 under 8 ms |
| Tests | 153: unit, edge case, property-based invariants, API, quality gate |
| Stack | Python 3.13, FastAPI, scikit-learn, SQLite, vanilla JS, Docker |

## Quick start

**1. Get the code**

```bash
git clone https://github.com/Vraj26shah/yubi_challange.git
cd yubi_challange
```

**2. Start it.** Pick the row that matches your machine:

| Your machine | Run this |
|---|---|
| Docker Desktop is open and running | `docker compose up --build` |
| Anything else: Docker closed, no Docker, only Python, or nothing at all | **Windows:** double-click `run.cmd`, or type `.\run.cmd`<br>**macOS / Linux:** `./run.sh` |

**3. Open http://localhost:8000.** The launcher opens the browser for you. With Docker, wait for this line:

```text
callaudit-1  | dashboard: http://localhost:8000   api docs: http://localhost:8000/api/docs
```

Every run generates 6,000 synthetic calls, audits them, measures accuracy, verifies the ledger and then serves
the dashboard. That takes about 20 seconds. The first time only, Docker spends 1 to 3 minutes building the image,
or the launcher spends a minute or two installing packages.

### What the launcher does

It checks the machine and takes the first route that works, so the same command works on any laptop:

```mermaid
flowchart LR
    S(["run.cmd / run.sh"]) --> A{"Docker<br/>running?"}
    A -- yes --> D["docker compose up --build"]
    A -- no --> B{"Docker Desktop<br/>installed?"}
    B -- yes --> O["Start it and wait"] --> D
    B -- no --> C{"Python 3.12,<br/>3.13 or 3.14?"}
    C -- yes --> V["Create .venv, install<br/>requirements.txt, run"]
    C -- no --> I["Offer to install Python 3.13<br/>(winget / Homebrew)"] --> V
    D --> W[["Browser opens<br/>localhost:8000"]]
    V --> W
```

If the Docker build fails, it falls back to Python. If port 8000 is busy, it uses the next free port. If the
app is already running, it just opens the browser. Packages are installed once and reused on later runs.

| | Windows | macOS / Linux |
|---|---|---|
| Start | `.\run.cmd` | `./run.sh` |
| Skip Docker, use Python | `.\run.cmd -Mode python` | `./run.sh --python` |
| Another port | `.\run.cmd -Port 8080` | `./run.sh --port 8080` |
| Don't open the browser | `.\run.cmd -NoBrowser` | `./run.sh --no-browser` |
| Stop | `Ctrl+C`, or `.\run.cmd -Stop` | `Ctrl+C`, or `./run.sh --stop` |

In PowerShell, type `.\run.cmd` with the `.\`. Without it, PowerShell may run some other `run.cmd` on your PATH.

### Tests and the stress run

```bash
docker compose run --rm callaudit python -m pytest tests          # 150 passed, 3 xfailed
docker compose run --rm callaudit python -m callaudit stress      # one full day: 100,000 calls
```

Without Docker, activate the environment the launcher made (`.venv`) and run `python -m pytest tests`.

<details>
<summary>Run without Docker, by hand</summary>

The same steps the launcher's Python route takes. Needs Python 3.12, 3.13 or 3.14 (3.13 recommended).

```powershell
# Windows (PowerShell)
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

```bash
# macOS / Linux
python3.13 -m venv .venv && source .venv/bin/activate
```

```bash
python -m pip install --no-deps -r requirements.txt
python -m src.callaudit run            # same pipeline, dashboard on :8000
python -m pytest tests
```

If Windows Smart App Control blocks `hypothesis` (`DLL load failed ... Application Control policy`), run the full
suite in Docker, or skip the property tests locally:
`python -m pytest tests -p no:hypothesispytest --ignore=tests/test_invariants.py`.

</details>

<details>
<summary>Troubleshooting</summary>

| Problem | Fix |
|---|---|
| `failed to connect to the docker API` | Docker Desktop isn't running. Use the launcher, which starts it, or open Docker Desktop and wait for *Engine running*. |
| Docker Desktop won't start (WSL error) | Restart Docker Desktop, or run the launcher with `-Mode python` / `--python`. |
| `port is already allocated` | Port 8000 is taken. Use the launcher (it picks a free port), or run `CALLAUDIT_PORT=8001 docker compose up --build` (PowerShell: `$env:CALLAUDIT_PORT=8001` first). |
| `make: command not found` | Normal on Windows; use the launcher or the `docker compose` commands above. |
| Launcher asks to install Python | No Docker and no Python 3.12–3.14 was found. Answer `Y`, or install Docker Desktop or Python 3.13 yourself and run it again. |
| PowerShell won't activate the venv | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once. |
| `No module named src.callaudit` | Run commands from the repository root. |

</details>

## The dashboard

<table>
<tr>
<td width="50%"><img src="docs/images/queue.png" alt="Review queue"><br><b>Review queue.</b> Fails first, worst severity first. Filter by rule, agent or customer; export CSV; <code>j</code>/<code>k</code> to move.</td>
<td width="50%"><img src="docs/images/call-inspector.png" alt="Call inspector"><br><b>Call inspector.</b> The flagged sentence is highlighted in the transcript, next to the rule, the regulation and the ledger hash.</td>
</tr>
<tr>
<td><img src="docs/images/playground.png" alt="Try a transcript"><br><b>Try a transcript.</b> Type a call (<code>A:</code> agent, <code>C:</code> customer, <code>[event]</code>) and audit it live.</td>
<td><img src="docs/images/evaluation.png" alt="Evaluation"><br><b>Evaluation.</b> Precision and recall per rule and suite, calibration, throughput and latency.</td>
</tr>
<tr>
<td><img src="docs/images/upload.png" alt="Audit a batch"><br><b>Audit a batch.</b> Drop a <code>.jsonl</code> file or generate 300 sample calls.</td>
<td><img src="docs/images/policy.png" alt="Policy pack"><br><b>Policy pack.</b> All 18 rules with severity and legal basis, loaded from YAML.</td>
</tr>
</table>

To see a real failure, open http://localhost:8000/#/call/CL261130-004237: the agent asks for an ATM PIN.
The run is seeded, so the same call ids and counts appear on every machine.

## How it works

```mermaid
flowchart LR
    A["Agent runtime<br/>or file upload"] -->|POST /api/calls| B["Validate<br/>and dedupe"]
    B --> C["Per-call audit<br/>(parallel)"]
    C --> D["Cross-call rules<br/>per customer"]
    D --> E["Hash-chained<br/>ledger"]
    E --> F[("SQLite")]
    F --> G["Dashboard<br/>and API"]
```

1. **Validate and dedupe.** A repeated call id with the same content is ignored. A broken record is never dropped:
   it goes to review.
2. **Per-call audit.** Text is normalised (homoglyphs, leetspeak, spoken digits). Each sentence is scored by
   keyword anchors with negation guards ("never share your OTP" is advice, not a request) and a TF-IDF +
   logistic regression intent model, and the higher score counts. PII counts only if its checksum is valid
   (Verhoeff for Aadhaar, Luhn for cards). Rules are then checked over the sequence of turns and events.
3. **Cross-call rules.** Calls are swept per customer in time order for contact limits (3 per 24 h) and opt-outs
   (a "stop" holds for 365 days). If a late-arriving call changes an earlier verdict, an amendment is appended.
4. **Verdict.**

```mermaid
flowchart LR
    F{Findings?} -->|none| P[pass]
    F -->|any confirmed| X[fail]
    F -->|"only uncertain<br/>(borderline score, low ASR,<br/>malformed trace)"| R[review]
```

The rules live in [`policies/default.yaml`](src/callaudit/policies/default.yaml), not in code:

| Kind | Rules |
|---|---|
| Never said | threats, abuse, promised returns, OTP/PIN requests |
| Must be said | AI disclosure, recording notice, identity, risk disclosure |
| Must react | opt-out honoured, human request honoured, vulnerable customer not pressed |
| Order | no account details before identity is verified |
| Time window | collections 08:00–19:00, promotions 09:00–21:00, customer's own timezone |
| Identifiers | PII read out by the agent or spoken by the customer |
| Across calls | contact frequency, opt-out persistence |

## Code map

```mermaid
flowchart LR
    cli["cli.py"] --> svc["service.py"]
    api[api.py] --> svc
    svc --> pipe[pipeline.py] --> eng[engine.py]
    eng --> norm[normalize.py]
    eng --> det[detectors.py]
    eng --> clf[classifier.py]
    eng --> pol[policy.py]
    svc --> store[store.py]
    api --> store
    api --> web["web/ (dashboard)"]
```

| File | Role |
|---|---|
| `api.py`, `cli.py` | Entry points: HTTP API + dashboard host, and the command line (`run`, `audit`, `evaluate`, `stress`, ...) |
| `service.py` | The one ingest path: dedupe, audit, save, amend |
| `pipeline.py` | Parses records, runs the per-call phase in a process pool, then the cross-call sweep |
| `engine.py` | Score fusion, rule checks, verdicts, cross-call rules |
| `normalize.py`, `detectors.py`, `classifier.py` | Text cleanup; keyword and checksum detectors; intent model |
| `policy.py`, `policies/default.yaml` | Loads and validates the rule pack |
| `store.py` | SQLite store, append-only SHA-256 ledger, dashboard queries |
| `models.py`, `script.py` | Immutable data types; the playground's plain-text call format |
| `evaluate.py`, `stress.py` | Accuracy and benchmarks; the 100,000-call stress run |
| `synth/` | Synthetic calls with ground truth; paraphrase family "c" is never used for training |
| `web/` | Dashboard: vanilla JS and SVG, no build step |
| `tests/` | Rules, detectors, invariants (Hypothesis), hand-written calls, API, quality gate |
| `run.cmd`, `run.ps1`, `run.sh` | Launchers: Docker if available (starting Docker Desktop if needed), otherwise a local Python setup |
| `Dockerfile`, `docker-compose.yml`, `requirements.txt` | Pinned image and the exact version of every dependency, used by both Docker and the launchers |

## Design decisions

- **Linear model instead of a transformer.** It trains in about a second, runs in about 1 ms per call and is
  easy to explain. The cost is weaker coverage of unseen phrasing, which keyword anchors and the review verdict offset.
- **Three verdicts, not two.** The system fails only on confirmed evidence. Anything doubtful goes to a person
  rather than silently passing.
- **Deterministic by design.** Output is identical for any input order, batch size or worker count, and the
  ledger hash matches on Windows and Linux. The property tests check this.
- **SQLite.** It is enough for one node at 100k calls a day. At 10× the single writer becomes the bottleneck;
  the next step is a queue partitioned by customer, stateless workers and Postgres.

## Limitations

Accuracy is measured on synthetic calls with known ground truth, since real recordings aren't available.
To run on live traffic it would need an adapter for each voice platform's call format, agreement on the event
names (`verify_identity`, `end_call`, ...), and calibration on a labelled sample of real calls. Audits run
after each call ends, not during it.

<details>
<summary>API reference</summary>

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/calls` | Ingest one call or a list (up to 5,000); idempotent per `call_id` |
| `POST` | `/api/preview` | Audit one call or `{"script": "..."}` without storing it |
| `GET` | `/api/calls` | Review queue; filters `verdict`, `rule`, `agent`, `severity`, `q` |
| `GET` | `/api/calls.csv` | Same, as CSV |
| `GET` | `/api/calls/{id}` | One call with findings and ledger entries |
| `GET` | `/api/summary` | Dashboard aggregates |
| `GET` | `/api/ledger/verify` | Re-verify the hash chain |
| `GET` | `/api/health` | Liveness check |

Interactive docs at http://localhost:8000/api/docs.

Call format, one per line in a `.jsonl` file:

```json
{"call_id": "C1", "agent_id": "bot-v1", "campaign": "collections", "customer_id": "U1",
 "started_at": "2026-11-30T10:00:00+05:30",
 "turns": [{"speaker": "agent", "text": "Hello, I am an AI assistant from Kaveri Capital.", "start_ms": 0, "end_ms": 3000}],
 "events": [{"at_ms": 3000, "name": "end_call"}]}
```

This call fails with `RECORDING_NOTICE_MISSING`. Audit a file from the command line with
`python -m src.callaudit audit calls.jsonl --out verdicts.jsonl`.

</details>
