"""P9 — S8: THE claim-to-policy mapping (the ONE relevance judgement under POLICY_ENGINE=v2).

    ground_claim(claim, pages)                  -> {fact id: FactGrounding}     deterministic, no call
    map_policy(policy, claim, grounding, call)  -> MappingResult                one classify call per batch
    run(policy, claim, pages, call, cached)     -> MappingResult                ground + cache + map
    for_derivation(result, policy, claim, pages)-> MappingResult                the validated result, or 'stale'

It CLASSIFIES already-extracted policy records against already-built claim facts; it never extracts,
never changes the PolicyModel or the ClaimModel, never selects an operative sum insured or an excess,
never decides coverage, admissibility or a breach. P6 (derive.py) combines the validated mapping with
the grounded policy and claim facts and stays the deterministic decision engine.

Permanent rules (tests: tools/test_policy_mapping.py):
  * CLAIM EVIDENCE IS GROUNDED FIRST. Every claim-document source is re-found on the STORED claim page
    text with P8's own locator (`extract.find_spans`): verified / fuzzy on the cited page; printed only on
    another page -> ungrounded (GROUNDING_PAGE_MISMATCH, never repaired); no page cited and printed on
    several pages -> ungrounded (QUOTE_AMBIGUOUS, never a pick); not printed / no quote -> ungrounded; no
    stored text -> ungrounded (CLAIM_TEXT_UNAVAILABLE). A website-API or manual record is NOT page
    evidence (no page status): it supports a fact through the source hierarchy. A photograph has no page
    text. Grounding never deletes a claim fact.
  * A definite answer rests on at least one SUPPORTED claim fact it cites; resting only on ungrounded
    facts it is downgraded to its type's open answer (MAPPING_UNGROUNDED_SUPPORT) — never kept definite.
  * One mapping per claim EVENT (A27): the request shows ONE event's facts; facts of another event reach
    it only through an explicit bi_results_from_md relation. Ids never cross otherwise.
  * Policy records are addressed by their ids (a section by its sid, never its printed title — A62).
  * No figures: no claim amount, no policy amount (currency-marked or grouped figures in shown text are
    withheld); no document bundle, no report prose; a provision shows its own grounded wording only.
  * Completion: a batch is applied only when the provider AND the parser completed it and every
    requested id appears exactly once; anything else leaves every record of the batch MISSING (open).
  * A trigger characterisation is structure (dimensions + ontology terms + a verbatim quote of the
    record's own wording) — never 'triggered'; S9 evaluates it.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from backend.policy_engine import model as M
from backend.policy_engine import ontology as O

MAPPING_VERSION = "p9.5"   # p9.5: A89 schema grouped by record type (p9.4 exceeded the provider's optional-parameter limit)
OPERATION = "policy_mapping"
CLAIM_EVENT = "claim"               # the pseudo event of a claim with no single loss event (derive.mapping_event_id)
BATCH_MAX = 120
BATCH_CHARS = 60000
ANSWER_CHARS = 240                  # per-record output budget (tokens ~ chars / 4, generous)
MIN_QUOTE = 3
_RECORD_SUPPORT = ("website_api", "user_manual")
# claim attributes that describe HOW / WHERE (never an amount or a measured figure)
CLAIM_ATTRIBUTE_KINDS = ("vehicle_number", "route", "carrier", "lr_gr_number", "transhipment", "alternate_vehicle",
                         "tarpaulin_condition", "repair_disposition")
_REPLY_KEYS = {"event_id", "records"}
_RECORD_KEYS = {"id", "answer", "maps_affected_subject", "subject_ids", "claim_ids", "reason", "trigger"}
_TRIGGER_KEYS = {"dimensions", "basis", "perils", "stages", "conveyance_modes", "expense_heads", "interests", "quote"}

Call = Callable[[str, str, int], Tuple[str, bool]]      # (prompt, cached prefix, max tokens) -> (text, complete)


# ═════════════════════════════════════════════════════════════════════════════
# Figures withheld (no claim amount, no policy amount is ever a relevance signal)
# ═════════════════════════════════════════════════════════════════════════════
_MONEY_RE = re.compile(
    r"(?:(?:rs|inr|usd|eur|gbp)\.?|[₹$€£`])\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:/-|lakhs?|lacs?|crores?|cr\b|mn\b|million|billion))?"
    r"|\b\d{1,3}(?:,\d{2,3}){2,}(?:\.\d+)?\b|\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|\b\d{5,}(?:\.\d+)?\b", re.I)
WITHHELD = "[amount]"


def withhold(text: Any, raws: Iterable[str] = ()) -> str:
    """Text with every currency-marked / grouped / long figure (and every given raw amount) replaced."""
    t = str(text or "")
    for r in sorted({str(x) for x in raws if x and re.search(r"\d", str(x)) and len(str(x).strip()) >= 4},
                    key=len, reverse=True):
        t = t.replace(r.strip(), WITHHELD)
    return _MONEY_RE.sub(WITHHELD, t)


def _ws(s: Any) -> str:
    return " ".join(str(s or "").split())


def _tj(t: Any) -> Any:
    return O.term_to_json(t) if t is not None else None


# ═════════════════════════════════════════════════════════════════════════════
# Claim-evidence grounding (deterministic; the P5 deferral, delivered here)
# ═════════════════════════════════════════════════════════════════════════════
def claim_page_text(pages: Optional[Dict[str, List[dict]]]) -> Dict[str, Dict[int, str]]:
    """{document: [{page_no, text}]} (adapter.stored_pages shape) -> {document: {page: raw text}}."""
    out: Dict[str, Dict[int, str]] = {}
    for doc, ps in (pages or {}).items():
        for i, p in enumerate(ps or []):
            try:
                n = int(p.get("page_no") or i + 1)
            except (TypeError, ValueError):
                n = i + 1
            out.setdefault(doc, {})[n] = str(p.get("text") or "")
    return out


def _printed_on(raw: str, parts: List[str]) -> Optional[str]:
    """'verified' / 'fuzzy' when every part is printed on the page (P8's locator), else None."""
    from backend.policy_engine.extract import find_spans
    worst = "verified"
    for q in parts:
        hits = find_spans(raw, q)
        if not hits:
            return None
        if all(st != "verified" for _a, _b, st in hits):
            worst = "fuzzy"
    return worst


def ground_source(src: M.ClaimSource, text: Dict[str, Dict[int, str]]) -> M.SourceGrounding:
    """ONE claim source against the stored page text of its document."""
    base = dict(source_type=src.source_type, category=src.category, document_id=src.document_id, page=src.page)
    if src.source_type in _RECORD_SUPPORT:
        return M.SourceGrounding(supports=True, **base)          # an attested record, not a page quote
    q = str(src.quote or "")
    # P5 joins one item row's cells with ' | ' (claim._spec_statements): each cell must be printed
    parts = [p.strip() for p in q.split(" | ") if p.strip()] if " | " in q else [q.strip()]
    parts = [p for p in parts if p]
    if not parts or sum(len(re.sub(r"\W", "", p)) for p in parts) < MIN_QUOTE:
        return M.SourceGrounding(status="ungrounded", reason_code="UNGROUNDED_VALUE", **base)
    pages = text.get(src.document_id or "")
    if not pages:
        return M.SourceGrounding(status="ungrounded", reason_code="CLAIM_TEXT_UNAVAILABLE", **base)
    found = {n: st for n, raw in sorted(pages.items()) for st in [_printed_on(raw, parts)] if st}
    if src.page is not None and src.page in found:
        return M.SourceGrounding(status=found[src.page], supports=True, found_pages=sorted(found), **base)
    if not found:
        return M.SourceGrounding(status="ungrounded", reason_code="UNGROUNDED_VALUE", **base)
    if src.page is not None:           # printed, but not on the page it cites: kept as a discrepancy, never repaired
        return M.SourceGrounding(status="ungrounded", reason_code="GROUNDING_PAGE_MISMATCH", found_pages=sorted(found),
                                 **base)
    if len(found) > 1:                 # no page cited, printed on several: never a pick
        return M.SourceGrounding(status="ungrounded", reason_code="QUOTE_AMBIGUOUS", found_pages=sorted(found), **base)
    n = next(iter(found))
    return M.SourceGrounding(status=found[n], supports=True, found_pages=[n], **base)


def claim_facts(claim: M.ClaimModel) -> List[Tuple[str, str, List[str], List[M.ClaimSource]]]:
    """(fact id, kind, event ids, sources) of every sourced claim fact. Ids are the ClaimModel's own; an
    interest / expense with no id takes the id derive.py gives it; a phase its event-scoped position."""
    out: List[Tuple[str, str, List[str], List[M.ClaimSource]]] = []
    first = claim.events[0].event_id if claim.events else None

    def ev(r) -> List[str]:
        e = getattr(r, "event_id", None) or (list(getattr(r, "event_ids", []) or []) or None)
        if isinstance(e, list):
            return e
        return [e] if e else ([first] if first else [])

    for e in claim.events:
        out.append((e.event_id, "event", [e.event_id], list(e.sources)))
        for i, p in enumerate(e.phases):
            out.append((phase_id(e.event_id, i, p), "phase", [e.event_id], list(p.sources)))
    for kind, recs, attr in (("date", claim.dates, "date_id"), ("location", claim.locations, "location_id"),
                             ("subject", claim.subjects, "subject_id"), ("cause", claim.causes, "cause_id"),
                             ("quantity", claim.quantities, "quantity_id"), ("salvage", claim.salvage, "salvage_id"),
                             ("recovery", claim.recoveries, "recovery_id"),
                             ("attribute", claim.attributes, "attribute_id"), ("photo", claim.photos, "photo_id"),
                             ("value", claim.values, "value_id")):
        for r in recs:
            if getattr(r, attr, None):
                out.append((getattr(r, attr), kind, ev(r), list(r.sources)))
    for it in claim.interests:
        out.append((interest_id(it), "interest", ev(it), list(it.sources)))
    for x in claim.expense_heads:
        out.append((expense_id(x), "expense", ev(x), list(x.sources)))
    return out


def phase_id(event_id: str, i: int, p: M.PhaseEvidence) -> str:
    return p.fact_id or "%s#phase%d" % (event_id, i + 1)


def interest_id(it: M.ClaimInterest) -> str:
    return it.interest_id or "interest:" + it.interest


def expense_id(x: M.ExpenseHead) -> str:
    return x.expense_id or "brief:expense:%s" % (x.head if isinstance(x.head, str) else getattr(x.head, "value", x.head))


def ground_claim(claim: M.ClaimModel, pages: Optional[Dict[str, List[dict]]]) -> Dict[str, M.FactGrounding]:
    """Every sourced claim fact's grounding against the stored claim-document page text. Offline, no OCR,
    no provider. The ClaimModel is read, never changed; an ungrounded fact stays in it."""
    text = claim_page_text(pages)
    out: Dict[str, M.FactGrounding] = {}
    for fid, kind, evs, srcs in claim_facts(claim):
        gs = [ground_source(s, text) for s in srcs]
        prev = out.get(fid)
        if prev is not None:            # the same id twice (never in a valid model): keep both source lists
            gs = prev.sources + gs
        out[fid] = M.FactGrounding(fact_id=fid, kind=kind, supports=any(g.supports for g in gs),
                                   event_ids=[e for e in evs if e], sources=gs)
    return out


def grounding_label(g: Optional[M.FactGrounding]) -> str:
    """What the request shows for a fact's grounding (display only)."""
    if g is None:
        return "no_source"
    best = [s for s in g.sources if s.supports]
    if not best:
        return "ungrounded"
    if any(s.status == "verified" for s in best):
        return "verified"
    if any(s.status == "fuzzy" for s in best):
        return "fuzzy"
    return "api_record" if any(s.source_type == "website_api" for s in best) else "manual_record"


# ═════════════════════════════════════════════════════════════════════════════
# Event scopes (the SAME slicing derive.py uses — A27)
# ═════════════════════════════════════════════════════════════════════════════
def event_views(claim: M.ClaimModel) -> List[Tuple[str, M.ClaimModel, Dict[str, M.ClaimModel]]]:
    """[(event id, that event's own ClaimModel, {upstream event id: its model} crossing ONLY an explicit
    bi_results_from_md relation)] — derive.py derives exactly these scopes."""
    from backend.policy_engine import derive as DV
    loss = [(ev, cm) for ev, cm in DV._event_claims(claim) if DV._loss_facts(cm)]
    if len(loss) >= 2:
        models = {ev.event_id: cm for ev, cm in loss}
        out = []
        for ev, cm in loss:
            up = {r.from_event: models[r.from_event] for r in claim.event_relations
                  if r.relation == "bi_results_from_md" and r.to_event == ev.event_id and r.from_event in models}
            out.append((ev.event_id, cm, up))
        return out
    if len(loss) == 1:
        return [(loss[0][0].event_id, loss[0][1], {})]
    return [(DV.mapping_event_id(claim), claim, {})]


def _claim_block(event_id: str, cm: M.ClaimModel, up: Dict[str, M.ClaimModel], g: Dict[str, M.FactGrounding],
                 raws: List[str]) -> Tuple[dict, Dict[str, str]]:
    """The event's claim facets (ids, wording, ontology terms, status, source category, grounding) and
    {allowed claim id: kind}. No amount, no quantity, no date, no report prose."""
    allowed: Dict[str, str] = {}

    def gl(fid: str) -> str:
        return grounding_label(g.get(fid))

    def cat(r) -> Optional[str]:
        return r.sources[0].category if getattr(r, "sources", None) else None

    def facets(model: M.ClaimModel, eid: str) -> dict:
        b: Dict[str, Any] = {}
        evs = [e for e in model.events if e.event_id == eid] or model.events[:1]
        if evs:
            e = evs[0]
            b["event"] = {"id": e.event_id, "type": _tj(e.event_type), "description": withhold(e.description, raws) or None,
                          "status": e.status, "grounding": gl(e.event_id)}
            allowed[e.event_id] = "event"
            b["stages"] = []
            for i, p in enumerate(e.phases):
                pid = phase_id(e.event_id, i, p)
                allowed[pid] = "phase"
                b["stages"].append({"id": pid, "stage": _tj(p.phase), "matched": p.matched, "grounding": gl(pid)})
        b["causes"] = [{"id": c.cause_id, "text": withhold(c.text, raws), "level": c.level, "status": c.status,
                        "perils": [_tj(p.peril) for p in c.peril_candidates], "source": cat(c), "grounding": gl(c.cause_id)}
                       for c in model.causes]
        b["subjects"] = [{"id": s.subject_id, "description": withhold(s.description, raws),
                          "specification": withhold(s.specification, raws) or None,
                          "identifiers": [{"kind": i.kind, "raw": i.raw, "partial": i.partial} for i in s.identifiers],
                          "families": [_tj(f) for f in s.family_candidates],
                          "categories": [_tj(c) for c in s.category_candidates], "status": s.status,
                          "source": cat(s), "grounding": gl(s.subject_id)} for s in model.subjects]
        b["interests"] = [{"id": interest_id(i), "interest": i.interest, "occurred": i.occurred, "claimed": i.claimed,
                           "grounding": gl(interest_id(i))} for i in model.interests]
        b["locations"] = [{"id": l.location_id, "role": l.role, "text": withhold(l.raw, raws), "grounding": gl(l.location_id)}
                          for l in model.locations]
        b["attributes"] = [{"id": a.attribute_id, "kind": a.kind, "text": withhold(a.raw, raws), "status": a.status,
                            "grounding": gl(a.attribute_id)} for a in model.attributes if a.kind in CLAIM_ATTRIBUTE_KINDS]
        b["expenses"] = [{"id": expense_id(x), "head": _tj(x.head), "incurred": x.incurred, "claimed": x.claimed,
                          "supported": x.supported, "grounding": gl(expense_id(x))} for x in model.expense_heads]
        for k, key in (("causes", "cause"), ("subjects", "subject"), ("interests", "interest"),
                       ("locations", "location"), ("attributes", "attribute"), ("expenses", "expense")):
            for r in b[k]:
                allowed[r["id"]] = key
        if not b.get("stages"):
            b.pop("stages", None)
        return {k: v for k, v in b.items() if v not in ([], None)}

    block = {"event_id": event_id, **facets(cm, event_id)}
    rels = []
    for fe, model in sorted(up.items()):
        f = facets(model, fe)
        rels.append({"relation": "bi_results_from_md", "from_event": fe,
                     "facts": {k: f[k] for k in ("event", "subjects", "interests") if k in f}})
    if rels:
        block["via_relation"] = rels
    return block, allowed


# ═════════════════════════════════════════════════════════════════════════════
# Policy records (by id; facets, never figures)
# ═════════════════════════════════════════════════════════════════════════════
_INSURED = ("policy_si", "declared_value", "si_component")
_LIMITS = ("sublimit", "addon_limit", "liability_limit")


def record_type(rec: Any) -> str:
    from backend.policy_engine import derive as DV
    if isinstance(rec, M.Section):
        return "section"
    if isinstance(rec, M.Value):
        return "insured_value" if rec.value_concept in _INSURED else "limit" if rec.value_concept in _LIMITS \
            else "excess" if rec.value_concept == "deductible" else ""
    t = rec.provision_type
    if t == "exclusion":
        return "exclusion"
    if t in DV._tx("warranty_provision_types"):
        return "condition"
    if t in ("addon_cover", "extension"):
        return "addon"
    if t in ("limit_clause", "memorandum"):
        return "limit_clause"
    return ""                               # a definition, settlement basis, subrogation ...: no derivation reads it


def _scopes(sc: Optional[M.Scopes]) -> Optional[dict]:
    if sc is None:
        return None
    d = sc.to_dict()
    return d or None


def policy_records(policy: M.PolicyModel) -> List[dict]:
    """Every section, value and provision the derivation READS a mapping for (sections, insured values,
    limits, excess, add-ons / extensions, limit clauses, exclusions, warranties / conditions) as a mapping
    record: id, type and facets — a record nothing reads is never asked (no premium, no definition). The shown
    text (label / title / wording) has its figures withheld; a provision shows its OWN grounded wording
    only (never a booklet, never a catalogue text; a referenced-but-absent wording stays absent)."""
    raws = [v.raw for v in policy.values if v.raw]
    items: Dict[str, List[dict]] = {}
    for it in policy.subjects:
        if it.value_vid and it.identifiers:
            items.setdefault(it.value_vid, []).append({k: v for k, v in it.identifiers.to_dict().items() if v})
    out: List[dict] = []
    for s in policy.sections:
        out.append({k: v for k, v in {
            "id": s.sid, "type": "section", "title": withhold(s.title, raws), "path": [withhold(p, raws) for p in s.path],
            "family": _tj(s.family), "interest": s.interest, "insuring_status": s.insuring_status,
            "subject_matters": [_tj(t) for t in s.subject_matters], "coverage_basis": [_tj(t) for t in s.coverage_basis],
            "scopes": _scopes(s.scopes)}.items() if v not in (None, [], "")})
    for v in policy.values:
        if not record_type(v):
            continue
        out.append({k: x for k, x in {
            "id": v.vid, "type": record_type(v), "label": withhold(v.label, raws), "value_concept": v.value_concept,
            "value_state": v.value_state, "limit_type": v.limit_type, "section": v.sid,
            "coverage_basis": _tj(v.coverage_basis), "valuation_basis": _tj(v.valuation_basis),
            "aggregation_basis": _tj(v.aggregation_basis), "subject_matter": _tj(v.subject_matter),
            "property_category": _tj(v.property_category), "item": v.item_id, "items": items.get(v.vid),
            "total_scope": v.total_scope, "scopes": _scopes(v.scopes)}.items() if x not in (None, [], "")})
    for p in policy.provisions:
        if not record_type(p):
            continue
        out.append({k: x for k, x in {
            "id": p.pid, "type": record_type(p), "title": withhold(p.title, raws), "provision_type": p.provision_type,
            "code": p.code, "section": p.sid, "wording_status": p.wording_status,
            "wording": withhold(p.wording, raws) if p.wording_status == "present" and p.wording else None,
            "scopes": _scopes(p.scopes)}.items() if x not in (None, [], "")})
    return out


def batches(records: List[dict], max_n: int = BATCH_MAX, max_chars: int = BATCH_CHARS) -> List[List[dict]]:
    """Consecutive batches of at most `max_n` records and ~`max_chars` characters (a record larger than the
    budget is a batch of its own, never cut)."""
    out: List[List[dict]] = []
    cur: List[dict] = []
    size = 0
    for r in records:
        n = len(json.dumps(r, ensure_ascii=False))
        if cur and (len(cur) >= max_n or size + n > max_chars):
            out.append(cur)
            cur, size = [], 0
        cur.append(r)
        size += n
    if cur:
        out.append(cur)
    return out


# ═════════════════════════════════════════════════════════════════════════════
# The request
# ═════════════════════════════════════════════════════════════════════════════
RULES = """CLAIM-TO-POLICY MAPPING — classification only

You receive the facts of ONE claim event (with ids) and a list of policy records (with ids). For every policy
record answer how it relates to THIS event. You CLASSIFY. You do NOT decide cover, admissibility, the
applicable sum insured, the applicable excess, compliance or breach — a deterministic engine does that.

ANSWER SETS (by record "type"):
- section, insured_value, limit, excess, addon, limit_clause -> "answer": "true" | "false" | "uncertain"
    true      = the record materially maps to this claim event (its subject / interest / peril / section)
    false     = the claim facts ESTABLISH it concerns another subject / interest / peril / section
    uncertain = the facts supplied establish neither
- insured_value additionally -> "maps_affected_subject": "true" | "false" | "uncertain" and "subject_ids":
    the ids of the damaged subjects it was compared with. Whether THIS insured value measures the affected
    subject — never whether it is the operative / applicable one, never by comparing amounts
- exclusion -> "answer": "direct" | "potential" | "not_triggered" | "insufficient_facts"
    direct = a genuine connection between the exclusion's own words and the claim facts; potential = a real
    connection needing an unresolved fact; not_triggered = the facts establish it concerns something else;
    insufficient_facts = cannot be characterised on these facts. Presence is not engagement.
- condition (warranty / condition) -> "answer": "applicable" | "not_applicable" | "insufficient_facts"
    Whether it BEARS on this event. Never compliance, never breach, never "violated".
- limit, addon, limit_clause may add "trigger": a STRUCTURED description of the circumstance its OWN shown
    wording / label states:
    {"dimensions": [circumstance|peril|stage|location|conveyance|subject|interest|event|expense|time|territorial],
     "basis": conveyance|location|event|item|aggregate|person|time|expense_extension|liability|other,
     "perils": [...], "stages": [...], "conveyance_modes": [road|rail|sea|air|inland_waterway],
     "expense_heads": [...], "interests": [...], "quote": "<verbatim words of the record's shown text>"}
    Describe the trigger; NEVER say whether it is triggered. Use only terms the wording states.

RULES
1. Cite in "claim_ids" the ids of the claim facts your answer rests on. Any answer other than uncertain /
   insufficient_facts needs at least one; only ids shown for THIS event (or under via_relation) exist.
2. Never true "to be safe". Unknown or missing facts -> uncertain / insufficient_facts.
3. Absence is not a negative: "the claim does not mention X" is NOT false unless the facts state otherwise.
4. Reported is not established; a fact marked "ungrounded" is not evidence.
5. Never judge from the size of a number; figures are withheld on purpose ([amount]).
6. A printed heading is not cover; a same-titled record elsewhere is a different record — answer by id.
7. Never invent a claim fact, a stage, a damaged item, a policy scope or any wording.
8. "reason": one short sentence, no figures.

TRANSPORT CONTRACT: emit the JSON object as the first and only bytes of the reply. Do not emit Markdown
fences, a language tag, leading prose, an explanation, trailing prose, or a second object. Do not return an
empty reply. The complete object must be emitted before the response ends; a partial prefix is invalid.

Return STRICT JSON only, exactly:
{"event_id": "<the event id>", "records": [{"id": "...", "answer": "...", "claim_ids": [...], "reason": "..."}]}
Every requested record id exactly once; no other keys."""

_REQ = "===== POLICY RECORDS (event %s) ====="
_END = "===== ANSWER ====="


def prefix_for(block: dict) -> str:
    """The cached prefix of an event's batches: the rules + THIS event's claim facts (read by rule 1)."""
    return RULES + "\n\n===== CLAIM EVENT =====\n" + json.dumps(block, ensure_ascii=False, sort_keys=True)


def prompt_for(event_id: str, batch: List[dict]) -> str:
    return "%s\n%s\n%s\nAnswer every record above for event %s. Return ONLY the JSON object." % (
        _REQ % event_id, json.dumps({"event_id": event_id, "records": batch}, ensure_ascii=False, sort_keys=True),
        _END, event_id)


_TRIGGER_TYPES = ("limit", "addon", "limit_clause")


def output_schema(request: dict) -> dict:
    """A88 / A89: the reply's TRANSPORT shape for ONE request, for a provider's native structured output (JSON
    schema; `anyOf` / `enum` / `const` / `$ref`). ONE branch per record TYPE present in the request: its `id` is an
    `enum` of exactly the requested ids of that type (request order), its `answer` the answers legal for that type,
    and only that type's optional fields (maps_affected_subject / subject_ids for an insured value, a trigger for a
    limit / add-on / limit clause) — so a cross-type answer and an unrequested id are not representable, while the
    optional-parameter count stays bounded by the number of TYPES, never of records (p9.4's per-id branches carried
    47 optional parameters on a real 64-record request; the provider's limit is 24). Syntax only: whether an answer
    is right, the ids it cites, the trigger vocabulary and the grounding gate stay with validate_record(), and the
    text is still read by the strict parse_reply(), which still checks duplicate / omitted / unknown ids — the
    schema never replaces either."""
    recs = request.get("records") if isinstance(request, dict) else None
    if not isinstance(recs, list) or not recs or not isinstance(request.get("event_id"), str):
        raise ValueError("output_schema needs the mapping request (event_id + its records)")
    ids = {"$ref": "#/$defs/ids"}
    by_type: Dict[str, List[str]] = {}
    for rec in recs:
        by_type.setdefault(rec["type"], []).append(rec["id"])
    branches = []
    for rtype, rids in by_type.items():
        props = {"id": {"type": "string", "enum": rids},
                 "answer": {"type": "string", "enum": sorted(O.values(M.answer_key(rtype)))},
                 "claim_ids": ids, "reason": {"type": "string"}}
        if rtype == "insured_value":
            props["maps_affected_subject"] = {"type": "string", "enum": sorted(O.values("mapping_answer"))}
            props["subject_ids"] = ids
        if rtype in _TRIGGER_TYPES:
            props["trigger"] = {"$ref": "#/$defs/trigger"}
        branches.append({"type": "object", "additionalProperties": False,
                         "required": ["id", "answer", "claim_ids", "reason"], "properties": props})
    trigger = {"type": "object", "additionalProperties": False,
               "properties": {k: ({"type": "string"} if k in ("basis", "quote") else ids) for k in sorted(_TRIGGER_KEYS)}}
    return {"type": "object", "additionalProperties": False, "required": ["event_id", "records"],
            "properties": {"event_id": {"type": "string", "const": request["event_id"]},
                           "records": {"type": "array", "items": {"anyOf": branches}}},
            "$defs": {"ids": {"type": "array", "items": {"type": "string"}}, "trigger": trigger}}


def parse_request(prompt: str) -> Optional[dict]:
    """The request JSON of a mapping prompt (tools' test doubles read it)."""
    m = re.search(r"===== POLICY RECORDS \(event [^)]*\) =====\n(.*)\n" + re.escape(_END), prompt or "", re.S)
    try:
        return json.loads(m.group(1)) if m else None
    except ValueError:
        return None


def parse_reply(text: str) -> Tuple[Optional[dict], str]:
    """Strict: ONE JSON object with exactly the contract keys; anything else is unusable (never salvaged)."""
    t = (text or "").strip()
    if not t:
        return None, "empty reply"
    try:
        obj = json.loads(t)
    except ValueError as e:
        return None, "not strict JSON (%s)" % str(e)[:60]
    if not isinstance(obj, dict) or set(obj) != _REPLY_KEYS or not isinstance(obj.get("records"), list):
        return None, "not the contract object"
    return obj, ""


# ═════════════════════════════════════════════════════════════════════════════
# Validation of ONE answered record
# ═════════════════════════════════════════════════════════════════════════════
def _trigger(raw: Any, shown: str) -> Tuple[Optional[M.TriggerCharacterisation], str]:
    if raw is None:
        return None, ""
    if not isinstance(raw, dict) or set(raw) - _TRIGGER_KEYS:
        return None, "trigger carries keys outside the contract (a characterisation never says 'triggered')"
    from backend.policy_engine import derive as DV
    modes = set(DV._entries("conveyance_modes"))
    try:
        dims = [str(d) for d in raw.get("dimensions") or []]
        for d in dims:
            O.check_control("trigger_dimension", d, "trigger")
        basis = raw.get("basis")
        if basis is not None:
            O.check_control("limit_kind", basis, "trigger")
        listed = lambda key, xs: [x for x in (xs or []) if isinstance(x, str)] if all(          # noqa: E731
            isinstance(x, str) and x in O.values(key) for x in (xs or [])) else None
        perils, stages = listed("normalized_peril", raw.get("perils")), listed("risk_stage", raw.get("stages"))
        heads, ints = listed("expense_head", raw.get("expense_heads")), listed("section_interest", raw.get("interests"))
        cm = [str(x) for x in raw.get("conveyance_modes") or []]
        if None in (perils, stages, heads, ints) or not set(cm) <= modes:
            return None, "trigger names a term outside the ontology (never a new policy scope)"
        quote = _ws(raw.get("quote"))
        if not quote or _ws(quote).lower() not in _ws(shown).lower():
            return None, "trigger quote is not the record's own shown wording"
        t = M.TriggerCharacterisation(dimensions=dims, basis=basis, perils=perils, stages=stages, conveyance_modes=cm,
                                      expense_heads=heads, interests=ints, quote=quote)
        t.validate("trigger")
        return t, ""
    except (O.OntologyError, M.ModelError, TypeError) as e:
        return None, "trigger invalid (%s)" % str(e)[:80]


def _open(rec: dict, event_id: str, batch_id: str, n: int, status: str, code: str, why: str) -> M.MappingRecord:
    return M.MappingRecord(mapping_id="MP%s.%d" % (batch_id, n), event_id=event_id, policy_id=rec["id"],
                           record_type=rec["type"], status=status, answer=M.open_answer(rec["type"]),
                           reason=why[:200], reason_codes=[code], batch_id=batch_id)


def validate_record(raw: dict, rec: dict, event_id: str, batch_id: str, n: int, allowed: Dict[str, str],
                    grounding: Dict[str, M.FactGrounding]) -> M.MappingRecord:
    """One reply record -> a MappingRecord: answered, downgraded (only ungrounded support) or rejected."""
    rtype = rec["type"]
    if set(raw) - _RECORD_KEYS:
        return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID", "keys outside the contract")
    answer = str(raw.get("answer") if raw.get("answer") is not None else "").strip().lower()
    if answer not in O.values(M.answer_key(rtype)):
        return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID",
                     "illegal answer %r for a %s record" % (answer[:30], rtype))
    cids = raw.get("claim_ids") or []
    sids = raw.get("subject_ids") or []
    if not isinstance(cids, list) or not isinstance(sids, list) or not all(isinstance(i, str) for i in cids + sids):
        return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID", "claim / subject ids are not a list of ids")
    bad = [i for i in cids if i not in allowed]
    if bad:
        return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID",
                     "cites claim id(s) this event does not carry: %s" % ", ".join(bad[:4]))
    mas = raw.get("maps_affected_subject")
    if rtype == "insured_value":
        mas = str(mas).strip().lower() if mas is not None else "uncertain"
        if mas not in O.values("mapping_answer"):
            return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID", "illegal maps_affected_subject")
        if [i for i in sids if allowed.get(i) != "subject"]:
            return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID", "subject_ids are not damaged subjects")
    elif mas is not None or sids:
        return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID", "subject answers belong to insured values")
    reason = _ws(raw.get("reason"))[:200]
    if reason and withhold(reason) != reason:
        return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID", "the reason cites a figure")
    trig = None
    if raw.get("trigger") is not None:
        if rtype not in ("limit", "addon", "limit_clause"):
            return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID", "a trigger on a %s record" % rtype)
        shown = " ".join(str(rec.get(k) or "") for k in ("label", "title", "wording"))
        trig, err = _trigger(raw.get("trigger"), shown)
        if err:
            return _open(rec, event_id, batch_id, n, "rejected", "MAPPING_INVALID", err)
    # the grounding gate: a definite answer needs at least one SUPPORTED claim fact among those it cites;
    # a definite maps_affected_subject (A70) needs the subjects it NAMES, every one of them supported —
    # a grounded cause / date / event never stands in for an ungrounded subject
    opened = M.open_answer(rtype)

    def supported(i: str) -> bool:
        return grounding.get(i) is not None and grounding[i].supports

    support = [i for i in cids if supported(i)]
    codes: List[str] = []
    status = "answered"
    whys: List[str] = []
    if answer != opened and not support:
        answer = opened
        whys.append("no supported claim fact behind it (cited: %s)" % (", ".join(cids) or "none"))
    if mas not in (None, "uncertain") and not (sids and all(supported(i) for i in sids)):
        mas = "uncertain"
        whys.append("the affected subject(s) it names are not supported (%s)" % (
            ", ".join(i for i in sids if not supported(i)) or "none named"))
    if whys:
        status, codes = "downgraded", ["MAPPING_UNGROUNDED_SUPPORT"]
        reason = (" / ".join(whys) + " — kept open")[:200]
    definite = answer != opened or (mas not in (None, "uncertain"))
    if not whys and not definite:
        codes = ["MAPPING_UNCERTAIN"]
    dv = M.DerivationInfo(method="llm_classification", inputs=[rec["id"]] + cids, policy_ids=[rec["id"]], claim_ids=cids,
                          reason_codes=codes, status="resolved" if status == "answered" and definite else "unknown")
    return M.MappingRecord(mapping_id="MP%s.%d" % (batch_id, n), event_id=event_id, policy_id=rec["id"], record_type=rtype,
                           status=status, answer=answer, maps_affected_subject=mas if rtype == "insured_value" else None,
                           subject_ids=list(sids) if rtype == "insured_value" else [], claim_ids=list(cids),
                           reason=reason or None, reason_codes=codes, trigger=trig, batch_id=batch_id, derivation=dv)


# ═════════════════════════════════════════════════════════════════════════════
# The stage
# ═════════════════════════════════════════════════════════════════════════════
def cache_key(policy: M.PolicyModel, claim: M.ClaimModel, grounding: Dict[str, M.FactGrounding]) -> str:
    """The identity of a mapping's inputs: the mapping version, the whole policy model, the whole claim model
    (its events included) and the claim grounding. Any change -> another key (never keyed by the case)."""
    # The documentary excess inventory is never part of a mapping request, so it never stales one.
    pd = {k: v for k, v in policy.to_dict().items() if k != "policy_excess_candidates"}
    blob = json.dumps({"v": MAPPING_VERSION, "p": pd, "c": claim.to_dict(),
                       "g": {k: g.to_dict() for k, g in sorted(grounding.items())},
                       "rules": hashlib.sha256(RULES.encode("utf-8")).hexdigest()},
                      sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def empty(status: str, why: str = "", key: Optional[str] = None) -> M.MappingResult:
    """A result carrying no answer (not_run / failed / stale): every mapping-dependent conclusion stays open."""
    return M.MappingResult(version=MAPPING_VERSION, status=status, cache_key=key, notes=[why] if why else [])


def map_policy(policy: M.PolicyModel, claim: M.ClaimModel, grounding: Dict[str, M.FactGrounding], call: Call,
               batch_max: int = BATCH_MAX, batch_chars: int = BATCH_CHARS) -> M.MappingResult:
    """Every policy record x every claim event -> ONE validated MappingRecord. `call` is injected (the
    classify tier in production, a recorded / fake reply in tests); the first batch of an event primes the
    cached prefix, the rest follow serially. Never modifies its inputs."""
    before = (json.dumps(policy.to_dict(), sort_keys=True), json.dumps(claim.to_dict(), sort_keys=True))
    recs = policy_records(policy)
    raws = [v.raw for v in policy.values if v.raw] + [v.raw for v in claim.values if v.raw] + \
        [v.normalized for v in claim.values if v.normalized]
    views = event_views(claim)
    out: List[M.MappingRecord] = []
    bl: List[M.MappingBatch] = []
    for ei, (eid, cm, up) in enumerate(views):
        block, allowed = _claim_block(eid, cm, up, grounding, raws)
        prefix = prefix_for(block)
        for bi, batch in enumerate(batches(recs, batch_max, batch_chars)):
            bid = "%d.%d" % (ei + 1, bi + 1)
            ids = [r["id"] for r in batch]
            text, complete = "", False
            try:
                text, complete = call(prompt_for(eid, batch), prefix, 400 + ANSWER_CHARS // 4 * len(batch) * 2)
            except Exception as e:                         # a provider failure: the batch is missing, never guessed
                why = "call failed (%s)" % type(e).__name__
            else:
                why = ""
            obj, err = (None, why or "the provider did not complete the reply") if not complete or why else parse_reply(text)
            if obj is not None:
                got = [str(r.get("id")) if isinstance(r, dict) else None for r in obj["records"]]
                if obj.get("event_id") != eid:
                    obj, err = None, "wrong event id %r" % obj.get("event_id")
                elif None in got:
                    obj, err = None, "a record is not an object with an id"
                elif len(got) != len(set(got)):
                    obj, err = None, "duplicate record id(s)"
                elif set(got) - set(ids):
                    obj, err = None, "unknown policy id(s): %s" % ", ".join(sorted(set(got) - set(ids))[:4])
                elif set(ids) - set(got):
                    obj, err = None, "omitted requested id(s): %s" % ", ".join(sorted(set(ids) - set(got))[:4])
            if obj is None:
                from backend import strict_runtime as SR
                SR.fail("STRICT_POLICY_MAPPING_INCOMPLETE")
                code = "MAPPING_INCOMPLETE" if (not complete or why) else "MAPPING_INVALID"
                bl.append(M.MappingBatch(batch_id=bid, event_id=eid, policy_ids=ids, status="failed", reason_code=code,
                                         why=err[:200]))
                out += [_open(r, eid, bid, n + 1, "missing", code, "batch %s: %s" % (bid, err)) for n, r in enumerate(batch)]
                continue
            by = {str(r["id"]): r for r in obj["records"]}
            got_recs = [validate_record(by[r["id"]], r, eid, bid, n + 1, allowed, grounding) for n, r in enumerate(batch)]
            bl.append(M.MappingBatch(batch_id=bid, event_id=eid, policy_ids=ids,
                                     status="complete" if all(x.status != "rejected" for x in got_recs) else "incomplete"))
            out += got_recs
    done = [r for r in out if r.status in ("answered", "downgraded")]
    status = "complete" if len(done) == len(out) else "failed" if not done else "incomplete"
    res = M.MappingResult(version=MAPPING_VERSION, status=status, cache_key=cache_key(policy, claim, grounding),
                          event_ids=[v[0] for v in views], records=out, batches=bl,
                          grounding=[grounding[k] for k in sorted(grounding)])
    res = M.MappingResult.from_dict(json.loads(json.dumps(res.to_dict())))
    if (json.dumps(policy.to_dict(), sort_keys=True), json.dumps(claim.to_dict(), sort_keys=True)) != before:
        raise AssertionError("map_policy() modified its inputs")
    return res


def load(result: Any) -> Optional[M.MappingResult]:
    if result is None or isinstance(result, M.MappingResult):
        return result
    return M.MappingResult.from_dict(result)


def run(policy: M.PolicyModel, claim: M.ClaimModel, pages: Optional[Dict[str, List[dict]]], call: Call,
        cached: Any = None) -> Tuple[M.MappingResult, bool]:
    """-> (result, reused). A COMPLETE cached result is reused only for the identical inputs (same key);
    anything else is mapped afresh."""
    g = ground_claim(claim, pages)
    key = cache_key(policy, claim, g)
    try:
        prev = load(cached)
    except (M.ModelError, O.OntologyError, TypeError):
        prev = None
    if prev is not None and prev.cache_key == key and prev.status == "complete" and prev.version == MAPPING_VERSION:
        return prev, True
    return map_policy(policy, claim, g, call), False


def for_derivation(result: Any, policy: M.PolicyModel, claim: M.ClaimModel,
                   pages: Optional[Dict[str, List[dict]]]) -> M.MappingResult:
    """The mapping derive() may read for THESE inputs: the stored result when its key matches the inputs
    recomputed here, else an empty 'stale' result (fail closed — a mapping of other facts is never read)."""
    try:
        res = load(result)
    except (M.ModelError, O.OntologyError, TypeError) as e:
        return empty("failed", "the stored mapping does not load (%s)" % str(e)[:80])
    if res is None:
        return empty("not_run", "the mapping stage has not run")
    if res.status in ("not_run", "failed") and not res.records:
        return res
    key = cache_key(policy, claim, ground_claim(claim, pages))
    if res.cache_key != key:
        return empty("stale", "the mapping was computed for other policy / claim inputs", key)
    return res
