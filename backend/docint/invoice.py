"""Invoice intelligence (DOCINT-1C): header, line items, totals, Decimal arithmetic.

Layout-independent: header values are read from LABELS (a label and its value in one
line, in adjacent table cells, or on the next line); line items from any extracted
table whose HEADER maps to item columns (description + an amount / quantity / rate);
totals from labelled summary rows / lines. Every value is a located DocumentFact; a
value with two different readings is CONFLICT (every reading kept, no winner); a value
not found is absent and listed in `unresolved` -- never a default.

Arithmetic is deterministic Decimal (never a model, never float): qty x rate, discount,
taxable value, GST components, line totals, sum of lines, tax totals, grand total with
freight / round-off. A stated value is compared at its own printed precision
(PASS / PASS_ROUNDED / MISMATCH / NOT_CHECKABLE), each check citing its input fact ids.

Purchase vs sales is decided only against the insured's identity (`direction`).
Currency only from a PRINTED marker; none -> UNRESOLVED, never a default.
"""
from __future__ import annotations

import html
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from backend.docint.schemas import (CONFLICT, DERIVED, LAYOUT_INFERRED, MISMATCH, NOT_CHECKABLE, PASS, REQUIRES_REVIEW,
                                    PASS_ROUNDED, SOURCE_EXACT, UNRESOLVED, ArithmeticCheck, DocumentFact,
                                    ExtractedTable, SourceRef)
from backend.docint import accounting
from backend.docint.tables import _MD_SEP as _MD_RULE, UNRESOLVED_SEMANTIC_REASONS, is_numeric, subheader_joins
from backend.docint.tables import GROUPED_HEADER_UNRESOLVED, HEADER_CONTEXT_UNRESOLVED
from backend.docint.tables import unstructured_regions as tbl_unstructured

PARSER_VERSION = "docint-invoice-1.21"

# ── numbers ──────────────────────────────────────────────────────────────────
_NUM_RE = re.compile(r"\(?-?\s*\d[\d,]*(?:\.\d+)?\)?\s*%?")


def dec(text: Any) -> Optional[Decimal]:
    """A printed figure as Decimal: '1,23,456.50' / 'Rs. 900/-' / '(120.00)' (negative) /
    '- 0.40'. Percent sign kept out (caller knows the column). None when not one number."""
    if isinstance(text, (int, Decimal)) and not isinstance(text, bool):
        return Decimal(text)
    if isinstance(text, float):
        return Decimal(str(text))
    s = str(text or "").strip()
    s = re.sub(r"(?i)^(?:rs\.?|inr|₹|usd|us\$|\$|eur|€|gbp|£|aed)\s*", "", s)
    s = re.sub(r"(?i)\s*(?:/-|rs\.?|inr|only)$", "", s).strip()
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.startswith("(-)")
    s = s.replace("(-)", "").strip("()- ").replace(",", "").rstrip("%").strip()
    if not re.fullmatch(r"\d+(?:\.\d+)?", s):
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def _amounts_in(text: str) -> List[Tuple[Decimal, bool, str]]:
    """(value, is_percent, raw) of every figure in a line, in order."""
    out = []
    for m in _NUM_RE.finditer(text):
        raw = m.group(0).strip()
        pre = text[max(0, m.start() - 3):m.start()]
        d = dec(raw.rstrip("%"))
        if d is None:
            continue
        if "(-)" in pre or re.search(r"-\s*$", pre) and not re.search(r"\w-\s*$", pre):
            d = -abs(d)
        out.append((d, raw.endswith("%"), raw))
    return out


def _places(d: Decimal) -> int:
    return max(0, -d.as_tuple().exponent) if d.as_tuple().exponent < 0 else 0


def compare(expected: Decimal, stated: Decimal) -> Tuple[str, Decimal]:
    """Compare at the STATED value's printed precision."""
    q = Decimal(1).scaleb(-_places(stated))
    rounded = expected.quantize(q, rounding=ROUND_HALF_UP)
    diff = stated - expected
    if diff == 0:
        return PASS, diff
    if rounded == stated:
        return PASS_ROUNDED, diff
    return MISMATCH, diff


def _p(d: Optional[Decimal]) -> str:
    if d is None:
        return ""
    s = format(d.normalize(), "f")
    return "0" if s in ("-0", "0E-2") else s


# ── text lines with cells ─────────────────────────────────────────────────────
_CELL_SPLIT = re.compile(r"\s+\|\s+|\s*\|\s*(?=\S)|\t+|\s{3,}")


def _flatten(text: str) -> str:
    t = re.sub(r"(?i)</t[dh]>\s*<t[dh][^>]*>", " | ", text)
    t = re.sub(r"(?i)<br\s*/?>|</tr>|</p>|</div>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return html.unescape(t)


def text_lines(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{page, line, text, cells, method}] over every page (markup flattened; a label and
    its value in two cells stay two cells)."""
    # Line identity is the RAW page line (the tables' and the accountability records' numbering): markup is
    # flattened per raw line, so an HTML table never shifts the numbering of the lines after it. A raw line
    # holding several markup rows yields several entries of that line (`part` 0, 1, ...).
    out = []
    for p in doc.get("pages") or []:
        raw_text = str(p.get("text") or "")
        for i, raw in enumerate(raw_text.splitlines(), start=1):
            part = 0
            for ln in _flatten(raw).splitlines():
                s = ln.strip().strip("|").strip()
                if not s:
                    continue
                cells = [c.strip() for c in _CELL_SPLIT.split(s) if c.strip()]
                out.append(dict(page=p.get("page"), sheet=p.get("sheet", ""), line=i, text=s, cells=cells,
                                logical_document_position=p.get("logical_document_position"),
                                verified_page=p.get("page") if p.get("method") in ("native_pdf", "ocr_cache") else None,
                                method=p.get("method"), **({"part": part} if part else {})))
                part += 1
    return out


def _ref(doc, ln, excerpt="", col=None) -> SourceRef:
    return SourceRef(document=doc["name"], source_hash=doc["sha256"], method=ln.get("method") or "",
                     page=ln.get("page"), sheet=ln.get("sheet", ""), line=ln.get("line"),
                     logical_document_position=ln.get("logical_document_position"), verified_page=ln.get("verified_page"),
                     page_kind="LOGICAL" if ln.get("logical_document_position") else "PHYSICAL" if ln.get("verified_page") else "UNVERIFIED",
                     column=col, excerpt=(excerpt or ln["text"])[:160])


def _fact(doc, key, value, ref, status=SOURCE_EXACT, basis="", unit="") -> DocumentFact:
    return DocumentFact(document=doc["name"], source_hash=doc["sha256"], key=key, value=value, ref=ref,
                        status=status, basis=basis, unit=unit).finalize()


def _num_fact(doc, key, d: Decimal, ref, basis="", unit="", status=SOURCE_EXACT) -> DocumentFact:
    printed = format(d, "f")
    f = DocumentFact(document=doc["name"], source_hash=doc["sha256"], key=key, value=_p(d), ref=ref,
                     status=status, basis=basis, unit=unit, normalized=printed,
                     raw_text=printed, printed_scale=_places(d),
                     value_type="money" if unit in ("INR", "USD", "EUR", "GBP", "AED") else "number")
    return f.finalize()


# ── GSTIN ────────────────────────────────────────────────────────────────────
GSTIN_RE = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z][Zz][0-9A-Z])\b")
_GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GST_STATES = {
    "01": "jammu and kashmir", "02": "himachal pradesh", "03": "punjab", "04": "chandigarh", "05": "uttarakhand",
    "06": "haryana", "07": "delhi", "08": "rajasthan", "09": "uttar pradesh", "10": "bihar", "11": "sikkim",
    "12": "arunachal pradesh", "13": "nagaland", "14": "manipur", "15": "mizoram", "16": "tripura",
    "17": "meghalaya", "18": "assam", "19": "west bengal", "20": "jharkhand", "21": "odisha", "22": "chhattisgarh",
    "23": "madhya pradesh", "24": "gujarat", "26": "dadra and nagar haveli and daman and diu", "27": "maharashtra",
    "29": "karnataka", "30": "goa", "31": "lakshadweep", "32": "kerala", "33": "tamil nadu", "34": "puducherry",
    "35": "andaman and nicobar islands", "36": "telangana", "37": "andhra pradesh", "38": "ladakh",
}


def gstin_valid(g: str) -> bool:
    """The GSTIN check character (mod-36 Luhn variant)."""
    g = str(g or "").upper()
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", g):
        return False
    total = 0
    for i, ch in enumerate(g[:14]):
        v = _GST_CHARS.index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    return _GST_CHARS[(36 - total % 36) % 36] == g[14]


def state_code_of(text: str) -> Optional[str]:
    t = str(text or "").lower()
    m = re.search(r"(?<!\d)(\d{2})(?!\d)", t)
    if m and m.group(1) in GST_STATES:
        return m.group(1)
    for code, name in sorted(GST_STATES.items(), key=lambda kv: -len(kv[1])):
        if re.search(r"\b%s\b" % re.escape(name), t):
            return code
    return None


# ── header ───────────────────────────────────────────────────────────────────
_SEP = r"[\s:.\-|#=]*"
_HEADER_LABELS = {
    "invoice_number": r"(?:tax\s+)?(?:invoice|inv|bill|credit\s+note|debit\s+note)\.?\s*(?:(?:number|num|no)\b\.?|#)",
    "invoice_date": r"(?:invoice|inv|bill|credit\s+note|debit\s+note)?\.?\s*(?:date|dt|dated)\b\.?(?!\s+of\s+(?:supply|removal|loss))",
    "po_number": r"(?:p\.?\s?o\.?|purchase\s+order|buyer'?s?\s+order|order)\s*(?:no|number|ref)\b\.?",
    "po_date": r"(?:p\.?\s?o\.?|purchase\s+order|order)\s*date\b",
    "grn_number": r"(?:grn|goods\s+received?\s+note|mrn)\s*(?:no|number)?\b\.?",
    "eway_bill": r"e[\s-]?way\s*bill\s*(?:no|number)?\b\.?",
    "lr_number": r"(?:l\.?r\.?|g\.?r\.?|lorry\s+receipt|consignment\s+note)\s*(?:no|number)\b\.?",
    "vehicle_number": r"vehicle\s*(?:no|number)\b\.?",
    "challan_number": r"(?:delivery\s+)?challan\s*(?:no|number)\b\.?",
    "place_of_supply": r"place\s+of\s+supply",
    "irn": r"\birn\b",
    # DOCINT-P1 (ISLA OfficeAgents.ReadInvoice / akg_lor.extract_fields aliases, located candidates only): the
    # identity of a quotation / estimate / job card and the dates of OTHER events are their own roles, never
    # the invoice's number or date; a bare 'Ref No' is a reference whose meaning is not established.
    "quotation_number": r"(?:quotation|quote|estimate|offer)\s*(?:ref\.?\s*)?(?:(?:number|no)\b\.?|#)",
    "quotation_date": r"(?:quotation|quote|estimate|offer)\s*(?:date|dt|dated)\b\.?",
    "job_card_number": r"job\s*card\s*(?:(?:number|no)\b\.?|#)",
    "reference_number": r"(?:our\s+|your\s+)?ref(?:erence)?\.?\s*(?:(?:number|no)\b\.?|#)",
    "delivery_date": r"(?:date\s+of\s+delivery|delivery\s*(?:date|dt)\b)",
    "dispatch_date": r"(?:date\s+of\s+(?:dispatch|despatch|shipment)|(?:dispatch|despatch|shipment|shipping)\s*(?:date|dt)\b)",
    "due_date": r"(?:payment\s+)?due\s*(?:date|dt|on)\b",
    "payment_date": r"(?:payment\s*(?:date|dt)\b|date\s+of\s+payment|paid\s+on\b)",
    "payment_terms": r"(?:payment\s+terms|terms\s+of\s+payment|credit\s+terms)",
}
_VALUE_PATTERNS = {
    "invoice_number": r"((?=[A-Za-z0-9/\-_.]*\d)[A-Za-z0-9][A-Za-z0-9/\-_.]*)",
    "po_number": r"((?=[A-Za-z0-9/\-_.]*\d)[A-Za-z0-9][A-Za-z0-9/\-_.]*)",
    "grn_number": r"((?=[A-Za-z0-9/\-_.]*\d)[A-Za-z0-9][A-Za-z0-9/\-_.]*)",
    "lr_number": r"((?=[A-Za-z0-9/\-_.]*\d)[A-Za-z0-9][A-Za-z0-9/\-_.]*)",
    "challan_number": r"((?=[A-Za-z0-9/\-_.]*\d)[A-Za-z0-9][A-Za-z0-9/\-_.]*)",
    "eway_bill": r"(\d{4}\s?\d{4}\s?\d{4})(?!\d)",
    "vehicle_number": r"([A-Z]{2}[\s-]?\d{1,2}[\s-]?[A-Z]{0,3}[\s-]?\d{3,4})",
    "invoice_date": r"(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}[\s-](?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,-]+\d{2,4}|\d{4}-\d{2}-\d{2})",
    "po_date": r"(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}[\s-](?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,-]+\d{2,4}|\d{4}-\d{2}-\d{2})",
    "place_of_supply": r"([A-Za-z0-9][A-Za-z .&()\d-]{1,40})",
    "irn": r"([0-9a-f]{64})",
    "quotation_number": r"((?=[A-Za-z0-9/\-_.]*\d)[A-Za-z0-9][A-Za-z0-9/\-_.]*)",
    "job_card_number": r"((?=[A-Za-z0-9/\-_.]*\d)[A-Za-z0-9][A-Za-z0-9/\-_.]*)",
    "reference_number": r"((?=[A-Za-z0-9/\-_.]*\d)[A-Za-z0-9][A-Za-z0-9/\-_.]*)",
    **{k: r"(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}[\s-](?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,-]+\d{2,4}|\d{4}-\d{2}-\d{2})" for k in ("quotation_date", "delivery_date", "dispatch_date", "due_date", "payment_date")},
    "payment_terms": r"([A-Za-z0-9][^|]{1,80})",
}
# the date of another event or document, never the invoice's own date
_OTHER_DATE = re.compile(r"(?i)\b(?:po|order|challan|due|lr|grn|e[\s-]?way|delivery|dispatch|despatch|shipment|"
                         r"shipping|payment|paid|quotation|quote|estimate|offer|upload(?:ed)?|received)\b")
_COMPILED_LABELS = {k: re.compile(r"(?i)(?<![a-z])" + v) for k, v in _HEADER_LABELS.items()}


def _after_label(cells: List[str], label: re.Pattern, value: re.Pattern) -> Optional[Tuple[str, int]]:
    """(value, cell index) where a label is followed by its value in the same cell or the
    next cell."""
    for i, c in enumerate(cells):
        m = label.search(c)
        if not m:
            continue
        rest = re.sub("^" + _SEP, "", c[m.end():])
        v = value.match(rest) if rest else None
        if v:
            return v.group(1).strip(" .,"), i
        if i + 1 < len(cells) and not rest.strip():
            v = value.match(re.sub("^" + _SEP, "", cells[i + 1]))
            if v:
                return v.group(1).strip(" .,"), i + 1
    return None


def _header_values(doc, lines) -> Dict[str, List[DocumentFact]]:
    found: Dict[str, List[DocumentFact]] = {}
    for idx, ln in enumerate(lines):
        for key, lab in _COMPILED_LABELS.items():
            if key == "invoice_number" and re.search(r"(?i)\be[\s-]?way\s*bill\b", ln["text"]):
                # Only an explicit invoice label on this line can override an
                # e-way label. Generic 'Bill No' belongs to the e-way document.
                lab = re.compile(r"(?i)(?<![a-z])(?:invoice|inv)\.?\s*(?:(?:number|num|no)\b\.?|#)")
            vpat = re.compile(_VALUE_PATTERNS.get(key, r"(\S.{0,60})"), re.I)
            hit = _after_label(ln["cells"], lab, vpat)
            if hit is None and lab.search(ln["text"]) and idx + 1 < len(lines):
                # label alone on its line: the value opens the next line
                rest = re.sub("^" + _SEP, "", lab.split(ln["text"], 1)[-1])
                if not rest.strip():
                    nxt = lines[idx + 1]
                    v = vpat.match(nxt["cells"][0] if nxt["cells"] else "")
                    if v:
                        f = _fact(doc, key, v.group(1).strip(" .,"), _ref(doc, nxt, nxt["text"]),
                                  basis="label on previous line: " + ln["text"][:60])
                        found.setdefault(key, []).append(f)
                continue
            if hit:
                val, col = hit
                if key == "invoice_date" and _OTHER_DATE.search(
                        ln["cells"][max(0, col - 1)] if col else ln["cells"][0]):
                    continue   # a 'date' labelled for another document or event
                if key == "reference_number" and _COMPILED_LABELS["po_number"].search(
                        ln["cells"][max(0, col - 1)] if col else ln["cells"][0]):
                    continue   # 'Order Ref No' is the purchase order's reference
                if key == "eway_bill":
                    val = re.sub(r"\s", "", val)
                found.setdefault(key, []).append(_fact(doc, key, val, _ref(doc, ln, col=col + 1),
                                                       basis="label: " + ln["cells"][col if col < len(ln["cells"]) else 0][:60]))
    return found


# ── parties ──────────────────────────────────────────────────────────────────
_SUPPLIER_LAB = re.compile(r"(?i)^\s*(?:seller|supplier|sold\s+by|vendor|billed\s+by|from|consignor|exporter|shipper|"
                           r"details\s+of\s+(?:supplier|seller))\b\s*(?:'s)?\s*(?:name|details)?\s*[:\-|]?\s*")
_BUYER_LAB = re.compile(r"(?i)^\s*(?:buyer|bill(?:ed)?\s+to|sold\s+to|customer|invoice\s+to|"
                        r"details\s+of\s+(?:receiver|buyer|recipient)|receiver|recipient|importer)\b\s*(?:'s)?\s*"
                        r"(?:name|details)?\s*(?:\(\s*bill(?:ed)?\s+to\s*\))?\s*[:\-|]?\s*")
_CONSIGNEE_LAB = re.compile(r"(?i)^\s*(?:consignee|ship(?:ped)?\s+to|deliver(?:y|ed)\s+(?:to|at|address))\b\s*"
                            r"(?:'s)?\s*(?:name|details)?\s*(?:\(\s*ship(?:ped)?\s+to\s*\))?\s*[:\-|]?\s*")
_BUSINESS = re.compile(r"(?i)\b(?:ltd|limited|pvt|private|llp|inc|corp(?:oration)?|co\.|company|traders?|trading|"
                       r"enterprises?|industries|agenc(?:y|ies)|works|stores|solutions|sons|brothers|associates|"
                       r"systems|electricals?|engineering|suppliers|distributors|mart|exports?|imports?)\b")
_NOT_NAME = re.compile(r"(?i)^(?:gstin|gst|pan|state|phone|ph|mob|tel|email|e-mail|address|cin|code|"
                       r"invoice|date|place|contact|website|www)\b|@|^\d")
_TITLE = re.compile(r"(?i)^(?:tax\s+invoice|invoice|bill\s+of\s+supply|retail\s+invoice|commercial\s+invoice|"
                    r"credit\s+note|debit\s+note|pro[\s-]?forma\s+invoice|original|duplicate|triplicate)")


def _stops_block(ln, c) -> bool:
    """A line that is no part of a party's name / address block: a title, another labelled
    header value, a totals line, a table row or a table header."""
    if len(ln["cells"]) >= 3 or _TITLE.match(c):
        return True
    if any(rx.search(c) for rx in _COMPILED_LABELS.values()) or any(rx.search(c) for _, rx in _TOTALS_RE):
        return True
    return sum(1 for w in re.split(r"\s+", c.lower()) if any(rx.search(w) for _, rx in _COLS_RE)) >= 3


def _party_block(lines, idx, col, lab_re) -> List[Tuple[Dict[str, Any], str]]:
    """The label's own remainder + the lines under it, in the label's column, until the next
    party label (max 7)."""
    out = []
    first = lines[idx]["cells"][col]
    rest = lab_re.sub("", first, count=1).strip(" :-|")
    if not rest and col + 1 < len(lines[idx]["cells"]):
        rest = lines[idx]["cells"][col + 1]       # label | value in two cells
    if rest:
        out.append((lines[idx], rest))
    for ln in lines[idx + 1: idx + 8]:
        cells = ln["cells"]
        c = cells[col] if col < len(cells) else (cells[0] if len(cells) == 1 else "")
        if not c:
            continue
        if (any(r.match(c) for r in (_SUPPLIER_LAB, _BUYER_LAB, _CONSIGNEE_LAB)) or _stops_block(ln, c)):
            break
        out.append((ln, c))
    return out


def _party(doc, block, role, status, basis) -> Dict[str, DocumentFact]:
    res: Dict[str, DocumentFact] = {}
    addr = []
    for ln, c in block:
        g = GSTIN_RE.search(c.upper())
        if g and role + "_gstin" not in res:
            res[role + "_gstin"] = _fact(doc, role + "_gstin", g.group(1).upper(), _ref(doc, ln, c), status, basis)
            continue
        if role + "_name" not in res:
            c = re.sub(r"(?i)^(?:name|party(?:'s)?\s+name)\s*[:\-]\s*", "", c).strip()
            if (not _NOT_NAME.search(c) and re.search(r"[A-Za-z]{2}", c)
                    and not re.fullmatch(r"(?i)(?:to|from|by|m/s\.?|mr|ms|mrs|details|name)\W*", c)):
                res[role + "_name"] = _fact(doc, role + "_name", re.sub(r"(?i)^m/s\.?\s*", "", c).strip(),
                                            _ref(doc, ln, c), status, basis)
            continue
        m = re.match(r"(?i)^state\s*(?:name)?\s*[:\-]?\s*(.+)$", c)
        if m and role + "_state" not in res:
            res[role + "_state"] = _fact(doc, role + "_state", m.group(1).strip(), _ref(doc, ln, c), status, basis)
            continue
        if not _NOT_NAME.search(c) or c.lower().startswith("address"):
            addr.append((ln, re.sub(r"(?i)^address\s*[:\-]?\s*", "", c)))
    if addr:
        res[role + "_address"] = _fact(doc, role + "_address", ", ".join(a for _, a in addr if a),
                                       _ref(doc, addr[0][0], addr[0][1]), status, basis)
    return res


def _parties(doc, lines) -> Dict[str, DocumentFact]:
    res: Dict[str, DocumentFact] = {}
    first_buyer_line = None
    for idx, ln in enumerate(lines):
        for col, c in enumerate(ln["cells"]):
            for role, lab in (("supplier", _SUPPLIER_LAB), ("buyer", _BUYER_LAB), ("consignee", _CONSIGNEE_LAB)):
                if lab.match(c) and role + "_name" not in res:
                    if role == "buyer" and first_buyer_line is None:
                        first_buyer_line = idx
                    for k, v in _party(doc, _party_block(lines, idx, col, lab), role, SOURCE_EXACT,
                                       "label: " + c[:40]).items():
                        res.setdefault(k, v)
    if "supplier_name" not in res:
        # unlabelled letterhead: the first business name above the title / first label
        for ln in lines[:8]:
            c = ln["cells"][0] if ln["cells"] else ""
            if _TITLE.match(c) or any(r.match(c) for r in (_BUYER_LAB, _CONSIGNEE_LAB)):
                continue
            if (_BUSINESS.search(c) or re.match(r"(?i)m/s\.?\s", c)) and not _NOT_NAME.search(c):
                res["supplier_name"] = _fact(doc, "supplier_name", re.sub(r"(?i)^m/s\.?\s*", "", c).strip(),
                                             _ref(doc, ln, c), LAYOUT_INFERRED,
                                             "letterhead: first business name on the page")
                break
    if "supplier_gstin" not in res:
        stop = first_buyer_line if first_buyer_line is not None else len(lines)
        assigned = {f.value for k, f in res.items() if k.endswith("_gstin")}
        found = []
        for ln in lines[:stop]:
            for g in GSTIN_RE.finditer(ln["text"].upper()):
                if g.group(1) not in assigned and g.group(1) not in {v for v, _ in found}:
                    found.append((g.group(1), ln))
        if len(found) == 1 or found and first_buyer_line is not None:
            g, ln = found[0]
            res["supplier_gstin"] = _fact(doc, "supplier_gstin", g, _ref(doc, ln), LAYOUT_INFERRED,
                                          "first GSTIN above the buyer block")
        elif found:
            # DOCINT-P1: several unlabelled GSTINs and no buyer block -- no party context, so none is the
            # supplier's; every one is kept as a candidate with its source (a valid format is no identity)
            res["_gstin_candidates"] = [_fact(doc, "gstin_candidate", g, _ref(doc, ln), REQUIRES_REVIEW,
                                              "unlabelled GSTIN; its party is not established") for g, ln in found]
    return res


# ── line items ───────────────────────────────────────────────────────────────
_COLS = [
    ("description", r"descr|particular"),
    ("sl", r"^(?:s\.?\s*no|sr\.?\s*no|sl\.?\s*no|s\.?\s*n\.?|#|no\.?|sr\.?|sl\.?)\.?$"),
    ("hsn", r"hsn|sac"),
    ("cgst_rate", r"cgst.*(?:rate|%)"), ("cgst", r"cgst"),
    ("sgst_rate", r"(?:sgst|utgst).*(?:rate|%)"), ("sgst", r"sgst|utgst"),
    ("igst_rate", r"igst.*(?:rate|%)"), ("igst", r"igst"),
    ("gst_rate", r"(?:gst|tax|vat)\s*(?:rate|%)|^(?:gst|tax|vat)\s*%|^rate\s*of\s*tax"),
    ("tax_amount", r"(?:gst|tax|vat)\s*(?:amt|amount)|^(?:gst|tax|vat)$"),
    ("taxable", r"taxable|assessable"),
    ("discount", r"disc"),
    ("item_code", r"item\s*code|part\s*(?:no|number|code)|sku|product\s*code|^code$|mat(?:erial)?\.?\s*code"),
    ("serial", r"serial|s/n|imei"),
    ("batch", r"batch|lot"),
    ("make", r"^make$|brand|manufacturer"),
    ("model", r"model"),
    ("uom", r"^uom$|^unit$|^units$|^per$|unit\s+of\s+measure|^u\.?o\.?m"),
    ("quantity", r"qty|quantity|^nos\.?$|^no\.?\s*of\s+(?:units?|pcs|pieces|items)$"),
    ("rate", r"rate|unit\s*price|price|mrp|unit\s*cost|cost\s*per\s*unit"),
    ("amount", r"amount|total|value|^net\b|^amt|^(?:rs|inr)\.?$"),
    ("description", r"descr|particular|item|goods|product|material|service|name|details|equipment|component"),
    ("remarks", r"remark|comment|^notes?$"),
    ("freight", r"freight"),
]
_COLS_RE = [(k, re.compile(p, re.I)) for k, p in _COLS]
_SUMMARY_ROW = re.compile(r"(?i)^\s*(?:sub[\s-]*total|total|grand\s+total|round(?:ed)?[\s-]*off|rounding|"
                          r"gst(?:\s*(?:amount|total))?(?:\s*@?\s*\d+(?:\.\d+)?\s*%)?(?=\s*(?:$|[:|@=(]|\d))|"
                          r"less\s*:?|add\s*:?|cgst|sgst|utgst|igst|freight|discount|taxable|net\s+(?:amount|payable)|"
                          r"(?:gst|cgst|sgst|utgst|igst|vat|tax)\b[^|\d]{0,40}?\b(?:if\s+(?:any|applicable)|as\s+applicable)|"
                          r"amount\s+(?:payable|chargeable)|payable|packing|transport|forwarding|handling|installation|erection|testing|insurance|other\s+(?:invoice\s+)?charges|tax[ -]inclusive|tax[ -]exclusive|non[ -]taxable|tcs|tds)(?:\b|(?<=%))")


def _header_texts(t: ExtractedTable) -> List[str]:
    """Header text per column; a two-row header (CGST | -- over Rate | Amt) is joined, the
    top row's group label carried over its blank cells."""
    top = [c.text for c in t.rows[t.header_row]]
    nxt = t.rows[t.header_row + 1] if t.header_row + 1 < t.n_rows else []
    sub = [c.text for c in nxt] if nxt and subheader_joins([c.text for c in nxt]) else []
    out, carry = [], ""
    for i in range(max(len(top), len(sub))):
        tp = top[i] if i < len(top) else ""
        carry = tp or (carry if sub else "")
        sp = sub[i] if i < len(sub) else ""
        out.append((carry + " " + sp).strip() if sp else tp)
    return out, bool(sub)


def map_columns(headers: List[str]) -> Dict[int, str]:
    """Key-major: each column kind (most specific first) takes the FIRST unassigned header
    cell it matches, so 'Item | Description' maps Description, not Item; a second amount
    column is the line total."""
    hl = [re.sub(r"\s+", " ", h.lower()).strip() for h in headers]
    mapping: Dict[int, str] = {}
    for key, rx in _COLS_RE:
        if key in mapping.values():
            continue
        for i, h in enumerate(hl):
            if h and i not in mapping and rx.search(h):
                mapping[i] = key
                break
    amt_rx = dict(_COLS_RE)["amount"]
    if "amount" in mapping.values():
        for i, h in enumerate(hl):
            if h and i not in mapping and amt_rx.search(h):
                first = next(j for j, k in mapping.items() if k == "amount")
                if i > first:
                    mapping[i] = "line_total"
                else:      # the later column is the line total
                    mapping[first], mapping[i] = "line_total", "amount"
                break
    return mapping


def is_item_table(mapping: Dict[int, str]) -> bool:
    v = set(mapping.values())
    return "description" in v and bool(v & {"amount", "quantity", "rate", "taxable", "line_total"})


def _qty_unit(text: str) -> Tuple[Optional[Decimal], str]:
    m = re.match(r"^\s*(-?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z][A-Za-z.]{0,10})?\s*$", text or "")
    if not m:
        return None, ""
    return dec(m.group(1)), (m.group(2) or "").rstrip(".")


def _duplicate_table(t, start, mapping, lines) -> bool:
    """Exact complete rows only; caller also requires an explicit copy marker."""
    def key(fields):
        return tuple(sorted((k, re.sub(r"\s+", " ", str(v)).strip().casefold()) for k, v in fields.items()))
    seen = {key({k: v.get("text", "") for k, v in l["fields"].items()}) for l in lines}
    rows = []
    for row in t.rows[start:]:
        cells = {mapping[c.col]: c.text for c in row if c.col in mapping and c.text}
        if cells.get("description"):
            rows.append(key(cells))
    return bool(rows) and all(r in seen for r in rows)


# Columns whose cell is a NUMBER in an item row: text there (pending / missing / a label) leaves
# the row's contribution to every sum unknown -- the row is material and unresolved, never 0.
_NUMERIC_ROLES = ("quantity", "rate", "amount", "taxable", "line_total", "tax_amount", "cgst", "sgst", "igst",
                  "cgst_rate", "sgst_rate", "igst_rate", "gst_rate", "discount", "freight")
_EMPTY_MARK = re.compile(r"^\s*(?:[-\u2013\u2014.]+|nil|n/?a)\s*$", re.I)


def _unresolved_row(t, ri, row, reason) -> Dict[str, Any]:
    return dict(table_id=t.table_id, row=ri, reason=reason,
                text=" | ".join(c.text for c in row if c.text)[:200],
                refs=[c.ref.__dict__ for c in row if c.text])


def _unreadable_number(key: str, text: str) -> bool:
    """The line-fact reader (`_line_facts`) cannot read this cell as its column's number."""
    if not text or _EMPTY_MARK.match(text) or dec(text) is not None:
        return False
    if key == "quantity":
        return _qty_unit(text)[0] is None
    if key.endswith("_rate") and "+" in text and re.search(r"\d", text):
        return False            # a composite printed rate ('9+9'): read as the sum of its parts
    return True


def _text_in_numeric_role(row, mapping) -> bool:
    return any(c.text and mapping.get(c.col) in _NUMERIC_ROLES and _unreadable_number(mapping[c.col], c.text)
               for c in row)


def _item_like(row) -> bool:
    """A row printed like an invoice item: leading text and >= 2 numbers, not a summary row."""
    filled = [c.text for c in row if c.text]
    first = next((x for x in filled if not is_numeric(x)), "")
    return bool(first) and not _SUMMARY_ROW.match(first) and sum(1 for x in filled if is_numeric(x)) >= 2


# rules 1.17: the header-CONTEXT reasons. A row withheld ONLY by them is still read under its own label row as a
# CANDIDATE line (exact cells, fields REQUIRES_REVIEW, its arithmetic an UNVERIFIED_DIAGNOSTIC), never a supported one.
_CONTEXT_REASONS = frozenset({GROUPED_HEADER_UNRESOLVED, HEADER_CONTEXT_UNRESOLVED})


def _line_items(doc, tables: List[ExtractedTable]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    """(lines, summary_rows, item_table_ids, duplicate_tables, unresolved_rows). A headerless
    table of the same width right after an item table continues it (a multi-page invoice) when
    its cells are anchored to that header; one that is NOT anchored is never silently skipped:
    its item-like rows are unresolved item coverage."""
    lines: List[Dict[str, Any]] = []
    summary: List[Dict[str, Any]] = []
    used_tables: List[str] = []
    prev_map, prev_width, prev_heads, prev_refs = None, None, [], []
    prev_ctx = ""           # the header-context reason the previous item table's columns rest on (rules 1.17)
    duplicate_tables: List[str] = []
    abstained: List[str] = []
    for t in tables:
        mapping, start, header_texts, header_refs = None, 0, [], []
        table_ctx = ""
        if t.header_row is not None:
            heads, two = _header_texts(t)
            m = map_columns(heads)
            if is_item_table(m):
                mapping, start, header_texts = m, t.header_row + (2 if two else 1), heads
                header_refs = [c.ref for c in t.rows[t.header_row]]
                table_ctx = HEADER_CONTEXT_UNRESOLVED if any(
                    g.get("status") == "UNRESOLVED" for g in (t.quality or {}).get("header_groups") or []) else ""
        if mapping is None and prev_map is not None and t.header_row is None and t.n_cols == prev_width and (
                t.kind != "aligned" or _anchored_to(t, prev_heads)):
            # An aligned run inherits the item mapping only when its cells were anchored to that header.
            mapping, start, header_texts, header_refs = prev_map, 0, prev_heads, prev_refs
            table_ctx = prev_ctx        # a continuation inherits the header context its mapping rests on
        if mapping is None:
            if prev_map is not None and t.header_row is None:
                # Rows printed like items after the item table, whose semantics cannot be proved
                # (a headerless continuation page): retained, unresolved, counted.
                for ri, row in enumerate(t.rows):
                    if _item_like(row):
                        abstained.append(_unresolved_row(
                            t, ri, row, "HEADERLESS_TABLE_AFTER_ITEM_TABLE: item-like row whose column "
                                        "semantics are not proved"))
            continue
        prev_map, prev_width, prev_heads, prev_refs = mapping, t.n_cols, header_texts, header_refs
        prev_ctx = table_ctx
        # Separate source tables remain separate evidence even if values match.
        # Duplicate candidates are findings, never a reason to discard rows.
        first_ref = t.rows[0][0].ref if t.rows and t.rows[0] else None
        copy_marker = False
        if first_ref and first_ref.line:
            page = next((p for p in doc.get("pages", []) if p.get("page") == first_ref.page), {})
            before = str(page.get("text", "")).splitlines()[:first_ref.line-1]
            copy_marker = any(re.fullmatch(r"(?i)\s*(?:copy|duplicate\s+copy)\s*", x) for x in before[-2:])
        if copy_marker and lines and _duplicate_table(t, start, mapping, lines):
            duplicate_tables.append(t.table_id)
            continue
        used_tables.append(t.table_id)
        row_line = False        # did the previous source row of this table produce lines[-1]?
        after_possible_header = False
        top = [re.sub(r"\s+", " ", c.text).strip().casefold() for c in t.rows[t.header_row] if c.text] \
            if t.header_row is not None else []
        for ri, row in enumerate(t.rows[start:], start=start):
            first_text = next((c.text for c in row if c.text and not is_numeric(c.text)), "")
            if top and [re.sub(r"\s+", " ", c.text).strip().casefold() for c in row if c.text] == top:
                row_line = False        # a repeated header (next page / printed again): no item
                continue
            if after_possible_header and (any(is_numeric(c.text) for c in row) or _text_in_numeric_role(row, mapping)):
                # Below a row that may be a new header, which columns these cells belong to is
                # unproved: retained, unresolved, never interpreted under the old header.
                abstained.append(_unresolved_row(t, ri, row, "FOLLOWS_POSSIBLE_HEADER"))
                row_line = False
                continue
            ctx = next((c.review_reason for c in row if c.review_reason in _CONTEXT_REASONS), "") or table_ctx
            other = any(c.review_reason in UNRESOLVED_SEMANTIC_REASONS and c.review_reason not in _CONTEXT_REASONS
                        for c in row)
            # rules 1.17: a row under unresolved header context takes the ordinary path below: an item becomes a
            # CANDIDATE line, a summary row a candidate reading (both demoted after the restricted comparisons)
            if other:
                # The table itself withdrew this row's semantic placement (a possible new header, a
                # row below one, a delimited row whose cell count differs from its header): kept,
                # unresolved, never read as an item under the old header.
                if any(c.review_reason == "POSSIBLE_HEADER" for c in row):
                    after_possible_header = True
                if (any(is_numeric(c.text) for c in row) or _text_in_numeric_role(row, mapping)) \
                        and not _SUMMARY_ROW.match(first_text):
                    why = next((c.review_reason for c in row if c.review_reason in UNRESOLVED_SEMANTIC_REASONS), ctx)
                    abstained.append(_unresolved_row(t, ri, row, {"POSSIBLE_HEADER": "POSSIBLE_HEADER_OR_TEXT_ROW",
                                                                  "BELOW_POSSIBLE_HEADER": "FOLLOWS_POSSIBLE_HEADER"}.get(why, why)))
                row_line = False
                continue
            if t.kind == "aligned" and any(c.status == REQUIRES_REVIEW for c in row):
                # Full generic cells survive; sparse invoice roles abstain. An item row left out
                # makes the line set incomplete, so sums over it are not checkable.
                if (any(is_numeric(c.text) for c in row) or _text_in_numeric_role(row, mapping)) \
                        and not _SUMMARY_ROW.match(first_text):
                    abstained.append(_unresolved_row(t, ri, row, "POSSIBLE_HEADER_OR_TEXT_ROW" if any(
                        c.review_reason == "POSSIBLE_HEADER" for c in row) else "UNPROVED_COLUMN_POSITIONS"))
                row_line = False
                continue
            cells = {mapping[c.col]: c for c in row if c.col in mapping and c.text}
            # A tax-labelled row with no quantity is a summary reading ('Provisional GST | | 18.00'),
            # never an item: its amount is decided by the totals reader (open when unrecognised).
            tax_row = bool(_TAX_WORD.search(first_text)) and not _NOT_TAX_AMOUNT.search(first_text)
            if (_SUMMARY_ROW.match(first_text) or tax_row) and "quantity" not in cells:
                nums = [c for c in row if is_numeric(c.text)]
                if nums:
                    summary.append(dict(label=first_text, cell=nums[-1], row=row, candidate=ctx))
                continue
            has_num = any(k in cells and dec(cells[k].text) is not None
                          for k in ("quantity", "rate", "amount", "taxable", "line_total"))
            if _text_in_numeric_role(row, mapping) and ("description" in cells or "item_code" in cells):
                # 'Washer | pending | pending | pending': an item whose figures are not stated as
                # numbers. Retained; its contribution is unknown, so sums over it wait.
                texts = [c.text.casefold() for c in row if c.text]
                if not any(is_numeric(x) for x in texts) and len(set(texts)) == len(texts) >= 2:
                    # Distinct all-text cells: this may be a new header (any table kind); the
                    # rows below it are not read under the old one.
                    after_possible_header = True
                    abstained.append(_unresolved_row(t, ri, row, "POSSIBLE_HEADER_OR_TEXT_ROW"))
                else:
                    abstained.append(_unresolved_row(t, ri, row, "NON_NUMERIC_VALUE_IN_NUMERIC_COLUMN"))
                row_line = False
                continue
            if not has_num:
                # Only a row whose sole text sits under the description column continues the
                # description; text under any other header (a new table's header, another
                # column's label) is that column's evidence, never description text.
                if "description" in cells and lines and row_line and not any(is_numeric(c.text) for c in row) \
                        and all(mapping.get(c.col) == "description" for c in row if c.text) \
                        and "description" in lines[-1]["fields"]:
                    lines[-1]["fields"]["description"]["value"] += " " + cells["description"].text
                    lines[-1]["refs"].append(cells["description"].ref)
                    lines[-1]["consumed_refs"].append(cells["description"].ref)
                    if cells["description"].status == LAYOUT_INFERRED:
                        lines[-1]["fields"]["description"]["status"] = LAYOUT_INFERRED
                continue
            if "description" not in cells and "item_code" not in cells:
                # Figures with no item identity (a row missing its description): retained and
                # unresolved -- its amount is material to every sum, its item is unknown.
                if not _SUMMARY_ROW.match(first_text):
                    abstained.append(_unresolved_row(t, ri, row, "ITEM_ROW_WITHOUT_DESCRIPTION"))
                row_line = False
                continue
            f: Dict[str, Dict[str, Any]] = {}
            heads_by_key = {mapping[i]: (header_texts[i] if i < len(header_texts) else "") for i in mapping}
            head_refs = {mapping[i]: (header_refs[i] if i < len(header_refs) else None) for i in mapping}
            for key, c in cells.items():
                f[key] = dict(text=c.text, ref=c.ref, value=c.text, status=c.status, header=heads_by_key.get(key, ""),
                              header_ref=head_refs.get(key))
            lines.append(dict(line_no=len(lines) + 1, table_id=t.table_id, fields=f,
                              refs=[c.ref for c in row if c.text],
                              # rules 1.10: the cells this line actually READ (its mapped fields); an unmapped
                              # populated cell of the same row is not consumed by the line
                              consumed_refs=[c.ref for c in cells.values()], candidate=ctx))
            row_line = True     # a wrapped description continues a candidate line too
            if ctx:
                # rules 1.17: still an unresolved item row (coverage, accountability); the line is a candidate
                abstained.append(dict(_unresolved_row(t, ri, row, ctx), candidate=True))
    return lines, summary, used_tables, duplicate_tables, abstained


_LOOSE_SPLIT = re.compile(r"\s*\|\s*|	+|\s{2,}")


_MONEY_TOKEN = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?(?![\w.])|(?<![\w.])-?\d+\.\d{2}(?![\w.])")


def _label_ok(text: str) -> bool:
    """A recognised financial label (the readers' own label vocabulary): what a summary reading's label must be."""
    t = str(text or "")
    return bool(_CHARGE.search(t) or _LEVY_WORD.search(t) or any(rx.search(t) for _, rx in _TOTALS_RE))


# Presentation tokens a printed role label may carry beside its role words (currency marker, a rate, a closing
# parenthesis) -- removed before the exactness test; never a semantic word.
_LABEL_DRESS = re.compile(r"(?i)\(?\s*(?:in\s+)?\b(?:rs|inr)\b\.?\s*\)?|[₹$€£]|@?\s*\d+(?:\.\d+)?\s*%|\(\s*\)")
_LABEL_TAIL = re.compile(r"(?i)(?:\s*\b(?:amount|value|charges?|total)\b)*")
_LABEL_RATE = re.compile(r"(?i)\b(?:gst|cgst|sgst|utgst|igst|vat|tax)\s*@?\s*\d+(?:\.\d+)?\s*%")
# The definite tax-treatment words the reader itself interprets into a reading's `tax_treatment` (`_tax_treatment`,
# `_CHARGE_PREFIX`): read into an attribute, hence accounted. Uncertainty words are NOT here -- they stay unaccounted.
_LABEL_TREATMENT = re.compile(r"(?i)\b(?:non\s*taxable|not\s+taxable|(?:not|non|un)\s*exempt(?:ed)?|(?:tax\s+)?exempt"
                              r"(?:ed)?|tax\s+inclusive|tax\s+exclusive|inclusive\s+(?:of\s+)?(?:gst|tax)|exclusive\s+"
                              r"(?:of\s+)?(?:gst|tax)|(?:gst|tax)\s+(?:inclusive|exclusive)|taxable)\b")


def _label_exact(text: str) -> bool:
    """Rules 1.11: the label in front of a summary figure is EXACTLY a role label -- an optional qualifier prefix
    (add / plus / less / total), ONE recognised role expression, presentation words (amount / value / charges /
    total), currency / rate dress and separators -- and nothing else. 'Subtotal subject to rebate agreement' is not:
    the role word is found, but the rest of the label is unaccounted, so the label is not consumed and the reading's
    role is marked for review. A structural exactness test, never a list of suspicious words."""
    def norm(x):
        return re.sub(r"[\s:=|\-.()/]+", " ", _LABEL_DRESS.sub(" ", x)).strip()
    t = norm(str(text or ""))
    if not t:
        return False
    # second reading: the charge's own treatment and rate words ('Packing taxable GST 12%') read into attributes
    read = re.sub(r"\s+", " ", _LABEL_TREATMENT.sub(" ", norm(_LABEL_RATE.sub(" ", str(text or ""))))).strip()
    for u in dict.fromkeys((t, read)):
        for rx in [_CHARGE] + [r for _, r in _TOTALS_RE] + [_LEVY_WORD]:
            for m in rx.finditer(u):
                if _QUAL_PREFIX.fullmatch(u[:m.start()]) and _LABEL_TAIL.fullmatch(u[m.end():].rstrip()):
                    return True
    return False


def _statement_ok(text: str) -> bool:
    """A segment that is itself tax wording ('GST extra', 'Prices inclusive of GST'): what a whole-line tax statement
    consumes. A segment that also names a charge is not consumed by a tax statement. Rules 1.11: EVERY clause of the
    segment (split at ';' / ',') must be tax wording -- 'GST extra; rebate awaits agreement' is two statements, and a
    tax statement never consumes the other one."""
    clauses = [c for c in re.split(r"[;,]", _TAX_IDENTIFIER.sub(" ", str(text or ""))) if c.strip()]
    return bool(clauses) and all(_LEVY_WORD.search(c) and not _CHARGE.search(c) for c in clauses)


_STATEMENT_KEYS = ("tax.applicability", "tax.interpretation")


def consumption(*fact_groups) -> Tuple[Dict[Tuple[Any, ...], Dict[str, Any]], Dict[Tuple[Any, ...], List[Dict[str, Any]]]]:
    """EXACT source-unit consumption (rules 1.10): each reading / header field claims only its own source units --
    a table CELL by its exact identity (`accounting.cell_key`), or its own SEGMENT(S) of a text line, resolved by
    `accounting.claim_units` (figure claim: the segment printing its figure behind a recognised label; value claim:
    the one segment printing its value; statement claim: only the segments that are themselves tax wording). Never a
    whole line or row, never a string subtraction. Idempotent: one unit is consumed once whatever claims repeat it.
    The ONE builder for the item-set and the stated-component scopes. Returns (cells, texts)."""
    cells: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    texts: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = {}
    seen = set()
    for kind, facts in zip(("SUMMARY_READING", "HEADER_FIELD", "STATED_COMPONENT", "STATED_CONTEXT"), fact_groups):
        for f in facts:
            if (kind, f.fact_id) in seen:
                continue
            seen.add((kind, f.fact_id))
            ref = f.ref
            if ref.table_id and ref.column is not None:
                cells.setdefault(accounting.cell_key(ref), dict(kind_label=kind, fact_id=f.fact_id,
                                                                label_ok=_label_ok if f.key.startswith(("total.", "tax."))
                                                                else None, label_exact=_label_exact))
                continue
            if ref.line is None:
                continue
            if f.key in _STATEMENT_KEYS or (f.key.startswith(("total.", "tax.")) and not (f.raw_text or "").strip()):
                claim = dict(kind="statement", statement_ok=_statement_ok)
            elif f.key.startswith(("total.", "tax.")):
                claim = dict(kind="figure", raw_text=f.raw_text, label_ok=_label_ok, label_exact=_label_exact)
            else:
                claim = dict(kind="value", value=str(f.value or ""))
            claim.update(kind_label=kind, fact_id=f.fact_id)
            texts.setdefault((ref.page, ref.line), []).append(claim)
    return cells, texts


def _item_scope(doc, records, tables, item_tables, duplicate_tables, abstained, readings, header, items):
    """The invoice ITEM-SET scope, decided by the ONE shared accountability contract (`accounting.scope_view`)
    over the shared records, per SOURCE UNIT (rules 1.10). Consumed: each interpreted item line's MAPPED cells
    (`consumed_refs` -- never its unmapped populated cells), each retained item row (INVOICE_ITEM_UNRESOLVED,
    counted in coverage), the second header row of a two-row item header, and each reading's / header field's own
    exact units (`consumption`). Every other unit of the document (its first line to its END) is excluded only on a
    positive reason, else it is UNRESOLVED and joins the retained item rows (coverage PARTIAL). Table ownership is
    never consumption; a duplicate copy table stays excluded on its copy marker + row correspondence. Returns
    {rows (new unresolved item rows), dispositions, units, status, scope}."""
    cells, texts = consumption(readings, header.values())
    # rules 1.19 (P1-BOUNDED-B1): every consumed ref is judged on its OWN source cell text -- a wrapped description
    # continuation has no mapped field of its own, and the empty fallback used before made 'assembly; rebate pending'
    # look closed (consumed, its pending rebate lost to accountability)
    text_of = {accounting.cell_key(c.ref): c.text for t in tables for row in t.rows for c in row if c.text}
    for ln in items:
        roles = {accounting.cell_key(f["ref"]): k for k, f in ln["fields"].items()}
        for ref in ln.get("consumed_refs", []):
            key, text = roles.get(accounting.cell_key(ref), ""), text_of.get(accounting.cell_key(ref), "")
            if key not in _NUMERIC_ROLES and (_text_cell_open(text) or key == "remarks" and _REMARK_OPEN.search(text)):
                continue                 # rules 1.11: decided as its own unit (UNRESOLVED), never consumed
            cells[accounting.cell_key(ref)] = dict(kind_label="ITEM_TABLE_ROW")
    for a in abstained:
        for ref in a["refs"]:            # retained, unresolved: counted in coverage, never complete input
            cells[accounting.cell_key(ref)] = dict(kind_label="INVOICE_ITEM_UNRESOLVED")
    for t in tables:
        if t.table_id in item_tables and t.header_row is not None and t.header_row + 1 < len(t.rows):
            _, two = _header_texts(t)
            if two:                      # the second line of a two-row header IS header text (`_header_texts`)
                for c in t.rows[t.header_row + 1]:
                    if c.text:
                        cells[accounting.cell_key(c.ref)] = dict(kind_label="ITEM_TABLE_HEADER")
    separate = set()
    for t in tables:
        if t.table_id in set(item_tables) | set(duplicate_tables) or t.header_row is None:
            continue
        heads, _ = _header_texts(t)
        if not set(map_columns(heads).values()) & set(_NUMERIC_ROLES):
            separate.add(t.table_id)       # its own confirmed header carries no invoice amount role
    # The identity region: figure-free, component-free text ABOVE the calculation's first financial evidence (the
    # first item-table row, else the first located summary reading). With no financial evidence at all, the whole
    # document is the identity region (figures / components stay unresolved everywhere).
    positions = [((r["ref"]["page"] or 0), r["ref"]["line"] if r["ref"]["line"] is not None else r.get("anchor"))
                 for r in records if (r.get("table_id") or "") in set(item_tables)]
    positions = [p for p in positions if p[1] is not None]
    reading_pos = [((f.ref.page or 0), f.ref.line) for f in readings if f.ref.line is not None
                   and f.key.startswith("total.")]
    first = min(positions + reading_pos) if positions + reading_pos else None
    identity_before = first if first is not None else (10 ** 9, 10 ** 9)
    # RESTRICTION D: the item-set scope is the WHOLE document; position, punctuation or a parse failure never
    # establishes irrelevance of a figure or a component -- only scope_view's positive exclusions do. With no
    # interpreted item table and nothing unresolved anywhere, the item set stays NOT_APPLICABLE.
    start = (0, -1) if records else None
    view = accounting.scope_view(records, scope="the invoice item set", start=start, cells=cells, texts=texts,
                                 separate_tables=separate, copy_tables=duplicate_tables,
                                 identity_before=identity_before)
    if not positions and not view["unresolved"]:
        view = accounting.scope_view(records, scope="the invoice item set", start=None)
    # rules 1.11: every cell key whose unit stayed UNRESOLVED -- an item line whose own row holds one has its local
    # arithmetic withheld (`_authorize`, LINE_SOURCE_UNRESOLVED)
    open_cells = {}
    for r in records:
        k3 = (r["ref"]["page"], r["ref"]["line"], r.get("part", 0)) if r["ref"]["line"] is not None else (
            r["ref"]["page"], "%s#%s" % (r.get("table_id") or "", r["ref"]["row"]), 0)
        for u, d in zip(r.get("units") or [], view.get("units", {}).get(k3, [])):
            if u.get("key") and d[1] == "UNRESOLVED_MATERIAL":
                open_cells[u["key"]] = d[2]
    # rules 1.18 (P1-FINAL-B1): a CANDIDATE line's whole row is retained (INVOICE_ITEM_UNRESOLVED) above, so its
    # cells never reach scope_view's per-unit decision; its unmapped populated cells are decided here with the SAME
    # unit rule, so an independent blocker stays one of the line's own reasons.
    # rules 1.19 (P1-BOUNDED-B1, FINAL CAPABILITY RESTRICTION): consuming a TEXT cell (a mapped description / code, a
    # wrapped continuation) is EXTRACTION -- the item's identity -- never proof that every proposition in it is
    # financially resolved ('Bearing rebate pending', 'assembly; rebate pending'). No structural boundary separates
    # descriptive text from a financial qualification without unproved interpretation, so every consumed text unit of
    # a line stays its own open FINANCIAL obligation (named by its own source text) and the line's arithmetic is an
    # unverified diagnostic. Item-set consumption, coverage and accountability above are unchanged (no duplicate
    # obligation); only the line's financial authority is withheld.
    for ln in items:
        roles = {accounting.cell_key(f["ref"]): k for k, f in ln["fields"].items()}
        consumed = {accounting.cell_key(r) for r in ln.get("consumed_refs", [])}
        for ref in ln.get("refs", []):
            key = accounting.cell_key(ref)
            text = text_of.get(key, "")
            # a consumed ref with no mapped field of its own is a wrapped description continuation
            role = roles.get(key, "description") if key in consumed else None
            item_text = role in _ITEM_TEXT_ROLES
            if role in _NUMERIC_ROLES or not text.strip():
                continue                 # a read figure
            if not item_text and (not ln.get("candidate") or role is not None and not _text_cell_open(text)):
                continue                 # scope_view's unit (interpreted line); a closed coded cell (rules 1.18)
            d = accounting.unit_disposition(text, identity_region=False, row=True)
            if item_text and not (_text_cell_open(text) or role == "remarks" and _REMARK_OPEN.search(text)):
                # the registered restriction (a closed item text: 'Bearing', 'Bearing rebate pending' alike)
                why = d[1] if d[0] == "UNRESOLVED_MATERIAL" else "item text '%s'" % text[:60]
                open_cells.setdefault(key, "%s: consumed as item text; its financial content is not established (%s)"
                                      % (ITEM_TEXT_RESTRICTION, why))
            elif d[0] == "UNRESOLVED_MATERIAL":     # an open unit: an independent blocker (rules 1.11 / 1.18)
                open_cells.setdefault(key, d[1])
    rows = [dict(table_id=r.get("table_id") or "", row=r["ref"]["row"],
                 reason="UNACCOUNTED_LINE_IN_ITEM_REGION: " + r["scope_reason"], text=r.get("text", r["excerpt"]),
                 refs=[dict(r["ref"], method=next((p.get("method") for p in doc.get("pages") or []
                                                   if p.get("page") == r["ref"]["page"]), ""),
                            excerpt=r.get("text", r["excerpt"])[:160])]) for r in view["unresolved"]]
    return dict(rows=rows, dispositions=view["dispositions"], units=view.get("units", {}), status=view["status"],
                scope=view["scope"], open_cells=open_cells)


# DOCINT-P1: a REMARKS cell (ISLA remark / comment alias) is free text where adjustments are written: any figure or
# financial word leaves it its own UNRESOLVED unit (and the line withheld), as an unmapped cell was before.
# rules 1.19: the item TEXT roles -- free text naming / describing the item (plus a wrapped continuation). Consuming
# one is extraction, never financial resolution (`_item_scope`). Coded roles (sl, hsn, serial, batch, uom) keep their
# own existing restrictions.
_ITEM_TEXT_ROLES = ("description", "item_code", "make", "model", "remarks")
ITEM_TEXT_RESTRICTION = "ITEM_TEXT_FINANCIAL_CONTENT_UNESTABLISHED"
_REMARK_OPEN = re.compile(r"(?i)\d|%|\b(?:discount|disc|less|deduct\w*|adjust\w*|extra|add(?:itional)?|charges?|tax|gst|"
                          r"freight|rebate|credit|debit|refund|advance|paid|balance|excl\w*|incl\w*|net|round\w*|"
                          r"cost|price|rate|amount|rs|inr|pending|tbd)\b")


def _text_cell_open(text: str) -> bool:
    """Rules 1.11: a mapped TEXT cell (description, code, unit ...) the line reads as its text is not thereby shown
    to be financially inert. It is left to its own unit decision when it carries a further clause (';'), a monetary
    figure the line did not read, or names an open financial component -- 'Bearing; freight pending'."""
    t = str(text or "")
    return ";" in t or accounting.has_amount(t) or accounting.names_open_component(t)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text)).strip().casefold()


def _norm_row(row) -> List[str]:
    return [_norm(c.text) for c in row if c.text]


def _anchored_to(t: ExtractedTable, heads: List[str]) -> bool:
    """Every located cell of a headerless aligned table sits under the same header text."""
    located = [c for r in t.rows for c in r if c.text and c.col >= 0]
    return bool(located) and all(c.col < len(heads) and c.semantic_header and c.semantic_header == heads[c.col]
                                 for c in located)


def _line_facts(doc, ln, adjustment_note=False) -> Dict[str, DocumentFact]:
    out = {}
    for key, c in ln["fields"].items():
        text = c["value"]
        if c.get("status") == REQUIRES_REVIEW:
            out[key] = _fact(doc, "line." + key, text, c["ref"], REQUIRES_REVIEW,
                             "source cell formatting/alignment requires review")
            continue
        if key == "quantity":
            q, unit = _qty_unit(text)
            if q is not None:
                out[key] = _num_fact(doc, "line.quantity", q, c["ref"], "column: quantity", unit)
                out[key].raw_text = text
                if unit and "uom" not in ln["fields"]:
                    out["uom"] = _fact(doc, "line.uom", unit, c["ref"], basis="unit printed with quantity")
                continue
        if key.endswith("_rate") and "+" in text and dec(text) is None:
            parts = [dec(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]
            if parts:
                out[key] = _num_fact(doc, "line." + key, sum(parts, Decimal(0)), c["ref"],
                                     "sum of the printed component rates '%s'" % text, "%", status=DERIVED)
                out[key].raw_text = text
                out[key].printed_scale = None
                continue
        if key in ("rate", "amount", "taxable", "line_total", "quantity") and (re.match(r"^\s*[-–]\s+\d", text) or
                (key == "rate" and not adjustment_note and re.match(r"^\s*-\d", text))):
            out[key] = _fact(doc, "line." + key, text.strip(), c["ref"], REQUIRES_REVIEW,
                             "a leading dash: sign or separator cannot be told apart")
            continue
        if key in ("rate", "amount", "taxable", "line_total", "cgst", "sgst", "igst", "tax_amount", "discount",
                   "freight", "cgst_rate", "sgst_rate", "igst_rate", "gst_rate"):
            d = dec(text)
            if d is not None:
                unit = "%" if (key.endswith("_rate") or (key == "discount" and "%" in text + c.get("header", ""))) else ""
                out[key] = _num_fact(doc, "line." + key, d, c["ref"], "column: " + key, unit)
                out[key].raw_text = text
                continue
        inferred = c.get("status") == LAYOUT_INFERRED
        out[key] = _fact(doc, "line." + key, text.strip(), c["ref"], LAYOUT_INFERRED if inferred else SOURCE_EXACT,
                         "column: " + key + ("; continuation line attached by layout" if inferred else ""))
    if out.get("quantity") and out.get("uom"):
        # A 'per' column is the rate's pricing basis, not the quantity's unit; a quantity printing its own
        # different unit keeps it (the conflict is `unit_basis`'s to report, never overwritten).
        own = out["quantity"].unit
        if not re.fullmatch(r"(?i)\s*per\s*", (ln["fields"].get("uom") or {}).get("header", "") or "") and (
                not own or _unit_canon(own) == _unit_canon(out["uom"].value)):
            out["quantity"].unit = str(out["uom"].value)
            out["quantity"].finalize()
    return out


# ── totals ───────────────────────────────────────────────────────────────────
_TOTALS = [
    ("payable_amount", r"(?:net\s*(?:amount\s*)?|amount\s*|total\s*(?:amount\s*)?)?payable\b"),
    ("grand_total", r"grand\s*total|invoice\s*(?:total|value|amount)|total\s*invoice\s*(?:value|amount)|"
                    r"net\s*(?:payable|amount)|total\s*amount\s*(?:payable|after\s*tax)|amount\s*payable|"
                    r"total\s*payable|total\s*amount\s*\(?(?:incl|inclusive)"),
    ("round_off", r"round(?:ed)?[\s-]*off|rounding"),
    ("tax_qualified", r"\b(?:gst|cgst|sgst|utgst|igst|vat|tax)\b[^:|=\d]{0,40}?\b(?:if\s+(?:any|applicable|charged|levied)|"
                      r"as\s+applicable|wherever\s+applicable|where\s+applicable|subject\s+to|to\s+be\s+confirmed|"
                      r"tbc|tbd|may\s+apply|if\s+payable|optional|provisional)\b"),
    ("total_tax", r"total\s*(?:gst|tax)\b(?:\s*amount)?|tax\s*(?:amount\s*)?total|\bgst(?:\s*(?:amount|total))?(?=\s*(?:[:|@=(]|\d|$))"),
    ("taxable_total", r"taxable\s*total|total\s*taxable\b(?:\s*(?:value|amount))?|(?:total\s*)?taxable\s*(?:value|amount)|assessable\s*value|total\s*before\s*tax|"
                      r"amount\s*before\s*tax"),
    ("subtotal", r"sub[\s-]*total|gross\s*(?:amount|total)"),
    ("discount_total", r"(?:less\s*:?\s*)?(?:trade\s+|cash\s+)?discount"),
    ("freight", r"freight|transport(?:ation)?\s*charges?|packing\s*(?:&|and)\s*forwarding|p\s*&\s*f\b|"
                r"cartage|delivery\s*charges|loading\s*charges"),
    ("cgst_total", r"\bcgst\b"),
    ("sgst_total", r"\b(?:sgst|utgst)\b"),
    ("igst_total", r"\bigst\b"),
    ("total_unlabelled", r"^\s*total\b"),
]
_TOTALS_RE = [(k, re.compile(r"(?i)" + p)) for k, p in _TOTALS]
_WORDS = re.compile(r"(?i)\b(?:rupees|in\s+words|only)\b")
_QUAL_PREFIX = re.compile(r"(?i)[\s:(|-]*(?:(?:add|plus|total|less)\b[\s:(|-]*)?")
# Words in front of a tax label that make the amount ANOTHER role's (a charge's, a discount's,
# a total's); anything else in front ('applicable GST to be confirmed') keeps it the tax.
_OTHER_ROLE_PREFIX = re.compile(r"(?i)\d|\b(?:discount|sub[\s-]*total|grand|payable|taxable|amount|value|price|"
                                r"freight|packing|forwarding|handling|installation|erection|testing|transport\w*|"
                                r"insurance|cartage|delivery|loading|charges?|round\w*|in\s+words|rupees)\b")
_TAX_WORD = re.compile(r"(?i)\b(?:gst|cgst|sgst|utgst|igst|vat|cess|tax)\b")
_NOT_TAX_AMOUNT = re.compile(r"(?i)gstin|\b(?:gst|tax|vat)\s*(?:reg\w*|no\b|number|identification|id\b)|"
                             r"tax\s+invoice|\bpan\b|\bhsn\b|\bsac\b|inclusive|exclusive|\btds\b|\btcs\b")


def _qual_prefix_ok(prefix: str) -> bool:
    return bool(_QUAL_PREFIX.fullmatch(prefix)) or not _OTHER_ROLE_PREFIX.search(prefix)
_CHARGE = re.compile(r"(?i)\b(?:freight|packing|forwarding|handling|installation|erection|testing|transport(?:ation)?|insurance|cartage|delivery|loading|other\s+(?:invoice\s+)?charges?|p\s*&\s*f)\b")
_CHARGE_PREFIX = re.compile(r'(?i)\s*(?:(?:add|plus|total|taxable|non[ -]taxable|not[ -]+taxable|(?:not|non|un)[ -]*exempt(?:ed)?|(?:tax[ -])?exempt(?:ed)?|tax[ -]inclusive|tax[ -]exclusive)[\s:/?()-]*)*')
_ROLES = dict(subtotal="SUBTOTAL", taxable_total="TAXABLE_TOTAL", total_tax="TAX_TOTAL",
              total_before_tax="TOTAL_BEFORE_TAX",
              cgst_total="CGST_TOTAL", sgst_total="SGST_TOTAL", igst_total="IGST_TOTAL",
              round_off="ROUND_OFF", grand_total="GRAND_TOTAL", payable_amount="PAYABLE_AMOUNT",
              freight="CHARGE_TOTAL", total_unlabelled="AMBIGUOUS_TOTAL", tax_qualified="TAX_QUALIFIED",
              tax_unresolved="TAX_UNRESOLVED", tax_applicability="TAX_APPLICABILITY_UNRESOLVED")
# Tax readings whose applicability / role is open: neither confirmed tax nor zero.
_OPEN_TAX_ROLES = ("TAX_QUALIFIED", "TAX_UNRESOLVED", "TAX_APPLICABILITY_UNRESOLVED")
# A tax label the document itself qualifies: the printed amount's applicability is open.
_TAX_QUALIFIER = re.compile(r"(?i)\b(?:if\s+(?:any|applicable|charged|levied)|as\s+applicable|wherever\s+applicable|"
                            r"where\s+applicable|subject\s+to|to\s+be\s+confirmed|tbc|tbd|may\s+apply|if\s+payable|"
                            r"optional|provisional|extra\s+as\s+applicable|eligib\w*|conditional|tentative|pending|"
                            r"awaiting|unconfirmed|undetermined|applicability|to\s+be\s+(?:determined|advised|"
                            r"verified|decided|finali[sz]ed|notified))\b")
# Any word naming a tax or levy (wider than _TAX_WORD, which also decides item vs summary rows).
_LEVY_WORD = re.compile(r"(?i)\b(?:gst|cgst|sgst|utgst|igst|vat|cess|tax(?:es)?|levy|levies|"
                        r"(?:customs|excise|import|stamp)\s+dut(?:y|ies))\b")
# Identifier / title uses of tax words: never a statement about this invoice's tax.
_TAX_IDENTIFIER = re.compile(r"(?i)gstin|\b(?:gst|tax|vat)\s*(?:reg\w*|no\b\.?|number|identification|id\b)|"
                             r"tax\s+invoice|\bpan\b|\bhsn\b|\bsac\b|\btds\b|\btcs\b")


def _qualified_levy(label: str) -> bool:
    """A tax / levy amount the document itself qualifies ('levy payable if applicable', 'GST pending
    confirmation'): its role is an OPEN tax reading, never a payable / grand total / confirmed tax."""
    m = _LEVY_WORD.search(label)
    return bool(m) and bool(_TAX_QUALIFIER.search(label)) and not _TAX_IDENTIFIER.search(label) \
        and not _CHARGE.search(label) and _qual_prefix_ok(label[:m.start()])


def _tax_treatment(label):
    if re.search(r"(?i)\?|n['’]t\b|\b(?:if|or|unless|may|might|could|pending|provisional|unconfirmed|uncertain|subject\s+to|to\s+be\s+confirmed|tbd|unclear|never\s+taxable|no\s+(?:gst|tax))\b|\b(?:not|non|un)[ -]*(?:non[ -]?taxable|exempt(?:ed)?)\b",label):
        return 'UNKNOWN'
    if re.search(r'(?i)\bnot\b',label) and not re.search(r'(?i)\bnot[ -]+taxable\b',label):
        return 'UNKNOWN'
    non_pattern = r"(?i)\b(?:non[ -]?taxable|not[ -]+taxable|exempt(?:ed)?)\b"
    non_taxable = bool(re.search(non_pattern, label))
    explicitly_taxable = bool(re.search(r'(?i)\btaxable\b',re.sub(non_pattern,'',label)))
    inclusive = bool(re.search(r"(?i)(?:tax[ -]inclusive|inclusive\s*(?:of\s*)?(?:gst|tax)|(?:gst|tax)[ -]inclusive)", label))
    exclusive = bool(re.search(r'(?i)tax[ -]exclusive|exclusive\s*(?:of\s*)?(?:tax|gst)',label))
    local_rates = re.findall(r'(?i)\b(?:gst|cgst|sgst|igst)\s*(?:@|:|at)?\s*(\d+(?:\.\d+)?)\s*%',label)
    if (non_taxable and (inclusive or explicitly_taxable or any(Decimal(r) != 0 for r in local_rates))) or (inclusive and exclusive):
        return 'UNKNOWN'
    if non_taxable:
        return "NON_TAXABLE"
    if inclusive:
        return "TAX_INCLUSIVE"
    if re.search(r"(?i)\btaxable\b|tax[ -]exclusive|(?:gst|tax)\s*(?:@\s*)?\d+(?:\.\d+)?\s*%",label):
        return "TAXABLE"
    return "UNKNOWN"


def _header_context_lines(doc, tables: List[ExtractedTable]) -> set:
    """(page, text line) of every table's header row and header-context rows (`quality.header_groups`), a grid cell
    mapped to its page-text line through the loader's record of the cells each line was written from."""
    line_of = {(g.get("page"), ref): int(line) for g in doc.get("grids") or []
               for line, rec in (g.get("text_line_cells") or {}).items() for ref in rec["cells"]}
    out = set()
    for t in tables:
        groups = (t.quality or {}).get("header_groups") or []
        rows = {g["row"] for g in groups if g.get("row") is not None}
        if t.header_row is not None and groups:
            rows.add(t.header_row)
        for g in groups:          # rules 1.17: an EXTERNAL context row (outside the block) by its own cell locators
            if g.get("row") is None:
                for x in g.get("cells") or []:
                    line = x.get("line") if x.get("line") is not None else line_of.get((t.page, x.get("cell")))
                    if line is not None:
                        out.add((t.page, line))
        for i in rows:
            for c in t.rows[i] if i < len(t.rows) else []:
                line = c.ref.line if c.ref.line is not None else line_of.get((c.ref.page, c.ref.cell))
                if line is not None:
                    out.add((c.ref.page, line))
    return out


def _totals(doc, lines_txt, summary_rows, item_rows_lines) -> Tuple[Dict[str, DocumentFact], Dict[str, List[DocumentFact]], List[DocumentFact]]:
    cands: Dict[str, List[DocumentFact]] = {}

    def add(key, d, ref, basis, raw_text="", label="", full=""):
        # `full`: the WHOLE statement. A qualifier printed after the figure ('GST: 0.00 (applicability to be
        # confirmed)', 'GST: 6.00 (subject to confirmation)') qualifies it exactly as one printed before.
        suffix = full[full.rfind(raw_text) + len(raw_text):] if full and raw_text and raw_text in full else ""
        # A final-payment word cannot override an explicitly pre-tax label.
        if key in ('grand_total','payable_amount','total_unlabelled','taxable_total') and re.search(r'(?i)\bbefore\s*(?:tax|gst)\b',label):
            key = 'total_before_tax'
        elif key in ('grand_total','payable_amount','total_unlabelled') and re.search(r'(?i)^\s*(?:taxable\b.*\btotal\b|total\b.*\btaxable\b)',label):
            key = 'taxable_total'
        if key in ('total_tax', 'cgst_total', 'sgst_total', 'igst_total') and (
                _TAX_QUALIFIER.search(label) or _TAX_QUALIFIER.search(suffix)):
            key = 'tax_qualified'      # 'GST @ 18% if applicable: 18.00' is not confirmed tax
        charge = key == 'freight'
        if charge:
            # Multiple charges are independent readings, never competing scalar freight.
            prior = [f for fs in cands.values() for f in fs if f.semantic_role == "CHARGE_TOTAL"]
            if any(f.normalized == format(d,'f') and f.ref.page == ref.page and
                   ((ref.line is not None and f.ref.line == ref.line) or
                    (ref.line is None and f.ref.key() == ref.key())) for f in prior):
                return
            key = ('freight' if re.search(r'(?i)\bfreight\b',label) and 'freight' not in cands
                   else 'charge_%d' % (len(prior)+1))
        lst = cands.setdefault(key, [])
        # Keep the established GEF final-payment conflict key; roles/readings
        # remain separate through their semantic role and exact source locator.
        fact_key = 'grand_total' if key == 'payable_amount' else key
        f = _num_fact(doc, "total." + fact_key, d, ref, basis)
        f.raw_text = raw_text or format(d, "f")
        f.raw_label = label.strip().strip('|').strip().rstrip(':').strip()
        if accounting.figure_beside_rate(f.raw_label):
            # rules 1.11: the label itself prints another figure ('Subtotal: 60.00; rebate pending: 60.00') -- which
            # printed occurrence carries this role is not established: a candidate reading, never an input
            f.status = REQUIRES_REVIEW
            f.basis = "label prints another figure: occurrence-to-role assignment unproved; " + f.basis
        elif f.raw_label and not _label_exact(f.raw_label):
            # the role word is found, the rest of the label is not accounted for ('Subtotal subject to rebate
            # agreement'): the printed figure stays SOURCE_EXACT, its role assignment is for review
            f.semantic_status = "REVIEW"
            f.basis = "label carries wording beyond its role expression; role assignment requires review; " + f.basis
        f.semantic_role = "CHARGE_TOTAL" if charge else _ROLES.get(key, "")
        if key == "taxable_total" and re.search(r"(?i)before\s*(?:tax|gst)",label):
            f.semantic_role = "TOTAL_BEFORE_TAX"
        if key == "total_unlabelled" and ref.table_id:
            f.semantic_role = "LINE_TABLE_TOTAL"
        if key == 'total_unlabelled':
            f.status = REQUIRES_REVIEW
        if charge or key == "discount_total":
            f.tax_treatment = _tax_treatment(label + (" " + suffix if suffix.strip() else ""))
        if key == 'tax_qualified':
            f.tax_treatment = 'UNKNOWN'
            f.status = REQUIRES_REVIEW       # a qualified amount is a candidate, never authoritative tax
            f.basis = "qualified tax label: applicability unresolved; " + f.basis
        if key == 'tax_unresolved':
            f.tax_treatment = 'UNKNOWN'
            f.status = REQUIRES_REVIEW
            f.basis = "tax-labelled amount whose role is not recognised: applicability unresolved; " + f.basis
        if not any(x.fact_id == f.fact_id for x in lst):
            lst.append(f)

    for s in summary_rows:
        label = s["label"]
        if '%' in s['cell'].text:
            continue  # a percentage cell cannot be a printed monetary total
        if _qualified_levy(label) and dec(s["cell"].text) is not None:
            add("tax_qualified", dec(s["cell"].text), s["cell"].ref, "summary row: " + label[:40], s["cell"].text, label,
                " ".join(c.text for c in s["row"] if c.text))
            continue
        for key, rx in [("freight", _CHARGE)] + _TOTALS_RE:
            match = rx.search(label)
            if match:
                if key == 'freight' and not _CHARGE_PREFIX.fullmatch(label[:match.start()]):
                    continue
                if key == 'total_tax' and re.fullmatch(r'(?i)gst(?:\s*amount)?',match.group()) and label[:match.start()].strip():
                    continue  # GST wording inside a discount/charge label is not its amount.
                if key == 'tax_qualified' and not _qual_prefix_ok(label[:match.start()]):
                    continue
                d = dec(s["cell"].text)
                if d is not None:
                    if "(-)" in label or re.search(r"(?i)\bless\b", label):
                        d = -abs(d)
                    add(key, d, s["cell"].ref, "summary row: " + label[:40], s["cell"].text, label,
                        " ".join(c.text for c in s["row"] if c.text))
                break
        else:
            tw = _TAX_WORD.search(label)
            d = dec(s["cell"].text)
            if tw and d is not None and not _NOT_TAX_AMOUNT.search(label)                     and not _OTHER_ROLE_PREFIX.search(label[:tw.start()]):
                add("tax_unresolved", d, s["cell"].ref, "summary row: " + label[:40], s["cell"].text, label)
    for ln in lines_txt:
        if (ln["page"], ln["line"]) in item_rows_lines or _WORDS.search(ln["text"]) and not re.search(r"\d", ln["text"]):
            continue
        read = False
        nums_all = [a for a in _amounts_in(ln["text"]) if not a[1]]
        if nums_all and _qualified_levy(ln["text"][:ln["text"].rfind(nums_all[-1][2])]):
            label = ln['text'][:ln['text'].rfind(nums_all[-1][2])].strip().rstrip(':').strip()
            add("tax_qualified", nums_all[-1][0], _ref(doc, ln), "label: " + label, nums_all[-1][2], label, ln["text"])
            continue
        for key, rx in [("freight", _CHARGE)] + _TOTALS_RE:
            m = rx.search(ln["text"])
            if not m or (key == "total_unlabelled" and len(ln["cells"]) > 4):
                continue
            if key == 'freight' and not _CHARGE_PREFIX.fullmatch(ln['text'][:m.start()]):
                continue
            if key == 'total_tax' and re.fullmatch(r'(?i)gst(?:\s*amount)?',m.group()) and ln['text'][:m.start()].strip():
                continue
            if key == 'tax_qualified' and not _qual_prefix_ok(ln['text'][:m.start()]):
                continue
            if key in ("cgst_total", "sgst_total", "igst_total") and re.search(r"(?i)gstin", ln["text"]):
                continue
            read = True
            nums = [a for a in _amounts_in(ln["text"][m.end():]) if not a[1]]
            if not nums:
                break
            d = nums[-1][0]
            if key == "round_off" and re.search(r"(?i)^\s*less\b|\(-\)", ln["text"][:m.end() + 4]):
                d = -abs(d)
            label = ln['text'][:ln['text'].rfind(nums[-1][2])].strip().rstrip(':').strip()
            ref = _ref(doc, ln)
            add(key, d, ref, "label: " + label, nums[-1][2], label, ln["text"])
            break
        tw = _TAX_WORD.search(ln["text"])
        if not read and tw and not _NOT_TAX_AMOUNT.search(ln["text"]) \
                and not _OTHER_ROLE_PREFIX.search(ln["text"][:tw.start()]):
            # A printed amount on a tax label no rule above recognises ('applicable GST to be
            # confirmed: 18.00', 'Provisional GST: 18.00'): kept as an OPEN tax reading. Missing
            # recognition is never a zero tax.
            nums = [a for a in _amounts_in(ln["text"][tw.end():]) if not a[1]]
            if nums:
                label = ln['text'][:ln['text'].rfind(nums[-1][2])].strip().rstrip(':').strip()
                add("tax_unresolved", nums[-1][0], _ref(doc, ln), "label: " + label, nums[-1][2], label)
    res: Dict[str, DocumentFact] = {}
    conflicts: Dict[str, List[DocumentFact]] = {}
    for key, lst in cands.items():
        if len({Decimal(f.normalized) for f in lst}) == 1:
            res[key] = lst[0]
        else:
            conflicts[key] = lst
    legacy_charge = next((f for readings in cands.values() for f in readings
                          if f.semantic_role == 'CHARGE_TOTAL' and dict(_TOTALS_RE)['freight'].search(f.raw_label)),None)
    if 'freight' not in res and 'freight' not in conflicts and legacy_charge:
        res['freight'] = legacy_charge
    if "grand_total" not in res and "grand_total" not in conflicts and "payable_amount" in res:
        res['grand_total'] = res['payable_amount']
    if 'taxable_total' not in res and 'taxable_total' not in conflicts and 'total_before_tax' in res:
        res['taxable_total'] = res['total_before_tax']  # legacy value slot; role stays distinct
    if "total_unlabelled" in res:
        f = res["total_unlabelled"]
        f.status = REQUIRES_REVIEW
        f.basis = "unqualified Total; semantic role requires review"
        # Retain the legacy candidate slot for consumers of old non-GST invoices.
        # It has NO selected GRAND_TOTAL role and cannot be an arithmetic input.
        if ('grand_total' not in res and 'grand_total' not in conflicts
                and not any(k in res or k in conflicts for k in ('cgst_total','sgst_total','igst_total','total_tax'))
                and not any(Decimal(res[k].normalized) > Decimal(f.normalized)
                            for k in ('subtotal','taxable_total') if k in res)):
            res['grand_total'] = f
    return res, conflicts, [f for readings in cands.values() for f in readings]


def _currency(doc, lines_txt) -> Tuple[Optional[DocumentFact], List[str]]:
    marks = {"INR": r"₹|\brs\.?(?=\s*\d)|\(\s*(?:rs\.?|inr)\s*\)|\binr\b|\brupees\b", "USD": r"\busd\b|us\$|\$(?=\s*\d)",
             "EUR": r"\beur\b|€", "GBP": r"\bgbp\b|£", "AED": r"\baed\b"}
    seen: Dict[str, Any] = {}
    for ln in lines_txt:
        for code, rx in marks.items():
            m = re.search(rx, ln["text"], re.I)
            if code not in seen and m:
                seen[code] = (ln, m.group(0))
    if len(seen) == 1:
        code, (ln, mark) = next(iter(seen.items()))
        return _fact(doc, "currency", code, _ref(doc, ln), basis="printed marker '%s'" % mark), []
    return None, sorted(seen)


# ── arithmetic ───────────────────────────────────────────────────────────────
def _num(f: Optional[DocumentFact]) -> Optional[Decimal]:
    """A fact's number for arithmetic; a value whose reading requires review is no input."""
    if f is None or f.normalized in ("", None) or f.status == REQUIRES_REVIEW:
        return None
    try:
        return Decimal(f.normalized)
    except InvalidOperation:
        return None


def _ids(facts) -> List[str]:
    return list(dict.fromkeys(f.fact_id for f in facts if f))


def _check(check, scope, expected, stated_f, inputs, formula, note="", context=None) -> ArithmeticCheck:
    """`inputs` are the calculation's mathematical contributors only; the stated value it is
    compared with is its target; treatment wording and similar evidence is context."""
    stated = _num(stated_f)
    math = _ids(inputs)
    extra = dict(math_inputs=math, targets=_ids([stated_f]), context=_ids(context or []))
    if expected is None or stated is None:
        # The legacy `inputs` is always math_inputs + targets, whichever branch is taken.
        return ArithmeticCheck(check=check, scope=scope, status=NOT_CHECKABLE, formula=formula,
                               expected=_p(expected), stated=_p(stated),
                               inputs=_ids(inputs + [stated_f]), note=note or "an input is not stated", **extra)
    st, diff = compare(expected, stated)
    return ArithmeticCheck(check=check, scope=scope, status=st, formula=formula, expected=_p(expected),
                           stated=_p(stated), difference=_p(diff),
                           inputs=_ids(inputs + [stated_f]), note=note, **extra)


# ── dimensional validity of quantity x rate ─────────────────────────────────
# Spelling variants of ONE unit only. No conversion factor lives here: there is no authorised UOM
# conversion rule in this contract, so two DIFFERENT units (dozen / piece, kg / tonne, bag / kg) are
# never multiplied -- a missing conversion is never a factor of one.
_UNIT_SYNONYMS = {
    "piece": "pc pcs pce piece pieces no nos number numbers ea each",
    "dozen": "dz doz dozen dozens", "kilogram": "kg kgs kilo kilos kilogram kilograms",
    # 'ton' / 't' / 'mt' are NOT tonne: a short / long / metric ton is not resolved by the printed word.
    "gram": "g gm gms gram grams", "tonne": "tonne tonnes",
    "metre": "m mtr mtrs metre metres meter meters", "litre": "l ltr ltrs litre litres liter liters",
    "box": "box boxes bx", "bag": "bag bags", "roll": "roll rolls", "pallet": "pallet pallets plt",
    "module": "module modules", "set": "set sets", "pair": "pr pair pairs", "carton": "ctn carton cartons",
    "bundle": "bdl bundle bundles", "drum": "drum drums", "coil": "coil coils",
}
_UNIT_CANON = {s: k for k, v in _UNIT_SYNONYMS.items() for s in v.split()}
# 'per unit' / 'Rate/Unit' names the quantity's own unit, not a pricing basis of its own.
_GENERIC_UNIT = frozenset("unit units uom qty quantity item items rate price rs inr usd amount value mrp".split())
_HEAD_UNIT = re.compile(r"(?i)\(\s*([a-z][a-z.]{0,15})\s*\)|\bin\s+([a-z][a-z.]{0,15})\s*$")
# RESTRICTION B (rules 1.8): EVERY 'per' word or '/' opens a pricing expression, whatever follows it (a bracket,
# a sign, a space): an expression that is not completely interpreted is UNRESOLVED, never absent pricing wording.
# Only an amount's own '/-' suffix ('30.00/-') is not a marker.
_PRICE_MARK = re.compile(r"(?i)\bper\b|/(?!\s*-\s*$)")
# The ONE supported pricing grammar, anchored over the WHOLE wording after the marker:
#   <unit>                    e.g. 'per piece', '/kg'      (a generic word -> GENERIC: the quantity's own unit)
#   <package> of <N> <unit>   e.g. 'per box of 12 pcs'     (package denominator, contents recorded, never converted)
# Brackets, signs, scales, second markers, currency qualifiers and any other wording are outside it.
_PRICE_GRAMMAR = re.compile(r"(?i)\s*(?P<u>[a-z]+)\.?(?:\s+of\s+(?P<n>\d+)\s+(?P<c>[a-z]+)\.?)?\s*")
_PRICE_SCALE = re.compile(r"^[\s(\[]*([-+]?\s*\d[\d,]*(?:\.\d+)?)")
_PRICE_CURRENCY = frozenset("rs inr usd eur gbp aed ₹ $ € £".split())


def _unit_canon(raw: str) -> str:
    """The canonical name of ONE printed unit by an explicit same-unit synonym; any other wording is itself
    verbatim (no plural stripping, no first-word guess: 'kg per day' is not 'kg', 'frobnitzes' not 'frobnitz')."""
    w = re.sub(r"[.\s]+", " ", str(raw).casefold()).strip()
    return _UNIT_CANON.get(w, w)


def pricing_basis(text: str) -> Optional[Dict[str, Any]]:
    """Prerequisite D: the COMPLETE printed pricing expression of a rate header / cell / per column, or None when
    the text prints no pricing marker at all. The wording after the FIRST marker must match `_PRICE_GRAMMAR`
    exactly (SUPPORTED / GENERIC); anything else -- a scale ('per 100 pcs', 'per (100 pcs)', '/ (100 pcs)',
    'per -100 pcs'), a compound ('per kg per day', 'kg/m'), brackets, a currency denominator or qualifier, a
    trailing word, an empty basis -- is UNRESOLVED with the raw wording kept. A bracket closing one opened BEFORE
    the marker ('Unit Price (per piece)') is not pricing wording."""
    text = str(text or "")
    m = _PRICE_MARK.search(text)
    if not m:
        return None
    wording, expression = text[m.end():].strip(), text[m.start():].strip()
    while wording[-1:] in (")", "]") and wording.count(wording[-1]) > wording.count("(" if wording[-1] == ")" else "["):
        wording, expression = wording[:-1].rstrip(), expression[:-1].rstrip()
    out = dict(raw=wording, expression=expression, source_text=text.strip(), tokens=wording.split(),
               currency=[t for t in re.findall(r"(?i)[a-z]+|[₹$€£]", wording) if t.casefold() in _PRICE_CURRENCY],
               unit="", scale="1", contents="", status="UNRESOLVED", reason="")
    g = _PRICE_GRAMMAR.fullmatch(wording)
    if g and g["u"].casefold() not in _PRICE_CURRENCY and not (g["n"] and _unit_canon(g["u"]) in _GENERIC_UNIT):
        if _unit_canon(g["u"]) in _GENERIC_UNIT:
            out.update(status="GENERIC")
        else:
            out.update(status="SUPPORTED", unit=_unit_canon(g["u"]),
                       contents="%s %s" % (g["n"], g["c"]) if g["n"] else "")
    elif _PRICE_SCALE.match(wording):
        out.update(scale=re.sub(r"\s+", "", _PRICE_SCALE.match(wording).group(1)),
                   reason="pricing denominator scale in '%s' is not a supported interpretation" % out["expression"])
    else:
        out.update(reason="pricing expression '%s' is outside the supported grammar (per <unit>, per <package> of "
                          "<N> <unit>)" % (out["expression"] or text.strip()))
    return out


def unit_basis(fields: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Prerequisites C-F of a derived item amount (quantity x rate): the quantity's unit and the rate's
    pricing basis, each with its printed wording and source, and whether they are the same unit.
    COMPATIBLE (both stated, one unit) / IMPLICIT (no explicit pricing basis, or no explicit quantity unit:
    the ordinary same-unit contract) / INCOMPATIBLE (two recognised, different units: no supported
    conversion) / UNRESOLVED (an unrecognised or conflicting unit, or an explicit pricing expression that
    `pricing_basis` does not completely interpret -- scale, compound, trailing wording). Only COMPATIBLE and
    IMPLICIT allow the multiplication; numerical parsing never establishes it. Header-sourced evidence cites the
    header cell (`header_ref`), never the data cell."""
    qty_units, price_units, unresolved = [], [], []

    def refd(ref):
        return dict(ref.__dict__) if hasattr(ref, "__dict__") else ref

    def add(dest, raw, source, ref):
        if raw and _unit_canon(raw) not in _GENERIC_UNIT:
            dest.append(dict(raw=raw.strip(), unit=_unit_canon(raw), source=source, ref=refd(ref)))

    def pricing(text, source, ref):
        pb = pricing_basis(text)
        if pb is None or pb["status"] == "GENERIC":
            return
        if pb["status"] == "SUPPORTED":
            price_units.append(dict(raw=pb["raw"], expression=pb["expression"], unit=pb["unit"], source=source,
                                    ref=refd(ref), scale="1", contents=pb["contents"]))
        else:
            unresolved.append(dict(raw=pb["raw"], expression=pb["expression"], source=source, ref=refd(ref),
                                   reason=pb["reason"], scale=pb["scale"]))
    qf, rf, uf = fields.get("quantity"), fields.get("rate"), fields.get("uom")
    if qf:
        add(qty_units, _qty_unit(qf.get("value", ""))[1], "quantity cell", qf.get("ref"))
        m = _HEAD_UNIT.search(qf.get("header", "") or "")
        if m:     # the header's OWN location (never the data cell's)
            add(qty_units, m.group(1) or m.group(2), "quantity column header", qf.get("header_ref"))
    if uf and str(uf.get("value", "")).strip():
        if re.fullmatch(r"(?i)\s*per\s*", uf.get("header", "") or ""):
            pricing("per " + str(uf["value"]), "per column", uf.get("ref"))   # the value IS the denominator
        else:
            add(qty_units, str(uf["value"]), "uom column", uf.get("ref"))
    if rf:
        pricing(rf.get("header", "") or "", "rate column header", rf.get("header_ref"))
        pricing(rf.get("value", "") or "", "rate cell", rf.get("ref"))
    q_set, p_set = {u["unit"] for u in qty_units}, {u["unit"] for u in price_units}
    # A package's identity is its unit AND its printed contents: 'box of 12 pcs' and 'box of 24 pcs' are two
    # pricing bases, never one because both say 'box' (RESTRICTION B).
    p_ident = {(u["unit"], " ".join(_unit_canon(w) for w in u.get("contents", "").split())) for u in price_units}
    if unresolved:
        # An explicit pricing expression that is not completely interpreted is never absent pricing wording.
        status, reason = "UNRESOLVED", "; ".join("%s: %s" % (u["source"], u["reason"]) for u in unresolved)
    elif len(q_set) > 1 or len(p_ident) > 1:
        status, reason = "UNRESOLVED", "conflicting printed units (%s)" % ", ".join(
            "%s '%s'" % (u["source"], u["raw"]) for u in qty_units + price_units)
    elif not q_set or not p_set:
        status, reason = "IMPLICIT", ""
    elif q_set == p_set:
        status, reason = "COMPATIBLE", ""
    else:
        known = all(u in _UNIT_SYNONYMS for u in q_set | p_set)
        status = "INCOMPATIBLE" if known else "UNRESOLVED"
        reason = "quantity unit '%s' and pricing basis '%s' differ, no supported conversion" % (
            qty_units[0]["raw"], price_units[0]["raw"])
    return dict(status=status, quantity_units=qty_units, pricing_units=price_units, unresolved_pricing=unresolved,
                reason=reason, derivable=status in ("COMPATIBLE", "IMPLICIT"))


def _line_checks(lf: Dict[str, DocumentFact], n: int, treatment="exclusive", credit=False,
                 basis_units: Optional[Dict[str, Any]] = None) -> Tuple[List[ArithmeticCheck], Dict[str, Optional[Decimal]]]:
    checks = []
    scope = "line %d" % n
    q, r = _num(lf.get("quantity")), _num(lf.get("rate"))
    if basis_units is None:
        # Fail closed at the helper boundary: no unit / pricing-basis evaluation means the prerequisite is not
        # established, never that it holds (a caller that omits it cannot derive quantity x rate).
        basis_units = dict(status="UNRESOLVED", quantity_units=[], pricing_units=[], unresolved_pricing=[],
                           reason="unit and pricing basis not evaluated", derivable=False)
    units_ok = basis_units["derivable"]
    unit_note = "" if units_ok else "unit compatibility unresolved: " + basis_units["reason"]
    # Dimensional validity (I1-I3): quantity x rate only where the units are one unit.
    gross = q * r if q is not None and r is not None and units_ok else None
    if credit and gross is not None and gross > 0 and any((_num(lf.get(k)) or Decimal(0)) < 0 for k in ("amount", "taxable", "line_total")):
        gross = -gross
    disc_f = lf.get("discount")
    disc = _num(disc_f)
    disc_amt = None
    if disc is not None and gross is not None:
        disc_amt = gross * abs(disc) / 100 if disc_f.unit == "%" else abs(disc).copy_sign(gross)
    # A printed but unreadable discount is an unresolved adjustment, never "no discount".
    net = gross - disc_amt if gross is not None and disc_amt is not None else gross if disc_f is None else None
    comps = [lf.get(k) for k in ("cgst", "sgst", "igst") if lf.get(k)] or ([lf["tax_amount"]] if lf.get("tax_amount") else [])
    tax = sum((_num(c) for c in comps), Decimal(0)) if comps and all(_num(c) is not None for c in comps) else None
    rate_fs = [lf.get(k) for k in ("cgst_rate", "sgst_rate", "igst_rate") if lf.get(k)] or (
        [lf["gst_rate"]] if lf.get("gst_rate") else [])
    taxable_f = lf.get("taxable")
    amount_f, total_f = lf.get("amount"), lf.get("line_total")
    taxable = _num(taxable_f) if taxable_f else None
    if taxable_f:
        checks.append(_check("LINE_TAXABLE", scope, net, taxable_f, [lf.get("quantity"), lf.get("rate"), disc_f],
                             "quantity x rate - discount", unit_note))
    elif amount_f and not units_ok and q is not None and r is not None:
        # The printed amount stays source evidence; quantity x rate is NOT validated against it.
        checks.append(_check("LINE_AMOUNT", scope, None, amount_f, [lf.get("quantity"), lf.get("rate"), disc_f],
                             "quantity x rate - discount", unit_note))
    elif amount_f and net is not None:
        c = _check("LINE_AMOUNT", scope, net, amount_f, [lf.get("quantity"), lf.get("rate"), disc_f],
                   "quantity x rate - discount")
        if c.status == MISMATCH and tax is not None and compare(net + tax, _num(amount_f))[0] != MISMATCH:
            c = _check("LINE_AMOUNT", scope, net + tax, amount_f,
                       [lf.get("quantity"), lf.get("rate"), disc_f] + comps,
                       "quantity x rate - discount + tax", "the amount column is tax-inclusive")
        checks.append(c)
    # `base` is the LINE's own taxable base for its line-level checks (LINE_TAX / LINE_TOTAL): a printed reading, else
    # quantity x rate - discount, which exists only under a completely interpreted pricing basis (RESTRICTION B).
    printed = taxable is not None or bool(amount_f and (total_f or not comps))
    base = taxable if taxable is not None else (_num(amount_f) if printed else net)
    # The facts `base` was computed from -- exactly the branch taken above.
    if taxable is not None:
        base_in = [taxable_f]
    elif printed:
        base_in = [amount_f]
    else:
        base_in = [f for f in (lf.get("quantity"), lf.get("rate"), disc_f) if f]
    if comps and rate_fs and base is not None and all(_num(x) is not None for x in rate_fs):
        rate = sum((_num(x) for x in rate_fs), Decimal(0))
        exp = base * rate / (100 + rate) if treatment == "inclusive" else base * rate / 100
        stated = comps[0] if len(comps) == 1 else None
        if stated is not None:
            checks.append(_check("LINE_TAX", scope, exp, stated, base_in + rate_fs,
                                 "taxable x GST rate"))
        else:
            for c, rf in zip(comps, rate_fs):
                # Inclusive: the component is carved out of the COMBINED rate's denominator, so
                # every component rate is a contributor; exclusive reads its own rate only.
                checks.append(_check("LINE_TAX_" + c.key.split(".")[-1].upper(), scope, base * _num(rf) / (100 + rate if treatment == "inclusive" else 100), c,
                                     base_in + (rate_fs if treatment == "inclusive" else [rf]),
                                     "taxable x component rate"))
    if total_f and base is not None:
        checks.append(_check("LINE_TOTAL", scope, base if treatment == "inclusive" else base + (tax or Decimal(0)), total_f,
                             base_in + (comps if treatment != "inclusive" and tax is not None else []), "taxable + tax"))
    rate_total = (sum((_num(x) for x in rate_fs), Decimal(0))
                  if rate_fs and all(_num(x) is not None for x in rate_fs) else None)
    # RESTRICTION A (capability containment, rules 1.8): the line's CONTRIBUTION to every document-wide sum is a
    # PRINTED reading only. Quantity x rate is never substituted for a missing / role-ambiguous printed amount (no
    # factor of one, never zero): the operands stay located facts, the contribution stays UNRESOLVED.
    contrib = base if printed else None
    derived_tax = contrib * rate_total / (100 + rate_total if treatment == "inclusive" else 100) if tax is None and contrib is not None and rate_total is not None else None
    # A printed tax amount used directly does not use the rate; a derived one reads base x rate.
    tax_in = list(comps) if tax is not None else base_in + rate_fs
    # The line's contribution to every document-wide sum (calculation-specific completeness): PRINTED (a
    # taxable / amount reading), DERIVED (quantity x rate - discount, no printed amount: the existing line
    # contract, its operands in base_in) or UNRESOLVED -- blank, unreadable, pending is never zero.
    if contrib is None:
        basis = "UNRESOLVED"
        missing = [k for k, v in (("amount", amount_f), ("quantity", lf.get("quantity")), ("rate", lf.get("rate")))
                   if v is None or _num(v) is None]
        if taxable_f is not None and taxable is None:
            missing.insert(0, "taxable")
        if disc_f is not None and disc is None:
            missing.append("discount")
        if not units_ok and q is not None and r is not None:
            missing.append("unit compatibility (%s)" % basis_units["reason"])
        if not printed:
            missing.append("ITEM_AMOUNT_DERIVATION_RESTRICTED: no printed line amount usable as the line's "
                           "contribution; quantity x rate is not "
                           "substituted for it (temporarily restricted capability)")
    else:
        basis, missing = "PRINTED", []
    return checks, dict(net=contrib, tax=tax, rate=rate_total, tax_derived=derived_tax,
                        base_in=base_in if printed else [], tax_in=tax_in, rate_in=list(rate_fs), amount_basis=basis, missing=missing,
                        unit_basis=basis_units)


_BASE_KEYS = ("quantity", "rate", "discount", "taxable", "amount")
_RATE_KEYS = ("cgst_rate", "sgst_rate", "igst_rate", "gst_rate")


def calculation_prerequisites(line_vals, totals, treatment, charges, readings) -> Dict[str, Any]:
    """The ONE evaluation of the material inputs the tax-dependent calculations need beyond the item set
    and the tax statement: every charge's treatment and rate, the discount's treatment and rate, competing
    summary readings, and line tax completeness. `_doc_checks` computes nothing from an input listed here
    (the expected value is withheld) and `_authorize` blocks the same scopes with the same records -- the
    arithmetic and its authorization cannot disagree. Each blocker cites its source facts.
    Returns {common_rate, blockers: [{code, reason, fact_ids, scopes}]}."""
    t = totals
    readings = readings or list(t.values())
    rates = {v.get("rate") for v in line_vals}
    common_rate = next(iter(rates)) if len(rates) == 1 and None not in rates else None
    blk: List[Dict[str, Any]] = []
    tax_scopes = ("TAXABLE_BASE", "TAX", "FINAL_PAYABLE")
    # Row coverage is not operand coverage: an INTERPRETED item whose contribution is unknown (no printed
    # amount, no derivable quantity x rate) leaves every sum over the item set incomplete -- the printed
    # subtotal / total matching the other lines is no evidence. Located to the line and its missing operands.
    for v in line_vals:
        if v.get("net") is None:
            line = v.get("line") or {}
            blk.append(dict(code="ITEM_AMOUNT_UNRESOLVED",
                            reason="line %s amount is not supported (missing or unreadable: %s); the item set's "
                                   "sum is incomplete" % (line.get("line_no", "?"), ", ".join(v.get("missing") or ["amount"])),
                            fact_ids=list(line.get("fact_ids", [])), refs=list(line.get("refs", [])),
                            missing=list(v.get("missing") or []), line_no=line.get("line_no"),
                            unit_compatibility=(v.get("unit_basis") or {}).get("status", ""),
                            scopes=("DOCUMENT_SUBTOTAL",) + tax_scopes))
    for key in sorted({f.key for f in readings if f.key in ('total.discount_total', 'total.subtotal', 'total.total_tax',
                                                            'total.cgst_total', 'total.sgst_total', 'total.igst_total')}):
        competing = [f for f in readings if f.key == key]
        if len({f.normalized for f in competing}) > 1:
            blk.append(dict(code="SUMMARY_READINGS_COMPETE", reason="%s is printed with different values" % key,
                            fact_ids=[f.fact_id for f in competing], scopes=tax_scopes))
    for charge in charges or []:
        amount, kind = _num(charge['fact']), charge['tax_treatment']
        rate = charge['rate'] if charge['rate'] is not None else common_rate
        why = ("the charge amount is unreadable" if amount is None else
               "the charge's tax treatment is unresolved" if kind == 'UNKNOWN' else
               "the charge prints several tax rates" if charge.get('rate_unresolved') else
               "no supported tax rate for a %s charge" % kind.lower().replace("_", "-")
               if kind != 'NON_TAXABLE' and rate is None else "")
        if why:
            blk.append(dict(code="CHARGE_TAX_INPUT_UNRESOLVED", reason="%s ('%s')" % (why, charge['fact'].raw_label[:60]),
                            fact_ids=[charge['fact'].fact_id], scopes=tax_scopes))
    discount = t.get('discount_total')
    if discount is not None and _num(discount) is not None:
        kind = discount.tax_treatment
        if kind == 'UNKNOWN' and (common_rate is not None or charges):
            blk.append(dict(code="DISCOUNT_TAX_INPUT_UNRESOLVED", reason="the discount's tax treatment is unresolved",
                            fact_ids=[discount.fact_id], scopes=tax_scopes))
        elif kind in ('TAXABLE', 'TAX_INCLUSIVE') and not re.findall(r'(\d+(?:\.\d+)?)\s*%', discount.raw_label) \
                and common_rate is None:
            blk.append(dict(code="DISCOUNT_TAX_INPUT_UNRESOLVED", reason="no supported tax rate for a %s discount"
                            % kind.lower().replace("_", "-"), fact_ids=[discount.fact_id], scopes=tax_scopes))
    taxes = [v["tax"] if v["tax"] is not None else v.get("tax_derived") for v in line_vals]
    comps = [t[k] for k in ("cgst_total", "sgst_total", "igst_total") if k in t]
    if (treatment != "inclusive" and t.get("grand_total") is not None and not comps and t.get("total_tax") is None
            and not (taxes and all(x is not None for x in taxes))
            and any(v.get("rate") is not None or v.get("tax") is not None for v in line_vals)):
        blk.append(dict(code="LINE_TAX_INCOMPLETE", reason="some item lines carry no tax amount or rate and no tax "
                        "total is printed", fact_ids=[f.fact_id for v in line_vals for f in v.get("rate_in", [])],
                        scopes=("FINAL_PAYABLE",)))
    return dict(common_rate=common_rate, blockers=blk)


def _doc_checks(lines_f, line_vals, totals, treatment="exclusive", freight_treatment="unclear", charges=None, readings=None,
                line_checks=None, abstained_rows=0, prereq=None) -> List[ArithmeticCheck]:
    checks: List[ArithmeticCheck] = []
    nets = [v["net"] for v in line_vals]
    sum_net = sum(nets, Decimal(0)) if nets and all(x is not None for x in nets) else None
    taxes = [v["tax"] for v in line_vals]
    derived_taxes = [v["tax"] if v["tax"] is not None else v.get("tax_derived") for v in line_vals]
    used_derived_tax = any(v["tax"] is None and v.get("tax_derived") is not None for v in line_vals)
    taxes = derived_taxes
    sum_tax = sum(taxes, Decimal(0)) if taxes and all(x is not None for x in taxes) else None
    subtotal_includes_tax = False
    t = totals
    charges = charges or []
    readings = readings or list(t.values())
    prereq = prereq or calculation_prerequisites(line_vals, t, treatment, charges, readings)
    common_rate = prereq["common_rate"]
    charge_net, charge_tax, charge_gross = Decimal(0), Decimal(0), Decimal(0)
    # The shared prerequisite record decides: an expected value is never computed over an input it lists.
    uncertain = any(b["code"] != "LINE_TAX_INCOMPLETE" for b in prereq["blockers"])
    item_note = "; ".join(b["reason"] for b in prereq["blockers"] if b["code"] == "ITEM_AMOUNT_UNRESOLVED")
    uncertain_note = "; ".join([x for x in (item_note,) if x] + (
        ["charge/freight tax treatment requires review"] if any(
            b["code"] not in ("LINE_TAX_INCOMPLETE", "ITEM_AMOUNT_UNRESOLVED") for b in prereq["blockers"]) else []))
    derived_note = "; ".join("line %s value derived from quantity x rate%s (no printed amount)" % (
        (v.get("line") or {}).get("line_no", "?"), " - discount" if any(f.key == "line.discount" for f in v.get(
            "base_in", [])) else "") for v in line_vals if v.get("amount_basis") == "DERIVED")
    for charge in charges:
        amount = _num(charge['fact'])
        rate = charge['rate'] if charge['rate'] is not None else common_rate
        kind = charge['tax_treatment']
        if amount is None or kind == 'UNKNOWN' or charge.get('rate_unresolved') or (kind != 'NON_TAXABLE' and rate is None):
            continue
        tax = (Decimal(0) if kind == 'NON_TAXABLE' else
               amount * rate / (100 + rate if kind == 'TAX_INCLUSIVE' else 100))
        charge_tax += tax
        charge_gross += amount if kind == 'TAX_INCLUSIVE' else amount + tax
        if kind != 'NON_TAXABLE':
            charge_net += amount - tax if kind == 'TAX_INCLUSIVE' else amount
    discount = _num(t.get('discount_total'))
    discount_tax = Decimal(0)
    discount_base = Decimal(0)
    if discount is not None:
        f = t['discount_total']
        kind = f.tax_treatment
        if kind == 'UNKNOWN' and (common_rate is not None or charges):
            pass                         # a DISCOUNT_TAX_INPUT_UNRESOLVED prerequisite
        elif kind in ('TAXABLE','TAX_INCLUSIVE'):
            matches = re.findall(r'(\d+(?:\.\d+)?)\s*%',f.raw_label)
            rate = Decimal(matches[-1]) if matches else common_rate
            if rate is None:
                pass                     # a DISCOUNT_TAX_INPUT_UNRESOLVED prerequisite
            else:
                signed = abs(discount).copy_sign(sum_net or Decimal(1))
                discount_tax = signed * rate / (100 + rate if kind == 'TAX_INCLUSIVE' else 100)
                discount_base = signed - discount_tax if kind == 'TAX_INCLUSIVE' else signed
    goods_base = sum_net
    if treatment == 'inclusive' and goods_base is not None:
        goods_base = sum((v['net'] * 100 / (100+v['rate']) for v in line_vals),Decimal(0)) if all(v.get('net') is not None and v.get('rate') is not None for v in line_vals) else None
    expected_base = goods_base + charge_net - discount_base if goods_base is not None and not uncertain else None
    discount_before_tax = (abs(discount).copy_sign(sum_net or Decimal(1)) -
                           (discount_tax if t['discount_total'].tax_treatment == 'TAX_INCLUSIVE' else Decimal(0))) if discount is not None else Decimal(0)
    expected_before_tax = goods_base + charge_gross - charge_tax - discount_before_tax if goods_base is not None and not uncertain else None
    # Exact mathematical contributors (DocumentFacts), per calculation stage: only the facts
    # each formula above actually read, in the branch it actually took.
    base_in = [f for v in line_vals for f in v.get("base_in", [])]          # each line's net / taxable
    line_rate_in = [f for v in line_vals for f in v.get("rate_in", [])]     # the common rate's sources
    line_tax_in = [f for v in line_vals for f in v.get("tax_in", [])]       # printed or derived line tax
    goods_in = base_in + (line_rate_in if treatment == 'inclusive' else [])
    ch_base, ch_tax, ch_gross, ch_before, ch_context = [], [], [], [], []
    for charge in charges:
        fact, kind = charge['fact'], charge['tax_treatment']
        rate_src = [charge['rate_fact']] if charge.get('rate_fact') else line_rate_in
        if kind == 'NON_TAXABLE':        # no tax, not in the taxable base: its amount is gross only
            ch_gross.append(fact)
            ch_before.append(fact)
            ch_context.append(fact)
        elif kind == 'TAX_INCLUSIVE':
            ch_base += [fact] + rate_src
            ch_tax += [fact] + rate_src
            ch_gross.append(fact)
            ch_before += [fact] + rate_src
        elif kind == 'TAXABLE':
            ch_base.append(fact)
            ch_tax += [fact] + rate_src
            ch_gross += [fact] + rate_src
            ch_before.append(fact)
        else:                           # unresolved: the material input every stage waits on
            for stage in (ch_base, ch_tax, ch_gross, ch_before):
                stage.append(fact)
    disc_f = t.get('discount_total')
    disc_in = [disc_f] if disc_f else []
    disc_kind = disc_f.tax_treatment if disc_f else ''
    disc_rate = [] if not disc_f or re.search(r'(\d+(?:\.\d+)?)\s*%', disc_f.raw_label) else line_rate_in
    disc_base_in = disc_in + (disc_rate if disc_kind == 'TAX_INCLUSIVE' else [])
    disc_tax_in = (disc_in + disc_rate if disc_kind in ('TAXABLE', 'TAX_INCLUSIVE')
                   else disc_in if disc_kind == 'UNKNOWN' else [])
    treat_in = [f for f in readings if f.key == 'tax.interpretation']
    qualified = [f for f in readings if f.semantic_role in _OPEN_TAX_ROLES]
    # Context is per stage: a non-taxable charge is treatment evidence for the base and the
    # tax (it adds nothing there) but a real addend of the final amount.
    tax_context = treat_in + ch_context + qualified
    final_context = treat_in + qualified
    base_inputs = goods_in + ch_base + disc_base_in
    before_inputs = goods_in + ch_before + disc_base_in
    tax_inputs = line_tax_in + ch_tax + disc_tax_in
    base_checks: List[ArithmeticCheck] = []
    for reading in readings:
        if reading.semantic_role in ('TAXABLE_TOTAL','TOTAL_BEFORE_TAX'):
            expected = expected_base if reading.semantic_role == 'TAXABLE_TOTAL' else expected_before_tax
            c = _check('TAXABLE_TOTAL_VS_BASE','document',expected,reading,
                       base_inputs if reading.semantic_role == 'TAXABLE_TOTAL' else before_inputs,
                       'taxable line items + taxable charges - eligible taxable discounts' if reading.semantic_role == 'TAXABLE_TOTAL'
                       else 'line values excluding embedded GST + all charges excluding GST - discounts before GST',
                       context=treat_in + (ch_context if reading.semantic_role == 'TAXABLE_TOTAL' else []))
            checks.append(c)
            base_checks.append(c)
    if line_vals:
        target = t.get("subtotal")
        if target is not None:
            c = _check("SUM_OF_LINES", "document", sum_net, target, base_in, "sum of line taxable / amount values",
                       item_note or derived_note, context=treat_in)
            ders = [v["tax"] if v["tax"] is not None else v.get("tax_derived") for v in line_vals]
            any_tax = sum(ders, Decimal(0)) if ders and all(x is not None for x in ders) else None
            if c.status == MISMATCH and "taxable_total" not in t and any_tax is not None:
                c2 = _check("SUM_OF_LINES", "document", sum_net + any_tax, target, base_in + line_tax_in,
                            "sum of line taxable values + line taxes (taxable x printed rate where no tax amount)",
                            "the subtotal is tax-inclusive", context=treat_in)
                c = c2 if c2.status != MISMATCH else c
                subtotal_includes_tax = c2.status in (PASS, PASS_ROUNDED)
            checks.append(c)
            base_checks.append(c)
    comps = [t[k] for k in ("cgst_total", "sgst_total", "igst_total") if k in t]
    tax_stated = sum((_num(c) for c in comps), Decimal(0)) if comps else _num(t.get("total_tax"))
    if comps and t.get("total_tax"):
        checks.append(_check("TAX_COMPONENTS_SUM", "document", tax_stated, t["total_tax"], comps,
                             "CGST + SGST + IGST"))
    # A printed tax amount whose applicability the document itself qualifies ('GST if
    # applicable: 18.00') is neither confirmed tax nor zero: every stage that adds tax waits.
    qualified_note = ("tax applicability unresolved: printed %s requires review" %
                      ", ".join("'%s: %s'" % (f.raw_label, f.raw_text) if f.raw_text else "'%s'" % f.raw_label
                                for f in qualified)) if qualified else ""
    expected_tax = sum_tax + charge_tax - discount_tax if sum_tax is not None and not uncertain and not qualified else None
    if sum_tax is not None and (comps or t.get("total_tax")):
        target = t.get("total_tax") or (comps[0] if len(comps) == 1 else None)
        opts = [(expected_tax, "GST on taxable line items + taxable charges - eligible taxable discounts; inclusive GST is embedded",
                 uncertain_note if uncertain else "explicit charge/freight tax treatments and printed rates")]
        best = None
        for exp, formula, note in opts:
            if target is not None:
                c = _check("TAX_TOTAL_VS_LINES", "document", exp, target, tax_inputs, formula,
                           "; ".join(x for x in (note, qualified_note) if x), context=tax_context)
            else:
                c = ArithmeticCheck(check="TAX_TOTAL_VS_LINES", scope="document", status=compare(exp, tax_stated)[0] if exp is not None else NOT_CHECKABLE,
                                    formula=formula, expected=_p(exp), stated=_p(tax_stated),
                                    difference=_p(tax_stated - exp) if exp is not None else '', inputs=_ids(tax_inputs + comps),
                                    math_inputs=_ids(tax_inputs), targets=_ids(comps), context=_ids(tax_context),
                                    note=(note + "; " if note else "") + "stated = CGST + SGST + IGST totals")
            if best is None or (best.status == MISMATCH and c.status != MISMATCH):
                best = c
        checks.append(best)
    if t.get("cgst_total") and t.get("sgst_total") and _num(t["cgst_total"]) != _num(t["sgst_total"]):
        # Informational: the CGST reading is the expected value (its math input), SGST the target.
        cg, sg = t["cgst_total"], t["sgst_total"]
        checks.append(ArithmeticCheck(check="CGST_EQUALS_SGST", scope="document", status=MISMATCH,
                                      formula="CGST = SGST (intra-state)", expected=_p(_num(cg)),
                                      stated=_p(_num(sg)),
                                      difference=_p(_num(sg) - _num(cg)) if None not in (_num(cg), _num(sg)) else "",
                                      inputs=_ids([cg, sg]), math_inputs=_ids([cg]), targets=_ids([sg])))
    gt = t.get("grand_total")
    gt_inputs = None
    if gt is not None:
        base = None
        basis = "taxable total"
        if base is None:
            sub = _num(t.get("subtotal"))
            sub = sub if sub is not None else sum_net
            disc = _num(t.get("discount_total")) or Decimal(0)
            base = sub - abs(disc).copy_sign(sub) if sub is not None else None
            basis = "subtotal - discount" if t.get("subtotal") else "sum of lines - discount"
        tax = Decimal(0) if treatment == "inclusive" else (sum_tax if sum_tax is not None else tax_stated or Decimal(0))
        # Some lines carry tax evidence (a rate or an amount) and others do not, and no tax total
        # is printed: the tax is incomplete, never zero.
        tax_incomplete = (treatment != "inclusive" and sum_tax is None and tax_stated is None
                          and any(v.get("rate") is not None or v.get("tax") is not None for v in line_vals))
        if subtotal_includes_tax and not t.get("taxable_total"):
            tax = Decimal(0)
        ro = _num(t.get("round_off")) or Decimal(0)
        tax_from_lines = treatment != "inclusive" and not (subtotal_includes_tax and not t.get("taxable_total"))
        # extra_discount_tax below is read only for a taxable (not inclusive) discount.
        extra_tax_in = (disc_tax_in if treatment != "inclusive" and disc_kind in ('TAXABLE', 'UNKNOWN') else [])
        inputs = (([t["subtotal"]] if t.get("subtotal") else base_in) + disc_in + ch_gross + extra_tax_in
                  + ([t["round_off"]] if t.get("round_off") else [])
                  + ((line_tax_in if sum_tax is not None else comps or [x for x in (t.get("total_tax"),) if x])
                     if tax_from_lines else []))
        gt_inputs = inputs + [gt]
        if base is None:
            checks.append(_check("GRAND_TOTAL", "document", None, gt, inputs, basis + " + tax + round-off", context=final_context))
        else:
            discount_inclusive = t.get('discount_total') and t['discount_total'].tax_treatment == 'TAX_INCLUSIVE'
            extra_discount_tax = discount_tax if treatment != 'inclusive' and not discount_inclusive else Decimal(0)
            options = [(None if uncertain else base + tax + charge_gross - extra_discount_tax + ro,
                        basis + " + line tax + charge gross - discount tax + round-off",
                        uncertain_note if uncertain else "explicit charge tax treatments")]
            best = None
            for exp, formula, note in options:
                if used_derived_tax:
                    note = (note + "; " if note else "") + "tax derived from printed line bases and rates"
                if subtotal_includes_tax:
                    note = (note + "; " if note else "") + "tax already included in the stated subtotal"
                if qualified:
                    exp, note = None, "; ".join(x for x in (note, qualified_note) if x)
                if tax_incomplete:
                    exp, note = None, "; ".join(x for x in (note, "line tax is incomplete: some item lines carry no "
                                                            "tax amount or rate and no tax total is printed") if x)
                c = _check("GRAND_TOTAL", "document", exp, gt, inputs, formula, note, context=final_context)
                if best is None or (best.status == MISMATCH and c.status != MISMATCH):
                    best = c
            checks.append(best)
    # Check every printed final reading, even when a competing reading prevents selection.
    finals = [f for f in readings if f.semantic_role in ('GRAND_TOTAL','PAYABLE_AMOUNT')]
    final_checks = [c for c in checks if c.check == 'GRAND_TOTAL']
    if gt is not None:
        template = next(iter(final_checks), None)
        if template:
            for final in finals:
                if final.fact_id != gt.fact_id:
                    c = _check('PAYABLE_VS_COMPUTED','document',Decimal(template.expected) if template.expected else None,
                               final,[x for x in (gt_inputs or []) if x is not gt],template.formula,
                               template.note if template.status == NOT_CHECKABLE else "", context=final_context)
                    checks.append(c)
                    final_checks.append(c)
    # Dependency graph: line facts -> taxable base -> tax -> final amount. Every upstream
    # contradiction is collected before a downstream status is kept: a downstream check whose
    # expected value rests on a contradicted input never stays PASS.
    line_base_contra, line_tax_contra = [], []
    for c in line_checks or []:
        if c.status == MISMATCH and c.check in ('LINE_TAXABLE', 'LINE_AMOUNT'):
            line_base_contra.append('%s value is contradicted (%s: stated %s, computed %s)' % (c.scope, c.check, c.stated, c.expected))
        elif c.status == MISMATCH and c.check.startswith('LINE_TAX'):
            line_tax_contra.append('%s tax is contradicted (%s: stated %s, computed %s)' % (c.scope, c.check, c.stated, c.expected))
    base_contra = line_base_contra + ['taxable base is contradicted by printed %s (%s: stated %s, computed %s)' % (
        'subtotal' if c.check == 'SUM_OF_LINES' else 'taxable total', c.check, c.stated, c.expected)
        for c in base_checks if c.status == MISMATCH]
    tax_contra = base_contra + line_tax_contra
    final_contra = tax_contra + ['tax total is contradicted (%s: stated %s, computed %s)' % (c.check, c.stated, c.expected)
                                 for c in checks if c.status == MISMATCH and (c.check == 'TAX_TOTAL_VS_LINES' or
                                 (c.check == 'TAX_COMPONENTS_SUM' and sum_tax is None))]
    _assign_check_ids(list(line_checks or []) + checks)
    ident = lambda c: c.check_id
    line_base_up = [ident(c) for c in line_checks or [] if c.check in ('LINE_TAXABLE', 'LINE_AMOUNT')]
    line_tax_up = [ident(c) for c in line_checks or [] if c.check.startswith('LINE_TAX')]
    base_up = line_base_up + [ident(c) for c in base_checks]
    tax_up = base_up + line_tax_up
    final_up = tax_up + [ident(c) for c in checks if c.check == 'TAX_TOTAL_VS_LINES' or
                         (c.check == 'TAX_COMPONENTS_SUM' and sum_tax is None)]
    for group, contra, up in ((base_checks, line_base_contra, line_base_up),
                              ([c for c in checks if c.check == 'TAX_TOTAL_VS_LINES'], tax_contra, tax_up),
                              (final_checks, final_contra, final_up)):
        for c in group:
            c.depends_on = [u for u in dict.fromkeys(up) if u != ident(c)]
            _depends(c, contra)
            if abstained_rows:
                # Materially unresolved base: an item row that could not be interpreted was left
                # out, so neither agreement nor disagreement with the line sums is evidence.
                c.status, c.difference = NOT_CHECKABLE, ""
                c.note = (c.note + "; " if c.note else "") + (
                    "Dependent taxable base is unresolved: item coverage is PARTIAL -- %d retained item row(s) "
                    "(unproved column positions or uninterpreted values) are not in the line sums."
                    % abstained_rows)
    return checks


def _assign_check_ids(checks: List[ArithmeticCheck]) -> None:
    """`scope:check`, made unique by its target fact when two checks share it (two taxable-base
    readings, several final readings): a dependency always resolves to ONE check."""
    seen: Dict[str, int] = {}
    for c in checks:
        base = "%s:%s" % (c.scope, c.check)
        seen[base] = seen.get(base, 0) + 1
    for i, c in enumerate(checks):
        base = "%s:%s" % (c.scope, c.check)
        c.check_id = base if seen[base] == 1 else "%s@%s" % (base, c.targets[0] if c.targets else i)


def _depends(check: ArithmeticCheck, contradictions: List[str]) -> None:
    """A check whose expected value rests on a contradicted upstream input is not a PASS."""
    if not contradictions:
        return
    if check.status in (PASS, PASS_ROUNDED):
        check.status = NOT_CHECKABLE
    check.note = (check.note + "; " if check.note else "") + "Dependent " + "; ".join(dict.fromkeys(contradictions)) + "."


def _gst_findings(header, totals, lines_f) -> List[Dict[str, Any]]:
    out = []
    for k, f in header.items():
        if k.endswith("_gstin") and not gstin_valid(f.value):
            out.append(dict(code="GSTIN_CHECKSUM_INVALID", severity="MAJOR", fact=f.fact_id,
                            finding="%s %s fails the GSTIN check character" % (k.replace("_", " "), f.value)))
    has_igst = "igst_total" in totals or any("igst" in lf for lf in lines_f)
    has_cs = any(k in totals for k in ("cgst_total", "sgst_total")) or any(
        "cgst" in lf or "sgst" in lf for lf in lines_f)
    if has_igst and has_cs:
        out.append(dict(code="GST_COMPONENTS_MIXED", severity="MAJOR",
                        finding="the invoice charges IGST together with CGST / SGST"))
    sup = header.get("supplier_gstin")
    pos = header.get("place_of_supply")
    if sup is not None and pos is not None and (has_igst or has_cs):
        pcode = state_code_of(pos.value)
        if pcode:
            intra = sup.value[:2] == pcode
            if intra and has_igst and not has_cs:
                out.append(dict(code="GST_REGIME_REVIEW", severity="MINOR", facts=[sup.fact_id, pos.fact_id],
                                finding="IGST charged while the supplier's GSTIN state (%s) equals the place of "
                                        "supply (%s)" % (sup.value[:2], pcode)))
            if not intra and has_cs and not has_igst:
                out.append(dict(code="GST_REGIME_REVIEW", severity="MINOR", facts=[sup.fact_id, pos.fact_id],
                                finding="CGST / SGST charged while the supplier's GSTIN state (%s) differs from "
                                        "the place of supply (%s)" % (sup.value[:2], pcode)))
    return out


# ── tax state and calculation authorization ─────────────────────────────────
_EXPLICIT_NO_TAX = re.compile(r"(?i)\b(?:exempt(?:ed)?|nil[\s-]*rated|zero[\s-]*rated|non[\s-]*taxable|not\s+taxable|"
                              r"not\s+applicable|no\s+(?:gst|tax|vat|levy)|nil)\b")
_INCLUSIVE_WORDS = re.compile(r"(?i)\binclusive\b|\bincl\b\.?|\bincluding\b")
_EXCLUSIVE_WORDS = re.compile(r"(?i)\bexclusive\b|\bexcl\b\.?|\bexcluding\b|\bextra\b|\bplus\b|\badditional(?:ly)?\b|"
                              r"over\s+and\s+above")
_CONFIRMED_TAX_ROLES = ("TAX_TOTAL", "CGST_TOTAL", "SGST_TOTAL", "IGST_TOTAL")
# 'applicable / applicability' of rates, charges or levies together with a pending resolution.
_APPLICABILITY_OPEN = re.compile(r"(?i)(?=.*\bapplicab\w*\b)(?=.*\b(?:rates?|charges?|levies|duties)\b)"
                                 r"(?=.*\b(?:to\s+be\s+(?:advised|confirmed|determined|verified|decided|notified)|"
                                 r"pending|awaiting|unconfirmed|subject\s+to)\b)")


def _tax_state(doc, lines_txt, tables, readings, totals, line_vals, treatment, inclusive, exclusive) -> Dict[str, Any]:
    """Every source line that speaks about tax is classified -- printed tax, qualified amount, charge
    treatment, rate, inclusive, exclusive, explicit zero / exemption -- and ANYTHING ELSE IS OPEN:
    unrecognised tax wording is unresolved applicability, never a zero tax. Document state:
      NO_TAX_EVIDENCE  no tax wording at all (stated components may be summed; GST not confirmed)
      RESOLVED         supported printed / derived tax, explicit zero / exemption, or inclusive pricing
      UNRESOLVED       an open statement no supported tax amount supersedes, a qualified amount, or
                       explicitly tax-exclusive pricing with no supported tax amount, rate or zero
      CONTRADICTED     inclusive and exclusive treatment both stated
    Unresolved statements become located REQUIRES_REVIEW facts (role TAX_APPLICABILITY_UNRESOLVED): the
    tax-dependent checks cite them as context and wait. Arithmetic contract only -- no GST law."""
    table_lines = {(c.ref.page, c.ref.line) for t in tables for r in t.rows for c in r if c.text and c.ref.line}
    by_line: Dict[Any, List[DocumentFact]] = {}
    for f in readings:
        by_line.setdefault((f.ref.page, f.ref.line), []).append(f)
    stmts = []
    for ln in lines_txt:
        bare = _TAX_IDENTIFIER.sub(" ", ln["text"])
        if not _LEVY_WORD.search(bare):
            # No tax word, but a statement that the APPLICABILITY of rates / charges is still to be
            # resolved ('applicable rates to be advised'): the amounts' tax position is open.
            if ((ln["page"], ln["line"]) not in table_lines and not by_line.get((ln["page"], ln["line"]))
                    and _APPLICABILITY_OPEN.search(bare)):
                stmts.append(("OPEN", ln))
            continue
        here = by_line.get((ln["page"], ln["line"]), [])
        roles = {f.semantic_role for f in here}
        if roles & set(_CONFIRMED_TAX_ROLES):
            kind = "PRINTED_TAX"
        elif roles & set(_OPEN_TAX_ROLES):
            kind = "QUALIFIED_AMOUNT"
        elif "CHARGE_TOTAL" in roles or any(f.key == "total.discount_total" for f in here):
            kind = "CHARGE_TREATMENT"
        elif any(f.key.startswith("tax.") and f.key.endswith("_rate") for f in here):
            kind = "RATE_STATEMENT"
        elif (ln["page"], ln["line"]) in table_lines:
            kind = "TABLE_TEXT"         # a column label / item text: the table and its rows decide
        elif _TAX_QUALIFIER.search(bare):
            kind = "OPEN"
        elif _INCLUSIVE_WORDS.search(bare) and not _EXCLUSIVE_WORDS.search(bare):
            kind = "INCLUSIVE"
        elif _EXCLUSIVE_WORDS.search(bare) and not _INCLUSIVE_WORDS.search(bare):
            kind = "EXCLUSIVE"
        elif _EXPLICIT_NO_TAX.search(bare):
            kind = "EXPLICIT_NO_TAX"
        else:
            kind = "OPEN"
        stmts.append((kind, ln))
    confirmed = any(v.get("tax") is not None or v.get("tax_derived") is not None for v in line_vals) or any(
        f.semantic_role in _CONFIRMED_TAX_ROLES for f in readings)
    # Only tax actually CHARGED resolves open wording ('GST as applicable' beside 'GST @ 18%: 180.00');
    # a printed zero / exemption beside 'GST to be determined' is a disagreement, never a resolution.
    charged = any((v.get("tax") or v.get("tax_derived") or 0) != 0 for v in line_vals) or any(
        f.semantic_role in _CONFIRMED_TAX_ROLES and (_num(f) or 0) != 0 for f in readings)
    explicit_zero = any(k == "EXPLICIT_NO_TAX" for k, _ in stmts) or any(
        f.semantic_role in _CONFIRMED_TAX_ROLES and _num(f) == 0 for f in readings)
    pending = [(k, ln) for k, ln in stmts if k == "OPEN" and not charged]
    if treatment != "inclusive" and not (confirmed or explicit_zero):
        pending += [(k, ln) for k, ln in stmts if k == "EXCLUSIVE"]
    facts = []
    for k, ln in pending:
        f = DocumentFact(document=doc["name"], source_hash=doc["sha256"], key="tax.applicability",
                         value=ln["text"][:200], ref=_ref(doc, ln), status=REQUIRES_REVIEW,
                         basis=("explicitly tax-exclusive pricing with no supported tax amount, rate or zero"
                                if k == "EXCLUSIVE" else "tax wording with no recognised resolved treatment")
                               + ": applicability unresolved, never zero").finalize()
        f.semantic_role, f.tax_treatment, f.raw_label, f.raw_text = "TAX_APPLICABILITY_UNRESOLVED", "UNKNOWN", ln["text"][:200], ""
        facts.append(f)
    open_amounts = any(f.semantic_role in ("TAX_QUALIFIED", "TAX_UNRESOLVED") for f in readings)
    # Charge-only wording ('Freight (non-taxable)') says nothing about the goods' tax.
    evidence = [k for k, _ in stmts if k not in ("TABLE_TEXT", "CHARGE_TREATMENT")]
    kinds = {k for k, _ in stmts}
    # The legacy treatment rule: lines carry a rate / tax but neither inclusive nor exclusive pricing is
    # stated -> how tax relates to the amounts is open (the checks abstain; the record must say why).
    ambiguous = treatment == "ambiguous" and not (inclusive and exclusive) and any(
        v.get("rate") is not None or v.get("tax") is not None for v in line_vals)
    state = ("CONTRADICTED" if (inclusive and exclusive) or {"INCLUSIVE", "EXCLUSIVE"} <= kinds
             else "UNRESOLVED" if facts or open_amounts or ambiguous
             else "RESOLVED" if confirmed or explicit_zero or treatment == "inclusive" or evidence
             else "NO_TAX_EVIDENCE")
    return dict(state=state, facts=facts,
                statements=[dict(kind=k, page=ln["page"], line=ln["line"], text=ln["text"][:120]) for k, ln in stmts])


_SCOPE_OF = {"SUM_OF_LINES": "DOCUMENT_SUBTOTAL", "TAXABLE_TOTAL_VS_BASE": "TAXABLE_BASE",
             "TAX_TOTAL_VS_LINES": "TAX", "GRAND_TOTAL": "FINAL_PAYABLE", "PAYABLE_VS_COMPUTED": "FINAL_PAYABLE",
             "TAX_COMPONENTS_SUM": "STATED_COMPONENTS", "CGST_EQUALS_SGST": "STATED_COMPONENTS",
             "STATED_TOTAL_COMPONENTS": "STATED_TOTAL"}


def _stated_prerequisites(records, header, readings, inputs, finals, region_unresolved=()) -> List[Dict[str, Any]]:
    """RESTRICTION E (rules 1.8): POSITIVE completeness of a printed-component identity, read from the shared
    records (`accounting.scope_view`), never from the parsed readings alone. Every potentially applicable printed
    component must be an included addend, an explicit printed zero (it is then a reading and an addend), or
    excluded by a supported reason. Blocks (one blocker per source line, cited by ref):
      * any record from the printed subtotal's line to the END of the document that the identity does not
        consume and no supported exclusion covers ('Round off: pending', 'Freight: pending', an item row after
        the total, an unknown charge, an amount in a row the readers could not read);
      * a money reading in that region that is neither an addend nor a final (an unknown component);
      * above the subtotal, any row the invoice retained UNRESOLVED (`region_unresolved`: its item-like rows it
        could not interpret and every UNRESOLVED_MATERIAL record of its whole-document scope -- 'Discount:
        pending', a candidate tax table, an unresolved row before the item table): whether it is inside the
        printed subtotal or a component added to it is not established. Only INTERPRETED item lines (their
        amounts may be unresolved) are taken to stand behind the printed subtotal.
    A missing component is never zero; an unrecognised one is never irrelevant."""
    sub = inputs[0]
    if not records:
        return [dict(code="STATED_COMPONENT_UNRESOLVED", reason="no source-region records: the completeness of "
                     "the printed components is not evaluated", fact_ids=[sub.fact_id], refs=[])]
    if sub.ref.line is None:
        return [dict(code="STATED_COMPONENT_UNRESOLVED", reason="the printed subtotal is not located on a source "
                     "line; the completeness of its components cannot be established", fact_ids=[sub.fact_id],
                     refs=[])]
    start = (sub.ref.page or 0, sub.ref.line)
    used = {f.fact_id for f in list(inputs) + list(finals)}
    used_lines = {(f.ref.page, f.ref.line) for f in list(inputs) + list(finals) if f.ref.line is not None}
    blk, context = [], []
    for f in readings:
        k = (f.ref.page, f.ref.line)
        if f.ref.line is None or f.fact_id in used or k in used_lines:
            continue
        money = f.value_type in ("money", "number") and f.unit != "%"
        if money and ((f.ref.page or 0), f.ref.line) >= start:
            blk.append(dict(code="STATED_COMPONENT_UNRESOLVED", reason="printed figure '%s' after the subtotal is "
                            "neither an addend nor a final of the stated identity" % (f.raw_label or f.key)[:60],
                            fact_ids=[f.fact_id], refs=[dict(page=f.ref.page, line=f.ref.line)]))
        else:
            context.append(f)            # a rate / treatment statement: not an addend
    # the same field-level consumption as the item set: an addend consumes its own label + figure, never the rest of
    # its line / row ('Subtotal: 60.00 | Other charges pending' leaves the pending charge unaccounted)
    cells, texts = consumption([], header.values(), list(inputs) + list(finals), context)
    view = accounting.scope_view(records, scope="the stated total components", start=start, cells=cells, texts=texts)
    named = set()
    for r in view["unresolved"]:
        ref = dict(page=r["ref"]["page"], line=r["ref"]["line"])
        if r["ref"]["line"] is None:     # a canonical grid / HTML row: cited by table + row
            ref.update(table_id=r.get("table_id") or "", row=r["ref"]["row"])
            named.add((ref["table_id"], ref["row"]))
        blk.append(dict(code="STATED_COMPONENT_UNRESOLVED", reason="%s at page %s %s: '%s'" % (
            r["structural"].lower().replace("_", " "), r["ref"]["page"],
            "line %s" % r["ref"]["line"] if r["ref"]["line"] is not None else
            "table %s row %s" % (ref["table_id"], ref["row"]), r.get("text", "")[:60]), fact_ids=[], refs=[ref]))
    for ref in region_unresolved:
        if ref.get("line") is None:
            # rules 1.9: a canonical grid / HTML row the invoice retained UNRESOLVED has no page line; its position
            # relative to the printed subtotal is not a reason to skip it -- named once (with the summary region's)
            k = (ref.get("table_id") or "", ref.get("row"))
            if k in named:
                continue
            named.add(k)
            blk.append(dict(code="STATED_COMPONENT_UNRESOLVED", reason="unresolved material grid / table row (table "
                            "%s row %s): '%s' -- inside the printed subtotal or a component of the total is not "
                            "established" % (k[0], k[1], str(ref.get("excerpt", ""))[:60]),
                            fact_ids=[], refs=[dict(page=ref.get("page"), line=None, table_id=k[0], row=k[1])]))
            continue
        if ((ref.get("page") or 0), ref["line"]) >= start:
            continue                     # in the summary region: already named above
        blk.append(dict(code="STATED_COMPONENT_UNRESOLVED", reason="unresolved material region above the subtotal "
                        "at page %s line %s: '%s' -- inside the printed subtotal or a component of the total is not "
                        "established" % (ref.get("page"), ref["line"], str(ref.get("excerpt", ""))[:60]),
                        fact_ids=[], refs=[dict(page=ref.get("page"), line=ref["line"])]))
    return blk


def _stated_total_checks(totals, readings, charges, tax, treatment, records=None, header=None, prereq=None,
                         region_unresolved=()):
    """I13 under its OWN scope: while the item set or an item amount is unresolved (GRAND_TOTAL / payable wait),
    the printed subtotal + printed tax + printed round-off still reconcile with each printed final reading. Built
    only when every addend is a printed reading (no discount, no charge, no qualified / open tax, and either a
    printed tax total, inclusive pricing, or no tax evidence at all). It verifies printed components against a
    printed total -- never the item set, never a line's quantity x rate."""
    t = totals
    sub, gt = t.get("subtotal"), t.get("grand_total")
    if sub is None or gt is None or _num(sub) is None or t.get("discount_total") is not None or charges \
            or any(f.semantic_role in _OPEN_TAX_ROLES for f in readings):
        return []
    comps = [t[k] for k in ("cgst_total", "sgst_total", "igst_total") if k in t]
    tax_in = comps or ([t["total_tax"]] if t.get("total_tax") is not None else [])
    if treatment == "inclusive":
        tax_in = []
    elif not tax_in and tax["state"] != "NO_TAX_EVIDENCE":
        return []
    if any(_num(f) is None for f in tax_in):
        return []
    ro = [t["round_off"]] if t.get("round_off") is not None and _num(t["round_off"]) is not None else []
    inputs = [sub] + tax_in + ro
    expected = sum((_num(f) for f in inputs), Decimal(0))
    finals = [gt] + [f for f in readings if f.semantic_role in ("GRAND_TOTAL", "PAYABLE_AMOUNT") and f.fact_id != gt.fact_id]
    blk = _stated_prerequisites(records or [], header or {}, readings, inputs, finals, region_unresolved)
    out = [_check("STATED_TOTAL_COMPONENTS", "document", expected, f, inputs,
                  "printed subtotal + printed tax + printed round-off",
                  "printed components only: the item set behind the printed subtotal and every line's pricing "
                  "arithmetic are NOT verified by this check") for f in finals]
    if prereq is not None:
        prereq["stated_blockers"] = blk   # read by _authorize (the ONE gate) for STATED_TOTAL_COMPONENTS
    return out


def _authorize(doc_checks, line_checks, coverage_status, unresolved_rows, tax, charges, readings,
               prereq=None, line_withheld=None) -> Dict[str, Any]:
    """The ONE calculation-authorization gate. Each document-wide calculation names its scope and is
    AUTHORIZED only when its material input set is supported:
      DOCUMENT_SUBTOTAL  every item-region source line accounted (coverage COMPLETE), no contradicted line
      TAX                + tax state RESOLVED (NOT_APPLICABLE when the document has no tax evidence)
      FINAL_PAYABLE      + tax state RESOLVED or NO_TAX_EVIDENCE (stated components only), charges resolved
      STATED_COMPONENTS  printed tax components against each other / their printed tax total: needs nothing else
      STATED_TOTAL       printed subtotal + printed tax + printed round-off against each printed final: needs the
                         POSITIVE completeness of its components (`_stated_prerequisites`, RESTRICTION E); a caller
                         that never evaluated it fails closed
    A check whose scope is INCOMPLETE / UNRESOLVED cannot keep PASS or MISMATCH (its expected value rests
    on unknown input); CONTRADICTED withdraws a PASS only (the existing dependency rule). Every blocker
    cites its evidence: unresolved rows by source ref, open tax by fact id, contradictions by check id."""
    blk_items = [] if coverage_status in ("COMPLETE", "NOT_APPLICABLE") else [dict(
        code="ITEM_COVERAGE_" + coverage_status, reason="%d item-region source row(s) are retained but not "
        "interpreted; the item set is not complete" % len(unresolved_rows),
        refs=[dict(page=r.get("page"), line=r.get("line"), table_id=r.get("table_id"))
              for a in unresolved_rows for r in a["refs"][:1]])]
    def contradicted(ids):
        return [dict(code="UPSTREAM_CONTRADICTED", reason="an upstream calculation does not reconcile",
                     check_ids=ids)] if ids else []
    # Mirrors the dependency graph of _doc_checks: line base -> taxable base -> tax -> final.
    line_base = [c.check_id for c in line_checks if c.status == MISMATCH and c.check in ("LINE_TAXABLE", "LINE_AMOUNT")]
    line_tax = [c.check_id for c in line_checks if c.status == MISMATCH and c.check.startswith("LINE_TAX")]
    doc_base = [c.check_id for c in doc_checks if c.status == MISMATCH
                and _SCOPE_OF.get(c.check) in ("DOCUMENT_SUBTOTAL", "TAXABLE_BASE")]
    doc_tax = [c.check_id for c in doc_checks if c.status == MISMATCH and c.check == "TAX_TOTAL_VS_LINES"]
    open_tax = [f for f in readings if f.semantic_role in _OPEN_TAX_ROLES]
    blk_tax = [dict(code="TAX_APPLICABILITY_UNRESOLVED", reason="tax applicability, amount or rate is unresolved",
                    fact_ids=[f.fact_id for f in open_tax])] if tax["state"] == "UNRESOLVED" else \
        [dict(code="TAX_TREATMENT_CONTRADICTED", reason="inclusive and exclusive treatment both stated")] \
        if tax["state"] == "CONTRADICTED" else []
    # The material inputs beyond items and tax statement: the SAME record `_doc_checks` computed from.
    prereq = prereq or dict(blockers=[])
    blk_pre = {scope: [dict(code=b["code"], reason=b["reason"], fact_ids=b["fact_ids"], refs=b.get("refs", []))
                       for b in prereq["blockers"] if scope in b["scopes"]]
               for scope in ("DOCUMENT_SUBTOTAL", "TAXABLE_BASE", "TAX", "FINAL_PAYABLE")}

    def status(blockers):
        codes = {b["code"] for b in blockers}
        if any(c.startswith("ITEM_COVERAGE_") for c in codes):
            return "INCOMPLETE"
        if codes & {"TAX_APPLICABILITY_UNRESOLVED", "CHARGE_TAX_INPUT_UNRESOLVED", "DISCOUNT_TAX_INPUT_UNRESOLVED",
                     "SUMMARY_READINGS_COMPETE", "LINE_TAX_INCOMPLETE", "CALCULATION_INPUT_MISSING",
                     "ITEM_AMOUNT_UNRESOLVED", "STATED_COMPONENT_UNRESOLVED"}:
            return "UNRESOLVED"
        if codes & {"UPSTREAM_CONTRADICTED", "TAX_TREATMENT_CONTRADICTED"}:
            return "CONTRADICTED"
        return "AUTHORIZED"

    # rules 1.20: LINE_ARITHMETIC is never AUTHORIZED in P1 (`LINE_CAPABILITY_RESTRICTION`, unconditional)
    scopes = {"LINE_ARITHMETIC": dict(status="UNRESOLVED" if line_checks else "NOT_APPLICABLE",
                                      blockers=[_line_restriction_blocker()] if line_checks else [],
                                      restriction=LINE_CAPABILITY_RESTRICTION,
                                      note="each line is compared on its own located facts only; the comparison is an "
                                           "unverified diagnostic, never a financial verification")}
    blk_amounts = [b for b in blk_pre["DOCUMENT_SUBTOTAL"] if b["code"] == "ITEM_AMOUNT_UNRESOLVED"]
    scopes["INTERPRETED_ITEM_SUM"] = dict(status="AUTHORIZED" if coverage_status == "COMPLETE" and not blk_amounts else
                                          "NOT_APPLICABLE" if coverage_status == "NOT_APPLICABLE" else
                                          "UNRESOLVED" if coverage_status == "COMPLETE" else "INCOMPLETE",
                                          blockers=blk_items + blk_amounts, note="a sum over interpreted rows only; "
                                          "never a verified subtotal unless the item set and every item amount are complete")
    scopes["DOCUMENT_SUBTOTAL"] = dict(blockers=blk_items + contradicted(line_base) + blk_pre["DOCUMENT_SUBTOTAL"])
    scopes["TAXABLE_BASE"] = dict(blockers=blk_items + contradicted(line_base) + blk_pre["TAXABLE_BASE"],
                                  note="item set + every charge / discount entering the taxable base")
    scopes["TAX"] = dict(blockers=blk_items + contradicted(line_base + doc_base + line_tax) + blk_tax + blk_pre["TAX"])
    scopes["FINAL_PAYABLE"] = dict(blockers=blk_items + contradicted(line_base + doc_base + line_tax + doc_tax)
                                   + blk_tax + blk_pre["FINAL_PAYABLE"])
    scopes["STATED_COMPONENTS"] = dict(blockers=[], note="printed components against their printed total")
    stated = [c for c in doc_checks if c.check == "STATED_TOTAL_COMPONENTS"]
    sb = prereq.get("stated_blockers")
    scopes["STATED_TOTAL"] = dict(blockers=(list(sb) if sb is not None else [dict(
        code="STATED_COMPONENT_UNRESOLVED", reason="completeness of the printed components not evaluated", fact_ids=[],
        refs=[])]) if stated else [], note="printed subtotal + printed tax + printed round-off against each printed "
                                           "final: never the item set or any line's pricing")
    for name in ("DOCUMENT_SUBTOTAL", "TAXABLE_BASE", "TAX", "FINAL_PAYABLE", "STATED_COMPONENTS", "STATED_TOTAL"):
        scopes[name]["status"] = status(scopes[name]["blockers"])
    if not stated:
        scopes["STATED_TOTAL"]["status"] = "NOT_APPLICABLE"
    if not any(_SCOPE_OF.get(c.check) == "STATED_COMPONENTS" for c in doc_checks):
        scopes["STATED_COMPONENTS"]["status"] = "NOT_APPLICABLE"     # no printed-component identity was computed
    if tax["state"] == "NO_TAX_EVIDENCE":
        if scopes["TAX"]["status"] == "AUTHORIZED":
            scopes["TAX"]["status"] = "NOT_APPLICABLE"
        scopes["FINAL_PAYABLE"]["qualification"] = ("STATED_COMPONENTS_ONLY: the document states no tax; the final "
                                                    "is verified as a sum of its stated components, GST applicability "
                                                    "is not confirmed")
    restrict_scopes(scopes)
    for c in doc_checks:
        scope = _SCOPE_OF.get(c.check, "DOCUMENT_SUBTOTAL")
        st = scopes[scope]["status"]
        blockers = list(scopes[scope]["blockers"])
        _record_diagnostic(c, scopes[scope])
        if st in ("AUTHORIZED", "NOT_APPLICABLE") and c.status == NOT_CHECKABLE and not c.expected:
            # I3 backstop: the arithmetic found no expected value although no recorded prerequisite failed.
            # The record never claims an authorization the calculation did not use; it names the reason.
            blockers.append(dict(code="CALCULATION_INPUT_MISSING", reason=c.note or "an input of the formula is not "
                                 "stated", fact_ids=list(c.math_inputs)))
            st = "UNRESOLVED"
        c.authorization = dict(scope=scope, status=st, blockers=[b["code"] for b in blockers],
                               reasons=[b["reason"] for b in blockers],
                               evidence=[dict(code=b["code"], fact_ids=b.get("fact_ids", []), refs=b.get("refs", []),
                                              check_ids=b.get("check_ids", [])) for b in blockers],
                               basis=("executed: every material input of the %s scope is supported" % scope
                                      if st in ("AUTHORIZED", "NOT_APPLICABLE") else
                                      "withheld: %s" % "; ".join(b["reason"] for b in blockers)))
        if scopes[scope].get("qualification") and st != "UNRESOLVED":
            c.authorization["qualification"] = scopes[scope]["qualification"]
        if st in ("INCOMPLETE", "UNRESOLVED") and c.status in (PASS, PASS_ROUNDED, MISMATCH):
            c.status, c.difference = NOT_CHECKABLE, ""
            c.note = (c.note + "; " if c.note else "") + "not authorized (%s): %s" % (
                st, "; ".join(b["reason"] for b in blockers))
        elif st == "CONTRADICTED" and c.status in (PASS, PASS_ROUNDED):
            c.status = NOT_CHECKABLE            # already so by _depends; kept as the gate's invariant
        if c.status == NOT_CHECKABLE:
            c.difference = ""                   # a withheld comparison's difference lives in its diagnostic only
    for c in line_checks:
        # rules 1.20: EVERY line check is withheld by the capability restriction -- there is no branch on the line's
        # text, cells or source classification. A source unit of this line's own row that is unresolved (rules 1.11:
        # an unmapped populated cell, a mapped text cell carrying a further statement) stays its own, independent
        # blocker beside it.
        held = (line_withheld or {}).get(c.scope)
        blockers = ([dict(code="LINE_SOURCE_UNRESOLVED", reason=held)] if held else []) + [_line_restriction_blocker()]
        c.authorization = dict(scope="LINE_ARITHMETIC", status="UNRESOLVED", blockers=[b["code"] for b in blockers],
                               reasons=[b["reason"] for b in blockers],
                               evidence=[dict(code=b["code"], fact_ids=[], refs=[], check_ids=[]) for b in blockers],
                               basis="withheld: " + "; ".join(b["reason"] for b in blockers),
                               restriction=LINE_CAPABILITY_RESTRICTION)
        _record_diagnostic(c, dict(status="UNRESOLVED", blockers=blockers, restriction=LINE_CAPABILITY_RESTRICTION))
        if c.status in (PASS, PASS_ROUNDED, MISMATCH):
            c.status, c.difference = NOT_CHECKABLE, ""
            c.note = (c.note + "; " if c.note else "") + "not authorized (UNRESOLVED): " + "; ".join(
                b["reason"] for b in blockers)
    if line_withheld and line_checks:
        scopes["LINE_ARITHMETIC"]["withheld_lines"] = sorted(line_withheld)
        if all(c.scope in line_withheld for c in line_checks):
            # rules 1.17: every line also carries an independent source blocker -- named beside the restriction
            scopes["LINE_ARITHMETIC"]["blockers"].insert(0, dict(
                code="LINE_SOURCE_UNRESOLVED", reason="every line's arithmetic is withheld (see withheld_lines)",
                fact_ids=[], refs=[]))
    return scopes


# ── extraction-first authority restriction (rules 1.11) ─────────────────────
# A TEMPORARY capability restriction, enforced HERE -- inside the one authorization gate -- and nowhere else:
# automatic document-wide financial verification is withdrawn for every scope except LINE_ARITHMETIC (withdrawn
# separately and unconditionally by rules 1.20, `LINE_CAPABILITY_RESTRICTION`). It does not
# depend on the parser's coverage bit, on any wording, or on the scope's own blockers: every scope other than a
# line's own arithmetic is restricted, including any scope added later (fail closed). Printed figures stay extracted
# evidence; a computed comparison is kept only as an unverified `diagnostic`. Re-enabling it requires a separately
# authorized, independently validated package -- there is no switch.
DOCUMENT_WIDE_RESTRICTION = "DOCUMENT_WIDE_AUTHORITY_RESTRICTED"
LINE_SCOPE = "LINE_ARITHMETIC"
RESTRICTION_REASON = ("temporary capability restriction (extraction-first, rules 1.11): automatic document-wide "
                      "financial verification is withdrawn; printed figures are extracted evidence, any calculation "
                      "over the document is an unverified diagnostic, never complete financial verification")


# rules 1.20 (DOCINT-P1 unconditional authority closure): automatic INVOICE-LINE financial verification is withdrawn
# too, by the same gate, unconditionally -- whatever the line's description, punctuation, cells, consumed references,
# mapped fields, header context, source-accountability classification, layout, format, formulas or numerical result.
# The comparison is kept only as the check's UNVERIFIED_DIAGNOSTIC; no hypothetical status is recorded. There is no
# switch: re-enabling it requires a separately authorized, independently validated package.
LINE_CAPABILITY_RESTRICTION = "LINE_ARITHMETIC_AUTHORITY_RESTRICTED"
LINE_RESTRICTION_REASON = ("capability restriction (DOCINT-P1, rules 1.20): automatic invoice-line financial "
                           "verification is withdrawn unconditionally; the line's printed figures are extracted "
                           "evidence and its comparison is an unverified diagnostic")


def _line_restriction_blocker() -> Dict[str, Any]:
    return dict(code=LINE_CAPABILITY_RESTRICTION, reason=LINE_RESTRICTION_REASON, fact_ids=[], refs=[])


def restrict_scopes(scopes: Dict[str, Any]) -> Dict[str, Any]:
    """Withdraw every document-wide scope (idempotent). The status the scope would have had stays visible as
    `unrestricted_status` with its own blockers -- the underlying prerequisites are never hidden."""
    for name, s in scopes.items():
        if name == LINE_SCOPE:
            continue
        if not any(b.get("code") == DOCUMENT_WIDE_RESTRICTION for b in s.get("blockers", [])):
            s["unrestricted_status"] = s.get("status")
            s.pop("qualification", None)
            s["blockers"] = list(s.get("blockers", [])) + [dict(code=DOCUMENT_WIDE_RESTRICTION,
                                                                 reason=RESTRICTION_REASON, fact_ids=[], refs=[])]
        s["status"] = "UNRESOLVED"
        s["restriction"] = DOCUMENT_WIDE_RESTRICTION
    return scopes


def _record_diagnostic(c: ArithmeticCheck, scope: Dict[str, Any]) -> None:
    """Keep a computed comparison as an UNVERIFIED diagnostic (figures used, their facts, the scope's coverage and
    blockers) before the gate withdraws its outcome. Never an authority: it has no status of its own."""
    if (c.status not in (PASS, PASS_ROUNDED, MISMATCH) and not c.difference) or getattr(c, "diagnostic", None):
        return
    c.diagnostic = dict(kind="UNVERIFIED_DIAGNOSTIC", computed_relation=c.status, expected=c.expected,
                        stated=c.stated, difference=c.difference, formula=c.formula, math_inputs=list(c.math_inputs),
                        targets=list(c.targets), underlying_authorization=scope.get("unrestricted_status",
                                                                                     scope.get("status")),
                        underlying_blockers=[b["code"] for b in scope.get("blockers", [])
                                             if b.get("code") not in (DOCUMENT_WIDE_RESTRICTION,
                                                                      LINE_CAPABILITY_RESTRICTION)],
                        restriction=scope.get("restriction", ""),
                        note="not a verification: the figures named are compared as printed / computed; the coverage "
                             "of the scope is %s and complete financial verification is not established" % (
                                 "restricted" if scope.get("restriction") else "unresolved"))


# ── entry point ──────────────────────────────────────────────────────────────
HEADER_FIELDS = ("invoice_number", "invoice_date", "supplier_name", "supplier_gstin", "supplier_address",
                 "buyer_name", "buyer_gstin", "buyer_address", "consignee_name", "place_of_supply",
                 "po_number", "grn_number", "eway_bill", "currency")


def parse_invoice(doc: Dict[str, Any], tables: List[ExtractedTable], document_type: Optional[str] = None,
                  records: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """`records`: the document's shared source-accountability records (`accounting.region_records`); the
    item-set scope, its completeness and the ledger are all read from them."""
    lines_txt = text_lines(doc)
    if document_type is None:
        from backend.docint.taxonomy import classify
        document_type = classify("\n".join(str(p.get("text", "")) for p in doc.get("pages", [])),
                                 [t.header() for t in tables if t.header_row is not None]).primary
    content = "\n".join(x["text"] for x in lines_txt)
    goods_content = "\n".join(x['text'] for x in lines_txt if not _CHARGE.search(x['text']) and not re.search(r'(?i)\bdiscount\b',x['text']))
    inclusive = bool(re.search(r"(?i)\b(?:tax[ -]inclusive|inclusive\s+(?:of\s+)?(?:tax|gst)|incl\.?\s*(?:tax|gst))\b", goods_content))
    exclusive = bool(re.search(r"(?i)\b(?:tax[ -]exclusive|excl\w*\s*(?:of\s+)?(?:tax|gst)|taxable\s*(?:value|amount))\b", goods_content))
    treatment = "ambiguous" if inclusive and exclusive else "inclusive" if inclusive else "exclusive" if exclusive else "ambiguous"
    freight_treatment = ("non-taxable" if re.search(r"(?i)freight[^\n]{0,30}(?:non[ -]taxable|exempt)", content)
                         else "taxable" if re.search(r"(?i)(?:taxable\s+freight|freight[^\n]{0,30}\btaxable)", content) else "unclear")
    credit_document = document_type in ("CREDIT_NOTE", "DEBIT_NOTE")
    header: Dict[str, DocumentFact] = {}
    conflicts: Dict[str, List[DocumentFact]] = {}
    source_headers = _header_values(doc, lines_txt)
    for key, facts in source_headers.items():
        distinct = {}
        for f in facts:
            distinct.setdefault(f.normalized.lower(), f)
        if len(distinct) == 1:
            header[key] = facts[0]
        else:
            conflicts[key] = list(distinct.values())
    for k, f in _parties(doc, lines_txt).items():
        if k == "_gstin_candidates":
            conflicts["gstin_party_unresolved"] = f
            continue
        header.setdefault(k, f)
    cur, cur_seen = _currency(doc, lines_txt)
    if cur is not None:
        header["currency"] = cur
    # P1 final metadata containment: a header particular read from a table's header / header-CONTEXT row (an
    # unproved 'Invoice No | NEW-1' or 'Currency | INR' directly above the column labels) obeys the SAME shared
    # decision as the label / value reader (`tables._context_row_above` -> `quality.header_groups`): exact text, the reading
    # a candidate (REQUIRES_REVIEW, semantic UNRESOLVED), never a supported particular.
    heading = _header_context_lines(doc, tables)
    for f in list(header.values()) + [x for v in conflicts.values() if isinstance(v, list) for x in v]:
        if isinstance(f, DocumentFact) and (f.ref.page, f.ref.line) in heading:
            f.status, f.semantic_status = REQUIRES_REVIEW, "UNRESOLVED"
            f.basis = "HEADER_CONTEXT_ROW: a table heading row, not a proved label / value pair; " + f.basis
    items, summary, item_tables, duplicate_tables, abstained_rows = _line_items(doc, tables)
    item_line_keys = {(c.ref.page, c.ref.line) for t in tables if t.table_id in item_tables
                      for r in t.rows for c in r if c.ref.line is not None}
    # P1 structural closure: a table's header row and its header CONTEXT row ('CGST section 9' over Rate | Amount) are
    # column labels, never a summary statement: their figures are never read as totals (the cells stay evidence)
    item_line_keys |= heading
    totals, tconf, total_readings = _totals(doc, lines_txt, summary, item_line_keys)
    interpretation_facts = []
    for ln in lines_txt:
        if re.search(r'(?i)^(?:rates?|prices?|all\s+amounts|tax)\b.*(?:inclusive|exclusive)',ln['text']):
            interpretation_facts.append(_fact(doc,'tax.interpretation',ln['text'],_ref(doc,ln),basis='printed tax treatment'))
    total_readings += interpretation_facts
    document_rates = {}
    for ln in lines_txt:
        statement = ' '.join(ln['cells'])
        m = re.fullmatch(r'(?i)(GST|CGST|SGST|IGST|tax\s+rate)(?:\s*(?:amount|total))?\s*(?:@|:|at|\()?\s*(\d+(?:\.\d+)?)\s*%\)?(?:\s*[:=]?\s*(?:[A-Z]{3}|rs\.?|₹|\$|€|£)?\s*[-+]?\d[\d,.]*)?',statement)
        if m:
            key = m[1].lower().replace('tax rate','gst')+'_rate'
            f = _num_fact(doc,'tax.'+key,Decimal(m[2]),_ref(doc,ln),'printed document GST rate','%')
            document_rates.setdefault(key,[]).append(f)
            total_readings.append(f)
    # A printed summary such as GST @ 18%: 19.80 supplies both rate and tax.
    # Keep them as separate located facts, rather than requiring a line-rate column.
    for amount in list(total_readings):
        if amount.semantic_role not in ('TAX_TOTAL','CGST_TOTAL','SGST_TOTAL','IGST_TOTAL'):
            continue
        match = re.search(r'(?i)\b(GST|CGST|SGST|IGST)(?:\s*(?:amount|total))?\s*(?:@|:|at|\()?\s*(\d+(?:\.\d+)?)\s*%\)?',amount.raw_label)
        if match:
            key = match[1].lower()+'_rate'
            f = _num_fact(doc,'tax.'+key,Decimal(match[2]),amount.ref,'printed summary GST rate','%')
            document_rates.setdefault(key,[]).append(f)
            total_readings.append(f)
    # Legacy signed plain credit Total remains available, explicitly reviewable.
    if credit_document and 'grand_total' not in totals and 'total_unlabelled' in totals:
        totals['grand_total'] = totals['total_unlabelled']
    charges = []
    for f in list(total_readings):
        if f.semantic_role != 'CHARGE_TOTAL':
            continue
        if f.tax_treatment == 'TAXABLE' and treatment == 'inclusive' and interpretation_facts and not re.search(r'(?i)excl|exclusive',f.raw_label):
            f.tax_treatment = 'TAX_INCLUSIVE'
        matches = re.findall(r'(\d+(?:\.\d+)?)\s*%',f.raw_label)
        rate = Decimal(matches[-1]) if len(matches) == 1 else None
        rate_fact = None
        if rate is not None:
            rate_fact = _num_fact(doc,f.key+'.gst_rate',rate,f.ref,'printed charge GST rate','%')
            total_readings.append(rate_fact)
        charges.append(dict(fact=f,tax_treatment=f.tax_treatment,rate=rate,rate_fact=rate_fact,rate_unresolved=len(matches)>1))
    freight_charge = next((c for c in charges if re.search(r'(?i)\bfreight\b',c['fact'].raw_label)),None)
    if freight_charge:
        freight_treatment = {'TAXABLE':'taxable','NON_TAXABLE':'non-taxable','TAX_INCLUSIVE':'inclusive','UNKNOWN':'unclear'}[freight_charge['tax_treatment']]
    if cur is not None:
        for f in list(totals.values()) + total_readings + [f for readings in tconf.values() for f in readings]:
            if f.value_type in ('number','money') and f.unit != '%':
                f.unit, f.value_type = cur.value, "money"
                f.finalize()
    conflicts.update({"total." + k: v for k, v in tconf.items()})
    lines_f, line_vals, checks = [], [], []
    out_lines = []
    for ln in items:
        lf = _line_facts(doc, ln, credit_document)
        if not any(k in lf for k in ('gst_rate','cgst_rate','sgst_rate','igst_rate')):
            for key, readings in document_rates.items():
                if len({f.normalized for f in readings}) == 1:
                    lf[key] = readings[0]
        if cur is not None:
            for key, f in lf.items():
                if key in ("rate", "amount", "taxable", "line_total", "cgst", "sgst", "igst", "tax_amount", "freight", "discount") and not f.unit:
                    f.unit = cur.value
                    if f.value_type == "number":
                        f.value_type = "money"
                    f.finalize()
        c, vals = _line_checks(lf, ln["line_no"], treatment, credit_document, unit_basis(ln["fields"]))
        if treatment == "ambiguous":
            for check in c:
                if check.check.startswith("LINE_TAX") or check.check == "LINE_TOTAL":
                    check.status, check.note = NOT_CHECKABLE, "tax-inclusive/exclusive interpretation requires review"
        checks += c
        lines_f.append(lf)
        vals["line"] = dict(line_no=ln["line_no"], table_id=ln["table_id"], refs=[dict(r.__dict__) for r in ln["refs"]],
                            fact_ids=[f.fact_id for f in lf.values()])
        line_vals.append(vals)
        out_lines.append(dict(line_no=ln["line_no"], table_id=ln["table_id"],
                              candidate=ln.get("candidate", ""),
                              semantic_status="UNRESOLVED" if ln.get("candidate") else "",
                              fields={k: f.to_dict() for k, f in lf.items()},
                              refs=[r.__dict__ for r in ln["refs"]],
                              amount_basis=vals["amount_basis"], unresolved_inputs=list(vals["missing"]),
                              unit_basis=vals["unit_basis"]))
    if records is None:
        records = accounting.region_records(doc, tables, tbl_unstructured(doc, tables))
    # The tax state reads its own statements first: an open tax statement ('GST extra') is consumed by its
    # TAX_APPLICABILITY reading (it blocks the tax / final scopes, never the item set), so the item-set scope must
    # see that consumption (rules 1.9: such a statement is otherwise an open component of the item set).
    tax = _tax_state(doc, lines_txt, tables, total_readings, totals, line_vals, treatment, inclusive, exclusive)
    # DOCINT-P1: a header field a later page REPEATS with the same value (a continued invoice's running header) is
    # the same reading -- its own units are consumed like the first; a repeat with another value stays a conflict
    header_claims = dict(header)
    for key, facts in source_headers.items():
        if key in header:
            for n, f in enumerate(facts):
                if f is not header[key] and f.normalized.lower() == header[key].normalized.lower():
                    header_claims["%s#repeat%d" % (key, n)] = f
    view = _item_scope(doc, records, tables, item_tables, duplicate_tables, abstained_rows,
                       total_readings + tax["facts"], header_claims, items)
    abstained_rows += view["rows"]
    total_readings += tax["facts"]
    prereq = calculation_prerequisites(line_vals, totals, treatment, charges, total_readings)
    # rules 1.17: a CANDIDATE line's figures still enter the document comparisons, which are restricted (unverified
    # diagnostics) whatever their inputs; its row stays unresolved in coverage and accountability
    calc_rows = [a for a in abstained_rows if not a.get("candidate")]
    doc_checks = _doc_checks(lines_f, line_vals, totals, treatment, freight_treatment, charges, total_readings, checks,
                             len(calc_rows), prereq)
    if calc_rows or any(b["code"] == "ITEM_AMOUNT_UNRESOLVED" for b in prereq["blockers"]):
        doc_checks += _stated_total_checks(totals, total_readings, charges, tax, treatment, records, header,
                                          prereq, [ref for r in calc_rows for ref in r["refs"][:1]])
    for ln, lf in zip(items, lines_f):
        if ln.get("candidate"):
            # rules 1.17: a CANDIDATE line -- its column roles rest on unresolved header context. Its comparisons are
            # kept only as UNVERIFIED_DIAGNOSTICs (`_authorize`, line_withheld); every fact is a candidate reading
            for f in lf.values():
                # its physical status is kept unless it claims exactness (a layout-inferred wrap stays so)
                f.status = REQUIRES_REVIEW if f.status == SOURCE_EXACT else f.status
                f.semantic_status = "UNRESOLVED"
                f.basis = "%s: candidate line, its column roles rest on unresolved header context; %s" % (
                    ln["candidate"], f.basis)
    # rules 1.17: a summary reading read under unresolved header context (its amount column's role rests on it) is a
    # CANDIDATE reading too, demoted after the (restricted) document comparisons used its figure
    ctx_cells = {(s_["cell"].ref.page, s_["cell"].ref.line, s_["cell"].ref.table_id, s_["cell"].ref.row,
                  s_["cell"].ref.column) for s_ in summary if s_.get("candidate")}
    for f in list(totals.values()) + total_readings + [f for rs in tconf.values() for f in rs]:
        if (f.ref.page, f.ref.line, f.ref.table_id, f.ref.row, f.ref.column) in ctx_cells:
            f.status = REQUIRES_REVIEW if f.status == SOURCE_EXACT else f.status
            f.semantic_status = "UNRESOLVED"
            if "candidate reading" not in f.basis:
                f.basis = "HEADER_CONTEXT_UNRESOLVED: candidate reading, its column role rests on unresolved header "                           "context; " + f.basis
    for ol, lf in zip(out_lines, lines_f):
        ol["fields"] = {k: f.to_dict() for k, f in lf.items()}
    _assign_check_ids(checks + doc_checks)
    if treatment == "ambiguous":
        for check in doc_checks:
            if check.check in ("GRAND_TOTAL", "TAX_TOTAL_VS_LINES", "PAYABLE_VS_COMPUTED") and any(v.get("rate") or v.get("tax") for v in line_vals):
                check.status, check.note = NOT_CHECKABLE, "tax-inclusive/exclusive interpretation requires review"
    coverage_status = ("NOT_APPLICABLE" if not items and not abstained_rows else "UNRESOLVED" if not items
                       else "PARTIAL" if abstained_rows else "COMPLETE")
    # rules 1.19: never truncated -- a cut reason list could hide an independent blocker (each unit names <= 60 chars)
    line_withheld, line_independent = {}, {}
    _formulas = {(g.get("sheet", ""), ref): f for g in doc.get("grids") or [] for ref, f in (g.get("formulas") or {}).items()}
    for ln in items:
        # rules 1.12: every unresolved unit of the line's own row withholds it. A cell's value equal to the line ordinal
        # never proves a serial-number role -- a genuine serial column is proved only by its header (`_COLS` 'sl'),
        # which consumes the cell, so it is never open here.
        why = [view["open_cells"][accounting.cell_key(r)] for r in ln["refs"] if accounting.cell_key(r) in
               view["open_cells"]]
        # P1 closure: a cell of this line that holds a FORMULA carries the result the file stored for it -- the
        # spreadsheet's own computation, never independent evidence of the relationship being checked
        why += ["%s!%s holds the formula %s; its stored result is not independent evidence" % (
                    r.sheet, r.cell, _formulas[(r.sheet or "", r.cell)])
                for r in ln["refs"] if (getattr(r, "sheet", "") or "", getattr(r, "cell", "")) in _formulas]
        if why:
            line_independent["line %d" % ln["line_no"]] = list(why)
        if ln.get("candidate"):
            why.insert(0, "%s: the line's column roles rest on unresolved header context; its arithmetic is an "
                          "unverified diagnostic" % ln["candidate"])
        if why:
            line_withheld["line %d" % ln["line_no"]] = ("a source unit of this line's own row is unresolved (%s); what "
                                                        "it states could change the line's relationship" % "; ".join(why))
    authorization = _authorize(doc_checks, checks, coverage_status, abstained_rows, tax, charges, total_readings,
                               prereq, line_withheld)
    for c in checks:
        if c.scope in line_independent and c.authorization.get("status") != "AUTHORIZED":
            # rules 1.19: the line's own unresolved units, one entry each (the ITEM_TEXT_RESTRICTION entries are the
            # registered capability restriction; any other entry is an independent source blocker)
            c.authorization["unresolved_units"] = list(line_independent[c.scope])
    la_scope = authorization.get("LINE_ARITHMETIC")
    if isinstance(la_scope, dict) and la_scope.get("withheld_lines"):
        # rules 1.19: the same per-line units on the scope (a candidate line with none rests on header context alone)
        la_scope["unresolved_units"] = {k: list(line_independent.get(k, [])) for k in la_scope["withheld_lines"]}
    # rules 1.18 (DOCINT-P1 final counterfactual removal): NO hypothetical gate is run. Header-context uncertainty is
    # recorded as an UNRESOLVED dependency beside every other current one -- never a predicted status, authorization
    # or blocker set "if it were confirmed". Attributed surveyor confirmation and dependency-aware revalidation
    # belong to P3. The numerical comparison stays the check's own UNVERIFIED_DIAGNOSTIC.
    candidates = {"line %d" % ln["line_no"]: ln["candidate"] for ln in items if ln.get("candidate")}
    if candidates:
        note = ("header context unresolved: no outcome is predicted for its confirmation; every other unresolved "
                "dependency is listed independently and stays open")
        for name, sc in authorization.items():
            if isinstance(sc, dict):
                sc["header_context"] = dict(withheld=True, status="UNRESOLVED", note=note,
                                            candidate_lines=sorted(candidates), other_unresolved_rows=len(calc_rows),
                                            independent_dependencies={k: line_independent.get(k, [])
                                                                      for k in sorted(candidates)})
        for c in doc_checks + checks:
            if c.diagnostic:
                lk = c.scope if c.scope in candidates else ""
                c.diagnostic["header_context"] = dict(
                    withheld=True, status="UNRESOLVED", kind="UNVERIFIED_DIAGNOSTIC", note=note,
                    candidate_lines=[lk] if lk else sorted(candidates), other_unresolved_rows=len(calc_rows),
                    unresolved_dependencies=list(c.authorization.get("blockers") or []),
                    independent_dependencies=list(line_independent.get(lk, [])) if lk else
                    sorted({r for k in candidates for r in line_independent.get(k, [])}))
    checks += doc_checks
    # Every input of a calculation stays traceable, and only its inputs: each check cites the
    # exact contributors of the branch it computed (_check), never every numeric cell of a line.
    for check in checks:
        check.inputs = sorted(set(check.inputs))
        check.math_inputs = sorted(set(check.math_inputs))
        if credit_document:
            check.note = (check.note + "; " if check.note else "") + "adjustment-note source signs retained; discounts reduce absolute gross"
    unresolved = [k for k in HEADER_FIELDS if k not in header and k not in conflicts]
    if cur is None:
        unresolved_currency = ("CONFLICT: " + ", ".join(cur_seen)) if cur_seen else "no printed currency marker"
    else:
        unresolved_currency = ""
    findings = _gst_findings(header, totals, lines_f)
    review_points = []
    if any(c['tax_treatment'] == 'UNKNOWN' for c in charges):
        review_points.append('Charge/freight tax treatment is UNKNOWN; tax base and payable require review.')
    if any(c.status == NOT_CHECKABLE and c.check in ('GRAND_TOTAL','TAX_TOTAL_VS_LINES') for c in checks) and charges:
        review_points.append('Charge tax rate or material tax-base component is unresolved; verify source evidence.')
    if any(f.semantic_role == 'TAX_QUALIFIED' for f in total_readings):
        review_points.append('Printed tax amount is qualified (applicability unresolved); tax, grand total and '
                             'payable checks wait for its confirmation.')
    if tax["facts"]:
        review_points.append('Tax applicability is unresolved (%s); tax, grand total and payable checks wait for '
                             'it.' % "; ".join(
                                 "'%s'" % f.raw_label[:80] for f in tax["facts"]))
    if any(f.semantic_role == 'TAX_UNRESOLVED' for f in total_readings):
        review_points.append('A printed tax-labelled amount has no recognised role (applicability unresolved); tax, '
                             'grand total and payable checks wait for its confirmation.')
    unproved = [a for a in abstained_rows if a['reason'] == 'UNPROVED_COLUMN_POSITIONS']
    if unproved:
        review_points.append('%d item row(s) of an aligned table have unproved column positions; their cells are kept '
                             'for review and the line sums are not checkable.' % len(unproved))
    others = [a for a in abstained_rows if a['reason'] != 'UNPROVED_COLUMN_POSITIONS']
    if others:
        review_points.append('%d item-like row(s) are retained but not interpreted (%s); item coverage is %s and '
                             'document-wide sums are not checkable.' % (
                                 len(others), ", ".join(sorted({a['reason'].split(':')[0] for a in others})),
                                 coverage_status))
    review_points.append('Document-wide financial verification is restricted (%s): printed subtotals, tax and '
                         'totals are retained as extracted evidence; no subtotal, tax or final amount is verified '
                         'automatically, and any comparison shown is an unverified diagnostic.' % DOCUMENT_WIDE_RESTRICTION)
    if checks:
        review_points.append('Invoice-line financial verification is restricted (%s): every line comparison is an '
                             'unverified diagnostic, never a verified line amount.' % LINE_CAPABILITY_RESTRICTION)
    if line_withheld:
        review_points.append('Line arithmetic withheld on %s: a source unit of the line\'s own row is unresolved.' %
                             ", ".join(sorted(line_withheld)))
    nets = [v["net"] for v in line_vals]
    amount_blk = [b for b in prereq["blockers"] if b["code"] == "ITEM_AMOUNT_UNRESOLVED"]
    if amount_blk:
        review_points.append('%d interpreted item line(s) have no supported amount (%s); every sum over the item set '
                             'is incomplete and the subtotal, tax and final checks are not checkable.' % (
                                 len(amount_blk), "; ".join("line %s: %s" % (b["line_no"], ", ".join(b["missing"]))
                                                            for b in amount_blk)))
    known = [x for x in nets if x is not None]
    coverage = dict(
        status=coverage_status,
        interpreted_item_rows=len(items), unresolved_item_rows=len(abstained_rows), unresolved_rows=abstained_rows,
        # B: the sum of the INTERPRETED item amounts, labelled for what it is. It is never a verified
        # document subtotal unless coverage is COMPLETE (that is SUM_OF_LINES, under authorization).
        interpreted_lines_sum=dict(
            value=_p(sum(nets, Decimal(0))) if nets and all(x is not None for x in nets) else "",
            scope="COMPLETE_ITEM_SET" if coverage_status == "COMPLETE" else "PARTIAL_ITEM_SET",
            # rules 1.11: row accounting only -- never a verified document subtotal
            financial_verification=DOCUMENT_WIDE_RESTRICTION,
            lines=len(nets), fact_ids=_ids([f for v in line_vals for f in v.get("base_in", [])]),
            # A sum over the lines whose amount IS supported, labelled partial: never a subtotal.
            supported_amounts_sum=dict(value=_p(sum(known, Decimal(0))) if known and len(known) < len(nets) else "",
                                       partial=len(known) < len(nets), lines=len(known))),
        # Calculation-specific input completeness (row coverage is not operand coverage): each interpreted
        # line's contribution is PRINTED, DERIVED (quantity x rate, operands cited) or UNRESOLVED.
        calculation_inputs=dict(
            status="NOT_APPLICABLE" if not nets else "INCOMPLETE" if amount_blk else "COMPLETE",
            unresolved_lines=[dict(line_no=b["line_no"], missing=b["missing"], fact_ids=b["fact_ids"], refs=b["refs"])
                              for b in amount_blk],
            derived_lines=[(v.get("line") or {}).get("line_no") for v in line_vals if v.get("amount_basis") == "DERIVED"],
            # quantity x rate NOT dimensionally validated (explicit units differ / unresolved), printed amount or not.
            unit_unresolved_lines=[dict(line_no=(v.get("line") or {}).get("line_no"), status=v["unit_basis"]["status"],
                                        reason=v["unit_basis"]["reason"],
                                        quantity_units=v["unit_basis"]["quantity_units"],
                                        pricing_units=v["unit_basis"]["pricing_units"],
                                        unresolved_pricing=v["unit_basis"].get("unresolved_pricing", []))
                                   for v in line_vals if v.get("unit_basis") and not v["unit_basis"]["derivable"]]),
        scope=view["scope"], scope_status=view["status"],
        scope_dispositions={"%s:%s:%s" % k: list(v) for k, v in sorted(view["dispositions"].items(), key=str)},
        region_ledger={"%s:%s" % k[:2]: v[0] for k, v in sorted(view["dispositions"].items(), key=str)},
        # rules 1.10: the per-SOURCE-UNIT decisions (cell / segment id, disposition, reason) behind each region
        unit_dispositions={"%s:%s:%s" % k: v for k, v in sorted(view.get("units", {}).items(), key=str)},
        note="document-wide sums depend on every item row; with PARTIAL / UNRESOLVED coverage they are NOT_CHECKABLE, "
             "while each interpreted line keeps its own checks")
    if any(f.semantic_role in ('AMBIGUOUS_TOTAL','LINE_TABLE_TOTAL') for f in total_readings):
        review_points.append('Unqualified Total has an ambiguous semantic role; requires review.')
    for c in checks:
        if c.status == MISMATCH:
            findings.append(dict(code="ARITHMETIC_" + c.check, severity="MAJOR", scope=c.scope,
                                 finding="%s: stated %s, computed %s (%s), difference %s" % (
                                     c.scope, c.stated, c.expected, c.formula, c.difference)))
    for tid in duplicate_tables:
        findings.append(dict(code="DUPLICATE_ITEM_TABLE", severity="MINOR", table=tid,
                             finding="table %s repeats item rows already read; not counted twice" % tid))
    for k, lst in conflicts.items():
        findings.append(dict(code="VALUE_CONFLICT", severity="MAJOR", key=k,
                             finding="%s read differently: %s" % (k, ", ".join(sorted({f.value for f in lst}))),
                             facts=[f.fact_id for f in lst]))
    return dict(parser_version=PARSER_VERSION, document_type=document_type, tax_interpretation=treatment, freight_tax_treatment=freight_treatment,
                charges=[dict(amount_fact_id=c['fact'].fact_id,raw_label=c['fact'].raw_label,tax_treatment=c['tax_treatment'],
                              rate=str(c['rate']) if c['rate'] is not None else None,
                              rate_fact_id=c['rate_fact'].fact_id if c['rate_fact'] else None,
                              treatment_evidence_fact_ids=[c['fact'].fact_id]+[f.fact_id for f in interpretation_facts]) for c in charges],
                semantic_totals={role:[f.fact_id for f in total_readings if f.semantic_role == role] for role in set(_ROLES.values()) | {'TOTAL_BEFORE_TAX','LINE_TABLE_TOTAL'}},
                review_points=review_points,
                signed_discount_policy="DEDUCTION_FROM_ABSOLUTE_GROSS_WITH_SOURCE_SIGNS_RETAINED",
                source_readings=[f.to_dict() for readings in source_headers.values() for f in readings] + [f.to_dict() for f in total_readings],
                rounding_policy=dict(rule="ROUND_HALF_UP_AT_PRINTED_SCALE", currency=(header.get("currency").value if header.get("currency") else "UNRESOLVED"),
                                     stage="each stated line/summary amount", extra_tolerance="0"),
                header={k: f.to_dict() for k, f in header.items()},
                lines=out_lines, totals={k: f.to_dict() for k, f in totals.items()},
                conflicts={k: [f.to_dict() for f in v] for k, v in conflicts.items()},
                checks=[c.__dict__ for c in checks], findings=findings, unresolved=unresolved,
                currency_note=unresolved_currency, item_tables=item_tables, duplicate_tables=duplicate_tables,
                item_coverage=coverage, calculation_authorization=authorization,
                tax_state=dict(state=tax["state"], statements=tax["statements"],
                               unresolved_fact_ids=[f.fact_id for f in tax["facts"]]),
                gst=dict(present='total_tax' in totals or any(k.endswith("_total") and k[:4] in ("cgst", "sgst", "igst") for k in totals)
                         or any(k in lf for lf in lines_f for k in ("cgst", "sgst", "igst", "tax_amount")),
                         gstins={k: f.value for k, f in header.items() if k.endswith("_gstin")}))


def _name_core(name: str) -> set:
    w = re.sub(r"(?i)\b(?:m/s|the|private|pvt|limited|ltd|llp|co|company|inc|corporation|and|&)\b\.?", " ", name or "")
    return {x for x in re.findall(r"[a-z0-9]+", w.lower()) if len(x) > 1}


def direction(inv: Dict[str, Any], insured_name: str = "", insured_gstin: str = "") -> Dict[str, str]:
    """PURCHASE (the insured is the buyer) / SALES (the insured is the supplier) /
    UNRESOLVED, with the basis. GSTIN first, then the name's core words."""
    h = inv.get("header") or {}
    val = lambda k: str((h.get(k) or {}).get("value") or "")
    g = str(insured_gstin or "").upper()
    if g:
        if val("buyer_gstin").upper() == g:
            return dict(direction="PURCHASE", basis="buyer GSTIN = insured GSTIN")
        if val("supplier_gstin").upper() == g:
            return dict(direction="SALES", basis="supplier GSTIN = insured GSTIN")
    core = _name_core(insured_name)
    if core:
        b, s = _name_core(val("buyer_name")), _name_core(val("supplier_name"))
        bm, sm = bool(b) and (core <= b or b <= core), bool(s) and (core <= s or s <= core)
        if bm and not sm:
            return dict(direction="PURCHASE", basis="buyer name matches the insured")
        if sm and not bm:
            return dict(direction="SALES", basis="supplier name matches the insured")
    return dict(direction=UNRESOLVED, basis="the insured is neither identifiable party")
