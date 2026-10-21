# Fire ILA — final offline closure before a controlled retest (2026-10-15)

Continues `../fire_ila_fixes_20261015/` on branch `global-final-report-hardening-review`
(HEAD 3e17c0a, uncommitted). **No provider / network call, no live regeneration, no cache
clearing, no commit / push / deployment.** 04516 was replayed offline and read-only (the
render script asserts the saved case files' mtimes are unchanged).

**Privacy:** `after_04516/`, `png/` and `STATEMENT_ONLY_TRACE.md` hold real-case content. Keep local; do not commit.

## Index

| Evidence | File(s) |
|---|---|
| Exact files changed + diff | `files_changed_this_pass.json` (baseline = previous pass final `64d55ee7…`), `this_pass.diff` |
| 1. About the Insured capitalisation | `ABOUT_THE_INSURED_CAPITALISATION.md` |
| 2. Statement-only narrative claims (trace, decisions, rule) | `STATEMENT_ONLY_TRACE.md` |
| 4. Validation (complete coverage of one frozen snapshot) | `ACCEPTANCE.md`, `acceptance.json`, `snapshot_frozen.json`, `batches.json`, `batched_validation.py` |
| 5. Final output check (04516) | `after_04516/final_output_check.json`, `final_output_check.py`, `spacing_metrics.json` |
| 04516 review artefacts | `after_04516/*/AKG_ILA_26-27_04516.pdf`, `.docx`, `model.json`, `after_pdf.txt`, `after_docx.txt`, `builder_handover.json`; page images `png/after_pdf_p1-7.png`, `png/after_docx_word_p1-7.png` (Word layout) |

## Limited files changed (5)

| File | Change |
|---|---|
| `backend/rag/narrative_guard.py` | statement-only content rule (`testimony_only`, `_testimony_issue`, re-attribution for a usable statement, `review_edits` / `NARRATIVE_EDIT_REVIEW`, `CASE_RECORD_KEYS`, `POLICY_FACT_KEYS`); `VERSION` ng5 |
| `backend/api/report.py` | Fire presentation of About the Insured (composer + Builder copy); `_review_fire_edits` (generation, `release.narrative_edit_review`); `_saved_edit_review` (Builder read) |
| `CLAUDE.md` | the durable rules (inline segments incl. About, statement-only content), the test-table entry |
| `tools/test_fire_ila_display_rules.py` | +34 checks: A15, B11, section E (71 -> 105) |
| `tools/test_narrative_quality.py` | the guard-version pin ng4 -> ng5 (updated to the new contract, not loosened) |

## Before / after (04516, PDF == DOCX)

| Item | Before (previous pass render) | After |
|---|---|---|
| CIRCUMSTANCES OF LOSS | "On 04-10-2026 at approximately 5:00 PM, a fire occurred at the insured's warehouse located on Ara-Buxar Road, Chandwa …" / "Upon arrival, the insured observed that the warehouse was filled with thick smoke." / "A small fire extinguisher was installed in the warehouse but was destroyed during the fire." | all three withheld (`TESTIMONY_ONLY_UNVERIFIED`, named to the surveyor); the section prints the red "To Be Filled By User" |
| Statement of Eyewitness | full candidate translation, three red labels | unchanged — byte-identical quotation (2,004 chars, "5 to 3 minutes" as stored), same position, same labels |
| About the Insured | normal case | identical print (its only shouted run is inside the annexure citation, printed "(Annexure 1)"); the rule is proven on the synthetic B11 regression |
| Claim Details / item table | 8 rows ending LOSS CLAIMED + PROVISION AMOUNT; 15-row table | identical |
| API values / conflicts | Flood, claim OC-…-133, Pakri address, period 26-09-2026 → 25-09-2027 | identical; peril, incident-site, unverified amount and appointment conflicts kept as separate records |
| Spacing | 0 justified DOCX narrative paragraphs, PDF gap p99 0.34 em | identical |

Whole-document text diff against the previous render (`after_pdf.txt`, `after_docx.txt`): the
only content change, in both PDF and DOCX, is CIRCUMSTANCES OF LOSS; the PDF otherwise moves
one line across a page break. Word lays the DOCX out in 7 pages, sign-off on page 7 with content.

## 3. API display decision — kept, verified (no new exemption)

PLACE OF LOSS prints the case record's location; the place purview states the documentary
reading and concludes nothing ("…while the written statement on record records the incident
at 'warehouse located at Chandwa'. Whether the loss occurred at the insured risk location
requires confirmation."); `FACT_CONFLICT: place of loss (incident site)` stays a separate
critical record; the property purview gives no cover verdict. New A15 checks pin this
(including "no claim document records the site": the purview says so instead of 'matches').
Claim number, period and policy type rules unchanged; non-Fire families unchanged.

## Ready for a controlled retest?

Software side: yes — the final snapshot `dad115e2…` passed all 93 discovered suites
(11,047 checks, 0 failed; 8 exit-code-only suites rc 0), static / diff / compileall clean,
and the 04516 output check passed all seven items. The real statement remains NOT verified
(the 18-item register in `../fire_ila_verification_20261015/STATEMENT_ISSUE_REGISTER.md` is
unchanged). The proposed retest and its cap are in the hand-over message; nothing was run.
