"""Universal document taxonomy + deterministic classifier (DOCINT-1A).

Classification reads the document's CONTENT only -- its title region, its body signals
and its table headers. A file name is recorded as a hint, never scored (a renamed
document gets the same class). The classifier FAILS CLOSED: a weak top score is
UNRESOLVED, a close runner-up is REQUIRES_REVIEW; alternatives are always returned.

Text that merely LISTS another document ('copy of invoice enclosed', 'documents
required: FIR') is not that document: listing / request contexts are discounted.

Purchase vs sales is a PERSPECTIVE, not a layout: an invoice is TAX_INVOICE (or
PROFORMA / CREDIT / DEBIT) here, and `invoice.direction` decides PURCHASE / SALES only
against the insured's identity.
"""
from __future__ import annotations

import re
import html
from typing import Dict, Iterable, List, Optional, Tuple

from backend.docint.schemas import Classification

UNRESOLVED = "UNRESOLVED"

# class -> (category, title patterns, body patterns, table-header patterns)
# title: phrases a document of the class prints as its own heading
# body:  supporting signals (each counted once)
_T = Dict[str, Tuple[str, Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]]
TAXONOMY: _T = {
    # ── insurance ──
    "POLICY_SCHEDULE": ("insurance", (r"policy\s+schedule", r"schedule\s+of\s+(?:the\s+)?policy",
                                      r"policy\s+certificate\s*(?:cum\s+schedule)?"),
                        (r"sum\s+insured", r"policy\s+(?:no|number)", r"period\s+of\s+insurance",
                         r"premium", r"insured'?s?\s+name", r"risk\s+location", r"deductible|excess"),
                        (r"sum\s+insured",)),
    "POLICY_WORDING": ("insurance", (r"policy\s+wording", r"standard\s+fire\s+and\s+special\s+perils\s+policy",
                                     r"general\s+(?:exclusions|conditions)"),
                       (r"exclusions?", r"conditions?", r"warrant", r"the\s+company\s+shall\s+not\s+be\s+liable",
                        r"in\s+consideration\s+of"), ()),
    "ENDORSEMENT": ("insurance", (r"endorsement(?:\s+(?:schedule|no|number))?",),
                    (r"endorsement\s+(?:no|number|effective)", r"it\s+is\s+hereby\s+(?:noted|declared|agreed)",
                     r"policy\s+(?:no|number)"), ()),
    "CLAIM_INTIMATION": ("insurance", (r"claim\s+intimation", r"intimation\s+of\s+(?:loss|claim)"),
                         (r"date\s+of\s+loss", r"intimat", r"policy\s+(?:no|number)"), ()),
    "CLAIM_FORM": ("insurance", (r"claim\s+form",),
                   (r"name\s+of\s+(?:the\s+)?insured", r"date\s+of\s+loss", r"signature\s+of\s+(?:the\s+)?insured",
                    r"particulars\s+of\s+(?:loss|claim)"), ()),
    "ILA": ("insurance", (r"interim\s+loss\s+advice", r"immediate\s+loss\s+advice"),
            (r"preliminary", r"provision", r"surveyor"), ()),
    "FSR": ("insurance", (r"final\s+survey\s+report",),
            (r"assessment\s+of\s+loss", r"net\s+adjusted\s+loss", r"surveyor"), ()),
    "JIR": ("insurance", (r"joint\s+inspection\s+report", r"^\W*jir\W*$"),
            (r"joint\s+inspection", r"present", r"observ", r"inspection"), ()),
    "MOM": ("insurance", (r"minutes\s+of\s+(?:the\s+)?meeting",),
            (r"attendees?|present", r"agenda|discussed", r"meeting"), ()),
    "SURVEY_NOTE": ("insurance", (r"survey\s+notes?", r"site\s+visit\s+notes?", r"spot\s+survey"),
                    (r"survey", r"observ"), ()),
    # a bare 'STATEMENT' heading names no maker: it scores both classes -> REQUIRES_REVIEW
    "INSURED_STATEMENT": ("insurance", (r"statement\s+of\s+(?:the\s+)?insured", r"insured'?s?\s+statement",
                                        r"^\W*statement\W*$"),
                          (r"\bi,?\s+[A-Z]", r"hereby\s+state", r"solemnly", r"\bmy\s+name\s+is\b",
                           r"\bi\s+(?:own|run|am\s+the)\b"), ()),
    "WITNESS_STATEMENT": ("insurance", (r"(?:eye)?witness\s+statement", r"statement\s+of\s+(?:the\s+)?(?:eye)?witness",
                                        r"^\W*statement\W*$"),
                          (r"\bi,?\s+[A-Z]", r"hereby\s+state", r"witness", r"\bmy\s+name\s+is\b"), ()),
    "EMAIL_CORRESPONDENCE": ("insurance", (r"^\W*from\s*:", r"^\W*sent\s*:", r"^\W*subject\s*:"),
                             (r"^\W*to\s*:", r"^\W*cc\s*:", r"\bregards\b", r"@\w"), ()),
    "CLAIM_BILL": ("insurance", (r"claim\s+bill", r"statement\s+of\s+claim", r"bill\s+of\s+claim"),
                   (r"claimed?\s+amount", r"total\s+claim"), (r"claim(?:ed)?\s+amount",)),
    "DAMAGE_SCHEDULE": ("insurance", (r"(?:schedule|list|statement)\s+of\s+(?:damaged?|loss)",),
                        (r"damaged?", r"loss"), (r"damage",)),
    "LOR_RESPONSE": ("insurance", (r"(?:reply|response)\s+to\s+(?:your\s+)?(?:lor|list\s+of\s+requirements)",),
                     (r"\blor\b", r"enclos"), ()),
    # ── commercial ──
    "TAX_INVOICE": ("commercial", (r"tax\s+invoice", r"\binvoice\b(?!\s+(?:no|number|date)\b)", r"bill\s+of\s+supply",
                                   r"retail\s+invoice", r"commercial\s+invoice"),
                    (r"invoice\s+(?:no|number|#)", r"invoice\s+date", r"gstin", r"hsn|sac", r"grand\s+total|total\s+amount",
                     r"cgst|sgst|igst", r"bill(?:ed)?\s+to|buyer|consignee"),
                    (r"qty|quantity", r"rate|unit\s+price", r"hsn|sac", r"amount")),
    "PROFORMA_INVOICE": ("commercial", (r"pro[\s-]?forma\s+invoice",), (r"valid", r"quotation|offer"), ()),
    "CREDIT_NOTE": ("commercial", (r"credit\s+note",), (r"credit\s+note\s+(?:no|number)", r"against\s+invoice"), ()),
    "DEBIT_NOTE": ("commercial", (r"debit\s+note",), (r"debit\s+note\s+(?:no|number)", r"against\s+invoice"), ()),
    "PURCHASE_ORDER": ("commercial", (r"purchase\s+order",),
                       (r"delivery\s+(?:date|schedule)", r"terms\s+and\s+conditions", r"vendor|supplier"), ()),
    "SALES_ORDER": ("commercial", (r"sales\s+order", r"order\s+confirmation"), (r"customer",), ()),
    "GRN": ("commercial", (r"goods\s+received?\s+note", r"^\W*grn\W*$", r"material\s+receipt\s+note"),
            (r"received", r"accepted|rejected"), (r"received\s+qty|accepted",)),
    "DELIVERY_CHALLAN": ("commercial", (r"delivery\s+challan", r"\bchallan\b"), (r"dispatch|delivered",), ()),
    "EWAY_BILL": ("commercial", (r"e[\s-]?way\s+bill",), (r"e[\s-]?way\s+bill\s+(?:no|number)", r"vehicle\s+(?:no|number)",
                                                         r"valid\s+(?:upto|until)"), ()),
    "LR_GR": ("commercial", (r"lorry\s+receipt", r"goods\s+receipt", r"consignment\s+note"),
              (r"\b(?:lr|gr)\s+(?:no|number)", r"consignor", r"consignee", r"freight", r"vehicle"), ()),
    "PAYMENT_ADVICE": ("commercial", (r"payment\s+advice", r"remittance\s+advice"), (r"utr|neft|rtgs", r"paid"), ()),
    "QUOTATION": ("commercial", (r"quotation", r"\bquote\b", r"estimate\s+for"), (r"valid(?:ity)?", r"rate", r"offer"),
                  (r"rate", r"amount")),
    # ── stock / inventory ──
    "STOCK_STATEMENT": ("stock", (r"stock\s+statement", r"statement\s+of\s+stock"),
                        (r"opening\s+stock", r"closing\s+stock", r"as\s+on"), (r"opening|closing",)),
    "STOCK_REGISTER": ("stock", (r"stock\s+register", r"stock\s+ledger"),
                       (r"receipt|inward", r"issue|outward", r"balance"), (r"inward|receipt", r"outward|issue", r"balance")),
    "INVENTORY_REPORT": ("stock", (r"inventory\s+(?:report|statement|list)",), (r"inventory", r"quantity"), ()),
    "RM_REGISTER": ("stock", (r"raw\s+material\s+(?:register|stock)",), (r"raw\s+material",), ()),
    "WIP_REGISTER": ("stock", (r"work[\s-]in[\s-]progress\s+(?:register|statement)", r"\bwip\s+register"), (r"\bwip\b",), ()),
    "FG_REGISTER": ("stock", (r"finished\s+goods?\s+(?:register|stock)",), (r"finished\s+goods",), ()),
    "BATCH_REGISTER": ("stock", (r"batch\s+register",), (r"batch\s+(?:no|number)",), ()),
    "WAREHOUSE_REPORT": ("stock", (r"warehouse\s+(?:report|receipt|stock)", r"godown\s+(?:register|stock)"), (r"warehouse|godown",), ()),
    # ── accounting ──
    "PURCHASE_REGISTER": ("accounting", (r"purchase\s+register", r"purchase\s+book"), (r"supplier|party", r"gstin"),
                          (r"invoice\s+(?:no|date)", r"party|supplier")),
    "SALES_REGISTER": ("accounting", (r"sales\s+register", r"sales\s+book"), (r"customer|party",),
                       (r"invoice\s+(?:no|date)", r"party|customer")),
    "GENERAL_LEDGER": ("accounting", (r"general\s+ledger", r"ledger\s+account", r"account\s+ledger"),
                       (r"debit", r"credit", r"opening\s+balance"), (r"debit", r"credit")),
    "TRIAL_BALANCE": ("accounting", (r"trial\s+balance",), (r"debit", r"credit"), (r"debit", r"credit")),
    "PROFIT_LOSS": ("accounting", (r"profit\s*(?:&|and)\s*loss", r"statement\s+of\s+profit"),
                    (r"revenue|sales|turnover", r"expenses", r"net\s+profit|net\s+loss"), ()),
    "BALANCE_SHEET": ("accounting", (r"balance\s+sheet",), (r"liabilities", r"assets", r"reserves"), ()),
    "GST_RETURN": ("accounting", (r"gstr[\s-]?\d[a-z]?", r"gst\s+return"), (r"gstin", r"tax\s+period"), ()),
    "BANK_STATEMENT": ("accounting", (r"(?:bank|account)\s+statement", r"statement\s+of\s+account"),
                       (r"withdrawal|debit", r"deposit|credit", r"balance", r"ifsc|branch"), (r"withdrawal|debit", r"balance")),
    "CHEQUE": ("accounting", (r"cancel+ed\s+cheque", r"\bpay\b.{0,60}\bor\s+bearer\b"),
               (r"a/?c\s+payee", r"\bifsc\b", r"\bmicr\b", r"\bor\s+bearer\b", r"\d{6}[\s:\"]+\d{9}"), ()),
    "BANK_MANDATE_FORM": ("accounting", (r"mandate\s+form", r"bank\s+(?:account\s+)?details\s+form",
                                         r"electronic\s+(?:fund\s+)?transfer"),
                          (r"\bifsc\b", r"account\s+(?:no|number)", r"branch", r"micr"), ()),
    "LOAN_SANCTION_LETTER": ("accounting", (r"letter\s+of\s+sanction", r"sanction\s+letter"),
                             (r"sanction(?:ed)?\s+(?:limit|amount|date)", r"cash\s+credit|term\s+loan|\bcc\s+limit",
                              r"hypothecation", r"branch"), ()),
    "GST_REGISTRATION_CERTIFICATE": ("accounting", (r"form\s+gst\s+reg[\s-]*06", r"registration\s+certificate"),
                                     (r"gstin|registration\s+number", r"legal\s+name", r"principal\s+place"), ()),
    "FIXED_ASSET_REGISTER": ("accounting", (r"fixed\s+asset\s+register", r"asset\s+register"),
                             (r"date\s+of\s+(?:purchase|acquisition|capitalisation)", r"depreciation", r"wdv|written\s+down"),
                             (r"asset", r"cost|wdv")),
    # ── engineering ──
    "OEM_REPORT": ("engineering", (r"oem\s+report", r"manufacturer'?s?\s+report", r"field\s+service\s+report"),
                   (r"serial\s+(?:no|number)", r"model", r"fault|failure"), ()),
    "RCA_REPORT": ("engineering", (r"root\s+cause\s+analysis",), (r"root\s+cause", r"failure", r"corrective"), ()),
    "SERVICE_REPORT": ("engineering", (r"service\s+report", r"job\s+sheet", r"service\s+call\s+report"),
                       (r"engineer", r"complaint|fault", r"action\s+taken"), ()),
    "MAINTENANCE_LOG": ("engineering", (r"maintenance\s+(?:log|record|register|schedule)", r"\bpm\s+checklist"),
                        (r"maintenance", r"checked|inspected"), ()),
    "BREAKDOWN_REPORT": ("engineering", (r"breakdown\s+report", r"failure\s+report", r"incident\s+report"),
                         (r"breakdown|failure", r"tripped|stopped"), ()),
    "REPAIR_ESTIMATE": ("engineering", (r"repair\s+estimate", r"estimate\s+(?:for|of)\s+repair", r"repair\s+quotation"),
                        (r"repair", r"labour|labor", r"estimate"), ()),
    "REPLACEMENT_QUOTATION": ("engineering", (r"replacement\s+quotation", r"quotation\s+for\s+replacement"),
                              (r"replacement",), ()),
    "BOM": ("engineering", (r"bill\s+of\s+materials?",), (r"part\s+(?:no|number)",), (r"part",)),
    "CALIBRATION_REPORT": ("engineering", (r"calibration\s+(?:report|certificate)",), (r"calibrat", r"tolerance"), ()),
    # ── operational ──
    "SCADA": ("operational", (r"\bscada\b",), (r"timestamp|date\s*time", r"alarm", r"active\s+power|kw\b"),
              (r"timestamp|date\s*time|time", r"power|kw|mw|status|alarm")),
    "DCS": ("operational", (r"\bdcs\b", r"distributed\s+control"), (r"tag", r"alarm"), ()),
    "RELAY_LOG": ("operational", (r"relay\s+(?:log|event|record)", r"disturbance\s+record"), (r"relay", r"trip"), ()),
    "EVENT_LOG": ("operational", (r"event\s+log", r"alarm\s+log", r"event\s+list"),
                  (r"event", r"alarm"), (r"event|alarm", r"time")),
    "DGR": ("operational", (r"daily\s+generation\s+report",), (r"generation", r"kwh|mwh"), ()),
    "GENERATION_REPORT": ("operational", (r"generation\s+report", r"energy\s+generation"),
                          (r"kwh|mwh", r"irradiation|wind\s+speed|plf|performance\s+ratio"), ()),
    "PRODUCTION_REPORT": ("operational", (r"production\s+report", r"daily\s+production"), (r"production", r"shift"), ()),
    "ELECTRICITY_BILL": ("operational", (r"electricity\s+bill", r"energy\s+bill", r"power\s+bill",
                                         r"(?:bill|invoice)\s+(?:of\s+supply\s+)?for\s+(?:electricity|energy|power)"),
                         (r"units?\s+consumed|kwh", r"(?:sanctioned|contract)\s+(?:load|demand)",
                          r"meter\s+(?:no|number)", r"billing\s+period", r"consumer\s+(?:no|id|name|a/c)",
                          r"bill\s+basis|meter\s+reading"), ()),
    "METER_DATA": ("operational", (r"meter\s+(?:reading|data)", r"energy\s+meter"), (r"kwh", r"meter"), ()),
    "DOWNTIME_REPORT": ("operational", (r"downtime\s+report", r"outage\s+report"), (r"downtime|outage", r"hours"), ()),
    # ── authorities ──
    "FIR": ("authority", (r"first\s+information\s+report", r"^\W*f\.?\s?i\.?\s?r\.?\W*$"),
            (r"police\s+station", r"u/s|under\s+section", r"complainant"), ()),
    "GD": ("authority", (r"general\s+diary",), (r"police\s+station", r"\bg\.?d\.?\s+(?:no|entry)"), ()),
    "DD": ("authority", (r"daily\s+diary(?!\s+report)",), (r"police", r"\bd\.?d\.?\s+(?:no|entry)"), ()),
    "DDR": ("authority", (r"daily\s+diary\s+report", r"\bddr\b"), (r"police",), ()),
    "NCR": ("authority", (r"non[\s-]cognizable\s+report", r"\bn\.?c\.?r\.?\b"), (r"police",), ()),
    "PANCHNAMA": ("authority", (r"pan?ch(?:a)?nam(?:a|e)", r"पंचनामा",
                                r"પંચનામું"),
                  (r"panch|पंच|પંચ", r"witness|साक्षी"), ()),
    "POLICE_REPORT": ("authority", (r"police\s+report",),
                      (r"police\s+station", r"investigat"), ()),
    "POLICE_INTIMATION": ("authority", (r"(?:intimation|information)\s+to\s+(?:the\s+)?police",
                                        r"to\s*,?\s*the\s+(?:sho|station\s+house\s+officer)"),
                          (r"police\s+station",), ()),
    "FIRE_BRIGADE_REPORT": ("authority", (r"fire\s+(?:brigade|service|department)\s+report", r"fire\s+report",
                                          r"fire\s+incident\s+report"),
                            (r"fire\s+(?:station|officer|tender)", r"call\s+received"), ()),
    "FIRE_BRIGADE_ATTENDANCE": ("authority", (r"fire\s+(?:brigade\s+)?attendance\s+certificate",
                                              r"certificate\s+of\s+(?:fire\s+)?attendance"),
                                (r"fire\s+(?:station|officer|tender)",), ()),
    "LOCAL_AUTHORITY_RECORD": ("authority", (r"(?:tehsildar|municipal|panchayat|collector)\s+(?:report|certificate)",),
                               (r"tehsil|municipal|panchayat",), ()),
    # ── visual ──
    "SCREENSHOT": ("visual", (r"screenshot",), (), ()),
}

# visual classes come from the image route, never from text alone
VISUAL_CLASSES = ("SURVEY_PHOTOGRAPH", "DAMAGE_PHOTOGRAPH", "NAMEPLATE_PHOTOGRAPH", "SCREENSHOT",
                  "DRONE_PHOTOGRAPH")
CATEGORY = {c: v[0] for c, v in TAXONOMY.items()}
CATEGORY.update({c: "visual" for c in VISUAL_CLASSES})
ALL_CLASSES = tuple(sorted(CATEGORY))
INVOICE_CLASSES = ("TAX_INVOICE", "PROFORMA_INVOICE", "CREDIT_NOTE", "DEBIT_NOTE")
# DOCINT-P1: commercial documents printed with an item table (a repair / replacement quotation, an
# estimate) are read by the SAME item parser; their classification logic stays theirs.
ITEMISED_CLASSES = INVOICE_CLASSES + ("QUOTATION", "REPAIR_ESTIMATE", "REPLACEMENT_QUOTATION")

# a heading listed / requested, not printed as the document's own title
_LISTING = re.compile(r"(?:copy\s+of|copies\s+of|enclos\w*|attach\w*|submit\w*|furnish\w*|provide|required|"
                      r"pending|awaited|request\w*|along\s+with|as\s+per|vide|against|ref\w*\.?|reference)\s*"
                      r"(?:the\s+|your\s+|our\s+|a\s+)?[\w\s/&,.-]{0,25}$", re.I)
_HEAD_LINES = 20
_MARKUP = re.compile(r"<[^>]+>")
_MIN_SCORE = 6.0          # below: UNRESOLVED
CLASSIFICATION_VERSION = "docint-classification-1.1"
_MARGIN = 1.35            # top / runner-up below this: REQUIRES_REVIEW

_COMPILED = {c: (tuple(re.compile(p, re.I) for p in t), tuple(re.compile(p, re.I) for p in b),
                 tuple(re.compile(p, re.I) for p in h)) for c, (_, t, b, h) in TAXONOMY.items()}


def _title_hits(pats, head_lines: List[str], max_words=16, merged_headers=(), first_other=999) -> List[str]:
    hits = []
    for i, line in enumerate(head_lines):
        merged = re.sub(r"\s+", " ", line.strip(" |")) in merged_headers and i + 1 < first_other
        if merged:
            line = line.strip(" |")
        for p in pats:
            m = p.search(line)
            # A heading is a short label, not a sentence containing a type name.
            prefix = line[:m.start()].strip(" \t:*#-—()[]") if m else ""
            suffix = line[m.end():].strip(" \t:*#-—()[]") if m else ""
            qualifiers = r"(?i)(?:(?:original|duplicate|triplicate|copy)(?:\s+(?:copy|for|recipient|transporter|supplier|buyer|customer|seller))*|(?:recipient|supplier|customer|transporter|buyer|seller)\s+copy|cum\s+delivery\s+challan)"
            qualifier = re.fullmatch(qualifiers, suffix)
            prefix_qualifier = re.fullmatch(qualifiers, prefix)
            # A short sentence starting with 'Tax invoice' is still a sentence.
            # Only a complete heading or a conventional copy qualifier establishes
            # own-document identity; identifiers and narrative suffixes do not.
            layout_header = merged and bool(prefix) and not prefix_qualifier
            if layout_header and re.match(r"(?i)^(?:we|our|your|i|they|dear|subject|complaint|dispute)\b", prefix):
                layout_header = False
            heading = max_words is None or ((not prefix or bool(prefix_qualifier) or layout_header) and (not suffix or bool(qualifier)))
            if m and heading and not _LISTING.search(line[:m.start()]):
                hits.append(("layout_title[%d]:%s" if layout_header else "title[%d]:%s") % (i + 1, m.group(0).strip()))
                break
    return hits


def classify(text: str, table_headers: Iterable[Iterable[str]] = (), filename: str = "",
             modality: str = "text") -> Classification:
    """Classification from content. `table_headers`: header rows of the document's
    extracted tables. `modality='image'` with no readable text is a visual document whose
    kind (survey / damage / nameplate ...) is a later IMGINT decision -> UNRESOLVED visual."""
    text = str(text or "")
    merged_headers = set()
    for cell in re.finditer(r"(?is)<t[dh]\b([^>]*)>(.*?)</t[dh]>", text):
        span = re.search(r"(?i)colspan\s*=\s*['\"]?(\d+)", cell.group(1))
        if span and int(span.group(1)) >= 2:
            first = re.split(r"(?i)<br\s*/?>|</(?:p|div)\s*>", cell.group(2))[0]
            merged_headers.add(re.sub(r"\s+", " ", html.unescape(_MARKUP.sub(" ", first))).strip())
    text = re.sub(r"(?i)<br\s*/?>|</(?:h[1-6]|p|div|tr|table)\s*>", "\n", text)
    text = html.unescape(_MARKUP.sub(" ", text))
    head = [ln.strip().lstrip("#*> ").strip() for ln in text.splitlines() if ln.strip(" #*>")][:_HEAD_LINES]
    invoice_head = [ln.strip().lstrip("#* ").strip() for ln in text.splitlines() if ln.strip(" #*>")][:_HEAD_LINES]
    headers = [" ".join(str(c) for c in h).lower() for h in table_headers]
    other = [i+1 for i,line in enumerate(invoice_head) if re.fullmatch(r"(?i)complaint|correspondence", line)
             or any(p.fullmatch(line) for c,(patterns,_,_) in _COMPILED.items() if c not in INVOICE_CLASSES for p in patterns)]
    if modality == "image" and len(text.strip()) < 40:
        return Classification(primary=UNRESOLVED, category="visual", confidence=0.0, status=UNRESOLVED,
                              basis=["image with no readable text: visual class decided by image analysis (IMGINT)"],
                              review_required=True, filename_hint=filename)
    scores: Dict[str, float] = {}
    basis: Dict[str, List[str]] = {}
    for cls, (tpats, bpats, hpats) in _COMPILED.items():
        b: List[str] = []
        strong_structure = (sum(bool(p.search(text)) for p in bpats) >= 3 and
                            sum(any(p.search(h) for h in headers) for p in hpats) >= 2)
        th = _title_hits(tpats, invoice_head if cls in INVOICE_CLASSES else head, 7 if cls in INVOICE_CLASSES else None,
                         merged_headers if cls in INVOICE_CLASSES and strong_structure else (), min(other,default=999))
        s = 8.0 * min(len(th), 1) + (1.0 if len(th) > 1 else 0.0)
        b += th[:2]
        if not th:   # a heading phrase deeper in the text is weak evidence
            for p in tpats:
                m = p.search(text)
                if m and not _LISTING.search(text[max(0, m.start() - 40):m.start()]):
                    s += 2.0
                    b.append("body_title:%s" % m.group(0).strip())
                    break
        for p in bpats:
            m = p.search(text)
            if m:
                s += 1.0
                b.append("signal:%s" % m.group(0).strip()[:30])
        for p in hpats:
            if any(p.search(h) for h in headers):
                s += 1.5
                b.append("table_header:%s" % p.pattern[:30])
        # Narrative body mentions alone never establish invoice identity.
        if cls in INVOICE_CLASSES and not th:
            # Quoted invoice details/tables inside correspondence still describe
            # another document. Without an own heading, identity needs review.
            s = min(s, 3.0)
        if s > 0:
            scores[cls], basis[cls] = s, b
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    alts = [dict(classification=c, score=round(v, 2), category=CATEGORY[c]) for c, v in ranked[:5]]
    if not ranked or ranked[0][1] < _MIN_SCORE:
        return Classification(primary=UNRESOLVED, category="unknown", confidence=0.0, status=UNRESOLVED,
                              alternatives=alts, basis=(basis.get(ranked[0][0], []) if ranked else [])
                              + ["no class reached the minimum evidence score"],
                              review_required=True, filename_hint=filename)
    top, ts = ranked[0]
    # A utility bill's explicit identity takes precedence over generic bill/tax
    # terminology. It is not an invoice-analysis secondary classification.
    if any(b.startswith("title[") for b in basis.get("ELECTRICITY_BILL", [])):
        top, ts = "ELECTRICITY_BILL", scores["ELECTRICITY_BILL"]
        ranked = [(top, ts)] + [(k, v) for k, v in ranked if k != top]
        alts = [dict(classification=c, score=round(v, 2), category=CATEGORY[c]) for c, v in ranked[:5]]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    conf = round(ts / (ts + second), 3) if second else round(min(1.0, ts / 12.0) * 0.5 + 0.5, 3)
    review = bool(second) and ts / second < _MARGIN
    review = review or any(b.startswith("layout_title[") for b in basis[top])
    return Classification(primary=top, category=CATEGORY[top], confidence=conf,
                          status="REQUIRES_REVIEW" if review else "CLASSIFIED",
                          alternatives=alts[1:], basis=basis[top], review_required=review,
                          filename_hint=filename)
