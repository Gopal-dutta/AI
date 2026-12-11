"""backend/rag/evidence_reconcile.py — ONE fact, read by several claim documents.

Zero AI, zero network, deterministic. OCR is an unverified transcription: a
handwritten form read as 'ABCUX 234567' where three typed documents print the
container as 'ABCU1234567' is a finding, never a value printed beside the other.
Nothing here chooses a value silently. Every reading keeps its document, and every
disagreement is a surveyor note (repo_fill.reconcile_facts -> `_fact_conflicts`).

  IDENTIFIERS  container numbers (ISO 6346 owner code + serial + check digit) and
               vehicle registrations. Only a reading that is STRUCTURALLY malformed
               (not even the identifier's shape: 5 letters + 6 digits for a
               container) is provably not it and is replaced by the one fully valid
               reading. A well-formed reading that differs -- even one whose check
               digit fails, which a one-character misreading of either side can
               produce -- is a CONFLICT: neither a digital page (it may be a later,
               secondary or wrong document), nor a count of documents (copies are
               not corroboration), nor a passing check digit establishes which
               object it was. A conflict is printed nowhere until the surveyor
               confirms it.
  EVENT DATES  arrival / destuffing / delivery / seal cut, from labelled values and
               from the clause that names the event. A planned / scheduled date is
               not the event. Dates that differ are DISPUTED with every reading and
               neither is stated: which document role is authoritative for an event
               is a business rule for the surveyor, never digital text or a count.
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


# ── Source provenance (identifiers and event dates) ─────────────────────────
# Recorded on every reading for the surveyor (digital page / OCR-only / how many
# INDEPENDENT documents -- near-identical texts count once) and NEVER used to choose
# a reading: a digital document may be outdated or secondary, copies are one source,
# and which document ROLE is authoritative for a fact is a business rule.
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


# ── OCR reliability: a raster document's own readings, against every other source ──
# Handwriting read by OCR comes back as real words in the wrong order ('Colony Qzorb',
# 'Diesel Human Seavior executive'): a dictionary cannot see it, the other documents can.
# A reading is CORROBORATED when every distinctive word of it (allowing an OCR variant)
# appears in another document or in the case record. A raster document most of whose
# readings nothing corroborates is UNRELIABLE: its unique names and places never print.
_IMAGE_EXT = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".heic", ".gif")
_PLACE_GENERIC = frozenset(
    "colony nagar road street lane marg sector block plot near opposite behind beside district city town "
    "village state area market complex building floor house phase main cross road chowk gali mohalla ward "
    "tehsil post office station limited private company pvt ltd from with that this them they their have "
    "were been will shall which where there here into upon about after before under over also only same "
    "said such being representative insured executive manager senior junior assistant officer engineer "
    "mr mrs ms shri smt kumari self proprietor partner owner director guard watchman supervisor accountant "
    "operator driver security staff employee incharge charge head chief general claims claim department "
    "warehouse godown shop premises factory office store plant site unit located situated "
    "insurance electricity power supply private public india".split())


def _distinct_words(value: Any) -> List[str]:
    """The PROPER-NOUN words of a reading (capitalised or upper case): a place, a person,
    an organisation -- what an OCR misreading invents and another source would repeat."""
    return [w.lower() for w in re.findall(r"\b[A-Z][A-Za-z]{3,}\b", str(value or ""))
            if w.lower() not in _PLACE_GENERIC]


def _word_seen(w: str, pool: set) -> bool:
    if w in pool:
        return True
    return any(abs(len(w) - len(p)) <= 2 and p[:1] == w[:1]
               and difflib.SequenceMatcher(None, w, p).ratio() >= 0.84 for p in pool)


def corroborated(value: Any, pool: set) -> Tuple[bool, List[str]]:
    """(every distinctive word of `value` is in `pool` -- allowing an OCR variant --,
    the words that are not)."""
    miss = [w for w in dict.fromkeys(_distinct_words(value)) if not _word_seen(w, pool)]
    return not miss, miss


def is_raster(doc: str, page_kinds: Optional[Dict[str, Any]] = None) -> bool:
    """An image file, or a document every page of which was read by OCR."""
    return str(doc or "").lower().endswith(_IMAGE_EXT) or ocr_only(doc, page_kinds)


_RELIABILITY_KEYS = ("insured", "place_held_at", "location_of_loss", "held_in_presence_of",
                     "statement_by", "appointed_by", "insurer")


def word_pool(repo: Dict[str, Any], fields: Optional[Dict[str, Any]] = None, exclude: str = "") -> set:
    """Every word another source states: the other documents' extracted values and the
    case record's values."""
    import json as _json
    out: set = set()
    for fn, d in ((repo or {}).get("documents") or {}).items():
        if fn == exclude or not isinstance(d, dict):
            continue
        out |= set(re.findall(r"[a-z]{4,}", _json.dumps(d.get("fields") or {}, ensure_ascii=False).lower()))
    for v in (fields or {}).values():
        if isinstance(v, str) and not v.startswith(("[", "{")):
            out |= set(re.findall(r"[a-z]{4,}", v.lower()))
    return out


def document_reliability(repo: Dict[str, Any], fields: Optional[Dict[str, Any]] = None
                         ) -> Dict[str, Dict[str, Any]]:
    """{raster document: {checked, uncorroborated: [(key, value, words)], reliable}}. A
    document with fewer than two checkable readings keeps the benefit of the doubt."""
    out: Dict[str, Dict[str, Any]] = {}
    kinds = (repo or {}).get("_page_kinds") or {}
    texts: Dict[str, str] = {}
    for d0, _, t0 in claim_passages(repo or {}):
        texts[d0] = texts.get(d0, "") + "\n" + str(t0 or "")
    try:
        _ent = entity_misreadings(repo, fields)
    except Exception:
        _ent = {}
    for fn, d in ((repo or {}).get("documents") or {}).items():
        if not isinstance(d, dict):
            continue
        if str((d.get("fields") or {}).get("transcription_quality") or "").lower() == "garbled":
            # the extraction itself read the transcription as garbled
            out[fn] = {"checked": 0, "uncorroborated": [], "reliable": False, "observations_reliable": False,
                      "uncertain_words": [], "basis": "extraction"}
            continue
        if not is_raster(fn, kinds):
            continue
        pool = word_pool(repo, fields, exclude=fn)
        _ent_words = {str(e["misread"]).lower() for e in _ent.get(fn) or ()}
        checked, bad = 0, []
        # ANCHOR: the case record's own insured name, as this transcription prints it. A
        # word misread beside the rest of that name ('Qzorb Electricity Supply' for
        # 'Qzalpha Electricity Supply') proves the handwriting reading wrong for names.
        mis = _anchor_misreading(texts.get(fn, ""), str((fields or {}).get("insured") or ""))
        for k in _RELIABILITY_KEYS:
            vals = (d.get("fields") or {}).get(k)
            for v in (vals if isinstance(vals, list) else [vals]):
                if not isinstance(v, str) or not _distinct_words(v):
                    continue
                checked += 1
                ok, miss = corroborated(v, pool)
                # a word that is a resolved OCR variant of the canonical entity (entity_misreadings)
                # is ONE field defect, already accounted for: never counted again as the reading's
                # own uncorroborated word (a single misread name must not make the document systemic)
                miss = [w for w in miss if w not in _ent_words]
                ok = not miss
                if not ok:
                    bad.append((k, v, miss))
        # FACT-LEVEL reliability (FIRE-1 real-document correction): a SYSTEMIC failure (most
        # checkable readings uncorroborated) makes the transcription unreliable for names and
        # for observations alike. ONE misread word of the case record's own name is a FIELD
        # defect: that reading (and every reading carrying the misread word) is uncertain --
        # resolved to the better-supported canonical entity where entity_reconcile can, else
        # withheld -- while the document's other facts, its authority and its observations
        # stand. Document role and fact confidence are separate questions.
        systemic = checked >= 2 and len(bad) * 2 >= checked
        uncertain = sorted(({mis[0].lower()} if mis else set())
                           | {str(e["misread"]).lower() for e in _ent.get(fn) or ()})
        out[fn] = {"checked": checked, "uncorroborated": bad,
                   "anchor_misreading": list(mis) if mis else [],
                   "reliable": not systemic,
                   "observations_reliable": not systemic,
                   "uncertain_words": uncertain,
                   "entity_misreadings": _ent.get(fn) or [],
                   "basis": "systemic" if systemic else ("field" if (mis or uncertain) else "ok")}
    return out


_ENTITY_KEYS = {"insured": ("insured", "insured_name"), "insurer": ("insurer",)}
_ENTITY_LABEL_RE = {"insured": re.compile(r"\bname\s+of\s+(?:the\s+)?insured\b|^insured(?:'s)?\s*(?:name)?$", re.I),
                    "insurer": re.compile(r"\bname\s+of\s+(?:the\s+)?insurer\b|^insurer$", re.I)}


def entity_misreadings(repo: Dict[str, Any], fields: Optional[Dict[str, Any]] = None
                       ) -> Dict[str, List[Dict[str, Any]]]:
    """{document: [{entity, misread, canonical, context, canonical_value}]} -- the readings of
    the insured / insurer an OCR transcription states that are one OCR variant of the canonical
    entity the stronger sources agree on (entity_reconcile.resolve: case record > digital
    document > typed > OCR). AMBIGUOUS entities give nothing (fail closed). The anchor
    misreadings of document_reliability are included."""
    from backend.rag import entity_reconcile as EN
    kinds = (repo or {}).get("_page_kinds") or {}
    out: Dict[str, List[Dict[str, Any]]] = {}
    for ent, keys in _ENTITY_KEYS.items():
        cands = []
        for k in keys:
            v = str((fields or {}).get(k) or "").split("\n")[0].strip()
            if v:
                cands.append({"value": v, "source": "case record", "kind": "api"})
                break
        for fn, d in ((repo or {}).get("documents") or {}).items():
            if not isinstance(d, dict):
                continue
            f = d.get("fields") or {}
            vals = [f.get(k) for k in keys] + [v for lab, v in (f.get("key_values") or {}).items()
                                               if isinstance(lab, str) and _ENTITY_LABEL_RE[ent].search(lab.strip())]
            kind = ("digital" if any(x == "digital" for x in (kinds.get(fn) or {}).values())
                    else "ocr" if is_raster(fn, kinds) else "typed")
            for v in vals:
                if isinstance(v, str) and v.strip():
                    cands.append({"value": v.split("\n")[0].strip(), "source": fn, "kind": kind})
        r = EN.resolve(cands)
        if r["status"] != "RESOLVED":
            continue
        canon_tokens = EN.core_tokens(r["canonical"])
        for v in r["variants"]:
            if v.get("source") in (None, "case record"):
                continue
            rec = {"entity": ent, "misread": v["misread"], "canonical": v["canonical_word"],
                   "context": [t for t in canon_tokens if t != v["canonical_word"]],
                   "canonical_value": r["canonical"], "read_as": v["value"]}
            if rec not in out.setdefault(v["source"], []):
                out[v["source"]].append(rec)
    return out


def uncertain_readings(rel: Dict[str, Dict[str, Any]]) -> Dict[str, List[Tuple[str, str]]]:
    """{document: [(misread word, canonical word)]} -- the field-level misreadings of each
    otherwise reliable transcription (document_reliability's anchor misreadings)."""
    out: Dict[str, List[Tuple[str, str]]] = {}
    for fn, r in (rel or {}).items():
        mis = r.get("anchor_misreading") or []
        if len(mis) == 2 and r.get("reliable", True):
            out.setdefault(fn, []).append((str(mis[0]), str(mis[1])))
    return out


def _anchor_misreading(text: str, insured: str) -> Optional[Tuple[str, str]]:
    """(word as read, word expected) when the text prints two consecutive words of the
    insured's name preceded by a DIFFERENT word that shares the expected word's first
    three letters -- an OCR misreading of the name itself; None otherwise."""
    name = re.sub(r"^M/s\.?\s*", "", str(insured or "").split("\n")[0], flags=re.I)
    words = re.findall(r"[A-Za-z]+", name)
    low = str(text or "")
    for i in range(1, len(words) - 1):
        pair = r"\b%s\s+%s\b" % (re.escape(words[i]), re.escape(words[i + 1]))
        for m in re.finditer(r"([A-Za-z]{4,})\s+" + pair, low, re.I):
            seen, want = m.group(1), words[i - 1]
            if seen.lower() != want.lower() and seen[:3].lower() == want[:3].lower():
                return seen, want
    return None


def reliable_reading(repo: Dict[str, Any], fields: Optional[Dict[str, Any]], doc: str, value: Any,
                     reliability: Optional[Dict[str, Dict[str, Any]]] = None) -> Tuple[bool, List[str]]:
    """(may this document's reading print?, the uncorroborated words). A reading of an
    UNRELIABLE raster document prints only when another source corroborates it."""
    rel = (reliability if reliability is not None else document_reliability(repo, fields)).get(doc)
    if not rel:
        return True, []
    if rel["reliable"]:
        # a field-level misread word in an otherwise reliable transcription: that reading
        # prints only when its other words are corroborated (the misread word is resolved
        # by the caller to the canonical entity, never printed as read)
        bad = [w for w in _distinct_words(value) if w in set(rel.get("uncertain_words") or ())]
        return (not bad), bad
    return corroborated(value, word_pool(repo, fields, exclude=doc))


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


_CONTAINER_SHAPE = re.compile(r"[A-Z]{3}[UJZ]\d{7}")


def _container_shape(code: str) -> bool:
    return bool(_CONTAINER_SHAPE.fullmatch(_id_norm(code)))


def _vehicle_valid(code: str) -> bool:
    return bool(_VEHICLE_FORM.fullmatch(re.sub(r"[^A-Z0-9]", "", str(code or "").upper())))


# kind: (context that names the identifier, the reading after it, full format check,
#        shape check -- a reading that fails the SHAPE is malformed, not a rival)
_ID_KINDS = (
    ("container number",
     re.compile(r"\b(?:container|cont(?:ainer)?\.?\s*(?:/\s*job\s*)?no|ctnr|cntr)\b", re.I),
     re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{3,5}[\s\-–.]{0,2}\d{6,7})(?![0-9])"),
     iso6346_valid, _container_shape),
    ("vehicle registration",
     re.compile(r"\b(?:vehicle|truck|trailer|lorry|tanker|reg(?:istration|n)?\.?)\s*(?:no|number)?\b", re.I),
     re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2}[\s\-]?\d{1,2}[\s\-]?[A-Za-z]{0,3}[\s\-]?\d{4})(?![0-9])"),
     _vehicle_valid, _vehicle_valid),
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
        for kind, ctx, tok, _check, _shape in _ID_KINDS:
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
    for kind, _ctx, _tok, check, shape in _ID_KINDS:
        reads = list((found.get(kind) or {}).values())
        clusters: List[List[Dict[str, Any]]] = []
        for r in sorted(reads, key=lambda x: -len(x["docs"])):
            home = next((c for c in clusters if any(
                difflib.SequenceMatcher(None, r["norm"], o["norm"]).ratio() >= 0.7 for o in c)), None)
            (home.append(r) if home is not None else clusters.append([r]))
        for c in clusters:
            for r in c:
                r["valid"] = bool(check(r["norm"]))
                r["well_formed"] = bool(shape(r["norm"]))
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
    if len(good) == 1 and not any(r.get("well_formed") for r in reads if r is not good[0]):
        # every other reading is malformed, provably not the identifier
        rec.update(value=good[0]["norm"], status="CORROBORATED", basis="FORMAT")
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
            win = next(x for x in r["readings"] if x["norm"] == r["value"])
            if bad:
                notes.append("IDENTIFIER_VARIANT_SUPERSEDED: %s read as %s fails its format check - "
                             "%s is stated by %d document(s) and is used" % (
                                 r["kind"], ", ".join("%s (%s)" % (x["value"], ", ".join(x["docs"]))
                                                      for x in bad),
                                 win["value"], len(win["docs"])))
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
    every disputed reading removed, the changes made). Idempotent. Only a FORMAT
    decision settles a reading -- a stored record from an older rule that chose by
    digital text or a count is treated as the conflict it is."""
    t, done = str(text or ""), []
    for r in records or []:
        if len(r.get("readings") or []) < 2:
            continue
        settled = r.get("status") == "CORROBORATED" and r.get("basis") == "FORMAT"
        value = r.get("value") if settled else ""
        for x in r["readings"]:
            if x["norm"] == value:
                continue
            rx = _id_pattern(x["norm"])
            if not rx.search(t):
                continue
            if settled and not x.get("well_formed", x["valid"]):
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
    differently: always DISPUTED, no date stated. Digital text, a count of documents
    and their transport medium are recorded on each reading and decide nothing."""
    return {event: {"readings": rows, "status": "DISPUTED", "value": "", "basis": ""}
            for event, rows in (readings or {}).items() if len(rows) >= 2}


def event_notes(conflicts: Dict[str, Dict[str, Any]]) -> List[str]:
    return ["FACT_CONFLICT: %s date stated as %s - requires confirmation" % (
        _EVENT_NAMES.get(e, e.lower()),
        " / ".join("%s%s (%s)" % (r["date"], (" " + r["time"]) if r.get("time") else "",
                                  ", ".join(r["docs"])) for r in c["readings"]))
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
    from backend.rag.evidence_normalize import money_relation, EQUAL, COMPATIBLE
    _mv = str(value) if re.search(r"(?:Rs|INR|₹|lakh|lac|crore)", str(value), re.I) else "Rs. %s" % value
    for k, v in (fields or {}).items():
        if str((prov.get(k) or {}).get("source") or "") not in ("website_api", "api", "manual"):
            continue
        if amount in _figures(v):
            return None
        # the same amount stated another way ('about 12 lakh' / 'Rs. 12,00,000'): an approximate
        # reading compatible with the case record's figure is stated by another source
        _v = str(v or "").strip()
        if re.fullmatch(r"[\d,]+(?:\.\d+)?", _v):
            _v = "Rs. " + _v
        if _v and money_relation(_mv, _v) in (EQUAL, COMPATIBLE):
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
    assert identifier_readings(_t, _pk)[0]["status"] == "CONFLICT"     # two against one: no count
    _dig = identifier_readings(_t, {"a": {"1": "ocr"}, "b": {"1": "ocr"}, "c": {"1": "digital"}})[0]
    assert _dig["status"] == "CONFLICT" and not _dig["value"]          # digital text decides nothing
    _ck = identifier_readings([("a", 1, "Container No: CSQU3054383"), ("b", 1, "Container No: CSQU3054384")])
    assert _ck[0]["status"] == "CONFLICT"                              # a failed check digit is a rival
    assert event_conflicts({"ARRIVAL": [{"date": "02-09-2026", "docs": ["a", "b"]},
                                        {"date": "08-09-2026", "docs": ["c"]}]})["ARRIVAL"]["status"] == "DISPUTED"
    assert apply_identifiers("container bearing No.- GSQUC 054383, Size 40", recs)[0] == \
        "container bearing No.- CSQU3054383, Size 40"
    print("evidence_reconcile self-check OK")


# ── Material conflicts: surveyor confirmation and the release gate ──────────
# Every disagreement the reconciliation reports is a note in `_fact_conflicts`
# (one tagged, ';'-free line each). A CRITICAL one -- an identifier, a date, a
# rating, the claim number, the insured's identity, the insurer's address, the
# policy type stated differently -- may stay unresolved in a DRAFT, but a report
# is issued FINAL only after each is confirmed by the surveyor or explicitly
# acknowledged. A difference a rule the note itself states already settles (the
# case record's reference is used; a malformed OCR reading superseded by the one
# valid reading) is reported and never blocks.
CONFIRMATIONS_KEY = "_conflict_confirmations"
_CRITICAL_TAGS = ("FACT_CONFLICT", "IDENTIFIER_CONFLICT", "SPEC_CONFLICT", "CLAIM_NO_CONFLICT",
                  "INSURED_IDENTITY_CONFLICT", "INSURER_ADDRESS_CONFLICT", "POLICY_TYPE_CONFLICT")
_SETTLED = re.compile(r"\bis used\b|\bsuperseded\b", re.I)
# How the surveyor established the value. Typing a value into a field is none of
# these: a field edit prints what the surveyor wrote, it never settles a conflict.
CONFIRMATION_BASES = {
    "PHYSICAL_VERIFICATION": "verified physically at the survey",
    "ORIGINAL_DOCUMENT_SIGHTED": "the original document was sighted",
    "WRITTEN_CONFIRMATION": "written confirmation received",
    "ACKNOWLEDGED_UNRESOLVED": "acknowledged as unresolved - the report states the readings",
}


def conflict_id(note: str) -> str:
    """The id of ONE conflict as reported: a note whose readings change is a new
    conflict, and a confirmation of the old readings never carries over."""
    import hashlib
    return hashlib.sha256(re.sub(r"\s+", " ", str(note or "")).strip().encode("utf-8")).hexdigest()[:16]


def material_conflicts(fields: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{id, tag, note, critical}] -- every reconciliation note, in order."""
    out, seen = [], set()
    for n in str((fields or {}).get("_fact_conflicts") or "").split(";"):
        n = n.strip()
        m = re.match(r"^([A-Z][A-Z_]+):", n)
        if not m or n in seen:
            continue
        seen.add(n)
        tag = m.group(1)
        out.append({"id": conflict_id(n), "tag": tag, "note": n,
                    "critical": tag in _CRITICAL_TAGS and not _SETTLED.search(n)})
    return out


def _confirmation_error(rec: Dict[str, Any], current: Dict[str, Dict[str, Any]]) -> str:
    if not isinstance(rec, dict):
        return "not a record"
    conflict = current.get(str(rec.get("conflict_id") or ""))
    if not conflict:
        return "names no current conflict (its readings changed or it was resolved)"
    if str(rec.get("readings") or "").strip() and re.sub(r"\s+", " ", str(rec["readings"])).strip() \
            != re.sub(r"\s+", " ", conflict["note"]).strip():
        return "was made against different readings"
    basis = str(rec.get("basis") or "")
    if basis not in CONFIRMATION_BASES:
        return "states no confirmation basis"
    if basis != "ACKNOWLEDGED_UNRESOLVED" and not str(rec.get("confirmed_value") or "").strip():
        return "states no confirmed value"
    if not str(rec.get("confirmed_by") or "").strip() or not str(rec.get("confirmed_at") or "").strip():
        return "is not attributed (who, when)"
    return ""


def confirmation_status(fields: Dict[str, Any], confirmations: Any = None,
                        review: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The release gate's view: every conflict with its confirmation (or why a
    record does not count), and the critical ones still open. A confirmation is
    the surveyor's attributed record -- value, basis, who, when -- of ONE current
    conflict; it never rewrites a reading and never becomes a document's value.

    `review` (release_items' narrative / edit-review items, Fire ILA): the SAME records
    resolve them (resolution_error); `review` comes back with each item's record and
    `unresolved_review` lists the CRITICAL / MAJOR ones still open."""
    import json
    recs = confirmations if confirmations is not None else (fields or {}).get(CONFIRMATIONS_KEY)
    if isinstance(recs, str):
        try:
            recs = json.loads(recs or "[]")
        except ValueError:
            recs = []
    recs = recs if isinstance(recs, list) else []
    conflicts = material_conflicts(fields)
    current = {c["id"]: c for c in conflicts}
    items = {str(i.get("id")): i for i in review or () if isinstance(i, dict) and i.get("id")}
    valid, rejected = {}, []
    for rec in recs:
        rid = str((rec or {}).get("conflict_id") or "") if isinstance(rec, dict) else ""
        if rid in items and items[rid].get("resolution") != "confirmation":
            why = "names an item no record resolves (a statement is approved in the statement review)"
        elif rid in items and rid not in current:
            why = resolution_error(rec, items[rid])
        else:
            why = _confirmation_error(rec, current)
        if why:
            rejected.append({"conflict_id": rid or None,
                             "reason": ("the resolution " if rid in items else "the confirmation ") + why})
        else:
            valid[rec["conflict_id"]] = {k: rec.get(k) for k in (
                "conflict_id", "confirmed_value", "basis", "basis_note", "confirmed_by", "confirmed_at")}
    for c in conflicts:
        c["confirmation"] = valid.get(c["id"])
    open_ = [c for c in conflicts if c["critical"] and not c["confirmation"]]
    out_review = []
    for i in items.values():
        rec = valid.get(str(i["id"]))
        blocking = i.get("severity") in (CRITICAL, MAJOR) and i.get("resolution") == "confirmation"
        out_review.append(dict(i, record=rec, status=(
            "statement_review" if i.get("resolution") == "statement_review" else
            "resolved" if rec else "open" if blocking else "info")))
    unresolved = [i for i in out_review if i["status"] == "open"]
    return {"conflicts": conflicts, "unconfirmed_critical": open_, "rejected": rejected,
            "review": out_review, "unresolved_review": unresolved,
            "state": "FINAL_READY" if not (open_ or unresolved) else "DRAFT_ONLY"}


# ── The release review: every item a FINAL issue waits on, ONE gate ─────────
# Besides the documents' material conflicts (above), a Fire ILA's report AS COMPOSED
# carries the narrative consistency findings (fire_evidence.check) and the review of the
# surveyor's own narrative text (narrative_guard.review_edits). Each is an item with a
# stable id, a SEVERITY and a resolution path:
#   CRITICAL  blocks a FINAL issue until the text is corrected (the finding then no longer
#             exists) or the surveyor records the evidence that supports it -- an
#             attributed, evidence-linked record; 'the text stands' never resolves it
#   MAJOR     blocks a FINAL issue until the surveyor's documented review (any basis,
#             'reviewed - the text stands as written' included)
#   MINOR     never blocks: presentation, corrected by the deterministic layer
# The record is the SAME attributed record as a conflict confirmation (CONFIRMATIONS_KEY:
# id, readings, basis, basis_note, who, when). An item's id hashes its code, section,
# exact text and values AND the evidence revision it was found on (the case's
# source_revision and the narrative asset): a changed sentence, changed evidence or a
# new narrative is a new item, and a record made against the old one no longer counts.
# Opening, saving or autosaving the Builder never writes a record.
CRITICAL, MAJOR, MINOR = "critical", "major", "minor"
FINDING_BASES = {
    "PHYSICAL_VERIFICATION": "verified physically at the survey",
    "ORIGINAL_DOCUMENT_SIGHTED": "the original document was sighted",
    "WRITTEN_CONFIRMATION": "written confirmation received",
    "EVIDENCE_LOCATED": "the supporting evidence is on record (document and page in the note)",
    "REVIEWED_NOT_MATERIAL": "reviewed - not material to this loss (the reason in the note)",
    "ACKNOWLEDGED_AS_WRITTEN": "reviewed - the text stands as written",
}
_CRITICAL_BASES = frozenset(FINDING_BASES) - {"ACKNOWLEDGED_AS_WRITTEN"}


def review_revision(fields: Dict[str, Any]) -> str:
    """What a narrative item is found ON: the case's evidence revision and the narrative
    asset (rules version : report type). Either changing re-opens every item."""
    f = fields or {}
    return "%s|%s" % (str(f.get("source_revision") or ""), str(f.get("narrative_asset") or ""))


def finding_id(item: Dict[str, Any], revision: str = "") -> str:
    """The stable id of ONE narrative item on ONE evidence revision. The sentence is read
    by its words and figures only (letters + digits, lower case): a presentation pass
    (spacing, casing, the date / money / unit format) is the same item -- the Builder's
    record still counts at generation -- while a changed word or figure is a new one."""
    import hashlib
    norm = lambda s: re.sub(r"[^a-z0-9]+", "", str(s or "").lower())
    basis = "|".join(["finding", norm(item.get("code")), norm(item.get("section")),
                      norm(item.get("text") or item.get("detail") or item.get("note")),
                      "||".join(sorted(norm(v) for v in item.get("values") or [])),
                      str(item.get("scope") or ""), revision])
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


def release_items(fields: Dict[str, Any], findings: Optional[Sequence[Dict[str, Any]]] = None,
                  edit_review: Optional[Sequence[Dict[str, Any]]] = None,
                  statement_blockers: Optional[Sequence[Dict[str, Any]]] = None,
                  stale_edits: Optional[Sequence[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """[{id, kind, code, severity, category, section, note, text, values, evidence, action,
    resolution}] -- the narrative findings, the surveyor-edit review items, the surveyor's
    edits made against EARLIER evidence (`stale_edits`: report.stale_edit_review) and (for
    the view; the statement gate decides them) the statement blockers. Pure."""
    import json
    if findings is None:
        try:
            findings = json.loads((fields or {}).get("_narrative_consistency") or "[]")
        except (TypeError, ValueError):
            findings = []
    rev = review_revision(fields)
    out: List[Dict[str, Any]] = []
    for f in findings or []:
        if not isinstance(f, dict) or not f.get("code"):
            continue
        sev = str(f.get("severity") or MAJOR)
        out.append({"id": finding_id(f, rev), "kind": "narrative", "code": f["code"], "severity": sev,
                    "category": str(f.get("category") or "Narrative consistency"),
                    "section": str(f.get("section") or ""), "note": str(f.get("detail") or ""),
                    "text": str(f.get("text") or ""), "values": list(f.get("values") or []),
                    "evidence": list(f.get("evidence") or []), "action": str(f.get("action") or ""),
                    "resolution": "confirmation" if sev in (CRITICAL, MAJOR) else "none"})
    # the surveyor's own text: ONE review item per section, naming every flagged sentence with
    # its reason (the id binds them all: a changed sentence re-opens the section's review)
    by_sec: Dict[str, List[Dict[str, Any]]] = {}
    for r in edit_review or []:
        if isinstance(r, dict) and r.get("text"):
            by_sec.setdefault(str(r.get("section") or ""), []).append(r)
    for sec, rs in by_sec.items():
        sents = [re.sub(r"[;\s]+", " ", str(r.get("text") or ""))[:140] for r in rs]
        it = {"code": "NARRATIVE_EDIT_REVIEW", "section": sec, "text": " | ".join(sents),
              "values": ["%s: %s" % (str(r.get("reason") or "").replace(";", ","), s) for r, s in zip(rs, sents)]}
        out.append(dict(it, id=finding_id(it, rev), kind="edit_review", severity=MAJOR,
                        category="Surveyor-entered text", note="%d sentence(s) of your own text in %s state what "
                        "the evidence check could not support" % (len(rs), sec),
                        evidence=[], resolution="confirmation",
                        action="Your own text prints as typed: confirm the evidence for each sentence, or revise it."))
    # an edit the surveyor made while the case held other documents: it prints as typed, and
    # the new evidence is checked against it by the surveyor before a FINAL issue (the id binds
    # the field, its text and the CURRENT evidence revision: further new evidence re-opens it)
    for e in stale_edits or []:
        if not isinstance(e, dict) or not e.get("key"):
            continue
        it = {"code": "MANUAL_EDIT_EVIDENCE_CHANGED", "section": str(e["key"]),
              "text": re.sub(r"\s+", " ", str(e.get("value") or ""))[:300]}
        out.append(dict(it, id=finding_id(it, rev), kind="stale_edit", severity=MAJOR,
                        category="Surveyor edit and new evidence",
                        note="%s was edited%s against earlier evidence; the case's documents changed since"
                             % (str(e.get("label") or e["key"]), (" on " + str(e["edited_at"]))
                                if e.get("edited_at") else ""),
                        values=[], evidence=[], resolution="confirmation",
                        action="Your edit prints as typed: check it against the new documents, then revise it or "
                               "record that it stands."))
    for b in statement_blockers or []:
        if isinstance(b, dict) and b.get("code"):
            out.append({"id": "statement:%s:%s" % (b["code"], finding_id({"text": b.get("detail")})[:8]),
                        "kind": "statement", "code": str(b["code"]), "severity": CRITICAL,
                        "category": "Witness statement", "section": "statement",
                        "note": str(b.get("detail") or ""), "text": "", "values": [], "evidence": [],
                        "action": "Complete the statement review in the Statement panel.",
                        "resolution": "statement_review"})
    seen, uniq = set(), []
    for i in out:
        if i["id"] not in seen:
            seen.add(i["id"])
            uniq.append(i)
    return uniq


def resolution_error(rec: Any, item: Dict[str, Any]) -> str:
    """Why a record does not resolve a narrative / edit-review item ('' when it does)."""
    if not isinstance(rec, dict):
        return "is not a record"
    # (the id already binds the record to this item's code, section, words, figures and
    # evidence revision -- a record of another item never names this id)
    basis = str(rec.get("basis") or "")
    if basis not in FINDING_BASES:
        return "states no review basis"
    if item.get("severity") == CRITICAL and basis not in _CRITICAL_BASES:
        return "only acknowledges a CRITICAL finding - correct the text or record the evidence for it"
    if basis != "ACKNOWLEDGED_AS_WRITTEN" and not str(rec.get("basis_note") or "").strip():
        return "names no evidence (document and page, or the reason) in its note"
    if not str(rec.get("confirmed_by") or "").strip() or not str(rec.get("confirmed_at") or "").strip():
        return "is not attributed (who, when)"
    return ""
