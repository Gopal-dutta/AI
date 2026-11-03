"""Fire ILA: CONSTRUCTION and NEWSPAPER CUTTING / POLICE REPORT -- the two evidence-led
sections a model writes from LOCATED evidence. Deterministic, zero AI, idempotent.

  evidence_pack   the passages of EVERY active document (a policy only on its schedule pages,
                  never its standard wording) that carry a construction, media or police signal,
                  each with its document, page and kind -- built by doc_repo on every build (a
                  cached document included, so nothing is re-billed); a repo built before it
                  falls back to the claim documents of the narrative bundle (pack_from_bundle).
  parse_reply     the section's STRICT JSON answer: located facts / records + its paragraphs.
  ground          a fact stands only on its own quote, found word for word in the document it
                  names (on the page it names); anything else is kept for the surveyor, flagged,
                  never used.
  findings        construction readings that disagree (documentary vs our survey, or two
                  documents) and a media / police record dating the incident off the date of loss:
                  release-review items, never resolved here.

A file name is never evidence of what a document is: a passage is found by its CONTENT. The
prose itself is checked by narrative_guard (the section rules there) against these passages."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

VERSION = "fs1"
CONSTRUCTION_KEY = "fire_construction"
NEWS_KEY = "fire_newspaper_police_report"
# the Fire ILA's two sections (its findings / guard rules / Builder are keyed on these only)
SECTION_KEYS = (CONSTRUCTION_KEY, NEWS_KEY)
# Bajaj General Fire FSR: WATER LEVEL INSIDE THE PREMISES, the same located-evidence pattern
# (passages by content -> one strict-JSON call -> each fact grounded on its own quote). Never
# an ILA section: SECTION_KEYS is unchanged.
WATER_KEY = "fsr_water_level"
FACTS_KEY = {CONSTRUCTION_KEY: "fire_construction_facts", NEWS_KEY: "fire_newspaper_police_facts",
             WATER_KEY: "fsr_water_level_facts"}
TITLES = {CONSTRUCTION_KEY: "CONSTRUCTION", NEWS_KEY: "NEWSPAPER CUTTING / POLICE REPORT",
          WATER_KEY: "WATER LEVEL INSIDE THE PREMISES"}
PACK_KEY = "_fire_section_evidence"
TOPICS = {CONSTRUCTION_KEY: ("construction",), NEWS_KEY: ("media", "police"), WATER_KEY: ("water",)}
# the section record's states (FACTS_KEY): written / no evidence located / the provider did not
# complete it / its answer was not the asked object
OK, NO_EVIDENCE, FAILED, UNPARSED, UNGROUNDED = "ok", "no_evidence", "generation_failed", "unparsed", "ungrounded"
OUR_SURVEY, POLICY_SCHEDULE, CLAIM_DOC = "our survey record", "policy schedule", "claim document"

# ── Signals: a passage is construction / media / police evidence by its CONTENT ──
_CONSTRUCTION_RE = re.compile(
    r"\b[BLG]\s*\+\s*\d\b|\bG\s*\+\s*(?:\d|[IVX]{1,3})\b|\bground\s*\+\s*\w+|"
    r"\b(?:single|double|one|two|three|four|five|\d{1,2})[\s-]*(?:stor(?:e)?y|stor(?:e)?ys|storeys|stories|storied)\b|"
    r"\bmulti[\s-]?stor\w*|"
    r"\b(?:built[\s-]*up|covered|plinth|carpet|plot|land|constructed|floor[\s-]*wise)\s+area\b|"
    r"\b\d[\d,]*(?:\.\d+)?\s*(?:sq\.?\s*(?:ft|feet|m|mt|mtr|mtrs|metres?|meters?|yds?|yards?)\b\.?|"
    r"square\s+(?:feet|foot|metres?|meters?|yards?)\b|sqm\b|sqft\b|sft\b|m2\b|ft2\b)|"
    r"\bR\.?\s?C\.?\s?C\.?(?![a-z])|reinforced\s+(?:cement\s+)?concrete|"
    r"\b(?:pucca|pukka|pakka|kutcha|kachcha|kuchha|semi[\s-]?pucca)\b|"
    r"\b(?:G\.?\s?I\.?|A\.?\s?C\.?|asbestos|tin|metal(?:lic)?|polycarbonate|fib(?:re|er)|FRP|PUF|profile|"
    r"aluminium|aluminum|corrugated|galvani[sz]ed)\s+(?:roof(?:ing)?\s+)?sheet(?:s|ing)?\b|"
    r"\bsheet(?:ed)?\s+roof\w*|\broof(?:ing)?\s*(?:type|material)?\s*[:\-]|\bshed[\s-]type\b|"
    r"\b(?:steel|M\.?\s?S\.?|PEB|pre[\s-]?engineered)\s+(?:structure|frame|framework|building|shed|truss\w*|columns?)\b|"
    r"\bstructural\s+(?:steel|frame\w*)|\btruss(?:es)?\b|\bbrick\s*(?:wall|masonry|work)\w*|\bload[\s-]bearing\b|"
    r"\bcolumns?\s+and\s+beams?\b|\bconstruction\s*(?:class|type)?\s*[:\-]|\b(?:class|type|nature)\s+of\s+construction\b|"
    r"\bconstruction\s+of\s+the\s+(?:building|premises|shed|structure)\b|\btemporary\s+(?:shed|structure)s?\b|"
    r"\bmezzanine\b|\bbasement\b|पक्का|कच्चा|मंजिल", re.I)
_MEDIA_RE = re.compile(
    r"\bnews\s*paper\w*|\bnews\s+(?:item|report|clipping|article|cutting|portal|channel)s?\b|"
    r"\b(?:paper|press|news)\s+(?:cutting|clipping)s?\b|\bclippings?\b|\bpublished\s+(?:in|by|on)\b|"
    r"\b(?:e-?paper|online\s+news|electronic\s+media|print\s+media|media\s+report)\b|\breporter\b|"
    r"\bdainik\b|\bsamachar\b|\bakhbar\b|अखबार|समाचार", re.I)
_POLICE_RE = re.compile(
    r"\bF\.?\s?I\.?\s?R\.?(?![a-z])|\bfirst\s+information\s+report|\bpolice\b|\bthana\b|\bN\.?C\.?R\.?\b|"
    r"\bnon[\s-]?cogni[sz]able|\bG\.?\s?D\.?\s+(?:entry|no)\b|\bgeneral\s+diary|\bdaily\s+diary|"
    r"\bD\.?\s?D\.?\s+(?:entry|no)\b|\be[\s-]?complaint|\binvestigating\s+officer|\bpanch[a]?nama\b|"
    r"थाना|पुलिस|प्राथमिकी", re.I)
# Water inside the premises: a level / height / depth / mark, inundation, water entering or
# standing. 'water' alone (a fire tender, water used to douse a fire) is no signal.
_WATER_RE = re.compile(
    r"\bwater\s*(?:level|height|depth|marks?|markings|line|stains?)\b|"
    r"\b(?:flood|rain|storm|sea|river|drain(?:age)?)\s*water\b|\binundat\w*|\bsubmerg\w*|"
    r"\bwater[\s-]*logg\w*|\bingress\s+of\s+water\b|"
    r"\bwater\s+(?:had\s+|has\s+|was\s+|were\s+)?(?:entered|ingress\w*|accumulat\w*|stagnat\w*|rose|risen|"
    r"collected|flowed|seeped|penetrat\w*|came\s+(?:in|inside))\b|"
    r"\b(?:knee|waist|ankle|chest)[\s-]*(?:deep|high|level)\b|"
    r"\b\d+(?:\.\d+)?\s*(?:ft|feet|foot|inch(?:es)?|cm|mm|mtrs?|metres?|meters?)\.?\s+(?:of\s+)?"
    r"(?:flood\s*|rain\s*)?water\b|पानी|जलभराव|जल\s*स्तर", re.I)
_SIGNALS = {"construction": _CONSTRUCTION_RE, "media": _MEDIA_RE, "police": _POLICE_RE, "water": _WATER_RE}
# A policy's wording on flood / inundation is product wording, never the premises' water level.
_NOT_FROM_POLICY = ("water",)
# A policy's own STANDARD WORDING is not the schedule (policy_particulars._schedule_page_texts):
# its generic 'kutcha construction' warranty or 'buildings under construction' exclusion is
# product wording, never a description of THIS insured's premises.
_POLICY_TYPES = ("POLICY", "ENDORSEMENT")
_SURVEY_TYPES = ("JIR", "MOM")
_WIN = 260                      # characters kept on each side of a signal
_DOC_CAP, _TOPIC_CAP = 7000, 18000   # ponytail: char caps per document / topic; raise if a case needs more


def _clean(t: str) -> str:
    t = re.sub(r"<br\s*/?>", "\n", str(t or ""), flags=re.I)
    t = re.sub(r"</t[dh]>\s*<t[dh][^>]*>", " : ", t, flags=re.I)
    t = re.sub(r"\[/?TABLE\]|<[^>]+>", " ", t).replace("&amp;", "&")
    return re.sub(r"[ \t]+", " ", t)


def _windows(text: str, rx: "re.Pattern") -> List[str]:
    """The passages of `text` around each signal, merged where they overlap, each cut at a
    line / sentence boundary near its edge -- never mid-word."""
    spans: List[List[int]] = []
    for m in rx.finditer(text):
        a, b = max(0, m.start() - _WIN), min(len(text), m.end() + _WIN)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    out = []
    for a, b in spans:
        if a:
            cut = max(text.rfind("\n", a, a + 120), text.rfind(". ", a, a + 120))
            a = cut + 1 if cut >= a else (text.find(" ", a) + 1 or a)
        if b < len(text):
            cut = text.find("\n", b - 120, b)
            b = cut if cut > 0 else (text.rfind(" ", a, b) if text.rfind(" ", a, b) > a else b)
        w = re.sub(r"\s*\n\s*", "\n", text[a:b]).strip()
        if w:
            out.append(w)
    return out


def _kind(doc_type: str, text: str = "") -> str:
    from backend.rag.narrative_guard import _records_our_verification
    t = str(doc_type or "").upper()
    if t in _SURVEY_TYPES or _records_our_verification(text):
        return OUR_SURVEY
    return POLICY_SCHEDULE if t in _POLICY_TYPES else CLAIM_DOC


def evidence_pack(pages: Dict[str, Sequence[Tuple[Any, str]]], doc_types: Dict[str, str],
                  labels: Optional[Dict[str, str]] = None, source: str = "repo") -> Dict[str, Any]:
    """{version, source, construction | media | police: [{document, page, kind, label, text}],
    documents, truncated}. `pages`: {document: [(page, text), ...]} of every active document."""
    from backend.rag.policy_particulars import _schedule_page_texts
    out: Dict[str, Any] = {"version": VERSION, "source": source, "truncated": []}
    for topic, rx in _SIGNALS.items():
        rows, used = [], 0
        # our survey records first, then the policy schedule, then the claim documents: the
        # order a reader looks for them in (a cap never drops a survey record's passage)
        order = sorted(pages, key=lambda d: (_kind(doc_types.get(d, ""), " ".join(
            str(t) for _, t in pages[d])) != OUR_SURVEY, str(doc_types.get(d, "")).upper() not in _POLICY_TYPES, d))
        for d in order:
            dt = str(doc_types.get(d, "")).upper()
            if dt in _POLICY_TYPES and topic in _NOT_FROM_POLICY:
                continue
            pp = [(p, _clean(t)) for p, t in pages[d] if str(t or "").strip()]
            if dt in _POLICY_TYPES:
                pp = _schedule_page_texts(pp)
            kind = _kind(dt, " ".join(t for _, t in pp))
            per_doc = 0
            for p, t in pp:
                for w in _windows(t, rx):
                    if per_doc + len(w) > _DOC_CAP or used + len(w) > _TOPIC_CAP:
                        if d not in out["truncated"]:
                            out["truncated"].append(d)
                        continue
                    if any(w == r["text"] for r in rows):
                        continue
                    rows.append({"document": d, "page": p, "kind": kind,
                                 "label": (labels or {}).get(d, ""), "text": w})
                    per_doc += len(w)
                    used += len(w)
        out[topic] = rows
    out["documents"] = sorted({r["document"] for t in _SIGNALS for r in out[t]})
    return out


def pack_from_bundle(bundle: str, doc_types: Dict[str, str], exclude: Iterable[str] = (),
                     labels: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """The pack of a repo built before it existed: the narrative bundle's CLAIM documents
    only (the policy schedule is read again on the next build -- the explicit Re-Extract)."""
    from backend.rag.narrative_guard import passages_from_bundle
    pages: Dict[str, List[Tuple[Any, str]]] = {}
    for d, p, t in passages_from_bundle(bundle or "", exclude):
        pages.setdefault(d, []).append((p, t))
    return evidence_pack(pages, doc_types, labels, source="bundle")


def pack_of(repo: Dict[str, Any]) -> Dict[str, Any]:
    """The case's section evidence: the one build_repo stored, else (a repo built before it)
    the narrative bundle's claim documents. The same answer at generation and on every read."""
    p = (repo or {}).get(PACK_KEY)
    if isinstance(p, dict) and p.get("version") and all(t in p for t in _SIGNALS):
        return p
    try:
        from backend.rag.repo_fill import _schedule_docs
        from backend.rag.evidence_reconcile import doc_label
        dt = {n: str((d or {}).get("doc_type") or "") for n, d in ((repo or {}).get("documents") or {}).items()
              if isinstance(d, dict)}
        fb = pack_from_bundle(str((repo or {}).get("_cache_bundle") or ""), dt, _schedule_docs(repo or {}),
                              {n: doc_label(repo, n) for n in dt})
    except Exception:
        fb = {"version": VERSION, "source": "none"}
    if not (isinstance(p, dict) and p.get("version")):
        return fb
    # a pack stored before a topic existed (the FSR's water level): that topic alone is read
    # from the narrative bundle's claim documents; the stored topics are never replaced
    return dict(p, **{t: fb.get(t) or [] for t in _SIGNALS if t not in p})


def passages(pack: Optional[Dict[str, Any]], key: str) -> List[Tuple[str, Any, str]]:
    """(document, page, text) of the section's evidence passages."""
    out = []
    for topic in TOPICS.get(key, ()):
        out += [(r["document"], r.get("page"), r["text"]) for r in (pack or {}).get(topic) or []
                if isinstance(r, dict) and r.get("document") and r.get("text")]
    return out


def has_evidence(pack: Optional[Dict[str, Any]], key: str) -> bool:
    return bool(passages(pack, key))


def render_pack(pack: Optional[Dict[str, Any]], key: str) -> str:
    """The section's evidence passages for its prompt, each under its document, page and kind."""
    lines = []
    for topic in TOPICS.get(key, ()):
        rows = [r for r in (pack or {}).get(topic) or [] if isinstance(r, dict)]
        if not rows:
            continue
        lines.append("%s EVIDENCE (passages located in the documents by their content; %s):" % (
            topic.upper(), "every active document incl. the policy schedule" if (pack or {}).get("source") == "repo"
            else "the claim documents"))
        for i, r in enumerate(rows, 1):
            lines.append("[%s%d] Document: %s | page %s | %s%s\n%s" % (
                topic[0].upper(), i, r["document"], r.get("page") if r.get("page") is not None else "-",
                r.get("kind") or CLAIM_DOC, (" (%s)" % r["label"]) if r.get("label") else "", r["text"]))
    return ("\n" + "\n".join(lines) + "\n") if lines else ""


# ── The section's answer ────────────────────────────────────────────────────
_ITEMS = {CONSTRUCTION_KEY: "facts", NEWS_KEY: "records", WATER_KEY: "facts"}
_CONSTRUCTION_FIELDS = ("attribute", "value", "basis", "status", "document", "page", "quote")
# WATER: the level as the source states it, where, when, and on what footing (measured /
# estimated / reported / water marks seen) -- never a depth read off a photograph
_WATER_FIELDS = ("value", "unit", "location", "area", "basis", "reported_by", "date", "time", "status",
                 "document", "page", "quote")
_NEWS_FIELDS = ("type", "document", "page", "quote", "embedded", "publication", "medium", "headline",
                "published_date", "record_type", "reference_no", "police_station", "complaint_date",
                "registration_date", "complainant", "investigation_status", "reported_incident_date",
                "reported_incident_time", "reported_location", "incident_description", "property_described",
                "insured_premises_named")


def parse_reply(text: str, key: str) -> Optional[Dict[str, Any]]:
    """{items, paragraphs} from the section's STRICT JSON answer, or None when the answer is
    not the asked object (a parser failure: nothing of it enters the report)."""
    t = re.sub(r"```[a-z]*\s*|```\s*$", "", str(text or "")).strip()
    m = re.search(r"\{.*\}", t, re.S)
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        return None
    if not isinstance(d, dict) or not isinstance(d.get(_ITEMS[key], []), list) \
            or not isinstance(d.get("paragraphs", []), list):
        return None
    s = lambda v: re.sub(r"[ \t]+", " ", str(v if v is not None else "")).strip()
    fields = {CONSTRUCTION_KEY: _CONSTRUCTION_FIELDS, WATER_KEY: _WATER_FIELDS}.get(key, _NEWS_FIELDS)
    items = []
    for x in d.get(_ITEMS[key]) or []:
        if isinstance(x, dict):
            items.append({f: (x.get(f) if f == "page" else s(x.get(f))) for f in fields})
    paras = [s(p) for p in d.get("paragraphs") or [] if isinstance(p, (str, int, float)) and s(p)]
    return {"items": items, "paragraphs": paras}


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9ऀ-ॿ]+", " ", str(s or "").lower()).strip()


def _page(v: Any) -> Optional[int]:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _figures(text: Any) -> Tuple[set, set]:
    """(figures, dates) a text states: a date in any written form is one fact (dates_in),
    never its day / month digits as figures of their own."""
    from backend.rag.narrative_guard import _DATE_RE, claim_figures, dates_in
    t = str(text or "")
    return claim_figures(_DATE_RE.sub(" ", t)), set(dates_in(t))


_NOT_VALUES = ("document", "page", "quote", "basis", "status", "type", "embedded", "medium", "attribute",
               "insured_premises_named", "record_type", "reported_by", "unit")


def ground(items: List[Dict[str, Any]], pool: Sequence[Tuple[str, Any, str]]) -> List[Dict[str, Any]]:
    """Each item with `grounded` and `grounding`: its quote found word for word (spacing,
    case and punctuation aside) in the document it names, on the page it names (a page not
    named: any page of it), and every figure / date of its values printed on that page. A
    quote on another page is GROUNDING_PAGE_MISMATCH, never repaired; nothing is invented."""
    by_doc: Dict[str, List[Tuple[Optional[int], str, str]]] = {}
    for d, p, t in pool:
        by_doc.setdefault(str(d), []).append((_page(p), _norm(t), str(t or "")))
    out = []
    for it in items:
        it = dict(it)
        q, doc, pg = _norm(it.get("quote")), str(it.get("document") or ""), _page(it.get("page"))
        vf, vd = _figures(" ".join(str(v) for k, v in it.items() if k not in _NOT_VALUES))
        why = ""
        if len(q) < 4:
            why = "QUOTE_MISSING"
        elif doc not in by_doc:
            why = "DOCUMENT_UNKNOWN"
        else:
            hits = [(p, raw) for p, t, raw in by_doc[doc] if q in t]
            pages = [p for p, _ in hits]
            if not hits:
                why = "QUOTE_NOT_FOUND"
            elif pg is not None and pg not in pages and any(p is not None for p in pages):
                why = "GROUNDING_PAGE_MISMATCH"
            else:
                at = pg if pg in pages else pages[0]
                pf, pd = _figures("\n".join(raw for p, t, raw in by_doc[doc] if p == at or p is None and q in t))
                if not (vf <= pf and vd <= pd):
                    why = "VALUE_NOT_ON_PAGE"
                else:
                    it["found_page"] = at
        it["grounded"], it["grounding"] = (not why), (why or "GROUNDED")
        out.append(it)
    return out


def record(key: str, status: str, items: Sequence[Dict[str, Any]] = (), pack: Optional[Dict[str, Any]] = None,
           detail: str = "") -> str:
    """The section's FACTS_KEY value (JSON): what the section was written from, never printed."""
    rows = [r for t in TOPICS.get(key, ()) for r in (pack or {}).get(t) or [] if isinstance(r, dict)]
    return json.dumps({"version": VERSION, "status": status, "detail": detail, _ITEMS[key]: list(items),
                       "pack": {"source": (pack or {}).get("source", ""), "passages": len(rows),
                                "documents": sorted({r["document"] for r in rows}),
                                "truncated": list((pack or {}).get("truncated") or [])}},
                      ensure_ascii=False)


def load(raw: Any) -> Dict[str, Any]:
    try:
        d = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


# ── Release-review findings over the stored records (read time, zero AI) ────────
_FLOOR_SIG_RE = re.compile(r"\b(?:(B)\s*\+\s*)?G\s*\+\s*(\d)\b|\b(single|one|two|three|four|five|\d)[\s-]*"
                           r"(?:stor(?:e)?(?:y|ys|ies|eys|ied)|floors?)\b", re.I)
_WORDS = {"single": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_MATERIAL = {"rcc": r"\bR\.?\s?C\.?\s?C\.?(?![a-z])|reinforced", "steel": r"\bsteel|\bM\.?\s?S\.?\b|\bPEB\b|pre[\s-]?engineered",
             "masonry": r"\bbrick|\bmasonry|load[\s-]bearing", "sheet": r"\bsheet", "timber": r"\btimber|\bwooden|\bbamboo",
             "tiles": r"\btiles?\b", "thatch": r"\bthatch"}
_AREA_UNIT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(sq\.?\s*(?:ft|feet)|square\s+f(?:ee|oo)t|sqft|sft|ft2|"
                           r"sq\.?\s*(?:m|mt|mtr|mtrs|metres?|meters?)|square\s+met(?:er|re)s?|sqm|m2|"
                           r"sq\.?\s*(?:yds?|yards?)|square\s+yards?|acres?|hectares?)", re.I)


def _floors(v: str) -> Optional[int]:
    """Total floors a floor notation states ('B+G+1' -> 3, 'two storied' -> 2), else None."""
    m = _FLOOR_SIG_RE.search(str(v or ""))
    if not m:
        return None
    if m.group(2):
        return (1 if m.group(1) else 0) + 1 + int(m.group(2))
    w = m.group(3).lower()
    return _WORDS.get(w) or (int(w) if w.isdigit() else None)


def _unit(u: str) -> str:
    u = u.lower()
    return ("sqft" if re.search(r"f(?:ee|oo)?t|sft", u) else "sqyd" if "y" in u else "acre" if "acre" in u
            else "ha" if "hect" in u else "sqm")


def _areas(v: str) -> set:
    return {(float(m.group(1).replace(",", "")), _unit(m.group(2))) for m in _AREA_UNIT_RE.finditer(str(v or ""))}


def _materials(v: str) -> set:
    return {k for k, rx in _MATERIAL.items() if re.search(rx, str(v or ""), re.I)}


def _cfinding(code: str, detail: str, values: List[str], evidence: List[Dict[str, Any]]) -> Dict[str, Any]:
    from backend.rag import fire_evidence as FE
    return {"check": 16, "code": code, "section": "construction" if code.startswith("CONSTRUCTION") else
            "newspaper / police", "detail": detail[:300], "severity": FE.severity(code),
            "category": FE._RULES[code][1], "action": FE._RULES[code][2], "text": "",
            "values": values, "evidence": evidence,
            "scope": re.sub(r"[^a-z0-9]+", "", " ".join(values).lower())[:64]}


def findings(fields: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Release-review items: construction readings that disagree -- the same attribute with a
    different floor count, area of the same kind and unit, or structural material, or a feature
    recorded both present and absent -- between documents or between a document and our survey;
    a media / police record dating the incident other than the date of loss on record."""
    from backend.rag.narrative_guard import dates_in
    out: List[Dict[str, Any]] = []
    for key in SECTION_KEYS:
        record_ = load((fields or {}).get(FACTS_KEY[key]))
        pack = record_.get("pack") or {}
        if (pack.get("passages") and record_.get("status") != NO_EVIDENCE
                and not str((fields or {}).get(key) or "").strip()):
            code = ("CONSTRUCTION_EVIDENCE_NOT_NARRATED" if key == CONSTRUCTION_KEY else
                    "MEDIA_POLICE_EVIDENCE_NOT_NARRATED")
            out.append(_cfinding(code, "Source passages were located, but the section is blank (%s). "
                                "Review whether they support material report content." % record_.get("status"),
                                [str(record_.get("status") or "")],
                                [{"document": d, "label": "located source passage"} for d in pack.get("documents") or []]))
    facts = [f for f in load((fields or {}).get(FACTS_KEY[CONSTRUCTION_KEY])).get("facts") or []
             if isinstance(f, dict) and f.get("grounded")]
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for f in facts:
        groups.setdefault(str(f.get("attribute") or "other").lower(), []).append(f)
    for attr, fs in sorted(groups.items()):
        pairs = [(a, b) for i, a in enumerate(fs) for b in fs[i + 1:]
                 if (a.get("document"), a.get("basis")) != (b.get("document"), b.get("basis"))]
        for a, b in pairs:
            va, vb = str(a.get("value") or ""), str(b.get("value") or "")
            fa, fb = _floors(va), _floors(vb)
            aa, ab = _areas(va), _areas(vb)
            ma, mb = _materials(va), _materials(vb)
            st = {str(a.get("status") or "present").lower(), str(b.get("status") or "present").lower()}
            why = ("floor count %s vs %s" % (fa, fb) if attr == "floors" and fa and fb and fa != fb else
                   "area %s vs %s" % (va, vb) if attr.startswith("area") and aa and ab and {u for _, u in aa} == {u for _, u in ab}
                   and not aa & ab else
                   "material %s vs %s" % (", ".join(sorted(ma)), ", ".join(sorted(mb)))
                   if attr in ("structure_frame", "roof", "walls", "columns_beams") and ma and mb and not ma & mb else
                   "recorded as both present and absent" if st == {"present", "absent"} else "")
            if why:
                out.append(_cfinding("CONSTRUCTION_EVIDENCE_DIFFERS", "the %s is recorded differently: %s" % (
                    attr.replace("_", " "), why), ["%s (%s, %s)" % (x.get("value"), str(x.get("basis") or "").replace(
                        "_", " "), x.get("document")) for x in (a, b)],
                    [{"document": x.get("document"), "label": str(x.get("basis") or "").replace("_", " "),
                      "page": x.get("found_page")} for x in (a, b)]))
    dol = set(dates_in(str((fields or {}).get("date_of_loss") or "")))
    if dol:
        for r in load((fields or {}).get(FACTS_KEY[NEWS_KEY])).get("records") or []:
            if not (isinstance(r, dict) and r.get("grounded")):
                continue
            said = set(dates_in(str(r.get("reported_incident_date") or "")))
            if said and not said & dol:
                d = sorted(said)[0]
                out.append(_cfinding("MEDIA_POLICE_DATE_DIFFERS", "the %s record dates the incident %02d-%02d-%d; "
                                     "the date of loss on record differs" % (r.get("type") or "media / police",
                                                                            d[2], d[1], d[0]),
                                     ["%02d-%02d-%d (%s)" % (d[2], d[1], d[0], r.get("type")),
                                      "%s (date of loss on record)" % str((fields or {}).get("date_of_loss"))],
                                     [{"document": r.get("document"), "label": r.get("type"),
                                       "page": r.get("found_page")}]))
    return out
