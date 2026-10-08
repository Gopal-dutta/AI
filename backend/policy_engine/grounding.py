"""S3 — grounding (P3). Deterministic; no provider call.

Two jobs, both on top of the P2 LayoutDocument (never a flattened text):

  extract_facts(doc)          every number / amount / percentage / multiplier /
                              formula / date / period / reference / exchange rate /
                              value state PRINTED in the document, each carrying its
                              structural evidence (document, page, block, table, cell,
                              caption, column headers, row / left label, heading path,
                              raw quote, normalised quote). Suspicious facts are
                              QUARANTINED with a reason code — never dropped.

  ground_proposal(p, docs)    verifies a value some extractor PROPOSES (a later LLM
                              read) against the evidence: verified / fuzzy /
                              ungrounded, plus quarantine for a wrong page / table /
                              cell / label / heading / currency, a changed digit, a
                              claim-side source offered as a policy value, or a label
                              that says premium / excess / claim where the proposal
                              says sum insured. The proposal's own number and currency
                              are only COMPARED — the evidence's are what survive.

Nothing here decides what a figure means for cover: no operative / applicable sum
insured, sublimit, excess, coverage, section response or admissibility. A proposed
value_concept is checked for DISAGREEMENT with its printed context, never assigned.

Fuzzy grounding tolerates representation only (whitespace, comma placement, the
rupee glyph written as ₹ / ` / Rs, mojibake, ligatures, OCR 0/O and 1/l inside
digit runs). It never tolerates another digit, currency, page, table, cell or label.
Page reconciliation is METADATA beside the status (page_reconciled, source_page,
pdf_page), allowed only when the cited page is the page number PRINTED on the page
where the evidence sits.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from backend.policy_engine import numbers as N
from backend.policy_engine import ontology as O
from backend.policy_engine.layout import (_LIGATURES, _MOJIBAKE_RE, Block, Cell, LayoutDocument, _unmojibake,
                                          normalize_text)
from backend.policy_engine.model import (C, L, Currency, DerivationInfo, Evidence, QuarantineEntry, _Rec)


# ═════════════════════════════════════════════════════════════════════════════
# Records
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class Grounding(_Rec):
    document_id: str
    page: int                                   # the structural page (layout page_no) the evidence sits on
    mode: str = C("evidence_mode")              # cell | text_block | raw_fallback_quote
    status: str = C("grounding")                # verified | fuzzy | ungrounded
    document_role: Optional[str] = C("document_role", None)
    source_type: Optional[str] = C("source_type", None)
    pdf_page: Optional[int] = None              # = page for PDF input (layout pages are in file order)
    printed_page: Optional[int] = None          # the page number printed on that page, when one is
    source_page: Optional[int] = None           # the page a proposal CITED
    page_reconciled: bool = False               # cited page != page, reconciled by the printed number
    block_id: Optional[str] = None
    table_id: Optional[str] = None
    cell_id: Optional[str] = None
    caption: Optional[str] = None
    headers: List[str] = L()
    row_label: Optional[str] = None
    left_label: Optional[str] = None
    heading_path: List[str] = L()
    raw_quote: Optional[str] = None             # verbatim: source_raw[raw_start:raw_end]
    norm_quote: Optional[str] = None
    raw_start: Optional[int] = None
    raw_end: Optional[int] = None
    raw_context: Optional[str] = None


@dataclass
class NumericFact(_Rec):
    fact_id: str
    kind: str = C("numeric_fact_kind")
    grounding: Grounding = None
    value_state: Optional[str] = C("value_state", None)
    number: Optional[N.ParsedNumber] = None
    date: Optional[N.DateParse] = None
    formula: Optional[N.Formula] = None
    period: Optional[N.TemporalExpr] = None
    reference: Optional[N.RefMention] = None
    exchange_rate: Optional[N.ExchangeRateExpr] = None
    currency: Optional[Currency] = None         # explicit (code + evidence) or unknown — never defaulted
    confidence: str = C("confidence", "medium")
    reason_codes: List[str] = C("reason_code", None)
    quarantined: bool = False

    def __post_init__(self):
        if self.reason_codes is None:
            self.reason_codes = []


@dataclass
class FactSet(_Rec):
    document_id: str
    document_role: Optional[str] = C("document_role", None)
    source_type: Optional[str] = C("source_type", None)
    facts: List[NumericFact] = L()
    quarantine: List[QuarantineEntry] = L()

    def selectable(self) -> List[NumericFact]:
        """Facts a later stage may use. A quarantined fact is never among them."""
        return [f for f in self.facts if not f.quarantined]


@dataclass
class GroundingResult(_Rec):
    status: str = C("grounding")
    selectable: bool = False
    grounding: Optional[Grounding] = None
    matched: Optional[N.ParsedNumber] = None     # the number as the EVIDENCE prints it
    currency: Optional[Currency] = None          # the evidence's currency, never the proposal's
    reason_codes: List[str] = C("reason_code", None)
    found_at: List[str] = L()                    # where the proposed figure does exist, when not where cited
    quarantine: Optional[QuarantineEntry] = None

    def __post_init__(self):
        if self.reason_codes is None:
            self.reason_codes = []


@dataclass
class Conversion(_Rec):
    source_amount: str
    source_currency: str
    rate: str
    rate_from: str
    rate_to: str
    rate_evidence: Grounding
    converted_amount: str
    target_currency: str
    derivation: DerivationInfo
    amount_evidence: Optional[Grounding] = None


# ═════════════════════════════════════════════════════════════════════════════
# Provenance
# ═════════════════════════════════════════════════════════════════════════════
# document role -> origin.source_type. A policy_candidate's exact role is not
# established, so its figures are not confirmed policy evidence (POLICY_SOURCE_UNCONFIRMED
# when proposed as a policy value); a caller that has confirmed the role passes source_type.
# 'certificate' is P2's registration / identity certificate (Udyam, GST, incorporation) —
# affirmative evidence AGAINST being the contract (roles.POLICY_CAPABLE_ROLES leaves it out),
# so, like a claim form, its figures are never policy evidence.
ROLE_SOURCE = {"schedule": "policy_document", "annexure": "policy_document", "wording": "policy_document",
               "declaration": "policy_document", "certificate": "claim_document", "endorsement": "endorsement",
               "claim_form": "claim_document", "not_policy": "claim_document",
               "policy_candidate": "unknown", "unknown": "unknown"}


def source_of(doc: LayoutDocument) -> str:
    return ROLE_SOURCE.get(doc.role.role if doc.role else "unknown", "unknown")


# 'Page 2 of 5' anywhere, or a line that is nothing but 'Page 2' — never 'see page 12' in prose
_PRINTED_PAGE = re.compile(r"\bpage\s*(?:no\.?\s*)?[:\-]?\s*(\d{1,3})\s*(?:of|/)\s*\d{1,3}\b|"
                           r"^[ \t]*page\s*(?:no\.?\s*)?[:\-]?\s*(\d{1,3})[ \t]*$", re.I | re.M)


def printed_page(raw_text: str) -> Optional[int]:
    """The page number printed on a page ('Page 2 of 5'), when exactly one is."""
    found = {int(m.group(1) or m.group(2)) for m in _PRINTED_PAGE.finditer(raw_text or "")}
    return found.pop() if len(found) == 1 else None


# ═════════════════════════════════════════════════════════════════════════════
# Normalised text WITH an offset map back to the raw source
# ═════════════════════════════════════════════════════════════════════════════
def norm_map(raw: str) -> Tuple[str, List[int], List[int]]:
    """(text, starts, ends): the text P3 parses — whitespace collapsed, mojibake /
    ligatures / (cid:N) repaired, the rupee glyph written as ` restored, OCR 0/O and
    1/l fixed inside digit runs — where output char k came from raw[starts[k]:ends[k]].
    A quote is therefore always an exact slice of the raw evidence; a fact is
    'verified' when that slice equals the parsed text, 'fuzzy' when only a
    representation difference separates them."""
    out: List[str] = []
    st: List[int] = []
    en: List[int] = []
    for m in re.finditer(r"\S+|\s+", raw or ""):
        a, b = m.span()
        tok = m.group(0)
        if tok.isspace():
            if out and out[-1] != " ":
                out.append(" ")
                st.append(a)
                en.append(b)
            continue
        t2 = _unmojibake(tok)[0] if _MOJIBAKE_RE.search(tok) else tok
        for x, y in _LIGATURES.items():
            t2 = t2.replace(x, y)
        t2 = re.sub(r"\(cid:\d+\)", " ", t2)
        if len(t2) == len(tok):
            for i, ch in enumerate(t2):
                out.append(ch)
                st.append(a + i)
                en.append(a + i + 1)
        else:                                   # a length-changing repair maps to the whole token
            for ch in t2:
                out.append(ch)
                st.append(a)
                en.append(b)
    while out and out[-1] == " ":
        out.pop()
        st.pop()
        en.pop()
    text = "".join(out)
    # same-length substitutions only (the map stays exact)
    text = re.sub(r"`(?=\s?[:)]|\s?[\d,])", "₹", text)
    text = re.sub(r"\(In `\)", "(In ₹)", text, flags=re.I)
    text = re.sub(r"(?<=\d)[Oo](?=\d)", "0", text)
    text = re.sub(r"(?<=\d)[lI](?=\d)", "1", text)
    return text, st, en


def ocr_digits(s: str) -> str:
    """Safe OCR confusables inside a digit group (1O,00 -> 10,00; 5l0 -> 510)."""
    s = re.sub(r"(?<=\d)[Oo](?=[\d,.])", "0", s)
    return re.sub(r"(?<=\d)[lI](?=[\d,.])", "1", s)


def compact(s: str) -> str:
    """Representation-free form used for fuzzy comparison: case, whitespace, comma
    placement, '/-', rupee glyph variants removed; every digit and letter kept."""
    t = normalize_text(s or "")[0].lower()
    t = t.replace("`", "₹")
    t = re.sub(r"(?<![a-z])rs\.?(?![a-z])", "₹", t)
    t = t.replace("/-", "")
    t = ocr_digits(t)
    return re.sub(r"[\s,]+", "", t)


# ═════════════════════════════════════════════════════════════════════════════
# Fact extraction
# ═════════════════════════════════════════════════════════════════════════════
class _Src:
    """One piece of evidence (a cell or a block) with its parse text and offset map."""

    def __init__(self, raw: str, page: int, mode: str, cell: Optional[Cell] = None, block: Optional[Block] = None):
        self.raw, self.page, self.mode, self.cell, self.block = raw or "", page, mode, cell, block
        self.text, self.st, self.en = norm_map(self.raw)


class _Builder:
    def __init__(self, doc: LayoutDocument, source_type: Optional[str]):
        self.doc = doc
        self.role = doc.role.role if doc.role else "unknown"
        self.src = source_type or ROLE_SOURCE.get(self.role, "unknown")
        self.out = FactSet(document_id=doc.doc_id, document_role=self.role, source_type=self.src)
        self.n = 0
        self.printed = {p.page_no: printed_page(p.raw_text) for p in doc.pages}
        self.block_of = {t.table_id: t.block_id for t in doc.tables}

    # ── provenance ──
    def grounding(self, S: _Src, s: int, e: int) -> Grounding:
        t = S.text
        while s < e and t[s] == " ":
            s += 1
        while e > s and t[e - 1] == " ":
            e -= 1
        a = b = None
        if s < e:
            a, b = S.st[s], S.en[e - 1]
        piece = t[s:e]
        quote = S.raw[a:b] if a is not None else None
        status = "ungrounded" if quote is None else ("verified" if quote == piece else "fuzzy")
        g = Grounding(document_id=self.doc.doc_id, page=S.page, mode=S.mode, status=status, document_role=self.role,
                      source_type=self.src, pdf_page=S.page, printed_page=self.printed.get(S.page),
                      raw_quote=quote, norm_quote=piece, raw_start=a, raw_end=b,
                      raw_context=S.raw[max(0, a - 80):b + 80] if a is not None else None)
        c = S.cell
        if c is not None:
            g.table_id, g.cell_id, g.caption = c.table_id, c.cell_id, c.caption
            g.headers, g.row_label, g.left_label = list(c.headers), c.row_label, c.left_label
            g.heading_path, g.block_id = list(c.heading_path), self.block_of.get(c.table_id)
        if S.block is not None:
            g.block_id, g.heading_path = S.block.block_id, list(S.block.heading_path)
        return g

    def add(self, kind: str, g: Grounding, conf: str, **kw) -> NumericFact:
        self.n += 1
        f = NumericFact(fact_id="%s#%d" % (self.doc.doc_id, self.n), kind=kind, grounding=g, confidence=conf, **kw)
        if g.status == "ungrounded":
            self.flag(f, "UNGROUNDED_VALUE", "the parsed text could not be tied to the source it was read from")
        self.out.facts.append(f)
        return f

    def flag(self, f: NumericFact, code: str, why: str) -> None:
        if code not in f.reason_codes:
            f.reason_codes.append(code)
        f.quarantined = True
        g = f.grounding
        self.out.quarantine.append(QuarantineEntry(
            record={"fact_id": f.fact_id, "kind": f.kind}, why=why, reason_code=code,
            proposed=g.raw_quote or g.norm_quote,
            evidence=Evidence(document_id=g.document_id, page=g.page, cell=g.cell_id, quote=g.raw_quote or g.norm_quote)))

    # ── currency from the value's own marker and its bound context ──
    def currency(self, f: NumericFact, n: N.ParsedNumber, cell: Optional[Cell]) -> None:
        g = f.grounding
        ctx: List[Tuple[str, str]] = []                   # (code, the printed text that states it)
        if cell is not None:
            for txt in list(cell.headers) + [cell.row_label or "", cell.left_label or "", cell.caption or ""]:
                for _tok, code, _cands, _, _ in N.currency_markers(txt):
                    if code:
                        ctx.append((code, txt))
        codes = {c for c, _ in ctx}
        ev = lambda q: Evidence(document_id=g.document_id, page=g.page, cell=g.cell_id, quote=q)   # noqa: E731
        if n.currency_code:
            if (codes and n.currency_code not in codes) or len(codes) > 1:
                f.currency = Currency.unknown()
                self.flag(f, "CURRENCY_CONFLICT", "the figure's own marker (%s) and its header / label (%s) state "
                          "different currencies" % (n.currency_marker, ", ".join(sorted(codes))))
                return
            f.currency = Currency(code=n.currency_code, status="explicit", evidence=ev(g.raw_quote or n.raw))
            return
        if len(codes) > 1:
            f.currency = Currency.unknown()
            self.flag(f, "CURRENCY_CONFLICT", "the figure's header / label state different currencies: %s"
                      % ", ".join(sorted(codes)))
            return
        if codes:
            code = codes.pop()
            if n.currency_marker and code not in n.currency_candidates:
                f.currency = Currency.unknown()
                self.flag(f, "CURRENCY_CONFLICT", "marker %r cannot be %s stated by its header" % (n.currency_marker, code))
                return
            f.currency = Currency(code=code, status="explicit", evidence=ev(ctx[0][1]))
            if f.kind == "number":
                f.kind = "amount"
            return
        f.currency = Currency.unknown()

    # ── one piece of evidence: every expression in it ──
    def parse_text(self, S: _Src, skip_numbers: bool = False) -> None:
        t = S.text
        if not t:
            return
        weak = S.mode == "raw_fallback_quote"
        lvl = "low" if weak else "medium"
        c = S.cell
        hint_src = " ".join(list(c.headers) + [c.left_label or "", c.row_label or "", c.caption or ""]) if c else ""
        order = N.date_order_hint(hint_src) or N.date_order_hint(t)
        dates = N.scan_dates(t, order)
        for d in dates:
            f = self.add("date", self.grounding(S, d.start, d.end), "low" if weak or d.ambiguities else "medium", date=d)
            if d.ambiguities:
                self.flag(f, "DATE_PARSE_AMBIGUOUS", "%r has no single reading (%s): candidates %s"
                          % (d.raw, ", ".join(d.ambiguities), d.candidates))
        for p in N.scan_periods(t, dates, order):
            self.add("period", self.grounding(S, p.start, p.end), lvl, period=p)
        if not skip_numbers:
            for n in N.scan_numbers(t, exclude=[(d.start, d.end) for d in dates]):
                self.number(S, n)
        for fm in N.scan_formulas(t):
            self.add("formula", self.grounding(S, fm.start, fm.end), lvl, formula=fm)
        for r in N.scan_references(t):
            self.add("reference", self.grounding(S, r.start, r.end), lvl, reference=r)
        for x in N.scan_exchange_rates(t):
            self.add("exchange_rate", self.grounding(S, x.start, x.end), lvl, exchange_rate=x)

    def number(self, S: _Src, n: N.ParsedNumber, state: Optional[str] = None) -> NumericFact:
        conf = "low" if S.mode == "raw_fallback_quote" else n.confidence     # no row / column context exists
        f = self.add(n.kind, self.grounding(S, n.start, n.end), conf, number=n, value_state=state)
        if n.kind in ("amount", "number") and not n.unit:
            self.currency(f, n, S.cell)
        if "decimal_separator" in n.ambiguities:
            self.flag(f, "NUMBER_PARSE_AMBIGUOUS", "%r: decimal point or thousands separator — candidates %s"
                      % (n.raw, n.candidates))
        return f

    # ── documents ──
    def run(self) -> FactSet:
        for t in self.doc.tables:
            for c in t.cells:
                if c.is_header or c.is_caption or c.repeated_header:
                    continue
                self.cell(c)
        for p in self.doc.pages:
            for b in p.blocks:
                if b.kind in ("heading", "paragraph"):
                    self.parse_text(_Src(b.raw, b.page, "text_block", block=b))
                elif b.kind == "table_raw_fallback":
                    self.parse_text(_Src(b.raw, b.page, "raw_fallback_quote", block=b))
        return self.out

    def cell(self, c: Cell) -> None:
        S = _Src(c.raw, c.page, "cell", cell=c)
        state, nums, ref = N.parse_value(S.text)
        slot = c.col > 0 and bool(c.headers)            # a value slot under a bound column header
        if state in ("figure", "declared_zero"):
            self.number(S, nums[0], state)
            self.parse_text(S, skip_numbers=True)
            return
        if state == "wording":
            if slot and len(S.text) <= 40 and not re.search(r"\d", S.text):
                self.add("state", self.grounding(S, 0, len(S.text)), "medium", value_state=state)
            self.parse_text(S)
            return
        if state == "blank":
            if slot:                                     # an empty cell is exactly what is printed
                g = self.grounding(S, 0, 0)
                g.status, g.raw_quote, g.raw_start, g.raw_end, g.norm_quote = "verified", c.raw, 0, len(c.raw), ""
                self.add("state", g, "high", value_state=state)
            return
        self.add("state", self.grounding(S, 0, len(S.text)), "high", value_state=state, reference=ref)
        self.parse_text(S, skip_numbers=True)


def extract_facts(doc: LayoutDocument, source_type: Optional[str] = None) -> FactSet:
    """Every printed numeric / temporal / reference fact of one document, grounded to
    its P2 structure. source_type overrides the role-derived provenance (e.g. the
    caller KNOWS the document came from the website API or a surveyor)."""
    if source_type is not None:
        O.check_control("source_type", source_type, "extract_facts")
    return _Builder(doc, source_type).run()


# ═════════════════════════════════════════════════════════════════════════════
# Grounding an extractor's proposal
# ═════════════════════════════════════════════════════════════════════════════
_STOP = {"of", "the", "and", "for", "in", "on", "to", "a", "an", "by", "with", "per", "rs", "inr", "in"}


def _tokens(s: str) -> set:
    t = normalize_text(s or "")[0].lower().replace("&", " and ")
    return {w for w in re.findall(r"[a-z0-9]+", t) if len(w) >= 2 and w not in _STOP}


# Generic English label signals — never an insurer's or a case's vocabulary. A
# proposal DISAGREES with its evidence only when every signal family found in the
# printed context is incompatible with the proposed concept (mixed context: no verdict).
_CONCEPT_SIGNALS = {
    "si": r"\bsum\s+insured\b|\bsum\s+to\s+be\s+insured\b|\binsured\s+value\b|\btsi\b",
    "premium": r"\bpremium\b|\bgst\b|\bcgst\b|\bsgst\b|\bigst\b|\bstamp\s+duty\b|\bservice\s+tax\b|\btax\b",
    "deductible": r"\bexcess\b|\bdeductible\b|\bfranchise\b",
    "claim": r"\bclaim(?:ed)?\s+amount\b|\bamount\s+claimed\b|\bestimate[ds]?\b|\bestimated\s+loss\b|\bloss\s+amount\b|\breserve\b|\bassess(?:ed|ment)\b",
    "invoice": r"\binvoice\b",
    "liability": r"\bliability\b|\bthird\s+party\b",
}
_COMPATIBLE = {
    "si": {"policy_si", "si_component", "declared_value", "sublimit", "addon_limit", "liability_limit", "unknown"},
    "premium": {"premium_tax", "unknown"},
    "deductible": {"deductible", "unknown"},
    "claim": {"claim_value", "assessed_value", "unknown"},
    "invoice": {"invoice_value", "declared_value", "unknown"},
    "liability": {"liability_limit", "sublimit", "unknown"},
}


def concept_signals(text: str) -> set:
    return {k for k, rx in _CONCEPT_SIGNALS.items() if re.search(rx, text or "", re.I)}


def concept_disagrees(concept: str, context: str) -> Tuple[bool, set]:
    sig = concept_signals(context)
    if not sig or not concept:
        return False, sig
    return (not any(concept in _COMPATIBLE[s] for s in sig)), sig


def may_refine_to_si_component(relation: Any, source: Any, target: Any) -> bool:
    """Whether P4 may refine a grounded row's UNKNOWN / policy-SI meaning.

    Arithmetic only corroborates a P4 relation.  The refinement is permitted
    only after that relation's existing strong structural contract is met and
    its *grounded target* is an established policy-SI total.  In particular,
    a component of an invoice, sublimit, claim, or unknown total stays
    unknown; the relation does not supply policy-SI semantics by itself.
    """
    if (getattr(relation, "type", None) != "component_of" or
            getattr(relation, "strength", None) != "strong" or
            getattr(source, "value_concept", None) not in ("unknown", "policy_si") or
            getattr(target, "value_concept", None) != "policy_si"):
        return False
    evidence = set(getattr(relation, "evidence", None) or [])
    structural = evidence - set(O.values("corroborative_signals"))
    if len(structural) < 2 or not ({"exact_arithmetic", "explicit_total_wording"} & evidence):
        return False
    for value in (source, target):
        origin = getattr(value, "origin", None)
        if origin is None or getattr(origin, "grounding", None) not in ("verified", "fuzzy"):
            return False
    return True


def _amount_key(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
        return N._fmt(Decimal(str(v)))
    ns = N.scan_numbers(str(v), whole=True)
    return ns[0].normalized if len(ns) == 1 else None


def _doc_index(docs) -> Dict[str, LayoutDocument]:
    if isinstance(docs, LayoutDocument):
        return {docs.doc_id: docs}
    if isinstance(docs, dict):
        return docs
    return {d.doc_id: d for d in docs}


class _Index:
    """One document's facts, indexed for proposal checks (built once per document)."""

    def __init__(self, doc: LayoutDocument):
        self.doc = doc
        self.fs = extract_facts(doc)
        self.cells = {c.cell_id: c for t in doc.tables for c in t.cells}
        self.by_num: Dict[str, List[NumericFact]] = {}
        self.by_cell: Dict[str, List[NumericFact]] = {}
        for f in self.fs.facts:
            if f.number is not None and f.number.normalized is not None:
                self.by_num.setdefault(f.number.normalized, []).append(f)
            if f.grounding.cell_id:
                self.by_cell.setdefault(f.grounding.cell_id, []).append(f)
        self.page_raw = {pg.page_no: pg.raw_text for pg in doc.pages}
        self.page_compact = {n: compact(t) for n, t in self.page_raw.items()}
        self.printed = {n: printed_page(t) for n, t in self.page_raw.items()}


_INDEX: Dict[int, _Index] = {}


def _index(doc: LayoutDocument) -> _Index:
    ix = _INDEX.get(id(doc))
    if ix is None or ix.doc is not doc:           # identity check: an id can be reused after GC
        if len(_INDEX) > 256:                     # ponytail: crude bound; an LRU if cases get larger
            _INDEX.clear()
        ix = _INDEX[id(doc)] = _Index(doc)
    return ix


def ground_proposal(p: Dict[str, Any], docs) -> GroundingResult:
    """Verify one proposed value against its cited evidence.

    p: {document_id, page, cell_id?, table_id?, quote?, amount | raw, currency?,
        label?, heading?, value_concept?, source_type?}
    Returns the status of the LOCATION (verified / fuzzy / ungrounded), the number and
    currency as the EVIDENCE prints them, every failed check as a reason code, and a
    QuarantineEntry when anything failed (such a result is never selectable)."""
    idx = _doc_index(docs)
    res = GroundingResult(status="ungrounded")
    why: List[str] = []

    def fail(code: str, text: str):
        if code not in res.reason_codes:
            res.reason_codes.append(code)
        why.append(text)

    def done():
        if res.reason_codes:
            g = res.grounding
            res.quarantine = QuarantineEntry(
                record=dict(p), why="; ".join(why), reason_code=res.reason_codes[0], proposed=p.get("amount", p.get("raw")),
                evidence=Evidence(document_id=(g.document_id if g else p.get("document_id")),
                                  page=(g.page if g else p.get("page")), cell=(g.cell_id if g else p.get("cell_id")),
                                  quote=(g.raw_quote if g else p.get("quote"))) if (g or p.get("page") or p.get("quote") or p.get("cell_id")) else None)
        res.selectable = res.status in ("verified", "fuzzy") and not res.reason_codes
        return res

    doc = idx.get(p.get("document_id"))
    if doc is None:
        fail("UNGROUNDED_VALUE", "document %r is not in the case" % p.get("document_id"))
        return done()
    ix = _index(doc)
    fs = ix.fs
    want = _amount_key(p.get("amount")) if p.get("amount") is not None else None
    raw_want = p.get("raw")
    cited_page = p.get("page")

    def matches(f: NumericFact) -> bool:
        if want is not None:
            return f.number is not None and f.number.normalized == want
        return f.kind == "state" and raw_want is not None and f.value_state == N.value_state(raw_want)

    occurrences = ix.by_num.get(want, []) if want is not None else [f for f in fs.facts if matches(f)]
    hit: Optional[NumericFact] = None
    ctx_text = ""
    if p.get("cell_id"):
        cell = ix.cells.get(p["cell_id"])
        if cell is None:
            fail("GROUNDING_CELL_MISMATCH", "cited cell %s does not exist" % p["cell_id"])
            return done()
        if p.get("table_id") and p["table_id"] != cell.table_id:
            fail("GROUNDING_CELL_MISMATCH", "cited table %s but cell %s belongs to %s" % (p["table_id"], cell.cell_id, cell.table_id))
        in_cell = [f for f in occurrences if f.grounding.cell_id == cell.cell_id]
        if in_cell:
            hit = in_cell[0]
        else:
            elsewhere = [f.grounding.cell_id or f.grounding.block_id for f in occurrences]
            res.found_at = elsewhere
            own = [f for f in ix.by_cell.get(cell.cell_id, []) if f.number is not None]
            if elsewhere:
                fail("GROUNDING_CELL_MISMATCH", "the figure is not in cell %s; it is printed at %s" % (cell.cell_id, elsewhere))
            elif own:
                fail("NUMERIC_CONFLICT", "cell %s prints %s, not %s" % (cell.cell_id, [f.number.raw for f in own], want))
            else:
                fail("UNGROUNDED_VALUE", "the figure is printed nowhere in %s" % doc.doc_id)
            return done()
        ctx_text = " ".join(list(cell.headers) + [cell.row_label or "", cell.left_label or "", cell.caption or "", cell.raw])
    elif p.get("quote"):
        q = compact(p["quote"])
        where = []
        for n, ct in ix.page_compact.items():
            if q and q in ct:
                where.append((n, "verified" if p["quote"] in ix.page_raw[n] else "fuzzy"))
        if not where:
            elsewhere = [f.grounding.cell_id or f.grounding.block_id for f in occurrences]
            res.found_at = elsewhere
            fail("UNGROUNDED_VALUE", "the quote is not printed in %s" % doc.doc_id)
            return done()
        on_cited = [w for w in where if w[0] == cited_page]
        pick = on_cited[0] if on_cited else None
        reconciled = False
        if pick is None:
            rec = [w for w in where if ix.printed[w[0]] == cited_page]
            if len(rec) == 1:
                pick, reconciled = rec[0], True
            else:
                res.found_at = ["page %d" % w[0] for w in where]
                fail("GROUNDING_PAGE_MISMATCH", "the quote is printed on page(s) %s, not page %s"
                     % ([w[0] for w in where], cited_page))
                return done()
        page_no, qstatus = pick
        qn = ocr_digits(normalize_text(p["quote"])[0])
        qnums = N.scan_numbers(qn) + N.scan_numbers(qn, whole=True)
        if want is not None and not any(n.normalized == want for n in qnums):
            if any(n.normalized for n in qnums):
                fail("NUMERIC_CONFLICT", "the quote prints %s, not %s" % (sorted({n.raw for n in qnums}), want))
            else:
                fail("UNGROUNDED_VALUE", "the quote carries no figure")
            return done()
        # the structural element carrying it: a fact on that page whose raw text lies inside the quote
        cands = [f for f in occurrences if f.grounding.page == page_no
                 and compact(f.grounding.raw_quote or "") and compact(f.grounding.raw_quote or "") in q]
        by_cell = [f for f in cands if f.grounding.cell_id and compact(ix.cells[f.grounding.cell_id].raw) in q]
        elems = by_cell or cands
        if not elems:
            fail("UNGROUNDED_VALUE", "the figure could not be tied to a printed element on page %d" % page_no)
            return done()

        def own_ctx(f):
            gg = f.grounding
            return " ".join(list(gg.headers) + [gg.row_label or "", gg.left_label or "", gg.caption or "",
                                                 ix.cells[gg.cell_id].raw if gg.cell_id else (gg.raw_context or "")])

        def many(xs):
            return len({f.grounding.cell_id or f.grounding.block_id for f in xs}) > 1

        if many(elems):                                   # the quote's own row label identifies the cell
            qt = _tokens(p["quote"])
            by_row = [f for f in elems if _tokens(f.grounding.row_label or f.grounding.left_label or "")
                      and _tokens(f.grounding.row_label or f.grounding.left_label or "") <= qt]
            elems = by_row or elems
        if many(elems) and p.get("label"):                # else the proposal's label
            lt = _tokens(p["label"])
            elems = [f for f in elems if lt <= _tokens(own_ctx(f))] or elems
        ids = {f.grounding.cell_id or f.grounding.block_id for f in elems}
        if len(ids) > 1:                                  # the quote does not identify ONE printed element
            res.found_at = sorted(ids)
            fail("GROUNDING_CELL_MISMATCH", "the quote matches %d printed elements on page %d %s; it does not "
                 "identify one" % (len(ids), page_no, sorted(ids)))
            return done()
        hit = elems[0]
        hit = NumericFact.from_dict(hit.to_dict())
        hit.grounding.status = "verified" if qstatus == "verified" and hit.grounding.status == "verified" else "fuzzy"
        if reconciled:
            hit.grounding.page_reconciled = True
        ctx_text = p["quote"]
        if hit.grounding.cell_id:
            c = ix.cells[hit.grounding.cell_id]
            ctx_text += " " + " ".join(list(c.headers) + [c.row_label or "", c.left_label or "", c.caption or ""])
    else:
        fail("UNGROUNDED_VALUE", "no cell and no quote cited — nothing to verify against")
        return done()

    g = Grounding.from_dict(hit.grounding.to_dict())
    g.source_page = cited_page
    if cited_page is not None and cited_page != g.page and not g.page_reconciled:
        if ix.printed.get(g.page) == cited_page:
            g.page_reconciled = True
        else:
            fail("GROUNDING_PAGE_MISMATCH", "cited page %s, the evidence is on page %s" % (cited_page, g.page))
    res.grounding, res.status, res.matched, res.currency = g, g.status, hit.number, hit.currency
    if hit.quarantined:
        for code in hit.reason_codes:
            fail(code, "the evidence itself is quarantined (%s)" % code)

    # A flowing-text and table representation may look like duplicates while
    # carrying different digits.  Do not silently prefer the table (or the
    # flow) in that case.  This is an identity check, not a same-page label
    # search: P2 must have linked the paragraph and table as duplicate
    # representations, and the table row must print this exact row label.
    if p.get("quote") and not p.get("cell_id") and p.get("label") and hit.number is not None and hit.grounding.page is not None:
        label = compact(p.get("label"))
        block = ix.doc.block(hit.grounding.block_id or "")
        duplicate_tables = set(getattr(block, "duplicates", None) or []) if block is not None else set()
        # A changed digit prevents P2's token-overlap detector from linking an
        # otherwise duplicated flow/table representation.  Preserve the same
        # identity rule for that narrow case: the flow record directly abuts
        # one table and that table has one row with the exact printed label.
        # Mere co-location on a page is never enough.
        if label and not duplicate_tables and block is not None and block.kind == "paragraph":
            for table in ix.doc.tables:
                table_block = ix.doc.block(table.block_id or "")
                if table.page != hit.grounding.page or table_block is None or table_block.start < block.end:
                    continue
                between = ix.page_raw[hit.grounding.page][block.end:table_block.start]
                direct_rows = [c for c in table.cells if not c.is_header and
                               compact(c.row_label or c.left_label or "") == label]
                if not between.strip() and len(direct_rows) == 1:
                    duplicate_tables.add(table.table_id)
        if label and duplicate_tables:
            related = [f for f in fs.facts if f.number is not None and f.number.normalized is not None
                       and f.grounding.page == hit.grounding.page
                       and f.grounding.table_id in duplicate_tables
                       and compact(f.grounding.row_label or f.grounding.left_label or "") == label]
            numbers = {hit.number.normalized} | {f.number.normalized for f in related}
            if len(numbers) > 1:
                fail("REPRESENTATION_CONFLICT",
                     "the cited representation has conflicting grounded numbers %s for %r" %
                     (sorted(numbers), p.get("label")))
                return done()
    # label and heading must be the evidence's own
    if p.get("label"):
        lt = _tokens(p["label"])
        if lt and not lt <= _tokens(ctx_text):
            fail("GROUNDING_LABEL_MISMATCH", "label %r is not the printed label / header of the evidence" % p["label"])
    if p.get("heading"):
        ht = _tokens(p["heading"])
        if ht and not ht <= _tokens(" ".join(g.heading_path)):
            fail("GROUNDING_LABEL_MISMATCH", "heading %r is not on the evidence's heading path %s" % (p["heading"], g.heading_path))
    # currency: compared, never taken from the proposal
    pc = p.get("currency")
    if pc:
        ecode = hit.currency.code if hit.currency else None
        if ecode is None:
            fail("CURRENCY_UNGROUNDED", "currency %s is not stated by the evidence" % pc)
        elif ecode != pc:
            fail("CURRENCY_UNGROUNDED", "the evidence states %s, the proposal %s" % (ecode, pc))
    # provenance and concept
    concept = p.get("value_concept")
    src = p.get("source_type") or fs.source_type
    if concept:
        O.check_control("value_concept", concept, "proposal")
        if concept in O.values("policy_side_concepts"):
            if src not in O.values("policy_sources"):
                if src == "unknown":
                    fail("POLICY_SOURCE_UNCONFIRMED", "%s proposed from a document whose policy role is not established" % concept)
                else:
                    fail("CLAIM_VALUE_NOT_POLICY", "%s proposed from a %s — claim-side / external amounts never become "
                         "policy values" % (concept, src))
        bad, sig = concept_disagrees(concept, ctx_text)
        if bad:
            fail("VALUE_CONCEPT_DISAGREEMENT", "proposed %s, the printed context reads as %s" % (concept, sorted(sig)))
    return done()


# ═════════════════════════════════════════════════════════════════════════════
# Currencies: per-currency totals and stated-rate conversion
# ═════════════════════════════════════════════════════════════════════════════
def totals_by_currency(facts: Iterable[NumericFact]) -> Tuple[Dict[Optional[str], str], List[str]]:
    """Sum amounts PER CURRENCY (key None = currency unknown, never added to any
    code). There is no combined total; more than one key -> CURRENCY_NOT_CONVERTED.
    Quarantined or ambiguous amounts are left out and never silently counted."""
    sums: Dict[Optional[str], Decimal] = {}
    for f in facts:
        if f.quarantined or f.number is None or f.number.normalized is None or f.kind != "amount":
            continue
        code = f.currency.code if f.currency and f.currency.status == "explicit" else None
        sums[code] = sums.get(code, Decimal(0)) + Decimal(f.number.normalized)
    return {k: N._fmt(v) for k, v in sums.items()}, (["CURRENCY_NOT_CONVERTED"] if len(sums) > 1 else [])


def convert(amount: NumericFact, rates: Union[NumericFact, Sequence[NumericFact]], target: str) \
        -> Union[Conversion, QuarantineEntry]:
    """Convert ONE amount with a rate the POLICY / ENDORSEMENT evidence states. No
    lookup, no default: anything missing -> a QuarantineEntry CURRENCY_NOT_CONVERTED."""
    rl = [rates] if isinstance(rates, NumericFact) else list(rates)

    def no(why):
        g = amount.grounding
        return QuarantineEntry(record={"fact_id": amount.fact_id, "target": target}, why=why,
                               reason_code="CURRENCY_NOT_CONVERTED",
                               proposed=amount.number.raw if amount.number else None,
                               evidence=Evidence(document_id=g.document_id, page=g.page, cell=g.cell_id,
                                                 quote=g.raw_quote or g.norm_quote))

    if amount.quarantined or amount.number is None or amount.number.normalized is None:
        return no("the amount itself is not a certain, unquarantined figure")
    if not (amount.currency and amount.currency.status == "explicit"):
        return no("the amount's currency is not stated")
    src = amount.currency.code
    if src == target:
        return no("source and target currency are the same; nothing to convert")
    usable = [r for r in rl if r.kind == "exchange_rate" and r.exchange_rate and not r.quarantined
              and r.grounding.status in ("verified", "fuzzy")
              and r.grounding.source_type in O.values("policy_sources")
              and {r.exchange_rate.from_code, r.exchange_rate.to_code} == {src, target}]
    if not usable:
        return no("no %s/%s rate is stated by the policy / endorsement evidence" % (src, target))
    vals = {(r.exchange_rate.from_code, r.exchange_rate.rate) for r in usable}
    if len({(fr, Decimal(v) if fr == src else 1 / Decimal(v)) for fr, v in vals}) != 1:
        return no("the evidence states different %s/%s rates %s" % (src, target, sorted(vals)))
    r = usable[0]
    x = r.exchange_rate
    amt = Decimal(amount.number.normalized)
    out = amt * Decimal(x.rate) if x.from_code == src else amt / Decimal(x.rate)
    return Conversion(source_amount=amount.number.normalized, source_currency=src, rate=x.rate,
                      rate_from=x.from_code, rate_to=x.to_code, rate_evidence=r.grounding,
                      converted_amount=N._fmt(out.quantize(Decimal("0.01")) if out != out.to_integral() else out),
                      target_currency=target, amount_evidence=amount.grounding,
                      derivation=DerivationInfo(method="arithmetic", inputs=[amount.fact_id, r.fact_id],
                                                output=target, confidence="high"))
