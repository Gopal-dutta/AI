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

Strict Sarvam OCR uses `backend/ocr/sarvam_doc_ai.py`, not the legacy SDK.
One direct HTTP Digitise submission per source is followed by read-only status
polling and one results fetch. Explicit language, observed page usage and an
operator-configured positive INR/page rate are required. Native PDF pages remain
free; scan pages are remapped to their original source positions. Larger than
10 OCR pages is refused, never automatically split into more paid jobs.
See [Sarvam strict OCR](sarvam-strict-ocr.md) for wire contracts and native
INR accounting. Google and Nyaai remain unmetered and refused in strict mode.

Future process configuration (rate must be explicitly supplied by operator):

```text
POLICY_ENGINE=v2
STRICT_PROVIDER_SINGLE_ATTEMPT=1
STRICT_RUN_MAX_COST_USD=2.00
SARVAM_OCR_LANGUAGE=en-IN
LLM_MODE=cloud
OCR_CLOUD_PROVIDER=sarvam
STRICT_SARVAM_RUN_MAX_INR=20
```

Also set `SARVAM_DIGITISE_COST_INR_PER_PAGE` to the operator-confirmed tariff;
missing or invalid rate refuses transport. No vendor rate or FX is assumed.

Offline verification: `venv\Scripts\python.exe tools\test_strict_runtime.py`.
Tests fake all transports and redirect accounting to temporary files. Never
use the six real pilot documents to test this repair.
