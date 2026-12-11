"""Document-family intelligence for the universal analyser (final functional closure, 2026-12-10).

DETERMINISTIC and offline: no provider, OCR, embedding or network call. Every reading is read from the card's
ORIGINAL passages (`retrieve.passages`: text lines, table rows, cells) and carries its exact locator. Families are
decided by CONTENT (the classifier's verdict is only a hint), so an unclassified document is still read.

  form_readings        a printed form's question | answer rows, an identifier the writer split over two lines next to
                       its label, a date whose digit group an OCR reading split ('29-10-20 26')   [derived candidates]
  ocr_consistency      a scanned value table's own arithmetic: split rupee groups (lakh | thousand | hundreds), a
                       malformed group, the rows against the printed total -- suspect readings are NAMED, never fixed
  identifier_candidates an OCR identifier within a small edit distance of an identifier another document prints
                       natively: an ALTERNATIVE CANDIDATE for review, never a correction
  policy_profile       schedule fields, sum insured / excess lines, the clause tree (sections, clauses, warranties,
                       exclusions, conditions, add-ons, endorsement effects) with exact wording
  incident_profile     FIR / JIR / panchanama / statement: references, dated events BY ROLE, places, parties,
                       quantities, reported vs observed statements, technical findings
  technical_records    SCADA / DGR / meter tables: per row equipment, period, generation (explicit zero vs missing),
                       status, fault code, downtime
  engineering_profile  OEM / service / RCA: make, model, serial, ratings, ratios, materials, original vs replacement,
                       findings, failure mechanism, recommendations

Nothing here is a claim decision, an admissibility verdict, an assessment or a correction of the source. A derived
reading (COMPOSED / NORMALISED / ALTERNATIVE) always keeps the original passage(s) and says what was done to them.
LINE_ARITHMETIC_AUTHORITY_RESTRICTED and DOCUMENT_WIDE_AUTHORITY_RESTRICTED are unconditional: every check is
DIAGNOSTIC_ONLY.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from backend.docint import compare as cmp
from backend.docint import retrieve

FAMILIES_VERSION = "docint-families-1.1"   # 1.1: clause-level reported / observed / not-verified roles, labels only at
#      a field boundary, technical readings compared per timestamp with their difference, full source bindings
AUTHORITY = cmp.AUTHORITY


# ── passages ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _name(card) -> str:
    return (card.get("identification") or {}).get("name") or ""


def _lines(card) -> List[Dict[str, Any]]:
    return [p for p in retrieve.passages(card) if p["kind"] == "TEXT_LINE"]


_BIND = ("document", "document_version_id", "source_hash", "page", "sheet", "line", "cell", "table_id", "row", "column",
         "route")


def _src(p: Dict[str, Any], **extra) -> Dict[str, Any]:
    out = {k: p[k] for k in _BIND if p.get(k) not in (None, "")}
    out["where"] = retrieve.where(p)
    out["text"] = p.get("text", "")[:300]
    out.update(extra)
    return out


def _tables(card) -> List[Dict[str, Any]]:
    """Each table as header texts + filled rows of (text, cell dict); the header is the table's own header row."""
    out = []
    for t in (card.get("full_extraction") or {}).get("tables") or []:
        rows = t.get("rows") or []
        hr = t.get("header_row")
        head = [str(c.get("raw_text") or "").strip() for c in rows[hr]] if isinstance(hr, int) and hr < len(rows) else []
        body = []
        for r, row in enumerate(rows):
            if r == hr:
                continue
            cells = [(str(c.get("raw_text") or c.get("text") or "").strip(), c) for c in row]
            if any(x for x, _ in cells):
                body.append((r + 1, cells))
        out.append(dict(table_id=t.get("table_id"), page=t.get("page"), sheet=t.get("sheet") or "", head=head, rows=body,
                        width=max((len(r) for r in rows), default=0)))
    return out


def _cell_src(card, t, r, c, text) -> Dict[str, Any]:
    ref = c.get("ref") or {}
    p = dict(retrieve._ident(card), page=t["page"], sheet=t["sheet"], table_id=t["table_id"], row=r,
             column=(c.get("col") or 0) + 1 if isinstance(c.get("col"), int) else None,
             cell=ref.get("cell") or ref.get("source_cell"), line=ref.get("line"), text=text,
             route=retrieve._route(card).get((t["page"], t["sheet"] or ""), ""))
    return _src(p)


def _ocr(p) -> bool:
    return str(p.get("route") or "").upper() in ("OCR", "OCR_CACHE") or "ocr" in str(p.get("route") or "").lower()


# ── 1. form readings (derived candidates) ────────────────────────────────────────────────────────────────────────
_QUESTION = re.compile(r"\?\s*$|^\s*(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)]\s+\S")
_SPLIT_DATE = re.compile(r"(?<!\d)(\d{1,2})\s?([./-])\s?(\d{1,2})\s?[./-]\s?(\d{2})\s(\d{2})(?!\d)")
_FRAG = re.compile(r"^\s*([A-Z]{1,4}(?:[-/]\d{1,6}){2,})\s*$")
_LABEL_TAIL = re.compile(r"^\s*(.{2,40}?(?:no|number|ref)\.?)\s*[:.]?\s*:?\s*(\d{4,})\s*$", re.I)


def _short_label(text: str) -> str:
    t = re.sub(r"<br/?>", " ", text)
    t = re.sub(r"^\s*(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)]\s*", "", t).strip()
    return re.sub(r"\s+", " ", t)[:120]


def form_readings(card) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    # (a) a printed form's question | answer rows: the pairing is the TABLE ROW (structural); both cells exact
    for t in _tables(card):
        for r, cells in t["rows"]:
            filled = [(x, c) for x, c in cells if x]
            if len(filled) == 2 and _QUESTION.search(filled[0][0]) and re.search(r"[A-Za-z0-9]", filled[1][0]):
                out.append(dict(kind="FORM_ANSWER", label=_short_label(filled[0][0]), value=filled[1][0],
                                status="SOURCE_EXACT", basis="question cell and answer cell of one table row",
                                sources=[_cell_src(card, t, r, filled[0][1], filled[0][0]),
                                         _cell_src(card, t, r, filled[1][1], filled[1][0])]))
    ls = _lines(card)
    for i, p in enumerate(ls):
        # (b) an identifier the writer split: a lone prefix fragment on the line directly above '<label> No. : <digits>'
        m = _LABEL_TAIL.match(p["text"])
        if m and i and ls[i - 1].get("page") == p.get("page"):
            f = _FRAG.match(ls[i - 1]["text"])
            if f:
                sep = "-" if "-" in f.group(1) else "/"
                out.append(dict(kind="COMPOSED_IDENTIFIER", label=m.group(1).strip(), value=f.group(1) + sep + m.group(2),
                                fragments=[f.group(1), m.group(2)], status="COMPOSED_CANDIDATE",
                                transformation="two fragments printed on consecutive lines joined in reading order; the "
                                               "joining separator '%s' is the fragment's own separator (INFERRED, not "
                                               "printed between them)" % sep,
                                requires_review=True, sources=[_src(ls[i - 1]), _src(p)]))
    for p in retrieve.passages(card):
        if p["kind"] not in ("TEXT_LINE", "TABLE_CELL"):
            continue
        # (c) an OCR reading that split a year's digit group: the normalised date is a candidate beside the reading
        for m in _SPLIT_DATE.finditer(p["text"]):
            if not _ocr(p):
                continue
            value = "%s-%s-%s%s" % (m.group(1).zfill(2), m.group(3).zfill(2), m.group(4), m.group(5))
            if cmp.parse_date(value)[0] is None:
                continue
            out.append(dict(kind="NORMALISED_DATE", value=value, read_as=m.group(0), status="OCR_NORMALISED_CANDIDATE",
                            transformation="whitespace inside one digit group of an OCR reading removed ('%s' -> '%s')"
                                           % (m.group(0), value), requires_review=True, sources=[_src(p)]))
    return out


# ── 2. OCR table arithmetic (suspect readings named) ─────────────────────────────────────────────────────────────
def _d(x: str) -> Optional[Decimal]:
    x = re.sub(r"/-\s*$|[,\s]", "", x or "")
    try:
        return Decimal(x) if re.fullmatch(r"\d+(?:\.\d+)?", x) else None
    except InvalidOperation:
        return None


def _groups(cells: List[str]) -> Optional[Tuple[List[str], bool]]:
    """Trailing numeric cells of a row as Indian money groups (lakh | thousand | hundreds): (groups, well_formed)."""
    g = []
    for x in reversed(cells):
        if not x:
            if g:
                break
            continue
        if re.fullmatch(r"\d{1,3}(?:/-)?", x):
            g.insert(0, x.replace("/-", ""))
        else:
            break
    if len(g) < 2:
        return None
    ok = len(g[-1]) == 3 and all(len(y) == 2 for y in g[1:-1]) and 1 <= len(g[0]) <= (2 if len(g) > 2 else 3)
    if len(g) == 2:
        ok = len(g[1]) == 3 and 1 <= len(g[0]) <= 2
    return g, ok


def ocr_consistency(card) -> List[Dict[str, Any]]:
    """Scanned (OCR-route) tables only: a native / workbook table's cells are the file's own values, never split groups."""
    out = []
    routes = retrieve._route(card)
    for t in _tables(card):
        if "ocr" not in str(routes.get((t["page"], t["sheet"] or ""), "")).lower():
            continue
        rows = []
        for r, cells in t["rows"]:
            texts = [x for x, _ in cells]
            gr = _groups(texts)
            if not gr:
                continue
            label = next((x for x in texts if re.search(r"[A-Za-z]", x)), "")
            rows.append(dict(row=r, label=label, groups=gr[0], well_formed=gr[1], value=Decimal("".join(gr[0])),
                             source=_src(dict(document=_name(card), page=t["page"], sheet=t["sheet"],
                                              table_id=t["table_id"], row=r, text=" | ".join(x for x in texts if x)))))
        if len(rows) < 3:
            continue
        total = rows[-1] if (not rows[-1]["label"] or re.search(r"(?i)total", rows[-1]["label"])) else None
        items = rows[:-1] if total else rows
        malformed = [x for x in items + ([total] if total else []) if not x["well_formed"]]
        chk = dict(kind="SPLIT_AMOUNT_TABLE", table_id=t["table_id"], page=t["page"], authority=AUTHORITY,
                   rows=[dict(label=x["label"], read=" | ".join(x["groups"]), joined=str(x["value"]),
                              well_formed=x["well_formed"], where=x["source"]["where"]) for x in rows],
                   basis="the trailing 1-3 digit cells of each row read as one figure split into lakh | thousand | "
                         "hundreds groups (a groups layout, never a calculation of the document's figures)",
                   malformed=[dict(label=x["label"], read=" | ".join(x["groups"]), where=x["source"]["where"],
                                   reason="a thousands group must have 2 digits and the last group 3") for x in malformed])
        if total:
            s = sum((x["value"] for x in items), Decimal(0))
            diff = total["value"] - s
            chk.update(stated_total=str(total["value"]), sum_of_rows=str(s), difference=str(diff),
                       status="RECONCILES" if diff == 0 and not malformed else "DOES_NOT_RECONCILE",
                       consequence="" if diff == 0 and not malformed else
                       "at least one reading of this table (rows or total) is wrong; the arithmetic cannot say which. "
                       "Every value of this table is UNVERIFIED and must be read on the original page.")
        else:
            chk.update(status="NO_TOTAL_ROW")
        out.append(chk)
    return out


# ── 3. cross-document identifier candidates ──────────────────────────────────────────────────────────────────────
def _alnum(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def _lev(a: str, b: str, cap: int) -> int:
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
        if min(prev) > cap:
            return cap + 1
    return prev[-1]


_LONG_ID = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9][A-Za-z0-9 /-]{8,40}[A-Za-z0-9](?![A-Za-z0-9])")


def identifier_candidates(cards: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    native: Dict[str, Dict[str, Any]] = {}
    for c in cards:
        for p in retrieve.passages(c):
            if p["kind"] == "TEXT_LINE" and not _ocr(p):
                for m in cmp._IDENT.finditer(p["text"].upper()):
                    k = _alnum(m.group(0))
                    if len(k) >= 10 and sum(ch.isdigit() for ch in k) >= 6:
                        native.setdefault(k, _src(p, value=m.group(0)))
    out, seen = [], set()
    for c in cards:
        for p in retrieve.passages(c):
            if p["kind"] != "TEXT_LINE" or not _ocr(p):
                continue
            for m in _LONG_ID.finditer(p["text"]):
                k = _alnum(m.group(0))
                if len(k) < 10 or sum(ch.isdigit() for ch in k) < 6 or k in native:
                    continue
                cap = max(2, len(k) * 15 // 100)
                best = sorted((d, nk) for nk in native if (d := _lev(k, nk, cap)) <= cap)
                if not best or (len(best) > 1 and best[0][0] == best[1][0]):
                    continue                    # none, or two equally close: no candidate is offered
                d, nk = best[0]
                key = (p["document"], k, nk)
                if key in seen or native[nk]["document"] == p["document"]:
                    continue
                seen.add(key)
                out.append(dict(kind="ALTERNATIVE_CANDIDATE", read_as=m.group(0).strip(), candidate=native[nk]["value"],
                                edit_distance=d, status="UNVERIFIED_ALTERNATIVE",
                                basis="the OCR reading differs from an identifier another document prints in its own "
                                      "text layer by %d character edit(s); the OCR reading is NOT corrected" % d,
                                ocr_source=_src(p), candidate_source=native[nk]))
    return out


# ── 4. policies and endorsements ─────────────────────────────────────────────────────────────────────────────────
_POLICY_LABELS = [
    ("policy_number", r"policy\s*(?:no\.?|number|#)"),
    ("insured_name", r"(?:name\s+of\s+(?:the\s+)?insured|insured(?:'s)?\s+name|name\s+of\s+(?:the\s+)?proposer)"),
    ("insured_address", r"(?:insured(?:'s)?\s+address|address\s+of\s+(?:the\s+)?insured|correspondence\s+address)"),
    ("period_of_insurance", r"(?:period\s+of\s+insurance|policy\s+period|period\s+of\s+cover)"),
    ("period_from", r"(?:from\s*(?:date)?\s*:|valid\s+from|inception\s+date|risk\s+start\s+date)"),
    ("period_to", r"(?:\bto\s*(?:date)?\s*:|valid\s+(?:up\s*)?to|expiry\s+date|risk\s+end\s+date)"),
    ("risk_location", r"(?:risk\s+location(?:\s+\d+)?|location\s+of\s+risk|premises\s+address)"),
    ("occupancy", r"occupancy"),
    ("total_sum_insured", r"total\s+sum\s+insured(?:\s*\(\s*inr\s*\))?"),
    ("sum_insured", r"(?<!total )sum\s+insured(?!\s+and)"),
    ("excess", r"(?:standard\s+excess|excess|deductible)"),
    ("endorsement", r"endorsement(?:\s*(?:no\.?|number))?"),
    ("product", r"(?:product\s+name|policy\s+type|type\s+of\s+policy|transcript\s+of\s+proposal\s+for)"),
    ("premium", r"(?:gross|total|net)\s+premium"),
    ("issuing_office", r"policy\s+issuing\s+office"),
    ("financier", r"(?:financial\s+institut(?:e|ion)s?(?:\s+name)?|financiers?|hypothecat(?:ed|ion)(?:\s+(?:to|in\s+favou?r\s+of))?)"),
]
_PL_RE = re.compile("|".join("(?P<%s>(?<![A-Za-z])%s)" % (k, p) for k, p in _POLICY_LABELS), re.I)
_HEADINGS = [
    ("CLAUSE", r"clauses?"), ("WARRANTY", r"warrant(?:y|ies)"), ("SPECIAL_EXCLUSION", r"special\s+exclusions?"),
    ("EXCLUSION", r"(?:general\s+)?exclusions?"), ("SPECIAL_CONDITION", r"special\s+conditions?"),
    ("CONDITION", r"(?:general\s+)?conditions?"), ("ADD_ON", r"add[\s-]?on\s+covers?|in[\s-]?built(?:\s+covers?)?"),
    ("EXCESS", r"excess\*?|deductibles?"), ("ENDORSEMENT", r"endorsements?"), ("SECTION", r"section\s+[ivx\d]+[a-z]?\b.*"),
    ("DEFINITION", r"definitions?"),
]
_HEAD_RE = re.compile(r"^\s*(?:[A-Z][.)]\s+|\d{1,2}[.)]\s+)?(?:%s)\s*:?\s*(?=$|\d+\s|[A-Z])" % "|".join(
    "(?P<%s>%s)" % (k, p) for k, p in _HEADINGS), re.I)
_ITEM = re.compile(r"^\s*(\(?\d{1,2}(?:\.\d{1,2})+\.?(?=\s)|\(?(?:\d{1,2}|[a-z]|[ivx]{1,5})[.)]|\d{1,2}\s)\s*(\S.*)$")
_FOOTNOTE = re.compile(r"^\s*[*\u2020\u2021#]\s*\S")
_TITLED = re.compile(r"^\s*([A-Z][A-Za-z0-9 ()&/,'-]{3,80}?)\s*:\s+(\S.*)$")
_EFFECT = [("ADDITION", r"\b(?:added|addition|inclu(?:ded|sion)|extended\s+to\s+cover|now\s+covered)\b"),
           ("DELETION", r"\b(?:deleted|deletion|excluded|withdrawn|stands?\s+cancell?ed|removed)\b"),
           ("REPLACEMENT", r"\b(?:substituted|replaced|amended|revised|in\s+place\s+of|instead\s+of|now\s+reads?)\b")]


_DATEISH = re.compile(r"\d{1,2}\s?[./-]\s?(?:\d{1,2}|[A-Za-z]{3,9})\s?[./-]\s?\d{2,4}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4}")
_FIGURE = re.compile(r"\d[\d,]{2,}(?:\.\d+)?")
_PROSE_START = re.compile(r"^(?:[a-z]|(?:and|or|of|for|on|in|is|are|to|the|which|whichever|given|described|as)\b)")
_VALID = {
    "policy_number": lambda v: bool(re.search(r"\d", v)) and len(v.split()) <= 3 and len(re.sub(r"\W", "", v)) >= 5,
    "period_of_insurance": lambda v: bool(_DATEISH.search(v)), "period_from": lambda v: bool(_DATEISH.match(v.strip())),
    "period_to": lambda v: bool(_DATEISH.match(v.strip())),
    "total_sum_insured": lambda v: bool(_FIGURE.match(v.lstrip("Rs.INR₹ :"))) and not re.search(r"(?i)whichever|given in", v),
    "sum_insured": lambda v: bool(_FIGURE.match(v.lstrip("Rs.INR₹ :"))) and not re.search(r"(?i)whichever|given in", v),
    "premium": lambda v: bool(_FIGURE.search(v)), "excess": lambda v: bool(re.search(r"\d", v)),
    "financier": lambda v: bool(re.match(r"[A-Z0-9]", v)) and not _PL_RE.search(v) and bool(re.search(r"(?i)\bbank\b|financ|\bltd\b|limited|co-?op|a/?c|\d{6,}", v)),
    "endorsement": lambda v: bool(re.search(r"\d", v) or re.fullmatch(r"(?i)na|nil|n/a", v.strip())),
}


def _plausible(k: str, v: str) -> bool:
    """A label's adjacent text is a VALUE only when it reads as one: never prose continuing the label's sentence."""
    if k != "excess" and (_PROSE_START.match(v) or re.match(r"\(\s*[a-z]", v)):
        return False
    if re.search(r"[*:]\s*$", v):            # a form caption ('Age of Unit Floor*'), never a value
        return False
    test = _VALID.get(k)
    return test(v) if test else bool(re.match(r"[A-Z0-9(]", v)) and len(v) >= 3


def _label_then_next_line(lines: List[Dict[str, Any]], i: int) -> List[Tuple[str, str]]:
    """A label printed alone at the end of its line ('Sr. No. Financial Institute Name') whose value is the NEXT line
    ('1 UNION BANK OF INDIA ... LOAN A/C-3307...'): the next line, its leading serial number dropped, when plausible."""
    text = lines[i]["text"]
    ms = list(_PL_RE.finditer(text))
    if not ms or text[ms[-1].end():].strip(" :-") or i + 1 >= len(lines) or lines[i + 1].get("page") != lines[i].get("page"):
        return []
    nxt = re.sub(r"^\s*\d{1,2}[.)]?\s+", "", lines[i + 1]["text"]).strip()
    k = ms[-1].lastgroup
    return [(k, nxt)] if nxt and _plausible(k, nxt) and not _PL_RE.match(nxt) else []


def _label_values(text: str) -> List[Tuple[str, str, int]]:
    """'Insured Name X Policy Number Y' -> [(insured_name, X), (policy_number, Y)]: each value runs to the next label."""
    ms = list(_PL_RE.finditer(text))
    out = []
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(text)
        v = text[m.end():end].strip(" :-\t|")
        if v and re.search(r"[A-Za-z0-9]", v) and _plausible(m.lastgroup, v):
            out.append((m.lastgroup, v, m.start()))
    return out


def _clauses(card) -> List[Dict[str, Any]]:
    """The clause tree: a heading opens a section; numbered / titled lines under it are its items (continuation lines
    appended, exact wording kept); an item's own sub-numbering ('1.1', 'a)') is a child of the item above."""
    items, cur_head, cur = [], None, None
    for p in _lines(card):
        text = p["text"].strip()
        if not text:
            continue
        h = _HEAD_RE.match(text)
        if h and len(text) < 160:
            cur_head = dict(kind=h.lastgroup, heading=text[:h.end()].strip(" :"), source=_src(p))
            rest = text[h.end():].strip()
            cur = None
            if not rest:
                continue
            text = rest
        if _FOOTNOTE.match(text):            # a footnote is its own item, never part of the clause above it
            cur = dict(id="FOOTNOTE:%d" % (len(items) + 1), kind="FOOTNOTE", heading=(cur_head or {}).get("heading", ""),
                       number="*", title=text.lstrip("*\u2020\u2021# ")[:120], wording=text.lstrip("*\u2020\u2021# "), parent=None,
                       sources=[_src(p)])
            items.append(cur)
            continue
        if cur_head is None:
            continue
        m = _ITEM.match(text)
        t = _TITLED.match(text)
        if t and not m and (_PL_RE.match(t.group(1)) or re.match(r"(?i)date|dated|ref", t.group(1))):
            t = None                          # a schedule label ('Policy No:', 'Date:') is never a clause title
        if m or (t and cur_head["kind"] in ("CLAUSE", "WARRANTY", "CONDITION", "SPECIAL_CONDITION", "EXCLUSION",
                                              "SPECIAL_EXCLUSION", "ENDORSEMENT")):
            num = m.group(1).strip("() .") if m else ""
            body = m.group(2) if m else text
            tm = _TITLED.match(body) if m else None
            parent = None
            if num and "." in num and cur and cur.get("number") and num.startswith(cur["number"].split(".")[0] + "."):
                parent = cur["id"] if "." not in cur["number"] else cur.get("parent")
            elif num and re.fullmatch(r"[a-z]|[ivx]{1,5}", num) and cur and re.fullmatch(r"\d+(?:\.\d+)*", cur.get("number") or ""):
                parent = cur["id"]
            cur = dict(id="%s:%d" % (cur_head["kind"], len(items) + 1), kind=cur_head["kind"], heading=cur_head["heading"],
                       number=num, title=(t.group(1) if t and not m else tm.group(1) if tm else body[:120]), wording=body, parent=parent,
                       sources=[_src(p)])
            items.append(cur)
        elif cur is not None and not _PL_RE.match(text):
            cur["wording"] += " " + text
            cur["sources"].append(_src(p))
    for it in items:
        it["wording"] = re.sub(r"\s+", " ", it["wording"]).strip()
        it["where"] = it["sources"][0]["where"] + ("" if len(it["sources"]) == 1 else " (+%d line(s))" % (len(it["sources"]) - 1))
        if it["kind"] == "ENDORSEMENT" or re.search(r"(?i)endorse", it["heading"]):
            it["effect_candidates"] = [k for k, rx in _EFFECT if re.search(rx, it["wording"], re.I)]
    return items


def policy_profile(card) -> Optional[Dict[str, Any]]:
    fields: Dict[str, List[Dict[str, Any]]] = {}
    ls = _lines(card)
    for i, p in enumerate(ls):
        for k, v, _ in _label_values(p["text"]):
            vals = fields.setdefault(k, [])
            if not any(x["value"] == v for x in vals):
                vals.append(dict(value=v, status="LABEL_ADJACENT", **_src(p)))
        for k, v in _label_then_next_line(ls, i):
            vals = fields.setdefault(k, [])
            if not any(x["value"] == v for x in vals):
                vals.append(dict(value=v, status="LABEL_NEXT_LINE", label_where=retrieve.where(p), **_src(ls[i + 1])))
    for t in _tables(card):           # 2-cell 'label | value' rows of schedule tables
        for r, cells in t["rows"]:
            filled = [(x, c) for x, c in cells if x]
            if len(filled) == 2:
                m = _PL_RE.fullmatch(filled[0][0].strip(" :"))
                if m and _plausible(m.lastgroup, filled[1][0]):
                    fields.setdefault(m.lastgroup, []).append(dict(value=filled[1][0], status="SOURCE_EXACT",
                                                                    **_cell_src(card, t, r, filled[1][1], filled[1][0])))
    clauses = _clauses(card)
    cls = str((card.get("classification") or {}).get("primary") or "")
    core = len(set(fields) & {"policy_number", "insured_name", "period_of_insurance", "sum_insured", "total_sum_insured",
                              "risk_location", "excess", "period_from"})
    # a policy document by content: schedule fields AND clauses, or a policy / endorsement classification with readings
    if not ((core >= 3 and len(clauses) >= 3) or core >= 4 or
            (cls in ("POLICY_SCHEDULE", "POLICY_WORDING", "ENDORSEMENT") and (core >= 1 or clauses))):
        return None
    endorsement_effects = [dict(id=c["id"], effects=c["effect_candidates"], wording=c["wording"][:400], where=c["where"])
                           for c in clauses if c.get("effect_candidates")]
    for p in _lines(card):            # an endorsement document's own operative sentences
        effs = [k for k, rx in _EFFECT if re.search(rx, p["text"], re.I)]
        if effs and re.search(r"(?i)endorse|hereby|it is (?:\w+\s+){0,2}(?:declared|agreed|noted)", p["text"]):
            endorsement_effects.append(dict(effects=effs, wording=p["text"][:400], where=retrieve.where(p),
                                            figures=_FIGURE.findall(p["text"]), dates=re.findall(_DATE_TXT, p["text"])))
    return dict(family="POLICY", fields=fields, clauses=clauses,
                counts={k: sum(1 for c in clauses if c["kind"] == k) for k in sorted({c["kind"] for c in clauses})},
                endorsement_effects=endorsement_effects, authority=AUTHORITY,
                note="schedule readings and wording as printed; no cover, applicability or admissibility is decided")


def compare_policies(cards: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Schedule fields across policy schedules / endorsements / wordings: agreement or a difference, each with source."""
    profs = [(c, policy_profile(c)) for c in cards]
    profs = [(c, p) for c, p in profs if p]          # policy documents only: a mail quoting a policy is not one
    keys = sorted({k for _, p in profs for k in p["fields"]})
    rows = []
    for k in keys:
        vals = [dict(document=_name(c), value=v["value"], where=v["where"]) for c, p in profs for v in p["fields"].get(k, [])[:3]]
        if len({v["document"] for v in vals}) < 2:
            continue
        vc = cmp.value_compare([dict(value=v["value"]) for v in vals])
        rows.append(dict(field=k, status=vc["status"], values=vals, difference=vc.get("difference")))
    effects = [dict(document=_name(c), **e) for c, p in profs for e in p["endorsement_effects"]]
    return dict(documents=[_name(c) for c, _ in profs], fields=rows, endorsement_effects=effects, authority=AUTHORITY,
                note="an endorsement effect is a CANDIDATE read from its wording; it is never applied to the schedule")


# ── 5. incidents: FIR / JIR / panchanama / statement ─────────────────────────────────────────────────────────────
_DATE_TXT = r"\d{1,2}\s?[./-]\s?\d{1,2}\s?[./-]\s?(?:\d{4}|\d{2}(?!\s?\d))|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4}"
_TIME_TXT = r"\d{1,2}[:.]\d{2}\s*(?:hrs?|hours|am|pm|a\.m\.|p\.m\.)?|\d{1,2}\s*(?:am|pm|a\.m\.|p\.m\.)"
_ROLES = [
    ("INCIDENT", r"date\s+(?:(?:&|and)\s+time\s+)?of\s+(?:loss|incident|occurrence|accident|theft|fire)|(?:loss|incident|theft|fire|accident)\s+"
                 r"(?:occurred|took\s+place|happened)|occurred\s+on|on\s+the\s+(?:night|morning|evening|intervening)|"
                 r"nature\s+of\s+the\s+occurrence|when\s+did\s+it\s+take\s+place"),
    ("REPORTED", r"reported\s+on|lodged|registered\s+on|date\s+of\s+(?:report|complaint|fir|intimation)|intimat(?:ed|ion)"),
    ("SURVEY", r"(?:joint\s+)?(?:inspection|survey|visit)(?:ed)?\s+(?:was\s+)?(?:carried\s+out\s+)?on|date\s+of\s+"
               r"(?:inspection|survey|visit|jir|joint\s+inspection)|visited\s+(?:the\s+)?(?:site|premises)|"
               r"\b(?:jir|inspection|survey|visit)\s*date\b"),
    ("DOCUMENT", r"^\s*(?:date|dated|dt\.?)\s*[:.]"),
]
_ROLES_RE = [(k, re.compile(p, re.I)) for k, p in _ROLES]
_REF = re.compile(r"(?i)\b(FIR|G\.?\s?D\.?|case|crime|complaint|report|ref(?:erence)?|JIR|panchanama)\s*(?:no\.?|number|#)\s*[:.-]?\s*"
                  r"([A-Za-z0-9][A-Za-z0-9/.-]{1,30})")
_QTY = re.compile(r"(?i)(\d[\d,]*(?:\.\d+)?)\s*(nos\.?|numbers?|pcs\.?|pieces?|units?|bags?|kgs?|kg|kw|kwp|panels?|modules?|"
                  r"batter(?:y|ies)|cartons?|boxes?|sets?|meters?|metres?|mtrs?|tons?|mt)\b")
_LOSS_WORD = re.compile(r"(?i)stol(?:en|e)|theft|missing|damaged|burnt|burned|destroyed|affected|lost|broken|submerged")
_REPORTED = re.compile(r"(?i)\b(?:stated|reported|informed|told|alleged|claimed|complained|according\s+to|as\s+per)\b")
# families 1.1 (IA-06): the document recording that something could NOT be verified is neither an observation nor a
# statement of fact -- an inability (could not / unable to / cannot / not ... verified) before a verification verb
_NOT_VERIFIED = re.compile(r"(?i)(?:\b(?:could\s*not|couldn['\u2019]?t|can\s*not|cannot|can['\u2019]t|unable\s+to|"
                           r"not\s+possible\s+to|was\s+not\s+possible|without)\b[^.;]{0,30}?\b(?:physically\s+)?"
                           r"(?:verif\w*|inspect\w*|observ\w*|check\w*|ascertain\w*|count\w*|see|seen|sight\w*)|"
                           r"\b(?:not|never)\s+(?:been\s+)?(?:physically\s+)?(?:verified|inspected|sighted|ascertained))")
_CLAUSE = re.compile(r"(?<=[.;])\s+(?=[A-Z#(\[])|\s+(?i:but|however|whereas|while|although)\s+|,\s*(?i:but|however)\s+")
_OBSERVED = re.compile(r"(?i)\b(?:observed|we\s+found|was\s+found|were\s+found|noticed\s+during|on\s+inspection|"
                       r"physically\s+verified|verified\s+at\s+site|it\s+was\s+seen)\b")
_TECH = re.compile(r"(?i)\b(?:short[\s-]?circuit|overheat\w*|lightning|surge|flash\s?over|insulation\s+failure|"
                   r"earth\s+fault|burnt|melted|cracked|water\s+ingress|flood\w*|failure\s+of|caused\s+by|due\s+to)\b")
_PARTY = re.compile(r"\b((?i:complainant|accused|insured|informant|witness|owner|proprietor|watchman|security\s+guard|"
                    r"site\s+in[\s-]?charge|engineer))\b\s*(?i:name)?\s*[:-]?\s*((?:Mr\.?|Mrs\.?|Ms\.?|Shri|Smt\.?|Sri)?\s*"
                    r"[A-Z][A-Za-z.]+(?:\s+[A-Z][A-Za-z.]+){0,3})?")
_PLACE = re.compile(r"(?i)(?:place\s+of\s+(?:occurrence|incident|loss)|location|site|address\s+of\s+(?:occurrence|loss)|"
                    r"police\s+station)\s*[:-]\s*(.{3,120})")


def clause_roles(text: str) -> List[Tuple[int, int, str, Optional[str]]]:
    """families 1.1: each clause of a line (sentence / 'but' / 'however' boundaries) with its role -- REPORTED (an
    attributed account: stated, claimed, as per ...), OBSERVED (the author's own finding: we observed, was found ...;
    a finding introduced by an attribution verb is REPORTED speech), NOT_VERIFIED (the author records an inability to
    verify) or None. A line can carry several roles; a quantity takes the role of its own clause."""
    out, pos = [], 0
    for part in _CLAUSE.split(text) + [None]:
        if part is None:
            break
        start = text.find(part, pos)
        start = pos if start < 0 else start
        end = start + len(part)
        pos = end
        role = None
        if _NOT_VERIFIED.search(part):
            role = "NOT_VERIFIED"
        else:
            m = _OBSERVED.search(part)
            if m:
                role = "REPORTED" if _REPORTED.search(part[:m.start()]) else "OBSERVED"
            elif _REPORTED.search(part):
                role = "REPORTED"
        out.append((start, end, part, role))
    return out


def incident_profile(card) -> Optional[Dict[str, Any]]:
    ls = _lines(card)
    events, refs, qty, stmts, obs, tech, parties, places, unverified = [], [], [], [], [], [], [], [], []
    form = {f["label"]: f for f in form_readings(card) if f["kind"] == "FORM_ANSWER"}
    for i, p in enumerate(ls):
        text = p["text"]
        ctx = (ls[i - 1]["text"] + " " if i else "") + text
        for m in re.finditer("(%s)" % _DATE_TXT, text):
            role = next((k for k, rx in _ROLES_RE if rx.search(text[:m.start()] or ctx)), "UNSTATED")
            tm = re.search(_TIME_TXT, text[m.end():m.end() + 30])
            events.append(dict(role=role, date=m.group(0), parsed=cmp.parse_date(m.group(0))[0],
                               time=tm.group(0) if tm else None, **_src(p)))
        for m in _REF.finditer(text):
            if re.search(r"\d", m.group(2)):
                refs.append(dict(kind=m.group(1).upper().replace(" ", ""), value=m.group(2).rstrip(".,"), **_src(p)))
        roles = clause_roles(text)
        if _LOSS_WORD.search(text):
            for m in _QTY.finditer(text):
                cl = next((r for r in roles if r[0] <= m.start() < r[1]), None)
                qty.append(dict(quantity=m.group(1), unit=m.group(2), context=text[:200],
                                role=(cl[3] if cl and cl[3] else "STATED"), clause=(cl[2] if cl else text)[:240], **_src(p)))
        for start, end, part, role in roles:
            entry = dict(kind=role, clause=part.strip()[:300], **_src(p)) if role else None
            if role == "REPORTED":
                stmts.append(entry)
            elif role == "OBSERVED":
                obs.append(entry)
            elif role == "NOT_VERIFIED":
                unverified.append(entry)
        if _TECH.search(text):
            tech.append(dict(**_src(p)))
        for m in _PARTY.finditer(text):
            parties.append(dict(role=m.group(1).lower(), name=(m.group(2) or "").strip() or None, **_src(p)))
        for m in _PLACE.finditer(text):
            places.append(dict(value=m.group(1).strip(), **_src(p)))
    norm = {f["sources"][0].get("where"): f for f in form_readings(card) if f["kind"] == "NORMALISED_DATE"}
    for lab, f in form.items():           # a form's answer cell: the question names the role
        role = next((k for k, rx in _ROLES_RE if rx.search(lab)), None)
        if not role:
            continue
        for m in re.finditer("(%s)" % _DATE_TXT, f["value"]):
            events.append(dict(role=role, date=m.group(0), parsed=cmp.parse_date(m.group(0))[0], **f["sources"][1]))
        nd = norm.get(f["sources"][1]["where"])
        if nd:                            # the answer's OCR-split date: its normalised candidate, marked as such
            events.append(dict(role=role, date=nd["value"], parsed=cmp.parse_date(nd["value"])[0], read_as=nd["read_as"],
                               status=nd["status"], **f["sources"][1]))
    anchored = len(refs) > 0 or any(e["role"] == "INCIDENT" for e in events) or \
        str((card.get("classification") or {}).get("primary") or "") in ("FIR", "POLICE_REPORT", "JIR", "PANCHANAMA",
                                                                             "INSURED_STATEMENT", "WITNESS_STATEMENT",
                                                                             "SURVEY_NOTE", "MOM", "CLAIM_FORM",
                                                                             "CLAIM_INTIMATION")
    sig = (len(stmts) + len(obs) + len(unverified) > 0) + (len(qty) > 0) + (len(tech) > 0) + (len(parties) > 0) + \
        (len(events) > 0)
    if not anchored or sig < 1:
        return None
    roles: Dict[str, List[str]] = {}
    for e in events:
        roles.setdefault(e["role"], [])
        if e["parsed"] and e["parsed"] not in roles[e["role"]]:
            roles[e["role"]].append(e["parsed"])
    conflicts = [dict(role=k, dates=v) for k, v in roles.items() if k == "INCIDENT" and len(v) > 1]
    return dict(family="INCIDENT", references=refs, events=sorted(events, key=lambda e: (e["parsed"] or "9999", e.get("line") or 0)),
                dates_by_role=roles, conflicting_dates=conflicts, quantities=qty, reported_statements=stmts,
                observations=obs, not_verified=unverified, technical_findings=tech, parties=parties, places=places,
                authority=AUTHORITY,
                note="the incident date is kept apart from the document, reporting and survey dates; reported "
                     "statements are attributed, never observations; a clause recording that something could not be "
                     "verified is neither")


# ── 6. technical operating records (SCADA / DGR / meter data) ────────────────────────────────────────────────────
_T_EQ = re.compile(r"(?i)^(?:equipment|asset|inverter|inv|wtg|turbine|tag|meter|unit|block|device|machine|id|equipment\s+id)\b")
_T_DATE = re.compile(r"(?i)^(?:date|day|timestamp|date\s*/\s*time|period)\b")
_T_TIME = re.compile(r"(?i)^(?:time|hour|interval)\b")
_T_GEN = re.compile(r"(?i)(?:generation|energy|export|import|yield|kwh|mwh|output)")
_T_STAT = re.compile(r"(?i)^(?:status|state|availability|remarks?)\b")
_T_FAULT = re.compile(r"(?i)(?:fault|alarm|error|event)\s*(?:code)?|code")
_T_DOWN = re.compile(r"(?i)down\s*time|outage|stoppage|breakdown\s+hours|hours\s+down")
_MISSING = re.compile(r"^\s*(?:|-+|–|—|na|n/?a|nil|null|no\s+data|missing|#n/?a|comm(?:unication)?\s+(?:loss|fail\w*))\s*$", re.I)


_TS_DATE = re.compile(r"(?<!\d)(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})(?!\d)")
_TS_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)\s*(am|pm|a\.m\.|p\.m\.)?", re.I)
_TS_ZONE = re.compile(r"(?i)\b(?:IST|UTC|GMT|Z)\b|[+-]\d{2}:?\d{2}\b(?!\s*(?:kwh|mwh|kw|mw))")


def timestamp(date_text: Any, time_text: Any = None) -> Dict[str, Any]:
    """families 1.1 (IA-07): the date, the time of day and any printed time zone of one reading -- from a date cell
    that may carry its own time ('08-06-2026 10:00') and / or a separate time cell. A zone is kept as printed, never
    converted; a reading with no time is a whole-period (daily) reading."""
    dt = str(date_text or "")
    dm = _TS_DATE.search(dt)
    iso = cmp.parse_date(dm.group(1))[0] if dm else None
    tm = None
    for t in (str(time_text or ""), dt[dm.end():] if dm else dt):
        m = _TS_TIME.search(t)
        if m:
            h, mi, ap = int(m.group(1)), int(m.group(2)), (m.group(4) or "").lower().replace(".", "")
            h = h + 12 if ap == "pm" and h < 12 else 0 if ap == "am" and h == 12 else h
            if h < 24 and mi < 60:
                tm = "%02d:%02d%s" % (h, mi, ":" + m.group(3) if m.group(3) else "")
                break
    z = _TS_ZONE.search(" ".join(str(x or "") for x in (time_text, dt[dm.end():] if dm else "")))
    return dict(date=iso, time=tm, zone=z.group(0) if z else None)


def _unit_of(header: str) -> str:
    m = re.search(r"(?i)\b(kwh|mwh|gwh|kw|mw|kva|hrs?|hours|minutes|min)\b", header)
    return m.group(1) if m else ""


def technical_records(card) -> List[Dict[str, Any]]:
    out = []
    for t in _tables(card):
        head = t["head"]
        if not head:
            continue
        role = {}
        for j, h in enumerate(head):
            for k, rx in (("equipment", _T_EQ), ("date", _T_DATE), ("time", _T_TIME), ("downtime", _T_DOWN),
                          ("fault", _T_FAULT), ("status", _T_STAT), ("generation", _T_GEN)):
                if h and rx.search(h) and k not in role.values():
                    role[j] = k
                    break
        if "generation" not in role.values() or not ({"date", "equipment"} & set(role.values())):
            continue
        gen_cols = [j for j, k in role.items() if k == "generation"]
        rows = []
        for r, cells in t["rows"]:
            texts = [x for x, _ in cells]
            get = lambda k: next((texts[j] for j, kk in role.items() if kk == k and j < len(texts)), "")
            if re.search(r"(?i)^\s*(?:total|sum|average|avg)\b", " ".join(texts[:2])):
                continue
            for j in gen_cols:
                if j >= len(texts):
                    continue
                raw = texts[j]
                v = _d(raw)
                state = "MISSING" if _MISSING.match(raw) else "ZERO" if v is not None and v == 0 else \
                    "VALUE" if v is not None else "UNREADABLE"
                ts = timestamp(get("date"), get("time"))
                rows.append(dict(row=r, equipment=get("equipment") or None, date=get("date") or None,
                                 date_parsed=ts["date"], time=get("time") or None, time_normalized=ts["time"],
                                 time_zone=ts["zone"],
                                 column=head[j], unit=_unit_of(head[j]), reading=raw, state=state,
                                 status=get("status") or None, fault=get("fault") or None,
                                 downtime=get("downtime") or None,
                                 # families 1.1 (IA-11): the reading keeps its immutable cell binding for citation
                                 source=_cell_src(card, t, r, cells[j][1], raw),
                                 where=_cell_src(card, t, r, cells[j][1], raw)["where"]))
        if rows:
            out.append(dict(family="TECHNICAL_RECORD", table_id=t["table_id"], sheet=t["sheet"], page=t["page"],
                            columns={head[j]: k for j, k in role.items()}, readings=rows,
                            zero=[x for x in rows if x["state"] == "ZERO"], missing=[x for x in rows if x["state"] == "MISSING"],
                            downtime=[x for x in rows if x["downtime"] and _d(x["downtime"]) not in (None, Decimal(0))],
                            faults=[x for x in rows if x["fault"] and not _MISSING.match(x["fault"])],
                            note="an empty / NA / dash reading is MISSING, never zero generation; only a printed 0 is zero"))
    return out


def compare_technical(cards: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The same equipment / date / time of day / unit read in more than one record: agreement or a difference, each
    with its source. families 1.1 (IA-07): readings are paired per TIMESTAMP (an hourly record is never pooled into one
    daily key); a record stating times beside one stating a whole day is GRANULARITY_DIFFERS; two readings of one key
    in ONE record are DUPLICATE_READINGS; time zones are compared as printed; a difference is computed only between
    two stated numbers of one unit (second record minus first) -- a missing reading is never zero."""
    order = {_name(c): i for i, c in enumerate(cards)}
    by: Dict[tuple, List[Dict[str, Any]]] = {}
    for c in cards:
        for rec in technical_records(c):
            for x in rec["readings"]:
                if x["date_parsed"]:
                    by.setdefault((x["equipment"] or "", x["date_parsed"], x["unit"].lower()), []).append(dict(x, document=_name(c)))
    rows = []
    val = lambda x: dict(document=x["document"], reading=x["reading"], state=x["state"], where=x["where"],
                         **{k: x[k] for k in ("time_normalized", "time_zone") if x.get(k)})
    for (eq, d, unit), xs in sorted(by.items()):
        docs = sorted({x["document"] for x in xs}, key=lambda n: order.get(n, 0))
        if len(docs) < 2:
            continue
        timed = {doc: any(x.get("time_normalized") for x in xs if x["document"] == doc) for doc in docs}
        if len(set(timed.values())) > 1:
            rows.append(dict(equipment=eq or None, date=d, time=None, unit=unit, status="GRANULARITY_DIFFERS",
                             values=[val(x) for x in xs], note="one record states times of day, another a whole-day "
                             "reading: not compared"))
            continue
        groups: Dict[Optional[str], List[Dict[str, Any]]] = {}
        for x in xs:
            groups.setdefault(x.get("time_normalized"), []).append(x)
        for tm, ys in sorted(groups.items(), key=lambda kv: kv[0] or ""):
            ydocs = sorted({y["document"] for y in ys}, key=lambda n: order.get(n, 0))
            if len(ydocs) < 2:
                continue
            row = dict(equipment=eq or None, date=d, time=tm, unit=unit, values=[val(y) for y in ys])
            zones = {y.get("time_zone") for y in ys}
            if len(ys) > len(ydocs):
                row.update(status="DUPLICATE_READINGS", note="a record carries more than one reading for this key: "
                           "not compared")
            elif tm and len(zones) > 1:
                row.update(status="TIME_ZONE_UNRESOLVED", note="the records print different time zones (%s): not "
                           "compared" % ", ".join(sorted(str(z) for z in zones)))
            else:
                states = {y["state"] for y in ys}
                vals = {str(_d(y["reading"])) for y in ys if y["state"] in ("VALUE", "ZERO")}
                status = "MISSING_IN_ONE" if "MISSING" in states and len(states) > 1 else \
                    "UNREADABLE_IN_ONE" if "UNREADABLE" in states else "DISCREPANCY" if len(vals) > 1 else "AGREEMENT"
                row["status"] = status
                nums = [(y["document"], _d(y["reading"])) for y in sorted(ys, key=lambda y: order.get(y["document"], 0))
                        if y["state"] in ("VALUE", "ZERO")]
                if status in ("DISCREPANCY", "AGREEMENT") and len(nums) == 2:
                    row.update(difference=str(nums[1][1] - nums[0][1]),
                               calculation="%s %s - %s %s" % (nums[1][0], nums[1][1], nums[0][0], nums[0][1]))
            rows.append(row)
    return dict(rows=rows, discrepancies=[r for r in rows if r["status"] != "AGREEMENT"], authority=AUTHORITY,
                note="compared only for the same equipment, date, time of day and unit; a missing reading is never "
                     "treated as zero; a difference is diagnostic only")


# ── 7. engineering / OEM ─────────────────────────────────────────────────────────────────────────────────────────
_ENG = [("make", r"make|manufacturer|oem|brand"), ("model", r"model(?:\s*(?:no\.?|number))?|type\s*(?:no\.?|designation)"),
        ("serial_number", r"serial\s*(?:no\.?|number|#)|s\.?\s?no\.?(?=\s*[:.-])|sr\.?\s*no\.?(?=\s*[:.-])"),
        ("capacity", r"capacity|rating|rated\s+(?:power|capacity|output)"), ("voltage", r"(?:rated\s+)?voltage"),
        ("current", r"(?:rated\s+)?current"), ("ratio", r"ratio"), ("material", r"material|conductor|winding"),
        ("year_of_manufacture", r"year\s+of\s+(?:manufacture|mfg)|mfg\.?\s+year")]
# families 1.1 (IA-06): a label is read only where it is a field label -- followed by ':' / '=' or a SPACED dash ('OEM-INSP-552'
# is an identifier, never 'OEM' = make) -- and its value ends at the next field of the same line (two or more spaces before
# another 'Label:'), never running into it
_ENG_RE = re.compile(r"(?i)(?<![\w-])(?:%s)(?!\w)\s*(?:[:=]|-(?=\s))\s*(?P<val>[^;|]{1,80})" % "|".join(
    "(?P<%s>%s)" % (k, p) for k, p in _ENG))
_NEXT_FIELD = re.compile(r"\s{2,}(?=[A-Za-z][A-Za-z .()/&-]{0,40}[:=])")
# 'serial number INV-SN-88231-K' in prose: an identifier label directly followed by an identifier token (a digit inside)
_ENG_ID_RE = re.compile(r"(?<![\w-])(?i:(?P<serial_number>serial\s*(?:no\.?|number|#))|(?P<model>model\s*(?:no\.?|number)))\s+"
                        r"(?P<val>(?=[A-Z0-9/-]*\d)[A-Z0-9][A-Z0-9/-]{3,}[A-Z0-9])(?![\w-])")
_RATIO = re.compile(r"(?i)\b\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?\s*(?:kV|V|A)\b")
_ORIG = re.compile(r"(?i)\b(?:original|existing|old|as\s+installed|failed)\b")
_REPL = re.compile(r"(?i)\b(?:replacement|replaced|new|proposed|supplied)\b")
_FIND = re.compile(r"(?i)\b(?:found|observed|noticed|inspection\s+revealed|was\s+seen|indicat\w+)\b")
_MECH = re.compile(r"(?i)\b(?:root\s+cause|cause\s+of\s+failure|failure\s+mechanism|due\s+to|caused\s+by|resulted\s+in|"
                   r"attributed\s+to)\b")
_RECO = re.compile(r"(?i)\b(?:recommend\w*|advised|suggest\w*|should\s+be\s+replaced)\b")


def engineering_profile(card) -> Optional[Dict[str, Any]]:
    attrs: Dict[str, List[Dict[str, Any]]] = {}
    find, mech, reco = [], [], []
    for p in _lines(card):
        txt, pos, seen_keys = p["text"], 0, set()
        while True:
            m = _ENG_RE.search(txt, pos)
            if not m:
                break
            v = _NEXT_FIELD.split(m.group("val"))[0]
            pos = m.start("val") + max(1, len(v))       # the next field of the same line is read on its own
            v = v.strip(" .,")
            key = next(k for k, _ in _ENG if m.group(k))
            if key in ("serial_number", "model") and (not re.search(r"\d", v) or len(v.split()) > 3):
                continue                       # an identifier is a short token with a digit, never a phrase
            attrs.setdefault(key, []).append(dict(value=v, **_src(p)))
            seen_keys.add(key)
        for m in _ENG_ID_RE.finditer(txt):
            key = "serial_number" if m.group("serial_number") else "model"
            if key not in seen_keys:
                attrs.setdefault(key, []).append(dict(value=m.group("val"), basis="IDENTIFIER_AFTER_LABEL", **_src(p)))
        for m in _RATIO.finditer(p["text"]):
            attrs.setdefault("ratio", []).append(dict(value=m.group(0), **_src(p)))
        for m in cmp._TECH.finditer(p["text"]):
            attrs.setdefault("technical_value", []).append(dict(value=m.group(0), **_src(p)))
        if _FIND.search(p["text"]):
            find.append(_src(p))
        if _MECH.search(p["text"]):
            mech.append(_src(p))
        if _RECO.search(p["text"]):
            reco.append(_src(p))
    # original vs replacement columns of a specification table (parameter | original | replacement)
    spec = []
    for t in _tables(card):
        hdr = t["head"] or ([x for x, _ in t["rows"][0][1]] if t["rows"] else [])
        oi = next((j for j, h in enumerate(hdr) if _ORIG.search(h or "")), None)
        ri = next((j for j, h in enumerate(hdr) if _REPL.search(h or "")), None)
        if oi is None or ri is None:
            continue
        for r, cells in t["rows"]:
            texts = [x for x, _ in cells]
            if texts == hdr or max(oi, ri) >= len(texts):
                continue
            o, n = texts[oi], texts[ri]
            if not (cmp._TECH.search(o) or cmp._TECH.search(n)):
                continue                       # a non-technical 'existing / proposed' table (a loan limit) is no spec
            vc = cmp.value_compare([dict(value=o), dict(value=n)])
            spec.append(dict(parameter=texts[0], original=o, replacement=n, status=vc["status"],
                             where_original=_cell_src(card, t, r, cells[oi][1], o)["where"],
                             where_replacement=_cell_src(card, t, r, cells[ri][1], n)["where"]))
    for p in _lines(card):     # 'original ... X, replaced with ... Y' in prose stays a passage pair (never parsed into roles)
        if _ORIG.search(p["text"]) and _REPL.search(p["text"]) and cmp._TECH.search(p["text"]):
            spec.append(dict(parameter="(stated in text)", passage=p["text"][:300], where=retrieve.where(p),
                             status="TEXT_ONLY_NOT_PARSED"))
    ident = len(set(attrs) & {"make", "model", "serial_number"}) + (len(spec) > 0)
    eng_doc = str((card.get("classification") or {}).get("category") or "") == "engineering"
    if ident < (1 if eng_doc else 2):
        return None                            # one stray 'Model:' in a bill or a mail is no engineering report
    sig = len(set(attrs) - {"technical_value", "make", "model", "serial_number"}) + (len(mech) > 0) + (len(reco) > 0) \
        + (len(find) > 0)
    if ident < 1 or sig < 1:
        return None
    return dict(family="ENGINEERING", attributes=attrs, original_vs_replacement=spec, findings=find,
                failure_mechanism=mech, recommendations=reco, authority=AUTHORITY,
                note="specifications and findings as printed; reported vs verified is the document's own wording")


# ── dispatcher ───────────────────────────────────────────────────────────────────────────────────────────────────
def profile(card: Dict[str, Any]) -> Dict[str, Any]:
    """Every family reading the document's content supports (several can apply to one document)."""
    out: Dict[str, Any] = dict(document=_name(card), version=FAMILIES_VERSION,
                               classification=(card.get("classification") or {}).get("primary"))
    for k, fn in (("policy", policy_profile), ("incident", incident_profile), ("engineering", engineering_profile)):
        try:
            v = fn(card)
        except Exception as exc:          # a reader failure is disclosed, never a silent absence
            v = dict(error="%s: %s" % (type(exc).__name__, exc))
        if v:
            out[k] = v
    for k, fn in (("technical_records", technical_records), ("form_readings", form_readings),
                  ("ocr_consistency", ocr_consistency)):
        try:
            v = fn(card)
        except Exception as exc:
            v = [dict(error="%s: %s" % (type(exc).__name__, exc))]
        if v:
            out[k] = v
    out["families"] = [k for k in ("policy", "incident", "engineering", "technical_records") if k in out]
    return out


def case_profile(cards: List[Dict[str, Any]]) -> Dict[str, Any]:
    return dict(version=FAMILIES_VERSION, documents=[profile(c) for c in cards],
                identifier_candidates=identifier_candidates(cards), policy_comparison=compare_policies(cards),
                technical_comparison=compare_technical(cards), authority=AUTHORITY)
