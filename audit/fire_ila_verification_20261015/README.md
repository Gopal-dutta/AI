# Fire ILA — focused verification and handover (2026-10-15)

Scope: verification only. No production code was changed, no case storage cleared, no
paid provider or network call made, no live claim regenerated, no commit or push.
Every render below is OFFLINE (provider and socket edges poisoned) and reads case 04516
read-only. The mtimes of `ILA.json` / `ILA.narrative.json` are unchanged (2026-10-14).

**Privacy:** the folder holds real-case content (`before_04516/`, `after_04516/`, `png/`,
`private_real_case_statement_ocr_pages.txt`, `stored_statement_record.txt`). Keep it local;
do not commit it.

## Index

| Requested evidence | File(s) |
|---|---|
| Latest offline Fire ILA PDF + DOCX (working tree) | `after_04516/fa32…/AKG_ILA_26-27_04516.pdf`, `after_04516/bdc8…/AKG_ILA_26-27_04516.docx`, `after_04516/model.json` |
| Before: live PDF of 14-10 + HEAD-code render of the same saved data | `before_04516/LIVE_2026-10-14_AKG_ILA_26-27_04516.pdf`, `before_04516/head_code_render/` |
| Page images (PDF, and DOCX as laid out by Word) | `png/` |
| Final code diff | `final_code_tracked.diff`, `final_code_untracked_new_files.diff`, `final_code_diffstat.txt` (28 tracked files, +3,264 / −795, plus 3 new files) |
| Consolidated validation record | `VALIDATION_RECONCILIATION.md`, `full_run_result.json`, `full_run.log`, `snapshot_*.json` |
| ALL-CAPS / spacing before–after | `CASING_AND_SPACING.md`, `spacing_check.py`, `justify_cells.py`, `justify_cells_before_after.txt` |
| API precedence (claim no., policy period) | `API_PRECEDENCE.md`, `api_precedence_probe.py`, `api_precedence_probe_output.json` |
| Statement section + every unresolved issue | `STATEMENT_ISSUE_REGISTER.md`, PDF p4–5 / DOCX p4–5 of the after render |
| Synthetic Fire ILA (draft vs approved statement) from the implementation session | `synthetic_visual_prev_session/` (rendered 10:26, after the last code edit at 10:08) |
| Scripts to reproduce | `recompose_04516.py`, `recompose_04516_code_root.py`, `extract_text.py`, `raster.py`, `docx_to_pdf_word.py`, `snapshot_hash.py` |

## Findings

1. **Validation:** a fresh, uninterrupted full run on one hashed snapshot gives 92 / 92
   suites, 10,915 checks, 0 failed, compileall clean. The earlier aggregate is withdrawn: it
   could not be tied to the final source.
2. **Confirmed fixed on 04516 (before → after):**
   - Statement of Eyewitness restored, with the draft label before Quote.
   - Two E-Rikshaw rows (11 → 13 rows); the wire-clip quantity is no longer polluted by a
     group heading.
   - The ESTIMATED LOSS / INITIAL ESTIMATE rows are removed; Claim Details end LOSS CLAIMED
     (Requires confirmation) + PROVISION AMOUNT.
   - Insured's Claim is one sentence.
   - The excess-inventory row is removed, and the excess is conditional.
   - Preamble mail date 04-10 → 05-10 (the appointment mail's own date, not the intimation
     date).
   - Unsupported "accidental" and "absence of fire service report" sentences removed.
   - Place / occupancy purview now leave the match open instead of asserting it.
3. **NOT fixed: ALL-CAPS inside prose.** The Observations address
   ("A/C NO- 508/2, AT- ARA BUXAR ROAD …") and "NISHANT KUMAR NIRAJ trading as PRATYUSH
   TRADERS" print identically before and after. By design, `style_prose` restyles only whole
   sentences that are at least 70% upper case. The earlier `FIRE_TEXT_NORMALIZATION = PASS`
   does not hold on the real case.
4. **Spacing:** zero structural causes of giant gaps in either DOCX. The remaining visible
   stretch is ordinary full justification on a few lines, the same in PDF and Word.
5. **API precedence: NOT met in conflict cases** (latent on 04516, where the sources agree):
   - When a correspondence claim number disagrees with the API, the field prints "To Be
     Filled By User" and the Builder field is blanked.
   - A schedule period replaces the API period, which survives only in provenance.
   - Policy type follows the same pattern.
   - These behaviours are asserted by `test_claim_resolution.py` C1–C3 and
     `test_policy_particulars.py` P1.
6. **Statement:** the real translation is unverified (18 issues, none corrected by guess).
   New defect: "reached the site within 5–10 minutes" is attributed to "the written statement
   on record", which says "5 to 3". No document records 5–10. Causes:
   - `_fire_attribution` compares words only, never figures.
   - `verified_statement` lets an `UNACCOUNTED` statement support attributed clauses.
7. **Other residual presentation items on 04516** (source-driven):
   - OCR item names "& Scooty £4" / "& Scooty (loader)" (the narrative reads "E-Scooty E4").
   - The quantity unit is normalised to "1 Pcs" (source "1 PC").
   - "Damage Acceserios" is printed as the source spells it.

## Word sign-off pagination (recorded limitation)

- **PDF:** a short last section travels with the sign-off (`_SIGNOFF_TIE_MAX_MM` = 75), so
  the signature never lands alone. On 04516 the after PDF ends on p7 with STATUS and the
  sign-off together.
- **DOCX:** by design, no section is tied to the sign-off; Word lays the page out itself, and
  a tie used to move whole sections. The sign-off block keeps itself whole only.
  - On 04516, Word gives 8 pages, and page 8 carries the tail of PROVISION AMOUNT + STATUS +
    the sign-off, so it is not alone here.
  - On another case's content length it can land alone on the last page. That is an
    accepted, disclosed limitation, not a fix.
  - PDF (7 pages) and DOCX (8 pages) paginate differently.

## Minimum remaining scope (each needs separate approval)

**Code, offline, zero cost — before any paid run:**

- **C1:** Decide the API-display rule. If adopted, change `claim_resolution` /
  `report_claim_no` (incl. the Builder blanking and override order),
  `apply_policy_identity` and `report_policy_type` together. Update the named tests to the
  new contract, and update CLAUDE.md §5.10 / §6.7.
- **C2:** Natural-case restyling of a shouting address / name SEGMENT inside model prose,
  keeping identifiers and acronyms. Add a real-shape regression from the 04516 sentence.
- **C3:** Testimony attribution must compare figures and quantities: a figure the statement
  does not state is never attributed to it. `verified_statement` must exclude `UNACCOUNTED`
  (or decide explicitly and update its contract).
- **C4 (optional):** unit display "1 Pcs" → singular; OCR noise in item names follows the
  same rule as `spec_is_ocr_noise`.

**Controlled retest (paid; Fire 04516 only, after C1–C3):**

- **R1:** An explicit narrative regeneration of 04516 through the new `fire-stmt-2`
  statement path. It has never run live; the stored statement record pre-dates it. One
  Fire ILA narrative + page-by-page statement transcription; no re-OCR, no re-extraction.
  Before it runs, the user must confirm the cost cap.
- **R2:** A human reads the original handwritten statement against the English and
  resolves S1–S16 (`STATEMENT_ISSUE_REGISTER.md`). Approval is given only through the
  Builder's Statement review panel.
- **R3:** The surveyor resolves the material items: the claim-bill figure (Rs. 7,29,585 read
  only from a scan, arithmetic unresolved; the statement says Rs. 9,74,135; the estimate is
  Rs. 13,00,000); peril (API Flood vs fire evidence); incident site (Pakri vs Chandwa); LOR
  status. Then a DRAFT re-render, and a review of DOCX + PDF.
