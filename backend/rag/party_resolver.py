"""backend/rag/party_resolver.py — insured / insurer / address CANDIDATES, resolved
by the CONTRACTUAL relationship. Zero AI, deterministic, idempotent; COMMON to
every department.

A candidate is what one source says about a party:
  {party_role, legal_name, address, address_type, source_document, source_page,
   policy_no, claim_no, document_role, confidence, relationship}

relationship -- how the source relates to THIS report's (primary) policy:
  case_record     the website / API case record
  primary_policy  a document naming the primary policy number
  primary_schedule the document read AS the primary policy's schedule
  related_policy  a document naming ANOTHER policy number (never the header)
  unpaired        a claim document naming no policy number
address_type -- what the printed label in front of the address says it is:
  issuing (issuing / servicing / divisional / branch office, a claims team),
  registered (registered / corporate / head office), risk (risk location /
  insured premises), correspondence (mailing / insured's address), unspecified,
  appointment (the appointing insurer mail's own signature block, Fire ILA).

Decisions (the website API's legal NAME still wins, report_text.merge_party):
  INSURER ADDRESS  the API's when it gives one; else (Fire ILA) the office of the
                   insurer's own APPOINTMENT correspondence -- the address in the
                   signature of the mail that appoints the surveyor, i.e. the office
                   handling this claim; else ONE issuing / servicing
                   address tied to the primary policy; else ONE plausible
                   (non-registered) address; a registered office only when it is
                   the only address. Two addresses of the deciding tier that differ
                   -> INSURER_ADDRESS_CONFLICT, the address left for the surveyor.
                   The surveyor's own office, a broker's, the insured's address and
                   the loss location are never an insurer candidate (Fire ILA).
  INSURED NAME     the API's; the primary schedule's named insured disagreeing
                   materially -> INSURED_IDENTITY_CONFLICT (both values, no guess).
  INSURED ADDRESS  never an address the documents print only as the RISK location.
  RELATED POLICY   its insurer / office never reaches the primary header.
Notes go to `_fact_conflicts` (surveyor-only, "Documents disagree"); the
candidates to `_party_candidates` (surveyor-only JSON). Nothing is printed.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

CANDIDATES_KEY = "_party_candidates"
INSURED_CONFLICT = "INSURED_IDENTITY_CONFLICT"
INSURER_ADDR_CONFLICT = "INSURER_ADDRESS_CONFLICT"
_TAGS = (INSURED_CONFLICT, INSURER_ADDR_CONFLICT)

_LABELS = (
    ("issuing", re.compile(r"(?:policy\s+)?issuing\s+office|(?:policy\s+)?servicing\s+office|"
                           r"divisional\s+office|branch\s+office|operating\s+office|regional\s+office|"
                           r"claims?\s+(?:team|hub|department|cell|office|servicing)|\bD\.\s?O\.|"
                           r"\bB\.\s?O\.", re.I)),
    ("registered", re.compile(r"regd\.?\s*office|registered\s+office|corporate\s+office|"
                              r"head\s+office|corp\.?\s*office|\bH\.\s?O\.", re.I)),
    ("risk", re.compile(r"risk\s+location|location\s+of\s+risk|premises\s+address|property\s+"
                        r"address|risk\s+address|insured\s+premises|situation\s+of\s+risk|"
                        r"location\s+of\s+(?:the\s+)?property", re.I)),
    ("correspondence", re.compile(r"(?:mailing|correspondence|communication|postal)\s+address|"
                                  r"address\s+of\s+(?:the\s+)?insured|insured'?s?\s+address", re.I)),
)
_LEGAL_NOISE = re.compile(r"\b(?:m\s*/\s*s|messrs|ltd|limited|pvt|private|llp|inc|co|company|"
                          r"corporation|the)\b\.?", re.I)


def _alnum(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def _tokens(s: str) -> set:
    return {w for w in _alnum(s).split() if len(w) > 1}


def name_key(name: str) -> set:
    """The words of a legal / personal name, honorifics and legal forms aside."""
    from backend.rag.report_text import person_name_core
    return _tokens(_LEGAL_NOISE.sub(" ", person_name_core(name) or str(name or "")))


def same_name(a: str, b: str) -> bool:
    """One name is the other, or the other completed ('Asha Rani' / 'Asha Rani
    Verma'): every word of the shorter is in the longer."""
    ka, kb = name_key(a), name_key(b)
    return bool(ka and kb and (ka <= kb or kb <= ka))


def _pin(s: str) -> str:
    m = re.search(r"(?<!\d)(\d{3})\s?(\d{3})(?!\d)", str(s or ""))
    return m.group(1) + m.group(2) if m else ""


def same_address(a: str, b: str) -> bool:
    """The same place: equal PINs where both print one; else one address's words
    all inside the other's ('Patna' / '6th Floor, ..., Patna 800001')."""
    pa, pb = _pin(a), _pin(b)
    if pa and pb:
        return pa == pb
    ta, tb = _tokens(a), _tokens(b)
    return bool(ta and tb and (ta <= tb or tb <= ta))


def address_type(address: str, text: str) -> str:
    """What the label printed just before the address calls it (see module doc).
    The address is found by its first line; 'unspecified' when unlabelled or not
    found in the source text. A label printed inside the address itself
    ('Registered Office: ...') says it first."""
    for kind, lrx in _LABELS:
        if lrx.search(str(address or "")[:60]):
            return kind
    first = _alnum(str(address or "").split("\n")[0])[:24]
    flat = _alnum(text)
    if not first or first not in flat:
        return "unspecified"
    # the same place in the raw text: search the raw text for the first word run
    words = first.split()[:3]
    rx = re.compile(r"\W+".join(re.escape(w) for w in words), re.I)
    m = rx.search(str(text or ""))
    if not m:
        return "unspecified"
    before = str(text)[max(0, m.start() - 160):m.start()]
    hit = None
    for kind, lrx in _LABELS:
        for lm in lrx.finditer(before):
            if hit is None or lm.end() > hit[1]:
                hit = (kind, lm.end())
    return hit[0] if hit else "unspecified"


def candidates(repo: Dict[str, Any], fields: Dict[str, Any], api_fields: Dict[str, Any],
               doc_texts: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Every party candidate the case record and the documents state."""
    from backend.rag.report_text import split_party
    from backend.rag.repo_fill import _schedule_docs, _same_policy
    primary = str((fields or {}).get("policy_no") or "").strip()
    sched = _schedule_docs(repo or {}) if repo else set()
    texts = dict(doc_texts or {})
    if repo and not texts:
        from backend.rag.narrative_guard import passages_from_bundle
        for d, _p, t in passages_from_bundle(str(repo.get("_cache_bundle") or "")):
            texts[d] = texts.get(d, "") + "\n" + t
    out: List[Dict[str, Any]] = []
    for role in ("insured", "insurer"):
        api = str((api_fields or {}).get(role) or "").strip()
        if api:
            n, a = split_party(api)
            out.append({"party_role": role, "legal_name": n, "address": a,
                        "address_type": "case_record" if a else "", "source_document": "case record",
                        "source_page": None, "policy_no": primary, "claim_no": "",
                        "document_role": "api", "confidence": "authoritative",
                        "relationship": "case_record"})
    for doc, d in ((repo or {}).get("documents") or {}).items():
        f = d.get("fields") or {}
        pol = str(f.get("policy_no") or "").strip()
        if pol and primary:
            rel = "primary_policy" if _same_policy(pol, primary) else "related_policy"
        else:
            rel = "primary_schedule" if doc in sched else "unpaired"
        if doc in sched and rel != "related_policy":
            rel = "primary_schedule"
        for role in ("insured", "insurer"):
            v = f.get(role)
            if not isinstance(v, str) or not v.strip():
                continue
            n, a = split_party(v)
            a = _strip_own_name(a, n)
            pages = (d.get("field_pages") or {}).get(role)
            out.append({"party_role": role, "legal_name": n, "address": a,
                        "address_type": address_type(a, texts.get(doc, "")) if a else "",
                        "source_document": doc,
                        "source_page": pages[0] if isinstance(pages, list) and pages else pages,
                        "policy_no": pol, "claim_no": str(f.get("claim_no") or ""),
                        "document_role": "policy_schedule" if doc in sched
                        else str(d.get("doc_type") or "").lower(),
                        "confidence": "extracted", "relationship": rel})
    return out


# The insurer's OFFICES as a document's own text labels them -- the labels the legacy insurer
# fill searched in pages it selected by FILE NAME, read here in every document's content:
# each match is a candidate whose address type is its label's (Fire ILA).
# A label counts only with its own separator (':' / '-' / a line break) before the address:
# a label wrapped into another column's text ('... office and Correspondence address for
# Verma Complex') names no address of its own and is left to the extraction.
_SEP = r"\s*(?:[:\-–]\s*|\n\s*)([^\n]{15,400})"
_OFFICE_RES = (
    ("registered", re.compile(r"(?:Registered\s+(?:and\s+Head\s+)?Office|Regd\.?\s+Office|Corporate\s*&?\s*"
                              r"Registered\s+Office|Head\s+Office|Corporate\s+Office)" + _SEP, re.I)),
    ("issuing", re.compile(r"(?:Policy\s+issuing\s+office(?:\s+and\s+Correspondence\s+address)?|Servicing\s+Branch\s+"
                           r"Office|Branch\s+Office\s+Address|Issuing\s+Office)" + _SEP, re.I)),
    ("correspondence", re.compile(r"(?<!and\s)Correspondence\s+address" + _SEP, re.I)),
)
_LEAD_LABEL_RE = re.compile(r"^(?:Regd\.?\s+Office|Registered\s+(?:and\s+Head\s+)?Office|Head\s+Office|Corporate\s+"
                            r"Office|Issuing\s+Office|Correspondence\s+address)\s*[:\-–]?\s*", re.I)
_ID_LABEL_RE = re.compile(r"^(?:(?:policy|reference|ref|receipt|customer\s+id|certificate|proposal|"
                          r"claim|invoice)\s*(?:no\.?|number|#|id)\s*[:\-]?\s*[A-Z0-9][A-Z0-9/\-.]*\s*)+", re.I)
_INSURER_NAME_RE = re.compile(r"\b([A-Z][A-Za-z\s&\.]{2,60}?(?:General\s+)?Insurance(?:\s+Company)?\s+"
                              r"(?:Limited|Ltd\.?))", re.I)
_LETTERHEAD_ADDR_RE = re.compile(r"([A-Z0-9][^\n]{15,300}\d{6}(?:\s*\([A-Za-z]+\))?)")


def office_candidates(repo: Dict[str, Any], fields: Dict[str, Any],
                      doc_texts: Dict[str, str]) -> List[Dict[str, Any]]:
    """The insurer office addresses each document's OWN text labels (registered / head /
    corporate office, issuing / servicing office, correspondence address) and a letterhead
    (the insurer's name with a PIN line under it, at the document's head): one candidate
    per labelled address, typed by its label, related to the primary policy like any other
    candidate. Content only -- a file name selects nothing."""
    from backend.rag.repo_fill import _schedule_docs, _same_policy
    from backend.rag.report_prefetch import _strict_addr_clean
    primary = str((fields or {}).get("policy_no") or "").strip()
    sched = _schedule_docs(repo or {}) if repo else set()
    docs = (repo or {}).get("documents") or {}
    out: List[Dict[str, Any]] = []

    def add(doc: str, name: str, block: str, kind: str) -> None:
        addr = _LEAD_LABEL_RE.sub("", _strict_addr_clean(re.sub(r"\s*\n\s*", " ", block)) or "").strip()
        addr = _ID_LABEL_RE.sub("", addr).strip(" ,:-")
        if not addr or len(addr) <= 15 or not re.search(r"\d", addr):
            return
        pol = str(((docs.get(doc) or {}).get("fields") or {}).get("policy_no") or "").strip()
        rel = (("primary_policy" if _same_policy(pol, primary) else "related_policy") if pol and primary
               else "primary_schedule" if doc in sched else "unpaired")
        if doc in sched and rel != "related_policy":
            rel = "primary_schedule"
        c = {"party_role": "insurer", "legal_name": name, "address": addr, "address_type": kind,
             "source_document": doc, "source_page": None, "policy_no": pol, "claim_no": "",
             "document_role": "labelled_office", "confidence": "labelled", "relationship": rel}
        if not any(x["source_document"] == doc and x["address"] == addr for x in out):
            out.append(c)
    from backend.rag.repo_fill import content_key
    import hashlib
    # in the documents' CONTENT order (never their names'): a candidate's position decides a
    # tie of wordings and the order a conflict note names them in
    order = lambda kv: content_key(repo, kv[0]) if kv[0] in docs else hashlib.md5(
        str(kv[1] or "").encode("utf-8", "ignore")).hexdigest()
    for doc, text in sorted((doc_texts or {}).items(), key=order):
        text = str(text or "")
        for kind, rx in _OFFICE_RES:
            for m in rx.finditer(text):
                if _NOT_INSURER_RE.search(text[max(0, m.start() - 250):m.start()]):
                    continue               # the surveyor's / a broker's own office, never the insurer's
                block = m.group(1)
                nm = _INSURER_NAME_RE.search(block[:300])
                add(doc, nm.group(1).strip() if nm else "", block[nm.end():] if nm else block, kind)
        head = text.lstrip()[:1500]
        nm = _INSURER_NAME_RE.search(head)
        if nm:
            am = _LETTERHEAD_ADDR_RE.search(head[nm.end():nm.end() + 1500])
            if am:
                add(doc, nm.group(1).strip(), am.group(1), address_type(am.group(1), text))
    return out


# A block written by the surveyor or a broker (their signature / letterhead): its
# office is never the insurer's.
_NOT_INSURER_RE = re.compile(r"\bsurveyors?\b|\bloss\s+assessors?\b|\binsurance\s+brok(?:ers?|ing)\b|"
                             r"\bbrokers?\s+(?:pvt|private|limited|ltd)\b", re.I)
_MAIL_FROM_RE = re.compile(r"(?im)^\W{0,3}f?rom\s*:")
# the insurer's appointment of the surveyor (repo_fill._APPOINT_RE's words)
_APPOINT_RE = re.compile(r"\b(?:hereby\s+)?(?:appoint(?:ed|ing)?|depute[ds]?|assign(?:ed)?|nominat(?:e|ed))\s+"
                         r"(?:you|m/s\.?|the\s+surveyor|your\s+(?:firm|office))\b|"
                         r"\byou\s+(?:are|have\s+been)\s+(?:hereby\s+)?(?:appointed|deputed|assigned|nominated)\b", re.I)
_PIN_LINE_RE = re.compile(r"(?<!\d)\d{3}\s?\d{3}(?!\d)")
_CONTACT_LINE_RE = re.compile(r"^\W*(?:e-?mail|contact|tel|ph(?:one)?|mob(?:ile)?|fax|www\.|https?:|cin\b|gst)",
                              re.I)


def appointment_candidates(repo: Dict[str, Any], fields: Dict[str, Any],
                           doc_texts: Dict[str, str]) -> List[Dict[str, Any]]:
    """The insurer office of the mail that APPOINTS the surveyor: in that mail (from its
    'From:' header to the next one), the signature block naming the insurer -- its legal
    name line and the address lines under it, up to the line carrying a PIN. The office
    that instructs the survey is the office handling the claim. Content only; one
    candidate per distinct office, typed `appointment`."""
    from backend.rag.repo_fill import _same_policy, content_key
    primary = str((fields or {}).get("policy_no") or "").strip()
    insurer = split_name(str((fields or {}).get("insurer") or ""))
    docs = (repo or {}).get("documents") or {}
    out: List[Dict[str, Any]] = []
    order = lambda kv: content_key(repo, kv[0]) if kv[0] in docs else kv[0]
    for doc, text in sorted((doc_texts or {}).items(), key=order):
        text = str(text or "")
        for m in _APPOINT_RE.finditer(text):
            starts = [x.start() for x in _MAIL_FROM_RE.finditer(text)]
            begin = max([s for s in starts if s <= m.start()] or [0])
            end = min([s for s in starts if s > m.end()] or [len(text)])
            eol = text.find("\n", begin)
            if _NOT_INSURER_RE.search(text[begin:eol if eol >= 0 else len(text)]):
                continue                    # a mail the surveyor or a broker wrote (its From line)
            lines = text[m.end():end].split("\n")
            for i, ln in enumerate(lines):
                nm = _INSURER_NAME_RE.search(ln)
                if not nm or (insurer and not same_name(insurer, nm.group(1))):
                    continue
                addr: List[str] = []
                for nxt in lines[i + 1:i + 7]:
                    s = nxt.strip(" ,")
                    if s and not re.search(r"[A-Za-z0-9]", s):
                        continue                # a rule / separator line
                    if not s or _CONTACT_LINE_RE.match(s):
                        break
                    addr.append(s)
                    if _PIN_LINE_RE.search(s):
                        break
                if not addr or not _PIN_LINE_RE.search(addr[-1]):
                    continue
                address = ", ".join(addr)
                pol = str(((docs.get(doc) or {}).get("fields") or {}).get("policy_no") or "").strip()
                rel = ("related_policy" if pol and primary and not _same_policy(pol, primary)
                       else "primary_policy" if pol else "unpaired")
                if not any(same_address(c["address"], address) for c in out):
                    out.append({"party_role": "insurer", "legal_name": nm.group(1).strip(), "address": address,
                                "address_type": "appointment", "source_document": doc,
                                "source_page": _page_of(repo, doc, addr[0]), "policy_no": pol, "claim_no": "",
                                "document_role": "appointment_correspondence", "confidence": "labelled",
                                "relationship": rel})
                break
    return out


def split_name(party: str) -> str:
    from backend.rag.report_text import split_party
    return split_party(party)[0]


def _page_of(repo: Dict[str, Any], doc: str, snippet: str) -> Optional[int]:
    """The page of `doc` (narrative bundle) whose text carries `snippet`; None when unknown."""
    from backend.rag.narrative_guard import passages_from_bundle
    key = _alnum(snippet)[:30]
    for d, page, t in passages_from_bundle(str((repo or {}).get("_cache_bundle") or "")):
        if d == doc and key and key in _alnum(t):
            return page
    return None


def _same_place_strict(a: str, b: str) -> bool:
    """The SAME address, not merely the same postal area: equal PINs where both print
    one and most of the shorter address's words in the other."""
    pa, pb = _pin(a), _pin(b)
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb or (pa and pb and pa != pb):
        return False
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return len(small & big) >= max(2, 0.6 * len(small))


def _strip_own_name(address: str, name: str) -> str:
    """An address whose first words repeat the party's own name ('Example
    General Insurance CBO 1 ...') without them; nothing else changes."""
    nk = name_key(name) | {"insurance", "company", "co", "ltd", "limited", "general"}
    words = str(address or "").split(" ")
    k = 0
    while k < len(words) and _alnum(words[k]) and set(_alnum(words[k]).split()) <= nk:
        k += 1
    return " ".join(words[k:]).lstrip(" ,") if 2 <= k < len(words) else address


def _distinct(cands: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One candidate per PLACE (the most complete wording of it)."""
    groups: List[List[Dict[str, Any]]] = []
    for c in cands:
        for g in groups:
            if same_address(c["address"], g[0]["address"]):
                g.append(c)
                break
        else:
            groups.append([c])
    return [max(g, key=lambda c: len(c["address"])) for g in groups]


def resolve(cands: List[Dict[str, Any]], current: Dict[str, str], fire: bool = False) -> Dict[str, Any]:
    """{'insurer_address': str | None, 'insured_address': str | None, 'notes': [...]}
    -- None leaves the current value alone; '' clears it for the surveyor.

    `fire` (Fire ILA): with no address in the case record, the insurer's address is ALWAYS
    the one the documents' content supports, by authority (issuing / servicing, then a
    plausible unlabelled one, a registered office only alone) -- the address a legacy fill
    appended to the case record's name (pages it chose by FILE NAME) is never kept for
    itself; no supported address prints no address."""
    out: Dict[str, Any] = {"insurer_address": None, "insured_address": None, "notes": [], "insurer_basis": None}
    usable = [c for c in cands if c["relationship"] != "related_policy"]
    # ── insurer address ──
    api = [c for c in usable if c["party_role"] == "insurer" and c["relationship"] == "case_record"]
    if not (api and api[0]["address"]):
        docs = [c for c in usable if c["party_role"] == "insurer" and c["address"]
                and c["relationship"] != "case_record"]
        if fire:
            # never the insured's own address or the loss location as the insurer's office
            own = [c["address"] for c in usable if c["party_role"] == "insured" and c["address"]]
            own += [str((current or {}).get(k) or "") for k in ("insured_address", "location_of_loss")]
            docs = [c for c in docs if not any(o and _same_place_strict(c["address"], o) for o in own)]
        appointing = _distinct(c for c in docs if c["address_type"] == "appointment") if fire else []
        issuing = _distinct(c for c in docs if c["address_type"] == "issuing")
        plausible = _distinct(c for c in docs if c["address_type"] != "registered")
        registered = _distinct(c for c in docs if c["address_type"] == "registered")
        pick = appointing or (issuing if issuing else plausible if plausible else registered)
        if len(pick) == 1:
            cur_i = str((current or {}).get("insurer_address") or "").strip()
            # the same place already held (often the fuller wording) stays -- except under the
            # Fire profile, where only the documents' own wording of the place is printed
            if fire or not (cur_i and same_address(cur_i, pick[0]["address"])):
                out["insurer_address"] = pick[0]["address"]
                out["insurer_basis"] = {k: pick[0].get(k) for k in ("address", "address_type", "source_document",
                                                                    "source_page", "document_role")}
        elif not pick and fire:
            out["insurer_address"] = ""
        elif len(pick) > 1:
            out["insurer_address"] = ""
            out["notes"].append("%s: the insurer's policy-handling office is stated differently - %s; "
                                "the surveyor confirms which office the report names" % (
                                    INSURER_ADDR_CONFLICT, " / ".join(
                                        "%s (%s, %s)" % (re.sub(r"\s*\n\s*", ", ", c["address"]),
                                                         c["source_document"], c["address_type"])
                                        for c in pick)))
    # ── insured identity ──
    api_n = next((c["legal_name"] for c in usable if c["party_role"] == "insured"
                  and c["relationship"] == "case_record" and c["legal_name"]), "")
    sch = [c for c in usable if c["party_role"] == "insured" and c["relationship"] == "primary_schedule"
           and c["legal_name"]]
    for c in sch:
        if api_n and not same_name(api_n, c["legal_name"]):
            out["notes"].append("%s: the case record names the insured '%s'; the policy schedule "
                                "(%s) names '%s' - requires confirmation" % (
                                    INSURED_CONFLICT, api_n, c["source_document"], c["legal_name"]))
            break
    # ── insured address: never only a risk location ──
    cur = str((current or {}).get("insured_address") or "").strip()
    api_addr = any(c["address"] for c in usable if c["party_role"] == "insured"
                   and c["relationship"] == "case_record")
    if cur and not api_addr:                 # the case record's own address stands
        ins = [c for c in usable if c["party_role"] == "insured" and c["address"]
               and same_address(c["address"], cur)]
        if ins and all(c["address_type"] == "risk" for c in ins):
            out["insured_address"] = ""
    return out


def apply(fields: Dict[str, Any], prov: Dict[str, Any], repo: Dict[str, Any],
          api_fields: Dict[str, Any], doc_texts: Optional[Dict[str, str]] = None,
          fire: bool = False) -> Dict[str, Any]:
    """Resolve in place: the insurer / insured address decisions, the surveyor
    notes (this writer replaces its own on every run) and the candidates. `fire`: the
    Fire ILA's content-only insurer address (resolve) with the documents' labelled offices
    as candidates too (office_candidates)."""
    from backend.rag.report_text import split_party
    cands = candidates(repo, fields, api_fields, doc_texts)
    if fire:
        cands += office_candidates(repo, fields, doc_texts or {})
        cands += appointment_candidates(repo, fields, doc_texts or {})
    dec = resolve(cands, {"insured_address": split_party(fields.get("insured") or "")[1],
                          "insurer_address": split_party(fields.get("insurer") or "")[1],
                          "location_of_loss": str(fields.get("location_of_loss") or "")}, fire=fire)
    for role in ("insurer", "insured"):
        addr = dec[role + "_address"]
        if addr is None:
            continue
        name = split_party(fields.get(role) or "")[0]
        if not name:
            continue
        fields[role] = name + ("\n" + addr if addr else "")
        fields[role + "_address"] = addr
        prov[role] = dict(prov.get(role) or {}, address_source="party_resolver")
        if role == "insurer":
            # where the printed insurer address comes from (surveyor-only provenance)
            prov["insurer_address"] = dict({"source": "party_resolver"}, **(
                {"basis": dec["insurer_basis"]} if dec.get("insurer_basis") else
                {"basis": "no single supported office; left for the surveyor"}))
    prev = [n.strip() for n in str(fields.get("_fact_conflicts") or "").split(";")
            if n.strip() and not n.strip().startswith(_TAGS)]
    notes = prev + [n.replace(";", ",") for n in dec["notes"]]
    if notes:
        fields["_fact_conflicts"] = "; ".join(notes)
    else:
        fields.pop("_fact_conflicts", None)
    fields[CANDIDATES_KEY] = json.dumps(cands, ensure_ascii=False)
    return dec
