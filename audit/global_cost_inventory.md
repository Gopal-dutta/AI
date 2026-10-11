# Provider operation inventory

This inventory describes repository behavior, not current provider pricing. No
provider was contacted. Configured model names are read from source defaults;
deployment environment values and credentials were not inspected.

| Operation | Explicit trigger / owner | Provider and model selector | Cache identity | Recovery and accounting |
|---|---|---|---|---|
| Document OCR | Intake after canonical page routing; `backend/ocr/sarvam_doc_ai.py` | Sarvam digitise, explicit language/content type | Current source bytes, adapter version, language, page map | Strict adapter submits once, no transport retries; polls/results counted separately. Page usage times configured INR/page rate; unknown usage stays unknown and fails strict run. |
| Legacy OCR | Non-strict intake; `backend/ocr/engine.py` | Configured OCR backend | Current bytes and raw-transcription cache version | Provider-specific legacy behavior remains; LLM readability cleanup removed from active intake paths. Raw transcription and verification status retained. |
| Embeddings | Explicit ingestion; `backend/rag/embedding_factory.py` | OpenAI embedding model configuration, or local embedding mode | Model/dimensions and source/chunk identity | Strict mode one attempt; otherwise bounded `OPENAI_MAX_RETRIES` (default three total attempts). Failed embedding is a degraded run, never successful indexing. |
| Document extraction | Explicit preparation; `backend/rag/doc_repo.py` | Router deep-task model | Source text/pages, extraction profile, role/event version | Windowed completion and bounded recovery; every router transport attempt has observed or unavailable usage. No unbounded doubled-context loop. |
| Policy read | Preparation; `backend/policy_engine/extract.py` | Injected deep-task call, routed by caller | Policy source and reader/profile version | Structural windows; recovery maximum depth two / seven calls per original window, subject to strict-runtime controls. Grounding precedes acceptance. |
| Policy mapping | Preparation; `backend/policy_engine/mapping.py` | Injected classification-task call | Policy, claim, grounding and mapping version | Event-specific bounded batches; incomplete/duplicate IDs leave records unresolved. No monetary magnitude selection. |
| Prefetch | Explicit orchestration; `backend/rag/report_prefetch.py` | Delegates operations to router/extraction owners | Case, department, source and derivation state | Orchestrator is not another independent inference product. Individual child operations own accounting. |
| Narrative | Explicit prepare endpoint; `backend/rag/repo_narrative.py`, `backend/api/report.py` | Router narrative/deep model | Case, report profile, source revision, narrative version | Bounded larger-budget completion recovery in non-strict mode; strict controls apply. Asset lock serializes independent workers and rechecks persisted state. |
| Report GET, Builder handoff, assembly, DOCX and PDF | Read/render endpoints | None | Canonical snapshot and prepared narrative asset | Must not dispatch inference, even with force-regenerate on assembly. Missing/unverified evidence remains diagnostic. |

Router cloud selection uses `CLOUD_LLM_PROVIDER`; model selectors are
`OPENAI_FAST_MODEL`, `OPENAI_CLASSIFY_MODEL`, `OPENAI_DEEP_MODEL`,
`CLAUDE_HAIKU_MODEL` and `CLAUDE_SONNET_MODEL`. This audit does not validate that
the source defaults are offered or priced by providers today.

Router telemetry records duration, input/cached/output tokens, retries, model,
task, cache hit, usage status and cost status. Missing usage is null/unknown;
estimated pricing is labelled and strict runs reject unknown pricing. OCR uses
page accounting rather than fictional token usage. These heterogeneous records
are not claimed to be a new unified telemetry schema for every local stage.

Offline savings verified by regressions: no OCR readability-rewrite call, reuse
of content-based native-page inspection, reuse of completed narrative assets,
no model work during DOCX/PDF rendering, and no duplicate narrative across two
application workers. No percentage cost reduction is claimed without live
measurements.
