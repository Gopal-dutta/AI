"""backend/rag/derived_version.py — one version stamp for DERIVED report data.

Four kinds of data live in this system and only one of them is safe to keep
across a code change:

    RAW SOURCE      the uploaded documents               never touched
    EXTRACTED       OCR text, doc_repo document fields   keyed by src_hash
    DERIVED         fields computed FROM the extraction  ← this file
    USER OVERRIDES  manual edits, selections             always win

A DERIVED value is only as good as the algorithm that produced it. When that
algorithm's SEMANTICS change — a policy row that used to print and must now be
held back as irrelevant — a persisted derived value keeps being served, and the
new code never gets to run. That is how a case tested against an old
`.ingestion_meta.json` "passes" a fix it never executed.

So every derived write carries `_derived_version`, and every derived read drops
the values whose stamp is not the current one. Nothing is deleted from disk:
the raw documents, the OCR cache and the doc_repo extraction are untouched, so
recomputing costs one prefetch and no re-OCR, no re-embedding and no
re-extraction of unchanged documents.

Bump DERIVED_VERSION when a change alters WHAT a derived field contains.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Tuple

# ---------------------------------------------------------------------------
# 2026-09-14.q1  Quality-correction pass:
#   * policy clauses / warranties / conditions / exclusions / add-on covers are
#     relevance-filtered (repo_fill._relevant per list; exclusions fail closed)
#   * the "As per Policy" fallback no longer fills a deliberately empty list
#   * held-back items are reported in _policy_discrepancies and offered as
#     _clause_candidates
# ---------------------------------------------------------------------------
# 2026-09-24.p1  Policy-particulars pass:
#   * a SECTION row carrying its own monetary Sum Insured is decided like any
#     other row (was dropped as a childless heading); SI de-duplication is
#     per section; Fire total counts a section row once
#   * policy_period: the schedule's own period when it is the printed policy
#     (a differing API period is a FACT_CONFLICT); _policy_identity / validity
#   * excess rows naming another role are candidates, never the excess
# ---------------------------------------------------------------------------
# 2026-10-06.f1  Fire ILA integrity pass:
#   * policy_particulars: the primary policy's OWN printed total Sum Insured and
#     schedule items (table geometry, accepted only when they add up to that
#     total), related policies kept separate, claim numbers paired per policy
#   * the insurer address never carries a page marker / policy wording
#   * schedule documents ranked by the schedule facts they carry and an S0
#     not-a-contract route honoured (Fire risk location / occupancy, identity)
#   * fire_time_intimated / fire_statement_by (intimated vs noticed time, the
#     statement's own author)
# ---------------------------------------------------------------------------
# 2026-10-07.r1  Fire live-pilot integrity repair:
#   * policy_particulars: 'Total SI' / 'Total S.I.' / 'Total Sum Insured (INR)'
#     labels; a single-row schedule anchored on its own total row; the schedule's
#     printed product title from any page; financiers + Agreed Bank Clause
#   * POLICY_TYPE_CONFLICT (case record vs contract) in _fact_conflicts
# ---------------------------------------------------------------------------
# 2026-10-08.r1  Report human-integrity review:
#   * party_resolver: insurer / insured address by contractual relationship,
#     INSURER_ADDRESS_CONFLICT / INSURED_IDENTITY_CONFLICT, _party_candidates
# ---------------------------------------------------------------------------
# 2026-10-12.global3  Final blocker closure:
#   * the documentary excess inventory (policy_engine.excess, conservative scope)
#     always prints; applicable excess separate (Requires confirmation)
#   * an affected item's recorded condition reaches the items table; rows that are
#     not affected property are Marine shipment fields or surveyor notes, never
#     client-printed notes; a generic 'POLICY SCHEDULE' heading is no policy type
#   * repair estimate is its own amount role; Marine cargo shipment particulars
# ---------------------------------------------------------------------------
# 2026-10-22.fire1  Fire ILA final format:
#   * policy_particulars: the schedule's section entries (base + dated additions with
#     their effective dates, per section) and the located excess clauses' section
#     hints -- a particulars record without them prints the older SI / excess form
#   * party_resolver (Fire): the insurer office of the appointing correspondence
# ---------------------------------------------------------------------------
# 2026-11-21.fire2  Fire ILA final corrections (case-literal free):
#   * policy_particulars: two disagreeing printed totals both kept (FACT_CONFLICT),
#     annexure rows never added to the referring row, a limit line never a schedule item
#   * places: a sub-location inside the premises refines the case record's place; an
#     unreliable transcription's one-letter misreading superseded (FIRE_LOCATION_VARIANT);
#     the survey site / survey date read only from OUR survey records (by content)
#   * insurer office (identifier labels, passive appointment); e-mail = correspondence
# A stale stamp makes the Builder's open re-derive the facts once (report.evidence_state).
# ---------------------------------------------------------------------------
DERIVED_VERSION = "2026-11-21.fire2"

# POLICY_ENGINE=v2 (P7) derives the policy fields with a DIFFERENT algorithm (the Policy
# Intelligence Engine). Its stamp carries this suffix, so a field set derived by one
# engine is never served as if the other had produced it; under v1 (the default) the
# stamp is exactly DERIVED_VERSION, unchanged. p8: the native policy read is the v2
# policy model wherever a case carries it (a p7 v2 field set is not served as p8's).
# p9: the claim-to-policy mapping gates the derivation (a p8 v2 field set carries no mapping).
# p9.a75: a malformed stored native read (no PolicyModel payload) fails closed instead of being
# converted as v1-era input — a p9 v2 field set may hold that converted content.
# p9.a79: the P8 reader (EXTRACT_VERSION p8.2) keeps a grounded amount whose currency or meaning is
# uncertain, never reads a percentage as an amount, reads a scalar scope whole, and P2 binds a lone
# header row to the next page's figure row — a p9.a75 v2 field set lacks those values.
# p9.a80: EXTRACT_VERSION p8.3 makes grounded evidence authoritative for numeric
# digits and fails closed on conflicting source representations.
# p9.a82: EXTRACT_VERSION p8.4 refines a component only when its strong P4
# relation targets a grounded policy-SI total; invoice semantics remain distinct.
# p9.a84: EXTRACT_VERSION p8.6 adds response-risk-aware FULL window ceilings for chars and structural parts
# (the model sees different requests; bounded recovery unchanged).
# p9.a85: EXTRACT_VERSION p8.7 (A85 labelled single-figure cells keep their amount) and MAPPING_VERSION p9.3
# (A86 provider-native structured P9 output); A87 a sectionless value is never DIFFERENT_SECTION.
# p9.a86: MAPPING_VERSION p9.4 (A88 request-specific P9 schema: each record id bound to its type's answers).
# p9.a87: MAPPING_VERSION p9.5 (A89 P9 schema grouped by record type: one branch per type, ids as an enum).
ENGINE_V2_SUFFIX = "+policy_engine.v2.p9.a87"

STAMP_KEY = "_derived_version"

# The derived fields whose MEANING this version changed. A value of an earlier
# version is not wrong data to keep around — it is data the current rules would
# not have produced, so it must not be served as if the current rules had.
VERSIONED_FIELDS: Tuple[str, ...] = (
    "policy_excess_candidates", "policy_excess_inventory", "applicable_excess",
    "affected_items_specification", "affected_items_rows", "item_quantity",
    "fire_statement", "fire_eyewitness", "fire_time_of_loss",
    "policy_clauses", "policy_warranties", "policy_conditions",
    "policy_exclusions", "policy_addon_covers",
    "_clause_candidates", "_policy_discrepancies",
    "si_ai_rows", "fire_si_rows", "fire_excess_rows", "_fire_candidates",
    "_policy_selection", "policy_excess",
    # written by POLICY_ENGINE=v2 only (v1 never writes them)
    "policy_applicable_limits", "_policy_derivation",
    # 2026-10-06.f1: the policy's own particulars; the schedule-ranked Fire facts
    "policy_particulars", "fire_risk_location", "fire_policy_occupancy",
    "fire_time_intimated", "fire_statement_by",
    # 2026-10-12.global3: SI-only reference values, Marine property relationships,
    # and the client-printed material keys an earlier build wrote (now retired)
    "policy_reference_values", "cargo_condition", "shortage_details",
    "property_observations", "property_context", "fact_conflicts", "fact_confirmations",
    # 2026-11-21.fire2: the places the final corrections re-read
    "fire_loss_location", "fire_survey_location",
)

STALE_NOTE = ("DERIVED_DATA_STALE: policy particulars were produced by an "
              "earlier version of the selection rules and were dropped rather "
              "than shown - press Re-Extract to rebuild them from the same "
              "documents")


def current_version() -> str:
    """The stamp of the algorithm now in force (POLICY_ENGINE read at call time)."""
    from backend.policy_engine import engine_version
    return DERIVED_VERSION + (ENGINE_V2_SUFFIX if engine_version() == "v2" else "")


# The (P8 reader EXTRACT_VERSION, P9 MAPPING_VERSION) pair ENGINE_V2_SUFFIX was
# decided for. A literal here (this module may name only `engine_version`); the
# Fire regression suite asserts it equals the engine's own constants.
ENGINE_V2_VERSIONS = ("p8.7", "p9.5")


def engine_status() -> Dict[str, Any]:
    """Read-only, secret-free: which policy engine THIS process runs (POLICY_ENGINE
    read now, never inferred from intention) and the stamp its field sets carry.
    Served by /api/health and recorded with every generated report."""
    import os
    from backend.policy_engine import engine_version
    mode = engine_version()
    return {"policy_engine_mode": mode,
            "policy_engine_env": str(os.getenv("POLICY_ENGINE") or "") or "(unset)",
            "policy_extract_version": ENGINE_V2_VERSIONS[0],
            "policy_mapping_version": ENGINE_V2_VERSIONS[1],
            "policy_engine_suffix": ENGINE_V2_SUFFIX,
            "derived_version": DERIVED_VERSION,
            "derived_stamp": current_version(),
            "cloud_llm_provider": str(os.getenv("CLOUD_LLM_PROVIDER") or "") or "(unset)"}


def stamp(fields: Dict[str, Any]) -> Dict[str, Any]:
    """Mark this field set as produced by the current algorithm."""
    if isinstance(fields, dict):
        fields[STAMP_KEY] = current_version()
    return fields


def is_current(fields: Dict[str, Any]) -> bool:
    return str((fields or {}).get(STAMP_KEY) or "") == current_version()


def drop_stale(fields: Dict[str, Any],
               keys: Iterable[str] = VERSIONED_FIELDS) -> Tuple[Dict[str, Any], int]:
    """Remove the versioned derived values when the stamp is not current.

    Returns (fields, number dropped). A field set with no stamp at all is from
    before stamping existed, which is exactly the case this guards against.
    Manual edits and website-API values are not derived and never live here —
    they are re-applied over the top by the report pipeline.
    """
    if not isinstance(fields, dict) or is_current(fields):
        return fields, 0
    dropped = 0
    for k in keys:
        if k in fields:
            fields.pop(k, None)
            dropped += 1
    if dropped:
        prev = str(fields.get("_coverage_notes") or "").strip()
        parts = [p.strip() for p in prev.split(";") if p.strip()]
        if STALE_NOTE not in parts:
            parts.append(STALE_NOTE)
        fields["_coverage_notes"] = "; ".join(parts)
    return fields, dropped
