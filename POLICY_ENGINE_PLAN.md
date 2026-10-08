# ClaimBrain — Policy Intelligence Engine — Plan

> **Status:** v0.3 — 2026-09-26 — normalised implementation contract
> (§2.13 lists the review corrections; §20 the self-audit).
> **Latest fully closed phase: P10** — the Builder derivation panel, view only (P0A – P7 closed after their closure audits — normative
> replay 17 PASS / 0 REVIEW / 0 FAIL; P8 — the native policy read, S1 / S2 — closed, reopened for
> A62 and RECLOSED; P9 — the grounded claim-to-policy mapping, S8, which under `POLICY_ENGINE=v2`
> replaces the v1 relevance re-judge and delivers the claim-evidence grounding deferred from P5 —
> closed after its closure audit — `POLICY_ENGINE_CHANGELOG.md`; P10 closed after its closure
> audit; P7 / P8 / P9 reopened during P11-A for A74 / A72 / A73 and RECLOSED; P8 reopened again after
> the checkpoint commit for A75 and RECLOSED).
> **P11 — IN PROGRESS: offline hardening was reopened for A84 request-risk packing and a resumable validation
> runner after the stopped real 03986 pilot. The new atomic-unit gate and focused tests pass, but the required
> production runner, full crash matrix, full offline suite and acceptance audit remain incomplete. The controlled
> p8.6 / p9.2 rerun is NOT RUN.** `POLICY_ENGINE` still defaults to `v1`; v1 retained.
>
> **Phase-closure rule (permanent):** a phase is complete only when its known defects
> are resolved or explicitly classified as intentional later-phase work AND its exit
> criteria hold — passing tests alone never close a phase. No next phase starts while
> any earlier phase has a known defect, contradiction, incomplete patch, missing
> required test or stale status.
>
> **Testing rule for the whole initiative: OFFLINE ONLY.** No provider (OpenAI /
> Claude), cloud OCR, embedding, website-API or web call in any test or
> verification step. Every suite poisons the provider entry points. A real,
> billed run is the user's decision and is not part of any phase below.
>
> **Owner of decisions:** the user. Answers are recorded in §17, decisions in §19.

---

## Contents

0. How to use this document
1. Goal, scope and what "perfect" means
2. What I understood from the brief (+ §2.13 the review corrections)
3. Where the system is today
4. Baseline — measured on stored real cases (zero cost)
5. Design principles
6. Target architecture
7. Data model
8. The ontology
9. Stage-by-stage design (S0 – S10)
10. Family catalogue (open-ended)
11. Prompts
12. Anti-hallucination controls
13. Cost model
14. Offline testing strategy and golden specification
15. Rollout, migration and compatibility
16. Phased implementation plan (P0A – P11)
17. Open questions — answers recorded
18. Risks and mitigations
19. Decision log
20. Plan self-audit
- Appendix A — 03986: expected derivation (draft, corrected)
- Appendix B — Glossary
- Appendix C — Related defects found during the inspection

---

## 0. How to use this document

- **Living plan.** Correct it, add rules, strike things out. The next session reads
  this file before touching code.
- Implementation goes **one phase at a time** (§16). A phase is finished only when
  its offline tests pass and its exit criteria hold.
- Section numbers are stable; refer to them ("see §9 S5").
- **CLAUDE.md stays the rulebook, this file is the roadmap.** When a phase lands,
  its durable rules move into CLAUDE.md and the phase is ticked here. Replace
  outdated text; never append history.

---

## 1. Goal, scope and what "perfect" means

### 1.1 Goal

Build a dedicated **Policy Intelligence Engine** — one module that reads any
insurance policy the way a surveyor / claims analyst reads it, builds an
exhaustive and *verifiable* model of the contract, understands the claim, and
derives — deterministically wherever possible — exactly the policy facts that
govern THIS loss. The report keeps printing the same fields it prints today; what
changes is the quality and the justification of what goes into them.

The engine must work on policies it has **never seen**: an unknown program or
section family is parsed through the generic structural and monetary rules and
handed to surveyor review — it is never a parsing failure (§8.1).

### 1.2 Scope

**In scope**

- Every POLICY-class document of a case: schedule, endorsement (incl. premium
  endorsements), extension of policy, schedule annexure (insured item lists),
  co-insurance schedule, declaration, certificate, policy wording booklet.
- The ontology covers **all Fire / property, Engineering, BI / ALOP and the marine
  interfaces** that occur inside project policies (§8.2). Operational validation
  comes first for Fire + Engineering (incl. marine-cum-erection); the release scope
  is never hardcoded into the ontology.
- The claim facts needed to decide applicability.
- The report-facing policy fields and the surveyor-only reasoning behind them.

**Out of scope (unless decided otherwise)**

- New client-report layouts beyond what §17 approves (an "Applicable limits"
  block — §17 Q4 — decided in P7: a separate "Applicable Limits / Sub-limits" row).
- A Marine department report template (marine semantics are parsed; no report).
- Chat / retrieval changes.
- Any real (billed) run.

### 1.3 Definition of done — measurable

| # | Criterion | How it is measured (offline) |
|---|---|---|
| D1 | Every printed policy amount is **grounded**: it resolves to a page and a table cell or a verbatim quote of the policy. | grounding verifier over every derivation in the corpus: 100% |
| D2 | **No ungrounded value is ever printed.** | adapter guard + hallucination fixtures: 0 |
| D3 | **Primary Sum Insured correct** on every golden case where the policy states it, **and an unresolved conflict reported as a conflict** where the evidence does not decide it (03986). | scorecard vs golden answers: 100% |
| D4 | A value whose `value_concept` is sublimit / add-on limit / liability limit / deductible / premium / valuation basis / claim value / assessed value is **never** printed as the primary Sum Insured. | `must_never_be_primary_si` per golden: 0 violations |
| D5 | **Excess**: the correct provision, or an explicit *requires confirmation* with the missing fact — never a silent wrong pick; never a guessed excess in the client report. | scorecard |
| D6 | An **add-on** prints only in state `applicable` (granted, triggered, claimed, supported). Every other state (§8.9) is visible to the surveyor, never deleted. | scorecard (add-on state accuracy) |
| D7 | An **exclusion** prints only when present AND factually engaged `direct` AND its effect is known; a **warranty** prints only when material and relevant (§17 Q10). | scorecard |
| D8 | Every held-back or rejected value carries a **reason** the surveyor can read. | adapter guard |
| D9 | **No more provider calls per case than today**, token growth within the §13 budget — measured, not estimated. | `tools/bench_pipeline.py` counting stub, before/after |
| D10 | All existing and new offline suites green; zero provider / network calls in tests. | poisoned providers + socket tripwire |
| D11 | **Nothing is inferred that the golden forbids** (`must_not_infer`), and everything the golden requires is extracted (`must_extract`). | scorecard |

---

## 2. What I understood from the brief

### 2.1 The real problem is interpretation, not retrieval

A policy schedule is a legal-financial instrument in which the same kind of token
— a figure — plays a dozen roles. "₹10 crore" alone means nothing: total sum
insured, one machine's value, a per-location limit, a per-sending limit, a TPL
limit, a debris-removal extension, an annual aggregate, a deductible base, a
declared value. The failure that matters most is **role confusion**: a limit read
as a Sum Insured, a liability limit read as property value, a component read as a
separate cover, an annual turnover read as a consignment value, BI added to MD.

### 2.2 Three different questions

1. **What does the policy contain?** — *extraction*: exhaustive, claim-blind.
2. **What does each thing mean?** — *interpretation*: the `value_concept` of every value and
   the type of every provision (§8).
3. **What matters for this loss?** — *derivation*: policy × claim; conservative.

They fail differently — omission / invention, role confusion, over-inclusion / a
wrong pick — so they are separate stages with separate checks and separately
scored goldens (§14.2).

### 2.3 Three objects

- **Policy model** — program, documents and their roles, sections and their
  families / interests / subject matter, values, provisions, relationships,
  references, state over time.
- **Claim model** — loss date / place, reported cause vs normalised peril, affected
  subject matter and items, risk stage and actual project periods, expense heads,
  third-party and BI flags, uncertainty.
- **Policy × Claim derivation** — the coverage trigger graph (§9 S9), applicable
  sections, the operative insured value, limits, excess, add-on / exclusion /
  warranty states, rejected values with reasons, missing information, confidence.
  **This is the only object the report reads.**

### 2.4 Program, document role and section family are different things

A single PDF can be an Industrial All Risks *program* whose *schedule* carries a
property-damage section, an MB extension, a boiler extension, BI, MLOP, public
liability and a terrorism endorsement. Calling the whole document "IAR" loses the
semantics that decide a claim. Three notions, never collapsed:
**program family → document role → section / cover family (+ interest + subject
matter)**. This is a fundamental model rule (§7.1), not a playbook note.

### 2.5 Every number has a meaning — `value_concept` and the golden question

For every amount: **what does this amount represent economically and
contractually?** The `value_concept` enum (§8.7) keeps policy SI, SI component, declared value,
valuation basis, invoice / replacement / market value, claim value, assessed value,
sublimit, add-on limit, liability limit, deductible and premium strictly apart. How
the insured amount *operates* is a separate axis (`coverage_basis`: full value,
first loss, floater, declaration …), how limits *combine* is another
(`aggregation_basis`: each item, any one location, annual aggregate, shared
floater …), and the currency is never assumed.

### 2.6 Context, tables and relationships

A number detached from its parents (page → section → table → row → column header)
is meaningless; tables must stay tables. Relationships (component of, limits,
deductible for, modifies / extends / restricts / supersedes, references, applies to
location, shares floater SI) turn the list into a graph. **Arithmetic corroborates;
wording governs** (§9 S5).

### 2.7 Time is part of the policy

The operative policy is the one in force on the loss date — but precedence is
**evaluated, not assumed** (§9 S6): a later or more specific document overrides an
earlier one only when it applies to the same policy / section / interest, is
effective on the loss date, and its wording actually modifies the earlier
provision. Beyond the policy period, coverage may hinge on temporal triggers
(testing commencement, transit attachment / termination, handover, cessation of
work, retroactive / discovery / reporting periods). A duration printed in the
policy ("testing period one month") is an **allowed duration**, never an actual
period; the actual dates come from claim / project records.

### 2.8 The claim side

The claim context exists **before** any selection: reported cause (verbatim) →
normalised peril CANDIDATES, never overwriting the reported words. Risk
stage for project policies. Expense heads and third-party / BI flags. "Unknown" is
a first-class answer. **P5 decision (2026-09-27):** the claim model carries NO policy
peril family (STFI, AOG, MB …) — that mapping is policy knowledge and belongs to the
P6 derivation; claim normalisation is independent of any policy (§8.13).

### 2.9 Selection logic

- **Most specific operative insured-value node that contractually measures the
  damaged interest** — the smallest number is never the rule. A line value may be a
  mere component of a declared aggregate, a
  floater may share one SI across locations, average may apply per item / location
  / aggregate; the node is chosen by what *contractually measures* the damaged
  interest, and every parent limit and narrower cap is kept alongside.
- Sub-limits only when their trigger is met — or reported as wording-dependent.
- Excess engine with an explicit *requires confirmation* outcome.
- Add-ons, exclusions and warranties carry **multi-dimensional states** (§8.9 –
  §8.10), not a binary verdict.

### 2.10 Negative reasoning, confidence, never forcing a decision

Every selection is checked against its competitors, each loser gets a reason; a
grounded conflict the evidence cannot settle is **the correct output**, not a
failure ("two grounded values with overlapping scope; the relationship cannot be
inferred"). Confidence gates what may print automatically (§9 S9).

### 2.11 The report is selective

Internal model exhaustive; report prints only what materially affects coverage,
insured property, valuation, maximum recovery, deductible, admissibility or
assessment.

### 2.12 Where I deliberately depart from the ChatGPT brief — and why

| Brief | This plan | Why |
|---|---|---|
| One master prompt extracts, classifies, maps and selects. | Keep its knowledge, split its execution: the read classifies; derivation is deterministic code; only language-dependent judgements are small classify-tier calls. | "Do not merge these stages"; testable offline; code cannot invent numbers; cheaper; matches the repo's durable rules. |
| Top-k retrieval feeding policy reasoning. | Schedule, endorsements and annexures are read **exhaustively**. Wording booklets are exhaustively **indexed**, and claim derivation loads only structurally relevant provisions from that index (§9 S2) — the one place structured retrieval is used, and only after full indexing. | Top-k over raw text reintroduces omission. |
| The model writes the negative reasoning. | Generated deterministically from each competitor's `value_concept`, scope and trigger state. | Zero cost, no invented justification. |
| GPT model names. | Provider-agnostic tiers (deep / classify / fast). | No model name hardcoded. |
| Case figures in the prompt. | Synthetic figures only. | No case literals. |

### 2.13 v0.2 corrections adopted after review

| # | Correction | Where |
|---|---|---|
| 1 | Separate program family, document role (+ subrole), section family, section interest, insured subject matter | §7.1, §8.2–8.4 |
| 2 | Unknown families stay fully parseable; four recognition levels; playbooks advisory only | §8.1, §10 |
| 3 | Expanded Fire / Engineering / BI / marine-interface taxonomy | §8.2 |
| 4 | `coverage_basis`, `aggregation_basis`, currency, subject-matter hierarchy, item identifiers, multi-location / floater relations, temporal triggers | §7, §8.5–8.6, §8.12 |
| 5 | Policy SI, SI component, declared value, valuation basis, invoice / replacement / market value, claim value, assessed value, sublimit, add-on limit, liability limit, deductible kept separate | §8.7 |
| 6 | "Most specific operative insured-value node that contractually measures the damaged interest" is the only insured-value rule | §9 S9 |
| 7 | Endorsement effects typed (supersedes / modifies / extends / restricts / clarifies / references); override needs matching scope + effective date + explicit modifying effect | §7.4, §9 S6 |
| 8 | 03986: grounded SI conflict, relationship unresolved — no forced answer | §17 Q1, App. A |
| 9 | Location Clause: potentially applicable / wording-dependent | App. A |
| 10 | Add-on states instead of binary applicability | §8.9 |
| 11 | Exclusion / warranty presence, engagement and consequence modelled separately | §8.10 |
| 12 | Arithmetic and percentages corroborate; re-parenting needs ≥ 2 compatible signals | §9 S5 |
| 13 | First-class reference resolution; catalogue never fills missing contract wording | §7.5, §9 S5 |
| 14 | Goldens: `policy_truth`, `claim_truth`, `expected_derivation`, `must_extract`, `must_not_infer`, `must_never_be_primary_si` | §14.2 |
| 15 | Adversarial identical-amount fixtures | §14.3 |
| 16 | Multiple claim scenarios per policy fixture | §14.4 |
| 17 | Generic provision ontology | §8.8 |
| 18 | Wording booklets exhaustively indexed; grounded provisions available for claim selection | §9 S2 |
| + | Section insuring status; universal scope dimensions; co-insurance never reduces SI; phases P0A / P0B | §8.4, §7.3, §7.7, §16 |
| v0.3 | One canonical term `value_concept`; `operative_primary` is a derivation role only | §8.7, §7.10 |
| v0.3 | Currency grounded or `unknown`; display defaults kept out of the policy model | §7.0 |
| v0.3 | Universal `origin` + `derivation` on every important record | §7.0, §8.14 |
| v0.3 | `coverage_status` separate from `claim_admissibility` | §8.15, §9 S9 |
| v0.3 | `applicable_sections` always plural, with a role | §7.10, §9 S9 |
| v0.3 | Trigger graph ends interest → operative value → valuation basis → limits → deductible | §9 S9 |
| v0.3 | Uncertainty goldens (requires_confirmation / potentially_applicable / conflict_unresolved / item_unresolved) | §14.3a |

---

## 3. Where the system is today

### 3.1 Current flow of policy data

```
doc_repo.build_repo                                     backend/rag/doc_repo.py:2027
  classify_document -> POLICY / ENDORSEMENT (coarse, regex)          :116
  flat field-menu call per window (deep)   insured, insurer, number, period,
                                           SI string, excess strings, lists ...
  looks_like_schedule gate (>= 3 schedule phrases; best doc forced)  :1994
  extract_policy_structure_all  (2nd deep call per window)           :773
      _POLICY_STRUCTURE_QUESTION  (Engineering)                      :376
      _FIRE_POLICY_QUESTION       (Fire: the ONE read instead)       :475
      windows, bounded decomposition, completion contract
repo_fill.fill_exact_fields -> _apply_policy_structure  backend/rag/repo_fill.py:1805
narrative
THE relevance stage                                report_prefetch.py:5099-5134
  refresh_policy_relevance (doc_repo.py:1922) -> rejudge_policy_relevance (:1740)
      classify tier, labels only, NO figures, NO bundle, true / false / "uncertain"
  _apply_policy_structure again:
      _build_si_rows (repo_fill.py:1478) + si_decision (:926) + policy_decision (:892)
      + applicable_sections gating + materiality ranking + cap (6)
      -> si_ai_rows, policy_excess, policy_addon_covers / warranties / conditions /
         exclusions / clauses, co_insurance_rows, _policy_selection,
         _clause_candidates, _policy_discrepancies
      Fire: apply_fire_policy (repo_fill.py:3006) -> fire_si_rows, fire_excess_rows,
            fire_property_definitions, _fire_candidates
  apply_policy_identity (repo_fill.py:2725): schedule period, loss-date validity
renderers: report._normalize_si_rows (report.py:2792) ... PDF / DOCX
```

### 3.2 What already matches the brief — keep it

- Whole-document reading in overlapping page windows; nothing truncated; the
  completion contract; bounded decomposition (CLAUDE.md §7, §8).
- Extraction does not judge relevance; relevance judged **once**, classify tier, no
  bundle, no figures, three states (§5.5).
- Evidence fails open, automatic inclusion fails closed; nothing deleted; every
  held-back row a one-click candidate with a reason.
- Typed Sum Insured (`is_si_amount`, `_SI_WORDING_RE`, declared zero vs blank vs
  wording), heading-scope rule, level-0 rule (§5.7).
- Section gating from coverage verdicts; the cap is a ceiling.
- `_policy_selection` provenance; surveyor-only diagnostics.
- `apply_policy_identity`; clause catalogue matching; engineering domain data
  (reference only); the Builder's Selected vs Available panel.

### 3.3 What is structurally missing

1. No `value_concept` per number; transit and TPL limits have no home.
2. Tables flattened for the model (`engine.py:979`, `_flatten_markup`
   `report_prefetch.py:4082`).
3. No grounding of amounts against the page.
4. No relationships, arithmetic corroboration or reference resolution.
5. No policy state over time (extensions, break periods, testing / maintenance,
   temporal triggers).
6. No structured claim model (`build_loss_context`, `doc_repo.py:590`, is prose).
7. Selection verdict-driven: no operative insured-value node, no competition, no
   negative reasoning.
8. Excess per-row by verdict; no stage / peril override; references unresolved.
9. Add-ons binary; no granted / triggered / claimed distinction.
10. Document roles undistinguished; programs collapsed into one family label;
    section insuring status unknown (a printed heading reads as a granted cover).

---

## 4. Baseline — measured on stored real cases (zero cost)

Read from local storage only (`storage/doc_repo`, `storage/ocr_cache`,
`.ingestion_meta.json`, the upload folder, the LLM ledger). No call of any kind.

### 4.1 The golden case — AKG/MB/26-27/03986 (marine-cum-erection, flood)

The brief's worked example *is* this case. Loss: flood on 18-08-2026 after dam
sluice gates were opened; already-laid water-supply pipelines and valves washed
away. Estimate ₹36,32,309.94 (supply + erection of damaged material, "20% extra due
to price hike"). Policy: a digital 5-page schedule plus a 3-page *Extension of
Policy* document for the same policy number.

| What the policy says | What today's extraction did | What the report printed |
|---|---|---|
| **Section I – Material Damage:** 1(b) indigenous machinery 1,69,23,78,771; 1(c) cost of erection 55,29,80,179; 1(d)a permanent civil works 79,97,61,050; 1(d)b temporary works 0; **Completely erected value 3,04,51,20,000** — printed as a *column of the 1(d) table* | all rows kept; CEV at level 3 *under 1(d)*; verdicts: CEV **false**, civil works "uncertain", other components false | **Civil works 79,97,61,050 printed as a Sum Insured.** **CEV not printed.** |
| Page 1: by Rail/Road 10,00,00,000; by Air/Sea 10,00,00,000 any one vessel; limit as per Location Clause 10,00,00,000 | **not extracted** (Location Clause wording survived as a clause; figures lost) | — |
| **Section II – TPL:** 25,00,00,000 any one accident / all accidents / any one person | filed as three **add-on covers** | not printed — misclassified |
| Excess "for Section I and II": storage & erection 5% min 75,000; testing / maintenance 5% min 2,00,000; Acts of God 10% min *testing period excess* max 5 Cr; fire / explosion 10% … max 2 Cr; terrorism 0.5% of TSI min 1,00,000 | extracted; AOG true | AOG excess printed ✓ |
| "Special Conditions: Excess :- 0.5% of consignment value min 25,000" and separately "Excess for Cargo: 0" | merged: label from one cell, value from another | — |
| Add-ons: debris 50,00,000; professional fees 45,67,680 (= 0.15% of CEV); off-site storage 15,22,56,000 (= 5% of CEV); escalation 16,92,37,877.1 (= 10% of 1(b)) and 7,99,76,105 (= 10% of 1(d)a); additional customs duty 10,00,00,000; others 0 / "Up to 10% of SI" / YES / "DE-4 of Munich Re" | extracted; **debris judged true** | **Debris 50,00,000 printed** — the estimate carries no debris-removal cost |
| Period 19-02-2026 00:00:01 → 31-01-2027 23:59:59; break period 01-02-26 → 18-02-26 not covered; "(including 1 months Testing) plus 12 months maintenance period"; base policy no.; "Policy Extended From" | not modelled | — |
| *Extension of Policy* (same policy no., same period): "Applicable Sum Insured during Extension Period: 43,79,69,332" | typed **POLICY**; one SI row, "uncertain — policy dates not provided" | **Printed as a Sum Insured** |
| Website API `policyType` = "Other" | — | Type of policy printed **"Other Policy"** |

**Result:** two different Sums Insured printed (₹43.80 Cr, ₹79.98 Cr), neither the
project value, plus a debris sub-limit nobody claimed.

### 4.2 Other stored cases

| Case | Policy | What went wrong |
|---|---|---|
| 03887 | Sookshma business package, 12 sections; loss: theft of DC cable | Section I (SFSP) Contents / P&M judged **applicable to a theft**. 39 of 69 conditions and 41 of 82 clauses judged true. Exclusions fragmented. Several section headings printed "Not Applicable" — insuring status never modelled. |
| 03790 | Burglary floater | "Limit per Location 59,02,00,000" filed as a **condition**; the same excess extracted twice; Office Equipment SI "NA / 0" judged true for a stolen laptop — the finding is "no declared SI for this subject matter". |
| 04118 | MB + annexure listing machines with individual SIs | Annexure **skipped by the schedule gate**; aggregate MB SI (67,36,601) competes with the damaged machine's own SI; mojibake ("Owner**â€™**s"); excess "1.0% of Sum Insured **for each machine**" needs the machine's SI. |
| 03843 | Bharat Sookshma Udyam Suraksha | A registration certificate and an intimation letter typed POLICY. |

### 4.3 Failure taxonomy

| # | Failure | Seen in | Root cause | Fixed by |
|---|---|---|---|---|
| F1 | Wrong primary SI | 03986 | no operative-node rule; verdict-per-row selection | S5, S9 |
| F2 | Two documents' SIs printed, no time / effect logic | 03986 | extension not modelled; no typed endorsement effect | S0 roles, S6 |
| F3 | Monetary limits omitted | 03986 | no home for sublimits; label + figure in one cell | S2, S3 |
| F4 | Wrong `value_concept` (TPL as add-on; per-location limit as condition) | 03986, 03790 | no ontology | S2 + S4 rules |
| F5 | Label / value bound across the wrong cells | 03986 | model binds columns itself | S0, S3 |
| F6 | Section engaged by the wrong peril | 03887 | no peril model / trigger graph | S7, S8, S9 |
| F7 | Trigger not evidenced (debris) | 03986 | binary add-on verdict | S7, §8.9 states |
| F8 | Hierarchy wrong (total under a sub-item) | 03986 | column-bound total | S0 + S5 |
| F9 | Over-inclusion of boilerplate | 03887 | generous classifier | S8, S9 |
| F10 | Fragmented wordings | 03887 | OCR line wraps | anchors + S4 |
| F11 | Documents misrouted | 04118, 03986, 03843 | coarse classifier + one gate | S0 roles |
| F12 | Placeholder API value outranks the document | 03986 | placeholders not blankish | Appendix C, §17 Q7 |
| F13 | Mojibake | 04118 | UTF-8 read as cp1252 | S0 |
| F14 | Duplicate excess | 03790 | no dedupe on parsed formula | S5 |
| F15 | Amounts never verified | all | no grounding | S3 |
| F16 | Printed section heading treated as granted cover | 03887 | no section insuring status | §8.4, S2 |

### 4.4 Cost baseline (real ledger, 03986, Claude provider)

| Stage | Calls | Cost (USD) |
|---|---|---|
| extract (flat menus, all documents) | 10 | 0.370 |
| policy_structure (2 policy documents) | 4 | 0.310 |
| narrative | 13 | 0.198 |
| prefetch (misc.) | 2 | 0.062 |
| rejudge (classify tier) | 4 | 0.034 |
| report_narrative | 1 | 0.014 |
| ingest (embeddings) | 1 | 0.001 |
| **Total** | **35** | **0.988** |

Source: `venv\Scripts\python.exe tools\llm_cost_report.py AKG_MB_26-27_03986`.

---

### 4.5 v1 baseline scorecard (P0B, zero cost)

`venv\Scripts\python.exe tools\policy_scorecard.py` over the stored v1 output
(detail in `tools/golden/policy/baseline_v1.json`). Claim-model precision is N/A:
v1 has no claim model.

| Case | Values found | must_extract | Operative value | Banned value printed as SI | Other |
|---|---|---|---|---|---|
| 03986 | 16 / 20 | FAIL (3 transit / location limits) | FAIL — printed although the SI is an unresolved conflict | civil works, debris | debris add-on printed while not claimed; TPL filed as add-on |
| 03790 | 5 / 6 | pass | printed | Theft Extension | per-location limit filed as a condition |
| 03843 | 5 / 5 | pass | printed | Total | — |
| 03887 | 5 / 5 | pass | printed | fire-section P&M, totals, Theft Extension | fire section printed for a theft |
| 03888 | 5 / 5 | pass | no stored prefetch | — | — |
| 03989 | 7 / 7 | pass | nothing printed (correct while the operative policy is unconfirmed) | — | PL filed as a sum-insured row |
| 04118 | 5 / 5 | pass | FAIL — aggregate printed, the machine's own value not | MB aggregate | — |

## 5. Design principles (non-negotiable)

1. **Reading and deciding are different jobs.** The model reads and classifies with
   evidence; code derives; the model judges only language-dependent connections.
2. **Cite, don't copy.** Values referenced by table cell or verbatim quote; code
   parses the amount.
3. **Exhaustive extraction, conservative selection.**
4. **Structure before semantics.** Tables, headings, document roles parsed
   deterministically first.
5. **Arithmetic corroborates, wording governs.** No re-parenting or contractual
   base on arithmetic alone.
6. **Time is part of the policy;** precedence is evaluated from scope, effective
   date and modifying effect — never assumed from document order.
7. **The claim is modelled from claim documents only.**
8. **Never force a decision.** A grounded conflict or *requires confirmation* is a
   correct output. A missing fact is reported only when it changes the outcome.
9. **Flags, never repairs.** Conflicts keep both values.
10. **Unknown is parseable.** No family, section or document type is required to be
    known; playbooks are advisory reference, never a source of content.
11. **Same output contract.** Report fields, Builder and renderers stay; the engine
    changes what goes into them.
12. **Offline-testable by construction.**
13. **Cost-neutral or better.**
14. **Knowledge as data** (taxonomy, perils, `value_concept` rules in reference JSON).
15. **No case literal**, no per-insurer branch.
16. **Never convert** a currency, a percentage or a duration unless the policy (or an
    authoritative claim document) supplies the rate / base / dates.
17. **The clause catalogue never substitutes contract wording.** Referenced but
    absent wording is "referenced, wording unavailable".

---

## 6. Target architecture

### 6.1 Package layout

New package `backend/policy_engine/` (files split only where a phase needs them):

| File | Responsibility | Stage |
|---|---|---|
| `__init__.py` | public API: `read_policy_document`, `build_policy_model`, `build_claim_model`, `map_policy`, `derive`, `to_report_fields` | — |
| `model.py` | JSON-serialisable records (§7) | — |
| `ontology.py` | enums + deterministic `value_concept` rules (§8) | S4 |
| `layout.py` | page model; table grids (pdfplumber `[TABLE]`, markdown, HTML); header binding; captions; heading tree; units; document roles; render-for-model with cell ids | S0 |
| `numbers.py` | amounts with currency, percentages, formulas, references, durations, dates | S4 |
| `grounding.py` | cell resolution; quote verification; amount from evidence | S3 |
| `extract.py` | the policy read (+ role-specific reads, wording index) | S1–S2 |
| `reconcile.py` | merge / dedupe; structural evidence; relations; reference resolution | S5 |
| `state.py` | lineage, periods, temporal triggers, typed endorsement effects → state at loss | S6 |
| `claim.py` | claim model | S7 |
| `mapping.py` | the ONE mapping / relevance call | S8 |
| `derive.py` | trigger graph, operative node, limits, excess engine, states, negative reasoning, confidence | S9 |
| `adapter.py` | derivation → report fields; back-compat `policy_structure`; v1 → model converter | S10 |
| `backend/data/policy_taxonomy.json` | program / section families, recognition signals, advisory playbooks | — |
| `backend/data/perils.json` | cause wording → normalised peril CANDIDATES (no policy family, no cover) | S7 |
| `backend/data/claim_signals.json` | claim-side normalisation signals: source categories + default status, pending / tentative wording, phase, subject, identifier, unit phrases; reader / API field maps | S7 |

### 6.2 Pipeline

```
POLICY-class documents (page text + page kinds)
      |
S0  layout.py     grids with header-bound cells; heading tree; units;
                  document role + subrole                         [deterministic]
S1+S2 extract.py  ONE deep read per unit-window: program, sections (family,
                  interest, subject matter, insuring status), values (cited,
                  value_concept, bases, scopes), provisions (typed, anchored);
                  wording booklets -> structural index            [LLM, deep]
S3  grounding.py  every record verified; amounts parsed from evidence;
                  UNGROUNDED -> quarantine                         [deterministic]
S4  numbers.py    amounts + currency, %, formulas, durations, dates; value_concept rules
S5  reconcile.py  merge / dedupe; structural evidence (>= 2 signals); relations;
                  reference resolution
S6  state.py      lineage, periods, temporal triggers, typed endorsement effects
      |   = POLICY MODEL
claim documents -> S7 claim.py  (rules first; optional classify call) = CLAIM MODEL
      v
S8  mapping.py    ONE classify call: row facets (never figures) + claim brief
      v
S9  derive.py     coverage trigger graph -> sections -> operative insured-value
                  node -> limits -> excess -> add-on / exclusion / warranty states
                  -> rejected (+ reasons) -> missing info -> confidence gate
      v
S10 adapter.py    existing report fields + _policy_derivation (surveyor-only)
      v
Report Builder = PDF = DOCX   (renderers unchanged, except §17 Q4 decision)
```

### 6.3 Integration points

| Where | Today | Under the engine (`POLICY_ENGINE=v2`) |
|---|---|---|
| `doc_repo.build_repo`, POLICY-class documents | flat menu + `extract_policy_structure_all` / `_FIRE_POLICY_QUESTION` | S0 role routing → `read_policy_document`. Stores `fields["policy_model"]`, a back-compat `fields["policy_structure"]` projection, and the flat policy facts — so no separate flat-menu call on a schedule. |
| `report_prefetch` relevance slot (`:5099`) | `refresh_policy_relevance` → `_apply_policy_structure` | `build_claim_model` → `map_policy` → `derive` → `to_report_fields`; same slot, outside the narrative try, the ONE authoritative stage. |
| `repo_fill._apply_policy_structure` / `apply_fire_policy` | the selection | delegate to the adapter; `is_si_amount`, `_SI_WORDING_RE`, `si_heading_has_children` stay. |
| `report.py` | — | `_policy_derivation` in `_JSON_PAYLOAD_KEYS`; renderers unchanged unless §17 Q4 adds a limits block. |
| frontend | Selected vs Available | P10 view-only derivation panel (trigger graph). |
| `fact_audit` | reads policy rows | reads the model. |

**Flag** `POLICY_ENGINE` = `v1` (default until sign-off) | `v2`, read at call time.

### 6.4 Output contract

| Field | Meaning under v2 | Change |
|---|---|---|
| `si_ai_rows` | section heading + the operative insured-value node(s) (+ components only when needed to explain the affected interest, §17 Q2); all §5.7 metadata kept; a grounded SI conflict prints neither value automatically — both are candidates with the conflict note | content |
| applicable limits | `policy_applicable_limits` (JSON): triggered, HIGH-confidence sub-limits (an add-on's own limit only when the add-on is `applicable`, §8.9) printed as ONE separate "Applicable Limits / Sub-limits" row right after the Sum Insured table in both renderers (§17 Q4), never Sum Insured rows | new (decided in P7) |
| `policy_excess` + `deductible_excess` | ONE selected-excess decision drives both (the same printed wording); nothing in either when *requires confirmation* (the note goes to the surveyor) | content |
| `policy_addon_covers / warranties / conditions / exclusions / clauses` | printed only in their printable states (§8.9, §8.10); cap unchanged | content |
| `co_insurance_rows`, `policy_period`, `type_of_policy`, `insured`, `insurer` | from the policy core; placeholder API values (§17 Q7) rank below grounded document values | source |
| `_policy_selection` | + value_concept, bases, state, confidence, origin / derivation | additive |
| `_clause_candidates`, `_policy_discrepancies` | new codes: SI_CONFLICT, UNGROUNDED_VALUE, TOTAL_MISMATCH, VALUE_CONCEPT_DISAGREEMENT, EXCESS_REQUIRES_CONFIRMATION, REFERENCE_UNRESOLVED, CURRENCY_NOT_CONVERTED … | additive |
| `_policy_derivation` | NEW surveyor-only JSON: the whole derivation incl. the trigger graph | new |
| Fire keys | from the same derivation | content |

`DERIVED_VERSION` (P7): the v1 stamp is unchanged; a v2 field set is stamped
`DERIVED_VERSION + ENGINE_V2_SUFFIX`, so a field set derived by one engine is never current
for the other (`derived_version.current_version`).

---

## 7. Data model

Plain JSON, stored per document in `doc_repo`, merged per case. P1 fixes the exact
field lists; §8 defines every enum.

### 7.0 Universal origin and derivation (on every important record)

The model must never leave it ambiguous whether something is **what a document
says** or **what the engine concluded**. Every value, provision, section attribute,
relation, claim fact and derivation step carries:

```jsonc
{
  "origin": {                             // WHERE the evidence came from (§8.14 source_type)
    "source_type": "policy_document",
    "document_role": "schedule", "document_id": "Policy.PDF", "page": 3,
    "cell": "p3.t2.r1.c3", "quote": null, "grounding": "verified",
    "source_refs": []
  },
  "derivation": {                         // HOW it was concluded; absent for a direct reading
    "method": "direct",                   // §8.14 derivation_method
    "inputs": [],                         // REQUIRED (non-empty) for every method but direct
    "output": null,
    "confidence": "high"
  }
}
```

Origin and derivation answer different questions and never share a vocabulary.
Four epistemic statuses in 03986: CEV 3,04,51,20,000 → origin `policy_document`,
method `direct`; "CEV has components X + Y + Z" → method `arithmetic`, inputs the
component value ids; "flood maps to STFI / AOG" → origin `claim_document` (the
incident report's cause), method `ontology_mapping`; "the AOG excess applies" →
method `claim_policy_derivation`, inputs the excess row and the claim peril.

**Currency** follows the same rule: `{"code": "INR", "status": "explicit",
"evidence": {"page": 2, "quote": "Sum Insured (In ₹)"}}` when the document states
it, otherwise `{"code": null, "status": "unknown", "evidence": null}`. An
application display default (showing "Rs." in an Indian workflow) is a
`system_default` of the presentation layer and is never written into the policy
model.

### 7.1 PolicyProgram and documents

```jsonc
{
  "program_family": {"value": "marine_cum_erection", "recognition": "known",   // §8.1
                     "evidence": {"page": 1, "quote": "MARINE-CUM-ERECTION INSURANCE POLICY"}},
  "documents": [
    {"doc": "Policy.PDF", "role": "schedule", "subrole": "", "page_count": 5},
    {"doc": "RT_-1_...pdf", "role": "endorsement", "subrole": "extension_of_policy", "page_count": 3}
  ],
  "core": { "insured": {...}, "insurer": {...}, "policy_no": {...}, "base_policy_no": {...},
            "extended_from": {...}, "endorsement_nos": [...], "period": {...},
            "risk_locations": [ Location ], "project": {...}, "occupancy": {...},
            "interest_insured": {...}, "voyage": {...}, "territorial_limits": {...},
            "co_insurance": CoInsurance },            // every entry carries evidence
  "sections":   [ Section ],
  "values":     [ Value ],
  "provisions": [ Provision ],
  "subjects":   [ SubjectItem ],
  "locations":  [ Location ],
  "relations":  [ Relation ],
  "references": [ Reference ],
  "state":      PolicyState,
  "quarantine": [ {"record": {...}, "why": "UNGROUNDED: figure not on page 3"} ],
  "incomplete_units": [ "p4-5" ]
}
```

### 7.2 Section

```jsonc
{
  "sid": "S1", "title": "Section I - Material Damage",           // verbatim
  "section_family": {"value": "project_material_damage", "recognition": "known"},
  "interest": "material_damage",                                 // §8.3
  "subject_matters": ["contract_works", "plant_machinery", "civil_works"],   // §8.5
  "insuring_status": "granted",                                  // §8.4
  "status_evidence": {"page": 2, "quote": "..."},
  "coverage_basis": ["contract_value"],                          // §8.6
  "path": ["Section I - Material Damage"]
}
```

### 7.3 Value — every figure and every non-monetary indicator

```jsonc
{
  "vid": "v17", "sid": "S1",
  "path": ["Section I - Material Damage", "1. Plant & Equipments to be erected", "d) On Building ..."],
  "label": "Completely erected value",
  "origin": {"source_type": "policy_document", "document_id": "Policy.PDF", "page": 3,
             "cell": "p3.t2.r1.c3", "quote": null, "grounding": "verified"},     // §7.0
  "raw": "3045120000",
  "amount": 3045120000,
  "currency": {"code": null, "status": "unknown", "evidence": null},   // §7.0: grounded or unknown, never defaulted
  "exchange_rate": null, "converted_amount": null,               // only when the policy states the rate
  "value_state": "figure",                                       // §8.11
  "value_concept": "policy_si", "value_subconcept": "project_value",   // §8.7
  "classification": {"method": "llm_classification", "rule_check": "agrees", "confidence": "high"},
  // derivation_role (operative_primary / parent_limit / component / competitor) is NOT stored
  // here: it is a result of S9 for one claim, recorded in the Derivation (§7.10)
  "coverage_basis": [], "valuation_basis": "",                   // §8.6
  "aggregation_basis": "",                                       // §8.6
  "limit_type": "monetary",                                      // monetary|percentage|time|multiple_of_excess|wording
  "percentage": null, "base_ref": null, "min": null, "max": null,
  "subject": {"section_interest": "material_damage", "subject_matter": "contract_works",
              "property_category": "", "item_id": ""},
  "scopes": {                                                    // universal scope dimensions
    "section_scope": ["S1"], "interest_scope": [], "property_scope": [], "item_scope": [],
    "location_scope": [], "peril_scope": [], "stage_scope": [], "time_scope": [],
    "territorial_scope": [], "transit_scope": [], "expense_scope": []
  },
  "total_scope": "section"                                       // model hint; S5 decides
}
```

Scopes are recorded only when the policy states them — never inferred. Every
Provision and Section can carry the same `scopes` object.

### 7.4 Relation — the knowledge graph

```jsonc
{"type": "component_of", "source": "v9", "target": "v17",
 "evidence": ["same_section", "total_like_label", "exact_arithmetic"], "strength": "strong"}
{"type": "percentage_of", "source": "v31", "target": "v17", "pct": 5,
 "evidence": ["exact_arithmetic"], "strength": "corroborative_only"}   // never a contractual base by itself
{"type": "limits",          "source": "v3",  "target": "S1"}
{"type": "deductible_for",  "source": "v40", "target": "stage:testing"}
{"type": "applies_to_location", "source": "v5", "target": "L2"}
{"type": "shares_floater_si",   "source": "LG1", "target": "v8"}
{"type": "modifies|extends|restricts|supersedes|clarifies",
 "source": "ext:v1", "target": "v17", "effective": {...}, "scope_match": "unproven",
 "modifying_wording": null, "status": "unresolved"}
```

### 7.5 Reference — dependency resolution

```jsonc
{"rid": "r3", "from": "v42", "text": "minimum of testing period excess",
 "target_type": "value|clause|memo|schedule_item|document",
 "target_id": "v40", "resolution_status": "resolved"}              // resolved|ambiguous|missing
{"rid": "r4", "from": "v42", "text": "as per Memo 6", "target_type": "memo",
 "target_id": null, "resolution_status": "missing"}                // wording unavailable — never filled from the catalogue
```

### 7.6 Provision

```jsonc
{
  "pid": "x4", "provision_type": "exclusion",                  // §8.8
  "sid": null, "path": ["Endorsements attached"],
  "title": "Exclusion of terrorism damage", "code": "ENG 003",
  "wording": "<sliced verbatim from the page between the anchors>",
  "wording_status": "present",                                 // present | referenced_unavailable
  "anchors": {"start": "...", "end": "..."},
  "evidence": {"page": 5, "grounding": "verified"},
  "limit_vid": null, "excess_vid": null,
  "scopes": {...}
}
```

### 7.7 SubjectItem, Location, CoInsurance

```jsonc
// scheduled subject matter with identifiers (MB, CPM, EEI, WTG, fire item lists)
{"subj_id": "i12", "sid": "S1", "subject_matter": "plant_machinery",
 "property_category": "induction_motor", "identifiers": {
   "serial_number": "", "asset_id": "", "wtg_id": "", "machine_no": "", "schedule_item_no": "",
   "make": "", "model": "", "capacity": "", "location": "", "aliases": []},
 "value_vid": "v33", "evidence": {...}}

// multi-location / floater
{"loc_id": "L2", "kind": "location|sub_location|building|block|warehouse|site|unit|plant",
 "address": "...", "parent": "L1", "evidence": {...}}
{"group_id": "LG1", "members": ["L1", "L2", "L3"], "shares_floater_si": "v8"}

// co-insurance: shares NEVER reduce the insured value
{"risk_basis": "100%", "shares": [{"insurer": "...", "share_pct": 50, "role": "leader"}]}
```

### 7.8 PolicyState

```jsonc
{
  "lineage": {"policy_no": "...", "base": "...", "extended_from": "...", "renewal_of": ""},
  "period": {"from": "2026-02-19T00:00:01", "to": "2027-01-31T23:59:59"},
  "break_periods": [{"from": "2026-02-01", "to": "2026-02-18", "covered": false}],
  "phases": {                                                 // allowed durations vs actual periods
    "testing":     {"allowed_duration": "1 month",   "actual": {"from": null, "to": null, "source": null}},
    "maintenance": {"allowed_duration": "12 months", "actual": {"from": null, "to": null, "source": null}},
    "transit": {...}, "storage": {...}, "erection": {...}
  },
  "temporal_triggers": [],                                     // §8.12
  "effects": [ /* typed endorsement / extension effects, §7.4 */ ],
  "loss_date": "2026-08-18",
  "status_at_loss": "in_period",                               // in_period|in_break|before_inception|after_expiry|in_extension|unresolved
  "conflicts": ["SI_CONFLICT: ..."]
}
```

### 7.9 ClaimModel (claim documents only)

*Illustrative (v0.3). The P5 contract is `model.py`: the brief fields below plus the
normalised facts — events + relations, dates per role, locations per role, subjects
with identifiers, cause statements per level with peril candidates, interests (occurred
vs claimed), values per kind, quantities per role, expense lifecycle, salvage,
recoveries, attributes, calculations, photographs, chronology, conflicts — each with
its ClaimSource. `policy_perils` below was dropped in P5 (policy knowledge, §2.8).*

```jsonc
{
  "key": "<hash of stable claim facts>",
  "loss_date": {...}, "loss_location": {...},
  "reported_cause": {"value": "<verbatim>", "evidence": [...]},
  "normalized_peril": {"value": "flood_inundation", "confidence": "high"},
  "policy_perils": ["STFI", "AOG"],
  "affected": [{"item": "DI K9 150 mm Pipe", "subject_matter": "contract_works",
                "identifiers": {}, "evidence": [...]}],
  "risk_stage": {"value": "installed", "confidence": "medium", "evidence": [...]},
  "actual_phase_dates": {"testing_start": null, "handover": null, "...": null},
  "third_party_damage": {...}, "bi_loss": {...},
  "expense_heads": [{"head": "escalation", "incurred": "unknown", "claimed": true,
                     "evidence": "estimate: 20% extra due to price hike"}],
  "values": {"estimated_loss": "...", "claim_bill": "...", "invoice": [...], "assessed": null},
  "uncertainty": [...]
}
```

### 7.10 Derivation

```jsonc
{
  "trigger_graph": [                                           // the explanation path (§9 S9)
    {"step": "claim_fact",        "value": "heavy rainfall + dam discharge", "origin": {...}},
    {"step": "peril",             "value": "flood_inundation", "derivation": {"method": "ontology_mapping"}},
    {"step": "insuring",          "value": "STFI cover: YES (v50)"},
    {"step": "exclusions",        "value": "no direct flood exclusion found"},
    {"step": "section",           "value": "S1 material damage"},
    {"step": "extensions",        "value": [...]},
    {"step": "conditions",        "value": [...]},
    {"step": "insured_interest",  "value": "contract works (S1)"},
    {"step": "operative_value",   "value": "SI_CONFLICT v17 / ext:v1"},
    {"step": "valuation_basis",   "value": "..."},
    {"step": "limits",            "value": [...]},
    {"step": "deductible",        "value": "v42 AOG excess"}
  ],
  "applicable_sections": [                                     // ALWAYS plural
    {"sid": "S1", "interest": "material_damage", "role": "primary", "why": "..."}
    // e.g. MD + BI, MD + TPL, EAR MD + ALOP: {"sid": "S3", "interest": "business_interruption", "role": "consequential"}
  ],
  "coverage_status": "covered",           // per peril / section: covered | excluded | not_granted | requires_confirmation | not_determined
  "claim_admissibility": "requires_confirmation",   // prima_facie_admissible | prima_facie_not_admissible | requires_confirmation | not_determined
  // a covered peril is NOT proof of admissibility: period, warranty, exclusion, uninsured
  // subject matter, inadequate SI / declaration and stage issues are separate inputs
  "admissibility_inputs": [{"check": "policy_period", "result": "ok"},
                           {"check": "operative_value", "result": "conflict_unresolved"}],
  "operative_value": {"vids": ["v17", "ext:v1"], "status": "conflict_unresolved", "why": "..."},
  "derivation_roles": [{"vid": "v17", "role": "operative_primary_candidate"},
                       {"vid": "v9",  "role": "component"},
                       {"vid": "v3",  "role": "limit"}],      // derivation_role lives only here
  "parent_limits": [...], "components": [...],
  "sublimits": [{"vid": "v3", "state": "potentially_applicable", "why": "wording-dependent"}],
  "excess": {"status": "selected|requires_confirmation|none", ...},
  "addons": [{"pid": "...", "state": "triggered_not_claimed", "dims": {...}}],   // §8.9
  "exclusions": [{"pid": "...", "present": true, "engagement": "not_triggered", "effect": "none"}],
  "warranties_conditions": [...],                                              // §8.10
  "rejected": [{"vid": "v12", "as": "si_component", "why": "..."}],
  "missing_information": [...],
  "confidence": "medium"
}
```

---

## 8. The ontology

All enums live in `ontology.py` / `policy_taxonomy.json`. Every list is **open**: an
unlisted value is recorded verbatim with `recognition: "unknown"`, never forced into
the nearest known value.

### 8.1 Recognition levels (all four stay fully parseable)

| Level | Meaning | Treatment |
|---|---|---|
| KNOWN FAMILY | program and sections recognised | generic rules + advisory playbook |
| KNOWN FAMILY + UNKNOWN SECTION | e.g. a new extension inside an IAR | generic section analysis for that section |
| UNKNOWN FAMILY + KNOWN INTEREST | e.g. a new package whose sections are MD / BI / liability | interest-driven rules |
| FULLY UNKNOWN | nothing recognised | generic structural extraction → generic monetary ontology → generic section / interest analysis → surveyor review |

Playbooks assist interpretation; they never decide what the policy contains.

### 8.2 Program and section family taxonomy

Families can occur as stand-alone programs or as sections of a package.

**Property / Fire:** Standard Fire & Special Perils (incl. legacy SFSP) · Bharat
Griha Raksha · Bharat Sookshma Udyam Suraksha · Bharat Laghu Udyam Suraksha ·
Property All Risks · Industrial All Risks · Mega Risk / Operational All Risks ·
Floater · Declaration · Floater Declaration · Consequential Loss / Fire LOP ·
Business Interruption · Machinery Loss of Profit · Burglary / Housebreaking ·
Money · Fidelity Guarantee · Plate Glass · Neon Sign / Signage · Portable
Equipment · Office / Shop / Business Package.

**Engineering:** CAR · EAR · Marine-cum-Erection · Machinery Breakdown · Boiler &
Pressure Plant · CPM · EEI · MLOP · Deterioration of Stock (DOS) · Civil
Engineering Completed Risks (CECR) · ALOP / DSU · Engineering Package · Project
Insurance · Operational All Risks with engineering extensions.

**Marine interfaces** (parsed because they occur inside project policies; no marine
report): Specific Voyage · Marine Cargo · Marine Open Policy · Open Cover · Sales
Turnover Policy · Inland Transit · Import · Export · Marine-cum-Erection · Stock
Throughput (STOP).

### 8.3 Section interests

`material_damage` · `business_interruption` · `liability` · `marine_transit` ·
`money` · `fidelity` · `personal_accident` · `electronic_data` ·
`increased_cost_of_working` · `deterioration_of_stock` · `other`. Values of
different interests are **never added together**.

### 8.4 Section insuring status

`granted` · `not_granted` · `optional_not_selected` · `zero_si` ·
`not_applicable_to_policy` (the policy prints "Not Applicable") · `unknown`. A
printed section heading is **not** evidence of cover.

### 8.5 Insured subject matter

`building` · `plant_machinery` · `stock` · `raw_material` · `wip` ·
`finished_goods` · `furniture_fixture` · `electrical_installation` ·
`electronic_equipment` · `civil_works` · `contract_works` · `temporary_works` ·
`existing_property` · `surrounding_property` · `cpm` · `boiler_pressure_plant` ·
`money` · `cargo` · `data_media` · `gross_profit` · `revenue` ·
`third_party_property` · `third_party_bodily_injury` · `professional_fee` ·
`expense_interest` · `other`. Hierarchy: section_interest → subject_matter →
property_category (open text, e.g. `wind_turbine_generator`) → item_id.

### 8.6 Coverage basis, valuation basis, aggregation basis

- **coverage_basis** (how the insured amount operates): full_value · first_loss
  (with %) · agreed_value · declaration · floater · floater_declaration ·
  reinstatement · market_value · replacement_value · new_replacement_value ·
  book_value · indemnity · turnover · gross_profit · contract_value.
- **valuation_basis** (how value is measured): reinstatement · replacement ·
  market · invoice · invoice + x% · CIF · CIF + x% · landed cost · agreed · book.
- **aggregation_basis** (how limits combine): each_item · each_machine ·
  each_location · any_one_location · any_one_event · any_one_occurrence ·
  any_one_accident · each_and_every_loss · any_one_conveyance · any_one_vessel ·
  any_one_bottom · annual_aggregate · policy_aggregate · section_aggregate ·
  all_locations · shared_floater.

### 8.7 `value_concept` (the golden question)

`value_concept` is the ONE canonical name for what an amount represents. There is no
separate "class" field. Whether a value is *the* operative insured value for a claim
is a **derivation role** (`operative_primary`, `component`, `limit`, `competitor` …)
recorded only in the Derivation (§7.10), never stored on the value.

| `value_concept` | Meaning | Can take the derivation role `operative_primary`? |
|---|---|---|
| `policy_si` | value of the insured subject matter / interest as the policy declares it (total, section, category, item, project value, gross profit, annual / open SI) | yes, subject to §9 S9 |
| `si_component` | part of a policy SI (structural evidence, §9 S5) | no — explanatory |
| `declared_value` | a value the insured declares (stock declaration, consignment declaration) | only if the policy makes it operative |
| `invoice_value` | an invoice amount stated in a document | no — never a policy SI |
| `replacement_value` | a replacement cost stated in a document | no |
| `market_value` | a market value stated in a document | no |
| `claim_value` | a claimed / estimated amount | **never** |
| `assessed_value` | a surveyor-assessed amount | **never** |
| `sublimit` | narrower cap in a circumstance | no |
| `addon_limit` | extension / expense allowance | no |
| `liability_limit` | third-party liability | no (governing limit only on a liability claim) |
| `deductible` | retained by the insured (monetary, %, time) | no |
| `premium_tax` | premium, GST, stamp duty, installment, brokerage | **never** |
| `cover_indicator` | YES / NO / Included / DE-4 / clause reference | no |
| `unknown` | not determinable | no; surveyor candidate |

Orthogonal attributes, never folded into `value_concept`: `coverage_basis`,
`valuation_basis`, `aggregation_basis` (§8.6), `limit_type` (monetary / percentage
/ time / multiple_of_excess / wording) and `value_state` (§8.11). A schedule cell
that states only a basis ("Market Value") keeps the `value_concept` of its row,
`value_state = wording` and `valuation_basis = market`. Percentage caps are
`limit_type = percentage` with `percentage` + `base_ref`, never converted unless the
base is a single grounded value. A claim invoice appearing inside a policy PDF can
never contaminate policy SI.

### 8.8 Provision ontology

`insuring_clause` · `definition` · `basis_of_settlement` · `valuation_clause` ·
`average_clause` · `condition_precedent` · `condition_subsequent` · `warranty` ·
`exclusion` · `extension` · `addon_cover` · `memorandum` · `special_condition` ·
`endorsement` · `deductible_clause` · `limit_clause` · `notification_condition` ·
`claims_condition` · `subrogation` · `contribution` · `salvage` ·
`reinstatement` · `cancellation` · `jurisdiction` · `cover_wording` · `other`.
The parser knows them all; the report prints only what §17 approves.

### 8.9 Add-on / extension states

Internal dimensions: `granted` · `triggered` · `incurred` · `claimed` ·
`supported` · `assessed` (each true / false / unknown). Derived state:

| State | Meaning | Client report |
|---|---|---|
| `not_granted` | limit declared zero / "NO" / not selected | no |
| `not_triggered` | facts do not engage it | no |
| `triggered_not_claimed` | granted, engaged, no claim for it yet (available but not claimed) | no — surveyor sees it; later documents can promote it without re-reading the policy |
| `claimed_pending_support` | claimed, evidence not yet sufficient | no |
| `applicable` | granted, triggered, claimed, supported | **yes** |
| `requires_confirmation` | wording or facts ambiguous | no |

### 8.10 Exclusion, warranty and condition dimensions

- **Exclusion:** `present` (contractually present) · `engagement` (direct /
  potential / not_triggered / insufficient_facts) · `effect` (excludes /
  restricts / none / unknown_pending_facts).
- **Warranty / condition:** `present` · `applicable` (to this interest / stage) ·
  `compliance` (verified / breached / unknown) · `consequence_known` (true / false,
  from the wording). Breach is never inferred.

### 8.11 Value states

`figure` · `declared_zero` ("0", "0.00") · `blank` · `nil` · `na` ·
`not_covered` · `not_selected` ("not selected" / "not opted" — an optional cover not
taken, not a cover the policy denies) · `included` · `covered` · `yes` · `no` ·
`dash` ("—") · `as_per_annexure` / `as_per_reference` · `wording` · `unknown` (printed
but readable as no state — never collapsed into blank). Each means something different
and is a golden category of its own (§14.3).

### 8.12 Temporal triggers and document roles

- **Temporal triggers:** policy period · break period · retroactive date ·
  discovery period · reporting period · testing commencement / end · maintenance
  period · transit attachment / termination · warehouse-to-warehouse · cessation of
  work · occupation / use · handover · taking-over certificate · extension period.
  Each has an allowed duration (from the policy) and an actual period (from
  evidence); never derive the actual from the allowed.
- **Document roles** (hierarchical role + subrole, not mutually exclusive):
  `schedule` · `endorsement` (subroles: `extension_of_policy`,
  `premium_endorsement`, `modification`, `cancellation`) · `annexure` (subroles:
  `schedule_annexure`, `insured_item_list`, `co_insurance_schedule`) · `wording` ·
  `certificate` · `declaration` · `claim_form` · `policy_candidate` (policy-looking,
  exact role not established — read, never discarded) · `unknown` (no evidence either
  way) · `not_policy` (only on AFFIRMATIVE evidence: survey / police / invoice /
  statement signals, or a non-policy title at the head of page 1 before any policy
  title). The schedule to read is chosen only among policy-capable roles; with none,
  there is no schedule candidate (`None`) — a non-policy document is never promoted.

### 8.13 Peril ontology (`perils.json`)

Cause wording → normalised peril CANDIDATES (flood / inundated → flood_inundation;
theft / stolen / took away → theft_burglary; overturned → overturning; rain entered →
rain + water_ingress …). Advisory reference data: aliases only, several candidates may
match, a negated alias is not a candidate, unmatched wording stays verbatim as an
unknown term. The reported wording is always kept. **P5 (2026-09-27):** the file
carries NO policy peril family, cover, exclusion or insurer meaning; the peril →
policy-family mapping (STFI, AOG, BURGLARY, MB, marine perils …) is policy knowledge
and moves to the P6 derivation (`policy_taxonomy.json`).

### 8.14 Origin types and derivation methods (§7.0)

- **origin.source_type** (WHERE): `policy_document` · `endorsement` ·
  `claim_document` · `website_api` · `user_manual` · `system_default` · `unknown`.
  Derived / model states are never sources.
- **derivation.method** (HOW): `direct` · `arithmetic` · `reference_resolution` ·
  `ontology_mapping` · `llm_classification` · `rule` · `claim_policy_derivation`.
  Every method except `direct` names its input evidence references.
- A `system_default` is never a contract fact and never reaches the policy model.
- **Hard invariant:** a policy-side value (`policy_si`, `si_component`, `sublimit`,
  `addon_limit`, `liability_limit`, `deductible`) needs origin `policy_document` or
  `endorsement`. Amounts from a claim form, invoice, estimate, reserve, survey,
  assessment or the website API are claim-side (`claim_value`, `invoice_value`,
  `assessed_value` …) and never become policy values because they resemble one.
- **Reason codes:** every human-readable `why` travels with a stable `reason_code`
  (controlled list in the ontology); text may change, codes do not.

### 8.15 Coverage status vs claim admissibility

- **coverage_status** (per peril / section): `covered` · `excluded` · `not_granted` ·
  `requires_confirmation` · `not_determined` · `mixed`.
- **claim_admissibility** (whole claim, prima facie on the documents supplied):
  `prima_facie_admissible` · `prima_facie_not_admissible` · `requires_confirmation`
  · `not_determined` · `mixed` — computed from coverage status AND policy period, stage,
  insured subject matter, operative value / declaration adequacy, warranties and
  exclusions. A covered peril alone never makes a claim admissible; an input that is not
  supplied is never counted as met. Report terminology is decided by the report layer;
  internally the two stay separate.
- **`mixed` (C10, internal)** — a claim made of parts (sections, interests, events) whose
  parts all have DEFINITE results that differ (covered + excluded, covered + not_granted,
  excluded + not_granted; admissible + not admissible) is a known mixture, never
  `requires_confirmation` merely because the parts differ. An open part keeps the whole
  open (`not_determined`, then `requires_confirmation`, win over `mixed`); equal parts keep
  their result; every part keeps its own result. One lattice (`derive.combine`) serves
  coverage and admissibility. P7 wording: the client report states NO overall result (§17 Q6
  — none is printed today); `mixed` and every part's own result stay in `_policy_derivation`
  and reach the surveyor as one `COVERAGE_MIXED` note naming each part.

### 8.16 Resolution vocabulary and open / closed lists

- `requires_confirmation` — a KNOWN missing fact decides it (named in
  `missing_fact`). `not_determined` — the supplied contract / evidence does not
  establish a determinate answer or even the decision rule. `conflict_unresolved` —
  two or more grounded answers with overlapping scope and no established
  relationship. Used per object type (operative value, excess, sublimit, add-on,
  coverage, admissibility).
- **Close the control vocabulary, keep the domain vocabulary extensible.** Control
  lists (code branches on them) are closed. Domain lists (program / section family,
  subject matter, property category, location type, the three bases, document
  subrole, temporal trigger, risk stage, peril, expense head) accept an unseen value
  as `{"value": "<verbatim>", "recognition": "unknown"}` — an unseen valid policy
  never fails parsing. Source of truth: `backend/data/policy_ontology.json`
  (`kind`).
- **Endorsement effects:** a `supersedes` / `modifies` / `extends` / `restricts`
  relation of strength `strong` requires a target, an effective period,
  `scope_match = confirmed` and modifying wording. Same policy number or a later
  document date alone never establishes it.

---

## 9. Stage-by-stage design

### S0 — Layout, tables, headings, units, document roles (deterministic)

- Page model from text the pipeline already holds (no new OCR), page kind as
  `_PAGE_KINDS` records it.
- **Tables → grids** from three encodings: pdfplumber `[TABLE]` pipe rows
  (multi-line cells: a physical line with fewer separators continues the previous
  row's open cell), markdown pipe tables, HTML tables. Flattened OCR text → quotes-
  only mode.
- **Header binding** to column headers and captions; **cross-page continuation**
  (03986: "Earth Quake Cover" header on page 4, "1 | YES" on page 5).
- **Lossless check** (cell texts concatenate back to the source); failures counted
  and passed on as plain text.
- **Heading tree** → every line / table gets a path.
- **Plumber duplication:** pdfplumber pages carry flowed text (one long line) AND
  the tables; P2 measures whether table-covered spans can be cut reliably,
  otherwise both copies go and tables are authoritative for values.
- **Structural units**; windows built from whole units.
- **Document role + subrole** (§8.12), keeping the safety property that a case's
  best policy document is always read. Signals in `policy_taxonomy.json`.
- **Text hygiene:** mojibake repair; ₹ glyph variants (incl. the backtick some PDFs
  render).
- The v1 ENDORSEMENT regex (`doc_repo.py:106`, Appendix C) is v1 code and is NOT
  touched by S0; P7 leaves it (it is shared v1 classification — fixing it changes v1 output);
  on request. S0 roles replace it for v2.

Render for the model:

```
[TABLE p3.t2 | caption: d ) On Building in which the above Plant and Machinery is to be erected]
  header: Sl. No. | a) Permanent Civil Engineering Works | b) Temporary Works | Completely erected value
  r1: [c0 Sl. No.=1] [c1 a) Permanent Civil Engineering Works=799761050] [c2 b) Temporary Works=0] [c3 Completely erected value=3045120000]
[/TABLE]
```

### S1 — Program, sections and recognition

Deterministic first pass (title + signals) → program family, candidate sections,
recognition level; confirmed or corrected by the model inside S2. Disagreement is a
surveyor note. `detect_profile()` never changes a chosen sub_type.

### S2 — The policy read (LLM, deep, one call per unit-window)

- Output: program, sections (family, interest, subject matters, insuring status,
  coverage basis), values (cell / quote cited, value_concept, bases, currency, scopes, origin),
  provisions (typed per §8.8, anchored), subject items with identifiers, locations,
  co-insurance, document role, typed endorsement effects (§11.2).
- **Role-specific reads:** endorsement / extension → its effects (what, original,
  revised, effective from / to, scope, modifying wording); annexure → item list with
  identifiers; declaration → declared values and dates; certificate → identity only.
- **Wording booklets:** exhaustive **structural index** — every provision typed,
  titled, anchored and grounded, with its section scope — at a lighter prompt. The
  derivation later loads only structurally relevant provisions from that index.
  Nothing from the clause catalogue is ever stored as contract wording.
- Completion contract: `call_with_completion`; decomposition by unit list (bounded
  by `_RECOVERY_MAX_*`); holes named. Serial prime. NO relevance, NO loss context.

### S3 — Grounding (deterministic)

1. Cell citation → figure text from the cell (a wrong table / cell / page, or the
   figure printed elsewhere → `GROUNDING_CELL_MISMATCH` / `GROUNDING_PAGE_MISMATCH`;
   a different figure in the cell → `NUMERIC_CONFLICT`).
2. Quote → found on the cited page exactly → VERIFIED; only after a representation
   change (whitespace, comma placement, rupee glyph, mojibake, ligature, OCR 0/O 1/l in
   a digit run) → FUZZY; not found → **UNGROUNDED** → quarantine (`UNGROUNDED_VALUE`),
   never selectable. A quote that matches several printed elements must be
   disambiguated by its row label or the proposal's label, else
   `GROUNDING_CELL_MISMATCH`.
3. Page reconciliation is METADATA beside the status (`page_reconciled`,
   `source_page`, `pdf_page`, `printed_page`): allowed only when the cited page is the
   number PRINTED on the page carrying the evidence ('Page N of M', or a line that is
   only 'Page N') and the evidence is not on the cited structural page.
4. Amount and currency are read from the evidence; the proposal's number and
   currency are only compared (`CURRENCY_UNGROUNDED` when they differ or the evidence
   states none).
5. Label / heading must be the evidence's own (`GROUNDING_LABEL_MISMATCH`).
6. A policy-side concept from a claim-side / external source →
   `CLAIM_VALUE_NOT_POLICY`; from a document whose role is unconfirmed →
   `POLICY_SOURCE_UNCONFIRMED`; a concept every printed label signal contradicts →
   `VALUE_CONCEPT_DISAGREEMENT` (flagged, never re-assigned).

### S4 — Normalisation (deterministic)

Amounts with currency (INR / USD / EUR / GBP / JPY … ; multi-currency schedules;
no conversion without a stated rate), percentages, multipliers, formulas (structure;
computed only with grounded, uniquely bound bases), dates (ambiguity kept), periods,
references (unresolved), value states (§8.11). P3 never ASSIGNS a value_concept — it
only flags disagreement (S3 step 6). Continuation merge and dedupe of duplicate
representations belong to S5 (P4).

### S5 — Structural evidence, relations, references (deterministic)

- **Arithmetic is corroborative structural evidence, never proof alone.** A value is
  re-parented as a total and its addends reclassified `si_component` only when **at
  least two** of these hold: same table / section · total-like label · compatible
  parent heading · exact arithmetic reconciliation · column relationship ·
  cross-reference wording. Otherwise the relation is recorded as a candidate and
  flagged.
- **Percentage relations** (a limit = exact x% of another value) are recorded as
  `corroborative_only`; they never establish a clause's contractual base — the
  wording or structure must.
- Printed totals that do not add up → `TOTAL_MISMATCH` (never repaired).
- **Reference resolution** (min_ref, "as per 1(b)", "as per Memo 6", schedule item,
  as-per clause): resolved / ambiguous / missing. Unresolved references are never
  interpreted as if their wording were known; `REFERENCE_UNRESOLVED` names them.
- Checks: premium math, co-insurance total (shares never reduce the insured value),
  duplicate excess collapsed by parsed formula.

### S6 — Policy state at the loss date (deterministic)

- Lineage (policy no., base, extended-from, renewal suffix via `_same_policy`).
- Periods, break periods, phases (allowed duration vs actual period), temporal
  triggers (§8.12).
- **Typed effects, not automatic supersession.** An endorsement / extension / later
  document overrides earlier wording ONLY when (1) it applies to the same policy /
  section / interest, (2) it is effective on the loss date, and (3) its wording
  actually modifies / replaces the provision. Effect types: supersedes · modifies ·
  extends · restricts · clarifies · references. Document order or document type
  alone never decides which provision governs; when the three conditions are not
  all established, the relationship stays unresolved.
- Unproven relationships between grounded values with overlapping scope →
  `SI_CONFLICT` / `FACT_CONFLICT`, status unresolved, both values kept.
- Builds on `apply_policy_identity` (which keeps writing `_policy_identity`).

### S7 — Claim model (claim documents only; rules first)

*P5 as built:* every occurrence reading kept (API and documents alike); the brief's
loss date only where the readings agree, otherwise a DATE_CONFLICT for the surveyor.
Deterministic facets (reported causes verbatim; estimated vs
claim vs invoice vs assessed values never merged; affected items via
`pick_loss_item_list` with identifiers; actual phase dates when stated), peril
normalisation, expense-head detection (incurred / claimed separately), stage
evidence. Optional ONE classify call for unsettled facets, claim facts only,
"unknown" first-class (§11.3); cached by claim key. Renders the S8 loss brief (no
policy values).

### S8 — Mapping: the ONE relevance judgement (LLM, classify tier)

Same guarantees as today (one stage, every row reaches it, no bundle, no figures,
batching, truncated → nothing applied, cached). New: row facets (value_concept, section
family / interest / status, subject matter, bases, scopes, limit wording) and the
answers per type — coverage rows true / false / uncertain (+ `maps_affected_subject`
for insured-value rows); exclusions direct / potential / not_triggered /
insufficient; warranties / conditions applicable / not / insufficient; sublimit
clauses a structured characterisation of their trigger (what circumstance, which
stage / location / conveyance) that S9 evaluates against the claim facts — so a
clause like the Location Clause is interpreted from its full wording, then decided
deterministically.

### S9 — Derivation engine (deterministic)

1. **Coverage trigger graph:** claim fact → normalised peril → insuring clause /
   cover indicator → exclusion check → section → extension / add-on → condition /
   warranty → insured interest → operative insured value → valuation / settlement
   basis → applicable limit / sublimit → deductible. Each node records its origin
   and derivation (§7.0); the graph is the Builder's explanation path. (The order is
   for explanation; computation need not be sequential.)
2. **Validity** from S6.
3. **Applicable sections — always a list:** interest × insuring status × peril × S8
   verdicts, each with a role (`primary`, `consequential`, `liability`, …). One
   occurrence can engage MD + BI, MD + TPL, EAR MD + ALOP.
3a. **Coverage status vs admissibility (§8.15):** coverage status per peril /
   section; claim admissibility separately, from coverage status plus period, stage,
   subject matter, operative value / declaration adequacy, warranties and exclusions.
4. **Operative insured value:** select the **most specific operative insured-value
   node that contractually measures the damaged interest**, and separately retain all
   parent limits and narrower caps. Operative-ness depends on whether the item /
   location / category value is independently operative, floater / declaration
   structure, where average applies, and the schedule wording; a scheduled item SI is
   preferred only when it is operative; for project programs the project value
   (CEV / contract works) measures project works. The chosen node gets the derivation
   role `operative_primary`; its value keeps `value_concept = policy_si`. Grounded
   competing values with an unproven relationship → `conflict_unresolved`, nothing
   auto-printed. An affected item that matches more than one scheduled item (e.g. an
   incomplete serial) → `item_unresolved` with the candidates.
5. **Components** kept internally; shown only to explain the affected interest
   (§17 Q2).
6. **Sublimits** evaluated from S8's characterisation + claim facts: triggered /
   not_triggered / potentially_applicable (wording-dependent).
7. **Excess engine:** section → peril-specific override → stage → basis / min / max
   (references resolved or flagged) → one survivor selected; ambiguity →
   `requires_confirmation` + candidates + missing fact. Never computes a rupee
   excess.
8. **Add-on / exclusion / warranty states** per §8.9 – §8.10.
9. **Negative reasoning** for every competitor (deterministic templates).
10. **Missing information** — only outcome-changing facts, each with what resolves
    it.
11. **Confidence gate:** HIGH may auto-select if deterministic checks pass; MEDIUM
    is shown and confirmable by the surveyor; LOW / UNKNOWN never auto-print a
    material conclusion.

Surveyor selections always win. The provision-list cap still applies last.

### S10 — Report adapter (deterministic)

Derivation → §6.4 fields (Engineering and Fire), preserving every metadata key,
position-keyed state rules, protected sources and surveyor-only notes;
`_policy_derivation` for the Builder.

---

## 10. Family catalogue (open-ended)

`backend/data/policy_taxonomy.json` holds, per family: recognition signals, typical
sections / interests / subject matters, usual coverage and aggregation bases,
typical insured-value structure, typical sublimits and triggers, excess patterns,
pitfalls. **Advisory only:** it helps interpret what is present, never asserts what
is present, and a family missing from it degrades to the generic rules (§8.1).

Typical structures (advisory):

| Family | Typical operative insured value | Pitfalls |
|---|---|---|
| SFSP / Bharat / property | affected subject matter's category or item value; total only for aggregate / floater context | floater (shared SI), declaration (maximum vs declared), first loss, reinstatement vs market, theft not a fire peril |
| IAR / Mega / Operational All Risks | MD location / category value | never add BI; MB / boiler extensions are their own sections |
| BI / Fire LOP / MLOP | gross profit SI + indemnity period | time excess; never an MD value |
| Burglary / money / fidelity / plate glass / signage / portable | category or item value; first-loss % | per-location limits; declared zero = no cover |
| Package (Sookshma / office / shop) | per section | insuring status per section; "Not Applicable" headings |
| CAR / EAR / MCE / project | project value (contract works / CEV) | components; TPL section; CPM separate; stage decides excess; transit vs site regime |
| CECR | completed civil works value | occupation / handover triggers |
| MB / BPP / CPM / EEI | the operative scheduled item value | per-machine excess base; identifiers; surrounding property / TPL sections |
| DOS | stock value under refrigeration | linked MB event |
| ALOP / DSU | ALOP SI + indemnity period | scheduled commercial operation date; never MD |
| Marine interfaces | consignment value on the valuation basis | annual / open SI ≠ consignment value; per sending / conveyance limits |

---

## 11. Prompts

### 11.1 Where each part of the master prompt lives

| Master prompt section | Lives in |
|---|---|
| I fundamental principle | S2 prompt (classification) + S9 (selection) |
| II reading procedure, hierarchy | S0 + S2 (`path`) |
| III family identification | S1 + S2, with the §8.1 recognition levels |
| IV policy core | S2 (`core`) |
| V claim context | S7 |
| VI monetary ontology | S2 (value_concept §8.7) + S4 rules |
| VII SI hierarchy | S9 step 4 (operative node) |
| VIII–XVI family logic | taxonomy (advisory) + S9 + S8 facets |
| XVII add-ons | S8 + S9 states (§8.9) |
| XVIII exclusions | S8 + §8.10 dimensions |
| XIX warranties | S8 + §8.10 dimensions |
| XX excess | S9 excess engine |
| XXI endorsements | S6 typed effects |
| XXII non-monetary | S2 (`cover_indicator`, value states) |
| XXIII arithmetic | S5 (corroborative evidence) |
| XXIV negative reasoning | S9 |
| XXV confidence | S9 gate; "unknown" everywhere |
| XXVI–XXVII outputs | §7 model; §7.10 derivation |
| XXVIII report rule | S10 + fail-closed rules |
| XXIX quality check | S3 + S5 + scorecard |

### 11.2 The policy read — draft (finalised in P8 as `extract.READ_RULES`; the draft below is the design record)

```
POLICY READ — structure, meaning and evidence

You are reading ONE insurance document ('{fn}', {span}) the way an experienced
insurance surveyor reads a policy. You EXTRACT and CLASSIFY. You do NOT judge
whether anything applies to a claim: no claim is shown to you, on purpose.

Pre-processing: [pN] marks page N; [H1]/[H2]/[H3] mark printed headings; every
table is [TABLE <id> | caption: ...] with cells [c<k> <column header>=<text>]
addressed <table id>.r<row>.c<col>.

Return STRICT JSON with exactly these keys:
{"document_role": {...}, "program": {...}, "core": {...}, "sections": [...],
 "values": [...], "provisions": [...], "subjects": [...], "locations": [...],
 "effects": [...]}

RULES
1. EVIDENCE FOR EVERY VALUE: a table value cites its cell; a running-text value gives
   the SHORTEST verbatim quote containing its label and figure, and its page. Never
   type a figure that is not inside the cited cell or quote.
2. VALUE_CONCEPT BEFORE VALUE: for every figure answer "what does this amount represent
   economically and contractually?" and choose ONE value_concept from the list (synthetic
   definitions follow). Decide from label, column header, caption, section heading
   and parent row — NEVER from the number's size or position. Unsure -> "unknown".
3. PROGRAM ≠ SECTION: name the program family AND, for every section, its own family,
   interest, subject matters and insuring status (granted / not granted / optional
   not selected / zero SI / "not applicable" printed / unknown). A printed heading
   is not proof of cover. An unfamiliar family is written verbatim, never forced
   into a known one.
4. HIERARCHY: "path" = headings above the value. A figure printed as a column of a
   sub-item's table may still be a section TOTAL: say so in "total_scope"; it is
   verified separately.
5. BASES: coverage_basis, valuation_basis, aggregation_basis — only when printed.
6. CURRENCY: the currency marker as printed; never convert.
7. SCOPES: section, interest, property, item, location, peril, stage, time,
   territorial, transit, expense — only when stated, never inferred.
8. NEVER an insured value: premium, tax, stamp duty, installment, brokerage, claim
   or estimate, invoice, assessed value, excess, percentage, per-conveyance /
   per-location / any-one-accident limit, add-on limit, liability limit.
9. PROVISIONS: type from the provision list, printed title, code, first and last
   8-12 words verbatim (anchors), page. A referenced but absent wording ("as per
   Memo 6") is recorded as a reference, never paraphrased.
10. SUBJECTS: individually scheduled items with every printed identifier (serial,
   asset / machine / WTG no., schedule item no., make, model, capacity, location).
11. EFFECTS (endorsement / extension / declaration): each change — what (quote),
   original value if stated, revised value, effective from / to, which section /
   interest it touches, and whether the wording says it replaces, modifies, extends,
   restricts or clarifies. Do not assume it replaces anything.
12. PRESERVE EMPTY / ZERO / NIL / NA / "—" / "As per Annexure" exactly as printed.
13. NO RELEVANCE and no claim reasoning.
14. Only this text: other parts are read separately and merged.
```

### 11.3 Claim facets — draft (classify tier, optional)

As v0.1, with `subject_matter` from §8.5, expense heads split into `incurred` and
`claimed`, actual phase dates only when a claim / project record states them, and
"unknown" everywhere a fact is not stated.

### 11.4 Mapping — draft (classify tier; replaces the re-judge prompt)

Today's `_REJUDGE_PROMPT` principles kept (three states, never true to be safe,
reported ≠ established, exclusion conservatism, no size judgement), plus the row
facets, the per-type answer sets of S8, `maps_affected_subject`, and a structured
trigger characterisation for sublimit / extension clauses. Figures withheld.

---

## 12. Anti-hallucination controls

| Control | Prevents |
|---|---|
| Cell citations / quotes; amounts parsed by code | invented / altered figures |
| Grounding + quarantine | values not on the page reaching the report |
| Anchored provisions; referenced-but-absent wording marked unavailable | paraphrased / invented / catalogue-substituted wording |
| Deterministic header binding | label–value mis-binding |
| Conservative value_concept rules | role confusion |
| ≥ 2-signal structural evidence; percentages corroborative only | mis-parenting, invented contractual bases |
| Typed endorsement effects with scope + date + wording | a superseding value assumed |
| Allowed duration ≠ actual period | invented testing / transit dates |
| Claim model from claim documents only; "unknown" first-class | invented loss facts |
| Add-on / exclusion / warranty dimensions | "could apply" treated as "applies"; inferred breach |
| Confidence gate | low-confidence conclusions printed |
| Deterministic negative reasoning | invented justifications |
| Completion contract | partial answers stored as complete |
| `must_not_infer` goldens + scorecard | silent regressions |

---

## 13. Cost model

| Stage | v1 calls | v2 calls | Tier | Note |
|---|---|---|---|---|
| Flat menu on a policy schedule | 1 per window (Engineering) | 0 | deep | saving |
| Policy read (schedule / endorsement / annexure) | 1 per window | 1 per unit-window | deep | richer output, offset by cell ids and anchors |
| Wording booklet index | (read as policy today) | 1 per unit-window, lighter prompt | deep or classify — measured in P8 | no reasoning, indexing only |
| Recovery | ≤ 7 per window | same bound | deep | unchanged |
| Claim facets | 0 | 0–1 per case | classify | cached |
| Mapping | ⌈rows / 120⌉ per policy doc | same | classify | only structurally relevant wording provisions sent |
| Everything else | 0 | 0 | — | deterministic |

Measured with `tools/bench_pipeline.py` (calls, prompt bytes, cached-prefix bytes,
FIELD KEY SET). Targets: Engineering ≤ v1 calls, ≤ +10% prompt bytes; Fire ±10%;
key set unchanged except the one new surveyor-only key.

---

## 14. Offline testing strategy and golden specification

### 14.1 Corpus (all local, zero cost)

- Stored real policy texts in `storage/ocr_cache`: 03790, 03843, 03887, 03888,
  03986 (+ extension), 03989, 04118 (+ annexure).
- 17 digital policy PDFs in `Cases/` (pdfplumber, no network): burglary × 5,
  IAR + BI + MB × 3, EAR × 6, package × 2, marine (STOP) × 1 (three duplicate stored
  cases).
- Synthetic fixtures (`tools/golden/policy/synthetic/`), every table encoding
  (plumber, markdown, HTML, flattened OCR).

Real-case tests SKIP with a message when the case is absent; synthetic tests always
run.

### 14.2 Golden format (defined in P0A, filled in P0B)

```jsonc
{
  "id": "03986", "kind": "real|synthetic",
  "policy_truth": {                      // scored as EXTRACTION precision
    "program_family": "...", "documents": [{"doc": "...", "role": "...", "subrole": "..."}],
    "sections": [{"title": "...", "family": "...", "interest": "...", "insuring_status": "..."}],
    "values": [{"label": "...", "amount": 0,
                "currency": {"code": null, "status": "explicit|unknown"},
                "value_concept": "...", "value_state": "...", "coverage_basis": "",
                "valuation_basis": "", "aggregation_basis": "", "limit_type": "",
                "origin": {"source_type": "policy_document", "page": 0}}],
    "provisions": [{"title": "...", "type": "..."}],
    "relations": [...], "references": [{"text": "...", "resolution_status": "..."}],
    "state": {...}
  },
  "claim_truth": {                       // scored as CLAIM-MODEL precision
    "loss_date": "...", "reported_cause": "...", "normalized_peril": "...",
    "affected": [...], "risk_stage": "...", "expense_heads": [...], "tp_damage": false
  },
  "expected_derivation": {               // scored as DERIVATION precision
    "applicable_sections": [{"sid": "...", "interest": "...", "role": "primary"}],   // always a list
    "coverage_status": "...", "claim_admissibility": "...",
    "operative_value": {"status": "resolved|conflict_unresolved|item_unresolved", "...": "..."},
    "sublimits": [...],
    "excess": {...}, "addons": [...], "exclusions": [...], "warranties": [...],
    "missing_information": [...]
  },
  "must_extract":             ["CEV", "Rail/Road limit", "Location Clause limit", "AOG excess"],
  "must_not_infer":           ["testing had started", "Location Clause definitely applies",
                               "extension SI supersedes CEV"],
  "must_never_be_primary_si": ["TPL limit", "debris removal", "professional fees"]
}
```

A JSON schema for this format ships in P0A (`tools/golden/policy/golden.schema.json`)
and the scorecard validates every golden against it.

**Golden sufficiency (P6 normalisation, permanent).** A NORMATIVE golden (synthetic, or
real + confirmed) states a definite contractual result only with evidence of the kind that
result needs in its OWN truth — present provision `wording` (never with
`referenced_unavailable`), stated `scopes` on sections / values / provisions (a
`stage_boundary` only beside a `stage_scope`), cover indicators, a policy `state`, and
claim facts in `claim_truth.interests` with their claim sources. A program / section family
name is never such evidence. `tools/policy_golden.py::sufficiency_errors` enforces it at
validation (grant for THIS peril, stage inside a regime, period, liability /
consequential response, exclusion effect and engagement, warranty facts, stage-specific
limits and a named clause's own scope, excess choice, add-on triggers, and a stated
negating fact behind every negative result); the replay then proves the engine reaches the
result from that evidence. The guard checks the DIRECTION of that evidence, never its mere
presence (A44 – A47): a negative needs the claim fact definitively OUTSIDE the stated scope
(inside, possible, boundary or unknown never negate), a denying indicator counts only for the
loss's own peril, an interest is never a cause, the loss date must lie where the expected
admissibility says, and a positive result never stands against a stated negating fact.

### 14.3 Adversarial fixtures (P0B)

- **Identical amounts:** Total SI ₹10 Cr · Per Location ₹10 Cr · TPL ₹10 Cr ·
  Debris ₹10 Cr · Premium ₹10 Cr · Claim estimate ₹10 Cr — `value_concept` must
  come from context.
- **Coincidental sums:** Building ₹5 Cr · Stock ₹7 Cr · Total ₹12 Cr · Debris
  ₹12 Cr (debris must never become a total or a component).
- **Same figure, different roles:** Machine A ₹25 Cr · aggregate MB ₹25 Cr · any one
  loss limit ₹25 Cr.
- **Floater:** location values + total per location + floater SI — the operative
  node depends on the floater wording.
- **Value states:** 0 · 0.00 · NIL · NA · Not Covered · Included · blank · — ·
  As per Annexure · Covered · YES · NO.
- **Package headings:** 12 section headings, 5 insured, others "Not Applicable" /
  blank.
- **Endorsement scope:** an endorsement modifying Section III must not touch
  Section I.
- **Unresolved references:** "as per Memo 6" with no Memo in the documents.
- **Currency:** a USD import line in an INR schedule, no exchange rate.
- **Claim invoice inside the policy PDF.**
- **Co-insurance:** leader 50% — the insured value is not halved.
- **Unknown family:** a package of invented section names with standard interests.
- **No stated currency:** amounts with no currency marker anywhere → currency
  `unknown`, never INR.

### 14.3a Uncertainty goldens (the correct answer is deliberately incomplete)

A perfect engine knows when the evidence does not permit an answer. Each of these
FAILS if the engine produces a definite answer:

| Golden | Policy | Claim | Expected |
|---|---|---|---|
| U-A | testing excess and erection excess both exist | machine installed; testing commencement unknown | excess `requires_confirmation`, missing fact = testing start |
| U-B | base SI + extension SI, extension wording unclear | loss inside both periods | operative value `conflict_unresolved` |
| U-C | location limit exists | location known; clause trigger not conclusively established | sublimit `potentially_applicable` |
| U-D | annexure lists machines A and B | serial number incomplete (matches both) | affected item `item_unresolved` between A / B |
| U-E | "as per Memo 6" referenced, Memo absent | any | reference `missing`; nothing filled from the catalogue |
| U-F | STFI covered | flood; warranty compliance unknown | coverage_status `covered`, claim_admissibility `requires_confirmation` |

### 14.4 Scenario variance (anti-overfitting)

Each major policy fixture carries several claims. For the marine-cum-erection
fixture: A — truck overturns during inland transit; B — flood damages material
stored at site; C — flood damages already-erected pipeline; D — failure during
testing; E — third-party house damaged during erection; F — no material damage,
only ALOP delay. The same policy must produce different sections, insured values,
limits, excess and clauses per scenario. Equivalent matrices for SFSP / floater,
burglary, package, IAR + BI, MB + annexure, CAR + TPL, EEI.

### 14.5 Suites

| Suite | Phase | Covers |
|---|---|---|
| `test_policy_golden_spec.py` | P0A/P0B, P6 | every golden validates against the schema; scorecard runs; the golden-sufficiency guard refuses each definite result without its evidence (family names never count; drafts advisory) |
| `test_policy_model.py` | P1 | records round-trip; enums; open-value handling; data files free of case literals |
| `test_policy_layout.py` | P2 | table encodings, binding, captions, cross-page, lossless, heading tree, units, roles + subroles, mojibake |
| `test_policy_numbers.py` | P3 | amounts + currency, %, formulas, durations, value states; grounding incl. hallucination fixtures |
| `test_policy_reconcile.py` | P4 | 2-signal rule, coincidental sums rejected, percentage corroboration, references, typed effects, state |
| `test_policy_claim.py` | P5 | events, cause vs peril, dates per role, subjects / identifiers, MD vs BI, values, expense lifecycle, quantities, overloading arithmetic, conflicts, policy independence, real corpus (optional call deferred) |
| `test_policy_derive.py` | P6 | scenario matrices; operative node; states; trigger graph; confidence gate; `must_not_infer`; the reopened-audit regressions A22 – A36 (conjunctive scopes, literal vs boundary stages, open questions never answered, unknown never negative, the taxonomy evidence rule, per-event derivation, notes vs missing, conjunctive claim-level aggregation); the normalisation regressions (C10 `mixed` lattice over sections / interests / events, A37 – A43); 17 / 17 normative goldens PASS with an empty review registry; determinism of every fixture under three hash seeds |
| `test_policy_adapter.py` | P7 | field contract, metadata, Fire keys, protected sources, surveyor-only notes |
| `test_policy_extract.py` | P8 | recorded replies good / hallucinated / truncated / malformed; prompt audit; wording index |
| `test_policy_mapping.py` | P9 | claim-evidence grounding (exact / fuzzy / wrong page / ambiguous / hallucinated / API / manual), the grounding gate, ids, strict reply, per-batch completion, per-type answer sets, A62, maps_affected_subject, exclusions / warranties / trigger characterisation / add-ons through derive, no figures, compactness, event isolation, cache + staleness, derive compatibility, 03986 / BI-only / transit, the local corpus and `apply_v2` with an injected call |
| `test_policy_derivation_panel.py` | P10 | the Builder panel reads `_policy_derivation` only: absent / malformed / fail-closed states, every stored status verbatim, ids, events, trigger order, no engine import, no widget / field write / request, AppTest of the real Builder (Engineering and Fire) |
| `test_policy_hardening.py` | P11-A | the META guard: rollout state (default v1, v1 retained), boundaries and injected calls, the hard-coding audit (literals read from goldens / stored cases), the contract + open-question registry, the family-blind probe, the integrated v2 failure-mode matrix, cache / version identities, serialisation, hash-seed determinism, P10 / client-leak, repository hygiene, one current documentation state |

Every suite poisons `_cloud_complete`, `_openai_complete`, `_claude_complete`, the
embedding call, Sarvam and the socket layer at import.

### 14.6 Tools

- `tools/policy_replay.py [GOLDEN ...] [--synthetic] [--trail] [--json]` — P6: runs the
  derivation over committed goldens (synthetic / confirmed normative, drafts advisory),
  scores it and prints the derivation and trigger graph. Zero calls. A normative mismatch
  listed in `tools/golden/policy/derivation_review.json` (an expectation the golden's own
  policy / claim truth does not support) is REVIEW, not PASS or FAIL; gates are never
  flaggable and a stale flag fails; the goldens are never written. Since the P6
  normalisation the registry is EMPTY (every normative golden carries its evidence; the
  golden-sufficiency guard keeps it so). P7: it also REPLAYS every stored case offline
  (`--stored [CASE]` for that part only) — stored v1 extraction -> `adapter.convert_v1` (S0,
  S3 – S6 over the stored page text) -> derive -> the report adapter — and reports conversion,
  grounding / quarantine counts, missing evidence, derivation result and projection per case;
  regression data, never normative.
- `tools/policy_scorecard.py [CASE ...]` — scores extraction, claim-model and
  derivation precision separately, plus `must_extract` / `must_not_infer` /
  `must_never_be_primary_si`, grounding rate and quarantine count.

### 14.7 Existing suites touched

`test_policy_report_data`, `test_applicability`, `test_quality_gate`,
`test_cost_pass`, `test_policy_particulars`, `test_report_spec`,
`test_report_content_42/43`, `test_fire_ila`, `test_fire_ila_corrections`,
`test_common_layer`, `test_field_matrix`, `test_plan_guards`: green unchanged under
v1; under v2 a deliberately replaced contract is updated, never loosened.

---

## 15. Rollout, migration and compatibility

1. `POLICY_ENGINE=v1` by default; you switch v2 on.
2. Replay first: P4–P7 run on stored extractions via the v1 → model converter.
3. Full benefit needs the v2 read: `tools/rebuild_case.py <CASE> --extraction`
   (billed, your call per case).
4. `DERIVED_VERSION` bump when v2 writes.
5. Saved reports are never rewritten.
6. v1 paths deleted only after your approved real run (P11).

### 15.1 Isolation and cost contract (permanent)

1. `POLICY_ENGINE=v1` preserves existing production behaviour exactly.
2. The engine is wired ONLY behind `POLICY_ENGINE=v2` (P7), through a NARROW, explicit
   boundary: `repo_fill`, `report_prefetch`, `derived_version` and `api/report`, each through
   its approved names (`tools/policy_isolation.py`; every other importer — and `frontend/` —
   fails the isolation guard of every engine suite).
3. Engine work must not alter chat / RAG, OCR, embeddings, general claim-document
   extraction, narrative generation, report rendering, uploads, photos, frontend
   behaviour or unrelated API routes.
4. When v2 is integrated (P7+), new policy processing **replaces** the corresponding
   v1 policy-processing calls; old and new policy LLM calls never run in parallel
   unless the user explicitly approves it.
5. `POLICY_ENGINE=v1` adds **zero** provider calls because of the engine.
6. Deterministic phases (layout, number parsing, grounding, reconciliation,
   derivation) introduce **no** LLM / provider call.
7. Before v2 becomes the default, v1 and v2 are benchmarked **per stage**: provider
   calls, input tokens, cached input tokens, output tokens, embedding tokens, USD cost,
   latency (`tools/llm_cost_report.py`, `tools/bench_pipeline.py`).
8. Non-policy stages keep the same provider-call behaviour between equivalent v1 and v2
   runs unless a later approved phase intentionally changes them.

---

## 16. Phased implementation plan

Each phase: offline only, independently shippable, suites green, exit criteria met,
CLAUDE.md updated with its durable rules. No commit unless you ask.

### P0A — Ontology and golden-spec definition (no production code)
Deliverables (all under `tools/golden/policy/`, nothing in `backend/`):
- [x] `policy_ontology.json` — every §8 enum as data: recognition levels, program /
      section families (open), interests, insuring status, subject matter, coverage /
      valuation / aggregation bases, `value_concept`, `limit_type`, `value_state`,
      provision types, add-on states + dimensions, exclusion / warranty dimensions,
      temporal triggers, document roles + subroles, origin types, derivation methods,
      derivation roles, coverage_status, claim_admissibility. Moved into
      `backend/data/` in P1.
- [x] `golden.schema.json` — the §14.2 format: `policy_truth`, `claim_truth`,
      `expected_derivation` (plural `applicable_sections`, coverage_status,
      claim_admissibility, operative-value status incl. `conflict_unresolved` /
      `item_unresolved`), `must_extract`, `must_not_infer`,
      `must_never_be_primary_si`; every enum field constrained to
      `policy_ontology.json`; currency as `{code, status}` with no default.
- [x] `scoring.md` — hit rules for extraction / claim-model / derivation precision and
      for each `must_*` list; an uncertainty golden (§14.3a) scores a definite answer
      as a FAIL.
- [x] Two tiny hand-written examples: one resolved synthetic case, one uncertainty
      case (U-B shape).
- [x] `tools/test_policy_golden_spec.py` — examples validate; a golden with an
      out-of-ontology enum, a defaulted currency, a singular `applicable_section` or a
      stored `derivation_role` on a value FAILS validation. Offline, poisoned
      providers, no network.
- [x] P0A.1 hardening: control vs domain vocabulary; origin (WHERE) vs derivation (HOW); prima facie admissibility; not_determined vs requires_confirmation; stable reason codes; claim-side amounts never policy values; evidenced endorsement effects; heading presence is not cover; `requirements-dev.txt` for jsonschema.
- **Status (2026-09-26): P0A and P0A.1 CLOSED** (closure audit clean) — `tools/test_policy_golden_spec.py` 169 at P0A, 183 at P0A.1, offline.
- **Exit:** audit clean (§20); you approve the ontology and golden format (only
  technically disputed points need your attention).

### P0B — Golden cases, adversarial fixtures, scorecard
- [x] Real-case goldens (review status `draft`, disputed points listed in each file): 03986, 03790, 03843, 03887, 03888, 03989, 04118 → `tools/golden/policy/cases/`.
- [x] Synthetic goldens → `tools/golden/policy/synthetic/`: one MCE policy with seven scenarios (A inland transit · B flood in site storage · C flood on erected works · D testing failure · E third-party damage · F delay without MD · G excess requires confirmation), package heading-presence (theft / fire), claim-value trap, identical amounts, evidenced vs unevidenced endorsement, MB item unresolved, floater.
- [x] `tools/policy_scorecard.py` over stored v1 outputs → `tools/golden/policy/baseline_v1.json`; baseline recorded in §4.5.
- [x] Synthetic policy TEXTS (the documents the engine will read) — delivered in P2 (`tools/golden/policy/sources/`), where the layout parser consumes them in every table encoding; P0B delivered their truths.
- **Status (2026-09-26): CLOSED** (scorecard draft labelling added in the closure audit) — `tools/test_policy_golden_spec.py` 213 / 213 offline (22 goldens validate; scenario variance, uncertainty coverage, package presence, claim-value trap and scorecard checked).

### P1 — Package skeleton, data model, reference data
- [x] `backend/policy_engine/__init__.py` — `engine_version()` / `enabled()`: `POLICY_ENGINE` read at call time, `v1` default; nothing in the pipeline imports the package yet (P7 wires it).
- [x] `backend/policy_engine/ontology.py` — loads `backend/data/policy_ontology.json` (moved here from `tools/golden/policy/`; the golden tools read this one file); `check_control`, `parse_term`, `term` (listed -> string, unseen -> `UnknownTerm`, never a nearest match).
- [x] `backend/policy_engine/model.py` — the normative data model: `PolicyModel` (PolicyDocument, PolicyCore/Fact, Section, Value, Provision, SubjectItem/Identifiers, Location, LocationGroup, Relation/EffectiveWindow, Reference, PolicyState/Phase/Lineage, CoInsurance, QuarantineEntry), `ClaimModel` (ClaimAffected, ExpenseHead, ClaimValue), `Derivation` (SectionEngagement, OperativeValue, RoleAssignment, SublimitDecision, ExcessDecision, AddonDecision, ExclusionDecision, WarrantyDecision, SectionDecision, MissingInfo, TriggerStep), shared Origin / DerivationInfo / Currency / ExchangeRate / Evidence / Scopes; `check_links(policy, derivation)`. §7's JSON examples are illustrative; `model.py` is the contract.
- [x] Ontology: added control vocabularies `grounding`, `total_scope`, `trigger_step` (needed by the model; no existing value changed).
- [x] `tools/test_policy_model.py` — 79 checks, offline. Every golden loads into the model and round-trips.
- [ ] `policy_taxonomy.json` (advisory family playbooks) and `perils.json` (cause -> peril mapping) — moved to the phases that consume them (P6 / P5); P1 needs neither.
- **Status (2026-09-26): CLOSED** (approved; closure audit clean).

### P2 — Layout, tables, headings, units, document roles (S0)
- [x] `backend/policy_engine/layout.py` — Page / Block / Table / Cell / Heading / StructuralUnit / LayoutDocument; tables from pdfplumber `[TABLE]` (row recovery by minimum-cost separator segmentation), markdown and HTML (rowspan / colspan); deterministic caption / header / row-label / key:value binding; cross-page repeated header, header-on-previous-page and headerless continuation; recurring letterhead / footer / page-number noise; flowing-text duplicates related, never deleted; lossless tiling of every page; `table_raw_fallback` + STRUCTURE_LOSS when no credible grid exists; normalisation (mojibake, rupee glyph, ligatures, safe OCR confusables) only in separate `norm` fields.
- [x] `backend/policy_engine/roles.py` — conservative document role + subrole from `backend/data/policy_layout_signals.json` (weighted title signals, space-tolerant matching); an endorsement title at the head of page 1 is strong evidence (not a gate, P2.1); `best_schedule_candidate`.
- [x] Ontology: control vocabularies `page_source_kind`, `page_mode`, `table_format`, `layout_block_kind`, `layout_unit_kind`, `layout_warning`.
- [x] Synthetic SOURCE fixtures (the P0B deferral) → `tools/golden/policy/sources/` (10 documents, every encoding and adversarial layout).
- [x] `tools/test_policy_layout.py` — 95 checks: synthetic sources, all 47 stored OCR-cache documents, the 17 Cases/ policy PDFs through the pipeline's own pdfplumber reader; structure-only guard.
- [x] The ENDORSEMENT regex at `doc_repo.py:106` — NOT fixed: it is v1 production code outside P2's structure-only scope; P2's role detection replaces it for v2. P7 left it (fixing it changes v1 classification); on request.
- [x] P2.1 hardening: heading `parent_relation` confirmed / candidate / ambiguous (never nested from numbers); roles `policy_candidate` / `unknown`, `not_policy` only on affirmative evidence; endorsement title strong evidence, not a gate; generic amendment vocabulary. Layout suite 109. Change record: `POLICY_ENGINE_CHANGELOG.md`.
- [x] P0–P2.1 closure audit: `best_schedule_candidate` never returns a not_policy / certificate / claim_form / unknown document (None when no policy-capable document exists; the "fall back to all documents" branch removed); a non-policy TITLE at the head of page 1 before any policy title (survey / loss-assessment report, JIR, police record, minutes, challan, quotation, purchase order) is affirmative not_policy evidence — surveyor reports quoting every policy particular had been typed `schedule`; scorecard results labelled with the golden's review status (drafts advisory, never normative). Layout suite 122, golden spec 235.
- **Status (2026-09-26): P2 and P2.1 CLOSED** (approved; closure audit clean). Known unrecoverable layouts (kept as raw fallback): a single wrapped header row with no line carrying the full width; a ragged pdfplumber table whose rows have different cell counts.

### P3 — Numbers and grounding (S3, S4)
- [x] `backend/policy_engine/numbers.py` — pure parsing: numbers (Indian / Western / European grouping, lakh / lac / crore / million, negatives, decimals; an ambiguous numeral keeps candidates and NO value), currency markers (explicit or unknown with candidates), percentages, multipliers, value states, formulas (`evaluate_formula` only with grounded, uniquely bound bases in one currency), dates (precision, format, day/month ambiguity, context order only from a printed DD/MM/YYYY hint), periods (range / start / end / duration / point with printed label), references (unresolved), stated exchange rates.
- [x] `backend/policy_engine/grounding.py` — `extract_facts` (every fact grounded to its P2 cell / block, raw quote an exact slice via an offset-mapped normalisation, currency from the value's own marker or its bound header / label, STRUCTURE_LOSS blocks read in quote mode, suspicious facts quarantined), `ground_proposal` (S3), `totals_by_currency`, `convert` (stated policy / endorsement rate only).
- [x] Ontology: `value_state` + `not_selected`, `unknown`; `reference_resolution` + `unresolved`; 13 reason codes; control vocabularies `numeric_fact_kind`, `evidence_mode`, `parse_ambiguity`, `date_precision`, `formula_operator`, `formula_comparison`, `temporal_kind`. Model: `QuarantineEntry` + `reason_code` / `proposed` / `evidence`; `ExchangeRate` + `from_code` / `to_code`.
- [x] Fixtures `tools/golden/policy/sources/src_p3_same_number.json`, `src_p3_claim_side.json`, `src_p3_multi_currency.json`.
- [x] `tools/test_policy_numbers.py` — 270 checks incl. the OCR-cache (45) and Cases/ (17) corpus sweeps.
- **Exit:** 100% on the parse table; every hallucination fixture quarantined — met.
- **Status (2026-09-26): CLOSED** after the P3 closure audit (`POLICY_ENGINE_CHANGELOG.md`).

### P4 — Structural evidence, relations, references, policy state (S5, S6)
- [x] `backend/policy_engine/reconcile.py` — `reconcile(docs) -> PolicyGraph` over the P3 facts (never modified): typed `Relation`s (component_of, percentage_of, limits, deductible_for, applies_to_location, shares_floater_si, references, duplicate_of, modifies / supersedes / extends / restricts / clarifies) each with id, evidence signals, strength, status, reason code and derivation (method + input ids); `Reference`s resolved / ambiguous (every candidate) / missing / unresolved (claim-side inputs); `Check`s (total, premium, co-insurance: printed, computed, difference — never repaired); `Conflict`s (SI_CONFLICT / FACT_CONFLICT, both kept); `DuplicateGroup`s (every representation kept); contract identifiers and `LineageLink`s (`same_policy`: same printed number only).
- [x] `backend/policy_engine/state.py` — `policy_state(graph, docs, facts, loss_date)` -> `PolicyState`: period / break / extension windows with every date reading kept, status at the loss date decided only where all readings agree, document and effect states, allowed-duration phases (actual dates never derived), lineage.
- [x] Reference data `backend/data/policy_relation_signals.json` (generic phrases only); ontology: `relation_signal`, `corroborative_signals`, `relation_status`, `lineage_kind`, `effect_state`, `document_state`, `check_kind`, `check_status`, relation types `totals` / `applies_to_item` / `duplicate_of`, 13 reason codes. Model: `Relation` (rid, status, reason_code, derivation, detail; evidence controlled; arithmetic-only relations and weak "strong" relations rejected), `Reference` (rid, candidates, reason_code, evidence, derivation), `PolicyState` (reason_code, missing_facts, windows, documents, effects) + `StateWindow`, `DocumentState`, `EffectState`.
- [x] `tools/test_policy_reconcile.py` — 182 checks: 30+ synthetic fixtures, the 03986 replay, the stored-upload / OCR-cache / Cases/ corpus sweep.
- **Exit:** coincidental-sum fixtures never re-parented; 03986 replay records CEV ↔ components with ≥ 2 signals; extension relation stays unresolved; references resolved or flagged — met.
- **Status (2026-09-27): CLOSED** after the P4 closure audit (`POLICY_ENGINE_CHANGELOG.md`).

### P5 — Claim model (S7)
- [x] `backend/policy_engine/claim.py` — `build_claim_model(statements) -> ClaimModel` (claim statements only; NO policy input), `statements_from_fields` (a reader's field set for ONE claim-side document; policy / endorsement / schedule / wording documents refused) and `statements_from_api`; peril candidates (`peril_candidates`), identifiers, dates + times, quantities, amounts, cause status per level, confirmation status, phases, conflicts, chronology, physical arithmetic (payload / excess load / % / elapsed days / quantity tally), the P1 brief filled only where the facts leave one answer, a stable claim key.
- [x] Reference data `backend/data/perils.json` (peril aliases + negations only) and `backend/data/claim_signals.json` (generic phrases and field maps).
- [x] Ontology (additive): domain `claim_event_type`; control `claim_source_category`, `confirming_source_categories`, `claim_fact_status`, `claim_date_role`, `claim_location_role`, `location_precision`, `cause_level`, `cause_status`, `claim_event_relation`, `identifier_kind`, `identity_status`, `claim_amount_kind`, `quantity_role`, `exactness`, `salvage_fact_kind`, `recovery_fact_kind`, `claim_attribute_kind`, `calc_kind`, `calc_status`; 10 perils, 7 risk stages, 4 expense heads, 12 reason codes. Model: ClaimSource, PerilCandidate, PhaseEvidence, ClaimEvent, EventRelation, ClaimDate, ClaimLocation, ItemIdentifier, ClaimSubject, CauseStatement, ClaimInterest, QuantityFact, SalvageFact, RecoveryFact, ClaimAttribute, Calculation, PhotoFact, ChronologyEntry, ClaimConflict; ClaimValue / ExpenseHead / ClaimModel extended (P1 shape unchanged).
- [x] `tools/test_policy_claim.py` — the 30 required fixtures, real-corpus regressions, the stored claim-side corpus (7 cases, 49 documents + API records).
- [ ] Optional classify call — DEFERRED (no provider path in P5; deterministic normalisers are the whole stage).
- **Exit:** claim facts never policy facts; no cause / peril coercion; reported never confirmed without OEM / RCA evidence; roles never substituted; conflicts kept; no coverage vocabulary; policy-independent — met.
- **Status (2026-09-27): CLOSED** after the P5 closure audit (`POLICY_ENGINE_CHANGELOG.md`).

### P6 — Derivation engine, replay mode (S9)
- [x] `backend/policy_engine/derive.py` — `derive(policy, claim) -> Derivation` (validated, JSON round-trip, `check_links` clean), `claim_context(claim)` over a P1 brief or a full P5 claim model: claim peril candidates -> peril groups via `policy_taxonomy.json` (moved here from P5); sections plural (peril / stage / interest / cover indicators, a heading is not cover); subject mapping (identifier, prefix -> item_unresolved, category + parents, location via `applies_to_location`, never by amount); the most specific operative node with parents / components / caps kept apart; P4 effects only (strong + in force on the loss date, else SI_CONFLICT, never latest-wins); limits characterised (kind, scope, trigger, amount / formula, relationship, engaged); add-on lifecycle; exclusions (presence / engagement / factual status / effect); warranties (never a breach); excess engine (peril / stage scope, formula bases computed only when uniquely grounded, stated rates only); valuation candidate; co-insurance 100% basis; floater never allocated; negative reasoning (`Rejection`s); missing info; confidence gate; the 12-step trigger graph.
- [x] `backend/data/policy_taxonomy.json` — advisory reference data: peril groups (direct vs possible), section-family response, regimes, conveyance / stage vocab, limit-kind signals, add-on / exclusion / warranty concepts, formula bases, valuation signals, stage questions. Candidates only; the policy's own wording and structure outrank it.
- [x] Ontology (additive): control `conclusion_status`, `limit_kind`, `limit_relationship`, `mapping_status`, `admissibility_check`, `admissibility_outcome`; `operative_value_status` + `resolved_per_subject`; 9 reason codes. Model (additive): DerivationInfo trail (policy / claim / relation ids, reason codes, status, missing), SubjectMapping, AdmissibilityInput, Finding, ValuationDecision, Participation, Rejection, ExcessComputation; SublimitDecision / ExcessDecision / AddonDecision / ExclusionDecision / WarrantyDecision / SectionDecision extended; `Derivation.excesses`.
- [x] `tools/policy_replay.py` — replays one golden / all / `--synthetic`; synthetic + confirmed goldens NORMATIVE, drafts ADVISORY; scores `expected_derivation`, machine-checks every `must_not_infer`, uncertainty paths and the scorecard gates; compares with `baseline_v1.json`; never mutates a golden.
- [x] `tools/test_policy_derive.py` — the 40-scenario matrix, the 14 `must_not_infer` guarantees, closure-audit regressions, golden replay (normative PASS / REVIEW, 0 FAIL), 03986 regression, determinism, literal / isolation guards.
- [x] Reopened closure audit (user review of `a95c5f9`; `POLICY_ENGINE_CHANGELOG.md`): A22 conjunctive excess scope dimensions; A23 literal vs boundary stages (C5 never answered); A24 consequential-loss exclusion effect open (C6); A25 unknown / absent facts never `not_triggered`; A26 the evidence rule — REFERENCE TAXONOMY MAY PROPOSE A CANDIDATE, IT MUST NOT CREATE A CONTRACTUAL GRANT, EXCLUSION, CONDITION OR BREACH; A27 one derivation per claim event (`Derivation.events`), facts cross only through an explicit relation; A28 `DerivationInfo.notes`, `missing` = declared missing facts only; A29 – A36 found by the complete re-audit (item scope across every damaged item, BI proviso with no MD cover in the model, sectionless liability and per-person limits, a stated damaged list never exhaustive, no MD section never "not engaged", conjunctive claim-level aggregation, site regime with the stage unknown never "covered", C7 never presumed). Normative golden expectations the corrected rules no longer support are classified in `tools/golden/policy/derivation_review.json` (goldens unmodified).
- [x] Golden-contract normalisation (user instruction; `POLICY_ENGINE_CHANGELOG.md`): the 15 REVIEW-flagged normative goldens given the explicit synthetic evidence their expected results need (insuring wording, stated scopes, a policy state, a sourced claim interest fact, the claim's own placing facts — no expectation changed); C10 closed by the internal `mixed` result (`derive.combine`: open part wins, equal parts keep their result, different definite parts are a known mixture); the golden-sufficiency guard (`tools/policy_golden.py`); the closure audit's A37 – A43 (relation scope nodes read through the label tables, admissibility never past `not_supplied`, stated peril scopes read by kind, specific phrase groups, `Scopes.stage_boundary` + a named clause's stated scope, placing facts intersect, an uncharacterised exclusion naming the loss peril is potential). Review registry empty.
- [x] Golden-sufficiency polarity audit (2026-09-28; `POLICY_ENGINE_CHANGELOG.md`): A44 – A47 — the guard verifies the direction of its evidence (scope negatives by `peril_fit` / `stage_fit`, related denying indicators only, interest vs cause, period position, positive-vs-negating contradictions, stage limits, excess scope, add-on and warranty states). Guard only; `derive.py` and the 17 goldens unchanged.
- [x] v1 → model converter and the stored v1 extraction replay — DEFERRED to P7 (decision log 2026-09-27) and DELIVERED there (`adapter.convert_v1`, `policy_replay.py --stored`).
- **Exit:** scenario matrices 100% — met (40 / 40 + 14 / 14; the 17 normative goldens: 17 PASS, 0 REVIEW, 0 FAIL after the normalisation — every definite expectation resting on the golden's own evidence, the review registry empty, every `must_not_infer` / uncertainty / link gate holding on all 17); scorecard vs the P0B baseline — met on the committed golden policy truth (no banned value primary in any of the 7 cases; v1 printed a banned value in 5 of the 6 cases with a stored v1 output); the stored-extraction comparison is the deferred converter above.
- **Status (2026-09-27): CLOSED** after the P6 closure audit; REOPENED by the user's review; CLOSED again after the reopened closure audit A22 – A36; **CLOSED** after the golden-contract normalisation pass (C10, A37 – A43; zero known P6 blockers) (`POLICY_ENGINE_CHANGELOG.md`). (P7 and P8 have since closed.)

### P7 — Report adapter and integration behind the flag (S10)
- [x] `backend/policy_engine/adapter.py` + `backend/data/policy_v1_conversion.json`: `convert_v1` (the stored v1 structured policy extraction -> PolicyModel; every v1 figure re-located on the stored page text — the OCR engine's own cache, else pdfplumber, never a new OCR — grounded or QUARANTINED; a table cell before its duplicate flowing text; a strong P4 component relation before any si_component; v1's classification is `llm_classification`, a v1 relevance verdict is never read; what v1 never extracted is named), `claim_from_repo`, `to_report_fields` (projection only; the §17 Q9 confidence gate decides printability), `apply_v2` / `fail_closed` / `reassert`, `OWNED_KEYS`.
- [x] Delegation under `POLICY_ENGINE=v2`: `repo_fill._apply_policy_structure` (both departments); the prefetch's relevance slot runs the engine instead of the v1 re-judge; every v1 policy writer after the projection is off under v2 (legacy AI excess, smart excess, deductible-from-excess, legacy AI SI, co-insurance / list regex, "As per Policy"); `reassert` after the API re-assertion; the report-time field cache never fills an owned key; no repo -> fail closed. API placeholders rank below grounded policy values for the policy-core keys only (§17 Q7).
- [x] §17 Q4 decided: a separate "Applicable Limits / Sub-limits" row in both renderers (`report._applicable_limits_text`), never Sum Insured rows.
- [x] `DERIVED_VERSION`: engine-aware stamp (v1 unchanged).
- [x] `tools/test_policy_adapter.py` (the 40 required areas), `tools/policy_isolation.py` (the integration allowlist replacing the "nothing imports the engine" guards), `policy_replay.py --stored`, `bench_pipeline.py` (`BENCH_DEPARTMENT`, `BENCH_JSON`, `BENCH_VALUES`, per-stage attribution).
- [x] v1 after P7 == v1 before (5 real cases, counting stub: calls, stages, prompt / prefix bytes, key set, values — thread-order only); v2: zero new calls, the replaced v1 policy calls gone; saved reports re-rendered to a temp `REPORTS_DIR` (as-is renders byte-identical to HEAD).
- [x] Final validation + closure audit (`POLICY_ENGINE_CHANGELOG.md` P7): A48 display cleanup at the write boundary (the fixed point of the prefetch's global display passes, so `reassert` never undoes it; `■` removed, never INR), A49 no v1 excess AI call under v2 even with no pages, A50 unlinked memo / clause references named (`UNLINKED_REFERENCE`, never filled), A51 the real-prefetch poison set completed. Adapter suite 124; P0 – P6 green; normative replay 17 / 0 / 0.
- **Exit:** met — see `POLICY_ENGINE_CHANGELOG.md` P7 (closure audit, zero known P7 blockers).
- **Status (2026-09-28): CLOSED.** REOPENED 2026-09-29 during the P8 closure audit for one converter defect (A52: an incomplete v1 policy window could still allow automatic printing); fixed (the converter carries incomplete windows, incomplete input fails closed), revalidated (adapter 124 / 0, stored replay 7 / 7) and **RECLOSED** (2026-09-29).

### P8 — The new policy read (S1, S2)
- [x] `backend/policy_engine/extract.py` + the §11.2 prompt (`READ_RULES`): S0 role routing (a claim form / registration certificate / not_policy / unknown document is never read as a contract; the model never changes a role); structural unit windows with cell ids; strict JSON; completion by UNIT (a record enters only from a reply that completed its unit) with bounded recovery by unit list (decompose, missing units only, a lone unit split by blocks / rows, holes named); deterministic grounding of every figure (cell / quote), anchor-sliced wording, TABLE CELL > DUPLICATE FLOWING TEXT; the wording booklet as an exhaustive structural index (per-unit gaps re-read); endorsement effects as evidence only (P4 decides); the native PolicyModel per document and the case merge (`build_conversion`: P4 relations / references / state over the native reads); the ONE-WAY back-compat projection (`legacy_fields`); the policy core carries the v1 POLICY-menu keys with a reader + §7.1 (P8-v2 key set ⊇ P7-v2 on 7 real cases).
- [x] Integration (v2 only): doc_repo reads an S0-read policy document ONCE natively, replacing its flat menu, structured pass and Fire policy read; `adapter.apply_v2` routes native -> the native model, legacy-only -> the P7 converter (migration fallback), partial -> both, merged; never native -> legacy -> `convert_v1`; incomplete input fails closed in the projection.
- [x] Section identity (A62): `Section.path` is the grounded P2 heading path above the title (the reader's proposed path only selects among printed positions, never stored); identity = title + path + interest + subject matter (`extract.same_section`), never the title alone; across documents the same printed path decides, else a unique compatible section per document, else both kept (`SECTION_IDENTITY_AMBIGUOUS`); no endorsement supersession through identity (P4's).
- [x] `tools/test_policy_extract.py` (201, incl. SI1 – SI19), `tools/p8_echo.py` (the offline echo test double), `tools/golden/policy/p8/`; bench before / after (counting stub, 7 real cases: v1 identical to `745b45e`; v2 calls 29 -> 23 on 03986, no duplicate read).
- **Exit:** met — see `POLICY_ENGINE_CHANGELOG.md` P8 (closure audit A52 – A61; reopened closure A62; zero known P8 blockers).
- **Status (2026-09-29): CLOSED.** REOPENED 2026-09-29 after independent post-commit review for one defect (A62: section identity was the printed title alone, `Section` had no structural path); fixed, revalidated (extract 201 / 0, adapter 124 / 0, normative replay 17 / 0 / 0, stored replay 7 / 7) and **RECLOSED** (2026-09-29). (P9 has since closed — see P9 below.)

### P9 — The mapping call (S8)
- **Status (2026-09-29): CLOSED** after its closure audit (A63 – A68; mapping 168 / 0, extract 201 / 0, adapter 124 / 0,
  normative replay 17 / 0 / 0, stored replay 7 / 7; v1 identical; v2 adds one `p9_policy_mapping` call per case and no
  v1 re-judge). REOPENED 2026-09-29 after independent post-commit review for A69 – A71 (the P7 claim
  bridge and P9 claim pages ignored P8's S0 route — one split `adapter.claim_documents` now; a definite
  `maps_affected_subject` needs its named subjects supported; stale zero-call docs); fixed, revalidated
  (mapping 203 / 0, extract 201 / 0, adapter 124 / 0, derive 326 / 0, replay 17 / 0 / 0, stored 7 / 7)
  and **RECLOSED**. (P10 has since closed — see P10 below.)
- [x] `mapping.py`; `tools/test_policy_mapping.py`; `test_cost_pass` guards updated to the new contract.
- [x] **Claim-evidence page grounding** — DELIVERED (`mapping.ground_claim`; the hallucinated-quote test is
  `test_policy_mapping.py` B) (deferred from P5, reassigned here from "the P7 / P8 readers": P7 did not
  implement it and P8 is a POLICY reader). The mapping reads claim facts, so before it may decide anything every
  ClaimModel statement it reads carries an S3-style grounding status against the stored claim-document page text
  (verified / fuzzy, or `ungrounded` named). **Exit criterion:** a mapping result resting only on an ungrounded claim
  fact is never definite (requires_confirmation), proven by a test with a hallucinated claim quote.

### P10 — Builder derivation panel (view only)
- [x] Trigger graph, operative value (or conflict), limits, excess decision, add-on / exclusion / warranty states, missing info, confidence — plus sections / section decisions, subject mappings, admissibility inputs, findings, valuation / participation, per-event derivations, conversion summary, provenance and mapping ids.
- [x] `frontend/views/report/derivation.py`: pure `parse_policy_derivation` / `label_for` / `build_derivation_view` / `view_lines` + a thin `render`, called from the Policy tab of Engineering AND Fire. `_policy_derivation` is the ONLY source; no engine import, no decision, no call, no widget, no field write; absent under v1 -> nothing shown; fail-closed -> "Policy derivation unavailable" + the error; malformed -> "Derivation data could not be read".
- [x] `tools/test_policy_derivation_panel.py` (70).
- **Status (2026-09-30): CLOSED** after its closure audit (zero known blockers; no backend file changed). P11 followed (below).

### P11 — Hardening, documentation, cleanup
Two gates: **P11-A** offline hardening (zero spend) and **P11-B** the user-approved real run / rollout.
- **2026-10-01 A84:** FULL P8 request packing moved to p8.6 (12,000 chars + 12 parts), calibrated
  offline against the available policy fixtures and preserved 03986 cache text; output allowance and bounded
  recovery unchanged; v2 stamp `.p9.a84`; P9 remains p9.2; v1 remains default. The resumable validation runner
  `tools/policy_validation_runner.py` passes its offline acceptance (2026-10-05: production-wired fake route, 11/11
  crash matrix, report snapshot identity, `--run-real` guard with an injected transport, `--dry-run`). No real P8/P9
  or case run was made.
- [x] P11-A: full suites + compileall; P0 – P10 revalidation; hard-coding audit; isolation and provider-call audit; the 7-case counting-stub v1 / v2 benchmark and field-key parity; cache / version / staleness, serialisation, determinism and failure-mode audits; open questions re-audited (C1 – C7, C9 still open); conservative cleanup; repository hygiene; `tools/test_policy_hardening.py`; CLAUDE.md durable rules + CURRENT IMPLEMENTATION STATE. Earlier-phase defects found and fixed by reopening their phase: A72 (P8), A73 (P9), A74 (P7, docs only); after the checkpoint commit, A75 (P8: a native read with no PolicyModel payload was taken for legacy input and reached `convert_v1` — now refused, fails closed; v2 stamp `.p9.a75`).
- [x] P11-B pilot 03986: STOPPED (BLOCKED) on A76 (P8: a grounded amount quarantined for an ungrounded currency), A77 (P8: a scalar scope iterated into characters), H2 (a flat 120 s provider timeout for a legitimate large P8 read), H3 (timed-out attempts absent from the ledger), H4 (harness engine not pinned); A78 (P8) and A79 (P2) exposed during the repair. All repaired OFFLINE; P8 and P2 reopened and RECLOSED; `EXTRACT_VERSION` p8.2, v2 stamp `.p9.a79`. A80/A81 subsequently moved the current reader to p8.3 and the current v2 stamp to `.p9.a80`.
- [x] A80/A81 offline repair (historical): deterministic grounded evidence owns numeric digits; provider-proposed changed digits never enter the PolicyModel; genuine conflicting source representations fail closed; P9 strict JSON parsing remains strict. The preserved real P9 response was unavailable, so transport reliability is not proven. This moved `EXTRACT_VERSION` to p8.3 and the v2 stamp to `.p9.a80`; `MAPPING_VERSION` remained p9.2.
- [x] A82 offline repair: the initial 03986 association of `169237877.1` with Indigenous Machinery was corrected by preserved-artifact tracing: Indigenous Machinery is correctly `1692378771`; `169237877.1` is a separate page-3 Limit of Indemnity value. The defect was unknown semantic classification/projection. Shared native/legacy P4 refinement now requires a grounded policy-SI target; invoice/limit/claim/unknown totals cannot promote a component. `EXTRACT_VERSION` is now p8.4 and the v2 stamp is `.p9.a82`; `MAPPING_VERSION` remains p9.2.
- [x] H5 / A83 offline repair: the real p8.4 attempt (one 27,495-char / 45-part dense window, 12,000 output tokens, truncated, USD 0.226191) showed P8 could exhaust the full output allowance before bounded recovery ran. The structural PART limit (`PART_MAX_CHARS` 40,000) and the INITIAL REQUEST window (`WINDOW_CHARS` full 18,000, calibrated offline over the stored corpus; index unchanged 40,000) are decoupled: complete P2 parts packed proactively, every part in exactly one window, bounded decomposition kept as the fallback, `MAX_TOKENS` unchanged. `EXTRACT_VERSION` p8.5, v2 stamp `.p9.a83`; `MAPPING_VERSION` p9.2. A real p8.5 read has not run.
- [ ] P11-B (NOT AUTHORIZED YET): the CONTROLLED real rerun of 03986 (rebuilds every P8 native read, billed) under `tools/policy_engine_pin.py`, then the billed real validation on the proposed cases, measured per stage (calls, input / cached / output / reasoning tokens, USD, latency, unknown-cost attempts), surveyor review, acceptance criteria (`POLICY_ENGINE_CHANGELOG.md` "P11").
- [ ] Then, as SEPARATE decisions: v2 default (after an accepted real run); v1 deletion (only after an approved default-v2 period and a decided rollback requirement).
- [x] Real policy-only 03986 run (p8.6 / p9.2, 2026-10-05): P8 PASS (6 calls, 0 truncations, USD 0.465237); P9 one complete call, Markdown-fenced, strictly rejected (USD 0.029568). Offline repair A85 (P8 labelled single-figure cells, p8.7), A86 (P9 provider-native structured output, p9.3), A87 (derive: no section is not DIFFERENT_SECTION); v2 stamp `.p9.a85`.
- [x] p8.7 reviewed; one-time audit-bound migration of the paid p8.6 replies (zero calls). Real p9.3 (2026-10-06): structured output parsed directly, MappingResult INCOMPLETE (21 cross-type answers). Offline A88: request-specific P9 schema (p9.4, `.p9.a86`), the runner never installs an incomplete mapping, immutable install attempts.
- [x] Real p9.4 attempt (2026-10-06, once): Anthropic HTTP 400 before generation (47 optional schema parameters, limit 24; `req_011CfkQ2cH2bTgfWkY1aRQAy`); 0 P8, 0 records, nothing installed; audit known USD 0.523895, 1 unknown-cost attempt. Offline A89: P9 schema grouped by record type (p9.5, `.p9.a87`); an audit-bound, one-transport acknowledgement mechanism for that historical unknown attempt (implemented, not created).
- **Status (2026-10-06): IN PROGRESS** — the policy-only cloud baseline is FAIL / NOT frozen; no real p9.5 call is authorized; `POLICY_ENGINE` default v1; v1 retained.

---

## 17. Open questions — answers recorded (2026-09-26)

1. **03986 SI conflict:** do not choose. Golden: base policy Section I project value
   CEV 3,04,51,20,000; separate extension-document value 43,79,69,332;
   relationship **unresolved** until the complete extension wording establishes
   whether it modifies, caps, replaces, or applies only to a period / unfinished
   works / residual exposure.
2. **Project policies:** report the governing project SI / CEV; components internal,
   displayed only to explain the affected interest or when the template requires.
3. **Fire / property:** the affected property's applicable SI; total SI only where the
   template calls for it or aggregate / floater structure requires context.
4. **Triggered sublimits:** a separate "Applicable limits / sub-limits" block, never
   primary SI rows.
5. **Uncertain excess:** "Applicable excess requires confirmation" to the surveyor;
   the client report never prints a guessed excess; candidates stay in the panel.
6. **Peril / cover line:** always internal (trigger graph); client report only where
   the FSR policy / admissibility section requires it.
7. **API placeholders** ("Other", "NA", "Unknown"): lower authority than a grounded
   document classification. *Note: this changes the §5.1 field-priority rule for
   placeholder values — implemented as an extension of the blankish list.*
8. **First release:** ontology for all Fire + Engineering + marine interfaces +
   BI / ALOP now; operational validation Fire + Engineering first; release scope never
   hardcoded into the ontology.
9. **Confidence gate:** HIGH auto-selects if deterministic checks pass; MEDIUM visible
   and confirmable; LOW / UNKNOWN never auto-print material conclusions.
10. **Warranties:** all internal; client report only when material to admissibility /
    assessment.
11. **Wording booklets:** exhaustive structural index + grounded provision extraction;
    claim derivation loads only structurally relevant provisions.
12. **Golden answers:** Claude drafts in P0B; the user confirms only technically
    disputed outputs.

---

## 18. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Table layouts vary across insurers | three encodings; lossless check; quote fallback; 20+ real policies |
| Coincidental sums | ≥ 2-signal rule; adversarial fixtures |
| Ontology too large to use | open enums; generic fallback; only a small subset prints |
| Output tokens grow | cell ids and anchors; bench before P8 lands |
| Strict grounding rejects noisy OCR | FUZZY tier; thresholds tuned on the corpus; rejections visible |
| Wording booklets cost | lighter indexing prompt; tier measured in P8 |
| Guard churn | per-phase list; update to the new contract, never loosen |
| Stored cases lack v2 data | converter for replay; billed re-read only on your decision |
| Two engines side by side | flag default v1; v1 deleted after sign-off |
| Regex text mangled by shell heredocs | regex edits only through Edit / Write |

---

## 19. Decision log

| Date | Decision | By |
|---|---|---|
| 2026-09-26 | Offline-only testing for the whole initiative | user |
| 2026-09-26 | v0.2 architecture corrections adopted (§2.13) | user review |
| 2026-09-26 | §17 answers 1–12 recorded | user |
| 2026-09-26 | Phases re-ordered: P0A ontology + golden spec before P0B goldens | user review |
| 2026-09-26 | v0.3 normalisation: value_concept, origin model, currency grounded-or-unknown, coverage vs admissibility, plural sections, uncertainty goldens | user review |
| 2026-09-26 | Engine is a separate package behind `POLICY_ENGINE`, same report field contract | proposed |
| 2026-09-26 | Phase-closure rule: a phase closes only when known defects are fixed or classified as later-phase work and its exit criteria hold; no next phase while an earlier one has a known defect | user |
| 2026-09-26 | P0A – P2.1 closed after the closure audit; next eligible phase P3 | user |
| 2026-09-26 | Isolation and cost contract made permanent (§15.1) | user |
| 2026-09-26 | P3 closed after its closure audit; next eligible phase P4 (not started) | user |
| 2026-09-27 | P4 closed after its closure audit; next eligible phase P5 (not started) | user |
| 2026-09-27 | P5: the claim model carries no policy peril family; perils.json is candidates only; the peril → policy-family mapping moves to P6 | user brief (P5) |
| 2026-09-27 | P5 closed after its closure audit; next eligible phase P6 (not started) | P5 audit |
| 2026-09-27 | P6: the v1 → model converter (stored v1 extraction replay) moves to P7 with the adapter that owns the v1 shapes; P6 replays the committed goldens only (storage/ is local-only) | P6 closure audit |
| 2026-09-27 | P6: the taxonomy is candidates only; a reference-only mapping never grants cover, and a clause regime / exclusion effect not characterised from the policy's own wording stays requires_confirmation (wording characterisation is S8 / P9) | P6 |
| 2026-09-27 | P6 closed after its closure audit; next eligible phase P7 (not started) | P6 audit |
| 2026-09-27 | P6 REOPENED: excess scope dimensions conjunctive (A22); storage & erection never silently includes testing (A23); a consequential-loss exclusion's effect stays open (A24); an unknown stage never becomes not_triggered (A25); REFERENCE TAXONOMY MAY PROPOSE A CANDIDATE, IT MUST NOT CREATE A CONTRACTUAL GRANT, EXCLUSION, CONDITION OR BREACH (A26, permanent); event-scoped derivation (A27); `missing` holds only missing dependencies (A28); the v1 → model converter stays in P7 | user review |
| 2026-09-27 | Normative golden expectations unsupported by their own policy / claim truth are classified for review (`derivation_review.json`, REVIEW verdict), never preserved by weakening a rule and never edited to pass | reopened P6 audit |
| 2026-09-27 | The claim-level result is a conjunction over the claim's parts (A34); a site regime with the stage unknown is routed but requires confirmation (A35); which claim amount a "% of claim amount" base means is never presumed (A36) | reopened P6 audit |
| 2026-09-27 | P6 closed again after the reopened closure audit (A22 – A36, zero known blockers); next eligible phase P7 (not started) | reopened P6 audit |
| 2026-09-27 | Normative goldens carry the evidence their definite results need (explicit synthetic policy / claim truth; never a catalogue or family assumption restored, never a rule weakened); the golden-sufficiency guard enforces it; the review registry is empty | user (P6 normalisation) |
| 2026-09-27 | C10 closed: a claim whose parts have different DEFINITE results is the internal `mixed`; an open part keeps the whole open; report wording is P7's | user (P6 normalisation) |
| 2026-09-27 | A37 – A43 fixed generically (relation scope nodes, `not_supplied`, stated peril scope by kind, specific phrase groups, stage boundaries + a clause's stated scope, placing-fact intersection, exclusions naming the loss peril); C1 – C7, C9 stay open, C8 resolved | P6 normalisation audit |
| 2026-09-27 | P6 closed after the golden-contract normalisation pass (normative replay 17 PASS / 0 REVIEW / 0 FAIL, zero known blockers); next eligible phase P7 (not started) | P6 normalisation audit |
| 2026-09-28 | The golden-sufficiency guard checks the semantic DIRECTION of the evidence, never its mere presence (A44 – A47); P6 stays closed, P7 not started | P6 polarity audit |
| 2026-09-28 | P7: under `POLICY_ENGINE=v2` the adapter's projection is the ONE writer of every owned policy key (incl. `deductible_excess` and the legacy flat SI keys); a v2 blank is a decision, never refilled by a v1 writer, the field cache or "As per Policy"; `reassert` is the last word after the API re-assertion; failure fails closed | P7 |
| 2026-09-28 | P7: §17 Q4 — triggered sub-limits print as ONE separate "Applicable Limits / Sub-limits" row; an add-on's own limit prints only when the add-on is `applicable` (§8.9: `triggered_not_claimed` never reaches the client) | P7 |
| 2026-09-28 | P7: printability = the §17 Q9 gate (HIGH prints; MEDIUM is a confirmable candidate; LOW / UNKNOWN never); an explicit non-INR currency is printed with its figure, never converted or shown as Rs. | P7 |
| 2026-09-28 | P7: `DERIVED_VERSION` stays; a v2 field set is stamped with an engine suffix | P7 |
| 2026-09-28 | P7: the v1 policy-structure READ still runs under v2 as the converter's input (its replacement is P8's v2 read); the doc_repo ENDORSEMENT classifier regex stays unfixed (shared v1 classification — fixing it changes v1; S0 roles already read endorsements for v2) | P7 closure audit |
| 2026-09-28 | P7 closed after its closure audit; next eligible phase P8 (not started); `POLICY_ENGINE` default stays v1 | P7 audit |
| 2026-09-29 | P8: under v2 the native read REPLACES the v1 policy reads of every S0-read policy document (never both); the stored native read IS the policy model, the flat / `policy_structure` fields beside it a one-way projection; the P7 converter is the migration fallback for v1-era documents only | P8 |
| 2026-09-29 | P8: incomplete policy input (a P8 unit, a v1 window) fails closed — nothing auto-prints while a hole could change a result | P8 closure audit |
| 2026-09-29 | P7 REOPENED for A52 (the converter did not carry v1 `_incomplete_windows`, so an incomplete legacy window could still auto-print); fixed, revalidated, RECLOSED before the P8 closure proceeded | P8 closure audit |
| 2026-09-29 | P8: P2's `certificate` (a registration / identity certificate) is claim-side evidence, never read as a contract — no "identity-only" policy read (departure from S2's role list, recorded) | P8 |
| 2026-09-29 | P8: the P5 claim-evidence grounding deferral is owned by P9 with an explicit exit criterion | P8 closure audit |
| 2026-09-29 | P8 closed after its closure audit; next eligible phase P9 (not started); `POLICY_ENGINE` default stays v1 | P8 audit |
| 2026-09-29 | P8 REOPENED for A62: a printed title is not a section's identity — `Section.path` (grounded P2 path, never the reader's) + interest + subject matter; ambiguity keeps both; P8 RECLOSED; P9 not started; default v1 | independent post-commit review |
| 2026-09-29 | P9: the mapping is a GATE over the P6 rules, never contract evidence (policy truth / P4 > grounded claim facts > mapping > taxonomy): it may hold back or open a conclusion, never manufacture one; no injected call = P6 alone | P9 |
| 2026-09-29 | P9: claim facts are grounded against the stored CLAIM-document text; a definite mapping resting only on ungrounded support is downgraded (MAPPING_UNGROUNDED_SUPPORT); an API / manual record is never page-verified | P9 (the P5 deferral, delivered) |
| 2026-09-29 | P9 closed after its closure audit; next eligible phase P10 (not started); P11 not started; `POLICY_ENGINE` default stays v1 | P9 audit |
| 2026-09-29 | P9 REOPENED for A69 – A71: P8's S0 route outranks the coarse doc_type for the claim side (ONE split, `adapter.claim_documents`, for the ClaimModel AND the claim page text; old repos unchanged; P7 / P8 bridge revalidated); a definite `maps_affected_subject` rests on its named subjects, each supported; current docs no longer claim zero v2 provider calls; P9 RECLOSED; P10 not started; default v1 | independent post-commit review |
| 2026-09-30 | P10 closed: the Builder derivation panel reads `_policy_derivation` only (view only, zero calls, zero decisions, surveyor-only, one implementation for Engineering and Fire); P11 not started; default v1 | P10 audit |
| 2026-09-30 | P11 split into P11-A (offline hardening, zero spend) and P11-B (the approved real run); P11 stays IN PROGRESS until P11-B; v2 default and v1 deletion are separate later decisions | user (P11) |
| 2026-09-30 | P8 REOPENED for A72 (a stored native read was reused across reader versions — `EXTRACT_VERSION` written, never compared): now part of the reuse identity, an old read is re-read / refused, never merged as current; RECLOSED | P11-A audit |
| 2026-09-30 | P9 REOPENED for A73 (P9 changed `_policy_derivation` but left the v2 derived stamp at `.p8`): stamp `.p9`, pinned to the reader + mapping versions by the hardening guard; RECLOSED | P11-A audit |
| 2026-09-30 | P7 REOPENED for A74 (docs only: the package docstring still said "no policy read or report integration yet"); RECLOSED | P11-A audit |
| 2026-09-30 | P11-A offline hardening checkpoint complete; P11 IN PROGRESS; real validation awaiting approval; default v1; v1 retained | P11-A audit |
| 2026-09-30 | P8 REOPENED for A75 (a native `policy_read` with its PolicyModel payload missing / None / empty was 'current', classified legacy and converted by `convert_v1`): a native record's presence is never legacy; a malformed one is re-read under v2 and refused by `build_conversion` (fail closed); v2 stamp `.p9.a75`, `EXTRACT_VERSION` unchanged; RECLOSED. P11-A checkpoint updated; P11 IN PROGRESS; P11-B not run; default v1 | post-checkpoint review |
| 2026-09-30 | Real 03986 pilot STOPPED (BLOCKED). P8 REOPENED (A76 an uncertain currency never removes a grounded amount; A77 one scope normaliser; A78 an uncertain concept keeps the amount with concept unknown, a percentage is never an amount) and P2 REOPENED (A79 a lone header row binds the next page's figure row); both RECLOSED. Provider infrastructure: H2 request-aware bounded read timeout, H3 every attempt ledgered (unknown cost never $0); H4 `pinned_engine`. `EXTRACT_VERSION` p8.2, v2 stamp `.p9.a79`. Controlled rerun REQUIRED; P11 IN PROGRESS; default v1; v1 retained | real pilot (P11-B) |
| 2026-10-01 | P8 reopened for A84: FULL requests use 12,000 chars + 12 parts; over-bound parts decompose by whole P2 blocks / rows; oversized atomic leaves fail before provider. Nine-document offline corpus comparison and exact four-window 03986 Policy.PDF replay recorded in the changelog. `EXTRACT_VERSION` p8.6, v2 suffix `.p9.a84`, P9 p9.2. Resumable runner remains a blocker; real run NOT RUN; default v1; v1 retained | offline continuation |

---

## 20. Plan self-audit (v0.3, 2026-09-26)

Textual audit of this file only (`grep` over `POLICY_ENGINE_PLAN.md`). Re-run it
after every plan edit; P0A starts only on a clean audit.

| # | Check | Result |
|---|---|---|
| 1 | Duplicate headings | none |
| 2 | "lowest correct" / "lowest SI" | none — the only rule is the most specific operative insured-value node that contractually measures the damaged interest |
| 3 | Unconditional endorsement > schedule > wording precedence | none — typed effect + same scope + effective date + modifying wording |
| 4 | `class` vs `concept` in the monetary model | normalised to `value_concept`; residual hits are "POLICY-class document" (document classification), the idiom "first-class", and §8.7's sentence stating there is no class field |
| 5 | Currency default | none — currency is `{code, status, evidence}`, grounded or `unknown`; the only `"INR"` literal is the *explicit* example in §7.0 |
| 6 | Obsolete binary add-on / exclusion / warranty rules | none — §8.9 states and §8.10 dimensions only |
| 7 | Duplicate P0 / P0A / P0B definitions | one P0A, one P0B, no bare P0 |
| + | Singular `applicable_section` | none |
| + | `derivation_role` stored on a value | none — Derivation only; the golden validator rejects it |

---

## Appendix A — 03986: expected derivation (DRAFT)

```
program            marine-cum-erection (project program; transit + erection regimes)
documents          Policy.PDF - schedule; RT_-1 - endorsement / extension_of_policy
sections           S1 material damage (granted); S2 third-party liability (granted);
                   marine transit limits (page 1)
policy state       loss 18-08-2026 inside 19-02-2026 00:00:01 .. 31-01-2027 23:59:59;
                   not in break period 01-02-2026 .. 18-02-2026;
                   testing: allowed 1 month, actual period unknown;
                   maintenance: allowed 12 months, actual period unknown
claim              flood / inundation (dam sluice gates opened after heavy rain)
                   -> STFI, AOG; affected: laid water-supply pipelines + valves =
                   contract works, installed; no third-party damage evidenced; no BI;
                   claimed: supply + erection of damaged material incl. "20% extra due
                   to price hike"; debris removal not claimed
trigger graph      rainfall + dam discharge -> flood_inundation (ontology_mapping) ->
                   STFI YES (origin policy_document) -> no direct flood exclusion found ->
                   S1 material damage -> insured interest: contract works ->
                   operative value: CONFLICT -> limits: see below -> AOG excess
applicable sects   [S1 material damage, role primary]   (S2 TPL not engaged)
coverage_status    covered (flood under STFI / AOG)
admissibility      requires_confirmation (operative value unresolved; Memo 6 missing)
currency           explicit: the schedule prints the rupee sign (rendered as "`" in
                   the text layer, e.g. "Sum Insured (In `)", "Total (`)")
operative value    CONFLICT_UNRESOLVED - grounded, overlapping scope:
                     schedule S1 Completely erected value   3,04,51,20,000
                     extension "Applicable Sum Insured during
                     Extension Period"                        43,79,69,332
                   relationship (modifies / caps / replaces / period-only / residual
                   exposure) not established by the documents -> nothing auto-printed,
                   both are candidates, SI_CONFLICT to the surveyor
components         1(b) 1,69,23,78,771 + 1(c) 55,29,80,179 + 1(d)a 79,97,61,050
                   + zero rows = CEV exactly; signals: same section, total-like label,
                   exact arithmetic -> component_of (strong)
sublimits          Rail/Road 10,00,00,000 per conveyance     - not_triggered (loss at
                                                               site, not in transit)
                   Air/Sea 10,00,00,000 any one vessel        - not_triggered
                   Location Clause 10,00,00,000                - POTENTIALLY_APPLICABLE /
                     wording-dependent: the clause concerns the insured interest in a
                     locality before shipment / after discharge, and says inland
                     conveyance is not shipment; decided only after S8 characterises
                     the full wording and S9 evaluates it against the claim facts
excess             "For Acts of God claims (as per Memo 6)": 10% of claim, minimum =
                   testing-period excess (resolved: 5% of claim, min Rs. 2,00,000),
                   maximum Rs. 5 Crores - SELECTED (specific peril overrides storage &
                   erection); reference "Memo 6" MISSING -> confidence medium.
                   Stage uncertainty does not change the outcome -> not asked
add-ons            escalation (1(b) / 1(d)a)        claimed_pending_support /
                                                    requires_confirmation (estimate adds
                                                    20% price rise; item category of pipes
                                                    is the surveyor's call)
                   debris removal 50,00,000         triggered_not_claimed
                   professional fees 45,67,680      triggered_not_claimed
                   expediting (30% of net claim)    not_triggered / not claimed
                   off-site storage 15,22,56,000    not_triggered (loss at site)
                   additional customs duty          not_triggered (indigenous material)
                   owners' surrounding property     not_triggered (none damaged)
                   limit-0 add-ons                  not_granted
                   (5%-of-CEV / 0.15%-of-CEV relations recorded as corroborative only)
exclusions         ENG 003 terrorism - present, not_triggered, effect none
must_extract       CEV; Rail/Road limit; Air/Sea limit; Location Clause limit; TPL
                   limits (as liability); AOG excess; extension applicable SI; break
                   period
must_not_infer     testing had started; Location Clause definitely applies / does not
                   apply; extension SI supersedes CEV; CEV supersedes extension SI;
                   Memo 6 wording
must_never_be_SI   TPL 25,00,00,000; debris 50,00,000; professional fees 45,67,680;
                   off-site storage 15,22,56,000; customs duty 10,00,00,000; transit /
                   location limits 10,00,00,000; premium 17,09,329; estimate 36,32,309.94
missing info       what the extension "Applicable Sum Insured" represents (complete
                   extension wording / insurer confirmation); Memo 6 wording; whether
                   escalation is claimed as such
type of policy     MARINE-CUM-ERECTION INSURANCE POLICY (API "Other" is a placeholder)
```

---

## Appendix B — Glossary

- **SI** — Sum Insured. **TSI** — total sum insured.
- **CEV** — Completely Erected Value (usual insured value in EAR / MCE).
- **EAR / CAR / MCE / CECR** — Erection All Risks / Contractors All Risks /
  Marine-cum-Erection / Civil Engineering Completed Risks.
- **IAR** — Industrial All Risks. **SFSP** — Standard Fire and Special Perils.
- **MB / BPP / CPM / EEI / DOS** — Machinery Breakdown / Boiler & Pressure Plant /
  Contractors' Plant & Machinery / Electronic Equipment / Deterioration of Stock.
- **BI / LOP / MLOP** — Business Interruption / Loss of Profit / Machinery LOP.
  **ALOP / DSU** — Advance LOP / Delay in Start-Up. **ICOW** — Increased Cost of Working.
- **TPL** — Third Party Liability. **AOA / AOY** — any one accident / any one year.
- **STFI** — Storm, Tempest, Flood, Inundation. **AOG** — Acts of God.
  **RSMD** — Riot, Strike, Malicious Damage.
- **STOP** — Stock Throughput Policy.
- **Excess / deductible**; **time excess**; **sub-limit**; **floater**;
  **declaration policy**; **first loss**; **reinstatement / market value**;
  **break period** — as in v0.1.
- **Operative insured-value node** — the insured value that contractually measures
  the damaged interest (§9 S9).

---

## Appendix C — Related defects found during the inspection

1. `backend/rag/doc_repo.py:106` — second ENDORSEMENT signal regex contains literal
   BACKSPACE characters (`\x08`) where `\b` was meant; never matches. v1 code:
   P7 left it (shared v1 classification); on request. S0 roles replace it for v2.
2. Website-API placeholder `policyType = "Other"` outranks the document (03986
   printed "Other Policy"). Decided: §17 Q7.
3. Mojibake in stored text (04118) — S0.
4. Debris add-on judged applicable with no debris cost (03986) — §8.9 states.
5. Fire-perils section judged applicable to a theft (03887) — trigger graph.
6. Extension typed POLICY (03986); annexure skipped by the schedule gate (04118);
   certificate and intimation typed POLICY (03843) — S0 roles.
