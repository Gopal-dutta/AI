"""Fire ILA: CONSTRUCTION and INCIDENT REPORTING / EXTERNAL CORROBORATION (formerly NEWSPAPER
CUTTING / POLICE REPORT) -- the two evidence-led sections a model writes from LOCATED evidence.
Deterministic, zero AI, idempotent. The incident section's records are typed by their own words
(classify_record: police intimation / police report-GD-DDR-FIR / fire brigade intimation / fire
brigade attendance-incident report / newspaper / media / panchanama-local authority / other
official) and printed under evidence-gated subsections (compose_incident).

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

VERSION = "fs2"           # fs2: INCIDENT REPORTING / EXTERNAL CORROBORATION (record kinds, subsections)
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
TITLES = {CONSTRUCTION_KEY: "CONSTRUCTION", NEWS_KEY: "INCIDENT REPORTING / EXTERNAL CORROBORATION",
          WATER_KEY: "WATER LEVEL INSIDE THE PREMISES"}
# the section's title before FIRE-1 (a saved body may still open with it; report.py drops it)
LEGACY_NEWS_TITLE = "NEWSPAPER CUTTING / POLICE REPORT"
PACK_KEY = "_fire_section_evidence"
TOPICS = {CONSTRUCTION_KEY: ("construction",),
          NEWS_KEY: ("media", "police", "fire_service", "panchanama", "authority"), WATER_KEY: ("water",)}
# attributes that PLACE a reading (ground's `context`): the water level's own value must stand on its
# quote's page; when / where it was read may be printed elsewhere in the same record (a survey date
# on the report's first page) -- the Fire ILA's two sections ground every value on the quote's page
CONTEXT = {WATER_KEY: ("date", "time", "location", "area")}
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
    r"\bD\.?\s?D\.?\s+(?:entry|no)\b|\be[\s-]?complaint|\binvestigating\s+officer|"
    r"थाना|पुलिस|प्राथमिकी|પોલીસ|থানা|পুলিশ|ਪੁਲਿਸ|ਥਾਣਾ|காவல்|போலீஸ்|పోలీస్|ಪೊಲೀಸ್|പോലീസ്|ପୋଲିସ", re.I)
# Fire brigade / fire service: an intimation to it, its attendance or its own report / certificate.
# A fire tender named in another document is located here too; classify_record decides what kind of
# record a passage is from its OWN words -- a tender mention is never a fire-service report.
_FIRE_SERVICE_RE = re.compile(
    r"\bfire\s*(?:brigade|service|services|station|tenders?|engines?|officer|fighters?|department)\b|"
    r"\bfire\s*(?:&|and)\s*emergency\s+services?\b|\bfire\s+call\b|\bfire\s+report\b|\bC\.?F\.?O\.?\b(?=.{0,40}fire)|"
    r"\bdamkal\b|\bagnishaman\w*|अग्निशमन|दमकल|फायर\s*ब्रिगेड", re.I)
# A panchanama (spot / site record drawn up before witnesses) -- its own record, never a police FIR.
_PANCHANAMA_RE = re.compile(r"\bpanch\s*[a]?\s*nama\b|\bpanchnama\b|पंचनामा", re.I)
# A local authority's record of the incident (revenue / municipal / village officials).
_AUTHORITY_RE = re.compile(
    r"\b(?:tehsildar|tahsildar|patwari|lekhpal|talathi|gram\s+panchayat|sarpanch|village\s+(?:officer|"
    r"accountant)|nagar\s+(?:nigam|palika|panchayat)|municipal(?:ity)?\s+(?:corporation|council|committee|"
    r"commissioner)|S\.?D\.?M\.?(?![a-z])|sub[\s-]divisional\s+magistrate|revenue\s+(?:officer|department|"
    r"inspector)|block\s+development\s+officer|district\s+collector|electrical\s+inspector|"
    r"chief\s+electrical\s+inspector|C\.?E\.?I\.?G\.?(?![a-z])|factory\s+inspector)\b|तहसीलदार|पटवारी|ग्राम\s*पंचायत", re.I)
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
_SIGNALS = {"construction": _CONSTRUCTION_RE, "media": _MEDIA_RE, "police": _POLICE_RE, "water": _WATER_RE,
            "fire_service": _FIRE_SERVICE_RE, "panchanama": _PANCHANAMA_RE, "authority": _AUTHORITY_RE}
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
    # each document's / page's SOURCE role (the authority record it is, if any): an official record
    # kind needs it (classify_record); the role comes from the whole page, never from a window
    out["source_roles"] = roles_from_pages(pages, doc_types)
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
    if isinstance(p, dict) and p.get("version") and all(t in p for t in _SIGNALS) and "source_roles" in p:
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
    # from the narrative bundle's claim documents; the stored topics are never replaced. A pack
    # stored before source roles existed reads them from the bundle (a document absent there is
    # of unknown role: never an official record)
    return dict(p, **{t: fb.get(t) or [] for t in _SIGNALS if t not in p},
                **({} if "source_roles" in p else {"source_roles": fb.get("source_roles") or {}}))


def passages(pack: Optional[Dict[str, Any]], key: str) -> List[Tuple[str, Any, str]]:
    """(document, page, text) of the section's evidence passages."""
    out = []
    for topic in TOPICS.get(key, ()):
        out += [(r["document"], r.get("page"), r["text"]) for r in (pack or {}).get(topic) or []
                if isinstance(r, dict) and r.get("document") and r.get("text")]
    return out


# Whether a section is ASKED (one provider call) reads its TRIGGER topics. INCIDENT REPORTING keeps
# the pre-FIRE-1 trigger exactly (media, police and the panchanama the police signal used to carry):
# no case gains a call because a fire brigade / authority passage was located; when the section is
# asked those passages are rendered and typed with the rest (TOPICS). A fire-brigade-only case is
# named to the surveyor instead (findings: INCIDENT_EVIDENCE_NOT_ASKED).
TRIGGER_TOPICS = {NEWS_KEY: ("media", "police", "panchanama")}


def has_evidence(pack: Optional[Dict[str, Any]], key: str) -> bool:
    return any(isinstance(r, dict) and r.get("document") and r.get("text")
               for t in TRIGGER_TOPICS.get(key, TOPICS.get(key, ())) for r in (pack or {}).get(t) or [])


_REF_PREFIX = {"panchanama": "PN"}      # a reference letter of its own (police is 'P')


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
                _REF_PREFIX.get(topic, topic[0].upper()), i, r["document"], r.get("page") if r.get("page") is not None else "-",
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
                "insured_premises_named", "kind", "authority", "narrative")

# ── INCIDENT REPORTING / EXTERNAL CORROBORATION: record kinds and subsections (FIRE-1) ──
# Each record (one per document / page / quote) is ONE kind; the stored section text is built
# from the GROUNDED records by compose_incident: a subsection label (on its own line) per kind
# present, in this order, then each record's own narrative -- never merged, never a status the
# record does not show. The labels are report_text's (one source; the Builder shows the stored
# text, so SCREEN == REPORT).
from backend.rag.report_text import INCIDENT_SUBSECTION_LABELS as _LABELS  # noqa: E402

INCIDENT_KINDS = ("police_intimation", "police_record", "fire_service_intimation", "fire_service_report",
                  "newspaper", "media_other", "panchanama", "local_authority", "other_official")
INCIDENT_SUBSECTIONS = dict(zip(INCIDENT_KINDS, _LABELS[:6] + (_LABELS[6], _LABELS[6], _LABELS[7])))
UNRESOLVED = "unresolved"
# a record's OWN words (its grounded quote) decide its kind; the reader's proposal is accepted only
# when those words carry that kind's signal
# a REGISTERED police record names itself (FIR / GD / DD / DDR / NCR); 'registered', a case / crime
# number or a section of law counts only beside a police word -- 'registered with the municipal
# corporation' is no police record
_K_POLICE_RECORD_RE = re.compile(
    r"\bF\.?\s?I\.?\s?R\.?(?![a-z])|\bfirst\s+information\s+report|\bG\.?\s?D\.?\s*(?:entry|no|number)\b|"
    r"\bgeneral\s+diary|\bdaily\s+diary|\bD\.?\s?D\.?\s*(?:entry|no|number)\b|\bDDR\b|\bN\.?C\.?R\.?\b|"
    r"\bnon[\s-]?cogni[sz]able|प्राथमिकी", re.I)
_K_POLICE_RECORD_CTX_RE = re.compile(r"\b(?:crime|case)\s+(?:no|number)\b|\bu/s\b|\bunder\s+sections?\s+\d|"
                                     r"\bregistered\b|दर्ज", re.I)
_K_POLICE_RE = re.compile(r"\bpolice\b|\bthana\b|\bpolice\s+station\b|\be[\s-]?complaint\b|थाना|पुलिस|"
                          r"પોલીસ|থানা|পুলিশ|ਪੁਲਿਸ|ਥਾਣਾ|காவல்|போலீஸ்|పోలీస్|ಪೊಲೀಸ್|പോലീസ്|ପୋଲିସ", re.I)
# a request / application for an FIR, or a registration still pending, is an intimation, never the record
_K_FIR_PENDING_RE = re.compile(
    r"\b(?:appl(?:y|ied|ication)|request(?:ed|ing|s)?|seek(?:ing|s)?|sought|pray(?:ed|er)?)\b[^.]{0,80}?"
    r"(?:\bF\.?\s?I\.?\s?R\b|\bregist(?:er|ration)\b|\bcase\b)|"
    r"\bregistration\b[^.]{0,40}\b(?:pending|awaited|not\s+(?:yet\s+)?(?:done|made))\b|"
    r"\b(?:pending|awaited)\b[^.]{0,40}\bregistration\b|"
    r"\bto\s+(?:issue|lodge|register|file)\s+(?:an?\s+|the\s+)?F\.?\s?I\.?\s?R", re.I)
# an application / request / pending / unavailable report is never the report itself
_K_PENDING_RE = re.compile(r"\bappl(?:y|ied|ication)\b|\brequest(?:ed)?\b|\bawaited\b|\bpending\b|\bseek\w*|"
                           r"\bsought\b|\bissuance\b|\bunavailable\b|\bnot\s+available\b|"
                           r"\byet\s+to\s+be\s+(?:issued|received|obtained)|"
                           r"\b(?:has|have|had)?\s*not\s+(?:yet\s+)?(?:been\s+)?(?:issued|received|obtained|provided)", re.I)
_K_LISTED_RE = re.compile(r"\bcopy\s+of\b|\benclos(?:ed|ure|ures)\b|\battached\b|\blist\s+of\s+(?:documents|"
                          r"enclosures)|\bdocuments?\s+(?:submitted|collected|required|requested|awaited)\b", re.I)
_K_NOT_REGISTERED_RE = re.compile(r"\b(?:yet\s+to\s+be\s+|not\s+(?:yet\s+)?(?:been\s+)?)registered\b|"
                                  r"\bappl(?:y|ied|ication)\s+(?:for|to\s+register)\s+(?:an?\s+)?(?:F\.?\s?I\.?\s?R|case)", re.I)
_K_FIRE_REPORT_RE = re.compile(
    r"\bfire\s+(?:report|certificate|occurrence\s+report|incident\s+report|call\s+(?:no|number|slip))\b|"
    r"\b(?:attendance|occurrence)\s+(?:certificate|report)\b|\bcertif(?:y|ied|icate)\b|"
    r"\b(?:station|chief|divisional|assistant)\s+fire\s+officer\b|\bfire\s+station\s+officer\b|"
    r"\bfire\s*(?:brigade|service)\w*\s+(?:report|record)\b", re.I)
_K_FIRE_INTIMATION_RE = re.compile(r"\b(?:informed|intimated|intimation|called|telephoned|phoned|call\s+(?:was\s+)?made|"
                                   r"dialled|dialed|reported\s+to)\b|\b101\b|सूचना", re.I)
_K_NEWSPAPER_RE = re.compile(r"\bnews\s*paper\w*|\b(?:paper|press|news)\s+(?:cutting|clipping)s?\b|\bclippings?\b|"
                             r"\bcutting\b|\bedition\b|\bdainik\b|\bsamachar\b|\bakhbar\b|अखबार", re.I)
_K_MEDIA_RE = re.compile(r"\b(?:e-?paper|online|portal|website|channel|electronic\s+media|media\s+report|"
                         r"youtube|social\s+media|television|\bTV\b)\b", re.I)
_K_LOCAL_RE = re.compile(
    r"\b(?:tehsildar|tahsildar|patwari|lekhpal|talathi|gram\s+panchayat|sarpanch|village\s+(?:officer|accountant)|"
    r"nagar\s+(?:nigam|palika|panchayat)|municipal\w*|S\.?D\.?M\.?(?![a-z])|sub[\s-]divisional\s+magistrate|"
    r"revenue\s+(?:officer|department|inspector)|block\s+development\s+officer|district\s+collector)\b|"
    r"तहसीलदार|पटवारी|ग्राम\s*पंचायत", re.I)
_K_OFFICIAL_RE = re.compile(r"\b(?:electrical\s+inspector|chief\s+electrical\s+inspector|C\.?E\.?I\.?G\.?(?![a-z])|"
                            r"factory\s+inspector)\b", re.I)


def _kind_ok(kind: str, q: str) -> bool:
    """Whether the record's own words `q` carry kind `kind`."""
    fire = bool(_FIRE_SERVICE_RE.search(q))
    pending = bool(_K_PENDING_RE.search(q))
    if kind == "panchanama":
        return bool(_PANCHANAMA_RE.search(q))
    if kind == "fire_service_report":
        return fire and bool(_K_FIRE_REPORT_RE.search(q)) and not pending
    if kind == "fire_service_intimation":
        return fire and bool(_K_FIRE_INTIMATION_RE.search(q))   # an application / request is no intimation
    record = bool(_K_POLICE_RECORD_RE.search(q)) or (bool(_K_POLICE_RE.search(q))
                                                     and bool(_K_POLICE_RECORD_CTX_RE.search(q)))
    not_reg = bool(_K_NOT_REGISTERED_RE.search(q) or _K_FIR_PENDING_RE.search(q))
    if kind == "police_record":
        return record and not not_reg
    if kind == "police_intimation":
        return bool(_K_POLICE_RE.search(q) or _K_POLICE_RECORD_RE.search(q)) and (not record or not_reg)
    if kind == "local_authority":
        return bool(_K_LOCAL_RE.search(q))
    if kind == "other_official":
        return bool(_K_OFFICIAL_RE.search(q))
    if kind == "newspaper":
        return bool(_K_NEWSPAPER_RE.search(q))
    if kind == "media_other":
        return bool(_K_MEDIA_RE.search(q)) and not _K_NEWSPAPER_RE.search(q)
    return False


# the order a record's own words are read in when the reader proposed no (acceptable) kind
_KIND_ORDER = ("panchanama", "fire_service_report", "fire_service_intimation", "police_record",
               "police_intimation", "local_authority", "other_official", "newspaper", "media_other")


# ── The SOURCE RECORD's identity (FIRE-1 correction) ────────────────────────
# An OFFICIAL kind (the authority's own record) is never read from a sentence's words alone: the
# record's source -- the document / page the quote stands on -- must itself BE that authority's
# record. A claim form, statement, survey report or letter that says the brigade was called, a
# report is awaited or an FIR was requested is that party's document, never the authority's record.
# Role of a page: the authority TITLE its own head prints (a letterhead / record title within the
# first lines, not addressed 'To' the authority, not a request / claim / statement / survey line),
# else the document's: POLICE-typed -> police, a party document type -> party, otherwise unknown.
OFFICIAL_ROLES = {"fire_service_report": ("fire_service",), "police_record": ("police",),
                  "panchanama": ("panchanama", "police", "local_authority"),
                  "local_authority": ("local_authority",), "other_official": ("other_official",)}
PARTY, UNKNOWN_ROLE = "party", "unknown"
_PARTY_TYPES = ("CLAIM_FORM", "STATEMENT", "INTIMATION", "JIR", "MOM", "SURVEY", "INVOICE", "POLICY",
                "ENDORSEMENT", "GR_LR", "DECLARATION", "CORRESPONDENCE")
_FIRE_TITLE_RE = re.compile(
    r"\bfire\s*(?:brigade|services?|station|department)\b|\bfire\s*(?:&|and)\s*emergency\b|"
    r"\b(?:(?:chief|station|divisional|district|assistant)\s+)?fire\s+officer\b|"
    r"\bfire\s+(?:report|call|certificate|occurrence|incident\s+report)\b|\bagnishaman\w*|"
    r"अग्निशमन|दमकल|फायर\s*ब्रिगेड", re.I)
_POLICE_TITLE_RE = re.compile(
    r"\bfirst\s+information\s+report|\be[\s-]?F\.?I\.?R\b|\bF\.?\s?I\.?\s?R\.?\s*(?:no|number)\b|\bgeneral\s+diary|"
    r"\bdaily\s+diary|\bG\.?\s?D\.?\s*(?:entry|no)\b|\bD\.?\s?D\.?\s*(?:entry|no)\b|\bDDR\b|"
    r"\bN\.?C\.?R\.?\s*(?:no|number)\b|प्राथमिकी", re.I)
_ROLE_TITLES = (("police", _POLICE_TITLE_RE), ("panchanama", _PANCHANAMA_RE), ("fire_service", _FIRE_TITLE_RE),
                ("local_authority", _K_LOCAL_RE), ("other_official", _K_OFFICIAL_RE))
# words a TITLE never carries: a letter addressed to the authority, a party's own account / request,
# another kind of document, a clause about something else ('X is registered with ...')
_NOT_TITLE_RE = re.compile(
    r"(?m)^\s*to\b|\b(?:i|we|my|our|me|us|insured|claimant|claim|form|statement|affidavit|declaration|"
    r"application|appl(?:y|ied)|request\w*|seek\w*|sought|issuance|kindly|please|sub(?:ject)?\s*:|re\s*:|"
    r"is|are|was|were|has|have|had|will|shall|minutes|joint\s+inspection|survey\w*|copy\s+of|enclos\w*|"
    r"attached|awaited|pending|stat(?:ed|es|ing)|says?|said|told|reported|informed|called|"
    r"rang|phoned|dialled|dialed)\b", re.I)
_TITLE_REACH = 120      # a title starts within the page's first characters (a letterhead / record head)
# FIRE-1 final correction -- DIRECTION. An authority named at a page's head may be its ISSUER (a
# letterhead / record title) or its ADDRESSEE (a letter, application or request sent TO it). The
# head's own structure decides: an addressee / salutation / subject line, or a head line asking for
# / awaiting the record, makes the page correspondence TO the authority -- never its record.
_HEAD_LINES = 6
_ADDRESSEE_LINE_RE = re.compile(r"^\s*(?:to\b|dear\b|respected\b|(?:dear\s+)?sir\b|madam\b|"
                                r"sub(?:ject)?\s*[:.\-]|re\s*[:.\-]|kind(?:ly)?\s+attn|attn\b|attention\b)", re.I)
_REQUEST_LINE_RE = re.compile(r"\b(?:appl(?:y|ied|ication)|request\w*|kindly|please|seek\w*|sought|issuance|"
                              r"awaited|pending|yet\s+to\s+be\s+issued|not\s+(?:yet\s+)?(?:been\s+)?issued)\b", re.I)
_CERTIFYING_RE = re.compile(r"\bcertif(?:y|ied|ies)\b|\battended\b", re.I)
# ISSUER identity of a fire service record: the record's own structure -- a printed record
# reference, certification, a record title (attendance / occurrence / call / incident report,
# certificate) or a signature mark. An authority's name alone (an addressee block) is none.
# FIRE-1 boundary correction: a record TITLE ('Fire Brigade attendance report') is never issuing
# structure -- a forwarding mail or covering letter carries the same words. Issuing structure is
# what only the issued record prints: its own reference number, certification, a signature mark or
# an 'issued by' line.
_FIRE_ISSUER_RE = re.compile(
    r"\b(?:fire\s+)?(?:report|call|certificate|occurrence|ref(?:erence)?)\s*no\.?\s*[:.\-]?\s*[A-Z0-9/\-]*\d|"
    r"\bcertif(?:y|ied|ies|icate\s+(?:is\s+)?issued)\b|\bsd\s*/|\bissued\s+by\b", re.I)
_POLICE_ISSUER_RE = re.compile(
    r"\b(?:F\.?\s?I\.?\s?R|G\.?\s?D|D\.?\s?D\.?\s?R?|N\.?C\.?R|entry|case|crime|diary)\s*(?:No\.?|Number|#)\s*[:.\-]?"
    r"\s*[A-Z]{0,4}[\-/]?\d|\bpolice\s+station\b|\bP\.?\s?S\.?\s*[:\-]|\bthana\b|थाना|\bS\.?H\.?O\b|"
    r"\bstation\s+house\s+officer\b|\binvestigating\s+officer\b|\bu/s\b|\bunder\s+section\b|\bsd\s*/", re.I)
_ISSUER_STRUCTURE = {"fire_service": _FIRE_ISSUER_RE, "police": _POLICE_ISSUER_RE}
# SOURCE DIRECTION: who SENT the page. An explicit sender / author line, or a forwarding / covering
# mark, decides before any title: a page sent by anyone but the authority is that sender's
# correspondence (it may quote or enclose the authority's record; it is not that record).
_SENDER_LINE_RE = re.compile(
    r"(?im)^\s*(?:from|sender|sent\s+by|forwarded\s+by|submitted\s+by|written\s+by|prepared\s+by|"
    r"issued\s+by|signed\s+by)\s*[:\-]\s*(?P<who>[^\n]{1,160})$")
_FORWARD_RE = re.compile(
    r"(?im)-{2,}\s*(?:forwarded|original)\s+message|^\s*(?:fwd?|fw)\s*:|\bplease\s+find\s+(?:herewith\s+)?"
    r"(?:attached|enclosed|the\s+attached|the\s+enclosed)|\b(?:attached|enclosed)\s+(?:herewith|please\s+find|is|are)\b|"
    r"\bwe\s+(?:are\s+)?(?:hereby\s+)?(?:forwarding|enclosing|attaching|submitting|sharing)\b|"
    r"\b(?:our|my)\s+(?:e-?mail|mail)\b|\bcovering\s+letter\b")
# FIRE-1 acceptance correction -- a page that REPORTS ON an official record (calls itself
# correspondence; quotes, reproduces, forwards or refers to the record; 'as per the fire brigade /
# FIR ...'; or makes the record the subject of 'states / records / mentions ...') is not that record:
# a reference number it prints is evidence it REFERENCES, never evidence the authority issued the
# page. An issuer speaking of its OWN record ('our record shows') is not reporting on another.
_RECORD_NOUN = (r"(?:report|record|certificate|F\.?\s?I\.?\s?R|G\.?\s?D|D\.?\s?D\.?\s?R?|N\.?\s?C\.?\s?R|entry|diary|"
                r"brigade|fire[ \t]+(?:service|station|officer|department))")
_REPORTS_ON_RECORD_RE = re.compile(
    r"\bthis[ \t]+(?:correspondence|letter|mail|e-?mail|communication|message)\b|"
    r"\b(?:quot(?:e|es|ed|ing)|reproduc\w*|forward(?:s|ed|ing)?|refer(?:s|red|ring)?[ \t]+to|extract(?:ed)?[ \t]+(?:of|from))"
    r"[ \t]+(?!to\b)(?:[\w.\-/]+[ \t]+){0,6}?" + _RECORD_NOUN + r"\b|"
    r"\b(?:as[ \t]+per|according[ \t]+to)[ \t]+(?:the[ \t]+)?(?:fire[ \t]*(?:brigade|service|station|officer|report)|police|"
    r"F\.?\s?I\.?\s?R|G\.?\s?D|D\.?\s?D)\b", re.I)
_RECORD_SPEAKS_RE = re.compile(
    r"\b(?:report|record|certificate|F\.?\s?I\.?\s?R|G\.?\s?D|D\.?\s?D\.?\s?R?|N\.?\s?C\.?\s?R|entry|diary)\b"
    r"(?:[ \t]*\([^)\n]{0,60}\))?(?:[ \t]*(?:No\.?|Number|#)[ \t]*[:.\-]?[ \t]*[A-Z0-9][\w/\-]*)?[ \t]+"
    r"(?:states|records|mentions|says|said|notes|confirms|shows|indicates|reads)\b", re.I)
_OWN_RECORD_RE = re.compile(r"\b(?:our|this[ \t]+(?:office|station)['’]?s?)[ \t]+(?:[\w\-]+[ \t]+){0,2}$", re.I)
# a page of a PARTY-typed document (correspondence, intimation ...) is the authority's record only
# with what a correspondence cannot copy as a mere reference: the authority's certification, its
# signature mark or an 'issued by' line / its officer's signature line -- never a reference number
_STRONG_ISSUER = {
    "fire_service": re.compile(r"\b(?:this\s+is\s+to\s+)?certif(?:y|ied|ies)\s+that\b|\bcertificate\s+(?:is\s+)?issued\b|"
                               r"\bsd\s*/|\bissued\s+by\b|^\s*\(?\s*(?:(?:chief|station|divisional|district|assistant)\s+)?"
                               r"fire\s+officer\b", re.I | re.M),
    "police": re.compile(r"\bsd\s*/|^\s*\(?\s*(?:S\.?H\.?O|station\s+house\s+officer|investigating\s+officer|"
                         r"officer[\s-]+in[\s-]+charge)\b", re.I | re.M),
}


_THIRD_PERSON_RE = re.compile(r"\b(?:the|a|an|that|said|such|his|her|their)\b", re.I)


def _reports_on_record(text: str, party_doc: bool = False) -> bool:
    """The page quotes / forwards / refers to / reports what an official record says (fail closed).
    '<record> states / records ...' is reporting when a party's document says it, or when the line
    names the record in the third person ('The Fire Brigade report states ...'); a record's own line
    ('Fire Report No. X records attendance') under its own title is not."""
    if _REPORTS_ON_RECORD_RE.search(text):
        return True
    for m in _RECORD_SPEAKS_RE.finditer(text):
        prefix = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
        if _OWN_RECORD_RE.search(text[max(0, m.start() - 60):m.start()]):
            continue                 # the issuer speaking of its own record
        if party_doc or _THIRD_PERSON_RE.search(prefix):
            return True
    return False


_ROLE_TITLE_OF = {"police": _POLICE_TITLE_RE, "panchanama": _PANCHANAMA_RE, "fire_service": _FIRE_TITLE_RE,
                  "local_authority": _K_LOCAL_RE, "other_official": _K_OFFICIAL_RE}
_ANY_AUTHORITY_RE = re.compile(r"\bpolice\b|\bthana\b|\bS\.?H\.?O\b|थाना|पुलिस", re.I)


def _sent_by_other(text: str) -> bool:
    """The page's own direction marks it as sent / forwarded by someone who is not an authority:
    an explicit sender line naming no authority, or a forwarding / covering mark (fail closed)."""
    for m in _SENDER_LINE_RE.finditer(text):
        who = m.group("who")
        if not (any(rx.search(who) for rx in _ROLE_TITLE_OF.values()) or _ANY_AUTHORITY_RE.search(who)):
            return True              # sent by the insured / a broker / a surveyor / anyone else
    return bool(_FORWARD_RE.search(text))


def _addressed_to_authority(head: str) -> bool:
    """The page's head is correspondence TO / a request OF the authority it names (DIRECTION)."""
    lines = [ln for ln in head.split("\n") if ln.strip()][:_HEAD_LINES]
    return any(_ADDRESSEE_LINE_RE.search(ln) or (_REQUEST_LINE_RE.search(ln) and not _CERTIFYING_RE.search(ln))
               for ln in lines)


def page_role(doc_type: str, text: str) -> str:
    """The authority role a page's OWN text establishes as its ISSUER. Fail closed, in order:
    a page SENT / forwarded by anyone but an authority is that party's correspondence (PARTY);
    a head addressed TO / requesting from the authority establishes none (''); otherwise an
    authority title at the head counts only with the record's own issuing structure on the page
    (a fire service / police record: reference, certification, signature, station) -- a title
    alone never makes a page the authority's record."""
    t = _clean(text).lstrip()
    head = t[:_TITLE_REACH + 160]
    party_doc = str(doc_type or "").upper() in _PARTY_TYPES
    if _sent_by_other(t):
        return PARTY                 # its sender is not the authority: never the authority's record
    if _reports_on_record(t, party_doc):
        # it quotes / forwards / reports on a record: never that record (a party's document is
        # that party's correspondence; otherwise unresolved -- never the doc type's default)
        return PARTY if party_doc else UNKNOWN_ROLE
    if _addressed_to_authority(t[:400]):
        return ""                    # TO the authority: identity unresolved (review), never its record
    for role, rx in _ROLE_TITLES:
        m = rx.search(head)
        if not m or m.start() > _TITLE_REACH:
            continue
        line_end = head.find("\n", m.start())
        line = head[m.start():line_end if line_end > 0 else m.start() + 160]
        if not (_NOT_TITLE_RE.search(head[:m.start()]) or _NOT_TITLE_RE.search(line)):
            issuer = _ISSUER_STRUCTURE.get(role)
            if issuer is not None and not issuer.search(t):
                return ""            # a title with no record of its own (a heading, an addressee block)
            strong = _STRONG_ISSUER.get(role)
            if party_doc and strong is not None and not strong.search(t):
                return PARTY         # a party's document printing a title + reference: not the authority's
            return role
    return ""


# a document a PARTY authors (the insured, a witness, our survey) is never an authority's record,
# whatever its first line names; a packet of other documents is read page by page
_NEVER_OFFICIAL_TYPES = ("CLAIM_FORM", "STATEMENT", "DECLARATION", "JIR", "MOM", "SURVEY")


def doc_default_role(doc_type: str) -> str:
    t = str(doc_type or "").upper()
    return "police" if t == "POLICE" else PARTY if t in _PARTY_TYPES else UNKNOWN_ROLE


def roles_from_pages(pages: Dict[str, Sequence[Tuple[Any, str]]], doc_types: Dict[str, str]) -> Dict[str, Any]:
    """{document: {"doc": role, "pages": {page: role}}}: a page's role is its own head's authority
    title, else the document's (its first page's title, else its type's default)."""
    out: Dict[str, Any] = {}
    for d, pp in (pages or {}).items():
        pp = [(p, str(t or "")) for p, t in pp if str(t or "").strip()]
        never = str(doc_types.get(d, "") or "").upper() in _NEVER_OFFICIAL_TYPES
        own = {str(p): ("" if never else page_role(doc_types.get(d, ""), t)) for p, t in pp}
        first = sorted(pp, key=lambda x: (_page(x[0]) is None, _page(x[0]) or 0))
        doc = (own.get(str(first[0][0])) if first else "") or doc_default_role(doc_types.get(d, ""))
        out[d] = {"doc": doc, "type": str(doc_types.get(d, "") or "").upper(),
                  "pages": {p: (r or doc) for p, r in own.items()}}
    return out


# a document's client-facing kind by its classified type (report_text.CLIENT_DOC_LABELS, plus the party
# documents it does not name): an intimation a party's document records is attributed to that document
_TYPE_LABELS = {"CLAIM_FORM": "claim form", "SURVEY": "survey report", "DECLARATION": "declaration"}


def type_label(doc_type: Any) -> str:
    from backend.rag.report_text import CLIENT_DOC_LABELS
    t = str(doc_type or "").upper()
    return CLIENT_DOC_LABELS.get(t) or _TYPE_LABELS.get(t, "")


def role_of(roles: Optional[Dict[str, Any]], document: Any, page: Any = None) -> str:
    r = (roles or {}).get(str(document or "")) or {}
    if not isinstance(r, dict):
        return UNKNOWN_ROLE
    return str((r.get("pages") or {}).get(str(page)) or r.get("doc") or UNKNOWN_ROLE)


def with_roles(items: Sequence[Dict[str, Any]], pack: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each record stamped with its SOURCE role (the document / page its quote stands on)."""
    roles = (pack or {}).get("source_roles") or {}
    return [dict(r, source_role=role_of(roles, r.get("document"), r.get("found_page") or r.get("page")))
            if isinstance(r, dict) else r for r in items or ()]


def word_kind(q: str, proposed: str = "") -> str:
    """The kind the words `q` carry (the reader's proposal first, when the words carry it)."""
    if _K_LISTED_RE.search(q):
        return UNRESOLVED             # a text that only LISTS a record is not that record (§14)
    proposed = str(proposed or "").strip().lower()
    if proposed in INCIDENT_KINDS and _kind_ok(proposed, q):
        return proposed
    for k in _KIND_ORDER:
        if _kind_ok(k, q):
            return k
    return UNRESOLVED


def classify_record(rec: Dict[str, Any]) -> str:
    """The record's kind (INCIDENT_KINDS) from its OWN grounded quote AND its SOURCE role
    (`source_role`, with_roles), or UNRESOLVED. The words propose a kind (word_kind); an OFFICIAL
    kind stands only when the source is that authority's own record (OFFICIAL_ROLES). Otherwise the
    words may still be an intimation the source records (a fire brigade / police intimation,
    attributed to that document); anything else is UNRESOLVED (review required). A source of unknown
    role is never an official record: identity is never inferred from text alone."""
    q = str((rec or {}).get("quote") or "")
    role = str((rec or {}).get("source_role") or UNKNOWN_ROLE)
    k = word_kind(q, (rec or {}).get("kind"))
    if k not in OFFICIAL_ROLES or role in OFFICIAL_ROLES[k]:
        return k
    if k == "fire_service_report" and _kind_ok("fire_service_intimation", q):
        return "fire_service_intimation"
    if k == "police_record" and _kind_ok("police_intimation", q):
        return "police_intimation"
    return UNRESOLVED


def role_unresolved(rec: Dict[str, Any]) -> bool:
    """The words name an official record, the source role does not establish it."""
    return classify_record(rec) == UNRESOLVED and word_kind(str((rec or {}).get("quote") or ""),
                                                            (rec or {}).get("kind")) in OFFICIAL_ROLES


def compose_incident(items: Sequence[Dict[str, Any]], paragraphs: Sequence[str]) -> str:
    """The section's stored text. A reply whose records carry no `narrative` (the pre-FIRE-1 reply
    shape) keeps its paragraphs exactly as before. Otherwise: every GROUNDED record with a narrative,
    each kept apart -- records whose kind is unresolved first (no label: no subsection is claimed for
    them), then one label line per subsection present (INCIDENT_SUBSECTIONS order) followed by its
    records' narratives. Ungrounded records and the reply's free paragraphs never print."""
    recs = [r for r in items or () if isinstance(r, dict)]
    if not any(str(r.get("narrative") or "").strip() for r in recs):
        return "\n\n".join(paragraphs or ())
    groups: Dict[str, List[str]] = {}
    seen = set()
    for r in recs:
        text = re.sub(r"\s+", " ", str(r.get("narrative") or "")).strip()
        if not (r.get("grounded") and text):
            continue
        k = classify_record(r)
        label = INCIDENT_SUBSECTIONS.get(k, "")
        # one entry per RECORD (its identity), never per kind or per wording: two records stay two
        rid = record_id(r)
        if rid in seen:
            continue
        seen.add(rid)
        groups.setdefault(label, []).append(text)
    out = list(groups.get("", []))
    for label in dict.fromkeys(INCIDENT_SUBSECTIONS.values()):
        if groups.get(label):
            out += [label] + groups[label]
    return "\n\n".join(out)


# ── Records located WITHOUT a provider call (fire brigade / local authority / other official) ──
# The section is ASKED of the model only when a media / police / panchanama record exists (the
# trigger is unchanged, so no case gains a call). A case whose only incident records are the fire
# brigade's or another authority's is written DETERMINISTICALLY from those located records: each
# record's own sentence quoted word for word and attributed, its printed reference added -- zero
# provider calls, nothing paraphrased, nothing inferred. A mere mention (a tender named in a claim
# form) is no record and is never written.
DETERMINISTIC_KINDS = ("fire_service_intimation", "fire_service_report", "local_authority", "other_official")
_DET_TOPICS = ("fire_service", "authority")
_DET_SUBJECT = {"fire_service_intimation": "The record of the intimation to the fire brigade",
                "fire_service_report": "The fire brigade's record",
                "local_authority": "The local authority's record", "other_official": "The official record"}
_REF_RE = re.compile(r"\b((?:Fire\s+)?(?:Report|Call|Certificate|Occurrence|Ref(?:erence)?)\s*No\.?\s*[:.\-]?\s*"
                     r"[A-Z0-9][A-Z0-9/\-.]*[A-Z0-9])", re.I)
_LATIN_RE = re.compile(r"^[\x00-\x7F‘’“”–—₹]*$")


def _det_sentences(text: str) -> List[Tuple[str, int]]:
    """(sentence, offset) of a passage: the ONE abbreviation-safe splitter ('Report No. X' is never
    cut after 'No.' -- report_text.split_sentences)."""
    from backend.rag.report_text import split_sentences
    out, pos = [], 0
    t = str(text or "")
    for line in t.split("\n"):
        for s in split_sentences(line):
            at = t.find(s.strip(), pos)
            s2 = re.sub(r"\s+", " ", s).strip()
            if len(s2) >= 12:
                out.append((s2, max(at, 0)))
        pos += len(line) + 1
    return out


def record_id(rec: Dict[str, Any]) -> str:
    """A record's stable identity: document, page, printed reference and its own grounded quote --
    never its kind alone (two reports of one kind in one document stay two)."""
    import hashlib
    key = "|".join([str((rec or {}).get("document") or ""), str((rec or {}).get("found_page") or (rec or {}).get("page") or ""),
                    _norm((rec or {}).get("reference_no")), _norm((rec or {}).get("quote"))])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def located_records(pack: Optional[Dict[str, Any]], exclude: Optional[Dict[str, Any]] = None
                    ) -> List[Dict[str, Any]]:
    """The fire brigade / authority records the pack locates, ONE per RECORD -- document, page, kind
    and printed reference (record_id): the passage sentence whose own words AND source role carry the
    kind (classify_record; the longest of one record's sentences), its printed reference number (in
    the sentence, else the nearest one printed before it), and a narrative that quotes the sentence
    and attributes it. `exclude`: {document: pages or None} (a statement's own pages -- its facts are
    attributed testimony elsewhere). Pure, deterministic."""
    roles = (pack or {}).get("source_roles") or {}
    best: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    for topic in _DET_TOPICS:
        for r in (pack or {}).get(topic) or []:
            if not (isinstance(r, dict) and r.get("document") and r.get("text")):
                continue
            pages = (exclude or {}).get(r["document"], ())
            if r["document"] in (exclude or {}) and (not pages or r.get("page") is None or r.get("page") in pages):
                continue
            role = role_of(roles, r["document"], r.get("page"))
            refs = [(m.start(), re.sub(r"\s+", " ", m.group(1)).strip()) for m in _REF_RE.finditer(r["text"])]
            for s, at in _det_sentences(r["text"]):
                if not re.search(r"\d", s) and (len(s.split()) < 4 or (len(s.split()) <= 8 and not re.search(r"[.!?:;।]$", s))):
                    continue         # a heading / name line ('Chief Fire Officer') states no record
                k = classify_record({"quote": s, "source_role": role})
                if k not in DETERMINISTIC_KINDS:
                    continue
                own = _REF_RE.search(s)
                ref = (re.sub(r"\s+", " ", own.group(1)).strip() if own else
                       next((x for p, x in reversed(refs) if p <= at), refs[0][1] if refs else ""))
                key = (r["document"], str(r.get("page")), k, _norm(ref))
                if key not in best or len(s) > len(best[key]["quote"]):
                    best[key] = {"type": topic, "kind": k, "document": r["document"], "page": r.get("page"),
                                 "quote": s, "reference_no": ref if ref and ref not in s else "",
                                 "source_role": role, "authority": "", "method": "deterministic_located_record",
                                 "label": str(r.get("label") or "")}
    out = []
    for (_doc, _pg, k, _ref), rec in sorted(best.items(), key=lambda x: (DETERMINISTIC_KINDS.index(x[0][2]),
                                                                       x[0][0], _page(x[0][1]) or 0, x[0][3])):
        rec["record_id"] = record_id(rec)
        lbl = rec.get("label") or ""
        if not lbl or lbl == "documents on record":
            lbl = type_label(((roles.get(rec["document"]) or {}).get("type")) if isinstance(roles.get(rec["document"]), dict) else "")
        # an intimation is recorded in another party's document: attributed to that document's kind
        subject = ("The " + lbl) if (k == "fire_service_intimation" and lbl and lbl != "documents on record")             else _DET_SUBJECT[k]
        ref = (" (%s)" % rec["reference_no"]) if rec["reference_no"] else ""
        if _LATIN_RE.match(rec["quote"]):
            rec["narrative"] = "%s%s states: “%s”" % (subject, ref, rec["quote"].rstrip())
        else:                  # never a guessed translation: the record is named, not quoted
            rec["narrative"] = "%s%s is on file; its text is not in English and requires translation." % (subject, ref)
        out.append(rec)
    return out


def incident_records(fields: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The section's grounded records with their kind and subsection (surveyor view, never printed)."""
    out = []
    for r in load((fields or {}).get(FACTS_KEY[NEWS_KEY])).get("records") or []:
        if isinstance(r, dict) and r.get("grounded"):
            k = classify_record(r)
            out.append(dict(r, kind=k, subsection=INCIDENT_SUBSECTIONS.get(k, "")))
    return out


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
               "insured_premises_named", "record_type", "reported_by", "unit", "record_id", "source_role")


def ground(items: List[Dict[str, Any]], pool: Sequence[Tuple[str, Any, str]],
           context: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """Each item with `grounded` and `grounding`: its quote found word for word (spacing,
    case and punctuation aside) in the document it names, on the page it names (a page not
    named: any page of it), and every figure / date of its values printed on that page. A
    quote on another page is GROUNDING_PAGE_MISMATCH, never repaired; nothing is invented.
    `context`: attributes that place a reading rather than state it (the water level's date,
    time, location, area): checked in the SAME document, any page; one the document does not
    print is blanked and named (`context_dropped`) -- never a reason to reject the reading."""
    by_doc: Dict[str, List[Tuple[Optional[int], str, str]]] = {}
    for d, p, t in pool:
        by_doc.setdefault(str(d), []).append((_page(p), _norm(t), str(t or "")))
    out = []
    for it in items:
        it = dict(it)
        q, doc, pg = _norm(it.get("quote")), str(it.get("document") or ""), _page(it.get("page"))
        if context and doc in by_doc:
            whole = _figures("\n".join(raw for _p, _t, raw in by_doc[doc]))
            for c in context:
                cf, cd = _figures(it.get(c))
                if (cf or cd) and not (cf <= whole[0] and cd <= whole[1]):
                    it[c] = ""
                    it["context_dropped"] = list(it.get("context_dropped") or []) + [c]
        vf, vd = _figures(" ".join(str(v) for k, v in it.items() if k not in _NOT_VALUES and k not in context))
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
                                "topics": {t: len([r for r in (pack or {}).get(t) or [] if isinstance(r, dict)])
                                           for t in TOPICS.get(key, ())},
                                **({"record_kinds": _passage_kinds(rows, pack)} if key == NEWS_KEY else {}),
                                "documents": sorted({r["document"] for r in rows}),
                                "truncated": list((pack or {}).get("truncated") or [])}},
                      ensure_ascii=False)


# the record kinds a located passage may itself BE without any police / media record on file: an
# authority's own report (a mention of calling the fire brigade is no such record)
_NOT_ASKED_KINDS = ("fire_service_report", "local_authority", "other_official")


def _passage_kinds(rows: Sequence[Dict[str, Any]], pack: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """{kind: n} of the located passages, each typed by its own words AND its source role
    (classify_record)."""
    roles = (pack or {}).get("source_roles") or {}
    out: Dict[str, int] = {}
    for r in rows:
        k = classify_record({"quote": r.get("text"), "source_role": role_of(roles, r.get("document"), r.get("page"))})
        out[k] = out.get(k, 0) + 1
    return out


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
    # FIRE-1 real-document correction: authority / incident records identified by their structure
    # (incident_taxonomy, via fire_ila_intelligence) while the section is blank and no section
    # record exists (a narrative written before the section): named, never silently empty
    try:
        import json as _j
        _inc = _j.loads((fields or {}).get("_fire_ila_incident_records") or "{}")
    except (ValueError, TypeError):
        _inc = {}
    _recs = [r for r in (_inc.get("records") if isinstance(_inc, dict) else None) or [] if isinstance(r, dict)]
    if _recs and not load((fields or {}).get(FACTS_KEY[NEWS_KEY])) and not str((fields or {}).get(NEWS_KEY) or "").strip():
        out.append(_cfinding("MEDIA_POLICE_EVIDENCE_NOT_NARRATED",
                             "Incident / authority records were identified (%s), but the section is blank. Review "
                             "whether they support material report content." % ", ".join(
                                 dict.fromkeys(str(r.get("label") or r.get("kind")) for r in _recs)),
                             [str(r.get("kind")) for r in _recs],
                             [{"document": r.get("document"), "label": r.get("label"), "page": r.get("page")}
                              for r in _recs]))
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
    # INCIDENT REPORTING: fire brigade / authority passages located while no media / police / panchanama
    # record asked for the section (the trigger is unchanged: no new provider call) -- named, never written
    nrec = load((fields or {}).get(FACTS_KEY[NEWS_KEY]))
    extra = {t: n for t, n in ((nrec.get("pack") or {}).get("record_kinds") or {}).items()
             if t in _NOT_ASKED_KINDS and n}
    if nrec.get("status") == NO_EVIDENCE and extra and not str((fields or {}).get(NEWS_KEY) or "").strip():
        out.append({"check": 16, "code": "INCIDENT_EVIDENCE_NOT_ASKED", "section": "newspaper / police",
                    "detail": ("fire brigade / authority records were located (%s) but no police / media / "
                               "panchanama record is on file, so the incident reporting section was not written; "
                               "the surveyor may write it from the located record") % ", ".join(
                                   "%s %d" % (t.replace("_", " "), n) for t, n in sorted(extra.items())),
                    "severity": "minor", "category": "Incident reporting",
                    "action": "Review the located record and, where it is material, write the section yourself.",
                    "text": "", "values": sorted(extra), "evidence": [
                        {"document": d, "label": "located source passage"}
                        for d in (nrec.get("pack") or {}).get("documents") or []],
                    "scope": "notasked" + "".join(sorted(extra))})
    # INCIDENT REPORTING: a grounded record whose own words name no record kind prints under no
    # subsection label -- the surveyor decides what it is (never a guessed police / fire status)
    for r in incident_records(fields):
        if r["kind"] == UNRESOLVED and str(r.get("narrative") or "").strip():
            src = role_unresolved(r)
            out.append({"check": 16, "code": "INCIDENT_SOURCE_ROLE_UNRESOLVED" if src else "INCIDENT_SUBSECTION_UNRESOLVED",
                        "section": "newspaper / police",
                        "detail": ((("a located passage reads like an official %s, but its source (%s) is not "
                                     "established as that authority's own record; it prints under no subsection "
                                     "label") % (word_kind(str(r.get("quote") or ""), r.get("kind")).replace("_", " "),
                                                 str(r.get("source_role") or UNKNOWN_ROLE))) if src else
                                   ("a located record's own words name no record kind (police intimation / report, "
                                    "fire brigade intimation / report, media, panchanama, local authority); it "
                                    "prints under no subsection label"))[:300],
                        "severity": "major" if src else "minor", "category": "Incident reporting",
                        "action": ("Confirm from the source document whether it is the authority's own record; "
                                   "otherwise attribute it to the document that records it.") if src else
                                  "Confirm what the record is, or edit the section; no status is inferred.",
                        "text": str(r.get("narrative") or "")[:300], "values": [str(r.get("quote") or "")[:200]],
                        "evidence": [{"document": r.get("document"), "page": r.get("found_page"),
                                      "label": "located source passage"}],
                        "scope": re.sub(r"[^a-z0-9]+", "", str(r.get("quote") or "").lower())[:64]})
    return out
