# Human surveyor narrative quality: architecture and review

Source inspected before implementation: baf510440f75e865fa99d13dbf9f3ff6bc815611.

## Existing architecture

1. `repo_narrative._NARRATIVE_SPEC` maps every field to its prompt and postprocessor.
   Incident, Cause, Nature and Observations serve Engineering/FSR; `ila_occurrence`
   serves Engineering ILA. Fire ILA has Circumstances, Nature, Observations and
   policy-purview Cause prompts. Preamble, About, Project, Item and page-1 prose
   are shared. Fire semantic JSON and eyewitness transcription are NOT prose.
2. Engineering ILA and Fire Observations are bullet lists. Incident and FSR
   Observations are paragraphs; Cause and item descriptions are prose.
3. Legacy rules impose 45–65 words per ILA point, 3–4 Incident paragraphs,
   5–6 Observation paragraphs, 6–7 Cause sentences, Fire paragraph/line quotas,
   ILA hard word caps and FSR 8–12 points of 4–7 sentences each.
4. Section scope prompts assign ownership; ng3 removes near-verbatim duplicates
   (similarity >= .85), retaining a section's last sentence. No paraphrase gate.
5. ng3 validates propositions and located provenance. Pending statements cannot
   support prose; verified testimony retains attribution/semantic locks. Legacy
   prompts contradict this by banning document attribution and certain reported
   openers. They also insist every finding is our observation.
6. Deterministic postprocessors strip markdown, normalize bullets/soft wraps,
   group micro-inventories and forcibly vary openers. Report text normalizes dates,
   headings and addresses; reconciliation pins measured figures. No general
   grammar checker exists, and the global prompt still requests slash dates.
7. Identifiers and source quotes are protected, but there is no spelling dictionary
   (appropriate for engineering terms). Clear defect checks must not spell-correct
   names, model/serial identifiers or technical terminology.
8. Completion/truncation, ng3, statement fidelity and Fire cause checks run after
   generation. They check evidence, not general writing quality.
9. Prose is model-generated; exact fields/tables, claim/party/policy resolution,
   dates, totals, citations, layout and evidence guards are deterministic.
10. Repo fields/source documents -> fact blocks + cached evidence -> prompts ->
    postprocessors -> evidence/cause/measurement guards -> report-type asset ->
    Builder/manual overrides -> canonical report rows -> DOCX/PDF. Table facts
    need not be repeated in prose. Manual edits take precedence and print as typed.

An additional inspection found two legacy prefetch fallbacks:
`report_prefetch._generate_observation` and the consolidated missing-field call.
They also imposed 3–6 sentences/point, 5–8 points, 150–200/150–250 word prose,
6–7 Cause sentences, ornate transitions and dotted prose dates. Both now share
the same contract and evidence-driven instructions, including their decomposition
retries. Their completion/parser guards and extraction/storage date logic remain
unchanged. Final prefetch quality is evaluated after the existing evidence/audit
passes; quality findings never enter the source inventory or client-facing rows.

## Repair design

One shared system writing contract replaces contradictory length/attribution rules.
Statement transcription has a separate faithful-transcription system instruction.
The deterministic quality validator only flags problems; it never rewrites facts,
deletes paraphrases or changes manual text. Quality metadata is internal and is
excluded from evidence. Serious findings require surveyor review, not a new paid
retry. Fact-coverage tests inventory owner-section/table/safety dispositions before
prose processing. They do not claim to mechanically extract every real-world fact.

No real-provider generation is authorized. Offline fixtures prove prompt wiring,
quality detection and retention, not the future linguistic quality of a live model.

The contract lives in `backend/rag/narrative_quality.py` and is injected through
the common generation system instruction. Semantic JSON and statement transcription
are separate non-prose tasks and do not receive contradictory prose instructions.
`_ila_budget` is an evidence-maturity rule, not a budget; legacy helper signatures
remain compatible. No existing narrative asset or derived version is invalidated,
and a read does not trigger a paid refresh. Future explicit generation uses the new
contract; existing assets are reviewed deterministically without being regenerated.

`_narrative_quality` / `report.narrative_quality` carry internal findings.
The Builder reconciliation panel recomputes checks on editable text, and preview
warns when surveyor review is required. Neither metadata path adds a printed row.
Potential fact repetition is advisory, anchored conservatively to water marks,
walls, numeric units, location, uncertainty and negation. It never deletes facts
or certifies general semantic uniqueness. Existing ng3 exact/near-exact handling
remains unchanged. Obvious spelling checks are a small explicit list, not a domain
dictionary; no automatic spelling or grammar corrections occur.

The fixture coverage oracle is intentionally exact and owner-aware, including
number-token boundaries: 110 kW cannot represent a required 10 kW fact. It is
tested negatively for omissions, wrong section ownership and split propositions.
For real reports ng3 remains the source-support gate; style validation is not a
replacement source inventory or proof that every supported fact was extracted.

The report-level review checks both main fields and the separate observation
asset, without mutating either asset's prose. Tests exposed the missing second
path and now cover it explicitly. Existing prompt-contract assertions were
updated only where they required the removed quotas/artificial opener variation;
their fact, provenance, statement, source and layout checks remain intact.

Regression execution is sequential and waits for owned interpreter descendants.
The chat suite's implicit local-model load emitted a Hugging Face download
warning; that invocation was stopped and repeated with `HF_HUB_OFFLINE=1` and
`TRANSFORMERS_OFFLINE=1`. Provider methods remained stubbed, and the real spend
ledger was unchanged. These are process-only test settings, not product changes.

At the start, the actual protected production ref was c0a64cea2c2e81bcbccafcbc98d2a0523d1a84f4,
not the older 86c5041 SHA quoted in the request. No protected/review ref is moved
by this repair. The new review branch starts at the required exact baf5104 SHA.

## Offline validation result

The final ledger covers 66 unique suites: 60 PASS, five FAIL identical to the
isolated exact baf5104 parent (Fire 04118 eyewitness, report-content 43 business
lookup, claim/business lookup, integrity-gate fixture, and plan guards U-9/X-13),
and one inherited frontend golden-state skip for missing 03598/03155 saved states.
No new failure or unattempted suite remains. Integrity-gate's parent-identical
fixture AttributeError occurs after 35 executed checks; it is not claimed green.
Two shortened Builder filenames were invocation errors and were corrected;
the actual Builder row/selection suites pass 77/77 and 118/118.

Writing quality passes 187/187. The 12 fixture inventories account for 55 material
facts: 54 represented, one pending-statement safety omission, zero unaccounted,
zero factual mismatches. Saved Fire 04518/04555 pass 128/128 and 112/112.
Affected items pass 89/89, dynamic layout 117/117, quality contract 278/278,
cross-format flexible pagination 2,719/2,719 and render cleanup 4/4.
Statement fidelity/bridge pass 101/101 and 30/30. Compileall and diff-check pass.

All six source PDFs, including the handwritten statement, retain their original
SHA-256 hashes. No statement was approved, and no real provider/OCR/P8/P9 call
was made. Requirements remains unrelated and excluded from staging.
Per-suite commands, return codes, counts, durations, memory and child cleanup,
plus exact parent comparisons, are in the local evidence directory
`D:\\_codex_test_temp\\human_narrative_quality` (`summary.json` and JSONL/log files).

Offline readiness is not a claim that a real model has produced reviewed prose.
One controlled real narrative run still needs separate explicit authorization
after review of this branch. This is not merge approval.
