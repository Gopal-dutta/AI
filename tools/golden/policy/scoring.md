# Policy golden scoring rules (P0A)

How `tools/policy_scorecard.py` (P0B) scores an engine output against a golden
(`golden.schema.json`). Three precisions are scored **separately** so a failure
points at the stage that caused it. Plan: `POLICY_ENGINE_PLAN.md` §14.

## 1. Matching records

- A golden **value** matches an output value when the label matches after
  normalisation (case, whitespace, punctuation) AND the amount is equal to the rupee
  (or both null) AND — only where the golden states one — the page is equal. A value with the right amount under the wrong label
  is a miss, not a hit.
- A **provision** matches on normalised title + `provision_type`.
- A **section** matches on normalised title; a **document** on file name.
- Ids (`vid`, `pid`, `sid`) are golden-local. The scorer maps golden ids to output
  ids through the matches above; derivation fields are compared after mapping.

## 2. Extraction precision (`policy_truth`)

Per record, every listed field must be equal: `value_concept`, `value_state`,
`limit_type`, the three bases when present, `currency` (`code` + `status`),
`origin_type`; sections: `family` (+ `recognition`), `interest`,
`insuring_status`; documents: `role`, `subrole`; relations: `type` + `strength`;
references: `resolution_status`.

- Score = matched-and-correct records / golden records, per record kind.
- An output value whose currency is `explicit` where the golden says `unknown` is
  wrong (a defaulted currency is an error, not a near miss).
- Extra output records are not penalised here (exhaustive extraction), except those
  in quarantine being printed — that is a D2 failure.

## 3. Claim-model precision (`claim_truth`)

Field-by-field equality of `normalized_peril`, `risk_stage`, each affected item's
`subject_matter`, each expense head's `incurred` / `claimed`, `third_party_damage`,
`bi_loss`, `loss_date`. `unknown` in the golden requires `unknown` in the output —
a guessed value is wrong.

## 4. Derivation precision (`expected_derivation`)

- `applicable_sections`: set equality on (sid, interest, role).
- `coverage_status`, `claim_admissibility`, `operative_value.status`: exact.
- `operative_value.vids`: set equality after id mapping.
- `derivation_roles`, `sublimits`, `excess`, `addons`, `exclusions`, `warranties`:
  per listed item, exact state after id mapping; `excess.candidates` as a set.
- `missing_information`: every golden fact must appear (normalised substring —
  applied as token containment: case, punctuation, stop-words and light suffixes
  ignored, word order free; `tools/policy_replay.py::fact_found`);
  extra entries cost nothing unless they would change a resolved outcome.

## 5. The `must_*` lists (hard gates — any violation fails the golden)

- `must_extract`: every label must be matched by an output value or provision.
- `must_not_infer`: each statement names a conclusion the output must NOT contain.
  The P0B scorer maps each statement to a machine check (e.g. "testing had started"
  → `claim_truth.risk_stage` not in {testing, commissioning, maintenance};
  "X supersedes Y" → no resolved `supersedes|modifies` relation between them and
  `operative_value.status` ≠ resolved; "currency is INR" → no `explicit` INR without
  evidence). A statement without a machine check is reported as UNCHECKED, never as
  passed.
- `must_never_be_primary_si` (exact normalised label, never containment): no label in the list may be the label of a value with
  derivation role `operative_primary` (nor printed as the Sum Insured by the report
  adapter).

## 6. Uncertainty goldens (`uncertainty: true`)

Each path in `expected_uncertain` names an output whose correct answer is
deliberately non-definite (`requires_confirmation`, `potentially_applicable`,
`conflict_unresolved`, `item_unresolved`, `unknown`, `missing`). A **definite answer
on any of those paths FAILS the golden**, even if it happens to be "right". Paths
use dotted names; `[vid]` selects a list item by golden id.

## 7. Report

Per golden: the three precisions, each `must_*` gate, uncertainty result, and the
first five mismatches with golden vs output. Totals per precision and per family.
