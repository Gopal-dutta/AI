# Metered strict Sarvam Document AI

Opt in per backend process with `STRICT_PROVIDER_SINGLE_ATTEMPT=1`,
`LLM_MODE=cloud`, `OCR_CLOUD_PROVIDER=sarvam`, `SARVAM_OCR_LANGUAGE=en-IN`.
Set **an explicitly confirmed positive** `SARVAM_DIGITISE_COST_INR_PER_PAGE`;
no vendor rate is embedded in code. Optional `STRICT_SARVAM_RUN_MAX_INR=20`
caps observed INR and conservative next-document preflight. Keep the separate
`STRICT_RUN_MAX_COST_USD` for LLM calls; there is no FX conversion.
These explicit process controls survive project `.env` loading in strict mode.
Default/non-strict mode retains the legacy SDK compatibility behavior.

The adapter uses a single multipart `POST /doc-ai/v1/job/digitise`, explicit
language, `output_format=md`, and `content_type=mixed` (override with
`SARVAM_OCR_CONTENT_TYPE=printed|handwritten|mixed`). HTTP transport retries are
zero, redirects disabled and environment proxies ignored. It never uses Extract.
Submission/HTTP errors, malformed response, poll transport error, unknown usage,
partial/failed/rejected terminal outcome or result retrieval error stop the run.
No resubmission, language switch, alternate provider or local OCR fallback.

`GET /doc-ai/v1/job/{job_id}/status` polling is bounded by
`SARVAM_OCR_TIMEOUT` (default 300 seconds) and counted separately from generation.
At a successful/partial terminal state, one `GET .../results?format=md` retrieves
the documented JSON envelope: `documents[].file_name`, `pages[].page_number`
and `content`. Missing/duplicate/unlocated/empty content fails closed; there is
no guessed separator alignment. A schema difference fails closed rather than
trying a second result format/download request.

Native PDF pages use the existing pdfplumber/structural-scan/quality checks.
Only pages needing OCR are packed into one submission, with results mapped back
to original source page numbers. Source limits (10 OCR pages, 50 MB) refuse
before dispatch instead of decomposing. Image ingestion sends original JPEG/PNG
bytes. Strict engine and ingestion bypass old/unmetered caches. Byte-only legacy
entry points lacking original provenance are refused.

Every accepted page retains original SHA-256, filename, page number and job ID.
Source-hash/language/version caches admit only complete, known-cost, correctly
located output; partial output is preserved only in the incomplete audit ledger.
Repeated complete output has zero new submissions and no additional spend.
Caller-supplied source-quality flags such as `SOURCE_IMAGE_CROPPED` are retained.
The adapter cannot recover missing pixels, detect every crop or invent unseen
columns; a material crop needs a replacement source/human review before report
readiness. OCR text is not surveyor confirmation or statement approval.

Separate native ledger: `storage/ocr_ledger/sarvam/{strict_run_id}.jsonl`.
Fields include original document/hash, job ID, provider page counts, configured
rate, `cost_inr = pages_processed * rate`, submission attempts and poll/fetch
counts. Decimal arithmetic avoids currency rounding across documents. Known
usage remains accounted even if retrieval fails. Uncertain outcomes have
`cost_inr=null`, never a zero-price assumption. No API keys, provider bodies or
exception messages are logged. Native ledger write failure also fails closed.

`new_run(case_reference)` starts native INR spend at zero with the shared strict
case/run lifecycle. The same fatal latch blocks later OCR, mapping and narrative
operations. The INR preflight is a conservative estimate based on actual local
source page count, **not a provider quote**. Later LLM requests still obey the
existing USD/application budget. Both ledgers must be included in live audits.

Official wire references:
- https://docs.sarvam.ai/api-reference/doc-ai/job/digitise
- https://docs.sarvam.ai/api-reference/doc-ai/job/status
- https://docs.sarvam.ai/api-reference/doc-ai/job/results
- https://docs.sarvam.ai/api/api-guides-tutorials/document-intelligence/overview

Offline tests: `venv\Scripts\python.exe tools\test_sarvam_doc_ai.py` and
`tools\test_strict_runtime.py`. All transports/costs/documents are synthetic.
No real case ingestion is authorized by running these tests.
