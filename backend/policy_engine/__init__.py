"""Policy Intelligence Engine (POLICY_ENGINE_PLAN.md).

P1 data model + ontology; P2 / P2.1 S0 layout and document roles (layout.py,
roles.py); P3 numbers, currency, formulas, dates, periods, references (numbers.py) and
deterministic grounding + quarantine (grounding.py); P4 the policy graph — structural
relations, references, checks, conflicts, lineage (reconcile.py) — and the policy state
at a loss date (state.py); P5 the claim model — what the claim evidence says happened,
never whether a policy responds (claim.py); P6 the derivation — PolicyModel x ClaimModel
-> one Derivation: sections, operative insured value, limits, add-ons, exclusions,
warranties, excess, confidence and the trigger graph, deterministic, with advisory
reference data in backend/data/policy_taxonomy.json (derive.py). No policy read or
report integration yet. Nothing in the pipeline calls this package while POLICY_ENGINE
is v1 (the default); v2 wiring arrives in P7.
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
