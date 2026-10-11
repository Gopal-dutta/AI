# Global failure register

Known code-review and reproduced fixture findings; not a proof of universal semantic correctness.

| ID | Severity | Subsystem | Failure | First incorrect transition | Repair | Regression | Status |
|---|---|---|---|---|---|---|---|
| GH-001 | P0 | roles | Cargo/tally/inventory rows became affected items | Largest structured item list won without row evidence | Content roles and row-specific property relationship | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-002 | P0 | roles | Shortage or intact cargo became physical damage | Item-list promotion ignored negative/shortage status | Keep shortage, safe and damaged relationships separate | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-003 | P0 | statement | Omitted testimony could pass coverage | Coverage threshold accepted partial transcription | Require complete source-token coverage and zero additions | test_statement_fidelity | FIXED_IN_TESTED_SCOPE |
| GH-004 | P0 | statement | English translation could reverse a denial | Translation content was not compared exactly | Exact English token equality | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-005 | P0 | statement | Matching figures certified a translated statement | Numeric preservation was treated as semantic fidelity | Require source/semantic verification for translations | test_statement_fidelity | FIXED_IN_TESTED_SCOPE |
| GH-006 | P0 | statement | Statement-recorded metadata became testimony | Nonempty source was accepted as statement content | Reject metadata-only statements | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-007 | P0 | statement | Wrong document could substantiate a quotation | Substring/stem source matching | Exact source filename and page matching | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-008 | P0 | statement | Bare saved narrative text could enter Quote/Unquote | Composer only gated records that already had a fidelity object | Require verified record or explicit surveyor edit; omit unverified quotation | test_fire_04555_regression | FIXED_IN_TESTED_SCOPE |
| GH-009 | P1 | statement | Missing image source treated as verified digital text | Unknown image/PDF provenance returned false for image test | Unavailable image/PDF source stays unverified | test_statement_fidelity | FIXED_IN_TESTED_SCOPE |
| GH-010 | P0 | parsing | DOCX table meaning changed with paragraph order | All paragraphs were emitted before all tables | Traverse body XML in source order | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-011 | P0 | parsing | XLSX safe quantity shifted into damaged column | Empty cells were removed | Retain blank columns and sheet state | test_xlsx_path | FIXED_IN_TESTED_SCOPE |
| GH-012 | P1 | parsing | Uncached Excel formula disappeared | data_only loader returned None | Preserve formula plus confirmation status | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-013 | P0 | parsing | Chunk citations renumbered pages after blank pages | Chunker sequence ordinal treated as physical page | Map chunk ordinal back to original page metadata | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-014 | P0 | ocr | Legacy PDF intake trusted rejected invisible text | Raw parser fallback bypassed canonical routing | One native routing decision; no rejected-text fallback | test_native_pdf_routing | FIXED_IN_TESTED_SCOPE |
| GH-015 | P0 | ocr | LLM cleanup replaced raw transcription | Readability score promoted rewritten text | Preserve raw transcription, flag low confidence, remove cleanup dispatch | test_plan_guards | FIXED_IN_TESTED_SCOPE |
| GH-016 | P1 | ocr | Malformed material block lacked useful failure | Anonymous/non-dict block reached text access | Explicit OCR_OUTPUT_UNSUPPORTED; tolerate harmless nested folders | test_sarvam_doc_ai | FIXED_IN_TESTED_SCOPE |
| GH-017 | P1 | ocr | Changed bytes could reuse old OCR at equal size/mtime | Content hash itself was memoized on metadata | Read current bytes for cache identity and version raw-text contract | test_global_acceptance | FIXED_IN_TESTED_SCOPE |
| GH-018 | P1 | parsing | Unreadable source or missing page silently returned no facts | Exception/empty paths resembled successful absence | SOURCE_UNREADABLE / SOURCE_UNSUPPORTED and unread-page metadata | test_production_safety | FIXED_IN_TESTED_SCOPE |
| GH-019 | P0 | facts | Material audit counted a wrong populated value as retained | Nonempty report field equated with mapping | Compare actual source value, normalize only safe formatting | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-020 | P1 | facts | Narrative prompt inclusion counted as report retention | Source existed in bundle but not output | Conservative actual-output accounting, flag paraphrases for review | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-021 | P1 | facts | Meeting time became loss time | Scalar time selection lacked event context | Verify incident/discovery context; preserve typed events | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-022 | P1 | facts | Initial estimate became intimated loss | estimated_loss mapped directly into md_intimated_loss | Separate initial_estimate, intimated loss and formal claim fields | test_claim_amount_business | FIXED_IN_TESTED_SCOPE |
| GH-023 | P0 | policy | Largest rupee figure selected as headline SI | Dictionary flattening ranked amounts by magnitude | Preserve labels and applicability uncertainty | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-024 | P1 | policy | Supported unresolved monetary provision disappeared from report | Applicability filtering also removed extracted values | Labelled policy reference values in Builder and both renderers | test_policy_report_data | FIXED_IN_TESTED_SCOPE |
| GH-025 | P1 | policy | Supplied policy described as not supplied | Skipped structure extraction meant no contract source | Separate documentary presence from extraction status | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-026 | P1 | facts | CCTV status ended in a truncated negation | 100-character regex and count-only fast path | Preserve complete CCTV source line and functionality status | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-027 | P0 | state | Field-cache sanitized names collided across identities | Lossy ref sanitizer without identity check | Digest suffix; legacy read requires exact embedded reference | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-028 | P0 | state | Concurrent JSON cache/report writes lost state | Read-modify-write was unprotected or truncate-in-place | Bounded thread locks plus interprocess locks and atomic replace | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-029 | P1 | state | Explicit deletion resurrected from common cache | Empty values ignored during merge | Remove explicitly blank common entries | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-030 | P1 | state | Derived refresh discarded manual narrative | Stale-field removal ignored provenance | Preserve manual edits and original evidence provenance | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-031 | P0 | state | Manual edits crossed department/report profiles | Overrides keyed only by case | Profile-scoped edits with legacy report-specific fields excluded | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-032 | P1 | state | Saved narrative reused after source change | Asset marker did not bind source revision | Bind source revision; completed assets own intentional blanks | test_global_hardening | FIXED_IN_TESTED_SCOPE |
| GH-033 | P0 | cost | Report assembly/force regeneration dispatched narrative | Read path called generation-capable resolver | Explicit preparation only; force flag cannot pay on read/render | test_full_workflow | FIXED_IN_TESTED_SCOPE |
| GH-034 | P0 | render | Concurrent renders shared mutable formatting/snapshots | Module globals and in-place factual normalization | Context-local state, isolated render copies, canonical snapshot | test_report_quality_contract | FIXED_IN_TESTED_SCOPE |
| GH-035 | P0 | render | Concurrent downloads overwrote another revision | Official filenames shared one output path | Unique output directory per download | test_full_workflow | FIXED_IN_TESTED_SCOPE |
| GH-036 | P0 | cost | Independent application workers could generate the same narrative twice | Thread-only lock and shared temporary asset filename | Interprocess asset lock, saved-state recheck and unique atomic replacement | test_global_concurrency | FIXED_IN_TESTED_SCOPE |
| GH-037 | P1 | unknown | Unimplemented Marine/Fire FSR silently borrowed another layout | Schema fallback accepted unsupported department | Explicit REPORT_PROFILE_UNSUPPORTED | test_global_acceptance | FIXED_IN_TESTED_SCOPE |
| GH-038 | P2 | cost | Native page prechecks repeatedly parsed the same bytes | No shared canonical inspection result | Bounded content cache, bypass cache for large PDFs | test_native_pdf_routing | FIXED_IN_TESTED_SCOPE |
| GH-039 | P2 | validation | Legacy tests depended on live sources/storage | Hardcoded/live-case smoke drivers and Qdrant state | Isolated runner, synthetic workflows and synthetic Qdrant collections | test_chat_regression | FIXED_IN_TESTED_SCOPE |
| GH-040 | P1 | roles | Endorsement content classifier contained backspace | Regex word boundaries were literal control characters | Restore word-boundary expression | test_integrity_gate | FIXED_IN_TESTED_SCOPE |

Validation limitations:

- Model extraction/narrative transports are scripted; no live accuracy claim.
- Marine and Fire FSR report formats are unimplemented and fail explicitly.
- Historical saved audit stopped before report generation; downstream stages unavailable.
- Conservative material retention flags paraphrases for review rather than certifying them.
- Full publication-grade layout review across every input is outside finite synthetic coverage.
