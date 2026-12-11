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
only "PROJECT DETAILS" fields differ. Fire ILA (§6.7), the Fire FSR in the Bajaj
General template (§6.8) and the Marine cargo ILA (§15) are dedicated profiles. Other
lines of business run through the same pipeline on an Engineering template until a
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
| `test_plan_guards.py` | architecture invariants (extraction, schema, policy, persistence, completion contract); every in-project `from backend.X import name` resolves (function-local ones included); the REAL overrides router round-trips the Builder's saved state with department + report type |
| `test_report_spec.py` | the report-spec contract + real saved-report re-renders |
| `test_report_text.py` | the canonical money / list / English layer |
| `test_report_canonical_e2e.py` | Report Builder → report model → PDF + DOCX, incl. real DOCX properties |
| `test_report_reuse.py` | narrative persistence and provider-call counts (ILA↔FSR) |
| `test_report_content_42.py`, `test_report_content_43.py` | report content contract |
| `test_report_builder_rows.py`, `test_report_builder_selection.py` | Report Builder state/lifecycle |
| `test_final_validation.py` | ILA occurrence + cross-cutting validation |
| `test_claim_amount_business.py` | claim-amount semantics + hardcoding audit |
| `test_frontend_render.py`, `test_frontend_chat_index.py` | frontend render + chat index |
| `test_frontend_contract.py` | the frontend contract on SYNTHETIC cases (`tools/fixtures/frontend_contract/`, goldens recorded at the validated checkpoint): FIELD_SECTIONS of every profile; the request body (Solar structured SI JSON / WTG legacy flat SI keys, ILA / FSR, base / mutated, PDF / DOCX, FINAL) byte-identical; the AI-reachable surface of the WHOLE frontend package (paid endpoints only in `services/workspace.py`, every caller of a paid service reviewed, no `force_regenerate=True`, a forced re-extraction only behind the plan + 'Confirm Re-Extract' or 'Start over'); the REAL Builder via AppTest on a scripted backend (open ready / changed evidence, the evidence notice, the plan read and its estimate, an unreadable plan UNKNOWN never USD 0, cancel / confirm, saved edits re-applied after a Re-Extract and kept by the next save, the narrative controls, the download state) |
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
| `test_fire_ila.py` | the Fire ILA end to end on a synthetic case: one policy read, relevance, narrative, composer, both renderers, photo matrix, the SOURCE -> canonical -> Builder -> PDF -> DOCX value chain, zero network |
| `test_fire_ila_corrections.py` | the Fire rules of §6.7 on arbitrarily named documents: SCREEN == REPORT through `fire_builder_fields` (untouched values follow the facts, edits print verbatim), loss / survey / repair kept apart, human + digital verification of a disputed rating, both renderers (red placeholders, omitted eyewitness), no case literal in the code, plus an offline re-derivation of real case 04118 when it is in storage |
| `test_fire_04555_regression.py` | the Fire ILA integrity pass on synthetic fixtures of the real pilot's failure SHAPE: an insurer line never absorbs a page marker / policy wording; the claim number the correspondence pairs with THIS policy ('/'-separated), never the related policy's, "Awaited" only as a display fallback; `policy_particulars` (the policy's own printed total in words + digits, schedule items from the PDF table geometry accepted only when they add up to it, the grounded deductible clause, the related policy kept separate and never summed, possible concurrent cover flagged); schedule documents ranked by their own facts (a claim summary never supplies the risk location); the real `generate_narrative` + cause guard (a possible electrical source is never a confirmed short circuit; the policy's exclusion wording is never evidence); every survey day; no "pursuant to" an instruction dated after the survey; the statement's own author, never the survey contact; estimate never LOSS CLAIMED; "LOR will be shared" never "has been shared"; 33-of-which-3+9 never 45; installed extinguishers / hose reels never damaged items; a long AFFECTED ITEMS paginates in the PDF and PDF == DOCX; GET /report/prefetch x50 = zero generations and no disk change, concurrent polls generate nothing, concurrent explicit requests generate once, a blank Fire key never regenerates, an unmarked (older-rules) Fire asset is not served, DOCX + PDF share ONE narrative; v1 default / v2 explicit; /api/health engine mode with no secret; P8 p8.7 / P9 p9.5 / v2 suffix unchanged; zero network; no case literal |
| `test_applicability.py` | the case-aware applicability pass: the COMMON affected-item path in both departments (policy schedule never the loss source, disputed ratings stripped in both), Fire SI / excess through the common engine, Engineering provisions three-state, SI/excess classification, the relevance stage's three-state parse and loss brief, page provenance on policy rows, `_policy_selection`, case isolation |
| `test_realtest_fixes.py` | the first real-run findings: section evidence reaches the relevance call (Fire `section_terms`, three states, provenance, no figures, Engineering prompt unchanged), a long structured affected-item line stays a specification, person-name completion through honorifics / S/O / D/O / W/O, Builder provenance (only a changed value is a user edit), Sarvam separator page alignment + uncertainty, ledger attribution (case vs `_system`, reconciled), client-text cleanup (extraction language, empty annexure, identifiers never split) |
| `test_common_layer.py` | the COMMON rules, both departments: party names (§5.10), the Date of Survey attribution, ISO dates, cross-document reconciliation + OCR verification (§5.4), the material-fact audit (§5.11), `tools/rebuild_case.py` isolation (CASE-A untouched when CASE-B is invalidated, sources untouched, dry run changes nothing), an Engineering value chain source -> canonical -> Builder -> PDF -> DOCX |
| `test_policy_golden_spec.py` | Policy Intelligence Engine P0A/P0B (`POLICY_ENGINE_PLAN.md`): `backend/data/policy_ontology.json` is the one enum source (control vocabulary closed, domain vocabulary open with `recognition: unknown`); `golden.schema.json` resolves against it via `tools/policy_golden.py`; every golden in `tools/golden/policy/{examples,synthetic,cases}` validates; every promised violation is rejected (defaulted currency, derived state as origin, claim-side amount as policy value, unevidenced endorsement effect, printed heading as cover, singular applicable_section, stored derivation_role, forbidden operative primary); scenario variance and the `tools/policy_scorecard.py` v1 baseline are checked (every scorecard result carries its golden's `review_status`; a DRAFT real golden is advisory, never normative); the GOLDEN-SUFFICIENCY GUARD (`policy_golden.sufficiency_errors`, P6): a NORMATIVE golden (synthetic, or real + confirmed) states a definite contractual result only with evidence of the kind it needs in its OWN truth — grant evidence for THIS loss's peril (indicator / insuring wording / extension naming it, an all-risks or legal-liability grant, a stated peril scope of its kind), the loss stage inside a stage regime, the policy period for admissibility, a stated third-party loss / interruption, an exclusion's own wording, observed warranty facts (never an expected breach), a named clause's own wording + stated scope, a stated negating fact behind every negative result — a program / section family name is NEVER evidence; the guard checks the DIRECTION of that evidence, never its presence (A44 – A47: a negative needs the claim fact definitively OUTSIDE the stated scope — inside / possible / boundary / unknown never negate; a denying indicator counts only for the loss's own peril; an interest is never a cause; the loss date must lie where the expected admissibility says; a positive never stands against a stated negating fact); the schema's evidence fields (`scopes` incl. `stage_boundary` only beside `stage_scope`, provision `wording`, sourced `claim_truth.interests`); imports nothing from backend. jsonschema is in `requirements-dev.txt` |
| `test_policy_model.py` | Policy Intelligence Engine P1: `backend/policy_engine` data model — every golden loads into PolicyModel / ClaimModel / Derivation and round-trips through JSON; unknown domain terms round-trip verbatim (no nearest-match coercion); control vocabularies closed; origin vs derivation, value_concept vs derivation_role, grounded-or-unknown currency, claim-side amounts never policy values, evidenced endorsement effects, heading presence vs insuring status, plural applicable_sections, a stated stage boundary only beside its stated stage scope (never repeating one of its stages), `mixed` a carried internal result; POLICY_ENGINE defaults to v1 and only the approved P7 integration points name the engine; no case / insurer literal |
| `test_policy_layout.py` | Policy Intelligence Engine P2 (S0 structure only): `backend/policy_engine/layout.py` + `roles.py` over synthetic sources (`tools/golden/policy/sources/`), every stored OCR-cache document and the Cases/ policy PDFs (`POLICY_LAYOUT_CASES=0` skips those): raw text untouched, blocks tile every page, units partition the blocks, header/caption/key:value binding, cross-page tables, noise, duplicates, STRUCTURE_LOSS fallbacks, heading parent_relation (confirmed / candidate / ambiguous — never nested from numbers), conservative roles (`policy_candidate`, `unknown`; `not_policy` only on affirmative evidence — incl. a non-policy TITLE (survey / loss-assessment report, JIR, police record, minutes, challan, quotation, purchase order) at the head of page 1 before any policy title, however many policy particulars the document quotes); a corpus check whose documents are not cached is SKIPPED (never counted as run) and the same role checks run over synthetic OCR-cache entries (`tools/fixtures/ocr_cache_synthetic/`); `best_schedule_candidate` returns a policy-capable document or None — never a not_policy / certificate / claim_form / unknown one; no interpretation vocabulary and no case literal in the layout code |
| `test_policy_numbers.py` | Policy Intelligence Engine P3 (S3 / S4, parsing + grounding only): `backend/policy_engine/numbers.py` (Indian / Western grouping, lakh / crore, zero vs NIL vs blank vs dash vs NOT COVERED vs NOT SELECTED, explicit vs ambiguous currency markers, percentages, multipliers, formulas + the grounded-binding gate, dates incl. day/month ambiguity, periods, references kept unresolved, stated exchange rates) and `grounding.py` (every fact grounded to its P2 cell / block with an exact raw slice, STRUCTURE_LOSS read in quote mode, quarantine with reason codes, `ground_proposal` against hallucinated / mis-cited / claim-side proposals, per-currency totals, stated-rate conversion only); the same-number, multi-currency and claim-side fixtures (`tools/golden/policy/sources/src_p3_*`); OCR-cache + Cases/ corpus sweeps (`POLICY_LAYOUT_CASES=0` skips Cases/); no decision identifier, no case literal, engine named only at the approved P7 integration points |
| `test_policy_reconcile.py` | Policy Intelligence Engine P4 (S5 / S6, relations and policy state only): `backend/policy_engine/reconcile.py` (`reconcile(docs) -> PolicyGraph` over the P3 facts, never modifying them) and `state.py` (`policy_state(graph, docs, facts, loss_date)`); reference data `backend/data/policy_relation_signals.json`. A component / total relation needs >= 2 STRUCTURAL signals and the total's whole row / column / section scope (addends are never searched for; exact arithmetic only corroborates); a printed total that does not add up is TOTAL_MISMATCH / PREMIUM_MISMATCH, never repaired; an exact percentage is corroborative_only unless wording states the base; references resolved / ambiguous (every candidate) / missing / claim-side unresolved; limit and deductible scopes as printed; co-insurance never reduces the 100% value; a floater is never allocated; duplicates linked, never collapsed, equal numbers never duplicates; lineage from grounded identifiers only (`same_policy` = same printed number); an endorsement effect is strong only with same contract + one named target + effective date + modifying wording, else unresolved with both values kept (SI_CONFLICT); state decided only where every date reading agrees, no loss date -> LOSS_DATE_MISSING, allowed durations never become actual dates; 30+ synthetic fixtures, the 03986 replay, the stored-upload / OCR-cache / Cases/ corpus sweep (`POLICY_LAYOUT_CASES=0` skips Cases/); no claim decision identifier, no case / insurer / family literal, engine named only at the approved P7 integration points |
| `test_policy_claim.py` | Policy Intelligence Engine P5 (S7, claim facts only): `backend/policy_engine/claim.py` (`build_claim_model(statements)` — NO policy input; `statements_from_fields` refuses policy / endorsement / schedule / wording documents; `statements_from_api`), `backend/data/perils.json` (peril alias CANDIDATES + negations only — no policy family, cover or insurer meaning), `backend/data/claim_signals.json`. Several events + relations never flattened; cause statements verbatim per level (reported / observed / technical / RCA / loss category) with peril candidates, unmatched wording kept as an unknown term; `confirmed` only for an OEM / RCA technical conclusion; dates per role never substituted, ambiguity kept, conflicts only for singular roles with incompatible readings; locations per role; subjects + identifiers (partial -> item_unresolved); occurred vs claimed interest (MD / BI); claim amount kinds never policy-side; expense incurred / claimed / supported; salvage offer / approved / realised / deduction apart; quantities + tallies never forced; physical arithmetic (payload, excess load, %, elapsed days) with no contractual effect; photos never causal; the P1 brief filled only where the facts leave one answer; the 30 required fixtures, the real-corpus regressions and the stored claim-side corpus; no coverage / admissibility vocabulary, no case literal, engine named only at the approved P7 integration points |
| `test_policy_derive.py` | Policy Intelligence Engine P6 (S9, derivation, deterministic): `backend/policy_engine/derive.py` (`derive(policy, claim) -> Derivation`, validated + `check_links` clean) over `backend/data/policy_taxonomy.json` (ADVISORY peril groups / section-family response / regimes / stages / limit kinds / add-on, exclusion, warranty concepts / formula bases — candidates only, every term an ontology value, never cover). The 40-scenario matrix; the 14 `must_not_infer` guarantees; sections plural (a heading is not cover; peril / stage / interest; occurred vs claimed — physical damage never implies an MD claim); subjects mapped by identifier / category / location, NEVER by amount (a prefix -> item_unresolved); the most specific operative node with parents / components / caps kept apart; endorsement effects only when P4 proved them and in force on the loss date (never latest-wins); limits characterised (kind, scope, trigger, relationship, engaged); add-on lifecycle granted / triggered / incurred / claimed / supported apart; exclusion presence != engagement; a warranty breach never inferred; the excess engine (peril / stage scope, a formula computed only when every base is uniquely grounded in one explicit currency, stated rates only) with every rejected excess named; co-insurance 100% basis; floater never allocated; the confidence gate; the 12-step trigger graph with ids, method, status, confidence, reason codes. The permanent evidence rule: REFERENCE TAXONOMY MAY PROPOSE A CANDIDATE. IT MUST NOT CREATE A CONTRACTUAL GRANT, EXCLUSION, CONDITION OR BREACH — a definite coverage result needs a cover indicator, a grounded peril / stage scope, present insuring wording or a granted peril extension; family support is requires_confirmation, a catalogue non-response leaves the section OPEN, a family's usual condition (forcible entry) is imposed only from policy wording. Absence is never a negative: an unknown / conflicting stage or fact is unknown / requires_confirmation unless an independent grounded fact rules it out, a stated damaged-item list is not exhaustive, a model with no material-damage section is never "no MD cover", a site regime with the stage unknown is routed but requires confirmation. Scopes are conjunctive (peril AND stage AND item, the item across EVERY damaged item; '/' alternatives disjunctive; a literally named stage vs a boundary stage left to the wording). One derivation per claim EVENT (`Derivation.events`): facts cross only through an explicit relation a rule reads. The claim-level result is a conjunction over the claim's parts — sections, interests, events — combined by ONE lattice (`derive.combine`, C10): an open part keeps the whole open (not_determined, then requires_confirmation); equal definite parts keep their result; DIFFERENT definite parts (covered + excluded / not_granted, admissible + not admissible) are the INTERNAL known mixture `mixed` (P7 words it), never requires_confirmation merely because they differ; every part keeps its own result, the split is a SEVERAL_SECTIONS / SEVERAL_EVENTS finding, and one part never stands for, or fails, another. Admissibility is never concluded past an open input, `not_supplied` included. Policy words are read no wider than they speak: a stated peril scope reaches a loss peril only of its own kind (never a sibling under an acts-of-god / STFI umbrella), a specific phrase names its specific group ('flood' is not 'storm', 'collision' is not 'derailment'); a stated stage scope may carry a BOUNDARY (`Scopes.stage_boundary`) left to its wording ('maybe', never 'yes' or 'no'); a limit 'as per' a named clause takes the clause's stated scope before any catalogue regime; a P4 scope node is read through the same tables as its label (one no table reads is a question); placing facts (installed, not yet taken over) intersect; an exclusion no concept reads whose own words name the loss peril is potential, never silently not engaged. `DerivationInfo.missing` holds only declared missing facts, explanations are `notes`. An open insurance question (the plan's §17 / changelog C-list) is named, never answered by default. Golden replay (synthetic normative, drafts advisory; 17 / 17 normative PASS with an EMPTY review registry — a normative golden carries the evidence its expectation needs, and an unsupported one would be REVIEW via `derivation_review.json`, never a weakened rule or an expectation edited to pass); 03986 regression; every fixture derivation identical under three hash seeds; no family / case / insurer literal, offline, engine named only at the approved P7 integration points |
| `test_policy_adapter.py` | Policy Intelligence Engine P7 (S10, report adapter + v2 integration): `backend/policy_engine/adapter.py` (`convert_v1` the stored v1 structured policy extraction -> PolicyModel, every v1 figure re-located on the stored page text — grounded, or QUARANTINED with its reason code, a table cell before its duplicate flowing text, a strong P4 component relation before any si_component, incomplete input named and left uncertain; `claim_from_repo`; `to_report_fields` PROJECTION ONLY: the resolved HIGH-confidence operative value prints, a conflict / unresolved item prints no winner, MEDIUM is a confirmable candidate (CONFIDENCE_GATE); triggered sub-limits in the separate Applicable Limits / Sub-limits row (an add-on's own limit only when the add-on is applicable), never Sum Insured; ONE excess decision drives policy_excess AND deductible_excess, blank when it requires confirmation; add-on / exclusion / warranty printable states only; `mixed` and per-event results kept, never a binary; an explicit non-INR currency travels with its figure; display cleanup at the write boundary, the fixed point of the prefetch's global display passes so `reassert` never undoes it (`■` removed, never INR); a memo / clause cited in text v1 never extracted named `UNLINKED_REFERENCE`, never filled; `_policy_derivation` surveyor-only; `_policy_selection` additive), v1 unchanged (unset / v1 / unknown identical, the adapter never imported), v2 only behind the flag, the owned-key set (`OWNED_KEYS`) incl. the legacy flat SI keys, protected sources, the narrow API-placeholder exception, the report-time field cache never refilling an owned key, `reassert`, fail closed, Fire / Engineering composers and both renderers (surveyor-only data never printed), the stored-case replay and the 03986 regression, and two REAL prefetch runs under a counting stub (every v1 policy AI call incl. the relevance re-judge, and cloud OCR, poisoned for the whole v2 run; every deterministic v1 policy writer, OCR page work and any socket poisoned after the projection; no call class added except the native policy read (P8) and the P9 mapping (no v1 relevance call), every non-policy class identical; `POLICY_ADAPTER_PREFETCH=0` skips them); isolation via `tools/policy_isolation.py`; P8 + P9 present (the mapping reached only through the adapter); the P10 panel reads `_policy_derivation` only |
| `test_policy_extract.py` | Policy Intelligence Engine P8 (S1 / S2, the native policy read): `backend/policy_engine/extract.py` over the recorded synthetic replies (`tools/golden/policy/p8/`) and the ECHO reader (`tools/p8_echo.py`, a literal test double of the request's own text — tools only, never a model): the reader has ZERO claim context (every request line is the document's own text or fixed markup; no file name); S0 routes the read (claim form / certificate / not_policy / unknown never read; a policy_candidate's figures stay POLICY_SOURCE_UNCONFIRMED; the model never changes a role); deterministic unit windows with cell ids; strict JSON (any other key, a truncated or incomplete reply -> nothing enters); per-UNIT admission (a record from a unit the reply did not complete never enters; outside its request -> quarantined); bounded recovery (decompose, only missing units re-read, a lone unit split by blocks / rows, a completed child survives a failed sibling, holes named); the CODE reads every figure (cell / quote / anchors; wrong cell / page / label / figure / currency -> quarantine; TABLE CELL > DUPLICATE FLOWING TEXT incl. the cell the quote itself restates); anchors slice the source (not printed / printed twice / spanning another provision / truncated -> ANCHOR_UNGROUNDED); value concepts / states / currency never normalised or defaulted; program / section / interest separate; scopes only where stated; core, subjects, co-insurance, durations, references (resolved / ambiguous / missing, never a catalogue), the wording index (per-unit gaps re-read), endorsement evidence (candidates only; P4 decides); the native model round-trips and derives link-clean; SECTION IDENTITY (A62: a printed title is never a section's identity — title + the grounded P2 heading path above it (`Section.path`; the reader's proposed path only selects among prints, never stored) + interest + subject matter; a continuation / another window's re-mention is the same section; ambiguity keeps both, within and across documents; no endorsement supersession through identity); the ONE-WAY legacy projection; routing native / partial / P7 legacy fallback (never native -> legacy -> convert_v1); incomplete input fails closed in the projection; isolation, the P9 boundary, no literal; the real-pilot rules (A76: an ungrounded / conflicting currency keeps the grounded amount, currency unknown, `CURRENCY_UNGROUNDED` named, no default INR, a recovered currency never makes a primary; A77: `normalize_scope` — a scalar scope is one entry in every dimension; A78: an uncertain concept keeps the amount with concept unknown, a percentage figure is never an amount; A79: a lone header row closing a page binds the next page's figure row) and the project-schedule CEV regression; the local corpus sweep and the 03986 structural regression (`POLICY_EXTRACT_CORPUS=0` skips the corpus) |
| `test_policy_mapping.py` | Policy Intelligence Engine P9 (S8, the grounded claim-to-policy mapping): `backend/policy_engine/mapping.py` with an INJECTED fake call (recorded / scripted replies, never a model). CLAIM-EVIDENCE GROUNDING against the stored claim-document page text (exact -> verified, representation-only -> fuzzy, absent / no quote -> ungrounded, cited on the wrong page -> ungrounded `GROUNDING_PAGE_MISMATCH` never repaired, several pages with none cited -> `QUOTE_AMBIGUOUS`, no stored text -> `CLAIM_TEXT_UNAVAILABLE`; an API / manual record supports with NO page status; the fact stays in the ClaimModel); THE GROUNDING GATE (a definite answer resting only on ungrounded support -> its type's open answer, `MAPPING_UNGROUNDED_SUPPORT` — the hallucinated-quote regression); ids (invented policy / claim / event ids, duplicate mapping ids); strict reply (empty / malformed / truncated / omitted / duplicate / unknown / illegal / wrong vocabulary / extra key / a figure in a reason); per-batch completion (a failed batch leaves only its records missing, never a valid prefix); sections, A62 (same title, different path -> separate by sid), `maps_affected_subject` (never a selection), exclusions (presence != engagement, never an effect, `potential` never demotes cover), warranties (applicability only, never a breach), trigger characterisation (never 'triggered', evaluated by derive; a limit "as per" one clause reads that clause), add-on lifecycle kept apart — each through `derive(policy, claim, mapping)`; no figures, compactness, event isolation, unknown family, provider contract, cache key + staleness, derive without a mapping unchanged, 03986 / BI-only / transit, the local corpus, `adapter.apply_v2` with an injected call (runs once per run, persisted, reused, fails closed, no v1 re-judge); isolation; the ONE claim-side / policy-side split `adapter.claim_documents` (P8's S0 route over the coarse doc_type, old repos unchanged — U) and a definite `maps_affected_subject` resting on its named, supported subjects (V) (`POLICY_MAPPING_CORPUS=0` skips the stored cases) |
| `test_policy_derivation_panel.py` | Policy Intelligence Engine P10 (the Builder derivation panel, VIEW ONLY): `frontend/views/report/derivation.py` over schema-true synthetic derivations, the real fail-closed blob and every golden's real `_policy_derivation`: absent (v1) -> nothing, malformed -> "Derivation data could not be read", fail-closed -> "Policy derivation unavailable" + the error; every stored status verbatim (resolved / conflict_unresolved / resolved_per_subject, limit states, excess selected vs requires_confirmation with every candidate and no winner, add-on dimensions, exclusion potential never "excludes", a warranty never "breached", `mixed` kept), missing information, trigger graph order + policy / claim / mapping ids, events separate, unknown ids verbatim, no currency conversion, the input never mutated; no engine import, stdlib + streamlit only, no widget / session_state / field write, no renderer reads `_policy_derivation`; AppTest of the real Builder (Engineering AND Fire): zero added backend requests, no added button, the stored blob unchanged |
| `test_policy_hardening.py` | Policy Intelligence Engine P11-A (the META / architectural guard, offline): the rollout state (POLICY_ENGINE defaults to v1, nothing sets v2, every v1 policy path and the P7 migration converter still present); the boundaries (isolation, no frontend engine import, no provider SDK / router / network / pipeline import in the engine — the adapter's local OCR-cache read the one exception — and the P8 read / P9 mapping reached only through INJECTED calls); the hard-coding audit with its literals read from the goldens and stored cases (case / claim numbers, insurer / insured names, golden source files and monetary figures, every money-sized literal a reviewed size bound, 'INR' never SUPPLIED as a value); a contract registry pinning each permanent contract and each OPEN insurance question (C1, C4 – C7, DD/MM) to its live guard in the phase suites; the family-blind probe (an unknown program family leaves every normative golden's definite results unchanged); the integrated v2 failure-mode matrix through `repo_fill._apply_policy_v2` (no policy / claim document, malformed / incomplete / failed native read, legacy-only and partial repos, missing wording, no / ambiguous loss date, projection failure, mapping failure / malformed / truncated / omitted record — fail closed, evidence kept, uncertainty named, no v1 AI stage, a native read never through `convert_v1`); the cache / version identities (P8 reader version, P9 mapping key over policy / claim / grounding / version, stale mappings never read, the v2 derived stamp tied to the reader and mapping versions); serialisation (round trips, older additive JSON, strict unknown keys); determinism under three PYTHONHASHSEED values; P10 view only and no client leak; tracked-file hygiene (no env / key / secret / storage content); ONE current documentation state with P11 in progress, never closed; the real-pilot registry (A76 – A79, H2, H3 each pinned to its live guard) and H4 (`tools/policy_engine_pin.py` runs a comparison step under the requested, asserted engine) |
| `test_policy_windowing.py` | P11 H5 / A84, offline: proactive FULL requests under 12,000 chars + 12 parts; over-bound P2 parts recursively split at whole blocks / table body rows with table identity and context preserved; indivisible oversized leaves fail before provider; every child exactly once and ordered; bounded recovery per window unchanged; facts / sections / P4 relations survive; `MAX_TOKENS` unchanged; reader p8.7 + v2 suffix `.p9.a85` |
| `test_policy_structured_output.py` | the post-real-run repairs, offline: `parse_reply` stays strict (fenced / prose-wrapped replies rejected); `mapping.output_schema(request)` is REQUEST-SPECIFIC and grouped by record TYPE (A89: one branch per type present, `id` an `enum` of that type's requested ids, the type's legal answers — validated with jsonschema: every legal answer representable, every cross-type answer, unrequested id, misplaced trigger / subject field and other event id impossible; duplicates / omissions schema-representable and rejected by `map_policy`; optional properties <= 24 and union locations <= 16 on the maximal eight-type schema; no nullable / type-array union; the REAL 03986 request rebuilt offline from the audit, `P9_SCHEMA_03986=0` skips), closed objects, no unsupported construct; the router's `output_schema` (mocked httpx: Anthropic `output_config.format` json_schema, Haiku classify tier, no beta header, timeout / cached prefix / ledger unchanged; no schema = the old request byte-for-byte; OpenAI / local refuse before transport); the ONE P9 seam builds the schema from the prompt's request (a prompt with no request is refused before the router) and P8 never passes one; A85 labelled single-figure cells keep their amount; A87 a sectionless value is never DIFFERENT_SECTION |
| `test_policy_validation_runner.py` | P11 offline acceptance of the resumable validation runner `tools/policy_validation_runner.py`: P8 raw-reply-first / native reuse, P9 raw + MappingResult checkpoints (any saved attempt of the SAME request is replayed, never re-sent), the outbound guard (case, operation, cost cap, unknown-cost stop, pre-summary stop — refusals are `ProviderGuardStop`, a BaseException, so no semantic `except Exception` turns a refusal into a provider attempt), atomic install, the production-wired fake P8 -> P9 -> derive -> install -> report route + its zero-delta rerun, multi-document resume, the 11-point production-wired crash matrix (crashes are BaseException kills; per-row first / restart P8 / P9 calls, completed-request repeats 0, DOCX / PDF generated vs reused), DOCX / PDF reuse bound to the FULL report snapshot identity (case state, report data, derivation, mapping, engine + suffix, EXTRACT_VERSION, MAPPING_VERSION) AND the artifact SHA, with negative tests per component, the CLI `--run-real` path with an INJECTED provider transport (`--authorized CASE` must equal `--case`, allowed operations, cost cap, unknown cost, every report-stage provider operation refused), SUMMARY_COMPLETE before FIRST_TRANSPORT, `--dry-run`, the REPORT PROFILE (department / sub_type from the saved report-prefetch slot, `--report-type` explicit, never ReportRequest's 'Solar' default; part of the report snapshot identity) and the zero-AI REPORT READINESS gate (`--through-report` with a narrative asset not saved where `_resolve_narrative` reuses it stops in PRECHECK, `REPORT_NOT_DETERMINISTIC_READY`, 0 transport; a semantic run is never blocked and the same audit later resumes `--through-report` with 0 repeated P8 / P9), the A88 rules (a structurally valid but incomplete mapping stops at P9 with `MAPPING_INCOMPLETE`: case state untouched, no derive / install, evidence kept, a rerun makes no new call; the current mapping version (p9.5) then completes with 0 P8 calls and installs into `installs/attempt-001`; two install attempts leave attempt-001 byte-identical); the historical unknown-cost ACKNOWLEDGEMENT (an unacknowledged unknown attempt blocks; a wrong request id / case / attempt / evidence / operator, a copied audit, an edited fingerprint or ledger row never unblocks; `--acknowledge-unknown` needs `--authorized CASE` and never runs with `--run-real`; the exact one excuses ONE `policy_mapping` transport and is consumed first; the ledger still counts the attempt unknown; a new unknown attempt, `policy_read` and report operations stay blocked). It stubs `load_project_env` (a later import reloads `.env` with override=True and pointed the synthetic cases at REAL storage) and asserts every run stays inside its temp tree |
| `test_provider_accounting.py` | provider timeout + accounting (P11 H2 / H3), offline (scripted httpx, temp ledger, budget file untouched): the read timeout is REQUEST-AWARE and bounded (`router.read_timeout`: a P8 full read gets its allowance-sized timeout, classify / narrative keep the base, the ceiling holds); EVERY outbound attempt is a ledger row (success observed; timeout / transport / HTTP error with usage unavailable, cost unknown, tokens and cost NULL — never 0; a malformed body keeps its reported usage); attempts numbered, retries bounded, repeated timeouts fail closed; no secret in any row; `get_case_ledger`, the attribution telemetry and `llm_cost_report.py` count unknown attempts apart; historical rows load |
| `test_provider_failure_diagnosis.py` | the first real Bajaj Fire FSR run (2026-11-03), offline: every way a provider call comes back without text has its kind (`router.FAILURE_KINDS`) on the outcome and in `/api/credits` -- this application's spending limit (before transport: no request, no ledger row), a missing / rejected key, the provider quota (never retried), rate limit, timeout, network, an over-long request, other HTTP errors, empty / malformed replies, OpenAI and Anthropic, every transported attempt still ledgered (H3); the admission waits for in-flight reservations when the attempt alone fits (bounded, never past the limit) and refuses at once when it does not; a refused window is never decomposed; the REAL FSR path behind the limit (refused documents / policy read stored incomplete and named with the cause, the narrative stops sending and is never finished, GET pays nothing, facts kept) and after it is raised (Re-Extract reads only what was not read, the policy included; the narrative finishes, each call once); the surveyor's words per kind |

| `test_report_quality_contract.py` | the report-quality pass, Fire ILA + Engineering ILA through the REAL path (`tools/_report_quality_fixture.py`: prepared narrative on a scripted router -> GET hand-over -> Builder edits -> `_generate_report_impl` -> DOCX + PDF): SCREEN == REPORT for ~30 field kinds incl. structure edits, edit 2 replaces edit 1, untouched derived value recomposes / real edit wins; soft wraps, NBSP, tabs, no line break in a justified paragraph; casing (sentence case, Smart Title, protected tokens, idempotent); numeric Annexures (1 first, contiguous, same source same number, DOCX = PDF, no file name); observations (no cap, grouping, varied openers, no fact lost); zero network |
| `test_builder_structured_policy.py` | Sum Insured / Excess as plain tables in the Builder (Fire + Engineering, no visible JSON anywhere), a cell edit keeps the row's metadata, the payload's SI rebuild, the REAL Builder via AppTest (edits through widgets land in the structured record; the Common-card claim-number edit survives -- one widget per fact) |
| `test_fire_04518_regression.py` | the 04518 live-pilot repair: Total SI labels (Total Sum Insured / Total SI / Total S.I. / (INR)), single- / multi-row schedule geometry anchored on the total row, POLICY_TYPE_CONFLICT + the contract's printed product, perils (the department is not the peril), typed event times, document status, unit-aware totals, negative findings, physical conditions, the statement fidelity gate, property vs marine classification, job-suffix case lookup, the PDF split-line rule; plus an offline oracle over the REAL saved 04518 evidence (`POLICY_04518_REAL=0` skips; `FIRE_04518_EXPORT=<dir>` writes the repaired DOCX / PDF) |
| `test_statement_fidelity.py` | the Fire statement record and its guards (English = its own transcription, summary refused, speaker name only from the statement, [illegible] / [unclear]); English and Hindi synthetic statements end to end: complete, ordered, first person, dates / times / numbers / names / negations / uncertainty kept, Quote -> statement -> Unquote in DOCX and PDF, Builder = model = DOCX = PDF, statement edit 1 / edit 2 round trip, GET x20 and DOCX / PDF make zero provider calls |

| `test_narrative_grounding.py` | the proposition-level narrative guard: atomic claims, SUPPORTED / DERIVED / ATTRIBUTED_TESTIMONY / UNSUPPORTED (never word overlap), event times AND dates (noticed / occurred / intimated / appointed), requested vs received (stemmed; a held file is not furnished), weather / floor / floor material / storage arrangement, the support record, the escaped real-pilot shapes, the REAL saved 04518 narrative (`NARRATIVE_04518_REAL=0` skips) |
| `test_statement_bridge.py` | statement facts outside Quote / Unquote: `statement_fidelity.statement_facts`, attribution required, the semantic lock (approximation, negation, knowledge type, noticed vs occurred, never our observation), a complete statement (verified or awaiting review) supports only ATTRIBUTED clauses, an incomplete one supports nothing, no verbatim copy, the quotation untouched |
| `test_fire_ila_statement_contract.py` | the Fire ILA statement contract `fire-stmt-2` through the real path (scripted page-by-page transcription, prepare -> GET -> generation -> DOCX + PDF, the REAL Builder via AppTest): multi-page handwritten Hindi with first / last page facts, hearsay, negation, uncertainty, money and the declaration; metadata segments apart; the quotation in the Builder, saved asset, model, DOCX and PDF == the approved translation; section order; the AKG introduction before Quote with no printed draft label (the draft state in the record); the maker from the record; saving / editing / manual provenance / a case record's FINAL never approve; an explicit approval of the exact text does, persists, and is withdrawn by an edit, a new transcription or a replaced source; hidden / deleted / emptied sections block FINAL; English typed auto-verified; bilingual; several makers never merged; no statement -> no section; an incomplete window decomposed and its hole marked in place; detected-but-not-transcribed keeps its section; summary / duplicated / reordered segments fail the full-statement contract, a summary-shaped answer is refused; sanitizers never touch the quote; attributed summaries elsewhere, stale after an edit; zero provider calls on reads / renders |
| `test_fire_ila_display_rules.py` | the Fire ILA display rules (2026-10-15): API DISPLAY PRECEDENCE (a present case-record value stays in its designated field -- period, type, place, dates, cause, estimate, claim number -- whatever a document, a cached field, a Builder value or a header echo says; the documentary reading kept in provenance / the policy analysis / a conflict; only an attributed `_api_display_overrides` record bound to the API value prints another; blank API locks nothing; amounts never cross roles; Engineering keeps the schedule's period); inline capitalisation of a shouted address / name / bank SEGMENT in Fire prose (identifiers, acronyms, units, the quote untouched; Builder == model == DOCX == PDF); left-aligned Fire narrative bodies in DOCX and PDF (no stretched word gap), Engineering still justified; statement attribution by FIGURE (a bill-only / API-only figure, a range, conflicting timings), UNACCOUNTED / INCOMPLETE statements support nothing but keep their labelled section, COMPLETE pending ones support attributed drafts, the quote untouched by cleanup, FINAL refused; the API place of loss is never taken as where the loss occurred or as proof of cover; the Fire presentation of About the Insured (stored value and Engineering unchanged); STATEMENT-ONLY claims with no figure (withheld / attributed / never our observation, one shared word or two place names never decide, a statement-only clock time, a surveyor edit named for review on the Builder read and at generation) |
| `test_fire_ila_presentation.py` | the Fire ILA presentation: Claim Details end LOSS CLAIMED + PROVISION AMOUNT (the case record's estimated loss; never a document figure / gross / assessed / reserve; no estimate -> the supported formal claim named for review, else the red slot -- an unreconciled or scan-only bill never prints; a typed figure as typed); ONE Insured's Claim sentence; no excess inventory row (held internally), the undecided / conditional excess; no Sum Insured total counted twice; structured affected-item rows (two of one name, group headings with the verification status, no default quantity, no status as a specification, conditions as recorded / attributed, review issues); the claim bill's exact-decimal arithmetic; API values kept beside documentary readings (peril, place, appointment mail vs intimation date) and the API payload file untouched; location conflicts qualified; LOR status; the Fire-only narrative rules (and none outside Fire); Builder == model == DOCX == PDF, table values not justified, group headings kept with their first row |
| `test_human_narrative.py` | evidence-driven points in both departments, natural opener/attribution retention, micro-bullet grouping, cross-section repeat removal (never a section's last sentence, never the cause section's cited evidence) |
| `test_narrative_quality.py` | the shared AKG Human Surveyor Writing Contract, read-only quality gate, 12 loss/technical/evidence fixtures with owner/table/safety fact inventory, generation dispatcher with injected answers, bad/good wording examples, conservative repetition flags, manual text unchanged, no client metadata leakage |
| `test_affected_items_table.py` | the FULL-WIDTH affected-items table: column choice (2-5, chosen once), '—' for a missing cell, conservative legacy conversion, inventory out of observations; the real path for Fire ILA + Engineering ILA / FSR at 1 / 2 / 5 / 10 / 30 rows, first / second edit, add / remove, long cells, acronyms; DOCX top-level table with repeating header rows, a paragraph on each side, full width; PDF header repeated, full width |
| `test_party_resolution.py` | insured / insurer / address candidates by contractual relationship (`party_resolver`): identity conflict, risk location never the insured's address, issuing vs registered office, conflicting offices, related policy excluded, labels inside an address, a held address never shortened, the insurer's name never its address; the real 04518 evidence and a sweep of every stored prefetch slot |
| `test_claim_resolution.py` | the claim number for the primary policy (`policy_particulars.claim_resolution`, `report.report_claim_no`): the relationship matrix, CLAIM_NO_CONFLICT, the surveyor's selection, both departments through the real path, the Builder candidate view |
| `test_dynamic_layout.py` | dynamic content never damages formatting: SI / Excess / items growth, custom field + section, rename / remove / restore, long content, second edits, and measured DOCX / PDF invariants (page size, margins, font, header / footer, section table widths, spacing, band extent, fonts, footer position) |
| `test_live_findings.py` | the 04518 final live findings, generic + synthetic: Regarding (a cause phrase never the affected item, never 'due to due to', the contract's policy type; Fire / Flood / Burglary / MB / Wind / Solar), the section-body heading sanitizer (Fire + Engineering, real path), one dd-mm-yyyy prose date style (statement quote untouched), address cleaning + casing (Fire + Engineering), Insured's Claim never enumerating 18 / 30 items, narrative support provenance (SUPPORTED located or SUPPORT_INSUFFICIENT, DERIVED with its basis), the unverified-statement gate (4 scenarios + basis lists), OCR-garbled specifications. The REAL saved 04518 state is checked in `test_fire_04518_regression.py` PART B (B24 - B37) |
| `test_render_subprocess_cleanup.py` | offline Fire ILA and Engineering ILA DOCX/PDF renders leave no new Python or office helper in the test's own process tree; unrelated user processes are excluded |
| `test_excess_completeness.py` | the documentary excess inventory (`policy_engine/excess.py`): values / sections / perils / interests per candidate, every page shape (native lines, a flattened text layer + wrapped [TABLE] blocks, markup tables, transposed excess tables, flattened package schedules), the false-positive guards (limits, sums insured, identifiers, furniture, 'in excess of', a flattened column header), the conversion / P9 cache key keep it, plus a read-only sweep of the stored OCR corpus (`POLICY_EXCESS_CORPUS=0` skips) |
| `test_fact_lifecycle.py` | the canonical fact ledger's owner / stage contract: no credit for empty, wrong-field or raw-field values, POST_RENDER needs artifact fields, explicit dispositions only with visible wording |
| `test_final_blocker_e2e.py` | twenty scenarios (Fire / Engineering / Marine cargo) through the REAL prefetch -> narrative -> GET -> generation -> DOCX + PDF, every value checked under its labelled destination in BOTH artifacts; the corpus invariants (excess candidates missing, material facts unaccounted, fabricated statements, inventory in affected items, cross-peril, DOCX/PDF mismatch, read-time calls, amount roles, cross-talk) written to `audit/final_blocker_acceptance.json` |
| `test_policy_interest_typing.py` | the insured-interest gate and Sum Insured typing, Fire + Engineering: a claim document recording the AFFECTED property as another party's holds back an own-property section AND a liability / custody section (`INSURED_INTEREST_UNRESOLVED`, every row a candidate, nothing auto-printed); a section limit (AOA / AOY) and a declared value are typed, never a Sum Insured; TOTAL SUM INSURED is never a limit; a premium 'Total' is never the Total Sum Insured (`report_prefetch.total_si_from_text`); the relevance prompt and the loss brief carry the finding; contrasts (own property, no interest evidence) unchanged |
| `test_narrative_integrity.py` | the narrative guard on the real failure shapes: ONE abbreviation-safe sentence splitter (`report_text.split_sentences`), a postal-address line vs an OCR paragraph holding an address, non-receipt is not receipt, a sentence whose referent was removed goes with it, fragments, attribution to the recording document, scanned-only amounts, outlier / disputed event dates, identifiers in prose, the generation's removals persisted with the asset (`_narrative_removed`) and named on every read, photographs only when the report carries them; contrasts for each |
| `test_report_source_reconciliation.py` | `evidence_reconcile` and the report path: ISO 6346 / registration identifiers (corroborated, superseded, disputed, two objects stay two, nothing corroborated -> nothing printed), event dates from labels and clauses (a planned date is never an event), `AMOUNT_UNVERIFIED`, survey site vs landmark / OCR variant, an incident notice is never testimony (`NOT_A_STATEMENT`), a listed document is not a role, the case record's reference outranks a document's, OCR spelling variants of the item line, roman numerals, the report profile (`CONFIRMATION_REQUIRED`, nothing billed at upload), surveyor notes one tagged line each, Builder == DOCX == PDF end to end |
| `test_fact_lifecycle_semantics.py` | material-fact retention by KIND (dates in any format, periods, companies with / without legal form or 'M/s.', people with / without honorific, places, dash style), a contrast per kind (a different value stays unaccounted), the five audit states incl. `awaiting_owner_stage`, an outranked value stating the same fact mapped and a contradicting one named, a withheld statement's bare date vs its text in an artefact |
| `test_global_review_safety.py` | uncertainty never becomes a fact: digital text / a document count / a passing check digit never settle an event date or identifier, a disputed identifier is withheld without a rival, a schedule item or section term is never excluded by word overlap or one row's verdict, a surname alone never retains a person, a noun prefix is not a referent, the shared guard per section AND on the real read path for Engineering + Marine ILA, `source_revision` follows every narrative input (facts, roles, case record) but never a relevance re-judge |
| `test_report_profile_ui.py` | the REAL Streamlit setup: no department for a missing / unconfirmed / unsupported profile, explicit Fire / Engineering + sub-type selection, Fire -> Engineering never reuses the Fire sub-type, `reset_rb` drops the previous case's setup widgets, resolved Fire / Marine / Engineering render |
| `test_fire_ila_narrative_engine.py` | TASK 10A / 10B, synthetic: content-only document types under misleading / swapped names, the type review note, reused types kept, the Fire legacy selectors on content (other families on keywords), OUR survey record by content and the observation rule in every Fire case, attributions by content label, the rating line by kind; the REAL prefetch -> narrative -> GET -> generation -> DOCX + PDF under honest vs swapped names (same types, same printed report, no file name printed); the evidence package (chronology with sources, statements, survey, inventory ours vs reported, other damage, policy terms, conflicts) and its prompts; the eight consistency checks (each fires on its defect, silent on a clean report, notes never printed); claimed vs recorded source, surveyor edits reviewed by the whole guard; six scenarios (transformer impact, MB-related loss, fire stock, flood, several assets / locations, conflicting accounts) |
| `test_fire_ila_rootcause.py` | the 2026-10-15 root-cause pass, synthetic: damage linkage by the row's own state (stems, names, inventory contrasts, unreadable condition in a damage column), group parents, two equipment groups with every component, [unclear] marking and spelling-variant issues; a glued total row is never an item, total-only Sum Insured; schedule scope restrictions / location statement / co-insurance / hypothecation banks (never the wording); excess identity by figures AND scope and the EXCESS row naming an undecided unscoped deductible; the SFSP peril set, documented peril first, the peril FACT_CONFLICT; OCR reliability (uncorroborated / anchor misreading), the survey site withheld or kept; document names; the AKG statement introduction variants and the attendee record; statement review hints; guard ng6 (names, our observations, one attribution); SFSP display; the cost view |
| `test_fire_ila_release_hardening.py` | the Fire ILA release review and file-name independence: severity and version-bound finding ids (presentation-proof, re-opened by a changed sentence / evidence / narrative), attributed evidence-linked resolutions on the conflict record (a critical one never by 'the text stands'), DRAFT vs FINAL 409 `NARRATIVE_REVIEW_REQUIRED` on the real path with the Builder's ids, autosave never resolves, Engineering untouched; the new consistency checks (replacement, event dates, place vs survey site, amount roles, verification status, dropped rows, persons met, API display, quotation); content-ordered documents and the explicit pickers (formal claim conflict, earliest appointment, every statement maker, equal damage lists, schedule order), the content-only insurer address, the legacy insured fill; the REAL path under honest / misleading / reversed names prints identical DOCX + PDF; the one controlled AI correction (off by default, authorised, capped, single attempt, validated, recorded, superseded copy, ledger op); the OCR ledger read and cost stages; the Builder's release review panel (AppTest); an unfinished narrative generation (the HTTP 400 shape: no marker, nothing persisted, `GENERATION_FAILED` on every read, never retried on its own, a failed regeneration keeps the finished asset, the old marker-only leftover, one failed section, Engineering ILA, the prefetch's common-narrative note, the Builder notice) |
| `test_fire_ila_language.py` | the Fire ILA in English whatever the documents' language (§6.7 "reads in English"): `english_split` vs the earlier backstop on a corpus (identical text), the report-language check's codes / severities / located source readings / text-bound ids, Hindi item lists (English cells print, source reading internal, figure missing / added / uncertain, never `[unclear]`, untranslated lists withheld AND named), the spec's technical examples, the Hindi statement (complete translation, Hindi left / a Devanagari name -> structure finding + blocker cleared only by explicit approval, two witnesses, bilingual, 'English' carrying Hindi never auto-verified), the Fire-only prompts, the REAL path (Builder review == generation ids, the record carried after a generation, never handed out, a posted copy ignored; 409 FINAL; CRITICAL never closed by 'the text stands'; corrections close every item) and DOCX + PDF (every printed Devanagari word named; FINAL prints none), purity, Engineering unchanged |
| `test_global_blocker_closure.py` | documents received / awaited / not provided (`repo_fill.document_status`): the Engineering REMARKS print them, the Fire STATUS prints only its standard sentence and names a contradicting record for review (`STATUS_TEMPLATE_REVIEW`), both renderers, a STATUS edit as typed; every distinct recorded condition of the same item; the ledger's bookkeeping (placeholders, '/-' / zero fraction / punctuation, typed key/value entries, tally lines as property rows, Fire printable destinations, the roman purview re-read) and a `review_class` on every unaccounted fact (never a credit); `REPORT_FORMAT_LIMITATION`; the Fire template is never a Fire peril; profile selection at every API entry point (409 `REPORT_PROFILE_CONFIRMATION_REQUIRED` before any read / run / job, explicit Engineering unchanged); the evidence contract at generation, persistence, GET (the FSR / common-narrative bypass) and Builder autosave, never on a surveyor's own text; material conflicts (critical vs settled, attributed confirmations, the FINAL release gate, drafts allowed); narrative ready / stale / missing, zero calls on a read, explicit regeneration, superseded autosaves never an edit |
| `test_fire_ila_global_20261022.py` | the frozen source snapshots of two real solar-pump cases (`tools/fixtures/fire_ila_20261022/`, read-only evidence, never production data): survey-form captions are no witness statement, removal context kept, base + dated schedule entries (an addition in force counted once, Burglary / liability never in the Fire total), the located general excess, annexure references, document-led prose and placeholders reaching the release gate, the real prepare -> GET -> generation -> FINAL 409 path |
| `test_fire_ila_final_format.py` | the 2026-10-22 final Fire ILA format: document-led prose named (one MINOR, routine MAJOR) and comparisons MAJOR, the purview's own sentences never document-led; the same finding in other words removed (the fuller kept, never across a status / negation, Fire only); the 5-7 / up to 10 observation guide, ten points all print; the insurer office (appointing mail's signature, then the policy-handling office; surveyor / broker / insured / loss addresses never; two appointing offices -> conflict -> red slot; page 1 == Policy Particulars); LOSS CLAIMED from estimatedLoss; the standard STATUS sentence + LOR date field + `STATUS_TEMPLATE_REVIEW`; the exact DECLARATION after STATUS (and any added section), static; purview numbering; photographs through ReportLab AND Word (`FIRE_FORMAT_WORD=0` skips Word) for 0 / 1 / 2 / 3 / 4 / 5 / 8 / 9 / 12 photos +- a page-1 photo: the page-1 frame on every report (empty unless chosen), DOCX exact unsplittable slots of the page geometry (`FIRE_PHOTO_ROW_MM`), equal, each photo filling its slot's width or height, at most 2 x 2 per page, aspect kept, every photo once, page-1 photo on page 1 only, STATUS < DECLARATION < sign-off < PHOTOGRAPHS, declaration closing row kept with the sign-off and no signature-only final page, no blank page, Word and ReportLab photo pages identical (their text pages may differ by one); the schedule's section entries against the date of loss, another section's excess never printed, an edited SI table kept, the recorded-values row never beside the schedule table; affected items: a newspaper's area damage never a component or a cross-check finding, each distinct condition once with its sources internal, a status-less row never under another row's status heading; the statement maker: a kinship word never a name, a Devanagari name's Latin spelling from the statement's own English text, a salutation before 'I, <name>'; the heading exactly 'DECLARATION:'; a stale Builder / DB-saved echo of server-derived evidence or of the narrative marker never wins at generation (real path); Engineering unchanged |
| `test_fire_ila_layout_20261023.py` | the 2026-10-23 Fire ILA presentation standard: PROVISION AMOUNT the instructed sentence verbatim for every loss (no estimate / Sum Insured / item), only the slot red in DOCX + PDF, an entered reserve instead, LOSS CLAIMED + PROVISION AMOUNT rows kept, the real path (a typed reserve prints and is never overwritten, edit 2 replaces edit 1, an edited paragraph verbatim, zero provider calls); the page-1 photograph FRAME (DOCX fixed-width exact-height bordered cell, one empty paragraph, no icon / text; PDF the same frame; inside the margins, clear of the footer, banners + identification block kept; the chosen photo contain-fitted, an unchosen one never; page 1 too full -> no frame, the photo to the grid; Word COM: a picture inserted, resized, replaced, saved and re-opened in the frame on page 1, page count unchanged; `FIRE_FORMAT_WORD=0` skips Word); the grid geometry from the page, sign-off before the appendix, no padding duplicate, header + "Page X of Y" on every later page |
| `test_fire_targeted_20261023.py` | frozen snapshots of two real Fire cases (`tools/fixtures/fire_targeted_20261023/`, read-only evidence): a property-definition verdict never a whole-loss coverage verdict (per-item preliminary allocation, parent / child Sum Insured never added, `PROPERTY_COVERAGE_UNRESOLVED` / `BLANKET_NON_COVERAGE`); the case record's date of loss kept beside a documentary one; malformed OCR dates (calendar-validated) and supporting-structure contradictions as `SOURCE_EVIDENCE_REVIEW`; a garbled source's equipment roles / serial readings as `EQUIPMENT_IDENTITY_REVIEW`, never counted; replacement / unaffected units out of the damage table; statement review hints ('S HP') keep a statement pending; the Sarvam image cache hit; one Quote / Unquote; on the REAL path the source review reaches the release gate and an emptied Builder echo never clears it |
| `test_fire_ila_sections_20261024.py` | the Fire ILA section order (Claim Details, Preamble, Policy Particulars, About, Construction, Circumstances, statement, Newspaper Cutting / Police Report, Nature & Extent, Observations, Purview, Insured's Claim, Provision, Status, Declaration) in the model, the Builder, DOCX and PDF; CONSTRUCTION and NEWSPAPER / POLICE from located evidence (`fire_sections`: policy schedule pages only, content not file names, embedded in JIR / MOM / statement); grounding; the guard's section rules (documentary vs our observation, absence only as recorded, plot vs built-up area, invented dimensions / materials / business / damage, reference numbers, registration, 'confirms', 'no FIR', the insured named by a news report); conflict findings; blank = heading + one empty line, no call, no release item; failed / unusable section never fails the narrative; an older asset served with the sections blank; existing prompts byte-identical; Engineering unchanged |
| `test_fire_ila_narrative_contract.py` | the Fire ILA section-writing contract (`fire_ila_contract`): no document names in narrative sections (Purview cause included, a policy citation kept), section boundaries, at most ten numbered observations with verified-visit headings, approved static wording, the blank-Nature shadowing fix, construction read by cells, our survey site, survey dates |
| `test_fire_ila_postint_regressions.py` | the post-integration regressions, synthetic: a stale `_derived_version` is changed evidence re-derived once in mode 'open' (a current one starts nothing; the re-read places dropped from a stale read); `survey_record_role` by type, content and content roles (a GENERAL survey note keeps the place-of-loss / survey-site separation, another party's record never supplies our survey site or date); a typed Observations section through Builder -> save (real overrides router, isolated DB) -> reopen -> DOCX + PDF exactly as typed, blank lines kept; the approved inspection wording kept with its CRITICAL item and the 409 FINAL; the runner's counts, `no_output` never a pass, the mid-scan file race |
| `test_fire_ila_final_corrections.py` | the 2026-11-21 final corrections, synthetic: disagreeing printed policy totals (schedule 'As per Annexure' row vs an annexure total) a FACT_CONFLICT, never chosen / summed; a limit line never a schedule item; annexure rows never added to the referring row; a sub-location inside premises is no other place; an unreliable transcription's one-letter misreading superseded by a reliable reading (prose corrected, surveyor text never); an e-mail is correspondence, never a statement; '9:10:00 AM' never '10:00 AM'; equipment roles (original reported defective / conversion / replacement / installation / condition not established) only where a repair part is recorded; a non-date never printed in a date field (CRITICAL); purchase-order amounts a role of their own; photo duplicate / near-duplicate / damaged-file flags; MB recommissioning after the loss; insurer office (identifier labels, passive appointment, separator lines); server-derived surveyor notes |

| `test_incremental_reextract.py` | incremental ingestion + complete re-extraction + fresh regeneration + multi-visit, through the REAL upload endpoint -> ingestion (fake embeddings, temp Qdrant) -> background prefetch -> narrative -> GET -> generation -> DOCX + PDF (`tools/_incremental_fixture.py`): first-time full quality (every document extracted, both narratives, all sections), prefetch enabled vs disabled equivalent; only the new document ingested / embedded / extracted; duplicates (same name, other name, same batch) never ingested; a replaced document superseded (kept, old vectors dropped); a failed document never report evidence; the upload pays no narrative on a case with a report (common narrative kept + flagged); Re-Extract reuses every fact record and rewrites the stale common narrative; regeneration fresh; later inspection = current damage position, earlier figure its visit's history; incremental == batch; a manual edit made against earlier evidence prints as typed and holds FINAL; nothing changed -> zero calls; narrative / report history; a failed Re-Extract keeps the previous data; the plan read; document removal; incomplete pages re-read only on Re-Extract; visit detection, single-visit prompts byte-identical, the visit checks, the multi-item quantity rule; a run marked running before the endpoint answers; TEN documents + one later == all eleven at once (every narrative request, sections, DOCX / PDF, the fact ledger), a PDF read once (the OCR content cache after), none of the earlier ILA's prose in a regeneration request, and with `POLICY_ENGINE` unset no v2-only engine function reached |
| `test_bajaj_fire_fsr.py` | the Bajaj General Fire FSR (§6.8) on a synthetic case (`tools/_bajaj_fsr_fixture.py`, scripted router, every provider / OCR / socket edge blocked): the pure rules (bank readings by content and label -- never a cheque no. / MICR / IFSC / a payee's account --, address completion and PIN, the Sum Insured table + damage remarks, the issue date); the narrative contract (the FSR prompts; every Fire ILA prompt byte-identical to the frozen fingerprints `tools/fixtures/bajaj_fire_fsr/ila_prompt_golden.json`); the REAL path upload -> ingestion -> prefetch -> FSR narrative -> generation -> DOCX + PDF, first-time AND an initial batch + later documents + Re-Extract (every material fact equal), saved manual sections surviving the Re-Extract, negatives (Fire ILA untouched, no appointment mail, a cheque without an account, a Fire FSR without its template refused, the registered office never the place of loss, a photograph-derived water level never printed, a Nature & Extent omission named as `FSR_NATURE_EXTENT_INCOMPLETE`); the DOCX keeps the template's structure with none of its sample text, PDF == DOCX values, surveyor notes never printed; the release (E): the insurer check (another insurer a critical conflict read from the server's copy, an earlier name the same insurer, a related policy never a reading), the AKG stamp once on EVERY issue (draft and FINAL, DOCX and PDF; the release state unchanged by it), 409 `FSR_FINAL_INCOMPLETE`, the attributed confirmation opening the gate, the voucher printed by default (claim / policy number and date of loss; 'No' leaves it out) and unexecuted, the Adjustment of Loss headings kept; two claims side by side (each prints only its own case record and documents, the first re-generated after the second unchanged) |
| `test_bajaj_fsr_builder.py` | the REAL Builder (AppTest, scripted backend) for the Fire FSR template: the template an explicit choice (never preselected, setup not ready without it), the template's tabs and fixed rows (no rename / add / hide), tables as plain cells (never JSON), a remark edit changes that row only, Value at Risk / Adjustment of Loss rows added and typed and a heading renamed, the generated request (Fire / FSR / template, zero AI) carries every edit, no Engineering FSR wording seeded, the voucher 'Yes' by default, the Cause of Loss the template's sentence, the insurer warning, the Download tab's notice (the stamp on every issue, a draft stays a draft) and FINAL held back while the latest preview lists open entries |

`tools/test_bajaj_fsr_corrections.py` covers the surveyor review of the Fire FSR (§6.8) on documents
of the real SHAPES with fictional values: OCR-markup cheque leaves, bank mandate forms (labelled name
/ branch, '(as appearing in the cheque book)', one digit per cell), a sanction letter typed POLICY,
policy financier entries (broken over a line), the account's details across documents, the CC limit
and its conflict, the hypothecation clause, the generic occupancy, the standard wording and its
variables (peril, policy period, applicable excess, stock gate, Net Adjusted Loss), the voucher, saved
autosaves of an earlier composition, the water reading grounded with its context elsewhere in the
record, the Circumstances water opening; and the REAL path printing every corrected row in DOCX + PDF.

`tools/report_final_quality_offline.py [OUT_DIR]` is not a test -- it writes the STRESS
simulated-AI Fire ILA, Engineering ILA and FSR (DOCX + PDF) for the visual gate (default
`D:\REPORT_FINAL_QUALITY_OFFLINE_<timestamp>`), zero network.

`tools/bajaj_fire_fsr_offline.py [OUT_DIR]` is not a test -- it writes the synthetic Bajaj
General Fire FSR through the real path (as generated, and with an illustrative completed manual
part) as DOCX + PDF + its model for the visual check (default
`D:\BAJAJ_FIRE_FSR_OFFLINE_<timestamp>`), zero network.

`tools/test_bajaj_fsr_enclosures.py` covers content classification, documentary reliance and
source links, duplicate copies versus distinct dated JIRs, saved edits and incremental Re-Extract,
DOCX/PDF numbering, the Word page-boundary sweep and original-anchor regression proof, the stamp
beside the signatory lines on drafts AND FINAL issues (incl. a long draft), unsigned vouchers, and affirmative insurer identity including forged-payload safeguards.

`tools/report_quality_offline.py [OUT_DIR]` is not a test -- it writes the offline
SIMULATED-AI Fire ILA (English + Hindi statement), Engineering ILA and FSR DOCX / PDF
for visual review (default `D:\REPORT_QUALITY_OFFLINE_<timestamp>`), zero network.

`tools/policy_replay.py [GOLDEN ...] [--synthetic] [--trail] [--json]` is not a test
— it runs the P6 derivation over the committed policy goldens (synthetic / confirmed
NORMATIVE, drafts ADVISORY), scores `expected_derivation`, machine-checks every
`must_not_infer`, and compares with `baseline_v1.json`. It never writes a golden. A
normative mismatch listed in `tools/golden/policy/derivation_review.json` (an expectation
the golden's own policy / claim truth does not support, with its rule and how to resolve
it) is REVIEW — not PASS, not FAIL; a gate (`must_not_infer`, uncertainty path, links,
`must_extract`, banned primary) is never flaggable and a stale flag fails the suite. The
registry is empty: a golden is repaired with explicit evidence in its own truth, never by
restoring a catalogue / family assumption. It also REPLAYS every stored case offline
(`--stored [CASE]` for that part only): stored v1 extraction -> `adapter.convert_v1` ->
derive -> the report adapter, reported per case (conversion ok / failed, grounding and
quarantine counts, missing evidence, derivation result, projection) — regression data,
never normative; SKIP when `storage/` is absent.

`tools/llm_cost_report.py` is not a test either — it reads the REAL per-case
ledger (`storage/llm_ledger/*.jsonl`, written by real runs, no provider call of
its own) and prints, per pipeline STAGE and with `--calls` per CALL: model,
effort, UNCACHED input, CACHED input, output, of-which-reasoning, the cost the
ledger recorded, the same tokens RE-PRICED at today's configured rate, cache
hit/miss, operation, case and the reason (document + window). Cached input is
billed at 10% and reasoning is never added to output twice — it is a subset of
it. A row with `cost_status: unknown` (a provider attempt that timed out or failed
before reporting usage) is never priced: the report prints `KNOWN LEDGERED COST`
and `UNPRICED / UNKNOWN ATTEMPTS` apart. It is how a cost claim is supported after a real run:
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

**Passing tests do not close a phase.** (Policy Intelligence Engine, and any phased
plan.) A phase is complete only when its known defects are resolved or explicitly
classified as intentional later-phase work AND its exit criteria hold. No next phase
starts while an earlier phase has a known defect, contradiction, incomplete patch,
missing required test or stale status. Phase state lives in
`POLICY_ENGINE_CHANGELOG.md` (CURRENT PROJECT STATE).

**Policy Intelligence Engine isolation and cost contract (permanent,
`POLICY_ENGINE_PLAN.md` §15.1).** `POLICY_ENGINE=v1` keeps production behaviour and
adds ZERO provider calls; the engine is wired ONLY behind `POLICY_ENGINE=v2`, through the
approved integration points (`tools/policy_isolation.py`: `repo_fill`, `report_prefetch`,
`derived_version`, `api/report`, each with its approved names); engine work never alters chat / RAG,
OCR, embeddings, claim-document extraction, narrative, rendering, uploads, photos,
frontend or unrelated routes; at integration the v2 policy processing REPLACES the v1
policy calls (never both in parallel without approval); deterministic phases (layout,
numbers, grounding, reconciliation, derivation) make no provider call; before v2
becomes default, v1 vs v2 is benchmarked per stage (calls, input / cached / output /
embedding tokens, USD, latency).

Two legacy driver scripts are rotted against today's APIs and are NOT part of the
maintained suite: `test_affected_items_delete.py`, `test_si_workflow_end_to_end.py`.

`tools/rebuild_case.py <CASE> [--apply] [--clean | --extraction | --occurrence] [--overrides]`
is how ONE case's derived state is taken out of service (dry run by default;
everything is moved aside as `*.pre_rebuild`, never deleted). It drops EVERY
prefetch slot (`report_prefetch` and each `report_prefetches[<department>]` —
readers use the per-department slot); `--clean` also moves aside the doc_repo,
the whole field-cache record, `uploads/<case>/reports/` and the OCR-cache
entries of this case's files that no other case's file shares. It never touches
source documents, other cases, user overrides, field memory, the vector index,
the embedding/table caches or the LLM ledger. After `--clean`, re-upload the
same files in Chat (fresh OCR + index), then Re-Extract. `--overrides` (opt-in
only) moves aside the Report Builder's saved VALUES (`field_overrides`,
`header_overrides` in chat.db) after backing the whole record up as
`storage/user_overrides.<case>.pre_rebuild.json`; photos, custom fields /
sections, hidden sections and clause selections stay. The Builder autosaves
every value it SHOWS, so after a rebuild that copy outranks every fix.

The chat suites write rows for SYNTHETIC sessions (`no_such_case_xyz`,
`zqx_no_such_case_0000`) into `storage/chat.db`; no real case is touched.

## 4. Architecture

```
POST /api/upload                     api/upload.py
  BackgroundTask _run_ingestion
    IngestionPipeline.ingest_files   rag/ingestion.py
      _extract_text_from_file        scan detection -> OCR (Sarvam) or PyMuPDF
      _chunk_documents               RULE-BASED ONLY, verbatim, zero AI
      _embed_and_store               OpenAI text-embedding-3-large -> Qdrant
    daemon thread background_report_work
      REPORT_PREFETCH_LAZY=true -> build_repo only (the case record's profile)
      otherwise                 -> rag/report_prefetch.precompute_report_assets(mode="auto")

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
| `backend/rag/repo_fill.py` | exact fields, no AI; policy structure -> report fields; validators; the COMMON cross-document reconciliation (`reconcile_facts`) |
| `backend/rag/fact_audit.py` | the material-fact completeness audit (§5.11); internal telemetry, never printed |
| `backend/policy_engine/` | Policy Intelligence Engine (`POLICY_ENGINE_PLAN.md`), behind `POLICY_ENGINE` (v1 default; wired behind v2 since P7): `ontology.py` over `backend/data/policy_ontology.json` (control closed / domain open), `model.py` the policy-facts / claim-facts / derivation data model, `layout.py` + `roles.py` the S0 page / table / cell / heading / unit / role structure (signals in `backend/data/policy_layout_signals.json`), `numbers.py` + `grounding.py` the P3 parse of every printed figure / date / period / formula / reference into grounded facts (never a meaning: no SI, excess or cover decision), `reconcile.py` + `state.py` the P4 policy graph (relations, references, checks, conflicts, lineage) and policy state at a loss date (never a claim selection), `claim.py` the P5 claim model over claim evidence only (signals in `backend/data/perils.json` + `claim_signals.json`; claim facts never policy facts, no coverage decision), `derive.py` the P6 derivation PolicyModel x ClaimModel -> Derivation, one per claim event aggregated conservatively (sections, operative insured value, limits, add-ons, exclusions, warranties, excess, confidence, trigger graph; advisory reference data in `backend/data/policy_taxonomy.json`, candidates only — never a contractual conclusion), `adapter.py` the P7 v1 -> model converter (the legacy fallback) + report projection (reference data `backend/data/policy_v1_conversion.json`), `extract.py` the P8 native policy read (S1 / S2: role routing, unit windows, strict JSON, per-unit completion and bounded recovery, deterministic grounding, the native PolicyModel, the one-way legacy projection, the case merge `build_conversion`), `mapping.py` the P9 claim-to-policy mapping (S8: claim-evidence grounding, one classify request per claim event through an INJECTED call, strict validation, the grounding gate, cache) |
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
| `frontend/views/report/` | `schema` (field map) · `context` · `header` · `fields` · `policy` · `derivation` (P10, view only) · `photos` · `payload` · `downloads` · `preview` |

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

**Fire ILA: API DISPLAY PRECEDENCE** (`report.fire_api_display`, at the Builder hand-over, at
generation after every edit / cache fill / selection, and inside `compose_fire_ila`): a present
case-record value of a designated key (`FIRE_API_DISPLAY_KEYS`: claim no., policy no. / period /
type, dates of loss / intimation / survey, place of loss, cause, intimated estimate) IS the
displayed value. A value a document writer, the field cache, a Builder edit or a header echo put in
its place stays in provenance (`displaced_value`; the API value is recovered through `replaced_value`
/ `original_value`), a typed one is named (`API_DISPLAY_KEPT`, surveyor-only), and a documentary
disagreement is a conflict for the release gate (period / type / claim number / place of loss).
Only an explicit attributed record in `_api_display_overrides` (`value`, `api_value` it overrides,
`basis`, `by`, `at`; the Builder's 'Case record values' panel) prints another value. Display is
not contractual evidence: the policy analysis keeps the contract's own period / product and the
documents' place of loss, and states both readings. Other report families are unchanged.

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
corpus — AND the uploaded source documents. To rebuild a case's DERIVED state
only, use `tools/rebuild_case.py` (§3).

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
`fields["_coverage_notes"]`, `fields["_fact_conflicts"]` and
`ENDORSEMENT_SUPERSEDES` report BOTH values. An endorsement supersedes the
schedule but never destroys it. Validators flag, never repair: co-insurance
shares of 75% + 20% stay 75/20 with a note.

Surveyor-only notes (`_coverage_notes`, `_policy_discrepancies`,
`_fact_conflicts`, `_clause_candidates`, `si_ai_rows`, `PAGES_NOT_READ`,
`DOMAIN_CHECK`, `EXTRACTION_INCOMPLETE`, `OBSERVATION_INCOMPLETE`,
`MATERIAL_FACT_UNACCOUNTED`) render in the Report Builder's reconciliation panel
and are **NEVER printed in the client's report**. `_amount_discrepancies` is fed
to the Engineering narrative as a LOSS AMOUNT line, so nothing that is not an
amount belongs in it (the Fire place-of-loss note, `FIRE_LOSS_LOCATION`, is a
`_coverage_notes` entry). Notes are joined through `repo_fill.dedupe_notes`
(same source + same figure = one entry). A writer that owns tagged notes
replaces its own on every run; `_strip_md` must never eat the underscores of a
tag (`report_text.MD_UNDERSCORE_RE`: emphasis opens and closes outside a word)
or the writer stops recognising its notes and they accumulate.

**Cross-document reconciliation is COMMON** (`repo_fill.reconcile_facts`, every
profile, into `_fact_conflicts`): an item rating stated differently
(`SPEC_CONFLICT`), a date of loss / policy number stated differently by two
sources incl. the API (`FACT_CONFLICT`; a renewal-suffixed policy number is the
same policy). **OCR is never authoritative against verified evidence**: when ONE
document states the same item's rating twice and only one reading sits on a page
read from the document's own DIGITAL text (`repo["_page_kinds"]`, from the OCR
engine's own scan decision — a raster page is never digital, whatever text layer
it carries), that is the document's value; the OCR reading is
`OCR_VARIANT_SUPERSEDED` and is replaced in the item values taken from that same
document (`apply_verified_readings`). OCR never outranks OCR: two OCR readings
stay disputed. A human reading (the surveyor typing the item in the Fire
Builder) settles the rating for the documents that carry that value
(`verified_conflicts`); documents stating another value are still reported.

**The same identifier, event date or amount read differently**
(`backend/rag/evidence_reconcile.py`, in `reconcile_facts` and the narrative guard):
a container number (ISO 6346) or vehicle registration is grouped by similarity; two
different objects stay two. **Only a STRUCTURALLY malformed reading is ever settled**
(not even the identifier's shape -- 5 letters + 6 digits for a container): when every
other reading is malformed and exactly one is fully valid it is
`IDENTIFIER_VARIANT_SUPERSEDED` and replaced in item values and prose. Any other
disagreement -- a well-formed reading whose check digit fails, a digital page against
OCR pages, two documents against one -- is `IDENTIFIER_CONFLICT`: no reading prints
(prose loses the identifier, never gains a rival). Event dates (arrival, destuffing ...)
are read from labels and clauses (`clause_events`, the ONE date-to-event association the
reconciliation and the guard share), never from a planned / scheduled date or a
document's own date ('dated ...'); dates that differ are always DISPUTED, the guard
removes the disputed date phrase ('destuffed on X' -> 'destuffed') and one deterministic
observation lists every date with its kind of document. **Neither digital text, a count
of documents nor a passing check digit decides a reading**: a digital document may be
outdated or secondary, copies are one source, a misreading can pass a check digit. The
provenance (digital / OCR-only / independent count) is recorded on each reading for the
surveyor and decides nothing; a stored record from the older rule that 'corroborated'
by them is read as the conflict it is. Which document ROLE is authoritative for a fact
is a business rule not decided in code. A documentary amount read only from a scanned page
that no other source states (the case record, a digital page, another document) is
`AMOUNT_UNVERIFIED`: it prints "Requires confirmation", the reading stays in
provenance; a surveyor's value is theirs. A case reference a document prints never
outranks the case record's (`FACT_CONFLICT: case reference`).

**One tagged line per note.** Notes are joined and split on ';': a ';' inside one
leaves an untagged fragment its writer no longer recognises, and it accumulates.

**A raster transcription's own names need corroboration** (`evidence_reconcile.document_reliability`):
an image / all-OCR document is UNRELIABLE when most of its name / place readings are repeated by no other
document and not by the case record, when the extraction marks it `transcription_quality: garbled`, or when
it misreads the case record's own insured name (`_anchor_misreading`: 'Qzorb Power Supply' for the
record's name). Its survey location never prints (`FIRE_OCR_UNCORROBORATED`, named to the surveyor), its
attendee names only as far as another source corroborates them, and its passages support no proper name in
the Fire narrative. Corroboration comes from OTHER documents and the case record (`repo_fill.case_record`)
only: a field derived from the same document never corroborates it. A survey site is compared with the place
of loss AND the claim documents' own reading of it (a coarse case-record place never makes the documented
incident site 'not the place of loss').

**Material conflicts and the release gate** (`evidence_reconcile.material_conflicts` /
`confirmation_status`): each `_fact_conflicts` note is one conflict, its id a hash of the
note (changed readings = a new conflict; an old confirmation never carries over). IDENTIFIER /
FACT / SPEC / CLAIM_NO / INSURED_IDENTITY / INSURER_ADDRESS / POLICY_TYPE conflicts are
CRITICAL unless the note states the rule that settles it ('is used', superseded). A DRAFT is
issued with them open (`report['release']` records the state, never printed); a FINAL issue
(`ReportRequest.finalize`) is refused with 409 `CONFLICT_CONFIRMATION_REQUIRED` until each
critical one carries the surveyor's attributed record (`_conflict_confirmations`: value,
basis -- physical verification / original document sighted / written confirmation /
acknowledged unresolved -- who, when, made against the current readings). The gate reads the
reconciliation's own copy of the notes, never one a client posts back. Typing a value into a
field is an edit, never a confirmation; a confirmation never rewrites a reading and never
becomes a document's value. The Fire ILA's narrative findings join the SAME gate and the SAME
record (the release review, §6.7): severity-ruled, version-bound, 409
`NARRATIVE_REVIEW_REQUIRED` for a FINAL issue while a critical / major one is open.

### 5.5 Evidence fails open, AUTOMATIC INCLUSION fails closed

Two different questions, and they used to share one answer.

**Evidence** keeps everything. No row is ever deleted because of a relevance
verdict: it stays in the policy structure, in `si_ai_rows` with its flag, and
in the `_clause_candidates` / Sum Insured dropdowns, one click from the report.

**Automatic inclusion** in the client's report requires an EXPLICIT true
verdict, on every PROVISION list — excess, add-on covers, clauses, warranties,
conditions, exclusions (Sum Insured is not a provision list; see §5.7):

```
verdict TRUE         -> printed automatically       (APPLICABLE)
verdict FALSE        -> not printed (candidate)     (NOT_APPLICABLE)
verdict "uncertain"  -> not printed (candidate)     (UNCERTAIN)
NO VERDICT           -> not printed (candidate)     (UNCERTAIN)
```

The relevance stage answers THREE ways — true / false / `"uncertain"` — and
never "true when unsure" (that default was fail-open at the source). Parse it
explicitly: `bool("false")` is True. `repo_fill.policy_decision` is the ONE
provision decision (Engineering lists and excess, Fire excess), returning
`(decision, reason)`; `_relevant` / `_judged` remain the underlying
predicates. Every decision is recorded, with document, pages, section and
reason, in `fields["_policy_selection"]` (surveyor-only, never printed).
The loss brief the stage reads (`doc_repo.build_loss_context`) carries LOSS
evidence only — no extracted policy sum insured or excess — and labels the
cause as reported; a row that applies only if an unconfirmed cause is true is
"uncertain".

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

**The judgement sees the SECTION's own terms.** A row label alone cannot say
whether a section responds (in transit / in safe / per-transit limit / a
condition written for it), and a classifier never shown them can only answer
"uncertain". The Fire policy read therefore also returns `section_terms`
(`_FIRE_POLICY_QUESTION` rule 15: per SI section, its cover wording, limits and
the conditions / warranties / clauses / exclusions written FOR that section —
never general policy boilerplate, so Fire is still not a policy dump) and a
section's own monetary sub-limits as `sub_limit` SI rows. `rejudge_policy_relevance`
sends, per batch, the terms of the sections that batch's rows belong to, as
EVIDENCE (not rows, no answer, no amounts), and stamps each judged row's
`section_evidence` (term id, kind, document, pages) — which reaches
`_policy_selection` as `evidence`. A policy with no `section_terms`
(Engineering, whose clauses/warranties are rows judged themselves) sends the
prompt byte-for-byte unchanged. A stored Fire policy read from before this rule
has no `section_terms` until it is re-read (`tools/rebuild_case.py --extraction`).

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

**The insured's interest gates the sections** (`repo_fill.apply_interest_gate`, from
`evidence_reconcile.property_interest`): when a claim document records the AFFECTED
property as another party's (its owner, a customer's / consignee's goods, 'belonging
to' a third party -- the object a word of the affected property itself, never 'the
owner of the building' for damaged stock), a true verdict no longer applies an
own-property section, and a liability / custody section is not applied either: both
are UNCERTAIN with that reason, nothing auto-prints, `INSURED_INTEREST_UNRESOLVED`
tells the surveyor, and the loss brief / relevance prompt carry the finding. No
interest evidence, no gate.

**The cap** (`POLICY_REPORT_ITEM_CAP`, default 6) applies AFTER relevance and
ranking, to conditions, warranties, exclusions, clauses, excess provisions and
add-on cover names. It is a CEILING, never a target: two eligible provisions
print two, none print none, and an unused slot is never filled. Sum Insured is
NOT capped. What the cap held back is a candidate with that reason, and
`POLICY_ITEMS_CAPPED` says how many.

**Excess clause identity is figures AND scope** (`repo_fill._same_clause`): the schedule's '5% of each
claim, minimum 10,000' is not the wording's '5% ... of Act of God perils, minimum 10,000'; a located
provision inherits a decision, and the inventory drops a duplicate, only for the same clause. When a
provision was selected while the policy also prints an UNDECIDED provision naming no scope
(`undecided_general_excess` -- on its face it applies to every claim), the Fire EXCESS row prints both and
`FIRE_EXCESS_WHICH` -- never the selected (or the lower) one alone.

**The documentary excess inventory is separate from the applicable excess.**
`policy_engine/excess.py` locates every excess / deductible clause a CONTRACT
document prints in its own page text, deterministically (no provider call;
`doc_repo` stamps it on each policy document as `excess_candidates` on every build,
cached documents included, so it never re-bills a read; the P9 cache key excludes
it). Its scope is conservative -- a labelled clause with its value, an item of a
block an excess heading opens, a row / cell of an excess table, a schedule entry of
a flattened text layer -- and a limit, a sum insured, an identifier, page furniture,
'in excess of' or a flattened column header is never a candidate. Each candidate
keeps source file, page, section, interest, peril, percentage, minimum, maximum,
fixed amount, the clause and an applicability state (REQUIRES_CONFIRMATION until a
decision says otherwise). `repo_fill.project_excess` prints EVERY recorded provision
(located + every reader row, decided or not, one line per distinct provision) as
"Excess provisions recorded in the policy" (the Fire ILA holds that inventory in the
Builder and the audit instead of printing it, §6.7); the applicable excess stays where it
always was (policy_excess / deductible_excess / fire_excess_rows), and with no
decision `applicable_excess` reads "Requires confirmation" -- no clause is ever
picked to fill a blank, and once the repo decided, no legacy excess writer runs.

### 5.6 Claim amount semantics

`estimatedLoss` and `claim_bill_amount` are DIFFERENT fields and neither
overwrites the other. Insured's Claim / estimated-loss fields use the
authoritative `estimatedLoss`; the Claim Bill stays separate. Formatting never
changes which field a figure came from.

Every amount ROLE keeps its own field and its own labelled row: preliminary /
initial estimate (`initial_estimate`), intimated loss (`md_intimated_loss`),
formal claim (`claim_bill_amount`), a repairer's estimate / quotation
(`repair_estimate`), the surveyor's own assessment (FSR assessment fields) and
the reserve (`preliminary_reserve`, surveyor-entered). Two figures being rupee
values is never a reason for one to populate another.

### 5.7 Sum Insured classification

`repo_fill.is_si_amount` is the one qualifier, used at build time AND at render
time (so a saved report is filtered identically): a Sum Insured needs a monetary
figure of **at least 4 digits** and must not be a percentage, `covered upto`,
`in excess of`, a claim-amount formula, an excess/deductible, `Nil`, `N/A`,
`Not Covered`, a day/hour/week/month limit, `whichever`, `subject to`, a
minimum/maximum, or `AOA`/`AOY`.

**Sum Insured is selected LOSS FIRST, then SECTION, then ROW** —
`repo_fill.si_decision` (with `si_context`, computed once per policy), ONE
implementation for Fire AND Engineering:

```
surveyor-selected                                   -> APPLICABLE
its section is not engaged by this loss             -> NOT_APPLICABLE
explicit true                                       -> APPLICABLE
explicit false                                      -> NOT_APPLICABLE
undecided (uncertain / never judged), and another
  row of its section was tied to this loss          -> UNCERTAIN
undecided, section engaged, no row of it tied       -> APPLICABLE (section evidence)
undecided, no section established                   -> UNCERTAIN
```

A section is ENGAGED when a coverage row of it (sum insured / excess /
add-on) carries an explicit true verdict; a single-section or sectionless
policy is one section. Only APPLICABLE prints; everything else stays in the
data with its reason and `applicability`, and is a Sum Insured candidate. The
old rule (a monetary row in an applicable section prints whatever its
verdict) printed every row of a package section — it is gone. A figure-less
row still needs an explicit true verdict, the type checks below still decide
what is a Sum Insured at all. Sum Insured is never capped, and its Section →
subsection → main SI → sub-limit hierarchy is preserved. A heading prints only
while a surviving row sits UNDER it (before the next heading at the same or a
shallower depth: `repo_fill.si_heading_has_children`, build time AND render
time) — "any later row" printed an unengaged section's heading.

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
- A section LIMIT (any one accident / any one year, AOA / AOY, limit of liability /
  indemnity) is typed as a limit (`repo_fill.type_si_rows`, `value_type`) and a
  declared value printed beside it is its own row -- neither is a Sum Insured. TOTAL
  SUM INSURED is never a limit or a sum of limits ("Requires confirmation" when the
  policy prints no total); a premium 'Total' is never the Total Sum Insured
  (`report_prefetch.total_si_from_text` needs a Sum Insured label).

### 5.8 Affected items

One canonical structured representation (category, name, specification, model,
quantity, unit, source). Built from `item_quantities` verbatim when the documents
carry an item list — no model call for that cell at all. Fields are optional;
missing quantity is NEVER fabricated. Document grouping is preserved. Detailed
items are never collapsed into a generic category sentence when structured
evidence exists. The narrative half and the specification half are split
(`_split_desc_narrative`) so the same paragraph is never printed twice — but
only for model-written text: a value `build_affected_items_spec` wrote carries
`repo_fill.AFFECTED_ITEMS_STRUCTURED_KEY` and `report._affected_items_split`
keeps it whole as specification, however long its context (cheque, serial,
location, amount). The long-bullet heuristic once demoted such a line to
narrative and the cell printed "To Be Filled By User".

The path is COMMON to every department (`pick_loss_item_list` ->
`build_affected_items_spec` -> `report._compose_affected_items`); Fire and
Engineering only word the cell differently. A document read AS the policy
schedule (`_schedule_docs`) is never the source of what was damaged -- it
answers "was it insured?" (`_fire_covered_items`); a claim form the
classifier called POLICY but that failed the schedule gate is claim evidence.
A rating the documents dispute (§5.4) is stripped from the affected-item
values in EVERY department (`repo_fill.strip_contested`, at the data write,
marked `contested_rating_removed` in provenance); a manual / API value is
never altered.

**One item, every recorded condition** (`repo_fill._with_recorded_conditions`): the chosen
list's row carries each DISTINCT damage condition another document records for the SAME item
(same name). Lists are still never merged -- no row, quantity or specification comes from
another document -- and a condition another one already contains is not repeated.

**Damage linkage reads the row's own state** (`source_roles.property_evidence`): a row's condition /
damage cell in any common damage-state word, stem-matched (`_STATE_DAMAGE`: bend, leaked, tilted, burn ...),
or a damage participle in its name ('Oil Leaked'); an inventory 'Pipe Bend' / 'Burner' / 'Smoke Detector'
never. A filled but unreadable condition cell in a list whose condition column records damage and nothing
safe (`_damage_column`) is kept (`CONDITION_UNREADABLE`), never silently dropped. The equipment a list's
damaged parts are listed under is their `GROUP_PARENT` (its group heading -- never a duplicate row, never
'not affected'). A condition that states no condition, or a word the extraction flags as a misreading
(`reading_uncertain`), prints marked `[unclear]` (`affected_items.mark_unclear`); one item spelled two ways
in one list is a Builder review issue; a cell starts with a capital.

**An OCR-garbled specification never prints** (`affected_items.spec_is_ocr_noise`, in `rows_from_text`): a price
OCR misread inside a money context ('@ S RS', 'Q 10 RS', 'O SRS', '025 RS') is never guessed at -- the cell is '—',
the read stays internal (`specification_unverified`, `requires_confirmation`), the item name is kept; a surveyor's
typed cell prints as typed.

**Affected items print as ONE full-width TABLE** (`backend/rag/affected_items.py`, every
department): row model {item, specification, quantity, condition, location, category} +
internal provenance; S. No. + Affected Item always, Specification / Particulars and
Quantity / Extent only when some row has one, a fifth column only for a SOURCED condition
(or a location-driven table), never more than five, a missing cell '—', nothing invented.
The renderers end the two-column table there and draw the items table across the content
width (DOCX: a top-level table with a hairline paragraph on each side -- Word merges
touching tables and a merged header never repeats). The Builder edits `affected_items_rows`
as a table of plain cells (Fire: a seeded derived key); the canonical item text stays the
untouched value's source and the sentence form. An observation sentence that is an item
inventory belongs to the table (`drop_inventory`); a sentence never re-lists more than six
names.

A row's own recorded damage / loss wording reaches the table's Observed Condition
column (`repo_fill._item_rows` keeps `condition`). A recorded row that is NOT
affected property (intact, safe stock, cargo / tally without damage linkage, a
shortage without claim linkage, reference-only inventory) is never a table row: a
Marine cargo report states it in its own shipment fields, any other report names it
to the surveyor (`PROPERTY_NOT_AFFECTED` in `_coverage_notes`). Negative evidence is
read from the row's condition / name, never its context: 'kept in the safe' is
where a stolen item was, not a sign it was unaffected.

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

### 5.10 Party names — insured and insurer

`report_text.split_party` / `canonical_party` / `merge_party`, one
implementation: a legal entity's name ENDS at its last legal-form suffix (Ltd.,
Limited, Pvt. Ltd., Private Limited, LLP, Limited Liability Partnership, Inc.,
Corporation, & Co. …); what follows ("-Unit-II", "Plot 7", a sector, road, PIN)
moves to the head of the address — never dropped, never name. A name with no
legal form is never cut. The website API's legal NAME always wins; its address
wins when it gives one, else the documents supply the address only. The loss
address is NEVER the insured's address (it is wherever the loss happened or was
surveyed). Enforced at the API mapping (`case_api`), in the repo filler (a
protected value's name is never replaced by a "richer" document block — that
printed a claim form's "X LTD-Unit-II"), at the end of the prefetch
(`report_prefetch._canonical_parties`, which also writes `insured_name`,
`insured_address`, `insurer_name`, `insurer_address`), and as a render backstop
for saved reports. The printed Insured keeps `M/s.`; the split `*_name` keys
carry the bare legal name. Document furniture is NEVER an address
(`report_text._PARTY_NOISE_RE`): a text layer that reads one page per line runs
the next page's running header and policy wording into the insurer's name line
("… Company Limited Page 2 of 4 AGREED BANK CLAUSE Terrorism …"); an address line
is cut at a page marker or a policy heading (clause, endorsement, exclusion,
warranty, terrorism, coverage, deductible, premium, sum insured) and dropped when
nothing precedes it. The legacy regex insurer extractor stops there too
(`report_prefetch._strict_addr_clean`), so the policy read's issuing-office
address can fill the API name's missing address.

A PERSON's name is compared on `report_text.person_name_core`: honorifics
(Mr, Mrs, Ms, Shri, Sri, Smt, Kumari, Dr, …) dropped from the front, and
everything from a relationship (S/O, D/O, W/O, C/O, "son of" …), a comma, a
parenthesis, a line break or an age on is context, never name.
`extend_person_name` completes a shortened authoritative name only when at
least two documents agree on the same whole-word completion and none offers
another; the longest string is never preferred for being longest. An explicit
Builder edit is applied after it and always wins. Only the insured has a
multi-document completion site today.

**Candidates by relationship** (`backend/rag/party_resolver.py`, end of every prefetch):
each party candidate carries its source, the printed label's ADDRESS TYPE (issuing /
servicing, registered, risk, correspondence) and its RELATIONSHIP to this report's policy.
The insurer's address is the case record's, else the one policy-handling office tied to the
primary policy, else one plausible address (a registered office only when alone); two that
differ are `INSURER_ADDRESS_CONFLICT`, never guessed; a held address of the same place is
never shortened. **Fire ILA: the addressee is the office handling the claim** -- first the
insurer's own APPOINTMENT correspondence (`appointment_candidates`: in the mail that appoints
the surveyor, from its From line to the next, the signature block naming the insurer and its
address lines up to the PIN; type `appointment`), then the policy-handling office, never a
generic registered / head office while either exists; the surveyor's own office, a broker's
(a block whose From line or label context names a surveyor / loss assessor / broker), the
insured's address and the loss location are never insurer candidates. The pick and its source
are recorded (`prov['insurer_address']['basis']`); none established or two appointing offices
that differ -> the red slot under the insurer's name on page 1 AND in Policy Particulars (one
composition, `page1['insurer_lines']`), a release item until the surveyor confirms the office
(the Builder's Insurer header field). A schedule naming a materially different insured is
`INSURED_IDENTITY_CONFLICT`. A risk location is never the insured's address. A related
policy never reaches the header. **The claim number** (Fire ILA: the case record's whenever it
has one -- `report_claim_no(api_first=True)`, `CLAIM_API_DISPLAYED` naming a document's other
number as a `CLAIM_NO_CONFLICT`) is the one the correspondence pairs
with the primary policy, else the case record's tied to it, else a one-policy case's sole
unpaired claim; anything else is `CLAIM_NO_CONFLICT` (the Builder lists the candidates, the
pick goes into the one claim widget) -- `policy_particulars.claim_resolution`, applied by
`report.report_claim_no` in every department and both renderers.

### 5.11 Material-fact completeness

`fact_audit.audit_facts` runs at the end of every prefetch that built a repo,
department-aware (the report's own schema decides what it can print): every
fact a document supplied is exactly one of **mapped** (it reached its field --
compared by KIND: a date in any format, a period by both dates, a company with or
without its legal form / 'M/s.', a person without honorific or designation, a place
two documents write differently, any dash style -- or an outranking source states the
same fact; one that states it DIFFERENTLY is named), **unresolved** (in a reported
conflict), **not applicable** (no field in THIS department's report, policy content
judged not to apply, rows that are not affected property), **awaiting_owner_stage**
(narrative evidence whose document is in the narrative bundle, while THIS report's
narrative that owns it is not written yet -- never a free pass; no destination at all
stays unaccounted) or **unaccounted** — named to the surveyor as
`MATERIAL_FACT_UNACCOUNTED` in `_coverage_notes`. The audit (documents, pages,
counts, policy rows selected vs excluded with the reason) is stored beside the
prefetch as `payload["audit"]`, never in the fields and never printed.

Client wording never carries a section LABEL phrase in body prose ("listed in the
table above", not "listed under Sum Insured"): the artifact re-read
(`render_fact_audit.rendered_fields`) takes a wrapped line that starts with a label as
that section and swallows what follows.

**Ledger bookkeeping** (`fact_audit`): an extractor placeholder ('Not stated in this
document') is no fact; retention ignores presentation only ('/-', a zero fraction,
punctuation, quotes -- never a letter or a digit); a key/value record is one TYPED fact per
entry (`event_record` / `identifier` / `shipment_detail`; the record's own furniture -- print
date, user name -- is none), so one printed entry never credits its siblings; a tally /
movement record's line items are property rows, never the insured's claim (Marine: the cargo
condition); a Fire destination is only a place the Fire ILA prints (`_printable`). Every
UNACCOUNTED fact carries a `review_class` -- REPORT_OMISSION, POLICY_RELEVANCE_UNRESOLVED,
PROFILE_UNSUPPORTED, PARAPHRASE_REVIEW, SOURCE_INCOMPLETE -- a reason, never a credit. What a
report FORMAT has no field for is one `REPORT_FORMAT_LIMITATION` note per document
(`format_limitation_notes`), apart from MATERIAL_FACT_UNACCOUNTED: a format limitation, not
missing evidence, and nothing is invented to hold it.

**The canonical fact ledger and the lifecycle gates** (`fact_audit.canonical_ledger`
/ `evaluate_ledger` / `record_gate`): one record per recorded fact (one per list
row, per excess provision, per item row), each with ONE owner, the stage that owner
completes at (`report_contract.OWNER_STAGE`) and its report destination(s) in THIS
department's report. Gates are recorded at POST_INGEST, POST_EXTRACTION,
POST_POLICY, PRE_NARRATIVE, POST_NARRATIVE (the REPORT's narrative stage: a
generation that wrote a report-type section, persisted with the narrative asset),
PRE_RENDER and POST_RENDER (`render_fact_audit`, the artifact re-read; beside each
file as `<file>.facts.json`); a gate keeps a summary, never the ledger again, and
`record_gate` never raises. A fact is accounted only by a disposition the report
SHOWS: STRUCTURED_FIELD / OWNER_NARRATIVE (its value under its own labelled
destination; at POST_RENDER read from the artifact), CONFLICT_SURFACED (a
reconciliation note naming the value and its source in the Builder's panel),
SAFETY_WITHHELD (deliberately not printed -- a row that is not affected property, a
policy row not judged to apply -- and named where the surveyor decides),
PRESENTATION_EXCLUDED (a value the approved Fire ILA presentation deliberately does not
print -- the documentary estimates and the formal claim beside LOSS CLAIMED, the recorded
excess inventory, the documents the case records as collected / requested -- credited
only while its OWN canonical field holds it and no printed destination of this report
holds the same value; never credited as printed), or an explicit fact-specific
disposition with visible wording. A genuine statement is never withheld: it prints (a
labelled draft until approved), so its facts are accounted where the artefact prints
them under the statement's own section. **A policy fact is never
excluded by inference**: a schedule item sharing no word with the affected property, or
a section's terms after one of its monetary rows was found not to apply, stays
UNACCOUNTED (named to the surveyor) until printed, surfaced or explicitly disposed --
lexical mismatch and one row's verdict are not a materiality decision. A person is
retained only by every word of the recorded name, or at least two of them -- a shared
surname alone never.
Selection decisions are stored lower-case (`applicable`): an APPLICABLE row that did
not print is a failure, never a withheld candidate. A prompt, a similar value elsewhere, raw
JSON or a cover line is never retention; a fact whose owner stage has not run
AWAITS it. Conflicts, confirmations and property that is not affected are
surveyor surfaces, never rows of the client's report.

### 5.12 POLICY_ENGINE=v2 — one policy projection

Under `POLICY_ENGINE=v2` (read at call time; unset / `v1` / anything else is v1, which is
unchanged) `repo_fill._apply_policy_structure` delegates to `adapter.apply_v2`: the case's policy
model -> build the claim model -> the P9 mapping -> derive -> project. The P8 policy read is a
provider read only when a native extraction is built or rebuilt (`doc_repo`); the P9 mapping is ONE
injected classify-stage judgement, made only when no valid persisted mapping matches the inputs (a
cached one makes that stage zero-call); derivation (P6) and the projection (P7) are deterministic and
make no provider call themselves. The v1 relevance re-judge does not run. v1 is unchanged.

- **The policy model is the NATIVE read (P8)** wherever a case carries it: `doc_repo` reads a
  policy-class document S0 routes as a contract ONCE with `extract.read_document` — it REPLACES
  the flat menu, the structured policy pass and the Fire policy read of that document (a
  policy-typed document S0 does not read keeps only its claim-side menu call). The stored
  `policy_read` IS the model (`extract.build_conversion`); the flat facts / `policy_structure`
  beside it are a ONE-WAY back-compat projection (`extract.legacy_fields`) and are never
  converted back. A case with no v2 record goes through the P7 converter (`convert_v1`, the
  migration fallback); a partly re-read case converts only its v1-era documents, merged. A
  v1-era record is reused under v2 (re-reading it is the billed `rebuild_case --extraction`
  decision); a native record is re-extracted under v1.
- **The reader never sees a claim** (no loss fact, no digest, no file name — the document's own
  rendered units and its S0 role only) and **the model never supplies a number**: the code reads
  the figure from the cited cell / quote, slices wording between anchors, and quarantines what it
  cannot find. A record from a unit the reply did not complete never enters; recovery is bounded
  and holes are named. **Incomplete input fails closed**: a policy model with
  `incomplete_units` (a P8 unit, or a v1 `_incomplete_windows` via P7) auto-prints nothing
  (`POLICY_READ_INCOMPLETE`), every row a candidate.

- **A printed section title is NOT a section's identity** (A62). Identity is the title plus every
  structural signal both records state: the grounded P2 heading path above the title
  (`Section.path`, `[]` = unknown, legacy / P7 sections), the interest, the subject matters
  (`extract.same_section`); never an amount or a claim fact. The reader's `path` only selects among
  printed positions of the title; one it does not match is `SECTION_PATH_UNGROUNDED`, never stored.
  Across documents (`_cross_doc_section`) the same printed path decides, else the title must name
  one compatible section in each document; otherwise both are kept (`SECTION_IDENTITY_AMBIGUOUS`).
  Identity never performs endorsement supersession (P4 owns effects).
- **The projection is the ONE writer of every key in `adapter.OWNED_KEYS`** (SI rows, excess,
  `deductible_excess`, the five lists, co-insurance, the Fire keys, the applicable limits,
  `_policy_selection`, `_policy_derivation`, AND the legacy flat SI keys, which it clears — the
  SI table prints them whenever `si_ai_rows` is empty). **A v2 blank is a decision** (excess
  requires confirmation, no operative value), never a hole: under v2 the prefetch never runs
  `_ai_policy_excess`, `_smart_excess_selection`, `_derive_deductible_excess` after the
  projection, the deductible-from-excess mapping, `_ai_extract_sum_insured`, the co-insurance /
  list regex fallback or the "As per Policy" fill; `adapter.reassert` re-asserts the projection
  after the API re-assertion (a restored key is a missed writer: logged, and a test failure);
  the report-time field cache never fills an owned key of a v2 field set. A protected source
  (API / manual) is never touched. A v2 failure fails CLOSED (`POLICY_ENGINE_V2_FAILED`,
  nothing auto-printed, every row a candidate) — never a v1 call in its place.
- **Printability is the confidence gate** (plan §17 Q9): only a HIGH-confidence resolved result
  prints; everything else is a candidate with its state and a surveyor note. `mixed` and each
  event's own result stay in `_policy_derivation`; the client report never states an overall
  result the derivation does not have.
- **API placeholders** ('Other', 'NA', 'Unknown' …, `policy_v1_conversion.json`) of a
  policy-core key (policy no / period / insured / insurer, and the type of policy against the
  schedule's GROUNDED wording) rank below the policy document under v2 only (§17 Q7) — an
  extension of the blankish rule, never of any other key.
- **Surveyor notes** carry one '; '-free line per note (a ';' inside a note would split it into
  an untagged fragment that accumulates).
- **Display cleanup happens at the WRITE boundary** (`adapter.display`, in `apply_v2` /
  `fail_closed`): the projection is already the fixed point of the prefetch's global display
  passes (`₹` -> `INR `, doubled arrows), because those passes run BEFORE `reassert` and a
  snapshot holding the raw text would undo them. `■` is an OCR artefact P3 reads as NO
  currency: it is removed, never turned into INR; an explicit non-INR code stays; no FX.
- **P9 — the claim-to-policy mapping is the ONE relevance judgement under v2** (`mapping.py`,
  reached only through `adapter.policy_mapping`; the prefetch injects the classify call as a plain
  callable, `case_scope(..., "policy_mapping")`, and places the CLAIM documents' stored page text on
  the repo as `_v2_claim_pages`; which documents are claim-side is ONE split, `adapter.claim_documents`, read by the claim model too: a POLICY-classified document P8's S0 did not read as a contract is claim evidence (CLAIM_FORM / GENERAL), a read one or one with no route stays policy-side). A definite `maps_affected_subject` needs non-empty `subject_ids`, each this event's subject AND supported — a grounded cause / event never stands in for the subject. The v1 re-judge never runs under v2, and a mapping failure never
  falls back to it. Claim facts are GROUNDED first against the claim documents' stored text (never
  OCR, never a policy page); a definite answer resting only on ungrounded support is downgraded
  (`MAPPING_UNGROUNDED_SUPPORT`); an API / manual record supports without a page status. One request
  per claim event (ids never cross events; only an explicit `bi_results_from_md` relation carries
  facts), records by id (a section by its sid), no figure, no bundle, no narrative. The result is a
  GATE in `derive` (precedence: policy truth / P4 > grounded claim facts > mapping > taxonomy): it
  holds back or opens a conclusion, never manufactures one — never cover, an exclusion effect, a
  breach, an operative value or an excess; a trigger characterisation is evaluated by derive. A run
  maps once for identical inputs (`_policy_mapping` in the repo, keyed by mapping version + rules +
  policy + claim + grounding; only a complete result is reused, a stale one never read); no injected
  call (offline replay, tests) = the P6 rules alone.
- **P10 — the Builder derivation panel READS the derivation, never creates it**
  (`frontend/views/report/derivation.py`, "Policy derivation — surveyor only", in the Policy tab of
  Engineering AND Fire — one implementation). `fields["_policy_derivation"]` is its ONLY source; the
  frontend never imports the engine and never re-runs derivation, mapping, selection, coverage,
  admissibility, limit, excess, exclusion-effect or breach logic. Pure `parse_policy_derivation` /
  `label_for` / `build_derivation_view` / `view_lines` + a thin `render`: every status printed as
  stored, the id index gives display labels only (an unknown id prints as itself), events never
  flattened, the trigger graph in stored order with its ids; no widget, no field write, no request.
  Absent (v1) shows nothing; fail-closed / malformed show a surveyor-only warning. Never printed in
  the client report.
- **Incomplete input is named, never filled**: a memo / clause / document the policy cites in
  text v1 never extracted is `UNLINKED_REFERENCE`, a P4 relation to a figure v1 never read is
  counted (`V1_UNREAD_RELATIONS`); neither enters the model.
- **An uncertain attribute never removes a grounded amount (A76, A78)**: the P8 reader's proposed currency is
  never a claim to verify — a value's currency is the one its EVIDENCE prints (P3: the figure's own marker or its
  bound header / label / caption) or unknown, a disagreeing proposal is named `CURRENCY_UNGROUNDED`, the value is
  kept; a figure P3 refuses only for `CURRENCY_CONFLICT` or `VALUE_CONCEPT_DISAGREEMENT` is kept with that attribute
  unknown (concept `unknown`, never the proposed meaning, never a primary SI). No currency from geography, insurer,
  family, formatting or the claim; no conversion. A percentage figure is never a monetary amount (`_figure_key`).
- **Proactive structure-aware P8 windowing (H5 / A83)**: two limits, never one. `extract.PART_MAX_CHARS` protects
  STRUCTURE (a larger unit is split only at P2 split points — whole blocks, whole table rows, the table id / caption /
  path / header re-rendered on each subset); `extract.WINDOW_CHARS` (full 18,000, index 40,000) bounds the INITIAL
  request: complete parts packed in document order, every part in exactly one window, deterministic, never a
  relevance filter (P8 stays exhaustive, never retrieval). Bounded decomposition stays the fallback; never a
  same-request retry, a larger `MAX_TOKENS` or a continuation. Cross-window relations / totals / section identity /
  core facts come from the merge and P4 over the whole document, never from the model. Window construction is
  provider-agnostic. A full limit change moves `EXTRACT_VERSION` (the model sees different requests).
- **One scope normaliser (A77)**: every scope dimension is read through `extract.normalize_scope` — a scalar string
  is ONE entry, never its characters; a dict / number / nested entry is refused and named.
- **A labelled single-figure cell keeps its amount (A85)**: a cell printing its label and exactly ONE number (no
  percentage) whose proposed figure is that number is grounded like a figure-only cell; a failed grounding keeps the
  printed wording; the concept never changes (a limit stays a limit, never a primary insured value).
- **P9 transport is provider-native structured output, REQUEST-SPECIFIC, grouped by record TYPE (A86, A88, A89)**:
  `mapping.output_schema(request)` (owned by the mapping) builds the schema of ONE request: ONE `anyOf` branch per
  record type PRESENT, binding `id` (an `enum` of that type's requested ids) to the answers legal for that type
  (`enum`) and to the optional fields that type's contract allows; `event_id` is `const`; `$defs` / `$ref` for shared
  parts. A cross-type answer is not representable. Never one branch per id: the provider limits a schema to 24
  optional parameters and 16 union parameters (p9.4's per-id branches were refused with 47); the optional count must
  stay bounded by the TYPES, and no nullable / type-array / presence-flag workaround is used. The
  schema is syntax only — `validate_record()` stays authoritative per type, and `parse_reply()` stays STRICT (fenced /
  prose-wrapped replies rejected, never stripped, sliced or repaired) and still catches duplicate / omitted / unknown
  ids, which a schema cannot. It reaches the router through ONE generic optional `output_schema` argument, built from
  the prompt's own request (`adapter.p9_reply_schema(prompt)`) and passed only by `report_prefetch._mapping_call`
  (which the validation runner reuses); a prompt carrying no request is refused before the router. Anthropic sends
  `output_config.format` (`json_schema`); a provider / runtime with no native mechanism raises
  `StructuredOutputUnsupported` BEFORE transport. A call without a schema is byte-for-byte the old request.
- **A historical unknown-cost attempt is never relabelled (H3)**: the validation runner's guard stops every
  transport while an audit holds an unknown-cost attempt. The ONE exception is an operator-written, audit-bound
  acknowledgement (`policy_validation_runner.write_unknown_ack`, `--acknowledge-unknown`) of a pre-generation HTTP 400
  `policy_mapping` refusal, re-verified from the audit's immutable facts on every read and consumed (exclusive create)
  before the ONE `policy_mapping` transport it excuses; the ledger still counts the attempt unknown; it never excuses
  `policy_read`, a report operation, another audit / case or a new unknown attempt.
- **The validation runner never installs an incomplete mapping (A88)**: a P9 MappingResult that is not COMPLETE stops
  the run at `P9_MAPPING` (`MappingIncomplete`, `MAPPING_INCOMPLETE`, exit 5) — the raw reply, the parsed result and
  `p9/incomplete-<key>.json` stay as evidence; nothing is derived as accepted or installed; a rerun of the same
  request replays the same saved reply (no automatic retry). Every semantic install is its own never-reused
  `installs/attempt-NNN/` (before images, new images, journal, `result.json` with hashes); no attempt's evidence is
  ever overwritten.
- **No section is not a different section (A87)**: a sectionless value in an unproven P4 effect relation is
  `SI_CONFLICT` (requires confirmation, both kept, never latest-wins); otherwise `FACT_MISSING`.
- **A lone header row closing a page (A79)** — one all-label row P2's header shape declines — is the header of the
  same-width headerless figure row that opens the next page (`HEADER_FROM_PREVIOUS_PAGE`); a text row never binds.
- **Engine output identity (P11-A)**: a stored P8 native read is reused only while its source text hash, its
  extraction profile (`+p8`) AND its reader version (`extract.EXTRACT_VERSION`, `extract.read_current`) match —
  an old-version read is read again by `doc_repo` and refused by `build_conversion` (fails closed), never merged as
  current; the read record's own incomplete units fail the case closed even where its stored model omits them.
  **A native record is never legacy** (A75): legacy means NO `policy_read` at all (the P7 fallback, never re-read
  or re-billed automatically). A stored `policy_read` whose PolicyModel payload is missing / None / empty /
  unloadable (`extract.native_valid`) is not current (re-read under v2), is `doc_state` `native` and is REFUSED by
  `build_conversion` — its one-way flat projection never reaches `convert_v1`. The
  v2 derived stamp (`derived_version.ENGINE_V2_SUFFIX`) moves whenever the engine's output changes (reader or
  mapping version, a new stage, a fail-closed rule that changes what a v2 field set may hold) —
  `test_policy_hardening.py` pins it to (`EXTRACT_VERSION`, `MAPPING_VERSION`); a stamp move is not a reason to
  move `EXTRACT_VERSION` (that re-bills every valid native read).

### 5.13 Incremental evidence, re-extraction and regeneration

The report is ALWAYS re-derived from the case's complete ACTIVE document set; only the work
whose input changed is repeated.

- **Content identity at upload** (`upload.upload_files`, the batch validated before anything is
  written): the same bytes under the same name are `unchanged`, under another name (or twice in
  one batch) a `duplicate` -- neither saved, ingested, embedded nor extracted; a changed file
  under its name replaces it, the earlier version moved to `uploads/<case>/.superseded/`
  (never deleted). `DELETE /workspace/{sid}/files/{name}` takes one document out (moved to
  `.removed/`, its vectors dropped). Every file has a record in `.ingestion_meta.json["files"]`
  -- `pending` / `indexed` / `failed` with its sha256 -- and a report reads only
  `ingestion.active_documents` (pending / failed never; `DOCUMENT_NOT_PROCESSED` names them).
- **Every derived state records its `evidence_inventory`** ({name: sha256}); the read compares it
  with the active documents (`report.evidence_state`: current / changed with added / removed /
  replaced / unknown). The upload overwrites no prefetch slot. A non-forced refresh re-runs a
  ready state only when its evidence changed. A READY state whose `_derived_version` is not the
  current one (`derived_version.DERIVED_VERSION`, bumped whenever a derived field's MEANING
  changes) is CHANGED evidence too (`evidence.derivation`): the Builder's open re-derives it ONCE
  in mode 'open' (cached evidence only: no OCR, no embedding, no narrative on a case with a
  report); the new state carries the current stamp, so nothing repeats; overrides, API values,
  approvals and fact records are untouched. Nothing re-derives a case nobody opens.
- **The per-document fact cache is content-keyed** (`doc_repo.build_repo`): a record is reused
  while its `src_hash` (page texts + `_EXTRACTION_SCHEMA`), profile and reader version match,
  under any name (a renamed claim document reuses its record; a policy-class record never moves).
  Every record carries `fact_cache` (schema, source hash, profile, model, when, status) and
  `file_sha256`. Pages an earlier extraction left incomplete are re-read ONLY by the explicit
  Re-Extract (`retry_incomplete`), only those pages, merged fill-if-empty. A v1 Fire policy whose
  ONE read left windows unread is `fact_cache.status: incomplete` and is read again WHOLE by the
  Re-Extract (`doc_repo.fire_policy_read_incomplete`; the plan lists it as a read) -- a reused record
  used to keep a refused policy read unread for good. An incomplete record names its cause
  (`incomplete_reason` / `policy_structure._incomplete_reason`, router.FAILURE_KINDS) in the
  EXTRACTION_INCOMPLETE / FIRE_POLICY_PAGES_NOT_READ notes.
- **The field cache is evidence-aware**: `save_fields` records the documents' `evidence_digest`
  with every common-field save; the prefetch and the report-time fill use cached values only
  while the case holds the same documents (a record without a digest: only while no active
  document is newer than it), and never a common-narrative key. The stale-value refresh is keyed
  by the case reference (`ref_no`), not the session id.
- **Who asked decides only the paid NARRATIVE step, never the facts** (`precompute_report_assets`
  mode `auto` | `open` | `reextract`): the explicit Re-Extract, or a case with no report of its
  own yet (`report_on_record`), may write narrative; any other run makes NO narrative call. The
  common narrative (`repo_narrative.COMMON_NARRATIVE_KEYS`) is bound to the evidence revision it
  was written from (`_common_narrative_basis` = source_revision + `COMMON_NARRATIVE_VERSION`):
  reused while current (zero calls), regenerated where allowed, else kept as it was and flagged
  (`_common_narrative_stale`, `COMMON_NARRATIVE_STALE`). The explicit narrative action
  (`POST .../narrative`) rewrites stale common sections first (`regenerate_common_narrative`),
  so a regenerated ILA is wholly fresh. A failed run keeps the previous complete derived state
  (readable during the run, restored with `refresh_error` after it); `POST .../refresh` marks a ready
  state running BEFORE it answers, so a read in between never returns the data being replaced as the result. `GET .../plan` is the
  Re-Extract plan -- what is re-read / reused / retried / rewritten and an ESTIMATED cost; a read.
- **A surveyor's edit is never replaced by new evidence**: each saved edit records the
  `source_revision` it was made against (`overrides._edit_provenance`, carried while the value is
  unchanged); a genuine edit made against earlier evidence prints as typed and is named
  (`report.stale_edit_review`, `MANUAL_EDIT_EVIDENCE_CHANGED`; Fire ILA: a MAJOR release-review
  item, FINAL waits for it). An edit saved before the revision was recorded has no known basis.
- **History**: a narrative asset is archived before it is replaced (`reports/history/`, with an
  index); the workspace report keeps `history` (each earlier revision's immutable snapshot).

## 6. Report rules

### 6.1 SCREEN == REPORT

Whatever the report data holds is what the PDF and DOCX print. No renderer may
replace a real extracted value with a count, an ellipsis or a summary. Content is
bounded by CLASSIFICATION and RELEVANCE, decided once in the pipeline — never by a
row cap or a character cap in a renderer. `_si_budget` / `_list_budget` are
deliberate no-ops.

### 6.2 One report object

`prefetch["fields"]` → `report["raw_fields"]` → both renderers.
`_generate_report_impl` runs **zero AI**. The Builder posts EVERY field it
holds; `_apply_builder_edits` records `manual` provenance only where the value
differs from what the Builder was HANDED (`_builder_handed`: finalised ILA
occurrence, `_regarding_full`, Fire `fire_builder_fields`), compared after
formatting-only differences (whitespace, line endings, list markers, `<b>`,
JSON spacing, empty vs missing). Words, digits and punctuation inside a line
are business content. `_`-prefixed keys are Builder metadata, never an edit. A
SERVER-DERIVED key (`report._SERVER_DERIVED_KEYS`: the Fire read-time evidence -- item rows,
statement detection, appointment / incident / attendee / claim-bill readings --, the
narrative guard's records, the narrative asset's own marker and semantic record, the case's
`source_revision`, the prefetch's Fire source review / equipment evidence / property schedule) is never
taken from a post: the Builder only echoes it, and a posted or DB-saved copy of an earlier
read must never replace what the current facts produce (a stale echo froze yesterday's item
rows over today's evidence; an echoed older `source_revision` would bind the release review to
older evidence; an emptied source review would clear its findings). A JSON-valued key is also a
`_JSON_PAYLOAD_KEYS` member, or the formatting pass rewrites it into prose and its reader sees
nothing. PDF/DOCX parity is structural, not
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
  invented. `english_split` returns what it dropped (`to_english_text` is its text,
  unchanged); the Fire ILA NAMES every dropped piece (§6.7 "reads in English"). Never
  run the backstop over a JSON payload as one line: a record carrying another script
  is normalised cell by cell (`report._gc_payload`) or it is destroyed.
- **NO EXTRACTION SCAFFOLDING.** `strip_extraction_language` (in
  `canonical_report_text` and `_gc`) drops an empty `(Annexure: )` citation and
  a sentence-head lead-in about our own pipeline ("According to the extracted
  text, …", "The OCR text states that …"), keeping the fact. A named source
  ("As per FIR …", "The policy schedule states …") is untouched. Deterministic
  client sentences name a document by its classified TYPE
  (`report._client_doc_refers`), never by its uploaded file name; the file
  name stays in the internal provenance.
- **IDENTIFIERS survive cleanup.** `NUM_UNIT_RE` spaces a number run into its
  unit ("20MW" -> "20 MW") but never splits an identifier ("3A450975",
  "MH12AB") or an ordinal, and `space_number_units` (the one caller) never splits a
  token right after an identifier label (a voyage number's direction letter, a
  model / seal / serial number); `MD_UNDERSCORE_RE` never eats an identifier's
  underscores.
- **SECTION BODIES.** A body never repeats the heading its renderer prints: `report_text.strip_heading_for(key, text)`
  (`SECTION_HEADINGS`) removes only a LEADING copy marked as a heading ('#', a closing ':' / dash / line break, or a
  shouted title before the body's capitalised first word) -- 'Cause of loss is attributed to ...' is kept. Applied in
  `_report_style_fields` (Builder hand-over AND generation, both departments) and in the Fire composer
  (`_fire_drop_title`). Prose keys there also get `_norm_dates` (dd-mm-yyyy), so the SCREEN matches the report; the
  statement (`_VERBATIM_KEYS`) and identifiers are never touched.
- **ADDRESSES.** `report_text.clean_address` drops separator-only segments ('-,'), dangling / doubled commas and a
  wrap hyphen ('Block- X'); content, punctuation and PINs stay. Every party address line (`split_party`), the Fire
  place / risk / survey locations (`_fire_addr`), the Engineering location keys (`_ADDRESS_KEYS` in `_fix_rows`) and
  the preamble's loss location pass through it. Casing: `_smart_caps` capitalises each part of a hyphenated word and
  keeps identifier labels (`_CAPS_KEEP`: GSTIN, PIN, IFSC ...); `_party_caps` re-cases a SHOUTING address line under
  a mixed-case name (the name line keeps the whole-value rule).
- **SOURCE SOFT WRAPS.** A PDF's visual line breaks are not structure:
  `collapse_source_soft_wraps` (phrase mode for one logical item -- a policy row,
  an excess clause -- every break / tab / NBSP / glued comma is one space; prose
  mode joins a break inside a paragraph unless the line closes a sentence or the
  next is a list item / 'Label:' line). A manual line break inside a JUSTIFIED
  Word paragraph stretches that line to the full measure (the giant gaps), and a
  glued "a,b,c" run is one unbreakable token that stretches the line before it;
  the Fire DOCX therefore never puts a line break inside a paragraph (each line
  its own row). Never applied to an address.
- **INLINE SEGMENTS (Fire ILA prose keys only).** After `style_prose`, `report_text.deshout_segments`
  gives natural capitalisation to a run of upper-case tokens holding >= 2 shouted words inside a
  mixed-case sentence (an address, a person / business / bank name); acronyms, identifier labels
  (GSTIN, IFSC ...), units, identifiers glued to a digit and vowel-less tokens stay; never the quoted
  statement, never a surveyor's typed text, never another report family's keys. The COMMON
  `about_the_insured` gets it only in the Fire ILA's PRESENTATION (`compose_fire_ila` and the Fire
  Builder hand-over copy, which `_builder_handed` reproduces, so its autosave is no edit); the stored
  value and every other family's report keep the whole-sentence rule.
- **CASING.** Only SHOUTING text (>= 70% upper case) is restyled -- `style_prose`
  (sentence case, abbreviation-safe sentences) for prose keys, `smart_title`
  (per item for a comma list) for item / SI labels; protected acronyms
  (`PROTECTED_TOKENS`), units after a figure (kW, kV, MW, kWh ...), identifiers,
  initials and the case's own party names are kept; mixed-case text is never
  lowered; never `.lower()` over a report; idempotent; spelling never corrected.
  Applied where the Builder is handed fields (`_with_regarding_full` ->
  `_report_style_fields`) and at generation (`_apply_fmt`), so SCREEN == REPORT;
  a value the surveyor genuinely edited prints AS TYPED.
- **ANNEXURES.** A client citation is a NUMBER only -- "(Annexure 3)", no colon,
  never a file or document-type name. `_AnnexNumberer` numbers in reading order
  (first cited = 1, contiguous, same source = same number, an upload-order prefix
  "01-" ignored), per render, both renderers (Fire included) -- DOCX = PDF; the
  register keeps the real identity internally. A section that forbids citations
  stays citation-free; numbering never adds one.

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

ILA observation points (the Engineering ILA occurrence AND the Fire Observations &
Findings share one rule, `repo_narrative._OBS_COUNT_RULE`: as many points as distinct
findings need; the Fire prompt adds its own guide -- normally 5-7 substantial findings, up
to 10 distinct points when the case has further material findings). It is a GUIDE for the
model, never a deterministic cap: no code cuts the list (a cap dropped material evidence), and
it NEVER pads (three supported points stay three). Affected-property detail is
grouped into one or two substantial points, never one bullet per item
(`group_micro_bullets` folds a run of >= 3 one-fact bullets into one point, every
sentence kept); repeated openings ("We observed that ...") are varied
(`vary_openers`, a neutral connective; what was observed is unchanged). The
deterministic intimation-delay point is added once, last. Generated ON DEMAND, so
a case-level prefetch never pays for a report nobody asked for.

**The read states the narrative's state** (`report.narrative_state`): `narrative_status`
ready / **stale** -- a saved asset older narrative rules (NARRATIVE_RULES_CHANGED) or an
earlier source revision (SOURCE_REVISION_CHANGED; against a case that has a revision, a copy
recording none is not current either -- the same test `_saved_narrative` applies) wrote: never served, never regenerated by
the Builder on its own; the surveyor sees why and regenerates explicitly -- / missing (the
Builder prepares it once on the explicit Open). `POST .../narrative?regenerate=true` rewrites a
CURRENT narrative. Every non-current saved copy and every text the evidence contract rejected
is fingerprinted (`superseded_fp`): a Builder autosave of one is never a surveyor edit
(`_apply_builder_edits`); the read names the saved keys that are (`narrative_superseded_keys`)
and the Builder shows the current narrative there. A section the surveyor edited is kept.

**Only an EXPLICIT action generates a report-type narrative** (ILA occurrence, the
Fire ILA sections): `POST /report/prefetch/{sid}/narrative` (the Report Builder
calls it ONCE when the read says `narrative_status: "missing"`), or `POST
/report/fields`; report generation reuses the saved asset and never calls a provider (§14).
`GET /report/prefetch/{sid}` is a READ —
polled every few seconds, it never generates, never writes and never waits on the
narrative lock. The asset's COMPLETION MARKER (`narrative_asset`, `<rules
version>:<TYPE>`, a REPORT_SPECIFIC_FIELDS key) — not "every key non-blank" — says
it exists: a Fire case with no eyewitness statement leaves `fire_eyewitness` blank
and is still finished (the old rule paid for a new narrative on every poll). The
marker is written ONLY for a FINISHED generation: a run with a job the provider did not
complete (an HTTP error, a blocked budget, an empty or twice-truncated answer --
`generate_narrative`'s `failed`) writes NO marker and persists nothing as the asset, a
saved copy stays exactly as it was, and the failure is recorded beside the asset
(`_generation_failed`: sections, `reasons` = router.FAILURE_KINDS per key -- a job not sent after
the run met an unavailable kind is `<KIND>:NOT_SENT` --, `causes_recorded`): every read names it
(`narrative_reason` `GENERATION_FAILED` for a missing narrative, `narrative_failure` in every state),
the Builder states the cause and its fix, and never retries it on its own. A report-type run
(`generate_narrative(all_or_nothing=True)`) stops sending jobs once a run-failing section meets
router.UNAVAILABLE_KINDS: each would be billed and then discarded. A marker beside no written prose section is no finished asset (`report._finished`;
the old rule saved exactly that for a failed run). A
generated asset is persisted under the (case, report type) lock the moment it
exists, case-keyed (`uploads/<case>/reports/<TYPE>.narrative.json`, never the
ref-keyed field cache), so the second of two concurrent DOCX / PDF jobs reuses it.
A profile whose narrative RULES changed (`report._NARRATIVE_ASSET_VERSION`, Fire
`fire-n8`) reuses only an asset carrying that marker; an unmarked or older one is
not served as current. The asset also carries the generation's own guard removals
(`_narrative_removed`), so every read names them (`NARRATIVE_CLAIM_REMOVED`).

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

- **Regarding: the cause is never the item.** `report_text.is_cause_phrase` ('Due to flood.', 'FLOOD', 'Fire damage')
  is never the affected property -- not in Regarding, not in the Engineering item cell, not on the Builder screen; the
  prefetch no longer writes the cause into `affected_item_name` and drops a cached one at its end. With no item the
  table's ONE category stands in ('Damaged Stock' -> 'stock'), else the clause is absent. The incident is
  `cause_core` ('due to' stripped once). The policy type is `policy_particulars.report_policy_type` (the contract's
  printed product), the same as the policy particulars.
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
- **Date of Survey** — the FIELD prints as `<dd-mm-yyyy> (As per Instruction
  received by the Insured Representative)` in every department except the Fire
  ILA (`report.survey_date_display`, applied in `_v2_regroup._fix_rows`). Only a
  real date gets it — never a blank, a placeholder or an unparseable value; never
  twice; the misspelling "recieved" is normalised away. The stored field stays a
  plain date, and a sentence quoting the date (a preamble) carries no attribution.
  The Fire ILA prints the case record's survey date as it stands: no unsupported
  explanation is appended to an API date.
- The page-1 cover photograph of an FSR is its first photograph, decided from the report
  type and never inferred from document content. The Fire ILA's page 1 always carries a
  photograph FRAME (§6.6); its photograph is the surveyor's choice
  (`header_overrides['page1_photo']`, one of the report's own photographs, the Builder's Photos
  tab), never selected automatically, and prints on page 1 only, never again in the grid;
  none chosen -> the frame stays empty for a picture inserted in Word.
- **The case reference** a report prints, is filed under (file name) and is saved to
  the workspace as is the Builder's header edit, else the CASE RECORD's (`ref_no`),
  else one a document prints (`report._case_ref`): a document's reference is read by
  OCR, often from a handwritten form, and never outranks the case record's.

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

A line break in a paragraph section is a paragraph of its own in BOTH renderers, and a
list line in it hangs its marker (the Fire STATUS document lists).

**Fire ILA narrative alignment** — the Fire ILA's narrative bodies (paragraphs, bullet bodies,
purview prose, the statement's attribution and quoted paragraphs) are LEFT-aligned with a ragged
right edge in both renderers; headings, titles, page 1, tables, amounts and the sign-off keep their
alignment. Every other report family keeps the rule below.

**Justification** — long body text is justified; a short single-line value is
never stretched. A list item's marker stays outside the justified body.

**Word ignores column widths while autofit is on.** Any DOCX table with fixed
columns must set `table.autofit = False` AND a width on every cell.

Photographs: one fixed 2×2 grid in both renderers, each photo contain-fitted;
the band is suppressed when no photo path exists on disk. **Fire ILA** (`report.fire_photo_plan`,
its own renderers -- the Engineering grid is unchanged): each page's photographs are ONE real
2-column table of four EQUAL slots computed from the page geometry (`FIRE_PHOTO_ROW_MM` =
half of what the later-page body `FIRE_PHOTO_BODY_MM` -- A4 less the 26 mm running-header margin
and the bottom margin -- leaves under the PHOTOGRAPHS heading and a safety margin; half the
content width wide): the largest full grid that fits, the same on every photo page; DOCX rows of
exact height that never split, tables kept apart by a hairline paragraph -- Word merges touching
tables); at most 2 x 2 per page; a short last group keeps the slot geometry (empty cells stay
empty, never padded with a duplicate); every photo contain-fitted and centred (`_contain`: aspect
kept, never stretched or cropped; a JPEG's EXIF orientation applied first, `_upright_photo`); the
PHOTOGRAPHS heading travels with the first grid, so a grid that does not fit what the page has
left starts the next page whole. **The page-1 photograph FRAME** is printed on every Fire ILA: its
own 1-cell bordered table under the POLICY TYPE & NO. box, the content width wide and as high as
page 1 has room left: the PDF measures it at layout time (`_P1PhotoBox`), the DOCX computes it
from the section geometry and the font's own line metrics (`_word_line_mm`, `_text_lines`) less
`FIRE_P1_SAFETY_MM`, so page 1 never overflows; DOCX a fixed-layout cell of EXACT height with one
empty paragraph -- a picture the surveyor inserts there in Word is fitted to the cell and the
frame can never grow past page 1 or the footer; it holds the chosen page-1 photograph, else
nothing (no icon, no placeholder text); too little room (< `FIRE_P1_PHOTO_MIN_MM`) -> no frame,
and a chosen photo prints first in the grid instead, never lost.

The sign-off ("Issued Without Prejudice" ... "For: AKG ...") is kept whole, outside every
photograph cell. In the Fire ILA it follows the DECLARATION, before the photograph appendix.
The declaration's closing paragraph travels with it whether or not photographs exist --
the PDF splits the band so that row moves with it (`_TailTie`), the DOCX keeps that row with the
next.

`Cases/ILA FORMAT FOR SOFTWARE.docx` is the layout reference. Output lands in
`storage/generated_reports/`.

### 6.7 Fire ILA

Department Fire, report type ILA. `report.compose_fire_ila` is the ONE
deterministic composer (zero AI); both renderers print its model. A Fire
policy is read ONCE (`doc_repo._FIRE_POLICY_QUESTION`); the Fire narrative
reads claim documents only (`doc_repo.fire_narrative_groups`), and
`repo_fill.fill_fire_fields` turns the extraction into Fire fields.

- **Policy facts come from the document read AS the schedule.** A claim form or
  annexure the classifier called POLICY fails the schedule gate (`ps_skipped`)
  and never supplies the risk location or occupancy
  (`repo_fill._schedule_docs`). With no schedule read at all, any policy
  document still speaks. Such a document that carries loss evidence IS read by
  the narrative.
- **SCREEN == REPORT.** The Fire editor edits Fire keys only, each the value the
  report PRINTS: `fire_builder_fields` (called where the Builder is handed the
  fields: `/report/prefetch/{sid}`, `/report/fields`) composes the report and
  fills `FIRE_DERIVED_KEYS` (affected items, type of shop, total sum insured,
  preamble, final observations, purview ii-vi, insured's claim, provision,
  status) plus the shown locations, with `_fire_seed` = a formatting-proof
  fingerprint of each. At generation an UNTOUCHED derived value is recomposed
  from the current facts (a corrected date, a deleted Sum Insured row, a typed
  LOR date still flow through); an EDITED one prints verbatim with USER
  provenance, and a deleted observation bullet never comes back. `_fire_seed`
  is a `_JSON_PAYLOAD_KEYS` member (money formatting would corrupt it). Never
  seed a Fire value into a COMMON key (`preamble` is in the field cache's
  COMMON_FIELDS and would reach an Engineering report of the same case).
- **PLACE OF LOSS prints the case record's place of loss** whenever it has one (API display
  precedence); the documents' place of loss below (`fire_loss_location`) is the place every
  analysis compares, stated beside it in the place purview, and `FACT_CONFLICT: place of loss
  (case record / claim documents)` while they differ.
- **Place of loss ≠ survey location ≠ repair location** — three facts, never
  substituted (`repo_fill._fire_locations`; the claim menu asks
  `repair_location`). A recorded loss address that is really where the survey
  was held OR where the property was sent for repair, while a claim document
  records a different place of loss, is replaced: `fire_loss_location` carries
  the document's value, `fire_survey_location` / `fire_repair_location` the
  others; a document giving the repairer as the "location of loss" ranks below
  one that does not. The API field itself is never overwritten and the surveyor
  gets a `FIRE_LOSS_LOCATION` note. The preamble names the survey site; PLACE OF
  LOSS and the risk-location comparison use the place of loss; the narrative is
  told all three.
- **Type of Shop / Risk Occupancy**: the policy's occupancy (any label; a
  placeholder like "Others" is none), else the insured's business as the
  documents establish it (`fire_semantic.insured_business_short`, else what
  the evidence-driven About the Insured says the insured is "engaged in" --
  `report._fire_business`), shortened to 1-3 words by `_fire_shop`. "Not
  found in the document." only when none of them exists.
- **Sum Insured and excess** use the COMMON engine (§5.5 `policy_decision`,
  §5.7 `si_decision`) incl. section gating; only the Fire relevance prompt is
  stricter (a row the loss does not connect to the damaged property is false).
- **Property (item covered)**: an insured item the policy LISTS
  (`insured_items`, from the schedule read or an annexure's menu read) that the
  claim documents name by the same IDENTIFIER (`repo_fill._fire_covered_items`,
  boundary-safe: `X-1` never matches `X-12`; never on a description alone).
  Otherwise the semantic property match; otherwise the manual placeholder. **A definition
  verdict is never a coverage verdict** (`backend/rag/fire_coverage.py`): with a semantic
  category answer the purview states a PRELIMINARY per-item allocation -- each affected item's
  possible property categories (building / stock / contents / plant and machinery / other) against
  the schedule's rows (`_fire_property_schedule`, every row with its section's cover wording;
  parent / child values never added; a row judged not to apply to this loss never proposed), each
  item's interest, location and responding section left open, no final conclusion -- named to the
  surveyor as `PROPERTY_COVERAGE_UNRESOLVED` (MAJOR); a blanket 'damaged items are not covered /
  inadmissible' sentence anywhere in the purview is `BLANKET_NON_COVERAGE` (CRITICAL).
- **Source review** (`backend/rag/fire_source_review.py`, prefetch-time inside `reconcile_facts`,
  Fire only, never the common conflict gate): a garbled transcription, an incident-date OCR reading
  that is no calendar date (`date_key`) and a supporting structure recorded both damaged and not
  damaged are `_fire_source_review_notes` -> `SOURCE_EVIDENCE_REVIEW` (MAJOR); every claim-side item
  row keeps its equipment role (original / replacement / unaffected) in `_fire_equipment_evidence`,
  never an added quantity, and a garbled source's serial readings are `EQUIPMENT_IDENTITY_REVIEW`
  (MAJOR). A garbled list with >= 2 CONFLICTED rows never outranks a coherent damage list. With a
  date-of-loss conflict, POLICY VALIDITY states the case record's date and the period, never "the
  incident occurred on".
- **Disputed ratings are reported, never resolved.** The common
  `repo_fill.spec_conflicts` (§5.4) collects RPM / kW / HP / kVA / kWp / MW /
  MVA values of the affected item from each claim document's item evidence (plus
  a different reading next to the same item in that document's own text, e.g. an
  OCR misread on one page), after the verification rule. More than one value ->
  `fire_spec_conflicts`: the value is stripped from AFFECTED ITEMS and from the
  narrative facts, one deterministic Observations bullet lists every value with
  its document, and the narrative is told the documents disagree. A document
  whose own item list states two values describes two items; that unit is not
  compared. An AFFECTED ITEMS text the surveyor typed is a human reading: printed
  as typed, and it settles its rating for the documents that carry it.
- **Preamble paragraph 2 states only evidenced acts** (`report.fire_survey_acts`):
  photographs only when the report carries them and the loss is physical damage; the
  documents reviewed for a loss with no physical damage; the required documents only
  when documents were requested. Nothing evidenced -> no paragraph. A statement is
  introduced in its own section by its own record, never "we met ... and recorded".
- **The instruction / appointment** in the preamble: 'vide email dated' only with the
  appointing mail's OWN date (`repo_fill.appointment_evidence`, the mail header of a
  claim document that appoints the surveyor). The case record's `date_of_appointment`
  is the legacy name of its INTIMATION date (`case_api`): never an appointment date
  (composer, narrative guard); a document's or the surveyor's value is. A mail dated
  after the survey is stated in date order (below).
- **SUM INSURED with no applicable row and no schedule table** prints the values
  the policy records, each labelled with its own section, applicability to this
  loss requiring confirmation -- never a blank slot beside source-supported
  values, never one of them chosen as the figure. Beside the schedule's own section
  entries (below) that row never prints: it would state the same figures twice. A generic 'POLICY SCHEDULE'
  heading is never the policy type (`policy_particulars.schedule_title`).
- **Manual placeholders** are `FIRE_USER_FILL` ("To Be Filled By User") and
  print RED in both renderers (`FIRE_USER_FILL_RE`): provision amount,
  insurable interest, reserve, the LOR date slot, the insurer's office, LOSS CLAIMED with no
  estimate. A draft SHOWS them (SCREEN == REPORT: never replaced by other wording in print);
  every one left in the composed report is an `UNRESOLVED_REPORT_PLACEHOLDER` (MAJOR) release
  item, so a FINAL issue waits for it. They never stand in for an
  evidence failure: an evidence-dependent section with nothing to say (no
  eyewitness statement) is OMITTED.
- **STATUS** is ONE standard sentence, `FIRE_LOR_STATUS` ("We have shared our List of
  preliminary required documents (LOR) with the insured vide email dated {date} and the same
  are yet to be submitted by the insured."); its only variable is the LOR e-mail's date --
  API `lorDate`, else the Builder's own LOR date field (`lor_date`), else the red slot (never a
  borrowed or invented date). No other status sentence is added: the documents the case
  records (`repo_fill.document_status`, names normalised by `normalise_doc_name`) stay in their
  own fields (fact audit `PRESENTATION_EXCLUDED`); a record that contradicts the wording --
  documents recorded as collected, or recorded as not available -- is `STATUS_TEMPLATE_REVIEW`
  (MAJOR), so the surveyor states the actual position (an edited STATUS prints as typed) or
  records why the wording stands. A request is never a receipt.
- **DECLARATION** closes the report body, after STATUS (and after any section the surveyor
  added) and before PHOTOGRAPHS, headed exactly `DECLARATION:` (`FIRE_DECLARATION_TITLE`):
  `FIRE_DECLARATION`, the fixed AKG wording, two paragraphs,
  exactly as written -- static (never sent to a model, never restyled), outside every Builder
  section (no rename, hide or delete reaches it).
- **Insured's Claim is ONE amount sentence**, composed (never asked of a model): "The
  insured has intimated an estimated loss of Rs. X towards the affected items mentioned
  above." with the case record's `estimatedLoss`; else "The insured has lodged a formal
  claim of Rs. X ..." from a supported formal claim figure; else the pending status. No
  item names, specifications, quantities, rates or claimed-contents breakdown are
  appended (`fire_claimed_contents` is held for assessment); "estimated", never
  "provisional". The Property purview names at most `_AFFECTED_NAMES_MAX` items.
- **Claim Details end with LOSS CLAIMED, then PROVISION AMOUNT** -- no estimate row
  (`ESTIMATED LOSS (AS INTIMATED)`, `INITIAL ESTIMATE (DOCUMENTARY)`, `REPAIRER'S
  ESTIMATE`): those values stay in their fields and the provenance
  (`presentation_excluded`, fact audit `PRESENTATION_EXCLUDED`). LOSS CLAIMED is the CASE
  RECORD's estimated loss (API `estimatedLoss` -> `md_intimated_loss`, API display precedence:
  its authorised override, or the surveyor's own entry when the case record holds none) --
  never a document, OCR, model or computed figure, the gross / assessed loss, a quotation or
  the reserve. The case record holds none -> the FORMAL claim (`claim_bill_amount`) when
  supported, named for review (`LOSS_CLAIMED_REVIEW`, MAJOR); a figure read only from a scan or
  a bill whose arithmetic does not reconcile (`repo_fill.claim_bill_check`: every written
  line, quantity x rate and (sub)total kept, exact decimals, differences named in
  `_amount_discrepancies` as `CLAIM_BILL_ARITHMETIC`, nothing replaced; arithmetic that agrees
  is not a verified source) never prints -> the red slot. With an estimate on record the
  formal claim is retained in its field and provenance, not printed. A surveyor's figure
  prints as typed. PROVISION AMOUNT is never computed.
- **PROVISION AMOUNT (the section)** is ONE standard sentence, `FIRE_PROVISION_TEXT` ("Based on
  our physical inspection and preliminary verification, the underwriters are advised to maintain
  a precautionary reserve of {amount} at this stage, subject to the policy terms and revision on
  receipt of the required documents."), the same for every Fire ILA; its only variable is the
  surveyor's reserve (`fire_provision_amount`, the Builder's Provision Amount) -- 'Rs. ' + the red
  slot while none is entered (only the slot red), never computed, never the estimate, a Sum
  Insured or an item. The claimed amount and the Sum Insured are stated in Claim Details / Policy
  Particulars, never repeated here. An untouched paragraph follows the reserve; an edited one
  prints as typed.
- **EXCESS**: the documentary excess inventory (`policy_excess_inventory`, §5.5) is not a
  row of the Fire ILA -- every provision stays in the Builder and the audit; with no
  decided provision the EXCESS row is `FIRE_EXCESS_UNDECIDED` ("The applicability of the
  excess provisions recorded in the policy to this loss requires confirmation."); an
  applicable provision under a peril / place-of-loss conflict carries
  `FIRE_EXCESS_CONDITIONAL`. A printed TOTAL row of the Sum Insured table is never
  counted into a total (`repo_fill.fire_si_counted`).
- **The schedule's section entries** (`policy_particulars.coverage_schedule_entries` /
  `fire_schedule_summary`, deterministic): a base Sum Insured and the additions the schedule
  prints with an EFFECTIVE DATE, for the section the loss engages (Burglary for a theft, else
  Fire), read against the date of loss: an addition dated after the loss is shown and marked,
  never counted; the total is the base plus the ONE addition in force (several are never
  added blindly -- no total, 'requires confirmation'). They replace the applicability rows
  (which can nest an addition under the base and drop it from the total) only while the
  surveyor has edited neither the SI table nor the total. These are the policy's OVERALL
  figures: where the risk locations are in an annexure, the row `SUM INSURED OF THE AFFECTED
  LOCATION` says that figure requires confirmation; no other section calls the overall figure
  applicable. `POLICY_SCHEDULE_RECONCILIATION` (MAJOR) asks the surveyor to
  confirm the endorsement's effect. With no excess decided, the EXCESS row prints only the
  located provisions printed for this loss's section or for every claim -- another section's
  deductible (`excess_section_hint`: the 'Section <n>: <Name>' heading the clause sits under)
  stays in the record, never printed; a clause the text layer split mid-word starts at its own
  keyword.
- **Policy particulars** (`backend/rag/policy_particulars.py`, deterministic, zero
  AI, either engine, `fields["policy_particulars"]`): TOTAL SUM INSURED is the
  policy's OWN printed total (its "Total Sum Insured In Words" agreeing with the
  same figure printed in digits, else a grounded native total) — never the sum of
  the rows the applicability engine selected (that is the APPLICABLE Sum Insured,
  the SUM INSURED table's own total; under a peril / place-of-loss conflict its header
  states that applicability to this loss requires confirmation). With no applicable row the SUM
  INSURED table is the schedule as printed: label / amount rows read from a
  DIGITAL page's word geometry (a text layer flattens such a table column by
  column, so no quote can pair them and the native read rightly quarantines them),
  accepted only when the amounts add up EXACTLY to that printed total. EXCESS with
  no applicable row is the policy's own deductible clause as printed (a grounded
  native provision; every item, never a figure picked from it). Every OTHER policy
  supplied with, or named for, the loss is a RELATED POLICY: its own number,
  claim, period and Sum Insured, printed separately, never added to the primary's;
  a cover the primary schedule also lists is "possible concurrent cover, subject
  to confirmation and allocation" (`CONCURRENT_COVER_POSSIBLE`, surveyor note).
  The claim number is the one the correspondence pairs with THIS policy number
  ("Claim Number X … Policy No. Y" in one block); a claim paired with another
  policy is never borrowed; "Awaited" is a display fallback only, never a value
  in front of a sourced one (a Builder header echoing it included).
- **Schedule documents** are ranked by the schedule facts they carry
  (`repo_fill.schedule_order`: insured, insurer, period, risk location, occupancy,
  policy type); a claim summary S0 read as a "schedule" because it quotes the
  policy never supplies the risk location or the identity, and a document S0 did
  not read as a contract (`policy_route.read` false) is claim evidence.
- **Times and authors**: `fire_time_intimated` (the claim intimation's own time)
  and `fire_time_of_loss` (when a witness NOTICED fire / smoke) are different
  facts and the narrative is told so. The eyewitness statement is attributed to
  the author the statement ITSELF records (`fire_statement_by`, e.g. "Security
  Guard"); the person present at the survey is named only when the statement names
  them, the intimating official never.
- **Cause** is never stronger than the claim evidence: the Fire prompts carry
  fail-closed CAUSE / ORIGIN / TIMES / COUNTS / PRESENT-IS-NOT-DAMAGED rules, and
  `repo_narrative.fire_cause_guard` removes every sentence naming a technical
  cause (short circuit, electrical fault, overheating, arcing, sparking) that no
  CLAIM document names — the policy's own exclusion wording is never evidence —
  closing the cause section with `FIRE_CAUSE_OPEN`.
- **Survey visits** (`backend/rag/survey_visits.py`, deterministic, from the WHOLE active document
  set, stored by the Fire prefetch as `_survey_visits`): a visit is our physical attendance -- the
  case record's survey date and our survey records (JIR / site MOM / a physically-verified record,
  by content) through their own survey / meeting date and past-tense attendance sentences; never a
  telephone / online / office meeting, a proposed visit, an appointment mail, a repairer's visit,
  a document's own date or a date before the loss; one attendance read by several records, or on
  consecutive days, is ONE visit; an unreliable transcription's date needs a second source. With
  ONE visit (or none) every prompt is byte-identical to before and nothing is numbered. With two or
  more: the Observations prompt gets the SURVEY VISITS block and the visit-wise rule (one bullet per
  visit, 'During our first visit on <date>, ...', then the consolidated findings, never replaced);
  Nature & Extent states the consolidated position; Circumstances / Cause never retell the visits;
  the preamble adds 'Subsequently, we visited ... again on ...'; the checks
  `VISIT_REFERENCE_UNSUPPORTED` / `VISIT_NOT_NARRATED` / `VISIT_DATE_MISMATCH` (MAJOR) guard it; an
  earlier visit's own figure is its history, never a QUANTITY_DIFFERS. A saved narrative of a
  two-or-more-visit case is current only with its `_survey_visits_basis` (`SURVEY_VISITS_CHANGED`).
  DATE OF SURVEY keeps the case record's value (`SURVEY_VISITS_BEYOND_CASE_RECORD` names a later
  visit). Equal-ranked damage lists of OUR survey records of different visits: the later inspection
  is the current position (`ITEM_POSITION_UPDATED` names an earlier visit's differing quantity);
  lists are still never merged. One person named by several records is one attendee
  (`source_documents`). The case record stores DATE OF SURVEY as the API sends it (ISO
  yyyy-mm-dd, `case_api`) and `narrative_guard.dates_in` reads no ISO: every visit date (case
  record, document survey / meeting date, attendance sentence, date of loss) is read with
  `survey_visits.dates_of`.
- **Survey dates and chronology**: every survey day prints
  ("02-10-2026, 03-10-2026 & 04-10-2026"). A survey dated BEFORE the formal
  appointment is stated in date order — never "pursuant to the instructions … vide
  email dated <later date>, we carried out …" — and no earlier instruction is
  invented.
- **Affected items** (`repo_fill.fire_affected_semantics`, at compose time): what
  was harmed or possibly harmed, never what was merely present — fire-protection
  equipment with no word of harm, and (physical-damage losses only) an item
  recorded only as installed / present / stacked, is left out and recorded in the
  provenance; a population and its subsets stay ONE line ("33 Nos. …, of which 3
  Nos. totally damaged and 9 Nos. partially damaged", never 45); "might have been
  affected / requires inspection" is printed as written. In a theft the item IS
  the loss and "kept in …" is never a reason to drop it.
- **Structured affected-item rows** (`repo_fill._fire_source_item_rows` ->
  `fire_item_rows_source`, at read time): when the printed list is the documents'
  structured list, the table is built from its rows AS EXTRACTED, never re-parsed from
  text -- one row per source entry (two entries of one name stay two; 'E. Rikshaw' is an
  item, never a list marker), the source's group headings with the verification status
  the rows carry ('Godown stock — not physically verified'; a row with neither a heading nor a
  status after a grouped one is under `affected_items.OTHER_GROUP`, never under another row's
  status), a quantity as recorded with
  its unit named once and blank when missing (never 1), a verification status never a
  specification, the condition column labelled "as recorded", another document's
  DISTINCT recorded condition of the same item joined plainly after the row's own (which
  always prints first; another document's condition whose words another already carries --
  'damaged' beside 'damaged due to windstorm' -- is dropped; which document records which
  stays on the row as `condition_sources`, never '(as recorded in ...)' in the cell), the
  same OCR / identifier / rating reconciliation as the text. A supplementary component (an
  item another document names that the chosen list lacks) comes only from a document that
  positively records the insured's OWN loss (`repo_fill.records_insured_loss`: a claim-side
  source role -- inventory and financial records included -- or a statement / site-inspection
  record such as a panchanama): a newspaper report of area damage never adds trees, crops or
  other people's roofs. A layout-only autosave of the list is not an edit; a real
  edit replaces the rows. Review issues (`affected_items.validate_rows`) are shown in the
  Builder, nothing dropped.
- **Read-time evidence** (`repo_fill.fire_read_evidence`, zero AI, idempotent, on every
  Fire read): the structured rows, statement detection, appointment evidence, the
  documents' incident locations, the claim bill's arithmetic. The case record's (API)
  values are never changed: a peril or incident site the claim documents record
  differently is kept beside it (`FACT_CONFLICT: cause of loss (peril)` / `place of loss
  (incident site)`, critical for FINAL); the place purview states both readings and leaves
  the match open, the applicable Sum Insured / excess are stated with their applicability
  to this loss open, and an address the case record copies into both fields never
  'matches the incident site'.
- **Fire-only narrative rules** (`narrative_guard.Evidence(fire_ila=True)`): a document is
  never 'not furnished' unless the case records it as requested; no 'accidental' / 'no foul
  play' conclusion no claim document records; no damage detail (charring, melting,
  deformation ...) beyond the recorded condition; 'the same day' only beside the dated
  event it compares with; our inspection never placed at an incident site the documents
  give elsewhere. Other report families are untouched by them.
- **Property (item covered) / insurable interest** with schedule items: affected
  property is related to a schedule item only through a word of its own name that
  ONE schedule item prints (`policy_particulars.match_items`); everything else is
  left for allocation and no coverage verdict is given. Insurable interest states
  only what the policy establishes (the named insured, the schedule's interests)
  and never asserts ownership; property the schedule describes as other people's
  (customers' goods, goods in trust) is named for confirmation.
- **PDF pagination**: ReportLab breaks a table only between rows, so a long
  multi-line value is several splittable rows (cut at the source's own group
  headings, <= 10 lines each) drawn as ONE cell (rules per field, not per row). The DOCX
  text rows FLOW (no `w:cantSplit`, no exact height, keep-with-next never chaining more than
  two rows -- `test_report_flexible_pagination`); the exceptions are the photo slots (exact,
  unsplittable) and the Sum Insured schedule: Word ignores keep-lines / keep-with-next inside
  a nested cell, so each schedule entry of <= 6 lines never splits across pages and a
  schedule of <= 10 lines moves whole with its SUM INSURED label (its header never ends a
  page alone); a longer schedule flows between whole entries. Word and ReportLab wrap text
  slightly differently, so their TEXT pages may differ by one; the photo pages are identical
  (`test_fire_ila_final_format` J). The DECLARATION band splits before its last row when it
  does not fit with the sign-off (`_TailTie`), never leaving its heading alone.
- **Builder autosave**: `fire_builder_fields` seeds the fingerprint of EVERY value
  it hands the Builder (derived keys and narrative sections); a value posted back
  with its own fingerprint is untouched — never an edit in front of a newer
  narrative or a corrected fact. DB-saved field overrides go through the same rule.
- **STATEMENT = TESTIMONY, contract `fire-stmt-2`** (`backend/rag/statement_fidelity.py`).
  Three questions kept apart: PRESENCE (a statement record, or a document whose own
  extraction records one: `_statement_detected`), CONTENT (COMPLETE / INCOMPLETE /
  UNACCOUNTED) and VERIFICATION (AUTO_VERIFIED -- an English statement read word for
  word from digital text / HUMAN_APPROVED / PENDING_REVIEW); a pending answer never
  removes the section. STATEMENT OF EYEWITNESS sits after Circumstances, before NEWSPAPER CUTTING /
  POLICE REPORT: the AKG introduction (`statement_fidelity.introduction`) -- "During our survey, we
  met with {attendees} and recorded the statement[ of {maker}], as per which the sequence of
  loss is quoted as under:" ONLY for persons a meeting / inspection record documents as met
  (`repo_fill.survey_attendees`: never the case record's loss contact, never anyone a mail /
  FIR names; a name from an unreliable transcription only as far as another source
  corroborates it) and 'recorded' only when the maker is one of them and the statement was
  dated on a survey day or listed as collected; else "The written statement of {maker} was
  obtained, as per which ..."; a later statement "We also recorded ..." / "... was also
  obtained ..."; the maker as the statement records them, in Latin script only
  (`maker_name_latin`: the record's Latin name, else the 'I, <name>' the English text opens
  with -- after a salutation too -- else, for a name the record holds in Devanagari, the
  capitalised words of the statement's OWN English text whose consonant skeletons match it
  word for word (`_latin_spelling`), else none); a kinship word ('Mother', `_KIN_RE`) is
  never a name and, with no possessor, no description; no pronoun guessed, no date /
  language / draft line printed; an unnamed maker -> "A written statement was obtained". The
  specific incompleteness / unreadable notes still print; the generic draft label does NOT
  (the AKG layout): the draft / pending state stays in the block, the Builder's Statement
  review and the release gate. Then the COMPLETE statement between Quote and Unquote: its own words
  when English (never a grammar fix), else a complete faithful translation; never a
  summary, never third person, [illegible] / [unclear] for the unreadable span only.
  Several makers are separate blocks (`fire_eyewitness`, `fire_eyewitness_1` ...), never
  merged; a statement on record but not transcribed keeps its section with that status;
  no statement -> no section, never an empty Quote / Unquote.
- **The full-statement path** (`repo_narrative.statement_path`): the statement
  document's OWN stored pages (OCR cache / bundle, never retrieval excerpts or another
  report) in ordered page windows; a window the provider did not complete is decomposed
  to single pages and a page still incomplete is MISSING, marked where it stands
  (`[source page N not transcribed]`), never 'ready'; segments typed body / declaration /
  heading / addressee / date / signature / letterhead (only body + declaration are
  quoted; the rest is metadata, never missing testimony); a name or date the statement
  does not print is not its maker / date; the automated checks run before the other
  sections are written. A document is a statement candidate by its own extraction, a
  testimony title (`statement_fidelity.testimony_title`: never a statement of accounts /
  stock / loss) or a first-person account. An explicit regeneration whose statement read
  fails or comes back INCOMPLETE never replaces a COMPLETE statement already on record
  (`report._keep_complete_statement`; every read names it, `STATEMENT_REGENERATION_KEPT`). `statement_fidelity.structure_findings` fails the full-statement
  contract for a duplicated or reordered segment, an untranslated segment or an English
  text far shorter than its source (a summary naming every headline fact still fails).
- **Review and release**: saving, autosaving, editing, reopening or downloading never
  approves a statement, and manual provenance is no proof. Only an explicit, attributed
  review record (`_statement_approval`, the Builder's Statement review panel, basis
  `SOURCE_COMPARED`) approves, bound to the source content hash, the transcription and
  the English text (`text_sha`, layout-only changes keep it); any of them changing
  withdraws it (`STATEMENT_SOURCE_CHANGED` when the document was replaced). A marked
  unreadable passage needs its explicit acceptance (the marker stays). A FINAL issue
  (`ReportRequest.finalize`) is refused with 409 `STATEMENT_REVIEW_REQUIRED` and the
  blockers (`STATEMENT_REVIEW_REQUIRED`, `STATEMENT_INCOMPLETE`,
  `STATEMENT_UNREADABLE_UNRESOLVED`, `STATEMENT_NOT_TRANSCRIBED`,
  `STATEMENT_SECTION_REMOVED` -- hiding or emptying the section never satisfies it,
  `STATEMENT_SOURCE_CHANGED`); the case record's own status never bypasses it. The
  statement RECORD (`fire_statement`) is derived from the source, never a Builder edit.
  Testimony is never edited by the cause guard, the measurement reconciliation, casing
  or money formatting. A statement edit marks the summaries written from the earlier
  text stale (`summaries_basis`).
- **The department is not the peril; the narrative is evidence-bound.**
  `backend/rag/narrative_guard.py` (zero AI, idempotent) checks every sentence of
  the model-written Fire sections (circumstances, nature, observations, purview cause)
  and About the Insured against the claim evidence: language of another PERIL (burnt /
  smoke for a flood -- a form's option list records nothing), an unrecorded NEGATIVE
  finding (no forced entry ...), a FIGURE not in the evidence or a TOTAL that is neither
  printed nor a same-unit sum (`sum_quantities`: unlike units never add), an unrecorded
  PHYSICAL condition (elevated, moisture penetration, segregated ...), a requested
  document stated as received (About the Insured carries no document status at all), an
  event time relabelled (typed `event_times`: occurrence / discovery / witness /
  intimation to insurer / to surveyor). An unsupported claim is cut at a trailing
  clause or its sentence removed; every kept sentence carries its support record in
  `_narrative_support` and every removal is `NARRATIVE_CLAIM_REMOVED` (surveyor-only,
  never printed). It runs at generation AND on every read (`report._guard_fire_narrative`,
  the one narrative choke point), so a saved asset is re-checked. GENERATION checks every
  family too (`repo_narrative.generate_narrative` over `narrative_guard.MODEL_PROSE_KEYS`): no
  unchecked model text is persisted. The read path guards
  EVERY report family: Engineering / Marine ILA occurrence and the FSR sections pass the
  same `narrative_guard.apply` over their own keys (before the deterministic
  composition; the Fire statement gate is Fire's own). Support is
  PROPOSITION-level: a sentence is split into atomic claims, each SUPPORTED (a passage
  records that very term / figure / event), DERIVED (a same-unit sum), ATTRIBUTED_TESTIMONY
  or UNSUPPORTED -- word overlap is never support; an unsupported claim goes with the clauses
  that depend on it. Weather, floor level / material and storage arrangement need the same
  term recorded; an intimation DATE must be the recorded one; a postal-address line records
  no loss fact. A sentence repeating an earlier section near word for word is dropped there.
- **A statement's own pages are never claim evidence** (`statement_fidelity.statement_page_map`): its
  facts reach other sections only as ATTRIBUTED testimony. A statement known to be INCOMPLETE (or removed) supports
  nothing: a sentence citing it is re-attributed to the claim document that records the fact ('As recorded in the
  joint inspection report, ...', `TESTIMONY_REATTRIBUTED`) or removed (`TESTIMONY_UNVERIFIED`), and it is dropped
  from a stated basis list. A fact the statement carries and a named document does not is re-attributed to "the
  written statement on record" (Fire).
- **Support is located** (guard `ng3`): every SUPPORTED / ATTRIBUTED_TESTIMONY claim carries source document, page and
  excerpt (`Evidence.locate`: the passage recording its date / time / figure, else the case record); none locatable
  -> `SUPPORT_INSUFFICIENT`, never an invented file. DERIVED carries `derivation` (basis, source facts, unit totals).
- **Attribution by figure (Fire ILA)**: a sentence citing the statement carries only figures the
  statement states (`narrative_guard.claim_figures`; a bill's / the case record's figure is restated
  on the ONE document holding every figure, else removed: `TESTIMONY_FIGURE_*`); a claim is credited
  to the statement or a document only with its figures (never by word share); a numeric RANGE ('5 to
  10 minutes') needs that range on record (`RANGE_UNSUPPORTED`). COMPLETE means completeness
  ESTABLISHED: an UNACCOUNTED record supports nothing, keeps its section, is labelled ('Completeness
  not established', the unclear passages) and blocks FINAL (`STATEMENT_COMPLETENESS_UNACCOUNTED`).
- **Statement facts outside the quote**: a COMPLETE statement on record (verified, or a
  draft awaiting its translation review) supports another section's clause only while it
  stays attributed ('The insured stated that ...', 'According to the written statement on
  record, ...'); the semantic lock (`narrative_guard._testimony_lock` over
  `statement_fidelity.statement_facts`) keeps its event, time, approximation, negation and
  kind of knowledge; never "we observed", never a verbatim copy; a translation review never
  makes the account true; the quotation is complete.
- **Statement-only content, figures or not** (`narrative_guard.testimony_only`, Fire ILA): a model
  clause restating what ONLY the statement records -- two or more of its fact words (not only place
  names; a godown is a warehouse) in ONE statement sentence and in no claim-document passage or
  case-record value (`CASE_RECORD_KEYS` / API provenance; never a derived note or the policy
  wording, which can quote the statement; About the Insured may also read the policy), or a clock
  time only the statement states -- rests on the statement. Statement supports nothing ->
  withheld (`TESTIMONY_ONLY_UNVERIFIED`, removal record + surveyor note); usable -> stands only
  attributed ('According to the written statement on record, ...', `TESTIMONY_ATTRIBUTED`), never
  as our observation. One shared word never decides; a figure found elsewhere never supports a time.
  The surveyor's own text is never rewritten: it is named (`NARRATIVE_EDIT_REVIEW`, `review_edits`)
  on the Builder read (saved edits, `_saved_edit_review`) and at generation (`release.narrative_edit_review`).
- **A surveyor-edited narrative section prints as typed** (the composer never re-cases it).
- **Automated statement checks** (`statement_fidelity.check`, evidence for the reviewer,
  never a verification): source coverage (every segment incl. metadata accounts for the
  source), transcription fidelity (no word the stored source text does not carry; a
  statement read from an IMAGE never passes automatically), translation fidelity (English:
  the translation IS the transcription; otherwise human review) and the structure
  findings. A failed check leaves a labelled DRAFT, still printed. Review hints
  (`statement_fidelity.review_hints`: `EQUIPMENT_RATING_AMBIGUOUS` -- a letter where a numeral
  rating belongs, 'S HP'; `PROPER_NAME_READINGS_DIFFER`; `TRANSLATION_GRAMMAR_REVIEW`) keep the
  statement PENDING_REVIEW, never auto-verified; nothing rewrites the transcription or the
  translation. The statement prompt gets other documents' readings (insured name, equipment
  ratings) as UNVERIFIED candidates to flag, never to replace testimony.
- **The schedule as printed** (`policy_particulars`, deterministic): a text layer that glues 'TotalSumInsured' is still the total row (never an insured item); a schedule printing its total only prints `FIRE_SI_TOTAL_ONLY` (with its location count), never the total as the affected property's Sum Insured; the schedule's own scope restrictions (`scope_restrictions`: 'Warranted that X are not covered') are stated in the Property purview with their applicability open; its location statement and area clause (`location_scope`) in the Place purview; its co-insurance shares (`coinsurance`, own share = the issuing insurer) as the CO-INSURANCE row; a numbered bank hypothecation list as financiers. The standard wording (and every page after its first page) is never read for these. A case-record product abbreviation ('SFSP') displays as the product's name (`expand_product`; the record keeps its value) and is no type conflict.
- **Policy content follows the contract** (`policy_particulars`): the printed total
  ('Total Sum Insured' / 'Total SI' / 'Total S.I.' with or without '(INR)', on a
  contract page only), a schedule of ONE row anchored on its own total row, the
  schedule's printed product title (`report_policy_type`), financiers + Agreed Bank
  Clause for the insurable-interest wording. A case-record (API) product that differs is
  `POLICY_TYPE_CONFLICT` in `_fact_conflicts`; case identity stays the API's.
- **Structured Sum Insured / Excess in the Builder**: `fire_si_rows` /
  `fire_excess_rows` are edited as tables of plain cells (`policy.fire_rows_editor`:
  Insured Interest / Section | Sum Insured, Excess Type / Applicability | Applicable
  Excess; add, remove, restore a held-back `_fire_candidates` row); a cell edit
  changes THAT record, every other key kept; never JSON on screen.
- **Section order** (`report.FIRE_SECTION_ORDER`, the ONE order): CLAIM DETAILS, PREAMBLE, POLICY PARTICULARS, ABOUT THE INSURED, CONSTRUCTION, CIRCUMSTANCES OF LOSS, STATEMENT OF EYEWITNESS, NEWSPAPER CUTTING / POLICE REPORT, NATURE & EXTENT, OBSERVATIONS & FINDINGS, POLICY PURVIEW, INSURED'S CLAIM, PROVISION AMOUNT, STATUS, then DECLARATION, authorized signatory and PHOTOGRAPHS. The composer sorts by it; both renderers print the model as sorted; the Builder mirrors it (the Preamble is its own Builder section `PREAMBLE` on the Claim tab; the two new fields sit in report order in `3. REPORT NARRATIVE`).
- **Final-correction rules (2026-11-21)**: two printed policy totals that disagree (a schedule row
  referring to an annexure and the annexure's own 'Total Sum Insured') print both with their basis
  ("Requires reconciliation"), a `FACT_CONFLICT: total sum insured` note, never one chosen or summed;
  an annexure's rows beside the row that refers to it are components, never added (`fire_si_counted`);
  a LIMIT line ('covered upto 10% of SI') is never a schedule item or an insured interest. A place
  reading that is an area INSIDE premises (`repo_fill.is_sublocation`) refines the case record's place,
  never another place; an UNRELIABLE transcription's one-letter misreading of a reliable document's
  reading is that reading (`FIRE_LOCATION_VARIANT`, model prose corrected, surveyor text never). An
  e-mail (own From / Sent / To header, no testimony title, no first-person account) is
  `correspondence`, never quoted as a statement. Equipment roles from the extraction
  (`repo_fill.equipment_status`) label an affected-item row only where a part supplied for the repair
  is recorded for that item -- never 'confirmed' from wording, ordinary damage lists unchanged. A DATE
  field never prints a non-date (`report.not_a_date` -> red slot + `DATE_FIELD_INVALID`, CRITICAL). A
  purchase / work order's totals are their own amount role (`_order_amounts`,
  `CLAIM_AMOUNT_RECONCILIATION`). Appendix photographs are checked (`photo_check`: duplicate /
  near-identical / damaged file), flagged, never removed. `_coverage_notes` / `_fact_conflicts` are
  server-derived: a posted or DB-saved copy never replaces them. A Builder header holding only the
  insurer's name never hides the office the evidence establishes.
- **Our survey record is a ROLE, decided by type and CONTENT** (`repo_fill.survey_record_role`:
  ours / other / unknown): a JIR / minutes / survey record, a document recording what was
  physically verified during our visit, or (no type known) a fact whose content roles carry
  MEETING_RECORD is ours; a policy / endorsement / intimation / invoice / police record /
  statement, a source carrying the contract's content and no meeting record, an OEM / repairer
  service record or another surveyor's loss advice is another party's. Only a POSITIVE
  other-party role is excluded -- from the survey site (`_fire_locations`) and from the
  survey-date comparison (`_fire_chronology_discrepancies`); an untyped / GENERAL record is
  still read and compared (a bare date never establishes attendance). A file name decides nothing.
- **A surveyor-typed Observations section prints AS TYPED** (its numbering, bullets,
  punctuation and blank lines; a `verbatim` paragraph section in both renderers); the numbered /
  visit-wise form belongs to generated points only.
- **Approved wording that states our inspection** (the PREAMBLE's 'physical inspection' / 'our
  inspection', the PROVISION sentence) is never rewritten: without a reliable survey record of
  ours it is `PHYSICAL_INSPECTION_NOT_ESTABLISHED` (CRITICAL, FINAL waits); a surveyor-typed
  section is theirs. A historical construction record is never printed as the structure at the
  date of loss; its qualifier stays internal (`CONSTRUCTION_HISTORICAL_READING_REVIEW`).
- **CONSTRUCTION / NEWSPAPER CUTTING / POLICE REPORT** (`backend/rag/fire_sections.py`): written only from LOCATED evidence -- `doc_repo.build_repo` (Fire profile) stores `_fire_section_evidence`, the construction / media / police passages of EVERY active document found by CONTENT (a policy on its schedule pages only, never its standard wording; a JIR / MOM / statement that quotes a clipping or a police record included), recomputed on every build (no re-billing); an older repo falls back to the bundle's claim documents. Each section is ONE call in the Fire narrative (`fire_construction`, `fire_newspaper_police_report`), asked only when its evidence exists, answering STRICT JSON: located facts / records, each quoting its passage, plus the prose. `fire_sections.ground` keeps a fact only on its own quote in the document and page it names (`fire_construction_facts` / `fire_newspaper_police_facts`, surveyor-only); prose prints only when at least one fact is located. A failed / unparsed section is blank and named in its record -- never a reason to discard the narrative. The guard's section rules (`narrative_guard._section_rule`, against `Evidence.section_view`: claim passages + the section's located passages, statement pages excluded): every structural term recorded; OUR observation ('during our inspection') only as our survey record records it; a feature's ABSENCE only where a record affirmatively records it (absence of evidence is not evidence of absence); a measurement with its unit and area kind (plot is never built-up); a conversion only marked 'derived'; construction only (no business, no damage); a police reference number as a police record prints it; 'registered' only for a recorded registration; never 'proves / confirms / established'; never 'no FIR' unless recorded; a news report names the insured only where its text does. The new keys are guarded LAST (a repeat is theirs to lose). Blank -> the heading with one empty, editable line, never a placeholder. No source evidence means no release item; located source passages with a blank/failed narrative require section-specific MAJOR review (CONSTRUCTION_EVIDENCE_NOT_NARRATED / MEDIA_POLICE_EVIDENCE_NOT_NARRATED), without discarding completed sibling sections. `CONSTRUCTION_EVIDENCE_DIFFERS` / `MEDIA_POLICE_DATE_DIFFERS` (MAJOR) name disagreeing readings. Existing sections' prompts are untouched; an asset written before these sections is served whole with them blank (the Builder says why); the asset marker stays `fire-n8`.
- **Builder structure prints** (`_fire_builder_structure`): a renamed field prints
  under its new label, a removed field / hidden section does not print, an added
  field prints in its section, an added section at the end of the body.
  `fire_related_policies` is a derived key like the others.
- **An incident notice is not a statement** (`statement_fidelity.statement_source_role`):
  a source with no statement title and no first-person account (a notice, a form) is
  `NOT_A_STATEMENT` -- never quoted, its pages stay claim evidence,
  `STATEMENT_SOURCE_NOT_A_STATEMENT` to the surveyor; a surveyor's own statement is
  never gated.
- **Survey site vs place of loss**: a landmark ('near ...') or an OCR variant of a word
  the place of loss carries never makes the survey site another place; a repairer's
  address elsewhere still is.
- **Interest unresolved** (§5.5): INSURABLE INTEREST names the claim documents' record
  of another party's property and that the insured's interest and the responding
  section require confirmation; PROPERTY lists the recorded covers for confirmation;
  a scanned-only formal claim figure never prints (§5.4; LOSS CLAIMED prints the case
  record's estimate). The Builder is handed the case's selected photographs, so the
  preamble on screen states photographs exactly when the report carries them.
- **Fire guard, ng6**: a proper name only as a reliable claim passage, the case record, the statement, the policy or the item table writes it (`PROPER_NAME_UNSUPPORTED`); OUR observation ('we inspected', 'exhibited', 'was evident', 'it was found that') only with a reliable survey record of ours, in EVERY Fire case (`narrative_guard.our_survey_records`, by CONTENT: a JIR / minutes of meeting by its classified type, or a claim document recording what was physically verified during our visit -- never a mail asking for a joint inspection, never an unreliable transcription, never a file name), else the whole sentence goes (`OBSERVATION_UNSUPPORTED`); one attribution, never 'According to the written statement on record, the statement records that'; the documented peril outranks the case record's display value (`perils_of`); the peril set is the SFSP named perils (impact, explosion, riot / malicious, aircraft, landslide / subsidence, missile; oil leakage is not water damage) and a case-record peril the claim documents contradict is `FACT_CONFLICT: cause of loss (peril)`; the loss brief and the narrative facts label the case record's cause a display value beside the documented mechanism (`_fire_documented_cause`) and the case record's loss contact as never an attendee.
- **Narrative guard sentence rules** (`narrative_guard.VERSION` ng4): sentences come
  from ONE abbreviation-safe splitter (`report_text.split_sentences`: 'No.' before a
  value, 'Ltd.', 'M/s.', 'Rs.', initials never end a sentence -- a split there printed
  fragments; a quantity's 'Nos.' after a number may);
  a postal-address LINE is never a fact passage, an OCR paragraph holding an address
  still is; 'were not provided' / 'would be provided' is non-receipt; a sentence
  whose referent the guard removed goes with it and a fragment never prints; a claim
  attributed to a document that does not record it names the one that does
  (`ATTRIBUTION_CORRECTED`); identifiers, event dates and scanned-only amounts follow
  §5.4.
- **The evidence package** (`backend/rag/fire_evidence.py`, zero AI): every Fire prose prompt
  (circumstances, nature, observations, purview cause) gets `render(package(...), key)` --
  the chronology (each dated / timed event under its own name with its source: case record,
  claim documents, labelled event times, the appointing mail's own date, the statement's
  date), the statements (maker, content, verification, what they may support), OUR survey
  record and its reliability (no record = no observation of ours), the inventory (the
  printed list as extracted, ours vs reported) and other documents' damage (attributed,
  never merged), the mechanism as recorded (the case record's cause a display value), the
  policy terms, the unresolved conflicts -- each source named by its KIND, a file name
  only as a `file '...'` provenance tag -- and its SECTION RESPONSIBILITY
  (`fire_evidence.RESPONSIBILITY`, one text the prompts and the check share). The read
  path stores it as `_fire_evidence_package` (the Builder's surveyor view); it and the
  findings are a digest, never a source a claim is located in (`evidence_for`).
- **Cross-section consistency** (`fire_evidence.check`, on the report AS COMPOSED, inside
  `compose_fire_ila` -> `_narrative_consistency`; named, never rewritten): a capacity /
  identifier read differently across sections (a disputed rating is a recorded conflict,
  not a finding); a Nature component no table row carries and no attribution sources; a
  component another claim document records as damaged missing from the table (an
  inflection is the same row, a solar panel is a solar module; only a document recording the
  insured's OWN loss counts, `repo_fill.records_insured_loss` -- a newspaper's area damage
  never); our observation with no survey record of ours; a sentence
  resting only on a REPORTED account (its located support and the documents whose own text
  records it -- `_narrative_support` `recorded_docs`) stated unattributed; a schedule
  restriction / an applicable exclusion the purview never addresses; an occurrence dated
  off the date of loss (a document's own 'dated' date and a disputed date excluded) or a
  quantity differing from the table; the dated incident retold outside Circumstances (never
  a replacement or a document dated that day), the table re-listed (>= 4 rows) in a section;
  REPLACEMENT equipment (a unit installed in place of the damaged one) stated with its own
  rating (`REPLACEMENT_REFERENCE`) or listed as an affected item (`REPLACEMENT_IN_TABLE`); an
  intimation / survey / appointment sentence given another event's date
  (`DATE_ROLE_MISMATCH`); the occurrence placed at the survey site (`LOCATION_MERGED`); a
  figure stated under another amount role -- estimate / formal claim / reserve / sum insured
  (`MONEY_ROLE_MISMATCH`); an item the record lists as not physically verified stated as
  observed (`VERIFICATION_STATUS_CONFLICT`); a damaged source row the untouched table no
  longer prints (`AFFECTED_ROW_DROPPED`); a person named as met / as a statement's maker that
  no meeting record or statement names (`PERSON_UNSUPPORTED`); a case-record display value
  the report does not print (`API_DISPLAY_CHANGED`); a quotation that differs from its
  statement record (`QUOTATION_ALTERED`). Every finding carries its SEVERITY, category, the
  exact sentence, the values that disagree, the evidence (document label / page) and the
  surveyor's action (`fire_evidence._RULES`). One '; '-free `NARRATIVE_CONSISTENCY` surveyor
  note each in the Builder hand-over's `_coverage_notes`, the generation's
  `release.narrative_consistency`; never printed. Headings / fragments are no claim.
- **The release review** (`evidence_reconcile.release_items` / `confirmation_status(review=)`,
  `report._release_review` at generation, `fire_review_items` on the Builder's read): every
  narrative finding and every `NARRATIVE_EDIT_REVIEW` point of the surveyor's own text is an
  item with a stable id (`finding_id`: code + section + the sentence's words and figures +
  values, a sentence-less finding bound to its section's text, AND the evidence revision
  `source_revision|narrative_asset` -- a changed sentence, changed evidence or a new
  narrative is a new item; a presentation pass is not). CRITICAL (unsupported observation /
  cause, identity, policy term, amount role, case-record display, quotation, persons,
  replacement in the table) blocks a FINAL issue until the text is corrected or the
  surveyor's attributed, evidence-linked record (the SAME `_conflict_confirmations` record:
  basis, note naming the document / page or the reason, who, when) supports it -- 'the text
  stands as written' never resolves one; MAJOR needs a documented review (any basis); MINOR
  never blocks. A draft is issued as `DRAFT_NARRATIVE_REVIEW_PENDING`; a FINAL issue with an
  open item is refused with 409 `NARRATIVE_REVIEW_REQUIRED` (after the conflict and statement
  gates, before anything is written). Statement blockers are listed but resolved only by the
  statement review. Opening, saving or autosaving the Builder never writes a record.
- **One controlled AI correction** (`report.revise_fire_narrative`, `POST
  /report/prefetch/{sid}/narrative/revise`): OFF unless `FIRE_NARRATIVE_REVISION_ENABLED=true`;
  only on the surveyor's explicit, named authorisation; only a model-written section with a
  CRITICAL / MAJOR finding (never the statement, never a section the surveyor saved); one
  attempt per section text (`_narrative_revisions` in the asset, under the narrative lock);
  refused before any call when the estimate (`router.task_model` + `estimate_token_cost`)
  exceeds `min(request cap, FIRE_NARRATIVE_REVISION_MAX_USD)`; ONE deep call ledgered as
  `narrative_revision`; the reply is KEPT only when the read-path guard cuts nothing and no
  critical / major finding remains in the section or appears in another -- else the original
  stays and the surveyor reviews. The replaced text is a superseded copy (never an edit).
- **Narrative verification**: a kept sentence that names its source carries
  `claimed_source` beside `recorded_in` (the documents whose own text records its terms and
  figures -- a term-level check, never proof of meaning) and `located_in`; a surveyor's own
  section is reviewed by the WHOLE guard on a copy (every removal / trim / attribution
  reason becomes `NARRATIVE_EDIT_REVIEW`), the typed text never changed.
- **The narrative is organised around the FACTS, never around documents (Fire ILA)**: the
  prompts (`repo_narrative._FIRE_EVIDENCE_RULE` COMPOSITION / CONFLICTS / CORROBORATION / NO
  REPETITION, `fire_evidence.RESPONSIBILITY`) give each section its own job (Circumstances:
  the chronology, peril, consequences and later actions; Nature & Extent: every damaged
  component, quantity, condition and its verification status; Observations: our findings,
  verified vs reported, equipment status, limitations, pending verification; Cause: the
  reasons, never a tour of the documents), ask for one connected account in plain surveyor
  English, attribute a reported fact to the PERSON who reported it ('the insured reported',
  'as informed by ...'), and keep source differences in the release review. The composed
  report names what slips through, one finding per sentence: a sentence organised around a
  claim document's name ('As per JIR', 'the minutes of meeting state', 'as recorded in the
  joint inspection report', 'a claim document states') is `DOCUMENT_REFERENCE` (MINOR -- it
  may be the one indispensable reference: a contractual term, a formal procedural act, a
  material evidentiary limitation), two or more in a section `ROUTINE_DOCUMENT_ATTRIBUTION`
  (MAJOR); a comparison of documents / records / transcriptions `DOCUMENT_COMPARISON_LEAKAGE`
  (MAJOR) (`fire_evidence._DOC_LED_RE` / `_DOC_COMPARE_RE`; a policy wording quoted is never
  one). The composer's own sentences follow the same rule (the place purview states both
  readings of the place in plain words, never 'the case record ... while the claim documents
  ...'; the occupancy purview says what is REPORTED, never 'as per the available documents';
  a statement whose maker is unnamed is introduced without a note about it). The
  guard removes the same finding in other words (`narrative_guard._drop_restated_points`, Fire
  only): a point whose figures and >= 85% of whose content words another point of the section
  or an earlier section states, WITH THE SAME STATUS words (observed / inspected / verified /
  reported / not / pending ...) -- the fuller of two stays, a negation or an observation of a
  reported fact is never a repeat, a section never loses its last point; the removal is a
  `SECTION_REPEAT` record, never a surveyor note.
- **A file name is never evidence (Fire ILA, 10B)**: under build_repo's Fire profile a
  document's type is its CONTENT's alone (`doc_repo.classify_document(content_only=True)`:
  its own title / mail header block / structure first, then content patterns; a tie by the
  fixed signal order, no signal = GENERAL) -- the same document under any name gets the
  same type, facts and report; `filename_type_hint` is provenance only; the Fire extraction
  question says the name is no evidence. Every other family keeps the original
  name-assisted classifier (`_classify_with_name`) and question byte-for-byte. Under the
  Fire profile a document already extracted keeps the type it was extracted under (its
  bundle header and every saved narrative's source revision unchanged; a re-extraction
  re-types it); a disagreement between the type, the content reading and the name is
  `repo["_doc_type_review"]` -> one `DOCUMENT_TYPE_REVIEW` surveyor note each (the name is
  never rewritten). The Fire legacy page selectors (survey particulars, survey pages, JIR
  regex fields, appointing official, affected item) ask the content
  (`report_prefetch._legacy_kind` over `_doc_kinds`), and so does the legacy insured-address
  fill; every other family keeps its file-name keywords. The legacy INSURER-address fill keeps
  its file-name page selection for every family (its value is appended to the case record's
  name and hashed into every saved narrative's source revision) but decides nothing a Fire ILA
  prints: `party_resolver.apply(fire=True)` adds the insurer offices each document's own text
  LABELS (`office_candidates`: registered / issuing / correspondence, a label only with its own
  separator, a letterhead) and prints only an address the documents' content supports, by
  authority (issuing, then plausible, a registered office only alone; two that differ are
  `INSURER_ADDRESS_CONFLICT`), never the held legacy wording; none supported prints none. A
  Fire attribution names a document by its content label first (the name only a candidate
  hint, the claim checked against the document's TEXT); the rating-conflict line names each
  document by its kind; the Fire prose prompts say a name is no evidence and an insured's
  account is what the insured reported.
- **Upload order and file names never pick a value (Fire ILA)**: `doc_repo.build_repo` (Fire
  profile) orders `documents` -- so every first-wins reader of `by_field` -- by CONTENT
  (`src_hash`; a name breaks a tie only between identical copies); the narrative bundle keeps
  its own order, so no saved narrative goes stale. Explicit tie-breaks use
  `repo_fill.content_key`, never a name: schedule order, stock / claimed-contents lists,
  statement makers (`fire_statement_by` names every maker), survey attendees, statement
  detection. Equal-authority readings that DISAGREE are named, never chosen silently: two
  formal claim figures (`claim_figure_readings`) -> the formal claim "Requires confirmation" +
  `FACT_CONFLICT: formal claim amount` (critical); several appointing mails -> the earliest
  is cited and `APPOINTMENT_DATE_DIFFERS` names them all; two equally ranked damage lists ->
  the one with more damaged rows, then content order, and `AFFECTED_LIST_TIE`. A stored
  report's own list (its `AFFECTED_ITEMS_STRUCTURED_KEY` marker) stays its list until the
  report is prepared again (`pick_loss_item_list(prefer_source=)`). Proven on the real path
  under honest, misleading and reversed names (`test_fire_ila_release_hardening` F8).
- **The report reads in English (Fire ILA, check 13, `fire_evidence.language_check`)**, whatever
  the documents' language; nothing here translates or rewrites, and fluency is never proof of a
  translation. Over the report AS COMPOSED (inside `compose_fire_ila`, the SAME release review,
  ids and FINAL gate as §6.7's findings): a printed passage in a source script
  `UNTRANSLATED_TEXT` (CRITICAL; an affected-items row = ONE item naming every cell); a name /
  term / numeral left in one inside English `SOURCE_SCRIPT_TERM` (MAJOR: the established English
  spelling, never a guessed one); Hindi written in Latin letters `TRANSLITERATED_TEXT` (MAJOR;
  a transliterated single term -- godown, kirana -- is none); what the English backstop dropped
  from a printed value `UNTRANSLATED_TEXT_OMITTED` (MAJOR; a gloss `SOURCE_GLOSS_OMITTED`, MINOR)
  -- model text, the surveyor's own typed text, a custom field and a policy condition alike.
  Latin identifiers and the quotation are never findings. Each item shows the text, the field
  and the stored source reading (`_source_of`: three source words in a row, never two common
  ones -- else 'no stored source reading'), and its `scope` binds the id to the exact text
  (`finding_id` reads Latin letters only). The drop is captured where it happens: the Fire
  formatting pass `report._fire_fmt` (Builder hand-over, the Builder's review read, generation)
  records it under `_english_removed` ({key: {fp, pieces}}) -- SERVER-ONLY (never handed to the
  client, a posted copy ignored by `_apply_builder_edits`), carried by `_saved_narrative` beside
  `_narrative_removed` and retired when its value changes (`fp`); the same pass normalises a JSON
  record carrying another script cell by cell (it broke the guard's `_narrative_support` and the
  attendees). Other families' `_apply_fmt` is unchanged. **Affected items**: a list printed in
  Hindi is extracted with English cells plus `source_text` (the row as printed),
  `translation_uncertain` (Fire extraction question); `_fire_source_item_rows` keeps them with
  `source_english` (the English BEFORE reconciliation) -- internal, never printed. A figure the
  reading prints that the English row lacks `TRANSLATION_FIGURE_MISSING` (CRITICAL), one it adds
  `TRANSLATION_FIGURE_ADDED` (MAJOR; a number word one-ten is no addition), uncertain words
  `TRANSLATION_UNCERTAIN` (MAJOR); an untranslated cell is never `[unclear]`
  (`condition_unrecognised`); rows recorded in another language that no damage linkage could be
  read for are withheld (`property_evidence` reason `CONDITION_UNTRANSLATED`, relationship
  unchanged) AND named per document (`repo_fill.untranslated_item_rows` ->
  `_untranslated_item_rows` -> `UNTRANSLATED_ROWS_WITHHELD`, MAJOR). The Builder's table JSON is
  never run through the backstop as one line (`edited()` / `_fire_fp` read it cell by cell,
  `_gc_payload`): a table carrying Hindi used to become '' and every edit of it was lost.
  **Statement**: the quotation is the statement review's -- English text still carrying
  source-script words is a structure finding (`UNTRANSLATED_IN_ENGLISH`, page named; an
  'English' statement carrying Hindi is never AUTO_VERIFIED) and the blocker
  `STATEMENT_UNTRANSLATED_TEXT`, cleared only by the explicit approval of that exact text (a name
  whose English spelling the documents never give) or a translation; the prompts give a name the
  documents' English spelling, else a transliteration of a clearly legible one, else the name as
  written -- never a guessed spelling.

### 6.8 Fire FSR — the Bajaj General template (Cyclone-Arnab format)

Department Fire, report type FSR, sub-type `fire_fsr.TEMPLATE_ID`. `backend/rag/fire_fsr.py`
(`compose`, zero AI) builds the ONE model (`report["fire_fsr"]`) that both renderers
(`fire_fsr_render`) print and the Builder shows (SCREEN == REPORT).

- **A Fire FSR is a NAMED TEMPLATE, chosen explicitly.** The template module owns the insurer's
  name (`fire_fsr.INSURER`, printed by THIS template only, never an API / policy value) and its
  layout; the shared schema names the template only by its id. Any other Fire FSR sub-type is
  refused (422 `REPORT_PROFILE_UNSUPPORTED`; the GET answers `status: unsupported`) -- no Fire
  FSR borrows a layout. The Builder setup offers the template as an explicit choice, never
  preselected, and is not ready without it.
- **The layout IS the reference template**: `backend/data/templates/bajaj_fire_fsr.docx` (a byte
  copy of `Cyclone-Arnab.docx`; the one `.gitignore` exception for a .docx) is filled by
  `render_docx` -- every value cell overwritten, tables grown by cloning a template row, none of
  the template's sample text ever printed; `render_pdf` draws the same rows, spans, shading and
  banners (the template's own media) with ReportLab. ONE column grid for both (`fire_fsr_render._GRID`,
  written into the template's own by `_apply_grid`): the RS cell under 'Underinsurance' takes width from
  its '%' cell and never wraps a figure (Word: `noWrap`) -- an amount in crores stays on one line. `{User Need to Fill It}` (`USER_FILL`)
  prints red in both.
- **Survey Report Date** is the generation date in India's time (`issue_date()`), fixed in the
  saved revision (`report["issue_date"]`): a saved report re-renders with its own date.
- **Values**: claim no., dates of loss / intimation, policy no. / type / period, insured follow API
  DISPLAY PRECEDENCE as in the Fire ILA. Insured's Claimed Amount is the case record's estimated loss
  (`md_intimated_loss`); a different formal claim on record is `FSR_CLAIM_AMOUNT_DIFFERS`, never
  printed in its place. Date of Surveyor Appointment is the case record's (API) survey date
  (`api_value(date_of_survey)`), never a document's date or the case record's intimation date; none
  -> the slot. Surveyor Contact Person / Contact Number are the SURVEYOR's: the template's standard
  values (`CONTACT_PERSON`, `CONTACT_NUMBER`), never the insured's loss contact.
- **Bank** (`bank_evidence`, stored by `doc_repo` on every Fire build as `_fsr_bank_evidence`, no
  re-billing, outside `source_revision`; an existing case gets it by a Re-Extract): every page read
  through the markup flattener (`_flatten_markup`: a label and its value in two table cells, or
  split by a `<br/>`, are one run). ACCOUNT readings: LABELLED account numbers only (a qualifier
  '(as appearing in the cheque book)', 'AC No', one digit per table cell), exact digit strings
  (leading zeros); a cheque number, MICR, IFSC or customer id is never an account. Kinds by CONTENT:
  a bank-details FORM (labelled bank name beside its other bank labels -- its 'attach a cancelled
  cheque' instruction never makes it a cheque), a cheque (cancelled, or a LEAF: PAY ... RUPEES with a
  leaf's marks), a bank certificate, an account statement, a bank's LOAN document (sanction / renewal);
  a POLICY schedule (`looks_like_schedule`) is read for its FINANCIER entries alone -- a document the
  classifier typed POLICY that is not schedule-like (a sanction letter) is read by its content; an
  invoice's payee is never the insured's. `bank_choice`: one account -> it; several -> the insured's
  unique one; otherwise `FSR_BANK_ACCOUNT_CONFLICT` and the slot; the chosen account's bank name /
  branch / holder come from EVERY document printing that number (the most authoritative first).
  **CC Limit / Loan amount** (`loan_limit`): the credit-facility limit a bank document prints for the
  selected account (the first figure of the facility's row: the existing / sanctioned limit; never a
  security value or prose), 'Rs. X (Cash Credit)'; two limits for one facility ->
  `FSR_CC_LIMIT_CONFLICT` and the slot. **Hypothecation Clause** (`hypothecation`): '<Bank>, <Branch>;
  loan A/c <account(s)>' from the PRIMARY policy's financier entry (a related policy's never; one list
  read twice, cut by a line break, is one entry), else the selected account when a bank document
  prints a credit facility on it, else the slot. No branch from a lookup.
- **Place of loss / PIN / risk location**: the case record's place, COMPLETED by a claim document's
  fuller reading of the same place (no conflicting PIN / plot); a different place never prints
  over it (`FSR_LOSS_ADDRESS_CONFLICT`, naming the address actually printed). An address written mostly
  in lower case prints a capital on each lower-case word (`_addr`; a shouting one keeps the natural title
  case, a word with a capital is kept). PIN: the printed place's own (of several 6-digit readings --
  a split plot number reads like one -- the ONE the risk location of the same place also prints),
  else the risk location's only when it is the same premises (`FSR_PIN_UNRESOLVED`). Risk Location: the policy's insured
  premises, never an insurer office (`FSR_RISK_LOCATION_REVIEW`). Occupancy is the policy's when it
  names the occupancy; a policy occupancy naming only a tariff CLASS (`generic_occupancy`: '<class> -
  Others', 'Others', 'Other <class>', '... otherwise not provided for', 'Miscellaneous') prints the
  insured's business as the documents state it (`insured_business`: the semantic record's short
  phrase, else what About the Insured / Nature of Business say the insured is engaged in / operates),
  named `FSR_OCCUPANCY_GENERIC`; with no business on record the policy's wording stays. Nature of
  Business is its own evidence-led section (`fsr_nature_of_business`).
- **Section-wise Sum Insured**: every scheduled row of `_fire_property_schedule`, hierarchy and
  headings kept, a sub-limit labelled and never added; the total is the policy's printed total
  first (`FSR_SI_TOTAL_MISMATCH` when the rows disagree). The 'If any Remark' column is a
  PRESENTATION join (`damage_remarks`): each affected-item row's recorded condition goes to the
  ONE scheduled category its head noun names (`item_category`); an item fitting none or several
  is `FSR_SI_REMARK_UNMAPPED`, never forced. It is never a coverage decision and never written
  back into a policy fact; Policy Engine v1 is untouched.
- **Narrative**: the report-type asset `FSR` (marker `bfsr-n2`, depth
  `repo_narrative.FIRE_FSR_DEPTH`) writes the Fire narrative keys (circumstances, nature &
  extent, the semantic record, the statement) with its OWN prompts, plus
  `fsr_nature_of_business` and `fsr_water_level` -- never a Cause of Loss (the template's standard
  sentence: no model call writes it). Circumstances is plain, everyday English and OPENS with the
  recorded water height: 'It was reported that the water level in and around the premises reached
  approximately <N> <unit>, resulting in <what was lost>' (the prompt asks; `fire_fsr.with_water_opening`
  guarantees it from the water section's grounded reading -- the model's own sentence moves to the
  front, else the standard opening is prepended -- before the guard checks it). It is written through
  the Fire evidence package
  (`render(..., fsr=True)`, `RESPONSIBILITY_FSR`: no Observations section, visit-wise findings in
  Nature & Extent), the full Fire guard (`narrative_guard.FIRE_FSR_GUARD_ORDER`) and the Fire
  consistency check over its own sections (`release.narrative_consistency`, surveyor-only). The
  statement is transcribed, never printed: its facts reach Circumstances only attributed. Every
  Fire ILA prompt stays byte-identical. An affected item (its head noun) or a recorded quantity the Nature &
  Extent never states is `FSR_NATURE_EXTENT_INCOMPLETE` (`nature_extent_gaps`, surveyor-only, the text never
  rewritten).
- **Water level** is a located-evidence section (`fire_sections` topic `water`; never a policy
  page): a value only as a record states it (measurement, unit, place, who and when), a
  conversion marked derived, never 'Nil', never from photographs; nothing located -> blank. A reading
  is grounded on its OWN value on its quote's page; the attributes that place it (date, time,
  location, area: `fire_sections.CONTEXT`) may stand elsewhere in the same document (a survey date on
  the report's first page), and one the document never prints is blanked and named
  (`context_dropped`) -- never a reason to reject the reading. The Fire ILA's sections ground every
  value on the quote's page.
- **The template's standard wording** (derived rows, `DERIVED_KEYS`: untouched they follow the facts
  their variables read, `_fire_seed`; edited they print as typed): Cause of Loss `CAUSE_TEXT`; Our
  comment on Liability `LIABILITY_TEXT` -- the documented peril (`peril_phrase` over
  `narrative_guard.perils_of`: flood 'water inundation', the storm family's recorded word), ' during
  the policy period' only when the date of loss lies inside the printed period (else the slot +
  `FSR_POLICY_PERIOD_REVIEW`), the ONE excess provision the policy decision found applicable
  (`applicable_excess` over `fire_excess_rows`: a fixed 'Rs. X', a percentage clause as printed;
  several -> the slot + `FSR_EXCESS_WHICH`); Dead Stock `DEAD_STOCK_TEXT` with the SURVEYOR's own
  percentage (`bfsr_dead_stock_pct`; never the policy excess percentage -- separate deductions; none
  -> the slot), 'has been considered' with no Adjustment of Loss row carrying it named
  (`FSR_DEAD_STOCK_NOT_IN_ADJUSTMENT`), 'Not applicable.' when the affected property is known and
  holds no stock (`stock_involved`); Remark on Overall Survey (`overall_remark`, two paragraphs): each
  conclusion only as the surveyor's own records establish it -- 'found covered ... admissible' only on
  `bfsr_coverage_confirmed` 'Confirmed' WITH `bfsr_coverage_basis` (else 'reported to be <peril>' +
  the slot, `FSR_COVERAGE_UNCONFIRMED`), the Net Adjusted Loss as entered (never computed), 'shared
  ... via mail on' only with `bfsr_assessment_shared_date` not after the report date
  (`FSR_CONSENT_DATE_FUTURE`), 'given their consent' only with `bfsr_insured_consent` 'Received' ('Not
  received' -> awaited; not recorded -> the slot; consent without a shared date
  `FSR_CONSENT_UNSUPPORTED`); the Builder's radios start at the choice that asserts nothing; a typed
  remark prints as typed. The sign-off 'For : ' `SURVEYOR_NAME`. A documented peril other than flood /
  storm names the cyclone-flood Cause of Loss for review (`FSR_STANDARD_TEXT_REVIEW`). Every slot left
  inside the wording is a FINAL blocker.
- **The surveyor's part** (`MANUAL_KEYS`: report received date, salvage, Value at Risk, adequacy,
  endorsements, Adjustment of Loss + net, the voucher's settlement amount and property, the dead-stock
  percentage and the coverage / shared-date / consent records) is never
  derived, never AI, never overwritten by a Re-Extract; the adjustment table's headings are editable
  (the template's placeholder heading starts blank). A SAVED Builder value that is only the autosave
  of an EARLIER composition (equal to its own saved `_fire_seed` fingerprint while today's composition
  hands another) shows today's value with today's seed (`fire_fsr.stale_autosaves` ->
  `narrative_superseded_keys`), never a surveyor edit.
- **Enclosures** are derived from printed facts' provenance and located narrative support, never
  from the upload inventory. Content supplies professional names (`document_kind`: the document's own
  title line, its classification, then an OCR heading below a letterhead, then its content roles);
  internal source filenames remain linked. Copies group once, distinct dates/quantities and later pages prevent false duplicates.
  An edited list retains its order, names, additions and deletions (including blank or Nil);
  Re-Extract adds a newly relied-upon kind under the recorded merge basis and names it for review.
- **Claim Discharge cum Satisfaction Voucher**: the template's own last page, printed at the end of
  every report unless the surveyor leaves it out (`bfsr_voucher_print` 'No'), prefilled with the claim
  and policy numbers and the date of loss; the settlement amount and the property are the
  surveyor's; no signature, seal or acceptance is ever filled. It is the report's OWN last page in both
  files (DOCX `pageBreakBefore` on its tear line, PDF `PageBreak`), never sharing the signatory page.
- **The insurer this format prints vs the policy's own** (`insurer_check`): the case record's and the
  primary policy documents' insurer readings (`_party_candidates`, the policy particulars; a related
  policy never) are compared against the template's legal name and its recorded former
  Bajaj Allianz General Insurance Company Limited name. Shared branding alone never matches
  a life insurer, broker or other entity.
  Another insurer -> ONE critical `FACT_CONFLICT: insurer (report format / policy)` note, joined to
  the generation's release gate from the server's own copy before any edit (a posted copy never
  clears it) and to the Builder's material conflicts; a FINAL issue waits for the surveyor's
  affirmative, documented, attributed confirmation of this insurer; acknowledging an unresolved
  mismatch never opens this gate. No reading -> `FSR_INSURER_UNCONFIRMED`, also blocking FINAL
  from the server's evidence even if a Builder post supplies an insurer. The GET read carries
  `fsr_insurer` (top level, never a field) for the Builder's warning.
- **The AKG stamp prints on EVERY issue** (2026-11-03 correction): the template's stamp artwork
  (`fire_fsr_render.STAMP_MEDIA`) is part of the standard presentation -- once, beside the two
  signatory lines, in every DRAFT and FINAL, DOCX and PDF (`model["seal"]` / `release.seal_applied`
  always true). It never changes the release state and never approves an open entry: a FINAL issue
  still needs `release_blockers` empty (every red slot, the Value at Risk total, the four adequacy
  cells, the Net Adjusted Loss and >= 1 enclosure filled; 'Nil' / 'Not applicable' count) and the
  insurer gate; a FINAL request with blockers is refused with 409 `FSR_FINAL_INCOMPLETE`
  (`fsr_blockers`) before anything is written; a draft records them (`release.fsr_blockers`,
  `DRAFT_ASSESSMENT_INCOMPLETE` / `DRAFT_UNRESOLVED_CONFLICTS`). The Builder holds FINAL back while
  the latest preview lists blockers. The voucher is never stamped.
  The sign-off row cannot split; the artwork is anchored in Authorised Signatory with the
  reference geometry re-expressed against that paragraph. PDF uses matching offsets beside
  both signatory/company lines, never over text or the footer.
- `FSR_` notes are surveyor-only (`_coverage_notes`), never printed.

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
  pipeline and the chat pipeline make this decision the same way. The prefetch
  records, per page, how it was READ (`report_prefetch._PAGE_KINDS` ->
  `repo["_page_kinds"]`): `digital` only for a non-scan page the engine took from
  its own text layer (`plumber(`), and for DOCX / XLSX / TXT; everything else
  `ocr`. The verification rule of §5.4 reads it; it belongs to the run and is
  not persisted.
- **The OCR cache is keyed by CONTENT**, not by path, so re-uploading a corrected
  document under the same name cannot serve the old text.
- **A page index is a promise.** Cloud OCR reads a long PDF as several ≤10-page
  jobs whose results are CONCATENATED, so position *i* of the joined list is
  taken to be source page *i*. A job that returns fewer texts than the pages it
  was given shifts every page after it, for the rest of the document, silently —
  wrong page citations, wrong page attribution in extraction windows, one page's
  OCR filed under another. `sarvam_ocr._align_to_pages` forces one slot per
  source page per chunk. Sarvam's md output returns a multi-page job as ONE
  text with a `---` thematic-break line between pages; when splitting there
  yields EXACTLY one part per page, that is the alignment. Otherwise it is
  AMBIGUOUS: nothing dropped (padded / surplus folded into the last slot) and
  the pages are marked — engine method `sarvam_unaligned`, surveyor note
  `OCR_PAGE_ALIGNMENT_UNCERTAIN` — never presented as a known page number. An
  old padded Sarvam cache entry is re-split on read, free.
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
narrative is not printed, a report-type narrative run with an uncompleted job is never
marked finished (§6.4) and the prefetch names a common section it could not write
(`NARRATIVE_GENERATION_FAILED`); incomplete cleaned OCR never replaces the source;
incomplete table formatting keeps the raw table; a field the model never reached
is MISSING, not empty; an unrecoverable unit is reported to the surveyor.

Retry bound for one logical unit: HTTP retries up to `OPENAI_MAX_RETRIES` (the
truncation retry CONSUMES one of them rather than adding a fourth), then
decomposition (not a retry), then at most ONE larger-budget retry and only on the
first window of a document. Nothing multiplies across a case. Decomposition is for an answer
that did not complete: a call refused for a router.UNAVAILABLE_KINDS reason (the spending limit,
authentication, the provider quota -- a quota refusal is never retried either) is not decomposed;
the unit stays incomplete and named with its cause until the explicit Re-Extract.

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
- **The read timeout is request-aware and bounded (H2)**: `router.read_timeout(output_tokens, base)` — the
  provider's base (`ANTHROPIC_TIMEOUT` 120, `OPENAI_TIMEOUT` 180) or, when larger, `LLM_TIMEOUT_OVERHEAD_SEC` + the
  request's own output allowance at `LLM_MIN_OUTPUT_TOKENS_PER_SEC`, capped at `LLM_MAX_READ_TIMEOUT_SEC`. A flat
  120 s timed out a legitimate P8 deep read near its 12,000-token allowance and had it re-issued. Retry counts are
  unchanged: never raise a timeout or a retry count blindly.
- **Every outbound provider attempt leaves a ledger outcome (H3)**: a failed attempt without a usage block is a
  row with `usage_status: unavailable`, `cost_status: unknown` and NULL tokens / cost — never 0 — plus status,
  attempt, error class, HTTP status, elapsed and timeout; never a message text, header or key. A malformed body
  after an HTTP success records the usage the provider reported. Readers count unknown attempts APART.
- **A comparison runs under an explicit engine (H4)**: `tools/policy_engine_pin.py` `pinned_engine(version)`;
  never rely on the `POLICY_ENGINE` default in a v1 / v2 comparison.
- **Every provider call must be attributable to its case.** `case_scope` rides a
  thread-local, and a POOL WORKER starts with an empty one: the policy-structure
  window calls and every OCR-cleanup call were recorded against no case at all,
  so the per-case ledger reported roughly half of what a case actually spent.
  `router.get_case()` now falls back to the single open case when the
  thread-local is empty — and to NOTHING when two cases are open, so
  attribution can never cross cases. A fan-out that wants its own operation
  name still re-enters `case_scope` (the policy-structure pool does). Every
  case-scoped ENTRY POINT opens a scope: the prefetch, ingestion
  (`ingest`, `ingest_background`), the on-demand report narrative
  (`report_narrative`, in `_ensure_report_type_narrative` and
  `_generate_report_impl`) and chat (`chat`). A call with no establishable
  case is NOT dropped: it is written to the `_system` ledger with
  `attribution: "unattributed"`, and `/api/llm/stats.by_attribution` splits
  the process total into `attributed` + `unattributed`, call for call.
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
  prefetch. The lock is per (case, DEPARTMENT): the upload-time prefetch therefore
  runs the department the case's own claim record names (`upload.case_report_profile`:
  API claim type FIRE -> Fire ILA, MARINE* -> Marine cargo ILA, ENGINEERING* ->
  Engineering ILA) — an Engineering prefetch of a Fire case was a whole billed run
  beside the Builder's own Fire run, each extracting the same documents (every policy
  document P8-read twice). A claim type no format covers (MISC. ...) or none is
  `CONFIRMATION_REQUIRED` (`upload.report_profile_state`): nothing billed runs at
  upload, the Builder warns (`GET /report/profile/{sid}`, a read) and the surveyor
  chooses -- a template never frames a loss it does not fit.
- **No silent Engineering at the API.** A request that names no department takes the format
  the case record names (`report.resolve_report_profile` over `upload.report_profile_state`);
  none -> HTTP 409 `REPORT_PROFILE_CONFIRMATION_REQUIRED` before any read, run or job (the GET
  answers `status: confirmation_required`), and `precompute_report_assets` with no department
  runs nothing. A named department is used as named (an explicit Engineering client keeps its
  Solar sub-type default).
- **A read never pays.** `GET /report/prefetch/{sid}` never generates (§6.4); only
  an explicit POST does, once, behind the completion marker. `/api/health`
  (`derived_version.engine_status`) states the policy engine mode THIS process
  runs, the reader / mapping versions, the v2 suffix, the derived stamp and the
  cloud provider — never a key; every prefetch slot and generated report records
  the same (`engine`, `generation_meta`, never printed).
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
- Budget guard: `CLAUDE_BUDGET_USD` against `storage/credit_spend.json` (cumulative across
  every case since the file was reset; read at import -- an `.env` change needs a backend
  restart). Reset = top up, raise the limit, delete that file. A blocked call returns `""`
  BEFORE transport (no request, no ledger row). Every attempt reserves its worst case first
  (`admit_spend`); one that ALONE fits waits (bounded by `LLM_MAX_READ_TIMEOUT_SEC`) for the
  reservations in flight to settle instead of being refused -- near the limit an immediate
  refusal failed most of a concurrent fan-out with headroom to spare; one that alone could pass
  the limit is refused at once. Nothing is ever admitted past the limit.
  `CLAUDE_BUDGET_USD=unlimited` (or none / off / disabled; `router.parse_budget`) removes ONLY this
  internal cap: usage is still priced, recorded in `credit_spend.json` and ledgered; provider
  quota / auth / rate-limit refusals, timeouts, bounded retries and the concurrency governor are
  unchanged. `/api/credits` says `budget_cap_enabled`; spend is an ESTIMATE from provider-reported
  tokens and `provider_balance_known` is false -- the provider's account balance is never read.
- **Every blank provider answer says why** (`router.FAILURE_KINDS`: SPENDING_LIMIT,
  AUTHENTICATION, QUOTA_EXCEEDED, RATE_LIMITED, TIMEOUT, NETWORK, CONTEXT_TOO_LONG,
  PROVIDER_ERROR, EMPTY_RESPONSE, MALFORMED_RESPONSE; `failure_kind(exc)` reads the class, HTTP
  status and provider error code). `record_llm_failure(task, err, kind)` keeps it per thread
  (`CompletionOutcome.failure`, `last_call_failure()`) and per process (`/api/credits` and
  `/api/health`: `llm_failure_kinds`, `last_llm_failure_kind`); `FAILURE_TEXT` words it for notes.
  A refusal by THIS application's limit is never 'the provider returned no answer'.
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
- **ONE widget per fact.** A fact the Common information card shows (policy no.,
  claim no., insurer) is never a second input in a header expander: the second
  widget kept its own stale state and wrote it back over the card's edit on the
  same run, so the edit never reached the report.
- The Fire editor (`schema.fire_field_sections`) shows only Fire keys, each the
  value the Fire report prints (§6.7); `_fact_conflicts` is shown in the
  reconciliation panel as "Documents disagree".
- **Never delete the session_state entry of a widget that is on screen.** Bump the
  section's render generation instead (`ctx.bump_gen`) — that re-keys every widget
  and is what stops a removed row's value bleeding into the row that moves up.
- **An empty list renders empty.** A list the user emptied is a real state, not a
  cue to print a template; offer the way back instead.
- **Evidence changes are explicit**: the Builder names documents added / replaced / removed since the
  report data was prepared (and documents not processed) and offers Re-Extract in two steps -- the
  plan with its ESTIMATED cost, then the confirmation (`reextract_confirm`); opening a case whose
  evidence changed re-derives the facts first (no narrative is paid for by opening); a common
  section written from earlier evidence is shown as it was and named until the explicit
  regeneration; each document row has Remove (kept for audit). A plan that cannot be read shows its
  cost as UNKNOWN, never USD 0. Whenever the Builder adopts newly prepared data (`ws.adopt_prefetch`:
  first open, re-open, Re-Extract) it applies the saved edits on top again -- otherwise the next save
  posts the fresh values over them and the surveyor's edits are lost.
- Report setup never preselects a department the case record does not resolve to a
  READY format (a failed or unknown profile lookup included): no Engineering fallback;
  Fire ILA stays an explicit surveyor choice for any loss and never makes it a Fire
  peril. `reset_rb` drops the setup widgets' own state, and overrides are never saved or
  loaded under a department nobody chose.
- The Download tab carries a READ-ONLY AI processing cost view (`views/report/cost.py` over GET /llm/ledger/{sid}, uncached): total recorded USD, calls, tokens, the latest run (activity with no 30-minute gap), stages grouped (extraction, OCR clean-up, policy analysis, narrative, AI correction, chat), provider / model, unknown-cost attempts apart (never $0), the OCR charges the case's Sarvam Digitise runs recorded (`sarvam_doc_ai.case_ocr_ledger`, native INR; none recorded = unknown, not zero); USD is labelled an ESTIMATE from the ledger's rates, never an invoice.
- **The release review panel** (`_release_review`, Fire ILA): every narrative finding / surveyor-text review item with its severity, section, the exact sentence, the values, the evidence (document / page, the page on request), the required action and its status; a form records the attributed resolution (bases by severity) into `_conflict_confirmations`; the Download tab blocks a FINAL issue while one is open (a draft never); the one AI correction attempt is offered only when the backend says it is enabled. A preview refreshes the items from the report as posted.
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
`CHAT_EXTERNAL_LOOKUP`, `FIRE_NARRATIVE_REVISION_ENABLED` (default off) /
`FIRE_NARRATIVE_REVISION_MAX_USD` (default 0.05; the one controlled AI correction's cap).

## 13. Verify cheaply (zero provider cost)

Re-render a real saved report — `storage/generated_reports/report_<CASE>_<ts>.json`
is exactly the shape both renderers take:

```
PYTHONPATH=D:/New_2.0 venv/Scripts/python.exe -c "import io,json;from backend.api.report import _render_pdf;_render_pdf(json.load(io.open('storage/generated_reports/report_<CASE>_<ts>.json',encoding='utf-8')),'X')"
```

Rasterise the PDF with `fitz` and read the PNGs. Set
`sys.stdout.reconfigure(encoding='utf-8')` — the console is cp1252 and any
non-Latin print crashes. Renderers write each download into a unique output directory, preserving its human-facing filename. They never overwrite another request's artifact. Point `REPORTS_DIR` at a temp folder for
synthetic renders AND stub `env_loader.load_project_env`, because `.env` reclaims
`REPORTS_DIR` with `override=True` on any later load.

DOCX properties (not just its text) are checked with `python-docx`; a visual check
can convert with Word COM (`win32com.client`, `SaveAs FileFormat=17`) and
rasterise with `fitz`. A stale `WINWORD` process holding the COM object shows up
as `AttributeError: Open.SaveAs`.

---

## 14. Evidence and canonical state contracts

- Source roles are content-based and may overlap (`source_roles.py`). A text that only
  LISTS another document (collected / requested / enclosed / 'copy of ...') does not
  take that document's role. A filename or
  document classification is not proof that a row is damaged or a statement exists.
  Row-specific damage/loss or explicit repair linkage is required. Inventory,
  cargo tally, shortage and intact property retain separate relationships.
- `fact_semantics.py` retains source-specific events and amount roles. Initial
  estimates, intimated loss and formal claims have separate report fields.
  Meeting times do not populate loss time. Conflicting facts remain source-specific.
- OCR is an unverified transcription. Preserve raw text, page, source hash,
  provider/job and quality state. Use `native_pdf.inspect_pdf_routing` everywhere;
  rejected invisible text never becomes a fallback. No LLM readability rewrite may
  replace the source transcription. Missing/unreadable pages need diagnostics.
- Quote/Unquote requires complete source coverage and exact English fidelity, or
  the surveyor's explicitly verified edit. Metadata saying a statement exists is
  insufficient. Image readings and translations require source/semantic review.
  Unverified statements never become quoted testimony or evidence for other prose.
- Extract policy SI, declared values, limits and every excess candidate independently
  of applicability. Never select the largest amount as headline SI. Monetary
  provisions whose applicability is unresolved remain labelled policy references.
- Material-fact accounting checks retention of the source value; sending a fact in
  a prompt or populating a different value is not retention. Conservative comparison
  may flag a legitimate paraphrase for review. Do not rewrite facts to silence it.
- Lifecycle ownership is explicit in `report_contract.py`. Narrative fields await
  their owner stage before completeness is assessed. Diagnostics must distinguish
  absent, conflicting, withheld, missing-supported and unconfirmed values.
- Explicit narrative preparation is the generation action. GET, report assembly,
  DOCX and PDF reuse saved evidence and never call a provider, including when a
  request carries `force_regenerate`. A completed asset owns its intentional blanks.
- Normalize factual state before persistence. A `canonical_snapshot` is immutable:
  renderers work on isolated copies and use context-local formatting state. Save
  current workspace revisions under an interprocess lock with atomic replacement.
- Manual field edits belong to department/report type, record original provenance,
  and survive derived-version refresh. Explicit deletion must not resurrect from
  common cache. Content hashes invalidate changed bytes even with equal timestamps.
  Old narrative versions/source revisions require explicit regeneration, never a
  read-time provider call. `repo_fill.source_revision` hashes every input a narrative
  is written from -- each document's content hash, type, source roles, incomplete
  windows and extracted facts, the narrative bundle text and the case record's (API)
  values -- so a re-extraction that changes a fact stales a saved narrative; pure
  judgement state (relevance verdicts, `ps_ctx`, a role-version label) never does. Unsupported report profiles fail explicitly.
- Unknown cost is not zero. Provider retry/usage accounting remains governed by
  the existing completion contract and strict transport boundary. Tests use fake
  transports and isolated persistence, never live provider credentials or ledgers.

## 15. Offline validation tiers

Use `venv\Scripts\python.exe tools/run_validation.py --tier static` for syntax and
whitespace checks; `--tier smoke --suite NAME` for a local change; `--tier component
--subsystem ocr|policy|narrative|builder|cost` for a subsystem; and `--tier full` for
release validation including compileall. Repeat `--suite` for a focused selection.
`--changed-files` is a routing aid, not proof of complete coverage.

Narrative preparation serializes by the case/report asset across application
processes and rechecks saved state under that lock. Renderers consume isolated
copies of canonical snapshots; each download owns a unique output directory.

The runner copies source/assets to a temporary sandbox, strips credentials (the
sandbox `.env` carries only the real `CLOUD_LLM_PROVIDER` selection line, never a key; a
test that stubs a provider transport supplies its own fake key),
redirects persistence, and installs an audit-hook network/live-write guard. Safety
refusals fail the suite. Logs, durations, failed-check counts and slowest suites are
saved under `audit/validation`. Never interpret an exit-code-only suite as a known
number of assertions: each row records `count_evidence` (counted / unittest / pass_lines /
summary_only / no_output, `run_validation.count_checks`), and a run that printed nothing or
counted zero checks is never a pass. A suite run outside the allocated workspace re-launches
itself through the runner (`contain_legacy_test`): a pre/post comparison uses the runner on both
trees, never `runpy` (which skipped every `__main__`-guarded suite). The synthetic corpus uses scripted model output and does
not certify real OCR/model accuracy. A Fire FSR exists only as a named template (§6.8)
and Marine FSR remains unimplemented; unsupported layouts must never borrow another
department's schema silently. The sandbox reads tiktoken's encoding from the copy an
installed dependency ships (`TIKTOKEN_CACHE_DIR`), never the OS-purged download cache.
Optional private frozen Fire snapshots under `tools/fixtures/fire_ila_20261022` and
`tools/fixtures/fire_targeted_20261023` are excluded from this copy; their existing
absence paths report skipped snapshot checks. Preserve those local files outside Git.

**Marine cargo ILA** (department Marine, sub-type Cargo, `report_schema.ILA_MARINE`)
is its own profile: the common sections plus SHIPMENT PARTICULARS
(`repo_fill.fill_marine_fields` from the consignment note / invoice; cargo condition
and shortage from the item rows' own relationship, `material_projection`) and no
project or security section -- no solar / WTG / erection fact or guard count is ever
asked of a cargo case. A shortage is never physical damage.

`tools/field_trace.py` compares saved source facts, extracted/canonical/Builder
values and DOCX/PDF text. Missing stages remain `STAGE_UNAVAILABLE`; textual
presence does not establish semantic correctness. Keep real audit traces local.
