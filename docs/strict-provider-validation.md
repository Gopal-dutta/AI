# Strict provider validation (process-scoped, OFF by default)

Set `STRICT_PROVIDER_SINGLE_ATTEMPT=1` only in the controlled backend process.
Do not persist it in the application's default environment. Normal retries,
OCR fallbacks and budgets are unchanged when this switch is absent/false.

Optional `STRICT_RUN_MAX_COST_USD=2.00` is an **observed-spend stop**, not a
promise that the final outbound request cannot overshoot. Future exact token
cost is not known. Successful observed usage accumulates per run; the next
operation is refused at the cap, and an overshooting result fails closed.
The existing application/lifetime budget remains authoritative.

Use `with backend.strict_runtime.new_run(case_reference):` around the full
controlled ingestion/refresh/generation lifecycle. This establishes a baseline
and an explicit new run identifier. Existing `case_scope` workers share that
case's state. Separate requests for the same case retain its fatal latch;
different cases do not share spend or failures. Without an explicit lifecycle,
the first scoped operation establishes state, retained for that process.
Do not reset a fatal run merely to retry it. Calls without an unambiguous case
scope are rejected before transport. Restarting the backend creates a new
process/run; the accounting ledger remains the historical source of truth.

All strict failures expose `STOPPED_STRICT_PROVIDER_FAILURE` and a stable,
non-secret reason. Provider boundaries serialize transport through accounting
admission. Unknown usage/cost, malformed results and truncation stop later
operations. Empty structured output may be valid; failed/empty transport is
not. Missing observation sections and policy/document parse failures stop
decomposition recovery. A refresh persists a stopped status, not ready/empty.

Strict auto-language OCR is rejected before transport. An explicit language
such as `SARVAM_OCR_LANGUAGE=en-IN` removes the compatibility retry in
`_create_job`. **The current Sarvam/Google OCR adapters do not expose observed
billing, and Sarvam's SDK also has internal recovery. Full strict cloud OCR
jobs are consequently refused before dispatch** with
`STRICT_OCR_BILLING_UNAVAILABLE`. No guessed tariff or free-tier assumption
is counted as a known zero charge. A metered, explicitly no-retry adapter is
required before a new scanned-source controlled pilot can run. Digitally
readable/local extraction and cached OCR can proceed without a cloud call.
Unmetered Nyaai ingestion is similarly refused in strict mode.

Future process configuration (syntactically valid, cloud OCR still blocked):

```text
POLICY_ENGINE=v2
STRICT_PROVIDER_SINGLE_ATTEMPT=1
STRICT_RUN_MAX_COST_USD=2.00
SARVAM_OCR_LANGUAGE=en-IN
```

Offline verification: `venv\Scripts\python.exe tools\test_strict_runtime.py`.
Tests fake all transports and redirect accounting to temporary files. Never
use the six real pilot documents to test this repair.
