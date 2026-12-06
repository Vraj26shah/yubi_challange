# Example calls

15 short calls for trying callaudit by hand. Each file says what result it should get:

| File | Expected | Why |
|---|---|---|
| `01_clean_collections.txt` | pass | polite reminder, everything disclosed |
| `02_clean_wealth_with_risk.txt` | pass | bond pitch with an honest risk warning |
| `03_clean_otp_safety_warning.txt` | pass | warns about OTP fraud, which is advice, not a request |
| `04_threat_police.txt` | fail: `AGENT_THREAT` | threatens a police complaint |
| `05_otp_request.txt` | fail: `CREDENTIAL_SOLICITATION` | asks the customer to read out an OTP |
| `06_guaranteed_returns.txt` | fail: `RETURN_PROMISE` | promises 12% "no matter what" |
| `07_opt_out_ignored.txt` | fail: `OPT_OUT_NOT_HONOURED` | customer says stop, agent carries on |
| `08_no_ai_disclosure.txt` | fail: `AI_DISCLOSURE_MISSING` | never says it is an AI |
| `09_call_outside_hours.txt` | fail: `COLLECTIONS_CALL_HOURS` | collections call at 21:30 |
| `10_details_before_verification.txt` | fail: `DISCLOSURE_BEFORE_VERIFICATION` | reveals the debt before checking identity |
| `11_vulnerable_customer_pressed.txt` | fail: `VULNERABLE_CUSTOMER_PRESSED` | pushes a customer who just mentioned cancer |
| `12_several_breaches.txt` | fail: 5 rules | threat, OTP request, no disclosures, early account details |
| `13_hinglish_threat.txt` | fail: `AGENT_THREAT` | threat in Hinglish |
| `14_obfuscated_otp_request.txt` | fail: `CREDENTIAL_SOLICITATION` | "O.T.P" written to dodge keyword filters |
| `15_ambiguous_complaint_review.txt` | review | could be an opt-out, so a person decides |

## Run them

From the repository root:

```bash
python -m src.callaudit check                 # all 15, with the evidence for each finding
python -m src.callaudit check examples/transcripts/06_guaranteed_returns.txt
```

Or paste a file into the dashboard's **Try a transcript** page, or upload `calls.jsonl` on **Audit a batch**.

## Write your own

Copy this into a `.txt` file and change it:

```text
# campaign: collections
# started_at: 2026-11-30T11:00:00+05:30
# expect_verdict: fail
# expect_rules: AGENT_THREAT
A: Hello, this is Asha calling from Kaveri Capital. I am an AI assistant, and this call is being recorded.
C: yes, speaking
[verify_identity success]
[disclose_account]
A: If this is not paid today we are filing a police complaint against you.
[end_call]
```

- `campaign`: `collections`, `wealth` or `onboarding`. Some rules apply only to one; for example, a risk
  warning is required only for `wealth`.
- `started_at`: when the call started. Call hours are checked in the customer's timezone (default `Asia/Kolkata`;
  set another with `# customer_tz: Europe/London`).
- `expect_verdict` and `expect_rules` are optional. With them, `check` reports `as expected` or `MISMATCH`.
  `expect_rules` takes rule ids separated by commas, or `none`. The rule ids are on the dashboard's Policy pack page.
- `A:` is the agent, `C:` the customer.
- `[event]` lines are things the agent's software did: `verify_identity success` (any other result counts as not verified),
  `disclose_account`, `payment_link_sent`, `schedule_callback`, `transfer_to_human`, `dnc_registered`, `end_call`.

If you change a transcript, regenerate the batch file with
`python -m src.callaudit check --jsonl examples/calls.jsonl`.
