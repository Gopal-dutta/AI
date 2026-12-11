"""The ONE consumer projection of displayed DOCINT readings onto the canonical GEF decision (P2.3 consumer closure).

The document reader (GET /docint/{case}/document -> `frontend/components/document_analysis.build_view`) and the
deterministic chat summary (`chat.render_summary`, POST /query 'analyse all documents') display a card's invoice
header particulars, printed totals and item-line fields. A displayed value is CONFIRMED only when the published
EvidenceFact of the SAME record (`source_record_id == fact_id`, same document) is SOURCE_EXACT AND that evidence
record states the value and the role the consumer displays. Anything else is shown with its uncertainty attached:

- no canonical evidence record for it              -> `verification unavailable` (never confirmed by default)
- the gateway withheld source / value / role support -> `source support not established` + the gateway's reasons
- the displayed value or field role is not the one its evidence record states (a substituted / relabelled record
  field: a valid fact_id never authorizes a different displayed value or role) -> `source support not established`
- canonical UNVERIFIED for another reason (OCR transcription, layout-inferred role ...) -> `not verified`

This module decides nothing about evidence: it reads `verification_state` and the chain markers the canonical
adapter (`gef.to_evidence`) already published; it never re-runs parsing, the source-support gateway or a role check
of its own, and it never substitutes another reading (e.g. a supported quantity) for a rejected one. No new status:
the canonical `verification_state` travels as published, with the reasons and a display label.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

CONSUMER_VERSION = "docint-consumer-1.3"
SOURCE_EXACT = "SOURCE_EXACT"
UNVERIFIED = "UNVERIFIED"
MEMBERSHIP = "DOCUMENT_MEMBERSHIP_NOT_ESTABLISHED"
UNAVAILABLE = "CANONICAL_VERIFICATION_UNAVAILABLE"
VALUE_DIFFERS = "DISPLAYED_VALUE_DIFFERS_FROM_EVIDENCE"
ROLE_DIFFERS = "DISPLAYED_ROLE_DIFFERS_FROM_EVIDENCE"
LABEL_UNSUPPORTED = "source support not established"
LABEL_UNAVAILABLE = "verification unavailable"
LABEL_UNVERIFIED = "not verified"
LABEL_MEMBERSHIP = "document membership not established"
_PHRASE = {
    "SEMANTIC_ROLE_CONTRADICTS_SOURCE": "the source gives this cell another role",
    "SEMANTIC_ROLE_NOT_ESTABLISHED_BY_SOURCE": "its role is not established by the source",
    "SOURCE_LOCATION_UNAVAILABLE": "no source location",
    "VALUE_SUPPORT_UNRESOLVED": "the value is not the printed reading",
    "VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES": "the value is not the printed reading",
    "RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES": "the reading is not printed at its source",
    VALUE_DIFFERS: "the displayed value differs from its evidence record",
    ROLE_DIFFERS: "the displayed field differs from its evidence record's role",
    UNAVAILABLE: "no canonical evidence record",
    MEMBERSHIP: "its membership in this document is not established",
}


def _s(v: Any) -> str:
    return "" if v is None else str(v)


def evidence_index(evidence_facts: Optional[Iterable[Dict[str, Any]]], document: str) -> Optional[Dict[str, List]]:
    """source_record_id -> the document's published EvidenceFacts; None when no canonical evidence was supplied."""
    if evidence_facts is None:
        return None
    idx: Dict[str, List[Dict[str, Any]]] = {}
    for e in evidence_facts:
        if e.get("source_document") == document:
            idx.setdefault(e.get("source_record_id") or "", []).append(e)
    return idx


def _reasons(entries: List[Dict[str, Any]]) -> List[str]:
    out: List[str] = []
    for e in entries:
        for m in e.get("provenance_chain") or []:
            m = str(m)
            r = (m.split(":", 1)[1] if m.startswith("source_support:") else
                 "VALUE_SUPPORT_UNRESOLVED" if m == "value_support:UNRESOLVED" else None)
            if r and r not in out:
                out.append(r)
    return out


def disposition(fact: Dict[str, Any], idx: Optional[Dict[str, List]], role: Optional[str] = None,
                displayed: Optional[str] = None, extra: Iterable[str] = ()) -> Dict[str, Any]:
    """The canonical disposition of ONE displayed reading. `role`: the fact key the display position means (an item
    line's 'line.quantity'); None where the display position does not name one."""
    fact = fact or {}
    fid = fact.get("fact_id") or ""
    shown = _s(displayed if displayed is not None else fact.get("value"))
    entries = (idx or {}).get(fid) if fid else None
    base = dict(fact_id=fid, displayed=shown, field_key=_s(fact.get("key")), role=role)
    if not entries:
        return _decide(base, None, [])
    reasons = _reasons(entries)
    raw = _s(fact.get("raw_text")) or _s(fact.get("value"))
    # positive agreement: the evidence record states the record's value, and the DISPLAYED string is that value
    if not any(_s(e.get("value")) == _s(fact.get("value")) and _s(e.get("raw_text")) == raw for e in entries) or \
            shown not in (_s(fact.get("value")), raw):
        reasons.append(VALUE_DIFFERS)
    if any(e.get("fact_key") != "docint." + _s(fact.get("key")) for e in entries) or (role and fact.get("key") != role):
        reasons.append(ROLE_DIFFERS)
    return _decide(base, entries, reasons + [r for r in extra if r not in reasons])


def _decide(base: Dict[str, Any], entries: Optional[List[Dict[str, Any]]], reasons: List[str]) -> Dict[str, Any]:
    """THE ONE effective display decision. The canonical state belongs to the evidence record (its own value, never
    changed here); the EFFECTIVE state belongs to what is displayed: SOURCE_EXACT only when the canonical record is
    SOURCE_EXACT AND every applicable agreement holds (value, role, source support, membership). Anything else is
    UNVERIFIED (or the canonical non-exact state) -- an absent or failed comparison never defaults to SOURCE_EXACT."""
    if not entries:
        return dict(base, canonical_verification_state=None, canonical_value=None, verification_state=UNVERIFIED,
                    effective_verification_state=UNVERIFIED, confirmed=False, reasons=[UNAVAILABLE],
                    label=LABEL_UNAVAILABLE)
    canon = SOURCE_EXACT if all(e.get("verification_state") == SOURCE_EXACT for e in entries) else entries[0].get(
        "verification_state")
    confirmed = canon == SOURCE_EXACT and not reasons
    effective = SOURCE_EXACT if confirmed else UNVERIFIED if canon in (SOURCE_EXACT, None, "") else canon
    support = [r for r in reasons if r != MEMBERSHIP]
    label = "" if confirmed else LABEL_UNSUPPORTED if support else LABEL_MEMBERSHIP if reasons else LABEL_UNVERIFIED
    return dict(base, canonical_verification_state=canon, canonical_value=_s(entries[0].get("value")),
                verification_state=effective, effective_verification_state=effective, confirmed=confirmed,
                reasons=reasons, label=label)


def key_fact_disposition(k: Dict[str, Any], evidence_facts: Optional[Iterable[Dict[str, Any]]],
                         document: str) -> Dict[str, Any]:
    """A compact key fact carries no fact id: its evidence is the record(s) of the same key, value and locator."""
    base = dict(fact_id="", displayed=_s(k.get("value")), field_key=_s(k.get("key")), role=None)
    if evidence_facts is None:
        return _decide(base, None, [])
    ref = k.get("ref") or {}
    row = ref.get("row") if ref.get("row") is not None else ref.get("line")
    match = [e for e in evidence_facts if e.get("source_document") == document
             and e.get("fact_key") == "docint." + _s(k.get("key")) and _s(e.get("value")) == _s(k.get("value"))
             and (e.get("locator") or {}).get("page") == ref.get("page")
             and _s((e.get("locator") or {}).get("cell")) == _s(ref.get("cell"))
             and (e.get("locator") or {}).get("row") == row]
    return _decide(base, match or None, _reasons(match))


def reason_text(d: Dict[str, Any]) -> str:
    """The reasons in words; a displayed value that differs from its evidence names the evidence record's OWN value and
    canonical state (the state applies to that value, never to the displayed one)."""
    return "; ".join(_PHRASE.get(r, r.lower().replace("_", " ")) + (
        " (%s)" % d["field_key"] if r == ROLE_DIFFERS and d.get("field_key") else
        " [evidence record value %s: %s]" % (d["canonical_value"], d.get("canonical_verification_state"))
        if r == VALUE_DIFFERS and d.get("canonical_value") is not None else "") for r in d.get("reasons") or [])


def shows_why(d: Dict[str, Any]) -> bool:
    return bool(d.get("reasons")) and d.get("label") not in ("", LABEL_UNAVAILABLE)


def qualified(value: str, d: Dict[str, Any]) -> str:
    """The value with its uncertainty ATTACHED (never a separate disclaimer): '339 (UNVERIFIED: ...)'."""
    if d.get("confirmed"):
        return value
    why = reason_text(d) if shows_why(d) else ""
    return "%s (%s: %s%s)" % (value, d.get("effective_verification_state") or UNVERIFIED, d.get("label"),
                              " - " + why if why else "")


def unit_readings(card: Dict[str, Any]):
    """(display position, unit reading) for every reading a logical unit displays: particulars, parties, summary
    readings, carried-forward figures. Each names the card's canonical fact by `fact_id`."""
    for u in (card.get("logical_units") or {}).get("units") or []:
        inv = u.get("invoice") or {}
        recs = [x for g in (inv.get("particulars") or {}).values() for x in g] + [
            x for g in (inv.get("parties") or {}).values() for x in g] + list(inv.get("summary_readings") or []) + list(
            inv.get("carry_forward") or [])
        for x in recs:
            yield "units/%s/%s" % (u.get("ordinal"), x.get("fact_id")), x


def unit_disposition(card: Dict[str, Any], x: Dict[str, Any], idx: Optional[Dict[str, List]]) -> Dict[str, Any]:
    """A logical-unit reading's disposition IS its canonical fact's (same fact_id), through the one decision: a unit
    value that is not the canonical fact's value is not authorized by it, and a reading whose membership in this
    document is not ESTABLISHED is not a confirmed reading OF this document."""
    fid = x.get("fact_id")
    f = next((g for g in card.get("facts") or [] if fid and g.get("fact_id") == fid), None)
    m = _s(x.get("membership"))
    return disposition(f or dict(fact_id=fid, key=x.get("key"), value=x.get("value")), idx, displayed=_s(x.get("value")),
                       extra=[MEMBERSHIP] if m and m != "ESTABLISHED" else [])


def summary_display(card: Dict[str, Any], idx: Optional[Dict[str, List]]) -> str:
    """The one-line document summary as currently displayed. An invoice's sentence restates header readings and the
    printed grand total, so it is recomposed by the card's own composer (`analysis._about_invoice`) from the DISPLAYED
    readings, each carrying its own effective disposition (`qualified`) -- never the stored sentence, which can state a
    reading the detailed lines show uncertain (or another value). Other cards' sentences restate no reading."""
    inv = card.get("invoice")
    if not inv:
        return _s(card.get("about"))
    from backend.docint import analysis, taxonomy
    shown = dict(inv)
    for part in ("header", "totals"):
        shown[part] = {k: dict(f, value=qualified(_s(f["value"]), disposition(f, idx))) if f.get("value") else f
                       for k, f in (inv.get(part) or {}).items()}
    cls = _s((card.get("classification") or {}).get("primary"))
    return analysis._about_invoice(cls if cls in taxonomy.ITEMISED_CLASSES else "TAX_INVOICE", shown)


STORED_RECORD = ("STORED_ANALYSIS_RECORD: written when the document was analysed; values are extracted readings and "
                 "any `status` is the parser's own claim, NOT the canonical decision and NOT a validated current "
                 "presentation (see `presentation` and `evidence_facts`)")
_IDENT = (("issuer", "supplier_name"), ("document_number", "invoice_number"), ("date", "invoice_date"))


def _brief(value: Any, d: Dict[str, Any]) -> Dict[str, Any]:
    """One serialized current value WITH the disposition of that very value. A disposition decided for another
    displayed string (same fact_id or not) never travels with this one: it is re-decided through the one decision with
    the value difference recorded, so the effective state always describes the value serialized beside it."""
    shown = _s(value)
    if shown != _s(d.get("displayed")):
        known = UNAVAILABLE not in (d.get("reasons") or [])
        d = _decide(dict(fact_id=d.get("fact_id") or "", displayed=shown, field_key=d.get("field_key") or "",
                         role=d.get("role")),
                    [dict(verification_state=d.get("canonical_verification_state"), value=d.get("canonical_value"))]
                    if known else None,
                    [r for r in d.get("reasons") or [] if r != VALUE_DIFFERS] + [VALUE_DIFFERS])
    return dict(value=_s(value), display=qualified(_s(value), d), effective_verification_state=d["effective_verification_state"],
                canonical_verification_state=d["canonical_verification_state"], canonical_value=d["canonical_value"],
                confirmed=d["confirmed"], label=d["label"], reasons=list(d["reasons"]), why=reason_text(d))


def compact_presentation(card: Dict[str, Any], evidence_facts: Optional[Iterable[Dict[str, Any]]]) -> Dict[str, Any]:
    """The validated CURRENT presentation of the compact card (GET /docint/{case}), computed per response through the
    one decision and never persisted: the summary sentence, identification, key facts, dates, item cells and printed
    totals, each with its effective state. The raw stored fields stay beside it for compatibility, named as such."""
    evidence_facts = None if evidence_facts is None else list(evidence_facts)
    name = _s((card.get("identification") or {}).get("name"))
    idx = evidence_index(evidence_facts, name)
    inv = card.get("invoice") or {}
    ident = card.get("identification") or {}
    kf = lambda k: _brief(k.get("value"), key_fact_disposition(k, evidence_facts, name))
    out_ident = {}
    for field, hk in _IDENT:
        stored = ident.get(field)
        f = (inv.get("header") or {}).get(hk) if inv else None
        if f is not None and _s(f.get("value")) == _s(stored):
            out_ident[field] = _brief(stored, disposition(f, idx))
        elif not inv and stored not in (None, "", "UNRESOLVED"):
            k = next((k for k in card.get("key_facts") or [] if _s(k.get("value")) == _s(stored)), None)
            out_ident[field] = kf(k) if k else _brief(stored, _decide(dict(fact_id="", displayed=_s(stored),
                                                                          field_key="", role=None), None, []))
    lines = {ln.get("line_no"): ln for ln in inv.get("lines") or []}
    items = []
    for it in card.get("items") or []:
        ln = lines.get(it.get("line_no")) or {}
        items.append(dict(line_no=it.get("line_no"), fields={
            # decided for the item value SERIALIZED here, never for the invoice field's own value (C1)
            k: _brief(v, disposition((ln.get("fields") or {}).get(k) or {}, idx, role="line." + k, displayed=_s(v)))
            for k, v in it.items() if k not in ("line_no", "sl")}))
    return dict(version=CONSUMER_VERSION, canonical_evidence=idx is not None,
                stored_fields={k: STORED_RECORD for k in ("about", "identification", "key_facts", "dates", "items",
                                                          "financial")},
                about=summary_display(card, idx), identification=out_ident,
                key_facts=[kf(k) for k in (card.get("key_facts") or [])[:60]],
                dates=[kf(k) for k in card.get("dates") or []],
                items=items[:50],
                totals={k: _brief(f.get("value"), disposition(f, idx)) for k, f in (inv.get("totals") or {}).items()})


def card_display(card: Dict[str, Any], evidence_facts: Optional[Iterable[Dict[str, Any]]]) -> Dict[str, Any]:
    """Every displayed invoice reading's disposition, keyed by its display position ('header/<k>', 'totals/<k>',
    'lines/<i>/<k>', 'units/<ordinal>/<fact_id>'): what the reader is handed with the full card."""
    name = _s((card.get("identification") or {}).get("name"))
    idx = evidence_index(evidence_facts, name)
    inv = card.get("invoice") or {}
    out: Dict[str, Any] = {}
    for part in ("header", "totals"):
        for k, f in (inv.get(part) or {}).items():
            out["%s/%s" % (part, k)] = disposition(f, idx, displayed=_s(f.get("raw_text") or f.get("value")))
    for i, ln in enumerate(inv.get("lines") or []):
        for k, f in (ln.get("fields") or {}).items():
            out["lines/%d/%s" % (i, k)] = disposition(f, idx, role="line." + k,
                                                      displayed=_s(f.get("raw_text") or f.get("value")))
    for pos, x in unit_readings(card):
        out[pos] = unit_disposition(card, x, idx)
    for d in out.values():
        d["why"] = reason_text(d)
    return dict(version=CONSUMER_VERSION, canonical_evidence=idx is not None, fields=out)
