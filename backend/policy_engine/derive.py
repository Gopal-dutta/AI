"""P6 — the Derivation engine (S9): PolicyModel x ClaimModel -> ONE Derivation.

The first stage that combines the policy (P1 model + P4 relations / references / state)
with the claim (P5 claim model) to derive claim-relevant policy conclusions. Deterministic,
offline, no provider call; reference knowledge comes from backend/data/policy_taxonomy.json
(candidates only — the policy's own structure and wording always outrank it).

    derive(policy, claim[, mapping]) -> Derivation   (validated, JSON round-trips, check_links clean;
                                                      a P9 MappingResult is a gate, never evidence)

The coverage trigger graph, in explanation order (plan 9 S9):

    claim fact -> normalised peril -> insuring clause / cover indicator -> exclusion
    -> section -> extension / add-on -> condition / warranty -> insured interest
    -> operative insured value -> valuation basis -> limits / sublimits -> deductible

Permanent rules (tests: tools/test_policy_derive.py):
  * the primary insured value is the MOST SPECIFIC OPERATIVE insured-value node that
    contractually measures the damaged interest — never the largest, latest, first, a
    sublimit, add-on / location / liability limit, deductible, premium or a claim figure;
    parents, components and narrower caps are retained separately; nothing is chosen by
    its amount
  * applicable_sections is plural; a printed heading is not cover; MD, BI and liability
    are separate interests; physical damage never implies an MD claim the insured does not make
  * an endorsement effect changes a value only when P4 proved it (strong) and it is in
    force on the loss date; otherwise both values stay (SI_CONFLICT) — never latest-wins
  * add-ons carry the lifecycle granted / triggered / incurred / claimed / supported /
    assessed as separate facts; exclusion presence is not engagement; warranty presence is
    not breach, and a breach is never inferred; an exclusion no concept reads whose own words
    name the loss peril is POTENTIAL (its effect the wording's), never silently not engaged (A43)
  * an excess is computed only when every base / reference is uniquely grounded in one
    explicit currency (stated rates only); a claim-amount base is a claim-side figure, and
    WHICH claim amount it means (claimed / assessed / adjusted) is the wording's open question
  * missing inputs never yield a confident answer: requires_confirmation / conflict_unresolved
    / not_determined with the missing fact
  * EVIDENCE RULE (A26): REFERENCE TAXONOMY MAY PROPOSE A CANDIDATE. IT MUST NOT CREATE A
    CONTRACTUAL GRANT, EXCLUSION, CONDITION OR BREACH. A definite coverage result reads the
    policy: a cover indicator, a grounded peril / stage scope, present insuring wording or a
    granted peril extension; family / catalogue support alone is requires_confirmation / open.
    Policy words are read no wider than they speak (A39, A40): a stated peril scope reaches a
    loss peril only of its own kind (never a sibling under a shared umbrella such as acts of
    god / STFI), and a specific word names its specific group ('flood' is not 'storm')
  * a stated stage scope may name a BOUNDARY (Scopes.stage_boundary): a stage there is 'maybe'
    — the wording decides — never 'yes' and never 'no' (A23 for stated scopes); a limit 'as per'
    a named clause takes that clause's stated scope before any catalogue regime (A41)
  * placing facts narrow each other (installed, not taken over ...): their stage sets intersect,
    in any order (A42)
  * a P4 scope node is read through the same literal / boundary and peril tables as the label it
    came from; a node no table reads is a question, never 'no' (A37)
  * absence is never a negative (A25, A32, A33): an unknown / conflicting stage or fact leaves
    the trigger open unless an independent grounded fact rules it out; a stated list of damaged
    items is not a statement that nothing else was damaged; a model holding no material-damage
    section is not 'no material-damage cover'; a routed site regime with the stage unknown is
    requires_confirmation (A35)
  * scopes are conjunctive (A22, A29): every stated dimension (peril, stage, item — the item
    across EVERY damaged item) must match; '/'-separated alternatives are disjunctive; a stage
    the wording names literally is 'yes', a boundary stage it leaves to its wording 'maybe' (A23)
  * one derivation per claim EVENT (A27): facts cross an event boundary only through an explicit
    relation a rule reads; the claim level aggregates conservatively. The claim-level coverage /
    admissibility is a CONJUNCTION over the claim's parts (A34) — sections, interests, events —
    combined by `combine` (C10): an open part keeps the whole open (not_determined, then
    requires_confirmation); definite parts that differ are a KNOWN MIXTURE, 'mixed' (internal;
    report wording is P7's), never requires_confirmation merely because they differ; every
    part keeps its own result; one part never stands for, or fails, another
  * admissibility is never concluded past an open input, 'not_supplied' included (A38)
  * DerivationInfo.missing holds only declared missing facts; explanations are notes (A28);
    an open insurance question is named, never answered by default (A24, A36)
  * no case, insurer or family literal: families, perils, stages and phrases live in the
    taxonomy and the ontology, never in this file
"""
from __future__ import annotations

import copy
import io
import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from backend.policy_engine import model as M
from backend.policy_engine import numbers as N
from backend.policy_engine import ontology as O
from backend.policy_engine.claim import perils as _claim_reference

TAXONOMY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data",
                             "policy_taxonomy.json")

# value_state groups (closed ontology vocabulary)
_FIGURE = ("figure",)
_NOT_INSURED = ("declared_zero", "nil", "na", "not_covered", "not_selected", "no")
_OPEN_STATES = ("blank", "dash", "unknown")
_REF_STATES = ("as_per_annexure", "as_per_reference")
_EFFECT_TYPES = ("supersedes", "modifies", "extends", "restricts")
_CONF_ORDER = ("high", "medium", "low", "unknown")


class DerivationInputError(ValueError):
    """The inputs are not a PolicyModel and a ClaimModel."""


@lru_cache(maxsize=1)
def taxonomy() -> dict:
    with io.open(TAXONOMY_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def _tx(key: str) -> Any:
    ent = taxonomy()[key]
    return ent["values"] if isinstance(ent, dict) and "values" in ent else ent


def _entries(key: str) -> Dict[str, Any]:
    return {k: v for k, v in taxonomy()[key].items() if k != "_doc"}


# ── phrase matching: plain words on boundaries, '&' read as 'and', negation-aware ─
def _norm(s: Any) -> str:
    s = str(s or "").lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


@lru_cache(maxsize=1)
def _negations() -> Tuple[Tuple[str, ...], ...]:
    return tuple(tuple(_norm(n).split()) for n in _claim_reference()["negations"])


def _negated(words: List[str], i: int) -> bool:
    """A negation within the four words before position i ('No 2' is a number)."""
    for j in range(max(0, i - 4), i):
        for neg in _negations():
            k = len(neg)
            if j + k <= i and tuple(words[j:j + k]) == neg:
                if neg == ("no",) and j + 1 < len(words) and words[j + 1].isdigit():
                    continue
                return True
    return False


def find(text: Any, phrases: Iterable[str], negation: bool = True) -> List[Tuple[str, int, List[str]]]:
    """(phrase, word index, clause words) for every occurrence, clause by clause."""
    out: List[Tuple[str, int, List[str]]] = []
    for clause in re.split(r"[.;:,\n\r]+", str(text or "")):
        words = _norm(clause).split()
        if not words:
            continue
        for p in phrases:
            pw = _norm(p).split()
            for i in range(len(words) - len(pw) + 1):
                if pw and words[i:i + len(pw)] == pw and not (negation and _negated(words, i)):
                    out.append((p, i, words))
    return out


def has(text: Any, phrases: Iterable[str], negation: bool = True) -> bool:
    return bool(find(text, phrases, negation))


def _s(t: Any) -> Optional[str]:
    """A LISTED domain term as a string; an UnknownTerm / None -> None."""
    return t if isinstance(t, str) and t != "unknown" else None


def _uniq(xs: Iterable[Any]) -> List[Any]:
    out: List[Any] = []
    for x in xs:
        if x is not None and x not in out:
            out.append(x)
    return out


def _worst(*cs: Optional[str]) -> str:
    known = [c for c in cs if c]
    return max(known, key=_CONF_ORDER.index) if known else "unknown"


_OPEN_RESULTS = ("not_determined", "requires_confirmation")


def combine(results: Iterable[Optional[str]]) -> str:
    """The result of a claim made of PARTS (sections, interests, events) — C10. The most open part wins
    (not_determined, then requires_confirmation): a known missing fact never lets the whole be decided.
    When every part is DEFINITE, equal parts give that result and different parts are a KNOWN MIXTURE,
    'mixed' — never requires_confirmation merely because the parts differ. Works for coverage
    (covered / excluded / not_granted / mixed) and admissibility (prima facie admissible / not / mixed)."""
    rs = [r for r in results if r]
    if not rs:
        return "not_determined"
    for o in _OPEN_RESULTS:
        if o in rs:
            return o
    return rs[0] if len(set(rs)) == 1 else "mixed"


def _combine_inputs(outcomes: List[str]) -> str:
    """One admissibility input across the claim's parts (events): equal -> that outcome; an open outcome
    keeps it open; definite outcomes that differ (ok / fails / mixed) -> mixed (C10)."""
    if len(set(outcomes)) == 1:
        return outcomes[0]
    for o in ("not_determined", "requires_confirmation", "not_supplied"):
        if o in outcomes:
            return o
    return "mixed"


def _dmy(iso: str) -> str:
    return "%s-%s-%s" % (iso[8:10], iso[5:7], iso[0:4]) if re.match(r"^\d{4}-\d{2}-\d{2}", iso or "") else str(iso)


def _idn(x: Any) -> str:
    return re.sub(r"[\s\-_./]", "", str(x or "").upper())


def _real_id(x: Any) -> bool:
    """An identifier safe to look for inside free text: letters AND digits, >= 3 characters."""
    t = _idn(x)
    return len(t) >= 3 and bool(re.search(r"[A-Z]", t)) and bool(re.search(r"\d", t))


# ═════════════════════════════════════════════════════════════════════════════
# Claim context — what the claim facts establish (read, never inferred)
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class Subject:
    ref: str
    description: str
    families: List[str] = field(default_factory=list)
    categories: List[str] = field(default_factory=list)
    identifiers: List[Tuple[str, bool]] = field(default_factory=list)     # (raw, partial)
    interest: Optional[str] = None
    settled: bool = True           # the brief's settled subject matter; a P5 family is a CANDIDATE (False)


@dataclass
class ClaimText:
    fid: str
    text: str
    kind: str
    level: Optional[str] = None
    confirmed: bool = False
    category: Optional[str] = None
    attribute: Optional[str] = None
    status: Optional[str] = None


@dataclass
class ClaimContext:
    loss_dates: List[str] = field(default_factory=list)
    loss_status: str = "missing"                 # known | ambiguous | conflict | missing
    loss_ids: List[str] = field(default_factory=list)
    perils: List[str] = field(default_factory=list)
    peril_state: str = "unknown"                 # single | several | conflict | unknown
    peril_raw: List[str] = field(default_factory=list)
    peril_ids: List[str] = field(default_factory=list)
    direct: Set[str] = field(default_factory=set)
    possible: Set[str] = field(default_factory=set)
    stage: Optional[str] = None
    stage_state: str = "unknown"                 # known | conflict | unknown
    stage_ids: List[str] = field(default_factory=list)
    in_conveyance: str = "unknown"               # true | false | boundary | unknown
    position: Optional[str] = None               # an independent placing fact (e.g. 'installed' at site), A25
    position_stages: Set[str] = field(default_factory=set)
    position_ids: List[str] = field(default_factory=list)
    modes: Set[str] = field(default_factory=set)
    modes_state: str = "none"                    # stated | stage | none
    subjects: List[Subject] = field(default_factory=list)
    occurred: Dict[str, str] = field(default_factory=dict)
    claimed: Dict[str, str] = field(default_factory=dict)
    interest_ids: Dict[str, List[str]] = field(default_factory=dict)
    expenses: Dict[str, M.ExpenseHead] = field(default_factory=dict)
    texts: List[ClaimText] = field(default_factory=list)
    reported_cause: str = ""
    conflict_codes: Set[str] = field(default_factory=set)
    value_ids: List[str] = field(default_factory=list)


def claim_context(claim: M.ClaimModel) -> ClaimContext:
    """The claim facts P6 reasons from — the brief where it settled one answer, the
    normalised facts otherwise. Nothing here is inferred from a policy."""
    x = ClaimContext()
    x.conflict_codes = {c.reason_code for c in claim.conflicts}
    neutral = set(_tx("neutral_stages"))

    # loss date
    if claim.loss_date and re.match(r"^\d{4}-\d{2}-\d{2}$", claim.loss_date):
        x.loss_dates, x.loss_status = [claim.loss_date], "known"
        x.loss_ids = [d.date_id for d in claim.dates if d.role == "occurrence"] or ["brief:loss_date"]
    else:
        occ = [d for d in claim.dates if d.role == "occurrence"]
        readings: Set[str] = set()
        for d in occ:
            if d.normalized and len(d.normalized) == 10:
                readings.add(d.normalized)
            readings |= {c for c in d.candidates if len(c) == 10}
        x.loss_ids = [d.date_id for d in occ] or (["brief:loss_date"] if claim.loss_date else [])
        if readings:
            x.loss_dates = sorted(readings)
            x.loss_status = "conflict" if "DATE_CONFLICT" in x.conflict_codes else "ambiguous"
        elif claim.loss_date:
            x.loss_status = "ambiguous"                 # a month / year reading only

    # perils: the brief when it settled one; otherwise every candidate, never a winner
    np_ = claim.normalized_peril
    if _s(np_):
        x.perils, x.peril_state = [np_], "single"
        x.peril_ids = [c.cause_id for c in claim.causes if any(p.peril == np_ for p in c.peril_candidates)] \
            or ["brief:normalized_peril"]
    else:
        for c in claim.causes:
            for pc in c.peril_candidates:
                if _s(pc.peril):
                    x.perils = _uniq(x.perils + [pc.peril])
                else:
                    x.peril_raw.append(getattr(pc.peril, "value", str(pc.peril)))
                x.peril_ids = _uniq(x.peril_ids + [c.cause_id])
        for ev in claim.events:
            for p in ev.peril_candidates:
                if _s(p):
                    x.perils = _uniq(x.perils + [p])
        if not isinstance(np_, str):
            x.peril_raw.append(np_.value)
            x.peril_ids = _uniq(x.peril_ids + ["brief:normalized_peril"])
        x.peril_state = "unknown" if not x.perils else "conflict" if "CAUSE_CONFLICT" in x.conflict_codes else "several"
    groups = _entries("peril_groups")
    for p in x.perils:
        x.direct |= set(groups.get(p, {}).get("direct", []))
        x.possible |= set(groups.get(p, {}).get("possible", []))
    x.possible -= x.direct

    # stage
    rs = claim.risk_stage
    if _s(rs) and rs not in neutral:
        x.stage, x.stage_state = rs, "known"
        x.stage_ids = [p.fact_id or ev.event_id for ev in claim.events for p in ev.phases if p.phase == rs] \
            or ["brief:risk_stage"]
    else:
        phases = {p.phase for ev in claim.events for p in ev.phases if _s(p.phase) and p.phase not in neutral}
        x.stage_ids = _uniq(p.fact_id or ev.event_id for ev in claim.events for p in ev.phases)
        if "PHASE_CONFLICT" in x.conflict_codes or len(phases) > 1:
            x.stage_state = "conflict"
        elif len(phases) == 1:
            x.stage, x.stage_state = next(iter(phases)), "known"

    # in a conveyance?
    if x.stage:
        x.in_conveyance = "true" if x.stage in _tx("conveyance_stages") else \
            "boundary" if x.stage in _tx("boundary_stages") else "false"
    elif set(x.perils) & set(_tx("transit_perils")) or any(l.role == "transit_position" for l in claim.locations):
        x.in_conveyance = "true"

    # texts (with ids) for phrase evidence
    if claim.reported_cause:
        x.reported_cause = claim.reported_cause
        if not claim.causes:
            x.texts.append(ClaimText("brief:reported_cause", claim.reported_cause, "cause", "reported_cause"))
    for c in claim.causes:
        x.texts.append(ClaimText(c.cause_id, c.text, "cause", c.level, c.status == "confirmed",
                                 c.sources[0].category if c.sources else None, status=c.status))
        if not x.reported_cause and c.level == "reported_cause":
            x.reported_cause = c.text
    for ev in claim.events:
        if ev.description:
            x.texts.append(ClaimText(ev.event_id, ev.description, "event",
                                     category=ev.sources[0].category if ev.sources else None, status=ev.status))
    for p in claim.photos:
        if p.observation:
            x.texts.append(ClaimText(p.photo_id, p.observation, "photo", category="photograph", status="observed"))
    for a in claim.attributes:
        x.texts.append(ClaimText(a.attribute_id, a.raw, "attribute", attribute=a.kind,
                                 category=a.sources[0].category if a.sources else None, status=a.status))
    for l in claim.locations:
        if l.raw:
            x.texts.append(ClaimText(l.location_id, l.raw, "location",
                                     category=l.sources[0].category if l.sources else None, status=None))

    # conveyance modes (read only in a transit context)
    if x.in_conveyance in ("true", "boundary"):
        modes = _entries("conveyance_modes")
        for tt in x.texts:
            for m, words in modes.items():
                if has(tt.text, words):
                    x.modes.add(m)
        if any(a.kind == "vehicle_number" for a in claim.attributes):
            x.modes.add("road")
        if x.modes:
            x.modes_state = "stated"
        elif x.stage in _entries("stage_modes") and _entries("stage_modes")[x.stage]:
            x.modes, x.modes_state = set(_entries("stage_modes")[x.stage]), "stage"

    # subjects
    cats = _entries("property_category_signals")
    s_int = _entries("subject_interest")
    if claim.subjects:
        for s in claim.subjects:
            sub = Subject(s.subject_id, s.description, [f for f in s.family_candidates if _s(f)],
                          [c for c in s.category_candidates if _s(c)], [(i.raw, i.partial) for i in s.identifiers],
                          settled=False)
            x.subjects.append(sub)
            x.texts.append(ClaimText(s.subject_id, " ".join([s.description] + ([s.specification] if s.specification else [])),
                                     "subject", category=s.sources[0].category if s.sources else None))
    else:
        for i, a in enumerate(claim.affected):
            fam = [a.subject_matter] if _s(a.subject_matter) else []
            cat = [a.property_category] if _s(a.property_category) else []
            ids = [(a.identifier, False)] if a.identifier else []
            x.subjects.append(Subject("brief:affected[%d]" % i, a.item, fam, cat, ids))
            x.texts.append(ClaimText("brief:affected[%d]" % i, a.item, "subject"))
    for sub in x.subjects:
        if not sub.categories:
            sub.categories = [c for c, words in cats.items() if has(sub.description, words, negation=False)]
        ints = _uniq(s_int.get(f, "material_damage") for f in sub.families)
        sub.interest = ints[0] if len(ints) == 1 else (None if not ints else "material_damage")

    # position (A25): INDEPENDENT grounded facts placing the damaged property — an item described
    # as installed / erected is at the site; works not yet taken over are before handover. Several
    # placing facts NARROW each other: their stage sets intersect (in any order); an empty
    # intersection is conflicting placing evidence and decides nothing. A guarded phrase ('to be
    # installed', 'awaiting installation') or a negated one proves nothing.
    guards = [tuple(_norm(g).split()) for g in _tx("position_guards")]
    placed: Dict[str, List[str]] = {}
    for kind, spec in _entries("position_signals").items():
        for tt in x.texts:
            for _p, i, words in find(tt.text, spec["phrases"]):
                if any(tuple(words[max(0, i - len(g)):i]) == g for g in guards):
                    continue
                placed[kind] = _uniq(placed.get(kind, []) + [tt.fid])
    if placed:
        spec = _entries("position_signals")
        kinds = [k for k in spec if k in placed]                 # taxonomy order: deterministic
        stages = set.intersection(*[set(spec[k]["stages"]) for k in kinds])
        x.position_ids = _uniq(i for k in kinds for i in placed[k])
        if stages:                               # (an empty intersection: contradictory placing facts decide nothing)
            x.position, x.position_stages = ", ".join(k.replace("_", " ") for k in kinds), stages
    if x.position and not x.stage:
        if x.position_stages & set(_tx("conveyance_stages")):
            pass                                 # the placing facts allow carriage: they never place it out of one
        elif x.in_conveyance == "true":          # conflicting placing evidence: neither decides
            x.position, x.position_stages, x.in_conveyance = None, set(), "unknown"
        else:                                    # placed out of any conveyance (at the site)
            x.in_conveyance = "false"

    # interests: occurred vs claimed, never merged
    for it in claim.interests:
        x.occurred[it.interest], x.claimed[it.interest] = it.occurred, it.claimed
        x.interest_ids[it.interest] = [it.interest_id or "interest:" + it.interest]
    for sub in x.subjects:
        if sub.interest and x.occurred.get(sub.interest, "unknown") == "unknown":
            x.occurred[sub.interest] = "true"
            x.interest_ids.setdefault(sub.interest, []).append(sub.ref)
    for key, brief in (("liability", claim.third_party_damage), ("business_interruption", claim.bi_loss)):
        if brief in ("true", "false") and x.occurred.get(key, "unknown") == "unknown":
            x.occurred[key] = brief
            x.interest_ids.setdefault(key, []).append("brief:" + ("third_party_damage" if key == "liability" else "bi_loss"))

    for e in claim.expense_heads:
        if _s(e.head):
            x.expenses[e.head] = e
    x.value_ids = [v.value_id or "brief:values[%d]" % i for i, v in enumerate(claim.values)]
    return x


# ═════════════════════════════════════════════════════════════════════════════
# The engine
# ═════════════════════════════════════════════════════════════════════════════
def _tr(method: str, policy_ids=(), claim_ids=(), relation_ids=(), reasons=(), status=None, confidence=None,
        missing=(), notes=()) -> M.DerivationInfo:
    """A conclusion's trail. `missing` = genuinely missing dependencies only (each one also a
    declared MissingInfo fact, model-enforced); evidence / explanation goes to `notes` (A28)."""
    pol, cl, rel = _uniq(policy_ids), _uniq(claim_ids), _uniq(relation_ids)
    if status == "resolved" and confidence in ("low", "unknown"):
        status = "requires_confirmation"
    return M.DerivationInfo(method=method, inputs=_uniq(pol + cl + rel), confidence=confidence, status=status,
                            policy_ids=pol, claim_ids=cl, relation_ids=rel, reason_codes=_uniq(reasons),
                            missing=_uniq(missing), notes=_uniq(notes))


@dataclass
class _Sec:
    sid: str
    engaged: str = "false"
    reason: str = "DIFFERENT_INTEREST"
    why: str = ""
    coverage: Optional[str] = None
    role: str = "primary"
    conf: str = "high"
    pol: List[str] = field(default_factory=list)
    cl: List[str] = field(default_factory=list)
    responds: bool = False                         # physical cover would respond (whether or not claimed)
    condition: Optional[dict] = None
    open_q: Optional[Tuple[str, str, str]] = None  # an OPEN section: (the fact that decides it, what resolves it, kind)
    probe: Optional[Tuple[str, Optional[str]]] = None  # physical cover WHETHER OR NOT claimed: (engaged, coverage)
    stage_q: Optional[Tuple[str, str]] = None      # routed with the loss stage NOT established: (the question, resolves)
    mids: List[str] = field(default_factory=list)  # P9: the mapping records this section decision read
    mcodes: List[str] = field(default_factory=list)


@dataclass
class _Map:
    subject: Subject
    status: str
    vids: List[str] = field(default_factory=list)
    sids: List[str] = field(default_factory=list)
    reason: Optional[str] = None
    why: str = ""
    conf: str = "high"
    rel: List[str] = field(default_factory=list)
    missing: Optional[str] = None
    parents: List[str] = field(default_factory=list)
    interest: Optional[str] = None
    via_open: bool = False                         # carried only by OPEN sections (A34: an open part of the claim)


class _Engine:
    def __init__(self, policy: M.PolicyModel, claim: M.ClaimModel, upstream: Optional[dict] = None,
                 mapping: Optional[Dict[str, M.MappingRecord]] = None):
        self.p, self.c = policy, claim
        self.x = claim_context(claim)
        self.upstream = upstream                  # A27: facts crossing an EXPLICIT claim-event relation
        # P9: THIS event's validated mapping records by policy id (None = no mapping stage: the P6 rules alone)
        self.mp = mapping
        self.mp_open: List[str] = []              # mapping-dependent conclusions held back (incomplete / open mapping)
        self.vals = {v.vid: v for v in policy.values}
        self.secs = {s.sid: s for s in policy.sections}
        self.rels = [(r.rid or "R%d" % (i + 1), r) for i, r in enumerate(policy.relations)]
        self.effect_state = {e.relation_id: e for e in ((policy.state.effects if policy.state else []) or [])}
        self.missing: List[M.MissingInfo] = []
        self.findings: List[M.Finding] = []
        self.sec: Dict[str, _Sec] = {}
        self.maps: List[_Map] = []
        self.lost: Dict[str, Tuple[str, str, List[str]]] = {}     # vid -> (reason, why, relation ids)
        self.candidates: Dict[str, str] = {}                     # vid -> reason (operative_primary_candidate)
        self.parents: Dict[str, List[str]] = {}
        self.parent_ev: Dict[str, Tuple[str, List[str]]] = {}      # parent vid -> (confidence, relation ids)
        k = _tx("interest_kinds")
        self.kind_of = {i: kind for kind, ints in k.items() if kind != "_doc" for i in ints}

    # ── helpers ─────────────────────────────────────────────────────────────
    def miss(self, fact: str, resolves: str = "", reason: Optional[str] = None, ids=()) -> None:
        if all(m.fact != fact for m in self.missing):
            self.missing.append(M.MissingInfo(fact=fact, resolves=resolves, reason_code=reason, ids=_uniq(ids)))

    def note(self, code: str, ids, why: str) -> None:
        if all(not (f.reason_code == code and f.ids == _uniq(ids)) for f in self.findings):
            self.findings.append(M.Finding(reason_code=code, ids=_uniq(ids), why=why))

    def family(self, sec: M.Section) -> Optional[str]:
        return _s(sec.family)

    def established(self, interest: str) -> bool:
        """An interest is a PART of the claim when the evidence states it occurred or is claimed,
        and does not state it unclaimed (A34)."""
        x = self.x
        keys = [interest] + (["business_interruption"] if self.kind_of.get(interest) == "consequential" else [])
        return any(x.claimed.get(k) != "false" and "true" in (x.occurred.get(k), x.claimed.get(k)) for k in keys)

    def carries(self, sec_interest: str, interest: str) -> bool:
        """Whether a section of `sec_interest` carries a claimed `interest` (money only by money)."""
        if sec_interest == interest:
            return True
        k1, k2 = self.kind_of.get(sec_interest), self.kind_of.get(interest)
        return k1 == k2 and k1 in ("physical", "consequential") and "money" not in (sec_interest, interest)

    def open_parts(self) -> List[Tuple[str, Optional[Tuple[str, str, str]]]]:
        """(A34) Established parts of the claim that no LIVE section carries and an OPEN one may:
        a damaged subject mapped only through open sections, or an established consequential /
        liability interest whose carriers are all open. -> [(open sid, its deciding question)]."""
        out: List[Tuple[str, Optional[Tuple[str, str, str]]]] = []
        for m in self.maps:
            if m.via_open and m.status != "not_insured":
                out += [(s, None if m.missing else self.sec[s].open_q) for s in m.sids if self.sec[s].engaged == "unknown"]
        for role in ("consequential", "liability"):
            carriers = [(sid, d) for sid, d in self.sec.items() if d.role == role]
            if carriers and not any(d.engaged == "true" for _, d in carriers) \
                    and any(self.established(self.secs[sid].interest) for sid, _ in carriers):
                out += [(sid, d.open_q) for sid, d in carriers if d.engaged == "unknown"]
        return out

    def outside_parts(self) -> List[Tuple[str, List[str]]]:
        """(C10) Established parts of the claim that NO section responds to although the model holds sections
        carrying their interest: every carrier is DEFINITIVELY not engaged (not insured, outside a stated
        scope, trigger not met ...) -> [(interest, carrier sids)] — a known 'not granted' part. A part whose
        carriers are open is an OPEN part (open_parts); an interest no section of the model carries is not
        decided here (A33: a missing section is never 'not granted')."""
        live = [sid for sid, d in self.sec.items() if d.engaged == "true" and d.role != "extension"]
        out: List[Tuple[str, List[str]]] = []
        for k in _uniq(list(self.x.occurred) + list(self.x.claimed)):
            if not self.established(k) or any(self.carries(self.secs[sid].interest, k) for sid in live):
                continue
            carriers = [sid for sid, d in self.sec.items() if d.role != "extension" and self.carries(self.secs[sid].interest, k)]
            if carriers and all(self.sec[sid].engaged == "false" for sid in carriers):
                out.append((k, carriers))
        return out

    def md_in_model(self) -> bool:
        """Whether the policy model holds a primary (material-damage) section at all (A33). With
        none, what an extension extends — or a proviso requires — lies outside the model."""
        return any(d.role == "primary" for d in self.sec.values())

    def sec_info(self, sec: M.Section) -> dict:
        fam = self.family(sec)
        info = dict(_entries("section_families").get(fam, {})) if fam else {}
        arp = taxonomy()["all_risks_programs"]
        if fam in arp["section_families"] and _s(self.p.program_family) in arp["values"]:
            info["response"] = "all_risks"
        return info

    def indicators(self) -> List[Tuple[M.Value, List[str], str]]:
        st = _entries("indicator_states")
        out = []
        for v in self.p.values:
            if v.value_concept != "cover_indicator":
                continue
            groups: List[str] = []
            for ent in _tx("cover_indicator_signals"):
                if has(v.label, ent["signals"], negation=False):
                    groups += ent["groups"]
            state = "grants" if v.value_state in st["grants"] else "denies" if v.value_state in st["denies"] else "neutral"
            out.append((v, _uniq(groups), state))
        return out

    def grounded(self, v: M.Value) -> bool:
        return not (v.origin and v.origin.grounding == "ungrounded")

    def subj_of_value(self, v: M.Value) -> Tuple[List[str], List[str], Optional[str]]:
        """(families, identifiers, category) a policy value is declared for (policy-stated only)."""
        fams = [v.subject_matter] if _s(v.subject_matter) else []
        ids = [v.item_id] if v.item_id else []
        cat = _s(v.property_category)
        for it in self.p.subjects:
            if it.value_vid == v.vid:
                if _s(it.subject_matter) and it.subject_matter not in fams:
                    fams.append(it.subject_matter)
                cat = cat or _s(it.property_category)
                if it.identifiers:
                    idf = it.identifiers
                    ids += [i for i in (idf.serial_number, idf.asset_id, idf.wtg_id, idf.machine_no, idf.schedule_item_no) if i]
                    ids += list(idf.aliases)
        if not cat:
            cats = [c for c, w in _entries("property_category_signals").items() if has(v.label, w, negation=False)]
            cat = cats[0] if len(cats) == 1 else None
        return fams, _uniq(ids), cat

    def compat(self, sub: Subject, fams: List[str]) -> str:
        """exact | parent (the value's subject contains the damaged one) | child | none | unknown."""
        if not fams:
            return "unknown"
        if not sub.families:
            return "unknown"
        par = _entries("subject_parents")
        if set(fams) & set(sub.families):
            return "exact"
        if any(f in par.get(s, []) for s in sub.families for f in fams):
            return "parent"
        if any(s in par.get(f, []) for s in sub.families for f in fams):
            return "child"
        return "none"

    def total_like(self, v: M.Value) -> bool:
        return v.total_scope in ("section", "policy") or has(v.label, _tx("total_labels"), negation=False)

    def relations(self, types, source=None, target=None) -> List[Tuple[str, M.Relation]]:
        return [(rid, r) for rid, r in self.rels if r.type in types and (source is None or r.source == source)
                and (target is None or r.target == target)]

    # ── stage from the claim facts only (A25: unknown is never 'outside') ────
    def stage_fit(self, stages: Set[str]) -> str:
        """yes | no | unknown — does the loss stage fall within `stages`? From a KNOWN stage,
        else an independent placing fact (in a conveyance / installed at site); otherwise unknown."""
        x = self.x
        if not stages:
            return "yes"
        if x.stage:
            return "yes" if x.stage in stages else "no"
        if x.in_conveyance == "true":
            conv = set(_tx("conveyance_stages"))
            return "yes" if conv <= stages else "no" if not conv & stages else "unknown"
        if x.position_stages:
            ps = x.position_stages
            return "yes" if ps <= stages else "no" if not ps & stages else "unknown"
        return "unknown"

    def stage_dim(self, literal: Set[str], boundary: Set[str]) -> str:
        """A scope that literally names `literal` and leaves `boundary` to its wording (A23):
        yes only inside the literal scope; a boundary stage (or an unknown stage) is maybe."""
        f = self.stage_fit(literal)
        if f == "yes":
            return "yes"
        if f == "no":
            return "maybe" if boundary and self.stage_fit(literal | boundary) in ("yes", "unknown") else "no"
        return "maybe"

    # ── policy evidence (A26: a definite conclusion reads the POLICY, never the catalogue) ─
    def _read_grants(self, text: Any) -> Tuple[Set[str], bool]:
        """(peril groups the wording NAMES, all-risks basis) — read literally; a clause is read only
        up to its first exclusion marker ('fire and lightning but excluding explosion')."""
        groups: Set[str] = set()
        all_risks = False
        marks = [tuple(_norm(m).split()) for m in _tx("wording_exclusion_markers")]
        for clause in re.split(r"[.;:\n\r]+", str(text or "")):
            words = _norm(clause).split()
            cut = len(words)
            for i in range(len(words)):
                if any(tuple(words[i:i + len(mk)]) == mk or (len(mk) == 1 and words[i].startswith(mk[0])) for mk in marks):
                    cut = i
                    break
            head = " ".join(words[:cut])
            for ent in _tx("stated_peril_signals"):
                if has(head, ent["signals"], negation=False):
                    groups |= set(ent["groups"])
            all_risks = all_risks or has(head, _tx("all_risks_signals"), negation=False)
        return groups, all_risks

    def peril_fit(self, stated: Iterable[Any], p: str) -> str:
        """yes | maybe | no — does the loss peril `p` fall within a STATED peril scope (claim-peril terms)?
        Inside when p belongs to every group a stated peril belongs to (p IS a kind of it); maybe when p's
        POSSIBLE groups could complete that (the wording decides); otherwise outside. A shared umbrella
        (acts of god, STFI, accidental damage) never makes a narrower stated peril reach its siblings (A39)."""
        pg = _entries("peril_groups")
        own = set(pg.get(p, {}).get("direct", []))
        poss = set(pg.get(p, {}).get("possible", []))
        fit = "no"
        for s in stated:
            if not _s(s):
                continue
            sg = set(pg.get(s, {}).get("direct", []))
            if s == p or (sg and sg <= own):
                return "yes"
            if sg and sg <= own | poss:
                fit = "maybe"
        return fit

    def _granted(self, v: M.Value) -> str:
        """true | false | unknown — whether a printed limit / indicator grants its cover."""
        if v.value_state in _FIGURE and (v.amount is None or v.amount > 0) or v.value_state in _entries("indicator_states")["grants"]:
            return "true"
        if v.value_state in _NOT_INSURED:
            return "false"
        return "unknown"

    def evidence(self, sec: M.Section) -> dict:
        """What the POLICY itself says a section grants: cover indicators, grounded peril scopes
        (a stated scope is exhaustive, read by peril kind — `peril_fit`), present insuring wording and
        granted peril extensions. `grants` / `denies` are the peril GROUPS the policy names; `scope`
        is the set of perils a stated scope names (never expanded into their umbrella groups)."""
        grants: Set[str] = set()
        denies: Set[str] = set()
        ids: List[str] = []
        all_risks, liability = False, False
        scope: Optional[Set[str]] = None

        def scoped(sc) -> Optional[Set[str]]:
            ps = {p for p in (sc.peril_scope if sc else []) if _s(p)}
            return ps or None

        for v, g, state in self.indicators():
            if v.sid in (None, sec.sid) and state != "neutral":
                (grants if state == "grants" else denies).update(g)
                ids.append(v.vid)
        if scoped(sec.scopes) is not None:
            scope = scoped(sec.scopes)
            ids.append(sec.sid)
        for pr in self.p.provisions:
            if pr.sid not in (None, sec.sid) or pr.wording_status != "present":
                continue
            if pr.provision_type in _tx("insuring_provision_types"):
                g = scoped(pr.scopes)
                if g is not None:
                    scope = (scope or set()) | g
                    ids.append(pr.pid)
                gg, ar = self._read_grants(pr.wording)
                lia = has(pr.wording, _tx("liability_signals"), negation=False)
                if gg or ar or lia:
                    ids.append(pr.pid)
                grants, all_risks, liability = grants | gg, all_risks or ar, liability or lia
            elif pr.provision_type in _tx("peril_extension_provision_types"):
                gg, _ar = self._read_grants("%s. %s" % (pr.title, pr.wording or ""))
                if gg:
                    grants |= gg
                    ids.append(pr.pid)
        for v in self.p.values:
            if v.value_concept == "addon_limit" and v.sid in (None, sec.sid) and self._granted(v) == "true":
                gg, _ar = self._read_grants(v.label)
                if gg:
                    grants |= gg
                    ids.append(v.vid)
        return dict(grants=grants, denies=denies, all_risks=all_risks, liability=liability, scope=scope, ids=_uniq(ids))

    def _scope_extensions(self, sec: M.Section) -> Tuple[Set[str], List[str]]:
        """Stages a GRANTED extension of the section literally adds to its scope (policy evidence)."""
        stages: Set[str] = set()
        ids: List[str] = []
        exts = [a for a in _tx("addons") if a.get("extends_scope")]
        for v in self.p.values:
            if v.value_concept == "addon_limit" and v.sid in (None, sec.sid) and self._granted(v) == "true":
                for a in exts:
                    if has(v.label, a["signals"], negation=False):
                        stages |= set(a.get("stages", []))
                        ids.append(v.vid)
        for pr in self.p.provisions:
            if pr.provision_type in _tx("peril_extension_provision_types") and pr.sid in (None, sec.sid):
                for a in exts:
                    if has("%s %s" % (pr.title, pr.wording or ""), a["signals"], negation=False):
                        stages |= set(a.get("stages", []))
                        ids.append(pr.pid)
        return stages, _uniq(ids)

    # ── S6 validity at the loss date ────────────────────────────────────────
    def validity(self) -> Tuple[str, Optional[str], str]:
        st, x = self.p.state, self.x
        if st is None:
            return "not_supplied", None, "no policy state (S6) was supplied with the policy model"
        stated = st.status_at_loss
        if len(st.period) == 2 and x.loss_dates:
            pos = set()
            for ld in x.loss_dates:
                a, b = st.period[0][:10], st.period[1][:10]
                if any(len(bp) == 2 and bp[0][:10] <= ld <= bp[1][:10] for bp in st.break_periods):
                    pos.add("in_break")
                elif ld < a:
                    pos.add("before_inception")
                elif ld > b:
                    pos.add("after_expiry")
                else:
                    pos.add("in_period")
            computed = pos.pop() if len(pos) == 1 else None
            if computed is None:
                return "unresolved", "DATE_PARSE_AMBIGUOUS", "the loss-date readings fall on different sides of the policy period"
            if stated == "in_extension" and computed in ("after_expiry", "in_period"):
                return "in_extension", None, "the policy state places the loss in the extension window"
            if stated and stated not in ("unresolved", computed):
                self.note("FACT_CONFLICT", ["state"], "policy state says %s, the loss date %s gives %s" % (stated, _dmy(x.loss_dates[0]), computed))
                return "unresolved", "FACT_CONFLICT", "stated and computed policy position disagree"
            return computed, None, "loss date %s against the printed period %s .. %s" % (_dmy(x.loss_dates[0]), _dmy(st.period[0]), _dmy(st.period[1]))
        if not x.loss_dates:
            return "unresolved", "LOSS_DATE_MISSING", "the loss date is not established"
        if stated and stated != "unresolved" and (not st.loss_date or st.loss_date[:10] in x.loss_dates):
            return stated, None, "policy state at the loss date: %s" % stated
        return "unresolved", "FACT_MISSING", "the policy period is not stated"

    # ── sections ────────────────────────────────────────────────────────────
    def subjects_for(self, sec: M.Section) -> List[Subject]:
        key = "money" if sec.interest == "money" else "material_damage"
        sm = {f for f in sec.subject_matters if _s(f)}
        return [s for s in self.x.subjects if s.interest == key or (sm and set(s.families) & sm)
                or (s.interest is None and key == "material_damage")]

    def eval_physical(self, sec: M.Section, info: dict, d: _Sec, check_claimed: bool = True) -> None:
        x = self.x
        key = "money" if sec.interest == "money" else "material_damage"
        subs = self.subjects_for(sec)
        occ, clm = x.occurred.get(key, "unknown"), x.claimed.get(key, "unknown")
        d.cl += [s.ref for s in subs] + x.interest_ids.get(key, [])
        kw = key.replace("_", " ")
        if occ == "false":
            d.engaged, d.reason, d.why = "false", "DIFFERENT_INTEREST", "the claim evidence states no %s loss" % kw
            return
        if not subs and occ != "true":
            if not x.subjects and not any(v == "true" for v in x.occurred.values()):
                # nothing says what was damaged: missing input, never a "different interest"
                d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "low"
                d.why = "the claim evidence does not state what was damaged"
                self.miss("the damaged property / interest", "claim form / survey report", "FACT_MISSING", ["claim"])
                return
            # A25: other subjects are stated, but nothing says whether a loss of THIS interest occurred
            d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
            d.why = "the claim evidence does not state whether a %s loss occurred" % kw
            d.open_q = ("whether a %s loss occurred (%s)" % (kw, sec.title), "claim form / survey report", "interest")
            return
        if check_claimed and clm == "false":
            d.engaged, d.reason = "false", "NOT_CLAIMED"
            d.why = "physical %s loss occurred, but the insured does not claim it" % kw
            return
        sm = [f for f in sec.subject_matters if _s(f)]
        if sm and subs:
            transit_any = info.get("regime") in _tx("conveyance_regimes") and set(sm) <= set(_tx("transit_subject_matters"))
            verdicts = ["exact" if transit_any else self.compat(s, sm) for s in subs]
            if all(v == "none" for v in verdicts):
                fams = ", ".join(_uniq(f for s in subs for f in s.families))
                if all(s.settled for s in subs):
                    d.engaged, d.reason = "false", "NOT_INSURED_SUBJECT"
                    d.why = "the section insures %s; the damaged subject is %s" % (", ".join(sm), fams)
                    return
                # A26: a P5 subject family is a CANDIDATE classification — it never settles 'not insured'
                d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
                d.why = "the damaged subject is classified %s (a candidate); the section insures %s" % (fams, ", ".join(sm))
                d.open_q = ("whether the damaged %s falls within the insured %s of %s" % (
                    ", ".join(s.description for s in subs), ", ".join(sm), sec.title), "schedule / insurer confirmation", "subject")
                return
            if any(v in ("unknown", "child") for v in verdicts) and not any(v in ("exact", "parent") for v in verdicts):
                d.conf = _worst(d.conf, "medium")
        if not self._regime(sec, info, d):
            return
        self._peril(sec, info, d)
        if d.engaged == "true" and d.stage_q:
            self.miss(d.stage_q[0], d.stage_q[1], "FACT_MISSING", [sec.sid] + x.stage_ids + x.position_ids)
            if d.coverage == "covered":
                d.coverage, d.reason, d.conf = "requires_confirmation", "FACT_MISSING", _worst(d.conf, "medium")
                d.why += "; whether the loss falls within its stage scope is not established"
        d.responds = d.coverage == "covered"
        if d.engaged == "true":
            self._condition(sec, d)

    def _regime(self, sec: M.Section, info: dict, d: _Sec) -> bool:
        """Stage / position against the section's stage scope (A25 + A26). A POLICY-stated scope
        decides; a family regime is a CANDIDATE — a loss outside it leaves the section OPEN. A
        conveyance regime responds only on evidence of carriage (unknown -> open, never 'not
        triggered'); a site regime is left only on evidence the loss was in a conveyance.
        Returns False when the section is decided here (not engaged, or open)."""
        x = self.x
        stated = {s for s in (sec.scopes.stage_scope if sec.scopes else []) if _s(s)}
        bnd = {s for s in sec.scopes.stage_boundary if _s(s)} if stated else set()
        regime = info.get("regime")
        scope = stated or (set(_entries("regimes").get(regime, [])) if regime else set())
        if not scope:
            return True
        ext, ext_ids = self._scope_extensions(sec)
        scope |= ext
        bnd -= scope
        basis = "stated" if stated else "candidate"
        carried = set().union(*[set(_entries("regimes").get(r, [])) for r in _tx("conveyance_regimes")])
        conveyance = (regime in _tx("conveyance_regimes")) if basis == "candidate" else scope <= carried
        label = "stated stage scope" if basis == "stated" else "typical %s regime (a candidate)" % regime
        fit = self.stage_fit(scope)
        if fit == "yes":
            d.cl += x.stage_ids + x.position_ids
            if x.stage and x.stage in ext and x.stage not in (scope - ext):
                d.pol += ext_ids
            if not x.stage:
                d.conf = _worst(d.conf, "medium")
            return True
        if x.stage or fit == "no":
            where = "loss stage %s" % x.stage if x.stage else \
                "the loss was %s" % ("in a conveyance" if x.in_conveyance == "true" else "not in a conveyance (%s)" % x.position)
            d.cl += x.stage_ids + x.position_ids
            if fit == "no" and basis == "stated" and bnd and self.stage_fit(scope | bnd) != "no":
                # A23 for a STATED scope: the loss stage lies at the boundary its wording leaves to itself
                d.engaged, d.reason, d.conf = "unknown", "WORDING_AMBIGUOUS", "medium"
                d.why = "%s: at the boundary of the section's stated stage scope (%s); its wording decides" % (
                    where, ", ".join(sorted(bnd)))
                d.open_q = ("whether the stated stage scope of %s extends to %s (its wording)" % (
                    sec.title, x.stage or "the stated position of the property"), "the policy wording / insurer confirmation",
                    "regime")
                return False
            if fit == "no" and basis == "stated":
                d.engaged, d.reason = "false", "STAGE_NOT_TRIGGERED"
                d.why = "%s: outside the section's %s" % (where, label)
                return False
            if fit == "no":
                d.engaged, d.reason, d.conf = "unknown", "WORDING_NOT_CHARACTERISED", "medium"
                d.why = "%s: outside the section's %s; its wording decides" % (where, label)
                d.open_q = ("the stage scope of %s (whether it responds to a loss %s)" % (
                    sec.title, "at stage %s" % x.stage if x.stage else "in the stated position"), "the policy wording", "candidate")
                return False
        # the stage is not established (A25): never 'not triggered'
        if conveyance:
            d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
            d.why = "whether the loss occurred in a conveyance is not established (the section's %s)" % label
            d.open_q = ("whether the loss occurred in transit (in a conveyance)", "carrier documents / survey report", "regime")
            return False
        if x.in_conveyance == "true":            # carried: outside a site regime — a candidate only
            d.engaged, d.reason, d.conf = "unknown", "WORDING_NOT_CHARACTERISED", "medium"
            d.why = "the loss occurred in a conveyance: outside the section's %s; its wording decides" % label
            d.open_q = ("the stage scope of %s (whether it responds to a loss in transit)" % sec.title, "the policy wording",
                        "candidate")
            return False
        # site regime, stage not established: ROUTED (the section is the loss's candidate carrier), but
        # whether the loss falls within its stage scope stays the open question (A35) — never answered
        d.conf = _worst(d.conf, "medium")
        d.stage_q = ("the risk stage on the loss date (whether the loss falls within the %s of %s)" % (label, sec.title),
                     "project records / survey report")
        return True

    def _peril(self, sec: M.Section, info: dict, d: _Sec) -> None:
        """Peril response. Only POLICY evidence (indicator, grounded scope, insuring wording,
        granted peril extension) makes a definite result; the family response is a candidate."""
        x = self.x
        ev = self.evidence(sec)
        d.cl += x.peril_ids
        d.pol += ev["ids"]
        grants, denies = ev["grants"], ev["denies"]
        resp = info.get("response")
        groups = set(info.get("groups", []))
        pg = {p: set(_entries("peril_groups").get(p, {}).get("direct", [])) for p in x.perils}
        fit = {p: self.peril_fit(ev["scope"], p) for p in x.perils} if ev["scope"] is not None else {}
        if ev["scope"] is not None and x.perils and x.peril_state != "conflict" and all(f == "no" for f in fit.values()):
            d.engaged, d.reason = "false", "PERIL_NOT_TRIGGERED"
            d.why = "the section's stated peril scope (%s) does not include %s" % (", ".join(sorted(ev["scope"])),
                                                                                 ", ".join(x.perils))
            return

        def inside(p: str) -> bool:
            return bool(pg[p] & grants) or fit.get(p) == "yes"

        denied_p = [p for p, g in pg.items() if g & denies and not inside(p)]
        clash_p = [p for p, g in pg.items() if g & denies and inside(p)]
        if x.perils and len(denied_p) == len(x.perils):
            d.engaged, d.reason, d.coverage = "false", "NOT_GRANTED", "not_granted"
            d.why = "the policy states no cover for %s" % ", ".join(sorted(x.direct & denies))
            return
        d.engaged, d.reason = "true", "TRIGGER_MET"
        if denied_p or clash_p:
            d.coverage, d.reason, d.conf = "requires_confirmation", "PERIL_MAPPING_AMBIGUOUS", _worst(d.conf, "medium")
            d.why = ("the policy denies cover for %s; which peril governs the loss decides" % ", ".join(denied_p)) if denied_p \
                else "cover indicators both grant and deny %s — the wording decides" % ", ".join(clash_p)
            self.miss("which peril governs the loss (%s)" % ", ".join(x.perils), "survey findings / technical report",
                      "PERIL_MAPPING_AMBIGUOUS", x.peril_ids)
            return
        if x.peril_state == "unknown":
            d.coverage, d.conf = "requires_confirmation", _worst(d.conf, "medium")
            d.why = "the cause / peril of the loss is not established"
            self.miss("cause of loss (the peril is not established)", "survey findings / technical report", "FACT_MISSING",
                      x.peril_ids)
            if resp == "named" and not (grants & (x.direct | x.possible)) and not ev["all_risks"]:
                d.engaged, d.reason = "unknown", "FACT_MISSING"
            return
        granted = [p for p in x.perils if inside(p)]
        edge = [p for p in x.perils if not inside(p) and fit.get(p) == "maybe"]
        if ev["all_risks"] or (x.perils and len(granted) == len(x.perils)):
            d.coverage = "covered"
            named = sorted(x.direct & grants) + sorted(p for p in granted if fit.get(p) == "yes" and not pg[p] & grants)
            d.why = "the policy's insuring wording states an all-risks basis" if ev["all_risks"] and len(granted) < len(x.perils) \
                else "the policy grants cover for %s" % ", ".join(named)
        elif edge:
            # a peril only POSSIBLY within the stated scope: the wording decides (never 'in', never 'out')
            d.coverage, d.reason, d.conf = "requires_confirmation", "PERIL_MAPPING_AMBIGUOUS", _worst(d.conf, "medium")
            d.why = "whether %s falls within the section's stated peril scope (%s) is for its wording" % (
                ", ".join(edge), ", ".join(sorted(ev["scope"])))
            self.miss("whether the loss peril (%s) falls within the stated peril scope of %s (its wording)" % (
                ", ".join(edge), sec.title), "the policy wording / survey findings", "PERIL_MAPPING_AMBIGUOUS",
                [sec.sid] + x.peril_ids)
            return
        elif granted:
            d.coverage, d.reason, d.conf = "requires_confirmation", "PERIL_MAPPING_AMBIGUOUS", _worst(d.conf, "medium")
            d.why = "the policy grants %s, not %s; which peril governs the loss decides" % (
                ", ".join(granted), ", ".join(p for p in x.perils if p not in granted))
            self.miss("which peril governs the loss (%s)" % ", ".join(x.perils), "survey findings / technical report",
                      "PERIL_MAPPING_AMBIGUOUS", x.peril_ids)
            return
        else:
            # A26: only the catalogue speaks — a CANDIDATE, never a grant (and never a denial)
            fam = self.family(sec) or "the section"
            cover_q = ("the insuring wording of %s (whether it covers %s)" % (sec.title, ", ".join(x.perils)),
                       "the policy wording / schedule", "cover")
            if resp == "all_risks":
                d.coverage, d.reason, d.conf = "requires_confirmation", "WORDING_NOT_CHARACTERISED", _worst(d.conf, "medium")
                d.why = "%s is usually written on an all-risks basis (a candidate); its insuring wording is not in the model" % fam
                d.open_q = cover_q
            elif resp == "named":
                hit, maybe = x.direct & groups, x.possible & groups
                if hit or maybe:
                    d.coverage, d.conf = "requires_confirmation", _worst(d.conf, "medium")
                    d.reason = "WORDING_NOT_CHARACTERISED" if hit else "PERIL_MAPPING_AMBIGUOUS"
                    d.why = ("%s usually responds to %s (a candidate); its insuring wording is not in the model" % (
                        fam, ", ".join(sorted(hit)))) if hit else \
                        "the peril may fall under %s (a candidate) — the wording decides" % ", ".join(sorted(maybe))
                    d.open_q = cover_q
                else:
                    d.engaged, d.reason, d.coverage, d.conf = "unknown", "WORDING_NOT_CHARACTERISED", None, "medium"
                    d.why = "%s usually responds to %s, not %s (a candidate); its insuring wording decides" % (
                        fam, ", ".join(sorted(groups)) or "named perils", ", ".join(x.perils))
                    d.open_q = ("the insuring wording of %s (whether it responds to %s)" % (sec.title, ", ".join(x.perils)),
                                "the policy wording / schedule", "candidate")
                    return
            else:
                d.coverage, d.conf = "requires_confirmation", "low"
                d.why = "section family not characterised; its peril response is decided by its wording"
                d.reason = "WORDING_NOT_CHARACTERISED"
                d.open_q = cover_q
        if x.peril_state == "several":
            d.conf = _worst(d.conf, "medium")
        elif x.peril_state == "conflict":
            d.coverage, d.reason, d.conf = "requires_confirmation", "PERIL_MAPPING_AMBIGUOUS", "low"
            d.why = "claim statements name conflicting causes"

    def _condition(self, sec: M.Section, d: _Sec) -> None:
        """A trigger condition is imposed only when POLICY wording in the model states it (A26);
        the family's usual condition is a candidate — a surveyor note, never an input."""
        x = self.x
        specs = _entries("conditions")
        for name, spec in specs.items():
            pids = [pr.pid for pr in self.p.provisions
                    if pr.sid in (None, sec.sid) and pr.wording_status == "present"
                    and pr.provision_type in _tx("condition_provision_types")
                    and has("%s. %s" % (pr.title, pr.wording or ""), spec["policy_phrases"], negation=False)]
            if pids:
                ev = [tt.fid for tt in x.texts if has(tt.text, spec["evidence_phrases"])]
                d.condition = dict(name=name, met=bool(ev), ids=ev, pids=pids, phrase=spec["phrase"], resolves=spec["resolves"])
                d.pol += pids
                return
        cname = _entries("section_conditions").get(self.family(sec) or "")
        if cname:
            self.note("WORDING_NOT_CHARACTERISED", [sec.sid],
                      "%s: the %s family usually requires %s — a candidate only; the policy model states no such "
                      "condition, so none is imposed" % (sec.title, self.family(sec), specs[cname]["phrase"]))

    def _liability(self, sec: M.Section, d: _Sec) -> None:
        x = self.x
        occ = x.occurred.get("liability", "unknown")
        d.cl += x.interest_ids.get("liability", [])
        physical = any(x.occurred.get(i) == "true" for i in ("material_damage", "money"))
        if occ == "true" and x.claimed.get("liability") != "false":
            d.engaged, d.reason = "true", "TRIGGER_MET"
            ev = self.evidence(sec)
            d.pol += ev["ids"]
            pg = {p: set(_entries("peril_groups").get(p, {}).get("direct", [])) for p in x.perils}
            if ev["liability"] or ev["all_risks"] or (x.perils and all(
                    g & ev["grants"] or (ev["scope"] is not None and self.peril_fit(ev["scope"], p) == "yes")
                    for p, g in pg.items())):
                d.coverage, d.why = "covered", "third-party loss in the claim evidence; the policy's insuring wording grants it"
            else:
                d.coverage, d.reason, d.conf = "requires_confirmation", "WORDING_NOT_CHARACTERISED", "medium"
                d.why = "third-party loss in the claim evidence; whether the section's insuring wording covers the " \
                        "insured's liability for it is not in the model"
                d.open_q = ("the insuring wording of %s (whether it covers the insured's liability for this loss)" % sec.title,
                            "the policy wording / schedule", "cover")
        elif occ == "true":
            d.engaged, d.reason, d.why = "false", "NOT_CLAIMED", "third-party loss occurred but is not claimed"
        elif occ == "false":
            d.engaged, d.reason = "false", "LIABILITY_NOT_MD" if physical else "TRIGGER_NOT_MET"
            d.why = "the claim evidence states no third-party loss"
        else:                                                   # A25: not stated either way
            d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
            d.why = "the claim evidence does not state whether a third-party loss occurred"
            d.open_q = ("whether a third-party loss occurred (%s)" % sec.title, "claim form / survey report", "interest")

    def sections(self) -> None:
        x = self.x
        order = sorted(self.p.sections, key=lambda s: self.kind_of.get(s.interest) != "physical")
        for sec in order:
            info = self.sec_info(sec)
            d = _Sec(sec.sid, pol=[sec.sid])
            self.sec[sec.sid] = d
            kind = self.kind_of.get(sec.interest, "other")
            d.role = {"physical": "primary", "consequential": "consequential", "liability": "liability"}.get(kind, "primary")
            if info.get("response") == "extension":
                d.role = "extension"
            if sec.insuring_status != "granted":
                if sec.insuring_status == "unknown":
                    d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "low"
                    d.why = "insuring status not established — a printed heading is not cover"
                    d.open_q = ("whether %s is insured (its sum insured / selection)" % sec.title, "the schedule", "status")
                else:
                    d.engaged, d.reason, d.coverage = "false", "SECTION_NOT_INSURED", "not_granted"
                    d.why = ("heading printed, insuring status %s" if sec.heading_present else "insuring status %s") \
                        % sec.insuring_status.replace("_", " ")
                continue
            if d.role == "extension":
                continue
            if kind == "physical":
                probe = _Sec(sec.sid)
                self.eval_physical(sec, info, probe, check_claimed=False)
                self.eval_physical(sec, info, d)
                d.responds, d.probe = probe.responds, (probe.engaged, probe.coverage)
            elif kind == "consequential":
                self.eval_consequential(sec, d)
            elif kind == "liability":
                self._liability(sec, d)
            else:
                occ = x.occurred.get(sec.interest, "unknown")
                if occ == "true":
                    d.engaged, d.reason, d.coverage, d.conf = "true", "WORDING_NOT_CHARACTERISED", "requires_confirmation", "low"
                    d.why = "%s loss in the claim evidence; the section's response is decided by its wording" % sec.interest
                    d.open_q = ("the insuring wording of %s" % sec.title, "the policy wording / schedule", "cover")
                elif occ == "false":
                    d.engaged, d.reason, d.why = "false", "DIFFERENT_INTEREST", "the claim evidence states no %s loss" % sec.interest
                else:                                           # A25: not stated either way
                    d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
                    d.why = "the claim evidence does not state whether a %s loss occurred" % sec.interest.replace("_", " ")
                    d.open_q = ("whether a %s loss occurred (%s)" % (sec.interest.replace("_", " "), sec.title),
                                "claim form / survey report", "interest")
        # extensions attach to the engaged physical cover (open while it is open)
        for sec in self.p.sections:
            d = self.sec[sec.sid]
            if sec.insuring_status == "granted" and d.role == "extension":
                phys = [s for s, e in self.sec.items() if e.engaged == "true" and e.role == "primary"]
                opn = [s for s, e in self.sec.items() if e.engaged == "unknown" and e.role == "primary"]
                if phys:
                    d.engaged, d.reason, d.why = "true", "TRIGGER_MET", "extension section attaches to %s" % ", ".join(phys)
                elif opn:
                    d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
                    d.why = "extension section attaches to %s, whose response is open" % ", ".join(opn)
                elif not self.md_in_model():
                    # A33: the cover it extends is not in the policy model — open, never 'not engaged'
                    d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
                    d.why = "the policy model holds no material-damage section for the extension section to attach to"
                    d.open_q = ("the material-damage cover %s extends (not in the policy model)" % sec.title,
                                "the policy schedule", "status")
                else:
                    d.engaged, d.reason, d.why = "false", "DIFFERENT_SECTION", "no material-damage section is engaged"
        self._open_questions()

    def _open_questions(self) -> None:
        """An OPEN section's deciding fact is missing information only where it changes the outcome:
        when no section carries the loss, or where it could move the loss to another section (a
        regime question). A live section's candidate cover names its insuring wording."""
        live = [d for d in self.sec.values() if d.engaged == "true" and d.role != "extension"]
        for sec in self.p.sections:
            d = self.sec[sec.sid]
            if not d.open_q:
                continue
            fact, resolves, kind = d.open_q
            if d.engaged == "true" and kind == "cover":
                self.miss(fact, resolves, "WORDING_NOT_CHARACTERISED", [sec.sid])
            elif d.engaged == "unknown" and (kind == "regime" or not live):
                self.miss(fact, resolves, d.reason, [sec.sid])

    def eval_consequential(self, sec: M.Section, d: _Sec) -> None:
        x = self.x
        occ, clm = x.occurred.get(sec.interest, "unknown"), x.claimed.get(sec.interest, "unknown")
        if sec.interest == "increased_cost_of_working" and occ == "unknown":
            occ = x.occurred.get("business_interruption", "unknown")
        d.cl += x.interest_ids.get(sec.interest, []) + x.interest_ids.get("business_interruption", [])
        if occ == "false":
            d.engaged, d.reason, d.why = "false", "BI_NOT_MD", "the claim evidence states no business interruption"
            return
        if clm == "false":
            d.engaged, d.reason, d.why = "false", "NOT_CLAIMED", "interruption occurred but is not claimed"
            return
        if occ != "true" and clm != "true":                   # A25: not stated either way
            d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
            d.why = "the claim evidence does not state whether business interruption occurred"
            d.open_q = ("whether business interruption occurred (%s)" % sec.title, "claim form / insured's statement", "interest")
            return
        md = x.occurred.get("material_damage", "unknown")
        phys = [s for s in self.p.sections if self.kind_of.get(s.interest) == "physical" and s.sid in self.sec]
        # the physical cover's response WHETHER OR NOT the damage itself is claimed (the probe)
        probe = {s.sid: (self.sec[s.sid].probe or (self.sec[s.sid].engaged, self.sec[s.sid].coverage)) for s in phys}
        responds = [s for s, (e, c) in probe.items() if e == "true" and c == "covered"]
        candidate = [s for s, (e, c) in probe.items() if e == "true" and c == "requires_confirmation"]
        opened = [s for s, (e, c) in probe.items() if e == "unknown"]
        up = self.upstream
        via = ""
        if md != "true" and up and up.get("md") == "true":
            # A27: the interruption results from ANOTHER event's material damage — crossed only
            # through the explicit relation, which the derivation names
            md, responds = "true", list(up.get("responds", []))
            candidate, opened = list(up.get("candidate", [])), list(up.get("opened", []))
            d.cl += list(up.get("ids", []))
            via = " — through the claim-event relation %s" % ", ".join(up.get("ids", []))
        d.pol += responds + candidate
        if md == "true" and responds:
            d.engaged, d.reason, d.coverage = "true", "TRIGGER_MET", "covered"
            d.why = "interruption following insured material damage (%s)%s" % (", ".join(responds), via)
        elif md == "true" and candidate:
            # the material damage is routed to its section, whose cover itself requires confirmation (A26)
            d.engaged, d.reason, d.coverage, d.conf = "true", "WORDING_NOT_CHARACTERISED", "requires_confirmation", "medium"
            d.why = "interruption following material damage (%s) whose cover requires confirmation%s" % (", ".join(candidate), via)
        elif md == "true" and opened:
            d.engaged, d.reason, d.coverage, d.conf = "unknown", "FACT_MISSING", "requires_confirmation", "medium"
            d.why = "whether the material damage is insured is not established%s" % via
            self.miss("whether the interruption follows insured material damage", "survey findings", "FACT_MISSING", d.cl)
        elif md == "true" and not phys:
            # A30: the policy model holds no material-damage cover, so the insurance the damage proviso
            # asks for lies outside it — open, never 'not insured damage' (absence is not a negative)
            d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
            d.why = "the section responds to interruption caused by insured material damage; the policy model " \
                    "holds no material-damage cover, so whether the damage is insured is not established"
            d.open_q = ("whether the material damage is insured (the material-damage proviso of %s)" % sec.title,
                        "the material-damage policy / the insurer's admission of the damage claim", "interest")
        elif md == "true" or md == "false":
            d.engaged, d.reason, d.coverage = "false", "TRIGGER_NOT_MET", None
            d.why = "the section responds only to interruption caused by insured material damage; " + (
                "the material damage is not insured under this policy's material-damage section(s) (%s)" % ", ".join(
                    sorted(probe)) if md == "true" else "the claim evidence states no material damage")
        else:                                                   # A25: material damage not stated either way
            d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "medium"
            d.why = "the section responds to interruption caused by insured material damage; whether such damage " \
                    "occurred is not stated"
            d.open_q = ("whether the interruption follows material damage to insured property (%s)" % sec.title,
                        "claim form / survey report", "interest")

    # ── exclusions (presence != engagement != effect) ───────────────────────
    def exclusions(self) -> List[M.ExclusionDecision]:
        x, out = self.x, []
        for pr in self.p.provisions:
            if pr.provision_type != "exclusion":
                continue
            pol, cl = [pr.pid], []
            if pr.sid and self.sec.get(pr.sid) and self.sec[pr.sid].engaged == "false":
                out.append(M.ExclusionDecision(pid=pr.pid, present=True, engagement="not_triggered", effect="none",
                                               reason_code="DIFFERENT_SECTION", why="its section is not engaged",
                                               derivation=_tr("rule", pol + [pr.sid], reasons=["DIFFERENT_SECTION"],
                                                              status="resolved", confidence="high")))
                continue
            # an OPEN section (response not established) is read on the facts like an engaged one (A25)
            if pr.wording_status == "referenced_unavailable":
                self.miss("%s wording" % pr.title, "the referenced document", "REFERENCE_UNRESOLVED", [pr.pid])
                out.append(M.ExclusionDecision(pid=pr.pid, present=True, engagement="insufficient_facts",
                                               effect="unknown_pending_facts", reason_code="REFERENCE_UNRESOLVED",
                                               why="wording referenced but not available — never filled from a catalogue",
                                               derivation=_tr("rule", pol, reasons=["REFERENCE_UNRESOLVED"],
                                                              status="unknown", confidence="unknown")))
                continue
            text = "%s %s" % (pr.title, pr.wording or "")
            concepts = [e for e in _tx("exclusions") if has(text, e["signals"], negation=False)]
            best = None
            rank = {"direct": 0, "potential": 1, "insufficient_facts": 2, "not_triggered": 3}
            for concept in concepts or [None]:
                r = self._exclusion_concept(pr, concept)
                if best is None or rank[r[0]] < rank[best[0]]:
                    best = r
            eng, eff, reason, why, conf, cl, concept, gap = best
            of_interest = bool(concept and concept.get("engaging_interests"))
            if gap:
                worded = of_interest or concept is None          # the wording's question, not the facts'
                self.miss(gap, "the policy wording" if worded else "failure analysis / technical report",
                          reason if worded else "FACT_MISSING", [pr.pid] + cl)
            if eff == "excludes" and not (concept and pr.wording and has(pr.wording, concept["signals"], negation=False)):
                # the facts engage it, but its CONTRACTUAL EFFECT is the wording's to decide: a title read
                # against the taxonomy never stands in for wording that is not in the model
                eff, conf = "unknown_pending_facts", "medium"
                why += "; its effect is decided by the full wording, not in the policy model"
                self.miss("full wording of %s (its effect on this loss)" % pr.title, "the policy wording / schedule",
                          "WORDING_NOT_CHARACTERISED", [pr.pid])
            status = {"direct": "resolved" if eff != "unknown_pending_facts" else "requires_confirmation",
                      "not_triggered": "resolved", "potential": "requires_confirmation", "insufficient_facts": "unknown"}[eng]
            out.append(M.ExclusionDecision(pid=pr.pid, present=True, engagement=eng, effect=eff, reason_code=reason,
                                           why=why, derivation=_tr("claim_policy_derivation", pol, cl, reasons=[reason],
                                                                   status=status, confidence=conf)))
            if not of_interest and (eff == "excludes" or (eng in ("direct", "potential") and eff == "unknown_pending_facts")):
                # an exclusion of an INTEREST (consequential loss) never demotes the physical cover (A24)
                targets = [pr.sid] if pr.sid else [s for s, d in self.sec.items() if d.engaged == "true"]
                for sid in targets:
                    d = self.sec.get(sid)
                    if d and d.engaged == "true" and d.coverage in ("covered", "requires_confirmation"):
                        d.coverage = "excluded" if eff == "excludes" else "requires_confirmation"
                        d.pol.append(pr.pid)
        return out

    def _exclusion_concept(self, pr: M.Provision, concept: Optional[dict]):
        """(engagement, effect, reason, why, confidence, claim ids, concept, missing fact) for ONE concept."""
        x = self.x
        if not concept:
            # no exclusion concept reads it — but its own words may still NAME the loss peril (the same peril
            # tables that read insuring wording, A40): then the facts connect it to this loss and it is
            # POTENTIAL, its effect the wording's to say — never silently 'not engaged' (A43)
            named = {g for ent in _tx("stated_peril_signals") if has("%s. %s" % (pr.title, pr.wording or ""), ent["signals"],
                                                                       negation=False) for g in ent["groups"]}
            hit = sorted(named & x.direct) if x.peril_state not in ("unknown", "conflict") else []
            if hit:
                return ("potential", "unknown_pending_facts", "WORDING_NOT_CHARACTERISED",
                        "it names %s, which the loss peril (%s) belongs to; what it excludes is for its wording"
                        % (", ".join(hit), ", ".join(x.perils)), "medium", list(x.peril_ids), None,
                        "whether %s excludes this loss (it names %s; its wording decides)" % (pr.title, ", ".join(hit)))
            return ("insufficient_facts", "unknown_pending_facts", "WORDING_NOT_CHARACTERISED",
                    "exclusion not characterised; its engagement is decided on its wording", "low", list(x.peril_ids), None, None)
        ep = set(concept.get("engaging_perils", []))
        ei = set(concept.get("engaging_interests", []))
        cp = concept.get("cause_phrases")
        cl = list(x.peril_ids)
        if ei:
            # an exclusion of an INTEREST: whether that interest is claimed is a fact; what the
            # exclusion then DOES to this claim is its wording's to say — an open question (C6),
            # never decided from its title or the catalogue (A24)
            claimed_ints = {k for k, v in x.claimed.items() if v == "true"}
            stated_no = {k for k, v in x.claimed.items() if v == "false"} | {k for k, v in x.occurred.items() if v == "false"}
            cl += [i for k in ei for i in x.interest_ids.get(k, [])]
            if ei & claimed_ints:
                hit = ", ".join(sorted(ei & claimed_ints)).replace("_", " ")
                return ("direct", "unknown_pending_facts", "WORDING_NOT_CHARACTERISED",
                        "the insured claims %s; this exclusion's effect on the claimed interest is decided by its wording "
                        "(open question)" % hit, "medium", cl, concept,
                        "the effect of %s on the claimed %s (its wording decides; consequential loss)" % (pr.title, hit))
            if ei <= stated_no:
                return ("not_triggered", "none", "TRIGGER_NOT_MET", "the claim evidence states no %s claim"
                        % ", ".join(sorted(ei)).replace("_", " "), "high", cl, concept, None)
            return ("insufficient_facts", "unknown_pending_facts", "FACT_MISSING", "whether %s is claimed is not stated"
                    % ", ".join(sorted(ei)).replace("_", " "), "medium", cl, concept, None)
        if x.peril_state == "unknown":
            # an unknown cause never rules an exclusion out (A25)
            return ("insufficient_facts", "unknown_pending_facts", "FACT_MISSING", "the loss cause is not established",
                    "medium", cl, concept, None)
        if not ep:
            return ("not_triggered", "none", "PERIL_NOT_TRIGGERED", "the stated loss cause (%s) is not %s"
                    % (", ".join(x.perils), concept["phrase"]), "medium", cl, concept, None)
        if x.peril_state == "unknown":
            return ("insufficient_facts", "unknown_pending_facts", "FACT_MISSING", "the loss cause is not established",
                    "medium", cl, concept, None)
        if not (set(x.perils) & ep):
            return ("not_triggered", "none", "PERIL_NOT_TRIGGERED", "the loss peril (%s) is not %s"
                    % (", ".join(x.perils), concept["phrase"]), "high", cl, concept, None)
        if cp:
            hits = [tt for tt in x.texts if tt.kind == "cause" and has(tt.text, cp)]
            cl += [tt.fid for tt in hits]
            if any(tt.confirmed for tt in hits):
                return ("direct", "excludes", "TRIGGER_MET", "a confirmed technical cause states %s" % concept["phrase"],
                        "high", cl, concept, None)
            if hits:
                return ("potential", "unknown_pending_facts", "CONFIRMATION_PENDING",
                        "a reported cause mentions %s; not confirmed" % concept["phrase"], "medium", cl, concept, None)
            return ("insufficient_facts", "unknown_pending_facts", "FACT_MISSING",
                    "the facts do not show whether the cause is %s" % concept["phrase"], "medium", cl, concept,
                    "whether the loss cause '%s' is %s (%s)" % (x.reported_cause or ", ".join(x.perils), concept["phrase"], pr.title))
        if x.peril_state == "single":
            return ("direct", "excludes", "TRIGGER_MET", "the claim's own peril (%s) is %s" % (x.perils[0], concept["phrase"]),
                    "high", cl, concept, None)
        return ("potential", "unknown_pending_facts", "PERIL_MAPPING_AMBIGUOUS", "one of the candidate perils (%s) is %s"
                % (", ".join(x.perils), concept["phrase"]), "medium", cl, concept, None)

    # ── insured interest -> operative insured value ─────────────────────────
    def pool(self, sub: Subject, engaged: Tuple[str, ...] = ("true",)) -> Tuple[List[str], List[M.Value], bool]:
        sids = [sec.sid for sec in self.p.sections if self.sec[sec.sid].engaged in engaged
                and self.sec[sec.sid].role == "primary" and sub in self.subjects_for(sec)]
        values = [v for v in self.p.values if v.sid in sids and v.value_concept in ("policy_si", "declared_value")]
        fallback = False
        if sids and not values:
            # a regime section (e.g. transit) carrying limits only: the value that measures the
            # property is declared in another granted material-damage section of the same contract
            for sec in self.p.sections:
                if sec.sid in sids or sec.insuring_status != "granted" or sec.interest != "material_damage":
                    continue
                sm = [f for f in sec.subject_matters if _s(f)]
                if not sm or self.compat(sub, sm) in ("exact", "parent", "unknown"):
                    vs = [v for v in self.p.values if v.sid == sec.sid and v.value_concept in ("policy_si", "declared_value")]
                    if vs:
                        values += vs
                        fallback = True
        values += [v for v in self.p.values if v.sid is None and v.value_concept in ("policy_si", "declared_value")]
        return sids, values, fallback

    def map_subject(self, sub: Subject) -> _Map:
        sids = self.pool(sub)[0]
        open_ = [s.sid for s in self.p.sections if self.sec[s.sid].engaged == "unknown" and sub in self.subjects_for(s)]
        if not sids and open_:
            # the section's response is open: the value that WOULD measure the subject stays a
            # candidate, never selected, and names the fact that decides it
            m = self._map_in(sub, ("true", "unknown"))
            m.via_open = True
            if m.status in ("item_matched", "subject_matched", "section_matched"):
                m.status, m.reason, m.conf = "requires_confirmation", "FACT_MISSING", _worst(m.conf, "medium")
                m.missing = "whether %s responds to the loss (%s)" % (", ".join(open_), "; ".join(
                    self.sec[o].why for o in open_ if self.sec[o].why) or "not established")
                for v in m.vids:
                    self.candidates[v] = "FACT_MISSING"
            return m
        return self._map_in(sub, ("true",))

    def _map_in(self, sub: Subject, engaged: Tuple[str, ...]) -> _Map:
        sids, pool, fallback = self.pool(sub, engaged)
        m = _Map(sub, "not_determined", sids=list(sids), interest=sub.interest or "material_damage")
        if not sids and not self.p.sections:
            m.reason, m.why, m.conf = "FACT_MISSING", "the policy model states no sections to evaluate", "low"
            return m
        if not sids:
            # the reason is read from the sections that COULD insure the subject (primary), never
            # from a consequential / extension section's open question (A33)
            reasons = [self.sec[s.sid].reason for s in self.p.sections if sub in self.subjects_for(s)
                       and self.sec[s.sid].role == "primary"]
            m.status, m.reason = "not_insured", (reasons[0] if reasons else "NOT_INSURED_SUBJECT")
            m.why = "no engaged section insures the damaged subject" if reasons else \
                "no section of the policy model insures the damaged subject"
            return m
        if fallback:
            m.conf = "medium"
        live = [v for v in pool if self.grounded(v)]
        for v in pool:
            if v not in live:
                self.note("UNGROUNDED_VALUE", [v.vid], "%s is ungrounded and never selectable" % v.label)
        scope = {v.vid: self.subj_of_value(v) for v in live}
        items = [v for v in live if scope[v.vid][1]]
        cats = [v for v in live if not scope[v.vid][1] and scope[v.vid][0]]
        unspec = [v for v in live if not scope[v.vid][1] and not scope[v.vid][0]]
        chosen: List[M.Value] = []

        # 1. scheduled items: identifiers only (a value is never matched by its amount)
        if items:
            full = [i for i, part in sub.identifiers if not part]
            part = [i for i, part in sub.identifiers if part]
            words = [_idn(w) for w in re.split(r"[\s,;()]+", sub.description) if w]
            exact = [v for v in items if any(_idn(a) == _idn(b) for a in scope[v.vid][1] for b in full)
                     or any(_real_id(a) and _idn(a) in words for a in scope[v.vid][1])]
            if len(exact) == 1:
                chosen = exact
                m.status, m.reason = "item_matched", "MEASURES_DAMAGED_INTEREST"
                m.why = "the scheduled item value of %s measures the damaged item" % exact[0].label
            elif len(exact) > 1:
                return self._unresolved(m, exact, "the identifier matches several scheduled items")
            else:
                pref = [v for v in items if any(_idn(a).startswith(_idn(b)) and _idn(a) != _idn(b)
                                                for a in scope[v.vid][1] for b in full + part if _idn(b))]
                if len(pref) >= 2:
                    return self._unresolved(m, pref, "the identifier '%s' is a prefix of several scheduled items"
                                            % ", ".join(full + part))
                if len(pref) == 1:
                    m.status, m.vids, m.reason, m.conf = "requires_confirmation", [pref[0].vid], "ITEM_MATCH_UNRESOLVED", "medium"
                    m.parents = self._parents(pref[0])
                    m.missing = "full serial / identification number of the damaged item '%s'" % sub.description
                    m.why = "the identifier only partly matches %s" % pref[0].label
                    return m
                if not full and not part:
                    compat_items = [v for v in items if self.compat(sub, scope[v.vid][0]) in ("exact", "parent", "unknown")
                                    and not (sub.categories and scope[v.vid][2] and scope[v.vid][2] not in sub.categories)]
                    if len(compat_items) >= 2:
                        return self._unresolved(m, compat_items, "several scheduled items could be the damaged one")
                    if len(compat_items) == 1 and not cats and not unspec:
                        m.status, m.vids, m.reason, m.conf = "requires_confirmation", [compat_items[0].vid], \
                            "ITEM_MATCH_UNRESOLVED", "medium"
                        m.parents = self._parents(compat_items[0])
                        m.missing = "full serial / identification number of the damaged item '%s'" % sub.description
                        m.why = "one scheduled item of that kind; the claim does not identify it"
                        return m
        # 2. category values measuring the subject matter
        if not chosen:
            verdict = {v.vid: self.compat(sub, scope[v.vid][0]) for v in cats}
            exact = [v for v in cats if verdict[v.vid] == "exact"]
            parent = [v for v in cats if verdict[v.vid] == "parent"]
            child = [v for v in cats if verdict[v.vid] == "child"]
            unknown = [v for v in cats if verdict[v.vid] == "unknown"]
            if exact or parent:
                chosen = exact or parent
                m.status, m.reason = "subject_matched", "MEASURES_DAMAGED_INTEREST"
                if not exact:
                    m.conf = _worst(m.conf, "medium")
            elif child or unknown:
                grp = child or unknown
                if len(grp) >= 2:
                    return self._unresolved(m, grp, "the damaged subject is not tied to one scheduled category")
                m.status, m.vids, m.reason, m.conf = "requires_confirmation", [grp[0].vid], "ITEM_MATCH_UNRESOLVED", "medium"
                m.missing = "which insured category the damaged '%s' belongs to" % sub.description
                m.why = "the damaged subject's category is not established against %s" % grp[0].label
                return m
        # 3. the section's own value when it states no narrower one
        if not chosen:
            if cats or items:
                m.status, m.reason = "not_found", "NOT_INSURED_SUBJECT"
                m.why = "no scheduled value measures the damaged subject (%s)" % (", ".join(sub.families) or sub.description)
                return m
            own = [v for v in unspec if v.sid in sids] or [v for v in unspec if v.sid is None]
            if len(own) == 1:
                chosen = own
                m.status, m.reason, m.conf = "section_matched", "MEASURES_DAMAGED_INTEREST", _worst(m.conf, "medium")
                m.why = "the only value of the engaged section; no narrower value states the damaged subject"
            elif len(own) > 1:
                return self._unresolved(m, own, "several section values; none states the damaged subject")
            else:
                m.status, m.reason = "not_determined", "FACT_MISSING"
                m.why = "no insured value is stated for the engaged section"
                return m

        # values stated per insured LOCATION resolve only by the claim's own location
        locs = {v.vid: [r.target for _, r in self.relations(("applies_to_location",), source=v.vid)] for v in chosen}
        if len(chosen) >= 2 and all(locs[v.vid] for v in chosen):
            places = [l.raw for l in self.c.locations if l.role in ("incident", "site", "insured_premises", "storage") and l.raw]
            places += [self.c.loss_location] if self.c.loss_location else []
            hits = [v for v in chosen if any(self._loc_match(loc, t) for loc in locs[v.vid] for t in places)]
            if len(hits) == 1:
                chosen = hits
                m.why = "%s is the value stated for the loss location" % hits[0].label
                m.rel += [rid for rid, _ in self.relations(("applies_to_location",), source=hits[0].vid)]
            else:
                return self._unresolved(m, chosen, "several insured locations; the claim does not identify which one",
                                        missing="which insured location the loss occurred at")
        # effect sources / duplicates join the chosen values they relate to (scope inherited)
        chosen = self._with_effects(chosen, live)
        chosen += self._unlinked_amendments(chosen, live)
        remaining, conflict, date_unknown, rel = self._resolve_effects(chosen)
        m.rel += rel
        if len(remaining) == 1:
            v = remaining[0]
            if not m.why:
                m.why = "%s measures the damaged %s" % (v.label, ", ".join(sub.families) or "subject")
            if fallback:
                m.why += " (declared in section %s; the engaged regime section states only limits)" % v.sid
            state = v.value_state
            if state in _NOT_INSURED:
                m.status, m.vids, m.reason = "not_insured", [], "NOT_INSURED_SUBJECT"
                m.why = "%s is declared %s: the damaged subject is not insured" % (v.label, state.replace("_", " "))
                return m
            if state in _REF_STATES or state == "wording" or (state not in _FIGURE and v.amount is None):
                m.status, m.vids, m.reason, m.conf = "requires_confirmation", [v.vid], "REFERENCE_UNRESOLVED" \
                    if state in _REF_STATES else "WORDING_AMBIGUOUS", "medium"
                m.missing = "the declared value of %s (printed '%s')" % (v.label, v.raw or state)
                return m
            if v.value_concept == "declared_value":
                m.status, m.vids, m.reason, m.conf = "requires_confirmation", [v.vid], "WORDING_AMBIGUOUS", "medium"
                m.missing = "whether the declared value of %s is operative" % v.label
                return m
            m.vids = [v.vid]
            m.parents = self._parents(v)
            groups = [(rid, r.source) for rid, r in self.relations(("shares_floater_si",), target=v.vid)]
            if groups or _s(v.coverage_basis) in _tx("floater_bases"):
                members = [l for g in self.p.location_groups if g.group_id in {gid for _, gid in groups} for l in g.members]
                places = [l.raw for l in self.c.locations if l.raw] + ([self.c.loss_location] if self.c.loss_location else [])
                at = [l for l in members if any(self._loc_match(l, t) for t in places)]
                m.rel += [rid for rid, _ in groups]
                m.why = "%s is a shared floater value: it measures the %s at %s; no per-location value is stated or allocated" % (
                    v.label, ", ".join(sub.families) or "subject", "insured location %s" % ", ".join(at) if at
                    else "any participating location")
            return m
        if date_unknown and not conflict:
            m.status, m.vids, m.conf = "requires_confirmation", [v.vid for v in remaining], "low"
            m.reason = "LOSS_DATE_MISSING" if self.x.loss_status == "missing" else "DATE_PARSE_AMBIGUOUS"
            m.missing = "date of loss (decides whether an endorsement is in force)"
            return m
        m.status, m.vids, m.reason, m.conf = "conflict_unresolved", [v.vid for v in remaining], "SI_CONFLICT", "low"
        m.why = "grounded values with overlapping scope; their relationship is not established"
        m.parents = self._common_parents(remaining)
        effs = [r for _, r in self.rels if r.type in _EFFECT_TYPES and r.source in m.vids and r.target in m.vids]
        if effs:
            r = effs[0]
            m.missing = "what the later document's value '%s' represents and whether it modifies '%s'" % (
                self.vals[r.source].label, self.vals[r.target].label)
        else:
            m.missing = "which value measures the damaged %s: %s" % (", ".join(sub.families) or "subject",
                                                                    " / ".join(v.label for v in remaining))
        for v in remaining:
            self.candidates[v.vid] = "SI_CONFLICT"
        return m

    def _loc_match(self, loc_id: str, text: str) -> bool:
        """A policy location matches claim wording only when every significant word of its
        address (numbers exactly) appears there — never a nearest guess."""
        loc = next((l for l in self.p.locations if l.loc_id == loc_id), None)
        words = set(_norm(text).split())
        want = [w for w in _norm(loc.address if loc and loc.address else "").split() if len(w) > 1 or w.isdigit()]
        return bool(want) and all(w in words for w in want)

    def _unresolved(self, m: _Map, vs: List[M.Value], why: str, missing: Optional[str] = None) -> _Map:
        m.status, m.vids, m.reason, m.conf, m.why = "item_unresolved", [v.vid for v in vs], "ITEM_MATCH_UNRESOLVED", "low", why
        m.missing = missing or "full serial / identification number of the damaged item '%s'" % m.subject.description
        for v in vs:
            self.candidates[v.vid] = "ITEM_MATCH_UNRESOLVED"
        m.parents = self._common_parents(vs)
        return m

    def _common_parents(self, vs: List[M.Value]) -> List[str]:
        """Parents every candidate shares: retained whichever candidate proves operative."""
        sets = [set(self._parents(v)) for v in vs]
        common = set.intersection(*sets) if sets else set()
        return [p for p in self._parents(vs[0]) if p in common and p not in {v.vid for v in vs}] if vs else []

    def _amending(self, v: M.Value) -> bool:
        role = next((d.role for d in self.p.documents if d.doc == (v.origin.document_id if v.origin else None)), None)
        return (v.origin is not None and v.origin.source_type == "endorsement") or role == "endorsement"

    def _unlinked_amendments(self, chosen: List[M.Value], live: List[M.Value]) -> List[M.Value]:
        """A sum insured printed by an amending document, in the same section, with no stated
        subject and NO relation to the chosen value, competes with it: neither the later nor
        the earlier document is allowed to win silently."""
        ids = {c.vid for c in chosen}
        linked = {r.source for _, r in self.rels if r.target in ids} | {r.target for _, r in self.rels if r.source in ids}
        out = []
        for v in live:
            if v.vid in ids or v.vid in linked or v.value_concept != "policy_si" or not self._amending(v):
                continue
            fams, idents, _ = self.subj_of_value(v)
            if not fams and not idents and any(c.sid == v.sid for c in chosen) and not any(self._amending(c) for c in chosen):
                out.append(v)
                self.note("SI_CONFLICT", [v.vid] + sorted(ids), "%s is printed by an amending document with no stated scope "
                          "and no relation to %s" % (v.label, ", ".join(sorted(ids))))
        return out

    def _with_effects(self, chosen: List[M.Value], live: List[M.Value]) -> List[M.Value]:
        ids = {v.vid for v in chosen}
        grew = True
        while grew:
            grew = False
            for rid, r in self.rels:
                if r.type in _EFFECT_TYPES and r.target in ids and r.source in self.vals and r.source not in ids \
                        and self.vals[r.source].value_concept in ("policy_si", "declared_value"):
                    ids.add(r.source)
                    grew = True
        for rid, r in self.rels:
            if r.type == "duplicate_of" and r.source in ids and r.target in ids:
                ids.discard(r.source)
                self.lost[r.source] = ("DUPLICATE_OF", "a repeated representation of %s" % r.target, [rid])
        return [v for v in self.p.values if v.vid in ids and self.grounded(v)]          # policy order: deterministic

    def _effect(self, rid: str, r: M.Relation) -> str:
        """operative | not_yet_effective | expired | unresolved | date_unknown — from P4 only."""
        es = self.effect_state.get(rid)
        if es is not None:
            return {"operative": "operative", "not_yet_effective": "not_yet_effective", "expired": "expired"}.get(
                es.state, "unresolved")
        if r.strength != "strong" or r.effective is None or r.scope_match != "confirmed" or not (r.wording_support or "").strip():
            return "unresolved"
        if not self.x.loss_dates:
            return "date_unknown"
        states = set()
        for ld in self.x.loss_dates:                    # every reading of an ambiguous date must agree
            states.add("not_yet_effective" if ld < r.effective.from_[:10] else
                       "expired" if r.effective.to and ld > r.effective.to[:10] else "operative")
        return states.pop() if len(states) == 1 else "date_unknown"

    def _resolve_effects(self, chosen: List[M.Value]):
        ids = [v.vid for v in chosen]
        out = set(ids)
        conflict = date_unknown = False
        rel = []
        linked = set()
        for rid, r in self.rels:
            if r.type not in _EFFECT_TYPES or r.source not in ids or r.target not in ids:
                continue
            linked |= {r.source, r.target}
            rel.append(rid)
            st = self._effect(rid, r)
            if st == "operative":
                out.discard(r.target)
                self.lost[r.target] = ("MODIFIED_BY_EFFECT", "%s by %s from its effective date" % (r.type, self.vals[r.source].label), [rid])
            elif st in ("not_yet_effective", "expired"):
                out.discard(r.source)
                code = "EFFECT_NOT_YET_EFFECTIVE" if st == "not_yet_effective" else "EFFECT_EXPIRED"
                self.lost[r.source] = (code, "the %s is not in force on the loss date" % r.type, [rid])
            elif st == "date_unknown":
                date_unknown = True
            else:
                conflict = True
                self.note("SI_CONFLICT", [r.source, r.target], "%s -> %s: %s relation not proven (%s)" % (
                    r.source, r.target, r.type, r.reason_code or "EFFECT_UNPROVEN"))
        rest = [self.vals[i] for i in ids if i in out]
        if len(rest) > 1 and not (set(v.vid for v in rest) <= linked):
            conflict = True
        return rest, conflict, date_unknown, rel

    def _parents(self, v: M.Value) -> List[str]:
        out, seen = [], {v.vid}
        frontier = [v.vid]
        while frontier:
            cur = frontier.pop()
            for rid, r in self.rels:
                par = r.target if r.type == "component_of" and r.source == cur else \
                    r.source if r.type == "totals" and r.target == cur else None
                if par and par in self.vals and par not in seen and r.strength != "unresolved" \
                        and self.vals[par].value_concept == "policy_si":
                    seen.add(par)
                    out.append(par)
                    frontier.append(par)
                    self.parent_ev.setdefault(par, ("high" if r.strength == "strong" else "medium", [rid]))
        for p in self.p.values:
            if p.vid in seen or p.value_concept != "policy_si" or p.value_state not in _FIGURE:
                continue
            fams, ids, _ = self.subj_of_value(p)
            if ids or (fams and self.compat(Subject("", "", self.subj_of_value(v)[0]), fams) not in ("exact", "parent")):
                continue
            same = p.sid is not None and p.sid == v.sid
            if (same and self.total_like(p)) or (p.sid is None and self.total_like(p)):
                out.append(p.vid)
                seen.add(p.vid)
                self.parent_ev.setdefault(p.vid, ("medium", []))          # same section + total-like label: inferred
        return out

    def operative(self) -> Tuple[M.OperativeValue, str]:
        x = self.x
        subs = [s for s in x.subjects if s.interest in (None, "material_damage", "money")]
        for sub in subs:
            self.maps.append(self.map_subject(sub))
        # business interruption: its own insured value (gross profit / revenue), never an MD value
        for sec in self.p.sections:
            d = self.sec[sec.sid]
            if d.engaged == "true" and d.role == "consequential":
                vs = [v for v in self.p.values if v.sid == sec.sid and v.value_concept in ("policy_si", "declared_value")
                      and self.grounded(v)]
                bi_sub = next((s for s in x.subjects if s.interest == "business_interruption"),
                              Subject("interest:%s" % sec.interest, sec.interest.replace("_", " ")))
                m = _Map(bi_sub, "not_determined", sids=[sec.sid], interest=sec.interest)
                if len(vs) == 1 and vs[0].value_state in _FIGURE:
                    m.status, m.vids, m.reason = "section_matched", [vs[0].vid], "MEASURES_DAMAGED_INTEREST"
                    m.why = "%s measures the interrupted interest" % vs[0].label
                elif len(vs) > 1:
                    m.status, m.vids, m.reason, m.conf = "conflict_unresolved", [v.vid for v in vs], "SI_CONFLICT", "low"
                    m.missing = "which value measures the interrupted interest: %s" % " / ".join(v.label for v in vs)
                    for v in vs:
                        self.candidates[v.vid] = "SI_CONFLICT"
                else:
                    m.reason, m.why = "FACT_MISSING", "no insured value stated for the section"
                self.maps.append(m)
        for m in self.maps:
            if m.vids and m.status != "not_insured":
                for p in m.parents:
                    self.parents.setdefault(p, []).extend(v for v in m.vids if v not in self.parents.get(p, []))
            if m.missing:
                self.miss(m.missing, "name plate / schedule / insurer confirmation" if m.reason == "ITEM_MATCH_UNRESOLVED"
                          else "complete extension wording or insurer confirmation" if m.reason == "SI_CONFLICT"
                          else "policy wording / insurer confirmation", m.reason, m.vids + m.rel)
        live = [m for m in self.maps if m.status not in ("not_insured",)]
        resolved = _uniq(v for m in live if m.status in ("item_matched", "subject_matched", "section_matched") for v in m.vids)
        pick = lambda st: [m for m in live if m.status == st]   # noqa: E731
        conf = _worst(*[m.conf for m in self.maps]) if self.maps else "high"
        ids = _uniq(v for m in self.maps for v in m.vids)
        cl = _uniq(m.subject.ref for m in self.maps)
        rel = _uniq(r for m in self.maps for r in m.rel)
        if pick("conflict_unresolved"):
            ms = pick("conflict_unresolved")
            vids = _uniq(v for m in ms for v in m.vids)
            ov = M.OperativeValue(status="conflict_unresolved", vids=vids, reason_code="SI_CONFLICT",
                                  why=ms[0].why, missing_fact=ms[0].missing)
        elif pick("item_unresolved"):
            ms = pick("item_unresolved")
            vids = _uniq(v for m in ms for v in m.vids)
            ov = M.OperativeValue(status="item_unresolved", vids=vids, reason_code="ITEM_MATCH_UNRESOLVED",
                                  why=ms[0].why, missing_fact=ms[0].missing)
        elif pick("requires_confirmation"):
            ms = pick("requires_confirmation")
            vids = _uniq(v for m in ms for v in m.vids)
            for v in vids:
                self.candidates[v] = ms[0].reason
            ov = M.OperativeValue(status="requires_confirmation", vids=vids, reason_code=ms[0].reason, why=ms[0].why,
                                  missing_fact=ms[0].missing)
        elif len(resolved) == 1:
            m = next(m for m in live if m.vids == resolved)
            ov = M.OperativeValue(status="resolved", vids=resolved, reason_code="MEASURES_DAMAGED_INTEREST", why=m.why)
        elif len(resolved) > 1:
            ov = M.OperativeValue(status="resolved_per_subject", vids=resolved, reason_code="MEASURES_DAMAGED_INTEREST",
                                  why="; ".join("%s -> %s" % (m.subject.description, self.vals[m.vids[0]].label)
                                                for m in live if m.vids and m.status.endswith("matched")))
        elif self.maps and all(m.status == "not_insured" for m in self.maps):
            ov = M.OperativeValue(status="none", vids=[], reason_code=self.maps[0].reason or "NOT_INSURED_SUBJECT",
                                  why=self.maps[0].why)
        elif pick("not_found") or pick("not_determined"):
            m = (pick("not_found") or pick("not_determined"))[0]
            ov = M.OperativeValue(status="not_determined", vids=[], reason_code=m.reason or "FACT_MISSING", why=m.why)
            if m.status == "not_found":
                self.miss("whether the damaged %s is insured" % (", ".join(m.subject.families) or m.subject.description),
                          "the schedule / insurer confirmation", "NOT_INSURED_SUBJECT", [m.subject.ref])
        else:
            ov = self._none_reason()
        status = {"resolved": "resolved", "resolved_per_subject": "resolved", "none": "resolved",
                  "conflict_unresolved": "conflict_unresolved", "item_unresolved": "ambiguous",
                  "requires_confirmation": "requires_confirmation"}.get(ov.status, "unknown")
        if ov.status == "none" and not self.maps:
            conf = _worst(*[self.sec[s].conf for s in self.sec if self.sec[s].engaged != "true"] or ["high"])
        if ov.status in ("conflict_unresolved", "item_unresolved"):
            conf = "low"
        ov.derivation = _tr("claim_policy_derivation", ids + [s for m in self.maps for s in m.sids] or list(self.secs)[:1],
                            cl or ["claim"], rel, [ov.reason_code], status, conf, [ov.missing_fact] if ov.missing_fact else [])
        return ov, conf

    def _none_reason(self) -> M.OperativeValue:
        x = self.x
        liab = [s for s, d in self.sec.items() if d.engaged == "true" and d.role == "liability"]
        if liab:
            return M.OperativeValue(status="none", vids=[], reason_code="LIABILITY_NOT_MD",
                                    why="a liability claim is measured against the liability limit, not an insured value")
        cons = [d for d in self.sec.values() if d.role == "consequential" and d.engaged == "false"]
        if cons and x.occurred.get("business_interruption") == "true":
            return M.OperativeValue(status="none", vids=[], reason_code=cons[0].reason, why=cons[0].why)
        opn = [d for d in self.sec.values() if d.engaged == "unknown" and d.role != "extension"]
        if opn:
            # a section whose response is open: 'no operative value' would be a conclusion (A25)
            return M.OperativeValue(status="not_determined", vids=[], reason_code=opn[0].reason,
                                    why="the response of %s is open: %s" % (", ".join(d.sid for d in opn), opn[0].why))
        decided = [d for d in self.sec.values() if d.engaged == "false"]
        order = ("NOT_GRANTED", "SECTION_NOT_INSURED", "PERIL_NOT_TRIGGERED", "STAGE_NOT_TRIGGERED", "NOT_CLAIMED",
                 "TRIGGER_NOT_MET", "NOT_INSURED_SUBJECT", "DIFFERENT_INTEREST")
        best = sorted(decided, key=lambda d: order.index(d.reason) if d.reason in order else len(order))
        if best:
            return M.OperativeValue(status="none", vids=[], reason_code=best[0].reason, why=best[0].why)
        return M.OperativeValue(status="not_determined", vids=[], reason_code="FACT_MISSING",
                                why="no section of the policy could be evaluated against the claim")

    # ── add-ons: granted -> triggered -> incurred -> claimed -> supported -> assessed ─
    def addons(self) -> List[M.AddonDecision]:
        x, out = self.x, []
        prim = [(s, d) for s, d in self.sec.items() if d.role == "primary"]
        md_live = [s for s, d in prim if d.engaged == "true"]
        md_cov = any(self.sec[s].coverage == "covered" for s in md_live)
        md_open = [s for s, d in prim if d.engaged == "unknown" or (d.engaged == "true" and d.coverage != "covered")]
        no_md = not self.md_in_model()      # A33: the MD cover lies outside the model — the gate is open, never shut
        items: List[Tuple[str, str, Optional[str], str, Optional[M.Value], Optional[M.Provision]]] = []
        for v in self.p.values:
            if v.value_concept == "addon_limit":
                items.append((v.vid, v.label, v.sid, v.value_state, v, None))
        covered_by_value = {v.vid for v in self.p.values}
        for pr in self.p.provisions:
            if pr.provision_type in ("addon_cover", "extension") and not (pr.limit_vid and pr.limit_vid in covered_by_value):
                items.append((pr.pid, pr.title, pr.sid, "wording" if pr.wording_status == "present" else "as_per_reference",
                              None, pr))
        seen_heads: Set[str] = set()

        def md_gate(ok: str) -> str:
            """A trigger that also needs insured material damage: true only with it (A25)."""
            if ok != "true":
                return ok
            return "true" if md_live else "unknown" if (md_open or no_md) else "false"

        for ref, label, sid, state, v, pr in items:
            spec = next((a for a in _tx("addons") if has(label + " " + ((pr.wording or "") if pr else ""), a["signals"],
                                                          negation=False)), None)
            if spec and spec.get("expense_head"):
                seen_heads.add(spec["expense_head"])
            dims = {"granted": "unknown", "triggered": "unknown", "incurred": "unknown", "claimed": "unknown",
                    "supported": "unknown", "assessed": "unknown"}
            pol, cl = [ref], []
            if state in _FIGURE and (v is None or v.amount is None or v.amount > 0) or state in _entries("indicator_states")["grants"]:
                dims["granted"] = "true"
            elif state in _NOT_INSURED:
                dims["granted"] = "false"
            elif state == "wording" and (pr is not None or (v is not None and v.limit_type == "percentage")):
                dims["granted"] = "true"
            section_state = "true" if sid is None else (self.sec[sid].engaged if sid in self.sec else "unknown")
            if sid and sid in self.sec:
                pol.append(sid)
            trig_reason, question, why_open = "TRIGGER_NOT_MET", None, None
            if section_state == "false":
                dims["triggered"], trig_reason = "false", "DIFFERENT_SECTION"
            elif section_state == "unknown":
                dims["triggered"], trig_reason = "unknown", "FACT_MISSING"
                why_open = "its section's response to the loss is open"
            elif not spec:
                dims["triggered"], trig_reason = "unknown", "WORDING_NOT_CHARACTERISED"
            else:
                kind = spec["trigger"]
                head = spec.get("expense_head")
                exp = x.expenses.get(head) if head else None
                if exp is not None:
                    dims["incurred"], dims["claimed"] = exp.incurred, exp.claimed
                    dims["supported"] = exp.supported or "unknown"
                    cl.append(exp.expense_id or "brief:expense:%s" % head)
                if kind == "insured_md_damage":
                    dims["triggered"] = "true" if md_live and md_cov else "unknown" if (md_live or md_open or no_md) else "false"
                    cl += [s.ref for s in x.subjects if s.interest == "material_damage"]
                    if dims["triggered"] == "unknown":
                        why_open = "the policy model holds no material-damage cover: whether the damage is insured is not " \
                                   "established" if no_md and not (md_live or md_open) else \
                            "whether the material damage is insured damage is open (its section's cover requires confirmation)"
                elif kind == "expense_evidenced":
                    ev = exp is not None and "true" in (exp.incurred, exp.claimed)
                    ruled_out = exp is not None and exp.incurred == "false" and exp.claimed != "true"
                    dims["triggered"] = md_gate("true") if ev else "false" if ruled_out else "unknown"
                    if dims["triggered"] == "unknown" and not ev:
                        why_open = "no claim evidence states whether the expense was incurred"
                elif kind == "stage":
                    fit = self.stage_fit(set(spec.get("stages", [])))
                    dims["triggered"] = md_gate("true") if fit == "yes" else "false" if fit == "no" else "unknown"
                    cl += x.stage_ids + x.position_ids
                    if fit == "no":
                        trig_reason = spec.get("reason", "STAGE_NOT_TRIGGERED")
                    elif fit == "unknown":
                        why_open = "the loss stage is not established"
                elif kind == "claim_phrases":
                    hits = [tt.fid for tt in x.texts if has(tt.text, spec.get("phrases", []))]
                    neg = [tt.fid for tt in x.texts if has(tt.text, spec.get("negative_phrases", []))]
                    dims["triggered"] = md_gate("true") if hits and not neg else "false" if neg and not hits else "unknown"
                    cl += hits + neg
                    if dims["triggered"] == "unknown":
                        why_open = "the claim evidence does not settle it (%s)" % (spec.get("question") or spec["addon"])
                elif kind == "subject":
                    hits = [s.ref for s in x.subjects if set(s.families) & set(spec.get("subjects", []))]
                    # a stated list of damaged items says what WAS damaged, never that nothing else was
                    # (A32): only a stated 'no material damage' rules the subject out
                    dims["triggered"] = "true" if hits else "false" if x.occurred.get("material_damage") == "false" \
                        else "unknown"
                    cl += hits or [s.ref for s in x.subjects]
                    if dims["triggered"] == "unknown":
                        why_open = "the claim evidence does not state whether %s was damaged" % " / ".join(
                            spec.get("subjects", [])).replace("_", " ")
                if dims["triggered"] == "true":
                    trig_reason = "TRIGGER_MET"
                question = spec.get("question")
            conf = "high"
            if dims["granted"] == "false":
                st, reason, why = "not_granted", "NOT_GRANTED", "limit printed %s" % state.replace("_", " ")
            elif dims["triggered"] == "false":
                st, reason = "not_triggered", trig_reason
                why = {"DIFFERENT_SECTION": "its section is not engaged by the loss",
                       "LOCATION_NOT_TRIGGERED": "the claim facts place the property elsewhere than where the extension responds",
                       "STAGE_NOT_TRIGGERED": "the loss stage is not the one the extension responds to"}.get(
                    reason, "the claim evidence states facts the extension does not respond to")
                if spec and spec["trigger"] != "insured_md_damage" and reason != "DIFFERENT_SECTION":
                    conf = "medium"
            elif dims["granted"] == "unknown":
                st, reason = "requires_confirmation", "REFERENCE_UNRESOLVED" if state in _REF_STATES else "WORDING_AMBIGUOUS"
                why = "whether the extension is granted is not established (printed %s)" % state.replace("_", " ")
                conf = "low"
            elif dims["triggered"] == "unknown":
                if dims["claimed"] == "true":
                    st, reason, why = "requires_confirmation", "FACT_MISSING", "claimed, but its trigger is not established"
                else:
                    st, reason = "not_determined", trig_reason if trig_reason not in ("TRIGGER_NOT_MET",) else "FACT_MISSING"
                    why = why_open or "its trigger is not characterised / not established"
                conf = "low"
            elif dims["claimed"] == "true":
                if dims["supported"] == "true":
                    st, reason, why = "applicable", "TRIGGER_MET", "granted, triggered, claimed and supported"
                else:
                    st, reason, why = "claimed_pending_support", "NOT_SUPPORTED", "claimed; supporting evidence not established"
                    conf = "medium"
            else:
                st, reason, why = "triggered_not_claimed", "NOT_CLAIMED", "available for this loss; no claim made for it"
            status = {"applicable": "resolved", "not_granted": "resolved", "not_triggered": "resolved",
                      "triggered_not_claimed": "resolved", "claimed_pending_support": "requires_confirmation",
                      "requires_confirmation": "requires_confirmation", "not_determined": "unknown"}[st]
            gap = [question] if question and st in ("not_determined", "requires_confirmation") and dims["triggered"] == "unknown" \
                and section_state == "true" else []
            for q_ in gap:
                self.miss(q_, "claim documents / survey report", "FACT_MISSING", [ref])
            out.append(M.AddonDecision(pid=ref, state=st, reason_code=reason, why=why, dims=dims,
                                       derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], reasons=[reason],
                                                      status=status, confidence=conf, missing=gap)))
        for head, e in x.expenses.items():
            if e.claimed == "true" and head not in seen_heads:
                self.note("NOT_GRANTED", [e.expense_id or "brief:expense:%s" % head],
                          "expense '%s' is claimed; the policy model states no extension for it" % head)
        return out

    # ── limits / sublimits ──────────────────────────────────────────────────
    def limit_kind(self, v: M.Value) -> str:
        agg = _s(v.aggregation_basis)
        if agg and agg in _entries("limit_kind_by_aggregation"):
            return _entries("limit_kind_by_aggregation")[agg]
        for kind, words in _entries("limit_kind_signals").items():
            if has(v.label, words, negation=False):
                return kind
        if v.limit_type == "time":
            return "time"
        return {"liability_limit": "liability", "addon_limit": "expense_extension"}.get(v.value_concept, "other")

    def limits(self, ov: M.OperativeValue, addons: Dict[str, M.AddonDecision]) -> List[M.SublimitDecision]:
        x, out = self.x, []
        op = set(ov.vids) | {v for m in self.maps for v in m.vids}
        op_secs = {self.vals[i].sid for i in op if i in self.vals}
        for v in self.p.values:
            if v.value_concept not in ("sublimit", "liability_limit", "addon_limit"):
                continue
            kind = self.limit_kind(v)
            d = self.sec.get(v.sid) if v.sid else None
            pol, cl, rel = [v.vid] + ([v.sid] if v.sid else []), [], []
            tied = []
            for rid, r in self.relations(("limits",), source=v.vid):
                if r.target in op or r.target in op_secs:
                    tied.append(rid)
            rel += tied
            regime_src, regime, bnd = None, None, set()
            stated = [s for s in (v.scopes.stage_scope if v.scopes else []) if _s(s)]
            if stated:
                regime_src, regime = "stated", set(stated)
                bnd = {s for s in v.scopes.stage_boundary if _s(s)} - regime
            elif d is not None and self.sec_info(self.secs[v.sid]).get("regime"):
                regime_src = "section"
                regime = set(_entries("regimes")[self.sec_info(self.secs[v.sid])["regime"]])
            elif v.sid is None:
                refs = [pr for pr in self.p.provisions if has(v.label, [pr.title], negation=False)]
                stating = [pr for pr in refs if pr.wording_status == "present" and pr.scopes
                           and any(_s(s) for s in pr.scopes.stage_scope)]
                if stating:
                    # the named clause STATES its stage scope (policy evidence): it outranks the catalogue regime
                    regime_src = "stated"
                    regime = {s for pr in stating for s in pr.scopes.stage_scope if _s(s)}
                    bnd = {s for pr in stating for s in pr.scopes.stage_boundary if _s(s)} - regime
                    pol += [pr.pid for pr in stating]
                else:
                    text = " ".join([v.label] + [pr.title for pr in refs])
                    cr = next((c for c in _tx("clause_regimes") if has(text, c["signals"], negation=False)), None)
                    if cr:
                        regime_src, regime = "clause", set(_entries("regimes")[cr["regime"]])
                        pol += [pr.pid for pr in refs]
            if v.value_concept == "liability_limit" and d is not None and d.engaged == "true" and d.role == "liability":
                relationship = "governing_limit"
            elif v.value_concept == "addon_limit":
                relationship = "separate_extension"
            elif tied or (d is not None and d.engaged == "true" and v.sid in op_secs):
                relationship = "narrower_cap"
            elif d is not None and d.engaged != "true":
                relationship = "other_section"
            else:
                relationship = "not_determined"
            state, reason, why, conf = "not_determined", "WORDING_NOT_CHARACTERISED", "limit not characterised", "low"
            peril_scope = [p for p in (v.scopes.peril_scope if v.scopes else []) if _s(p)]
            own = self._limit_ruled_out(kind, peril_scope, regime_src, regime, bnd)
            if v.value_concept == "addon_limit":
                a = addons.get(v.vid)
                trig = a.dims.get("triggered") if a else "unknown"
                if a and a.state == "not_granted":
                    state, reason, why, conf = "not_triggered", "NOT_GRANTED", "extension not granted", "high"
                else:
                    state = {"true": "triggered", "false": "not_triggered"}.get(trig, "potentially_applicable")
                    reason = a.reason_code if a else "FACT_MISSING"
                    reason = "TRIGGER_MET" if state == "triggered" else reason
                    why, conf = (a.why if a else "extension trigger not established"), (a.derivation.confidence if a and a.derivation else "low")
            elif own:
                # the limit's OWN literal scope, against a stated claim fact, rules it out (A25)
                (reason, why, conf), state = own, "not_triggered"
                cl += x.stage_ids + x.position_ids
            elif regime_src == "stated" and bnd and self.stage_fit(regime) == "no":
                # A23 for a STATED scope: the loss stage lies at the boundary its wording leaves to itself —
                # never 'triggered', never 'not triggered'; the question is named
                at = x.stage or "the stated position of the property (%s)" % x.position
                state, reason, conf = "potentially_applicable", "WORDING_AMBIGUOUS", "medium"
                why = "the loss stage (%s) lies at the boundary of the limit's stated scope (%s); its wording decides" % (
                    at, ", ".join(sorted(bnd)))
                cl += x.stage_ids + x.position_ids
                self.miss("whether the stated scope of %s extends to %s (its wording)" % (v.label, at),
                          "the policy wording / insurer confirmation", "WORDING_AMBIGUOUS", pol)
            elif d is not None and d.engaged == "unknown":
                state, reason, why, conf = "not_determined", "FACT_MISSING", "whether its section responds is not established", "low"
            elif d is not None and d.engaged != "true":
                state, reason, conf = "not_triggered", d.reason if d.reason != "TRIGGER_MET" else "DIFFERENT_SECTION", d.conf
                why = "its section is not engaged (%s)" % (d.why or d.reason)
            elif kind == "conveyance":
                state, reason, why, conf, extra = self._conveyance(v, d)
                cl += extra
            elif kind == "location":
                if regime_src == "clause":
                    # a named clause's catalogue regime is a CANDIDATE: its wording decides (A26)
                    fit = self.stage_fit(regime) if regime else "unknown"
                    state, reason, conf = "potentially_applicable", "WORDING_AMBIGUOUS", "medium"
                    why = "the clause's trigger depends on its full wording (its catalogue regime is only a candidate%s)" % (
                        "; the loss stage lies outside that candidate" if fit == "no" else "")
                    cl += x.stage_ids
                elif tied and d is not None and d.engaged == "true":
                    state, reason, why, conf = "triggered", "TRIGGER_MET", "a per-location cap on the operative value; the loss is at a location", "high"
                else:
                    state, reason, conf = "potentially_applicable", "WORDING_AMBIGUOUS", "medium"
                    why = "its relationship to the operative value is not stated"
                    cl += x.stage_ids
            elif kind in ("event", "aggregate"):
                if tied or (d is not None and d.engaged == "true"):
                    state, reason, why, conf = "triggered", "TRIGGER_MET", "caps every loss of its section / value", "high"
                else:
                    state, reason, why, conf = "potentially_applicable", "WORDING_AMBIGUOUS", "not tied to an engaged section", "medium"
            elif kind == "item":
                item_ok = any(m.status == "item_matched" for m in self.maps)
                state, reason, conf = ("triggered", "TRIGGER_MET", "high") if item_ok else ("potentially_applicable", "FACT_MISSING", "medium")
                why = "per-item cap; the damaged item is identified" if item_ok else "per-item cap; the damaged item is not identified"
            elif kind == "person":
                hit = [s.ref for s in x.subjects if set(_tx("person_subjects")) & set(s.families)]
                cl += hit + x.interest_ids.get("liability", [])
                if hit:
                    state, reason, why, conf = "triggered", "TRIGGER_MET", "bodily injury in the claim evidence", "high"
                elif x.occurred.get("liability") == "false":
                    state, reason, why, conf = "not_triggered", "TRIGGER_NOT_MET", "the claim evidence states no third-party loss", "medium"
                else:
                    # A32: damaged property stated, injury not stated either way — never 'no bodily injury'
                    state, reason, why, conf = "not_determined", "FACT_MISSING", "whether the loss injured any person is " \
                        "not stated", "low"
                    self.miss("whether the loss injured any person (%s)" % v.label, "claim form / survey report / police record",
                              "FACT_MISSING", [v.vid])
            elif kind == "liability":
                lia = [e for e in self.sec.values() if e.role == "liability"]
                tp = x.occurred.get("liability", "unknown")
                cl += x.interest_ids.get("liability", [])
                if (d is not None and d.engaged == "true") or (d is None and any(e.engaged == "true" for e in lia)):
                    state, reason, why, conf = "triggered", "TRIGGER_MET", "the liability section is engaged", "high"
                elif d is None and any(e.engaged == "unknown" for e in lia):
                    state, reason, why, conf = "not_determined", "FACT_MISSING", "whether a liability section responds is open", "low"
                elif lia or tp == "false":
                    state, reason, conf = "not_triggered", "LIABILITY_NOT_MD", "medium"
                    why = "the liability section is not engaged" if lia else "the claim evidence states no third-party loss"
                elif tp == "true":
                    # third-party loss is stated, but no liability section in the model carries this limit
                    state, reason, conf = "potentially_applicable", "WORDING_NOT_CHARACTERISED", "medium"
                    why = "third-party loss is stated; the limit is not tied to a liability section in the policy model"
                else:
                    # A31: third-party loss not stated either way — never 'no liability claim'
                    state, reason, why, conf = "not_determined", "FACT_MISSING", "whether the loss involved third-party " \
                        "injury or damage is not stated", "low"
                    self.miss("whether the loss caused third-party injury or property damage (%s)" % v.label,
                              "claim form / survey report", "FACT_MISSING", [v.vid])
            elif d is not None and d.engaged == "true":
                state, reason, why, conf = "potentially_applicable", "WORDING_NOT_CHARACTERISED", "limit wording not characterised", "low"
            status = {"triggered": "resolved", "not_triggered": "resolved", "potentially_applicable": "requires_confirmation",
                      "not_determined": "unknown"}[state]
            if state == "triggered" and conf == "low":
                conf = "medium"
            scope = M.Scopes(section_scope=[v.sid] if v.sid else [], stage_scope=sorted(regime) if regime else [],
                             peril_scope=list(peril_scope), stage_boundary=sorted(bnd) if regime else [])
            out.append(M.SublimitDecision(
                vid=v.vid, state=state, reason_code=reason, why=why, limit_kind=kind, relationship=relationship,
                trigger=self._trigger_text(kind, v, regime_src, bool(bnd)), scope=scope, amount=v.amount, raw=v.raw,
                currency=v.currency,
                derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], rel, [reason], status, conf)))
        return out

    def _trigger_text(self, kind: str, v: M.Value, src: Optional[str], boundary: bool = False) -> str:
        base = {"conveyance": "loss while carried in a conveyance%s" % (" (%s)" % ", ".join(sorted(self._modes(v))) if self._modes(v) else ""),
                "location": "loss / accumulation at one location" + (
                    " (regime from the named clause; wording-dependent)" if src == "clause" else
                    " (its stated stage scope; the wording decides a boundary stage)" if src == "stated" and boundary else
                    " (its stated stage scope)" if src == "stated" else ""),
                "event": "each loss event", "item": "each item", "aggregate": "aggregate of losses", "person": "each person injured",
                "liability": "third-party liability", "expense_extension": "the extension's own circumstance",
                "time": "a time period", "other": "not characterised"}
        return base.get(kind, "not characterised")

    def _modes(self, v: M.Value) -> Set[str]:
        return {m for m, words in _entries("conveyance_modes").items() if has(v.label, words, negation=False)}

    def _limit_ruled_out(self, kind: str, peril_scope: List[Any], regime_src: Optional[str],
                         regime: Optional[Set[str]], boundary: Optional[Set[str]] = None) -> Optional[Tuple[str, str, str]]:
        """(reason, why, confidence) when the limit's OWN literal scope excludes this loss on a
        STATED claim fact; None when nothing rules it out (unknown is never 'outside'). A stated
        scope rules a stage out only when it lies beyond its boundary too (A23)."""
        x = self.x
        if peril_scope and x.perils and x.peril_state != "conflict" \
                and all(self.peril_fit(peril_scope, p) == "no" for p in x.perils):
            return "PERIL_NOT_TRIGGERED", "limit stated for %s only" % ", ".join(peril_scope), "high"
        if kind == "conveyance" and x.in_conveyance == "false":
            if x.stage:
                return "STAGE_NOT_TRIGGERED", "loss stage %s is not carriage" % x.stage, "high"
            return "STAGE_NOT_TRIGGERED", "the property was %s at the site, not in a conveyance" % x.position, "medium"
        if kind == "location" and x.in_conveyance == "true":
            return "LOCATION_NOT_TRIGGERED", "the loss occurred in a conveyance, not at a location", "high"
        if regime_src == "stated" and regime and self.stage_fit(regime | (boundary or set())) == "no":
            return "STAGE_NOT_TRIGGERED", "the loss stage lies outside the limit's stated stage scope", "high"
        return None

    def _conveyance(self, v: M.Value, d: Optional[_Sec]):
        x = self.x
        if x.in_conveyance == "true":
            lm = self._modes(v)
            if not lm:
                return "triggered", "TRIGGER_MET", "loss in a conveyance", "high", x.stage_ids
            if x.modes_state == "stated":
                if x.modes & lm:
                    return "triggered", "TRIGGER_MET", "loss in %s conveyance" % ", ".join(sorted(x.modes & lm)), "high", x.stage_ids
                return "not_triggered", "TRIGGER_NOT_MET", "conveyance %s, the limit is for %s" % (
                    ", ".join(sorted(x.modes)), ", ".join(sorted(lm))), "high", x.stage_ids
            if x.modes_state == "stage":
                if x.modes <= lm:
                    return "triggered", "TRIGGER_MET", "the transit stage allows only %s" % ", ".join(sorted(x.modes)), "medium", x.stage_ids
                if not x.modes & lm:
                    return "not_triggered", "TRIGGER_NOT_MET", "the transit stage excludes %s" % ", ".join(sorted(lm)), "medium", x.stage_ids
            self.miss("the conveyance by which the property was carried", "carrier documents (LR / GR / bill of lading)",
                      "FACT_MISSING", [v.vid])
            return "potentially_applicable", "FACT_MISSING", "the conveyance mode is not established", "medium", x.stage_ids
        if x.in_conveyance == "boundary":
            return "potentially_applicable", "FACT_MISSING", "loading / unloading: in or out of the conveyance is not established", \
                "medium", x.stage_ids
        # A25: not established either way — never 'not triggered'
        self.miss("whether the loss occurred in transit (in a conveyance)", "carrier documents / survey report", "FACT_MISSING",
                  [v.vid])
        return "potentially_applicable", "FACT_MISSING", "whether the loss occurred in a conveyance is not established", \
            "medium", x.stage_ids

    # ── warranties / conditions (presence != applicability != compliance) ──
    def warranties(self) -> List[M.WarrantyDecision]:
        x, out = self.x, []
        obs = set(_tx("observation_source_categories"))
        for pr in self.p.provisions:
            if pr.provision_type not in _tx("warranty_provision_types"):
                continue
            text = "%s %s" % (pr.title, pr.wording or "")
            spec = next((w for w in _tx("warranties") if has(text, w["signals"], negation=False)), None)
            cons = has(pr.wording or "", _tx("consequence_phrases"), negation=False)
            pol, cl, ev = [pr.pid], [], []
            reason, why, conf = "WORDING_NOT_CHARACTERISED", "warranty / condition not characterised", "low"
            applicable, compliance = "unknown", "unknown"
            sec_state = self.sec[pr.sid].engaged if pr.sid and pr.sid in self.sec else "true"
            if sec_state == "false":
                applicable, reason, why, conf = "false", "DIFFERENT_SECTION", "its section is not engaged", "high"
                pol.append(pr.sid)
            elif sec_state == "unknown":
                # A25: an OPEN section — whether its warranty bears on this loss is open too
                applicable, reason, why, conf = "unknown", "FACT_MISSING", "its section's response to the loss is open", "medium"
                pol.append(pr.sid)
            elif spec:
                stages = set(spec.get("stages", []))
                literal = spec.get("scope_basis", "literal") == "literal"
                fit = self.stage_fit(stages) if stages else "yes"
                where = "loss stage %s" % x.stage if x.stage else "the stated position of the property"
                if not stages:
                    applicable, reason, why, conf = "true", "TRIGGER_MET", "applies whatever the loss stage", "medium"
                elif fit == "yes":
                    applicable, reason, why = "true", "TRIGGER_MET", "%s is within its scope" % where
                    conf = "high" if literal else "medium"
                    cl += x.stage_ids + x.position_ids
                elif fit == "no" and literal:
                    applicable, reason, why, conf = "false", "STAGE_NOT_TRIGGERED", "%s is outside its scope" % where, "high"
                    cl += x.stage_ids + x.position_ids
                elif fit == "no":
                    # outside only the warranty's CATALOGUE scope: a candidate, never a definite 'not applicable'
                    applicable, reason, conf = "unknown", "WORDING_NOT_CHARACTERISED", "medium"
                    why = "%s is outside its typical scope (a candidate); its wording decides" % where
                    cl += x.stage_ids + x.position_ids
                else:
                    applicable, reason, why, conf = "unknown", "FACT_MISSING", "the loss stage is not established", "medium"
                if applicable != "false" and sec_state == "true":
                    related = [tt for tt in x.texts if (tt.attribute in spec.get("evidence_kinds", []))
                               or has(tt.text, spec["signals"], negation=False)]
                    bad = [tt for tt in related if has(tt.text, spec.get("noncompliance_phrases", []), negation=False)]
                    good = [tt for tt in related if has(tt.text, spec.get("compliance_phrases", []))]
                    if bad:
                        ev += [tt.fid for tt in bad]
                        self.note("NONCOMPLIANCE_CANDIDATE", [pr.pid] + ev, "claim evidence may indicate non-compliance with "
                                  "%s — recorded as a candidate; a breach is never inferred" % pr.title)
                    elif good and all(tt.category in obs or tt.status in ("observed", "documented", "confirmed") for tt in good):
                        compliance = "verified"
                        ev += [tt.fid for tt in good]
                    elif good:
                        ev += [tt.fid for tt in good]
                        self.note("CONFIRMATION_PENDING", [pr.pid] + ev, "compliance with %s is stated, not observed" % pr.title)
            cl += ev
            material = pr.provision_type in _tx("material_provision_types")
            if applicable == "true" and compliance == "unknown" and material:
                phrase = spec["phrase"] if spec else pr.provision_type.replace("_", " ")
                self.miss("compliance with the %s (%s)" % (phrase, pr.title), "survey observation of the insured's arrangements",
                          "FACT_MISSING", [pr.pid])
            status = "resolved" if applicable == "false" or compliance == "verified" else "unknown"
            out.append(M.WarrantyDecision(pid=pr.pid, present=True, applicable=applicable, compliance=compliance,
                                          consequence_known=cons, provision_type=pr.provision_type, reason_code=reason,
                                          why=why, evidence_ids=_uniq(ev),
                                          derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], reasons=[reason],
                                                         status=status, confidence=conf)))
        return out

    # ── excess engine ───────────────────────────────────────────────────────
    def _excess_scope(self, v: M.Value) -> List[dict]:
        """The excess's scope as ALTERNATIVES, each a conjunction of dimensions (A22): peril
        groups, literal stages + boundary stages (A23), item categories. A grounded scope /
        relation is the policy's own statement (one alternative); otherwise the label is read,
        its '/'-separated parts being alternatives ('AOG claims / maintenance claims')."""
        groups = _entries("peril_groups")
        base = dict(perils=set(), stated_perils=set(), stages=set(), boundary=set(), cats=set(), unread=[])
        if v.scopes:
            # a STATED peril scope names perils: read by kind (peril_fit), never as its umbrella groups (A39)
            base["stated_perils"] |= {p for p in v.scopes.peril_scope if _s(p)}
            base["stages"] |= {s for s in v.scopes.stage_scope if _s(s)}
            base["boundary"] |= {s for s in v.scopes.stage_boundary if _s(s)}
        for rid, r in self.relations(("deductible_for",), source=v.vid):
            # a P4 scope node names the scope in P4's own words ('stage:erection', 'peril:machinery_breakdown'):
            # it is read through the SAME literal / boundary and peril tables as the label it came from, so a
            # relation never loses a stage its label names nor answers a boundary (A23); a scope node no table
            # reads stays a question ('maybe'), never 'no'
            kind, _sep, name = r.target.partition(":")
            words = name.replace("_", " ")
            if kind == "stage":
                hits = [ent for ent in _tx("excess_stage_signals") if has(words, ent["signals"], negation=False)]
                for ent in hits:
                    base["stages"] |= set(ent["stages"])
                    base["boundary"] |= set(ent.get("boundary", []))
                if not hits:
                    if name in O.values("risk_stage"):
                        base["stages"].add(name)
                    else:
                        base["unread"].append(r.target)
            elif kind == "peril":
                hit = {g for ent in _tx("excess_peril_signals") if has(words, ent["signals"], negation=False) for g in ent["groups"]}
                if name in groups:                       # a claim-peril term: a stated peril, read by kind
                    base["stated_perils"].add(name)
                elif hit:
                    base["perils"] |= hit
                else:
                    base["unread"].append(r.target)
        base["boundary"] -= base["stages"]
        if base["perils"] or base["stated_perils"] or base["stages"] or base["unread"]:
            return [base]
        text = str(v.label or "")
        for sep in _tx("scope_alternative_separators"):
            text = text.replace(sep, "\x1f")
        mk = _entries("excess_condition_markers")
        alts = []
        for seg in text.split("\x1f"):
            a = dict(perils=set(), stated_perils=set(), stages=set(), boundary=set(), cats=set(), unread=[])
            for ent in _tx("excess_peril_signals"):
                for p, i, words in find(seg, ent["signals"], negation=False):
                    n = len(_norm(p).split())
                    after = words[i + n:i + n + 3]
                    before = " ".join(words[max(0, i - 4):i])
                    if any(w in mk["after"] for w in after) or any(before.endswith(_norm(b)) for b in mk["before"]):
                        a["perils"] |= set(ent["groups"])
            for ent in _tx("excess_stage_signals"):
                if has(seg, ent["signals"], negation=False):
                    a["stages"] |= set(ent["stages"])
                    a["boundary"] |= set(ent.get("boundary", []))
            for c, words in _entries("property_category_signals").items():
                if has(seg, words, negation=False):
                    a["cats"].add(c)
            a["boundary"] -= a["stages"]
            if a["perils"] or a["stages"] or a["cats"]:
                alts.append(a)
        return alts or [base]

    def _alt_match(self, a: dict) -> dict:
        """One alternative: every stated dimension must match (conjunction, A22)."""
        x = self.x
        dims: Dict[str, str] = {}
        said = []
        j = lambda xs: ", ".join(sorted(xs)) or "not established"      # noqa: E731
        if a["perils"] or a["stated_perils"]:
            pgr = _entries("peril_groups")
            if x.peril_state in ("unknown", "conflict") or not x.perils:
                dims["peril"] = "maybe"
            else:
                # per loss peril: a named GROUP reaches the perils belonging to it; a STATED peril reaches a
                # peril of its kind (peril_fit, A39); every peril in -> yes, every peril out -> no, else maybe
                per = []
                for p in x.perils:
                    g, poss = set(pgr.get(p, {}).get("direct", [])), set(pgr.get(p, {}).get("possible", []))
                    f = ("yes" if g & a["perils"] else "maybe" if poss & a["perils"] else "no") if a["perils"] else "no"
                    if a["stated_perils"] and f != "yes":
                        sf = self.peril_fit(a["stated_perils"], p)
                        f = sf if sf == "yes" or sf == "maybe" else f
                    per.append(f)
                dims["peril"] = "yes" if all(f == "yes" for f in per) else "no" if all(f == "no" for f in per) else "maybe"
            said.append("scoped to %s; the loss peril is %s%s" % (j(a["perils"] | a["stated_perils"]), j(x.direct),
                                                                  " (not settled)" if dims["peril"] == "maybe" else ""))
        if a["unread"]:
            # a scope the policy states that no phrase table reads: its wording decides — never 'no' (A37)
            dims["scope"] = "maybe"
            said.append("a stated scope no table reads (%s): its wording decides" % ", ".join(a["unread"]))
        if a["stages"] or a["boundary"]:
            dims["stage"] = self.stage_dim(a["stages"], a["boundary"])
            said.append("scoped to the %s stage%s; the loss stage is %s" % (
                j(a["stages"]), " (its wording decides %s)" % j(a["boundary"]) if a["boundary"] else "",
                x.stage or ("placed %s" % x.position if x.position else "not established")))
        if a["cats"]:
            # conjunctive across the damaged items too (A29): 'yes' only when EVERY damaged item is
            # within the scope, 'no' only when every item is categorised and none is; else open
            sub_cats = {c for s in x.subjects for c in s.categories}
            inside = [bool(set(s.categories) & a["cats"]) for s in x.subjects if s.categories]
            known = bool(x.subjects) and len(inside) == len(x.subjects)
            dims["item"] = "yes" if known and all(inside) else "no" if known and not any(inside) else "maybe"
            said.append("scoped to %s; the damaged items are %s%s" % (
                j(a["cats"]), j(sub_cats), " (the loss spans items inside and outside that scope)"
                if known and any(inside) and not all(inside) else ""))
        vals = list(dims.values())
        overall = "no" if "no" in vals else "maybe" if "maybe" in vals else "yes"
        width = len(a["stages"]) if a["stages"] else (len(a["cats"]) if a["cats"] else 999)
        rank = (0 if (a["perils"] or a["stated_perils"]) else 1 if (a["stages"] or a["cats"]) else 2, width)
        return dict(overall=overall, dims=dims, rank=rank, alt=a,
                    why="; ".join(said) or "a general excess (no peril, stage or item scope)")

    def _excess_match(self, alts: List[dict]) -> dict:
        """Across alternatives (disjunction): the first matching one decides."""
        ms = [self._alt_match(a) for a in alts]
        for want in ("yes", "maybe", "no"):
            hit = [m for m in ms if m["overall"] == want]
            if hit:
                return min(hit, key=lambda m: m["rank"])
        return ms[0]

    def excess_for(self, sid: Optional[str], pool: List[M.Value]) -> M.ExcessDecision:
        x = self.x
        if not pool:
            return M.ExcessDecision(status="none", sid=sid, reason_code="TRIGGER_NOT_MET",
                                    why="no excess provision for the engaged section",
                                    derivation=_tr("rule", [sid] if sid else [], ["claim"], reasons=["TRIGGER_NOT_MET"],
                                                   status="resolved", confidence="high"))
        scored = []
        for v in pool:
            m = self._excess_match(self._excess_scope(v))
            scored.append(dict(v=v, **m))
        cand = sorted([s for s in scored if s["overall"] in ("yes", "maybe")], key=lambda s: s["rank"])
        rejected = []
        for s in scored:
            if s["overall"] == "no":
                dim = next(k for k in ("peril", "stage", "item") if s["dims"].get(k) == "no")
                code = {"peril": "PERIL_NOT_TRIGGERED", "stage": "STAGE_NOT_TRIGGERED", "item": "NOT_INSURED_SUBJECT"}[dim]
                rejected.append(M.Rejection(ref=s["v"].vid, reason_code=code, why=s["why"]))
        cl = x.peril_ids + x.stage_ids + x.position_ids + [s.ref for s in x.subjects]
        pol = [s["v"].vid for s in scored] + ([sid] if sid else [])
        if not cand:
            return M.ExcessDecision(status="not_determined", sid=sid, reason_code="TRIGGER_NOT_MET", rejected=rejected,
                                    why="no excess provision matches the loss",
                                    derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], reasons=["TRIGGER_NOT_MET"],
                                                   status="unknown", confidence="medium"))
        ids = [s["v"].vid for s in cand]
        yes = [s for s in cand if s["overall"] == "yes"]
        if not yes:
            q = self._excess_question(cand)
            if len(cand) == 1:
                # one provision that MAY apply: its scope is the question — never applied as if settled (A23)
                self.miss(q, "the policy wording / project records", "FACT_MISSING", ids)
                return M.ExcessDecision(status="not_determined", sid=sid, candidates=ids, missing_fact=q, reason_code="FACT_MISSING",
                                        why="the only excess that may apply; %s" % cand[0]["why"], rejected=rejected,
                                        derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], reasons=["FACT_MISSING"],
                                                       status="requires_confirmation", confidence="medium", missing=[q]))
            return self._excess_rc(sid, ids, q, pol, cl, rejected)
        best = yes[0]
        # a provision at least as specific as the best one that only MAY apply decides nothing yet
        blockers = [s for s in cand if s["overall"] == "maybe" and s["rank"] <= best["rank"]]
        if blockers:
            opts = sorted(blockers + [best], key=lambda s: s["rank"])
            return self._excess_rc(sid, [s["v"].vid for s in opts], self._excess_question(blockers), pol, cl, rejected)
        ties = [s for s in yes[1:] if s["rank"] == best["rank"]]
        if ties:
            return self._excess_rc(sid, [s["v"].vid for s in [best] + ties], "which excess provision governs", pol, cl, rejected)
        sel, conf = best, "high"
        peril_specific = bool(best["alt"]["perils"] or best["alt"]["stated_perils"])
        reason = "SPECIFIC_PERIL_OVERRIDES" if peril_specific and len(cand) > 1 else "TRIGGER_MET"
        why = "the %s provision is specific to the loss peril" % best["v"].label if peril_specific \
            else "the most specific excess whose condition the loss meets"
        rejected += [M.Rejection(ref=s["v"].vid, reason_code="SPECIFIC_PERIL_OVERRIDES" if peril_specific else "MORE_SPECIFIC_GOVERNS",
                                 why="overridden by the peril-specific excess" if peril_specific
                                 else "a more specific excess provision governs") for s in cand if s is not best]
        v = sel["v"]
        comp = self.compute(v)
        for ref in self.p.references:
            if ref.from_ == v.vid and ref.resolution_status in ("missing", "unresolved"):
                target = re.sub(r"(?i)^\s*as\s+per\s+", "", ref.text).strip()
                self.miss("%s wording" % target, "the memorandum / document the policy refers to", "REFERENCE_UNRESOLVED", [v.vid])
                conf = _worst(conf, "medium")
        return M.ExcessDecision(status="selected", vid=v.vid, sid=sid, candidates=ids, reason_code=reason, why=why,
                                computation=comp, rejected=rejected,
                                derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], reasons=[reason],
                                               status="resolved" if conf != "low" else "requires_confirmation",
                                               confidence=conf))

    def _excess_question(self, opts: List[dict]) -> str:
        """The fact that settles a choice among excess provisions whose scope only MAY match."""
        x = self.x
        for s in sorted(opts, key=lambda s: s["rank"]):
            if s["dims"].get("stage") == "maybe":
                if x.stage:
                    return "whether the %s provision extends to the %s stage (its wording)" % (s["v"].label, x.stage)
                qs = _entries("stage_questions")
                for st in O.values("risk_stage"):
                    if st in s["alt"]["stages"] and st in qs:
                        return qs[st]
                return "the risk stage on the loss date"
            if s["dims"].get("peril") == "maybe":
                return "the loss cause (a peril-specific excess may apply)"
            if s["dims"].get("item") == "maybe":
                if x.subjects and all(sb.categories for sb in x.subjects):
                    return "whether the %s provision applies to a loss spanning items inside and outside its scope " \
                           "(its wording)" % s["v"].label
                return "which item was damaged (an item-specific excess may apply)"
            if s["dims"].get("scope") == "maybe":
                return "the scope the %s provision states (%s) — its wording" % (s["v"].label, ", ".join(s["alt"]["unread"]))
        return "which excess provision governs"

    def _excess_rc(self, sid, ids, missing, pol, cl, rejected) -> M.ExcessDecision:
        self.miss(missing, "project records / survey findings / the policy wording", "FACT_MISSING", _uniq(ids))
        return M.ExcessDecision(status="requires_confirmation", sid=sid, candidates=_uniq(ids), missing_fact=missing,
                                reason_code="FACT_MISSING", why="the governing excess depends on: %s" % missing,
                                rejected=rejected,
                                derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], reasons=["FACT_MISSING"],
                                               status="requires_confirmation", confidence="medium", missing=[missing]))

    def _base_kind(self, text: Optional[str]) -> Optional[str]:
        t = re.sub(r"^(?:the|a|an) ", "", _norm(text))
        best = None
        for kind, phrases in _entries("formula_bases").items():
            for p in phrases:
                pn = _norm(p)
                if t == pn or t.startswith(pn + " "):
                    if best is None or len(pn) > best[1]:
                        best = (kind, len(pn))
        return best[0] if best else None

    def _binding(self, v: M.Value, want: Optional[str] = None) -> Tuple[Optional[N.Binding], List[str]]:
        """A grounded policy amount as a formula binding; converted only by a rate the policy states."""
        if v.amount is None or v.currency is None or v.currency.status != "explicit" or not self.grounded(v):
            return None, []
        amt, code, notes = N._fmt(N._dec(repr(v.amount) if isinstance(v.amount, float) else str(v.amount))), v.currency.code, []
        if want and code != want and v.exchange_rate and v.exchange_rate.from_code == code and v.exchange_rate.to_code == want:
            amt = N._fmt(N._dec(str(v.amount)) * N._dec(str(v.exchange_rate.rate)))
            code = want
            notes.append("converted at the stated rate %s %s/%s" % (v.exchange_rate.rate, want, v.currency.code))
        return N.Binding(normalized=amt, currency_code=code, grounding=(v.origin.grounding if v.origin and v.origin.grounding
                                                                         else "verified")), notes

    def compute(self, v: M.Value, depth: int = 0) -> M.ExcessComputation:
        raw = v.raw or ""
        if v.limit_type == "time":
            return M.ExcessComputation(status="resolved", limit_type="time", result=raw or None,
                                       derivation=_tr("direct", [v.vid], status="resolved", confidence="high"))
        if v.value_state == "declared_zero":
            return M.ExcessComputation(status="resolved", limit_type=v.limit_type, operator="amount", result="0",
                                       result_currency=v.currency.code if v.currency.status == "explicit" else None,
                                       derivation=_tr("direct", [v.vid], status="resolved", confidence="high"))
        forms = N.scan_formulas(raw)
        f = forms[0] if forms else None
        if f is None:
            nums = [n for n in N.scan_numbers(raw, whole=True) if n.kind in ("amount", "number") and n.normalized]
            if len(nums) != 1:
                return M.ExcessComputation(status="unresolved", limit_type=v.limit_type, reason_code="FORMULA_BASE_UNRESOLVED",
                                           derivation=_tr("rule", [v.vid], reasons=["FORMULA_BASE_UNRESOLVED"],
                                                          status="unknown", confidence="low"))
            n = nums[0]
            code = n.currency_code or (v.currency.code if v.currency.status == "explicit" else None)
            if not code:
                return M.ExcessComputation(status="unresolved", limit_type=v.limit_type, operator="amount",
                                           reason_code="CURRENCY_UNGROUNDED",
                                           derivation=_tr("rule", [v.vid], reasons=["CURRENCY_UNGROUNDED"],
                                                          status="unknown", confidence="low"))
            return M.ExcessComputation(status="resolved", limit_type=v.limit_type, operator="amount", result=n.normalized,
                                       result_currency=code,
                                       derivation=_tr("arithmetic", [v.vid], status="resolved", confidence="high"))
        comp = M.ExcessComputation(status="unresolved", limit_type=v.limit_type, operator=f.operator, percentage=f.percentage,
                                   multiplier=f.multiplier, base_ref=f.base_ref,
                                   minimum=f.minimum_amount.raw if f.minimum_amount else f.minimum_ref,
                                   maximum=f.maximum_amount.raw if f.maximum_amount else f.maximum_ref)
        pol, notes, why = [v.vid], [], []
        target_cur = next((n.currency_code for n in (f.minimum_amount, f.maximum_amount) if n and n.currency_code), None)
        bindings: Dict[str, Any] = {}
        claim_base = False
        if f.base_ref:
            kind = self._base_kind(f.base_ref)
            bv = None
            if kind in ("claim", "consignment"):
                claim_base = True
            elif kind == "sum_insured":
                op = [m for m in self.maps if m.status in ("item_matched", "subject_matched", "section_matched")]
                if len({m.vids[0] for m in op}) == 1:
                    bv = self.vals[op[0].vids[0]]
            elif kind == "total_sum_insured":
                tots = [p for p in self.p.values if p.value_concept == "policy_si" and self.total_like(p)
                        and (p.sid is None or self.sec.get(p.sid) and self.sec[p.sid].engaged == "true")]
                if len(tots) == 1:
                    bv = tots[0]
            if bv is not None:
                b, nts = self._binding(bv, target_cur)
                if b is not None:
                    bindings[f.base_ref] = b
                    comp.base_vid = bv.vid
                    pol.append(bv.vid)
                    notes += nts
        for ref in self.p.references:
            if ref.from_ != v.vid or ref.resolution_status != "resolved" or not ref.target_id or ref.target_id not in self.vals:
                continue
            tgt = self.vals[ref.target_id]
            for slot in ("minimum_ref", "maximum_ref", "base_ref"):
                txt = getattr(f, slot)
                if not txt or not (_norm(txt) in _norm(ref.text) or _norm(ref.text) in _norm(txt)):
                    continue
                if tgt.value_concept == "deductible" and depth < 3:
                    sub = self.compute(tgt, depth + 1)
                    if sub.result is not None and sub.result_currency:
                        bindings[txt] = N.Binding(normalized=sub.result, currency_code=sub.result_currency, grounding="verified")
                else:
                    b, nts = self._binding(tgt, target_cur)
                    if b is not None:
                        bindings[txt] = b
                        notes += nts
                pol.append(tgt.vid)
                if slot == "minimum_ref":
                    comp.minimum_vid = tgt.vid
                elif slot == "maximum_ref":
                    comp.maximum_vid = tgt.vid
        g = N.evaluate_formula(f, bindings)
        if g.result is not None:
            comp.status, comp.result, comp.result_currency = "resolved", g.result, g.result_currency
            comp.derivation = _tr("arithmetic", pol, relation_ids=[], status="resolved", confidence="high",
                                  reasons=[], notes=notes)
            return comp
        code = g.reason_code or "FORMULA_BASE_UNRESOLVED"
        comp.status, comp.reason_code = (g.resolution_status if g.resolution_status in ("ambiguous", "unresolved") else "unresolved"), code
        gaps = []
        if claim_base:
            # the base is a claim-side figure: a genuine missing dependency (declared) + why (a note), A28.
            # WHICH claim amount it means is open question C7 — never presumed (A36)
            gaps.append("the claim amount the base '%s' means (claimed, assessed or adjusted — its wording decides) "
                        "and its figure" % f.base_ref)
            self.miss(gaps[0], "the policy wording / the loss assessment", "FORMULA_BASE_UNRESOLVED", [v.vid])
            why.append("the base is a claim-side amount: no policy figure, and which claim amount the wording means is open")
        comp.derivation = _tr("rule", pol, reasons=[code], status="unknown", confidence="low", missing=gaps, notes=why + notes)
        return comp

    def excesses(self) -> Tuple[Optional[M.ExcessDecision], List[M.ExcessDecision]]:
        live = [s for s in self.p.sections if self.sec[s.sid].engaged == "true" and self.sec[s.sid].role != "extension"]
        out = []
        for sec in live:
            pool = [v for v in self.p.values if v.value_concept == "deductible" and
                    (v.sid == sec.sid or (v.sid is None and self.sec[sec.sid].role == "primary"))]
            out.append(self.excess_for(sec.sid, pool))
        # negative reasoning: the excess of a section this loss does NOT engage is named with its reason
        # (an open section's excess is not rejected — its response is still undecided)
        outside = []
        for v in self.p.values:
            d = self.sec.get(v.sid) if v.sid else None
            if v.value_concept == "deductible" and d is not None and d.engaged == "false":
                outside.append(M.Rejection(ref=v.vid, reason_code=d.reason if d.reason != "TRIGGER_MET" else "DIFFERENT_SECTION",
                                           why="its section is not engaged: %s" % (d.why or d.reason)))
        if not out:
            opn = [s for s in self.p.sections if self.sec[s.sid].engaged == "unknown" and self.sec[s.sid].role != "extension"]
            if opn:
                # A25: a section whose response is open still carries its excess — what WOULD apply, not settled
                cond = [self.excess_for(s.sid, [v for v in self.p.values if v.value_concept == "deductible" and
                                                (v.sid == s.sid or (v.sid is None and self.sec[s.sid].role == "primary"))])
                        for s in opn]
                cands = _uniq([c for e in cond for c in (e.candidates or ([e.vid] if e.vid else []))])
                return M.ExcessDecision(status="not_determined", reason_code="FACT_MISSING", candidates=cands, rejected=outside,
                                        why="the response of %s is open; its excess applies only if it responds" %
                                            ", ".join(s.sid for s in opn),
                                        derivation=_tr("rule", [s.sid for s in opn] + cands, ["claim"], reasons=["FACT_MISSING"],
                                                       status="unknown", confidence="low")), []
            return M.ExcessDecision(status="none", reason_code="TRIGGER_NOT_MET", why="no section is engaged", rejected=outside,
                                    derivation=_tr("rule", list(self.secs), ["claim"],
                                                   reasons=["TRIGGER_NOT_MET"], status="resolved", confidence="high")), []
        primary = [e for e, s in zip(out, live) if self.sec[s.sid].role == "primary"]
        top = out[0] if len(out) == 1 else primary[0] if len(primary) == 1 else None
        if top is not None:
            top.rejected = top.rejected + outside
            return top, out
        return M.ExcessDecision(status="not_determined", reason_code="SEVERAL_SECTIONS", rejected=outside,
                                why="each engaged section carries its own excess (see excesses)",
                                derivation=_tr("rule", [s.sid for s in live], ["claim"], reasons=["SEVERAL_SECTIONS"],
                                               status="unknown", confidence="medium")), out

    # ── valuation basis / participation ─────────────────────────────────────
    def valuation(self, ov: M.OperativeValue) -> M.ValuationDecision:
        vb: List[Any] = []
        cb: List[Any] = []
        src: List[str] = []
        for vid in ov.vids:
            v = self.vals.get(vid)
            if not v:
                continue
            if v.valuation_basis is not None:
                vb.append(v.valuation_basis)
                src.append(vid)
            if v.coverage_basis is not None:
                cb.append(v.coverage_basis)
                src.append(vid)
            sec = self.secs.get(v.sid) if v.sid else None
            if sec and sec.coverage_basis:
                cb += list(sec.coverage_basis)
                src.append(sec.sid)
        live = {s for s, d in self.sec.items() if d.engaged == "true"}
        for pr in self.p.provisions:
            if pr.provision_type in _tx("valuation_provision_types") and (pr.sid is None or pr.sid in live):
                for term, words in _entries("valuation_signals").items():
                    if has("%s %s" % (pr.title, pr.wording or ""), words, negation=False):
                        vb.append(term)
                        src.append(pr.pid)
        vb, cb = _uniq(vb), _uniq(cb)
        if not vb and not cb:
            return M.ValuationDecision(status="unknown", reason_code="FACT_MISSING",
                                       why="the policy states no valuation / settlement basis for the mapped interest")
        status = "resolved" if len(vb) <= 1 and len(cb) <= 1 else "ambiguous"
        return M.ValuationDecision(status=status, valuation_basis=vb, coverage_basis=cb, sources=_uniq(src),
                                   reason_code="BASIS_STATED" if status == "resolved" else "WORDING_AMBIGUOUS",
                                   why="as the policy states it; no assessed loss is computed here")

    def participation(self) -> Optional[M.Participation]:
        ci = self.p.core.co_insurance if self.p.core else None
        if not ci or not ci.shares:
            return None
        return M.Participation(risk_basis=ci.risk_basis, shares=list(ci.shares), reason_code="SHARE_NOT_SI",
                               why="the insured value is stated for 100% risk; an insurer's share never reduces it")

    # ── roles (negative reasoning for every value) ──────────────────────────
    def roles(self, ov: M.OperativeValue, unconfirmed: bool) -> List[M.RoleAssignment]:
        x, out = self.x, []
        matched = {v for m in self.maps if m.status in ("item_matched", "subject_matched", "section_matched") for v in m.vids}
        resolved = set() if unconfirmed or ov.status == "none" else matched
        cands = dict(self.candidates)
        if unconfirmed:
            for v in matched | set(ov.vids):
                cands[v] = "OPERATIVE_POLICY_UNCONFIRMED"
        physical = any(x.occurred.get(i) == "true" for i in ("material_damage", "money"))
        for v in self.p.values:
            pol, rel = [v.vid], []
            if v.vid in resolved:
                role, code, why = "operative_primary", "MEASURES_DAMAGED_INTEREST", "measures the damaged interest"
            elif v.vid in cands:
                role, code, why = "operative_primary_candidate", cands[v.vid], "a candidate; the operative value is not settled"
            elif v.vid in self.parents:
                role, code = "parent_limit", "PARENT_LIMIT"
                why = "broader value containing %s (retained separately)" % ", ".join(self.parents[v.vid])
                rel = list(self.parent_ev.get(v.vid, ("", []))[1])
            elif v.value_concept == "si_component":
                role, code, why = "component", "SI_COMPONENT", "a component of a declared insured value"
                rel = [rid for rid, r in self.relations(("component_of",), source=v.vid)]
            elif v.value_concept == "sublimit":
                role, code, why = "limit", "SUBLIMIT_NOT_PRIMARY_SI", "a narrower cap in a circumstance, never the insured value"
            elif v.value_concept == "liability_limit":
                d = self.sec.get(v.sid) if v.sid else None
                if d is not None and d.engaged == "true" and d.role == "liability":
                    role, code, why = "limit", "TRIGGER_MET", "the governing limit of the engaged liability section"
                else:
                    role, code = "competitor", "LIABILITY_NOT_MD" if physical else "DIFFERENT_INTEREST"
                    why = "third-party liability limit, not an insured property value"
            elif v.value_concept == "addon_limit":
                role, code, why = "competitor", "ADDON_NOT_PRIMARY_SI", "an extension / expense allowance, never the insured value"
            elif v.value_concept == "deductible":
                role, code, why = "competitor", "DEDUCTIBLE_NOT_SI", "retained by the insured, never an insured value"
            elif v.value_concept == "premium_tax":
                role, code, why = "competitor", "PREMIUM_NOT_SI", "premium / tax, never an insured value"
            elif v.value_concept in ("invoice_value", "replacement_value", "market_value", "claim_value", "assessed_value"):
                role, code, why = "competitor", "CLAIM_VALUE_NOT_POLICY", "a %s figure, never a policy value" % v.value_concept
            elif v.value_concept == "cover_indicator":
                continue
            elif v.value_concept == "unknown":
                role, code, why = "competitor", "VALUE_CONCEPT_UNKNOWN", "what the amount represents is not established"
            elif v.vid in self.lost:
                role = "competitor"
                code, why, rel = self.lost[v.vid]
            else:
                d = self.sec.get(v.sid) if v.sid else None
                role = "competitor"
                if d is not None and d.engaged == "unknown":
                    code = d.reason if d.reason not in ("TRIGGER_MET",) else "FACT_MISSING"
                    why = "its section's response to the loss is open: %s" % (d.why or d.reason)
                    pol.append(v.sid)
                elif d is not None and d.engaged != "true":
                    code = d.reason if d.reason not in ("TRIGGER_MET",) else "DIFFERENT_SECTION"
                    why = "its section is not engaged: %s" % (d.why or d.reason)
                    pol.append(v.sid)
                elif v.sid is None:
                    # A87: no section is not a DIFFERENT section. A value in an unproven P4 effect relation is that
                    # conflict, never ranked away; otherwise its section is simply not established
                    rel = [rid for rid, r in self.relations(_EFFECT_TYPES, source=v.vid) +
                           self.relations(_EFFECT_TYPES, target=v.vid)
                           if not (r.strength == "strong" and r.status == "established")]
                    if rel:
                        code = "SI_CONFLICT"
                        why = "its relation to %s is not proven — both values kept, never latest-wins" % ", ".join(
                            sorted({x for rid, r in self.rels if rid in rel for x in (r.source, r.target)} - {v.vid}))
                    else:
                        code, why = "FACT_MISSING", "its section is not established (a different section is not proven)"
                elif ov.status == "none" and d is not None and d.role == "consequential":
                    code, why = d.reason, d.why
                elif v.value_state in _NOT_INSURED:
                    code, why = "NOT_INSURED_SUBJECT", "declared %s" % v.value_state.replace("_", " ")
                else:
                    fams = self.subj_of_value(v)[0]
                    code = "NOT_INSURED_SUBJECT"
                    why = "measures %s, not the damaged subject" % (", ".join(fams) or v.label)
            status = "resolved" if role != "operative_primary_candidate" and code != "SI_CONFLICT" \
                else "requires_confirmation"
            conf = self.parent_ev.get(v.vid, ("high", []))[0] if role == "parent_limit" else \
                "high" if status == "resolved" else "medium"
            out.append(M.RoleAssignment(vid=v.vid, role=role, reason_code=code, why=why,
                                        derivation=_tr("rule", pol, [s.ref for s in x.subjects] or ["claim"], rel, [code],
                                                       status, conf)))
        return out

    # ── run ─────────────────────────────────────────────────────────────────
    def run(self) -> M.Derivation:
        x = self.x
        position, vreason, vwhy = self.validity()
        self.sections()
        self._map_sections()
        # referenced wording that is not in the model, of a section that is (or may be) engaged
        for pr in self.p.provisions:
            if pr.wording_status == "referenced_unavailable" and pr.provision_type != "exclusion" \
                    and (pr.sid is None or (pr.sid in self.sec and self.sec[pr.sid].engaged in ("true", "unknown"))):
                self.miss("%s wording" % pr.title, "the referenced document", "REFERENCE_UNRESOLVED", [pr.pid])
        excl = self.exclusions()
        self._map_exclusions(excl)
        ov, op_conf = self.operative()
        unconfirmed = position in ("after_expiry", "before_inception")
        if unconfirmed and ov.status in ("resolved", "resolved_per_subject"):
            ov = M.OperativeValue(status="requires_confirmation", vids=list(ov.vids), reason_code="OPERATIVE_POLICY_UNCONFIRMED",
                                  why="the supplied policy is not in force on the loss date (%s)" % position.replace("_", " "),
                                  missing_fact="policy in force on %s" % _dmy(x.loss_dates[0]),
                                  derivation=_tr("claim_policy_derivation", list(ov.vids), x.loss_ids,
                                                 reasons=["OPERATIVE_POLICY_UNCONFIRMED"], status="requires_confirmation",
                                                 confidence="medium"))
            self.miss("policy in force on %s" % _dmy(x.loss_dates[0]), "renewal / current policy schedule",
                      "OPERATIVE_POLICY_UNCONFIRMED", x.loss_ids)
            op_conf = "medium"
        if position == "in_break" and ov.status in ("resolved", "resolved_per_subject"):
            for v in ov.vids:
                self.lost[v] = ("POLICY_PERIOD_MISMATCH", "the loss falls in a break period the policy does not cover", [])
            ov = M.OperativeValue(status="none", vids=[], reason_code="POLICY_PERIOD_MISMATCH",
                                  why="the loss falls in a break period the policy does not cover",
                                  derivation=_tr("claim_policy_derivation", list(self.lost), x.loss_ids,
                                                 reasons=["POLICY_PERIOD_MISMATCH"], status="resolved", confidence="high"))
        ov, op_conf = self._map_operative(ov, op_conf)
        addons = self.addons()
        self._map_addons(addons)
        limits = self.limits(ov, {a.pid: a for a in addons})
        self._map_limits(limits)
        warr = self.warranties()
        self._map_warranties(warr)
        excess, excesses = self.excesses()
        self._map_excess([e for e in [excess] + list(excesses) if e is not None])
        if self.mp_open:
            self.note("MAPPING_INCOMPLETE", self.mp_open[:40],
                      "%d mapping-dependent conclusion(s) held back from automatic printing: the claim-to-policy mapping "
                      "is incomplete or open for them (confirmable by the surveyor)" % len(self.mp_open))
        roles = self.roles(ov, unconfirmed)
        val = self.valuation(ov)

        # coverage (per section, then overall) — coverage is never admissibility. The claim-level
        # status is a CONJUNCTION over the claim's parts (A34), combined by `combine` (C10): one covered
        # section never stands for a part another section excludes, nor for a part only an open section
        # may carry; parts with DIFFERENT definite results are a known mixture ('mixed'), never
        # 'requires_confirmation' merely because they differ; an open part keeps the whole open
        live = [d for d in self.sec.values() if d.engaged == "true" and d.role != "extension"]
        oparts = self.open_parts() if live else []
        xparts = self.outside_parts() if live else []
        for sid, q in oparts:
            if q:
                self.miss(q[0], q[1], self.sec[sid].reason, [sid])
        known = [(d.sid, d.coverage) for d in live if d.coverage and d.coverage not in _OPEN_RESULTS] + \
            [("%s (%s)" % (k.replace("_", " "), "; ".join("%s: %s" % (s, self.sec[s].why or self.sec[s].reason) for s in sids)),
              "not_granted") for k, sids in xparts]
        if len({r for _, r in known}) > 1:
            self.note("SEVERAL_SECTIONS", [d.sid for d in live if d.coverage and d.coverage not in _OPEN_RESULTS]
                      + [s for _, sids in xparts for s in sids],
                      "the claim's parts have different known results — %s: a known mixture, neither wholly one nor the "
                      "other (each part keeps its own result)" % "; ".join(
                          "%s: %s" % (r.replace("_", " "), ", ".join(p for p, rr in known if rr == r))
                          for r in _uniq(r for _, r in known)))
        if position in ("after_expiry", "before_inception"):
            coverage = "requires_confirmation"
        elif position == "in_break":
            coverage = "not_granted"
        elif live:
            coverage = combine([d.coverage for d in live if d.coverage] + ["requires_confirmation"] * len(oparts)
                               + ["not_granted"] * len(xparts))
        elif any(d.engaged == "unknown" for d in self.sec.values()):
            coverage = "requires_confirmation"
        elif self.p.sections:
            coverage = "not_granted"
        else:
            coverage = "not_determined"

        # admissibility inputs
        adm: List[M.AdmissibilityInput] = []

        def put(check, outcome, code=None, why=None, ids=()):
            adm.append(M.AdmissibilityInput(check=check, outcome=outcome, reason_code=code, why=why if code else None,
                                            ids=_uniq(ids)))

        if position in ("in_period", "in_extension"):
            put("policy_period", "ok", None, vwhy)
        elif position == "in_break":
            put("policy_period", "fails", "POLICY_PERIOD_MISMATCH", vwhy)
        elif position in ("after_expiry", "before_inception"):
            put("policy_period", "requires_confirmation", "OPERATIVE_POLICY_UNCONFIRMED", vwhy)
        elif position == "not_supplied":
            # an input missing from the model is open, never 'ok': admissibility is not concluded past it (A38)
            put("policy_period", "not_supplied")
            self.miss("the policy period (whether the policy was in force on the date of loss)", "the policy schedule",
                      "FACT_MISSING", ["state"])
        else:
            put("policy_period", "requires_confirmation", vreason, vwhy)
        if x.loss_status == "known":
            put("loss_date", "ok", None, None, x.loss_ids)
        else:
            put("loss_date", "requires_confirmation", {"missing": "LOSS_DATE_MISSING", "conflict": "DATE_CONFLICT"}.get(
                x.loss_status, "DATE_PARSE_AMBIGUOUS"),
                "the loss date is %s" % x.loss_status, x.loss_ids)
            self.miss("date of loss", "claim form / intimation / survey report", "LOSS_DATE_MISSING", x.loss_ids)
        cov_out = {"covered": "ok", "not_granted": "fails", "excluded": "fails",
                   "requires_confirmation": "requires_confirmation"}.get(coverage, "not_determined")
        if coverage == "mixed":
            # a mixture with a covered part is met for that part only; one of uncovered parts only (excluded +
            # not granted) fails every part
            cov_out = "mixed" if any(d.coverage == "covered" for d in live) else "fails"
        put("coverage", cov_out, None if cov_out == "ok" else "NOT_GRANTED" if coverage == "not_granted" else "WORDING_AMBIGUOUS"
            if coverage == "requires_confirmation" else "SEVERAL_SECTIONS" if coverage == "mixed" else None,
            "coverage status %s" % coverage)
        claimed = sorted(k for k, v in x.claimed.items() if v == "true")
        uncarried = [k for k in claimed if not any(d.engaged == "true" and d.role != "extension"
                                                   and self.carries(self.secs[sid].interest, k) for sid, d in self.sec.items())]
        decided_out = {k for k, _ in xparts}
        open_claimed = [k for k in uncarried if k not in decided_out]
        if live and open_claimed:
            # A34: a claimed interest no engaged section carries is never hidden behind another one
            why = "the insured claims %s; no engaged section carries it" % ", ".join(open_claimed).replace("_", " ")
            put("claimed_interest", "requires_confirmation", "SEVERAL_SECTIONS", why, [i for k in open_claimed
                                                                                    for i in x.interest_ids.get(k, [])])
            self.note("SEVERAL_SECTIONS", [i for k in open_claimed for i in x.interest_ids.get(k, [])] or ["claim"], why)
        elif live and uncarried:
            # C10: every claimed interest is DECIDED — some carried, the others definitively not (a known mixture)
            why = "the insured claims %s; every section carrying it is definitively not engaged, other parts of the claim " \
                  "are carried" % ", ".join(uncarried).replace("_", " ")
            put("claimed_interest", "mixed", "SEVERAL_SECTIONS", why, [i for k in uncarried for i in x.interest_ids.get(k, [])])
        elif live:
            put("claimed_interest", "ok")
        elif any(d.engaged == "unknown" for d in self.sec.values()):
            put("claimed_interest", "requires_confirmation", "FACT_MISSING", "whether a covered interest is claimed is open")
        elif any(d.reason == "NOT_CLAIMED" for d in self.sec.values()):
            put("claimed_interest", "fails", "NOT_CLAIMED", "the insured claims no interest an engaged section covers")
        else:
            put("claimed_interest", "ok")
        # A34: the subjects of the interests the insured claims — a subject whose interest is stated
        # UNCLAIMED is no part of the claim; one uninsured subject never fails a claim other parts carry
        ms = [m for m in self.maps if m.interest in ("material_damage", "money", None) and m.reason != "NOT_CLAIMED"
              and x.claimed.get(m.interest or "material_damage") != "false"]
        bad = [m for m in ms if m.status == "not_insured"]
        nf = [m for m in ms if m.status == "not_found"]
        other = [m for m in ms if m.status != "not_insured"] + [d for d in self.sec.values() if d.role in (
            "consequential", "liability") and d.engaged in ("true", "unknown") and self.established(self.secs[d.sid].interest)]
        for m in nf:
            self.miss("whether the damaged %s is insured" % (", ".join(m.subject.families) or m.subject.description),
                      "the schedule / insurer confirmation", "NOT_INSURED_SUBJECT", [m.subject.ref])
        if bad and not other:
            put("insured_subject", "fails", "NOT_INSURED_SUBJECT", bad[0].why, [m.subject.ref for m in bad])
        elif bad:
            names = ", ".join(m.subject.description or m.subject.ref for m in bad)
            unsure = [m for m in bad if x.claimed.get(m.interest or "material_damage") != "true"]
            if unsure:
                self.miss("whether the insured claims the damage to %s under this policy (no section of it insures that "
                          "subject)" % ", ".join(m.subject.description or m.subject.ref for m in unsure),
                          "claim form / insured's statement", "FACT_MISSING", [m.subject.ref for m in unsure])
            why = "%s: not insured by any engaged section; other parts of the claim are" % names
            self.note("SEVERAL_SECTIONS", [m.subject.ref for m in bad], why)
            # C10: claimed and definitively uninsured beside insured parts is a KNOWN mixture; only an
            # unknown claim status (the named question above) keeps it open
            put("insured_subject", "requires_confirmation" if unsure else "mixed", "NOT_INSURED_SUBJECT", why,
                [m.subject.ref for m in bad])
        elif nf:
            put("insured_subject", "requires_confirmation", "NOT_INSURED_SUBJECT", nf[0].why, [m.subject.ref for m in nf])
        else:
            put("insured_subject", "ok")
        op_out = {"resolved": "ok", "resolved_per_subject": "ok", "none": "ok", "conflict_unresolved": "not_determined",
                  "item_unresolved": "requires_confirmation", "requires_confirmation": "requires_confirmation",
                  "not_determined": "not_determined"}[ov.status]
        put("operative_value", op_out, None if op_out == "ok" else ov.reason_code, ov.why, ov.vids)
        e_direct = [e for e in excl if e.engagement == "direct" and e.effect == "excludes"]
        e_pot = [e for e in excl if e.engagement in ("potential", "direct") and e.effect == "unknown_pending_facts"]
        provs = {pr.pid: pr for pr in self.p.provisions}
        # A34: an exclusion fails the claim only where it excludes EVERY part — a general exclusion, or
        # every live section excluded with no part left open; one section's exclusion is a partial result
        whole = any(not provs[e.pid].sid for e in e_direct) or (
            bool(live) and all(d.coverage == "excluded" for d in live) and not oparts)
        # C10: a definite exclusion of SOME parts, nothing else open about the exclusions, is a known mixture
        put("exclusions", "fails" if e_direct and whole else "requires_confirmation" if e_pot else "mixed" if e_direct else "ok",
            "TRIGGER_MET" if e_direct or e_pot else None, None, [e.pid for e in e_direct + e_pot])
        material = set(_tx("material_provision_types"))
        w_open = [w for w in warr if w.applicable == "true" and w.compliance == "unknown" and w.provision_type in material]
        w_breach = [w for w in warr if w.compliance == "breached"]
        put("warranties_conditions", "fails" if w_breach else "requires_confirmation" if w_open else "ok",
            "FACT_MISSING" if w_open else None, None, [w.pid for w in w_open])
        # only a condition the POLICY states is an input (A26); the catalogue's usual one is a finding
        conds = [d for d in live if d.condition and not d.condition["met"]]
        met = [d for d in live if d.condition and d.condition["met"]]
        for d in conds:
            self.miss(d.condition["phrase"], d.condition["resolves"], "FACT_MISSING", [d.sid] + d.condition["pids"])
        if conds:
            put("trigger_conditions", "requires_confirmation", "FACT_MISSING", "; ".join(d.condition["phrase"] for d in conds),
                [d.sid for d in conds] + [p for d in conds for p in d.condition["pids"]])
        elif met:
            put("trigger_conditions", "ok", "TRIGGER_MET", "; ".join("%s: met (%s)" % (d.condition["phrase"], ", ".join(
                d.condition["ids"])) for d in met), [d.sid for d in met] + [i for d in met for i in d.condition["ids"]])
        else:
            put("trigger_conditions", "ok")
        # the inputs are CHECKS on the whole claim (a conjunction): an input failing the whole claim fails it; an
        # open input (not_supplied included, A38) keeps it open; an input met for some parts and failing others
        # makes a KNOWN mixture (C10); only when every input is met is the claim prima facie admissible
        outs = [a.outcome for a in adm]
        admissibility = "prima_facie_not_admissible" if "fails" in outs else "not_determined" if "not_determined" in outs \
            else "requires_confirmation" if ("requires_confirmation" in outs or "not_supplied" in outs) \
            else "mixed" if "mixed" in outs else "prima_facie_admissible"

        # currency: no arithmetic across currencies without a stated rate
        op_codes = {self.vals[v].currency.code for v in ov.vids if v in self.vals and self.vals[v].currency.status == "explicit"}
        cl_codes = {cv.currency.code for cv in self.c.values if cv.currency and cv.currency.status == "explicit"}
        if op_codes and cl_codes and op_codes != cl_codes:
            rated = any(self.vals[v].exchange_rate for v in ov.vids if v in self.vals)
            self.note("CURRENCY_NOT_CONVERTED", list(ov.vids) + x.value_ids,
                      "policy value in %s, claim figures in %s: never compared or capped across currencies%s" % (
                          ", ".join(sorted(op_codes)), ", ".join(sorted(cl_codes)),
                          " (the policy states a rate; any conversion uses it only)" if rated else " without a stated rate"))

        confidence = _worst(op_conf, *[d.conf for d in live]) if live else _worst(op_conf)
        if coverage in ("requires_confirmation", "not_determined") or admissibility == "not_determined" \
                or "not_supplied" in outs:
            confidence = _worst(confidence, "medium")

        der = M.Derivation(
            applicable_sections=[M.SectionEngagement(sid=s.sid, interest=s.interest, role=self.sec[s.sid].role)
                                 for s in self.p.sections if self.sec[s.sid].engaged == "true"],
            coverage_status=coverage, claim_admissibility=admissibility, operative_value=ov, derivation_roles=roles,
            sublimits=limits, excess=excess, excesses=excesses if len(excesses) > 1 else [], addons=addons,
            exclusions=excl, warranties=warr,
            section_decisions=[self._sec_decision(s) for s in self.p.sections],
            missing_information=list(self.missing), confidence=confidence,
            subject_values=[self._mapping(m) for m in self.maps], admissibility_inputs=adm, findings=list(self.findings),
            valuation=val, participation=self.participation(), claim_value_ids=list(x.value_ids))
        der.trigger_graph = self.graph(der)
        out = M.Derivation.from_dict(json.loads(json.dumps(der.to_dict())))
        errs = M.check_links(self.p, out)
        if errs:
            raise AssertionError("derivation links: %s" % errs)
        return out

    # ── P9: the claim-to-policy mapping — an additional GATE, never contract evidence ──
    # Precedence: grounded contract facts / P4 > grounded claim facts > the mapping > the taxonomy.
    # A mapping answer never makes a conclusion MORE definite than these rules made it. A conclusion the
    # rules would print stays printable only with a complete POSITIVE answer; otherwise it is capped to
    # MEDIUM (confirmable, never auto-printed) with the reason named (MAPPING_INCOMPLETE / _UNCERTAIN /
    # _UNGROUNDED_SUPPORT / _DISAGREEMENT). The mapping may OPEN a question the rules left insufficient (an
    # exclusion / warranty it ties to grounded claim facts becomes a candidate), and it characterises a limit
    # / extension trigger the rules could not read — which the rules then EVALUATE against the claim facts
    # (at most medium). It never grants, excludes, breaches, selects a value or an excess, and a
    # deterministic contradiction (not insured, a stated scope, another section) always wins.
    def _mrec(self, pid: str) -> Tuple[Optional[M.MappingRecord], str]:
        if self.mp is None:
            return None, "off"
        r = self.mp.get(pid)
        if r is None or r.status not in ("answered", "downgraded"):
            return r, "incomplete"
        return r, r.answer

    @staticmethod
    def _with_map(info: Optional[M.DerivationInfo], mids: Iterable[str]) -> Optional[M.DerivationInfo]:
        mids = [m for m in mids if m]
        if info is not None and mids:
            info.mapping_ids = _uniq(list(info.mapping_ids) + mids)
        return info

    def _cap(self, info: Optional[M.DerivationInfo], code: str, refs) -> None:
        if info is not None:
            info.confidence = _worst(info.confidence, "medium")
            info.reason_codes = _uniq(list(info.reason_codes) + [code])
        self.mp_open = _uniq(self.mp_open + ([refs] if isinstance(refs, str) else list(refs)))

    @staticmethod
    def _open_code(r: Optional[M.MappingRecord], a: str) -> str:
        if a == "incomplete":
            return "MAPPING_INCOMPLETE"
        return "MAPPING_UNGROUNDED_SUPPORT" if r is not None and r.status == "downgraded" else "MAPPING_UNCERTAIN"

    def _hold(self, rec: Any, pid: str, positive: Tuple[str, ...], label: str, concluded: str) -> None:
        """A conclusion the rules would print: kept printable only with a complete POSITIVE mapping answer."""
        r, a = self._mrec(pid)
        if a == "off":
            return
        info = rec.derivation
        if r is not None:
            self._with_map(info, [r.mapping_id])
        if a in positive:
            return
        if a == "incomplete" or a == M.open_answer(r.record_type):
            self._cap(info, self._open_code(r, a), pid)
            return
        self._cap(info, "MAPPING_DISAGREEMENT", pid)
        self.note("MAPPING_DISAGREEMENT", [pid, r.mapping_id], "%s: the rules conclude %s; the mapping classification "
                  "answers %s — the deterministic result is kept and requires confirmation" % (label, concluded, a))

    def _map_sections(self) -> None:
        if self.mp is None:
            return
        for sid, d in self.sec.items():
            r, a = self._mrec(sid)
            if r is not None:
                d.mids.append(r.mapping_id)
            title = self.secs[sid].title
            if d.engaged == "true" and a != "true":
                d.conf = _worst(d.conf, "medium")
                self.mp_open = _uniq(self.mp_open + [sid])
                if a in ("incomplete", "uncertain"):
                    d.mcodes.append(self._open_code(r, a))
                else:
                    d.mcodes.append("MAPPING_DISAGREEMENT")
                    self.note("MAPPING_DISAGREEMENT", [sid, r.mapping_id], "section %s: the rules engage it; the mapping "
                              "classification answers false — the deterministic result is kept and requires confirmation" % title)
            elif d.engaged == "false" and a == "true":
                # a deterministic contradiction (not insured, another interest / section) is never overridden
                d.mcodes.append("MAPPING_DISAGREEMENT")
                self.note("MAPPING_DISAGREEMENT", [sid, r.mapping_id], "section %s: the mapping classification answers "
                          "true; the rules establish it is not engaged (%s) — kept" % (title, d.why or d.reason))

    def _map_exclusions(self, excl: List[M.ExclusionDecision]) -> None:
        if self.mp is None:
            return
        provs = {p.pid: p for p in self.p.provisions}
        for i, e in enumerate(excl):
            pr = provs[e.pid]
            if e.engagement == "direct":
                self._hold(e, e.pid, ("direct",), "exclusion %s" % pr.title, "direct engagement")
                continue
            r, a = self._mrec(e.pid)
            if r is not None:
                self._with_map(e.derivation, [r.mapping_id])
            if e.engagement == "insufficient_facts" and a in ("direct", "potential") and r.status == "answered":
                # a CANDIDATE: the mapping ties it to grounded claim facts; its effect stays its wording's
                excl[i] = M.ExclusionDecision(
                    pid=e.pid, present=True, engagement="potential", effect="unknown_pending_facts",
                    reason_code="MAPPING_CANDIDATE",
                    why="the mapping classification connects it to the grounded claim facts (%s); what it excludes is "
                        "decided by its wording — a candidate, never an exclusion by itself" % ", ".join(r.claim_ids),
                    derivation=self._with_map(_tr("claim_policy_derivation", [e.pid], r.claim_ids, reasons=["MAPPING_CANDIDATE"],
                                                  status="requires_confirmation", confidence="medium"), [r.mapping_id]))
                self.miss("whether %s excludes this loss (the mapping connects it to the claim facts; its wording decides)"
                          % pr.title, "the policy wording / survey findings", "MAPPING_CANDIDATE", [e.pid] + list(r.claim_ids))
                text = "%s %s" % (pr.title, pr.wording or "")
                of_interest = any(c.get("engaging_interests") for c in _tx("exclusions") if has(text, c["signals"], negation=False))
                # A24: an exclusion of an INTEREST never demotes physical cover; a mapping 'potential' alone never
                # demotes it either (only a grounded DIRECT connection holds the cover for confirmation)
                if not of_interest and a == "direct":
                    targets = [pr.sid] if pr.sid else [s for s, d in self.sec.items() if d.engaged == "true"]
                    for sid in targets:
                        d = self.sec.get(sid)
                        if d and d.engaged == "true" and d.coverage == "covered":
                            d.coverage = "requires_confirmation"
                            d.pol.append(e.pid)
            elif e.engagement == "not_triggered" and a in ("direct", "potential"):
                self.note("MAPPING_DISAGREEMENT", [e.pid, r.mapping_id], "exclusion %s: the mapping classification answers "
                          "%s; the rules establish it is not triggered (%s) — kept" % (pr.title, a, e.why or e.reason_code))

    def _map_operative(self, ov: M.OperativeValue, op_conf: str) -> Tuple[M.OperativeValue, str]:
        """maps_affected_subject: the resolved operative value stays printable only when the mapping says
        each chosen value maps to the affected subject. The mapping never picks, swaps or adds a value."""
        if self.mp is None:
            return ov, op_conf
        answers = {v: self._mrec(v) for v in ov.vids}
        mids = [r.mapping_id for r, _a in answers.values() if r is not None]
        self._with_map(ov.derivation, mids)
        if ov.status not in ("resolved", "resolved_per_subject"):
            return ov, op_conf
        mas = {v: (r.maps_affected_subject if r is not None and a != "incomplete" else None) for v, (r, a) in answers.items()}
        labels = ", ".join(self.vals[v].label for v in ov.vids if v in self.vals)
        if any(m == "false" for m in mas.values()):
            fact = "whether %s measures the damaged subject (the mapping classification disagrees)" % labels
            self.miss(fact, "the schedule / surveyor confirmation", "MAPPING_DISAGREEMENT", list(ov.vids))
            self.note("MAPPING_DISAGREEMENT", list(ov.vids) + mids, "operative value %s: the rules select it; the mapping "
                      "classification says it does not map to the affected subject — requires confirmation" % labels)
            self.mp_open = _uniq(self.mp_open + list(ov.vids))
            return M.OperativeValue(
                status="requires_confirmation", vids=list(ov.vids), reason_code="MAPPING_DISAGREEMENT",
                why="selected by the rules (%s); the mapping classification disagrees" % (ov.why or ov.reason_code),
                missing_fact=fact, derivation=self._with_map(_tr(
                    "claim_policy_derivation", list(ov.vids), (ov.derivation.claim_ids if ov.derivation else []) or ["claim"],
                    reasons=["MAPPING_DISAGREEMENT"], status="requires_confirmation", confidence="medium"), mids)), \
                _worst(op_conf, "medium")
        if all(m == "true" for m in mas.values()):
            return ov, op_conf
        worst = next((self._open_code(r, a) for r, a in answers.values() if a == "incomplete"), None) or \
            next((self._open_code(r, a) for r, a in answers.values() if r is not None and r.status == "downgraded"), None) \
            or "MAPPING_UNCERTAIN"
        self._cap(ov.derivation, worst, list(ov.vids))
        return ov, _worst(op_conf, "medium")

    def _eval_trigger(self, t: M.TriggerCharacterisation) -> Tuple[str, List[str]]:
        """yes | no | unknown — a mapping-characterised trigger evaluated against THIS event's claim facts
        (conjunctive; unknown never 'no'; an accumulation-at-one-location trigger is the wording's question)."""
        x = self.x
        fits: List[str] = []
        ids: List[str] = []
        stages = {s for s in t.stages if _s(s)}
        if stages:
            fits.append(self.stage_fit(stages))
            ids += x.stage_ids + x.position_ids
        perils = [p for p in t.perils if _s(p)]
        if perils:
            if x.perils and x.peril_state != "conflict":
                pf = [self.peril_fit(perils, p) for p in x.perils]
                fits.append("yes" if "yes" in pf else "no" if all(f == "no" for f in pf) else "unknown")
                ids += x.peril_ids
            else:
                fits.append("unknown")
        if t.conveyance_modes or t.basis == "conveyance" or "conveyance" in t.dimensions:
            modes = set(t.conveyance_modes)
            if x.in_conveyance == "true":
                fits.append("yes" if not modes else ("yes" if x.modes & modes else "no") if x.modes_state == "stated"
                            else "unknown")
            elif x.in_conveyance == "false":
                fits.append("no")
            else:
                fits.append("unknown")
            ids += x.stage_ids + x.position_ids
        if t.basis == "location" or "location" in t.dimensions:
            fits.append("no" if x.in_conveyance == "true" else "unknown")
        for it in t.interests:
            fits.append("yes" if self.established(it) else "no" if "false" in (x.occurred.get(it), x.claimed.get(it))
                        else "unknown")
            ids += x.interest_ids.get(it, [])
        for h in [h for h in t.expense_heads if _s(h)]:
            e = x.expenses.get(h)
            fits.append("yes" if e is not None and "true" in (e.incurred, e.claimed) else
                        "no" if e is not None and e.incurred == "false" and e.claimed != "true" else "unknown")
            if e is not None:
                ids.append(e.expense_id or "brief:expense:%s" % h)
        if not fits:
            return "unknown", []
        return ("no" if "no" in fits else "yes" if all(f == "yes" for f in fits) else "unknown"), _uniq(ids)

    @staticmethod
    def _trigger_desc(t: M.TriggerCharacterisation) -> str:
        parts = [("basis " + t.basis) if t.basis else ""] + [
            "%s: %s" % (k, ", ".join(O.term_to_json(x) if not isinstance(x, str) else x for x in xs))
            for k, xs in (("stages", t.stages), ("perils", t.perils), ("conveyance", t.conveyance_modes),
                          ("interests", t.interests), ("expenses", t.expense_heads)) if xs]
        return "characterised from its wording (P9 mapping): %s — '%s'" % (
            "; ".join(p for p in parts if p) or ", ".join(t.dimensions), (t.quote or "")[:120])

    def _map_addons(self, addons: List[M.AddonDecision]) -> None:
        if self.mp is None:
            return
        for i, a in enumerate(addons):
            if a.state == "applicable":
                self._hold(a, a.pid, ("true",), "add-on %s" % a.pid, "applicable")
                continue
            r, ans = self._mrec(a.pid)
            if r is not None:
                self._with_map(a.derivation, [r.mapping_id])
            if r is None or ans == "incomplete" or r.trigger is None or a.state != "not_determined" \
                    or a.reason_code != "WORDING_NOT_CHARACTERISED" or a.dims.get("granted") != "true" \
                    or a.dims.get("triggered") != "unknown":
                continue
            fit, ids = self._eval_trigger(r.trigger)
            if fit == "unknown":
                continue
            dims = dict(a.dims, triggered="true" if fit == "yes" else "false")
            if fit == "no":
                st, reason, why = "not_triggered", "TRIGGER_NOT_MET", "the claim facts fall outside its characterised trigger"
            elif dims.get("claimed") == "true":
                st, reason = ("applicable", "TRIGGER_MET") if dims.get("supported") == "true" else \
                    ("claimed_pending_support", "NOT_SUPPORTED")
                why = "its characterised trigger is met; %s" % ("claimed and supported" if st == "applicable" else
                                                                 "claimed, support not established")
            else:
                st, reason, why = "triggered_not_claimed", "NOT_CLAIMED", "its characterised trigger is met; no claim made for it"
            status = {"applicable": "resolved", "not_triggered": "resolved", "triggered_not_claimed": "resolved",
                      "claimed_pending_support": "requires_confirmation"}[st]
            addons[i] = M.AddonDecision(pid=a.pid, state=st, reason_code=reason, why=why + " — " + self._trigger_desc(r.trigger),
                                        dims=dims, derivation=self._with_map(_tr(
                                            "claim_policy_derivation", a.derivation.policy_ids if a.derivation else [a.pid],
                                            _uniq(list(a.derivation.claim_ids if a.derivation else []) + ids) or ["claim"],
                                            reasons=[reason, "MAPPING_CANDIDATE"], status=status, confidence="medium",
                                            notes=["trigger characterised by the mapping classification; evaluated here "
                                                   "against the claim facts"]), [r.mapping_id]))

    def _map_limits(self, limits: List[M.SublimitDecision]) -> None:
        if self.mp is None:
            return
        for i, s in enumerate(limits):
            v = self.vals.get(s.vid)
            if s.state == "triggered":
                self._hold(s, s.vid, ("true",), "limit %s" % (v.label if v else s.vid), "triggered")
                continue
            r, a = self._mrec(s.vid)
            if r is not None:
                self._with_map(s.derivation, [r.mapping_id])
            if v is not None and (r is None or a == "incomplete" or r.trigger is None):
                # a limit 'as per' ONE named clause reads that clause's own characterised wording (never a catalogue)
                named = [self._mrec(pr.pid) for pr in self.p.provisions
                         if pr.provision_type in ("limit_clause", "memorandum") and has(v.label, [pr.title], negation=False)]
                if len(named) == 1 and named[0][0] is not None and named[0][1] != "incomplete" and named[0][0].trigger:
                    r, a = named[0]
                    self._with_map(s.derivation, [r.mapping_id])
            if r is None or a == "incomplete" or r.trigger is None or v is None or v.value_concept == "addon_limit" \
                    or s.state not in ("not_determined", "potentially_applicable") \
                    or s.reason_code not in ("WORDING_NOT_CHARACTERISED", "WORDING_AMBIGUOUS"):
                continue
            if v.scopes and (any(_s(x) for x in v.scopes.stage_scope) or any(_s(x) for x in v.scopes.peril_scope)):
                continue                                # the policy states its own scope: that governs, never the mapping
            fit, ids = self._eval_trigger(r.trigger)
            t = r.trigger
            kind = s.limit_kind if s.limit_kind not in (None, "other") else (t.basis or s.limit_kind)
            desc = self._trigger_desc(t)
            if fit == "no":
                state, reason, why = "not_triggered", "TRIGGER_NOT_MET", "the claim facts fall outside its characterised trigger"
            elif fit == "yes":
                state, reason, why = "triggered", "TRIGGER_MET", "the claim facts meet its characterised trigger"
            else:
                state, reason, why = "potentially_applicable", "WORDING_AMBIGUOUS", "its characterised trigger is not " \
                    "settled by the claim facts"
                self.miss("whether %s applies to this loss (%s)" % (v.label, desc), "the policy wording / survey findings",
                          "WORDING_AMBIGUOUS", [s.vid])
            status = {"triggered": "resolved", "not_triggered": "resolved", "potentially_applicable": "requires_confirmation"}[state]
            limits[i] = M.SublimitDecision(
                vid=s.vid, state=state, reason_code=reason, why=why, limit_kind=kind, relationship=s.relationship,
                trigger=desc, scope=s.scope, amount=s.amount, raw=s.raw, currency=s.currency,
                derivation=self._with_map(_tr("claim_policy_derivation", s.derivation.policy_ids if s.derivation else [s.vid],
                                              _uniq(list(s.derivation.claim_ids if s.derivation else []) + ids) or ["claim"],
                                              list(s.derivation.relation_ids) if s.derivation else [],
                                              [reason, "MAPPING_CANDIDATE"], status, "medium"), [r.mapping_id]))
            if state == "triggered":
                self.mp_open.append(s.vid)             # mapping-characterised: confirmable, never auto-printed

    def _map_warranties(self, warr: List[M.WarrantyDecision]) -> None:
        if self.mp is None:
            return
        material = set(_tx("material_provision_types"))
        provs = {p.pid: p for p in self.p.provisions}
        for w in warr:
            title = provs[w.pid].title if w.pid in provs else w.pid
            if w.applicable == "true":
                self._hold(w, w.pid, ("applicable",), "%s %s" % ((w.provision_type or "condition").replace("_", " "), title),
                           "applicable")
                continue
            r, a = self._mrec(w.pid)
            if r is not None:
                self._with_map(w.derivation, [r.mapping_id])
            if w.applicable == "unknown" and a == "applicable" and r.status == "answered":
                # APPLICABILITY only — compliance stays as the evidence left it; a breach is never inferred
                w.applicable, w.reason_code = "true", "MAPPING_CANDIDATE"
                w.why = "the mapping classification says it bears on this loss (%s); compliance is not established" % \
                    ", ".join(r.claim_ids)
                if w.derivation is not None:
                    w.derivation.confidence = _worst(w.derivation.confidence, "medium")
                    w.derivation.reason_codes = _uniq(list(w.derivation.reason_codes) + ["MAPPING_CANDIDATE"])
                    w.derivation.claim_ids = _uniq(list(w.derivation.claim_ids) + list(r.claim_ids))
                    w.derivation.inputs = _uniq(list(w.derivation.inputs) + list(r.claim_ids))
                if w.provision_type in material and w.compliance == "unknown":
                    self.miss("compliance with the %s (%s)" % (w.provision_type.replace("_", " "), title),
                              "survey observation of the insured's arrangements", "FACT_MISSING", [w.pid])
            elif w.applicable == "false" and a == "applicable":
                self.note("MAPPING_DISAGREEMENT", [w.pid, r.mapping_id], "%s: the mapping classification says it applies; "
                          "the rules establish it does not (%s) — kept" % (title, w.why or w.reason_code))

    def _map_excess(self, decs: List[M.ExcessDecision]) -> None:
        if self.mp is None:
            return
        seen: Set[int] = set()
        for e in decs:
            if id(e) in seen:
                continue
            seen.add(id(e))
            if e.status == "selected" and e.vid:
                self._hold(e, e.vid, ("true",), "excess %s" % (self.vals[e.vid].label if e.vid in self.vals else e.vid),
                           "selected")
            else:
                self._with_map(e.derivation, [r.mapping_id for r, _a in (self._mrec(c) for c in e.candidates) if r])

    def _sec_decision(self, s: M.Section) -> M.SectionDecision:
        d = self.sec[s.sid]
        status = "resolved" if d.engaged in ("true", "false") and d.conf in ("high", "medium") else "unknown"
        return M.SectionDecision(sid=s.sid, engaged=d.engaged, reason_code=d.reason, why=d.why or None,
                                 coverage=d.coverage if d.engaged == "true" else ("not_granted" if d.coverage == "not_granted" else None),
                                 role=d.role, derivation=self._with_map(
                                     _tr("claim_policy_derivation", d.pol, d.cl or ["claim"],
                                         reasons=[d.reason] + d.mcodes, status=status, confidence=d.conf), d.mids))

    def _mapping(self, m: _Map) -> M.SubjectMapping:
        status = {"item_matched": "resolved", "subject_matched": "resolved", "section_matched": "resolved",
                  "not_insured": "resolved", "conflict_unresolved": "conflict_unresolved", "item_unresolved": "ambiguous",
                  "requires_confirmation": "requires_confirmation"}.get(m.status, "unknown")
        vids = m.vids if m.status != "not_insured" else []
        return M.SubjectMapping(subject=m.subject.ref, status=m.status, interest=m.interest, description=m.subject.description,
                                vids=vids, sids=m.sids, reason_code=m.reason, why=m.why or None,
                                derivation=_tr("claim_policy_derivation", vids + m.sids + m.parents,
                                               [m.subject.ref], m.rel, [m.reason] if m.reason else [], status, m.conf,
                                               [m.missing] if m.missing else []))

    # ── the trigger graph (explanation order) ───────────────────────────────
    def graph(self, d: M.Derivation) -> List[M.TriggerStep]:
        x = self.x
        cl = _uniq(x.peril_ids + x.stage_ids + x.loss_ids + [s.ref for s in x.subjects]) or ["claim"]

        def step(name, value, method, pol=(), cls=(), rel=(), reasons=(), status=None, conf=None, missing=()):
            return M.TriggerStep(step=name, value=value,
                                 derivation=_tr(method, pol, cls or cl, rel, reasons, status, conf, missing))

        live = [s.sid for s in d.applicable_sections]
        ov = d.operative_value
        steps = [
            step("claim_fact", {"loss_date": x.loss_dates[0] if x.loss_status == "known" else None,
                                "loss_date_status": x.loss_status, "reported_cause": x.reported_cause or None,
                                "stage": x.stage, "stage_status": x.stage_state, "in_conveyance": x.in_conveyance,
                                "interests": {k: {"occurred": x.occurred.get(k, "unknown"), "claimed": x.claimed.get(k, "unknown")}
                                              for k in sorted(set(x.occurred) | set(x.claimed))},
                                "subjects": [s.description for s in x.subjects]},
                 "claim_policy_derivation", status="resolved",
                 conf="high"),
            step("peril", {"claim_perils": x.perils, "unrecognised": x.peril_raw, "state": x.peril_state,
                           "policy_groups_direct": sorted(x.direct), "policy_groups_possible": sorted(x.possible)},
                 "ontology_mapping", cls=x.peril_ids or cl, status="resolved" if x.peril_state == "single"
                 else "ambiguous" if x.perils else "unknown", conf="high" if x.peril_state == "single" else "medium"),
            step("insuring", {sid: self.sec[sid].coverage for sid in self.sec if self.sec[sid].engaged == "true"},
                 "claim_policy_derivation", pol=_uniq(p for sid in self.sec for p in self.sec[sid].pol)),
            step("exclusions", [{"pid": e.pid, "engagement": e.engagement, "effect": e.effect} for e in d.exclusions]
                 or "no exclusion in the policy model", "claim_policy_derivation", pol=[e.pid for e in d.exclusions] or []),
            step("section", [{"sid": s.sid, "interest": s.interest, "role": s.role} for s in d.applicable_sections],
                 "claim_policy_derivation", pol=[s.sid for s in self.p.sections] or [],
                 reasons=[sd.reason_code for sd in d.section_decisions]),
            step("extensions", [{"ref": a.pid, "state": a.state} for a in d.addons] or "no extension in the policy model",
                 "claim_policy_derivation", pol=[a.pid for a in d.addons] or []),
            step("conditions", [{"pid": w.pid, "applicable": w.applicable, "compliance": w.compliance} for w in d.warranties]
                 or "no warranty / condition in the policy model", "claim_policy_derivation",
                 pol=[w.pid for w in d.warranties] or []),
            step("insured_interest", [{"subject": m.subject, "status": m.status, "vids": m.vids} for m in d.subject_values]
                 or "no physical interest", "claim_policy_derivation",
                 pol=_uniq(v for m in d.subject_values for v in m.vids + m.sids) or live or []),
            step("operative_value", {"status": ov.status, "vids": ov.vids}, "claim_policy_derivation",
                 pol=ov.vids or live or [], reasons=[ov.reason_code],
                 status=ov.derivation.status if ov.derivation else None,
                 conf=ov.derivation.confidence if ov.derivation else None),
            step("valuation_basis", {"status": d.valuation.status if d.valuation else "unknown",
                                     "valuation_basis": [O.term_to_json(t) for t in (d.valuation.valuation_basis if d.valuation else [])],
                                     "coverage_basis": [O.term_to_json(t) for t in (d.valuation.coverage_basis if d.valuation else [])]},
                 "rule", pol=(d.valuation.sources if d.valuation and d.valuation.sources else ov.vids) or []),
            step("limits", [{"vid": s.vid, "state": s.state, "kind": s.limit_kind} for s in d.sublimits] or "no limit",
                 "claim_policy_derivation", pol=[s.vid for s in d.sublimits] or []),
            step("deductible", {"status": d.excess.status if d.excess else "none", "vid": d.excess.vid if d.excess else None,
                                "result": d.excess.computation.result if d.excess and d.excess.computation else None},
                 "claim_policy_derivation", pol=(d.excess.candidates if d.excess and d.excess.candidates else
                                                 [d.excess.vid] if d.excess and d.excess.vid else [])),
        ]
        return steps


# ═════════════════════════════════════════════════════════════════════════════
# A27 — one derivation per claim EVENT. Facts cross an event boundary only through an
# explicit claim-event relation a rule reads (bi_results_from_md); the claim-level
# result is a conservative aggregate that never mixes one event's facts into another.
# ═════════════════════════════════════════════════════════════════════════════
_EVENT_LISTS = ("dates", "locations", "causes", "quantities", "salvage", "recoveries", "attributes", "values",
                "expense_heads", "photos", "chronology")
_FACT_KEYS = {"dates": "date_id", "locations": "location_id", "subjects": "subject_id", "causes": "cause_id",
              "interests": "interest_id", "quantities": "quantity_id", "salvage": "salvage_id", "recoveries": "recovery_id",
              "attributes": "attribute_id", "values": "value_id", "expense_heads": "expense_id", "photos": "photo_id",
              "calculations": "calc_id"}
_CAUSAL = ("causes", "results_in")


def _event_claims(claim: M.ClaimModel) -> List[Tuple[M.ClaimEvent, M.ClaimModel]]:
    """Each claim event's OWN facts as a validated ClaimModel ([] under two events). A fact
    carrying no event belongs to the first event (P5: 'E1 unless stated'); the brief is
    rebuilt from the event's facts alone — never from the flattened claim."""
    if len(claim.events) < 2:
        return []
    cd = json.loads(json.dumps(claim.to_dict()))
    first = claim.events[0].event_id
    out = []
    for ev in claim.events:
        e_id = ev.event_id
        d: Dict[str, Any] = {"loss_date": None, "reported_cause": "", "normalized_peril": "unknown",
                             "risk_stage": "unknown", "events": [e for e in cd.get("events", []) if e["event_id"] == e_id]}
        for k in _EVENT_LISTS:
            d[k] = [r for r in cd.get(k, []) if (r.get("event_id") or first) == e_id]
        for k in ("subjects", "interests"):
            d[k] = [dict(r, event_ids=[e_id] if r.get("event_ids") else []) for r in cd.get(k, [])
                    if e_id in (r.get("event_ids") or []) or (not r.get("event_ids") and e_id == first)]
        kept = {r[_FACT_KEYS[k]] for k in _FACT_KEYS if k in d for r in d[k] if r.get(_FACT_KEYS[k])}
        d["calculations"] = [c for c in cd.get("calculations", []) if set(c.get("inputs", [])) <= kept]
        kept |= {c["calc_id"] for c in d["calculations"]}
        d["conflicts"] = [c for c in cd.get("conflicts", []) if set(c.get("member_ids", [])) <= kept]
        conf_ids = {c["conflict_id"] for c in d["conflicts"]}
        for r in d["dates"] + d["chronology"]:
            if r.get("conflict_ids"):
                r["conflict_ids"] = [c for c in r["conflict_ids"] if c in conf_ids]
        d["chronology"] = [c for c in d["chronology"] if c.get("fact_id") in kept]
        for k in ("quantities", "salvage", "recoveries", "attributes", "values"):
            for r in d[k]:
                for ref in ("subject_id", "value_id", "date_id"):
                    if r.get(ref) and r[ref] not in kept:
                        r.pop(ref)
        for x in d["expense_heads"]:
            x["value_ids"] = [v for v in x.get("value_ids", []) if v in kept]
        # the event's own brief (filled only where ITS facts leave one answer)
        occ = sorted({x["normalized"] for x in d["dates"] if x.get("role") == "occurrence" and x.get("normalized")}, key=len)
        if occ and all(occ[-1].startswith(o) for o in occ):
            d["loss_date"] = occ[-1] if len(occ[-1]) == 10 else None
        rep = _uniq(c["text"] for c in d["causes"] if c.get("level", "reported_cause") == "reported_cause")
        d["reported_cause"] = rep[0] if len(rep) == 1 else ""
        per = _uniq(json.dumps(p["peril"], sort_keys=True) for c in d["causes"] for p in c.get("peril_candidates", []))
        d["normalized_peril"] = json.loads(per[0]) if len(per) == 1 else "unknown"
        stg = _uniq(json.dumps(p["phase"], sort_keys=True) for e in d["events"] for p in e.get("phases", []))
        d["risk_stage"] = json.loads(stg[0]) if len(stg) == 1 else "unknown"
        ints = {i["interest"]: i for i in d["interests"]}
        liab = {f for f, i in _entries("subject_interest").items() if i == "liability"}
        tp_sub = any(liab & set(s.get("family_candidates", [])) for s in d["subjects"])
        d["third_party_damage"] = "true" if tp_sub else ints["liability"]["occurred"] if "liability" in ints and \
            ints["liability"].get("occurred", "unknown") != "unknown" else ("false" if claim.third_party_damage == "false" else "unknown")
        d["bi_loss"] = ints["business_interruption"].get("occurred", "unknown") if "business_interruption" in ints and \
            ints["business_interruption"].get("occurred", "unknown") != "unknown" else ("false" if claim.bi_loss == "false" else "unknown")
        inc = _uniq(x["raw"] for x in d["locations"] if x.get("role") == "incident" and x.get("raw"))
        if len(inc) == 1:
            d["loss_location"] = inc[0]
        out.append((ev, M.ClaimModel.from_dict(d, "ClaimModel[event %s]" % e_id)))
    return out


def _loss_facts(cm: M.ClaimModel) -> bool:
    """A loss event states what was damaged / lost, a cause, an interest or an amount."""
    return bool(cm.subjects or cm.causes or cm.expense_heads or cm.values
                or any("true" in (i.occurred, i.claimed) for i in cm.interests))


def _rel_label(r: M.EventRelation) -> str:
    return "%s %s->%s" % (r.relation, r.from_event, r.to_event)


def _derive_events(policy: M.PolicyModel, claim: M.ClaimModel,
                   loss: List[Tuple[M.ClaimEvent, M.ClaimModel]], view=lambda eid: None) -> M.Derivation:
    models = {ev.event_id: (ev, cm) for ev, cm in loss}
    order: List[str] = []
    pending = [ev.event_id for ev, _ in loss]
    while pending:                                   # an upstream event (relation 'from') first; cycles keep order
        ready = [e for e in pending if not any(r.to_event == e and r.from_event in pending and r.from_event != e
                                               for r in claim.event_relations)] or pending[:1]
        order.append(ready[0])
        pending.remove(ready[0])
    engines: Dict[str, _Engine] = {}
    results: Dict[str, M.Derivation] = {}
    for eid in order:
        up = None
        for r in claim.event_relations:
            if r.relation == "bi_results_from_md" and r.to_event == eid and r.from_event in engines:
                src = engines[r.from_event]
                phys = {s: (d.probe or (d.engaged, d.coverage)) for s, d in src.sec.items() if d.role == "primary"}
                up = dict(md=src.x.occurred.get("material_damage", "unknown"),
                          responds=[s for s, (e, c) in phys.items() if e == "true" and c == "covered"],
                          candidate=[s for s, (e, c) in phys.items() if e == "true" and c == "requires_confirmation"],
                          opened=[s for s, (e, c) in phys.items() if e == "unknown"], ids=[_rel_label(r)])
        eng = _Engine(policy, models[eid][1], upstream=up, mapping=view(eid))
        results[eid] = eng.run()
        engines[eid] = eng
    return _aggregate(policy, claim, [(models[e][0], results[e]) for e, _ in [(ev.event_id, 0) for ev, _ in loss]])


def _prec(order: Tuple[str, ...], v: Any) -> int:
    return order.index(v) if v in order else len(order)


def _merge_by(parts: List[Tuple[str, Any]], key, rank, text=lambda r: r.why) -> List[Any]:
    """Records of several events, one per key: the highest-ranked kept; when the events
    disagree its 'why' names every event's own outcome (never silently one of them)."""
    groups: Dict[Any, List[Tuple[str, Any]]] = {}
    for eid, r in parts:
        groups.setdefault(key(r), []).append((eid, r))
    out = []
    for k, items in groups.items():
        eid, pick = min(items, key=lambda it: rank(it[1]))
        rec = copy.deepcopy(pick)
        if len(items) > 1 and len({json.dumps(_strip(r.to_dict()), sort_keys=True) for _, r in items}) > 1:
            rec.why = "; ".join("%s: %s" % (e, text(r) or getattr(r, "reason_code", "")) for e, r in items)
            if getattr(rec, "reason_code", None) is None:
                rec.reason_code = "SEVERAL_EVENTS"
            if rec.derivation is not None:
                rec.derivation.reason_codes = _uniq(list(rec.derivation.reason_codes) + ["SEVERAL_EVENTS"])
        out.append(rec)
    return out


def _strip(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in ("derivation", "why")}


def _aggregate(policy: M.PolicyModel, claim: M.ClaimModel, parts: List[Tuple[M.ClaimEvent, M.Derivation]]) -> M.Derivation:
    evs = [ev.event_id for ev, _ in parts]
    ds = [d for _, d in parts]
    by = lambda f: [(ev.event_id, r) for ev, d in parts for r in f(d)]     # noqa: E731
    same = lambda f: len({json.dumps(f(d), sort_keys=True, default=str) for d in ds}) == 1   # noqa: E731
    missing: List[M.MissingInfo] = []
    for d in ds:
        for m in d.missing_information:
            if all(m.fact != x.fact for x in missing):
                missing.append(copy.deepcopy(m))
    findings: List[M.Finding] = []
    for d in ds:
        for f in d.findings:
            if all((f.reason_code, f.ids, f.why) != (g.reason_code, g.ids, g.why) for g in findings):
                findings.append(copy.deepcopy(f))
    labels: Dict[str, List[str]] = {e: [] for e in evs}
    kinds = {ev.event_id: getattr(ev.event_type, "value", ev.event_type) for ev, _ in parts}
    for r in claim.event_relations:
        for e in (r.from_event, r.to_event):
            if e in labels:
                labels[e].append(_rel_label(r))
        if r.from_event in labels and r.to_event in labels:
            findings.append(M.Finding(reason_code="SEVERAL_EVENTS", ids=[r.from_event, r.to_event],
                                      why="claim events related by %s: each is derived from its own facts; facts cross the "
                                          "boundary only where a rule reads this relation" % r.relation))
            if r.relation in _CAUSAL:
                fact = "whether %s (%s) is a consequence of %s (%s): one occurrence or two (decides the proximate " \
                       "cause and the excess)" % (r.to_event, kinds[r.to_event], r.from_event, kinds[r.from_event])
                if all(fact != m.fact for m in missing):
                    missing.append(M.MissingInfo(fact=fact, resolves="survey findings / technical report",
                                                 reason_code="FACT_MISSING", ids=[r.from_event, r.to_event]))
    per_event = lambda f: "; ".join("%s: %s" % (ev.event_id, f(d)) for ev, d in parts)   # noqa: E731
    # C10: each event is a PART of the claim — an open event keeps the claim open; definite events that
    # differ are a known mixture ('mixed'); every event keeps its own result in Derivation.events
    coverage = combine(d.coverage_status for d in ds)
    admiss = combine(d.claim_admissibility for d in ds)
    if not same(lambda d: [d.coverage_status, d.claim_admissibility]):
        findings.append(M.Finding(reason_code="SEVERAL_EVENTS", ids=evs,
                                  why="per event — coverage %s; admissibility %s" % (
                                      per_event(lambda d: d.coverage_status), per_event(lambda d: d.claim_admissibility))))

    # operative value: resolved values of different events stand side by side; anything open wins
    ovs = [(ev.event_id, d.operative_value) for ev, d in parts]
    live = [(e, o) for e, o in ovs if o.status != "none"]
    if same(lambda d: [d.operative_value.status, d.operative_value.vids]) or not live:
        ov = copy.deepcopy(ovs[0][1])
    elif all(o.status in ("resolved", "resolved_per_subject") for _, o in live):
        vids = _uniq(v for _, o in live for v in o.vids)
        ov = M.OperativeValue(status="resolved" if len(vids) == 1 else "resolved_per_subject", vids=vids,
                              reason_code="MEASURES_DAMAGED_INTEREST", why="; ".join("%s: %s" % (e, o.why) for e, o in live),
                              derivation=_tr("claim_policy_derivation", vids, [e for e, _ in live], reasons=["MEASURES_DAMAGED_INTEREST"],
                                             status="resolved", confidence=_worst(*[o.derivation.confidence for _, o in live
                                                                                   if o.derivation])))
    else:
        order = ("conflict_unresolved", "item_unresolved", "requires_confirmation", "not_determined")
        worst = min((o.status for _, o in live if o.status not in ("resolved", "resolved_per_subject")),
                    key=lambda s: _prec(order, s))
        pick = [(e, o) for e, o in live if o.status == worst]
        ov = copy.deepcopy(pick[0][1])
        ov.vids = _uniq(v for _, o in pick for v in o.vids)
        ov.why = "; ".join("%s: %s" % (e, o.why or o.status) for e, o in live)
        ov.reason_code = ov.reason_code or "SEVERAL_EVENTS"

    sd_rank = ("true", "unknown", "false")
    sections = _merge_by(by(lambda d: d.section_decisions), lambda r: r.sid, lambda r: _prec(sd_rank, r.engaged))
    for s in sections:
        engaged = [r for _, r in by(lambda d: d.section_decisions) if r.sid == s.sid and r.engaged == "true"]
        covs = _uniq(r.coverage for r in engaged)
        if len(covs) > 1:
            s.coverage = combine(covs)
        if len({r.reason_code for _, r in by(lambda d: d.section_decisions) if r.sid == s.sid}) > 1:
            s.reason_code = "SEVERAL_EVENTS"
    live_s = {s.sid for s in sections if s.engaged == "true"}
    applicable = [M.SectionEngagement(sid=s.sid, interest=s.interest, role=next(
        (x.role for x in sections if x.sid == s.sid), None) or "primary") for s in policy.sections if s.sid in live_s]

    role_rank = ("operative_primary", "operative_primary_candidate", "parent_limit", "component", "limit", "competitor")
    roles = _merge_by(by(lambda d: d.derivation_roles), lambda r: r.vid, lambda r: _prec(role_rank, r.role))
    subs = _merge_by(by(lambda d: d.sublimits), lambda r: r.vid,
                     lambda r: _prec(("triggered", "potentially_applicable", "not_determined", "not_triggered"), r.state))
    adds = _merge_by(by(lambda d: d.addons), lambda r: r.pid,
                     lambda r: _prec(("applicable", "claimed_pending_support", "triggered_not_claimed", "requires_confirmation",
                                      "not_determined", "not_triggered", "not_granted"), r.state))
    excl = _merge_by(by(lambda d: d.exclusions), lambda r: r.pid,
                     lambda r: _prec(("direct", "potential", "insufficient_facts", "not_triggered"), r.engagement))
    for x in excl:
        effects = {r.effect for _, r in by(lambda d: d.exclusions) if r.pid == x.pid}
        if x.effect == "excludes" and effects != {"excludes"}:
            # it excludes one event's loss, not the claim: the claim's cover is restricted, never excluded
            x.effect = "restricts"
    warr = _merge_by(by(lambda d: d.warranties), lambda r: r.pid, lambda r: _prec(("true", "unknown", "false"), r.applicable))
    for w in warr:
        app = [r for _, r in by(lambda d: d.warranties) if r.pid == w.pid and r.applicable == "true"]
        w.compliance = "verified" if app and all(r.compliance == "verified" for r in app) else \
            ("unknown" if w.compliance != "verified" or not app else w.compliance)
        w.evidence_ids = _uniq(i for _, r in by(lambda d: d.warranties) if r.pid == w.pid for i in r.evidence_ids)
    mappings = []
    for e, m in by(lambda d: d.subject_values):
        m = copy.deepcopy(m)
        m.event_id = e
        mappings.append(m)

    if same(lambda d: [d.excess.status, d.excess.vid] if d.excess else None):
        excess = copy.deepcopy(ds[0].excess)
    else:
        cands = _uniq(v for d in ds if d.excess for v in ([d.excess.vid] if d.excess.vid else d.excess.candidates))
        excess = M.ExcessDecision(status="not_determined", reason_code="SEVERAL_EVENTS", candidates=cands,
                                  why="each event bears its own excess — %s" % per_event(
                                      lambda d: (d.excess.vid or d.excess.status) if d.excess else "none"),
                                  derivation=_tr("rule", cands or [s.sid for s in policy.sections][:1], evs,
                                                 reasons=["SEVERAL_EVENTS"], status="unknown", confidence="medium"))
    adm: List[M.AdmissibilityInput] = []
    for chk in O.values("admissibility_check"):
        items = [(ev.event_id, a) for ev, d in parts for a in d.admissibility_inputs if a.check == chk]
        if not items:
            continue
        if len({a.outcome for _, a in items}) == 1:
            adm.append(copy.deepcopy(items[0][1]))
        else:
            adm.append(M.AdmissibilityInput(check=chk, outcome=_combine_inputs([a.outcome for _, a in items]),
                                            reason_code="SEVERAL_EVENTS", why="; ".join("%s %s" % (e, a.outcome) for e, a in items),
                                            ids=_uniq(i for _, a in items for i in a.ids)))
    vals = [d.valuation for d in ds if d.valuation]
    if not vals or same(lambda d: d.valuation.to_dict() if d.valuation else None):
        valuation = copy.deepcopy(vals[0]) if vals else None
    else:
        vb = _uniq(json.dumps(O.term_to_json(t), sort_keys=True) for v in vals for t in v.valuation_basis)
        cb = _uniq(json.dumps(O.term_to_json(t), sort_keys=True) for v in vals for t in v.coverage_basis)
        valuation = M.ValuationDecision(status="ambiguous" if len(vb) > 1 or len(cb) > 1 else "resolved",
                                        valuation_basis=[O.parse_term("valuation_basis", json.loads(t), "valuation") for t in vb],
                                        coverage_basis=[O.parse_term("coverage_basis", json.loads(t), "valuation") for t in cb],
                                        sources=_uniq(s for v in vals for s in v.sources), reason_code="SEVERAL_EVENTS",
                                        why="per event: %s" % per_event(lambda d: d.valuation.status if d.valuation else "none"))
    steps = []
    for i, st in enumerate(ds[0].trigger_graph):
        infos = [d.trigger_graph[i].derivation for d in ds if i < len(d.trigger_graph) and d.trigger_graph[i].derivation]
        stats = _uniq(t.status for t in infos)
        steps.append(M.TriggerStep(step=st.step, value={ev.event_id: d.trigger_graph[i].value for ev, d in parts},
                                   derivation=M.DerivationInfo(
                                       method=infos[0].method if infos else "rule",
                                       inputs=_uniq(x for t in infos for x in t.inputs) or evs,
                                       confidence=_worst(*[t.confidence for t in infos]),
                                       status=stats[0] if len(stats) == 1 else "ambiguous",
                                       policy_ids=_uniq(x for t in infos for x in t.policy_ids),
                                       claim_ids=_uniq(x for t in infos for x in t.claim_ids) or evs,
                                       relation_ids=_uniq(x for t in infos for x in t.relation_ids),
                                       reason_codes=_uniq(x for t in infos for x in t.reason_codes),
                                       missing=_uniq(x for t in infos for x in t.missing))))
    der = M.Derivation(
        applicable_sections=applicable, coverage_status=coverage, claim_admissibility=admiss, operative_value=ov,
        derivation_roles=roles, sublimits=subs, excess=excess, excesses=[], addons=adds, exclusions=excl, warranties=warr,
        section_decisions=sections, missing_information=missing, trigger_graph=steps,
        confidence=_worst(*[d.confidence for d in ds]), subject_values=mappings, admissibility_inputs=adm,
        findings=findings, valuation=valuation, participation=copy.deepcopy(ds[0].participation),
        claim_value_ids=_uniq(v for d in ds for v in d.claim_value_ids),
        events=[M.EventDerivation(event_id=ev.event_id, derivation=d, event_type=ev.event_type, relations=labels[ev.event_id])
                for ev, d in parts])
    out = M.Derivation.from_dict(json.loads(json.dumps(der.to_dict())))
    errs = M.check_links(policy, out)
    if errs:
        raise AssertionError("derivation links: %s" % errs)
    return out


def mapping_event_id(claim: M.ClaimModel) -> str:
    """The mapping scope of a claim derived as ONE context (no two loss events): its single event, else the
    whole claim (P9 CLAIM_EVENT)."""
    return claim.events[0].event_id if len(claim.events) == 1 else "claim"


def derive(policy: M.PolicyModel, claim: M.ClaimModel, mapping: Optional[M.MappingResult] = None) -> M.Derivation:
    """PolicyModel x ClaimModel [x a validated P9 MappingResult] -> ONE validated Derivation (plan 9 S9).
    Deterministic, offline, never modifies its inputs; the same inputs always give the same output. With no
    mapping the P6 rules alone decide (unchanged); with one, each claim event reads ITS OWN mapping records
    as an additional gate (never contract evidence) — a record the mapping did not complete holds back every
    conclusion that depends on it."""
    if not isinstance(policy, M.PolicyModel) or not isinstance(claim, M.ClaimModel) or \
            (mapping is not None and not isinstance(mapping, M.MappingResult)):
        raise DerivationInputError("derive(policy: PolicyModel, claim: ClaimModel, mapping: MappingResult = None)")
    before = (json.dumps(policy.to_dict(), sort_keys=True), json.dumps(claim.to_dict(), sort_keys=True))
    view = (lambda eid: mapping.for_event(eid)) if mapping is not None else (lambda eid: None)   # noqa: E731
    loss = [(ev, cm) for ev, cm in _event_claims(claim) if _loss_facts(cm)]
    if len(loss) >= 2:
        out = _derive_events(policy, claim, loss, view)    # A27: never one context flattened across events
    elif len(loss) == 1:
        out = _Engine(policy, loss[0][1], mapping=view(loss[0][0].event_id)).run()   # one loss event
    else:
        out = _Engine(policy, claim, mapping=view(mapping_event_id(claim))).run()
    if (json.dumps(policy.to_dict(), sort_keys=True), json.dumps(claim.to_dict(), sort_keys=True)) != before:
        raise AssertionError("derive() modified its inputs")
    return out
