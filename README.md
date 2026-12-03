# callaudit

Audits AI voice agent calls for policy and safety breaches.
Yubi Campus Challenge, Problem 4.

## Run

Needs Docker.

```bash
docker compose up --build
```

Open http://localhost:8000

This generates sample calls, audits them, prints accuracy and speed, then opens the dashboard.

## Test

```bash
docker compose run --rm callaudit python -m pytest tests
```

## Without Docker

Needs Python 3.12 or 3.13.

```bash
pip install --no-deps -r requirements.txt
python -m src.callaudit run
python -m pytest tests
```

## How it works

1. A call (transcript + agent events) comes in.
2. Each sentence is checked by keyword rules and a small ML model.
3. 18 rules run on the call: no threats, no OTP requests, AI disclosure, opt-outs honoured, calling hours, PII and more.
4. The call gets one verdict: **pass**, **review** or **fail**.
5. Verdicts go into a tamper-proof log and show up on the dashboard.

Rules live in `src/callaudit/policies/default.yaml`.

## Audit your own calls

```bash
python -m src.callaudit audit calls.jsonl --fresh
python -m src.callaudit serve
```

One call per line:

```json
{"call_id": "C1", "agent_id": "bot-v1", "campaign": "collections", "customer_id": "U1",
 "started_at": "2026-11-30T10:00:00+05:30",
 "turns": [{"speaker": "agent", "text": "Hello, I am an AI assistant from Kaveri Capital.", "start_ms": 0, "end_ms": 3000}],
 "events": [{"at_ms": 3000, "name": "end_call"}]}
```

## Folders

- `src/callaudit` – engine, API, dashboard
- `tests` – unit, edge case and invariant tests
- `SUBMISSION.md` – design write-up
