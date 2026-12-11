"""Fire ILA section-writing contract: deterministic, offline, idempotent. Fire ILA only.

1. NO DOCUMENT NAMES in normal narrative sections (Policy Purview, the statement quotation
   and the Newspaper Cutting / Police Report section are outside it). A lead-in naming a
   source document ('As per JIR, ...', 'According to the MOM, ...', 'The joint inspection
   report records that ...', '(Annexure 3)') is removed EVIDENCE-AWARE: the clause keeps
   its own attribution ('the insured stated ...'); a physical observation recorded in OUR
   survey record becomes 'During our survey, we observed that ...'; anything else becomes
   'It was reported that ...'. Removing a name never turns a reported fact, the insured's
   account or another firm's inspection into AKG's own observation.
2. SECTION BOUNDARIES: About the Insured carries business / occupancy only; Construction the
   building only; Nature & Extent the damage only. A sentence outside its section's job is
   moved out of the printed text into a surveyor-only record, never silently lost.
3. OBSERVATIONS: at most MAX_POINTS numbered points across the whole section; with two or
   more verified AKG visits the points are grouped under 'Visit N — Dated: DD.MM.YYYY' with
   numbering continuous across visits. Points over the limit are held for surveyor review.
4. STATIC WORDING: the approved fixed sentences (report.py constants) are checked in the
   composed model; an alteration is a CRITICAL release item, never rewritten silently.

A surveyor's own text is never rewritten here (manual provenance is skipped).
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

LOG_KEY = "_fire_narrative_contract"          # surveyor-only record of every change
HELD_OBSERVATIONS_KEY = "_fire_observations_held"
MAX_POINTS = 10
_MANUAL = ("manual", "user", "user_saved", "authorized_override")

# Narrative keys under the no-document-name rule (Purview / statement / media excluded).
NAME_FREE_KEYS = ("about_the_insured", "fire_construction", "fire_circumstances",
                  "fire_nature_extent", "fire_observations", "fire_pp_cause")
# in a purview section a contractual reference keeps its document
_CONTRACT_DOC_RE = re.compile(r"policy|wording|schedule|clause|endorsement|warrant", re.I)

# ── document vocabulary ─────────────────────────────────────────────────────────────
# OUR survey records (an AKG joint inspection / meeting record) vs every other source.
_OURS = (r"(?:joint\s+inspection\s+report|JIR|minutes\s+of\s+(?:the\s+)?meeting|MOM|"
         r"site\s+inspection\s+(?:report|record)|survey\s+(?:record|notes?|report)|inspection\s+record|"
         r"meeting\s+(?:record|minutes))")
_OTHER = (r"(?:earlier|previous|prior|initial|first)\s+(?:surveyor'?s?\s+)?(?:ILA|report|survey\s+report|"
          r"loss\s+advice)|(?:other|another)\s+surveyor'?s?\s+report|ILA|"
          r"(?:claim|intimation)\s+(?:form|letter|mail|e-?mail)|(?:claim\s+)?intimation(?:\s+(?:notice|mail|e-?mail))?|"
          r"(?:service|repair(?:er'?s)?|engineer'?s?|inspection)\s+(?:report|record|sheet)|purchase\s+order|"
          r"(?:tax\s+)?invoice|quotation|estimate\s+(?:sheet|document)|"
          r"policy(?:\s+(?:schedule|document|copy|wording))?|"
          r"(?:fire\s+brigade|police|FIR|newspaper|news)\s*(?:report|record|cutting|clipping|papers?)?|"
          r"(?:stock|inventory)\s+statement|stock\s+records?|declaration|"
          r"annexure\s*[-–]?\s*\w+|attached\s+document|uploaded\s+document|"
          r"(?:the\s+)?documents?\s+on\s+record|PDF|extracted\s+(?:records?|text)|record(?:s)?\s+on\s+file|"
          r"available\s+(?:documents?|records?)|claim\s+documents?|(?:the\s+)?document")
_DOC = r"(?:(?:the|our|a|an|this)\s+)?(?:%s|%s)" % (_OURS, _OTHER)
_DATED = r"(?:\s+dated\s+[\w./-]+(?:\s+\d{4})?)?(?:\s*\((?:Annexure|Annex)[^)]*\))?"
_LEAD_RE = re.compile(
    r"^(?P<lead>(?:As\s+per|According\s+to|As\s+(?:recorded|mentioned|stated|noted|reported|"
    r"described|shown|given|per\s+the\s+details)\s+in|In|From|Per)\s+(?P<doc>%s)%s\s*,?\s+)"
    % (_DOC, _DATED), re.I)
_SUBJECT_RE = re.compile(
    r"^(?P<lead>(?P<doc>%s)%s\s+(?:records?|recorded|states?|stated|shows?|showed|mentions?|mentioned|"
    r"notes?|noted|reports?|reported|indicates?|indicated|describes?|described|gives?|gave|lists?|"
    r"listed|confirms?|confirmed|reveals?|revealed)(?:\s+that)?\s+)" % (_DOC, _DATED), re.I)
_TRAIL_RE = re.compile(
    r",?\s*(?:as\s+(?:per|recorded\s+in|mentioned\s+in|stated\s+in|noted\s+in|reported\s+in|"
    r"given\s+in|shown\s+in|described\s+in)|according\s+to|in|per)\s+(?P<doc>%s)%s(?=\s*[.,;]|$)"
    % (_DOC, _DATED), re.I)
_ANNEX_RE = re.compile(r"\s*\((?:see\s+)?(?:Annexure|Annex)[^)]*\)", re.I)
_EXTRACTION_RE = re.compile(
    r"\b(?:the\s+)?(?:uploaded|attached|extracted)\s+(?:document|records?|text|file)s?\s+"
    r"(?:shows?|states?|records?|indicates?)(?:\s+that)?\s+", re.I)

# a clause that already names who says it keeps that attribution
_OWN_ATTRIBUTION_RE = re.compile(
    r"^(?:the\s+insured|insured|M/s\.?|Mr\.?|Mrs\.?|Ms\.?|Shri|Smt\.?|the\s+(?:insured'?s|claimant|"
    r"representative|witness|checker|security|supervisor|manager|owner|fire\s+brigade|police|"
    r"earlier\s+surveyor|previous\s+surveyor|surveyor)|it\s+(?:was|is|has\s+been)\s+(?:reported|stated|"
    r"informed|understood|learnt|learned|mentioned|submitted)|we\b|our\b|during\s+our)", re.I)
# a physical condition / inspection finding (what a survey record of ours may evidence)
_OBSERVATION_RE = re.compile(
    r"\b(?:observed|found|noticed|seen|inspected|damaged|burnt|burned|charred|collapsed|broken|"
    r"displaced|melted|deformed|destroyed|scorched|soot|smoke[- ]stained|restricted|inaccessible|"
    r"segregat\w+|photograph\w*|videos?|condition)\b", re.I)
# an account of how the event happened -- never our observation
_ACCOUNT_RE = re.compile(
    r"\b(?:started|broke\s+out|originated|caused|cause|short[- ]circuit|informed|called|"
    r"noticed\s+by|discovered|extinguish\w*|brought\s+under\s+control|spread|reportedly|"
    r"alleged\w*|suspected|claimed|intimated)\b", re.I)


def _lower_first(s: str) -> str:
    return s[:1].lower() + s[1:] if s[:2] != s[:2].upper() or len(s) < 2 else s


def _upper_first(s: str) -> str:
    return s[:1].upper() + s[1:]


def _is_ours(doc: str, ours_available: bool) -> bool:
    return ours_available and bool(re.fullmatch(r"(?:(?:the|our|a|an|this)\s+)?" + _OURS, doc.strip(), re.I))


def deattribute_sentence(sentence: str, ours_available: bool,
                         keep: Optional["re.Pattern"] = None) -> Tuple[str, Optional[Dict[str, str]]]:
    """One sentence without a document name, its attribution kept. (text, change record|None).
    `keep` names documents whose citation stays (a purview's contractual references)."""
    if keep is not None:
        _m = _LEAD_RE.match(sentence) or _SUBJECT_RE.match(sentence) or _TRAIL_RE.search(sentence)
        if _m and keep.search(_m.group("doc")):
            return sentence, None
    s = sentence
    orig = sentence
    basis = ""
    s = _ANNEX_RE.sub("", s)
    s = _EXTRACTION_RE.sub("", s)
    m = _LEAD_RE.match(s) or _SUBJECT_RE.match(s)
    if m and not _LEAD_RE.match(s) and not re.search(r"\bthat\s*$", m.group("lead"), re.I):
        # 'The repair record notes installation of ...' carries a noun phrase, not a clause:
        # 'It was reported that installation of ...' is no sentence -- left as written (the
        # composed report names it as a document reference for the surveyor)
        return orig, None
    if m:
        doc, rest = m.group("doc"), s[m.end():].strip()
        if not rest:
            return orig, None
        if _OWN_ATTRIBUTION_RE.match(rest):
            s, basis = _upper_first(rest), "own_attribution_kept"
        elif _is_ours(doc, ours_available) and _OBSERVATION_RE.search(rest) and not _ACCOUNT_RE.search(rest):
            s, basis = "During our survey, we observed that " + _lower_first(rest), "our_survey_record"
        else:
            s, basis = "It was reported that " + _lower_first(rest), "reported"
    else:
        t = _TRAIL_RE.search(s)
        if t:
            doc = t.group("doc")
            head = (s[:t.start()] + s[t.end():]).strip()
            head = re.sub(r"\s+([.,;])", r"\1", head)
            if _OWN_ATTRIBUTION_RE.match(head):
                s, basis = head, "own_attribution_kept"
            elif _is_ours(doc, ours_available) and _OBSERVATION_RE.search(head) and not _ACCOUNT_RE.search(head):
                s, basis = head, "our_survey_record"
            else:
                s, basis = "It was reported that " + _lower_first(head), "reported"
            doc_name = doc
        else:
            doc_name = ""
    if s == orig:
        return orig, None
    s = re.sub(r"\s{2,}", " ", s).strip()
    s = re.sub(r"\s+([.,;:])", r"\1", s)
    s = _upper_first(s)
    return s, {"original": orig, "text": s, "basis": basis or "citation_removed"}


def _sentences(text: str) -> List[str]:
    from backend.rag.report_text import split_sentences
    return split_sentences(text)


def deattribute(text: str, ours_available: bool,
                keep: Optional["re.Pattern"] = None) -> Tuple[str, List[Dict[str, str]]]:
    """Every paragraph / bullet line of `text`, structure kept (markers, line breaks)."""
    changes: List[Dict[str, str]] = []
    out_lines = []
    for line in str(text or "").split("\n"):
        mk = re.match(r"^(\s*(?:[•◦➤\-*]|\d+[.)])\s+)", line)
        marker, body = (mk.group(1), line[mk.end():]) if mk else ("", line)
        if not body.strip():
            out_lines.append(line)
            continue
        parts = []
        for sent in _sentences(body) or [body]:
            new, rec = deattribute_sentence(sent, ours_available, keep)
            parts.append(new)
            if rec:
                changes.append(rec)
        out_lines.append(marker + " ".join(p for p in parts if p))
    return "\n".join(out_lines), changes


# ── section boundaries ─────────────────────────────────────────────────────────────
# About the Insured: the business only -- never the incident, its damage or the money roles.
# (The statement on record is testimony attribution, never a 'document name' above.)
_INCIDENT_RE = re.compile(
    r"\b(?:fire\s+(?:broke|started|occurred|spread)|broke\s+out|the\s+incident|occurred\s+on|date\s+of\s+loss|"
    r"damaged\s+(?:by|due\s+to|in)|burnt|burned|charred|collapsed|destroyed\s+(?:by|in)|"
    r"reserve|estimated\s+loss|sum\s+insured|excess|deductible|short[- ]circuit)\b", re.I)
_CONSTRUCTION_OFF_RE = re.compile(
    r"\b(?:fire\s+(?:broke|started|occurred|spread)|broke\s+out|incident|extinguish\w*|fire\s+brigade|"
    r"claim(?:ed)?|reserve|estimate|sum\s+insured|excess|cover(?:ed|age)?|stock|yarn|goods|"
    r"damaged?|burnt|burned|charred|collapsed|destroyed)\b", re.I)
_NATURE_OFF_RE = re.compile(
    r"\b(?:appoint\w*|instruction|we\s+(?:visited|attended)|visit(?:ed)?\s+on|meeting|minutes|"
    r"sum\s+insured|excess|deductible|reserve|provision|liability|admissib\w*|"
    r"(?:estimated|intimated)\s+loss\s+of\s+Rs|claim\s+(?:amount|of\s+Rs)|LOR|documents?\s+"
    r"(?:requested|submitted|awaited))\b", re.I)
_BOUNDARY = {"about_the_insured": _INCIDENT_RE, "fire_construction": _CONSTRUCTION_OFF_RE,
             "fire_nature_extent": _NATURE_OFF_RE}


def enforce_boundary(key: str, text: str) -> Tuple[str, List[str]]:
    """Drop sentences outside the section's job; never empties a section completely."""
    rx = _BOUNDARY.get(key)
    if not rx or not str(text or "").strip():
        return text, []
    paras, moved = [], []
    for para in str(text).split("\n\n"):
        kept = []
        for s in _sentences(para) or [para]:
            (moved if rx.search(s) else kept).append(s)
        if kept:
            paras.append(" ".join(kept))
    if not paras:                       # the whole section was off-scope: keep it, name it
        return text, []
    return "\n\n".join(paras), moved


def _manual(prov: Dict[str, Any], key: str) -> bool:
    return str((prov.get(key) or {}).get("source") or "") in _MANUAL


def apply(fields: Dict[str, Any], prov: Dict[str, Any], ours_available: bool) -> List[Dict[str, Any]]:
    """The read-path pass over the Fire ILA narrative keys (after the evidence guard).
    Idempotent; a surveyor's text is never touched. Returns the change records."""
    log: List[Dict[str, Any]] = []
    for key in NAME_FREE_KEYS:
        val = fields.get(key)
        if not isinstance(val, str) or not val.strip() or _manual(prov, key):
            continue
        new, changes = deattribute(val, ours_available,
                                   _CONTRACT_DOC_RE if key.startswith("fire_pp_") else None)
        new, moved = enforce_boundary(key, new)
        for c in changes:
            log.append(dict(c, section=key, code="DOCUMENT_NAME_REMOVED"))
        for s in moved:
            log.append({"section": key, "code": "SECTION_BOUNDARY_MOVED", "text": s,
                        "basis": "outside the section's contract; retained for surveyor review"})
        if new != val:
            fields[key] = new
            prov[key] = dict(prov.get(key) or {}, contract="fire_ila_contract")
    if log:
        old = []
        try:
            old = json.loads(fields.get(LOG_KEY) or "[]")
        except (TypeError, ValueError):
            old = []
        seen = {json.dumps(x, sort_keys=True) for x in old}
        fields[LOG_KEY] = json.dumps(old + [x for x in log if json.dumps(x, sort_keys=True) not in seen],
                                     ensure_ascii=False)
    return log


# ── observations: numbered, visit-wise, at most MAX_POINTS ─────────────────────────
VISIT_HEADING_RE = re.compile(r"^\s*Visit\s+(\d+)\s*[—–-]\s*Dated\s*:?\s*([\d./-]+)\s*$", re.I)
_ORDINALS = {"first": 1, "initial": 1, "second": 2, "subsequent": 2, "third": 3, "fourth": 4, "fifth": 5}


def _dot_date(d) -> str:
    return "%02d.%02d.%04d" % (d[2], d[1], d[0])


def heading(n: int, date) -> str:
    return "Visit %d — Dated: %s" % (n, _dot_date(date))


def _visit_of(point: str, visits: Sequence[Dict[str, Any]]) -> Optional[int]:
    """The 0-based visit a point names by its date or its ordinal, else None."""
    from backend.rag.survey_visits import dates_of
    ds = {tuple(d[:3]) if isinstance(d, (tuple, list)) else (d.year, d.month, d.day) for d in dates_of(point)}
    for i, v in enumerate(visits):
        if ds & {tuple(x) for x in v.get("dates") or []}:
            return i
    m = re.search(r"\b(first|initial|second|subsequent|third|fourth|fifth)\s+(?:visit|survey|inspection)\b",
                  point, re.I)
    if m:
        n = _ORDINALS[m.group(1).lower()]
        if m.group(1).lower() == "subsequent":
            n = 2 if len(visits) >= 2 else 1
        return min(n, len(visits)) - 1
    return None


def parse_points(text: str) -> Tuple[List[str], List[Tuple[int, str]]]:
    """A printed / edited Observations text -> (points, [(start index, heading)])."""
    points, groups = [], []
    for ln in str(text or "").split("\n"):
        ln = ln.strip()
        if not ln:
            continue
        if VISIT_HEADING_RE.match(ln):
            groups.append((len(points), ln))
            continue
        points.append(re.sub(r"^\s*(?:[•➤◦\-*]|\d+[.)])\s*", "", ln).strip())
    return [p for p in points if p], groups


def observation_points(points: List[str], visits: Sequence[Dict[str, Any]],
                       limit: int = MAX_POINTS) -> Dict[str, Any]:
    """{'items', 'groups': [(start, heading)], 'held'} -- visit grouping only with >= 2
    verified visits; the order inside a visit is kept; numbering is continuous."""
    pts = [p for p in points if str(p).strip()]
    groups: List[Tuple[int, str]] = []
    if len(visits) >= 2:
        buckets: List[List[str]] = [[] for _ in visits]
        cur = 0
        for p in pts:
            v = _visit_of(p, visits)
            if v is not None:
                cur = v
            buckets[cur].append(p)
        pts = []
        for i, b in enumerate(buckets):
            if not b:
                continue
            d = (visits[i].get("dates") or [None])[0]
            if d:
                groups.append((len(pts), heading(i + 1, d)))
            pts.extend(b)
    held = pts[limit:]
    pts = pts[:limit]
    groups = [(s, h) for s, h in groups if s < len(pts)]
    return {"items": pts, "groups": groups, "held": held}


def render_points(items: Sequence[str], groups: Sequence[Tuple[int, str]]) -> str:
    """The Builder's text of the section (the same form the report prints)."""
    heads = dict(groups)
    out = []
    for i, p in enumerate(items):
        if i in heads:
            out.append(heads[i])
        out.append("%d. %s" % (i + 1, p))
    return "\n".join(out)


# ── static wording ─────────────────────────────────────────────────────────────────
def static_findings(sections: Sequence[Dict[str, Any]], protected: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """The approved fixed wording must stand in the composed report. A difference that is
    not the surveyor's own edit is a CRITICAL release item (never rewritten here)."""
    from backend.api import report as R
    protected = set(protected)
    by = {s.get("key"): s for s in sections if isinstance(s, dict)}
    out = []

    def text_of(key):
        s = by.get(key) or {}
        return " ".join(str(x) for x in (s.get("paras") or s.get("items") or []))

    def stem(t):
        return re.sub(r"\s+", " ", t.split("{")[0]).strip()

    checks = [
        ("provision", stem(R.FIRE_PROVISION_TEXT)),
        ("status", stem(R.FIRE_LOR_STATUS)),
    ]
    for key, want in checks:
        if key in by and key not in protected and want not in re.sub(r"\s+", " ", text_of(key)):
            out.append(_finding("STATIC_WORDING_ALTERED", key,
                                "The approved standard wording of this section is not printed: %r" % want))
    if "declaration" in by and list(by["declaration"].get("paras") or []) != list(R.FIRE_DECLARATION):
        out.append(_finding("STATIC_WORDING_ALTERED", "declaration", "The approved declaration was altered."))
    pp = by.get("policy_particulars")
    if pp is not None and pp.get("intro") != R._FIRE_PP_INTRO:
        out.append(_finding("STATIC_WORDING_ALTERED", "policy_particulars",
                            "The approved Policy Particulars introduction was altered."))
    pv = by.get("purview")
    titles = [s.get("title") for s in (pv or {}).get("subsections") or []]
    want_t = ["CAUSE OF LOSS", "POLICY VALIDITY", "PLACE (RISK LOCATION)", "PROPERTY (ITEM COVERED)",
              "RISK OCCUPANCY", "INSURABLE INTEREST"]
    if pv is not None and titles[:6] != want_t and not protected & {"purview"}:
        out.append(_finding("STATIC_WORDING_ALTERED", "purview",
                            "The six approved Policy Purview subsections are not printed in order."))
    return out


def _finding(code, section, detail, severity="critical"):
    return dict(code=code, section=section, severity=severity, category="Fire ILA static wording",
                detail=detail, text="", values=[], evidence=[],
                action="Restore the approved wording or record the surveyor's attributed decision.")


def observation_finding(held: Sequence[str]) -> List[Dict[str, Any]]:
    if not held:
        return []
    return [dict(code="OBSERVATIONS_OVER_LIMIT", section="observations", severity="major",
                 category="Fire ILA section contract",
                 detail="Observations & Findings prints at most %d points; %d further point(s) are held "
                        "for review: %s" % (MAX_POINTS, len(held), " | ".join(held)[:900]),
                 text="", values=list(held), evidence=[],
                 action="Merge, replace or drop the held points in the Report Builder; nothing was printed for them.")]


if __name__ == "__main__":
    # minimal self-check (the maintained suite is tools/test_fire_ila_narrative_contract.py)
    t, c = deattribute("As per JIR, the roof was found damaged.", True)
    assert t == "During our survey, we observed that the roof was found damaged.", t
    t, c = deattribute("As per JIR, the fire started in the packing area.", True)
    assert t.startswith("It was reported that the fire started"), t
    t, c = deattribute("According to the MOM, the Insured stated that power was off.", True)
    assert t == "The Insured stated that power was off.", t
    print("ok")
