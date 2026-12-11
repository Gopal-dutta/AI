# Permanent modular report architecture and development sequence

This policy applies to all future AKG AI ClaimBrain development in `D:\New_2.0`.
Read it with the repository's `AGENTS.md` regression-protection policy. Keep the
API/cloud project separate from `D:\Local_AI`; changes there require express
authorization.

## One shared evidence-intelligence pipeline

All report formats must reuse the existing common pipeline for:

- Document ingestion and classification; OCR and handwriting extraction.
- Policy and schedule extraction.
- JIR, invoice, quotation, statement and correspondence extraction.
- Technical data validation, structured evidence and source traceability.
- Conflict detection and reconciliation, and common calculations.
- AI model routing, existing caching and narrative evidence verification.

Do not create independent OCR, AI routing, policy extraction or document-intelligence
implementations for each report format. Reuse already extracted case evidence
where technically appropriate. Do not put department-specific assumptions into
universal modules or Fire-specific rules into other departmental pipelines.

## Dedicated implementations for new formats

Every genuinely new and independently approved report format must have a separate,
dedicated Python module or package integrated into the existing architecture.
Do not insert large amounts of format-specific conditional logic into existing
generators. Inspect the architecture before choosing a consistent directory.

Each new report implementation must:

1. Define required fields and data mappings.
2. Define the report-specific section structure and order.
3. Define narrative requirements and applicable technical checks.
4. Define manual-entry fields and field-precedence behavior.
5. Integrate its approved DOCX/PDF template or existing rendering interface.
6. Register its profile with the existing report registry.
7. Connect to the current Report Builder and generation endpoints through stable
   interfaces, preferring registry extension over changed selection behavior.
8. Add independent tests and cross-format regressions where shared behavior changes.

A simple format may use one file. A complex format may have schema, composer,
renderer adapter and tests in a dedicated package. Avoid unnecessary files and
architectural complexity. This policy does not authorize restructuring existing
approved formats merely to make their file organization uniform.

## Isolation and compatibility

Adding a format must not change existing formats' output or behavior unless a
shared defect is separately demonstrated and its correction explicitly approved.
Preserve report types and profile identifiers, field mappings, narrative prompts
and styles, APIs, manual edits, saved reports, Word/PDF rendering, headers,
footers, fonts, tables, alignment, page numbering and approved template layouts.
Preserve logos, margins, section order, source traceability and established
API/manual field precedence under the regression-protection policy.

Do not change model selection, API pricing settings, provider configurations,
concurrency, dependencies or environment settings without explicit approval.
Keep existing uncommitted work intact and use isolated Git branches or worktrees.

## New-format onboarding gate

Before implementing a new format:

1. Obtain or identify its approved format and inspect the complete DOCX/PDF.
2. Identify exact fields, tables, headings and narratives.
3. Map every required field to existing structured evidence or an identified manual
   input, including field precedence and source traceability.
4. Identify gaps in the common extraction pipeline; reuse existing extraction and
   validation features rather than creating a parallel pipeline.
5. Implement an independent profile only when its approved structure is available.
6. Verify the output against that approved format and run existing-profile regressions.
7. Obtain approval before committing, merging, pushing or deploying.

If the approved template is unavailable, complete field mapping and integration
design first. Do not invent the final structure or treat an existing template's
presence as independent proof of approval.

## Universal quality and efficiency

The 60 technical checks and 10 automation controls apply at the document-intelligence
and verification level. Each report module selects only relevant fields and checks.
Do not add all 60 checks as visible report sections. Preserve each report's approved
structure and professional writing style.

Reuse valid structured evidence and cached outputs for unchanged evidence. Do not
duplicate OCR, policy/JIR extraction, structured document analysis, validation or
already completed AI calls unnecessarily. Support selective report-specific narrative
generation without rerunning all underlying document intelligence.

## Required development sequence

Proceed in this order. A stage is not passed merely because new tests pass.

### Stage 1: confirmed compatibility defects

Correct and test Windows OCR process cleanup and performance, blank-page handling
and caching, historical report narrative reuse, and accessible editing of
consolidated source inventory details. Investigate existing Bajaj Fire FSR regression
assertions. Preserve verified evidence, manual edits and failure diagnostics.

### Stage 2: universal extraction and evidence quality

Improve document classification, OCR completeness, source traceability, field
verification and conflict detection for all supported departments using the common
pipeline.

### Stage 3: universal technical and policy validation

Implement applicable parts of the 60-point checklist using existing shared
components, deterministic checks and department-specific validation profiles.

### Stage 4: drafting and quality

Improve narrative completeness, relevance, technical specificity and consistency
across existing approved profiles. Preserve layouts and previously correct behavior.

### Stage 5: performance, cost and regression verification

Demonstrate improvements or non-regression in accuracy, report quality, processing
time, memory, API calls and cost, saved-report compatibility and Word/PDF formatting.
Distinguish controlled offline measurements from live production evidence.

### Stage 6: Fire Department Account Report

Implement only after universal improvements pass their regression gates and the
approved Account Report DOCX/PDF has been obtained and inspected. Use a separate
profile with dedicated code, integrated with existing extraction, validation,
policy analysis and report generation. Preserve Fire ILA and Bajaj Fire FSR profiles
unchanged. Do not assume the Account Report shares Fire ILA structure or terminology.

## Regression and release gate

Run defect-demonstration and correction tests, relevant existing unit/integration
tests, cross-department or cross-format tests for shared changes, historical-case
replays, and failure-path tests where applicable. Renderer changes require approved
DOCX/PDF baseline comparisons. Use approved historical reports for factual and layout
comparisons wherever available. Identify missing approval, evidence and test coverage.

Investigate and document existing baseline failures before establishing any new
approved baseline. Do not suppress failures, change expected results simply to pass,
or mark work release-ready with relevant failures or critical coverage gaps.

At completion, identify exact changed files/functions and reasons, potentially
affected existing behavior, tests and comparisons with pass/fail results, remaining
risks and unavailable evidence, the diff separating task work from pre-existing
edits, and a rollback that preserves existing work and saved data.

No commit, push, merge or deployment without explicit user approval.

## Permanent test storage and audit retention

Every stage and future implementation must follow the mandatory
[test storage and cleanup policy](test-storage-and-cleanup-policy.md).
Use `D:\ClaimBrain_TestWorkspace`, one owned task directory, scoped test-only
temporary settings, safe automatic cleanup, bounded audit evidence and default
targets of 2 GiB and two workspaces. Preserve Stage 1 patches, summaries and
evidence pending production-case and approved historical-baseline verification.
Never clean production caches, source documents, active worktrees or unrelated
system temporary files as development housekeeping.

**One shared evidence-intelligence pipeline, multiple independent report-format
modules, consistent technical verification, minimal API cost and no unapproved
regression of previously working functionality.**
