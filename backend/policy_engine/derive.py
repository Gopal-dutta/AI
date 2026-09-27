"""P6 — the Derivation engine (S9): PolicyModel x ClaimModel -> ONE Derivation.

The first stage that combines the policy (P1 model + P4 relations / references / state)
with the claim (P5 claim model) to derive claim-relevant policy conclusions. Deterministic,
offline, no provider call; reference knowledge comes from backend/data/policy_taxonomy.json
(candidates only — the policy's own structure and wording always outrank it).

    derive(policy, claim) -> Derivation      (validated, JSON round-trips, check_links clean)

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
    not breach, and a breach is never inferred
  * an excess is computed only when every base / reference is uniquely grounded in one
    explicit currency (stated rates only); a claim-amount base is fixed at assessment
  * missing inputs never yield a confident answer: requires_confirmation / conflict_unresolved
    / not_determined with the missing fact
  * no case, insurer or family literal: families, perils, stages and phrases live in the
    taxonomy and the ontology, never in this file
"""
from __future__ import annotations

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
                          [c for c in s.category_candidates if _s(c)], [(i.raw, i.partial) for i in s.identifiers])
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
        missing=()) -> M.DerivationInfo:
    pol, cl, rel = _uniq(policy_ids), _uniq(claim_ids), _uniq(relation_ids)
    if status == "resolved" and confidence in ("low", "unknown"):
        status = "requires_confirmation"
    return M.DerivationInfo(method=method, inputs=_uniq(pol + cl + rel), confidence=confidence, status=status,
                            policy_ids=pol, claim_ids=cl, relation_ids=rel, reason_codes=_uniq(reasons),
                            missing=_uniq(missing))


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


class _Engine:
    def __init__(self, policy: M.PolicyModel, claim: M.ClaimModel):
        self.p, self.c = policy, claim
        self.x = claim_context(claim)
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
        if not subs and occ != "true":
            if not x.subjects and not any(v == "true" for v in x.occurred.values()):
                # nothing says what was damaged: missing input, never a "different interest"
                d.engaged, d.reason, d.conf = "unknown", "FACT_MISSING", "low"
                d.why = "the claim evidence does not state what was damaged"
                self.miss("the damaged property / interest", "claim form / survey report", "FACT_MISSING", ["claim"])
                return
            d.engaged, d.reason = "false", "DIFFERENT_INTEREST"
            d.why = "no %s loss in the claim evidence" % key.replace("_", " ")
            return
        if occ == "false":
            d.engaged, d.reason, d.why = "false", "DIFFERENT_INTEREST", "the claim evidence states no %s loss" % key.replace("_", " ")
            return
        if check_claimed and clm == "false":
            d.engaged, d.reason = "false", "NOT_CLAIMED"
            d.why = "physical %s loss occurred, but the insured does not claim it" % key.replace("_", " ")
            return
        sm = [f for f in sec.subject_matters if _s(f)]
        if sm and subs:
            transit_any = info.get("regime") in _tx("conveyance_regimes") and set(sm) <= set(_tx("transit_subject_matters"))
            verdicts = ["exact" if transit_any else self.compat(s, sm) for s in subs]
            if all(v == "none" for v in verdicts):
                d.engaged, d.reason = "false", "NOT_INSURED_SUBJECT"
                d.why = "the section insures %s; the damaged subject is %s" % (", ".join(sm), ", ".join(
                    _uniq(f for s in subs for f in s.families)))
                return
            if any(v in ("unknown", "child") for v in verdicts) and not any(v in ("exact", "parent") for v in verdicts):
                d.conf = _worst(d.conf, "medium")
        regime = info.get("regime")
        reg = set(_entries("regimes").get(regime, [])) if regime else set()
        if regime in _tx("conveyance_regimes"):
            if x.stage:
                if x.stage not in reg:
                    d.engaged, d.reason = "false", "STAGE_NOT_TRIGGERED"
                    d.why = "loss stage %s is outside the transit regime" % x.stage
                    d.cl += x.stage_ids
                    return
            elif x.in_conveyance == "boundary":
                d.engaged, d.reason, d.why = "unknown", "FACT_MISSING", "whether the loss occurred in transit is not established"
                return
            elif x.in_conveyance != "true":
                d.engaged, d.reason, d.conf = "false", "STAGE_NOT_TRIGGERED", "medium"
                d.why = "no evidence that the loss occurred in transit (loss stage %s)" % (x.stage or x.stage_state)
                return
        elif regime:
            if x.stage and x.stage not in reg:
                d.engaged, d.reason = "false", "STAGE_NOT_TRIGGERED"
                d.why = "loss stage %s is outside the section's %s regime" % (x.stage, regime)
                d.cl += x.stage_ids
                return
            if not x.stage and x.in_conveyance == "true":
                d.engaged, d.reason = "false", "STAGE_NOT_TRIGGERED"
                d.why = "the loss occurred in a conveyance, outside the section's %s regime" % regime
                return
            if not x.stage:
                d.conf = _worst(d.conf, "medium")
        # peril response + cover indicators
        d.cl += x.peril_ids
        resp = info.get("response")
        groups = set(info.get("groups", []))
        grants, denies = set(), set()
        for v, g, state in self.indicators():
            if v.sid in (None, sec.sid) and state != "neutral":
                (grants if state == "grants" else denies).update(g)
                if set(g) & (x.direct | x.possible):
                    d.pol.append(v.vid)
        pgroups = {p: set(_entries("peril_groups").get(p, {}).get("direct", [])) for p in x.perils}
        denied_p = [p for p, g in pgroups.items() if g & denies and not g & grants]
        clash_p = [p for p, g in pgroups.items() if g & denies and g & grants]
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
            if resp == "named" and not (grants & (x.direct | x.possible)):
                d.engaged = "unknown"
                d.reason = "FACT_MISSING"
            return
        if resp == "all_risks" or (x.direct & grants):
            d.coverage = "covered"
            d.why = "accidental physical loss to insured property (%s)" % ", ".join(x.perils) if resp == "all_risks" \
                else "the policy grants cover for %s" % ", ".join(sorted(x.direct & grants))
        elif resp == "named":
            hit, maybe = x.direct & groups, x.possible & groups
            if hit:
                d.coverage = "covered"
                d.why = "%s responds to %s" % (self.family(sec), ", ".join(sorted(hit)))
            elif maybe:
                d.coverage, d.conf = "requires_confirmation", _worst(d.conf, "medium")
                d.why = "the peril may fall under %s — the wording decides" % ", ".join(sorted(maybe))
                d.reason = "PERIL_MAPPING_AMBIGUOUS"
            else:
                d.engaged, d.reason, d.coverage = "false", "PERIL_NOT_TRIGGERED", None
                d.why = "%s responds to %s; the loss peril is %s" % (self.family(sec), ", ".join(sorted(groups)) or "named perils",
                                                                      ", ".join(x.perils))
                return
        else:
            d.coverage, d.conf = "requires_confirmation", "low"
            d.why = "section family not characterised; its peril response is decided by its wording"
            d.reason = "WORDING_NOT_CHARACTERISED"
        if x.peril_state == "several":
            d.conf = _worst(d.conf, "medium")
        elif x.peril_state == "conflict":
            d.coverage, d.reason, d.conf = "requires_confirmation", "PERIL_MAPPING_AMBIGUOUS", "low"
            d.why = "claim statements name conflicting causes"
        d.responds = d.coverage == "covered"
        cond = _entries("section_conditions").get(self.family(sec) or "")
        if cond:
            spec = _entries("conditions")[cond]
            ev = [tt.fid for tt in x.texts if has(tt.text, spec["evidence_phrases"])]
            d.condition = dict(name=cond, met=bool(ev), ids=ev, phrase=spec["phrase"], resolves=spec["resolves"])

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
                d.responds = probe.responds
            elif kind == "consequential":
                self.eval_consequential(sec, d)
            elif kind == "liability":
                occ = x.occurred.get("liability", "unknown")
                d.cl += x.interest_ids.get("liability", [])
                if occ == "true" and x.claimed.get("liability") != "false":
                    d.engaged, d.reason, d.coverage = "true", "TRIGGER_MET", "covered"
                    d.why = "third-party loss in the claim evidence"
                elif occ == "true":
                    d.engaged, d.reason, d.why = "false", "NOT_CLAIMED", "third-party loss occurred but is not claimed"
                else:
                    physical = any(x.occurred.get(i) == "true" for i in ("material_damage", "money"))
                    d.engaged, d.reason = "false", "LIABILITY_NOT_MD" if physical else "TRIGGER_NOT_MET"
                    d.why = "no third-party loss in the claim evidence"
                    d.conf = "high" if occ == "false" else "medium"
            else:
                occ = x.occurred.get(sec.interest, "unknown")
                if occ == "true":
                    d.engaged, d.reason, d.coverage, d.conf = "true", "WORDING_NOT_CHARACTERISED", "requires_confirmation", "low"
                    d.why = "%s loss in the claim evidence; the section's response is decided by its wording" % sec.interest
                else:
                    d.engaged, d.reason, d.why = "false", "DIFFERENT_INTEREST", "no %s loss in the claim evidence" % sec.interest
        # consequential sections read the physical results; extensions attach to engaged physical cover
        for sec in self.p.sections:
            d = self.sec[sec.sid]
            if sec.insuring_status == "granted" and d.role == "extension":
                phys = [s for s, e in self.sec.items() if e.engaged == "true" and e.role == "primary"]
                d.engaged, d.reason = ("true", "TRIGGER_MET") if phys else ("false", "DIFFERENT_SECTION")
                d.why = "extension section attaches to %s" % ", ".join(phys) if phys else "no material-damage section is engaged"

    def eval_consequential(self, sec: M.Section, d: _Sec) -> None:
        x = self.x
        occ, clm = x.occurred.get(sec.interest, "unknown"), x.claimed.get(sec.interest, "unknown")
        if sec.interest == "increased_cost_of_working" and occ == "unknown":
            occ = x.occurred.get("business_interruption", "unknown")
        d.cl += x.interest_ids.get(sec.interest, []) + x.interest_ids.get("business_interruption", [])
        if occ != "true" and clm != "true":
            d.engaged, d.reason, d.why = "false", "BI_NOT_MD", "no business interruption in the claim evidence"
            d.conf = "high" if occ == "false" else "medium"
            return
        if clm == "false":
            d.engaged, d.reason, d.why = "false", "NOT_CLAIMED", "interruption occurred but is not claimed"
            return
        md = x.occurred.get("material_damage", "unknown")
        phys = [s for s in self.p.sections if self.kind_of.get(s.interest) == "physical" and s.sid in self.sec]
        responds = [s.sid for s in phys if self.sec[s.sid].responds]
        unsure = [s.sid for s in phys if self.sec[s.sid].engaged == "unknown"
                  or (self.sec[s.sid].coverage == "requires_confirmation")]
        d.pol += responds
        if md == "true" and responds:
            d.engaged, d.reason, d.coverage = "true", "TRIGGER_MET", "covered"
            d.why = "interruption following insured material damage (%s)" % ", ".join(responds)
        elif md == "true" and unsure:
            d.engaged, d.reason, d.coverage, d.conf = "unknown", "FACT_MISSING", "requires_confirmation", "medium"
            d.why = "whether the material damage is insured is not established"
            self.miss("whether the interruption follows insured material damage", "survey findings", "FACT_MISSING", d.cl)
        elif md == "unknown" and not responds:
            d.engaged, d.reason, d.coverage = "false", "TRIGGER_NOT_MET", None
            d.why = "the section responds only to interruption caused by insured material damage; none in the claim evidence"
            d.conf = "medium"
        else:
            d.engaged, d.reason, d.coverage = "false", "TRIGGER_NOT_MET", None
            d.why = "the section responds only to interruption caused by insured material damage; none in the claim evidence"

    # ── exclusions (presence != engagement != effect) ───────────────────────
    def exclusions(self) -> List[M.ExclusionDecision]:
        x, out = self.x, []
        for pr in self.p.provisions:
            if pr.provision_type != "exclusion":
                continue
            pol, cl = [pr.pid], []
            if pr.sid and self.sec.get(pr.sid) and self.sec[pr.sid].engaged != "true":
                out.append(M.ExclusionDecision(pid=pr.pid, present=True, engagement="not_triggered", effect="none",
                                               reason_code="DIFFERENT_SECTION", why="its section is not engaged",
                                               derivation=_tr("rule", pol + [pr.sid], reasons=["DIFFERENT_SECTION"],
                                                              status="resolved", confidence="high")))
                continue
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
            if gap:
                self.miss(gap, "failure analysis / technical report", "FACT_MISSING", [pr.pid] + cl)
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
            if eff == "excludes" or (eng in ("direct", "potential") and eff == "unknown_pending_facts"):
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
            return ("insufficient_facts", "unknown_pending_facts", "WORDING_NOT_CHARACTERISED",
                    "exclusion not characterised; its engagement is decided on its wording", "low", list(x.peril_ids), None, None)
        ep = set(concept.get("engaging_perils", []))
        ei = set(concept.get("engaging_interests", []))
        cp = concept.get("cause_phrases")
        cl = list(x.peril_ids)
        claimed_ints = {k for k, v in x.claimed.items() if v == "true"}
        if ei and ei & claimed_ints:
            return ("direct", "restricts", "TRIGGER_MET", "the insured claims %s; this section's cover does not extend to it"
                    % ", ".join(sorted(ei & claimed_ints)), "high", cl, concept, None)
        if not ep:
            return ("not_triggered", "none", "PERIL_NOT_TRIGGERED", "no claim fact corresponds to %s" % concept["phrase"],
                    "high", cl, concept, None)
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
            reasons = [self.sec[s.sid].reason for s in self.p.sections if sub in self.subjects_for(s)]
            m.status, m.reason = "not_insured", (reasons[0] if reasons else "NOT_INSURED_SUBJECT")
            m.why = "no engaged section insures the damaged subject"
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
        md_live = [s for s, d in self.sec.items() if d.engaged == "true" and d.role == "primary"]
        md_cov = any(self.sec[s].coverage == "covered" for s in md_live)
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
            section_ok = sid is None or (self.sec.get(sid) and (self.sec[sid].engaged == "true" or
                                                                self.sec[sid].role == "extension"))
            if sid and sid in self.sec:
                pol.append(sid)
            trig_reason, question = "TRIGGER_NOT_MET", None
            if not section_ok:
                dims["triggered"], trig_reason = "false", "DIFFERENT_SECTION"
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
                    dims["triggered"] = "true" if md_live and md_cov else "unknown" if md_live else "false"
                    trig_reason = "TRIGGER_MET" if dims["triggered"] == "true" else "TRIGGER_NOT_MET"
                    cl += [s.ref for s in x.subjects if s.interest == "material_damage"]
                elif kind == "expense_evidenced":
                    ev = exp is not None and "true" in (exp.incurred, exp.claimed)
                    dims["triggered"] = "true" if ev and md_live else "false"
                    trig_reason = "TRIGGER_MET" if ev else "TRIGGER_NOT_MET"
                elif kind == "stage":
                    ok = x.stage in spec.get("stages", [])
                    dims["triggered"] = "true" if ok and md_live else "false"
                    trig_reason = "TRIGGER_MET" if ok else spec.get("reason", "STAGE_NOT_TRIGGERED")
                    cl += x.stage_ids
                elif kind == "claim_phrases":
                    hits = [tt.fid for tt in x.texts if has(tt.text, spec.get("phrases", []))]
                    dims["triggered"] = "true" if hits and md_live else "false"
                    trig_reason = "TRIGGER_MET" if hits else "TRIGGER_NOT_MET"
                    cl += hits
                elif kind == "subject":
                    hits = [s.ref for s in x.subjects if set(s.families) & set(spec.get("subjects", []))]
                    dims["triggered"] = "true" if hits else "false"
                    trig_reason = "TRIGGER_MET" if hits else "TRIGGER_NOT_MET"
                    cl += hits
                question = spec.get("question")
            conf = "high"
            if dims["granted"] == "false":
                st, reason, why = "not_granted", "NOT_GRANTED", "limit printed %s" % state.replace("_", " ")
            elif dims["triggered"] == "false":
                st, reason = "not_triggered", trig_reason
                why = {"DIFFERENT_SECTION": "its section is not engaged by the loss",
                       "LOCATION_NOT_TRIGGERED": "no claim evidence places the property where the extension responds",
                       "STAGE_NOT_TRIGGERED": "the loss stage is not the one the extension responds to"}.get(
                    reason, "no claim evidence of the circumstance the extension responds to")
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
                    st, reason, why = "not_determined", trig_reason if trig_reason != "TRIGGER_NOT_MET" else "FACT_MISSING", \
                        "its trigger is not characterised / not established"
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
            out.append(M.AddonDecision(pid=ref, state=st, reason_code=reason, why=why, dims=dims,
                                       derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], reasons=[reason],
                                                      status=status, confidence=conf,
                                                      missing=[question] if question and st == "not_determined" else [])))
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
            regime_src, regime = None, None
            stated = [s for s in (v.scopes.stage_scope if v.scopes else []) if _s(s)]
            if stated:
                regime_src, regime = "stated", set(stated)
            elif d is not None and self.sec_info(self.secs[v.sid]).get("regime"):
                regime_src = "section"
                regime = set(_entries("regimes")[self.sec_info(self.secs[v.sid])["regime"]])
            elif v.sid is None:
                refs = [pr for pr in self.p.provisions if has(v.label, [pr.title], negation=False)]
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
            elif peril_scope and x.perils and not set(peril_scope) & set(x.perils):
                state, reason, why, conf = "not_triggered", "PERIL_NOT_TRIGGERED", "limit stated for %s only" % ", ".join(peril_scope), "high"
            elif d is not None and d.engaged == "unknown":
                state, reason, why, conf = "not_determined", "FACT_MISSING", "whether its section responds is not established", "low"
            elif d is not None and d.engaged != "true" and kind != "conveyance":
                state, reason, conf = "not_triggered", d.reason if d.reason != "TRIGGER_MET" else "DIFFERENT_SECTION", d.conf
                why = "its section is not engaged (%s)" % (d.why or d.reason)
            elif kind == "conveyance":
                state, reason, why, conf, extra = self._conveyance(v, d)
                cl += extra
            elif kind == "location":
                if x.in_conveyance == "true":
                    state, reason, why, conf = "not_triggered", "LOCATION_NOT_TRIGGERED", "the loss occurred in a conveyance, not at a location", "high"
                    cl += x.stage_ids
                elif regime and x.stage and x.stage not in regime:
                    state, reason, conf = "not_triggered", "STAGE_NOT_TRIGGERED", "high" if regime_src != "clause" else "medium"
                    why = "loss stage %s is outside the limit's %s regime" % (x.stage, "clause" if regime_src == "clause" else "stated")
                    cl += x.stage_ids
                elif tied and d is not None and d.engaged == "true":
                    state, reason, why, conf = "triggered", "TRIGGER_MET", "a per-location cap on the operative value; the loss is at a location", "high"
                else:
                    state, reason, conf = "potentially_applicable", "WORDING_AMBIGUOUS", "medium"
                    why = "the clause's trigger depends on its full wording" if regime_src == "clause" else \
                        "its relationship to the operative value is not stated"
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
                hit = any(set(_tx("person_subjects")) & set(s.families) for s in x.subjects)
                state, reason, why, conf = ("triggered", "TRIGGER_MET", "bodily injury in the claim evidence", "high") if hit else \
                    ("not_triggered", "TRIGGER_NOT_MET", "no bodily injury in the claim evidence", "medium")
            elif kind == "liability":
                if d is not None and d.engaged == "true":
                    state, reason, why, conf = "triggered", "TRIGGER_MET", "the liability section is engaged", "high"
                else:
                    state, reason, why, conf = "not_triggered", "LIABILITY_NOT_MD", "no liability claim", "medium"
            elif d is not None and d.engaged == "true":
                state, reason, why, conf = "potentially_applicable", "WORDING_NOT_CHARACTERISED", "limit wording not characterised", "low"
            status = {"triggered": "resolved", "not_triggered": "resolved", "potentially_applicable": "requires_confirmation",
                      "not_determined": "unknown"}[state]
            if state == "triggered" and conf == "low":
                conf = "medium"
            scope = M.Scopes(section_scope=[v.sid] if v.sid else [], stage_scope=sorted(regime) if regime else [],
                             peril_scope=list(peril_scope))
            out.append(M.SublimitDecision(
                vid=v.vid, state=state, reason_code=reason, why=why, limit_kind=kind, relationship=relationship,
                trigger=self._trigger_text(kind, v, regime_src), scope=scope, amount=v.amount, raw=v.raw,
                currency=v.currency,
                derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], rel, [reason], status, conf)))
        return out

    def _trigger_text(self, kind: str, v: M.Value, src: Optional[str]) -> str:
        base = {"conveyance": "loss while carried in a conveyance%s" % (" (%s)" % ", ".join(sorted(self._modes(v))) if self._modes(v) else ""),
                "location": "loss / accumulation at one location" + (" (regime from the named clause; wording-dependent)" if src == "clause" else ""),
                "event": "each loss event", "item": "each item", "aggregate": "aggregate of losses", "person": "each person injured",
                "liability": "third-party liability", "expense_extension": "the extension's own circumstance",
                "time": "a time period", "other": "not characterised"}
        return base.get(kind, "not characterised")

    def _modes(self, v: M.Value) -> Set[str]:
        return {m for m, words in _entries("conveyance_modes").items() if has(v.label, words, negation=False)}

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
        if x.stage:
            return "not_triggered", "STAGE_NOT_TRIGGERED", "loss stage %s is not carriage" % x.stage, "high", x.stage_ids
        return "not_triggered", "STAGE_NOT_TRIGGERED", "no evidence that the loss occurred in a conveyance (stage %s)" % x.stage_state, \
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
            if pr.sid and self.sec.get(pr.sid) and self.sec[pr.sid].engaged != "true":
                applicable, reason, why, conf = "false", "DIFFERENT_SECTION", "its section is not engaged", "high"
                pol.append(pr.sid)
            elif spec:
                stages = set(spec.get("stages", []))
                if not stages:
                    applicable, reason, why, conf = "true", "TRIGGER_MET", "applies whatever the loss stage", "medium"
                elif x.stage in stages:
                    applicable, reason, why, conf = "true", "TRIGGER_MET", "loss stage %s is within its scope" % x.stage, "high"
                    cl += x.stage_ids
                elif x.stage:
                    applicable, reason, why, conf = "false", "STAGE_NOT_TRIGGERED", "loss stage %s is outside its scope" % x.stage, "high"
                    cl += x.stage_ids
                else:
                    applicable, reason, why, conf = "unknown", "FACT_MISSING", "the loss stage is not established", "medium"
                if applicable != "false":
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
    def _excess_scope(self, v: M.Value) -> dict:
        perils, stages, cats = set(), set(), set()
        if v.scopes:
            groups = _entries("peril_groups")
            for p in v.scopes.peril_scope:
                if _s(p):
                    perils |= set(groups.get(p, {}).get("direct", []))
            stages |= {s for s in v.scopes.stage_scope if _s(s)}
        for rid, r in self.relations(("deductible_for",), source=v.vid):
            if r.target.startswith("stage:") and r.target[6:] in O.values("risk_stage"):
                stages.add(r.target[6:])
            elif r.target.startswith("peril:"):
                perils |= set(_entries("peril_groups").get(r.target[6:], {}).get("direct", [])) or {r.target[6:]}
        mk = _entries("excess_condition_markers")
        for ent in _tx("excess_peril_signals"):
            for p, i, words in find(v.label, ent["signals"], negation=False):
                n = len(_norm(p).split())
                after = words[i + n:i + n + 3]
                before = " ".join(words[max(0, i - 4):i])
                if any(a in mk["after"] for a in after) or any(before.endswith(_norm(b)) for b in mk["before"]):
                    perils |= set(ent["groups"])
        for ent in _tx("excess_stage_signals"):
            if has(v.label, ent["signals"], negation=False):
                stages |= set(ent["stages"])
        for c, words in _entries("property_category_signals").items():
            if has(v.label, words, negation=False):
                cats.add(c)
        return dict(perils=perils, stages=stages, cats=cats)

    def _excess_match(self, sc: dict) -> Tuple[str, str, str]:
        """(overall yes|maybe|no, peril yes|maybe|no|-, why)."""
        x = self.x
        pm = sm = "-"
        if sc["perils"]:
            pm = "yes" if sc["perils"] & x.direct else "maybe" if (x.peril_state in ("unknown", "conflict")
                                                                    or sc["perils"] & x.possible) else "no"
        if sc["stages"]:
            sm = ("yes" if x.stage in sc["stages"] else "no") if x.stage else "maybe"
        parts = [p for p in (pm, sm) if p != "-"]
        overall = "yes" if "yes" in parts else "maybe" if "maybe" in parts else "no" if parts else "yes"
        j = lambda xs: ", ".join(sorted(xs)) or "not established"
        said = []                                   # a readable account: this becomes a rejection's 'why'
        if pm != "-":
            said.append("scoped to %s; the loss peril is %s%s" % (j(sc["perils"]), j(x.direct),
                                                                 "" if pm != "maybe" else " (not settled)"))
        if sm != "-":
            said.append("scoped to the %s stage; the loss stage is %s" % (j(sc["stages"]), x.stage or "not established"))
        if sc["cats"]:
            sub_cats = {c for s in x.subjects for c in s.categories}
            cm = "yes" if sub_cats & sc["cats"] else "no" if sub_cats and all(s.categories for s in x.subjects) else "maybe"
            order = ["no", "maybe", "yes"]
            overall = min(overall, cm, key=order.index)
            said.append("scoped to %s; the damaged item is %s" % (j(sc["cats"]), j(sub_cats)))
        why = "; ".join(said) or "a general excess (no peril, stage or item scope)"
        return overall, pm, why

    def excess_for(self, sid: Optional[str], pool: List[M.Value]) -> M.ExcessDecision:
        x = self.x
        if not pool:
            return M.ExcessDecision(status="none", sid=sid, reason_code="TRIGGER_NOT_MET",
                                    why="no excess provision for the engaged section",
                                    derivation=_tr("rule", [sid] if sid else [], ["claim"], reasons=["TRIGGER_NOT_MET"],
                                                   status="resolved", confidence="high"))
        scored = []
        for v in pool:
            sc = self._excess_scope(v)
            overall, pm, why = self._excess_match(sc)
            spec = 0 if pm == "yes" else 1 if (sc["stages"] or sc["cats"] or sc["perils"]) else 2
            width = len(sc["stages"]) if sc["stages"] else (len(sc["cats"]) if sc["cats"] else 999)
            scored.append(dict(v=v, sc=sc, overall=overall, pm=pm, why=why, rank=(spec, width)))
        cand = [s for s in scored if s["overall"] in ("yes", "maybe")]
        rejected = []
        for s in scored:
            if s["overall"] == "no":
                code = "PERIL_NOT_TRIGGERED" if s["pm"] == "no" and not s["sc"]["stages"] else \
                    "NOT_INSURED_SUBJECT" if s["sc"]["cats"] and not (s["sc"]["stages"] or s["sc"]["perils"]) else "STAGE_NOT_TRIGGERED"
                rejected.append(M.Rejection(ref=s["v"].vid, reason_code=code, why=s["why"]))
        cl = x.peril_ids + x.stage_ids + [s.ref for s in x.subjects]
        pol = [s["v"].vid for s in scored] + ([sid] if sid else [])
        if not cand:
            return M.ExcessDecision(status="not_determined", sid=sid, reason_code="TRIGGER_NOT_MET", rejected=rejected,
                                    why="no excess provision matches the loss",
                                    derivation=_tr("claim_policy_derivation", pol, cl or ["claim"], reasons=["TRIGGER_NOT_MET"],
                                                   status="unknown", confidence="medium"))
        ids = [s["v"].vid for s in cand]
        peril_yes = [s for s in cand if s["pm"] == "yes"]
        sel, reason, missing, conf, why = None, None, None, "high", ""
        if len(peril_yes) == 1:
            sel = peril_yes[0]
            reason = "SPECIFIC_PERIL_OVERRIDES" if len(cand) > 1 else "TRIGGER_MET"
            why = "the %s provision is specific to the loss peril" % sel["v"].label
            rejected += [M.Rejection(ref=s["v"].vid, reason_code="SPECIFIC_PERIL_OVERRIDES",
                                     why="overridden by the peril-specific excess") for s in cand if s is not sel]
        elif len(peril_yes) > 1:
            return self._excess_rc(sid, [s["v"].vid for s in peril_yes], "which peril-specific excess applies to the loss cause",
                                   pol, cl, rejected)
        else:
            peril_maybe = [s for s in cand if s["pm"] == "maybe"]
            if peril_maybe:
                others = sorted([s for s in cand if s not in peril_maybe and s["overall"] == "yes"], key=lambda s: s["rank"])
                ids2 = [s["v"].vid for s in peril_maybe + others[:1]]
                if len(ids2) >= 2:
                    self.miss("cause of loss (a peril-specific excess may apply)", "survey findings", "FACT_MISSING", ids2)
                    return self._excess_rc(sid, ids2, "the loss cause (a peril-specific excess may apply)", pol, cl, rejected)
            yes = sorted([s for s in cand if s["overall"] == "yes"], key=lambda s: s["rank"])
            maybe = [s for s in cand if s["overall"] == "maybe"]
            best = yes[0] if yes else None
            if best and len(yes) > 1 and yes[1]["rank"] == best["rank"]:
                return self._excess_rc(sid, [s["v"].vid for s in yes if s["rank"] == best["rank"]],
                                       "which excess provision governs", pol, cl, rejected)
            override = [m for m in maybe if not best or m["rank"] < best["rank"]]
            if override:
                opts = ([best] if best else []) + sorted(override, key=lambda s: s["rank"])
                if len(opts) >= 2:
                    q = self._stage_question(opts)
                    self.miss(q, "project records / commissioning log", "FACT_MISSING", [s["v"].vid for s in opts])
                    return self._excess_rc(sid, [s["v"].vid for s in opts], q, pol, cl, rejected)
                sel, reason, conf = opts[0], "TRIGGER_MET", "medium"
                why = "the only excess that can apply; its condition is not confirmed"
            elif best:
                sel, reason = best, "TRIGGER_MET"
                why = "the most specific excess whose condition the loss meets"
                rejected += [M.Rejection(ref=s["v"].vid, reason_code="MORE_SPECIFIC_GOVERNS",
                                         why="a more specific excess provision governs") for s in cand if s is not best]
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

    def _stage_question(self, opts: List[dict]) -> str:
        qs = _entries("stage_questions")
        for s in sorted(opts, key=lambda s: s["rank"]):
            for st in O.values("risk_stage"):
                if st in s["sc"]["stages"] and st in qs:
                    return qs[st]
        return "the risk stage on the loss date"

    def _excess_rc(self, sid, ids, missing, pol, cl, rejected) -> M.ExcessDecision:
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
                                  reasons=[], missing=notes)
            return comp
        code = g.reason_code or "FORMULA_BASE_UNRESOLVED"
        comp.status, comp.reason_code = (g.resolution_status if g.resolution_status in ("ambiguous", "unresolved") else "unresolved"), code
        if claim_base:
            why.append("the claim-amount base is fixed at assessment, not in the policy")
        comp.derivation = _tr("rule", pol, reasons=[code], status="unknown", confidence="low", missing=why + notes)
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
                if d is not None and d.engaged != "true":
                    code = d.reason if d.reason not in ("TRIGGER_MET",) else "DIFFERENT_SECTION"
                    why = "its section is not engaged: %s" % (d.why or d.reason)
                    pol.append(v.sid)
                elif v.sid is None:
                    code, why = "DIFFERENT_SECTION", "a value outside the engaged sections"
                elif ov.status == "none" and d is not None and d.role == "consequential":
                    code, why = d.reason, d.why
                elif v.value_state in _NOT_INSURED:
                    code, why = "NOT_INSURED_SUBJECT", "declared %s" % v.value_state.replace("_", " ")
                else:
                    fams = self.subj_of_value(v)[0]
                    code = "NOT_INSURED_SUBJECT"
                    why = "measures %s, not the damaged subject" % (", ".join(fams) or v.label)
            status = "resolved" if role != "operative_primary_candidate" else "requires_confirmation"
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
        excl = self.exclusions()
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
        addons = self.addons()
        limits = self.limits(ov, {a.pid: a for a in addons})
        warr = self.warranties()
        excess, excesses = self.excesses()
        roles = self.roles(ov, unconfirmed)
        val = self.valuation(ov)

        # coverage (per section, then overall) — coverage is never admissibility
        live = [d for d in self.sec.values() if d.engaged == "true" and d.role != "extension"]
        covs = [d.coverage for d in live if d.coverage]
        if position in ("after_expiry", "before_inception"):
            coverage = "requires_confirmation"
        elif position == "in_break":
            coverage = "not_granted"
        elif live:
            if "requires_confirmation" in covs:
                coverage = "requires_confirmation"
            elif "covered" in covs:
                coverage = "covered"
            elif "excluded" in covs:
                coverage = "excluded"
            else:
                coverage = "not_determined"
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
            put("policy_period", "not_supplied")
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
        put("coverage", cov_out, None if cov_out == "ok" else "NOT_GRANTED" if coverage == "not_granted" else "WORDING_AMBIGUOUS"
            if coverage == "requires_confirmation" else None, "coverage status %s" % coverage)
        if live:
            put("claimed_interest", "ok")
        elif any(d.engaged == "unknown" for d in self.sec.values()):
            put("claimed_interest", "requires_confirmation", "FACT_MISSING", "whether a covered interest is claimed is open")
        elif any(d.reason == "NOT_CLAIMED" for d in self.sec.values()):
            put("claimed_interest", "fails", "NOT_CLAIMED", "the insured claims no interest an engaged section covers")
        else:
            put("claimed_interest", "ok")
        ms = [m for m in self.maps if m.interest in ("material_damage", "money", None)]
        if ms and all(m.status == "not_insured" for m in ms):
            put("insured_subject", "fails", "NOT_INSURED_SUBJECT", ms[0].why, [m.subject.ref for m in ms])
        elif any(m.status == "not_found" for m in ms) and not any(m.vids for m in ms):
            put("insured_subject", "requires_confirmation", "NOT_INSURED_SUBJECT", None, [m.subject.ref for m in ms])
        else:
            put("insured_subject", "ok")
        op_out = {"resolved": "ok", "resolved_per_subject": "ok", "none": "ok", "conflict_unresolved": "not_determined",
                  "item_unresolved": "requires_confirmation", "requires_confirmation": "requires_confirmation",
                  "not_determined": "not_determined"}[ov.status]
        put("operative_value", op_out, None if op_out == "ok" else ov.reason_code, ov.why, ov.vids)
        e_direct = [e for e in excl if e.engagement == "direct" and e.effect == "excludes"]
        e_pot = [e for e in excl if e.engagement in ("potential", "direct") and e.effect == "unknown_pending_facts"]
        put("exclusions", "fails" if e_direct else "requires_confirmation" if e_pot else "ok",
            "TRIGGER_MET" if e_direct or e_pot else None, None, [e.pid for e in e_direct + e_pot])
        material = set(_tx("material_provision_types"))
        w_open = [w for w in warr if w.applicable == "true" and w.compliance == "unknown" and w.provision_type in material]
        w_breach = [w for w in warr if w.compliance == "breached"]
        put("warranties_conditions", "fails" if w_breach else "requires_confirmation" if w_open else "ok",
            "FACT_MISSING" if w_open else None, None, [w.pid for w in w_open])
        conds = [d for d in live if d.condition and not d.condition["met"]]
        for d in conds:
            self.miss(d.condition["phrase"], d.condition["resolves"], "FACT_MISSING", [d.sid])
        put("trigger_conditions", "requires_confirmation" if conds else "ok", "FACT_MISSING" if conds else None,
            "; ".join(d.condition["phrase"] for d in conds) or None, [d.sid for d in conds])
        outs = [a.outcome for a in adm]
        admissibility = "prima_facie_not_admissible" if "fails" in outs else "not_determined" if "not_determined" in outs \
            else "requires_confirmation" if "requires_confirmation" in outs else "prima_facie_admissible"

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

    def _sec_decision(self, s: M.Section) -> M.SectionDecision:
        d = self.sec[s.sid]
        status = "resolved" if d.engaged in ("true", "false") and d.conf in ("high", "medium") else "unknown"
        return M.SectionDecision(sid=s.sid, engaged=d.engaged, reason_code=d.reason, why=d.why or None,
                                 coverage=d.coverage if d.engaged == "true" else ("not_granted" if d.coverage == "not_granted" else None),
                                 role=d.role, derivation=_tr("claim_policy_derivation", d.pol, d.cl or ["claim"],
                                                             reasons=[d.reason], status=status, confidence=d.conf))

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


def derive(policy: M.PolicyModel, claim: M.ClaimModel) -> M.Derivation:
    """PolicyModel x ClaimModel -> ONE validated Derivation (plan 9 S9). Deterministic,
    offline, never modifies its inputs; the same inputs always give the same output."""
    if not isinstance(policy, M.PolicyModel) or not isinstance(claim, M.ClaimModel):
        raise DerivationInputError("derive(policy: PolicyModel, claim: ClaimModel)")
    before = (json.dumps(policy.to_dict(), sort_keys=True), json.dumps(claim.to_dict(), sort_keys=True))
    out = _Engine(policy, claim).run()
    if (json.dumps(policy.to_dict(), sort_keys=True), json.dumps(claim.to_dict(), sort_keys=True)) != before:
        raise AssertionError("derive() modified its inputs")
    return out
