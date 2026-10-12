"""Policy Intelligence Engine — data model (P1).

Three structurally separate objects (plan §2.3):

    PolicyModel   what the policy / endorsement documents SAY (facts, with origin)
    ClaimModel    what the claim documents SAY about the loss (claim-side only)
    Derivation    what the engine CONCLUDES by combining the two (refers by id)

Nothing here extracts, parses or selects: it is the contract every later stage
reads and writes. Every record round-trips through JSON (to_dict / from_dict)
without loss, rejects unknown keys, checks CLOSED vocabularies, and keeps unseen
DOMAIN terms verbatim as UnknownTerm (never coerced to the nearest known term).

Invariants enforced here (the rest of the plan builds on them):
  * origin (WHERE evidence came from) is separate from derivation (HOW a conclusion
    was reached); a non-direct derivation names its inputs
  * value_concept is stored on a value; derivation_role lives only in a Derivation
  * currency is grounded (code + evidence) or unknown — never defaulted; a converted
    amount needs a stated exchange rate
  * a policy-side value (policy_si, si_component, sublimit, addon_limit,
    liability_limit, deductible) needs a policy / endorsement origin; a claim-side
    amount can never be one of those concepts
  * a strong endorsement effect needs target + effective period + confirmed scope +
    modifying wording; same policy number or a later date never suffices
  * a section's heading_present and insuring_status are independent
  * applicable_sections is always a list; an engaged section must be granted
  * an actual phase period needs its own evidence (an allowed duration never becomes one)
"""
from __future__ import annotations

import dataclasses
import re
import typing
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from backend.policy_engine import ontology as O
from backend.policy_engine.ontology import OntologyError, Term, UnknownTerm


class ModelError(ValueError):
    """A record that breaks the model contract."""


# ── field helpers ────────────────────────────────────────────────────────────
def C(key: str, default=dataclasses.MISSING):
    """A field restricted to a CLOSED ontology vocabulary."""
    return field(default=default, metadata={"control": key})


def D(key: str, default=dataclasses.MISSING, factory=None):
    """A field holding DOMAIN terms (listed string or UnknownTerm)."""
    if factory is not None:
        return field(default_factory=factory, metadata={"domain": key})
    return field(default=default, metadata={"domain": key})


def J(name: str, default=None):
    """A field whose JSON key differs from its Python name ('from' is reserved)."""
    return field(default=default, metadata={"json": name})


def L():
    return field(default_factory=list)


def CL(key: str):
    """A list field whose items are restricted to a CLOSED ontology vocabulary."""
    return field(default_factory=list, metadata={"control": key})


_ISO = re.compile(r"^[A-Z]{3}$")


# ── serialisation (generic, driven by type hints + field metadata) ───────────
class _Rec:
    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for f in dataclasses.fields(self):
            v = getattr(self, f.name)
            required = (f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING)                 or f.metadata.get("required")
            if not required and (v is None or v == [] or v == {}):
                continue                     # an unset optional field: omitted, restored as default
            out[f.metadata.get("json", f.name)] = _dump(v)
        return out

    @classmethod
    def from_dict(cls, d: Dict[str, Any], where: str = ""):
        where = where or cls.__name__
        if not isinstance(d, dict):
            raise ModelError("%s: expected an object, got %r" % (where, type(d).__name__))
        hints = typing.get_type_hints(cls)
        names = {f.metadata.get("json", f.name): f for f in dataclasses.fields(cls)}
        extra = set(d) - set(names)
        if extra:
            raise ModelError("%s: unknown key(s) %s" % (where, sorted(extra)))
        kw = {}
        for jname, f in names.items():
            if jname in d:
                kw[f.name] = _load(hints[f.name], d[jname], f.metadata, "%s.%s" % (where, jname))
        try:
            obj = cls(**kw)
        except TypeError as e:
            raise ModelError("%s: %s" % (where, e))
        for f in dataclasses.fields(cls):
            if f.metadata.get("required") and getattr(obj, f.name) is None:
                raise ModelError("%s: %s is required" % (where, f.metadata.get("json", f.name)))
        obj.validate(where)
        return obj

    def validate(self, where: str = "") -> None:
        """Vocabulary checks on every field; subclasses add their invariants."""
        for f in dataclasses.fields(self):
            v = getattr(self, f.name)
            key = f.metadata.get("control")
            if key and v is not None:
                for item in (v if isinstance(v, list) else [v]):
                    O.check_control(key, item, "%s.%s" % (where or type(self).__name__, f.name))
            key = f.metadata.get("domain")
            if key and v is not None:
                for item in (v if isinstance(v, list) else [v]):
                    if isinstance(item, UnknownTerm):
                        if item.value in O.values(key):
                            raise OntologyError("%s.%s: %r is listed; write it plainly" % (where, f.name, item.value))
                    elif item not in O.values(key):
                        raise OntologyError("%s.%s: %r is not a listed %s value — use UnknownTerm"
                                            % (where, f.name, item, key))


def _dump(v: Any) -> Any:
    if isinstance(v, _Rec):
        return v.to_dict()
    if isinstance(v, UnknownTerm):
        return v.to_dict()
    if isinstance(v, list):
        return [_dump(x) for x in v]
    if isinstance(v, dict):
        return {k: _dump(x) for k, x in v.items()}
    return v


def _load(tp: Any, raw: Any, meta: Dict[str, Any], where: str) -> Any:
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin is typing.Union and type(None) in args:            # Optional[X]
        if raw is None:
            return None
        inner = [a for a in args if a is not type(None)]
        return _load(inner[0] if len(inner) == 1 else typing.Union[tuple(inner)], raw, meta, where)
    if origin in (list, List):
        if not isinstance(raw, list):
            raise ModelError("%s: expected a list" % where)
        return [_load(args[0], x, meta, "%s[%d]" % (where, i)) for i, x in enumerate(raw)]
    if "domain" in meta:                                        # Term
        return O.parse_term(meta["domain"], raw, where)
    if isinstance(tp, type) and issubclass(tp, _Rec):
        return tp.from_dict(raw, where)
    if tp is Any or origin in (dict, Dict):
        return raw
    if tp is bool and not isinstance(raw, bool):
        raise ModelError("%s: expected true / false" % where)
    if tp is float and not isinstance(raw, (int, float)) or tp is float and isinstance(raw, bool):
        raise ModelError("%s: expected a number" % where)
    if tp is int and (not isinstance(raw, int) or isinstance(raw, bool)):
        raise ModelError("%s: expected an integer" % where)
    if tp is str and not isinstance(raw, str):
        raise ModelError("%s: expected a string" % where)
    return float(raw) if tp is float else raw


# ═════════════════════════════════════════════════════════════════════════════
# Shared records
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class Evidence(_Rec):
    document_id: Optional[str] = None
    page: Optional[int] = None
    cell: Optional[str] = None
    quote: Optional[str] = None

    def validate(self, where=""):
        super().validate(where)
        if self.page is None and not self.cell and not self.quote:
            raise ModelError("%s: evidence needs a page, a cell or a quote" % where)


@dataclass
class Currency(_Rec):
    code: Optional[str]
    status: str = C("currency_status")
    evidence: Optional[Evidence] = None

    def validate(self, where=""):
        super().validate(where)
        if self.status == "explicit":
            if not (self.code and _ISO.match(self.code)) or self.evidence is None:
                raise ModelError("%s: explicit currency needs an ISO code AND evidence — never a default" % where)
        elif self.code is not None or self.evidence is not None:
            raise ModelError("%s: unknown currency carries neither code nor evidence" % where)

    @staticmethod
    def unknown() -> "Currency":
        return Currency(code=None, status="unknown")


@dataclass
class ExchangeRate(_Rec):
    """A rate the documents STATE (never looked up). from_code -> to_code, both
    explicit when given; a conversion without a stated rate is not made (P3)."""
    rate: float
    evidence: Evidence
    from_code: Optional[str] = None
    to_code: Optional[str] = None

    def validate(self, where=""):
        super().validate(where)
        for c in (self.from_code, self.to_code):
            if c is not None and not _ISO.match(c):
                raise ModelError("%s: exchange-rate currencies are ISO codes, got %r" % (where, c))
        if self.from_code and self.from_code == self.to_code:
            raise ModelError("%s: an exchange rate converts between two different currencies" % where)


@dataclass
class Origin(_Rec):
    """WHERE the evidence came from. Never a derived state."""
    source_type: str = C("source_type")
    document_id: Optional[str] = None
    document_role: Optional[str] = C("document_role", None)
    page: Optional[int] = None
    cell: Optional[str] = None
    quote: Optional[str] = None
    source_refs: List[str] = L()
    grounding: Optional[str] = C("grounding", None)


@dataclass
class DerivationInfo(_Rec):
    """HOW a conclusion was produced. Anything but 'direct' names its inputs. P6 adds the
    trail of a derived conclusion: which policy nodes, claim facts and relations it rests
    on, the reason codes behind it, where it stands (conclusion_status) and what is missing.
    `missing` holds ONLY genuinely missing dependencies (each is also a declared
    MissingInfo fact of its Derivation); an evidence or explanation note — a stated-rate
    conversion, why a base waits for assessment — goes to `notes`, never to `missing`."""
    method: str = C("derivation_method")
    inputs: List[str] = L()
    output: Optional[str] = None
    confidence: Optional[str] = C("confidence", None)
    status: Optional[str] = C("conclusion_status", None)
    policy_ids: List[str] = L()
    claim_ids: List[str] = L()
    relation_ids: List[str] = L()
    reason_codes: List[str] = CL("reason_code")
    missing: List[str] = L()
    notes: List[str] = L()
    # P9 (additive): the mapping records (MappingRecord.mapping_id) a conclusion read — the audit
    # trail claim fact -> mapping record -> policy record -> deterministic derivation
    mapping_ids: List[str] = L()

    def validate(self, where=""):
        super().validate(where)
        if self.method != "direct" and not self.inputs:
            raise ModelError("%s: a %s derivation must name its input evidence" % (where, self.method))
        if self.status == "resolved" and self.confidence in ("low", "unknown"):
            raise ModelError("%s: a %s-confidence conclusion is never 'resolved'" % (where, self.confidence))


@dataclass
class Scopes(_Rec):
    """Scope dimensions a policy STATES (never inferred). stage_scope lists the stages the wording
    names literally; stage_boundary the stages at the EDGE of that stated scope whose inclusion the
    wording leaves to itself (A23 for a stated scope): a loss there is 'maybe', never 'yes' or 'no'.
    A stage in neither lies outside the stated scope."""
    section_scope: List[str] = L()
    interest_scope: List[str] = C("section_interest", None)
    property_scope: List[Term] = D("subject_matter", factory=list)
    item_scope: List[str] = L()
    location_scope: List[str] = L()
    peril_scope: List[Term] = D("normalized_peril", factory=list)
    stage_scope: List[Term] = D("risk_stage", factory=list)
    time_scope: List[str] = L()
    territorial_scope: List[str] = L()
    transit_scope: List[str] = L()
    expense_scope: List[Term] = D("expense_head", factory=list)
    stage_boundary: List[Term] = D("risk_stage", factory=list)

    def __post_init__(self):
        if self.interest_scope is None:
            self.interest_scope = []

    def validate(self, where=""):
        super().validate(where)
        if self.stage_boundary and not self.stage_scope:
            raise ModelError("%s: a stage boundary is the edge of a STATED stage scope — it needs stage_scope" % where)
        key = lambda t: t if isinstance(t, str) else t.value      # noqa: E731
        both = {key(t) for t in self.stage_boundary} & {key(t) for t in self.stage_scope}
        if both:
            raise ModelError("%s: a stage is either named literally or left at the boundary, never both: %s" % (where, sorted(both)))


@dataclass
class Fact(_Rec):
    """A scalar fact a document states (insured, policy number, period ...)."""
    value: str
    origin: Origin


# ═════════════════════════════════════════════════════════════════════════════
# POLICY FACTS
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class PolicyDocument(_Rec):
    doc: str
    role: str = C("document_role")
    subrole: Optional[Term] = D("document_subrole", None)
    page_count: Optional[int] = None


@dataclass
class CoInsuranceShare(_Rec):
    insurer: str
    share_pct: Optional[float] = None
    role: Optional[str] = None
    origin: Optional[Origin] = None


@dataclass
class CoInsurance(_Rec):
    """Shares NEVER reduce the insured value: the value is stated for 100% risk."""
    shares: List[CoInsuranceShare] = L()
    risk_basis: str = "100%"


@dataclass
class NamedFact(_Rec):
    """A policy-core fact with no attribute of its own (P8: project capacity, principal ...)."""
    name: str
    value: str
    origin: Origin


@dataclass
class PolicyCore(_Rec):
    insured: Optional[Fact] = None
    insurer: Optional[Fact] = None
    policy_no: Optional[Fact] = None
    base_policy_no: Optional[Fact] = None
    extended_from: Optional[Fact] = None
    policy_period: Optional[Fact] = None
    risk_locations: List[Fact] = L()
    occupancy: Optional[Fact] = None
    project: Optional[Fact] = None
    co_insurance: Optional[CoInsurance] = None
    # P8 (additive): the rest of the plan 7.1 core as printed
    type_of_policy: Optional[Fact] = None
    endorsement_no: Optional[Fact] = None
    extended_to: Optional[Fact] = None
    interest_insured: Optional[Fact] = None
    voyage: Optional[Fact] = None
    territorial_limits: Optional[Fact] = None
    other: List[NamedFact] = L()


@dataclass
class Section(_Rec):
    sid: str
    title: str
    family: Term = D("section_family")
    interest: str = C("section_interest")
    insuring_status: str = C("insuring_status")
    heading_present: bool = field(default=None, metadata={"required": True})
    status_origin: Optional[Origin] = None
    subject_matters: List[Term] = D("subject_matter", factory=list)
    coverage_basis: List[Term] = D("coverage_basis", factory=list)
    scopes: Optional[Scopes] = None
    # the printed headings ABOVE the title, as the document's own structure (P2) places it; [] = no
    # structural context known (a legacy / P7-converted section). Part of the section's identity: two
    # sections of one printed title under different parents are two sections.
    path: List[str] = L()

    def validate(self, where=""):
        super().validate(where)
        if not isinstance(self.heading_present, bool):
            raise ModelError("%s: heading_present is required and independent of insuring_status" % where)


_POLICY_SIDE = lambda: set(O.values("policy_side_concepts"))      # noqa: E731
_POLICY_SOURCES = lambda: set(O.values("policy_sources"))          # noqa: E731


@dataclass
class Value(_Rec):
    vid: str
    label: str
    amount: Optional[float]
    currency: Currency
    value_concept: str = C("value_concept")
    value_state: str = C("value_state")
    limit_type: str = C("limit_type")
    origin: Origin = None
    sid: Optional[str] = None
    raw: Optional[str] = None
    percentage: Optional[float] = None
    base_ref: Optional[str] = None
    min_amount: Optional[float] = None
    max_amount: Optional[float] = None
    min_ref: Optional[str] = None
    coverage_basis: Optional[Term] = D("coverage_basis", None)
    valuation_basis: Optional[Term] = D("valuation_basis", None)
    aggregation_basis: Optional[Term] = D("aggregation_basis", None)
    subject_matter: Optional[Term] = D("subject_matter", None)
    property_category: Optional[Term] = D("property_category", None)
    item_id: Optional[str] = None
    total_scope: Optional[str] = C("total_scope", None)
    exchange_rate: Optional[ExchangeRate] = None
    converted_amount: Optional[float] = None
    scopes: Optional[Scopes] = None
    derivation: Optional[DerivationInfo] = None
    confidence: Optional[str] = C("confidence", None)

    def validate(self, where=""):
        super().validate(where)
        if self.origin is None:
            raise ModelError("%s: every value carries its origin" % where)
        if self.value_concept in _POLICY_SIDE() and self.origin.source_type not in _POLICY_SOURCES():
            raise ModelError("%s: %s needs a policy / endorsement origin, not %s — claim-side "
                             "amounts never become policy values" % (where, self.value_concept, self.origin.source_type))
        if self.converted_amount is not None and self.exchange_rate is None:
            raise ModelError("%s: a converted amount needs an exchange rate the documents state" % where)


@dataclass
class Provision(_Rec):
    pid: str
    title: str
    provision_type: str = C("provision_type")
    wording_status: str = C("wording_status")
    origin: Origin = None
    code: Optional[str] = None
    sid: Optional[str] = None
    wording: Optional[str] = None
    anchor_start: Optional[str] = None
    anchor_end: Optional[str] = None
    limit_vid: Optional[str] = None
    excess_vid: Optional[str] = None
    scopes: Optional[Scopes] = None

    def validate(self, where=""):
        super().validate(where)
        if self.origin is None:
            raise ModelError("%s: every provision carries its origin" % where)
        if self.wording_status == "referenced_unavailable" and self.wording:
            raise ModelError("%s: referenced-but-unavailable wording is never filled in" % where)


@dataclass
class Identifiers(_Rec):
    serial_number: Optional[str] = None
    asset_id: Optional[str] = None
    wtg_id: Optional[str] = None
    machine_no: Optional[str] = None
    schedule_item_no: Optional[str] = None
    make: Optional[str] = None
    model: Optional[str] = None
    capacity: Optional[str] = None
    location: Optional[str] = None
    aliases: List[str] = L()


@dataclass
class SubjectItem(_Rec):
    subj_id: str
    subject_matter: Term = D("subject_matter")
    origin: Origin = None
    sid: Optional[str] = None
    property_category: Optional[Term] = D("property_category", None)
    identifiers: Optional[Identifiers] = None
    value_vid: Optional[str] = None


@dataclass
class Location(_Rec):
    loc_id: str
    kind: Term = D("location_type")
    address: Optional[str] = None
    parent: Optional[str] = None
    origin: Optional[Origin] = None


@dataclass
class LocationGroup(_Rec):
    group_id: str
    members: List[str] = L()


@dataclass
class EffectiveWindow(_Rec):
    from_: str = J("from")
    to: Optional[str] = None

    def validate(self, where=""):
        super().validate(where)
        if not self.from_:
            raise ModelError("%s: an effective window needs a start" % where)


@dataclass
class Relation(_Rec):
    """One edge of the policy graph (plan 7.4). P4 adds its id, status, reason code,
    derivation (method + input ids) and a free `detail` for the figures it rests on."""
    type: str = C("relation_type")
    source: str = ""
    target: str = ""
    strength: str = C("relation_strength", "candidate")
    evidence: List[str] = CL("relation_signal")
    effective: Optional[EffectiveWindow] = None
    scope_match: Optional[str] = C("scope_match", None)
    wording_support: Optional[str] = None
    pct: Optional[float] = None
    rid: Optional[str] = None
    status: Optional[str] = C("relation_status", None)
    reason_code: Optional[str] = C("reason_code", None)
    derivation: Optional[DerivationInfo] = None
    detail: Dict[str, Any] = field(default_factory=dict)

    def validate(self, where=""):
        super().validate(where)
        if not self.source or not self.target:
            raise ModelError("%s: a relation needs a source and a target" % where)
        weak = set(O.values("corroborative_signals"))
        structural = [e for e in self.evidence if e not in weak]
        if self.evidence and not structural and not (self.type == "percentage_of"
                                                     and self.strength == "corroborative_only"):
            raise ModelError("%s: %s rests on arithmetic / an equal number alone — never a relation"
                             % (where, self.type))
        if self.type in ("component_of", "totals") and self.strength == "strong" and self.evidence and (
                len(structural) < 2 or not {"exact_arithmetic", "explicit_total_wording"} & set(self.evidence)):
            raise ModelError("%s: a strong %s needs >= 2 structural signals AND reconciling arithmetic or explicit "
                             "total wording" % (where, self.type))
        if self.type == "percentage_of" and self.strength == "strong" and self.evidence                 and "percentage_wording" not in self.evidence:
            raise ModelError("%s: an exact percentage is corroborative only; a strong percentage_of needs the "
                             "wording that states the base" % where)
        if self.status in ("unresolved", "conflict_unresolved") and not self.reason_code:
            raise ModelError("%s: an %s relation carries a reason_code" % (where, self.status))
        if self.type in O.values("effect_relation_types") and self.strength == "strong":
            if self.effective is None or self.scope_match != "confirmed" or not (self.wording_support or "").strip():
                raise ModelError("%s: a strong %s needs an effective period, scope_match 'confirmed' and "
                                 "modifying wording — same policy number or a later date never suffices"
                                 % (where, self.type))


@dataclass
class Reference(_Rec):
    text: str
    target_type: str = C("reference_target_type")
    resolution_status: str = C("reference_resolution")
    from_: Optional[str] = J("from")
    target_id: Optional[str] = None
    rid: Optional[str] = None
    candidates: List[str] = L()                 # every plausible target of an ambiguous reference
    reason_code: Optional[str] = C("reason_code", None)
    evidence: List[str] = CL("relation_signal")
    derivation: Optional[DerivationInfo] = None

    def validate(self, where=""):
        super().validate(where)
        if self.resolution_status == "resolved" and not self.target_id:
            raise ModelError("%s: a resolved reference names its target" % where)
        if self.resolution_status in ("missing", "unresolved", "ambiguous") and self.target_id:
            raise ModelError("%s: a %s reference has no target" % (where, self.resolution_status))
        if self.resolution_status == "ambiguous" and self.rid and len(self.candidates) < 2:
            raise ModelError("%s: an ambiguous reference keeps every candidate target (>= 2)" % where)


@dataclass
class Phase(_Rec):
    name: Term = D("temporal_trigger")
    allowed_duration: Optional[str] = None
    actual_from: Optional[str] = None
    actual_to: Optional[str] = None
    actual_origin: Optional[Origin] = None

    def validate(self, where=""):
        super().validate(where)
        if (self.actual_from or self.actual_to) and self.actual_origin is None:
            raise ModelError("%s: an actual period needs its own evidence — an allowed duration "
                             "never becomes one" % where)


@dataclass
class Lineage(_Rec):
    policy_no: Optional[str] = None
    base: Optional[str] = None
    extended_from: Optional[str] = None
    renewal_of: Optional[str] = None


@dataclass
class StateWindow(_Rec):
    """A printed period (policy period, break, extension, effective start) with every
    reading of its dates kept (P4): an ambiguous date is never forced to one."""
    kind: str
    document_id: str
    raw: str
    starts: List[str] = L()
    ends: List[str] = L()
    evidence: List[str] = L()


@dataclass
class DocumentState(_Rec):
    document_id: str
    state: str = C("document_state")
    reason_code: Optional[str] = C("reason_code", None)


@dataclass
class EffectState(_Rec):
    """An endorsement / extension effect relation at the loss date (P4)."""
    relation_id: str
    state: str = C("effect_state")
    reason_code: Optional[str] = C("reason_code", None)

    def validate(self, where=""):
        super().validate(where)
        if self.state != "operative" and not self.reason_code:
            raise ModelError("%s: a %s effect carries a reason_code" % (where, self.state))


@dataclass
class PolicyState(_Rec):
    period: List[str] = L()
    break_periods: List[List[str]] = L()
    status_at_loss: Optional[str] = C("status_at_loss", None)
    temporal_triggers: List[Term] = D("temporal_trigger", factory=list)
    phases: List[Phase] = L()
    lineage: Optional[Lineage] = None
    loss_date: Optional[str] = None
    conflicts: List[str] = L()
    reason_code: Optional[str] = C("reason_code", None)
    missing_facts: List[str] = L()
    windows: List[StateWindow] = L()
    documents: List[DocumentState] = L()
    effects: List[EffectState] = L()

    def validate(self, where=""):
        super().validate(where)
        if len(self.period) > 2 or any(len(b) != 2 for b in self.break_periods):
            raise ModelError("%s: a period is [from, to]" % where)


@dataclass
class QuarantineEntry(_Rec):
    """A suspicious record, kept (never silently discarded) and never selectable.
    P3 adds the stable reason_code, the proposed value and the evidence examined."""
    record: Dict[str, Any]
    why: str
    reason_code: Optional[str] = C("reason_code", None)
    proposed: Optional[Any] = None
    evidence: Optional[Evidence] = None


@dataclass
class PolicyModel(_Rec):
    program_family: Term = D("program_family")
    recognition_level: str = C("recognition_level")
    documents: List[PolicyDocument] = L()
    sections: List[Section] = L()
    values: List[Value] = L()
    provisions: List[Provision] = L()
    subjects: List[SubjectItem] = L()
    locations: List[Location] = L()
    location_groups: List[LocationGroup] = L()
    relations: List[Relation] = L()
    references: List[Reference] = L()
    state: Optional[PolicyState] = None
    core: Optional[PolicyCore] = None
    quarantine: List[QuarantineEntry] = L()
    incomplete_units: List[str] = L()

    # Documentary inventory, independent of claim applicability and provider omissions.
    policy_excess_candidates: List[Dict[str, Any]] = L()

    def ids(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for kind, items, attr in (("section", self.sections, "sid"), ("value", self.values, "vid"),
                                  ("provision", self.provisions, "pid"), ("subject", self.subjects, "subj_id"),
                                  ("location", self.locations, "loc_id"), ("group", self.location_groups, "group_id")):
            for it in items:
                i = getattr(it, attr)
                if i in out:
                    raise ModelError("PolicyModel: duplicate id %r" % i)
                out[i] = kind
        return out

    def validate(self, where=""):
        super().validate(where)
        ids = self.ids()
        for v in self.values:
            if v.sid and ids.get(v.sid) != "section":
                raise ModelError("%s: value %s names unknown section %r" % (where, v.vid, v.sid))
        for r in self.relations:
            for end in (r.source, r.target):
                if end not in ids and not end.startswith(("stage:", "peril:", "scope:")):
                    raise ModelError("%s: relation %s end %r is not in the policy" % (where, r.type, end))
        for ref in self.references:
            if ref.target_id and ref.target_id not in ids:
                raise ModelError("%s: reference target %r is not in the policy" % (where, ref.target_id))
        for g in self.location_groups:
            bad = [m for m in g.members if ids.get(m) != "location"]
            if bad:
                raise ModelError("%s: location group %s members %s are not locations" % (where, g.group_id, bad))

    def value(self, vid: str) -> Optional[Value]:
        return next((v for v in self.values if v.vid == vid), None)

    def section(self, sid: str) -> Optional[Section]:
        return next((s for s in self.sections if s.sid == sid), None)


# ═════════════════════════════════════════════════════════════════════════════
# CLAIM FACTS
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class ClaimAffected(_Rec):
    item: str
    subject_matter: Term = D("subject_matter")
    property_category: Optional[Term] = D("property_category", None)
    identifier: Optional[str] = None


@dataclass
class ClaimSource(_Rec):
    """P5: WHERE one claim fact came from — the KIND of claim evidence (provenance,
    never truth), document, page, quote, speaker. Never a policy document."""
    category: str = C("claim_source_category")
    source_type: str = C("source_type", "claim_document")
    document_id: Optional[str] = None
    page: Optional[int] = None
    quote: Optional[str] = None
    speaker: Optional[str] = None

    def validate(self, where=""):
        super().validate(where)
        if self.source_type in _POLICY_SOURCES() or self.source_type == "system_default":
            raise ModelError("%s: claim evidence cannot come from a %s" % (where, self.source_type))
        if not self.document_id and not self.quote and self.category not in ("api", "manual_input"):
            raise ModelError("%s: a claim source names its document or quotes it" % where)


@dataclass
class ExpenseHead(_Rec):
    """An expense's claim-side LIFECYCLE facts (incurred / claimed / supported kept
    apart). Never whether an add-on responds."""
    head: Term = D("expense_head")
    incurred: str = C("tri_state", "unknown")
    claimed: str = C("tri_state", "unknown")
    supported: Optional[str] = C("tri_state", None)
    expense_id: Optional[str] = None
    label: Optional[str] = None
    event_id: Optional[str] = None
    value_ids: List[str] = L()
    sources: List[ClaimSource] = L()


_KIND_CONCEPT = {"invoice_value": "invoice_value", "assessed_value": "assessed_value", "salvage_deduction": "assessed_value"}


def claim_concept(kind: Optional[str]) -> str:
    """The value_concept a claim amount kind belongs to (never a policy-side one)."""
    return _KIND_CONCEPT.get(kind or "", "claim_value")


@dataclass
class ClaimValue(_Rec):
    """A claim-side amount (claim form, invoice, estimate, reserve, assessment, API).
    Never a policy-side concept, never attributed to a policy source. P5 adds its
    kind (claim_amount_kind), the figure as printed and its provenance."""
    label: str
    amount: Optional[float]
    value_concept: str = C("value_concept")
    origin: Origin = None
    currency: Optional[Currency] = None
    value_id: Optional[str] = None
    kind: Optional[str] = C("claim_amount_kind", None)
    raw: Optional[str] = None
    normalized: Optional[str] = None
    event_id: Optional[str] = None
    subject_id: Optional[str] = None
    status: Optional[str] = C("claim_fact_status", None)
    sources: List[ClaimSource] = L()

    def validate(self, where=""):
        super().validate(where)
        if self.value_concept in _POLICY_SIDE():
            raise ModelError("%s: a claim-side amount can never be %s" % (where, self.value_concept))
        if self.origin is None or self.origin.source_type in _POLICY_SOURCES():
            raise ModelError("%s: a claim-side amount needs a non-policy origin" % where)
        if self.kind and claim_concept(self.kind) != self.value_concept:
            raise ModelError("%s: a %s amount is value_concept %s, not %s"
                             % (where, self.kind, claim_concept(self.kind), self.value_concept))


@dataclass
class PerilCandidate(_Rec):
    """A CANDIDATE normalised peril for one cause statement (perils.json) — beside the
    verbatim wording, never replacing it, never a cover decision."""
    peril: Term = D("normalized_peril")
    derivation: Optional[DerivationInfo] = None
    matched: Optional[str] = None

    def validate(self, where=""):
        super().validate(where)
        if self.derivation is None:
            raise ModelError("%s: a peril candidate names how it was derived" % where)


@dataclass
class PhaseEvidence(_Rec):
    phase: Term = D("risk_stage")
    matched: Optional[str] = None
    fact_id: Optional[str] = None
    sources: List[ClaimSource] = L()


@dataclass
class ClaimEvent(_Rec):
    """One event the claim evidence describes. Several per claim; never flattened."""
    event_id: str
    event_type: Term = D("claim_event_type", "unknown")
    description: Optional[str] = None
    date_ids: List[str] = L()
    location_ids: List[str] = L()
    cause_ids: List[str] = L()
    subject_ids: List[str] = L()
    peril_candidates: List[Term] = D("normalized_peril", factory=list)
    phases: List[PhaseEvidence] = L()
    phase_status: str = C("claim_fact_status", "unknown")
    cause_status: str = C("cause_status", "none")
    confirmation_status: Optional[str] = C("claim_fact_status", None)
    pending: List[str] = L()
    status: str = C("claim_fact_status", "unknown")
    sources: List[ClaimSource] = L()


@dataclass
class EventRelation(_Rec):
    relation: str = C("claim_event_relation")
    from_event: Optional[str] = J("from")
    to_event: Optional[str] = J("to")
    sources: List[ClaimSource] = L()

    def validate(self, where=""):
        super().validate(where)
        if not self.from_event or not self.to_event or self.from_event == self.to_event:
            raise ModelError("%s: an event relation links two different events" % where)


@dataclass
class ClaimDate(_Rec):
    """One date AS a role (occurrence / discovery / intimation ...). Roles never
    substitute; an ambiguous date keeps its candidates and no value."""
    date_id: str
    role: str = C("claim_date_role")
    raw: str = ""
    event_id: Optional[str] = None
    label: Optional[str] = None
    normalized: Optional[str] = None
    precision: Optional[str] = C("date_precision", None)
    ambiguities: List[str] = CL("parse_ambiguity")
    candidates: List[str] = L()
    time: Optional[str] = None
    time_raw: Optional[str] = None
    status: str = C("claim_fact_status", "unknown")
    conflict_ids: List[str] = L()
    sources: List[ClaimSource] = L()


@dataclass
class ClaimLocation(_Rec):
    location_id: str
    role: str = C("claim_location_role")
    raw: str = ""
    event_id: Optional[str] = None
    label: Optional[str] = None
    site_identifier: Optional[str] = None
    precision: str = C("location_precision", "reported")
    sources: List[ClaimSource] = L()


@dataclass
class ItemIdentifier(_Rec):
    kind: str = C("identifier_kind")
    raw: str = ""
    partial: bool = False

    def validate(self, where=""):
        super().validate(where)
        if not self.raw:
            raise ModelError("%s: an identifier keeps its printed value" % where)


@dataclass
class ClaimSubject(_Rec):
    """A damaged subject, verbatim; family / category are CANDIDATES only."""
    subject_id: str
    description: str
    specification: Optional[str] = None
    other_descriptions: List[str] = L()
    identifiers: List[ItemIdentifier] = L()
    identity_status: str = C("identity_status", "none")
    family_candidates: List[Term] = D("subject_matter", factory=list)
    category_candidates: List[Term] = D("property_category", factory=list)
    event_ids: List[str] = L()
    status: str = C("claim_fact_status", "unknown")
    sources: List[ClaimSource] = L()


@dataclass
class CauseStatement(_Rec):
    """One statement of cause, verbatim, at its level (reported cause / observed
    mechanism / technical cause / RCA conclusion), with its peril candidates."""
    cause_id: str
    text: str
    level: str = C("cause_level", "reported_cause")
    event_id: Optional[str] = None
    peril_candidates: List[PerilCandidate] = L()
    status: str = C("claim_fact_status", "unknown")
    sources: List[ClaimSource] = L()

    def validate(self, where=""):
        super().validate(where)
        if not self.text.strip():
            raise ModelError("%s: a cause statement keeps its wording" % where)
        if self.status == "confirmed" and (self.level not in ("technical_cause", "rca_conclusion") or not any(
                s.category in O.values("confirming_source_categories") for s in self.sources)):
            raise ModelError("%s: only a technical / RCA conclusion from an OEM / RCA source is confirmed" % where)


@dataclass
class ClaimInterest(_Rec):
    """What interest was LOST (occurred) vs what the insured CLAIMS — kept apart."""
    interest: str = C("section_interest")
    interest_id: Optional[str] = None
    occurred: str = C("tri_state", "unknown")
    claimed: str = C("tri_state", "unknown")
    event_ids: List[str] = L()
    sources: List[ClaimSource] = L()


@dataclass
class QuantityFact(_Rec):
    quantity_id: str
    role: str = C("quantity_role")
    raw: str = ""
    quantity: Optional[str] = None
    uom: Optional[str] = None
    exactness: str = C("exactness", "unknown")
    subject_id: Optional[str] = None
    event_id: Optional[str] = None
    status: str = C("claim_fact_status", "unknown")
    sources: List[ClaimSource] = L()


@dataclass
class SalvageFact(_Rec):
    salvage_id: str
    kind: str = C("salvage_fact_kind")
    raw: Optional[str] = None
    value_id: Optional[str] = None
    date_id: Optional[str] = None
    subject_id: Optional[str] = None
    event_id: Optional[str] = None
    status: str = C("claim_fact_status", "unknown")
    sources: List[ClaimSource] = L()


@dataclass
class RecoveryFact(_Rec):
    recovery_id: str
    kind: str = C("recovery_fact_kind")
    reference: Optional[str] = None
    raw: Optional[str] = None
    value_id: Optional[str] = None
    date_id: Optional[str] = None
    event_id: Optional[str] = None
    status: str = C("claim_fact_status", "unknown")
    sources: List[ClaimSource] = L()


@dataclass
class ClaimAttribute(_Rec):
    """A transit / vehicle / repair / BI fact as stated (no contractual effect)."""
    attribute_id: str
    kind: str = C("claim_attribute_kind")
    raw: str = ""
    number: Optional[str] = None
    unit: Optional[str] = None
    normalized: Optional[str] = None
    subject_id: Optional[str] = None
    event_id: Optional[str] = None
    status: str = C("claim_fact_status", "unknown")
    sources: List[ClaimSource] = L()


@dataclass
class Calculation(_Rec):
    """Deterministic claim-side arithmetic: inputs, formula, result — never an effect."""
    calc_id: str
    kind: str = C("calc_kind")
    status: str = C("calc_status")
    formula: str = ""
    inputs: List[str] = L()
    input_values: Dict[str, str] = field(default_factory=dict)
    result: Optional[str] = None
    unit: Optional[str] = None
    reason_code: Optional[str] = C("reason_code", None)
    derivation: Optional[DerivationInfo] = None

    def validate(self, where=""):
        super().validate(where)
        if self.result is not None:
            try:
                Decimal(self.result)
            except InvalidOperation:
                raise ModelError("%s: a calculation result is an exact decimal" % where)
            if self.derivation is None or self.derivation.method != "arithmetic":
                raise ModelError("%s: a computed result names its arithmetic inputs" % where)


@dataclass
class PhotoFact(_Rec):
    """Photograph metadata + what it SHOWS. Never a causal conclusion."""
    photo_id: str
    observation: str = ""
    timestamp_raw: Optional[str] = None
    date: Optional[str] = None
    time: Optional[str] = None
    location: Optional[str] = None
    subject: Optional[str] = None
    event_id: Optional[str] = None
    sources: List[ClaimSource] = L()


@dataclass
class ChronologyEntry(_Rec):
    fact_id: str
    role: str = C("claim_date_role")
    raw: str = ""
    date: Optional[str] = None
    time: Optional[str] = None
    event_id: Optional[str] = None
    label: Optional[str] = None
    status: str = C("claim_fact_status", "unknown")
    order_known: bool = False
    conflict_ids: List[str] = L()
    sources: List[ClaimSource] = L()


_ONE_RECORD_CONFLICTS = ("IDENTIFIER_CONFLICT", "FACT_CONFLICT")


@dataclass
class ClaimConflict(_Rec):
    """Claim facts that disagree — every member kept, none chosen."""
    conflict_id: str
    reason_code: str = C("reason_code")
    member_ids: List[str] = L()
    detail: str = ""

    def validate(self, where=""):
        super().validate(where)
        need = 1 if self.reason_code in _ONE_RECORD_CONFLICTS else 2
        if len(set(self.member_ids)) < need:
            raise ModelError("%s: a %s conflict names at least %d fact(s)" % (where, self.reason_code, need))


@dataclass
class ClaimModel(_Rec):
    """P1 brief fields (loss_date ... uncertainty) + the P5 normalised claim facts.
    The brief is filled only where the facts leave ONE answer."""
    loss_date: Optional[str]
    reported_cause: str
    normalized_peril: Term = D("normalized_peril")
    affected: List[ClaimAffected] = L()
    risk_stage: Term = D("risk_stage", "unknown")
    expense_heads: List[ExpenseHead] = L()
    values: List[ClaimValue] = L()
    third_party_damage: str = C("tri_state", "unknown")
    bi_loss: str = C("tri_state", "unknown")
    key: Optional[str] = None
    loss_location: Optional[str] = None
    uncertainty: List[str] = L()
    events: List[ClaimEvent] = L()
    event_relations: List[EventRelation] = L()
    dates: List[ClaimDate] = L()
    locations: List[ClaimLocation] = L()
    subjects: List[ClaimSubject] = L()
    causes: List[CauseStatement] = L()
    interests: List[ClaimInterest] = L()
    quantities: List[QuantityFact] = L()
    salvage: List[SalvageFact] = L()
    recoveries: List[RecoveryFact] = L()
    attributes: List[ClaimAttribute] = L()
    calculations: List[Calculation] = L()
    photos: List[PhotoFact] = L()
    chronology: List[ChronologyEntry] = L()
    conflicts: List[ClaimConflict] = L()

    def fact_ids(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for kind, recs, attr in (("event", self.events, "event_id"), ("date", self.dates, "date_id"),
                                 ("location", self.locations, "location_id"), ("subject", self.subjects, "subject_id"),
                                 ("cause", self.causes, "cause_id"), ("interest", self.interests, "interest_id"),
                                 ("quantity", self.quantities, "quantity_id"), ("salvage", self.salvage, "salvage_id"),
                                 ("recovery", self.recoveries, "recovery_id"), ("attribute", self.attributes, "attribute_id"),
                                 ("calculation", self.calculations, "calc_id"), ("photo", self.photos, "photo_id"),
                                 ("value", self.values, "value_id"), ("expense", self.expense_heads, "expense_id"),
                                 ("conflict", self.conflicts, "conflict_id")):
            for r in recs:
                i = getattr(r, attr)
                if i is None:
                    continue
                if i in out:
                    raise ModelError("ClaimModel: duplicate fact id %r" % i)
                out[i] = kind
        return out

    def validate(self, where=""):
        super().validate(where)
        ids = self.fact_ids()
        where = where or "ClaimModel"

        def need(i, kinds, what):
            if i is not None and ids.get(i) not in kinds:
                raise ModelError("%s: %s refers to %r, which is not a %s" % (where, what, i, "/".join(kinds)))

        for e in self.events:
            for i in e.date_ids:
                need(i, ("date",), "event " + e.event_id)
            for i in e.location_ids:
                need(i, ("location",), "event " + e.event_id)
            for i in e.cause_ids:
                need(i, ("cause",), "event " + e.event_id)
            for i in e.subject_ids:
                need(i, ("subject",), "event " + e.event_id)
        for r in self.event_relations:
            need(r.from_event, ("event",), "relation")
            need(r.to_event, ("event",), "relation")
        ev = ("event",) if self.events else ()
        for recs in (self.dates, self.locations, self.causes, self.quantities, self.salvage, self.recoveries,
                     self.attributes, self.values, self.expense_heads):
            for r in recs:
                if ev:
                    need(r.event_id, ev, type(r).__name__)
                need(getattr(r, "subject_id", None), ("subject",), type(r).__name__)
                need(getattr(r, "value_id", None), ("value",), type(r).__name__)
                need(getattr(r, "date_id", None), ("date",), type(r).__name__)
        for s in self.subjects:
            for i in s.event_ids:
                if ev:
                    need(i, ev, "subject " + s.subject_id)
        for x in self.expense_heads:
            for i in x.value_ids:
                need(i, ("value",), "expense")
        for k in self.calculations:
            for i in k.inputs:
                need(i, tuple(set(ids.values()) - {"conflict"}), "calculation " + k.calc_id)
        for c in self.conflicts:
            for i in c.member_ids:
                need(i, tuple(set(ids.values()) - {"conflict"}), "conflict " + c.conflict_id)
        for c in self.chronology:
            need(c.fact_id, ("date", "photo"), "chronology")
            for i in c.conflict_ids:
                need(i, ("conflict",), "chronology")
        for d in self.dates:
            for i in d.conflict_ids:
                need(i, ("conflict",), "date " + d.date_id)


# ═════════════════════════════════════════════════════════════════════════════
# DERIVATION (policy facts x claim facts)
# ═════════════════════════════════════════════════════════════════════════════
class _Why(_Rec):
    def validate(self, where=""):
        super().validate(where)
        if getattr(self, "why", None) and not getattr(self, "reason_code", None):
            raise ModelError("%s: a 'why' travels with a stable reason_code" % where)


@dataclass
class SectionEngagement(_Rec):
    sid: str
    interest: str = C("section_interest")
    role: str = C("section_role")


@dataclass
class OperativeValue(_Why):
    status: str = C("operative_value_status")
    vids: List[str] = L()
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None
    missing_fact: Optional[str] = None
    derivation: Optional[DerivationInfo] = None

    def validate(self, where=""):
        super().validate(where)
        if not self.reason_code:
            raise ModelError("%s: operative value needs a reason_code" % where)
        if self.status == "resolved" and len(self.vids) != 1:
            raise ModelError("%s: 'resolved' names exactly one value" % where)
        if self.status in ("conflict_unresolved", "item_unresolved", "resolved_per_subject") and len(self.vids) < 2:
            raise ModelError("%s: %s names at least two values" % (where, self.status))
        if self.status == "requires_confirmation" and not self.missing_fact:
            raise ModelError("%s: requires_confirmation names the missing fact" % where)


@dataclass
class RoleAssignment(_Why):
    vid: str
    role: str = C("derivation_role")
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None
    derivation: Optional[DerivationInfo] = None


@dataclass
class SublimitDecision(_Why):
    """P6: a limit characterised as its own node — type, scope, trigger, amount /
    formula, relationship to the selected operative value, and whether THIS claim
    engages it. Never an insured value."""
    vid: str
    state: str = C("sublimit_state")
    reason_code: str = C("reason_code")
    why: Optional[str] = None
    limit_kind: Optional[str] = C("limit_kind", None)
    relationship: Optional[str] = C("limit_relationship", None)
    trigger: Optional[str] = None
    scope: Optional[Scopes] = None
    amount: Optional[float] = None
    raw: Optional[str] = None
    currency: Optional[Currency] = None
    derivation: Optional[DerivationInfo] = None


@dataclass
class Rejection(_Why):
    """A competitor that was considered and not selected, with its reason (negative reasoning)."""
    ref: str
    reason_code: str = C("reason_code")
    why: Optional[str] = None


@dataclass
class ExcessComputation(_Rec):
    """The selected excess as STRUCTURE (P3 formula) and, only when every base / reference
    is uniquely grounded in one explicit currency, its computed figure."""
    status: str = C("reference_resolution")
    limit_type: Optional[str] = C("limit_type", None)
    operator: Optional[str] = C("formula_operator", None)
    percentage: Optional[float] = None
    multiplier: Optional[float] = None
    base_ref: Optional[str] = None
    base_vid: Optional[str] = None
    minimum: Optional[str] = None
    minimum_vid: Optional[str] = None
    maximum: Optional[str] = None
    maximum_vid: Optional[str] = None
    result: Optional[str] = None
    result_currency: Optional[str] = None
    reason_code: Optional[str] = C("reason_code", None)
    derivation: Optional[DerivationInfo] = None

    def validate(self, where=""):
        super().validate(where)
        if self.result is not None:
            zero = self.result in ("0", "0.00")               # a declared nil excess is nil in any currency
            if self.status != "resolved" or not self.result_currency and self.limit_type != "time" and not zero:
                raise ModelError("%s: a computed excess is resolved and names its currency" % where)
            if self.derivation is None or not self.derivation.inputs:
                raise ModelError("%s: a computed excess names its inputs" % where)
        elif self.status == "resolved" and self.limit_type != "time":
            raise ModelError("%s: a resolved computation carries its result" % where)


@dataclass
class ExcessDecision(_Why):
    status: str = C("excess_status")
    vid: Optional[str] = None
    sid: Optional[str] = None
    candidates: List[str] = L()
    missing_fact: Optional[str] = None
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None
    computation: Optional[ExcessComputation] = None
    rejected: List[Rejection] = L()
    derivation: Optional[DerivationInfo] = None

    def validate(self, where=""):
        super().validate(where)
        if self.status == "requires_confirmation" and (len(self.candidates) < 2 or not self.missing_fact):
            raise ModelError("%s: requires_confirmation lists >= 2 candidates and the missing fact" % where)
        if self.status == "selected" and not self.vid:
            raise ModelError("%s: a selected excess names its value" % where)
        if self.computation is not None and self.status != "selected":
            raise ModelError("%s: only a selected excess carries a computation" % where)


@dataclass
class AddonDecision(_Why):
    pid: str
    state: str = C("addon_state")
    reason_code: str = C("reason_code")
    why: Optional[str] = None
    dims: Dict[str, str] = field(default_factory=dict)
    derivation: Optional[DerivationInfo] = None

    def validate(self, where=""):
        super().validate(where)
        for k, v in self.dims.items():
            O.check_control("addon_dimension", k, where)
            O.check_control("tri_state", v, where)
        d = self.dims
        if not d:
            return
        # plan 8.9: the lifecycle dimensions are separate facts; a state may not claim more than they show
        if self.state == "applicable" and not all(d.get(k) == "true" for k in ("granted", "triggered", "claimed", "supported")):
            raise ModelError("%s: 'applicable' needs granted, triggered, claimed AND supported" % where)
        if self.state == "claimed_pending_support" and (d.get("claimed") != "true" or d.get("supported") == "true"):
            raise ModelError("%s: claimed_pending_support needs claimed true and support not established" % where)
        if self.state == "triggered_not_claimed" and (d.get("triggered") != "true" or d.get("claimed") == "true"):
            raise ModelError("%s: triggered_not_claimed needs triggered true and claimed not true" % where)


@dataclass
class ExclusionDecision(_Why):
    pid: str
    present: bool
    engagement: str = C("exclusion_engagement")
    effect: str = C("exclusion_effect")
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None
    derivation: Optional[DerivationInfo] = None

    def validate(self, where=""):
        super().validate(where)
        if self.effect == "excludes" and self.engagement != "direct":
            raise ModelError("%s: an exclusion excludes only when factually engaged 'direct'" % where)


@dataclass
class WarrantyDecision(_Why):
    pid: str
    present: bool
    applicable: str = C("tri_state")
    compliance: str = C("warranty_compliance")
    consequence_known: bool = False
    provision_type: Optional[str] = C("provision_type", None)
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None
    evidence_ids: List[str] = L()
    derivation: Optional[DerivationInfo] = None


@dataclass
class SectionDecision(_Why):
    sid: str
    engaged: str = C("tri_state")
    reason_code: str = C("reason_code")
    why: Optional[str] = None
    coverage: Optional[str] = C("coverage_status", None)
    role: Optional[str] = C("section_role", None)
    derivation: Optional[DerivationInfo] = None


@dataclass
class MissingInfo(_Rec):
    fact: str
    resolves: str = ""
    reason_code: Optional[str] = C("reason_code", None)
    ids: List[str] = L()


@dataclass
class TriggerStep(_Rec):
    step: str = C("trigger_step")
    value: Any = None
    origin: Optional[Origin] = None
    derivation: Optional[DerivationInfo] = None


@dataclass
class SubjectMapping(_Why):
    """P6: one damaged claim subject (or claimed interest) mapped onto the policy's insured-
    value nodes. Several candidates are kept; a value is never matched by its amount."""
    subject: str
    status: str = C("mapping_status")
    interest: Optional[str] = C("section_interest", None)
    description: Optional[str] = None
    vids: List[str] = L()
    sids: List[str] = L()
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None
    derivation: Optional[DerivationInfo] = None
    event_id: Optional[str] = None

    def validate(self, where=""):
        super().validate(where)
        if self.status in ("item_matched", "subject_matched", "section_matched") and len(self.vids) != 1:
            raise ModelError("%s: a matched subject names exactly one value" % where)
        if self.status in ("item_unresolved", "conflict_unresolved") and len(self.vids) < 2:
            raise ModelError("%s: %s keeps every candidate (>= 2)" % (where, self.status))


@dataclass
class AdmissibilityInput(_Why):
    check: str = C("admissibility_check")
    outcome: str = C("admissibility_outcome")
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None
    ids: List[str] = L()


@dataclass
class Finding(_Why):
    """A conflict or a note the surveyor must see (both values kept; never repaired)."""
    reason_code: str = C("reason_code")
    ids: List[str] = L()
    why: Optional[str] = None


@dataclass
class ValuationDecision(_Why):
    """The valuation / settlement basis CANDIDATE for the mapped interest, as the policy
    states it. Never an assessed loss."""
    status: str = C("conclusion_status")
    valuation_basis: List[Term] = D("valuation_basis", factory=list)
    coverage_basis: List[Term] = D("coverage_basis", factory=list)
    sources: List[str] = L()
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None


@dataclass
class Participation(_Why):
    """Co-insurance: the insured value is stated for 100% risk; a share never reduces it."""
    risk_basis: str = "100%"
    shares: List[CoInsuranceShare] = L()
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None


@dataclass
class Derivation(_Rec):
    applicable_sections: List[SectionEngagement] = L()
    coverage_status: str = C("coverage_status", "not_determined")
    claim_admissibility: str = C("claim_admissibility", "not_determined")
    operative_value: OperativeValue = None
    derivation_roles: List[RoleAssignment] = L()
    sublimits: List[SublimitDecision] = L()
    excess: Optional[ExcessDecision] = None
    addons: List[AddonDecision] = L()
    exclusions: List[ExclusionDecision] = L()
    warranties: List[WarrantyDecision] = L()
    section_decisions: List[SectionDecision] = L()
    missing_information: List[MissingInfo] = L()
    trigger_graph: List[TriggerStep] = L()
    confidence: Optional[str] = C("confidence", None)
    subject_values: List[SubjectMapping] = L()
    admissibility_inputs: List[AdmissibilityInput] = L()
    findings: List[Finding] = L()
    valuation: Optional[ValuationDecision] = None
    participation: Optional[Participation] = None
    claim_value_ids: List[str] = L()
    excesses: List[ExcessDecision] = L()
    events: List["EventDerivation"] = L()

    def trails(self) -> List[DerivationInfo]:
        """Every DerivationInfo of this derivation's own records (not of its events)."""
        recs: List[Any] = [self.operative_value] + list(self.derivation_roles) + list(self.sublimits) \
            + list(self.addons) + list(self.exclusions) + list(self.warranties) + list(self.section_decisions) \
            + list(self.subject_values) + list(self.trigger_graph) + [e for e in [self.excess] + list(self.excesses) if e]
        out = [r.derivation for r in recs if r is not None and getattr(r, "derivation", None) is not None]
        return out + [e.computation.derivation for e in [self.excess] + list(self.excesses)
                      if e is not None and e.computation is not None and e.computation.derivation is not None]

    def validate(self, where=""):
        super().validate(where)
        if self.operative_value is None:
            raise ModelError("%s: a derivation states its operative value (status 'none' when there is none)" % where)
        roles = [r.vid for r in self.derivation_roles]
        if len(roles) != len(set(roles)):
            raise ModelError("%s: a value takes one derivation role" % where)
        # A28: a trail's 'missing' names only genuinely missing dependencies — each one a
        # declared MissingInfo fact of this derivation (an evidence note belongs in 'notes')
        facts = {m.fact for m in self.missing_information}
        stray = [m for t in self.trails() for m in t.missing if m not in facts]
        if stray:
            raise ModelError("%s: DerivationInfo.missing holds only declared missing facts; not declared: %s"
                             % (where, stray[:3]))
        ids = [e.event_id for e in self.events]
        if len(ids) != len(set(ids)):
            raise ModelError("%s: one derivation per claim event" % where)
        if len(self.events) == 1:
            raise ModelError("%s: event-scoped derivations exist only for claims with several loss events" % where)


@dataclass
class EventDerivation(_Rec):
    """A27: the derivation of ONE claim event, from that event's facts only. Facts cross
    an event boundary only through an explicit claim-event relation, which is named here."""
    event_id: str
    derivation: Derivation = field(default=None, metadata={"required": True})
    event_type: Optional[Term] = D("claim_event_type", None)
    relations: List[str] = L()


# ═════════════════════════════════════════════════════════════════════════════
# P9 — claim-evidence grounding + the claim-to-policy mapping (S8)
# ═════════════════════════════════════════════════════════════════════════════
_PAGE_SUPPORT = ("verified", "fuzzy")
_RECORD_SUPPORT = ("website_api", "user_manual")       # attested non-page records (source hierarchy), never page quotes


@dataclass
class SourceGrounding(_Rec):
    """ONE claim source checked against the STORED claim-document page text. `status` is page evidence
    only (verified / fuzzy / ungrounded); a website-API or manual record is not page evidence and carries
    no status — it supports a fact through the source hierarchy, never as a verified quote."""
    source_type: str = C("source_type")
    category: str = C("claim_source_category")
    supports: bool = False
    status: Optional[str] = C("grounding", None)
    document_id: Optional[str] = None
    page: Optional[int] = None                  # the page the source CITED
    found_pages: List[int] = L()                # where the quote is printed (a mismatch is kept, never repaired)
    reason_code: Optional[str] = C("reason_code", None)

    def validate(self, where=""):
        super().validate(where)
        if self.source_type in _RECORD_SUPPORT:
            if self.status is not None:
                raise ModelError("%s: an API / manual record is not page evidence — it has no page status" % where)
        elif self.supports and self.status not in _PAGE_SUPPORT:
            raise ModelError("%s: a claim-document source supports a fact only when verified / fuzzy on its page" % where)
        if self.status in _PAGE_SUPPORT and (not self.document_id or (self.page is None and len(self.found_pages) != 1)):
            raise ModelError("%s: a verified / fuzzy source names its document and its one page" % where)
        if self.supports != (self.status in _PAGE_SUPPORT or self.source_type in _RECORD_SUPPORT):
            raise ModelError("%s: supports follows the status / the record source" % where)


@dataclass
class FactGrounding(_Rec):
    """The grounding of ONE claim fact (by its ClaimModel id): supported when ANY of its sources is.
    The fact itself stays in the ClaimModel whatever its grounding (never deleted)."""
    fact_id: str
    kind: str
    supports: bool
    event_ids: List[str] = L()
    sources: List[SourceGrounding] = L()

    def validate(self, where=""):
        super().validate(where)
        if self.supports != any(s.supports for s in self.sources):
            raise ModelError("%s: a fact is supported exactly when one of its sources is" % where)


@dataclass
class TriggerCharacterisation(_Rec):
    """P9: what circumstance a sublimit / extension / limit clause's GROUNDED wording states its trigger on.
    A characterisation, never 'triggered' — S9 evaluates it against the claim facts. `quote` is a verbatim
    slice of the record's own shown wording (checked by the code)."""
    dimensions: List[str] = CL("trigger_dimension")
    basis: Optional[str] = C("limit_kind", None)
    perils: List[Term] = D("normalized_peril", factory=list)
    stages: List[Term] = D("risk_stage", factory=list)
    conveyance_modes: List[str] = L()
    expense_heads: List[Term] = D("expense_head", factory=list)
    interests: List[str] = CL("section_interest")
    quote: Optional[str] = None

    def validate(self, where=""):
        super().validate(where)
        if not self.dimensions:
            raise ModelError("%s: a characterisation names at least one dimension" % where)


_ANSWERS = {"exclusion": "exclusion_engagement", "condition": "applicability_answer"}
_OPEN = {"mapping_answer": "uncertain", "exclusion_engagement": "insufficient_facts",
         "applicability_answer": "insufficient_facts"}


def answer_key(record_type: str) -> str:
    """The answer vocabulary of a mapping record type (plan S8 per-type answer sets)."""
    return _ANSWERS.get(record_type, "mapping_answer")


def open_answer(record_type: str) -> str:
    return _OPEN[answer_key(record_type)]


@dataclass
class MappingRecord(_Rec):
    """ONE policy record's mapping to ONE claim event (S8). derivation.method = llm_classification; its
    inputs are the policy id and the claim fact ids the answer rests on. Only `answered` / `downgraded`
    records are complete; a rejected / missing record carries its type's OPEN answer."""
    mapping_id: str
    event_id: str
    policy_id: str
    record_type: str = C("mapping_record_type")
    status: str = C("mapping_record_status")
    answer: str = field(default=None, metadata={"required": True})
    maps_affected_subject: Optional[str] = C("mapping_answer", None)
    subject_ids: List[str] = L()
    claim_ids: List[str] = L()
    reason: Optional[str] = None
    reason_codes: List[str] = CL("reason_code")
    trigger: Optional[TriggerCharacterisation] = None
    batch_id: Optional[str] = None
    derivation: Optional[DerivationInfo] = None

    def validate(self, where=""):
        super().validate(where)
        key = answer_key(self.record_type)
        O.check_control(key, self.answer, "%s.answer" % where)
        if self.status in ("rejected", "missing") and self.answer != open_answer(self.record_type):
            raise ModelError("%s: a %s record carries its type's open answer" % (where, self.status))
        if self.maps_affected_subject is not None and self.record_type != "insured_value":
            raise ModelError("%s: maps_affected_subject is an insured-value answer" % where)
        if self.trigger is not None and self.record_type not in ("limit", "addon", "limit_clause"):
            raise ModelError("%s: a trigger characterisation belongs to a limit / extension / limit clause" % where)
        if self.status in ("answered", "downgraded"):
            if self.derivation is None or self.derivation.method != "llm_classification":
                raise ModelError("%s: a classified record's derivation is llm_classification" % where)


@dataclass
class MappingBatch(_Rec):
    batch_id: str
    event_id: str
    status: str = C("mapping_run_status")
    policy_ids: List[str] = L()
    reason_code: Optional[str] = C("reason_code", None)
    why: Optional[str] = None


@dataclass
class MappingResult(_Rec):
    """The validated S8 mapping of one case: one record per (event, policy record), the batches that
    produced them, the claim-evidence grounding they were validated against and the cache identity of
    the inputs. Surveyor / engine data only — never printed."""
    version: str
    status: str = C("mapping_run_status")
    cache_key: Optional[str] = None
    event_ids: List[str] = L()
    records: List[MappingRecord] = L()
    batches: List[MappingBatch] = L()
    grounding: List[FactGrounding] = L()
    notes: List[str] = L()

    def validate(self, where=""):
        super().validate(where)
        seen = set()
        for r in self.records:
            k = (r.event_id, r.policy_id)
            if k in seen:
                raise ModelError("%s: one mapping record per event and policy record, %s twice" % (where, k))
            seen.add(k)
            if self.event_ids and r.event_id not in self.event_ids:
                raise ModelError("%s: record %s names unknown event %r" % (where, r.mapping_id, r.event_id))
        ids = [r.mapping_id for r in self.records]
        if len(ids) != len(set(ids)):
            raise ModelError("%s: duplicate mapping id" % where)

    def for_event(self, event_id: str) -> Dict[str, MappingRecord]:
        return {r.policy_id: r for r in self.records if r.event_id == event_id}


def check_links(policy: PolicyModel, derivation: Derivation) -> List[str]:
    """Cross-object rules a single record cannot see. [] = consistent."""
    errs: List[str] = []
    ids = policy.ids()
    never = set(O.values("never_operative_primary"))
    for s in derivation.applicable_sections:
        sec = policy.section(s.sid)
        if sec is None:
            errs.append("applicable section %r is not in the policy" % s.sid)
        elif sec.insuring_status != "granted":
            errs.append("applicable section %r is %s — a printed heading is not cover" % (s.sid, sec.insuring_status))
    for vid in derivation.operative_value.vids:
        if ids.get(vid) != "value":
            errs.append("operative value %r is not a policy value" % vid)
    for r in derivation.derivation_roles:
        v = policy.value(r.vid)
        if v is None:
            errs.append("role for unknown value %r" % r.vid)
        elif r.role.startswith("operative_primary") and v.value_concept in never:
            errs.append("%s (%s) cannot be %s" % (r.vid, v.value_concept, r.role))
    refs = [(d.vid, "sublimit") for d in derivation.sublimits] + [(d.pid, "add-on") for d in derivation.addons] \
        + [(d.pid, "exclusion") for d in derivation.exclusions] + [(d.pid, "warranty") for d in derivation.warranties] \
        + [(d.sid, "section decision") for d in derivation.section_decisions]
    for e in ([derivation.excess] if derivation.excess else []) + derivation.excesses:
        refs += [(x, "excess") for x in ([e.vid] if e.vid else []) + e.candidates + ([e.sid] if e.sid else [])]
        refs += [(x.ref, "excess rejection") for x in e.rejected]
    for m in derivation.subject_values:
        refs += [(x, "subject mapping") for x in m.vids + m.sids]
    if derivation.valuation:
        refs += [(x, "valuation source") for x in derivation.valuation.sources]
    errs += ["%s refers to %r, not in the policy" % (what, i) for i, what in refs if i not in ids]
    for e in derivation.events:
        errs += ["event %s: %s" % (e.event_id, x) for x in check_links(policy, e.derivation)]
    return errs
