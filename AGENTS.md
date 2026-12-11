# AKG AI ClaimBrain — Permanent Development and Regression Protection Policy

This policy applies automatically to every future development task in this
repository, even when the user does not repeat it. It covers features, fixes,
optimizations, refactoring, API/model integrations, OCR, extraction, retrieval,
and report generation.

**New implementations must be additive and backward-compatible. Success means
the new requirement works and previously working requirements continue to work.**

## Understand before modifying

- Identify affected functions, callers, dependencies, downstream consumers,
  departments, report types, and processing workflows.
- Understand existing behavior and previously approved functionality. Inspect
  Git history, relevant regression tests, historical cases, and approved output
  baselines before changing code.
- Check whether the proposed change could disturb existing functionality;
  design and test for backward compatibility. Avoid unrelated modules.

## Preserve existing functionality

Do not unintentionally alter:

- Existing API behavior, provider configurations, models, credentials, routing,
  pricing, prompts, concurrency, settings, or environment variables.
- Document ingestion, OCR, extraction, retrieval, field mappings, or established
  data-precedence rules.
- Fire, Marine, Engineering, EEI, Renewable Energy, or other departmental
  workflows; ILA, FSR, LOR, ISR, or other report formats.
- Database compatibility, saved cases, user overrides, cached records,
  authentication, frontend features, or backend endpoints.

If an intentional behavior change is unavoidable, explain its compatibility
impact and obtain explicit user approval before implementing it. Approval for
one scoped change does not authorize unrelated compatibility changes.

## Protect report accuracy and formatting

For every report-affecting change:

- Preserve approved Word/PDF layouts, headers, footers, logos, margins, fonts,
  alignment, table styling, page numbering, and section order.
- Preserve previously correct narratives and factual extraction. Never
  fabricate missing survey information or silently discard verified evidence.
- Prevent duplicate rows, repetitive paragraphs, contradictory figures, and
  unsupported policy conclusions.
- Distinguish missing evidence from OCR, API, parsing, and model-generation
  failures. Preserve policy wording and source traceability.
- Protect manual edits and API-authoritative data according to established
  field-precedence rules.

## Mandatory regression testing

Every implementation must include, as applicable to its affected behavior:

1. Tests demonstrating the original defect and confirming the correction.
2. Existing relevant unit and integration tests.
3. Cross-department regression tests when shared modules change.
4. Historical-case tests showing previously correct output remains correct.
5. DOCX/PDF comparisons against approved report baselines for renderer changes.
6. Failure tests for API timeouts, OCR failures, invalid responses, and incomplete
   AI output where applicable.

Do not alter baseline tests merely to make a failing implementation pass.
Identify unavailable historical evidence or baselines explicitly; do not claim
an unavailable case has passed. Explain any inapplicable test category.

## Safe implementation practices

- Make the smallest practical change. Use isolated Git branches or worktrees.
- Inspect Git status before editing. Preserve all existing uncommitted work;
  never overwrite or discard unrelated work.
- Prefer feature flags for risky or optional behavior changes.
- Use backward-compatible migrations for persistent data.
- Do not silently change dependencies, provider models, API settings,
  environment variables, or prompts.
- Do not remove established safeguards without demonstrating that their
  replacements are equally safe.
- Keep the original API/cloud project at `D:\New_2.0` separate from the local-AI
  project at `D:\Local_AI`. Do not change the other project without express
  authorization.

## Completion and release gate

Before considering an implementation complete, provide:

- Exact files and functions changed, and why each change was necessary.
- Previously working functionality potentially affected.
- Tests executed, with pass/fail results and applicable output comparisons.
- Remaining risks, unavailable evidence, and untested areas.
- Git diff summary, distinguishing task changes from pre-existing edits.
- A rollback procedure that preserves existing work and saved data.

**Do not mark a change release-ready when relevant existing tests fail or
critical regression coverage is missing.** A failure reproduced on the baseline
must still be disclosed and remains a release-readiness limitation.

Do not commit, merge, push, or deploy without explicit user approval.

## Permanent modular report architecture and development sequence

The mandatory repository policy in
[docs/report-architecture-and-development-sequence.md](docs/report-architecture-and-development-sequence.md)
applies to every future implementation. Read it before report-format onboarding,
shared document-intelligence changes, or work in the staged improvement sequence.
It supplements this regression-protection policy; neither policy replaces the other.

**One shared evidence-intelligence pipeline, multiple independent report-format
modules, consistent technical verification, minimal API cost and no unapproved
regression of previously working functionality.**

## Permanent test storage and housekeeping

For every future task, follow the mandatory
[test storage, audit retention and cleanup policy](docs/test-storage-and-cleanup-policy.md).
Use `D:\ClaimBrain_TestWorkspace` for owned disposable test data, with default
targets of 2 GiB per ordinary task and at most two isolated workspaces. Use scoped
test environments and automatic cleanup with containment and ownership checks.
Keep one audit folder per task. Never bulk-clear system Temp or existing audits.
Preserve Stage 1 patches and evidence pending production/historical review,
application data, unrelated files and active worktrees. Classify legacy artifacts
before deletion; record exact deletion manifests and disk measurements.
