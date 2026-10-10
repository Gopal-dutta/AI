# Metered strict Sarvam Document AI

Opt in per backend process with `STRICT_PROVIDER_SINGLE_ATTEMPT=1`,
`LLM_MODE=cloud`, `OCR_CLOUD_PROVIDER=sarvam`, `SARVAM_OCR_LANGUAGE=en-IN`.
Set **an explicitly confirmed positive** `SARVAM_DIGITISE_COST_INR_PER_PAGE`;
no vendor rate is embedded in code. Optional `STRICT_SARVAM_RUN_MAX_INR=20`
caps observed INR and conservative next-document preflight. Keep the separate
`STRICT_RUN_MAX_COST_USD` for LLM calls; there is no FX conversion.
These explicit process controls survive project `.env` loading in strict mode.
`NARRATIVE_WORKERS` and `LLM_MAX_CONCURRENT_CALLS` also remain process-authoritative
in strict mode (set both to `1` for a sequential pilot). Ordinary `.env`
precedence is unchanged when strict mode is off.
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
At a successful/partial terminal state, one `GET .../download-url` obtains
`method`, `url`, `expires_at` and optional `headers`. A fresh credential-free
client fetches the archive once. Only HTTPS GET on the storage host observed in
the authorized synthetic probe is allowed; redirects, expired URLs and credential
headers are refused. Neither signed URL nor response headers enter the ledger.
HTTPX/httpcore logs for the owned artifact-download thread are suppressed only
during that download, preventing INFO-level signed-URL leakage; other threads
and normal API request logging are unaffected.
Unknown storage hosts fail closed, requiring a separately reviewed allowlist update.

The single-page English probe observed `manifest.json`, a primary file at
`<source filename>/<source stem>.md`, and `<source filename>/metadata/page_001.json`.
Manifest fields include status, page_count, pages_succeeded, pages_failed,
pages_discarded, language, and documents with folder/included/status/counts.
Page metadata contains page_num and blocks with reading_order/text plus layout
coordinates and confidence. The parser uses explicit page_num and ordered block
text, validates the manifest against status usage, and remaps subset page numbers
back to original source pages. It never splits Markdown on guessed separators.
Primary Markdown must exist, be valid UTF-8, non-empty and in the correct source
folder. It need not equal block text: headings, bullets and table formatting
legitimately differ. Metadata page identities, complete successful page counts
and unique reading orders remain authoritative; Markdown never determines pages.

Archives are read in memory with bounded compressed/decompressed/member sizes.
Traversal, absolute paths, symlinks, duplicate members/JSON keys, unexpected
members, missing manifest/metadata and unlocated/incomplete pages fail
closed. Old results-envelope caches are invalidated by the adapter version.
The sanitized non-case example is `tools/fixtures/sarvam_digitise_probe.json`.

Before any paid operation call `backend.ocr.native_pdf.inspect_pdf_routing(path)`.
This local-only helper imports no provider and writes no cache, case or ledger.
Its `total_pages`, `native_pages`, `sarvam_pages_required`, original
`ocr_page_numbers` and per-page signals are the SAME decisions consumed by the
strict adapter. Do not use provider-capable `extract_document` as a precheck.

Native eligibility combines Unicode-aware text coherence, visible rendering and
agreement between pdfplumber/PyMuPDF. A large image is a structural signal, not
an unconditional veto. Invisible, sparse, corrupt or ambiguous text still needs
OCR. Legitimate script letters in bilingual schedules are not garbage. Where
extractors differ only in glyph spacing, matching glyph content AND identical
numeric values can corroborate them; the coherent source extractor is used
without rewriting any value. `NATIVE_TEXT_ACCEPTED`, `SCAN_OCR_REQUIRED` and
`NATIVE_TEXT_AMBIGUOUS` expose routing decisions. Normal/non-strict routing is
unchanged. Adapter `doc-ai-strict-3` invalidates earlier-routing caches.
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
- https://docs.sarvam.ai/api-reference/doc-ai/job/download-url
- https://docs.sarvam.ai/api/api-guides-tutorials/document-intelligence/overview

Offline tests: `venv\Scripts\python.exe tools\test_sarvam_doc_ai.py` and
`tools\test_strict_runtime.py`. All transports/costs/documents are synthetic.
No real case ingestion is authorized by running these tests.

The first stopped real pilot's ZIP was not retained. Its exact archive failure
is NOT proven. LIKELY_ARCHIVE_FAILURE_CAUSE = over-strict Markdown/metadata
equivalence or another parser-shape mismatch. Structured synthetic fixtures
demonstrate compatibility, not recovery or reproduction of that missing ZIP.

Offline routing/env tests: `tools/test_native_pdf_routing.py`. Optional
`--source-folder <folder> --audit <directory>` reads the supplied PDFs locally;
it never ingests them or dispatches OCR. Future paid validation order is local
routing/precheck, native extraction, required OCR, evidence validation, policy
analysis, narrative, then rendering. Any strict-fatal OCR result stops that order.
