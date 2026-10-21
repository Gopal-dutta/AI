"""backend/rag/evidence_reconcile.py — ONE fact, read by several claim documents.

Zero AI, zero network, deterministic. OCR is an unverified transcription: a
handwritten form read as 'ABCUX 234567' where three typed documents print the
container as 'ABCU1234567' is a finding, never a value printed beside the other.
Nothing here chooses a value silently. Every reading keeps its document, and every
disagreement is a surveyor note (repo_fill.reconcile_facts -> `_fact_conflicts`).

  IDENTIFIERS  container numbers (ISO 6346 owner code + serial + check digit) and
               vehicle registrations. Never decided by a count of documents
               (authority_winner): a reading that FAILS its format check is provably
               not the identifier; a reading a DIGITAL page prints outranks readings
               taken only by OCR (OCR is never authoritative against verified
               evidence); a reading INDEPENDENT documents state (copies count once)
               outranks a reading ONE document gives on OCR-only pages. Anything
               else -- a digital or multi-document dissent, unknown provenance -- is
               a CONFLICT. Only a reading that fails its format check is ever
               replaced by the corroborated one; a well-formed reading that differs
               is printed nowhere until the surveyor confirms it.
  EVENT DATES  arrival / destuffing / delivery / seal cut, from labelled values and
               from the clause that names the event. A planned / scheduled date is
               not the event. Dates that differ are reported with every reading and
               decided by the same source authority, never by a count: one OCR-only
               document against independent documents is never stated as fact; any
               other disagreement is disputed and neither date is stated.
  AMOUNTS      a documentary figure whose only source is an OCR page, that no other
               source (case record, digital page, another claim document) states,
               requires confirmation before it prints as a definite value.
  INTEREST     whose property the affected property is: claim evidence naming its
               owner as another party ('the owner of the container', 'customer's
               goods', 'belonging to ...').
"""
from __future__ import annotations

import difflib
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

AMOUNT_REQUIRES_CONFIRMATION = "Requires confirmation"
IDENTIFIER_KEY = "_identifier_readings"
EVENT_KEY = "_event_readings"
UNVERIFIED_AMOUNTS_KEY = "_unverified_amounts"
INTEREST_KEY = "_insured_interest"

# ── Claim-document text ─────────────────────────────────────────────────────


def claim_passages(repo: Dict[str, Any]) -> List[Tuple[str, Optional[int], str]]:
    """(document, page, text) of every CLAIM document (the documents read AS the
    policy are excluded: the policy wording records no claim fact)."""
    from backend.rag.narrative_guard import passages_from_bundle
    from backend.rag.repo_fill import _schedule_docs
    return passages_from_bundle(str((repo or {}).get("_cache_bundle") or ""),
                                _schedule_docs(repo or {}))


_ROLE_LABELS = (("INCIDENT_ACCOUNT", "incident note"), ("MEETING_RECORD", "minutes of meeting"),
                ("SURVEY_OBSERVATION", "joint inspection report"), ("CARGO_TALLY", "tally sheet"),
                ("MOVEMENT_RECORD", "movement record"), ("FORMAL_CLAIM", "claim form"),
                ("CLAIM_INTIMATION", "claim intimation"), ("REPAIR_ESTIMATE", "repair estimate"),
                ("TECHNICAL_REPORT", "technical report"), ("POLICE_RECORD", "police record"),
                ("FINANCIAL_DOCUMENT", "invoice"), ("INVENTORY", "inventory"),
                ("STATEMENT_CONTENT", "statement"))


def doc_label(repo: Dict[str, Any], doc: str) -> str:
    """The client-facing name of a document: its classified TYPE, else its first
    content role -- never its uploaded file name."""
    from backend.rag.report_text import CLIENT_DOC_LABELS
    d = ((repo or {}).get("documents") or {}).get(doc) or {}
    lbl = CLIENT_DOC_LABELS.get(str(d.get("doc_type") or "").upper())
    if lbl:
        return lbl
    roles = d.get("source_roles") or []
    return next((name for role, name in _ROLE_LABELS if role in roles), "documents on record")


# ── Source authority (identifiers and event dates) ─────────────────────────
# A count of documents never decides a reading. Three copies of one document are
# one source; a single original is not outvoted by them. What decides, in order:
#   FORMAT       only one reading passes the identifier's format check
#   DIGITAL      only one reading is printed on a page read from the document's own
#                digital text and every other is OCR-only (§5.4: OCR is never
#                authoritative against verified evidence)
#   INDEPENDENT  one reading is stated by >= 2 INDEPENDENT documents (near-identical
#                texts count once), no other reading has digital support, and every
#                other reading is ONE document's OCR-only transcription
# Unknown provenance is never weak: without page kinds there is no OCR-only dissent,
# so the disagreement stays a conflict. Which DOCUMENT ROLE is authoritative for a
# fact (a tally sheet for a destuffing date?) is a business rule not decided here.
_DUP_RATIO = 0.9


def independent_count(docs: Sequence[str], texts: Optional[Dict[str, str]] = None) -> int:
    """How many of `docs` are independent sources: a document whose text is (near)
    identical to one already counted is a copy and adds nothing."""
    texts = texts or {}
    kept: List[str] = []
    for d in docs:
        t = re.sub(r"\s+", " ", str(texts.get(d) or "")).strip().lower()[:3000]
        if t and any(o and difflib.SequenceMatcher(None, t, o).ratio() >= _DUP_RATIO for o in kept):
            continue
        kept.append(t)
    return len(kept)


def ocr_only(doc: str, page_kinds: Optional[Dict[str, Any]], pages: Iterable[Any] = ()) -> bool:
    """True only when it is KNOWN that `doc` (or the cited pages of it) was read by
    OCR alone. Unknown provenance is not OCR-only."""
    kinds = (page_kinds or {}).get(doc) or {}
    if not kinds:
        return False
    pg = [str(p) for p in pages if p is not None]
    vals = [kinds.get(p) for p in pg] if pg else list(kinds.values())
    return bool(vals) and all(v == "ocr" for v in vals)


def has_digital(doc: str, page_kinds: Optional[Dict[str, Any]], pages: Iterable[Any] = ()) -> bool:
    """True when a cited page of `doc` was read from its own digital text."""
    kinds = (page_kinds or {}).get(doc) or {}
    return any(kinds.get(str(p)) == "digital" for p in pages if p is not None)


def authority_winner(reads: Sequence[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], str]:
    """(the reading the evidence establishes, basis) or (None, '') -- never a count.
    Each reading may carry: digital (a digital page prints it), weak_ocr (every
    source of it is OCR-only), weak (ONE document, OCR-only), independent (number
    of independent documents). A reading without them is never outranked."""
    dig = [r for r in reads if r.get("digital")]
    if len(dig) == 1 and all(r.get("weak_ocr") for r in reads if r is not dig[0]):
        return dig[0], "DIGITAL"
    if dig:
        return None, ""
    strong = [r for r in reads if int(r.get("independent") or 0) >= 2]
    if len(strong) == 1 and all(r.get("weak") for r in reads if r is not strong[0]):
        return strong[0], "INDEPENDENT"
    return None, ""


# ── Identifiers ─────────────────────────────────────────────────────────────
_ISO_VALUES: Dict[str, int] = {}
_v = 10
for _ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    if _v % 11 == 0:
        _v += 1
    _ISO_VALUES[_ch] = _v
    _v += 1


def iso6346_valid(code: str) -> bool:
    """A container number in ISO 6346 form whose check digit agrees."""
    c = re.sub(r"[^A-Z0-9]", "", str(code or "").upper())
    if not re.fullmatch(r"[A-Z]{3}[UJZ]\d{7}", c):
        return False
    total = sum((_ISO_VALUES[ch] if ch.isalpha() else int(ch)) * (2 ** i)
                for i, ch in enumerate(c[:10]))
    return (total % 11) % 10 == int(c[10])


_VEHICLE_FORM = re.compile(r"[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{4}")


def _vehicle_valid(code: str) -> bool:
    return bool(_VEHICLE_FORM.fullmatch(re.sub(r"[^A-Z0-9]", "", str(code or "").upper())))


# kind: (context that names the identifier, the reading after it, format check)
_ID_KINDS = (
    ("container number",
     re.compile(r"\b(?:container|cont(?:ainer)?\.?\s*(?:/\s*job\s*)?no|ctnr|cntr)\b", re.I),
     re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{3,5}[\s\-–.]{0,2}\d{6,7})(?![0-9])"),
     iso6346_valid),
    ("vehicle registration",
     re.compile(r"\b(?:vehicle|truck|trailer|lorry|tanker|reg(?:istration|n)?\.?)\s*(?:no|number)?\b", re.I),
     re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2}[\s\-]?\d{1,2}[\s\-]?[A-Za-z]{0,3}[\s\-]?\d{4})(?![0-9])"),
     _vehicle_valid),
)


def _id_norm(raw: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())


def identifier_readings(passages: Sequence[Tuple[str, Optional[int], str]],
                        page_kinds: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """One record per IDENTIFIER the claim documents name, with every reading:
    {kind, readings: [{value, norm, docs, valid, digital, weak, independent}], value,
    status, basis}. Readings of one identifier are grouped by similarity; a different
    object stays its own record. `page_kinds` (repo['_page_kinds']) tells a digital
    page from an OCR one; without it no reading is weak and no dissent is outranked."""
    found: Dict[str, Dict[str, Dict[str, Any]]] = {}
    texts: Dict[str, str] = {}
    for doc, _page, text in passages:
        texts[doc] = texts.get(doc, "") + "\n" + str(text or "")
    for doc, _page, text in passages:
        t = str(text or "")
        for kind, ctx, tok, _check in _ID_KINDS:
            for m in ctx.finditer(t):
                tm = tok.search(t, m.end(), m.end() + 40)
                if not tm:
                    continue
                raw = re.sub(r"\s+", " ", tm.group(1)).strip()
                n = _id_norm(raw)
                if kind == "container number" and not re.fullmatch(r"[A-Z]{3,5}\d{6,7}", n):
                    continue
                rec = found.setdefault(kind, {}).setdefault(n, {"value": raw, "norm": n, "docs": [],
                                                                 "_pages": {}})
                if doc not in rec["docs"]:
                    rec["docs"].append(doc)
                rec["_pages"].setdefault(doc, []).append(_page)
    out: List[Dict[str, Any]] = []
    for kind, _ctx, _tok, check in _ID_KINDS:
        reads = list((found.get(kind) or {}).values())
        clusters: List[List[Dict[str, Any]]] = []
        for r in sorted(reads, key=lambda x: -len(x["docs"])):
            home = next((c for c in clusters if any(
                difflib.SequenceMatcher(None, r["norm"], o["norm"]).ratio() >= 0.7 for o in c)), None)
            (home.append(r) if home is not None else clusters.append([r]))
        for c in clusters:
            for r in c:
                r["valid"] = bool(check(r["norm"]))
                pages = r.pop("_pages", {})
                r["digital"] = any(has_digital(d, page_kinds, pages.get(d) or ()) for d in r["docs"])
                r["independent"] = independent_count(r["docs"], texts)
                r["weak_ocr"] = all(ocr_only(d, page_kinds, pages.get(d) or ()) for d in r["docs"])
                r["weak"] = len(r["docs"]) == 1 and r["weak_ocr"]
            out.append(_resolve_identifier(kind, c))
    return out


def _resolve_identifier(kind: str, reads: List[Dict[str, Any]]) -> Dict[str, Any]:
    rec = {"kind": kind, "readings": reads, "value": "", "status": "SINGLE", "basis": ""}
    if len(reads) < 2:
        rec["value"] = reads[0]["norm"] if reads and reads[0]["valid"] else ""
        return rec
    good = [r for r in reads if r["valid"]]
    if len(good) == 1:
        top, basis = good[0], "FORMAT"          # every other reading is provably not it
    else:
        top, basis = authority_winner(good)     # never a count of documents
    if top:
        rec.update(value=top["norm"], status="CORROBORATED", basis=basis)
    else:
        rec["status"] = "CONFLICT"
    return rec


def identifier_notes(records: Iterable[Dict[str, Any]]) -> List[str]:
    """Surveyor notes for every identifier read differently."""
    notes = []
    for r in records or []:
        if len(r.get("readings") or []) < 2:
            continue
        lst = " / ".join("%s (%s)" % (x["value"], ", ".join(x["docs"])) for x in r["readings"])
        if r["status"] == "CORROBORATED":
            bad = [x for x in r["readings"] if not x["valid"]]
            odd = [x for x in r["readings"] if x["valid"] and x["norm"] != r["value"]]
            win = next(x for x in r["readings"] if x["norm"] == r["value"])
            if bad:
                notes.append("IDENTIFIER_VARIANT_SUPERSEDED: %s read as %s fails its format check - "
                             "%s is stated by %d document(s) and is used" % (
                                 r["kind"], ", ".join("%s (%s)" % (x["value"], ", ".join(x["docs"]))
                                                      for x in bad),
                                 win["value"], len(win["docs"])))
            if odd:
                why = {"DIGITAL": "a digital page prints %s, the others are OCR readings",
                       "INDEPENDENT": "independent documents state %s, the others are one "
                                      "document's OCR reading"}.get(r.get("basis"), "%s is used")
                notes.append("IDENTIFIER_CONFLICT: %s stated as %s - %s - %s requires confirmation "
                             "and is printed nowhere" % (r["kind"], lst, why % win["value"],
                                                         ", ".join(x["value"] for x in odd)))
        else:
            notes.append("IDENTIFIER_CONFLICT: %s stated as %s - requires confirmation and is "
                         "printed nowhere" % (r["kind"], lst))
    return notes


def _id_pattern(norm: str) -> "re.Pattern":
    """A printed reading of `norm`, whatever spaces / hyphens / dots OCR put in it."""
    return re.compile(r"(?<![A-Za-z0-9])" + r"[\s\-–./]{0,2}".join(re.escape(ch) for ch in norm)
                      + r"(?![0-9])", re.I)


_ID_LEAD = r"(?:\s*(?:bearing|having|with)\s+)?(?:\s*(?:no|number|nr)\b\.?)?[\s:.\-–]*"


def apply_identifiers(text: str, records: Iterable[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """(`text` with every superseded reading replaced by the corroborated one and
    every disputed reading removed, the changes made). Idempotent."""
    t, done = str(text or ""), []
    for r in records or []:
        if len(r.get("readings") or []) < 2:
            continue
        for x in r["readings"]:
            if x["norm"] == r.get("value"):
                continue
            rx = _id_pattern(x["norm"])
            if not rx.search(t):
                continue
            if r["status"] == "CORROBORATED" and not x["valid"]:
                t = rx.sub(r["value"], t)
                done.append("%s %s -> %s" % (r["kind"], x["value"], r["value"]))
            else:
                t = re.sub(r"(?:\s*,)?" + _ID_LEAD + rx.pattern, "", t, flags=re.I)
                done.append("%s %s removed (disputed)" % (r["kind"], x["value"]))
    if done:
        t = re.sub(r"\(\s*,\s*", "(", t)
        t = re.sub(r"\s+,", ",", re.sub(r"[ \t]{2,}", " ", t))
    return t, done


# ── Event dates ─────────────────────────────────────────────────────────────
_EVENTS = (("DESTUFF", re.compile(r"de[\s-]*stuff\w*|un[\s-]*stuff\w*|devann\w*|unload\w*", re.I)),
           ("ARRIVAL", re.compile(r"\barriv\w*|\bgate[\s-]*in\b|\bin[\s-]*gate\b", re.I)),
           ("SEAL_CUT", re.compile(r"\bseal[\s_-]*cut", re.I)),
           ("DELIVERY", re.compile(r"\bdeliver\w*", re.I)))
_EVENT_NAMES = {"DESTUFF": "destuffing", "ARRIVAL": "arrival", "SEAL_CUT": "seal cut",
                "DELIVERY": "delivery"}
_PLANNED = re.compile(r"\bplan\w*|\bschedul\w*|\bproposed\b|\bexpected\b|\btentative\w*|"
                      r"\bto\s+be\b", re.I)
_DATE = re.compile(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?!\d)|(?<!\d)(\d{1,2})\s*"
                   r"(?:st|nd|rd|th)?[\s-]+([A-Za-z]{3})[A-Za-z]*\.?,?[\s-]+(\d{4})(?!\d)")
_TIME = re.compile(r"(?<!\d)(\d{1,2})[:.](\d{2})(?!\d)\s*(?:hrs?|hours)?")
_MON = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
                                    "sep", "oct", "nov", "dec"), 1)}


def _date_at(m: "re.Match") -> Optional[Tuple[int, int, int]]:
    try:
        if m.group(1):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        else:
            d, mo, y = int(m.group(4)), _MON.get(m.group(5).lower(), 0), int(m.group(6))
    except (TypeError, ValueError):
        return None
    y += 2000 if y < 100 else 0
    return (y, mo, d) if 1 <= mo <= 12 and 1 <= d <= 31 else None


def _event_of(label: str) -> str:
    return next((name for name, rx in _EVENTS if rx.search(label)), "")


# A document's OWN date ('the incident note dated 08-09-2026 records that ...') is
# never the date of the event the clause names.
_DOC_DATE = re.compile(r"\b(?:dated|dt\.?|date[d]?\s*[:\-])\s*$", re.I)
_CLAUSE_SPLIT = re.compile(r";|\s&\s|,\s+(?:and\s+)?(?=(?:the|it|said|this|on)\b)")


def _event_date(clause: str, em: "re.Match") -> Optional["re.Match"]:
    """The date an event word governs: the first after it (within 140 characters),
    else the nearest before it (within 60) -- never a document's own date."""
    def own(m):
        return not _DOC_DATE.search(clause[max(0, m.start() - 12):m.start()])
    after = [m for m in _DATE.finditer(clause, em.end(), em.end() + 140) if own(m)]
    if after:
        return after[0]
    before = [m for m in _DATE.finditer(clause, max(0, em.start() - 60), em.start()) if own(m)]
    return before[-1] if before else None


def clause_events(sentence: str) -> List[Tuple[str, str, str]]:
    """[(EVENT, 'dd-mm-yyyy', 'HH:MM' or '')] for every event a sentence dates, clause
    by clause; a planned / scheduled clause dates no event. The ONE association the
    reconciliation (event_readings) and the narrative guard both read."""
    out = []
    for clause in _CLAUSE_SPLIT.split(sentence or ""):
        if _PLANNED.search(clause):
            continue
        for name, rx in _EVENTS:
            em = rx.search(clause)
            if not em:
                continue
            dm = _event_date(clause, em)
            key = _date_at(dm) if dm else None
            if key:
                tm = _TIME.search(clause, dm.end(), dm.end() + 20)
                out.append((name, "%02d-%02d-%04d" % (key[2], key[1], key[0]),
                            ("%02d:%s" % (int(tm.group(1)), tm.group(2))) if tm else ""))
            break
    return out


def event_readings(repo: Dict[str, Any],
                   passages: Sequence[Tuple[str, Optional[int], str]]) -> Dict[str, List[Dict[str, Any]]]:
    """{event: [{date, time, docs}]} from the claim documents' LABELLED values and
    from the clause that names the event (a planned / scheduled date is skipped)."""
    seen: Dict[str, Dict[Tuple[int, int, int], Dict[str, Any]]] = {}
    pk = (repo or {}).get("_page_kinds") or {}

    def add(event: str, key, time: str, doc: str, page=None) -> None:
        r = seen.setdefault(event, {}).setdefault(key, {"date": "%02d-%02d-%04d" % (key[2], key[1], key[0]),
                                                        "time": time, "docs": [], "_pages": {}})
        r["time"] = r["time"] or time
        if doc not in r["docs"]:
            r["docs"].append(doc)
        if page is not None:
            r["_pages"].setdefault(doc, []).append(page)

    from backend.rag.repo_fill import _schedule_docs
    sched = _schedule_docs(repo or {})
    for doc, d in ((repo or {}).get("documents") or {}).items():
        if doc in sched:
            continue
        for k, v in ((d.get("fields") or {}).get("key_values") or {}).items() \
                if isinstance((d.get("fields") or {}).get("key_values"), dict) else []:
            event = _event_of(str(k).replace("_", " "))
            if not event or _PLANNED.search(str(k)):
                continue
            dm = _DATE.search(str(v))
            key = _date_at(dm) if dm else None
            if key:
                tm = _TIME.search(str(v)[dm.end():])
                add(event, key, ("%02d:%s" % (int(tm.group(1)), tm.group(2))) if tm else "", doc)
    from backend.rag.report_text import split_sentences
    texts: Dict[str, str] = {}
    for doc, _page, text in passages:
        texts[doc] = texts.get(doc, "") + "\n" + str(text or "")
        for line in str(text or "").split("\n"):
            for sent in split_sentences(line):
                for name, date, time in clause_events(sent):
                    dd, mm, yy = (int(x) for x in date.split("-"))
                    add(name, (yy, mm, dd), time, doc, _page)
    out = {e: list(v.values()) for e, v in seen.items()}
    for rows in out.values():
        for r in rows:       # how a client sentence names each source: by its kind
            r["labels"] = sorted({doc_label(repo, d) for d in r["docs"]})
            # source authority (never a count): a labelled value carries no page, so
            # its document counts as an OCR reading only when it is OCR-only throughout
            pages = r.pop("_pages", {})
            r["digital"] = any(has_digital(d, pk, pages.get(d) or ()) for d in r["docs"])
            r["independent"] = independent_count(r["docs"], texts)
            r["weak_ocr"] = all(ocr_only(d, pk) for d in r["docs"])
            r["weak"] = len(r["docs"]) == 1 and r["weak_ocr"]
    return out


def event_conflicts(readings: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Dict[str, Any]]:
    """{event: {readings, status, value, basis}} for every event the documents date
    differently. CORROBORATED only where source authority establishes one date
    (authority_winner: a digital page against OCR-only readings, or independent
    documents against one document's OCR-only reading) -- the other readings are
    never printed as fact. DISPUTED otherwise, including every reading whose
    provenance is unknown: a count of documents decides nothing."""
    out = {}
    for event, rows in (readings or {}).items():
        if len(rows) < 2:
            continue
        lead, basis = authority_winner(rows)
        out[event] = {"readings": rows, "status": "CORROBORATED" if lead else "DISPUTED",
                      "value": lead["date"] if lead else "", "basis": basis}
    return out


def event_notes(conflicts: Dict[str, Dict[str, Any]]) -> List[str]:
    return ["FACT_CONFLICT: %s date stated as %s%s" % (
        _EVENT_NAMES.get(e, e.lower()),
        " / ".join("%s%s (%s)" % (r["date"], (" " + r["time"]) if r.get("time") else "",
                                  ", ".join(r["docs"])) for r in c["readings"]),
        (" - %s, the other readings are not printed as fact" % (
            ("a digital page states %s" if c.get("basis") == "DIGITAL" else
             "independent documents state %s, the other is one document's OCR reading") % c.get("value")))
        if c["status"] == "CORROBORATED" else " - requires confirmation")
        for e, c in sorted((conflicts or {}).items())]


# ── Amounts ─────────────────────────────────────────────────────────────────
_FIG = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{2,3})+(?:\.\d+)?(?![\d,])|(?<![\d.,])\d{4,}(?:\.\d+)?(?![\d,])")


def _figures(text: str) -> set:
    out = set()
    for m in _FIG.finditer(str(text or "")):
        try:
            out.add(int(round(float(m.group(0).replace(",", "")))))
        except ValueError:
            continue
    return out


def unverified_amount(repo: Dict[str, Any], fields: Dict[str, Any], prov: Dict[str, Any],
                      key: str, value: Any) -> Optional[Dict[str, Any]]:
    """The record of a documentary amount that must be CONFIRMED before it prints:
    read only from OCR pages of its own document and stated by no other source
    (the case record, a digital page, another claim document). None otherwise --
    including when how the page was read is unknown."""
    from backend.rag.repo_fill import _amount_value
    src = str((prov.get(key) or {}).get("source") or "")
    if not src.startswith("repo:") or src == "repo:multi":
        return None
    doc = src[5:]
    amount = _amount_value(value)
    kinds = ((repo or {}).get("_page_kinds") or {}).get(doc) or {}
    if amount is None or not kinds:
        return None
    if any(k == "digital" for k in kinds.values()):
        return None
    for k, v in (fields or {}).items():
        if str((prov.get(k) or {}).get("source") or "") in ("website_api", "api", "manual") \
                and amount in _figures(v):
            return None
    page_kinds_of = (repo or {}).get("_page_kinds") or {}
    for d, page, text in claim_passages(repo):
        own_digital = d == doc and str((page_kinds_of.get(d) or {}).get(str(page))) == "digital"
        if (d != doc or own_digital) and amount in _figures(text):
            return None
    return {"field": key, "value": str(value), "amount": amount, "source": doc,
            "reason": "read only from a scanned (OCR) page of %s, no other source states it" % doc}


# ── Insured interest ────────────────────────────────────────────────────────
_PARTY = (r"(?:customer|client|consignee|consignor|importer|exporter|shipper|carrier|liner|"
          r"shipping\s+line|principal|bailor|lessor|hirer|third[\s-]+party)")
_INTEREST_RES = (
    re.compile(r"\b(?:the\s+)?owner\s+of\s+(?:the\s+|this\s+|that\s+|said\s+|subject\s+)*"
               r"(?P<obj>[A-Za-z][A-Za-z\-]{2,})", re.I),
    re.compile(r"\b" + _PARTY + r"(?:['’]s|s['’])\s+(?P<obj>[A-Za-z][A-Za-z\-]{2,})", re.I),
    re.compile(r"\b(?P<obj>[A-Za-z][A-Za-z\-]{2,})\s+(?:belong(?:s|ed|ing)?\s+to|owned\s+by|"
               r"leased\s+from|hired\s+from)\s+(?P<who>[^.;\n]{2,60})", re.I),
    re.compile(r"\b(?P<obj>[A-Za-z][A-Za-z\-]{2,})\s+of\s+(?:the\s+)?" + _PARTY + r"\b", re.I),
)
_SELF = re.compile(r"\b(?:the\s+)?insured\b|\bus\b|\bour\b|\bwe\b|\bproprietor\b", re.I)


def _stem(w: str) -> str:
    w = w.lower()
    return w[:-2] if w.endswith("es") and len(w) > 5 else w[:-1] if w.endswith("s") and len(w) > 4 else w


def property_interest(repo: Dict[str, Any], fields: Dict[str, Any]) -> Dict[str, Any]:
    """{'state': 'OTHERS', 'object', 'evidence': [{doc, excerpt}]} when a claim
    document records the AFFECTED property's owner as another party; else {}.
    The object must be a word of the affected property itself, so 'the owner of
    the building' never speaks for damaged stock."""
    affected = " ".join(str((fields or {}).get(k) or "") for k in (
        "affected_item_name", "affected_items_specification", "item_quantity"))
    words = {_stem(w) for w in re.findall(r"[A-Za-z]{4,}", affected)}
    if not words:
        return {}
    name = str((fields or {}).get("insured_name") or (fields or {}).get("insured") or "")
    name_words = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", name.split("\n")[0])} - {
        "limited", "private", "company", "corporation"}
    from backend.rag.report_text import split_sentences
    ev = []
    for doc, _page, text in claim_passages(repo):
        for line in str(text or "").split("\n"):
            for sent in split_sentences(line):
                for rx in _INTEREST_RES:
                    m = rx.search(sent)
                    if not m or _stem(m.group("obj")) not in words:
                        continue
                    who = m.groupdict().get("who") or ""
                    if who and (_SELF.search(who) or (name_words and name_words & {
                            w.lower() for w in re.findall(r"[A-Za-z]{4,}", who)})):
                        continue
                    if re.search(r"\binsured\b[^.]{0,40}\bowner\b|\bowner\b[^.]{0,40}\binsured\b",
                                 sent, re.I):
                        continue
                    a = sent.rfind(" ", 0, max(0, m.start() - 60)) + 1 if m.start() > 60 else 0
                    b = sent.find(" ", m.end() + 40)
                    ev.append({"doc": doc, "object": _stem(m.group("obj")),
                               "excerpt": re.sub(r"\s+", " ", sent[a:b if b > 0 else len(sent)]).strip()})
                    break
    if not ev:
        return {}
    return {"state": "OTHERS", "object": ev[0]["object"], "evidence": ev[:4]}


def interest_line(interest: Dict[str, Any]) -> str:
    """One loss-brief line: whose property it is, as the claim documents record it."""
    if (interest or {}).get("state") != "OTHERS":
        return ""
    e = interest["evidence"][0]
    # one '; '-free line: a surveyor note is split on ';' and an untagged fragment accumulates
    return ("the claim documents record the affected %s as another party's property (%s: '%s') - "
            "the insured's own interest in it is not established" % (
                interest["object"], e["doc"], e["excerpt"].replace(";", ",")))


if __name__ == "__main__":                                   # self-check, offline
    assert iso6346_valid("CSQU3054383") and not iso6346_valid("CSQU3054384")
    recs = identifier_readings([("a", 1, "Container No: CSQU3054383"), ("b", 1, "container no CSQU3054383"),
                                ("c", 1, "the container bearing No.- GSQUC 054383, size 40")])
    assert recs[0]["status"] == "CORROBORATED" and recs[0]["value"] == "CSQU3054383"
    assert recs[0]["basis"] == "FORMAT"
    _t = [("a", 1, "Container No: CSQU3054383 arrived at the gate"),
          ("b", 1, "container no CSQU3054383 was hit by a truck"),
          ("c", 1, "Container No: CSQU3045329 seen at the yard")]
    assert identifier_readings(_t)[0]["status"] == "CONFLICT"          # no provenance: no count
    _pk = {"a": {"1": "ocr"}, "b": {"1": "ocr"}, "c": {"1": "ocr"}}
    _r = identifier_readings(_t, _pk)[0]
    assert _r["status"] == "CORROBORATED" and _r["basis"] == "INDEPENDENT", _r
    _copies = [_t[0], ("b", 1, _t[0][2]), _t[2]]                       # two copies = one source
    assert identifier_readings(_copies, _pk)[0]["status"] == "CONFLICT"
    _dig = identifier_readings(_t, {"a": {"1": "ocr"}, "b": {"1": "ocr"}, "c": {"1": "digital"}})[0]
    assert _dig["status"] == "CORROBORATED" and _dig["value"] == "CSQU3045329" and _dig["basis"] == "DIGITAL"
    assert event_conflicts({"ARRIVAL": [{"date": "02-09-2026", "docs": ["a", "b"]},
                                        {"date": "08-09-2026", "docs": ["c"]}]})["ARRIVAL"]["status"] == "DISPUTED"
    assert apply_identifiers("container bearing No.- GSQUC 054383, Size 40", recs)[0] == \
        "container bearing No.- CSQU3054383, Size 40"
    print("evidence_reconcile self-check OK")
