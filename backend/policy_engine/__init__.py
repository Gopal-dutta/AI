"""Policy Intelligence Engine (POLICY_ENGINE_PLAN.md).

P1 data model + ontology; P2 / P2.1 S0 layout and document roles (layout.py,
roles.py); P3 numbers, currency, formulas, dates, periods, references (numbers.py) and
deterministic grounding + quarantine (grounding.py); P4 the policy graph — structural
relations, references, checks, conflicts, lineage (reconcile.py) — and the policy state
at a loss date (state.py); P5 the claim model — what the claim evidence says happened,
never whether a policy responds (claim.py); P6 the derivation — PolicyModel x ClaimModel
-> one Derivation (one per claim event, aggregated conservatively): sections, operative
insured value, limits, add-ons, exclusions, warranties, excess, confidence and the trigger
graph, deterministic; the advisory reference data in backend/data/policy_taxonomy.json
proposes candidates and never creates a contractual conclusion (derive.py); P7 the v1 ->
model converter and the report projection (adapter.py); P8 the native policy read
(extract.py); P9 the claim-to-policy mapping through an injected call (mapping.py). The
Builder panel (P10) reads `_policy_derivation` and never imports this package.
Nothing in the pipeline calls this package while POLICY_ENGINE is v1 (the default); v2 is
wired only through the approved integration points (tools/policy_isolation.py).
"""
from __future__ import annotations

import os

_VERSIONS = ("v1", "v2")


def engine_version() -> str:
    """POLICY_ENGINE, read at call time: 'v1' (default, legacy path) or 'v2'."""
    v = str(os.getenv("POLICY_ENGINE", "v1") or "").strip().lower()
    return v if v in _VERSIONS else "v1"


def enabled() -> bool:
    return engine_version() == "v2"
