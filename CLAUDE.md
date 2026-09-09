# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

AKG AI ClaimBrain — insurance claim document intelligence. Users upload case documents (policies, JIRs, FIRs, invoices — mostly scanned PDFs), ask questions over them (RAG chat), and generate Final Survey Reports (FSR/ILA) as DOCX/PDF. FastAPI backend + Streamlit frontend. Git repository (was not one when this file was first written).

## Commands

```bat
run_backend.bat    :: uvicorn backend.main:app --port 8000 --reload (uses venv\Scripts\python.exe)
run_frontend.bat   :: streamlit run frontend/app.py --port 8501
```

Always use the project venv: `venv\Scripts\python.exe`. Frontend talks to backend at `http://localhost:8000/api`.

No pytest setup. Assert-based guards live in `tools/test_plan_guards.py` (**54 guards** — P0-P12 from item 29, the U-pass from item 35, and the V-pass from item 36: SI payload integrity, OCR cache keying, page windows + overlap, oversized-page split, extraction digest, cached field menu, cache clearing, duplicate calls, chat provenance, stale vectors, policy-particulars completeness, LLM telemetry) and `tools/test_report_spec.py` (100 checks — API precedence, narrative separation, ILA/FSR presentation, SI classification — items 30/31/33). **Both are green as of 2026-09-05; run BOTH** after touching extraction, schema, policy, persistence, the renderers or the frontend package. Other ad-hoc driver scripts live in `tools/` (e.g. `tools/test_full_workflow.py`, `tools/run_generate_report.py`, `tools/run_render_pdf.py`) and run directly: `venv\Scripts\python.exe tools\<script>.py` from the project root. Sample input cases for testing live in `Cases/`.

All configuration is in `.env` at the project root (loaded via `backend/env_loader.py` → `load_project_env()`, called at the top of most modules). Key switches: `LLM_MODE=cloud|local`, `USE_REPO_PIPELINE`, `OCR_ENGINE`/`OCR_CLOUD_PROVIDER` (Sarvam), `QDRANT_MODE`.

## Architecture

Pipeline: upload → OCR → chunk/embed → Qdrant → (RAG chat | report generation).

- **`backend/llm/router.py`** — single LLM entry point for the whole backend. `LLM_MODE=cloud` routes to a cloud provider picked by `CLOUD_LLM_PROVIDER` (**`openai`, the default** — `OPENAI_FAST_MODEL` (gpt-5.4-mini) for `task="chunk"/"fast"/"classify"`, `OPENAI_DEEP_MODEL` (gpt-5.5) for `"deep"/"summary"`; `anthropic` keeps the old Haiku/Sonnet routing); `LLM_MODE=local` routes to Ollama. `_cloud_complete()` is the dispatcher — every caller keeps using `complete()`/`cached_complete()` unchanged. `cached_complete()` sends the document bundle as a `cache_control` system block — Anthropic prompt caching is the main cost lever; keep multi-call flows reusing the same `cache_context`.
- **`backend/ocr/engine.py`** — layered OCR: pdfplumber (digital PDFs) first, then doctr/tesseract for scans; LLM cleanup only below a confidence threshold. `backend/ocr/sarvam_ocr.py` is the cloud OCR path. Results cached in `storage/ocr_cache/` keyed by file hash — delete the cache entry to force re-OCR.
- **`backend/rag/ingestion.py`** — per-session ingestion into Qdrant (`backend/vectordb/qdrant_manager.py`, local storage in `storage/vector_db/`, one collection per session/case ID like `AKG_DL_26-27_00640`).
- **`backend/rag/query_engine.py` + `hybrid_retrieval.py`** — chat QnA: hybrid regex+vector retrieval with optional reranker.

### Report generation — two pipelines

`USE_REPO_PIPELINE` selects the new repo pipeline (current direction) over the legacy one:

- **Legacy**: `backend/rag/report_prefetch.py` (~5,400 lines of regex extraction). Being replaced; avoid extending it. IMPORTANT: it is NOT bypassed — `precompute_report_assets` is still the entry point, ~2,000 lines of regex run first and populate `fields`, and the repo pipeline runs AFTER them (line ~4374) filling blanks and overriding non-protected sources. Insurer-specific patterns were removed in item 29 / P1-2.
- **Repo pipeline**: `doc_repo.py` builds a per-session structured "repo" (one cheap Haiku call per document returns strict JSON of values that literally appear in that document, tagged with source filename; persisted in `storage/doc_repo/`) → `repo_fill.py` copies exact fields verbatim with **no AI** → `repo_narrative.py` has Sonnet write only narrative sections.

**Field priority chain (core rule — do not violate):** Website API fields (`_api_fields.json`) > user manual edits > repo filler > field cache (`storage/field_cache/`) > field memory > AI narrative. NOTE: the repo filler DOES override the field cache — `repo_fill._PROTECTED` is only {website_api, api, manual}. That is deliberate (it is what unsticks a stale cached value after an OCR fix); an earlier version of this line had cache above repo and was wrong. See item 29 / P0-3. Exact fields (dates, amounts, sum insured, item lines, policy clauses) must never be AI-generated; every value carries provenance (`prov[field] = {"source": ...}`). Conflicting amounts across documents go to `fields["_amount_discrepancies"]` and the narrative states both as "to be reconciled".

Report schema/sections are defined in `backend/rag/report_schema.py` and must match the structure of `Cases/ILA FORMAT FOR SOFTWARE.docx`. Rendering uses `storage/company_templates/report_detailed.jinja2` plus header/footer/stamp images at the project root; output lands in `storage/generated_reports/`.

- **`backend/api/`** — exactly 7 routers, all mounted under `/api` (verified in `backend/main.py:14-15,41-47`): upload, query, report, health, overrides, photos, case_api. **There is no `backend/api/report_prefetch.py` — it was deleted 2026-09-02 (item 29 / P0-7).** The prefetch module is and always was `backend/rag/report_prefetch.py`; if you see a reference to an `api/` one anywhere, it is stale documentation.
- **`backend/db/`** — SQLite: chat history (`storage/chat.db`), report jobs, user overrides. Insurer-specific field overrides in `backend/data/insurer_overrides.json` + user overrides API.
- **`frontend/`** — Streamlit UI, a PACKAGE since item 35 (`app.py` is 46 lines: config, state, theme, sidebar, router). `services/` is the only code that talks to the backend, `views/report/` holds the wizard + tabbed workspace, `views/chat.py` the Q&A page. Report-builder state still lives in the `rb_*` session-state keys. The old 2,553-line single file is described by item 34; item 35.4 has the new map.

### Directory cautions

- `code/` — dated zip backups plus one extracted old snapshot. Never edit these; the live code is top-level `backend/` and `frontend/`.
- `storage/` — runtime data (uploads, caches, vector DB, generated reports). Safe to inspect, don't hand-edit.
- `.env` and `API KEYS.txt` contain real API keys.

## Current Progress (temporary — remove when format work ships)

*As of 2026-07-20. Superseded by items 29 and 30 — read those first.*

**Current focus: report format fixes, user dictates one change at a time.** Working pattern: locate render point in `backend/api/report.py` (PDF path ~lines 1400-2750, DOCX path ~2850-3600 — line numbers drift as edits land), apply to BOTH renderers in tandem, `py_compile` check, verify by regenerating a report. Mostly render-only edits; scope has now widened to narrative-prompt tweaks in `backend/rag/repo_narrative.py` when the user asks for content length/shape changes (item 7) — still never touch exact-field extraction or the priority chain.

Format structure recap: Engineering has 3 sub-types (Solar / WTG / Erection) that share every section; only "4. PROJECT DETAILS" fields differ (`SECTION_PROJECT_SOLAR/_WTG/_ERECTION` in `backend/rag/report_schema.py`). ILA vs FSR: identical up to Occurrence of Loss & Observations; ILA ends with Policy Particulars, FSR adds adequacy etc. add-on fields.

**Active files this work stream:**
- `backend/api/report.py` — main file. Shared helpers near top: `_gc` (~line 361), `_gl` (~366), `_wrap_address_lines` (~374), `_compose_preamble_paras` (~503). Amount formatting: `_fmt_inr` (~691, strips currency prefix), `_AMOUNT_KEYS` + `_rs` (~710-722, "Rs. " prefixer), `_apply_fmt` (~726, single choke point for field normalization — runs once before `_build_report`, both renderers consume the result; NOTE it does NOT run on the saved-JSON re-render path — render-time transforms belong in `_v2_regroup` or the renderers). `_split_loss_spec` + `_LOSS_SPEC_HDR_RE` (next to `_rs`, item 17). PDF: main table widths `COL1 = 62*mm` (~1540), 2-col row loop in `_render_section` (~1980-2115), page-1 header ~1600-1650, running header `_on_later_pages`, preamble `_v2_prose_box` (~2250). DOCX: section tables `_add_main_table` (~3236, ends with autofit-off + fixed 6.2/12.4cm cell widths — item 9), `_data_row` (~3191), `_bullet_hang` (~3181), page-1 header ~3490-3540, running header `_setup_later_section`, preamble `_preamble_section_docx` (~3400). Line numbers drift as edits land.
- `backend/rag/repo_narrative.py` — narrative prompt builders (`_p_preamble`, `_p_cause`, `_p_incident`, `_p_observations` ~lines 215-345, `_p_project_desc` ~349) + post-processors (`_clean_out`, `_bulletize`, `_flatten_para`) + `_depth_suffix` (ILA vs FSR length). Edited for items 7, 10 and 16 (`_p_page1_brief` ~332, `_p_preamble` ~283).
- `backend/rag/report_schema.py` — section/field definitions (read-only so far).
- `backend/api/case_api.py` — website API integration (base URL + field mapping); edited 2026-07-20 (item 11).
- Verify against `Cases/ILA FORMAT FOR SOFTWARE.docx`; output in `storage/generated_reports/`.

**Done — format fixes (2026-07-17/18), all compile-checked. Items 2-6 verified on a SYNTHETIC smoke render** (built a minimal report dict and called `_render_pdf`/`_render_docx` directly — no LLM cost; smoke outputs deleted afterwards). Item 1 unverified (synthetic data had no dotted labels); re-check all on next REAL generation:
1. Field-heading dot removal — `_gl()` strips leading bullets (`• ➤ ● - *` etc.) from left-column field labels at every label render point in both paths (main 2-col rows, nested sum-insured/spec tables, Policy Purview, custom-field boxes, observation labels). Value-cell bullets untouched. Dot came from data/label overrides, not code.
2. Pages 2+ running header — ref no. / page no. / date moved ABOVE the header rule. PDF: `_on_later_pages` row 2 at −19.5mm, rule at −22mm. DOCX: `_setup_later_section` rule border moved row 0 → row 1 bottom.
3. Ref line alignment — page-1 Ref/Without Prejudice/Date table zero left/right padding (PDF `rt` TableStyle; DOCX `w:tcMar` on cells) so "Ref:" flush with Insurer Claim No. + addressee lines.
4. Address comma-wrap — `_wrap_address_lines()`: max `_ADDR_WRAP_LEN`=55 chars/line, breaks only at commas, greedy pack, every line ends with comma except last; over-long single segment left whole. Applied to insurer addressee block (PDF + DOCX header) and insured/insurer field values (PDF 2-col rows + DOCX `_data_row`) — address lines only, name line stays bold on top. These values now left-aligned, not justified (breaks are deliberate).
5. Line spacing 1.0 everywhere (Preamble, About the Insured, Occurrence/Observations, all multi-paragraph/bullet field values). DOCX: one line right after `doc = Document()` — `doc.styles["Normal"].paragraph_format.line_spacing = 1.0` (nothing per-paragraph sets line_spacing, so Normal cascades to whole document). PDF: `S` style dict leadings changed to fontSize×1.2 — 10pt styles (`body lbl val val_just val_just_bullet obsb obsb_bullet sign`) 14/15 → 12; 9pt nested-table styles (`nth ntl ntv ntv_just`) 13 → 11. `spaceAfter` values (paragraph gaps) untouched.
6. Hanging-indent/justify fix (v23) — wrap lines now start exactly under the first content character:
   - PDF bullets: `_bullet_para()` helper (right after `S` dict, ~1577) strips the leading `➤`/`•` and passes it as reportlab `bulletText` — bullet drawn at x=0, ALL text lines at `leftIndent` (9pt), so wraps align perfectly (old ±9pt hanging indent never matched glyph width: "• "=6pt, "➤ "=11.67pt). Styles `obsb_bullet`/`val_just_bullet`: `firstLineIndent` −9 → 0. Used at all 5 live PDF bullet sites (Section-2 bullet policy fields multi+single, Policy Purview, `_v2_prose_box`, observations loop). Non-bullet lines fall through to a plain style.
   - DOCX bullets: `_bullet_hang(p, text, indent_cm)` helper (right after `_write_rich`) sets hanging indent AND a tab stop equal to the indent, converting `"• "` → `"•\t"` (python-docx turns `\t` into `<w:tab/>`), so first-line content and wraps both start at the tab stop. Applied at all 4 DOCX bullet sites (`_data_row` 0.5cm, policy-purview + `_obs_section` 0.4cm, photo/annexure cell loop 0.5cm).
   - Regarding DOCX: was `left_indent=Cm(1.4)` hanging but label "Regarding: " is ~1.79cm wide → wraps started under the "d". Now JUSTIFY + 1.9cm hanging + tab stop 1.9cm + run `"Regarding:\t"`. (PDF Regarding already correct — 2-col table, 18mm label col, justified.)
7. Preamble multi-paragraph + Cause of Loss summary (2026-07-17, compile-checked, UNVERIFIED — needs a real regeneration; existing cached narratives stay in old shape until regenerated):
   - Preamble: `repo_narrative.py` `_p_preamble` now asks for 2-4 short paragraphs (2-4 sentences each, blank-line separated), first one still continuing the standard "During our inspection, we held detailed discussions..." opening mid-sentence. `report.py` `_compose_preamble_paras` splits the AI text on `\n+` — first chunk glued to the standard opener as p2, remaining chunks appended as extra paragraphs. No renderer edits needed (both preamble renderers already iterate a paragraph list; line spacing 1.0 already global).
   - Cause of Loss: `_p_cause` hard-capped to 5-6 sentences / ~110 words (~6-7 printed lines), essentials only (root cause, brief mechanism, key evidence, sudden/accidental). Removed its `_depth_suffix(depth, "para")` — the FSR suffix demanded 9-13 rich sentences, conflicting with the cap — so FSR also gets the short version. `_flatten_para` post-processor unchanged (still one flowing paragraph).
8. "Rs." auto-prefix on amount fields (2026-07-18, compile-checked + unit-checked, needs render verify) — `report.py`: `_rs()` helper next to `_AMOUNT_KEYS` prefixes "Rs. " only when value is a bare amount (`_PURE_AMT_RE`: digits/commas, optional decimals, optional "/-"); prose like "5% of claim amount..." untouched. Applied via `_apply_fmt` (`_rs(_fmt_inr(v))`) — single choke point, both renderers get it; `_AMOUNT_KEYS` expanded with `sum_insured_item/_total/_loi/_item_first_loss`, `provision_amount`. Sec2 flat `si_ai_row_*` values also prefixed at build. Nested SI tables stay plain numbers on purpose — header column already says "Sum Insured (Rs.)" and both renderers re-strip via `_fmt_inr` (PDF ai-rows path now also runs `_fmt_inr` to kill double-Rs from source data). Deliberately skipped: user-added custom fields with numeric values (could be counts/capacities) — add only if user asks.
9. Label/value divider uniform across sections (2026-07-18, verified on synthetic smoke render — DOCX cell widths asserted uniform, smoke outputs deleted). Root cause was DOCX-only: `_add_main_table` tables had Word autofit on, so Word resized the label column per section from content (Insured Details narrow, Policy Particulars wide, Loss Details narrow again). Fix at end of `_add_main_table` (before the source-documents line): `table.autofit = False` + per-cell widths `Cm(6.2)/Cm(12.4)` on every 2-col data row (merged header row skipped). PDF needed nothing — every section already uses fixed `COL1 = 62*mm` (~line 1540), same 6.2cm divider. All DOCX section tables (incl. custom sections at ~3825) route through `_add_main_table`, so one fix covers all. Nested SI/spec inner tables untouched (their own dividers inside the value column, not the main one).
10. Project Details paragraph scope (2026-07-18, prompt-only, compile-checked, UNVERIFIED — needs real narrative regeneration): `repo_narrative.py` `_p_project_desc` (~line 349) now allows one opening sentence about the insured and hard-forbids loss/incident/damage/FIR/claim/survey/inspection content — AI was mixing loss details into the project paragraph. No renderer change.
11. Website API base URL change (2026-07-20, VERIFIED live): `backend/api/case_api.py:25` default `AKG_API_BASE` changed from dead internal IP `http://172.16.16.15:8081` to `http://akg1.itinfras.in` (with `.rstrip("/")`). No `AKG_WEBSITE_API` entry in `.env`, so the code default is what runs; env var still overrides. Verified: `/api/dashboard/cases` 200 (2058 cases), `/api/case/summary/1` 200, and full `_resolve_case_id` → `_fetch_case_summary` flow via venv python. Case fetch in UI works again.
12. **PDF-only left-margin alignment (2026-07-20, VERIFIED on real 25-26/00517 re-render).** Root cause: `Frame(...)` default `leftPadding=6/rightPadding=6` pushed plain paragraphs to x=40pt while full-width tables (`W = 186mm` = exactly the frame box) got re-centred back to x=34pt — so "Ref:" and the Regarding table sat 6pt left of "Insurer Claim No." / the insurer addressee block. Fix: `leftPadding=0, rightPadding=0` on BOTH `frame_first` and `frame_later` (~line 1519). Everything now flush at x=34pt. DOCX was already correct — do not touch it.
13. **Bullet hanging indent — remaining PDF sites (2026-07-20, VERIFIED).** Item 6 fixed 5 bullet sites; two more still joined bullets with `<br/>` inside ONE Paragraph, so wraps started under the dot: (a) `_nested_spec` `item_description` rows (this is the "Affected Items Name and Specification" cell), (b) the generic long-value `else` branch of the 2-col row loop. Both now stack one `_bullet_para()` per line in a borderless sub-table. New style `S["ntv_bullet"]` (9pt, leftIndent 8, firstLineIndent 0) added next to `ntv_just`. Generic branch triggers on `>= 2` lines starting with `•`/`➤` — key-agnostic, so any future bulleted field is covered.
14. **Devanagari black boxes in PDF (2026-07-20, VERIFIED).** Times-Roman has no Devanagari glyphs so Hindi OCR text (e.g. "Copper bus-bar plates (कॉपर की पतियां)") printed as tofu; DOCX was fine. Added `_register_dev_font()` + `_dev_font_wrap()` near the top of `report.py`: registers `C:\Windows\Fonts\Nirmala.ttc` (subfontIndex 0) as `AKGDev`, falls back to `mangal.ttf` then `storage/fonts/NotoSansDevanagari-Regular.ttf`, and wraps every Devanagari run in `<font name="AKGDev">`. Hooked into the `_decorate()` return — one choke point, PDF-only (DOCX never calls `_decorate`). No font found = silent no-op. Nirmala's shaping renders conjuncts/matras correctly.
15. **ALL-CAPS location fields (2026-07-20, VERIFIED).** "Place Held At" / "Project Location" / "Location of Loss" stayed shouting. Two causes, both fixed at the root: (a) `_CAPS_KEYS` was missing `place_held_at` (it had a typo'd `place_held`), `erection_project_location`, `solar_risk_location`, `solar_project_location`, `wtg_location`, `wtg_project_location`, `risk_location` — all added; (b) the website API supplies these values with `\xa0` non-breaking spaces, so `_smart_caps`'s `ln.split(" ")` saw the whole line as one "word" containing digits and skipped it — and PDF/DOCX could not word-wrap or comma-split them either. `_gc()` now normalises `\xa0` → space and `_GC` strips `\xad` soft hyphens (shared cleaner, so both renderers benefit); `_smart_caps` splits on `re.split(r"(\s+)")` instead.
16. **Page-1 brief + Preamble content rules (2026-07-21, prompt-only, compile-checked, UNVERIFIED — needs real narrative REgeneration; cached narratives keep old shape):** `repo_narrative.py` only, no renderer edits.
   - `_p_page1_brief` (paragraph under Regarding): added hard bans — no document-attribution phrases ("as per JIR/Policy/FIR/invoice/<any doc>"; state facts directly) and no monetary figures at all (no loss amount, no Rs./INR values).
   - `_p_preamble`: "2 to 4 paragraphs" → EXACTLY 2 short paragraphs (2-4 sentences each). With the standard opener para from `_compose_preamble_paras`, total printed preamble = 3 paragraphs (user requirement: 1 standard + 2 AI). Per-paragraph content spec (modelled on the good elements of the 26-27/00960 preamble): P1 = what we saw during inspection (walkthrough, condition, statements) + photographs taken with HOW and WHICH places/items + one brief project sentence; P2 = documents collected at site with annexure citations and what each establishes + brief affected-items mention (names only) + closing submission line. Hard ban on loss amount / any monetary figure. Line spacing 1.0 already global from item 5 — no renderer edit needed.
   - `_depth_suffix` preamble branch: "2-3 full paragraphs" → exactly 2, plus explicit no-amount override (the common FSR suffix says "weave amounts in" — preamble branch now overrides that).

17. **"Loss Items Specifications" restructure (2026-07-21, PDF VERIFIED on real 960 re-render; DOCX code-done but UNVERIFIED — file was locked open in Word).** In the affected-items text, the "Loss Items Specifications:" bullet is now a BOLD parent bullet and the semicolon-joined spec line after it is split into one child bullet per spec (deeper indent), instead of one long ";"-separated paragraph. Implementation:
   - `report.py` `_split_loss_spec()` (module level, next to `_rs`): transforms the text — heading line → `• <b>Loss Items Specifications:</b>`, each following bullet's ";"-parts → `◦ `-prefixed child lines. Applied at TWO points: `_v2_regroup` `spec_val` (shared by both renderers, covers `affected_items_specification` on fresh generations AND re-renders) and PDF `_nested_spec` for `item_description`.
   - `_RICH_KEYS` += `affected_items_specification` (so the `<b>` renders in both paths).
   - PDF `_bullet_para`: leading `◦` → child bullet, derived sub-style (leftIndent +10, bulletIndent = parent leftIndent, cached in `_SUB_BULLET_STYLES`), drawn as `•` (WinAnsi Times has no ◦ glyph). Generic 2-col bullet detection now includes `◦`.
   - DOCX `_bullet_hang` accepts `◦`; `_data_row` passes indent 1.0cm for `◦` lines vs 0.5cm for parents.
   - **Gotcha that bit us:** `_gc()`'s `_dotify` normalized ◦ to • (it was in `_BULLET_ALTS`), flattening children back to parent level. ◦ removed from `_BULLET_ALTS` — it is now a reserved child-marker that must survive `_gc`. Any OCR-sourced ◦ now renders as a child bullet instead of being normalized; acceptable.
   - Line/paragraph spacing in these bullets was already 1.0 (item 5: PDF leadings fontSize×1.2, DOCX Normal line_spacing + space_after 0 in `_data_row`) — no change needed.

18. **Report-spec compliance pass (2026-07-23, from `C:\Users\hp\Desktop\Guidelines for Report.docx`).** Render-time parts VERIFIED on real 26-27/00960 FSR-Erection re-render (PDF + DOCX); prompt-side parts compile-checked, UNVERIFIED until a real narrative REgeneration:
   - **Rule 1 (FSR word ban), render-time:** `report.py` `_fsr_scrub()` (next to `_split_loss_spec`) — swaps "Interim Loss Advice"/bare "ILA" → "Final Survey Report", drops sentences mentioning "Letter of Requirements"/"LOR". Applied when report_type==FSR at: `_v2_regroup.row()` (all section values), `_compose_preamble_paras`, `_compose_page1_brief`, and both obs renderers (PDF `_add_obs`/ned/oaf; DOCX `_obs_section`). Covers cached ILA narratives reused for FSR. Prompt-side: `_global_rules(depth)` in `repo_narrative.py` appends `_FSR_RULES` for depth="fsr".
   - **Rule 2 (EAR commissioning validation), render-time, deterministic (no AI):** `report.py` `_ear_claim_note(raw, report_type, sub_type)` + `_parse_dmy`/`_dates_in`. FSR only, EAR policy (regex on type_of_policy) or Erection sub_type. Logic: loss after policy end → NO CLAIM; commissioning within period and ≤ loss date → NO CLAIM; commissioning after policy end → claim admissible; no data / ambiguous (e.g. commissioning before period start, loss before commissioning) → silent "" (surveyor decides). Appended BOLD (`<b>`) as LAST point of Observation and Findings at both obs render sites. Commissioning key picked BY sub_type (erection never reads solar/wtg keys — cross-subtype garbage seen in real 00960 data). Schema: `erection_commissioning_date` FieldDef added to `SECTION_PROJECT_ERECTION` (rule could never fire on erection cases before; existing repos need re-extraction to pick it up).
   - **Preamble restructure (spec: exactly 2 paras):** `_compose_preamble_paras(raw, report_type)` — P1 = deterministic certification "This is to certify that, at the request of {insurer}, on {date_of_survey} we held a survey at ... in respect of the reported loss stated to have occurred on {dol}." P2 = AI context para (legacy mid-sentence cached narratives get the old discussion opener re-attached; multi-para AI flattened to one) + standard closing appended AT RENDER: "...we here-below present our Interim Loss Advice." / "...Final Survey Report." (report-type-correct even for cached narratives; any AI-written submission line regex-stripped first). Both call sites (PDF `_v2_prose_box`, DOCX `_preamble_section_docx`) pass report_type now.
   - **Prompt rewrites (`repo_narrative.py`), all UNVERIFIED until regeneration:** `_NO_AMOUNT_RULE` (no monetary figures, no "as per JIR/<doc>" attribution) injected into incident/cause/nature/observations/preamble/about; `_p_incident` + `_p_observations` now 4-5 / 5-6 SHORT PARAGRAPHS (not bullets) with new `_para_block` post-processor (was `_bulletize`); `_p_cause` 6-7 sentences ~130 words cautious phrasing; `_p_nature` physical-only, discrepancy noted WITHOUT figures; `_p_preamble` = ONE short context para, no doc names ("various documents received from the Insured"), no annexures (gets `facts_preamble` without annexure rule), closing line left to renderer; `_p_page1_brief` bans doc names; `_p_about` 1-2 short paras no figures/policy terms; `_p_project_desc` names principal+contractor. `_facts_block(slim=True)` drops `md_intimated_loss` and gives figure-free discrepancy note. `_depth_suffix`: amounts removed, "paras" kind added, preamble branch returns "".
   - Unit checks in scratchpad `spec_unit.py` (date parse, scrub, EAR branches, preamble compose) all pass; obs paragraph output confirmed rendering fine via existing line-based renderers (non-bullet lines fall through to plain justified styles in both).

19. **Uniform date format dd-mm-yyyy (2026-08-24, VERIFIED on real 26-27/00653 FSR re-render, PDF + DOCX).** Source data mixed `yyyy-mm-dd`, `dd/mm/yyyy`, `1.6.24` and `12 May 2025`. `report.py` `_norm_dates(s)` (defined right above `_gc`, ~line 366) rewrites every recognisable date token to `dd-mm-yyyy`; `_DATE_TOKEN_RE` covers 4 shapes (yyyy-mm-dd, dd-mm-yy(yy), "12 May 2025"/"12-May-2025", "May 12, 2025"), each candidate validated through `datetime.date(...)` so non-dates (policy numbers like `3001/12/2024/1234`, case refs `26-27/00640`, ratios `50/50`) are returned untouched. Hooked at three shared choke points so section fields, narrative prose and observations all normalise: `_gc()` (wraps its return), PDF `_decorate()` and DOCX `_write_rich()` (both wrap the `_ANNEX_TAG_RE` strip), plus `_compose_regarding_v2()` return — the Regarding line goes straight into a Paragraph without `_decorate`, so it needed its own call. `generated_at` / header date `strftime` changed `%d/%m/%Y` -> `%d-%m-%Y`. Works on re-renders too (render-time, not `_apply_fmt`). `_FIG_RE` date bolding still matches the new form. Unit checks: scratchpad `t_dates.py`.

20. **Affected Items field: narrative moved to Section 8, spec cleaned, real bold (2026-08-24, VERIFIED on real 26-27/02569 ILA re-render, PDF + DOCX; no regression on 00653 FSR / 02548 ILA).** Three fixes in `report.py`, all render-time so they apply to fresh generations AND re-renders, every case, both report types.
   - **Narrative out of Loss Details, into Section 8.** `_split_desc_narrative(v)` returns `(narrative, specification)`: everything after a bare `Description:` label is narrative, everything under a `Loss Items Specifications:` heading is spec (`seen_hdr` latch — once the heading is seen nothing flips back), and before the heading an over-long bullet (`_NARR_BULLET_LEN` = 180 chars) that carries no spec key (`_SPEC_KEY_RE`: quantity/rate/amount/make-model/serial/size/capacity/rating/length) is treated as narrative. `_affected_items_raw(raw)` reproduces the old precedence (`affected_items_specification` else `item_description`/`affected_item_spec`); `_desc_narrative(raw)` returns just the narrative half. Loss Details (`_v2_regroup`) now builds `spec_val` from the SPEC half only (item name prepended when it is not already there) — the old `nm + "\n\nDescription:\n" + ds` glue is gone. The narrative is appended to **Observation and Findings** at BOTH obs render sites (PDF `oaf` ~line 2900, DOCX `_oaf_d` in `_obs_section`), inserted AFTER the `_fsr_scrub` call and BEFORE the EAR note so the EAR claim/no-claim line stays last; the narrative itself is `_fsr_scrub`ed for FSR. Same for the PDF `_nested_spec` `item_description` row.
   - **Spec text cleaned.** `_clean_spec_text(v)` runs right after `_split_loss_spec` at both spec sites. Drops document attribution and filler: `_SPEC_PAREN_RE` removes any parenthetical containing as per / annexure / JIR / FIR / not stated / not available / not mentioned / not provided / not specified / document(s) / invoice(s) / statement / report; `_SPEC_ASPER_RE` removes a bare trailing `as per ...` clause; `_SPEC_DROP_RE` deletes the WHOLE line for `not stated|not available|not mentioned|not provided|not specified|not known`, `subject to`, `megger`, `quantification`, `referred in (the) JIR/FIR`, `to be reconciled|ascertained|confirmed|verified` (a line is retried after paren-stripping first, so `Cables — Qty 100 m (as per preliminary loss statement)` survives as `Cables — Quantity: 100 metres` while `make/model: not stated in documents` is dropped entirely). A label left with no value (`make/model:`) is dropped; a `Loss Items Specifications:` heading whose children were all dropped is dropped too. Result: name + `Quantity: … / rate: … / amount: …` only.
   - **`<b>` rendered as real bold in DOCX.** `_write_rich` previously bolded only Annexure/figure regex hits, so the `<b>…</b>` that `_split_loss_spec` emits printed as literal tags in Word (PDF was fine — reportlab parses the markup). It now splits on `re.split(r"(<b>.*?</b>)", s)` first, emits tagged chunks as bold runs with the tags stripped, and recurses on the plain chunks for the existing Annexure/figure bolding. One choke point, so every `_RICH_KEYS`/bold field in the DOCX benefits.
   - Unit checks: scratchpad `t_spec.py` (split, clean, header-drop, no-Description fallback, pass-through). Verified on the real 02569 re-render: 0 literal `<b>` in PDF and DOCX, `Loss Items Specifications:` is a real bold run, spec block free of doc references, narrative paragraph present exactly once inside Observation and Findings.

21. **SUPERSEDED IN PART BY ITEM 30 — the body size is now `REPORT_FONT_PT = 11`
    (both report types), and `REPORT_FONT` is whatever the running `.env`/font
    install resolves to (real renders currently report Bookman Old Style, not
    Calibri). Line spacing 1.5 and paragraph space 6pt are unchanged, and the
    Sum Insured table carries its own `SI_FONT_PT = 9`. Everything else below
    still holds.**
    **Global typography: Calibri 12 / 1.5 spacing / equal margins / full-bleed banners (2026-08-24, VERIFIED on real re-renders of 26-27/02569 ILA, 00653 FSR, 02548 ILA — PDF checked with `fitz`, DOCX converted to PDF with Word COM and read back).** One source of truth at the top of `report.py`, consumed by BOTH renderers:
   ```python
   REPORT_FONT = "Calibri"; REPORT_FONT_PT = 12; REPORT_LINE_SPACING = 1.5
   REPORT_PARA_SPACE_PT = 6; REPORT_MARGIN_CM = 1.2
   HEADER_BANNER_H_CM = None; FOOTER_BANNER_H_CM = None   # None = true aspect at full width
   ```
   - **PDF font:** `_register_report_font()` (next to `_register_dev_font`) registers `calibri/calibrib/calibrii/calibriz.ttf` from `C:\Windows\Fonts` (or `storage/fonts/`) as `AKGBody*` and calls `registerFontFamily`, so `<b>`/`<i>` inside a Paragraph resolve. Falls back to Times-Bold/Times-Roman when the TTFs are missing (non-Windows host) — behaviour unchanged there. `BF, NF = _register_report_font()`.
   - **PDF sizes/spacing:** a loop right after the `S` style dict sets `fontSize = REPORT_FONT_PT`, `leading = pt * 1.5`, `bulletFontName = NF` (reportlab's `bulletText` defaults to Helvetica — that is why the bullets stayed Helvetica after the first pass), `bulletFontSize = 12`, and normalises every non-zero `spaceAfter` to 6pt. Per-style indents/colour/alignment untouched. The two `canvas.setFont("Times-Bold", 9)` calls in the running header now use `BF, REPORT_FONT_PT`. The 2-pass page-number overlay uses the report font at 9pt (it sits on the dark footer band; 12pt would collide).
   - **Margins:** PDF `_left_m = _right_m = _top_m = _bot_m = REPORT_MARGIN_CM*10*mm` (was 12/12/8/18mm). `W = 186mm` still matches (210 − 12 − 12). DOCX sections all get `Cm(REPORT_MARGIN_CM)` on left/right/bottom; page-1 top is raised to the banner height, pages 2+ use 2.6cm for the running header.
   - **DOCX:** `FONT_NAME = REPORT_FONT`; `Normal` style now carries font + size + `line_spacing 1.5` + `space_after 6pt`; `_set_font` forces `Pt(REPORT_FONT_PT)` on EVERY run (the per-call `size=` argument is kept for signature compatibility but ignored — single choke point, so every run in the file is 12pt).
   - **Banners:** heights come from the tunables; `None` = full page width (21cm) at the image's true aspect, so nothing is distorted. `Header.jpeg` is 1600×542 → **7.11cm tall at full width**; `Footer.png` is 815×88 → **2.27cm**. The old PDF 25mm footer cap (which squashed the image, since `preserveAspectRatio=False`) is gone. To make a banner shorter, set e.g. `HEADER_BANNER_H_CM = 4.0` — it stays edge-to-edge and compresses vertically; a distortion-free shorter banner needs a wider source image.
   - **Page-1 footer clearance (DOCX):** the footer banner is page-anchored, so section 0 now sets `footer_distance = _fh_cm + 0.1` and `bottom_margin = _fh_cm + 1.15` — without this the body text and the "Page X of Y" line printed on top of the banner.
   - **Layout knock-ons fixed for the bigger font:** PDF Regarding label column `_LABEL_W` 18mm → 21mm ("Regarding: " is 19.8mm at Calibri-Bold 12); DOCX Regarding hanging indent/tab 1.9cm → 2.1cm; DOCX running-header table columns 6.0/6.6/6.0 → **7.0/3.1/8.5** with row 0 cells 1-2 merged so the 8.8cm company name and the 6.2cm "OUR REF No. ..." both fit on one line.
   - Verified: all three PDFs report only `Calibri`/`Calibri-Bold`/`Calibri-Italic` at 12.0 (plus the 9pt page-number overlay), banners at 21.00×7.11cm top-flush and 21.00×2.27cm bottom-flush. DOCX `Normal` = Calibri 12, line 1.5, after 6pt; sections 21×29.7cm with 1.2cm L/R/B.
   - **DOCX visual check recipe (new, no LibreOffice needed):** scratchpad `wordcheck.py` — re-renders a saved report JSON to DOCX, converts it with Word COM (`win32com.client`, `SaveAs FileFormat=17`; pywin32 is in the venv) and rasterises pages with `fitz`. If it dies with `AttributeError: Open.SaveAs`, a stale WINWORD process is holding the COM object: `powershell -c "Get-Process WINWORD | Stop-Process -Force"` and re-run.

**Verify-cheaply trick:** build a small report dict (raw_fields with insured/insurer/bullet text) in a scratch script, call `_render_pdf`/`_render_docx` directly, rasterize the PDF with `fitz` (installed in venv) and view the PNGs. Zero LLM cost. Delete the smoke outputs from `storage/generated_reports/` after.

**Re-render-cheaply trick (better than the synthetic smoke test):** `_render_pdf` / `_render_docx` take the SAVED report dict — `storage/generated_reports/report_<CASE>_<ts>.json` is exactly that shape. Re-render a real past report with zero LLM cost:
```
PYTHONPATH=D:/New_2.0 venv/Scripts/python.exe -c "import io,json;from backend.api.report import _render_pdf;_render_pdf(json.load(io.open('storage/generated_reports/report_AKG_DL_25-26_00517_20260720_150256.json',encoding='utf-8')),'X')"
```
Then rasterize with `fitz` and read the PNGs. NOTE: `_render_pdf` writes to the case's canonical filename (`AKG_FSR_25-26_00517.pdf`) — it OVERWRITES the user's existing PDF, which is fine when re-rendering the same case with fixes, but never do it with fabricated data. Also set `sys.stdout.reconfigure(encoding="utf-8")` — the console is cp1252 and any Devanagari/en-dash print will crash.

**Next — format + optimisation:** user dictates each format change one at a time. See item 29 for the P0-P12 architecture pass and its "Still open" list.
Still UNVERIFIED on a real render (prompt-side, need a narrative REgeneration, not a re-render): item 7 (preamble multi-paragraph + cause-of-loss length), item 10 (project paragraph free of loss/FIR content), item 16 (no doc-name/amount in page-1 brief + preamble, 2-para AI preamble). Items 1-6, 8, 9, 12-15 confirmed on the real 25-26/00517 PDF re-render of 2026-07-20; item 17 PDF confirmed on the real 26-27/00960 re-render of 2026-07-21. Pending: item 17 DOCX render (blocked — `AKG_FSR_26-27_00960.docx` was open in Word; close it and re-run the re-render snippet with `_render_docx`), item 9 DOCX look in actual Word.

**DOCX header images (checked 2026-07-21, code-confirmed):** page-1 full-bleed banner = `Header.jpeg` via `_find_image(_HEADER_PATHS)` at `report.py:3579` (whole block try/except-pass — silent skip on failure); pages 2+ running header embeds `Logo AKG.jpeg` at 1cm height (`_setup_later_section` ~3156). `Footer.png` at root is NOT wired into either renderer — footers are text-only "Page X of Y".

**Speed/cost model as it actually stands (measured 2026-07-20, answers "is report generation instant?"):**
- Report data is precomputed at UPLOAD time, not at report time. `backend/api/upload.py:101` `_background_llm_work()` daemon thread runs auto-summary then `precompute_report_assets(...)` (~60-90 s). That is the ONLY expensive stage in the normal flow.
- `report_prefetch.py:4333-4368` (when `USE_REPO_PIPELINE=true`) = Stage 1 `build_repo` (Haiku, one call per NEW doc — `incremental=True` reuses already-extracted docs from `storage/doc_repo/`, so FSR-time uploads only pay for the new files) → Stage 2 `fill_exact_fields` (no AI) → Stage 3 `generate_narrative` (Sonnet, `only_missing=True`).
- ILA generate = **instant, 0 tokens**: `/report/fields` returns the cached prefetch (`report.py:3998 use_cached and status=="ready"`), and the frontend reads `/report/prefetch/{sid}` straight into `rb_fields`.
- FSR generate = **also instant, 0 tokens** unless the user clicks "Regenerate Content": `report.py:159-180` loads the saved rich narrative from `FSR.json`; only `force_regenerate=True` re-runs Sonnet (`only_missing=False`, `depth="fsr"`) for preamble + the 4 occurrence fields.
- The one path that DOES stall: `frontend/app.py:1013` requires `prefetch["sub_type"] == sub`. Pick a sub-type different from the one prefetch ran with (prefetch defaults to Solar) and the UI fires `/report/prefetch/{sid}/refresh` = full re-prefetch, 60-90 s. `build_repo` is incremental so docs are not re-extracted, but Stage 3 narrative is re-paid.

**Optimisation candidates (not started, user will prioritise):**
1. Kill the sub-type re-prefetch above — sub-type only changes which "PROJECT DETAILS" fields are shown; reuse the cached repo + exact-fill and regenerate narrative alone, or drop the equality check entirely.
2. Narrative call count — `generate_narrative` makes one Sonnet call per narrative field. Batching the short ones into a single call would cut round-trips (fields already share the cached bundle, so the saving is latency, not input tokens).
3. Prefetch currently runs on every upload even if the user never opens Report Builder (`REPORT_PREFETCH_ENABLED`). Consider lazy-on-first-open with the repo build still eager.
4. Per-case spend ledger (see Parked below) is the prerequisite for measuring any of this.

**Done earlier — Claude credit budget tracking (2026-07-15):**
- `backend/llm/router.py` — per-call cost from API usage tokens (Haiku $1/$5, Sonnet $3/$15 per MTok; cache write 1.25x, cache read 0.1x input), accumulated in `storage/credit_spend.json` (thread-locked global counter). Calls blocked when spent >= `CLAUDE_BUDGET_USD` (.env, $5; warn at `CLAUDE_BUDGET_WARN_USD=1`). `get_credit_status()` returns budget/spent/left/low/exhausted.
- `backend/api/health.py` — `GET /api/credits`. `frontend/app.py` — sidebar credit metrics + warnings.
- Reset flow: top up credits → raise `CLAUDE_BUDGET_USD` → delete `storage/credit_spend.json`.

**Parked — case-wise ledger tracking:**
Per-case spend ledger (`{case_id: spent}` in/alongside `credit_spend.json`); needs session_id threaded into `_claude_complete()` from doc_repo/repo_narrative/query_engine. Keep global total + budget block unchanged. Expose via `/api/credits` + UI. On hold while format fixes run.

22. **Incident in Brief = day of loss only; Observation = our survey (2026-08-24, prompt-only, compile-checked, UNVERIFIED — needs a real narrative REgeneration; cached narratives keep old shape).** `repo_narrative.py` only.
   - `_p_incident`: 3-4 short paras, opens directly on the loss event. Hard ban on insured/project/design/capacity/commissioning/contractor/address content (that was leaking "About the Insured" into paragraph 1 — the old prompt explicitly asked for a project summary as P1). Dates/times exactly as recorded, written DD-MM-YYYY ("midnight of 12th May 2026" -> "on 12-05-2026 at midnight").
   - `_p_observations`: 4-5 short paras. P1 = one/two sentences recalling the day of loss, then straight to our attendance; the rest is survey-only (site/equipment condition as found, security arrangements observed — guards, shifts, patrolling, fencing, CCTV + footage review — breaches, statements, tests, document verification, police status). Explicit ban on insured/project/contractor description here.
   - Both: if items must be named, ALL names on ONE line, comma separated, wrapped in `<b>...</b>` — never a bullet list. Both keys are in `_RICH_KEYS`, and DOCX `<b>` became real bold in item 20, so this renders in PDF and DOCX.
   - `_p_cause` and `_p_nature` untouched (user: fine as is).

23. **All cloud AI switched from Claude to OpenAI GPT-5.x (2026-08-24, VERIFIED live — real API calls through the router, plus `tools/test_llm_provider.py`).**
   - `backend/llm/router.py`: new `_openai_complete()` (Chat Completions) + `_cloud_complete()` dispatcher on `CLOUD_LLM_PROVIDER` (`openai` default | `anthropic`). Only this file changed provider-wise — `LLM_MODE=cloud` still means "cloud" to `ocr/engine.py`, `doc_repo`, `repo_narrative`, `query_engine`, so nothing else needed touching. `is_available`/`list_models` provider-aware; new `get_provider()`.
   - **Prompt caching:** OpenAI caches prompt PREFIXES automatically (no `cache_control`), so `cache_context` is sent as the FIRST system message and the short instruction second — the document bundle stays byte-identical across a report run. Measured: 2nd call on the same bundle reported `cached=6912` of 7223 prompt tokens, billed at 0.1x.
   - **Reasoning-token guard:** GPT-5.x spends completion budget on hidden reasoning, so the request asks for `max_tokens + 2048`; if it comes back empty with `finish_reason=length` the budget is doubled and retried. `reasoning_effort` per tier: `OPENAI_FAST_EFFORT=low`, `OPENAI_DEEP_EFFORT=medium` (`none|low|medium|high`).
   - **Reliability:** retry with exponential backoff on 408/409/429/5xx/network (`OPENAI_MAX_RETRIES=3`); 4xx returns "" immediately, never raises. Budget guard (`CLAUDE_BUDGET_USD` / `storage/credit_spend.json`) unchanged and shared by both providers; `_PRICING` gained the gpt-5.x tiers, longest-key match (so `gpt-5.5` is not priced as `gpt-5`), overridable per model with `OPENAI_PRICE_<MODEL>=in/out`.
   - **`backend/rag/doc_repo.py`**: exact-field extraction moved from `task="fast"` to `task="deep"` — every report value is copied verbatim from it, so it runs on the big model now.
   - **Embeddings were already OpenAI `text-embedding-3-large` (3072d)** in `backend/rag/embedding_factory.py` — no change needed. Changing `OPENAI_EMBEDDING_MODEL` would require re-ingesting every session (Qdrant collections are dimension-bound).
   - **Sarvam OCR has no model selector** — `document_intelligence.create_job()` takes only `language` + `output_format` (checked in installed 0.1.28 AND latest 0.1.30 wheel; `model` appears nowhere). Only quality knob exposed: `SARVAM_OCR_OUTPUT_FORMAT` (default `md`) in `backend/ocr/sarvam_ocr.py` (`_OUT_FMT`).
   - `backend/api/health.py` `/api/health` now reports `provider` + the live model names instead of hardcoded Claude names.
   - Check: `venv\Scripts\python.exe tools	est_llm_provider.py` — offline, stubs `httpx.post`, covers cached-token cost math, 429 retry, length-retry, 400 no-retry, all-fail, pricing key match.

24. **`gpt-5.5-pro` support — Responses API branch (2026-08-24, VERIFIED live + `tools/test_llm_provider.py`).** The `*-pro` models are NOT on `/chat/completions` (`"This is not a chat model and thus not supported in the v1/chat/completions endpoint"`), so `_openai_complete()` now picks the endpoint from the model name: `_use_responses(model)` is true for anything containing `-pro` (or `OPENAI_USE_RESPONSES=1`). Responses shape: `input` instead of `messages`, `max_output_tokens` instead of `max_completion_tokens`, `reasoning={"effort": ...}` instead of `reasoning_effort`, `store=False`; the reply text is concatenated from the `output[]` items of type `message`, truncation is `status == "incomplete"` (not `finish_reason`), usage keys are `input_tokens`/`output_tokens`/`input_tokens_details.cached_tokens`. Retry, budget, cost accounting and the doubled-budget retry are shared with the chat path.
   - `.env` now runs `OPENAI_FAST_MODEL=OPENAI_DEEP_MODEL=gpt-5.5-pro`, both efforts `high`, `OPENAI_TIMEOUT=900` (user's call, 2026-08-24). Measured: one OCR-cleanup page 20.7s on pro-high vs 10.2s on gpt-5.5-high vs 3.2s on gpt-5.4-mini-low; a trivial extraction call 11.3s / $0.0134. Pricing 15/120 per MTok = ~8.5x gpt-5.5, and pro returned `cached_tokens: 0` in every test, so the prompt-cache discount that carries the multi-call report run may not apply to it. The `.env` block carries the faster/cheaper fallback four-liner in a comment.

25. **Model choice settled on `gpt-5.6-sol` (2026-08-24, benchmarked live).** Measured on a real extraction prompt and a real Observation-and-Findings prompt: `gpt-5.6-sol` high 5.2s / 11.4s with prompt caching working (repeat call reported 15621 cached tokens); `gpt-5.5` high 5.6s / 10.8s; `gpt-5.6-terra` high 3.5s / 3.9s (fastest, slightly looser on dates); `gpt-5.5-pro` high 11-40s, Responses-API only, and `cached_tokens: 0` on every call — no cache discount on top of ~8x list price, so it is BOTH the slowest and the most expensive option for this multi-call workload. `.env` now runs `gpt-5.6-sol` for both tiers, effort `low` for fast (per-page OCR cleanup / chunking) and `high` for deep (extraction + narrative), `OPENAI_TIMEOUT=300`. The pro Responses-API branch from item 24 stays in the router — set `OPENAI_DEEP_MODEL=gpt-5.5-pro` and it just works. `_PRICING["gpt-5.6"]` is an estimate at the 5.5 rate (list price is not exposed by the models endpoint), so the budget counter is approximate for 5.6. **SUPERSEDED by item 34 / 34.7 for the model/effort line only — the live `.env` runs FAST `gpt-5.6-terra`/`low` and DEEP `gpt-5.6-sol`/`medium`. The benchmark numbers and the pricing-estimate note still stand.**

26. **OCR/extraction root-cause fix — scanner text layers + OCR bypass (2026-08-25, verified live on real 26-27/02569 re-extraction).** User reported wrong dates/CCTV in `AKG_ILA_26-27_02569.docx`. Root causes, all global (no per-case hacks):
   - **RC1 — scanner-embedded OCR layers trusted as digital text.** Adobe Scan (and CamScanner etc.) embed their own OCR of handwriting as an invisible text layer ("24o4|2026" for 24/07/2026, "i/o/202%" for 31/07/2026). Both `engine._process_page` layer-1 (char-level conf ≥0.6 passes on ASCII garbage) and `sarvam_prepass` (any page with ≥40 chars = "digital") accepted it, so handwritten JIR/MOM pages never reached Sarvam. Fix: `engine._scanned_page_set(pdf_path)` (fitz: largest image covers ≥`OCR_SCAN_IMG_COVERAGE`=0.60 of page area ⇒ scan) — a scan page never takes the plumber fast path and is force-added to the Sarvam prepass. Digital PDFs (policies, mails) verified unaffected across all case folders.
   - **RC2 — report pipeline bypassed OCR entirely.** `report_prefetch._get_all_pages` read the OCR cache expecting `{"pages":[...]}`, got a miss, and silently fell back to raw `fitz.get_text()` = the garbage embedded layer. Now routes through `engine.extract_pdf_text` (cache-aware, Sarvam-aware); raw fitz only on exception.
   - **RC3 — Sarvam md output was poisoned and page-merged.** Sarvam md embeds each scanned page as a base64 data-URI image (100K+ chars of noise per page — this is why _2_'s profile was 449K chars) and returns ONE md for the whole job. `sarvam_ocr._normalize_job_pages` strips `_IMG_MD_RE` blobs and splits the md back into per-page texts using the image markers as page breaks. Sarvam content-cache key bumped (`_CACHE_V=b"v2"`).
   - **RC4 — poppler-missing killed the per-page OCR fallback** (`page_img=None` → plumber garbage returned). `extract_pdf_text` batch loop now rasterizes via fitz when pdf2image/poppler is unavailable.
   - **RC5 — stale extractions lived forever.** `doc_repo.build_repo` incremental now stores `src_hash` (md5 of the doc's page text) per document and re-extracts when it changes. On re-extraction it calls `field_cache.refresh_stale_values` — cached values verbatim-equal to the OLD extraction are swapped for the new one (or dropped); API/user-edited values differ and are untouched, so the priority chain is preserved.
   - Also: `engine._cache_path` now normcases the abspath (drive-letter case changed the md5 key), `_CACHE_VERSION` bumped to `v7_5_scanfix` (old caches invalid — first touch of each old case re-OCRs once).
   - **RC6 — every label regex was blind to table markup.** Cloud OCR returns markdown/HTML (Sarvam emits a real `<table>` for the JIR grid), so "Date of Survey" and its value sit in separate `<td>`s. Every `label <sep> value` regex in `report_prefetch.py` was written for flat OCR text and silently matched nothing — which is why `_has_survey_document` said "No JIR/MOM uploaded" for a case whose JIR classifier had already found the JIR, leaving survey particulars and observations blank. Fixes, all shared choke points: `_flatten_markup()` (row `</tr>` → newline, cell boundary → ": ", tags/pipes stripped) applied inside `_parse_survey_fields`, `_extract_jir_regex_fields` and the `_has_survey_document` content scan; `_extract_survey_value` anchor now tolerates the table's leading row serial (`6: Date of Survey: …`) and accepts a cell boundary as a label anchor (a row can carry two label/value pairs); `_HELD_PRESENCE_LBL` / `_PLACE_HELD_LBL` defined once and cover the MOM header variants ("Insured Representative's Name…", "Persons Present", "Location Held"). Flat-text parsing is unchanged (regression-tested).
   - **RC7 — `field_memory` learned machine output as "user corrections".** `POST /overrides/{sid}` remembered EVERY field in the payload keyed by insured company, but the UI posts the whole field set, not just edits — so bad OCR became a durable per-insured "correction" re-injected into future cases (this is what kept re-supplying the garbled `security_guards` after the OCR fix). Now `overrides.py` only remembers values that DIFFER from the extracted value, `_NEVER_REMEMBER` gained the per-site/per-loss keys (`security_guards`, `cctv_detail`, `security_arrangement_name`, `nature_and_extent`, `observation_and_findings`, `preamble`, `reason_of_delay`, `insureds_claim`), and `apply_memory` enforces the blacklist on READ too, so rows learned before the blacklist stop leaking without deleting anyone's real corrections.
   - **RC8 — cached AI narrative outlived the OCR fix.** Narrative fields (`incident_in_brief`, `our_observations`, `preamble`, ...) are COMMON_FIELDS, so the field cache kept serving prose written from the garbled text — the report still opened on wrong content after every exact field was corrected. `refresh_stale_values(..., drop_keys=...)` now deletes them and `build_repo` passes `[k for k, *_ in repo_narrative._NARRATIVE_SPEC]` whenever any document was re-extracted. Only fires on a src_hash change (rare), costs one regeneration.
   - **RC9 — user overrides froze the report on the bad values (the reason the DOCX stayed wrong after everything else was fixed).** `POST /overrides/{sid}` stored the WHOLE posted field set as `field_overrides`, which sit at the TOP of the priority chain — 99 "user overrides" for 02569, none of them actually edited. Same disease as RC7, one layer higher. Fixes: `overrides.py` drops any override equal to what extraction already produced (a no-op by definition) via `_extracted_fields(session_id)`; new `user_overrides_db.drop_stale_field_overrides(sid, stale, drop_keys)` removes overrides that are verbatim copies of a SUPERSEDED extraction, called from the same `build_repo` re-extraction hook as the field-cache refresh. A value the user genuinely changed differs from the old extraction and is never touched.
     **Feedback loop worth knowing:** field_memory -> prefetch fields -> `save_fields` -> field cache. `save_fields` only ever adds/overwrites, so a bad value written once is immortal even after its source is fixed — this re-poisoned `security_guards` twice during verification. Blocking the injector (RC7 read-blacklist) plus one `refresh_stale_values(drop_keys=...)` pass breaks it. A one-time purge removed 114 machine-written `field_memory` rows (internal `_*` keys + per-site keys) across all insureds.
   - **RC10 — ticked checkboxes printed as black boxes.** Sarvam returns the real glyphs (✓ ☑ ✗) for hand-ticked JIR rows; neither Calibri nor Times can draw them in the PDF font subset, so "Security Arrangements: DAY - ✓ NIGHT - ✓" rendered as NUL boxes. `report.py` `_glyph_safe()` (inside `_gc`, so both renderers and every field get it) maps tick/cross glyphs to "Yes"/"No"/"-" and strips control characters.
   - Verified on 02569: JIR extraction now `date_of_loss=24/07/2026`, `date_of_survey=31/07/2026`, full CCTV text, `akg_ref=AKG/DL/26-27/02569`; the previously-missing 10-page `Adobe Scan _2_` (loss item tables) is in the repo; Sarvam read the handwriting near-perfectly as HTML tables. Note website API says `date_of_loss=27 Jul 2026` / `surveyDate=2026-08-07` — API still outranks documents by design.
   - **End-to-end verified (2026-08-25):** regenerated `AKG_ILA_26-27_02569` ILA-Erection, rendered PDF + DOCX, scanned both for the known garbage markers (`i/o/2026`, `Aka/bL`, `baho`, `Sany TM`, `Electrical ans-`, NUL) — zero hits in either format. Survey Particulars now reads Date of Survey `31-07-2026`, Held In Presence `Mr. Sanu TM — Conduction Manager / ANIL KUMAR PATEL — Surveyor`, Place Held `Agratas (IN) Sanand Mfg. Plant…`; Security section reads `DAY - Yes NIGHT - Yes`; narrative regenerated from clean text (Incident in Brief now opens on the loss event, item names bolded on one line, annexure-cited).
27. **QnA / chat chain — same disease, separate code path (2026-08-25, VERIFIED on real 26-27/02569 re-ingestion + live queries).** The chat index never saw the documents either, and its data was worse than the report's:
   - **RC11 — the chunker rewrote the documents.** `intelligent_chunking._haiku_chunk_document` asked the LLM to split the document AND return each chunk's `"text"`, so what got embedded into Qdrant was the model's rewrite, not the source. On garbled OCR it "repaired" values by inventing them — two chunks from the SAME JIR page carried survey dates `11/05/2026` and `11/01/2026` (paper says 31/07/2026), plus `Mr. Samy TM` and swapped Principal/Contractor. It also capped each page at `8000 // page_count` chars (600 for a 50-page policy), so most of every long document was never indexed (48K chars stored for ~180K chars of text). **Fix: the whole LLM chunking branch is deleted.** Splitting is the existing rule-based path — structural (headings, tables, clause numbers), zero AI, zero cost, and every `chunk_text` is a verbatim substring of the page. Unit-checked with a verbatim assertion.
   - **RC12 — ingestion bypassed the OCR engine.** `_extract_pdf_documents` used `document_router.route_and_extract_sync`, whose `_page_is_digital()` makes the same wrong call as RC1: a scanned page with the scanner's hidden text layer counts as "digital", so PyMuPDF read the garbage and Sarvam was only reachable if PyMuPDF returned EMPTY (it never does). Fix: `_scanned_page_set(file_path)` decides first — any PDF containing a full-page scan goes straight to `extract_pdf_text`; genuinely digital PDFs keep the fast path.
   - **Verified live on 02569** after wiping the collection and re-ingesting: 63 chunks over all 6 files, methods `sarvam_vision`/`cloud_sarvam` for the scans and `pymupdf` for the digital policy, zero occurrences of the invented values, `31/07/2026` and `Sanu TM` present. Real queries: "date of survey" -> **31/07/2026** cited to the JIR; CCTV/security -> matches the form; "which items were damaged and quantities" -> **ELECTRICAL PANELS 4, CABLES 3000, LIGHT FIXTURES 100, WALL AND CEILING PANELS 1000, DUCT INSULATION 600** (exactly the loss-estimation table, from the 10-page scan that was previously invisible); "write the Preamble from the documents" -> correct multi-document synthesis with policy no., period, loss date, cause and survey date.
   - **Gotcha — `client.delete_collection()` does NOT delete the vectors.** It removes the collection from the listing (a later `scroll` raises), but `storage/vector_db/collection/<sid>/storage.sqlite` survives and the next ingest writes on top of the old points (seen twice: 68 -> 232 -> 295 points while believing the index was clean). The only reliable wipe is `shutil.rmtree` on that folder BEFORE any Qdrant client is created. Product impact: re-uploading a corrected document leaves the old one answering in chat. A proper `delete_session_index()` (close client, rmtree, `reset_client()`) is NOT yet written.
   - Also note: Windows `glob("*.pdf")` matches `.PDF` too, and de-duping those paths with `normcase` makes the pipeline treat the lowercased path as a NEW document and index everything twice — dedupe on `realpath`, keep original case.

28. **Policy Particulars: AI-first structured extraction + tabular Sum Insured (2026-08-27, unit-checked + VERIFIED on a real re-render, PDF and DOCX).** Applies to ILA and FSR equally — the two report types share the whole Policy Particulars section.
   - **P1 — the co-insurance bug was a gate, not a renderer fault.** `report_prefetch.py` wrapped co-insurance + clauses/warranties/conditions/exclusions/covers extraction in `if report_type == "FSR"`, so no ILA ever got them. Now `if policy_text_repo:`. Every write inside is still `_is_blankish`-guarded, so AI wins and regex only fills what AI missed. "As per Policy" (repo_fill's placeholder) now counts as blank there, otherwise the placeholder locked the regex fallback out.
   - **P2 — raw vs flattened policy text.** `policy_text_repo_raw` keeps the OCR's markdown/HTML tables (Sarvam returns a real `<table>` for policy schedules); `policy_text_repo` is `_flatten_markup(...)` of it and is what the legacy label regexes see. Without this every policy regex silently matched nothing on scanned policies — same root cause as RC6.
   - **P5/P7 — AI is the primary policy extractor; regex is the fallback.** `doc_repo.extract_policy_structure()` runs ONE extra structured call per POLICY document, sharing the same cached bundle (prompt-cached input) and cached by `src_hash` like everything else. Deviation from the reviewed plan: it is a separate call rather than more keys on the flat `_ALL_FIELDS` menu, because the flat menu is asked of EVERY document (an invoice would pay for the policy schema) and because mixing 40 flat fields with a deep hierarchy in one JSON is what truncates. Returns `sum_insured_rows[] co_insurance[] excess[] clauses[] warranties[] conditions[] exclusions[] addon_covers[] coverage_status{} premium{}`, each row carrying `sl_no / level / section / value_kind / source_label`.
   - **P3 — SI rows v2, backward compatible.** `{sl_no, description, amount, level, section, value_kind, source_file}`; `amount` may be `""`. v1 rows (`{description, amount}`) still parse — missing `level` defaults to 1. `frontend/app.py` needs no change: it edits the parsed dicts in place, so v2 metadata survives rename/insert/delete, and it already keeps rows whose amount is blank.
   - **P4 — one normalizer, both renderers.** `report.py` `_normalize_si_rows(raw_f)` (next to `_rs`) is the single source: si_ai_rows v2 -> v1 -> legacy `sum_insured_*` / `si_table_*` keys, honouring `_label_<key>` renames and `_si_deleted_keys`. `_si_amount_text()` prints **Nil** for a row with no figure and leaves the policy's own "N/A" / "Not Covered" / "0" verbatim (they do not mean the same thing). PDF `_nested_sum` and the DOCX branch both draw the same 3 columns — **Sl. No. / Description / Sum Insured / Limit of Indemnity** — with the hierarchy shown as indent (PDF `leftIndent=(level-1)*8`, DOCX `left_indent=Cm(0.25*(level-1))`) and level-0 rows bold. `_si_esc()` escapes `&`/`<` because reportlab parses Paragraph text as markup and policy labels are verbatim ("Plant & Equipments...").
   - **The collapse happens in `_v2_regroup`, not only in the section builder** — the saved report JSON carries the sections as built at generation time, so a render-time transform is the only thing re-renders see. It drops the flat `si_ai_row_*` rows and inserts one `sum_insured_table` nested row; it also synthesises the Co-Insurance row when the field exists but the saved sections predate it.
   - **DOCX had no co-insurance branch at all** (only the PDF did since v19), so a co-insured policy printed an empty "Co-Insurance Details" row in Word. Added, same 3 columns as the PDF.
   - **Add-on / warranty / exclusion / clause limits are never discarded.** The object keeps `{name, code, limit}`; the SI table gets the limit as a `sub_limit` row under a section header ("ADD-ON COVERS"), and the dedicated section still lists names only (`➤ EAR 010 – Warranty Concerning...`, code + name, never the endorsement code alone).
   - **P6 — deterministic validators in `repo_fill.py`, flag never fix.** Co-insurance shares must total 100%; premium + tax must equal the printed total; an SI figure equal to a premium/tax figure is flagged; identical description+amount is de-duplicated; a main-SI row whose description matches a cover name is re-tagged `sub_limit`. All findings land in `fields["_policy_discrepancies"]`, mirroring `_amount_discrepancies`. Nothing is silently corrected — 75% + 20% stays 75/20 with a flag.
   - **Gotcha:** `_label_si_ai_row_N` renames are keyed by POSITION, so after a re-extraction they would relabel the wrong rows (seen in the smoke test: real 02569 labels landed on synthetic rows). `_apply_policy_structure` drops every `_label_si_ai_row_*` whenever it writes a new `si_ai_rows`.
   - Checks: scratchpad `t_policy.py` (structure -> fields, Nil, dedup, sub-limit retag, validators, v1/v2/legacy normalizer), `t_render.py` (real saved report + injected v2 rows -> PDF read with `fitz` + DOCX read with `python-docx`; PDF text wraps "Sl.\nNo." and "Limit of\nIndemnity", so grep the wrapped form), `t_regress.py` (every saved report re-renders, no flat SI rows, table present whenever SI data exists).
   - **Still regex-primary (ranked risk, not yet migrated):** `report_prefetch.py` remains ~5,400 lines of label regex for JIR/survey/loss/appointment fields. Highest wrong-data risk left, in order: (1) survey particulars + security fields, (2) loss/estimate amounts, (3) appointment + intimation fields. The policy path is now the template for migrating them: structured AI extraction in `doc_repo`, mapping + validators in `repo_fill`, regex demoted to fallback behind `_is_blankish`.

   - **Debug order for "the report shows a wrong value":** the priority chain has FIVE persistence layers, each of which can hold a stale copy — user overrides (`storage/chat.db:user_overrides`) > website API (`_api_fields.json`) > field cache (`storage/field_cache/<ref>.json`, both `common_fields` and `by_report_type`) > field memory (`chat.db:field_memory`, per-insured) > doc repo (`storage/doc_repo/<sid>.json`) > OCR cache (`storage/ocr_cache/`). Check them in that order; fixing OCR alone changes nothing until the layers above are invalidated (which `build_repo` now does automatically on a src_hash change).

---

## Live architecture as of 2026-09-02 (read this first)

Orientation for a fresh session. Every path below was traced in code, not inferred.

> **Amended by item 35 (2026-09-04).** Still accurate for the backend flow, with
> three additions: extraction reads a long document in PAGE WINDOWS (35.3 / U-3),
> the OCR cache is keyed by CONTENT (U-2), and `_embed_and_store` drops a file's
> prior vectors before re-storing it (U-15). The frontend is a package now
> (35.4). The persistence list below is right, but `clear_workspace` clears all
> six layers since U-4.

**Upload → chat**
```
POST /api/upload                      api/upload.py:137
  BackgroundTask _run_ingestion       api/upload.py:43
    IngestionPipeline.ingest_files    rag/ingestion.py
      _extract_text_from_file -> OCR (ocr/engine.extract_pdf_text, Sarvam prepass for scans)
      _chunk_documents -> rule-based only (the LLM chunker was deleted, RC11)
      _embed_and_store -> OpenAI text-embedding-3-large -> Qdrant
    daemon thread _background_llm_work
      REPORT_PREFETCH_LAZY=true  -> build_repo only  (P11-3)
      otherwise                  -> rag/report_prefetch.precompute_report_assets
```

**Report prefetch — the one orchestrator**  `rag/report_prefetch.py:precompute_report_assets`
```
_get_all_pages (all file types since P1-4)
  -> website API fields (_api_fields.json)      prov=website_api
  -> field cache                                prov=field_cache
  -> ~2,000 lines of regex                      prov=jir_regex / regex_iar / ...
  -> USE_REPO_PIPELINE=true (line ~4374):
       doc_repo.build_repo            per-doc structured AI, cache-primed (P11-1)
       repo_fill.fill_exact_fields    no AI; + _apply_policy_structure
       repo_narrative.generate_narrative
  -> persisted to .ingestion_meta.json["report_prefetch"]
```

**Report generation — runs ZERO AI**  `api/report.py:_generate_report_impl:2362`
prefetch blob -> field_cache fill-blanks -> `_resolve_narrative` (FSR.json reuse; Sonnet
only on `force_regenerate`) -> clause selections (P6) -> `manual_fields` -> `_apply_fmt`
-> DB `field_overrides` -> `_build_report` -> `_render_pdf` / `_render_docx`.

**Real field priority** (`repo_fill._PROTECTED` = website_api, api, manual):
`API > manual > repo > field_cache > field_memory > AI narrative`.
The repo DOES override the field cache — deliberate, it is what unsticks a stale cached
value after an OCR fix.

**Six persistence layers** (check in this order when a value is wrong):
`chat.db:user_overrides` > `_api_fields.json` > `storage/field_cache/<ref>.json` >
`chat.db:field_memory` > `storage/doc_repo/<sid>.json` > `storage/ocr_cache/`.
`DELETE /api/workspace/{sid}` now clears all of them (P12-2).

**Document intelligence vs report state** — separate, and guarded:
intelligence = `storage/doc_repo/<sid>.json`; report state = immutable
`report_<case>_<ts>.json` history + mutable `FSR.json`/`ILA.json` pointer carrying
`revision` + `snapshot`. A new upload marks prefetch stale and does NOT rewrite a saved
report; only `force_regenerate` re-runs the model.

**Document types** (`doc_repo._DOC_TYPE_SIGNALS`): JIR, MOM, POLICE, INTIMATION, INVOICE,
POLICY, **ENDORSEMENT** (added P9-2, supersedes the schedule and reports what it replaced),
STATEMENT, GR_LR, GENERAL.

**Key files**
| File | Role |
|---|---|
| `backend/main.py` | 7 routers, **53 routes** (item 39 added `/api/llm/ledger/{sid}` GET+DELETE) (item 38 added `/api/case/plan/{sid}` + `/api/engineering/profiles`) (item 36 added `/api/llm/stats` + `/api/llm/stats/reset`) |
| `backend/rag/report_prefetch.py` | the orchestrator; both pipelines live here |
| `backend/rag/doc_repo.py` | per-doc structured AI extraction + `extract_policy_structure` |
| `backend/rag/repo_fill.py` | exact fields, no AI; policy structure -> report fields; validators |
| `backend/rag/repo_narrative.py` | 11 narrative prompts (`_NARRATIVE_SPEC`) |
| `backend/rag/clause_catalogue.py` + `backend/data/clause_catalogue.json` | clause reference + matcher (NEW) |
| `backend/api/report.py` | assembly + both renderers |
| `backend/rag/report_schema.py` | FieldDefs; **ILA 43 / 10 sections, FSR 53 / 14** (item 36 registered SECTION_POLICY_PARTICULARS — U-10. Was ILA 37/9, FSR 47/13, measured 2026-09-04 item 34) |
| `frontend/app.py` | **46 lines** — page config, state, theme, sidebar, router over 4 pages (home · chat · documents · report). The 2,553-line single file was split in item 35; item 37 redesigned the UI on top of it |
| `frontend/services/` | `api.py` (the ONLY place the UI talks to the backend, + the cached reads) · `workspace.py` (case-scoped calls) |
| `frontend/components/` | `sidebar` · `case_header` · `case_search` · `chat_history` · `documents` · `status` · `drawer` (item 37) |
| `frontend/views/` | `home` (case search) · `chat` · `documents` · `report/` |
| `frontend/views/report/` | `schema` (field map) · `context` (RB) · `header` · `fields` · `policy` · `photos` · `payload` · `downloads` · `preview` (item 37) |
| `tools/test_plan_guards.py` | **96 guards** — P0-P12, U-pass (35), V-pass (36), W-pass (38), X-pass (39), Y-pass (40) |
| `tools/test_report_spec.py` | **100 checks** for the item-30/31/33 report-spec contract |

Deeper forensic map (independent, code-verified): `docs/Insurance FSR-ILA System Architecture.md`.

---

## 29. P0-P12 architecture pass (2026-09-02)

Full audit-driven implementation pass. Every item below is compile-checked, guarded by
`tools/test_plan_guards.py` (30 asserts, all passing), and regression-verified by
re-rendering two real saved reports (26-27/03155 and 26-27/03598) to PDF + DOCX with
zero LLM cost — no literal `<b>` markup, no NUL boxes, every section intact.

**Run the guards after any change to these paths:**
`venv\Scripts\python.exe tools\test_plan_guards.py`

### P0 — Critical correctness

1. **EAR commissioning rule was dead on Erection cases.** `report.py:_ear_claim_note`
   reads `erection_commissioning_date` / `commissioning_date` for an Erection sub_type,
   but `repo_fill._FIELD_MAP` mapped the repo's `commissioning_date` only to the
   `solar_` / `wtg_` keys, and the prefetch regex wrote only those two as well. Neither
   Erection key was ever written, so `cdate` was always `None` and only the
   "loss after policy expiry" branch could ever fire. Added the `_FIELD_MAP` entry —
   all four documented branches now reachable (guard asserts each one).
2. **Future timeouts were shorter than the HTTP timeout.** `doc_repo.build_repo` used
   `fut.result(timeout=90)` and `report_prefetch` used `timeout=120`, while
   `OPENAI_TIMEOUT=300` with 3 retries. A slow call raised, the document was stored as
   `{"fields": {}}`, the call kept billing, and `ThreadPoolExecutor.__exit__` waited for
   the thread anyway — paying for an answer and discarding it. Both timeouts removed;
   the HTTP timeout is the real bound.
3. **Priority-chain doc fixed, not the code.** `repo_fill._PROTECTED` is
   `{"website_api", "api", "manual"}` — `field_cache` is deliberately NOT protected, so
   the repo overrides it. That is the behaviour that fixed the 02569 stale-value bug.
   The real chain is **API > manual > repo > field_cache > field_memory**, not what the
   old "core rule" line claimed.
4. **LLM failures were silent.** `router._openai_complete` returns `""` on
   budget-exhausted / 4xx / all-retries-failed, and 75 `except Exception: pass` blocks
   swallow it downstream — a blown budget produced a complete-looking report with blank
   narrative and HTTP 200. Added `record_llm_failure()` / `get_llm_failures()` (process-
   local counter, thread-locked) wired into all three return-`""` paths;
   `get_credit_status()` now carries `llm_failures`, `last_llm_error`, `degraded`, and
   `/api/health` reports the same. The `""` contract is unchanged — no caller touched.
5. **Path traversal on `session_id`.** `report_prefetch._get_all_pages` and
   `IngestionPipeline.__init__` joined `session_id` raw while `upload.py` and
   `photos.py` sanitized. Reachable via `GET/POST /api/report/prefetch/{session_id}`
   with `allow_origins=["*"]` + credentials. Both now route through the existing
   `ingestion.sanitize_id`; existing session dirs were already created sanitized so
   nothing goes dark.
6. **Hardcoded `D:/New_2.0/Header.jpg` / `Stamp.jpg`** removed from `_HEADER_PATHS` /
   `_STAMP_PATHS` — the `PROJECT_ROOT` entries already covered every install.
7. **`backend/api/report_prefetch.py` (5,549 LOC) — DELETED 2026-09-02, staged as `D`.**
   It was never a router (zero `APIRouter` in the whole file), was imported by nothing,
   and had been frozen since the initial commit while `backend/rag/report_prefetch.py`
   absorbed every fix — they had diverged ~11k diff lines.
   **Forensics before deletion (all read-only, all passed):** zero direct/relative/
   dynamic importers; zero `importlib`/`__import__`/`exec`/`pkgutil` anywhere in the
   codebase; `backend/api/__init__.py` is 0 bytes so no package re-export; no
   Docker/Procfile/systemd; AST shows no import-time side effects; a full app import
   loaded zero `report_prefetch` modules; and a `sys.meta_path` blocker simulating the
   deletion still booted all 47 routes and rendered two real cases to byte-identical
   PDF + DOCX. `docs/Insurance FSR-ILA System Architecture.md:70` had reached the same
   conclusion independently.
   **55 of its 60 functions had identically-named live counterparts.** The 5 that did
   not — `_demash_policy_text`, `_split_into_sections`, `_extract_packaged_si_rows`,
   `_extract_packaged_excess_rows`, `_extract_packaged_section_addon` — were a v22
   "packaged policy" feature hard-gated on a literal `SECTION \d+: NAME` header regex
   (it returned `[]` for any other layout) and lost to the live path on 6 of the 8
   current requirements: flat v1 SI rows with no `level`/`sl_no`/`section`/`value_kind`,
   a 5-rows-per-section cap, no add-on-vs-real-excess discrimination, and Bajaj/HDFC/
   ICICI named in its own docstrings. Recover with
   `git show 6bc0417:backend/api/report_prefetch.py` if ever needed.
   **Follow-on:** its line 3177 was the ONLY importer of
   `backend/rag/insurer_overrides.py::apply_insurer_override`, so that module (87 lines)
   and `backend/data/insurer_overrides.json` are now orphaned — zero code importers
   remain (`rag/report_prefetch.py:3076` says the call was removed in v23-final, and the
   JSON's own `_doc` says edits there do not affect output). Both still on disk; delete
   when convenient.
   **One idea worth porting (optional, not a blocker):** `_demash_policy_text` was the
   only layout-agnostic one of the five — it restores word boundaries in PDFs that
   extract fused (`Deductible:5%oftheclaimamountsubjecttoaminimumofRs.5,000/-`). The
   live equivalent `rag/report_prefetch.py::_fix_spacing` is one regex plus **four
   hardcoded strings** (`GROUNDMOUNTED`, `SOLARPOWERPLANT`, `WINDPOWERPLANT`,
   `INDUSTRIALALLRISK`) — exactly the hardcoding the requirements forbid. Porting means
   swapping that function's body, not adding a surface. **Hazard:** the demasher's
   `([A-Za-z])(\d)` rule would fracture policy numbers like `OG-26-1113-4010-00000272`,
   so apply it only when the text shows a mashed signature, never unconditionally.
8. **Repo hygiene.** `.gitignore` rewritten: `__pycache__/` + `*.pyc` ignored (54 were
   tracked and dirty on every run — now untracked from the index), and
   `!requirements.txt`, `!CLAUDE.md`, `!tools/**` negations added. Before this the
   environment was unreproducible from a clone and every ad-hoc test script was outside
   version control.

### P1 — Extraction correctness

- **Repo coverage 21/37 -> 29/37 schema fields.** Added `_FIELD_MAP` entries and
  `_DOC_FIELDS` menu keys for `erection_commissioning_date`, `erection_project_name`,
  `erection_project_location`, `erection_contract_value`, `deductible_excess`,
  `documents_collected`, `documents_requested`, `reason_of_delay`. The remaining 8 are
  4 AI-narrative and 4 derived/hardcoded by design (the guard asserts exactly this).
- **Case-specific regex deleted from `report_schema.py`.** The `insured` hint named one
  company, the `insurer` hints listed six insurers by name, and two `llm_question`
  examples used a real person at a real insurer. A regex hint naming one company is a
  hardcoded answer that outranks the AI value on every other case. Replaced with
  company-agnostic, label-anchored and company-suffix patterns; examples are now
  shape-only placeholders. Guard scans for the names.
- **Report pipeline was PDF-only.** `_get_all_pages` globbed `*.pdf`, so DOCX, TXT and
  photographed evidence were accepted at upload and indexed for chat but never reached
  report extraction. Now globs every allowed extension and routes non-PDFs through the
  existing `ingestion._extract_text_from_file` (no second implementation). Windows
  matches `.PDF` too, so paths dedupe on `os.path.realpath` — **not** `normcase`, which
  makes the pipeline treat the lowercased path as a new document.

### P2 — AI/prompt architecture

Shared rule composition (`_global_rules`, `_FSR_RULES`, `_NO_AMOUNT_RULE`,
`_ALL_DOCS_RULE`, `_LIST_RULE`, `_annexure_rule`, `_measured_rule`, `_depth_suffix`)
already exists and is good — no prompt registry was built (speculative). The real gap
was `_build_cache_bundle` re-classifying each document on the **60k-capped** text while
`build_repo` classified the **full** text; the two could disagree and the bundle's label
is what the model is told. `_build_cache_bundle` now takes `doc_types` from the caller.

**Fixed in item 35.3 / U-3.** `_doc_text` still caps the document's slice of the
shared BUNDLE (cross-reference context), but the document being extracted is now
read in full through `_doc_windows` + `_merge_flat` / `_merge_policy_structure`
— per-document chunked extraction with merge, exactly as this note called for.

### P3 — Schema/data model

The nine `fsr_*` keys (adequacy, the six claim sub-fields, UW section/amount, breach
notes) existed **only** in `frontend/app.py` and the two renderers — in no schema at
all, so they were invisible to `_compute_completeness`, the field cache and
`_build_features`. Added `SECTION_FSR_ASSESSMENT` (sections 11-14) and registered
`("Engineering","FSR",<sub_type>)` in `SCHEMA_REGISTRY`; `get_schema` no longer falls
through to the ILA schema. FSR is now 47 fields / 13 sections vs ILA 37 / 9.
**Superseded by item 36:** ILA 43 / 10, FSR 53 / 14, after
`SECTION_POLICY_PARTICULARS` closed U-10.
**Superseded by item 30:** 49 / 39 — `nature_extent_of_damage` and
`observation_and_findings` were registered too.
`_v2_regroup` is a whitelist so the new sections do not double-render.

### P4 — Sum Insured

Already the most complete area: 10 of the 12 stated requirements were implemented and
verified (v2 rows with `sl_no/description/amount/level/section/value_kind/source_label`,
hierarchy as indent, `Nil` for a blank amount, verbatim "N/A"/"Not Covered"/"0",
v2->v1->legacy normalizer, add-on limits as `sub_limit` rows, prompt rule 1 forbidding
size-based inference). **One real defect fixed:** `_si_deleted_keys` is position-keyed
exactly like `_label_si_ai_row_N`, but only the labels were being cleared on
re-extraction — so a "delete row 3" silently hid a *different* row afterwards. Both are
now dropped together.

### P5 — Co-insurance

The extraction gate was already removed in item 28. Added `role` (`leader`/`follower`)
to the `co_insurance` shape in `_POLICY_STRUCTURE_QUESTION`, with a prompt rule that
forbids inferring the leader from the largest share. Rendered as a suffix in the insurer
cell (`Alpha — Leader`) rather than a 4th column: both renderers draw exactly 3 columns,
rows without a role are unchanged, and old saved reports render identically.
Shares are still only flagged, never repaired — 75 + 20 stays 75/20 with a
`CO_INSURANCE_TOTAL` note.

### P5/P6 — Policy excess

- An add-on's own excess cell (`Limit of Indemnity | Excess: Policy Excess`) is no
  longer promoted into `policy_excess`: `_apply_policy_structure` skips any excess entry
  that is a short verbatim match of an `addon_covers[].excess` value, and
  `_validate_policy` raises `EXCESS_FROM_ADDON_TABLE` when it sees one.
- **Heading and value are now visually distinct.** The claim type becomes a bold parent
  bullet and the clause becomes its child bullet — reusing the exact shape
  `_split_loss_spec` already produces and both renderers already draw (PDF
  `_bullet_para` sub-styles, DOCX `_bullet_hang` at 1.0cm). No third bullet mechanism.
  `policy_excess` added to `_RICH_KEYS` so the bold renders instead of printing as tags.

### P6 — Clauses / warranties / conditions / exclusions / add-ons

- **`backend/rag/clause_catalogue.py` + `backend/data/clause_catalogue.json` are NEW.**
  No catalogue existed anywhere in the repo before this. Matching is
  `difflib.SequenceMatcher` over normalized names plus exact alias/code equality —
  stdlib, no new dependency, no embedding call per clause. **A fuzzy ratio alone never
  auto-accepts**: an automatic match needs an exact normalized name, an exact alias, an
  exact code, or a high ratio *backed by a matching code*. That is the deterministic
  safeguard against inventing a catalogue entry because wording looked similar.
  Seeded with 33 standard market clause titles (EAR/CAR/IAR/Fire) — **append the firm's
  full ~352-clause reference to the JSON, no code change needed.** The report prints
  `name` only; `wording`, `consideration`, `admissibility`, `metadata` stay in the
  catalogue and come back from `get_clause()`.
  Self-check: `venv\Scripts\python.exe backend\rag\clause_catalogue.py`.
- **Persistent clause-review dropdown.** Unmatched candidates go to
  `fields["_clause_candidates"]`, are seeded once into the per-session
  `user_overrides` blob (which already survives a Streamlit rerun, is already reloaded
  by `_generate_report_impl`, and already round-trips through the overrides API — no new
  table, no new persistence layer), and render in a Policy Particulars expander.
  **Selecting appends to `clause_selections` and never removes the candidate**, so the
  same one can be inserted again and is still there on the next visit. New endpoints:
  `GET /overrides/{sid}/clauses`, `POST /overrides/{sid}/clauses/select`,
  `DELETE /overrides/{sid}/clauses/select/{order}`. Selections merge into the right
  `policy_*` field in `_generate_report_impl`, so they reach both PDF and DOCX.
- **Hierarchy: OCR line-wraps no longer become separate bullets.** Every list item now
  carries `kind` = `heading` | `item` | `continuation` (prompt rule 11);
  `_merge_continuations` folds continuations back into the item they belong to, with a
  textual fallback (starts lower-case, or the previous line ended mid-sentence) for
  models and older repos that did not send `kind`. Headings render bold, so the
  document's own structure survives instead of flattening.
- **One item, one home.** `_dedupe_across_lists` keeps a name in the most specific list
  (`exclusions > warranties > conditions > addon_covers > clauses`) and reports the move
  as `DUPLICATE_POLICY_ITEM` — "Exclusion of Terrorism Damage" no longer appears in both
  Exclusions and Clauses. Prompt rule 12 tells the model the same thing.

### P7 — OCR / scanned / mixed

RC1-RC6 and RC10 from item 26 were already correct and are untouched. Fixed here: the
double classification (P2 above), and images/DOCX/TXT reaching report extraction (P1).
**Fixed in item 35.3 / U-3** — the 60k per-document extraction cap is now a
page-window size, not a truncation point.

### P8 — FSR / ILA generation

- **The sub-type re-prefetch is gone.** `frontend/app.py` required
  `prefetch["sub_type"] == sub`; picking a sub-type different from the one prefetch ran
  with (it defaults to Solar) fired a full 60-90s re-prefetch. Sub-type only selects
  which PROJECT DETAILS FieldDefs render — the repo and exact-fill are sub-type
  independent and `_v2_regroup` matches sections by substring. This was the only
  unbounded stall in the normal flow.
- **PDF section 14 now honours `fsr_breach_warranty`** (it printed the hardcoded text
  always, while the DOCX read the field — same section, two behaviours). Standard text
  is the blank-fallback in both.
- **Photographs render for FSR as well as ILA** in both renderers (`not _is_fsr` gate
  removed). An FSR with no `photo_paths` still prints nothing.

### P9 — Validation / reconciliation / intelligence

- **The validation layer was invisible.** `_amount_discrepancies` and
  `_policy_discrepancies` were written by `repo_fill` and read by **nothing** — no
  renderer, no API, no UI. They now render as a "Points for reconciliation" expander in
  the Report Builder, shown to the surveyor and never printed in the client's report.
  Zero extraction work; the data was already there.
- **New validators (flag, never repair):** impossible shares (outside 0-100), more than
  one insurer marked leader, malformed amounts (two decimal points, or digits mixed with
  letters outside a legitimate percentage/formula limit), and the add-on-excess
  collision above. Every one returns a note; `_validate_policy` still never writes a
  value.
- **`ENDORSEMENT` is a document type now.** It was folded into `POLICY`, so an
  endorsement's values competed with the schedule's with no supersede rule. Added
  signals + filename hint + bundle priority (last, after POLICY), its own field menu
  (POLICY's menu plus `endorsement_no`/`endorsement_date`/`endorsement_effect`), and the
  structured policy pass runs for it. `repo_get` prefers an ENDORSEMENT value —
  **and the superseded value is never destroyed**: it stays in `by_field`, `repo_get_all`
  still returns it, and `_apply_policy_structure` reports both as
  `ENDORSEMENT_SUPERSEDES: <key> — endorsement says X, schedule said Y`.
- **The chat fast path no longer outranks retrieval.** `query_documents` answered from a
  6,000-char fact blob and returned with `score: 1.0` without ever consulting the vector
  index — and that blob keeps only the FIRST candidate per field (insertion order, not
  priority), so a value two documents disagree on was silently resolved by whichever was
  extracted first. It is now a shortcut only when the question's own key terms actually
  appear in the facts; everything else falls through to retrieval, which still gets the
  same facts prepended to its context (`_repo_facts_for_ctx`).

### P10 — Testing

`tools/test_plan_guards.py` — 30 assert-based guards, no framework, no network, no LLM
calls, one per non-trivial branch this pass touched. It **found two real misses** on
first run (a hardcoded insurer name still in an `appointed_by` example, and
`MALFORMED_AMOUNT` never firing for `1.00.000` because the two-dot check sat inside a
branch that string could not reach). Both fixed. `tools/` is now version-controlled
(P0-8), so the seven pre-existing driver scripts are finally in the repo too.

### P11 — Performance / caching

- **Cache priming in `build_repo`** — the single largest cost line in the system.
  It fanned out up to 6 concurrent `cached_complete` calls against a ~150k-token bundle
  with no priming, so every one of those first calls was a cache miss paying full input
  price. (**Item 36 replaced that bundle for the extraction stage with a compact
  cross-reference digest — the priming is unchanged and still needed.**) `repo_narrative.generate_narrative` already primes serially before fanning out;
  `build_repo` now does the same (first document serially, rest in parallel).
- **Lazy prefetch** behind `REPORT_PREFETCH_LAZY=true` (default off): builds the doc repo
  eagerly (the chat fast path and every later stage read it) and defers the expensive
  narrative/exact-fill until Report Builder is opened. Chat-only sessions stop paying.
- **`frontend/app.py:api_post` no longer uses `timeout=None`** — a wedged backend hung
  the Streamlit worker for ever. Now 900s, overridable per call.

### P12 — Persistence / versioning

- **The separation the spec asks for already exists and now has a regression guard:**
  document intelligence is `storage/doc_repo/<sid>.json`; report state is the immutable
  `report_<case>_<ts>.json` history plus the mutable `FSR.json`/`ILA.json` current
  pointer. `_generate_report_impl` runs **zero AI**, and a new upload marks prefetch
  `stale` without rewriting `FSR.json` — only the explicit "Regenerate Content"
  (`force_regenerate`) re-runs the model. That needed no work, only protecting.
- **`delete_session_index(session_id)`** added to `qdrant_manager` — the gotcha from
  item 27 is now handled properly: `client.delete_collection()` removes the collection
  from the listing but leaves `storage/vector_db/collection/<sid>/storage.sqlite` on
  disk, and the next ingest writes on top of the old points. The function drops the
  collection, calls `reset_client()` so Windows releases the sqlite handle, then
  `shutil.rmtree`s the folder.
- **`clear_workspace` clears SIX layers** (uploads, chat, vector index, doc repo,
  overrides, **field cache**). It cleared only five until item 35 / U-4 — the
  field cache is keyed by `ref_no`, not by session, so it survived a clear and
  re-injected stale values at prefetch priority 1b. (The original P12 claim of
  "all six" was wrong when written; it is true now.) It used to remove the upload
  folder and the chat rows only — the Qdrant collection, doc repo, field cache and user
  overrides all survived, so a "cleared" case kept answering chat from deleted documents
  and kept re-filling report fields from them.
- **`FSR.json`/`ILA.json` carry `revision` and `snapshot`** — the current pointer now
  names the immutable `report_<case>_<ts>.json` it came from, so a regenerated report is
  traceable to the version it replaced.

### Verification status (2026-09-02 checkpoint, after the deletion)

Re-run any time with `venv\Scripts\python.exe tools	est_plan_guards.py`.

| Check | Result |
|---|---|
| `tools/test_plan_guards.py` | **30/30 pass** (43/43 since item 35) |
| `python -m compileall backend frontend tools` | exit 0 |
| App boot | 47 routes; zero `report_prefetch` modules loaded at import |
| Schemas | ILA 37 fields / 9 sections, FSR 47 / 13 at that checkpoint (**now 43/10 and 53/14 — item 36**) |
| Clause catalogue | 33 entries load |
| Real re-render 26-27/03155 | PDF 1,875,233 B + DOCX 573,737 B |
| Real re-render 26-27/03598 | PDF 1,073,578 B + DOCX 560,089 B |
| Regression | byte-identical to the pre-deletion run; no literal `<b>`, no NUL boxes, all sections present |

Working tree at the checkpoint: 18 tracked files modified (+1,201 / -164 excluding
`__pycache__`), 1 staged deletion (`backend/api/report_prefetch.py`, -5,549), and these
new untracked files: `backend/rag/clause_catalogue.py`, `backend/data/clause_catalogue.json`,
`tools/` (now un-ignored, carries `test_plan_guards.py` + 7 pre-existing drivers),
`requirements.txt` and `CLAUDE.md` (both newly un-ignored by P0-8). Nothing committed.

**Not part of P0-P12** — `backend/api/case_api.py`, `backend/env_loader.py` and
`backend/rag/repo_narrative.py` were already modified before this pass began, and
`backend/rag/loc_match.py` was already untracked. There is also a stray 16.6 KB junk
file literally named `e:` at the repo root (captured `less` help output, unrelated);
left untouched.

### Still open after this pass

**Item 30 (below) is newer than this list** — it covers the report-spec pass and
carries its own "Still open" section.

1. ~~Per-document chunked extraction so a >60k-char policy is not truncated~~
   **DONE in item 35.3 / U-3** — `doc_repo._doc_windows` splits on page
   boundaries and merges; `REPO_BUNDLE_DOC_MAX_CHARS` is now the WINDOW size,
   and still caps the shared cross-reference bundle.
2. Migrating JIR/survey/security and loss-amount extraction from regex to structured AI
   — the policy path (item 28 + P6 here) is the template: structured extraction in
   `doc_repo`, mapping + validators in `repo_fill`, regex demoted behind `_is_blankish`.
   Ranked risk: (1) survey particulars + security, (2) loss/estimate amounts,
   (3) appointment + intimation.
3. Populating `clause_catalogue.json` with the firm's full ~352-clause reference
   (33 seeded; the file is pure data, no code change needed to grow it).
4. Optional: port `_demash_policy_text` into `rag/report_prefetch.py::_fix_spacing`,
   guarded — see item 29 / P0-7 for the hazard.
5. Optional: `git rm backend/rag/insurer_overrides.py backend/data/insurer_overrides.json`
   — orphaned by the P0-7 deletion, zero importers remain.
6. Per-case spend ledger (still parked; needs `session_id` threaded into `_openai_complete`).

---

## 30. Report-spec compliance pass (2026-09-02/03)

Driven by a user-supplied 18-phase plan (API precedence → ILA page budget), implemented
one step at a time against real case `AKG_DL_26-27_03598` (New India / Shree Ganesh
Edibles, ILA-Solar) and regression-checked against `26-27/03155` (ILA-WTG).

**Run after any change to these paths:**
```
venv\Scripts\python.exe tools\test_plan_guards.py     :: 30 guards, P0-P12
venv\Scripts\python.exe tools\test_report_spec.py     :: 58 guards, this pass
```
Both pass; `python -m compileall backend frontend tools` exit 0.

### The pipeline, as re-confirmed at the start of this pass

```
case_api._fetch_case_summary   -> mapped_fields -> _api_fields.json   (api/case_api.py:265+)
report_prefetch.precompute_report_assets
  :4121  API fields loaded, prov=website_api
  :4136  field_cache fills blanks
  :4163  profile extract (skips keys already in _api_fields)
  :4181  regex scan
  :4187  _post_process_fields(...)
  :4374  repo pipeline (doc_repo -> repo_fill -> repo_narrative)
  END    _restore_api_authoritative(...)   <- NEW, see 30.1
report.py:_generate_report_impl  no AI; overrides -> _apply_fmt -> _build_report -> renderers
```

### 30.1 API → document precedence (Phase 1/2)

**The Appointed By bug was not an extraction failure — it was a post-LLM "cleanup"
overwriting a correct API value.** `_api_fields.json` held
`Mr. Saurabh Kumar (9835425333) / kumar.saurabh@newindia.co.in`, yet the report printed
`Mr. Ch36 Nonmotor (03598 Intimation of claim Dear Sir, Greetings from AKG Surveyor …)`
while `prov` still claimed `source: website_api`.
Cause: `report_prefetch.py:4507` runs `_normalize_appointed_by(appt, full_text)` on **any**
value containing `@`, and that helper prefers the `From:` block of the intimation mail over
the value it was handed.

- **`_API_AUTHORITATIVE` + `_restore_api_authoritative(fields, prov, api_fields)`**
  (`report_prefetch.py`, next to `_is_blankish`), called once at the END of
  `precompute_report_assets`, right before the final format pass. Re-asserts every
  non-blank API value and corrects `prov`. One exit guard rather than a guard at each
  writer — ~2,000 regex lines plus several cleanup passes mutate `fields` after the API
  load, and any of them can clobber.
  Locked keys: `appointed_by, held_in_presence_of, date_of_appointment, date_of_survey,
  date_of_loss, location_of_loss, policy_no, policy_period, insurer_claim_no,
  insured_claim_no, ref_no, md_intimated_loss`.
  **`insured` / `insurer` are deliberately NOT locked** — they are enriched with the
  document address block on purpose (`_best_insured_address`).
- **"Valid API value" is `_is_blankish`** — `Awaited` / `null` / `""` / `n/a` do NOT lock a
  field, so document extraction still fills them (03598's `insurer_claim_no` is "Awaited").
- **`_normalize_appointed_by` defanged**: `left` capped at 120 chars (a `From:` line is a
  line, not mail body) and designation candidates over 60 chars skipped — it was mining
  "non motor" out of the whole mail blob to build that parenthetical.
- **"Vide" not "Email:"** — `case_api.py:275` emits `Vide:`; `report.py::_vide()` swaps it
  at render (line-anchored regex, so an address inside prose is untouched) and is wired
  into the `appointed_by` row in `_v2_regroup`, so PDF, DOCX and re-renders all agree.
  The value keeps `Mr.` and the phone number (house style across every other report).

### 30.2 All narrative content persisted once (Phase 3)

- **Real bug**: `field_cache.COMMON_FIELDS` listed `"nature_and_extent"` — a key **nothing
  writes**. The real key is `nature_extent_of_damage`, so that narrative was never cached
  and every report type paid to rewrite it. Fixed, and the three remaining
  `_NARRATIVE_SPEC` outputs (`affected_items_specification`, `page1_survey_brief`,
  `project_description`) were added: `{k for k,*_ in _NARRATIVE_SPEC} - COMMON_FIELDS` is
  now empty.
- **`nature_extent_of_damage` + `observation_and_findings` registered in
  `SECTION_OBSERVATIONS`** — same P3 disease as the `fsr_*` keys: written by
  `repo_narrative`, read straight from `raw_fields` by both renderers, in no schema, so
  invisible to `_compute_completeness`, the field cache and `_build_features`. They carry
  no `regex_hints` / `llm_question` (AI-written by design). **Zero layout risk**:
  `_build_report` skips the whole OCCURRENCE section in its schema loop and re-adds these
  via `_EXTRA_FIELDS`. Schemas were **ILA 37 / FSR 47** — the two keys were added to
  `SECTION_OBSERVATIONS` in place of two that already lived there, so the totals did
  NOT move. Verified 2026-09-04 (item 34). **Item 36: now ILA 43 / FSR 53.**

### 30.3 ILA merges the occurrence section, FSR keeps four (Phases 4/5)

- **`_obs_blocks(report, raw, is_fsr)` is now the ONE builder** for the occurrence
  section, consumed by the PDF renderer, the DOCX renderer and `_obs_features`. The three
  had already drifted (the DOCX read `obs.get("incident_in_brief")` while the PDF read
  `obs or raw`).
- **FSR** returns the four labelled blocks. **ILA** returns one `("", merged)`:
  `_merge_occurrence()` emits incident → cause → damage → findings as `➤` bullets,
  deterministic, no AI, exact-duplicate lines dropped (the same sentence commonly sits in
  two of the four fields). Both renderers skip the sub-label row when it is empty, so the
  bullets start straight under the navy section header.
- Loss narrative (`_desc_narrative`) and the EAR claim note still land last inside
  findings, unchanged.
- **Prompt-side separation**: `_SECTION_SCOPE_RULE` written once and injected into all
  four occurrence prompts (incident = what happened, cause = why, nature = what was
  damaged, observations = what we did/saw). The old loopholes that produced four rewrites
  of one paragraph — "Our inspection may be referred to in passing", "A short mention of
  the incident is fine" — replaced with `ONLY the cause` / `ONLY the damaged property`.

### 30.4 About the Insured carries no project description (Phase 6)

Fixed at all three levels:
- `repo_narrative._p_about` bans capacities/ratings (TPD, MW, MWp, KW, KVA, TPH, MTPA),
  plant configuration, equipment inventory, commissioning date.
- **`report_prefetch.py:4921`'s legacy prompt explicitly DEMANDED** "project capacity
  (AC/DC if solar), commissioning year, key infrastructure components" — rewritten.
- `report.py::_about_scrub()` drops whole sentences carrying a capacity figure or
  plant-configuration wording, at all three render sites, so prose written before the rule
  is cleaned on re-render.

### 30.5 Policy Particulars formatting + generated Sl. No. (Phases 11/12)

All inside `_normalize_si_rows` (the single SI source, so both renderers and every
re-render inherit it):
- `_si_clean_desc()` strips the policy's own outline prefix (`B. POLICY COVERAGE DETAILS`
  → `Policy Coverage Details`) and title-cases a shouting heading; a mixed-case
  description stays verbatim.
- `_si_number_rows()` generates **Sl. No. 1..N over the rows actually printed**, after
  deletions, relevance filtering and budgeting. Any serial the AI returned is discarded.
  Section headings and figure-less rows stay unnumbered — they are captions.
- `type_of_policy` added to `_CAPS_KEYS` plus a new `_WORDCAPS_KEYS`:
  `_smart_caps(v, word_wise=True)` fixes a shouting WORD inside a mixed-case string
  (`OTHER Policy` → `Other Policy`). Not the default — it would lower-case an acronym like
  "HDFC ERGO" in prose. Also applied to the page-1 "risk was covered under …" sentence.

### 30.6 Relevant Sum Insured + Excess (Phase 13)

**No new pipeline stage and no extra AI call.** The policy-structure pass already sees the
whole document bundle, so `_POLICY_STRUCTURE_QUESTION` rule 13 now asks it to read the
intimation/JIR for *what was damaged and what caused the loss*, then tag every
`sum_insured_rows` / `excess` / `addon_covers` entry with `applies_to_loss` and a ≤12-word
`relevance`. Judged from the row's label and section and the reported cause — explicitly
never from proximity to "sum"/"loss"/"premium" and never from figure size.

Safety rails, because a wrong filter hides money:
- Nothing is deleted — the flag rides along in the row; every row stays stored and editable.
- No flag (older repos) = kept. Model unsure = the prompt says return true.
- `report.py::_si_keep_relevant()` abandons the filter entirely if no row with a figure
  survives; a heading orphaned by the filter goes with its children.
- `repo_fill` falls back to all excess entries if every one came back irrelevant.
- `repo_fill._si_row()` carries `applies_to_loss` / `relevance`; `_relevant()` treats a
  missing flag as true.

### 30.7 ILA page budget — CONTENT, not typography (Phases 14/15)

*SUPERSEDED IN PART: the row/char budgets were removed in item 31.2 and
`SI_FONT_PT` is now `REPORT_FONT_PT` (11), not 9 — see item 33.3.*

**User's explicit correction, mid-pass:** do NOT hold the page count with typography.
Line spacing stays 1.5, paragraph space 6pt, **global font 11pt**, and **no
`KeepTogether`** (it reserves the block's height, which shows up as a half-page gap when
the block does not fit). An earlier attempt using ILA-only 1.15 spacing plus a
squeeze/retry loop was reverted in full — `_SQUEEZE` / `_sq()` / `_render_pdf_once` no
longer exist.

What holds the page count instead:
- **ILA word budgets in the prompts** — `repo_narrative._ILA_WORDS` + `_ila_budget(field,
  depth)`, injected per field and empty for `depth="fsr"`:
  `incident 90 · cause 80 · nature 80 · observations 190 · about 60 · project 70 ·
  preamble 70`. The rule cuts elaboration, repetition and scene-setting and says
  explicitly **NEVER cut a fact** — every date, quantity, item name, cause and finding
  stays, said once.
- **Sum Insured table spans the FULL content width** in both renderers (label on its own
  merged row above it). It used to sit inside the ~124mm value column, so every
  description wrapped to two or three lines. PDF: `_nested_sum(raw_f, total_w)` plus
  `SPAN` commands collected in `_span_rows`. DOCX: the row's two cells are merged and the
  inner columns widened to 1.8 / 11.3 / 5.5cm. `SI_FONT_PT = 9` (the one component with
  its own size); DOCX needed `_set_font(..., force_size=)` / `_cell_text(..., force_size=)`
  because item 21's `_set_font` forces `REPORT_FONT_PT` on every run.
- **Budgets with a counted overflow** (ILA only; an FSR prints everything):
  `ILA_MAX_SI_ROWS = 14`, `ILA_MAX_LIST_ITEMS = 4`, `ILA_MAX_LIST_ITEM_CHARS = 80`.
  `_si_budget()` appends one row — `… and 122 further item(s) as scheduled in the policy`;
  `_list_budget()` appends `➤ … and 19 more as per the policy schedule` and cuts a
  recited clause to a name with a trailing `…`. Nothing is ever dropped silently.
- **Empty PHOTOGRAPHS band suppressed** in both renderers when there are no photos.

Measured (real re-renders, zero LLM cost):

| Case | Before the pass | Now (cached FSR-length narratives) | With budgeted narratives |
|---|---|---|---|
| 26-27/03598 ILA | 10 | 7 | **6** |
| 26-27/03155 ILA | 31 | 8 | **7** |

The right-hand column is measured by clipping each narrative field to its word budget and
re-rendering — the two saved reports still carry narratives written before these prompts.
**03155 floors at 7**: its Policy Particulars alone is 2 pages (137-row schedule capped to
14 + count, 6 co-insurers, 24 clauses, 15 exclusions) and every page is packed to the
bottom margin. Getting it to 6 means cutting lists to ~3 items or SI to ~10 rows, which
costs real information — left as the user's call.

### 30.8 Reserve / insurer M/s / BI line (Phases 8/9/10)

- **Reserve**: `preliminary_reserve` moved out of `_AWAITED_DEFAULT_KEYS` into
  `_USER_FILL_DEFAULTS` with `USER_FILL_PLACEHOLDER = "To be filled by user"`. It is the
  surveyor's judgement, not a fact pending a document. A cached `Awaited` is converted at
  render.
- **Insurer M/s**: `_strip_ms()` applied **by field, never globally** — the `insurer` row,
  the page-1 addressee block, the running-header insurer and the preamble's "at the
  request of …". The Insured keeps `M/s.`; only the name line is touched, so an address
  containing "M/s House" survives.
- **BI**: `BI – Yet to be ascertained` was **manufactured by the pipeline, never
  extracted** — `report_prefetch` appended it to every `md_intimated_loss`, and appended a
  fixed sentence about *an inverter* (carried over from one old case) to every reserve.
  Both writers deleted, plus the two prompts that requested the placeholder.
  `report.py::_drop_bi_placeholder()` clears it from cached values at render (line-form and
  inline); a genuine BI sentence from a document is untouched.

### 30.9 The "We …" rule (Phase 7)

- **Prompt side, global**: the rule lives in `_GLOBAL_RULES`, so **every** narrative prompt
  carries it. The first sentence of a section may open with "We"; after that vary — fact
  first (`The affected component showed…`) or passive (`Relevant documents were
  verified`). Never two consecutive sentences, paragraphs or bullets starting with "We".
- **Cached prose**: `_vary_we()` unwinds only the provably safe pattern — `We <reporting
  verb> that X` means exactly `X` — and only from the SECOND such sentence on, so the
  section still opens in our own voice. Applied to section values, the occurrence block
  and About the Insured. Real 03598's About had three; now one.

### 30.10 Two root causes worth remembering

1. **`_v2_regroup.row()` only sees rows that function builds itself.** A saved report
   brings its sections with it (`sec_like`), so a transform applied only inside `row()`
   silently skips every re-render — this is why the policy-list budget, the reserve
   placeholder and the BI scrub all showed zero effect at first. **Every value rule now
   runs in one pass over all sections and tails at the END of `_v2_regroup`**
   (`_fix_rows`). Put new render-time value rules there, not in `row()`.
2. **`git checkout <file>` discarded uncommitted work.** Mid-pass I ran
   `git checkout backend/api/report.py` to undo a bad edit and lost that file's
   uncommitted P0-P12 changes. Recovered by re-implementing what the guards flagged
   (P0-6 hardcoded image paths, P6 `policy_*` in `_RICH_KEYS`, P6 clause-selection merge,
   P8 PDF `fsr_breach_warranty` + photographs for FSR, P12 `revision`/`snapshot`) — the
   guards named all five. **The P0-P12 work is still uncommitted; commit it.**

### New/changed helpers in `backend/api/report.py`

| Helper | Purpose |
|---|---|
| `_vide` | `Email:` → `Vide:` on the appointment address |
| `_about_scrub` | drops plant/project sentences from About the Insured |
| `_obs_blocks` / `_merge_occurrence` / `_as_bullets` | the one occurrence builder (ILA merged, FSR four) |
| `_si_clean_desc` / `_si_number_rows` | outline prefix + title case; deterministic Sl. No. |
| `_si_keep_relevant` / `_si_budget` / `_list_budget` | relevance filter and the ILA budgets with counted overflow |
| `_strip_ms` | insurer named without M/s (per field) |
| `_drop_bi_placeholder` | removes the manufactured BI line |
| `_vary_we` | unwinds a run of "We … that" sentences |
| `USER_FILL_PLACEHOLDER`, `SI_FONT_PT`, `ILA_PAGE_TARGET`, `ILA_MAX_*` | the tunables |

### 30.11 SI continuation header + 2×2 photo grid (2026-09-03, VERIFIED on real re-renders)

- **Step 13 — SUPERSEDED BY ITEM 33.3: the continuation now carries NO header
  (user instruction). `repeatRows` is 0 and `w:tblHeader` is gone. Original
  note kept for the reasoning:** the SI table crossing a page is fine;
  Measured first: `AKG_ILA_26-27_03598` printed the SI header on p2 and the rest of the
  table on p3 with no column header. Keeping the table whole (KeepTogether / `splitInRow=0`
  / a page break) was rejected by the user — it leaves the bottom of the previous page
  blank under the Policy Particulars heading. Fix is the continuation, not the split:
  PDF `_nested_sum` table gains `repeatRows=1`; the DOCX header row gains `w:tblHeader`.
  Both verified on the real re-render (header present on p2 AND p3, page count unchanged
  at 7). `ILA_MAX_SI_ROWS = 14` unchanged.
- **Step 14 — one grid shape for both renderers.** `_render_photos_pdf` used to pick
  1/2 per row from an aspect heuristic and `_render_photos_docx` picked 1/2/4 per row from
  megapixels — the same case produced different layouts in PDF and Word. Both now draw a
  fixed **2 × 2** grid from shared constants `PHOTO_GRID_COLS/ROWS`, `PHOTO_CELL_H_MM = 80`
  (DOCX cell 9.3 × 7.6 cm): equal cells, each photo contain-fitted inside its cell via the
  shared `_photo_ratio()` (aspect kept, never stretched; a banner-shaped photo stays short).
  A block may break between its two rows, so a short block does not leave the page below it
  empty. A short last row keeps the empty cell so the grid stays square. Verified with a
  5-photo smoke render (columns at equal x, equal row heights, PDF + DOCX; smoke outputs
  deleted).
  **Completed and re-verified 2026-09-04 on real 03598 (0/1/2/3/4/5 photos, ILA + FSR,
  PDF + DOCX, rendered into a scratch `REPORTS_DIR` so no real output was touched).**
  Two genuine defects were found and fixed:
  - **The PHOTOGRAPHS band gate did not agree with the renderers.** The gate was
    `if photo_paths:` on the raw list while both renderers filter to paths that exist,
    so a stale/missing path list printed a section header with nothing under it. New
    `_valid_photos(paths)` (next to the grid constants) is the single existence filter,
    used by both renderers, both band gates AND the two page-1 cover-photo sites — no
    `report.get("photo_paths", []) or []` remains in the file (a guard asserts that).
  - **The DOCX grid was not fixed-width.** `_render_photos_docx` set column widths with
    autofit still on, which Word ignores (item 9's lesson), so the two columns could be
    re-sized from the images. Now `t.autofit = False` plus per-cell widths.
  Measured: photos placed = photo count in both formats, both columns used, 9.3cm cells in
  Word, one 2x2 block then a short block for 5 photos in BOTH renderers, band absent at 0
  photos and at stale-only paths, no literal `<b>`, no NUL. Page counts: 03598 ILA 6 / FSR 7
  with no photos (unchanged), +2 pages with photos; 03155 ILA 8 (unchanged).
  `tools/test_report_spec.py` is now **100 checks** (+13 for Step 14).
  Note (pre-existing, NOT Step 14): the first photo is ALSO rendered as a large page-1
  cover image (`report.py:3338` PDF / `5262` DOCX); that is what pushes page 1 onto a
  second page-1-style page, not the grid.
- **Step 15 RE-RUN at the post-Step-14 state (2026-09-04).** The block below was written
  when the suite held 63 checks; Step 14 later took it to 100. Re-run in full:
  `test_report_spec.py` **110/110** (the +10 are the new Step-15 block), `test_plan_guards.py`
  30/30, `compileall` exit 0. Real generation (zero AI — prefetch `ready`, no
  `force_regenerate`) of **both** report types on **03598** and **03155**, each rendered to
  PDF and DOCX: 03598 **ILA 6 / FSR 7**, 03155 **ILA 8 / FSR 20** (an FSR is unbudgeted by
  design) — the ILA counts match 30.13, so no regression. Every output: no literal `<b>`,
  no NUL, all sections, PHOTOGRAPHS band absent (no `photo_paths`). Step 13 re-confirmed on
  real 03598: 60 SI rows stored, 32 flagged relevant, ILA prints 14 + the counted overflow
  row while the FSR prints all 32. Step 14 re-confirmed live at 0/1/4/5 photos: band appears
  only with photos, PDF grid images sit at exactly two column x-positions, DOCX places every
  photo.
  **New guard block in `tools/test_report_spec.py`** ("Step 15"): re-renders the newest saved
  report per case to PDF + DOCX and asserts non-empty, no literal `<b>`, no NUL, sections
  present, and the band suppressed when there are no photos. It renders into
  `tempfile.mkdtemp()` — `REPORTS_DIR` is set AND `env_loader.load_project_env` is stubbed,
  because `.env` reclaims `REPORTS_DIR` with `override=True` on any later load, which is why
  a plain `os.environ` set silently wrote to the real output folder.
- **Step 15 — zero-cost regression (the user's call; a real re-extraction was declined).**
  `compileall` exit 0; `tools/test_plan_guards.py` 30/30; `tools/test_report_spec.py` now
  **63** checks, 0 failed (5 added for the two steps above); all three saved reports
  re-rendered to PDF + DOCX with no literal `<b>`, no NUL boxes, every section present, and
  page counts unchanged (03598 = 7, 03155 = 8). The absent PHOTOGRAPHS band on those three
  is correct — they carry no `photo_paths` and the empty band is suppressed by design.

### 30.12 Relevant SI/Excess, deepened — loss-context selection (2026-09-04)

Naming note: **30.6 "Phase 13"** (the `applies_to_loss` flag) and **30.11 "Step 13"**
(the SI continuation header) are earlier, different things. This is the semantic
*selection* work — same numbering, third meaning. Nothing above was redone.

- **The Phase-13 SI filter was dead in production.** `_normalize_si_rows` rebuilds each
  parsed `si_ai_rows` entry into a fresh dict and never copied `applies_to_loss` /
  `relevance` into it, so `_si_keep_relevant` saw no flag on any row and kept the whole
  schedule. Both keys are carried through now. Proven on real 03598: 52 rows printed with
  no flags, 11 when flags are injected, Sl. No. still 1..N over what prints.
  (The three saved reports carry **zero** flags — they were extracted before rule 13 —
  so this changes nothing on a re-render; it needs one real re-extraction to show.)
- **The selection stage now reads the case, not just the raw documents.**
  `doc_repo.build_loss_context(fields)` builds a deterministic ≤6k-char brief —
  insured, date/location of loss, type of policy, extracted sum insured + excess, then
  `cause_of_loss`, `incident_in_brief`, `nature_extent_of_damage`,
  `observation_and_findings`, affected items (markup stripped, 900 chars/field).
  `report_prefetch` passes it to `build_repo(..., loss_context=...)`, which threads it
  into `extract_policy_structure`, where it is appended under
  `===== REPORTED LOSS (this claim) =====` with an explicit "never copy an amount or a
  wording from it into the policy structure" instruction. **No new LLM call, no new
  stage** — the policy-structure pass already existed and already judged rule 13; it was
  inferring the loss instead of being told it. One shared reading, so ILA and FSR cannot
  diverge.
- **Re-judging without a feedback loop.** A reused POLICY keeps the verdict it was
  extracted with, and on the first prefetch run the narrative did not exist yet. Policy
  and endorsement documents store `ps_ctx` (md5 of the brief); when it moves, ONLY
  `extract_policy_structure` re-runs for that document. Deliberately **not** folded into
  `to_extract` — that path drops every cached narrative, and the narrative is part of the
  brief, so the two would chase each other on every run.
- Unchanged on purpose: the safety rails (no flag = keep, all-irrelevant excess falls
  back to the whole list, a filter that would empty the SI table is abandoned, headings
  follow their children), the deterministic Sl. No., ILA-only budgets, and API precedence
  (the brief is read-only input to a prompt; it writes nothing).
- `tools/test_report_spec.py` is now **83 checks** (+20): brief content/caps/empty,
  prompt wiring both with and without context, the semantic-not-money-words rule, the
  flag surviving normalisation, relevant-only SI, relevant-only excess, all-irrelevant
  excess fallback, excess never becoming an SI row, and FSR exempt from both budgets.
  `tools/test_plan_guards.py` 30/30, `compileall` exit 0, 03598 re-renders at 7 pages and
  03155 at 8 — unchanged.

### 30.13 Step 13 local verification on real 03598 (2026-09-04) — one defect found

Guards 87/87 + 30/30, `compileall` exit 0, and a REAL re-prefetch + generation of
`AKG_DL_26-27_03598` (boiler superheater leakage, IAR policy, 4 documents).

- **The re-judge loop works.** All three POLICY documents carried `ps_ctx: None`
  (extracted 2026-09-01), so `build_repo` re-ran `extract_policy_structure` for each with
  the loss brief and nothing else — 0 documents re-extracted, no narrative dropped, 340s.
  Verdicts are genuinely semantic: Plant & Machinery SI relevant ("the damaged boiler
  superheater is plant and machinery"), MLOP time exclusion relevant, **FLOP time
  exclusion rejected — "Reported occurrence is machinery damage, not a fire loss"**.
  60 SI rows stored, 32 relevant; 4 excess entries, 3 relevant.
- **DEFECT — `_apply_fmt` was eating the JSON keys.** `_strip_md`'s markdown rule
  `_{1,2}(.*?)_{1,2}` ran over `si_ai_rows`, which is a JSON string, turning `sl_no` into
  `slno`, `value_kind` into `valuekind`, `applies_to_loss` into `appliestoloss` and
  mangling `source_file` values. So the relevance filter saw no flag on any row and kept
  all 60, section headings lost `value_kind == "section"`, and the Sl. No. numbering ran
  over rows it should have skipped. Pre-existing (v1 rows only used
  `description`/`amount`, so it never showed), surfaced by Step 13.
  **Fix: `_JSON_PAYLOAD_KEYS = {si_ai_rows, _si_deleted_keys, _clause_candidates,
  clause_selections}` skipped in `_apply_fmt`** — they are read back with `json.loads`
  and never printed, so no text normalisation belongs on them. Prose fields unchanged.
  4 guards added (payload byte-identical, underscored keys survive, an irrelevant row is
  really filtered after a full `_apply_fmt` pass, prose still de-marked).
- **Verified after the fix:** ILA **6 pages** (was 7) — 60 stored → 32 relevant → 14
  printed (`ILA_MAX_SI_ROWS` + "… and 19 further item(s)"); FSR **7 pages** — 60 → 32 →
  32, nothing budgeted. Both print the same excess (MLOP time exclusion + Section-I 5%
  deductible), neither prints FLOP or Stock. Sl. No. 1..N over figure-bearing rows only,
  headings blank. No literal `<b>`, no NUL. 03155 re-renders unchanged at 8 pages.

### Still open from this plan

1. **Full regression on a freshly PROCESSED case (was Phase 18) — still not done.**
   Everything is verified by re-rendering saved reports (zero LLM cost). The prompt-side
   work (section separation, ILA word budgets, About-the-Insured ban, the We rule) and the
   `applies_to_loss` relevance flags need one real re-extraction + regeneration of 03598 to
   be confirmed end to end. 03598's stored prefetch blob still holds the old garbled
   `appointed_by`, so the API precedence fix also lands on the next prefetch.
2. `documents_collected` on 03598 is OCR garbage (`MT/Units P. BUSINESS INTERRUPTION // :
   // : days O.`) — a separate extraction-quality issue, not touched here.

---

## 31. Policy / clause / report data-flow + performance pass (2026-09-04)

One implementation pass against a user-supplied 34-section brief, followed by a
controlled fresh-start reset. **Nothing here was verified by a real
re-extraction** — the verification was a compile check plus a zero-cost
re-render of the newest saved report as both ILA and FSR. The full test suite
was deliberately NOT run (the brief forbade it in this phase), so
`tools/test_plan_guards.py` and `tools/test_report_spec.py` have NOT been run
against these changes. **Several of their guards assert the behaviour this pass
deliberately removed** (the ILA "… and N more" budgets, the SI sub-limit rows) —
expect those to fail and to need updating, not the code.

### 31.1 The governing rule this pass established

**SCREEN == REPORT.** Whatever the report data holds is what the PDF/DOCX
prints. No renderer may replace a real extracted value with a count, an
ellipsis or a summary. Content is bounded by CLASSIFICATION and RELEVANCE —
decided once, in the pipeline — never by a row cap or a character cap in a
renderer.

### 31.2 All artificial truncation removed

`_si_budget` and `_list_budget` in `report.py` are now pass-throughs (kept as
named functions so the call sites and the docstrings explaining *why* survive).
They previously:

* cut the SI table at `ILA_MAX_SI_ROWS = 14` and appended
  `… and N further item(s) as scheduled in the policy`;
* cut each policy-list line at `ILA_MAX_LIST_ITEM_CHARS = 80` with a trailing
  `…` and appended `➤ … and N more as per the policy schedule`.

That second one is what turned *"The Policy is based on the assumption that
continuous process is being carried out in the plant"* into an ellipsis. The
constants still exist and are still imported by the guard suite; they are no
longer consulted by any live path. `doc_repo` prompt rule 15 tells the extractor
the same thing: write every value in full, never `...`, never "and N more".

**A long list now wraps and flows onto the next page.** The SI table already
repeats its header row on a continuation (item 30.11), so that is safe.

### 31.3 Sum Insured is now classified, not just filtered

`repo_fill.is_si_amount(amount)` — the deterministic qualifier. A Sum Insured
value must carry a monetary figure of **at least 4 digits** and must not match
`_SI_NON_MONEY_RE`: `%` / per cent, `covered up to` / `covered upto`, `up to`,
`in excess of`, `claim amount`, `excess`, `deductible`, `nil`, `not covered`,
`n/a`, day/hour/week/month, `whichever`, `subject to`, `minimum`, `maximum`,
`aoa`, `aoy`.

Qualifies: `3,16,81,15,444.00`, `1,06,70,08,690.00`, `Rs. 50,00,000`, `1,000`.
Rejected: `5% of claim amount`, `in excess of 1% claim amount`,
`COVERED UPTO INR 5 CR AOA;AOY`, `7 Days of Standard Gross Profit`, `Nil`,
`N/A`, `Not Covered`, `999`.

Two structural changes go with it:

* **Cover / clause / warranty limits no longer enter the SI table at all.**
  `_build_si_rows` used to emit one `sub_limit` row per add-on/clause/warranty
  carrying a limit, under a synthetic `ADD-ON COVERS` / `WARRANTIES` section
  heading — that is what filled the table with `Professional Fees Cover`,
  `Escalation Clause`, `Pair And Set Clause` and `COVERED UPTO …` captions.
  That whole block is gone. **The limit is not lost**: the policy-list builder
  now prints it beside its own cover as `➤ <name> — Limit: <verbatim>`.
* **The filter also runs at render time.** `report.py::_si_monetary_only()` is
  applied inside `_normalize_si_rows` (both the v2 and the legacy branch), so
  re-rendering an already-saved report is filtered too — the 30.10 lesson.
  A section heading orphaned by the filter is dropped with its rows;
  `_si_number_rows` then numbers 1..N over what actually prints.

Measured on the real saved 26-27/03666 report: **52 rows → 11** genuine
monetary rows (Fire & Allied Perils, Machinery Breakdown, FLOP, Building,
Plant & Machinery, the three basic covers, Total SI, IAR14 Earthquake Cover).

`_build_si_rows` reports the drop as `SI_NON_MONETARY_ROWS: N` in
`_policy_discrepancies` — flagged, never silent.

The Sum Insured caption is now **centred** above the table in both renderers
(PDF `S["_si_caption"]` with `TA_CENTER`; DOCX `_cell_text(..., align=CENTER)`).

### 31.4 Category selection: relevant in, everything else to the dropdown

Applies to **clauses, warranties, conditions, exclusions, covers/add-ons and
excess**. In `repo_fill._apply_policy_structure`:

* An item is **auto-inserted** into `fields["policy_<category>"]` only when
  `_relevant(r)` is true (the `applies_to_loss` flag from prompt rule 13) AND —
  **for clauses specifically** — the master catalogue confirmed it
  (`match_status` in `exact` / `strong`).
* Everything else becomes a row in `fields["_clause_candidates"]` carrying
  `list`, the COMPLETE `name`, `code`, `suggested_name`, `match_status`,
  `match_score`, `source_file` and a plain-English `reason`
  (`not relevant to this loss` / `not confirmed by the master catalogue`).
* Irrelevant **excess** entries go to the same list with `list: "excess"` — the
  first time excess candidates were surfaced at all.
* **Nothing is discarded and nothing unconfirmed is auto-inserted.**

The candidate rows are written AFTER the lists are built (they used to be built
at `classify_items` time, which only ever saw catalogue misses). The existing
`GET /overrides/{sid}/clauses` seeding, `POST .../clauses/select` and
`DELETE .../clauses/select/{order}` endpoints and the existing Report-Builder
expander carry them — **no new endpoint, no new table, no new page**. Selection
still does not remove the candidate, so the same one can be inserted twice.

Frontend (`frontend/app.py`, minimal edit): the target selector gained
`excess`, the candidate label shows the full name (was `[:90]`) plus the
`reason`, and the expander's title/caption now say what the list actually is.
`_generate_report_impl` already maps a selection to `policy_<list>`, so
`excess` reaches `policy_excess` in both renderers with no further change.

### 31.5 Policy Particulars formatting — heading is not a bullet

Required shape:

```
Material Damage                                    <- bold heading, NO bullet
➤ 5% of claim amount subject to a minimum of 1,000,000
Business Interruption (FLOP)
➤ 7 Days of Standard Gross Profit
```

* At source: `_apply_policy_structure` emits `<b>{heading}</b>` (no `➤`) for a
  `kind="heading"` row and for an excess claim type, with the value as `➤ …`.
  The old shape was `➤ <b>heading</b>` + `◦ value`.
* At render: `report.py::_policy_headings(v)` normalises **any** row, wherever
  it came from — `_HEAD_BULLET_RE` strips the bullet from a line that is wholly
  `<b>…</b>`, `_CHILD_BULLET_RE` (`^\s*[•➤]?\s*◦\s*`) promotes a `◦` child to
  `➤`. It runs in `_fix_rows` for the five list keys **and** `policy_excess`, so
  saved reports print the new shape on a re-render. The leading `[•➤]?` matters:
  saved data carries `• ◦ 5% …`, not a bare `◦`.

`policy_excess` and the five `policy_*` keys are already in `_RICH_KEYS`, so the
`<b>` renders as real bold in DOCX as well as PDF.

### 31.6 Loss items — no scaffolding heading, no fragmentation

* `report.py::_split_loss_spec` no longer emits
  `• <b>Loss Items Specifications:</b>` — the section already says what it is —
  and no longer splits each line at `;` into `◦` child fragments. Remaining
  lines are promoted to `➤` bullets and blank lines dropped.
* `repo_narrative._p_affected_spec` rewritten: 2–3 CONSOLIDATED bullets, one per
  damaged material, each a complete medium-length sentence opening with the
  material name in `<b>…</b>` followed by an em dash. Example given in the
  prompt. Explicit bans: no `Loss Items Specifications:` heading, no splitting
  one material across many bullets, no `...`, no "and N more", no absence
  phrases, no document attribution.

### 31.7 ILA never carries the FSR page-1 photograph

Both renderers now gate the page-1 cover photo on
`report.get("report_type") == "FSR"` — **from the report type, never inferred
from document content**. Verified by image count per page on a real re-render:
ILA `[2,1,1,1,1,1,1,1,1,6]` (2 = the two banners; 1 = the running-header logo),
FSR `[2,3,…]` — the cover photo is there for the FSR only. The PHOTOGRAPHS grid
section itself still renders for both types (item 29 / P8).

### 31.8 Header / footer are page-1-only, even when page 1 overflows

The PDF was already correct (`First` / `Later` page templates; the banners are
drawn only in `_on_first_page`). The DOCX was not: section 0 holds page 1, but
when page-1 content overflows, section 0 spans two pages and Word repeated the
footer banner on the second one. Fixed at the template level:

```python
_sec0.different_first_page_header_footer = True
_foot = _sec0.first_page_footer          # banner + "Page X of Y" live here
_sec0.footer.is_linked_to_previous = False   # ordinary footer stays empty
```

`Section.first_page_footer` needs python-docx >= 0.8.11 (1.2.0 installed).
Pages 2+ keep the text running header (logo / ref / page / date) — that is house
style, not a repeated banner.

### 31.9 Cost and latency

* **Duplicate report generation.** `precompute_report_assets` is now a thin
  wrapper holding a per-session `threading.Lock` (`_PREFETCH_LOCKS`) around the
  real body, which moved to `_precompute_report_assets(pipeline, …)`. A second
  caller that cannot take the lock returns the in-flight prefetch instead of
  starting another full billed run. This is the single choke point — the upload
  background thread, `POST /report/prefetch/{sid}/refresh` and anything the
  Streamlit poll loop fires all route through it. Report *generation*
  (`_generate_report_impl`) already ran zero AI.
* **Output truncation fixed at the source, not with a bigger budget.** The
  `OpenAI [deep] empty (output truncated) — retrying with a token budget of
  12096 / 22096` line came from a flat `max_tokens + 2048` headroom: a reasoning
  model spends completion budget on hidden reasoning BEFORE emitting a visible
  token, so at `effort=high` every deep call came back empty with
  `finish_reason=length` and paid for a doubled retry. `router._REASONING_HEADROOM`
  now sizes the headroom from the effort tier — `none 512 / low 1536 /
  medium 6144 / high 12288`. One call, no duplicate spend.
* **Model/effort** (already in `.env`, unchanged by this pass):
  `LLM_MODE=cloud`, `CLOUD_LLM_PROVIDER=openai`,
  FAST `gpt-5.6-terra` / `low`, DEEP `gpt-5.6-sol` / `medium`,
  `OPENAI_MAX_RETRIES=3`, `OPENAI_TIMEOUT=300`.  *(corrected 2026-09-04 from the
  live `.env` — item 34 / 60.1)*
  Deep reasoning is reserved for extraction/classification; nothing
  deterministic (formatting, dedup, serialisation, layout, polling) calls the
  model at all.
* **OCR fallback noise.** `engine._local_ocr_enabled()` — in
  `LLM_MODE=cloud` + `OCR_CLOUD_PROVIDER=sarvam` the path is sarvam-only by
  design (`_process_page` returns before doctr), so the doctr model is no longer
  loaded and the `doctr unavailable: …` warning per document is gone. The
  pdf2image batch is skipped entirely when `_poppler_path` is None, so
  `Unable to get page count. Is poppler installed and in PATH?` no longer fires
  once per batch before the (already existing, already working) fitz rasteriser
  takes over. **No OCR redesign, no dependency installs.**

### 31.10 Also fixed

* `_glyph_safe` maps the LaTeX-ish maths glyphs OCR returns onto typographic
  ones: `^∘` / `∘` → `°`, `℃` → `°C`, `℉` → `°F`. `25^∘C` was printing as
  `25^<box>C` because no report font has an outline for U+2218. Found by the
  re-render smoke check, pre-existing, one line at the shared `_gc` choke point.
* `doc_repo._POLICY_STRUCTURE_QUESTION` rules **14** (classify into
  excess/clause/warranty/condition/exclusion/cover FIRST, and only from what is
  left decide what is a sum insured — with the exact reject list) and **15**
  (write every value in full).

### 31.11 Clause catalogue — inspected, NOT changed

`Clauses.txt` at the **project root** (`D:\New_2.0\Clauses.txt`, 527 lines) is
the authoritative source; the brief's path `C:\New_2.0\Clauses.txt` does not
exist. The import had already been done (session S48) and was verified intact
rather than redone: **103 catalogue entries**, all 88 source blocks accounted
for, zero drops. The five records the brief called out by name are present as
reattached wording, not deletions:

| Source record | Where it lives now |
|---|---|
| `50` | merged into `50:50 Clause` |
| `for reinstating profiles or dimensions.` | wording of `Special Conditions Concerning Piling Foundation And Retaining Wall Works` |
| `for replacing or rectifying piles or retaining wall elements` | same parent |
| `the cost of installation, testing, supervision freight …` | wording of `Temporary Repairs` |
| `the replacement restoration or recompilation of an equipment …` | wording of `Incompatibility Of Undamaged Machinery` |

`Clauses.txt` was **not modified** (`git status` clean for it, no test data
added). The matcher and normaliser were **not touched** — a fuzzy ratio alone
still never auto-accepts.

### 31.12 Files changed in this pass

| File | Change |
|---|---|
| `backend/rag/repo_fill.py` | `is_si_amount` + monetary SI filter, sub-limit block deleted, category selection, excess/heading format, limits printed with their cover |
| `backend/api/report.py` | budgets neutered, `_si_monetary_only`, `_policy_headings`, `_split_loss_spec`, FSR-only page-1 photo, DOCX page-1 footer, centred SI caption, glyph map |
| `backend/rag/doc_repo.py` | policy prompt rules 14 + 15 |
| `backend/rag/repo_narrative.py` | `_p_affected_spec` rewritten |
| `backend/rag/report_prefetch.py` | per-session in-flight lock; body split to `_precompute_report_assets` |
| `backend/llm/router.py` | `_REASONING_HEADROOM` |
| `backend/ocr/engine.py` | `_local_ocr_enabled()`, poppler guard |
| `frontend/app.py` | dropdown covers all six categories incl. excess, full names, reason shown |

`.env` needed no change (already at the target configuration).

### 31.13 New / changed helpers

| Helper | Purpose |
|---|---|
| `repo_fill.is_si_amount` | the deterministic Sum Insured qualifier (also imported by the renderer) |
| `report._si_monetary_only` | render-time SI classification, so saved reports are filtered too |
| `report._policy_headings` | heading = bold, no bullet; value = bullet. Runs in `_fix_rows` |
| `report_prefetch._PREFETCH_LOCKS` / `_precompute_report_assets` | one in-flight run per session |
| `router._REASONING_HEADROOM` | effort-sized completion headroom |
| `ocr.engine._local_ocr_enabled` | skip local OCR entirely in sarvam-only cloud mode |

---

## 32. Fresh-start reset (2026-09-04)

Performed AFTER item 31, with the backend stopped (verified: no uvicorn /
streamlit / project python process — the only `python.exe` instances were
unrelated MCP servers).

**Cleared — case/runtime data only.** Directory CONTENTS removed, the
directories themselves kept:

| Path | Was |
|---|---|
| `storage/uploads` (`UPLOAD_DIR`) | 2 session dirs — also carries `.ingestion_meta.json` (the **prefetch result**) and `_api_fields.json` per session |
| `storage/vector_db` (`VECTOR_DB_DIR`) | 3 — the Qdrant `collection/<sid>/storage.sqlite` folders. Removing the folder is the only reliable wipe (item 27 gotcha) |
| `storage/generated_reports` (`REPORTS_DIR`) | 7 — report JSON history, `FSR.json`/`ILA.json` pointers, Features JSON |
| `storage/ocr_cache` (`OCR_CACHE_DIR`) | 4 — includes the `sarvam/` sub-cache |
| `storage/doc_repo` (`DOC_REPO_DIR`) | 1 — the per-session structured extraction |
| `storage/field_cache` | 1 — per-ref `common_fields` + `by_report_type` |
| `storage/photos` | 1 case folder |
| `storage/table_cache`, `storage/report_count` | extraction cache / per-case counters |

**Database (`storage/chat.db`) — rows deleted, schema and every table kept:**

| Table | Rows cleared | Why it is case data |
|---|---|---|
| `messages` | 4 | chat history for the uploaded case |
| `report_jobs` | 4 | generated-report job records |
| `user_overrides` | 1 | per-session field overrides + `clause_candidates` / `clause_selections` |
| `field_memory` | 90 | `(insured_key, field_key, value, updated_ts, edit_count)` — written by `POST /overrides/{sid}` from edits on PREVIOUS cases and re-injected into a new case with the same insured by `report_prefetch:5253 apply_memory`. Case/report-derived, not reference data, and the RC7 feedback loop the reset exists to break. |

`sqlite_sequence` emptied, `VACUUM` run. No table dropped, no schema change.

`storage/credit_spend.json` removed as well: it stood at **$18.62 of the $25
`CLAUDE_BUDGET_USD`** and would have blocked the fresh run part-way. It is a
runtime counter, not case data; the budget **guard** and the `.env` limit are
unchanged (CLAUDE.md has always documented deleting this file as the reset).

**Preserved deliberately:** `Clauses.txt` (39,283 B, unmodified),
`backend/data/clause_catalogue.json` (103 entries, loads),
`storage/company_templates/report_detailed.jinja2`, `.env`,
`Header.jpeg` / `Footer.png` / `Logo AKG.jpeg` / `Stamp.jpg`, all source,
migrations/schema, `Cases/`, `tools/`.

**Post-reset verification:** every runtime directory reports 0 entries; a
recursive sweep of `storage/` for `*.json|*.db|*.sqlite*|*.pdf|*.docx|*.jpg|
*.png|*.txt|*.pkl` returns `storage/chat.db` alone; no `*AKG*`, `report_*`,
`*_api_fields*` or `*ingestion_meta*` survives outside
`company_templates/report_detailed.jinja2`; all five DB tables report 0 rows;
the app imports with 47 routes and the catalogue loads 103 entries;
`compileall backend frontend tools` exits 0.

The two `AKG_ILA_26-27_*.pdf` files at the project root are old manual copies —
nothing in the code reads them, so they cannot be reused; left alone.

### Still open after items 31 + 32

*Superseded by the list at the end of item 33 — read that one.*

1. **The guard suites have not been run against item 31 and are expected to
   fail.** `tools/test_report_spec.py` asserts the ILA budgets (`… and N more`,
   `ILA_MAX_SI_ROWS`) and the SI sub-limit rows — exactly the behaviour item 31
   removed by instruction. Update the guards to the new contract; do not
   re-introduce the truncation.
2. Nothing in item 31 has been through a real extraction. The category
   selection, the `applies_to_loss` gating of the five lists, prompt rules 14/15
   and the rewritten affected-items prompt all need one real upload + prefetch
   + ILA/FSR generation to be confirmed end to end.
3. Item 29's list still stands: the 60k per-document extraction cap
   (`doc_repo._doc_text`), migrating JIR/survey/loss-amount extraction off
   regex, growing `clause_catalogue.json` toward the firm's full ~352-clause
   reference, and the per-case spend ledger.
4. The P0-P12 and item-30 work is **still uncommitted**, and item 31 is now on
   top of it. Commit it.

---

## 33. Report-output corrections pass (2026-09-04, after the item-32 reset)

Two user briefs, implemented in one pass on top of items 31 + 32. The first was
a screenshot-driven list of things the previous pass had NOT actually fixed in
the generated Word/PDF; the second added the Sum Insured dropdown and the
chat/RAG isolation requirements. **Verified by compile + unit + synthetic
render only — the guard suites were deliberately not run (the brief forbade
it), and nothing here has been through a real extraction.**

The governing rule from item 31 is unchanged and still holds: **SCREEN ==
REPORT**, content bounded by classification and relevance, never by a row cap,
a character cap or an ellipsis.

### 33.1 The "and N further item(s)" row — where it actually came from

Item 31 neutered `_si_budget` / `_list_budget` into pass-throughs, yet the
user's Word report still printed
`... and 71 further item(s) as scheduled in the policy`. Cause: the writer was
gone but **the row was already inside saved report data** — a report JSON
carries its sections as built at generation time (the 30.10 lesson), so any
build that still had the budget produces that row on every later re-render.

Fix is a scrub at the two shared choke points, not another writer removal:
`_SI_OVERFLOW_RE` (matches `and \d+ (further|more)`, `further item(s)`,
`as scheduled in the policy`, `as per the policy schedule`) applied
(a) inside `report.py::_si_monetary_only`, which every renderer and every
re-render passes through, and (b) inside `_v2_regroup._fix_rows` for the five
`policy_*` list keys plus `policy_excess`, where the old
`➤ … and 19 more as per the policy schedule` line lived.

### 33.2 Sum Insured — classification, then relevance, then a dropdown

**`repo_fill._build_si_rows` now returns a 3-tuple** `(rows, notes, si_cands)`.
Any caller or guard expecting `(rows, notes)` must be updated.

Four outcomes for an extracted `sum_insured_rows` entry:

| Entry | Where it goes |
|---|---|
| genuine monetary SI (`is_si_amount`: >=4 digits, not %/`covered upto`/`in excess of`/claim amount/excess/deductible/Nil/N-A/AOA/AOY/day-hour-week-month/`whichever`/`subject to`/min/max) **and** relevant | the printed table |
| genuine monetary SI, **not** relevant (`applies_to_loss` false) | stays in `si_ai_rows` (flagged) **and** becomes a Sum Insured dropdown candidate |
| printed as an SI line but with **no figure** (blank / `Nil` / `N/A` / `Not Covered` / `0` / `-`, `_SI_NIL_RE`) | Sum Insured dropdown candidate, reason "sum insured row with no monetary value in the policy" |
| really a clause / warranty / condition / exclusion / cover limit / excess / percentage / `COVERED UPTO` caption | neither — dropped from SI, reported as `SI_NON_MONETARY_ROWS`, and it still prints beside its own cover as `➤ <name> — Limit: <verbatim>` |

A section heading is structure, never a candidate.

**The dropdown is the existing one.** `_si_candidate()` emits rows shaped like
the clause candidates but with `list: "sum_insured"` plus `sl_no`, `amount`,
`level`, `section`, `value_kind`, so they ride the same
`fields["_clause_candidates"]` -> `GET /overrides/{sid}/clauses` ->
`POST .../clauses/select` path. No new endpoint, no new table, no new page.
`overrides.select_clause` copies those five extra keys into the selection when
`list == "sum_insured"`.

**Selection APPENDS, never replaces.** `report.py::_merge_si_selection(raw_rows,
sel)`:
- the candidate normally IS one of the stored rows, so the merge sets
  `applies_to_loss = True` + `selected = True` on that row rather than adding a
  second copy;
- a candidate with no matching row (a Nil line the classifier kept out) is
  inserted once, carrying its source serial;
- matching is on normalised description + digits-only amount, so re-picking the
  same candidate is idempotent;
- previously selected rows are untouched.

`selected` is a **third render-time flag** alongside `applies_to_loss` and
`relevance`, and like them it has to be copied through `_normalize_si_rows`'s
row rebuild or it vanishes (the same trap as item 30.12). `_si_monetary_only`
keeps any row carrying `selected` — that is what lets an explicitly picked
**Nil** row print as Nil (spec 35.3 point 4) while unpicked Nil rows stay out of
the table.

Source ORDER is preserved throughout; `_si_number_rows` still generates
Sl. No. 1..N over the rows that actually print, and the candidate keeps the
policy's own serial for the dropdown label.

Measured on a synthetic 6-row schedule: 2 printed, 3 candidates
(`Add On Covers` no value, `FLOP Sum Insured` Nil, `Stock at Godown` not
relevant), `Professional Fees Cover` / `COVERED UPTO INR 5 CR AOA;AOY`
rejected outright; two picks -> 4 printed rows numbered 1-4, re-pick a no-op.

`frontend/app.py`: `_CATS` gained `sum_insured`; the candidate label now shows
`[list] <sl_no>. <name>  =  <amount|Nil>  ·  <reason>`.

### 33.3 Sum Insured table — font, width, continuation

- **`SI_FONT_PT = REPORT_FONT_PT`** (11). Supersedes item 30.7's `SI_FONT_PT =
  9`. A smaller type size is not a layout tool; the table wraps and flows.
- **DOCX widths**: `nt2.autofit = False` plus a width on the header cells AND
  every data cell, `_SI_W_CM = (2.0, 10.3, 6.3)` — the PDF's 11 / 55 / 34
  proportions. Word ignores column widths while autofit is on (item 9's lesson
  again); that is exactly what opened the wide gap before Description.
- **The continuation carries NO header.** Reverses item 30.11 on user
  instruction: PDF `repeatRows=1` -> `0`, DOCX `w:tblHeader` marker removed
  (grep the file — zero occurrences is the check). Data rows continue with
  their normal borders.
- The Sum Insured caption stays centred above the table (item 31.3).

### 33.4 Insurer address is address-only

`report.py::_addr_only(v)` — deterministic, never a model rewrite. Drops a line
or a comma segment that OPENS with a contact label
(`tel/telephone/phone/ph/mob/mobile/cell/fax/e-mail/mail id/website/web/url/
contact(+no|number|person|details)/helpline/customer care/toll free/alternate/
alt/landline/whatsapp/gstin/cin`), a bare e-mail, a bare URL, and a labelled
contact sitting mid-line (`..., Tel: 022-6196 1323`). An UNLABELLED numeric
fragment is dropped only at **>=10 digits or a `1800` prefix** — a six-digit PIN
can never reach that, so postal codes, floor numbers and building/road numbers
survive. A line's own trailing comma is preserved.

Wired at three sites, all of which already funnelled through `_strip_ms`: the
PDF page-1 addressee, the DOCX page-1 addressee, and `_fix_rows` key `insurer`.
The Insured's address is untouched.

### 33.5 Regarding — a 4-line contract

`_compose_regarding_v2` rebuilt. The source is still the deterministic
`_build_regarding_text`; **no model runs at render.**

1. the loss — at most the first two sentences, and the loss sentence STOPS at
   the loss: `_PREMISES_TAIL_RE` cuts a trailing
   `at the insured premises situated at <40+ chars>` address block;
2. one short location line — the first two comma segments of
   `location_of_loss`, title-cased;
3. one survey line from `date_of_survey`, added only when the narrative has not
   already mentioned a survey/inspection;
4. the policy sentence, type + number bold, exactly once.

`_drop_coords()` (`_LATLON_RE` + `_COORD_LBL_RE`) strips
`COORDINATES- LAT ... LONG ...` and bare lat/long pairs; it runs on the base
text, on the location before it is substituted in, and again at the end.

### 33.6 Preamble and About the Insured carry no project details

`_PROJECT_SENT_RE` extended to catch `MW AC` / `MW DC` / `capacity of <digit>` /
`project capacity` / `generation capacity` on top of the existing
TPD/TPH/MTPA/MWp/KW/KVA/MVA/HP forms. `_about_scrub` (whole sentences only) now
runs on the **Preamble** AI paragraph as well as About the Insured, so prose
written before the prompt rule is cleaned on re-render. Prompt side:
`_p_preamble` lost its "one brief sentence on the project" licence and gained an
explicit no-capacity / no-coordinates ban; `_GLOBAL_RULES` gained the
no-coordinates rule so **every** narrative prompt carries it.

### 33.7 Photographs — no DOCX container, ILA still has no FSR cover pic

The `PHOTOGRAPHS` band table used to add a second, empty, bordered row under the
heading — that is the blue box in Word. Removed; the heading row is the whole
table and the 2x2 grid follows as its own tables. Item 31.7's rule is intact and
re-verified by image count per page: ILA page 1 has `2` images (the two
banners), FSR page 1 has `3` (banners + cover photo).

### 33.8 Chat / RAG — inspected, unchanged, correct

The chat requirements were already satisfied; nothing was edited. Verified by
source scan of `backend/rag/query_engine.py`: it imports **none** of
`precompute_report_assets`, `build_repo(`, `extract_pdf_text`, `ingest_files`,
so a chat question cannot trigger prefetch, report generation, policy
re-extraction or re-OCR. Retrieval and the repo fast path are both scoped
through `sanitize_id(session_id)`; the fast path is a shortcut only when the
question's own terms hit the facts, otherwise the vector index answers and gets
the same facts prepended to its context. `clear_workspace` already clears all
six persistence layers plus the in-process `_INDEX_CACHE`.

### 33.9 Prefetch / cost

Unchanged from item 31 and re-confirmed: the per-session `_PREFETCH_LOCKS`
non-blocking lock returns the in-flight prefetch instead of starting a second
billed run; `GET /report/prefetch/{sid}` is read-only; `/report/jobs/start`
returns the existing job for the same output format; `_generate_report_impl`
runs zero AI. **SUPERSEDED by item 34 / 60.1 — the live `.env` reads
`OPENAI_FAST_MODEL=gpt-5.6-terra` (low) and `OPENAI_DEEP_MODEL=gpt-5.6-sol`
(medium), retries 3, timeout 300.** Router config is read at MODULE IMPORT
(`router.py:117-144`), so an `.env` edit needs a backend restart.

### 33.10 New / changed helpers

| Helper | Purpose |
|---|---|
| `report._SI_OVERFLOW_RE` | drops a saved "and N further item(s)" row/line at render |
| `report._merge_si_selection` | append one Sum Insured dropdown pick, idempotent |
| `report._addr_only` / `_is_phone_fragment` | insurer address is address-only |
| `report._drop_coords` / `_LATLON_RE` / `_COORD_LBL_RE` | no raw survey coordinates in prose |
| `report._PREMISES_TAIL_RE` | the loss sentence stops at the loss |
| `repo_fill._si_candidate` / `_SI_NIL_RE` | Sum Insured dropdown candidates |
| `_SI_W_CM`, `SI_FONT_PT = REPORT_FONT_PT` | DOCX/PDF Sum Insured parity |

### 33.11 Files changed

| File | Change |
|---|---|
| `backend/api/report.py` | SI font/width/continuation, overflow scrub, `_merge_si_selection` + `selected` flag, `_addr_only`, `_drop_coords`, Regarding contract, Preamble scrub, `_PROJECT_SENT_RE`, DOCX photo-box removal |
| `backend/rag/repo_fill.py` | `_build_si_rows` 3-tuple, SI candidates, Nil handling |
| `backend/api/overrides.py` | SI selection carries `sl_no`/`amount`/`level`/`section`/`value_kind` |
| `backend/rag/repo_narrative.py` | Preamble prompt bans, global no-coordinates rule |
| `frontend/app.py` | `sum_insured` target, serial + value + reason in the label |
| `.env` | `OPENAI_FAST_MODEL=gpt-5.6-sol` |

### 33.12 Verification actually performed (no guard suite, by instruction)

- `compileall backend frontend tools` exit 0; the app boots with 47 routes; the
  clause catalogue loads 103 entries.
- Unit checks (scratchpad, not committed): SI classification + candidates + two
  selections + idempotent re-pick; `_addr_only` on a real ICICI Lombard block
  (toll-free / alternate / tel / email / website removed, floor + building +
  road + `Mumbai - 400064` kept); Regarding on 03598-shaped input (4 sentences,
  no coordinates, no address block, policy number once); the Preamble capacity
  sentence dropped.
- Synthetic render, ILA + FSR, PDF + DOCX, into a temp `REPORTS_DIR`: zero hits
  for `further item`, `as scheduled in the policy`, `and N more`,
  `COVERED UPTO`, `Escalation Clause`, `Tel:`, `Fax:`, a mail domain, `LAT 26`,
  `70 MW AC`, literal `<b>`, NUL — in both formats; exactly one `Sl. No.`
  header per PDF; DOCX SI header run 11.0 pt, `autofit False`, columns
  2.0 / 10.3 / 6.3 cm; PHOTOGRAPHS band table = 1 row; 3 photos placed.
- `git status`: only the intended files; `Clauses.txt` unchanged
  (md5 `a70f7196bea10c86ebff838775778988`); storage still 0 entries in every
  runtime directory and 0 rows in every `chat.db` table.

### Still open after item 33

*SUPERSEDED by the list at the end of item 35. Item 1 below is DONE (both suites
are green, item 35.6) and item 3's 60k cap is DONE (item 35.3 / U-3).*

1. **The guard suites are now further out of date and WILL fail.**
   `tools/test_report_spec.py` asserts the ILA budgets and the SI sub-limit rows
   removed by item 31, the `SI_FONT_PT = 9` and the repeated SI header from item
   30, and it calls `repo_fill._build_si_rows` expecting a 2-tuple. Update the
   guards to the current contract; do NOT re-introduce truncation, the 9pt table
   or the repeating header.
2. Nothing in items 31 or 33 has been through a real extraction. The Sum Insured
   dropdown, the category relevance gating, prompt rules 14/15, the rewritten
   affected-items prompt, the Preamble/coordinate prompt bans and the
   `applies_to_loss` verdicts all need one real upload + prefetch + ILA/FSR
   generation to be confirmed end to end.
3. Item 29's list still stands: the 60k per-document extraction cap
   (`doc_repo._doc_text`), migrating JIR/survey/loss-amount extraction off
   regex, growing `clause_catalogue.json` toward the firm's full ~352-clause
   reference, and the per-case spend ledger.
4. Everything from P0-P12 onward is **still uncommitted**. Commit it.

---

## 34. Read-only full-stack data + cost audit (2026-09-04)

Commissioned as a **READ-ONLY** audit: understand where every value comes from,
what the correct value is, where data is lost / duplicated / misclassified /
contaminated, whether token and money spend is reasonable, and whether the
frontend can be redesigned without touching the backend. **No code, storage,
`.env`, `Clauses.txt` or database was modified.** Everything below was traced in
the actual code, not taken from the sections above — several of which it
corrected (see 34.9).

Storage was empty at audit time (item 32 reset), so **no field value could be
checked against a source document**. Every "correct data" statement is about the
code path, never about a specific case value.

### 34.1 Verified architecture (what actually runs)

```
frontend/app.py (2545 ln, one Streamlit script) --HTTP--> FastAPI :8000
                                                 47 app routes, 42 under /api
UPLOAD  POST /upload                      upload.py:159
  BackgroundTask _run_ingestion           upload.py:44
    IngestionPipeline.ingest_files        ingestion.py:391
      _extract_text_from_file             ingestion.py:77
        _scanned_page_set -> scan?        ocr/engine.py:180
          yes -> extract_pdf_text (Sarvam prepass)   engine.py:1170
          no  -> route_and_extract_sync (PyMuPDF)    document_router.py
      clean_ocr_text (nlp) -> profile_document (ZERO AI, doc_intel:555)
      _chunk_documents  ingestion.py:283  rule-based, ZERO AI
      _embed_and_store  ingestion.py:537  OpenAI 3-large -> Qdrant
    daemon _background_llm_work           upload.py:101
PREFETCH  report_prefetch.py:4123 (lock) -> :4160 (body)
GENERATE  report.py:_generate_report_impl:2975   ZERO AI unless force_regenerate
CHAT      query.py:34 -> query_engine.query_documents:853
```

**There is NO ZIP handling anywhere in the product.** `zipfile` appears once, in
`sarvam_ocr.py`, to unpack Sarvam's own OCR result. `ALLOWED_EXT` =
pdf/docx/txt/png/jpg/jpeg/webp/bmp/tif/tiff. No xlsx either. Any future note
about "ZIP -> extraction -> OCR" is describing a feature that does not exist.

### 34.2 The priority chain, as 13 actual write points

| # | Layer | Where | Overwrites |
|---|---|---|---|
| 1 | website API | `report_prefetch:4194` | everything |
| 2 | field_cache | `:4213` | blanks |
| 3 | profile extract | `:4238` | skips `_api_fields` keys |
| 4 | legacy regex | `:4247` | blanks |
| 5 | repo exact-fill | `repo_fill:223` | anything not in {website_api, api, manual} — **incl. field_cache** |
| 6 | repo narrative | `:4524` | blanks (`only_missing=True`) |
| 7 | field_memory | `:5253` | blanks |
| 8 | API restore | `:5566` | the 12 `_API_AUTHORITATIVE` keys, unconditionally |
| 9 | field_cache (2nd) | `report.py:2993` | blanks |
| 10 | FSR<->ILA narrative | `report.py:117` | narrative keys |
| 11 | clause selections | `report.py:3009` | appends |
| 12 | **manual_fields** | `report.py:3037` | **everything** |
| 13 | db field_overrides | `report.py:3062` | only when `manual_fields` absent |

Effective chain confirmed: **API > manual > repo > field_cache > field_memory >
regex**. `repo_fill._PROTECTED` at `repo_fill.py:247`.

### 34.3 THE FINDING — frontend destroys Sum Insured v2 metadata (P0)

`frontend/app.py::_build_payload` (~line 2372) rebuilds every SI row as a v1 pair:

```python
_si_rebuilt.append({
    "description": _row.get("description", ""),
    "amount": merged_fields.get(_fk_p, _row.get("amount", "")),
})
```

It drops `sl_no, level, section, value_kind, source_file, source_label,
applies_to_loss, relevance, selected`. That JSON is sent as
`manual_fields["si_ai_rows"]`, and `report.py:3037` overwrites the backend value
with it **after** `_merge_si_selection` already ran at `:3040`.

Proven read-only through the real `_normalize_si_rows`:

```
BACKEND v2 rows (as prefetch produces them):
     | Section I - Material Damage |                   | level 0 | section
   1 | Plant and Machinery         | 3,16,81,15,444.00 | level 1 | main_si
     (Stock at Godown correctly filtered - applies_to_loss:false)

AFTER frontend _build_payload flattening:
   1 | Plant and Machinery | 3,16,81,15,444.00 | level 1 | main_si
   2 | Stock at Godown     | 1,06,70,08,690.00 | level 1 | main_si  <- IRRELEVANT ROW PRINTS
     (section heading GONE)
```

Four consequences, **every download, every case, both report types**:

1. Hierarchy destroyed — section headings vanish (`level 0` -> `1`, no amount,
   dropped by `_si_monetary_only`), indent gone.
2. Relevance filter blind — `_si_keep_relevant` sees no flag, prints the whole
   schedule. This is why items 30.12 / 30.13 "verified" the filter: those tests
   called `_render_pdf` on a saved report JSON **directly**, bypassing the
   frontend payload.
3. **Sum Insured dropdown selections silently discarded** (`selected` lost).
4. `value_kind:"section"` lost -> headings get serial numbers.

**Fix is 3 lines, frontend only, zero backend change:**

```python
row = dict(_row)                                     # keep every key
row["amount"] = merged_fields.get(_fk_p, _row.get("amount", ""))
_si_rebuilt.append(row)
```

The delete (`:1985`) and insert (`:2027`) paths already preserve the whole dict —
`_build_payload` is the ONLY flattening point.

### 34.4 Backend issues found — REPORTED, NOT FIXED

| ID | P | File / fn / line | Problem | Frontend-fixable? |
|---|---|---|---|---|
| U-1 | 0 | `frontend/app.py::_build_payload` ~2372 | SI v2 metadata destroyed (34.3) | **YES** |
| U-2 | 0 | `ocr/engine.py::_cache_path:980` | OCR cache keyed by **file PATH**, not content. Re-upload a corrected doc under the same name -> stale OCR served, Sarvam (content-keyed) never reached. `_scanned_page_set_cached` IS mtime-aware; the result cache is not | no |
| U-3 | 1 | `doc_repo.py::_doc_text:662` | `REPO_BUNDLE_DOC_MAX_CHARS`=60000, **head-only**. A 200-page policy (~400k chars) loses ~85% before the model sees it — endorsements / schedules at the END are invisible. Largest correctness gap in the system | no |
| U-4 | 1 | `api/upload.py::clear_workspace:236` | clears 5 layers, **not the field cache** (`ref_no`-keyed, survives). Delete a case, fix the docs, re-upload -> old values re-injected at priority 2 | no |
| U-5 | 1 | `engine.py:229` applied `:1201` | `OCR_MAX_PDF_PAGES=300` — pages 301+ never OCR'd, never indexed, never extracted, **silently**, no flag | no (needs API to expose it) |
| U-6 | 1 | `doc_repo.py:864, :481` | app-level empty-retry re-sends the **full bundle**, on top of the router's 3 HTTP retries -> up to **6 full-bundle calls per logical extraction** | no |
| U-7 | 2 | `repo_narrative.py::_NARRATIVE_SPEC:789` | `our_observations` and `observation_and_findings` use the **same** `_p_observations` builder — two full-bundle deep calls generate the same content independently, both used | no |
| U-8 | 2 | `query_engine.py:1108` | chat "sources" come from a **second, independent** `_qdrant_search_direct` — not the context that produced the answer | no |
| U-9 | 2 | `query_engine.py:1058-1090` | DuckDuckGo abstract fed into a second deep call, can replace the document answer. Non-document content in a "zero-hallucination RAG" | no |
| U-10 | 2 | `report_schema.py` | **"POLICY PARTICULARS" is in no schema.** Built ad-hoc at `report.py:2705`, picked up by `_v2_regroup` via `sec_like`. So `_compute_completeness` scores a report without checking a single policy field. Same disease P3 fixed for `fsr_*` | no |
| U-11 | 2 | `api/overrides.py::get_clause_review:152` | `if not cands:` — candidates seeded ONCE, never refreshed. A re-extraction producing new candidates never reaches the dropdown | no |
| U-12 | 2 | `report.py:5857` | `POST /prefetch/{sid}/refresh` has **no `status=="ready"` guard** — every press is a full billed run | mitigate only |
| U-13 | 3 | `llm/router.py:256-261` | `_claude_complete` never calls `record_llm_failure` — under `CLOUD_LLM_PROVIDER=anthropic` a degraded run reports clean | no |
| U-14 | 3 | `api/health.py:41` | hardcodes `ocr_scanned:"Google Cloud Vision"`; actual provider is Sarvam. The frontend prints this | no |
| U-15 | 3 | `ingestion.py::_embed_and_store:537` | never deletes prior points for a re-uploaded file — orphan chunks keep answering chat | no |
| U-16 | 3 | `doc_repo.py:1000` | `by_field` records `{value, source, doc_type}` — **filename only, NO page number**. Report-field provenance is document-level; the vector index does keep `page`. Hard dependency for any source-evidence UI | no |
| U-17 | 3 | `report.py::_normalize_si_rows` | `relevance` reason is stored and shown in the dropdown but never beside a **printed** row | **YES** |

`sanitize_id` truncates to 50 chars — two long session IDs sharing a 50-char
prefix would collide into one Qdrant collection and one upload folder. Current
AKG refs are ~19 chars, so no live risk.

### 34.5 What is CORRECT and must not be "improved"

- **One authoritative report object.** `prefetch["fields"]` -> `report["raw_fields"]`
  -> both renderers. `_generate_report_impl` runs **zero AI**. Renderers never
  re-extract, re-classify or re-determine SI / relevance. No
  DOCUMENTS->LLM->SCREEN / ->WORD / ->PDF fan-out exists.
- **PDF/DOCX parity is structural**, not maintained by hand: both call
  `_v2_regroup` (4049/5569), `_obs_blocks` (4341/5370), `_normalize_si_rows`
  (3649/5171), `_compose_preamble_paras` (4130/5600), `_compose_regarding_v2`
  (3553/5492), `_compose_page1_brief`, `_valid_photos`, `_ear_claim_note`.
- **No report-data truncation.** `_si_budget:1700` and `_list_budget:1710` are
  documented no-ops (`_list_budget` is now dead — zero callers).
  `_SI_OVERFLOW_RE` scrubs legacy "and N further item(s)" at both choke points.
- **Conflicts are flagged, never silently resolved** — `_amount_discrepancies`,
  `_policy_discrepancies`, `ENDORSEMENT_SUPERSEDES` reports both values.
- **Relevance fails open** — no flag = relevant; unsure -> prompt says true;
  empty SI table -> filter abandoned; all-excess-irrelevant -> fall back to all.
- **Chat cannot trigger extraction.** `query_engine` imports none of
  `precompute_report_assets`, `build_repo`, `extract_pdf_text`, `ingest_files`.
  Verified by source scan. Case isolation via `sanitize_id(session_id)` throughout.
- **Nothing mechanical is asked of the model** — normalization, dedup, sorting,
  Sl. No., formatting, validation, provenance, serialization, rendering,
  chunking, document classification and the loss-context brief are all
  deterministic application code.

### 34.6 Sum Insured + Policy Particulars correctness (Phases 7/8)

SI classification runs **twice with the same predicate** — `repo_fill.is_si_amount`
at build (`_build_si_rows:695`) and again at render (`_si_monetary_only:1772`
imports the same function), so no drift. Reject list `_SI_NON_MONEY_RE:644`:
`% / per cent / covered up to / upto / up to / in excess of / claim amount /
excess / deductible / nil / not covered / n-a / day / hour / week / month /
whichever / subject to / minimum / maximum / aoa / aoy`, plus >=4 integer digits.

"4+ digits does not automatically mean SI" — **satisfied**: prompt rule 14 makes
the model classify into excess / clause / warranty / condition / exclusion /
cover FIRST and only decide SI from what is left. Cover / clause / warranty
limits never enter the table; each prints beside its own cover as
`> <name> — Limit: <verbatim>`. "No artificial Nil rows" — **satisfied**: a
printed-but-figureless SI line becomes a dropdown *candidate*, and prints as Nil
only when the surveyor selects it (`selected` flag, `_si_monetary_only:1794`).

**The clause gate is the sharpest edge in the product.** Catalogue = **103
entries** (47 clause, 27 addon, 11 exclusion, 10 condition, 8 warranty); **only
10 carry a `code`**. Auto-accept needs exact normalized name / exact alias /
exact code / (ratio >=0.92 **backed by a matching code**). With 10 coded entries
the realistic path is exact-name equality against 47 clause names — so on a
policy whose wording differs at all, **every clause goes to the dropdown and
`policy_clauses` renders empty until the surveyor hand-picks**. That is the
designed safeguard, not a bug, but it decides how much manual work each report
costs and nothing in the UI signals it. Growing `clause_catalogue.json` toward
the firm's full ~352-clause reference is the single highest-leverage data task
left (pure data, no code change).

### 34.7 Cost / token / latency verdict

**Live `.env` (corrected):** `CLOUD_LLM_PROVIDER=openai`,
`OPENAI_FAST_MODEL=gpt-5.6-terra` / `low`, `OPENAI_DEEP_MODEL=gpt-5.6-sol` /
`medium` (the trailing space in `.env` is saved by `.strip().lower()` at
`router.py:134`), `OPENAI_MAX_RETRIES=3`, `OPENAI_TIMEOUT=300`. Config is read at
**module import** — an `.env` edit needs a backend restart. No hardcoded model
anywhere; `_model_pricing` falls back to sonnet (3/15) for an unknown model, and
`gpt-5.6` is priced at the 5.5 estimate (1.75/14), flagged in-code as an estimate.

**The FAST tier is effectively unused.** Its only two production call sites are
dead in the current configuration: OCR LLM cleanup is unreachable
(`_process_page` returns at the sarvam branch before layer 4) and
`llm_enrich_fields` is skipped by `LIGHT_INGEST=true`. Every billed call in a
report run is DEEP / medium. Correct for extraction and policy structure.

**Calls per case** (5 docs, 2 policies): `5 (doc extraction) + 2
(policy_structure) + 11 (narrative) = 18 deep calls`, each sending the same
shared bundle (<=600k chars ~ 150k tokens) as its prompt prefix.

| | Deep calls | Billed input | Output | Est. cost |
|---|---|---|---|---|
| Best (all cached after prime) | 18 | ~405k tok | ~40k | **~$1.27** |
| Normal (+2 app retries) | 20 | ~435k | ~45k | **~$1.39** |
| Worst (429 storm, 6x on 7 calls) | ~60 | ~1.6M | ~90k | **~$4.1** |

`CLAUDE_BUDGET_USD=25` => **~18 normal cases** before every AI call is blocked,
and blocking returns `""` which downstream `except: pass` turns into a
complete-looking report with blank narrative. `record_llm_failure` +
`/api/health.degraded` is the only signal and the UI does not surface it.

**Latency:** OCR 20-90s, embed 3-10s, UI unblocked, then prefetch 120-340s. The
critical path is the two **serial cache primes** (`doc_repo:900`,
`repo_narrative:983`) plus the two fan-outs. Both primes are **necessary** —
removing them makes every concurrent first call a cache miss and costs MORE.

**Output truncation root cause** (`OpenAI [deep] empty (output truncated)`) was
the flat `max_tokens+2048` headroom; fixed at source by `_REASONING_HEADROOM`
(`router.py:138`), sized from the requested effort. Correct fix, correctly placed.
Residual: the app-level empty-retries in `doc_repo` still sit on top (U-6).

| Axis | Verdict |
|---|---|
| QUALITY | **RISK** — architecture sound; U-1 corrupts SI on every download, U-2 / U-3 lose source fidelity |
| TOKEN EFFICIENCY | **PASS** — prefix caching, serial priming, `src_hash` reuse, incremental repo, zero mechanical LLM work |
| API COST | **RISK** — ~$1.3/case is reasonable; $25 budget = ~18 cases; U-6 amplification is real |
| LATENCY | **PASS** — 2-6 min/case, UI unblocked, no polling-driven generation |
| DUPLICATE CALLS | **RISK** — U-7, C-2, C-3 confirmed |
| MODEL ROUTING | **PASS** — no hardcoded models, effort passed through |
| OUTPUT COMPLETENESS | **RISK** — report data untruncated, but input capped at 60k/doc and 300 pages |

**Duplicate / wasteful calls, minimal safe optimization order** (none change
report data; do NOT implement without a separate decision):

1. **C-3** `query_engine:1108` — reuse the retrieval nodes as sources instead of a
   second embedding call. Removes a call **and fixes provenance** (U-8).
2. **U-7** `repo_narrative:789` — generate the observation prose once, assign to
   both keys. -1 deep call/case (~6%).
3. **C-2** `report_prefetch:4900` — the legacy consolidated 6-field call can still
   fire after the repo pipeline succeeded, because `_regarding_line` is not a
   `_NARRATIVE_SPEC` output and stays blank. Add it to the spec, or gate on
   `_repo_ok`.
4. **U-6** — drop the app-level empty-retry now that `_REASONING_HEADROOM` fixed
   the real cause. Up to -50% worst case.
5. **U-9** — remove the web-augmentation path. -1 deep call + removes a
   hallucination vector.

**MUST NOT be optimized** (each would cost correctness): the 150k-token shared
bundle (cross-document reference is the design — **item 36 revisited this: the
NARRATIVE keeps the full bundle, which is what genuinely writes from all
documents at once; per-document EXTRACTION, which was never allowed to fill a
value from another document, now gets a digest plus its own text in full**),
the two serial cache primes,
DEEP tier for extraction and policy structure, per-field narrative calls
(batching into one JSON is what truncates), `only_missing=True`, the
`applies_to_loss` re-judge, and the empty-retry for genuinely large policies
(reduce, do not delete).

### 34.8 Cache isolation — can case B get case A's data?

| Store | Key | Session-scoped? | Cleared by `DELETE /workspace/{sid}`? |
|---|---|---|---|
| uploads / `_api_fields.json` | `sanitize_id(sid)` | yes | YES |
| Qdrant | `sanitize_id(sid)` | yes | YES |
| chat.db messages | sid | yes | YES |
| user_overrides | sid | yes | YES |
| doc_repo | sid | yes | YES |
| **field_cache** | **`ref_no`** | **NO** | **NO** (U-4) |
| **field_memory** | **insured company name** | **NO** | **NO** (by design) |
| OCR cache | **file path** | path implies session | NO (U-2) |
| generated_reports | case ref in filename | ref | NO |

Three contamination vectors: field_cache (survives a clear, read at prefetch
PRIORITY 1b), field_memory (bounded by the RC7 read + write blacklists), OCR
cache (path-keyed). Effective caches that DO work: `doc_repo` `src_hash` /
`ps_ctx`, prompt-prefix caching, Sarvam content hash, `_scanned_page_set`
(abspath, mtime).

### 34.9 Corrections applied to this file

Made 2026-09-04 as part of the audit (documentation only, no code):

- **Model config** (items 31.9 and 33.9) said FAST `gpt-5.6-sol` / DEEP `gpt-5.5`.
  Live `.env` is FAST **`gpt-5.6-terra`** / DEEP **`gpt-5.6-sol`**. Corrected.
- **Schema counts** (item 30.2, item 29 verification table, Key files table)
  claimed **ILA 39 / FSR 49**. Measured live: **ILA 37 / 9 sections, FSR 47 / 13**.
  The two narrative keys ARE registered in `SECTION_OBSERVATIONS`; the totals
  never moved. Corrected in all three places.
- **`clear_workspace`** (item 29 / P12) claimed "all six layers". It clears
  **five** — the field cache survives. Corrected.
- Route count "47 routes" is right as `len(app.routes)` at that time (**49 since
  item 36**); **42** of them were under
  `/api` (5 are FastAPI's own `/`, `/openapi.json`, `/docs`,
  `/docs/oauth2-redirect`, `/redoc`).
- Item 30.11 Step 13's repeating SI header is already marked superseded by 33.3
  (continuation carries no header) — re-confirmed correct in code:
  `repeatRows=0`, zero `w:tblHeader` occurrences.

### 34.10 Frontend redesign — verdict and constraints

*IMPLEMENTED in item 35.4. The constraints below were followed: the backend
contract is unchanged, every listed control survives, and the implementation
order was kept (U-1 first, then caching, then fragments, then the shell). The
two "hard backend dependencies" were resolved differently — U-16 landed in this
same pass, so page-range provenance now exists; per-document OCR method / page
count on `GET /workspace/{sid}/files` is still not exposed.*

**READY FOR FRONTEND REDESIGN.** No backend change is required to build any of
the proposed UI: every surface calls existing endpoints with existing payloads,
and the backend already exposes one authoritative report object consumed
identically by screen, DOCX and PDF.

**Files that may change:** `frontend/app.py`, `frontend/utils/api_helpers.py`,
`frontend/utils/chat_actions.py`, `frontend/.streamlit/config.toml`, plus new
`frontend/pages/*.py`. **Everything under `backend/`, plus `.env`, `Clauses.txt`,
`backend/data/*.json`, `storage/**`, `tools/**` and `requirements.txt` must NOT
change.**

**30 UI controls must survive** (each maps to a specific endpoint): nav,
workspace select, Fetch Case Data, Index Documents, indexing poll, document
multiselect, chat send + suggestion / follow-up chips, dept / type / sub-type
selection, Refresh Now, Force Re-Extract, field edit / rename / delete / insert,
clause candidate select + remove, save / load overrides, photo upload / list /
delete, Download PDF, Download Word, Regenerate Content, Include-Section-7
toggle, hidden sections, custom fields, custom sections, credits metric, health
block.

**Current UX problems, all frontend-only:** every interaction re-runs 2545 lines
(and re-issues an uncached `GET /credits` at `:641`); prefetch polling is
`time.sleep(3); st.rerun()` at `:1074`, blocking the Streamlit worker; there is
no preview so the screen is not the report; Sum Insured is a flat list of
`si_ai_row_N` text boxes with no hierarchy / relevance / source;
selected-vs-candidate is invisible; the document list is a collapsed expander;
validation findings are buried; the 3-step wizard is ceremony for one choice;
degraded-LLM state is never shown.

**Screen != report by design** — the printed value is `fields` after ~12
render-time rules (`_v2_regroup._fix_rows:1249`, `_addr_only`, `_strip_ms`,
`_policy_headings`, `_vary_we`, `_drop_bi_placeholder`, `_norm_dates`,
`_about_scrub`, `_fsr_scrub`, `_glyph_safe`, `_normalize_si_rows`,
`USER_FILL_PLACEHOLDER`). A preview built from `report["sections"]` (returned by
`POST /report/generate`) closes most of the gap with **no second data path**;
exact visual fidelity would need a backend HTML renderer — out of scope.

**Safe implementation order:**

1. **Fix U-1** in `_build_payload` (3 lines, in place, no restructuring). Verify:
   SI table regains section headings, irrelevant rows disappear, a dropdown pick
   survives a download.
2. `@st.cache_data` on `/health` (300s), `/credits` (30s), `/workspaces` (60s).
   **Never** on `/report/prefetch` or `/overrides`.
3. Replace the `time.sleep(3)` poller with `@st.fragment(run_every="3s")`.
4. Shell (sidebar + tabs) with the existing step-3 body dropped in whole.
5. Documents tab. 6. Chat tab. 7. Policy Particulars tab (selected vs
   candidates). 8. Sum Insured tab. 9. Report workspace + preview + downloads.
   10. Error / degraded banners. 11. Retire the wizard last.

**Regression hazards:** `si_ai_row_N` / `_label_si_ai_row_N` / `_si_deleted_keys`
are index-keyed and rebuilt in **three** places (`:1985`, `:2027`, `:2372`) —
port them as a unit; `_build_payload` also applies bullet auto-formatting to 17
keys and folds inserted / deleted fields plus `_header_overrides`, so any
omission silently changes the report; `POST /overrides` learns into
`field_memory`, so a wrong payload shape teaches wrong corrections; a fragment
calling `st.rerun()` reruns only itself — audit every existing `st.rerun()`
before moving its code into a fragment.

**Two hard backend dependencies the UI must ship without:** a source-evidence
panel showing page numbers needs U-16; document cards showing OCR method and page
count need a new field on `GET /workspace/{sid}/files`. Both are
**BACKEND ISSUE — SEPARATE FIX REQUIRED.**

### Still open after item 34

*SUPERSEDED — item 35 implemented U-1 through U-16 and rebuilt the frontend.
Read the "Still open after item 35" list at the end of this file instead.*

---

## 35. U-pass: audit findings fixed + frontend rebuilt (2026-09-04)

Item 34 was a READ-ONLY audit. This pass implements it. Every fix below was made
in the actual code path, guarded, and verified locally — **no live API call, no
real document, no paid test, no `.env` / `Clauses.txt` / storage / DB change**
(verified: `Clauses.txt` md5 `a70f7196bea10c86ebff838775778988` unchanged, every
runtime storage directory still 0 entries, all four `chat.db` tables still
0 rows).

**Run after any change to these paths:**
```
venv\Scripts\python.exe tools\test_plan_guards.py     :: 54 guards (item 36)
venv\Scripts\python.exe tools\test_report_spec.py     :: 100 checks
```
Both green. `python -m compileall backend frontend tools` exit 0; the app boots
47 routes; the clause catalogue loads 103 entries.

### 35.1 The governing rules (unchanged, now enforced by guards)

* **SCREEN == REPORT** — no renderer replaces a real extracted value with a
  count, an ellipsis or a summary. Content is bounded by CLASSIFICATION and
  RELEVANCE in the pipeline, never by a cap in a renderer (item 31.1).
* **ONE report object** — `prefetch["fields"]` → `report["raw_fields"]` → both
  renderers. `_generate_report_impl` runs zero AI.
* **The frontend is VIEW + INTERACTION + STATE.** A guard now enforces it:
  *the frontend holds no second extraction or report-data path* parses every
  `frontend/**/*.py` with `ast` and fails if any **identifier** (not a docstring
  mention) names `precompute_report_assets`, `build_repo`, `extract_pdf_text`,
  `is_si_amount`, `_apply_policy_structure`, `_normalize_si_rows`,
  `cached_complete`, `get_router`, `classify_document`, `fill_exact_fields` or
  `generate_narrative`.

### 35.2 U-1 (P0) — the frontend was destroying Sum Insured data on EVERY download

The single worst defect in the system, and the reason items 30.12 / 30.13 could
"verify" the relevance filter while it did nothing in production: those tests
called `_render_pdf` on a saved report JSON **directly**, bypassing the payload.

`frontend/app.py::_build_payload` rebuilt every SI row as
`{"description": ..., "amount": ...}`, dropping `sl_no, level, section,
value_kind, source_file, source_label, applies_to_loss, relevance, selected`.
That JSON was sent as `manual_fields["si_ai_rows"]`, and `report.py:3037`
overwrote the backend's rows with it — **after** `_merge_si_selection` had
already run at `:3040`. Four consequences, on every download, every case, both
report types:

1. hierarchy destroyed — `level 0` headings became `level 1` with no amount and
   were then dropped by `_si_monetary_only`;
2. the relevance filter went blind (no flag on any row) and printed the whole
   schedule;
3. every Sum Insured dropdown pick was silently discarded (`selected` lost);
4. `value_kind:"section"` lost, so headings were given serial numbers.

Fix: `views/report/payload.py::_si_rows_for_payload` copies the whole row and
refreshes only `amount`. The delete / insert / rename paths already preserved
the dict — the payload was the ONLY flattening point.

### 35.3 Backend fixes (U-2 … U-16, C-2)

| ID | File · function | What was wrong | Fix |
|---|---|---|---|
| **U-2** | `ocr/engine.py::_cache_path` + new `_content_key` | keyed by `md5(abspath)`, so re-uploading a corrected document under the same name served the OLD OCR for ever and Sarvam was never reached | md5 of the file **bytes**, memoised on `(path, size, mtime)` with `lru_cache`; an unreadable file falls back to the path so behaviour is never worse. Side benefit: the same document in a second case is a free cache hit |
| **U-3** | `doc_repo.py` — new `_doc_windows`, `_merge_flat`, `_ps_row_key`, `_merge_policy_structure`, `extract_policy_structure_all` | `_doc_text` head-capped at `REPO_BUNDLE_DOC_MAX_CHARS=60000`, so a 200-page policy lost ~85% **silently** — the largest correctness gap in the system | split on **page boundaries** and extract each window, then merge. Flat fields fill-if-empty (earlier window wins); `policy_structure` lists are unioned and de-duplicated on `_ps_row_key`, dicts fill-if-empty. **One window = one call, byte-identical to before** — only long documents cost more. The shared bundle stays capped on purpose: it is cross-reference context, the window is the source |
| **U-4** | `api/upload.py::clear_workspace` + new `field_cache.clear_cache` | the field cache is keyed by `ref_no`, not by session, so it survived `DELETE /workspace/{sid}` — clear a case, fix the documents, re-upload, and the stale values were re-injected at prefetch priority 1b before extraction ever ran | clear it too. New `_prefetch_ref_no()` reads the ref out of `.ingestion_meta.json` **before** the upload folder holding it is removed; both that ref and the session id are tried |
| **U-5** | `ocr/engine.py::extract_pdf_text` | pages past `OCR_MAX_PDF_PAGES` (200) were never OCR'd, never indexed and never extracted, with nothing in the result to say so | WARNING naming the file and the counts, plus `page_count_total` and `truncated_pages` in the returned dict |
| **U-6** | `doc_repo._extract_one`, `extract_policy_structure(allow_retry=)` | an app-level empty-retry sat on top of the router's 3 HTTP retries; windowing would have multiplied it per window | the doubled-budget retry fires on the **first window only**, for both the flat extraction and the policy pass. The real cause was already fixed by `_REASONING_HEADROOM` (item 31.9) |
| **U-7** | `repo_narrative.generate_narrative` | `our_observations` and `observation_and_findings` use the SAME builder (`_p_observations`) with the SAME facts (`facts_occurrence`) — two full-bundle deep calls producing two independent variants of one section, both used | jobs are grouped by their **rendered prompt**: one call per distinct prompt, each field keeping its own post-processor and destination. −1 deep call per case, and the two sections can no longer disagree |
| **U-8 / C-3** | `query_engine._retrieve_context(sink=)`, `_full_text_keyword_search(sink=)` | the "sources" came from a **second, independent** `_qdrant_search_direct` run AFTER the answer — a separate embedding call whose top hits could be different chunks entirely, presented as the evidence for an answer they never contributed to | both retrieval paths append `{file, page, score}` for the chunks that ACTUALLY reach the context; `query_documents` cites those, de-duplicated per `(file, page)`. When the keyword fallback wins, the citations re-point to the keyword blocks (`_used = _kw_used`). The second search is gone |
| **U-9** | `query_engine.query_documents` | a DuckDuckGo abstract was fed to a second deep call whose output could **replace** the document answer, while the citations still named the case documents | **removed.** *Deliberate behaviour change* — the module's own comments state a document-only contract, so unverified external prose presented as document-supported findings is a defect, not a feature. Also removes one deep call. If web context is ever wanted again it must arrive as its own labelled source, never merged into a document answer |
| **U-11** | `api/overrides.get_clause_review` | `if not cands:` — candidates were seeded ONCE, so a re-extraction producing new ones could never reach the dropdown | merge by `(list, normalised name, amount)`; nothing already stored is removed (selecting still never consumes a candidate) |
| **U-12** | `api/report.refresh_prefetch` | no `status == "ready"` guard — every press queued another full billed extraction + narrative run. The in-flight lock only stops CONCURRENT runs; a completed one was re-run from scratch | new `force: bool = False`. A ready prefetch returns `{"status":"ready","started":false}`; both Re-Extract buttons send `force=true` |
| **U-13** | `llm/router._claude_complete` | never called `record_llm_failure`, so under `CLOUD_LLM_PROVIDER=anthropic` a degraded run reported clean and shipped blank narrative with HTTP 200 | registers on all three return-`""` paths (budget exhausted, HTTP error, other) |
| **U-14** | `api/health` | hardcoded `ocr_scanned: "Google Cloud Vision"` while Sarvam was configured; the frontend printed it | reads `OCR_CLOUD_PROVIDER` |
| **U-15** | `ingestion._embed_and_store` + new `qdrant_manager.delete_file_points` | a re-uploaded document produces different chunk texts, so the deterministic point ids change and the upsert **cannot** overwrite its predecessor — the superseded document kept answering chat alongside the corrected one | delete that file's points (payload filter on `file_name`, `MatchAny`) immediately before re-storing. Scoped to the files being stored, so unchanged documents are never re-embedded |
| **U-16** | `doc_repo._merge_flat(pages, page_label)` → `documents[fn]["field_pages"]` → `by_field[k]["pages"]` | provenance was document-level (filename only), which blocked any source-evidence UI | every field records the **page range** of the window that supplied it. Free — the windows already exist, no extra model call |
| **C-2** | `report_prefetch` legacy consolidated call (~4880 / 5025) | `_requested` was already need-gated, but when the repo pipeline succeeded only `_regarding_line` was still blank — and the call still sent a fixed 18,000-char context and asked for 6,000 tokens to get one sentence | context budget `max(4000, min(18000, 2400 * fields_needed))` and `max_tokens = max(900, min(6000, 750 * len(_requested)))`. Prompt content unchanged |

**Not fixed, deliberately — U-10.** "POLICY PARTICULARS" is in no schema (built
ad-hoc at `report.py:2705`, picked up by `_v2_regroup` via `sec_like`), so
`_compute_completeness` scores a report without checking a single policy field.
It affects a score, not report data, and adding a schema section risks
double-rendering. See "Still open".

### 35.4 Frontend rebuilt as a package

`frontend/app.py` went from **2,553 lines to 46**. Nothing was removed: a
field-map diff against the old file shows **0 fields lost, 0 added**, with
`LONG_FIELDS` and `BULLET_FIELDS` identical.

```
frontend/
  app.py             46   page config, state init, theme, sidebar, router
  services/
    api.py           76   the ONLY place the UI talks to the backend + cached reads
    workspace.py    203   case-scoped calls (never cached)
  state/session.py   89   DEFAULTS, init_state, reset_rb, clear_case_state
  styles/theme.py   482   one stylesheet (the old CSS + the new components)
  components/
    sidebar.py      259   nav, credits, workspace, Link Case, upload, docs, health
    case_panel.py    86   case bar, document strip, read-only Case Data grid
  views/
    chat.py         110
    report/
      __init__.py   255   wizard + tabbed workspace + reconciliation panel
      schema.py     214   FIELD_SECTIONS, LONG_FIELDS, BULLET_FIELDS, TAB_GROUPS
      context.py     58   the RB dataclass (fields / edited / per-section widget state)
      header.py     215   Common Information card + Report Header
      fields.py     304   the section editor (edit/rename/undo/delete/insert/restore)
      policy.py     341   SI rows, co-insurance table, selected-vs-candidates panel
      photos.py      67
      payload.py    132   the one place editor state becomes a backend request
      downloads.py  127   PDF/DOCX jobs, job watcher, Regenerate Content, Re-Extract
  utils/chat_actions.py  311   unchanged (per-message copy / export)
```

**Deleted:** `frontend/utils/api_helpers.py` — a dead second HTTP layer (zero
importers) still carrying the `timeout=None` bug that P11-5 fixed in `app.py`.

**Performance.** Every interaction used to re-run all 2,553 lines, including an
uncached `GET /credits`.

* `@st.cache_data`: `/health` 300s, `/credits` 30s, `/workspaces` 60s.
  **Nothing case-scoped is cached** — prefetch, overrides, fields, photos, files
  and job status are read fresh every time, because a stale value there is a
  wrong report. `invalidate_workspaces()` is called after linking a case.
* Three `st.fragment(run_every=...)` replace the three blocking
  `time.sleep(); st.rerun()` loops (indexing progress 2s, prefetch wait 3s, job
  watcher 3s). A fragment re-runs only itself and calls `st.rerun(scope="app")`
  exactly once, when the work finishes. Each returns immediately when there is
  nothing to watch, so an idle page makes no API calls.
* `services.workspace.clause_review()` memoises the candidate list per rerun in
  session state, keyed by `(session_id, _clause_tok)`; any selection bumps the
  token. It used to be re-fetched inside the section loop.
* `state.session.clear_case_state()` — switching workspace now drops every widget
  key prefixed `fld_ cf_ hdr_ _coi_ _rn_ ins_ cs_ clause_ _deleted_fields_
  _inserted_fields_ _render_gen_ _renaming_field_ chat_ro_ ph_del_`. Without it
  a value typed in case A was shown, and saved, in case B.

**UX.** Case bar on both pages (ref, document count, API-link and indexing
pills); the report editor is **7 tabs** (Overview · Policy · Loss & Project ·
Survey · Assessment · Photos · Download) instead of one endless scroll; Policy
Particulars shows **Selected vs Available candidates side by side** across all
seven categories with counts and per-item reasons; a Sum Insured summary states
rows extracted / relevant / held back **and why each held-back row is not
printed**; chat sources show file + page + score; a degraded-LLM banner appears
when `/health` reports failures.

**Gotcha found and fixed during the split:** `ctx.fields` is built before
`header.common_information()` runs, and a field rendered in the Common
Information card is skipped by the section editor (which writes
`ctx.edited[key] = ctx.fields.get(key)`). Without writing the new value back
into `ctx.fields`, every Common Information edit was silently reverted in the
payload. Both write sites now update `ctx.fields`.

### 35.5 Verification actually performed (no live API, no real documents)

| Check | Result |
|---|---|
| `compileall backend frontend tools` | exit 0 |
| App boot | 47 routes; clause catalogue 103 entries |
| `tools/test_plan_guards.py` | **43/43** (30 original + 13 U-pass) |
| `tools/test_report_spec.py` | **100/100** |
| Targeted fix suite (scratchpad `verify_fixes.py`) | 60/60 — page windows, merge rules, content cache key, SI metadata survival, SI classification, dropdown idempotence, no truncation, prompt de-dup, chat provenance, cache clearing |
| Payload parity vs the old `_build_payload` | every top-level key and **every non-SI field byte-identical**; the SI rows are the one intended difference |
| Field-map diff vs the old file | 0 fields lost, 0 added; `LONG_FIELDS` / `BULLET_FIELDS` identical |
| `streamlit.testing.v1.AppTest`, 9 render paths | 0 exceptions (chat empty / with history, wizard steps 0-2, ILA-Solar, FSR-Erection, prefetch-running, API-linked) |

### 35.6 The guard suites were repaired, not weakened

Item 33's "still open #1" said both suites would fail. They did — **11 stale
guards asserting behaviour items 31/33 deliberately replaced**, which is worse
than useless: a permanently red suite hides real regressions. All were updated to
the current contract; none were deleted or loosened.

| Guard | Was asserting | Now asserts |
|---|---|---|
| P4 `_normalize_si_rows` | a figure-less `sub_limit` row prints | it is HELD BACK (item 31.3), and prints as Nil only when `selected` (item 33.2) |
| P6 add-on excess | `➤ <b>heading</b>` + `◦ value` | `<b>heading</b>` with NO bullet + `➤ value` (item 31.5) |
| P8 sub-type, P9 discrepancies | grep `frontend/app.py` | glob `frontend/**/*.py` — the frontend is a package now |
| ILA SI budget ×2, ILA list budget ×2, FSR-vs-ILA budget ×2 | rows capped, `"… and N more"` appended, a long clause cut to `…` | **neither report type truncates anything** (item 31.2) |
| PDF `repeatRows` / DOCX `w:tblHeader` | the SI header repeats on a continuation | it does NOT (item 33.3, user instruction) |
| relevance-after-`_apply_fmt` fixture | amounts `"10"` / `"20"` | real figures — 2 digits cannot be a sum insured under item 31.3's ≥4-digit rule |

**13 new U-pass guards added** (U-1 … U-16 plus the frontend-creep AST scan), so
every fix in 35.2 / 35.3 now has a regression test. `tools/test_plan_guards.py`
also puts `frontend/` on `sys.path`, because the frontend modules import each
other as `services.api`, `views.report`, …

### 35.7 Model configuration — verified, unchanged

CODE-OBSERVED from the live `.env` + `router.py`: `LLM_MODE=cloud`,
`CLOUD_LLM_PROVIDER=openai`, FAST **`gpt-5.6-terra` / `low`**, DEEP
**`gpt-5.6-sol` / `medium`**, `OPENAI_MAX_RETRIES=3`, `OPENAI_TIMEOUT=300`,
`AUTO_SUMMARY_ENABLED=false`, `LIGHT_INGEST=true`. Read at MODULE IMPORT — an
`.env` edit needs a backend restart. **No model was changed**, and nothing was
moved DEEP → FAST for cost. The FAST tier remains effectively unused: both its
production call sites are dead in this configuration (OCR cleanup is unreachable
past the Sarvam branch; `llm_enrich_fields` is skipped by `LIGHT_INGEST`).

Estimated deep calls per normal case (5 documents, 2 short policies):
**18 → 16** (−1 from U-7, −1 from U-9), plus a much smaller C-2 call and a
capped worst case from U-6 / U-12. A long policy now costs `N` calls instead of
1 **by design** — the alternative was losing 85% of the document.
*These are ESTIMATES from the code paths; no live run was made and no token
counts were measured.*

### Still open after item 35

*Superseded by item 36 — read the list at the end of this file. Items 1 and 2
below were carried forward; U-10 (item 2) is DONE in item 36.*

1. **Nothing in items 31, 33, 34 or 35 has been through a real extraction.**
   One real upload + prefetch + ILA/FSR generation would confirm end to end: the
   window-merge output on an actual >60k policy, content-keyed OCR against a real
   re-upload, stale-vector deletion against a live Qdrant collection, U-7's
   collapsed narrative, the Sum Insured dropdown, category relevance gating,
   prompt rules 14/15 and the `applies_to_loss` verdicts.
   **This is the single highest-value next action.**
2. **U-10** — "POLICY PARTICULARS" is in no schema, so `_compute_completeness`
   scores a report without checking a single policy field. Affects a score, not
   report data; adding the section risks double-rendering in `_v2_regroup`.
3. Grow `clause_catalogue.json` from 103 toward the firm's full ~352-clause
   reference. Pure data, no code change, and the single biggest lever on how much
   manual clause-picking each report costs — with only 10 coded entries,
   auto-accept realistically needs exact name equality against 47 clause names,
   so on a policy whose wording differs at all EVERY clause goes to the dropdown
   (34.6).
4. Migrate JIR / survey / security and loss-amount extraction from regex to
   structured AI. The policy path is the template: structured extraction in
   `doc_repo`, mapping + validators in `repo_fill`, regex demoted behind
   `_is_blankish`. Ranked risk: (1) survey particulars + security,
   (2) loss / estimate amounts, (3) appointment + intimation.
5. Per-case spend ledger — still parked; needs `session_id` threaded into
   `_openai_complete`.
6. Minor, known: `sanitize_id` truncates at 50 chars (no live collision — AKG
   refs are ~19 chars); `field_memory` stays insured-keyed across cases **by
   design**, bounded by the RC7 read/write blacklists.
7. **Everything from P0-P12 onward is STILL UNCOMMITTED**, and item 35 is now on
   top of it. Working tree at this checkpoint: ~20 tracked backend files
   modified, `frontend/app.py` rewritten, `frontend/utils/api_helpers.py`
   deleted, and untracked `frontend/{services,state,styles,components,views}/`,
   `tools/`, `CLAUDE.md`, `requirements.txt`, `backend/rag/clause_catalogue.py`,
   `backend/data/clause_catalogue.json`. **Commit it.**

---

## 36. V-pass: targeted document/page-aware extraction (2026-09-05)

**DATE** 2026-09-05 · **TASK** implement the remaining items from the item-34
audit and the item-35 "still open" list: eliminate the conceptual ~150k-token
full-bundle extraction path without truncating anything, make long-document
windowing safe at its boundaries, close U-10, and measure instead of estimate.

Built on top of items 29-35. **Nothing from those passes was reverted.** Every
previous fix (SI metadata preservation, content-keyed OCR, page windows, field
cache clearing, retry control, narrative de-duplication, chat provenance, the
web-augmentation removal, the prefetch ready guard, page provenance, vector
replacement cleanup, the right-sized legacy call, the frontend package,
fragment polling, payload parity) is still in place and still guarded.

**Run after any change to these paths:**
```
venv\Scripts\python.exe tools\test_plan_guards.py     :: 54 guards
venv\Scripts\python.exe tools\test_report_spec.py     :: 100 checks
```
Both green. `python -m compileall backend frontend tools` exit 0; the app boots
**49 routes** (2 new: `GET /api/llm/stats`, `POST /api/llm/stats/reset`).

### 36.1 PROBLEMS FOUND

| # | Problem | Where | Severity |
|---|---|---|---|
| V-1 | **The full document bundle was the prefix of every extraction call** — up to 600k chars / ~150k tokens — while the prompt forbade filling a value from any document but one and told the model to use the rest only "to disambiguate". On a windowed document the text was sent TWICE (once in the bundle, once in the prompt). | `doc_repo.build_repo`, `_extract_one`, `extract_policy_structure` | high (cost + truncation risk) |
| V-2 | **The ~9k-char field menu was re-sent inside every extraction prompt.** It is byte-identical on every call — the single largest repeated, cacheable payload in the run, sitting in the one place (the user message) that is never cached. | `doc_repo._build_doc_question` | medium (cost) |
| V-3 | **Window boundaries were hard.** A schedule row, an SI line or a clause running across a page break could be cut in half and appear whole in NEITHER window. | `doc_repo._doc_windows` | medium (correctness) |
| V-4 | **A page-less document could not be split at all.** DOCX / TXT / images are extracted as ONE page, so a 2.6 MB policy wording delivered as `.docx` went to the model whole — the exact failure U-3 fixed for PDFs, still open for every other format. | `ingestion._extract_text_from_file` → `doc_repo._doc_windows` | high (correctness) |
| V-5 | **U-10, still open from item 35.** "POLICY PARTICULARS" was in no schema, so `_compute_completeness` scored a report without checking one policy value, and the field cache / `_build_features` could not see them either. | `report_schema.py`, `report.py` | medium |
| V-6 | **`sum_insured_table` was reported missing on EVERY report ever scored.** It is `required=True` and is what both renderers key on, but the figures live in `si_ai_rows` — the score never had a way to see them. Found while fixing V-5. | `report.py::_compute_completeness` | medium |
| V-7 | **The BM25 corpus cache was never invalidated by anything.** Collection-scoped (so no cross-case leak) but 300s-lived: after a corrected document was re-uploaded, or a workspace cleared, the keyword fallback kept answering from the SUPERSEDED chunks — precisely what U-15's stale-vector delete exists to prevent. | `hybrid_retrieval._LEXICAL_CACHE` | high (correctness) |
| V-8 | **`delete_file_points` matched one payload shape only.** Cloud mode stores node metadata flat in the Qdrant payload; the llama_index local path nests it under `metadata`. Matching `file_name` alone makes U-15 a silent no-op in the other mode. | `qdrant_manager.delete_file_points` | medium |
| V-9 | **A finished report artifact was re-downloaded on every rerun.** `st.download_button` re-renders on every interaction, and its `data=` came from a fresh `GET /report/jobs/{id}/download` — a 2 MB PDF pulled from the backend again on every keystroke in the field editor. | `frontend/views/report/downloads.py` | medium (latency) |
| V-10 | **Job status was polled four times per render pass** — twice by the two format columns, twice again by the watcher fragment — and the fragment fires every 3s. | same | low |
| V-11 | **The lexical-corpus cap (`HYBRID_MAX_POINTS`, 5000 chunks) was silent.** Not currently reached, but a case that exceeded it lost the tail of its keyword index with nothing in the log. | `hybrid_retrieval._scroll_all_points` | low |
| V-12 | **A merged lexical block had no provenance.** `query_documents` merges keyword blocks into the context for subsection queries; that path had no `sink`, so those blocks became invisible evidence behind a cited answer. | `query_engine.query_documents` | low |
| V-13 | Cost and token figures everywhere in this file were **code-based estimates**, because the per-call provider numbers were logged and then discarded. | `llm/router.py` | — |

**Investigated and found already correct — not changed:** the truncated-JSON
salvage in `_parse_json_lenient` (it already recovers the fields that arrived
from a cut-off object — guarded now as V-9); retry layering (HTTP retries ×3,
one app-level empty-retry restricted to the FIRST window, one truncation retry
that consumes a retry slot rather than adding one); prefetch double-start (the
per-session non-blocking lock plus the `status=="ready"` guard both hold); case
isolation in every retrieval path (`sanitize_id(session_id)` throughout); the
C-2 legacy consolidated call (already need-gated and right-sized); ZIP handling
(there is none in the product — `zipfile` appears once, inside `sarvam_ocr` to
unpack Sarvam's own result); rule-based chunking (still verbatim, still zero AI).

### 36.2 THE TOKEN ARCHITECTURE — what changed and why

**Before**

```
        ┌──────────────────────────────────────────┐
        │  FULL BUNDLE  (every document, ≤600k ch) │  ← cached prefix
        └──────────────────────────────────────────┘
              │            │             │
   extraction call    policy call   narrative call
   + field menu       + rules       + facts
   (+ window text, but only if the doc needed >1 window)
```
Every extraction call reasoned over the whole case to fill fields from ONE
document. The prompt it was actually judged on was two orders of magnitude
larger than the task.

**After**

```
  ┌───────────────┐        ┌──────────────────────────────┐
  │ XREF DIGEST   │        │  FULL BUNDLE (unchanged)     │
  │ name · type   │        │  every document, ≤600k chars │
  │ pages · head  │        └──────────────────────────────┘
  │ identity lines│                      │
  └───────────────┘                narrative calls
     │        │                    (genuinely write from
     │        └── policy-structure   all documents at once)
     │            call + rules + THIS WINDOW's text
     │
     └── + FIELD MENU  ─ flat extraction call
                        + short header + THIS WINDOW's text
```

* `_build_xref_digest(groups, doc_types)` — per document: name, type, page
  count, the opening slice (`REPO_XREF_DOC_CHARS`, default 2500) and up to 8
  identity lines found deeper in (policy/claim number, insured, insurer, policy
  period, dates, sum insured, invoice/FIR/ref numbers). Total capped by
  `REPO_XREF_MAX_CHARS` (default 60000). Measured at **~10% of the bundle**.
* `_field_menu_block()` — the required JSON shape, ~9k chars, moved out of the
  per-call prompt into the cached prefix. `_build_doc_question` is now **544
  chars** instead of ~9.5k. The menu itself is unchanged: every document is
  still asked for the full union of fields.
* The policy-structure prefix is `xref` alone, which is a strict PREFIX of
  `xref + menu`, so those calls still hit the same cached tokens.
* **Every extraction call now reproduces the text it must read.** The old
  single-window prompt pointed at the bundle ("the full document text is in the
  cached context above") — with a digest prefix that pointer would name text
  the model was never given, so both paths were unified.

**Nothing was truncated to achieve this.** Every document is still read end to
end; it is read by ITS OWN call instead of by all of them.

### 36.3 MEASURED before/after (characters, no API call)

Modelled with the real `_doc_windows` / `_build_cache_bundle` /
`_build_xref_digest` over synthetic cases; both architectures computed exactly.
Scratchpad `measure3.py`. **Characters, not tokens** — no tokenizer is
installed and inventing one would be a fabricated measurement (~4 chars/token
is the usual ratio for this text). "billed" applies the ~10% repeated-prefix
discount that prompt caching gives.

| Case | Metric | Before | After | Δ |
|---|---|---:|---:|---:|
| typical — 5 docs, 40-page policy | billed chars | 958,967 | 681,365 | **−28.9%** |
| | largest single prompt | 205,379 | 82,443 | **−59.9%** |
| small — 3 short docs | billed chars | 103,081 | 111,410 | **+8.1%** |
| | largest single prompt | 61,593 | 47,462 | **−22.9%** |
| heavy — 200-page policy + endorsement | billed chars | 3,903,210 | 3,017,798 | **−22.7%** |
| | largest single prompt | 211,165 | 79,911 | **−62.2%** |

**The small case genuinely costs ~8% more and that is documented, not hidden.**
With only four calls the new prefix is not amortised and the document text is
now sent in the request instead of being read out of an already-cached bundle.
In absolute terms it is ~2k tokens (fractions of a cent), and it buys a 23%
smaller largest prompt. A dual-path branch keyed on bundle size would recover
it, at the price of two prompt shapes to keep correct forever — not taken.

**LLM call count per case is unchanged** except where a document is longer than
one window, where it is `N` calls instead of 1 **by design** — the alternative
was losing 85% of the document (U-3).

### 36.4 BACKEND FIXES

| Issue | File · function | Root cause | Fix |
|---|---|---|---|
| V-1 | `doc_repo.build_repo` / `_extract_one` / `extract_policy_structure(_all)` | the bundle was serving a disambiguation role that a few identity lines per document fill | two contexts: `xref` digest for extraction, full `cache_bundle` for narrative; the window text always reproduced in the request |
| V-2 | `doc_repo._field_menu_block` / `_build_doc_question` | a byte-identical 9k-char block sat in the uncacheable user message | moved into the cached prefix (`xref_flat`) |
| V-3 | `doc_repo._doc_windows` | hard page boundaries | `REPO_WINDOW_OVERLAP_PAGES` (default 1) repeats the tail page at the head of the next window; duplicates are harmless — `_merge_flat` is fill-if-empty and `_merge_policy_structure` de-duplicates on `_ps_row_key`. The carry is capped at half a window so a window always has room for new text. Set to 0 to disable |
| V-4 | `doc_repo._split_oversized` (new) | DOCX/TXT/image = one page, so there was no boundary to split on | an over-long page is split at paragraph boundaries, then line boundaries, then (last resort) hard; parts are labelled `[p1.1]`, `[p1.2]`, … **The concatenation of the parts is the source, byte for byte** (asserted). A 2.65 MB one-page DOCX becomes 45 lossless windows |
| V-5 | `report_schema.SECTION_POLICY_PARTICULARS` (new), `POLICY_PARTICULAR_KEYS` (new) | the report's biggest section was in no schema | 6 FieldDefs registered (`policy_clauses/_warranties/_conditions/_exclusions/_addon_covers`, `co_insurance_rows`), **deliberately NOT `required`** — a policy with no warranties is not incomplete, and scoring it as a deficiency would be a wrong answer. `si_ai_rows` is deliberately not a FieldDef (it is a JSON payload that must never render as a text row) but IS in `POLICY_PARTICULAR_KEYS`. Schemas: **ILA 43 fields / 10 sections, FSR 53 / 14** (was 37/9 and 47/13) |
| V-6 | `report.py._REQ_ALIASES`, `_field_present`, `_compute_completeness` | required `sum_insured_table` is empty by design; the figures live in `si_ai_rows` | alias resolution, plus a per-section breakdown and an explicit `policy_particulars` report (`present` / `absent` / `score`) beside the score rather than folded into it |
| V-7 | `hybrid_retrieval.invalidate_lexical_cache` (new) | nothing invalidated the 300s BM25 corpus | called from `IngestionPipeline.ingest_files` (beside the existing `invalidate_index_cache`) and from `clear_workspace` |
| V-8 | `qdrant_manager.delete_file_points` | one payload shape matched | `Filter(should=[file_name, metadata.file_name])` — OR, so both modes are covered |
| V-11 | `hybrid_retrieval._scroll_all_points` | silent cap | WARNING naming the collection and the cap |
| V-12 | `query_engine.query_documents` | the subsection lexical merge had no `sink` | it does now, and those blocks are extended into `_used`, so they are citable |
| V-13 | `llm/router.record_llm_call` / `get_llm_stats` / `reset_llm_stats` (new) | telemetry was logged and discarded | process-local accumulator: calls, input/cached/output/reasoning tokens, cost, retries, truncations, failures, wall time — split by task and by model. No I/O, no secrets, `try/except` throughout so telemetry can never break a run |

### 36.5 FRONTEND FIXES

The item-35 package structure is unchanged and correct — this pass only removed
wasted network traffic. **No new file was needed.**

| Issue | File | Fix |
|---|---|---|
| V-9 | `services/workspace.download_job` | memoised by job id in session state — a finished artifact never changes. Dropped when "Regenerate" clears the slot |
| V-10 | `services/workspace.job_status` | 1.5s TTL memo, so the two format columns and the watcher fragment issue ONE GET per job per render pass instead of four |
| — | `services/workspace.list_photos` | memoised per rerun behind a `_photo_tok` bumped by upload/delete. The gallery lives in an expander, and Streamlit runs an expander's body whether or not it is open — so this was one HTTP GET on every keystroke |

Everything else was audited and left alone: three `st.fragment(run_every=...)`
pollers (no blocking `time.sleep` loops remain), `@st.cache_data` on
installation-level reads only (health 300s / credits 30s / workspaces 60s) and
never on case data, `clear_case_state()` dropping every case-scoped widget key,
and the AST guard that forbids the frontend from importing any backend
extraction or report-data function.

### 36.6 THE FINAL ARCHITECTURE

```
REAL CASE DOCUMENTS  (pdf · docx · txt · png/jpg/tif — no ZIP path exists)
        │
DOCUMENT IDENTIFICATION      ingestion._extract_text_from_file
        │                    doc_repo.classify_document  (local, no AI)
SCAN DETECTION               ocr.engine._scanned_page_set  (image coverage ≥60%)
        │
OCR ONLY WHEN REQUIRED       pdfplumber/PyMuPDF for digital · Sarvam for scans
        │                    cache keyed by CONTENT (U-2), page cap reported (U-5)
NORMALISED TEXT + PAGES
        │
        ├── PAGE-PRESERVING CHUNKS  rule-based, verbatim, zero AI (RC11)
        │        │
        │   EMBEDDINGS  text-embedding-3-large
        │        │
        │   QDRANT  one collection per case; a file's prior points deleted
        │        │  before re-storing (U-15); BM25 corpus invalidated with it (V-7)
        │        │
        │   RETRIEVAL  hybrid vector + keyword, case-scoped, the chunks that
        │              actually build the context are the cited ones (U-8)
        │
        └── DOCUMENT/PAGE-AWARE WINDOWS   doc_repo._doc_windows
                 page boundaries · 1-page overlap · oversized pages split at
                 paragraph boundaries · nothing truncated
                     │
             TARGETED EXTRACTION per window
                 prefix: xref digest (+ field menu for the flat pass)
                 request: the window's own text, in full
                     │
             PARALLEL, BOUNDED    first call serial to prime the cache,
                 then ThreadPoolExecutor(max_workers ≤ 6)
                     │
             DETERMINISTIC MERGE  _merge_flat (fill-if-empty, page-labelled)
                 _merge_policy_structure (union + _ps_row_key de-dup)
                     │
             VALIDATION   repo_fill validators — flag, never repair
             CLASSIFICATION  is_si_amount · policy prompt rules 14/15
             RELEVANCE    applies_to_loss judged against build_loss_context
             USER SELECTION  candidates → the overrides dropdown
                     │
        ONE NORMALIZED report_data  (prefetch["fields"] → report["raw_fields"])
                     │
              ┌──────┴──────┐
           SCREEN      WORD / PDF        both from the same object;
                                          _generate_report_impl runs ZERO AI
```

### 36.7 TESTS RUN

| Check | Result |
|---|---|
| `tools/test_plan_guards.py` | **54/54 pass** (43 previous + 11 new V-guards) |
| `tools/test_report_spec.py` | **100/100 pass** |
| `python -m compileall backend frontend tools` | exit 0 |
| App boot | **49 routes**, clause catalogue 103 entries |
| Synthetic render (scratchpad `smoke_render.py`) | ILA + FSR, PDF + DOCX, into a temp `REPORTS_DIR`: exactly ONE "POLICY PARTICULARS" section, no duplicate rows, no raw JSON printed anywhere, irrelevant SI row filtered, insurer contact details stripped, no literal `<b>`, no NUL. ILA 3 pages / FSR 4 |
| Context measurement (`measure3.py`) | the table in 36.3 |
| Frontend render smoke (`ui_smoke.py`, `streamlit.testing.v1.AppTest`) | 8 paths (chat empty · chat with sources · wizard 0/1/2 · ILA-Solar workspace · FSR-Erection workspace · prefetch-running): **0 exceptions, 0 duplicate API calls** |

**New guards (V-1 … V-11):** digest is a fraction of the bundle and names every
document · no prompt still points at bundle text · the field menu is in the
prefix and out of the per-call question · windows overlap, cover every page and
stay disable-able · POLICY PARTICULARS is in both schemas and in completeness,
optional not required, and `sum_insured_table` resolves through `si_ai_rows` ·
telemetry records and resets · the BM25 cache has an invalidator and both
callers use it · the stale-vector delete matches both payload shapes · a
truncated answer keeps the fields that arrived · a long policy's structure pass
is windowed and de-duplicated and each window's own text reaches its call · a
page-less document is split losslessly.

### 36.8 LIVE VERIFICATION

**NOT LIVE VERIFIED.** No API call was made, no document was uploaded, no paid
operation was run, and storage is still empty from the item-32 reset (verified:
every runtime directory 0 entries). `Clauses.txt` unchanged, `.env` unchanged,
`chat.db` untouched.

What that leaves unproven, in the order it would be worth proving:

1. **Extraction QUALITY under the digest.** The architecture is provably
   lossless — every document is read in full by its own call — but whether the
   model resolves an ambiguous value as well from the digest as from the full
   bundle can only be shown by extracting a real case and diffing the fields.
   The prompt has always forbidden filling a value from another document, so
   the digest serves the only role the bundle was allowed to play; this is the
   main residual risk of the pass.
2. Window overlap and the oversized-page split on a real >60k policy (the
   merge and coverage are unit-proven; OCR'd page text is not).
3. Content-keyed OCR against a real document replacement.
4. Stale-vector removal and the BM25 invalidation against a live Qdrant
   collection.
5. The measured telemetry itself — `GET /api/llm/stats` after one real run
   turns every ESTIMATED figure in this file into a MEASURED one. Reset it
   (`POST /api/llm/stats/reset`) immediately before the run.

**How to do it, cheaply and in one go:** reset the stats, upload one real case,
let prefetch finish, generate ILA and FSR, then read `/api/llm/stats` — calls,
cached vs uncached input tokens, output tokens, reasoning tokens, retries,
truncations and cost, split by task and model. That single run answers 1-5.

### 36.9 REMAINING RISKS

1. **The item-35 list is still open at its head: nothing since item 31 has been
   through a real extraction.** This pass adds to what needs that one run.
2. Extraction quality under the digest (36.8 #1) — the one genuinely
   judgement-dependent change in this pass.
3. `clause_catalogue.json` is 103 entries against the firm's ~352-clause
   reference, and only 10 carry a code. Auto-accept realistically needs exact
   name equality against 47 clause names, so on a policy whose wording differs
   at all EVERY clause goes to the dropdown. Pure data, no code change — still
   the single biggest lever on how much manual clause-picking a report costs.
4. JIR / survey / security and loss-amount extraction is still ~2,000 lines of
   label regex. The policy path is the template.
5. Per-case spend ledger still parked (`session_id` is not threaded into
   `_openai_complete`). The new telemetry is per-process, not per-case.
6. The small-case +8.1% context cost in 36.3 — accepted deliberately.
7. `sanitize_id` truncates at 50 chars (no live collision: AKG refs are ~19);
   `field_memory` stays insured-keyed across cases by design, bounded by the
   RC7 read/write blacklists.
8. **Everything from P0-P12 onward is STILL UNCOMMITTED.** Commit it.

### 36.10 New env knobs (all optional, code defaults apply — none set in `.env`)

| Var | Default | Effect |
|---|---|---|
| `REPO_XREF_DOC_CHARS` | 2500 | opening slice per document in the extraction digest |
| `REPO_XREF_MAX_CHARS` | 60000 | total cap on the digest |
| `REPO_WINDOW_OVERLAP_PAGES` | 1 | pages repeated at the head of the next window; 0 disables |
| `REPO_BUNDLE_DOC_MAX_CHARS` | 60000 | window size (and per-doc cap in the narrative bundle) — unchanged |

### 36.11 FILE CLASSIFICATION

| File | Type | Modified | Reason |
|---|---|---|---|
| `backend/rag/doc_repo.py` | extraction core | **yes** | digest, field-menu prefix, window overlap, oversized-page split, prompt rewiring |
| `backend/rag/report_schema.py` | schema | **yes** | `SECTION_POLICY_PARTICULARS`, `POLICY_PARTICULAR_KEYS` (U-10) |
| `backend/api/report.py` | assembly + renderers | **yes** | `_compute_completeness` aliases, section + policy-particulars breakdown |
| `backend/llm/router.py` | provider | **yes** | telemetry accumulator |
| `backend/api/health.py` | API | **yes** | `GET /llm/stats`, `POST /llm/stats/reset` |
| `backend/rag/hybrid_retrieval.py` | retrieval | **yes** | `invalidate_lexical_cache`, cap warning |
| `backend/rag/ingestion.py` | pipeline | **yes** | invalidate the BM25 corpus on re-ingest |
| `backend/api/upload.py` | API | **yes** | invalidate the BM25 corpus on clear |
| `backend/vectordb/qdrant_manager.py` | vector store | **yes** | delete matches both payload shapes |
| `backend/rag/query_engine.py` | chat | **yes** | provenance for the merged lexical blocks |
| `frontend/services/workspace.py` | frontend service | **yes** | artifact + job-status + photo memoisation |
| `frontend/views/report/downloads.py` | frontend view | **yes** | drop the memo when a job slot is regenerated |
| `tools/test_plan_guards.py` | guards | **yes** | U-3 guard updated to the overlap contract; 11 V-guards added |
| `.env`, `Clauses.txt`, `backend/data/*.json`, `storage/**`, `chat.db` | data / config | **no** | out of scope by instruction |

### 36.12 FINAL STATUS

**READY FOR PRODUCTION WITH KNOWN NON-BLOCKING RISKS.**

Nothing here reduces document coverage, source fidelity, extraction
completeness, relevance accuracy, SI correctness, policy particulars,
provenance or case isolation — several of those improve. The blocker is not a
defect: it is that this system has not been run against a real case since item
31, and one real upload + prefetch + ILA/FSR generation would confirm the whole
chain and turn the estimates into measurements.

---

## 37. Frontend redesign — a workflow-shaped UI (2026-09-05)

**FRONTEND ONLY.** Zero backend files were touched: `backend/**`, `.env`,
`Clauses.txt`, `backend/data/**`, `storage/**` and `tools/**` are byte-identical
to the state item 36 left them in (verified by mtime — every backend file in the
working tree was last written at 12:26-12:44, before this pass began at 12:55 —
and by re-running both guard suites unchanged). The backend/data fixes from
items 29-36 are intact and were not undone.

The old UI was functional but read as an internal tool: a dark navy sidebar
carrying credits, a workspace dropdown, a case-lookup form, the uploader, the
indexing bar, a document multiselect and a health block all at once; a mostly
empty main area; a three-page wizard for three choices; and a report editor that
was one continuous scroll. The user had to understand the application's
architecture before they could use it.

### 37.1 What the redesign is organised around

Navigation follows the work, not the modules:

```
CASE  →  DOCUMENTS  →  CHAT / ANALYSIS  →  REPORT
```

Four screens, one shell. Each answers a question the user actually has:
*which case am I on · what belongs to it · what can I ask · where is my report ·
what is happening right now · what should I do next.*

Two rules were kept from the earlier passes and are still enforced by guards:

* **SCREEN == REPORT.** The frontend renders what the backend produced. It does
  not classify, judge relevance, compute a Sum Insured, invent a candidate or
  truncate a value. (`tools/test_plan_guards.py` parses every `frontend/**/*.py`
  with `ast` and fails if any identifier names a backend extraction or
  report-data function.)
* **ONE report object.** `prefetch["fields"]` → `report["raw_fields"]` → both
  renderers, and every edit returns through the same `manual_fields` contract.

### 37.2 File architecture

```
frontend/
  app.py                     46   page config · state · stylesheet · sidebar · router
  services/
    api.py                  107   the ONLY place the UI talks to the backend
    workspace.py            331   case-scoped calls (never cached)
  state/session.py          142   DEFAULTS · init · reset_rb · clear_case_state · drawer
  styles/theme.py           384   design tokens + the single stylesheet
  components/
    sidebar.py               75   identity · New case · search · cases · nav · System
    case_header.py           96   the case bar, the case-data grid, global status
    case_search.py          210   local + AKG-directory search, open / link a case
    chat_history.py         110   day-grouped case list, conversation title, New chat
    documents.py            118   document list, uploader, question scope
    status.py               147   the status vocabulary, pills, progress, health
    drawer.py                59   the contextual side panel
  views/
    home.py                  38   welcome + case search
    chat.py                 155   the conversation
    documents.py             41   the document workspace
    report/
      __init__.py           287   setup screen + tabbed workspace
      schema.py             214   field map (unchanged)
      context.py             58   the RB render-state object (unchanged)
      header.py             214   Common information + report header
      fields.py             324   the section editor
      policy.py             411   Sum Insured data + policy items UI
      preview.py            116   NEW — read the report before building it
      photos.py              76
      payload.py            132   the one place editor state becomes a request
      downloads.py          154   PDF / Word jobs, advanced actions
  utils/chat_actions.py     307   per-message Copy / Export (restyled)
```

**Created:** `components/case_header.py`, `components/case_search.py`,
`components/chat_history.py`, `components/documents.py`, `components/status.py`,
`components/drawer.py`, `views/home.py`, `views/documents.py`,
`views/report/preview.py`.
**Deleted:** `components/case_panel.py` (superseded by `case_header.py`; zero
importers remain).
**Modified:** `app.py`, `state/session.py`, `styles/theme.py`, `services/api.py`,
`services/workspace.py`, `components/sidebar.py`, `views/chat.py`,
`views/report/{__init__,fields,header,photos,policy,downloads}.py`,
`utils/chat_actions.py`, `.streamlit/config.toml`.

### 37.3 Design system

`styles/theme.py` is the single stylesheet and now also exports `TOKENS`, so a
component composes from the same values instead of inventing new ones.

| Role | Value |
|---|---|
| canvas / surface | `#FAFAF9` / `#FFFFFF` |
| borders | `#E7E5E4`, `#D6D3D1` |
| text / secondary / tertiary | `#1C1917` / `#57534E` / `#8B8681` |
| accent (one, used sparingly) | `#3B5BDB`, hover `#31499F`, soft `#EEF1FD` |
| success · warning · error | `#2F7A4F` · `#9A5B06` · `#B42318`, each with a soft tint |

Font is a system UI stack (the Google-Fonts `@import` is gone — one fewer
network request and no FOUT). Page title 24px, section 17px, body 14.5px,
metadata 12.5px. The sidebar is a light neutral `#F7F6F4`, not deep navy; the
gold is gone. Accent is used ONLY for the primary action, active navigation,
links and selected state. Buttons have four levels — primary / secondary /
tertiary / disabled — and sit next to the object they act on.
`.streamlit/config.toml` matches (`primaryColor #3B5BDB`, `backgroundColor
#FAFAF9`).

**Two Streamlit layout traps this pass hit, both now documented in the CSS:**

1. **A sidebar label can be squeezed to a few pixels.** The sidebar's
   `stVerticalBlock` is a flex column; its children shrink when the content is
   taller than the column, and a button's `min-height` stops the button from
   shrinking — so every label BETWEEN the buttons collapsed and the buttons drew
   over them. Fixed with `flex-shrink: 0` on the sidebar's element containers
   (measured before/after through the DevTools protocol: the "CASES" container
   went from 12px to 22px, the day label from 7px to 17px). Neither margins,
   paddings, explicit heights nor `st.caption` fixed it — only the flex rule
   did, because shrinkage was the actual cause.
2. **A markdown `<div>` label can render outside the height Streamlit reserves.**
   The small label classes (`side-label`, `side-day`, `eyebrow`, `cat-head`) are
   emitted as `<p>`, which measures correctly.

### 37.4 Navigation and the shell

`st.session_state.page` ∈ `home | chat | documents | report`, and it now
defaults to **home** so a new user lands on case search rather than an empty
chat. Two ways to move: the sidebar (Chat · Documents · Report Builder) and the
case header, which puts the next step one click from wherever the user is.

The sidebar carries only what is true all the time:

```
AKG Claim Brain
[ New case ]            primary
[ search cases… ]
CASES                   grouped Today / Yesterday / Previous 7 days / Older
WORKSPACE               Chat · Documents · Report Builder
System · $6.38 left     collapsed: credits + service health
```

Everything else moved to where it is used — uploading and the document list are
the Documents workspace, case lookup is the case search, indexing progress is
the case header (so it follows the user), and the question scope sits next to
the composer it affects. **No control was deleted.**

### 37.5 Case search and history — what is real, and what the backend cannot do

The old flow ("Workspace" dropdown + "Enter Case ID or Job Number" + "Fetch Case
Data") asked the user to understand the storage model first. One search box now
covers both sources:

* cases on this machine — `GET /workspaces`;
* the AKG case directory — `GET /case/list`, an endpoint that already existed
  and that the frontend had never called. 4,635 rows, so it is cached for ten
  minutes and filtered in the browser across job number, insured, insurer,
  policy number and case id. Opening a directory case still goes through the
  same `POST /case/lookup` as before.

`components/chat_history.py` groups cases by the timestamp of their last
message — real data, read with one `POST /history {limit: 1}` per workspace,
cached 120 s and capped at 25.

**The honest limitation, stated in the UI and in the module docstring:** the
backend stores ONE message stream per case (`messages(session, role, content,
model, ts)` — verified in `backend/db/chat_db.py`). There is no
conversation/thread table and no title column, so multiple named chats per case
and renaming a conversation are not offered — they would be fiction. "New chat"
therefore means *clear this case's saved conversation*, uses the existing
`DELETE /history/{session_id}`, and is a two-step confirm because it is
irreversible.

### 37.6 Chat

The screen is the conversation. A compact case header, the thread, a prominent
composer, and nothing else competing. Empty state asks *"What would you like to
know?"* with four suggestion chips that use the ordinary `POST /query` path. A
"Scope" popover names how many documents answers come from; "New chat" sits
beside it. Sources render as a per-answer expander showing file · page ·
relevance, with **Show in panel** opening the contextual drawer.

A case with no documents gets an explanation and an **Add documents** button
instead of a dead end — but the composer stays enabled, because the previous
build allowed asking and removing that would be a regression.

### 37.7 Documents

`Documents · N` with **Add documents** as the primary action (a popover holding
the uploader). Each document is one row: name, type in plain words, how many
values were read from it, and an **Indexed / Processing** pill; **Details**
opens the drawer. The question scope lives here too, as a multiselect — an empty
selection means all documents, which is what the old "Query all documents"
checkbox did.

Processing states are the user's words — *Uploading · Reading pages — 3 of 5 ·
Organising the documents · Preparing analysis · Ready.* OCR, chunks, embeddings,
vectors and Qdrant do not appear anywhere in the interface.

### 37.8 Report workspace

**Setup is one screen, not three.** Department, report type and project type are
three `st.segmented_control` rows plus **Open report workspace**; the button is
disabled with a caption until the choices are made, and non-Engineering
departments say so instead of pretending. The reusable-prefetch rule from P8 is
unchanged: a ready prefetch is reused, never re-billed. The breadcrumb is
replaced by **Change setup** in the workspace bar.

The workspace is nine tabs — **Overview · Policy · Sum insured · Loss & Project ·
Survey · Assessment · Photos · Preview · Download** — above them only the case
header, the setup bar with a status badge (Draft / Extracting / Data ready), the
collapsible **Common information** card, the reconciliation panel and the report
header. Common information collapses by default once the case is API-linked; it
is case identity, and the same values are on the case header.

Per-field actions (rename · undo rename · insert a Sum Insured row · add a spec
row · remove) moved from a row of emoji icon-buttons into one **Edit** popover
per field. Every one of them still exists and still writes the same state.

`render_section` gained `si_mode` (`inline` / `skip` / `only`) and
`show_actions`, so the Sum Insured rows can render on their own tab while
staying keyed to the canonical section name — the delete/insert/rename
bookkeeping and the payload's `deleted_fields` map are unchanged. When a section
is rendered partially, its management UI (custom fields, Add field, Hide
section) is suppressed, or the same widget keys would be created twice.

### 37.9 Policy Particulars and Sum Insured

**Selected vs Available, side by side, per category** (clauses, warranties,
conditions, exclusions, covers, excess, sum insured), with a count chip per
category (`Clauses: 3 selected · 12 available`). Selected items are removable;
available candidates each show the reason they were held back
("not confirmed by the master catalogue", "not relevant to this loss") and have
**Add to report** — a direct button now, instead of a dropdown — plus
**Details**, which opens the drawer with the code, catalogue match, score,
suggested name and source document. The old "insert into a different category"
control survives in an expander, because reclassifying is still sometimes right.
Candidate names are shown **in full** (the old label truncated at 90 and then
220 characters). A filter box and a 20-per-category display limit keep a
100-clause policy usable; both the filter and the remaining count are visible,
and neither touches report data.

**Sum insured** is its own tab: a three-figure summary (rows extracted ·
in the report · held back), an expander explaining why each held-back row is not
printed with a **Source** button per row, the editable rows themselves, and the
sum-insured candidates. The frontend still decides nothing here — `selected`,
`applies_to_loss`, `relevance`, `value_kind` and `section` are read from the
backend's rows, and U-1's rule holds: **the payload copies the whole row dict and
refreshes only `amount`.** A regression check asserts every metadata key
survives a real edit through a real render (37.11).

### 37.10 Preview, source panel, performance

* **Preview** (`views/report/preview.py`) renders `report["sections"]` exactly as
  `POST /report/generate` returned it, plus the completeness score and the
  policy-particulars breakdown that item 36 added. That call runs **zero AI** and
  fires only when the user presses **Build preview** — never on a rerun. The Sum
  Insured table is *named*, not re-created, because a second implementation of
  the renderer's assembly logic in the frontend is exactly how screen and report
  drift apart.
* **Drawer** (`components/drawer.py`) is not a permanent third column: the
  workspace takes the full width until the user asks for detail behind
  something. It renders data already in session state — no backend call, no
  re-retrieval.
* **Performance.** The item-35 gains are intact and measured again here: an
  identical rerun of Chat, Documents and the report workspace issues **0 API
  calls** (37.11). `@st.cache_data` still covers only installation-level reads
  (health 300 s · credits 30 s · workspaces 60 s), plus the new case directory
  (600 s) and the last-activity batch (120 s); nothing case-scoped is cached.
  Three `st.fragment(run_every=…)` pollers, no blocking `time.sleep` loop
  anywhere. New this pass:
  - `ws.ensure_files()` / `ws.ensure_history()` — the old code re-fetched both
    whenever the result was empty, i.e. exactly when nothing could have changed:
    one GET and one POST per keystroke on an empty workspace;
  - `ws.upload_files()` replaces a `requests.post(..., timeout=None)` that could
    pin the Streamlit worker for ever;
  - the sidebar and the search screen build the local-case list through one
    shared `local_cases()`, so they share a single cached activity batch instead
    of issuing two identical ones.
* **A real frontend defect found and fixed:** the report job watcher reran the
  whole app whenever a *completed* job was present, and the rerun re-rendered the
  watcher — an endless full-app rerun every three seconds for as long as a
  finished job sat in `rb_jobs`. It now fires once, on the transition from
  pending to done, and never re-fetches the status of a job it already knows has
  finished. (Present in the previous implementation; it is what made the
  headless test time out.)

### 37.11 Verification actually performed

No backend was modified and no paid operation was run. A stub API on :8000
served the real response shapes so the UI could be driven with realistic data.

| Check | Result |
|---|---|
| `python -m compileall frontend` | exit 0 |
| `tools/test_plan_guards.py` | **54/54 pass** (incl. the frontend-creep AST guard) |
| `tools/test_report_spec.py` | **100/100 pass** |
| Render smoke, 12 states (scratchpad `ui_smoke.py`) | 0 exceptions — home ×2, chat ×3, documents ×2, report setup / ILA-Solar / FSR-Erection / extracting / preview |
| Idle-rerun cost (`ui_interact.py` phase 1) | chat 8 → **0**, documents 7 → **0**, report 10 → **0** calls on an identical rerun |
| Interaction suite (`ui_interact.py` phase 2) | **35/35 pass** — navigation ×5, ask ×2, drawer open/close, New chat ×3, document details, scope, open local case, directory search + open, report setup, field edit, candidate add/remove, preview, PDF job + download, SI edit/delete, hide/restore section, custom field, custom section, occurrence toggle |
| Payload regression (`payload_check.py`) | **U-1 holds** — every Sum Insured key (`sl_no, level, section, value_kind, source_file, applies_to_loss, relevance`) survives a real edit; the request shape is byte-for-byte the same 14 keys |
| Unused imports / dead code | one found (`streamlit` in `chat_actions`), removed; no other unused import in the package |
| Endpoint inventory | 21 endpoints, all pre-existing. Two are newly *used* by the UI: `GET /case/list` and `DELETE /history/{sid}` |
| Backend untouched | every `backend/**` file's mtime predates this session; `git status` shows no new backend modification |
| Live browser check | Chrome headless over the DevTools protocol at 1440×1500: home, chat, documents, report setup and the report workspace captured and read; the two layout defects found this way (squeezed sidebar labels, wrapped header nav) were fixed and re-measured |

### 37.12 Known limitations

1. **One conversation per case** (37.5) — a backend table would be needed for
   named threads, renaming or per-thread deletion.
2. **A reloaded conversation shows no citations.** `POST /history` returns
   `role/content/model/ts`; `sources` exists only on the live `POST /query`
   response, so older answers show no Sources expander. Correct, not hidden.
3. **Document cards show no page count** — `GET /workspace/{sid}/files` does not
   report one (item 34.10 flagged the same gap). Nothing is invented.
4. **The candidate list shows 20 per category** with a filter and the remaining
   count. This is a display limit on a review control, never on report data;
   `_si_budget` / `_list_budget` remain the no-ops item 31.2 made them.
5. **Chat costs one extra small request on a cold case** — the sidebar's
   last-activity probe (`limit: 1`) and the conversation load (`limit: 80`) are
   two different reads of `POST /history`. Both are cached/guarded afterwards.
6. The redesign was verified against a stub backend and the guard suites; it has
   not been exercised against a live extraction, which is still the item-35/36
   open item.

### 37.13 Backend issues found — REPORTED, NOT CHANGED

Every one of these would make the UI better and none was touched.

| # | Where | What | Effect on the UI |
|---|---|---|---|
| F-1 | `GET /workspaces` (`api/upload.py:210`) | returns bare directory names — no last activity, no insured, no document count | the sidebar must probe `POST /history` per workspace to group cases by activity; a `last_ts` field would remove those N requests |
| F-2 | `backend/db/chat_db.py` | one message stream per case; no conversation/thread table, no title column | no named threads, no renaming, no per-thread delete (37.5) |
| F-3 | `POST /history` (`api/query.py:108`) | returns no `sources` | a reloaded conversation cannot show citations |
| F-4 | `GET /workspace/{sid}/files` | no page count, no OCR method | document cards cannot show how long a document is |
| F-5 | `GET /case/list` (`api/case_api.py:409`) | proxies the whole dashboard (4,635 rows) with no query parameter | the frontend caches 10 min and filters in the browser; a `?q=` would be cheaper and fresher |
| F-6 | `GET /report/jobs/session/{sid}` | exists and is useful (past reports for a case) but every call is a live read | not surfaced — an unconditional fetch would run on every rerun of the Download tab |

`U-10` and the rest of the item-34 backend list are unchanged and still stand.

### 37.14 Status

**FRONTEND REDESIGN COMPLETE**, with the limitations in 37.12 stated rather than
papered over. Backend, data, prompts, model configuration and every guard are
exactly as item 36 left them.


---

## 38. Production-hardening pass — Case AI Orchestrator + engineering domain (2026-09-06)

**NO LIVE API CALL WAS MADE IN THIS PASS.** No OpenAI, Anthropic, Sarvam,
external OCR or external embedding request was issued; no document was
uploaded to a provider; no token was intentionally spent; no production case
was generated; `storage/credit_spend.json` was not reset and `.env`,
`Clauses.txt`, `backend/data/clause_catalogue.json`, `storage/**` and
`chat.db` were not modified. Everything below is CODE-VERIFIED, TEST-VERIFIED
(local, stubbed), STATIC-VERIFIED or explicitly marked NOT VERIFIED.

Built on items 29-37. **Nothing from those passes was reverted.** The approved
frontend design of item 37 is untouched: no page, navigation, sidebar, drawer,
token, colour, type scale or component was redesigned. The two frontend edits
below are a memoisation and one extra line in an existing panel.

**Run after any change to these paths:**
```
venv\Scripts\python.exe tools\test_plan_guards.py       :: 68 guards
venv\Scripts\python.exe tools\test_report_spec.py       :: 100 checks
venv\Scripts\python.exe tools\test_frontend_render.py   :: 10 render checks (NEW)
venv\Scripts\python.exe backend\rag\engineering_domain.py
venv\Scripts\python.exe backend\rag\case_orchestrator.py
```
All green. `python -m compileall backend frontend tools` exit 0; the app boots
**51 routes** (2 new: `GET /api/case/plan/{sid}`, `GET /api/engineering/profiles`).

### 38.1 Product identity — unchanged and protected

AKG ClaimBrain remains an insurance-specialised document-intelligence, claim
and policy analysis, structured-extraction, report-generation, evidence and
human-review system. This pass added no chatbot behaviour, removed no
insurance business logic, replaced no report schema, and changed no ILA/FSR
output. Solar / WTG / Erection remain the authoritative implemented formats
and their `report_schema.py` definitions were not touched.

The one governing rule of item 31 still holds and is still guarded:
**SCREEN == REPORT.** Content is bounded by CLASSIFICATION and RELEVANCE in
the pipeline, never by a cap in a renderer.

### 38.2 IC 77 — what it actually is, and what was taken from it

`Reference books/Engineering Insurance IC 77.pdf` is a **25-page browser print
of a flipbook** with no text layer: 25 page images at 1272x1800. It was read
page by page as images. It is an excerpt, pages **127-152** of the Sashi
Publications / *The Insurance Times* study material, covering
Marine-cum-Storage-cum-Erection (MCE/SCE), Electronic Equipment, Contractors'
All Risks, Contractors' Plant & Machinery, Machinery Breakdown, Boiler
Explosion, Deterioration of Stocks, Applicable Excesses and Engineering
Circulars.

**It is an UNDERWRITING and RATING text, not a claims/survey text.** Most of
its content — premium rates, discounts, loadings, short-period scales, stamp
duty, per-mille rates, the excess percentage tables — is deliberately NOT
imported: the Indian engineering business is de-tariffed and the book itself
prints *"Due to detariffing, companies are charging premium on case to case
basis… Please refer to your companies manual for rates."* Hard-coding a
tariff figure would be exactly the fabricated case evidence this system may
not produce.

**Structured audit of the reference (A-N as requested):**

| | Finding |
|---|---|
| **A. Already supported** | Sum insured, limit of indemnity, sub-limit, excess/deductible, clauses, warranties, conditions, exclusions, add-on covers, co-insurance, policy period, risk location, commissioning date, contract value, third-party liability, debris removal, surrounding property, escalation. All already extracted by `doc_repo.extract_policy_structure` and mapped by `repo_fill`. |
| **B. Partially supported** | Testing period and maintenance period/maintenance visits (extracted only if the policy prints them as a named cover); indemnity period and time excess (recognised as excess, not modelled as a period); condition of average and first-loss basis (recognised in wording, never computed). |
| **C. Useful missing concepts** | Nothing that should become a new report FIELD. What was genuinely missing was the **vocabulary** to recognise the above under their alternative wordings — "deductible franchise" for excess, "SCE"/"MCE" for storage-cum-erection, "AOA/AOY", "landed cost at site", "completely erected value". That is what was added. |
| **D. Useful only as retrieval/ontology** | Every alias set. Chat asking "what is the deductible" now also searches "excess", "deductible franchise", "policy excess", "time excess". |
| **E. Must NOT become report fields** | All rates and percentages; short-period scales; stamp duty; the excess tables; volume/claim-experience discounts; the "declined machines" list; any statement of what a cover "normally" includes. |
| **F. Solar** | Confirms the EAR period-of-cover rule already implemented (see below). Adds AOG/collapse and debris-removal vocabulary. IC 77 is **not** a Solar technical reference and no Solar field was invented from it. |
| **G. WTG** | Same as Solar. No WTG-specific content exists in the excerpt. |
| **H. Erection** | The richest section. IC 77 p.131 states the period of insurance "commences from the date of arrival of first consignment at erection site and ends on commissioning (completion of testing) or handing over of the project to the principal whichever is earlier" — this **independently confirms** the `_ear_claim_note` rule implemented in item 18, which was written from the user's brief. p.131 note 9 adds that a testing period may not exceed 12 months. Both are now surfaced as verification questions. |
| **I. CPM** | Profile added. Exclusions worth flagging: electrical/mechanical breakdown (belongs to MB), damage in transit between sites (belongs to marine), exchangeable parts and tools. |
| **J. Machinery Breakdown** | Profile added. The internal/external cause taxonomy is genuinely useful vocabulary; the excluded-parts list (belts, ropes, chains, dies, moulds, blades, cutters, tyres) is a useful flag; "machines under erection/testing are insured only after successful commissioning" is a useful attachment-date question. |
| **K. Boiler** | Profile added. Fire and allied perils are a general EXCLUSION under Boiler Explosion — worth flagging when the recorded cause mentions fire. Statutory inspection and a certificated attendant are standing warranties. |
| **L. Electronic Equipment** | Profile added. Section II (external data media) and Section III (increased cost of working) pay only if Section I responds — a dependency worth flagging. |
| **M. Cross-risk** | Sum insured = present-day replacement value including duties/freight/erection; condition of average; AOG excess bands; surrounding property; debris removal; TPL; express/air freight; additional customs duty. |
| **N. Too dated / source-specific to hard-code** | Every rate and tariff reference, the TAC/"Regional Engineer" procedural instructions, the 2010 minimum-deductible circular, and the whole "Engineering Circulars" section. |

**Authority hierarchy, enforced in code:** actual case documents > human-confirmed
case data > ClaimBrain business rules > this reference > general model knowledge.
IC 77 can never populate a field, can never assert that a cover exists, and can
never override a policy wording or an endorsement.

### 38.3 NEW — engineering domain layer

`backend/rag/engineering_domain.py` + `backend/data/engineering_profiles.json`.

* **26 ontology concepts**, each with the alternative wordings the same concept
  is printed under.
* **10 risk profiles**: `SOLAR`, `WTG`, `ERECTION` (implemented, authoritative,
  schemas untouched) plus `CAR`, `CPM`, `MACHINERY_BREAKDOWN`, `BOILER`,
  `ELECTRONIC_EQUIPMENT`, `DOS_RFP`, `GENERAL_ENGINEERING` as the extension
  points. A new engineering class is a JSON object, **not new code** — the same
  pipeline runs underneath every profile.
* **`detect_profile()` can never change a report format.** An explicitly chosen
  `sub_type` is the floor; detection may only refine to a class that maps back
  to the same sub_type. Wind wording on a case the surveyor set to Solar still
  renders Solar. Guarded (W-2).
* **`extraction_hints()`** builds a vocabulary block for the policy-extraction
  prompt. It always ships with `DOMAIN_DISCLAIMER`: *"They are NOT facts about
  this case: never report a cover, warranty, exclusion, excess, period or
  amount because it appears in this list. If the document does not state it, it
  does not exist."* Guarded (W-1).
* **`expand_query_terms()`** widens chat retrieval only. Every chunk returned is
  still real document text; no answer is ever written from the vocabulary.
* **`domain_notes()`** returns `DOMAIN_CHECK: …` strings — QUESTIONS for the
  surveyor, phrased so they cannot read as findings, derived only from values
  the pipeline already extracted. They never write a field. They surface in the
  Report Builder's reconciliation panel and are **never printed in the client's
  report** (proved by the render smoke, 38.9).
* `GET /api/engineering/profiles` publishes the reference and the authority
  order.

### 38.4 NEW — Case AI Orchestrator

`backend/rag/case_orchestrator.py`. Deterministic, no LLM call, no network, no
I/O. It plans before anything is spent:

```
documents -> classification -> lossless page windows -> workload class
          -> engineering risk profile -> context budget -> window size
          -> SINGLE-PASS vs WINDOWED  -> estimated calls / tokens / cost
```

* **`estimate_tokens()`** is ~4 chars/token and is labelled ESTIMATED
  everywhere it surfaces. No tokenizer is installed; inventing one would be a
  fabricated measurement. MEASURED usage still comes only from
  `GET /api/llm/stats`.
* **`window_chars()`** derives the extraction window from the model's real
  usable context (`LLM_CONTEXT_TOKENS` minus a reserve for the answer and
  hidden reasoning) instead of a flat constant.
  `REPO_BUNDLE_DOC_MAX_CHARS` remains the ceiling and the default — the budget
  can only make a window SMALLER, never larger, so no existing behaviour was
  loosened.
* **`build_plan()`** makes exactly one decision, and it makes it from THIS
  case's real character counts rather than a guessed threshold — see 38.5.
* `GET /api/case/plan/{session_id}` publishes the plan. It is read-only and
  cannot spend money (guarded, W-14).

**This is a planning layer, not a rewrite.** `precompute_report_assets` remains
the single orchestrator of the expensive stages; `doc_repo` remains the
extractor; nothing was re-implemented behind a new abstraction.

### 38.5 The small-case regression (item 36 / 36.3) — cause found and fixed

Item 36 measured a **+8.1% cost on a small case** and accepted it. The exact
cause, confirmed by modelling both routes with the real
`_build_cache_bundle` / `_build_xref_digest` / `_doc_windows`:

> In WINDOWED mode the document text travels in the **request body**, which is
> never cached. In the pre-V-pass route it lived in the **cached prefix** and
> billed at ~10% after the first call. With only a handful of calls the new
> compact prefix never amortises, so the case pays full price for text it used
> to get at a tenth.

The fix is not a threshold. Both costs are computed per case and the cheaper
one is chosen, under **one hard rule that cost can never overrule**:

> **SINGLE-PASS IS ILLEGAL WHEN ANY DOCUMENT NEEDS MORE THAN ONE WINDOW** —
> the shared bundle head-caps per document, and that is precisely the silent
> truncation U-3 exists to prevent. Coverage beats cost, every time.

Guarded (W-4). MEASURED, statically, in billed characters (ESTIMATES from
character counts, not observed usage):

| case | pre-V-pass (a) | V-pass (b) | chosen (c) | c vs b | mode |
|---|---:|---:|---:|---:|---|
| SMALL — 3 short docs | 96,626 | 124,776 | **96,626** | **−22.6%** | bundle |
| TYPICAL — 5 docs, 40p policy | 283,059 | 714,209 | 714,209 | 0.0% | digest |
| LARGE — 200p policy + endorsement | 233,233 | 2,991,948 | 2,991,948 | 0.0% | digest |
| VERY LARGE — 2x200p + 8 docs | 709,635 | 8,534,364 | 8,534,364 | 0.0% | digest |

**Read column (a) with care, and do not quote it as a saving.** On the bottom
three rows (a) is cheaper *only because it never read the rest of the case*:
it saw **48%**, **11%** and **9%** of the source characters respectively. On
those cases the only lossless options are (b) and (c), and they are identical
— this pass changed nothing about the windowed path. The one row where both
routes are legal is the small case, and there the pass takes 22.6% off.

### 38.6 Backend fixes

| ID | File · function | Problem | Fix | Impact |
|---|---|---|---|---|
| **W-A** | `report_prefetch._clean` | `return v[:600]` truncated **every** field. A long affected-items line, a collected-documents list, a policy excess clause or a survey narrative was silently cut — report data loss with no marker (§53). | `_LONG_VALUE_KEYS` (32 keys) are exempt; the 600-char cap survives only for short scalar fields, where it guards against a runaway regex swallowing a page. | quality; no token change |
| **W-B** | `report_prefetch._extract_named_clauses_block`, `_extract_schedule_label_value`, the clause bullet builder | `body[:597] + "..."`, `content[:1197] + "..."`, `final[:50]`, `max_items=30`. This is how *"The Policy is based on the assumption that continuous process is being carried out in the plant"* became an ellipsis. | All four removed. A clause prints in full or not at all; the renderers wrap and flow. | quality |
| **W-C** | `doc_repo._extract_one` | A window whose answer came back empty was re-sent with a **doubled budget** — the forbidden `call -> truncated -> same giant request` loop (§20). | **DECOMPOSE first**: `_split_window()` halves the window on page markers (falling back to paragraph boundaries) and extracts the parts. Only a window that cannot be split falls back to a larger budget, and only once, on the first window. Lossless: the concatenation of the parts is the input. | quality + cost |
| **W-D** | `doc_repo` | Windows of one document were extracted **serially** inside a thread, so a 200-page policy was ~8 serial deep calls. | Windows are independent jobs and now run concurrently, merged afterwards **in window order** so the result is identical whatever order they finish in. | latency |
| **W-E** | `doc_repo` | Document-level and window-level parallelism would multiply (6 docs x N windows). | One process-wide `BoundedSemaphore` (`REPO_MAX_CONCURRENT_CALLS`, default 6) that **every** model call in the module passes through. Guarded by a live concurrency probe (W-7). | reliability |
| **W-F** | `doc_repo` relevance refresh | When the loss context moved, a reused policy was re-judged by **re-running the whole structured extraction over every window** — on a 200-page schedule that is 24 deep calls over ~60k characters each, repeated on every prefetch whose narrative changed, to flip a boolean. | `rejudge_policy_relevance()` re-judges from the **already-extracted rows** (label, section, kind, limit — exactly what rule 13 says the verdict is judged from) in ONE small call, and writes back **only** `applies_to_loss` and `relevance`. Amounts, wordings, serials and order are asserted byte-identical (W-8). On failure the existing flags are kept, and a missing flag still means relevant. | **24 → 1 deep call** on a large policy; 68 → 1 on the very large case |
| **W-G** | `ocr/engine` → `report_prefetch._get_all_pages` | `truncated_pages` existed in the OCR result but reached nobody — pages past `OCR_MAX_PDF_PAGES` were lost with only a log line. | Carried into `fields["_coverage_notes"]` as `PAGES_NOT_READ: <file> — only the first N of M page(s) were read…` and shown in the reconciliation panel. Surveyor-only; never printed in the report. | quality |
| **W-H** | `report_schema.AUTO_DETECT_PATTERNS` | The Solar pattern contained `250\s*mw` — one real case's capacity acting as a global technology signal, the exact hardcoding P1 was supposed to remove. `detect_sub_type` also read only 5,000 characters. | Capacity figure removed (`MWp` kept, which is a unit and not a case); detection reads a generous slice. | quality |
| **W-I** | `llm/router._claude_complete` | Telemetry was OpenAI-only, so a run on the Anthropic provider reported zero calls at `/api/llm/stats`. | `record_llm_call` on the Anthropic success path (completes V-13). | observability |
| **W-J** | `query_engine` | U-9 (item 35) deleted external lookup outright. The brief for this pass requires it RETAINED, clearly separated. | **Restored on U-9's own terms.** `_external_knowledge()` runs ONLY when retrieval produced neither an answer nor a single source; it never edits, merges into or overrides a document answer; it is never handed the case documents, the extracted facts or the session id; its answer is prefixed *"Not from this case's documents"*; its sources carry `origin: "external"` so the UI cannot show them as document evidence; and the prompt returns `OUT_OF_SCOPE` for anything case-specific. Off with `CHAT_EXTERNAL_LOOKUP=false`. Guarded behaviourally (rewritten U-9). | capability |

### 38.7 Frontend — two changes, no redesign

The approved design of item 37 is intact. `git status` shows only
`frontend/utils/chat_actions.py`, `frontend/views/chat.py` and
`frontend/views/report/__init__.py` touched, and every change is functional.

1. **`chat_actions.render_message_actions` rebuilt three documents per message
   per rerun.** DOCX + PDF + XLSX were generated and base64-encoded for EVERY
   assistant message on EVERY script run, so a 20-message conversation was
   building 60 documents on each keystroke — §40's "unnecessary expensive
   operation triggered by UI interaction", exactly. They are a pure function of
   the message text, so they are now memoised per `(index, hash(text))` with a
   bounded cache.
2. **The reconciliation panel reads `_coverage_notes`** — one extra tuple entry,
   so the pages-not-read and domain-check notes reach the surveyor.
3. **The Sources expander distinguishes external results** — when a source
   carries `origin: "external"` the expander is titled *"Reference sources — NOT
   this case's documents"*. Without this the new external path could be misread
   as document evidence.

**Investigated and deliberately NOT changed:** `st.components.v1.html` in
`chat_actions` logs a deprecation whose announced removal date has passed, but
it is the only API that renders arbitrary HTML *in a sandboxed iframe with
JavaScript*, which that control needs (clipboard + downloads). `st.iframe`
takes a URL, not markup, and `st.html(..., unsafe_allow_javascript=True)`
renders INLINE — so the block's generic selectors (`*`, `body`, `.btn`) would
escape and overwrite the approved stylesheet. Migrating means scoping that
CSS first; swapping the call alone is a visual regression. Left on the working
API, recorded as a risk. A comment in the file says so.

### 38.8 Test suites repaired, not weakened

* `tools/test_frontend_contract.py` had been **red since item 35** (four days):
  it AST-extracted `_build_payload` out of the 2,553-line `app.py` that item 35
  split into a package. A permanently red suite hides real regressions. It now
  drives the real `views/report/payload.py` through a thin adapter, and reports
  **SKIPPED** honestly when no saved case state exists on disk (item 32 emptied
  `storage/`) instead of crashing or falsely passing.
* Guard **V-2** was amended, not deleted: it asserted that no prompt may point
  at the bundle. The real invariant is that a bundle pointer may exist ONLY
  where the cached prefix IS the bundle, so it now checks the pointer sits
  inside the single-pass branch and that the prefix switches with the mode.
* Guard **U-9** was rewritten from "the code is deleted" to the invariant it was
  actually protecting — isolation — and now tests it behaviourally.
* **14 new W-guards** cover every fix in this pass.
* `tools/test_frontend_render.py` is **NEW**: it runs the real `frontend/app.py`
  through `streamlit.testing.v1.AppTest` with the HTTP layer stubbed.

### 38.9 Verification performed — and its classification

| Check | Result | Class |
|---|---|---|
| `tools/test_plan_guards.py` | **68/68 pass** (54 previous + 14 new) | TEST-VERIFIED |
| `tools/test_report_spec.py` | **100/100 pass** | TEST-VERIFIED |
| `tools/test_frontend_render.py` | **10/10 pass** — home, chat, documents, report setup, ILA-Solar, FSR-Erection, extracting; 0 exceptions; **0 repeat case-scoped calls on an idle rerun**; coverage notes reach the panel | MOCK-VERIFIED |
| `tools/test_frontend_contract.py` | resolves and SKIPS honestly (no case data on disk) | TEST-VERIFIED |
| `backend/rag/engineering_domain.py` self-check | 10 profiles, 26 concepts | TEST-VERIFIED |
| `backend/rag/case_orchestrator.py` self-check | small→bundle, large→digest | TEST-VERIFIED |
| `backend/rag/clause_catalogue.py` self-check | 103 entries | TEST-VERIFIED |
| `python -m compileall backend frontend tools` | exit 0 | STATIC-VERIFIED |
| App boot | **51 routes** | CODE-VERIFIED |
| Synthetic render, ILA + FSR, PDF + DOCX, temp `REPORTS_DIR` | ILA 3pp / FSR 4pp; no `further item`, no `and N more`, no literal `<b>`, no NUL, no insurer contact leakage; **and no `_coverage_notes`, `_engineering_profile`, `_policy_discrepancies`, `PAGES_NOT_READ` or `DOMAIN_CHECK` anywhere in the client's report** | TEST-VERIFIED |
| Static cost model, four workloads | table in 38.5 | STATIC-VERIFIED (ESTIMATED) |
| Concurrency bound under 4 documents x 6 windows | peak ≤ `REPO_MAX_CONCURRENT_CALLS`, and > 1 | TEST-VERIFIED |
| Extraction quality under the new routing | — | **NOT VERIFIED** (needs one real run) |

### 38.10 New env knobs (all optional; none set in `.env`)

| Var | Default | Effect |
|---|---|---|
| `REPO_MAX_CONCURRENT_CALLS` | 6 | process-wide ceiling on concurrent extraction calls |
| `LLM_CONTEXT_TOKENS` | 200000 | the model's usable context, for window sizing |
| `LLM_CONTEXT_RESERVE_TOKENS` | 24000 | room kept for the answer + hidden reasoning |
| `TOKEN_CHARS_PER_TOKEN` | 4 | the estimation ratio (planning only) |
| `CHAT_EXTERNAL_LOOKUP` | true | set false to disable external knowledge entirely |

Live `.env` at the time of this pass (**unchanged by it**): `LLM_MODE=cloud`,
`CLOUD_LLM_PROVIDER=openai`, FAST `gpt-5.6-terra`/`low`, DEEP
`gpt-5.6-sol`/`medium`, `OPENAI_MAX_RETRIES=3`, `OPENAI_TIMEOUT=300`,
`USE_REPO_PIPELINE=true`, `LIGHT_INGEST=true`, `AUTO_SUMMARY_ENABLED=false`,
**`OCR_MAX_PDF_PAGES=300`** (the code default is 200 — earlier notes quoting
200 as the live value were wrong), `QDRANT_MODE=local`, `CLAUDE_BUDGET_USD=25`.

### 38.11 Retry architecture, as it now stands

Maximum attempts for ONE logical extraction unit, end to end:

```
HTTP layer      up to OPENAI_MAX_RETRIES (3) attempts, exponential backoff,
                4xx returns immediately and never retries
truncation      budget doubling CONSUMES one of those 3 attempts (it `continue`s
                the same loop) - it does not add a fourth
window layer    empty answer -> DECOMPOSE into halves and extract those
                (not a retry of the same request)
                -> only if it cannot be split, ONE larger-budget retry,
                   and only on the first window of a document
policy pass     the doubled-budget retry is allowed on the first window only
orchestration   none. A failed window never re-runs another window, another
                document, or the case.
```

So the worst case for a single window is 3 HTTP attempts on the original, plus
extraction of its halves, plus (only if indivisible, only on window 0) 3 more —
bounded and localised, never multiplicative across the case.

### 38.12 Files changed

| File | Type | Change |
|---|---|---|
| `backend/rag/engineering_domain.py` | **NEW** | domain ontology, risk profiles, retrieval expansion, flag-only checks |
| `backend/data/engineering_profiles.json` | **NEW** | the reference data — the extension point for future engineering classes |
| `backend/rag/case_orchestrator.py` | **NEW** | planning, workload class, window sizing, route decision, static cost model |
| `tools/test_frontend_render.py` | **NEW** | headless render smoke |
| `backend/rag/doc_repo.py` | extraction core | plan wiring, single-pass route, bounded concurrency, parallel windows, decompose-on-empty, `_split_window`, `rejudge_policy_relevance`, domain hints |
| `backend/rag/report_prefetch.py` | orchestrator | `_clean` long-value exemption, clause-truncation removal, coverage + domain notes |
| `backend/rag/report_schema.py` | schema | de-hardcoded sub-type detection (no field definition changed) |
| `backend/rag/query_engine.py` | chat | domain term expansion, isolated external knowledge |
| `backend/llm/router.py` | provider | Anthropic telemetry |
| `backend/api/health.py` | API | `/case/plan/{sid}`, `/engineering/profiles` |
| `frontend/utils/chat_actions.py` | frontend | export memoisation (+ a note on the deprecated embed) |
| `frontend/views/chat.py` | frontend | external sources labelled |
| `frontend/views/report/__init__.py` | frontend | reconciliation panel reads `_coverage_notes` |
| `tools/test_plan_guards.py` | guards | V-2 and U-9 amended to their real invariants; 14 W-guards added |
| `tools/test_frontend_contract.py` | tests | un-rotted (post-item-35 adapter) + honest skip |
| `.env`, `Clauses.txt`, `backend/data/clause_catalogue.json`, `storage/**`, `chat.db`, `backend/api/report.py`, `backend/rag/repo_fill.py`, `backend/rag/repo_narrative.py` | — | **not modified** |

### Still open after item 38

1. **Nothing since item 31 has been through a real extraction, and this pass
   adds to what that one run would settle.** In priority order it would
   confirm: extraction QUALITY under the digest prefix (item 36's own #1
   residual risk, untouched here); the single-pass route on a genuinely small
   case; decompose-on-empty against a real truncation; the rows-only relevance
   re-judge producing the same verdicts as the full re-extraction did; window
   overlap and the oversized-page split on a real >60k policy; and the
   engineering-domain notes firing on real values. **Reset `/api/llm/stats`
   first** — that single run turns every ESTIMATED figure in items 36 and 38
   into a MEASURED one.
2. `clause_catalogue.json` is 103 entries against the firm's ~352-clause
   reference and only 10 carry a code, so on a policy whose wording differs at
   all every clause goes to the review dropdown. Pure data, no code change, and
   still the single biggest lever on manual effort per report.
3. JIR / survey / security and loss-amount extraction is still ~2,000 lines of
   label regex. The policy path is the template.
4. Per-case spend ledger still parked; the telemetry is per-process.
5. `chat_actions` still uses the deprecated `st.components.v1.html`. Migrating
   requires scoping that block's CSS first (38.7).
6. The residual legacy consolidated call: after a successful repo run only
   `_regarding_line` is still blank, so C-2 fires once per case with a 4,000-char
   context and a 900-token budget. Measured, small, and deliberately left —
   `_build_regarding_text` prefers that line and item 33.5 tuned the Regarding
   contract around it, so replacing it is a quality risk for ~$0.015.
7. `sanitize_id` truncates at 50 chars (no live collision); `field_memory` stays
   insured-keyed by design, bounded by the RC7 blacklists.
8. Housekeeping: `backend/data/clause_catalogue.json.bak` and the junk file
   named `e:` sit in the tree unreferenced.
9. **Everything from P0-P12 onward is STILL UNCOMMITTED**, and item 38 is now on
   top of it. Commit it.

---

## 39. X-pass: final production hardening (2026-09-06)

**NO LIVE API CALL WAS MADE.** No OpenAI, Anthropic, Sarvam, external OCR or
embedding request was issued; no document was uploaded to a provider; no token
was spent; no report was generated from a real case. `.env`, `Clauses.txt`,
`backend/data/**`, `storage/**` and `chat.db` were **not modified**, and **no
frontend file was touched** (the item-37 design is frozen and intact — verified
by mtime: every file under `frontend/` predates this pass).

Built on items 29-38. Nothing from those passes was reverted.

**Run after any change to these paths:**
```
venv\Scripts\python.exe tools\test_plan_guards.py       :: 96 guards (82 + 14 Y)
venv\Scripts\python.exe tools\test_report_spec.py       :: 100 checks
venv\Scripts\python.exe tools\test_frontend_render.py   :: 10 render checks
```
All green. `compileall backend frontend tools` exit 0; the app boots
**53 routes** (2 new: `GET/DELETE /api/llm/ledger/{session_id}`).

### 39.1 The defects this pass fixed

| ID | Where | What was wrong | Fix |
|---|---|---|---|
| **X-1** | `llm/router.py` `_openai_complete` / `_claude_complete` | **A truncated answer was returned as if complete.** `if text: return text` ran before the `finish_reason == "length"` / `stop_reason == "max_tokens"` check, so an answer the model was still writing reached the caller with nothing to distinguish it. Telemetry only counted a truncation when NO text came back, so the case that actually loses data was the one nobody could see. | A thread-local truncation flag, read by `last_call_truncated()`. The `-> str` contract is unchanged (75 call sites), and the flag cannot be read across calls because every HTTP request runs on the calling thread and every extraction worker owns its thread. Telemetry now counts a truncation whether or not partial text arrived. |
| **X-2** | `doc_repo._parse_json_lenient` | The salvage branch closed the open braces of a cut-off object and returned it — **a partial extraction that parses looks exactly like a complete one**. A document cut off at field 12 of 40 was stored as a document that has 12 values. | `_parse_json_checked() -> (obj, complete)`; the salvage path reports `complete=False`. `_parse_json_lenient` is kept as a wrapper, so no caller changed. |
| **X-3** | `doc_repo._extract_one` | Only an EMPTY answer triggered decomposition; a truncated-but-parseable one was accepted. | `_call` returns `(fields, complete)`. Incomplete → the window is **decomposed** (halved on page markers) exactly as an empty one is; the partial is kept only as a fallback under the sub-window results, because its last value may itself be a cut-off string. |
| **X-4** | `doc_repo.extract_policy_structure`, `rejudge_policy_relevance`, `repo_narrative` | Same acceptance, three more places. A truncated policy structure silently dropped the tail of the schedule; a truncated verdict list left rows un-judged with no note; a truncated narrative paragraph ended mid-sentence **in the report**. | Policy structure: the larger-budget retry now fires on truncation, not only on emptiness, and an answer that is still partial is logged as INCOMPLETE. Re-judge: the rows that never arrived keep their existing flag and it is said so. Narrative: one retry with room to finish, then the longer answer with a warning. |
| **X-5** | `report_prefetch._ai_extract_sum_insured` | `context[...][:18000]` — a policy schedule longer than that lost every row past the cap. | New `_window_text()`: the schedule is read in overlapping windows and each is asked separately; rows merge through the existing de-duplication. Also `_json_array_rows()` — the old `r"\[[\s\S]*\]"` match produced **nothing** when the closing bracket never arrived, so a truncated answer lost even the rows it had written; complete objects are now recovered one by one. |
| **X-6** | `report_prefetch` policy-excess prompt | `policy_pages_text_exc[:18000]` — excess clauses live in the schedule AND the wordings, routinely past that. | Windowed, bullets merged and de-duplicated. |
| **X-7** | `report_prefetch._extract_co_insurance_as_text` | The fallback scanned `policy_text[:8000]`, and the leader's name was accepted only if it contained **one of fourteen insurer names written into the source** — a whitelist of AKG's usual counterparties, i.e. the hardcoding item 29 / P1-2 was meant to remove. | Scans the whole text (every pattern is bounded anyway); the name match is company-agnostic. |
| **X-8** | `document_intelligence.py:329` | Every MARINE_POLICY profile printed `Insurer | ICICI Lombard General Insurance Company Ltd` **unconditionally** — a fabricated identity for every other insurer's policy. | Printed only when the document named one. |
| **X-9** | `doc_repo._doc_text` | The shared cross-reference bundle HEAD-capped each document at 60k chars, so a policy's endorsements, schedules and signature pages — which live at the END — did not exist as far as the bundle was concerned. | Head **and** tail, with an explicit in-text marker naming how much was left out and stating that the document IS read in full by its own windows. |
| **X-10** | `repo_fill._build_si_rows` + `report._si_monetary_only` / `_si_keep_relevant` | **`int(r.get("level") or 1)` — level 0 is falsy**, so every SECTION HEADING the model returned was silently promoted to level 1 and the schedule's top level disappeared. And a heading was kept only when the *very next* row was an item, so a Section immediately followed by a subsection heading was dropped: **Section → subsection → item collapsed to one level**, in the builder and in both render-time filters. | One `_si_level()` helper in each file (0 means heading, and it is written down why `or 1` is wrong). A heading is kept when a real row belongs under it **anywhere** below. |
| **X-11** | same | A row the policy prints under Sum Insured with no figure was removed from the table **even when the relevance pass tied it to this loss**. | A row EXPLICITLY judged `applies_to_loss: true` stays and prints as Nil — "this cover responds and carries no declared value" is a finding. A row with no judgement stays a dropdown candidate, exactly as before: absent information is not a judgement, and treating it as one would print every figure-less caption an older repo carries. |
| **X-12** | `repo_fill` | Add-on cover limits were kept out of the Sum Insured table entirely and printed as `name — Limit: x` inside the ADD-ON COVERS section — the opposite of the product requirement. | A **relevant** add-on whose limit reads as a genuine monetary figure (`is_si_amount`) joins the table as a `sub_limit` under an `ADD-ON COVERS` heading; the section itself lists **names only**. A limit that cannot be a sum insured (a time limit, a percentage) is reported as `ADDON_LIMIT_NOT_TABULATED` rather than dropped or glued to the name. Nothing is stated twice. |
| **X-13** | `ocr/engine.py` | `OCR_MAX_PDF_PAGES` defaulted to **200**: a longer document silently produced a partial case, and a cache entry written under a cap was served for ever afterwards, so raising the cap changed nothing. | Default is **0 = read every page** (OCR already runs page by page in batches, so complete coverage costs time, not memory). A cap that is set and actually bites logs `THIS CASE IS PARTIAL`, reports `truncated_pages`, and reaches the surveyor as `PAGES_NOT_READ`. A cache entry written under a lower cap is ignored once more can be read. **`.env` still sets `OCR_MAX_PDF_PAGES=300` — remove that line for complete coverage.** |
| **X-14** | `rag/field_memory.py` | Memory is keyed by INSURED COMPANY and was governed by a **blacklist**, which fails open: `si_ai_rows`, `policy_clauses`, `type_of_policy`, `sum_insured`, `co_insurance_rows`, the project keys, the `fsr_*` keys and every key added later leaked one claim's case, project and policy specifics into the next claim for the same company. | An **allowlist** — `is_rememberable()`. Only facts true of the COMPANY (name, address, contacts, registration identity, line of business) are stored or served. Enforced on read as well as write, so rows learned before it stop being served without deleting anyone's real corrections. |
| **X-15** | `rag/embedding_factory.py` | Every chunk was re-embedded on every ingest, and U-15 deletes the file's prior points first, so nothing was reusable. | Content-hash cache in `storage/embed_cache.db` (sqlite, stdlib) keyed on **sha256(model ⊕ dimensions ⊕ text)** — a changed model or dimension count is a different key, because a stale vector there would be silently wrong rather than merely stale. `get_text_embedding` / `get_query_embedding` go through the same batch path, so repeated query terms are free too. Re-uploading unchanged content now costs nothing to embed. |
| **X-16** | `llm/router.py` + `doc_repo.py` | `doc_repo`'s semaphore bounded EXTRACTION only. Narrative, the legacy prefetch calls, `field_extraction` and chat each opened their own pools, so the real ceiling was the sum of them. | One **provider-level governor** in `_cloud_complete`, which every path funnels through. **Re-entrant per thread**, so a caller that already holds it passes through instead of deadlocking on itself; `doc_repo` now acquires that same gate and owns no `BoundedSemaphore`. `LLM_MAX_CONCURRENT_CALLS` (falls back to `REPO_MAX_CONCURRENT_CALLS`, default 6). |
| **X-17** | `report_prefetch` | One `try/except` wrapped all three repo stages, so a **narrative** failure at the very end re-ran the ENTIRE legacy pipeline: `_batch_extract_llm` over every page **and** `_generate_observation`. | Per-stage outcomes (`_repo_ok` for build+fill, `_repo_narr_ok` for narrative) and `_run_llm(do_fields, do_obs)`. Legacy field extraction runs only when the repo produced no fields; legacy observations only when the narrative stage failed. |
| **X-18** | `llm/router.py` | The cost model priced `gpt-5.6-*` at an unpublished estimate and said nothing about it; embeddings were not priced at all; a guessed figure was presented exactly like a billed one. | `price_basis(model)` returns `published` / `estimated` / `configured`; `text-embedding-3-*` priced. `get_llm_stats()` and the ledger carry `usage_basis: observed_provider_usage` and `cost_basis`, so **token counts are what the provider reported and the money says when its RATE is a guess**. |
| **X-19** | `llm/router.py`, `report_prefetch`, `doc_repo`, `repo_narrative` | No per-case accounting (parked since item 29). | `case_scope(session_id, op, **detail)` + append-only `storage/llm_ledger/<case>.jsonl`: operation, task, model, effort, document, window, tokens in/cached/out/reasoning, cache hit, retries, truncation, elapsed, cost, price basis. Worker threads do not inherit a thread-local, so each pool re-enters the scope with the id captured at submit time. Read it at `GET /api/llm/ledger/{session_id}`. |
| **X-20** | `report_prefetch._get_all_pages` | Loading every document's pages (reading and JSON-parsing the whole OCR cache for the case) ran at least twice per prefetch and again from the context builder. | Memoised on the **files themselves** — the key carries each path's size and mtime, so a re-uploaded or re-OCR'd document invalidates it immediately. |
| **X-21** | `doc_repo.extract_policy_structure_all`, `repo_fill` | A policy window that returned nothing left a HOLE in the structure that reads exactly like a policy with no clauses on those pages. | Reported as `POLICY_PAGES_NOT_STRUCTURED` in `_policy_discrepancies` — surveyor-visible, never printed in the client's report, never guessed at. |

### 39.2 Already correct — checked, not changed

* **One report object, zero AI at generation.** `prefetch["fields"]` →
  `report["raw_fields"]` → both renderers; `_generate_report_impl` still runs no
  model call, and PDF/DOCX parity is still structural (shared builders).
* **SCREEN == REPORT.** `_si_budget` / `_list_budget` are still no-ops; no
  renderer replaces a value with a count or an ellipsis.
* **Retry layering** — HTTP ×3 with the truncation retry *consuming* an attempt
  rather than adding one; one app-level retry, first window only; decomposition
  instead of re-sending the same giant request. Nothing multiplies across a case.
* **Case isolation** — `sanitize_id(session_id)` throughout; the OCR cache is
  content-keyed; `clear_workspace` clears all six layers; the BM25 corpus is
  invalidated with the vectors; `delete_file_points` matches both payload shapes.
* **Conflicts flagged, never resolved** — `_amount_discrepancies`,
  `_policy_discrepancies`, `ENDORSEMENT_SUPERSEDES`, and now the two new notes.
* **Relevance fails open** for rows that carry a value (no flag = keep; an
  empty table abandons the filter; all-irrelevant excess falls back to all).
* **IC 77 stays reference-only** — `engineering_domain` supplies vocabulary and
  ships its own disclaimer, `detect_profile` can never override a chosen
  sub_type, Solar/WTG/Erection schemas untouched, and the risk-profile file is
  still the extension point for CPM / MB / Boiler / EEI / CAR.
* **Frontend** — untouched; the AST guard still forbids it from importing any
  backend extraction or report-data function.
* The remaining `[:N]` slices (letterhead name searches, spaCy NER, reranker
  input, per-page OCR cleanup, retrieved-context prompts) bound something that
  is already page- or retrieval-scoped, not a document's evidence.

### 39.3 Impact

**Tokens / cost.** Extraction call COUNT is unchanged except where a document
was previously truncated. Reductions: unchanged content is no longer re-embedded
(a re-upload of an unchanged case now embeds nothing); a narrative failure no
longer re-runs the whole legacy extraction; the page memo removes repeated
deterministic work. Increases, all deliberate and bounded: a truncated window is
decomposed instead of accepted (2 calls where 1 silently lost data); the legacy
SI and excess fallbacks are windowed (N calls instead of 1 over 18k chars, and
only when the repo pipeline produced nothing); `_doc_text` sends the same number
of characters, just head+tail instead of head. **These are code-path
ESTIMATES — no run was measured.** `GET /api/llm/stats` and
`GET /api/llm/ledger/{sid}` turn them into measurements after one real run.

**Latency.** Unchanged in the normal path. Bounded worst case improves: the
governor caps process-wide concurrency, which previously was the sum of every
pool. A capped OCR default of 0 means a >300-page document now takes longer and
is complete instead of fast and partial.

**Quality.** Six classes of silent data loss closed: truncated answers accepted
as complete (four call paths), 18k/8k prompt caps over policy text, a head-only
shared bundle, the OCR page cap, the flattened Sum Insured hierarchy, and
case-specific values leaking between cases through insured-keyed memory. Two
fabricated-identity paths removed (the insurer whitelist, the hardcoded marine
insurer).

### 39.4 Verification (no live API calls)

| Check | Result | Class |
|---|---|---|
| `tools/test_plan_guards.py` | **82/82 pass** (68 + 14 new X guards) | TEST-VERIFIED |
| `tools/test_report_spec.py` | **100/100 pass** | TEST-VERIFIED |
| `tools/test_frontend_render.py` | **10/10 pass** | MOCK-VERIFIED |
| `tools/test_frontend_contract.py` | resolves, SKIPS honestly (no case data on disk) | TEST-VERIFIED |
| `compileall backend frontend tools` | exit 0 | STATIC-VERIFIED |
| App boot | **53 routes** | CODE-VERIFIED |
| Synthetic ILA + FSR render, PDF + DOCX, temp `REPORTS_DIR` | ILA 3pp / FSR 4pp; Section → subsection → item preserved in both formats; the relevant Nil row prints; the relevant add-on limit is in the table and NOT repeated in the section; the irrelevant row does not print; no literal `<b>`, no NUL, no insurer contact leakage, and no `_policy_discrepancies` / `_coverage_notes` / `_clause_candidates` / `si_ai_rows` anywhere in the client's report | TEST-VERIFIED |
| Truncation, decomposition, SI classification, memory allowlist, embedding reuse, governor re-entrancy, ledger attribution | unit + stubbed integration | TEST-VERIFIED |
| Extraction QUALITY on a real case | — | **NOT VERIFIED** |

### 39.5 Remaining risks

1. **Nothing since item 31 has been through a real extraction.** One real
   upload + prefetch + ILA/FSR generation remains the highest-value next action,
   and it would now also confirm: the truncation flag against a real
   `finish_reason=length`, decomposition of a real truncated window, the SI
   hierarchy and relevant-Nil rows on a real schedule, add-on limits placed from
   real policy evidence, and the embedding cache against a real re-upload.
   **Reset `POST /api/llm/stats/reset` and `DELETE /api/llm/ledger/{sid}` first**
   — that single run turns every ESTIMATED figure in items 36, 38 and 39 into a
   MEASURED one.
2. `.env` still sets `OCR_MAX_PDF_PAGES=300`. The code default is now unlimited;
   the line caps a longer document (loudly, and reported to the surveyor).
   Remove it for complete coverage.
3. `clause_catalogue.json` is 103 entries against ~352, only 10 with a code —
   still the biggest lever on manual clause-picking per report. Pure data.
4. JIR / survey / security and loss-amount extraction is still ~2,000 lines of
   label regex. The policy path is the template.
5. The embedding cache grows without a prune (one row per distinct chunk,
   ~12 KB at 3072 dimensions). Delete `storage/embed_cache.db` to reclaim.
6. `ingestion.nyaai_*` is dead code behind `USE_NYAAI=false` with an unclosed
   file handle; `backend/data/clause_catalogue.json.bak` and the junk file named
   `e:` still sit in the tree.
7. OCR page workers (3) × ingest workers (4) can put 12 concurrent requests on
   the OCR provider. Unchanged by this pass, and separate from the LLM governor.
8. **Everything from P0-P12 onward is STILL UNCOMMITTED**, and item 39 is now on
   top of it. Commit it.

### 39.6 New env knobs (all optional; none set in `.env`)

| Var | Default | Effect |
|---|---|---|
| `LLM_MAX_CONCURRENT_CALLS` | 6 (falls back to `REPO_MAX_CONCURRENT_CALLS`) | process-wide ceiling on concurrent provider calls, ALL paths |
| `EMBED_CACHE_ENABLED` | true | content-hash embedding reuse |
| `LLM_LEDGER_ENABLED` | true | per-case ledger under `storage/llm_ledger/` |
| `OCR_MAX_PDF_PAGES` | **0 = unlimited** (was 200) | opt-in page cap; when it bites it is logged and reported |

### 39.7 Files changed (12; zero frontend)

`backend/llm/router.py` · `backend/api/health.py` · `backend/api/report.py` ·
`backend/ocr/engine.py` · `backend/rag/doc_repo.py` · `backend/rag/repo_fill.py` ·
`backend/rag/repo_narrative.py` · `backend/rag/report_prefetch.py` ·
`backend/rag/field_memory.py` · `backend/rag/embedding_factory.py` ·
`backend/rag/document_intelligence.py` · `tools/test_plan_guards.py`.

Not modified: `.env`, `Clauses.txt`, `backend/data/**`, `storage/**`, `chat.db`,
and everything under `frontend/`.

---

## 40. Y-pass: the completion contract, finished and tested (2026-09-06)

**NO LIVE API CALL WAS MADE.** No OpenAI/Anthropic/Sarvam/OCR/embedding request
was issued, no token spent, no real case processed. `.env`, `Clauses.txt`,
`backend/data/**`, `storage/**`, `chat.db` and **every file under `frontend/`**
are unchanged (verified by mtime and by `find storage -type f` returning the
same 4 pre-existing files).

This pass took over a partly-applied hardening patch from another agent (Codex)
that introduced the completion contract at the router boundary and converted the
structured consumers to it, then stopped mid-way. **The Codex work was kept, not
redone** — it is sound. What follows is what was finished, corrected and proven.

**Run:**
```
venv\Scripts\python.exe tools\test_plan_guards.py       :: 96 guards (82 + 14 Y)
venv\Scripts\python.exe tools\test_report_spec.py       :: 100 checks
venv\Scripts\python.exe tools\test_frontend_render.py   :: 10 render checks
```
All green; `compileall backend frontend tools` exit 0; the app boots 53 routes;
the clause catalogue loads 103 entries.

### 40.1 The contract

> A logical unit becomes business data only when **PROVIDER completion** AND
> **PARSER completion** both hold. Valid JSON with `finish_reason=length` is an
> unfinished answer, not a finished one. Salvaged/repaired output is diagnostic.
> On failure: DECOMPOSE the affected unit — never re-send the same request with
> more budget, never re-run the pipeline around it — and if it still cannot be
> completed, say so.

Two pieces of infrastructure carry it, both in `backend/llm/router.py`:

| | |
|---|---|
| `last_call_truncated()` | thread-local, set on every provider path (chat `finish_reason`, Responses `status`, Anthropic `stop_reason`, Ollama `done_reason`). The `-> str` contract of `complete()`/`cached_complete()` is unchanged, so no call site was forced to change shape. |
| `CompletionOutcome(text, complete, reason)` + `call_with_completion(router, method, ...)` | resets the flag, makes the call, and reads the flag back **atomically for that call**. This is the ONLY way a consumer should invoke the router. |

There is **one** such system. Do not add a second.

### 40.2 THE BUG THAT WAS SHIPPED — one missing import, whole pipeline dead

`doc_repo._extract_one._call` was converted to `call_with_completion(...)` but
the local import never landed there — it had been pasted into the middle of
`rejudge_policy_relevance`'s row loop instead. Python raised
`NameError: name 'call_with_completion' is not defined`, the broad
`except Exception` around the call swallowed it, and **every flat document
extraction in the product returned `{}, False`**: zero fields from every
document, a report built entirely from the legacy regex fallback, and not one
error message anywhere above DEBUG.

Two guards were already failing on it (`W-6`, `X-3`) and would have caught it on
the first run of the suite. Fixed by putting the import in `_call` and removing
the stray one.

**New guard `Y-14` makes this class of defect impossible to ship again**: it
AST-walks every module under `backend/`, tracks the names bound in each scope
and its enclosing scopes, and fails if `call_with_completion` is ever *loaded*
where it is not *bound*.

### 40.3 What was finished on top of Codex's patch

| # | Where | Was | Now |
|---|---|---|---|
| 1 | `doc_repo.extract_policy_structure` | Codex hardcoded `allow_retry = False` in the body, leaving the parameter and a whole retry block as dead, contradictory code | parameter and block removed. Recovery belongs to `extract_policy_structure_all`, which DECOMPOSES the affected window; the leaf returns `complete=False` and every caller reads it |
| 2 | `report_prefetch._generate_observation` | the old `_fix_json_newlines` salvage helper was left defined and unreachable after `_robust_json_parse` replaced it | deleted (~45 lines) |
| 3 | `repo_narrative` | a dead `_truncated()` helper, and a comment still promising "the longer answer is kept" after the code had been changed to write nothing | helper deleted; comment now says what the code does — a half sentence in the client's report is worse than a gap the surveyor can see |
| 4 | `doc_repo._extract_one` → `documents[fn]["incomplete_windows"]` | produced and then **discarded** | surfaced as `EXTRACTION_INCOMPLETE: <file> pages <range>` in `fields["_coverage_notes"]` |
| 5 | `_generate_observation` → `_incomplete_units` | produced and then **discarded** | surfaced as `OBSERVATION_INCOMPLETE: <section>` |
| 6 | legacy policy-excess windows | a window that truncated contributed no bullets, so a short excess list read as a policy with few excess clauses | `POLICY_EXCESS_INCOMPLETE: N of M policy section(s) could not be read in full` |

All three markers ride the existing `_coverage_notes` channel — the same one
`PAGES_NOT_READ` and the domain checks use — so they reach the Report Builder's
reconciliation panel and are **never printed in the client's report** (asserted
by the synthetic render smoke, 40.6).

### 40.4 Codex work inspected and KEPT unchanged

Every one of these was read in the current file, not taken from the diff:

* **`_batch_extract_llm`** — an incomplete batch contributes nothing; each
  omitted key is then asked for on its own and accepted only if that one-key
  answer is itself complete and unrepaired. An explicit `null` still means
  genuinely absent; nothing is fabricated as `""`/`[]`/`{}`.
* **`_generate_observation`** — same shape, per section, with per-section
  direction text.
* **`_robust_json_parse` → `JSONParseResult(data, complete)`** — only a clean
  first-pass `json.loads` reports `complete=True`; every repair strategy and the
  regex field-recovery net report `False`.
* **`_json_array_rows_checked`** — the old `r"\[[\s\S]*\]"` match produced
  NOTHING when the closing bracket never arrived, losing even the rows the model
  HAD written. Complete objects are now recovered one at a time, and the result
  is flagged partial.
* **`_ai_extract_sum_insured`** — an incomplete schedule window is split
  recursively; only complete subresponses contribute rows.
* **`extract_policy_structure_all`** — `_recover_window` recurses on halves,
  merges only complete subresults, and labels what it could not resolve into
  `_incomplete_windows` (already surfaced by `repo_fill` as
  `POLICY_PAGES_NOT_STRUCTURED`).
* **`rejudge_policy_relevance`** — a truncated verdict batch applies NOTHING and
  every prior verdict stands.
* **OCR cleanup** (`_llm_clean_ocr_text`) — incomplete cleaned text can never
  replace the source OCR.
* **`table_extractor._llm_format_table`** — incomplete formatting returns `None`,
  so the raw table survives.
* **`document_intelligence.llm_enrich_fields`** and **`field_extraction`** — an
  incomplete answer populates no final field.
* **`query_engine`** — chat, keyword fallback, auto-summary and the isolated
  external-knowledge path all discard incomplete text.
* **The Anthropic and Ollama truncation paths** Codex added to the router.

### 40.5 Deliberate design points worth not "fixing" later

* **The two parsers disagree on purpose.** `doc_repo._parse_json_checked`
  reports `complete=True` after escaping raw newlines inside string values — the
  object was structurally closed, only its escaping was wrong. `report_prefetch.
  _robust_json_parse` is stricter and reports `False` for the same repair. Both
  are safe, because every call site ANDs the parser flag with the PROVIDER flag;
  neither can accept a truncated answer.
* **Decomposition granularity differs by unit.** Policy windows recurse; flat
  windows split once; batch fields go straight to one-key units. That is the
  finest sensible unit in each case, not an oversight.
* **A truncated chat answer is discarded entirely** and the keyword fallback
  runs, rather than showing the user half an answer.

### 40.6 Verification (local only)

| Check | Result | Class |
|---|---|---|
| `tools/test_plan_guards.py` | **96/96** (82 + 14 new Y guards) | TEST-VERIFIED |
| `tools/test_report_spec.py` | **100/100** | TEST-VERIFIED |
| `tools/test_frontend_render.py` | **10/10** | MOCK-VERIFIED |
| `tools/test_frontend_contract.py` | SKIPS honestly (no case state on disk) | TEST-VERIFIED |
| `compileall backend frontend tools` | exit 0 | STATIC-VERIFIED |
| App boot | 53 routes, catalogue 103 | CODE-VERIFIED |
| Synthetic render, ILA + FSR, PDF + DOCX, temp `REPORTS_DIR` | ILA 3pp / FSR 4pp; SI Section → item hierarchy intact; **zero** occurrences of `EXTRACTION_INCOMPLETE`, `OBSERVATION_INCOMPLETE`, `POLICY_EXCESS_INCOMPLETE`, `POLICY_PAGES_NOT_STRUCTURED`, `PAGES_NOT_READ`, `_coverage_notes`, `_policy_discrepancies`, `_clause_candidates`, `si_ai_rows`, literal `<b>`, NUL or insurer contact details | TEST-VERIFIED |
| Repo-wide sweep | no consumer calls `router.complete` / `cached_complete` directly any more; every `json.loads` on model output goes through a checked parser | CODE-VERIFIED |
| Extraction QUALITY on a real case | — | **NOT VERIFIED** |

The 14 new guards (`Y-1 … Y-14`): a finished answer is complete · **valid JSON
with `finish_reason=length` is still incomplete** · Responses-API
`status=incomplete` is truncation · `call_with_completion` binds text and state
atomically · repaired/salvaged parses are never complete · a field the model
never reached is missing, not empty · a truncated SI array is not final data · a
truncated relevance batch changes no verdict · truncated OCR cleanup keeps the
source · truncated table formatting keeps the raw table · truncated field
extraction populates nothing · an unrecoverable unit is reported not silently
absent · the surveyor is told which units were not completed · every
`call_with_completion` site has the name in scope.

### 40.7 Cost / latency / quality effect (expected, not measured)

* **Cost.** No change on the normal path — a complete answer costs exactly what
  it did. The recovery path costs MORE by design: an incomplete unit is
  decomposed into 2..N smaller calls instead of being accepted. The forbidden
  loop (same giant request, doubled budget) is gone, so the pathological case
  gets cheaper. The one place with a genuinely open fan-out is
  `_batch_extract_llm`, where an incomplete batch of K fields becomes K one-key
  calls; it is a LEGACY path that only runs when the repo pipeline produced no
  fields at all (X-17).
* **Latency.** Unchanged normally; a recovered unit takes one extra round trip
  per split. Windows still run concurrently under the single provider-level
  governor.
* **Quality.** The silent-loss classes closed: a partial document extraction
  stored as that document's complete field set; a partial policy structure
  merged as a whole one; partial verdicts applied to a relevance batch; a
  half-written narrative printed in the client's report; incomplete cleaned OCR
  replacing the source; a truncated table replacing a complete one; and — the
  one that was actually live — **every flat extraction failing on a NameError
  with nothing said**.

### Still open after item 40

1. **Nothing since item 31 has been through a real extraction.** That single
   run (reset `POST /api/llm/stats/reset` and `DELETE /api/llm/ledger/{sid}`
   first) is still the highest-value next action, and now also has to confirm:
   the truncation flag against a real `finish_reason=length`, decomposition of a
   real truncated window, the three new incompleteness notes appearing when they
   should and NOT when they should not, and that extraction quality under the
   digest prefix is unchanged.
2. `.env` still sets `OCR_MAX_PDF_PAGES=300`; the code default is unlimited.
3. `clause_catalogue.json` is 103 entries against ~352, only 10 with a code.
4. JIR / survey / loss-amount extraction is still ~2,000 lines of label regex.
5. The `_batch_extract_llm` per-field fan-out above — bounded by being a legacy
   path, but it is the one unbounded-ish cost in the recovery design.
6. `ingestion.nyaai_*` dead code; `clause_catalogue.json.bak`; the junk file
   named `e:`.
7. **Everything from P0-P12 onward is STILL UNCOMMITTED**, item 40 included.
   Commit it.

---

## 41. Common-section reuse + report-specific observation (2026-09-08)

**NO LIVE API CALL WAS MADE.** No provider request, no token spent, no real
case processed. `.env`, `Clauses.txt`, `backend/data/**`, `storage/**` and
`chat.db` unchanged; no frontend file touched.

**Run:**
```
venv\Scripts\python.exe tools\test_plan_guards.py      :: 96 guards
venv\Scripts\python.exe tools\test_report_spec.py      :: 106 checks (was 100)
venv\Scripts\python.exe tools\test_frontend_render.py  :: 10 checks
venv\Scripts\python.exe tools\test_report_reuse.py     :: 19 checks (NEW)
```

### 41.1 The contract

> **COMMON sections are generated ONCE for the case and reused by both report
> types. The OCCURRENCE family belongs to ONE report type and is NEVER shared.**

Common (already produced once by `precompute_report_assets`, which is
report-type agnostic, and persisted in `.ingestion_meta.json["report_prefetch"]`
+ `storage/field_cache/<ref>.json` `common_fields`): header, regarding,
preamble, About the Insured, insured details, policy particulars, appointment,
loss details, project details, security, survey particulars, plus the common
narrative (`preamble`, `about_the_insured`, `item_description`,
`page1_survey_brief`, `project_description`, `affected_items_specification`).

Report-specific (`field_cache.REPORT_SPECIFIC_FIELDS`, stored ONLY under
`by_report_type[<TYPE>]`): `incident_in_brief`, `cause_of_loss`,
`nature_extent_of_damage`, `our_observations`, `observation_and_findings`,
`ila_occurrence`.

### 41.2 The three defects fixed

| # | Where | Was | Now |
|---|---|---|---|
| 1 | `field_cache.COMMON_FIELDS` | carried the five occurrence keys, so the second report type was served the first one's observation | moved to `REPORT_SPECIFIC_FIELDS`; `load_common_fields` filters them on **READ** too, so a cache written before the split cannot leak; `update_field`/`update_fields_batch` no longer propagate a report-specific key across snapshots; new `load_report_type_fields(ref, type)` |
| 2 | `report.py::_resolve_narrative` | copied the FSR's rich narrative into the ILA, and an FSR silently reused an ILA's narrative | rewritten. Each report type reads ONLY its own persisted narrative (`<TYPE>.json`, then the field cache's own-type snapshot). Neither can see the other's. Preamble dropped from regeneration — it is common |
| 3 | ILA occurrence | no ILA-specific generation at all: `_obs_blocks` MERGED the four FSR-shaped fields at render, producing 8-15 bullets | new `repo_narrative._p_ila_occurrence` writes ONE concise section — max 5 bullets, one sentence / ~30 words each, deterministic cap in `_ila_bullets` that **never pads** (three supported points stay three). Stored as `ila_occurrence`, registered in `SECTION_OBSERVATIONS` |

`_NARRATIVE_SPEC` gained `ila_occurrence` and `_ON_DEMAND_FIELDS = {"ila_occurrence"}`:
`generate_narrative` SKIPS an on-demand field unless the caller names it in the
new `keys=` argument, so the case-level prefetch never pays for a report nobody
asked for. **`report_prefetch.py` needed no change.**

`_obs_blocks` ILA branch prefers `ila_occurrence`; a report generated before
this section existed still renders via the old four-field merge.

### 41.3 Flows

```
ILA FIRST                        FSR LATER
common  = prefetch (once)        common  = REUSED, 0 calls
ila_occurrence = 1 deep call     the four FSR sections = already in the prefetch,
persisted -> ILA.json                                    0 calls
                                 ila_occurrence NEVER shown on the FSR

FSR FIRST                        ILA LATER
common  = prefetch (once)        common  = REUSED, 0 calls
four FSR sections = prefetch     ila_occurrence = 1 deep call, then persisted
                                 the FSR's Observation & Findings is NEVER copied

REGENERATION (force_regenerate)
  ILA -> 1 call, `ila_occurrence` only
  FSR -> 1 call at depth="fsr", the four occurrence sections only
  Common sections are NOT regenerated in either case.
```

Policy Liability was **already correct** — section 9 is ILA-only at render
(`_v2_regroup` drops it for FSR) and none of its fields
(`md_intimated_loss`, `liability_under_policy`, `preliminary_reserve`,
`basis_of_reserve`) is in `COMMON_FIELDS`, so it was never copied from an FSR.
Likewise "a new document does not regenerate a report" (P12) and case isolation
(`_workspace_report_path` is session-scoped, the field cache is ref-scoped —
never insured-name-scoped) needed no work.

### 41.4 Call-count impact

MOCK-MEASURED by `tools/test_report_reuse.py`, which stubs the router and
counts every call:

| Action | Before | After |
|---|---|---|
| ILA first | 0 (rendered a merge of the prefetch's four fields) | **1** (its own occurrence section) |
| ILA again | 0 | **0** |
| FSR after ILA | 0 | **0** |
| ILA after FSR | 0 | **0** |
| Regenerate ILA | 0 (there was no ILA-specific content) | **1** |
| Regenerate FSR | 6 (four occurrence + preamble + our_observations) | **1** grouped call for the occurrence family; preamble no longer regenerated |

Net: one extra deep call the first time an ILA is produced, buying an ILA that
is actually written as an ILA; one fewer regeneration call on the FSR side. No
common section is ever re-extracted for the second report type — that was
already true and is now guarded.

### 41.5 Files changed

`backend/rag/field_cache.py` · `backend/rag/repo_narrative.py` ·
`backend/rag/report_schema.py` · `backend/api/report.py` ·
`tools/test_plan_guards.py` (P1-1 knows `ila_occurrence` is AI narrative) ·
`tools/test_report_spec.py` (the stale "every narrative output is COMMON" guard
replaced by the common-or-report-specific contract) · `tools/test_report_reuse.py` (NEW).

Not modified: `report_prefetch.py`, `repo_fill.py`, `doc_repo.py`, every
renderer's layout, `.env`, data, storage, and the whole frontend.

### 41.6 Verified / not verified

TEST-VERIFIED: the four suites above; a synthetic ILA + FSR render to PDF **and**
DOCX (ILA 3pp / FSR 3pp) showing the ILA prints its own occurrence section and
the FSR its four, with **neither carrying the other's**, no literal `<b>`, no
NUL; the bullet cap (7 in -> 5 out, 2 in -> 2 out); the field-cache split on
read and write; case isolation.

**NOT VERIFIED:** the ILA occurrence prompt against a real case — whether the
model actually holds 4-5 bullets of the right substance is a quality question a
real extraction has to answer. That is still the item-31-onward open item.

### Still open after item 41

1. **Nothing since item 31 has been through a real extraction.** Now also needs
   to confirm the ILA occurrence prompt's output shape and substance.
2. Items 2-7 of the item-40 list are unchanged.
3. **Everything from P0-P12 onward is STILL UNCOMMITTED**, item 41 included.
