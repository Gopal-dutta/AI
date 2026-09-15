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
| `test_integrity_gate.py` | the pre-real-world gate: the completion contract end to end (complete / truncated / empty / thread-local), a truncated policy structure refused as data, BOUNDED recovery, a completed unit surviving a failed sibling, the narrative's one retry, an incomplete document extraction marked rather than stored, the schedule gate never starving a case, and the lock tables never dropping a lock in use |
| `test_quality_gate.py` | the Q-pass: fail-closed automatic inclusion on every policy list (true / false / unjudged / truncated / malformed relevance answers), Sum Insured relevance, the ONE FINAL ILA occurrence asset at both edges of the 14-day rule, the ONE ILA occurrence asset shared by Builder/PDF/DOCX, affected-item name -> report, the loss item list vs the installed inventory, stale derived state, Builder = PDF = DOCX, case isolation |
| `test_policy_report_data.py` | the P-pass: the report-facing policy dataset — the 6-item cap (ceiling, never a target, configurable), claim-aware section gating, dedupe before the cap, fail-closed relevance intact, a valid applicable Sum Insured never lost to a per-row verdict, SI typing (0 / blank / Not Applicable / Market Value / percentage / provision wording), Builder = PDF = DOCX, idempotent prefetch, diagnostics never printed |
| `test_cost_pass.py` | the C-pass: relevance is judged ONCE (the deep extraction pass carries no rule 13, no claim brief and no verdict field; the one stage runs outside the narrative try and cannot skip an unjudged policy), the relevance call sends no document bundle and no figures and runs on the classify tier, no list is pre-filtered out of the judgement, ZERO verdicts still keeps the Sum Insured and still withholds every provision, the stage is idempotent over an unchanged loss context, the classify tier is a real third tier, the gpt-5.6 tiers are priced apart, a pool worker's call is still attributed to its case (and never to the wrong one), cached input is never billed as uncached and reasoning is never billed twice |
| `test_optimization_pass.py` | the O-pass: no call for a field nothing reads, the schedule gate (and that it never skips a case's only policy), the capped narrative bundle vs uncapped extraction, measurements pinned from full text, non-PDF survey detection, bounded lock tables |

`tools/llm_cost_report.py` is not a test either — it reads the REAL per-case
ledger (`storage/llm_ledger/*.jsonl`, written by real runs, no provider call of
its own) and prints, per pipeline STAGE and with `--calls` per CALL: model,
effort, UNCACHED input, CACHED input, output, of-which-reasoning, the cost the
ledger recorded, the same tokens RE-PRICED at today's configured rate, cache
hit/miss, operation, case and the reason (document + window). Cached input is
billed at 10% and reasoning is never added to output twice — it is a subset of
it. It is how a cost claim is supported after a real run:
`venv\Scripts\python.exe tools\llm_cost_report.py <CASE> [--calls]`.

`tools/bench_pipeline.py` is not a test — it runs the REAL prefetch over a REAL
case with a COUNTING STUB provider and prints calls, prompt bytes, cached-prefix
bytes and the FIELD KEY SET. It is how a cost change is measured instead of
guessed, and how "no field disappeared" is proved:
`BENCH_FIELDS=after.txt venv\Scripts\python.exe tools\bench_pipeline.py <CASE>`,
then diff the key file against the same run before the change.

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

### 5.5 Evidence fails open, AUTOMATIC INCLUSION fails closed

Two different questions, and they used to share one answer.

**Evidence** keeps everything. No row is ever deleted because of a relevance
verdict: it stays in the policy structure, in `si_ai_rows` with its flag, and
in the `_clause_candidates` / Sum Insured dropdowns, one click from the report.

**Automatic inclusion** in the client's report requires an EXPLICIT true
verdict, on every PROVISION list — excess, add-on covers, clauses, warranties,
conditions, exclusions (Sum Insured is not a provision list; see §5.7):

```
verdict TRUE   -> printed automatically
verdict FALSE  -> not printed (candidate)
NO VERDICT     -> not printed (candidate)
```

A missing verdict is absent information, not a judgement that the row applies.
Fail-open printed the policy's whole provision inventory whenever the relevance
pass had not run, had been truncated, or had not been asked. There is no
"if the filter empties the table, abandon it" fallback and no "all-irrelevant
excess falls back to the whole list" fallback: an empty section with every row
one click away is a visible state, a section full of unjudged provisions is a
silent claim that they all govern this loss. The counts held back — including
how many carried no verdict at all — are reported in `_policy_discrepancies`.

**Relevance is judged ONCE.** The structured policy pass extracts and does not
judge (doc_repo rule 13 says so in as many words); `refresh_policy_relevance`
in `report_prefetch`, once the narrative exists and the case is understood, is
the ONE authoritative verdict. A freshly extracted policy is stamped
`ps_ctx == ""` — never judged — so that stage can never skip it, and the stage
runs OUTSIDE the narrative try/except, because a narrative failure that skipped
it would leave a case with no verdicts at all. The conservative exclusion rule
(13a) lives in the relevance prompt, which is where the judging happens. Two
independent judgements is what the report must never depend on: extraction used
to decide every verdict against a pre-narrative loss context and the re-judge
then overwrote all of it — a deep-model verdict per row, always discarded.

`repo_fill._relevant(row, list_key)` is the one predicate; `_judged(row)` is
how "false" is told apart from "never judged". A row the surveyor SELECTED
prints unconditionally. A heading still follows its children. The one
exception is `_prerelevance`, set in exactly one place
(`report._normalize_si_rows`) for v1/legacy Sum Insured shapes the relevance
pass never saw — there is no candidate list to restore those from, so they are
not withheld.

Exclusions keep their EXTRA conservatism in the prompts (doc_repo rule 13a): an
exclusion may be answered true only where the reported cause, the affected
property or a survey finding creates a genuine connection.

**The selection pipeline, in one place** (`repo_fill._apply_policy_structure`,
which is also the one writer of every report-facing policy field):

```
FULL EXTRACTION (never pruned)
  -> dedupe repeated boilerplate WITHIN each list (_dedupe_items)
  -> claim-aware SECTION GATING            (applicable_sections)
  -> fail-closed item relevance            (_relevant / _judged)
  -> materiality ranking                   (_materiality)
  -> cap                                   (policy_item_cap, default 6)
  -> ONE authoritative field set -> Builder -> PDF / DOCX
```

**Section gating** asks which sections of a package policy this claim engages,
and it is decided from EVIDENCE, never from keywords: a section is applicable
when the claim-aware relevance pass tied at least one of its COVERAGE rows
(sum insured / add-on / excess — the cover that would respond) to this loss. A
stray true verdict on one boilerplate condition cannot pull an unengaged
section in. Gating with nothing to act on — a single-section policy, or a
policy no verdict ever reached — does nothing rather than emptying a case.

**The cap** (`POLICY_REPORT_ITEM_CAP`, default 6) applies AFTER relevance and
ranking, to conditions, warranties, exclusions, clauses, excess provisions and
add-on cover names. It is a CEILING, never a target: two eligible provisions
print two, none print none, and an unused slot is never filled. Sum Insured is
NOT capped. What the cap held back is a candidate with that reason, and
`POLICY_ITEMS_CAPPED` says how many.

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

**A declared schedule value is mandatory structured policy data, not an
optional provision.** It is what the claim is measured against, so a Sum
Insured row is preserved on its TYPE and its SECTION — never on a per-row LLM
verdict. A genuine monetary row in an APPLICABLE section prints even when the
relevance pass answered false or answered nothing (the pass's own reason is
kept beside it); a monetary row in a section this claim does not engage is
withheld and offered as a candidate. Everything else is unchanged: a
figure-less row still needs an explicit true verdict, the type checks below
still decide what is a Sum Insured at all, and the provision lists stay
fail-closed. Sum Insured is never capped, and its Section → subsection → main
SI → sub-limit hierarchy is preserved.

The SI table is TYPED. Each of these is a different thing and is handled as
what it is, at the build choke point and again at render:
`10,00,000` a value · `0` / `0.00` a DECLARED ZERO (a real stated value, not a
blank) · `""` blank · `Nil` / `N/A` / `Not Applicable` / `Not Covered` the
policy's own wording · `Market Value` / `Reinstatement Value` a BASIS of
valuation (`_SI_WORDING_RE`, a candidate, never a value) · `5%` a percentage ·
and a clause / condition / exclusion wording, which can NEVER become a Sum
Insured row (matched against the other lists' names, or a sentence where a
schedule label belongs).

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
6-7 where the evidence supports them, each a self-contained point. It NEVER
pads: three supported points stay three. It is generated ON DEMAND, so a
case-level prefetch never pays for a report nobody asked for.

**ONE FINAL ASSET.** The section is the model's bullets PLUS deterministic
composition: the loss narrative that moved out of the Loss Details cell, the
section's bullet ceiling, and the intimation-delay point. That composition runs
ONCE, at report-data assembly — `report.compose_ila_occurrence` (pure,
idempotent) via `report.finalise_ila_occurrence`, which stamps
`ILA_FINAL_MARK`. It is called where the Report Builder is handed the fields
(`_ensure_report_type_narrative`) and again in `_generate_report_impl` after the
manual edits, so what the Builder shows IS what is stored and IS what prints.
A renderer that sees the mark prints the asset verbatim; `_obs_blocks` composes
only for a report saved before the asset existed. **No renderer may append to,
cap or otherwise modify the occurrence** — a bullet the surveyor deleted must
not come back.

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
  plus the field menu, both in the cached prefix. The NARRATIVE keeps the
  document bundle, because it genuinely writes from all documents at once. A
  prompt may point at bundle text ONLY where the cached prefix IS the bundle.
- **The narrative bundle is a REFERENCE copy, not the extraction source.** The
  narrative prompts forbid sourcing from the policy (`_ALL_DOCS_RULE`), yet on a
  real case the POLICY-classified documents were 77% of the bundle — and the
  bundle is the cached prefix of every narrative call. In WINDOWED mode (where
  extraction reads the digest plus each window's own text) the policy's slice is
  therefore capped at `REPO_BUNDLE_POLICY_MAX_CHARS`; the schedule HEAD survives,
  which is where `about_the_insured` reads the occupancy. In SINGLE-PASS mode the
  bundle IS the extraction source and is left whole — capping it there would be
  the silent truncation windowing exists to prevent. Measured values are pinned
  from the FULL text into `repo["_measured"]`, so a capped reference copy can
  never cost the narrative a measurement.
- **The structured POLICY pass extracts; it does not judge.** It is handed no
  loss context and asks for no `applies_to_loss` / `relevance` key. Relevance
  is a separate, later, classify-tier stage (§5.5).
- **`classify_document` is a coarse router; the structured POLICY pass is not.**
  Being generous about the doc type costs nothing (every document is asked the
  full field menu anyway), but the policy-structure pass is a second expensive
  call per window. It runs only on a document carrying at least
  `_SCHEDULE_MIN_SIGNALS` of the phrases a policy schedule always prints
  (`looks_like_schedule`) — measured on real cases, genuine policies scored 8
  and 5 while a Udyam certificate and an intimation letter scored 1 and 2. A
  case's ONLY policy-classified document ALWAYS passes, so the gate can never
  leave a case without a policy structure; it can only skip a document that has
  a better-qualified sibling. The skip is logged and recorded as `ps_skipped`.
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

- `LLM_MODE=cloud` + `CLOUD_LLM_PROVIDER=openai`. THREE tiers, not two: FAST
  (`chunk`/`fast`) for per-page OCR cleanup and chunking; CLASSIFY
  (`OPENAI_CLASSIFY_MODEL`, defaulting to the FAST tier) for grouped
  classification — today the policy relevance re-judge, which decides verdicts
  from row LABELS and needs judgement, not extraction-grade reasoning; DEEP for
  extraction, policy structure and narrative.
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
- **A classification call carries no document bundle.** The relevance re-judge
  sent `repo["_cache_bundle"]` — the whole case, ~46k tokens — as the cached
  prefix of every batch, to judge a list of `id :: label` lines its prompt
  already carried in full. The prompt never tells the model to read that
  prefix. Measured on a real case: the first batch paid full price for 46k
  tokens and each later one the cached rate, for an input that was never an
  input. Before adding a cached prefix, name the sentence in the prompt that
  reads it.
- **A classification call gets the MINIMUM structured input, and no figures.**
  The relevance call carries the compact loss brief plus, per row, its label,
  its list, its section, its kind and its limit — never the document text, and
  never the declared AMOUNT. Withholding the figure is deliberate: the prompt
  forbids judging from the size of a number, and whether a row is a genuine
  Sum Insured is decided DETERMINISTICALLY (`repo_fill.is_si_amount`), so the
  figure is not an input the classifier needs.
- **Ask for output only where something reads it.** The re-judge returns a
  reason per row; the only ones anything renders are a TRUE verdict's and every
  Sum Insured row's (§5.7 keeps the pass's own reason beside a preserved
  schedule value). A rejected exclusion's explanation is output nobody sees.
- **Every provider call must be attributable to its case.** `case_scope` rides a
  thread-local, and a POOL WORKER starts with an empty one: the policy-structure
  window calls and every OCR-cleanup call were recorded against no case at all,
  so the per-case ledger reported roughly half of what a case actually spent.
  `router.get_case()` now falls back to the single open case when the
  thread-local is empty — and to NOTHING when two cases are open, so
  attribution can never cross cases. A fan-out that wants its own operation
  name still re-enters `case_scope` (the policy-structure pool does).
- **The gpt-5.6 tiers are priced apart** (`_PRICING`, ESTIMATED, overridable
  with `OPENAI_PRICE_*`). One shared family rate made a sol -> terra routing
  change show a $0.00 saving, which is how a cheap-tier move becomes
  unmeasurable.
- **The prefetch makes no call for a field nothing reads.** `_regarding_line` was
  generated by a deep call on every prefetch and consumed by nobody — the
  Regarding block is composed deterministically (§6.5). Before adding a
  generated field, name its reader.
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

`LLM_MODE`, `CLOUD_LLM_PROVIDER`, `OPENAI_FAST_MODEL` /
`OPENAI_CLASSIFY_MODEL` / `OPENAI_DEEP_MODEL` and their `*_EFFORT`
(`OPENAI_CLASSIFY_*` defaults to the FAST tier), `OPENAI_PRICE_<MODEL>`, `OPENAI_MAX_RETRIES`, `OPENAI_TIMEOUT`, `USE_REPO_PIPELINE`,
`LIGHT_INGEST`, `AUTO_SUMMARY_ENABLED`, `REPORT_PREFETCH_ENABLED` /
`REPORT_PREFETCH_LAZY`, `OCR_ENGINE` / `OCR_CLOUD_PROVIDER` /
`SARVAM_OCR_OUTPUT_FORMAT` / `OCR_SCAN_IMG_COVERAGE` / `OCR_MAX_PDF_PAGES`
(0 = unlimited; a cap that bites is logged and reported to the surveyor),
`REPO_BUNDLE_POLICY_MAX_CHARS`, `POLICY_REPORT_ITEM_CAP` (default 6; read at
call time by `repo_fill.policy_item_cap()`, so it needs no restart),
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

**Pass:** C-pass — the GLOBAL LLM COST + TOKEN pass, in two parts. Part one
found the leaks by reading the REAL per-case ledger of a real run. Part two
removed the duplicated work those leaks were hiding. Cost came down by doing
LESS WORK; no evidence, no contract and no quality rule was traded for it.

**Cost of this pass: zero.** No provider, embedding, OCR or network call was
made. `tools/test_cost_pass.py` poisons `_cloud_complete` / `_openai_complete` /
`_claude_complete`, the embedding `_call`, the three Sarvam entry points AND
`socket.connect` / `socket.create_connection` / `urlopen` at import. No real
03887 / 03888 run was performed.

### The measured call graph (real run, case 03887, one prefetch)

22 ledger calls, $1.10, 604 provider-seconds, EVERY ONE on `gpt-5.6-sol`
`effort=medium`. Input split as the provider bills it:

| stage | calls | uncached in | cached in | output | of which reasoning | cost | sec |
|---|---:|---:|---:|---:|---:|---:|---:|
| extract | 9 | 100,270 | 60,208 | 25,778 | 8,994 | $0.547 | 321 |
| prefetch (the re-judge + primes) | 5 | 118,784 | 137,517 | 13,944 | 3,706 | $0.427 | 208 |
| narrative | 8 | 12,172 | 369,680 | 3,177 | 2,167 | $0.131 | 76 |

### FIXED

**F1 — the ledger was under-reporting by about half.** `case_scope` rides a
thread-local and a POOL WORKER inherits nothing, so the policy-structure calls
(4 on this case) and every OCR-cleanup call were attributed to no case at all.
The evidence is in the ledger itself: a 151-second gap with nothing recorded
inside it; `storage/credit_spend.json` says $6.39 against $3.24 of case
ledgers. `router.get_case()` now falls back to the single OPEN case when the
thread-local is empty — and to NOTHING when two are open, so attribution can
never cross cases. The policy-structure pool, the re-judge and ingestion each
re-enter `case_scope` with their own operation name.

**F2 — a 46k-token document bundle was sent to a classification call.** The
relevance pass passed `repo["_cache_bundle"]` as the cached prefix of every
batch, to decide verdicts on a list of `id :: label` lines its prompt already
carried in full — and its prompt never tells the model to read that prefix. On
03887: 159,526 input tokens, $0.317, 185 seconds, to classify 371 labels that
fit in ~4,000. Now `cache_context=""`.

**F3 — every call ran on the deep reasoning tier.** 85 of 85 ledger rows across
four cases are `gpt-5.6-sol` / `medium`. `task="classify"` existed but was an
ALIAS of the fast tier and nothing used it. There are now three real tiers —
FAST (`chunk`/`fast`), CLASSIFY (`OPENAI_CLASSIFY_MODEL`, defaulting to FAST),
DEEP — and grouped relevance is the one thing moved, onto terra/low. Extraction,
policy structure and narrative stay on sol/medium.

**F4 — the tiers were priced as one.** A single `gpt-5.6` rate made a sol→terra
move show a $0.00 saving. `_PRICING` now carries `gpt-5.6-sol` / `-terra` /
`-luna` as three ESTIMATED rates (`OPENAI_PRICE_*` overrides any of them).

**F5 — relevance was judged TWICE, and the first judgement was always thrown
away.** `extract_policy_structure` decided `applies_to_loss` + a reason for
every row, on the DEEP tier, against a loss context built before the narrative
existed; `refresh_policy_relevance` then re-decided all of it against the
finished one and overwrote it. Rule 13 / 13a / 13b and the claim brief are gone
from the extraction prompt, which is now a structure-preserving extraction and
says so. There is ONE authoritative judgement. Two structural details make that
safe rather than merely cheaper:

* a freshly extracted policy is stamped `ps_ctx == ""` — NEVER JUDGED — so the
  one stage cannot skip a document nobody has judged. Stamping the extraction's
  context hash there would have silently left a case with no verdicts;
* the stage was moved OUT of the narrative `try` in `report_prefetch`. It used
  to be the last statement inside it, so a narrative failure skipped it — which
  only ever mattered because extraction had already written a verdict on every
  row. It no longer does.

Rule 13a's extra conservatism about exclusions was not dropped; it already
lives, in the same words, in the relevance prompt — which is now the only place
a verdict is decided.

**F6 — `build_repo`'s own relevance pass is gone.** It re-judged reused
documents against the PRE-narrative loss context, which the prefetch stage then
re-judged again. Three judgements, one survivor. Now zero here.

**F7 — the cost report told a misleading story.** It printed total input as
though none of it were cached, and added reasoning tokens to output — reasoning
is a SUBSET of `output_tokens` (the provider reports it under
`output_tokens_details`), so that billed hidden reasoning twice.
`tools/llm_cost_report.py` now prints UNCACHED and CACHED apart, output with
of-which-reasoning beside it, cache hit/miss, model, effort, operation, case and
the reason (document + window) — with `--calls` per call — plus two cost
columns: what the ledger charged, and the same tokens re-priced at today's
configured rate for that model, so a routing change is visible. Re-pricing the
existing 03887 ledger reproduces the router's own figures to the cent, which is
the check that the formula is the provider's.

### ALREADY CORRECT — verified, not changed

- **Batching.** Relevance was never one call per item: `_REJUDGE_BATCH` is 120
  and 127 rows cost 2 calls. Proven, not assumed (`test_cost_pass` H).
- **Prefetch idempotency.** A second run over an unchanged loss context makes
  ZERO further classify calls (`ps_ctx` comparison); a document with no policy
  structure and a non-POLICY document cost nothing at all.
- **Bounded recovery.** `_RECOVERY_MAX_DEPTH` / `_RECOVERY_MAX_CALLS` per
  original window, one larger-budget retry only on a document's first window,
  decomposition never re-running a sibling. Untouched.
- **Prompt-prefix caching and the serial primes.** Untouched — and deliberately
  not used as a substitute for removing a call.
- **Extraction, policy structure and narrative tiers.** Still sol/medium. The
  only tier that moved is grouped classification.

### REMAINING RISK

1. **Terra's verdict quality has not been compared with sol's.** This is the
   one quality-bearing change. Fail-closed inclusion means a cautious terra
   error withholds a provision into the candidate list rather than printing a
   wrong one, and §5.7 keeps a monetary Sum Insured in an applicable section
   regardless — but no real verdict from it has been seen.
2. **One judgement means one point of failure.** If the classify stage fails
   outright there is no longer an extraction-time verdict underneath it: every
   provision section is EMPTY and every row is a candidate. That is the
   documented fail-closed trade (§5.5) and the reconciliation panel says how
   many rows were held back — but the surveyor has to act on it. Proven by
   `test_cost_pass` K: with ZERO verdicts the Sum Insured table and its
   hierarchy survive intact and every withheld provision is offered.
3. **Ingestion's OCR-cleanup spend is now attributable but not reduced.**
   `OCR_LLM_CLEAN_ENABLED=true` runs a per-page FAST-tier call on every
   low-confidence page. How many pages that is on a real case is unknown.
4. **Every gpt-5.6 rate is an ESTIMATE.** Token counts are the provider's; the
   dollars beside them are this repo's arithmetic.

### NOT VERIFIED

- **The real run on 03887 / 03888.** Deliberately not performed. It is the only
  thing that turns the projections below into measurements.
- **The output-token saving from F5.** The counting-stub bench models input,
  not the model's answer, so the deep-tier output that rule 13 used to produce
  (a verdict plus up to 12 words for each of 371 rows, across 4 windows) cannot
  be measured offline. On 03887 the extract stage emitted 25,778 output tokens
  for $0.36 of its $0.55; how much of that was rule 13 is unknown until a real
  run.
- **The policy-structure stage's real cost.** It now has a name in the ledger
  and has never been recorded. The bench says 4 calls, 233,732 prompt chars.
- **Latency.** No wall-clock comparison is possible offline; the stub answers
  instantly. The re-judge's 185 real seconds should fall with a 86% smaller
  input on a faster tier, but that is a projection.

### Measured, before vs after (counting-stub bench, real case 03887)

Same documents, same OCR cache, same 60 field keys throughout.

| | before C-pass | after part 1 | after part 2 |
|---|---:|---:|---:|
| calls | 24 | 24 | 24 |
| billed chars (prefix cached after first use) | 1,128,308 | 989,418 | 977,678 |
| ESTIMATED input tokens | 282,077 | 247,354 | 244,419 |
| field keys | 60 | 60 | 60 (**byte-identical set**) |

−13.4% billed input overall. The bench UNDERSTATES both parts: its stub returns
no verdicts, so the relevance stage runs ONE batch instead of the three a real
371-row structure produces, and it models no output at all.

Arithmetic on the REAL 03887 ledger for the one stage whose input changed:
159,526 input tokens (45,839 of them re-sent as a cached prefix twice) becomes
~22,000 — what is left is exactly the prompt each batch always carried. The
dollars that follow depend on an ESTIMATED rate, so both figures:

- holding the sol rate: $0.317 → ~$0.17 on that stage
- at the estimated terra rate now configured: → ~$0.03

### Files and functions changed

| File | What |
|---|---|
| `backend/llm/router.py` | three ESTIMATED `gpt-5.6-*` tier rates; NEW middle tier `_OA_MID_MODEL` / `_OA_MID_EFFORT` (`OPENAI_CLASSIFY_MODEL` / `_EFFORT`, defaulting to FAST) with its own dispatch branch; `get_case()` falls back to the single open case via `_open_cases`, kept by `case_scope.__enter__/__exit__` |
| `backend/rag/doc_repo.py` | `_POLICY_STRUCTURE_QUESTION`: rules 13 / 13a / 13b replaced by an explicit "NO RELEVANCE JUDGEMENT HERE"; `extract_policy_structure` no longer appends `loss_context`; the two window blurbs no longer point at rule 13; `"ps_ctx": ""` on a freshly extracted policy; `build_repo`'s own relevance pass removed with its dead `ctx_hash`; `rejudge_policy_relevance` sends `cache_context=""`, `task="classify"`, budget `1200 + 24*len(batch)`; `_REJUDGE_PROMPT` asks for a reason only where one is read; `_rejudge_rows_block` sends label/list/section/kind/limit and deliberately NOT the amount; `extract_policy_structure_all` re-enters `case_scope` as `policy_structure` on both paths |
| `backend/rag/report_prefetch.py` | the relevance stage moved OUT of the narrative try, into `if _use_repo and repo:`, inside `case_scope(session_id, "rejudge")` |
| `backend/rag/ingestion.py` | `ingest_files` is a `case_scope(session_id, "ingest")` wrapper over `_ingest_files_inner` |
| `.env` | `OPENAI_CLASSIFY_MODEL=gpt-5.6-terra`, `OPENAI_CLASSIFY_EFFORT=low` |
| `tools/llm_cost_report.py` | NEW — per-stage and per-call report from the real ledger; uncached/cached split, reasoning as a subset, ledger cost vs re-priced cost, reason per row |
| `tools/test_cost_pass.py` | NEW — the C-pass suite, 74 checks |
| `tools/test_plan_guards.py`, `tools/test_quality_gate.py`, `tools/test_report_spec.py` | five guards UPDATED to the new contract, none loosened: V-7 inspects `_ingest_files_inner`; the re-judge budget guard is behavioural (it must grow with the batch and keep per-row headroom) instead of a literal formula; the conservative-exclusion guard now reads the relevance prompt, which is where the judging moved; the three "the selection call is given the loss brief / judges semantically / copies no figures" guards now assert the same requirements against the relevance stage, plus that the extraction pass is given NO brief |

### Verified offline

`compileall backend frontend tools` exit 0. Suites, all 0 failed: plan guards
(all pass) · report spec 131 (1 pre-existing failure, below) · report text 123 ·
canonical e2e 269 · reuse 19 · content 61 + 132 · builder rows 77 · builder
selection 118 · final validation 88 · claim/business 47 · field matrix 980 ·
document agnostic 360 · XLSX 195 · frontend render 10 · frontend chat index 29 ·
efficiency 49 · optimization 27 · integrity gate 36 · quality gate 142 · policy
report data 83 · chat query 64 · chat regression 105 · **cost pass 74**. The
qdrant-touching suites must still be run SEQUENTIALLY.

`test_report_spec.py` keeps ONE failure that predates this work: *"an ILA is
held to its page target by content, not by typography"*. An uncommitted
working-tree edit set `REPORT_FONT_PT = 10` and `REPORT_LINE_SPACING = 1.25` in
`backend/api/report.py`, against §6.6 (11 pt / 1.5). Either the constants or the
guard is wrong; nobody in this pass touched them.

### Open work

1. The real run, then `tools/llm_cost_report.py <CASE> --calls` and
   `tools/rebuild_case.py --verify`. Compare terra's verdicts against the
   sol-era ones stored in `storage/doc_repo/`.
2. Measure the policy-structure stage now that it is attributable, and decide
   whether its window count can be reduced without losing schedule rows.
3. Decide whether OCR cleanup belongs on the cheapest tier, once a real run
   says how many pages trigger it.
4. `ps_skipped` and `POLICY_ITEMS_CAPPED` are recorded but not displayed beside
   `POLICY_ITEMS_NOT_RELEVANT` in the reconciliation panel.
5. Carried over: `storage/generated_reports/` and `storage/report_count/` grow
   without bound; the proven-dead modules (`pretrain_intelligence.py`,
   `insurer_overrides.py`, the nested `_build_doc_repo_from_pages`, the NYAAI
   path, `clause_catalogue.json.bak`); `_smart_excess_selection`'s docstring;
   three session-id sanitizers; `DELETE /api/workspace/{sid}` does not clear
   `chat.db:field_memory`; CORS `allow_origins=["*"]` with no auth — **do not
   expose the API beyond localhost as it stands**; `_external_knowledge` sends
   the raw question to DuckDuckGo (`CHAT_EXTERNAL_LOOKUP=false` disables it);
   `_normalize_lengths_to_km` rewrites "5970 metres" as "5.97 km" against the
   verbatim rule; `clause_catalogue.json` holds 103 of ~352 clauses; ~2,000
   lines of JIR/survey/loss regex; the two rotted legacy drivers.

### Earlier in the same session

**P-pass** (report-facing policy data): the selection pipeline in one place
(`repo_fill._apply_policy_structure`) — full extraction, dedupe within a list,
claim-aware section gating, fail-closed item relevance, materiality ranking,
the `POLICY_REPORT_ITEM_CAP` ceiling; a valid applicable Sum Insured preserved
on TYPE and SECTION rather than on a per-row verdict; the SI table typed;
the `_policy_lists_extracted` marker cleared BEFORE the rebuild; three regexes
carrying a literal backspace where a word boundary was meant.
**Q-pass**: fail-closed automatic inclusion on every provision list, the ONE
ILA occurrence asset, the affected-item name, `pick_loss_item_list`,
`derived_version.DERIVED_VERSION` + `tools/rebuild_case.py`. **Bump
`DERIVED_VERSION` whenever a change alters WHAT a derived field contains.**
**G-pass**: the schedule gate could leave a case with no policy structure; two
lock races. **O-pass**: 26 → 23 calls, 722,754 → 555,267 billed chars, identical
field key sets. **E-pass**: 18 correctness fixes. **One accidental provider
spend, $0.0785**, during the O-pass — which is why any suite that touches the
pipeline poisons the provider entry points AND the socket layer at import.
