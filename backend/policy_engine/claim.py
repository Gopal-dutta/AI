"""P5 — the Claim Model (S7): claim evidence -> ONE normalised ClaimModel.

What the claim documents SAY happened — never whether a policy responds to it.

Input is a list of claim STATEMENTS (plain dicts), each one fact a reader found in
ONE claim-side source (claim form, intimation, survey / JIR / MOM, statements,
FIR, OEM / RCA report, invoice, estimate, carrier / delivery records, SCADA,
photographs, the website API, a manual entry). `statements_from_fields` /
`statements_from_api` turn a reader's field set / the API record into statements;
`build_claim_model(statements)` normalises them. Rules first, deterministic, no
provider call (an optional classifier is deferred: plan S7 / §11.3).

Permanent invariants (tests: tools/test_policy_claim.py):
  * claim facts are never policy facts: no policy document is a claim source, no
    claim amount is ever a policy-side value_concept; the builder takes NO policy
    input, so the same statements give the same model whatever policy is attached
  * nothing is flattened: several events, dates per role, locations per role, cause
    statements per level, quantities per role, values per kind stay separate records
  * a reported cause is never a confirmed one; a peril candidate never replaces the
    verbatim wording; wording no alias matches stays verbatim (recognition unknown)
  * occurrence / discovery / intimation / survey / repair / shutdown dates never
    substitute for one another; an ambiguous date stays ambiguous
  * conflicts are recorded with both (all) values; a winner is never chosen
  * arithmetic is physical fact only (payload, excess load, elapsed days, tallies) —
    stored as a calculation, never as a contractual effect
  * no coverage, admissibility, applicable sum insured / excess, breach or
    exclusion vocabulary anywhere in the model
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from backend.policy_engine import model as M
from backend.policy_engine import numbers as N
from backend.policy_engine import ontology as O

_DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
PERILS_PATH = os.path.join(_DATA, "perils.json")
SIGNALS_PATH = os.path.join(_DATA, "claim_signals.json")


class ClaimInputError(ValueError):
    """A statement that cannot be a claim fact (bad shape, or a policy source)."""


@lru_cache(maxsize=1)
def perils() -> dict:
    with io.open(PERILS_PATH, encoding="utf-8") as fh:
        return json.load(fh)


@lru_cache(maxsize=1)
def signals() -> dict:
    with io.open(SIGNALS_PATH, encoding="utf-8") as fh:
        return json.load(fh)


# ── phrase matching (plain phrases, word boundaries, hyphens read as spaces) ─
def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[-_–—]", " ", str(s or "").lower())).strip()


@lru_cache(maxsize=None)
def _rx(phrase: str) -> "re.Pattern":
    return re.compile(r"(?<![a-z0-9])" + re.escape(_norm(phrase)) + r"(?![a-z0-9])")


def _find(text: str, phrases) -> List[Tuple[int, int, str]]:
    t = _norm(text)
    return [(m.start(), m.end(), p) for p in phrases for m in _rx(p).finditer(t)]


def _has(text: str, phrases) -> bool:
    return bool(_find(text, phrases))


def _negated(t: str, start: int) -> bool:
    """A negation within the same clause, at most four words before the alias."""
    head = re.split(r"[;,.:]", t[:start])[-1]
    head = re.sub(r"(?<![a-z0-9])no\s*#?\s*\d+", " ", head)          # 'No 2' is a number, not a negation
    head = " ".join(head.split()[-4:])
    return any(_rx(n).search(head) for n in perils()["negations"])


def peril_candidates(text: str, fact_id: str) -> List[M.PerilCandidate]:
    """Candidate perils for one cause statement, in the order the wording names them.
    No alias -> ONE candidate: the verbatim wording as an unknown term."""
    t = _norm(text)
    hits: List[Tuple[int, str, str]] = []
    for ent in perils()["perils"]:
        for s, e, alias in _find(text, ent["aliases"]):
            if not _negated(t, s):
                hits.append((s, ent["peril"], alias))
    hits.sort()
    der = M.DerivationInfo(method="ontology_mapping", inputs=[fact_id])
    out: List[M.PerilCandidate] = []
    for _, peril, alias in hits:
        if all(c.peril != peril for c in out):
            out.append(M.PerilCandidate(peril=peril, matched=alias, derivation=der))
    if not out:
        verbatim = re.sub(r"\s+", " ", str(text or "")).strip() or "unknown"
        out.append(M.PerilCandidate(peril=O.term("normalized_peril", verbatim), derivation=der))
    return out


# ── small parsers ───────────────────────────────────────────────────────────
_TIME = re.compile(r"(?<![\d.:/-])([01]?\d|2[0-3])\s*([:.])\s*([0-5]\d)(?:[:.][0-5]\d)?\s*"
                   r"(a\.?\s?m\.?|p\.?\s?m\.?|hrs?\b|hours\b)?", re.I)


def parse_time(raw: str) -> Optional[str]:
    """'10:30 PM' -> '22:30'; a bare 'HH.MM' only beside am / pm / hrs (it may be a number)."""
    for m in _TIME.finditer(raw or ""):
        h, sep, mi = int(m.group(1)), m.group(2), m.group(3)
        suf = (m.group(4) or "").lower().replace(".", "").replace(" ", "")
        if sep == "." and not suf:
            continue
        if suf in ("am", "pm") and not 1 <= h <= 12:
            continue
        if suf == "pm" and h < 12:
            h += 12
        elif suf == "am" and h == 12:
            h = 0
        return "%02d:%s" % (h, mi)
    return None


def _amount(raw: Any) -> Tuple[Optional[str], Optional[float], Optional[N.ParsedNumber], bool]:
    """(normalized, value, parsed, ambiguous) for a claim amount as printed."""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        d = Decimal(str(raw))
        return N._fmt(d), float(d), None, False
    nums = [p for p in N.scan_numbers(str(raw or ""), whole=True) if p.kind in ("amount", "number")]
    if len(nums) != 1 or nums[0].normalized is None:
        return None, None, None, bool(nums) or bool(re.search(r"\d", str(raw or "")))
    return nums[0].normalized, nums[0].value, nums[0], False


def _quantity(raw: str) -> Tuple[Optional[str], Optional[str]]:
    """(decimal string, unit as printed) of the first figure in a quantity text."""
    for p in N.scan_numbers(raw or "", whole=True):
        if p.kind in ("number", "amount") and p.normalized is not None:
            unit = p.unit or p.currency_code or p.currency_marker     # a counted sum of money keeps its currency
            if not unit:
                m = re.match(r"\s*([A-Za-z][A-Za-z.]*)", (raw or "")[p.end:])
                unit = m.group(1).rstrip(".") if m else None
            return p.normalized, unit
    return None, None


def _tri(v: Any) -> str:
    if v is True or str(v).lower() in ("true", "yes", "y"):
        return "true"
    if v is False or str(v).lower() in ("false", "no", "n"):
        return "false"
    return "unknown"


def _merge_tri(b: "_B", obj: Any, fields, st: dict, oid: str, what: str) -> None:
    """true / false from different statements never overwrite each other: a clash is a
    conflict and the field stays unknown for good."""
    for f in fields:
        new, old = _tri(st.get(f)), getattr(obj, f)
        if new == "unknown" or (oid, f) in b.locked:
            continue
        if old == "unknown":
            setattr(obj, f, new)
        elif old != new:
            b.conflict("FACT_CONFLICT", [oid], "%s: %s stated both %s and %s" % (what, f, old, new))
            b.locked.add((oid, f))
            setattr(obj, f, "unknown")


def _blank(v: Any) -> bool:
    if v is None or v == [] or v == {}:
        return True
    return isinstance(v, str) and _norm(v).strip(" .") in {_norm(b).strip(" .") for b in signals()["blank_values"]}


# ── sources ─────────────────────────────────────────────────────────────────
def _source(st: dict) -> M.ClaimSource:
    s = st.get("source") or {}
    cat = s.get("category") or "unknown"
    stype = {"api": "website_api", "manual_input": "user_manual"}.get(cat, "claim_document")
    page = s.get("page")
    return M.ClaimSource(category=cat, source_type=stype, document_id=s.get("document_id"),
                         page=page if isinstance(page, int) else None, quote=s.get("quote"), speaker=s.get("speaker"))


def _status(st: dict, src: M.ClaimSource, text: str = "") -> str:
    if st.get("status"):
        return st["status"]
    if _has(text, signals()["pending_phrases"]):
        return "pending_confirmation"
    if _has(text, signals()["tentative_phrases"]):
        return "reported"
    return signals()["default_status"].get(src.category, "unknown")


def _skey(src: M.ClaimSource) -> tuple:
    return (src.document_id or src.category, src.speaker or "")


# ── identifiers ─────────────────────────────────────────────────────────────
def _partial(raw: str) -> bool:
    low = (raw or "").lower()
    return any(p in low for p in signals()["partial_markers"])


def identifiers_in(text: str) -> List[M.ItemIdentifier]:
    """Labelled identifiers printed in a description ('Sr. No. 4471', 'WTG-23').
    A value must carry a digit or a masking mark; the text is never guessed at."""
    out: List[M.ItemIdentifier] = []
    for kind, labels in signals()["identifier_labels"].items():
        for lab in labels:
            rx = re.compile(r"(?<![A-Za-z0-9])" + re.escape(lab).replace(r"\ ", r"[\s.]*") +
                            r"[\s.]*[:#\-]?\s*([A-Za-z0-9][A-Za-z0-9/\-*.]*[A-Za-z0-9*.])", re.I)
            for m in rx.finditer(text or ""):
                val = m.group(1).rstrip(".") if not m.group(1).endswith("...") else m.group(1)
                if re.search(r"\d|\*|xx|\.\.\.", val, re.I) and all(i.raw != val for i in out):
                    out.append(M.ItemIdentifier(kind=kind, raw=val, partial=_partial(val)))
    return out


# ═════════════════════════════════════════════════════════════════════════════
# Readers -> statements
# ═════════════════════════════════════════════════════════════════════════════
def _page(pages: Any) -> Optional[int]:
    return int(pages) if isinstance(pages, int) or (isinstance(pages, str) and pages.strip().isdigit()) else None


def _spec_statements(spec: dict, key: str, value: Any, src: dict, ref: str) -> List[dict]:
    kind = spec["kind"]
    raw = value if isinstance(value, (list, dict)) else str(value).strip()
    if kind in ("date", "time"):
        return [{"kind": kind, "role": spec["role"], "raw": raw, "label": key, "source": src}]
    if kind == "location":
        return [{"kind": "location", "role": spec["role"], "raw": raw, "label": key, "source": src}]
    if kind == "cause":
        return [{"kind": "cause", "level": spec["level"], "text": raw, "source": src}]
    if kind == "value":
        return [{"kind": "value", "amount_kind": spec["amount_kind"], "raw": raw, "label": key, "source": src}] \
            if re.search(r"\d", raw) else []
    if kind == "attribute":
        return [{"kind": "attribute", "attribute": spec["attribute"], "raw": raw, "source": src}]
    if kind == "recovery":
        return [{"kind": "recovery", "recovery": spec["recovery"], "reference": raw, "source": src}]
    if kind == "subject":
        return [{"kind": "subject", "ref": ref + "#item", "description": raw, "source": src}]
    if kind == "items":
        out = []
        for i, row in enumerate(value if isinstance(value, list) else []):
            if not isinstance(row, dict) or _blank(row.get("item")):
                continue
            sref = "%s#%d" % (ref, i + 1)
            q = dict(src, quote=" | ".join(str(row.get(k)) for k in ("item", "specification", "quantity", "unit")
                                           if not _blank(row.get(k))))
            out.append({"kind": "subject", "ref": sref, "description": str(row["item"]).strip(),
                        "specification": None if _blank(row.get("specification")) else str(row["specification"]).strip(),
                        "source": q})
            if not _blank(row.get("quantity")):
                out.append({"kind": "quantity", "role": "affected", "subject": sref,
                            "raw": ("%s %s" % (row.get("quantity"), "" if _blank(row.get("unit")) else row["unit"])).strip(),
                            "source": q})
        return out
    raise ClaimInputError("unknown reader spec kind %r" % kind)


def statements_from_fields(document_id: str, doc_type: str, fields: Dict[str, Any],
                           field_pages: Optional[Dict[str, Any]] = None, event: str = "E1") -> List[dict]:
    """A reader's field set for ONE claim-side document -> claim statements. A document
    classified as policy / endorsement / schedule / wording is refused: its content is
    never a claim fact."""
    dt = str(doc_type or "").upper()
    if dt in signals()["refused_doc_types"]:
        raise ClaimInputError("CLAIM_SOURCE_NOT_CLAIM: %s is a %s document, not claim evidence" % (document_id, dt))
    cat = signals()["doc_type_category"].get(dt, "unknown")
    field_pages = field_pages or {}
    out: List[dict] = []
    has_items = not _blank((fields or {}).get("item_quantities"))
    for key, spec in signals()["reader_fields"].items():
        v = (fields or {}).get(key)
        if _blank(v) or (spec["kind"] == "subject" and has_items):
            continue
        src = {"category": cat, "document_id": document_id, "page": _page(field_pages.get(key)),
               "quote": v if isinstance(v, str) else None}
        for st in _spec_statements(spec, key, v, src, document_id):
            st.setdefault("event", event)
            out.append(st)
    return out


def statements_from_api(record: Dict[str, Any], event: str = "E1") -> List[dict]:
    """The website API's claim record -> claim statements (category api)."""
    out: List[dict] = []
    for key, spec in signals()["api_fields"].items():
        v = (record or {}).get(key)
        if _blank(v):
            continue
        src = {"category": "api", "document_id": "website_api", "quote": str(v)}
        for st in _spec_statements(spec, key, v, src, "website_api"):
            st.setdefault("event", event)
            out.append(st)
    return out


# ═════════════════════════════════════════════════════════════════════════════
# The builder
# ═════════════════════════════════════════════════════════════════════════════
_KINDS = ("event", "relation", "date", "time", "location", "subject", "cause", "pending", "phase", "value",
          "quantity", "expense", "salvage", "recovery", "attribute", "photo", "interest")
_DATE_ORDER = {r: i for i, r in enumerate(O.values("claim_date_role"))}


class _B:
    def __init__(self):
        self.n: Dict[str, int] = {}
        self.events: Dict[str, M.ClaimEvent] = {}
        self.relations: List[M.EventRelation] = []
        self.dates: List[M.ClaimDate] = []
        self.locations: List[M.ClaimLocation] = []
        self.subjects: Dict[str, M.ClaimSubject] = {}
        self.causes: List[M.CauseStatement] = []
        self.values: List[M.ClaimValue] = []
        self.quantities: List[M.QuantityFact] = []
        self.expenses: Dict[tuple, M.ExpenseHead] = {}
        self.salvage: List[M.SalvageFact] = []
        self.recoveries: List[M.RecoveryFact] = []
        self.attributes: List[M.ClaimAttribute] = []
        self.photos: List[M.PhotoFact] = []
        self.interests: Dict[str, M.ClaimInterest] = {}
        self.calcs: List[M.Calculation] = []
        self.conflicts: List[M.ClaimConflict] = []
        self.flags: set = set()
        self.locked: set = set()

    def nid(self, p: str) -> str:
        self.n[p] = self.n.get(p, 0) + 1
        return "%s%d" % (p, self.n[p])

    def event(self, eid: Optional[str]) -> M.ClaimEvent:
        eid = eid or "E1"
        if eid not in self.events:
            self.events[eid] = M.ClaimEvent(event_id=eid)
        return self.events[eid]

    def subject(self, ref: Optional[str]) -> Optional[str]:
        if ref is None:
            return None
        if ref not in self.subjects:
            raise ClaimInputError("statement refers to subject %r before it is described" % ref)
        return self.subjects[ref].subject_id

    def conflict(self, code: str, members: List[str], detail: str) -> str:
        cid = self.nid("X")
        self.conflicts.append(M.ClaimConflict(conflict_id=cid, reason_code=code, member_ids=members, detail=detail))
        self.flags.add(code)
        return cid

    # ── per kind ────────────────────────────────────────────────────────────
    def add_date(self, st, src, role=None, raw=None, label=None) -> str:
        raw = str(raw if raw is not None else st.get("raw") or "")
        ds = N.scan_dates(raw, st.get("order"))
        rest = raw
        d = M.ClaimDate(date_id=self.nid("D"), role=role or st["role"], raw=raw, event_id=st.get("event") or "E1",
                        label=label or st.get("label"), status=_status(st, src, raw), sources=[src])
        if len(ds) == 1:
            p = ds[0]
            d.normalized, d.precision, d.ambiguities, d.candidates = p.normalized, p.precision, list(p.ambiguities), list(p.candidates)
            rest = raw[:p.start] + " " + raw[p.end:]
            if p.normalized is None:
                self.flags.add("DATE_PARSE_AMBIGUOUS")
        elif len(ds) > 1:                       # several dates in one field (a from / to): all readings kept
            d.candidates = [c for x in ds for c in ([x.normalized] if x.normalized else x.candidates)]
            self.flags.add("DATE_PARSE_AMBIGUOUS")
        d.time = parse_time(st.get("time_raw") or rest)
        d.time_raw = st.get("time_raw")
        self.dates.append(d)
        self.event(d.event_id).date_ids.append(d.date_id)
        return d.date_id

    def add_time(self, st, src):
        eid = st.get("event") or "E1"
        t = parse_time(str(st.get("raw") or ""))
        for d in self.dates:
            if d.event_id == eid and d.role == st["role"] and d.time is None \
                    and any(s.document_id == src.document_id for s in d.sources):
                d.time, d.time_raw = t, str(st.get("raw"))
                d.sources.append(src)
                return
        d = M.ClaimDate(date_id=self.nid("D"), role=st["role"], raw="", event_id=eid, label=st.get("label"),
                        time=t, time_raw=str(st.get("raw")), status=_status(st, src), sources=[src])
        self.dates.append(d)
        self.event(eid).date_ids.append(d.date_id)

    def add_location(self, st, src):
        raw = str(st.get("raw") or "").strip()
        prec = st.get("precision") or ("unknown" if not raw else
                                       "approximate" if _has(raw, signals()["location_approximate_markers"])
                                       else "reported")
        site = next((i.raw for i in identifiers_in(raw) if i.kind in ("site_identifier", "wtg_number")), None)
        loc = M.ClaimLocation(location_id=self.nid("L"), role=st["role"], raw=raw, event_id=st.get("event") or "E1",
                              label=st.get("label"), site_identifier=st.get("site_identifier") or site,
                              precision=prec, sources=[src])
        self.locations.append(loc)
        self.event(loc.event_id).location_ids.append(loc.location_id)

    def add_subject(self, st, src):
        ref = st.get("ref") or self.nid("ref")
        desc = str(st.get("description") or "").strip()
        if not desc:
            raise ClaimInputError("a subject needs its verbatim description")
        ids = [M.ItemIdentifier(kind=i["kind"], raw=str(i["raw"]), partial=bool(i.get("partial")) or _partial(str(i["raw"])))
               for i in st.get("identifiers") or []]
        ids += [i for i in identifiers_in(desc + " " + (st.get("specification") or "")) if all(i.raw != j.raw for j in ids)]
        fam = [O.term("subject_matter", f) for f in st["families"]] if "families" in st else []
        cat = [O.term("property_category", c) for c in st["categories"]] if "categories" in st else []
        if "families" not in st:
            for ent in signals()["subject_aliases"]:
                if _has(desc, ent["aliases"]):
                    if ent["family"] not in fam:
                        fam.append(ent["family"])
                    if ent.get("category") and ent["category"] not in cat:
                        cat.append(ent["category"])
        eid = st.get("event") or "E1"
        if ref in self.subjects:
            s = self.subjects[ref]
            s.sources.append(src)
            if desc != s.description and desc not in s.other_descriptions:
                s.other_descriptions.append(desc)
            s.identifiers += [i for i in ids if all(i.raw != j.raw for j in s.identifiers)]
            s.family_candidates += [f for f in fam if f not in s.family_candidates]
            s.category_candidates += [c for c in cat if c not in s.category_candidates]
            if eid not in s.event_ids:
                s.event_ids.append(eid)
        else:
            s = M.ClaimSubject(subject_id=self.nid("S"), description=desc, specification=st.get("specification"),
                               identifiers=ids, family_candidates=fam, category_candidates=cat,
                               event_ids=[eid], status=_status(st, src, desc), sources=[src])
            self.subjects[ref] = s
        if s.subject_id not in self.event(eid).subject_ids:
            self.event(eid).subject_ids.append(s.subject_id)

    def add_cause(self, st, src):
        text = str(st.get("text") or "").strip()
        if not text:
            raise ClaimInputError("a cause statement needs its verbatim wording")
        cid = self.nid("C")
        c = M.CauseStatement(cause_id=cid, event_id=st.get("event") or "E1", level=st.get("level") or "reported_cause",
                             text=text, peril_candidates=peril_candidates(text, cid), status=_status(st, src, text),
                             sources=[src])
        if not st.get("status") and c.status not in ("pending_confirmation", "reported") \
                and c.level in ("technical_cause", "rca_conclusion") \
                and src.category in O.values("confirming_source_categories"):
            c.status = "confirmed"
        self.causes.append(c)
        ev = self.event(c.event_id)
        ev.cause_ids.append(cid)
        for pc in c.peril_candidates:
            if pc.peril not in ev.peril_candidates:
                ev.peril_candidates.append(pc.peril)
        self._phases(ev, text, cid, src)

    def _phases(self, ev: M.ClaimEvent, text: str, fact_id: str, src: M.ClaimSource):
        for phase, aliases in signals()["phase_aliases"].items():
            hit = _find(text, aliases)
            if hit:
                ev.phases.append(M.PhaseEvidence(phase=phase, matched=hit[0][2], fact_id=fact_id, sources=[src]))

    def add_value(self, st, src, kind=None, raw=None, label=None) -> str:
        raw = st.get("raw") if raw is None else raw
        if raw is None:
            raw = st.get("amount")
        normalized, value, pn, amb = _amount(raw)
        if amb:
            self.flags.add("NUMBER_PARSE_AMBIGUOUS")
        cur = None
        if pn is not None and pn.currency_code:
            cur = M.Currency(code=pn.currency_code, status="explicit",
                             evidence=M.Evidence(document_id=src.document_id, page=src.page, quote=str(raw)))
        kind = kind or st.get("amount_kind") or "other"
        v = M.ClaimValue(label=label or st.get("label") or kind, amount=value, value_concept=M.claim_concept(kind),
                         origin=M.Origin(source_type=src.source_type, document_id=src.document_id, page=src.page,
                                         quote=src.quote),
                         currency=cur, value_id=self.nid("V"), kind=kind, raw=str(raw), normalized=normalized,
                         event_id=st.get("event") or "E1", subject_id=self.subject(st.get("subject")),
                         status=_status(st, src), sources=[src])
        self.values.append(v)
        return v.value_id

    def add_quantity(self, st, src):
        raw = str(st.get("raw") if st.get("raw") is not None else "%s %s" % (st.get("quantity", ""), st.get("uom", ""))).strip()
        q, unit = _quantity(raw)
        if st.get("quantity") is not None:
            q = N._fmt(Decimal(str(st["quantity"])))
        exact = st.get("exactness") or ("approximate" if _has(raw, signals()["approximate_markers"]) or "~" in raw
                                        else "exact" if q is not None else "unknown")
        status = st.get("status") or ("approximate" if exact == "approximate" else _status(st, src, raw))
        self.quantities.append(M.QuantityFact(quantity_id=self.nid("Q"), role=st["role"], raw=raw, quantity=q,
                                              uom=st.get("uom") or unit, exactness=exact,
                                              subject_id=self.subject(st.get("subject")),
                                              event_id=st.get("event") or "E1", status=status, sources=[src]))

    def add_expense(self, st, src):
        eid = st.get("event") or "E1"
        head = O.term("expense_head", st["head"])
        key = (eid, str(st["head"]))
        e = self.expenses.get(key)
        if e is None:
            e = self.expenses[key] = M.ExpenseHead(head=head, event_id=eid, expense_id=self.nid("EX"), supported="unknown")
        _merge_tri(self, e, ("incurred", "claimed", "supported"), st, e.expense_id, "expense %s" % st["head"])
        e.label = e.label or st.get("label")
        e.sources.append(src)
        if st.get("amount_raw") is not None:
            kind = signals()["expense_amount_kind"].get(str(st["head"]), "other")
            e.value_ids.append(self.add_value(st, src, kind=kind, raw=st["amount_raw"],
                                              label=st.get("label") or str(st["head"])))

    def add_salvage(self, st, src):
        sid = self.nid("SV")
        f = M.SalvageFact(salvage_id=sid, kind=st["salvage"], raw=st.get("raw"), event_id=st.get("event") or "E1",
                          subject_id=self.subject(st.get("subject")), status=_status(st, src, st.get("raw") or ""),
                          sources=[src])
        if st.get("amount_raw") is not None:
            f.value_id = self.add_value(st, src, kind=signals()["salvage_amount_kind"].get(st["salvage"], "other"),
                                        raw=st["amount_raw"], label="salvage " + st["salvage"])
        if st.get("date_raw"):
            f.date_id = self.add_date(st, src, role="disposal" if st["salvage"] in ("disposal", "realized") else "other",
                                      raw=st["date_raw"], label="salvage " + st["salvage"])
        self.salvage.append(f)

    def add_recovery(self, st, src):
        f = M.RecoveryFact(recovery_id=self.nid("R"), kind=st["recovery"], reference=st.get("reference"),
                           raw=st.get("raw"), event_id=st.get("event") or "E1", status=_status(st, src), sources=[src])
        if st.get("amount_raw") is not None:
            f.value_id = self.add_value(st, src, kind=signals()["recovery_amount_kind"].get(st["recovery"], "other"),
                                        raw=st["amount_raw"], label="recovery " + st["recovery"])
        if st.get("date_raw"):
            f.date_id = self.add_date(st, src, role="police_report" if st["recovery"] in ("fir", "police_complaint")
                                      else "other", raw=st["date_raw"], label="recovery " + st["recovery"])
        self.recoveries.append(f)

    def add_attribute(self, st, src):
        raw = str(st.get("raw") or "").strip()
        a = M.ClaimAttribute(attribute_id=self.nid("A"), kind=st["attribute"], raw=raw, event_id=st.get("event") or "E1",
                             subject_id=self.subject(st.get("subject")), status=_status(st, src, raw), sources=[src])
        if st["attribute"] == "repair_disposition":
            for norm, phrases in signals()["repair_disposition"].items():       # replacement phrases first
                if _has(raw, phrases):
                    a.normalized = norm
                    break
        elif st["attribute"] not in ("vehicle_number", "lr_gr_number", "route", "carrier", "tarpaulin_condition",
                                     "transhipment", "alternate_vehicle"):
            a.number, a.unit = _quantity(raw)
        self.attributes.append(a)

    def add_photo(self, st, src):
        ts = str(st.get("timestamp_raw") or "")
        p = N.parse_date(re.sub(_TIME, " ", ts).strip(" ,")) if ts else None
        self.photos.append(M.PhotoFact(photo_id=st.get("photo_id") or self.nid("P"), timestamp_raw=ts or None,
                                       date=p.normalized if p else None, time=parse_time(ts),
                                       location=st.get("location_raw"), subject=st.get("subject_text"),
                                       observation=str(st.get("observation") or "").strip(),
                                       event_id=st.get("event"), sources=[src]))

    def add_interest(self, st, src):
        key = st["interest"]
        i = self.interests.get(key)
        if i is None:
            i = self.interests[key] = M.ClaimInterest(interest=key, interest_id=self.nid("I"))
        _merge_tri(self, i, ("occurred", "claimed"), st, i.interest_id, "interest %s" % key)
        for eid in [st.get("event") or "E1"]:
            if eid not in i.event_ids:
                i.event_ids.append(eid)
        i.sources.append(src)


def _num(s: Optional[str]) -> Optional[Decimal]:
    try:
        return Decimal(s) if s is not None else None
    except InvalidOperation:
        return None


def _tokens(s: str) -> Tuple[set, set]:
    t = _norm(re.sub(r"[^\w\s]", " ", s or ""))
    return ({w for w in t.split() if len(w) > 2 and not w.isdigit()}, {w for w in t.split() if w.isdigit()})


def _places_differ(a: str, b: str) -> bool:
    """Free-text places are compared only where it is safe: the same wording naming a
    different number ('Warehouse 2' / 'Warehouse 5'). Spelling variants, OCR noise and
    fuller or shorter addresses are never called a conflict (all stay recorded)."""
    (wa, da), (wb, db) = _tokens(a), _tokens(b)
    if not (wa and wb and da and db) or da & db:
        return False
    return len(wa & wb) / len(wa | wb) >= 0.5


# facts a claim states ONCE; other roles / kinds may legitimately recur (two invoices,
# several survey visits, one estimate per repairer) and are never a conflict
_SINGULAR_DATES = ("occurrence", "discovery", "intimation", "reporting", "shutdown_start", "shutdown_end", "restart",
                   "bi_start", "bi_end", "repair_start", "repair_completion", "reinstatement")
_SINGULAR_VALUES = ("claim_value", "claimed_amount", "assessed_value", "reserve", "bi_claim_value")


def _compatible(a: str, b: str) -> bool:
    """Two readings of one date agree when the coarser is a prefix of the finer."""
    return a.startswith(b) or b.startswith(a)


# ── cross-fact normalisation ────────────────────────────────────────────────
def _cause_status(causes: List[M.CauseStatement]) -> Tuple[str, bool]:
    """(status, conflict) over ONE level of ONE event's cause statements."""
    texts = {_norm(c.text) for c in causes}
    srcs = {_skey(s) for c in causes for s in c.sources}
    if not causes:
        return "none", False
    if len(causes) == 1 or len(srcs) == 1:
        return "single", False                 # one source's own account
    if len(texts) == 1:
        return "consistent", False
    known = [{p.peril for p in c.peril_candidates if O.is_known(p.peril) and p.peril != "unknown"} for c in causes]
    if all(known):
        # perils one statement names together are one causal account ('fire due to short
        # circuit'): statements whose perils join through such links do not conflict
        groups: List[set] = []
        for k in known:
            joined = [g for g in groups if g & k]
            merged = set(k).union(*joined) if joined else set(k)
            groups = [g for g in groups if not g & k] + [merged]
        if len(groups) == 1:
            return "consistent", False
        return "conflict_unresolved", True
    return "not_comparable", False


def _finish(b: _B) -> None:
    # events: cause status per level, confirmation status, phases
    for ev in b.events.values():
        mine = [c for c in b.causes if c.event_id == ev.event_id]
        worst = "none"
        order = ["none", "single", "consistent", "not_comparable", "conflict_unresolved"]
        for level in O.values("cause_level"):
            group = [c for c in mine if c.level == level]
            st, clash = _cause_status(group)
            if clash:
                b.conflict("CAUSE_CONFLICT", [c.cause_id for c in group],
                           "event %s: %s statements name different causes" % (ev.event_id, level))
            worst = max(worst, st, key=order.index)
        ev.cause_status = worst
        if mine:
            confirmed = [c for c in mine if c.status == "confirmed"]
            if confirmed:
                sets = [{p.peril for p in c.peril_candidates if O.is_known(p.peril)} for c in confirmed]
                ev.confirmation_status = "disputed" if any(not (a & b) for i, a in enumerate(sets) for b in sets[i + 1:]) \
                    else "confirmed"
            elif ev.pending or any(c.status == "pending_confirmation" for c in mine):
                ev.confirmation_status = "pending_confirmation"
                b.flags.add("CONFIRMATION_PENDING")
            else:
                ev.confirmation_status = "reported"
        elif ev.pending:
            ev.confirmation_status = "pending_confirmation"
            b.flags.add("CONFIRMATION_PENDING")
        phases = {p.phase if isinstance(p.phase, str) else p.phase.value for p in ev.phases}
        if not phases:
            ev.phase_status = "unknown"
        elif len(phases) == 1:
            ev.phase_status = _status({}, ev.phases[0].sources[0]) if ev.phases[0].sources else "reported"
        else:
            ev.phase_status = "conflicting"
            b.conflict("PHASE_CONFLICT", [p.fact_id for p in ev.phases if p.fact_id],
                       "event %s: evidence names phases %s" % (ev.event_id, sorted(phases)))
    for r in b.relations:
        for e in (r.from_event, r.to_event):
            if e not in b.events:
                raise ClaimInputError("relation refers to unknown event %r" % e)

    # dates: same role in one event, different day / time -> conflict (both kept)
    groups: Dict[tuple, List[M.ClaimDate]] = {}
    for d in b.dates:
        if d.role in _SINGULAR_DATES:
            groups.setdefault((d.event_id, d.role), []).append(d)
    for (eid, role), ds in groups.items():
        days = {d.normalized for d in ds if d.normalized}
        times = {d.time for d in ds if d.normalized and d.time}
        clash = any(not _compatible(x, y) for x in days for y in days)
        if clash or (len(days) == 1 and len(times) > 1):
            cid = b.conflict("DATE_CONFLICT", [d.date_id for d in ds if d.normalized],
                             "event %s: %s dates %s" % (eid, role, sorted(days) + sorted(times)))
            for d in ds:
                if d.normalized:
                    d.conflict_ids.append(cid)

    # locations: same role in one event naming different places -> conflict
    lg: Dict[tuple, List[M.ClaimLocation]] = {}
    for loc in b.locations:
        lg.setdefault((loc.event_id, loc.role), []).append(loc)
    for (eid, role), ls in lg.items():
        if any(_places_differ(a.raw, c.raw) for i, a in enumerate(ls) for c in ls[i + 1:] if a.raw and c.raw):
            b.conflict("LOCATION_CONFLICT", [l.location_id for l in ls], "event %s: %s locations differ" % (eid, role))
            for l in ls:
                l.precision = "conflicting"

    # subjects: identity
    for s in b.subjects.values():
        complete: Dict[str, set] = {}
        for i in s.identifiers:
            if not i.partial:
                complete.setdefault(i.kind, set()).add(re.sub(r"[\s-]", "", i.raw.upper()))
        if any(len(v) > 1 for v in complete.values()):
            s.identity_status = "conflicting"
            b.conflict("IDENTIFIER_CONFLICT", [s.subject_id], "subject %s: identifiers %s" % (
                s.subject_id, {k: sorted(v) for k, v in complete.items() if len(v) > 1}))
        elif any(i.partial for i in s.identifiers):
            s.identity_status = "item_unresolved"
            b.flags.add("ITEM_IDENTITY_PARTIAL")
        elif s.identifiers:
            s.identity_status = "identified"

    # values: same kind / event / subject, different amounts from different sources
    vg: Dict[tuple, List[M.ClaimValue]] = {}
    for v in b.values:
        if v.normalized is not None and v.kind in _SINGULAR_VALUES:
            vg.setdefault((v.event_id, v.kind, v.subject_id), []).append(v)
    for (eid, kind, sub), vs in vg.items():
        if len({v.normalized for v in vs}) > 1 and len({_skey(s) for v in vs for s in v.sources}) > 1:
            b.conflict("VALUE_CONFLICT", [v.value_id for v in vs], "event %s: %s stated as %s"
                       % (eid, kind, sorted({v.normalized for v in vs}, key=Decimal)))

    # quantities: same subject / role / unit, different figures
    qg: Dict[tuple, List[M.QuantityFact]] = {}
    for q in b.quantities:
        if q.quantity is not None:
            qg.setdefault((q.event_id, q.subject_id, q.role, _norm(q.uom)), []).append(q)
    for (eid, sub, role, uom), qs in qg.items():
        if len({q.quantity for q in qs}) > 1:
            b.conflict("QUANTITY_CONFLICT", [q.quantity_id for q in qs],
                       "%s %s quantity stated as %s" % (sub or eid, role, sorted({q.quantity for q in qs}, key=Decimal)))
    _tallies(b)

    # attributes: repair vs replacement; the same figure stated differently
    ag: Dict[tuple, List[M.ClaimAttribute]] = {}
    for a in b.attributes:
        ag.setdefault((a.event_id, a.subject_id, a.kind), []).append(a)
    for (eid, sub, kind), as_ in ag.items():
        if kind == "repair_disposition" and len({a.normalized for a in as_ if a.normalized}) > 1:
            b.conflict("REPAIR_REPLACEMENT_CONFLICT", [a.attribute_id for a in as_],
                       "%s: repair vs replacement stated differently" % (sub or eid))
        elif len({(a.number, _norm(a.unit)) for a in as_ if a.number is not None}) > 1:
            b.conflict("FACT_CONFLICT", [a.attribute_id for a in as_], "event %s: %s stated differently" % (eid, kind))

    for eid in list(b.events):
        _overloading(b, eid)
        _elapsed(b, eid)


def _one(b: _B, eid: str, kind: str) -> Tuple[Optional[M.ClaimAttribute], bool]:
    xs = [a for a in b.attributes if a.event_id == eid and a.kind == kind and a.number is not None]
    if not xs:
        return None, False
    if len({(a.number, _norm(a.unit)) for a in xs}) > 1:
        return None, True
    return xs[0], False


def _kg(a: M.ClaimAttribute) -> Tuple[Optional[Decimal], Optional[str]]:
    units = signals()["weight_units"]
    u = _norm(a.unit).rstrip(".")
    if not u:
        return _num(a.number), None
    if u in units:
        return _num(a.number) * Decimal(units[u]), "kg"
    return None, "?"


def _calc(b: _B, kind: str, formula: str, inputs: List[str], values: Dict[str, str], result, unit, status,
          reason: Optional[str] = None) -> str:
    cid = b.nid("K")
    b.calcs.append(M.Calculation(calc_id=cid, kind=kind, formula=formula, inputs=inputs, input_values=values,
                                 result=None if result is None else N._fmt(result), unit=unit, status=status,
                                 reason_code=reason,
                                 derivation=M.DerivationInfo(method="arithmetic", inputs=inputs) if inputs else None))
    return cid


def _overloading(b: _B, eid: str) -> None:
    """payload = GVW - unladen; excess = actual load - payload; % = excess / payload x 100.
    Physical arithmetic only: no tolerance, no breach, no effect on anything."""
    gvw, c1 = _one(b, eid, "gvw")
    ulw, c2 = _one(b, eid, "unladen_weight")
    load, c3 = _one(b, eid, "actual_load")
    if load is None and not c3:
        load, c3 = _one(b, eid, "consignment_weight")
    printed, c4 = _one(b, eid, "payload")
    if not any((gvw, ulw, load, printed, c1, c2, c3, c4)):
        return
    if c1 or c2:
        ins = [a.attribute_id for a in b.attributes if a.event_id == eid and a.kind in ("gvw", "unladen_weight")]
        _calc(b, "payload", "gvw - unladen_weight", ins, {}, None, None, "inputs_conflicting", "FACT_CONFLICT")
        return
    payload, pid, punit = None, None, None
    if gvw and ulw:
        (g, gu), (u, uu) = _kg(gvw), _kg(ulw)
        ins = [gvw.attribute_id, ulw.attribute_id]
        vals = {gvw.attribute_id: gvw.raw, ulw.attribute_id: ulw.raw}
        if g is None or u is None or gu != uu:
            _calc(b, "payload", "gvw - unladen_weight", ins, vals, None, None, "units_incompatible")
            return
        payload, punit = g - u, gu
        pid = _calc(b, "payload", "gvw - unladen_weight", ins, vals, payload, punit, "computed")
        if printed and not c4:
            pv, pu = _kg(printed)
            if pv is not None and pu == punit and pv != payload:
                b.conflict("FACT_CONFLICT", [printed.attribute_id, pid], "event %s: printed payload %s vs GVW - unladen %s"
                           % (eid, printed.raw, N._fmt(payload)))
    elif printed and not c4:
        payload, punit = _kg(printed)
        pid = printed.attribute_id
    if load is None or c3 or payload is None:
        if gvw or ulw or load:
            _calc(b, "excess_load", "actual_load - payload", [x for x in (pid,) if x], {}, None, None,
                  "inputs_conflicting" if c3 or c4 else "inputs_missing")
        return
    lv, lu = _kg(load)
    ins = [load.attribute_id, pid]
    if lv is None or lu != punit:
        _calc(b, "excess_load", "actual_load - payload", ins, {load.attribute_id: load.raw}, None, None, "units_incompatible")
        return
    excess = lv - payload
    _calc(b, "excess_load", "actual_load - payload", ins, {load.attribute_id: load.raw, pid: N._fmt(payload)},
          excess, punit, "computed")
    if payload > 0:
        pct = (excess / payload * 100).quantize(Decimal("0.01"))
        _calc(b, "excess_load_percentage", "excess_load / payload x 100", ins,
              {load.attribute_id: load.raw, pid: N._fmt(payload)}, pct, "%", "computed")


_ELAPSED = [("occurrence", "discovery"), ("occurrence", "intimation"), ("occurrence", "reporting"),
            ("discovery", "intimation"), ("shutdown_start", "shutdown_end"), ("shutdown_start", "restart"),
            ("bi_start", "bi_end"), ("repair_start", "repair_completion")]


def _elapsed(b: _B, eid: str) -> None:
    from datetime import date
    for a, z in _ELAPSED:
        da = [d for d in b.dates if d.event_id == eid and d.role == a]
        dz = [d for d in b.dates if d.event_id == eid and d.role == z]
        if not da or not dz:
            continue
        na = {d.normalized for d in da if d.precision == "day" and d.normalized}
        nz = {d.normalized for d in dz if d.precision == "day" and d.normalized}
        ins = [d.date_id for d in da + dz]
        vague = any(d.raw and (d.normalized is None or d.precision != "day") for d in da + dz)
        if len(na) > 1 or len(nz) > 1 or not na or not nz or vague:
            st = "inputs_conflicting" if len(na) > 1 or len(nz) > 1 else "unresolved" if vague else "inputs_missing"
            _calc(b, "elapsed_days", "%s -> %s" % (a, z), ins, {}, None, "days", st)
            continue
        x, y = date.fromisoformat(next(iter(na))), date.fromisoformat(next(iter(nz)))
        _calc(b, "elapsed_days", "%s -> %s" % (a, z), ins, {da[0].date_id: da[0].normalized, dz[0].date_id: dz[0].normalized},
              Decimal((y - x).days), "days", "computed")


def _tallies(b: _B) -> None:
    """dispatched vs received / recovered per subject + unit. Consistent only when a
    printed shortage equals the difference and no other count overlaps it; otherwise
    every figure is kept and the tally is unresolved (never forced into one number)."""
    by: Dict[tuple, Dict[str, List[M.QuantityFact]]] = {}
    for q in b.quantities:
        if q.quantity is not None:
            by.setdefault((q.event_id, q.subject_id, _norm(q.uom)), {}).setdefault(q.role, []).append(q)
    for (eid, sub, uom), roles in by.items():
        sent = roles.get("dispatched")
        got = roles.get("received") or roles.get("recovered")
        if not sent or not got:
            continue
        if len({q.quantity for q in sent}) > 1 or len({q.quantity for q in got}) > 1:
            _calc(b, "quantity_tally", "dispatched - received", [q.quantity_id for q in sent + got], {}, None, uom or None,
                  "inputs_conflicting", "QUANTITY_CONFLICT")
            continue
        diff = Decimal(sent[0].quantity) - Decimal(got[0].quantity)
        ins = [sent[0].quantity_id, got[0].quantity_id]
        short = roles.get("short") or roles.get("stolen") or []
        others = [q for r, qs in roles.items() if r not in ("dispatched", "received", "recovered", "short", "stolen")
                  for q in qs]
        consistent = len(short) == 1 and Decimal(short[0].quantity) == diff and not others
        ins += [q.quantity_id for q in short + others]
        _calc(b, "quantity_tally", "dispatched - received", ins,
              {q.quantity_id: q.quantity for q in sent + got + short + others}, diff, uom or None,
              "consistent" if consistent else "unresolved", None if consistent else "QUANTITY_TALLY_UNRESOLVED")
        if not consistent:
            b.flags.add("QUANTITY_TALLY_UNRESOLVED")


def _chronology(b: _B) -> List[M.ChronologyEntry]:
    out = [M.ChronologyEntry(fact_id=d.date_id, role=d.role, raw=d.raw, date=d.normalized, time=d.time,
                             event_id=d.event_id, label=d.label, status=d.status, order_known=d.precision == "day",
                             conflict_ids=list(d.conflict_ids), sources=list(d.sources))
           for d in b.dates if d.raw or d.time]
    out += [M.ChronologyEntry(fact_id=p.photo_id, role="other", raw=p.timestamp_raw or "", date=p.date, time=p.time,
                              event_id=p.event_id, label="photograph", status="observed", order_known=bool(p.date),
                              sources=list(p.sources))
            for p in b.photos if p.timestamp_raw]
    return sorted(out, key=lambda e: (not e.order_known, e.date or "9999", e.time or "99:99",
                                      _DATE_ORDER.get(e.role, 99), e.fact_id))


def _brief(b: _B, cm: M.ClaimModel) -> None:
    """The P1 summary fields (the future S8 loss brief) — filled ONLY where the claim
    facts leave one answer; otherwise left open and the reason listed."""
    occ = {d.normalized for d in b.dates if d.role == "occurrence" and d.normalized}
    finest = max(occ, key=len) if occ else None
    cm.loss_date = finest if occ and all(_compatible(finest, o) for o in occ) else None
    if not occ:
        b.flags.add("LOSS_DATE_MISSING")
    rep = {_norm(c.text): c.text for c in b.causes if c.level == "reported_cause"}
    cm.reported_cause = next(iter(rep.values())) if len(rep) == 1 else ""
    perils_ = []
    for c in b.causes:
        for p in c.peril_candidates:
            if p.peril not in perils_:
                perils_.append(p.peril)
    cm.normalized_peril = perils_[0] if len(perils_) == 1 else "unknown"     # every statement, one peril
    stages = []
    for ev in b.events.values():
        for p in ev.phases:
            if p.phase not in stages:
                stages.append(p.phase)
    cm.risk_stage = stages[0] if len(stages) == 1 else "unknown"
    incident = {_norm(l.raw): l.raw for l in b.locations if l.role == "incident" and l.raw}
    cm.loss_location = next(iter(incident.values())) if len(incident) == 1 else None
    cm.affected = []
    for s in b.subjects.values():
        fam = s.family_candidates[0] if len(s.family_candidates) == 1 else O.term("subject_matter", s.description)
        full = [i.raw for i in s.identifiers if not i.partial]
        cm.affected.append(M.ClaimAffected(item=s.description, subject_matter=fam,
                                           property_category=s.category_candidates[0] if len(s.category_candidates) == 1 else None,
                                           identifier=full[0] if len(full) == 1 and s.identity_status == "identified" else None))
    tp = b.interests.get("liability")
    cm.third_party_damage = "true" if (tp and tp.occurred == "true") or any(
        "third_party_property" in s.family_candidates for s in b.subjects.values()) else (tp.occurred if tp else "unknown")
    bi = b.interests.get("business_interruption")
    cm.bi_loss = bi.occurred if bi else "unknown"
    cm.uncertainty = sorted(b.flags)


def build_claim_model(statements: List[dict]) -> M.ClaimModel:
    """Claim statements -> ONE validated ClaimModel. Takes NO policy input: the same
    statements give the same model whatever policy is later attached."""
    b = _B()
    ordered = sorted(enumerate(statements or []), key=lambda x: (x[1].get("kind") != "event",
                                                                 x[1].get("kind") != "subject", x[0]))
    for _, st in ordered:
        if not isinstance(st, dict) or st.get("kind") not in _KINDS:
            raise ClaimInputError("not a claim statement: %r" % (st,))
        kind = st["kind"]
        src = _source(st)
        if kind not in ("relation", "photo") or st.get("event"):
            b.event(st.get("event"))              # every fact belongs to an event (E1 unless stated)
        if kind == "event":
            ev = b.event(st.get("event"))
            if st.get("event_type"):
                ev.event_type = O.term("claim_event_type", st["event_type"])
            if st.get("description"):
                ev.description = st["description"]
                b._phases(ev, st["description"], ev.event_id, src)
            ev.sources.append(src)
            ev.status = _status(st, src, st.get("description") or "")
        elif kind == "relation":
            b.relations.append(M.EventRelation(relation=st["relation"], from_event=st["from"], to_event=st["to"],
                                               sources=[src] if st.get("source") else []))
        elif kind == "pending":
            b.event(st.get("event")).pending.append(str(st.get("text") or st.get("awaiting")))
        elif kind == "phase":
            ev = b.event(st.get("event"))
            ev.phases.append(M.PhaseEvidence(phase=O.term("risk_stage", st["phase"]), matched=st.get("raw"), sources=[src]))
        else:
            getattr(b, "add_" + kind)(st, src)
    _finish(b)
    cm = M.ClaimModel(loss_date=None, reported_cause="", normalized_peril="unknown")
    cm.events = list(b.events.values())
    cm.event_relations = b.relations
    cm.dates, cm.locations, cm.subjects = b.dates, b.locations, list(b.subjects.values())
    cm.causes, cm.values, cm.quantities = b.causes, b.values, b.quantities
    cm.expense_heads = list(b.expenses.values())
    cm.salvage, cm.recoveries, cm.attributes = b.salvage, b.recoveries, b.attributes
    cm.photos, cm.interests, cm.calculations = b.photos, list(b.interests.values()), b.calcs
    cm.chronology = _chronology(b)
    cm.conflicts = b.conflicts
    _brief(b, cm)
    body = json.dumps(cm.to_dict(), sort_keys=True, ensure_ascii=False)
    cm.key = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
    return M.ClaimModel.from_dict(cm.to_dict())          # validates every record, proves it serialises
