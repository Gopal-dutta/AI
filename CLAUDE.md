# CLAUDE.md

Guidance for Claude Code working in this repository.

> **This file is NOT an implementation diary.**
> Permanent project knowledge stays. Implementation history must not accumulate.
> When an implementation completes, REPLACE the single `CURRENT IMPLEMENTATION
> STATE` section — never append another one. Preserve permanent architectural and
> business RULES; delete the historical narrative that produced them. Remove old
> prompts, old test counts, old file lists, old "already fixed" lists and
> superseded approaches. If a past pass introduced a durable rule, keep the rule,
> not the story.

---

## 1. Project

**AKG AI ClaimBrain** — insurance claim document intelligence. Users upload case
documents (policies, JIRs, FIRs, invoices, mostly scanned PDFs), ask questions
over them (RAG chat), and generate survey reports — ILA (Interim/Immediate Loss
Advice) and FSR (Final Survey Report) — as DOCX and PDF.

FastAPI backend + Streamlit frontend. Git repository.

Department **Engineering** with three project sub-types — **Solar / WTG /
Erection** — are the authoritative implemented formats. They share every section;
only "PROJECT DETAILS" fields differ. Other lines of business (Fire, Marine,
Property) run through the same pipeline on an Engineering template until a
dedicated one exists; a template name must NEVER manufacture facts.

## 2. Commands

```bat
run_backend.bat    :: uvicorn backend.main:app --port 8000 --reload (venv\Scripts\python.exe)
run_frontend.bat   :: streamlit run frontend/app.py --port 8501
```

Always use the project venv: `venv\Scripts\python.exe`. Frontend talks to the
backend at `http://localhost:8000/api`. All configuration is in `.env` at the
project root (loaded by `backend/env_loader.py::load_project_env`). Router config
is read at MODULE IMPORT, so an `.env` edit needs a backend restart.

Sample input cases for testing live in `Cases/`.

## 3. Testing — run these after any change to the paths they cover

No pytest. Assert-based suites in `tools/`, each runnable directly:

| Suite | Covers |
|---|---|
| `test_plan_guards.py` | architecture invariants (extraction, schema, policy, persistence, completion contract) |
| `test_report_spec.py` | the report-spec contract + real saved-report re-renders |
| `test_report_text.py` | the canonical money / list / English layer |
| `test_report_canonical_e2e.py` | Report Builder → report model → PDF + DOCX, incl. real DOCX properties |
| `test_report_reuse.py` | narrative persistence and provider-call counts (ILA↔FSR) |
| `test_report_content_42.py`, `test_report_content_43.py` | report content contract |
| `test_report_builder_rows.py`, `test_report_builder_selection.py` | Report Builder state/lifecycle |
| `test_final_validation.py` | ILA occurrence + cross-cutting validation |
| `test_claim_amount_business.py` | claim-amount semantics + hardcoding audit |
| `test_frontend_render.py`, `test_frontend_chat_index.py`, `test_frontend_contract.py` | frontend render + payload contract |
| `test_chat_query.py` | chat backend: retrieval, citation provenance, case isolation, HTTP error categories, document-agnostic intake |
| `test_field_matrix.py` | the field-by-field audit matrix: every report field's SOURCE -> mapper -> storage -> Builder -> PDF -> DOCX path, and its missing-data behaviour |
| `test_document_agnostic.py` | one synthetic NON-Engineering case across nine document types: evidence aggregation, priority, SI hierarchy, report-type separation |
| `test_xlsx_path.py` | spreadsheet intake end to end: upload validation, extraction, chunking, page scan, mapping, both renderers |
| `test_chat_regression.py` | the twelve chat scenarios at both edges (HTTP + frontend): empty query, unknown case, case switching, provider error / malformed / truncated |
| `test_efficiency_fixes.py` | the E-pass: Sarvam page alignment, the one case-folder resolver, atomic repo write, the narrative's larger-budget retry, the single-request chat fan-out, throttled Qdrant/partial-save, reused plan prefixes, embedding retry + telemetry + split, upload refcount, the Regarding policy sentence |

Plus `python -m compileall backend frontend tools`.

**A red suite is worse than no suite.** When a guard asserts behaviour a new
instruction deliberately replaced, UPDATE the guard to the new contract — never
loosen it, never delete it, and never re-introduce removed behaviour to make a
stale guard pass.

Two legacy driver scripts are rotted against today's APIs and are NOT part of the
maintained suite: `test_affected_items_delete.py`, `test_si_workflow_end_to_end.py`.

## 4. Architecture

```
POST /api/upload                     api/upload.py
  BackgroundTask _run_ingestion
    IngestionPipeline.ingest_files   rag/ingestion.py
      _extract_text_from_file        scan detection -> OCR (Sarvam) or PyMuPDF
      _chunk_documents               RULE-BASED ONLY, verbatim, zero AI
      _embed_and_store               OpenAI text-embedding-3-large -> Qdrant
    daemon thread _background_llm_work
      REPORT_PREFETCH_LAZY=true -> build_repo only
      otherwise                 -> rag/report_prefetch.precompute_report_assets

rag/report_prefetch.precompute_report_assets       THE one orchestrator
  _get_all_pages (every allowed file type)
  -> website API fields (_api_fields.json)     prov=website_api
  -> field cache                               prov=field_cache
  -> legacy regex scan                         prov=jir_regex / regex_iar / ...
  -> USE_REPO_PIPELINE=true:
       doc_repo.build_repo         per-document structured AI extraction
       repo_fill.fill_exact_fields NO AI; + _apply_policy_structure + validators
       repo_narrative.generate_narrative
  -> _restore_api_authoritative(...)
  -> persisted to .ingestion_meta.json["report_prefetch"]

api/report.py::_generate_report_impl               runs ZERO AI
  prefetch blob -> field_cache fill-blanks -> _resolve_narrative
  -> clause/SI selections -> manual_fields -> _apply_fmt
  -> DB field_overrides -> _build_report -> _render_pdf / _render_docx
```

`backend/api/` holds exactly 7 routers, all mounted under `/api`: upload, query,
report, health, overrides, photos, case_api.

### Key files

| File | Role |
|---|---|
| `backend/llm/router.py` | the single LLM entry point; provider dispatch, retries, telemetry, budget, per-case ledger, the completion contract |
| `backend/ocr/engine.py` | layered OCR; scan detection; content-keyed cache |
| `backend/ocr/sarvam_ocr.py` | cloud OCR path |
| `backend/rag/ingestion.py` | per-session ingestion into Qdrant |
| `backend/rag/query_engine.py` + `hybrid_retrieval.py` | chat QnA: hybrid regex+vector retrieval |
| `backend/rag/report_prefetch.py` | the orchestrator; both pipelines; `_clean` is the field write choke point |
| `backend/rag/doc_repo.py` | per-document structured AI extraction + `extract_policy_structure` |
| `backend/rag/repo_fill.py` | exact fields, no AI; policy structure -> report fields; validators |
| `backend/rag/repo_narrative.py` | the narrative prompts (`_NARRATIVE_SPEC`) |
| `backend/rag/report_text.py` | **the canonical report-text layer**: ONE money formatter, ONE list model, ONE English backstop |
| `backend/rag/report_schema.py` | FieldDefs and sections; `SCHEMA_REGISTRY` |
| `backend/rag/field_cache.py` | `COMMON_FIELDS` vs `REPORT_SPECIFIC_FIELDS` |
| `backend/rag/field_memory.py` | per-insured memory, allowlisted |
| `backend/rag/clause_catalogue.py` + `backend/data/clause_catalogue.json` | clause reference + matcher |
| `backend/rag/engineering_domain.py` + `backend/data/engineering_profiles.json` | engineering vocabulary and risk profiles (reference only) |
| `backend/rag/case_orchestrator.py` | deterministic planning: workload class, window size, route |
| `backend/api/report.py` | report assembly + BOTH renderers |
| `frontend/app.py` | ~46 lines: page config, state, theme, sidebar, router |
| `frontend/services/` | `api.py` is the ONLY place the UI talks to the backend; `workspace.py` case-scoped calls |
| `frontend/views/report/` | `schema` (field map) · `context` · `header` · `fields` · `policy` · `photos` · `payload` · `downloads` · `preview` |

Deeper forensic map: `docs/Insurance FSR-ILA System Architecture.md`.

### Directory cautions

- `code/` — dated zip backups and one extracted old snapshot. **Never edit.** The
  live code is top-level `backend/` and `frontend/`.
- `storage/` — runtime data (uploads, caches, vector DB, generated reports).
  Safe to inspect; do not hand-edit.
- `.env` and `API KEYS.txt` contain real API keys.

## 5. Data rules (the ones that must never be violated)

### 5.1 Field priority

```
website API  >  user manual edits  >  repo filler  >  field cache
             >  field memory       >  AI narrative / legacy regex
```

`repo_fill._PROTECTED` is `{website_api, api, manual}` — the repo filler
DELIBERATELY overrides the field cache. That is what unsticks a stale cached
value after an OCR fix.

`_API_AUTHORITATIVE` keys are re-asserted once at the END of
`precompute_report_assets`, because ~2,000 lines of regex and several cleanup
passes mutate `fields` after the API load and any of them can clobber. A blankish
API value (`""`, `n/a`, `Awaited`, `null`) does NOT lock a field.

Exact fields — dates, amounts, sum insured, item lines, policy clauses — must
NEVER be AI-generated. Every value carries provenance in
`prov[field] = {"source": ...}`.

### 5.2 Six persistence layers — check in this order when a value is wrong

```
chat.db:user_overrides > _api_fields.json > storage/field_cache/<ref>.json
> chat.db:field_memory > storage/doc_repo/<sid>.json > storage/ocr_cache/
```

Fixing OCR alone changes nothing until the layers above are invalidated
(`build_repo` does this automatically on a `src_hash` change).
`DELETE /api/workspace/{sid}` clears all six plus the vector index and the BM25
corpus.

### 5.3 Case isolation

Everything case-scoped routes through `sanitize_id(session_id)`, and
`ingestion.session_upload_dir(session_id)` is the ONE resolver from a case id to
its upload folder — it sanitizes AND resolves `UPLOAD_DIR` against the project
root. A hand-rolled `os.path.join(os.getenv("UPLOAD_DIR"), session_id)` is wrong
twice: the folder is named `sanitize_id(...)`, so a ref carrying `/` pointed at a
path that does not exist and the scan silently found nothing; and a relative
`UPLOAD_DIR` then depends on the process's working directory. Two stores are
deliberately NOT session-keyed and are the contamination risk: the **field cache**
(keyed by `ref_no`) and **field memory** (keyed by insured company name). Field
memory is governed by an **ALLOWLIST** (`field_memory.is_rememberable`): only
facts true of the COMPANY (name, address, contacts, registration identity, line of
business) are ever stored or served. A blacklist there fails open and leaked one
claim's case/project/policy specifics into the next claim for the same company.

### 5.4 Conflicts are flagged, never silently resolved

`fields["_amount_discrepancies"]`, `fields["_policy_discrepancies"]`,
`fields["_coverage_notes"]` and `ENDORSEMENT_SUPERSEDES` report BOTH values. An
endorsement supersedes the schedule but never destroys it. Validators flag, never
repair: co-insurance shares of 75% + 20% stay 75/20 with a note.

Surveyor-only notes (`_coverage_notes`, `_policy_discrepancies`,
`_clause_candidates`, `si_ai_rows`, `PAGES_NOT_READ`, `DOMAIN_CHECK`,
`EXTRACTION_INCOMPLETE`, `OBSERVATION_INCOMPLETE`) render in the Report Builder's
reconciliation panel and are **NEVER printed in the client's report**.

### 5.5 Relevance fails open

No `applies_to_loss` flag = relevant. Model unsure = the prompt says return true.
A filter that would empty the Sum Insured table is abandoned. All-irrelevant
excess falls back to the whole list. A heading follows its children.

### 5.6 Claim amount semantics

`estimatedLoss` and `claim_bill_amount` are DIFFERENT fields and neither
overwrites the other. Insured's Claim / estimated-loss fields use the
authoritative `estimatedLoss`; the Claim Bill stays separate. Formatting never
changes which field a figure came from.

### 5.7 Sum Insured classification

`repo_fill.is_si_amount` is the one qualifier, used at build time AND at render
time (so a saved report is filtered identically): a Sum Insured needs a monetary
figure of **at least 4 digits** and must not be a percentage, `covered upto`,
`in excess of`, a claim-amount formula, an excess/deductible, `Nil`, `N/A`,
`Not Covered`, a day/hour/week/month limit, `whichever`, `subject to`, a
minimum/maximum, or `AOA`/`AOY`.

- The model classifies into excess / clause / warranty / condition / exclusion /
  cover FIRST, and only decides what is a Sum Insured from what is left.
- A cover/clause/warranty LIMIT is not a Sum Insured. A **relevant** add-on whose
  limit reads as a genuine monetary figure joins the table as a `sub_limit` under
  an `ADD-ON COVERS` heading; the dedicated section then lists cover NAMES only,
  so nothing is stated twice. A limit that cannot be a Sum Insured (a time limit,
  a percentage) is reported, never dropped and never glued to the name.
- `level` 0 means a SECTION HEADING. `int(x or 1)` is WRONG here — 0 is falsy and
  silently promotes every heading to level 1, flattening the hierarchy. Use the
  `_si_level()` helpers.
- A figure-less SI line is a review candidate, not a printed row — unless the
  relevance pass explicitly tied it to this loss, in which case it prints as Nil
  ("this cover responds and carries no declared value" is a finding).
- `si_ai_rows` metadata (`sl_no, level, section, value_kind, source_file,
  applies_to_loss, relevance, selected`) must survive EVERY rebuild. The frontend
  payload copies the whole row dict and refreshes only `amount`.
- Position-keyed state (`_label_si_ai_row_N`, `_si_deleted_keys`) is dropped
  together whenever new rows are written, or a deletion hides a different row.

### 5.8 Affected items

One canonical structured representation (category, name, specification, model,
quantity, unit, source). Built from `item_quantities` verbatim when the documents
carry an item list — no model call for that cell at all. Fields are optional;
missing quantity is NEVER fabricated. Document grouping is preserved. Detailed
items are never collapsed into a generic category sentence when structured
evidence exists. The narrative half and the specification half are split
(`_split_desc_narrative`) so the same paragraph is never printed twice.

### 5.9 Evidence, never inference

Insured's business, project summary, affected items, incident, cause, nature and
extent, observations, security, survey facts and every narrative are
EVIDENCE-DRIVEN. Source hierarchy: authoritative API → document evidence →
explicit supported lookup → blank.

**Project type is classification only.** It must never manufacture a business, a
project fact, equipment, a capacity or narrative content. Security is never
inferred from industry or building type: no evidence means the "Not Reported" /
blank convention, never an invented guard or CCTV count.

`Reference books/Engineering Insurance IC 77.pdf` and
`backend/data/engineering_profiles.json` are REFERENCE ONLY. Authority order:
case documents > human-confirmed case data > ClaimBrain business rules > that
reference > general model knowledge. The reference supplies vocabulary and
flag-only verification questions; it can never populate a field, assert that a
cover exists, or override a policy wording or endorsement. `detect_profile()` can
never change a chosen `sub_type`.

## 6. Report rules

### 6.1 SCREEN == REPORT

Whatever the report data holds is what the PDF and DOCX print. No renderer may
replace a real extracted value with a count, an ellipsis or a summary. Content is
bounded by CLASSIFICATION and RELEVANCE, decided once in the pipeline — never by a
row cap or a character cap in a renderer. `_si_budget` / `_list_budget` are
deliberate no-ops.

### 6.2 One report object

`prefetch["fields"]` → `report["raw_fields"]` → both renderers.
`_generate_report_impl` runs **zero AI**. PDF/DOCX parity is structural, not
maintained by hand: both call the same shared builders (`_v2_regroup`,
`_obs_blocks`, `_normalize_si_rows`, `_compose_preamble_paras`,
`_compose_regarding_v2`, `_compose_page1_brief`, `_valid_photos`,
`_ear_claim_note`).

**`_v2_regroup` is where render-time value rules belong** — specifically the
`_fix_rows` pass at its end. A saved report brings its own sections with it, so a
rule applied only to rows that function builds itself silently skips every
re-render.

Sections must fall back to `raw` when the incoming sections do not carry them
(`sec_or_fields`). An asymmetry there is invisible data loss: a populated field
simply does not print.

### 6.3 Canonical report text — `backend/rag/report_text.py`

ONE implementation, every consumer. Deterministic, offline, idempotent, safe at
more than one choke point. Applied primarily at the DATA write choke point
(`report_prefetch._clean` → `canonical_report_text`) and as a render backstop for
cached values (`report.py::_gc`).

- **MONEY.** `fmt_money` is the ONE formatter: `Rs. <Indian-grouped>`, no `₹`, no
  `INR`, no stray `.00`. `money_in_text` normalises currency-MARKED figures
  inside prose; an unmarked number is never given a currency (it may be a count,
  a capacity or a quantity). Presentation only — no calculation, stored figure or
  comparison changes.
- **LISTS.** One canonical text form, one item per line: `•` level 1, `◦`
  level 2, the source's OWN marker for an ordered item (`1.`, `a)`, `iv.`), no
  marker for a heading or prose. `parse_list` is the single place that decides
  bullet-vs-ordered. Rules: a source ordered marker WINS and any bullet glyph in
  front of it is extraction noise (this is what produced `• 1. First point`);
  meaningful numbering is preserved, never replaced by bullets; items flattened
  onto one line are split back apart so numbered items can never print side by
  side; exactly one marker per item, never both. The renderers ask ONE predicate
  (`_is_marker_line` / `_list_marker`) what a line is — they never re-decide.
  Arrows are not bullets: the marker is written canonically at the SOURCE, so the
  Report Builder and the report agree.
- **ENGLISH.** The report language never follows the document language. Documents
  may be Hindi, Bengali, Assamese, Marathi, Gujarati, Tamil, Telugu, mixed, or
  OCR transliteration. Translation belongs UPSTREAM, in the extraction and
  narrative prompts (which instruct English output and forbid guessing). This
  layer is the deterministic backstop: a wholly source-script parenthetical gloss
  is dropped (the English beside it carries the fact); a sentence that is mostly
  source script and carries no identifier is OMITTED rather than guessed at; a
  segment carrying an IDENTIFIER (policy/claim/case/model/serial/registration/GST
  number, e-mail, official company name) is kept verbatim; malformed and
  undisplayable characters are removed. Nothing is translated here and nothing is
  invented.

### 6.4 Report-type ownership

COMMON sections are generated ONCE for the case and reused by both report types:
header, regarding, preamble, About the Insured, insured details, policy
particulars, appointment, loss details, project details, security, survey
particulars, plus the common narrative (`preamble`, `about_the_insured`,
`item_description`, `page1_survey_brief`, `project_description`,
`affected_items_specification`).

The OCCURRENCE family belongs to ONE report type and is NEVER shared
(`field_cache.REPORT_SPECIFIC_FIELDS`, filtered on READ as well as write):

| | shows | never shows |
|---|---|---|
| **ILA** | ONE `ila_occurrence` — "Occurrence of Loss & Observation" | the four FSR sections |
| **FSR** | Incident in Brief · Cause of Loss · Nature and Extent of Damages · Observation and Findings | `ila_occurrence` |

This holds in the Report Builder and in both renderers. The other report type's
narrative stays STORED — hidden, never destroyed. Neither type ever reads the
other's occurrence content.

ILA occurrence: at most `repo_narrative._ILA_MAX_BULLETS` (7) bullets, aiming at
6-7 where the evidence supports them, each a self-contained point. The cap is
the SECTION's, applied again at render after the loss narrative and the
deterministic intimation-delay point are appended. It NEVER pads: three supported
points stay three. It is generated ON DEMAND, so a case-level prefetch never pays
for a report nobody asked for.

Report-type switching NEVER regenerates a reusable asset. Regeneration happens
only on explicit `force_regenerate`, or when evidence changes and invalidation
requires it. A new upload marks prefetch stale and does NOT rewrite a saved
report.

### 6.5 Fixed report wording

- **Regarding** — a short identification block, not a narrative, built entirely
  from extracted fields with no model call: the loss (item, authoritative claim
  amount, cause, date of loss), then exactly one closing sentence: *"The risk was
  covered under {Policy Type} and Policy Number {Policy Number}."* That phrase is
  the ONLY bold in the whole report. Deliberately excluded after the date of
  loss: location, address, insurer, project type, coordinates.
  `header_overrides["regarding"]` is printed VERBATIM by both renderers (a line
  the user deleted must not come back), so whatever seeds the Report Builder's
  Regarding box IS the report. It is seeded from `_regarding_full` — the same
  `_compose_regarding_v2` output the renderers use, `<b>` spans included, added
  to the fields by `_with_regarding_full` on `/report/fields` and
  `/report/prefetch/{sid}`. Seeding it from `_regarding_line` (the AI lead
  sentence alone) silently dropped the closing sentence from every report the
  builder produced.
- **Preamble** — P1 is the deterministic certification opening *"This is to
  certify that, as per instruction received from {Insurer} ..."*; P2 is the AI
  context paragraph, closed by the report-type-correct submission line added at
  RENDER (so a cached narrative prints correctly in either type). No capacities,
  no project configuration, no coordinates, no monetary figures.
- **Intimation delay** — deterministic, never asked of the model. API `dateLoss` →
  Date of Loss, `intimationDate` → Date of Intimation; calendar difference; `> 14`
  days produces exactly ONE delay point, counted WITHIN the ILA bullet ceiling.
  ILA only.
- **Insurer** is named without `M/s.` and its value is address-only (contact
  labels, phone, fax, e-mail, URL, toll-free stripped; a PIN or building number
  survives). The Insured keeps `M/s.`.
- Every date prints `dd-mm-yyyy`.
- The page-1 cover photograph is FSR-only, decided from the report type and never
  inferred from document content.

### 6.6 Layout rules

Typography is defined once at the top of `report.py` and consumed by BOTH
renderers: `REPORT_FONT`, `REPORT_FONT_PT` (11), `REPORT_LINE_SPACING` (1.5),
`REPORT_PARA_SPACE_PT` (6), `REPORT_MARGIN_CM`, banner heights, `SI_FONT_PT`
(= `REPORT_FONT_PT`). Per-field spacing hacks are forbidden. A smaller type size
is not a layout tool: a long table wraps and flows.

**Hanging indent** — the marker sits OUTSIDE the text body so the first character
and every wrapped line align. PDF: the marker is reportlab `bulletText` (a bullet
or the source's own ordered marker) with `firstLineIndent=0`. DOCX: `left_indent`
plus a NEGATIVE `first_line_indent` of equal magnitude plus a tab stop at the
same width; an ordered marker gets a wider gutter. This applies to bullets, sub
bullets AND ordered items.

**Justification** — long body text is justified; a short single-line value is
never stretched. A list item's marker stays outside the justified body.

**Word ignores column widths while autofit is on.** Any DOCX table with fixed
columns must set `table.autofit = False` AND a width on every cell.

Photographs: one fixed 2×2 grid in both renderers, each photo contain-fitted;
the band is suppressed when no photo path exists on disk.

`Cases/ILA FORMAT FOR SOFTWARE.docx` is the layout reference. Output lands in
`storage/generated_reports/`.

## 7. Extraction rules

- **Nothing is truncated.** A long document is read in overlapping PAGE WINDOWS
  and merged (`doc_repo._doc_windows` + `_merge_flat` / `_merge_policy_structure`,
  de-duplicated on `_ps_row_key`). A page-less format (DOCX/TXT/image) is split
  at paragraph boundaries, losslessly — the concatenation of the parts IS the
  source. `REPO_BUNDLE_DOC_MAX_CHARS` is a WINDOW size, not a truncation point.
  Every extraction call reproduces the text it must read.
- **Two contexts.** Per-document EXTRACTION gets a compact cross-reference digest
  (`_build_xref_digest`: name, type, page count, opening slice, identity lines)
  plus the field menu, both in the cached prefix. The NARRATIVE keeps the full
  document bundle, because it genuinely writes from all documents at once. A
  prompt may point at bundle text ONLY where the cached prefix IS the bundle.
- **Scanner text layers are not digital text.** Adobe Scan and friends embed
  their own OCR of handwriting as an invisible layer. A page whose largest image
  covers ≥ `OCR_SCAN_IMG_COVERAGE` of its area is a SCAN: it never takes the
  plumber fast path and is forced into the cloud OCR prepass. Both the report
  pipeline and the chat pipeline make this decision the same way.
- **The OCR cache is keyed by CONTENT**, not by path, so re-uploading a corrected
  document under the same name cannot serve the old text.
- **A page index is a promise.** Cloud OCR reads a long PDF as several ≤10-page
  jobs whose results are CONCATENATED, so position *i* of the joined list is
  taken to be source page *i*. A job that returns fewer texts than the pages it
  was given shifts every page after it, for the rest of the document, silently —
  wrong page citations, wrong page attribution in extraction windows, one page's
  OCR filed under another. `sarvam_ocr._align_to_pages` forces one slot per
  source page per chunk: a short answer is padded with a blank page (visible), a
  long one folds its surplus into the last slot (nothing dropped).
- **pdfplumber is opened once per document**, not once per page
  (`_plumber_all_pages`), and `_auto_rotate` runs only on the pages that are
  actually OCR'd — it costs five Tesseract invocations, and a digital page
  returns on the pdfplumber text without ever touching the image.
- **Table markup.** Cloud OCR returns markdown/HTML; a label and its value sit in
  separate cells. Every label regex must see `_flatten_markup(...)` output or it
  silently matches nothing.
- **Chunking is rule-based and verbatim.** Never ask a model to return chunk
  text: it "repairs" values by inventing them. Every `chunk_text` is a substring
  of the page.
- **Re-uploading a file deletes its prior vectors first** (the chunk texts differ,
  so deterministic ids change and an upsert cannot overwrite), and the BM25
  corpus is invalidated with them.
- **Migrating regex → structured AI** follows the policy path: structured
  extraction in `doc_repo`, mapping + validators in `repo_fill`, regex demoted to
  a fallback behind `_is_blankish`.

## 8. The completion contract (never weaken)

> A logical unit becomes business data only when **PROVIDER completion** AND
> **PARSER completion** both hold. Valid JSON with `finish_reason=length` is an
> unfinished answer. Salvaged or repaired output is diagnostic, not final.
> On failure: DECOMPOSE the affected unit — never re-send the same request with a
> bigger budget, never re-run the pipeline around it — and if it still cannot be
> completed, SAY SO.

`router.last_call_truncated()` (thread-local, set on every provider path) plus
`CompletionOutcome` / `call_with_completion(...)` carry it. **`call_with_completion`
is the ONLY way a consumer should invoke the router**; there is one such system,
do not add a second. The `-> str` contract of `complete()` / `cached_complete()`
is unchanged, so no call site was forced to change shape.

Consequences that must stay true: an incomplete document extraction is decomposed,
not stored as that document's field set; a truncated policy structure is not
merged as a whole one; truncated relevance verdicts apply NOTHING; an incomplete
narrative is not printed; incomplete cleaned OCR never replaces the source;
incomplete table formatting keeps the raw table; a field the model never reached
is MISSING, not empty; an unrecoverable unit is reported to the surveyor.

Retry bound for one logical unit: HTTP retries up to `OPENAI_MAX_RETRIES` (the
truncation retry CONSUMES one of them rather than adding a fourth), then
decomposition (not a retry), then at most ONE larger-budget retry and only on the
first window of a document. Nothing multiplies across a case.

## 9. Cost and concurrency

- `LLM_MODE=cloud` + `CLOUD_LLM_PROVIDER=openai`. FAST tier for per-page OCR
  cleanup and chunking; DEEP tier for extraction, policy structure and narrative.
  No model name is hardcoded anywhere. `_REASONING_HEADROOM` sizes completion
  headroom from the effort tier — a reasoning model spends budget on hidden
  reasoning before emitting a visible token, and a flat headroom made every deep
  call come back empty and pay for a doubled retry.
- ONE provider-level governor in `_cloud_complete` bounds concurrency across
  EVERY path (`LLM_MAX_CONCURRENT_CALLS`, falling back to
  `REPO_MAX_CONCURRENT_CALLS`). It is re-entrant per thread, so a caller that
  already holds it cannot deadlock on itself.
- Prompt-prefix caching is the main cost lever: the first call primes serially,
  the rest fan out. **Do not remove the serial primes** — without them every
  concurrent first call is a cache miss and costs more.
- `case_orchestrator.build_plan` decides single-pass vs windowed from THIS case's
  real character counts, under one hard rule cost can never overrule:
  **single-pass is illegal when any document needs more than one window.**
  Coverage beats cost.
- Report generation is instant and free. `precompute_report_assets` holds a
  per-session non-blocking lock (a second caller gets the in-flight prefetch);
  `POST /report/prefetch/{sid}/refresh` needs `force=true` to re-run a ready
  prefetch.
- Embeddings are cached by content hash (`storage/embed_cache.db`, keyed on model
  ⊕ dimensions ⊕ text), so unchanged content is never re-embedded. Changing
  `OPENAI_EMBEDDING_MODEL` requires re-ingesting every session (Qdrant
  collections are dimension-bound). Embedding calls retry on a retryable HTTP
  status (same `OPENAI_MAX_RETRIES` budget as the router — one 429 must not kill
  a whole ingestion) and their usage goes to `_record_spend` + `record_llm_call`
  under task `embed`, so `CLAUDE_BUDGET_USD` bounds them and `/api/llm/stats`
  reports them. An input longer than the per-input token limit is SPLIT and the
  pieces averaged into one vector — never truncated.
- One chat question costs ONE embedding request: the question, every subsection
  anchor and the related terms are embedded together by
  `query_engine._qdrant_search_many`. The Qdrant client's health probe runs at
  most once per `QDRANT_HEALTH_TTL_SEC`, not once per `get_qdrant_client()`.
- Budget guard: `CLAUDE_BUDGET_USD` against `storage/credit_spend.json`. Reset =
  top up, raise the limit, delete that file. A blocked call returns `""`, which
  downstream `except: pass` turns into a complete-looking report with blank
  narrative — `record_llm_failure` + `/api/health.degraded` is the only signal.
- Observability: `GET /api/llm/stats` (token counts are what the provider
  reported; `cost_basis` says when a RATE is an estimate) and
  `GET/DELETE /api/llm/ledger/{session_id}` (per-case, append-only).

## 10. Chat

Chat must never trigger extraction, report generation, policy re-extraction or
re-OCR — `query_engine` imports none of `precompute_report_assets`, `build_repo`,
`extract_pdf_text`, `ingest_files`. Retrieval and the repo fast path are scoped by
`sanitize_id(session_id)`.

The repo fast path is a SHORTCUT only when the question's own terms hit the facts;
otherwise the vector index answers and gets the same facts prepended. Citations
name the chunks that ACTUALLY built the context, with file and page.

External knowledge is isolated: it runs only when retrieval produced neither an
answer nor a single source, is never handed the case documents or the session id,
never edits or overrides a document answer, is prefixed "Not from this case's
documents", and its sources carry `origin: "external"` so the UI cannot show them
as document evidence. `CHAT_EXTERNAL_LOOKUP=false` disables it.

`client.delete_collection()` does NOT delete the vectors — the collection
disappears from the listing but `storage/vector_db/collection/<sid>/storage.sqlite`
survives and the next ingest writes on top. `qdrant_manager.delete_session_index`
drops the collection, resets the client so Windows releases the handle, then
removes the folder.

## 11. Frontend

VIEW + INTERACTION + STATE only. A guard parses every `frontend/**/*.py` with
`ast` and fails if any identifier names a backend extraction or report-data
function — **the frontend holds no second extraction or report-data path.**

- `services/api.py` is the only place the UI talks to the backend.
  `@st.cache_data` covers installation-level reads only (health, credits,
  workspaces, the case directory). **Nothing case-scoped is ever cached** — a
  stale value there is a wrong report.
- Polling uses `st.fragment(run_every=...)`; no blocking `time.sleep` loop. A
  watcher fires on the pending→done transition only.
- `state/session.clear_case_state()` drops every case-scoped widget key on a
  workspace switch, or a value typed in case A is shown and saved in case B.
- `views/report/payload.py` is the ONE place editor state becomes a request.
- **Never delete the session_state entry of a widget that is on screen.** Bump the
  section's render generation instead (`ctx.bump_gen`) — that re-keys every widget
  and is what stops a removed row's value bleeding into the row that moves up.
- **An empty list renders empty.** A list the user emptied is a real state, not a
  cue to print a template; offer the way back instead.
- Report Builder shows Selected vs Available candidates per category with the
  reason each was held back, and a Sum Insured summary stating rows extracted /
  printed / held back and why. Candidate names are shown in full.
- Processing states use the user's words (Reading pages, Organising the documents,
  Preparing analysis, Ready). OCR, chunks, embeddings and Qdrant never appear in
  the interface.

Known backend limits the UI must ship without, not invent around: one message
stream per case (no conversation table, so no named threads or renaming);
`POST /history` returns no `sources`, so a reloaded answer shows no citations;
`GET /workspace/{sid}/files` reports no page count or OCR method.

## 12. Environment knobs

`LLM_MODE`, `CLOUD_LLM_PROVIDER`, `OPENAI_FAST_MODEL` / `OPENAI_DEEP_MODEL` and
their `*_EFFORT`, `OPENAI_MAX_RETRIES`, `OPENAI_TIMEOUT`, `USE_REPO_PIPELINE`,
`LIGHT_INGEST`, `AUTO_SUMMARY_ENABLED`, `REPORT_PREFETCH_ENABLED` /
`REPORT_PREFETCH_LAZY`, `OCR_ENGINE` / `OCR_CLOUD_PROVIDER` /
`SARVAM_OCR_OUTPUT_FORMAT` / `OCR_SCAN_IMG_COVERAGE` / `OCR_MAX_PDF_PAGES`
(0 = unlimited; a cap that bites is logged and reported to the surveyor),
`QDRANT_MODE`, `QDRANT_HEALTH_TTL_SEC`, `OCR_PARTIAL_SAVE_SEC`,
`OPENAI_EMBED_TIMEOUT`, `AKG_CASES_TTL_SEC`,
`CLAUDE_BUDGET_USD` / `CLAUDE_BUDGET_WARN_USD`,
`REPO_BUNDLE_DOC_MAX_CHARS`, `REPO_XREF_DOC_CHARS`, `REPO_XREF_MAX_CHARS`,
`REPO_WINDOW_OVERLAP_PAGES`, `REPO_MAX_CONCURRENT_CALLS`,
`LLM_MAX_CONCURRENT_CALLS`, `LLM_CONTEXT_TOKENS`, `LLM_CONTEXT_RESERVE_TOKENS`,
`TOKEN_CHARS_PER_TOKEN`, `EMBED_CACHE_ENABLED`, `LLM_LEDGER_ENABLED`,
`CHAT_EXTERNAL_LOOKUP`.

## 13. Verify cheaply (zero provider cost)

Re-render a real saved report — `storage/generated_reports/report_<CASE>_<ts>.json`
is exactly the shape both renderers take:

```
PYTHONPATH=D:/New_2.0 venv/Scripts/python.exe -c "import io,json;from backend.api.report import _render_pdf;_render_pdf(json.load(io.open('storage/generated_reports/report_<CASE>_<ts>.json',encoding='utf-8')),'X')"
```

Rasterise the PDF with `fitz` and read the PNGs. Set
`sys.stdout.reconfigure(encoding='utf-8')` — the console is cp1252 and any
non-Latin print crashes. **`_render_pdf` writes to the case's canonical filename
and OVERWRITES the existing output**: fine when re-rendering the same case with
fixes, never with fabricated data. Point `REPORTS_DIR` at a temp folder for
synthetic renders AND stub `env_loader.load_project_env`, because `.env` reclaims
`REPORTS_DIR` with `override=True` on any later load.

DOCX properties (not just its text) are checked with `python-docx`; a visual check
can convert with Word COM (`win32com.client`, `SaveAs FileFormat=17`) and
rasterise with `fitz`. A stale `WINWORD` process holding the COM object shows up
as `AttributeError: Open.SaveAs`.

---

# CURRENT IMPLEMENTATION STATE

*Replace this whole section when the next implementation completes. Do not append.*

**Pass:** E-pass — whole-codebase forensic read (every backend module and the
frontend, the five call graphs traced end to end) aimed at CORRECTNESS first and
then at cost and time. No redesign, no rewrite, no behaviour loosened. Eighteen
defects found and fixed; one new runnable suite proves each by EXERCISING it.

**NO PROVIDER OR WEB TESTING WAS PERFORMED.** No OpenAI, Anthropic, Sarvam,
external OCR, embedding, web-search or business-lookup request was issued; no
document was re-processed; no token was spent. `storage/credit_spend.json` is
unchanged, and `.env`, `API KEYS.txt`, `backend/data/**`, `chat.db` and the real
case data in `storage/**` were not modified.

### Defects fixed (root cause)

**Correctness / silent loss**

1. **Cloud OCR could file a page's text under a different page.** A long PDF is
   read as several <=10-page Sarvam jobs and the results CONCATENATED, so
   position *i* is taken to be source page *i*. A job returning fewer texts than
   its chunk shifted every following page — for the rest of the document,
   silently. `_align_to_pages` now forces one slot per source page per chunk.
2. **A case ref carrying `/` made three readers scan a folder that does not
   exist.** `_page_direct_lookup`, `_full_text_keyword_search` and the table
   extractor built `join(getenv("UPLOAD_DIR"), session_id)` — unsanitized (the
   folder is `sanitize_id(...)`) and unresolved (relative to the CWD). "What is
   on page 5" answered "Page 5 was not found"; it was also a traversal path.
   One resolver now: `ingestion.session_upload_dir`, used by every reader.
3. **The doc repo was written non-atomically.** A crash mid-write left invalid
   JSON, `load_repo` swallowed the parse error and returned None — which reads
   exactly like "never extracted", so the next run re-extracted the whole case.
   Real provider spend caused by a partial write. Now temp file + `os.replace`.
4. **The report snapshot filename was built from the raw request body.**
   `report_{session_id}_{ts}.json` — sanitized now.
5. **Every report made through the Report Builder lost the only bold sentence in
   it.** The builder seeded its Regarding box from `_regarding_line` (the AI
   LEAD SENTENCE alone) and posts that box back as `header_overrides`, which
   both renderers print VERBATIM — so `_compose_regarding_v2` never ran and
   *"The risk was covered under {Policy Type} and Policy Number {No}"* (6.5)
   was silently dropped. The box is now seeded from `_regarding_full`, the same
   composer's output, supplied by the backend.

**Cost — paid and discarded**

6. **The narrative's truncation retry re-sent the SAME token budget** while the
   log claimed "retrying with a larger budget", so a long section truncated
   identically twice: billed twice, nothing written. One larger-budget retry.
7. **One chat question cost up to five separate embedding requests** (question +
   each subsection anchor + related terms), each with its own client probe and
   `get_collections()`. `_qdrant_search_many` embeds the whole fan-out in ONE
   request; the keyword scan's probes are batched the same way.
8. **`get_qdrant_client()` probed the DB on every call** — two round trips per
   retrieval. Throttled to `QDRANT_HEALTH_TTL_SEC`.
9. **`build_plan` rebuilt the xref digest, the 600k-char bundle and the field
   menu that `build_repo` had just built** (it only needs their lengths).
   They are handed in; the menu block is built once per process.
10. **`/api/case/lookup` fetched the whole case directory twice**, uncached.
    `AKG_CASES_TTL_SEC`.
11. **The prompt-cache prime was defeated by a multi-window first document** —
    its windows fanned out concurrently, so every one was a first call at full
    input price. Window 0 now runs alone, and the prime fires even when the case
    has a single (long) document.

**Time**

12. **`_auto_rotate` ran before the pdfplumber fast path** — one OSD plus four
    brute-force quality checks, i.e. five Tesseract invocations, on every
    DIGITAL page whose image is then never used. Moved after the early return:
    identical output, strictly less work.
13. **`_plumber_page` opened the whole PDF once per page.** A 300-page document
    meant 300 full pdfplumber opens. One open per document now.
14. **`_save_partial` rewrote the whole growing cache JSON after every 6-page
    batch** — quadratic disk I/O on a long PDF. Time-throttled
    (`OCR_PARTIAL_SAVE_SEC`); the complete result is still written at the end.

**Reliability**

15. **Embeddings had no retry.** One `urlopen`, no backoff — a single 429 or 500
    killed the entire ingestion while every LLM call retried.
16. **Embeddings were invisible to the budget and to telemetry.**
    `CLAUDE_BUDGET_USD` did not bound the one call that scales with document
    size, and `/api/llm/stats` under-reported the run. Now recorded under task
    `embed`; a failure registers via `record_llm_failure`.
17. **Two mechanisms fought over an oversized embedding input**: a token
    TRUNCATION ran first, then a char-based splitter that existed to avoid
    exactly that loss. One mechanism now — token-aware split, pieces averaged,
    nothing dropped.
18. **Two concurrent uploads for one case corrupted the progress record.** The
    second replaced it and whichever finished first marked the phase "done" and
    dropped the active flag — the UI unlocked while the case was still being
    read. `_active` is a refcount; neither dict leaks any more.

### Verified (offline only)

- `compileall backend frontend tools` exit 0.
- **New:** `tools/test_efficiency_fixes.py` — 49 checks, 0 failed. Each fix is
  EXERCISED, not asserted from source text: a stubbed short OCR job proves page
  11 stays on page 11; a stubbed cache proves the page lookup finds its page; a
  raising writer proves the old repo survives; a stubbed router captures both
  narrative budgets; a stubbed embedder counts the chat fan-out at one request;
  a counted `pdfplumber.open` proves 8 pages cost 1 open; a stubbed 429 proves
  the retry; two threads prove the upload refcount.
- **Existing, all green:** plan guards · report spec 116 · report text 123 ·
  canonical e2e 269 · reuse 19 · content 57 + 132 · builder rows 77 ·
  builder selection 118 · final validation 88 · claim/business 47 ·
  frontend render 10 · frontend chat index 29 · chat query 64 ·
  field matrix 980 · document agnostic 354 · XLSX 195 · chat regression 105 ·
  audit fixes 15. `test_frontend_contract.py` SKIPS: it needs a recorded
  baseline for two case ids that are not on this disk (pre-existing).
- A real saved report (`AKG_DL_26-27_03843`) re-rendered to a TEMP folder as
  both PDF (11 pages) and DOCX. That render is what exposed defect 5.

### NOT VERIFIED - and why

- **The real run.** Unchanged from the previous pass and still the
  highest-value next action. Nothing here proves real extraction, real
  multilingual OCR, real provider truncation or real recovery. The cost fixes
  above change the BASELINE, so reset `POST /api/llm/stats/reset` and
  `DELETE /api/llm/ledger/{sid}` before measuring.
- **Browser automation is unavailable** on this machine (no playwright, no
  selenium, no browser tool, the app was not running). The UI is asserted at
  the contract level only.
- The structured AI extraction call itself is still stubbed everywhere.
- Reports ALREADY saved carry the partial Regarding override in their
  `header_overrides`; an override is printed verbatim by design, so those
  reports keep it until the surveyor reopens the header box. Fix 5 applies from
  the next Report Builder load onward.

### Open work

Ranked. Nothing below is a correctness defect.

1. **The real run.**
2. `/api/case/lookup` still fetches the whole directory when the TTL expires;
   a server-side search endpoint would beat a cached full list.
3. `_generate_report_impl` writes a new timestamped snapshot JSON on every call,
   including separately from `/report/pdf` and `/report/docx`.
   `storage/generated_reports/` grows without bound and nothing prunes it. The
   same is true of `storage/report_count/<sid>/extract_NNN_*.txt`.
4. **Proven dead:** `backend/rag/pretrain_intelligence.py` (740 lines, zero
   importers) and `backend/rag/insurer_overrides.py` + `.json` (zero importers).
   The NYAAI path in `ingestion.py` is unreachable behind `USE_NYAAI=false` and
   its "decline" branch contains a `while True:` poll with no timeout.
   `backend/data/clause_catalogue.json.bak` is a backup in source control.
   Nothing was deleted in this pass.
5. Three different session-id sanitizers exist: `ingestion.sanitize_id`,
   `field_cache._safe_ref` and `photos._session_dir`. They map the same case ref
   to three different directory names. Not currently a leak (each store is
   internally consistent), but two distinct refs can collide in the photos one.
6. `DELETE /api/workspace/{sid}` does not clear `chat.db:field_memory`,
   although section 5.2 lists it as one of the six layers. Field memory is
   allowlisted to company-stable facts, so this may be intended — decide, then
   make the code and the doc agree. It also leaves `storage/ocr_cache` (keyed by
   content, so harmless) and the case's llm ledger.
7. CORS is `allow_origins=["*"]` with `allow_credentials=True` (a combination
   browsers reject) and there is NO authentication on any route: the API must
   not be exposed beyond localhost as it stands. Deliberately NOT changed here —
   tightening it without knowing the deployment would break the frontend.
8. `_external_knowledge` sends the surveyor's raw question to DuckDuckGo. The
   case documents and the session id are not sent, but a question can contain
   case specifics. `CHAT_EXTERNAL_LOOKUP=false` disables it.
9. `repo_fill._normalize_lengths_to_km` rewrites "5970 metres" as "5.97 km",
   which contradicts the extraction rule that says the figure stays verbatim.
   It is deliberate and mirrored in report_prefetch — decide which rule wins,
   then make the two agree.
10. `_has_survey_document` and `_get_survey_pages` each re-read and re-parse the
    whole OCR cache from disk, twice per prefetch, duplicating what
    `_PAGES_MEMO` already holds.
11. Local-mode Qdrant remains single-process: run the qdrant-touching suites
    SEQUENTIALLY. The destructive consequence of ignoring that is gone; the
    constraint is not.
12. Still open from earlier passes: `field_cache.COMMON_FIELDS` legacy aliases
    nothing writes; `_get_or_build_index` and `VectorIndexRetriever` are
    local-mode only; `clause_catalogue.json` holds 103 of ~352 clauses;
    JIR / survey / loss extraction is still ~2,000 lines of regex;
    `_batch_extract_llm`'s per-field fan-out; FSR Description vs Specification;
    `utils/chat_actions` uses `st.components.v1.html`; the two rotted legacy
    drivers (`test_affected_items_delete.py`, `test_si_workflow_end_to_end.py`).
