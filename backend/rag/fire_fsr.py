"""Bajaj General Fire FSR -- the Cyclone-Arnab.docx format (department Fire, report type FSR,
sub-type 'Bajaj General'). The deterministic core: zero AI, pure over the report data.

  bank_evidence      every bank reading the active documents print, by CONTENT, read through the
                     OCR markup flattener (a label and its value in two table cells are one run):
                     labelled ACCOUNT numbers (a cheque leaf, a bank mandate form, a bank
                     certificate / statement, a loan sanction / renewal document, any record),
                     exact digit strings -- a cheque number, MICR, IFSC or customer id is never an
                     account; credit FACILITY limits (cash credit / overdraft / term loan ...) of a
                     bank document; the policy's FINANCIER entries (bank, branch, loan account) --
                     a policy is read for those alone. Stored by doc_repo on every Fire build.
  bank_choice        the account this claim's report prints: one account on record, or the one
                     whose holder is the insured; anything else is a conflict for the surveyor. Its
                     bank name / branch / holder come from EVERY document printing that number.
  loan_limit         the CC limit / loan amount: the facility limit the bank documents print for
                     the selected account (one figure per facility, else the surveyor's).
  hypothecation      '<Bank>, <Branch>; loan A/c <account>': the policy's own financier entry, else
                     the selected account's credit facility.
  loss_address       the case record's place of loss, COMPLETED by a claim document's fuller
                     reading of the same place; a different place is never printed over it.
  pin_code           the place of loss's own PIN, else the policy risk location's when that
                     location is the same premises; else the surveyor's.
  si_table           the policy's section-wise schedule (every scheduled category, hierarchy kept,
                     sub-limits never added) and its total -- the policy's own printed total first.
  damage_remarks     the 'If any Remark' column: each affected item's recorded condition joined to
                     the ONE scheduled category it belongs to (a preliminary mapping, never a
                     coverage decision); an item fitting no single category is named, never forced.
  insurer_check      the policy's insurer as the case record and the policy documents read it,
                     against the insurer this format prints: another insurer is a CRITICAL
                     conflict; a FINAL issue waits for an AFFIRMATIVE, documented confirmation that
                     the insurer IS this format's (insurer_release_blockers) -- acknowledging the
                     conflict as unresolved never issues this format for another insurer's policy.
  document_kind      each document's enclosure kind by its CONTENT (its own title, the repository's
                     classification and source roles, the bank reading's kind) -- never its name.
  enclosure_entries  the Enclosures Documents: one professional name per kind of document this
                     report RELIED upon (the provenance of what it prints), copies once, the source
                     files linked internally; a document only processed is named to the surveyor.
  enclosure_merge    an enclosure list the surveyor edited prints as typed; a suggestion relied upon
                     since the edit is added and named, one they removed never comes back.
  release_blockers   what a FINAL issue still waits for: every red slot the report prints and the
                     surveyor's assessment conclusion. The AKG stamp artwork is part of the
                     standard presentation and prints on EVERY issue, draft or FINAL (`seal`); it
                     never changes the release state and never approves an open entry.
  compose            the ONE model both renderers print (fire_fsr_render) and the Builder shows.

Policy evidence (Policy Engine v1's structured read), the damaged property (the affected-items
rows) and the surveyor's manual assessment stay separate; this module only joins them for
presentation and never writes into a policy fact."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ── The profile ──────────────────────────────────────────────────────────────
TEMPLATE_ID = "Bajaj General"
TEMPLATE_LABEL = "Bajaj General (Cyclone-Arnab format)"
VERSION = "bfsr3"                                   # bfsr3: the template's standard wording, bank / loan readings
MODEL_KEY = "fire_fsr"
INSURER = "Bajaj General Insurance Limited"         # this template only; never an API / policy value
USER_FILL = "{User Need to Fill It}"
CLOSING = "This report is issued subject to Policy terms & conditions."
SIGNATORY_FIRM = "For: AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT. LTD."
# The template's standard wording (the surveyors' own, 2026-11-03). Printed as DERIVED rows: untouched
# a row follows the facts its variables read, edited it prints as typed.
CONTACT_PERSON = "Akg Surveyors"
CONTACT_NUMBER = "011-26190298"
SURVEYOR_NAME = "Akg Surveyors"
CAUSE_TEXT = "Flood due to Cyclone Arnab."
LIABILITY_TEXT = ("The loss is reported to be due to {cause} at the insured risk premises{period}. Liability "
                  "and quantum remain subject to verification of covered peril, stock records, policy "
                  "conditions, sum insured, salvage and applicable excess of {excess}.")
DEAD_STOCK_TEXT = ("Considering the nature of the items and possibility of non-moving/slow-moving stock, a "
                   "deduction of {pct} has been considered. This is a standard allowance made to reflect stock "
                   "that may not have immediate marketability.")
DEAD_STOCK_NA = "Not applicable."
# The surveyor's preferred Remark on Overall Survey, two paragraphs. Each conclusion prints only once
# its fact is ESTABLISHED by the surveyor's own record (overall_remark): coverage / admissibility (the
# coverage confirmation + its documented basis), the Net Adjusted Loss (the surveyor's figure), the
# assessment shared and the insured's consent (the mail's date, not after the report's, and the
# consent recorded as received). Otherwise the sentence is the surveyor's red slot.
REMARK_P1_INTRO = ("Based on our physical inspection, verification of the documents and information submitted "
                   "by the Insured, ")
REMARK_P1_COVERED = ("the cause of loss is {cause} which is found covered under the scope of subject policy. The "
                     "cause of loss is found to be covered under the terms and conditions of the policy, and "
                     "hence, the claim is admissible.")
REMARK_P1_OPEN = ("the cause of loss is reported to be {cause}. Coverage of the loss under the terms and "
                  "conditions of the policy and the admissibility of the claim: {fill}")
REMARK_P2_NET = ("Accordingly, after applying all necessary adjustments and deductions as detailed in the "
                 "report, the Net Adjusted Loss assessed by us is Rs. {net}.")
REMARK_P2_SHARED = " The same is shared with the insured via mail on {date}"
REMARK_P2_CONSENT = " and insured has given their consent on same."
REMARK_P2_AWAITED = " and the insured's consent on the same is awaited."
REMARK_P2_CONSENT_OPEN = " and the insured's consent on the same: {fill}"
REMARK_P2_UNSHARED = " Sharing of the assessment with the insured and the insured's consent: {fill}"
# the surveyor's coverage / consent records (MANUAL_KEYS; Builder radios)
COVERAGE_KEY, COVERAGE_BASIS_KEY = "bfsr_coverage_confirmed", "bfsr_coverage_basis"
SHARED_DATE_KEY, CONSENT_KEY = "bfsr_assessment_shared_date", "bfsr_insured_consent"
DEAD_STOCK_PCT_KEY = "bfsr_dead_stock_pct"
# Circumstances of Loss opens with the recorded water height (repo_narrative: the FSR prompt asks for
# it; with_water_opening guarantees it from the grounded water reading)
WATER_OPENING = "It was reported that the water level in and around the premises reached approximately"
IST = timezone(timedelta(hours=5, minutes=30))      # India has no DST: a fixed offset is exact
BANK_EVIDENCE_KEY = "_fsr_bank_evidence"            # repo level (doc_repo)
BANK_CANDIDATES_KEY = "_fsr_bank_candidates"        # fields (read time, server-derived)
NOTE_TAG = "FSR_"
# the conflict an insurer other than this format's leaves open (evidence_reconcile: FACT_CONFLICT is
# CRITICAL -- a FINAL issue waits for the surveyor's attributed confirmation)
INSURER_CONFLICT_TAG = "FACT_CONFLICT: insurer (report format"

# Narrative sections (repo_narrative, generated for THIS report type only). The three evidence-led
# prose sections reuse the Fire narrative keys (their guard / evidence package / audit), written by
# the FSR's own prompts into the FSR's own asset; the statement is transcribed (never printed) so its
# facts reach Circumstances only attributed.
NATURE_OF_BUSINESS_KEY = "fsr_nature_of_business"
WATER_KEY = "fsr_water_level"
WATER_FACTS_KEY = "fsr_water_level_facts"
NARRATIVE_KEYS = ("fire_circumstances", "fire_nature_extent", "fire_semantic",
                  "fire_eyewitness", "fire_statement", NATURE_OF_BUSINESS_KEY, WATER_KEY, WATER_FACTS_KEY)
# The model-written prose the FSR prints, in the guard's order -- the print order is the template's.
# (Its Cause of Loss is the template's standard sentence: no model call writes it.)
PROSE_KEYS = (NATURE_OF_BUSINESS_KEY, "fire_circumstances", "fire_nature_extent", WATER_KEY)

# Builder keys composed from the facts or the template's standard wording: an untouched value
# follows the facts (the `_fire_seed` fingerprint), an edited one prints as typed.
DERIVED_KEYS = ("bfsr_appointment_date", "bfsr_contact_person", "bfsr_contact_number",
                "bfsr_bank_name", "bfsr_bank_account_no", "bfsr_bank_branch", "bfsr_cc_limit",
                "bfsr_loss_address", "bfsr_pin_code", "bfsr_risk_location", "bfsr_occupancy",
                "bfsr_si_rows", "bfsr_si_total", "bfsr_cause", "bfsr_liability_comment", "bfsr_dead_stock",
                "bfsr_hypothecation_clause", "bfsr_overall_remark", "bfsr_surveyor_name",
                "bfsr_voucher_print", "bfsr_voucher_claim_no", "bfsr_voucher_policy_no", "bfsr_voucher_loss_date",
                # the documents relied upon (an edited list keeps the surveyor's lines: enclosure_merge)
                "bfsr_enclosures")
# The surveyor's own fields (the template's manual part): never derived, never AI.
MANUAL_KEYS = ("bfsr_report_received_date", "bfsr_salvage", "bfsr_var_rows", "bfsr_var_total",
               "bfsr_var_total_remark", "bfsr_adequacy_var", "bfsr_adequacy_si",
               "bfsr_adequacy_under_rs", "bfsr_adequacy_under_pct",
               "bfsr_endorsements", "bfsr_adjustment_headers", "bfsr_adjustment_rows",
               "bfsr_net_adjusted_loss", "bfsr_net_adjusted_other",
               "bfsr_voucher_amount", "bfsr_voucher_loss",
               # the surveyor's records the standard wording's conclusions rest on (overall_remark,
               # dead_stock): never derived, never from the policy excess
               DEAD_STOCK_PCT_KEY, COVERAGE_KEY, COVERAGE_BASIS_KEY, SHARED_DATE_KEY, CONSENT_KEY)
# Builder tables (JSON lists of row dicts): never run through text formatting
TABLE_KEYS = ("bfsr_si_rows", "bfsr_var_rows", "bfsr_adjustment_rows", "bfsr_adjustment_headers")
VAR_COLS = ("description", "amount", "remark")
ADJ_COLS = ("c1", "c2", "c3", "assessment", "c5", "remark")
# The template's assessment headings. Its fifth heading ('XYZ') is the template's sample text:
# it starts blank and is the surveyor's to name.
ADJ_HEADERS = ("Description", "Description", "Description", "Assessment - Rs", "", "Remark")
VAR_MIN_ROWS, ADJ_MIN_ROWS, ENCLOSURE_MIN = 6, 10, 6     # the template's blank rows


def issue_date(now: Optional[datetime] = None) -> str:
    """The report's issue date, dd-mm-yyyy, in India (Asia/Kolkata) -- set at generation and
    stored in the model, so a saved revision keeps its own date."""
    return (now or datetime.now(IST)).astimezone(IST).strftime("%d-%m-%Y")


def is_fire_fsr(department: Any, report_type: Any) -> bool:
    return (str(department or "").strip().lower() == "fire"
            and str(report_type or "").strip().upper() == "FSR")


def _s(v: Any) -> str:
    return re.sub(r"[ \t]+", " ", str(v if v is not None else "")).strip()


def _jl(v: Any) -> List[Any]:
    if isinstance(v, list):
        return v
    try:
        x = json.loads(v or "[]")
    except (TypeError, ValueError):
        return []
    return x if isinstance(x, list) else []


def _jd(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        x = json.loads(v or "{}")
    except (TypeError, ValueError):
        return {}
    return x if isinstance(x, dict) else {}


def _note(code: str, text: str) -> str:
    """One '; '-free surveyor note (CLAUDE.md 5.4: one tagged line per note)."""
    return "%s%s: %s" % (NOTE_TAG, code, re.sub(r"\s+", " ", str(text)).replace(";", ","))


# Bank-name acronyms kept as printed when a shouting name is title-cased (reference vocabulary)
_BANK_KEEP = ("ICICI", "IDBI", "SBI", "UCO", "IDFC", "HSBC", "DBS", "RBL", "AU", "DCB", "CSB", "KVB", "TMB",
              "IOB", "PNB", "HDFC", "TJSB", "SVC", "NKGSB", "J&K")


def _title(v: Any, keep: Sequence[str] = ()) -> str:
    """A SHOUTING name / place in natural title case ('NEW DELHI' -> 'New Delhi'); Roman numerals,
    'NH-48', PINs, identifiers and protected acronyms kept; mixed case left exactly as written."""
    from backend.rag.report_text import smart_title
    return smart_title(_s(v), keep=tuple(keep))


def _addr(v: Any) -> str:
    """One-line address as printed: natural title case of a shouting address, a capital on each
    all-lower-case word of an address written mostly in lower case ('baunsa road' -> 'Baunsa Road';
    a word already carrying a capital is kept), separator-only segments and doubled gaps removed --
    never a word, a figure or a separator inside a name."""
    from backend.rag.report_text import clean_address, smart_title
    s = smart_title(str(v or "").strip())
    words = re.findall(r"[A-Za-z]+", s)
    if words and sum(w.islower() for w in words) >= 0.6 * len(words):
        s = re.sub(r"\b[a-z]+\b", lambda m: m.group(0) if m.group(0) in ("and", "of", "the") else
                   m.group(0).capitalize(), s)
    s = clean_address(s).replace("\n", ", ")
    s = re.sub(r"\s*,[\s,.]*", ", ", s)
    return re.sub(r"\s{2,}", " ", s).strip().rstrip(".,")


# ═════════════════════════════════════════════════════════════════════════════
# BANK DETAILS -- by content, labelled account numbers only, exact digit strings
# ═════════════════════════════════════════════════════════════════════════════
def _flat(text: Any) -> str:
    """OCR table markup (HTML / markdown) as 'label: value' lines: every bank rule reads THIS, never
    the raw markup -- a label and its value in two table cells (or split by a <br/>) are one run."""
    from backend.rag.report_prefetch import _flatten_markup
    return _flatten_markup(str(text or ""))


_ACCT_LABEL_RE = re.compile(
    r"(?:\b(?:S\.?\s?B\.?|C\.?\s?A\.?|C\.?\s?C\.?|O\.?\s?D\.?|Savings|Current|Cash\s+Credit|Overdraft|Loan)\s+)?"
    r"(?:\bA\s*/\s*C\b|\bA/c\b|\bAcc(?:oun)?t\b\.?|\bAcct\b\.?|\bA\.?\s?C\.?(?=\s*No\b))"
    r"(?:\s*(?:No|Number|Num|#)\b\.?)?"
    r"(?:\s*\([^()\n]{0,60}\))?"                          # '(as appearing in the cheque book)'
    r"[\s:.\-–!]*(?:is\s+)?(?=\d)", re.I)
_IFSC_LABEL_RE = re.compile(r"\bIFS\s*C?\b(?:\s*Code)?(?:\s*No\.?)?[\s:.\-–]*([A-Z]{4}[0O][A-Z0-9]{6})\b", re.I)
_IFSC_BARE_RE = re.compile(r"\b([A-Z]{4}0[A-Z0-9]{6})\b")
_CHEQUE_NO_RE = re.compile(r"\b(?:Cheque|Chq|Check)\.?\s*(?:No|Number)\b\.?[\s:.\-–]*(\d{6,10})\b", re.I)
_MICR_RE = re.compile(r"\bMICR\b(?:\s*Code)?(?:\s*No\.?)?[\s:.\-–]*(\d{9})\b", re.I)
_MICR_BAND_RE = re.compile(r"[⑈\"'|]\s*(\d{6})\s*[⑈\"'|]\s*(\d{9})\s*[⑆:;]")
_HOLDER_RE = re.compile(
    r"\b(?:A/?c\.?\s*Holder(?:'?s)?(?:\s*Name)?|Account\s*Holder(?:'?s)?(?:\s*Name)?|"
    r"Name\s+of\s+(?:the\s+)?(?:Account\s*Holder|A/?c\s*Holder|Account)|Account\s*Name|A/?c\s*Name)"
    r"(?:[\s:.\-–]*\([^()\n]{0,40}\))?"                   # '(As per Bank Account)'
    r"[\s:.\-–]+([A-Za-z][^\n|]{2,80})", re.I)
_CHEQUE_FOR_RE = re.compile(r"(?im)^\s*For\s+((?:M/s\.?\s*)?[A-Za-z][^\n]{2,80}?)\s*$")
_CERT_HOLDER_RE = re.compile(
    r"\b(?:M/s\.?|Mr\.?|Ms\.?|Mrs\.?)\s*([A-Za-z][A-Za-z0-9&.,'\- ]{2,80}?)\s+(?:is|are|has|have)\s+"
    r"(?:been\s+)?(?:maintaining|having|holding|holds|maintains|maintained)\b", re.I)
# a branch LABEL ('Branch : X', 'Branch Name & Address :: X', '3: BRANCH: :: X') -- never 'Branch Tel No.',
# 'Branch IFSC Code', 'Branch Head'
_BRANCH_LABEL_RE = re.compile(
    r"(?im)\bBranch(?:[ \t]*(?:Name|Office|Address)(?:[ \t]*(?:&|and)[ \t]*(?:Address|Name))?)?"
    r"[ \t]*[:\-–][\s:\-–]*([^\n|]{2,80})")
# a letterhead line naming the branch ('QZPUR MAIN BRANCH')
_BRANCH_LINE_RE = re.compile(r"(?m)^[ \t#*]*([A-Z][A-Za-z.&'\- ]{1,40}?)[ \t]+(?:BRANCH|Branch)[ \t*:.]*$")
_BRANCH_SUFFIX_RE = re.compile(r"([A-Za-z0-9][A-Za-z0-9.,&'()\- ]{2,60}?)\s+Branch\b", re.I)
# a LABELLED bank name ('Bank Name :: X', 'Name of the Bank: X'); a bank signing / addressed ('For X Bank
# of India', 'TO : X BANK') -- the name in capitalised words, never a phrase of prose
_BANK_LABEL_RE = re.compile(r"(?im)\b(?:Bank(?:'?s)?[ \t]*Name|Name[ \t]+of[ \t]+(?:the[ \t]+)?Bank(?:er)?)\b"
                            r"[ \t]*[:\-–][\s:\-–]*([^\n]{2,100})")
_BANK_SIGN_RE = re.compile(r"(?:^|[\s:;,(])(?i:for|to)[ \t]*[:,]?[ \t]+((?:[A-Z][A-Za-z&.'\-]*[ \t]+){1,5}"
                           r"(?:Bank|BANK)\b(?:[ \t]+(?:of|OF)[ \t]+[A-Z][A-Za-z]+)?(?:[ \t]+(?:Ltd|LTD|Limited|LIMITED)\.?)?)",
                           re.M)
_CHEQUE_DOC_RE = re.compile(r"\bor\s+bearer\b|\bor\s+order\b|\bcancel+ed\s+cheque\b|"
                            r"\bcheque\b[^\n]{0,40}\bcancel+ed\b", re.I)
# a cheque LEAF as OCR reads it: its printed PAY ... RUPEES lines with a leaf's own marks
_LEAF_RE = re.compile(r"\bpay\b[\s\S]{0,300}?\brupees\b", re.I)
_LEAF_MARK_RE = re.compile(r"\bcheque\s*no\b|\bsign\s+above\b|\bCTS[\s-]*20\d\d\b|\bor\s+bearer\b|\bor\s+order\b", re.I)
_CANCELLED_RE = re.compile(r"\bcancel+ed\b", re.I)
_CERT_DOC_RE = re.compile(r"\bto\s+whom(?:so)?ever\s+it\s+may\s+concern\b|\bthis\s+is\s+to\s+certify\b|"
                          r"\bbank(?:er'?s)?\s+(?:certificate|confirmation|verification)\b|"
                          r"\baccount\s+(?:confirmation|verification)\b", re.I)
_STATEMENT_DOC_RE = re.compile(r"\bstatement\s+of\s+account\b|\baccount\s+statement\b|\bpass\s*book\b", re.I)
# the INSURED's own bank details in a claim document (a mandate / the claim form's bank section) --
# never an invoice's 'bank details for payment' (its supplier's account)
_MANDATE_DOC_RE = re.compile(r"\b(?:neft|rtgs|ecs|e-?payment)\s+(?:mandate|form)\b|"
                             r"\bbank\s+(?:account\s+)?details\s+of\s+(?:the\s+)?(?:insured|claimant)\b|"
                             r"\binsured'?s\s+bank\s+(?:account\s+)?details\b", re.I)
# a bank-details FORM: a labelled bank name beside the form's other bank labels (its instruction to
# attach a cancelled cheque never makes it a cheque)
_FORM_BANK_LABEL_RE = re.compile(r"\bbank(?:'?s)?\s*name\b|\bname\s+of\s+(?:the\s+)?bank\b", re.I)
_FORM_OTHER_LABEL_RE = re.compile(r"\bIFS\s*C\b|\baccount\s*type\b|\bMICR\b|\bbranch\s*(?:name|address)\b", re.I)
# a credit-facility document of the bank (a sanction / renewal letter, a loan application)
_LOAN_DOC_RE = re.compile(r"\bletter\s+of\s+sanction\b|\bsanction\s+letter\b|\bcredit\s+facilit\w*|"
                          r"\bsanctioned\s+limit\b|\bcash\s+credit\b|\bterm\s+loan\b|\bloan\s+account\b|"
                          r"\brenewal\s+of\s+(?:the\s+)?(?:\w+\s+)?credit\b", re.I)
_BANK_WORD_RE = re.compile(r"\bbank\b", re.I)
_BANK_GENERIC = {"account", "accounts", "details", "statement", "certificate", "confirmation", "mandate",
                 "transfer", "charges", "loan", "loans", "our", "your", "my", "his", "her", "their", "said",
                 "through", "from", "with", "to", "by", "in", "at", "for", "banker", "bankers", "banking",
                 "branch", "ifsc", "micr", "cheque", "neft", "rtgs", "name", "address", "holder", "pay",
                 "payee", "drawn", "on", "please", "kindly", "the said"}
# documentary authority for a bank reading (the user's priority order); a loan document is the bank's
# own letter; the policy's financier entry speaks only to an account it names
KIND_RANK = {"cancelled_cheque": 5, "bank_certificate": 4, "account_statement": 3, "loan_document": 3,
             "claim_bank_details": 2, "policy_financier": 2, "other_record": 1}
_POLICY_TYPES = ("POLICY", "ENDORSEMENT")
# a credit facility and its limit on one printed row: 'CASH CREDIT: 750000.0: ...', 'CC Limit (Rs.): 7,50,000',
# '1: Term Loan: 500000' -- the FIRST figure after the facility (the existing / sanctioned limit column)
_FACILITY_RE = re.compile(
    r"(?im)^[ \t]*(?:\d{1,2}[ \t]*[:.)][ \t]*)?"
    r"(?P<fac>cash[ \t]*credit(?:[ \t]*limit)?|c\.?[ \t]?c\.?[ \t]*limit|over[ \t]*draft(?:[ \t]*limit)?|"
    r"o\.?[ \t]?d\.?[ \t]*limit|term[ \t]*loan|working[ \t]*capital(?:[ \t]*(?:limit|loan))?|"
    r"(?:sanctioned|credit|loan)[ \t]*(?:limit|amount))\b"
    r"[^\n\d]{0,40}?[:\-–][ \t]*(?:rs\.?|inr|₹)?[ \t]*(?P<amt>\d[\d,]*(?:\.\d+)?)")
# the policy's FINANCIER entry: '<BANK> ( <branch> ) LOAN A/C-<acct>' / '<BANK> <PLACE> BRANCH LOAN A/C NO-<a> & <b>'
_FIN_RE = re.compile(
    r"(?P<bank>(?:[A-Z][A-Za-z&.'\-]*[ \t]+){0,5}?(?:BANK|Bank)\b(?:[ \t]+(?:OF|of)[ \t]+[A-Z][A-Za-z]+)?"
    r"(?:[ \t]+(?:LTD|Ltd|LIMITED|Limited)\.?)?)"
    r"[ \t]*(?:\([ \t]*(?P<br1>[^()\n]{2,60}?)[ \t]*\)|(?P<br2>(?:[A-Z][A-Za-z.'\-]*[ \t]+){1,4}?(?:BRANCH|Branch)\b))?"
    r"[ \t,:\-]*(?P<loan>(?:LOAN|Loan)[ \t]+)?(?:A[ \t]*/[ \t]*C|ACCOUNT|Account)\.?[ \t]*(?:NO\.?|No\.?|NUMBER|Number)?"
    r"[ \t]*[:.\-–]?[ \t]*(?P<acct>[A-Z0-9]{6,20}(?:\s*(?:&|,|AND|and)\s*[A-Z0-9]{6,20})*)")


def _account_at(text: str, pos: int) -> Tuple[str, str]:
    """(digits, raw) of the account number starting at `pos`: one run of 9-18 digits, groups of 2-6
    digits separated by single spaces / hyphens, or one digit per table cell ('0: 0: 6: 5: ...'),
    adding up to 9-18 digits. Leading zeroes are kept (a string, never a number); a partial reading
    is no number."""
    m = re.match(r"\d+", text[pos:])
    if not m:
        return "", ""
    first = m.group(0)
    if len(first) >= 9:
        return (first, first) if len(first) <= 18 else ("", "")
    if len(first) == 1:
        run = re.match(r"\d(?:[ \t]*[:|][ \t]*\d(?!\d)){8,17}", text[pos:])
        if run:
            digits = re.sub(r"\D", "", run.group(0))
            return (digits, run.group(0)) if 9 <= len(digits) <= 18 else ("", "")
        return "", ""
    raw, digits, j = first, first, pos + len(first)
    while len(digits) < 18:
        n = re.match(r"[ \-](\d{2,6})(?!\d)", text[j:])
        if not n or len(digits) + len(n.group(1)) > 18:
            break
        raw += n.group(0)
        digits += n.group(1)
        j += len(n.group(0))
    return (digits, raw) if 9 <= len(digits) <= 18 else ("", "")


def _clean_name(v: str) -> str:
    v = re.sub(r"\s+", " ", str(v or "")).strip(" .,:;-–|")
    v = re.sub(r"(?i)\b(?:authori[sz]ed\s+signator\w*|signature|signed)\b.*$", "", v).strip(" .,:;-")
    return v


def _bankish(name: str) -> bool:
    words = re.findall(r"[A-Za-z&.'()\-]+", name)
    return (bool(_BANK_WORD_RE.search(name) or re.search(r"(?i)co-?operative|credit\s+society", name))
            and 1 <= len(words) <= 8 and not re.search(r"\d", name))


def _bank_label(text: str) -> Tuple[str, str]:
    """(name, branch hint) of a LABELLED bank name: 'Bank Name :: Qzpur Bank, Station Road, Branch,
    Qzpur' -> ('Qzpur Bank', 'Station Road, Qzpur'). ('', '') when none."""
    for m in _BANK_LABEL_RE.finditer(str(text or "")):
        parts = [re.sub(r"\s+", " ", p).strip(" .:-–") for p in m.group(1).split(",")]
        parts = [p for p in parts if p]
        if parts and _bankish(parts[0]):
            rest = [re.sub(r"(?i)^\s*branch\s*$|\bbranch\b\s*$", "", p).strip(" .") for p in parts[1:]]
            return parts[0], ", ".join(p for p in rest if p)
    return "", ""


def _bank_name(text: str) -> str:
    """The bank NAME the text prints: a labelled one ('Bank Name :: X'), else the bank signing or
    addressed ('For Qzpur Bank of India', 'TO : X BANK'), else the first short phrase of words
    around 'Bank' ('State Bank of India', 'Qzpur Co-operative Bank Ltd.') -- never 'bank account /
    details / branch'."""
    lab = _bank_label(text)[0]
    if lab:
        return lab
    for m in _BANK_SIGN_RE.finditer(str(text or "")):
        nm = re.sub(r"\s+", " ", m.group(1)).strip()
        if _bankish(nm) and not ({w.lower() for w in re.findall(r"[A-Za-z]+", nm)} & (_BANK_GENERIC - {"of"})):
            return nm
    for line in str(text or "").split("\n"):
        for part in re.split(r"[,|;]", line):
            if not _BANK_WORD_RE.search(part) or re.search(r"\d", part):
                continue
            p = re.sub(r"\s+", " ", part).strip(" .:-–")
            p = re.sub(r"(?i)^(?:the\s+)", "", p)
            words = re.findall(r"[A-Za-z&.'()\-]+", p)
            low = [w.lower().strip(".()") for w in words]
            if not 2 <= len(words) <= 8 or len(p) > 60 or set(low) & _BANK_GENERIC - {"of"}:
                continue
            if re.search(r"(?i)\bbank\s*$", p) and len(words) < 2:
                continue
            if not re.match(r"^[A-Za-z&.'()\- ]+$", p):
                continue
            return p
    return ""


def _branch(text: str, bank: str, hint: str = "") -> str:
    """The branch the text prints: beside a label ('Branch : Sector 18, Noida', 'Branch Name & Address ::
    ...'), a letterhead line ('QZPUR MAIN BRANCH'), the rest of a labelled bank-name cell, or before
    the word Branch ('our Sector 18, Noida branch'). Never an IFSC / MICR / phone number."""
    t = str(text or "")
    m = _BRANCH_LABEL_RE.search(t)
    v, suffix = (m.group(1) if m else ""), False
    if not v:
        m = _BRANCH_LINE_RE.search(t)
        v, suffix = (m.group(1) if m else ""), bool(m)
    if not v and hint:
        v = hint
    if not v:
        m = _BRANCH_SUFFIX_RE.search(t)
        v, suffix = (m.group(1) if m else ""), bool(m)
        if bank and v.lower().startswith(bank.lower()):
            v = v[len(bank):]
        v = re.sub(r"(?i)^.*\b(?:our|your|the|with|at|of)\s+", "", v)
    v = re.split(r"(?i)\b(?:IFS\s*C|MICR|Ph(?:one)?|Tel|Mob(?:ile)?|E-?mail|Fax|A/?c|Account)\b", v)[0]
    v = re.sub(r"\s+", " ", v).strip(" .,:;-–")
    v = re.sub(r"\s*,[\s,]*", ", ", v)
    if suffix and v:
        v += " BRANCH" if v.isupper() else " Branch"          # the name as printed: '<place> Branch'
    return v if 2 < len(v) <= 70 and re.search(r"[A-Za-z]{3}", v) else ""


def _holder(text: str, kind: str) -> str:
    t = str(text or "")
    m = _HOLDER_RE.search(t)
    if m:
        return _clean_name(m.group(1).split("\n")[0])
    if kind == "cancelled_cheque":
        for m in _CHEQUE_FOR_RE.finditer(t):
            after = t[m.end():m.end() + 160]
            if re.search(r"(?i)authori[sz]ed\s+signator|proprietor|partner|director", after):
                return _clean_name(m.group(1))
    m = _CERT_HOLDER_RE.search(t)
    return _clean_name(m.group(1)) if m else ""


def _doc_kind(text: str) -> str:
    """A document's bank kind by its CONTENT (its flattened text): a bank-details form, a cheque (a
    cancelled cheque, or a cheque leaf as OCR reads it), a bank certificate, an account statement, a
    credit-facility document of the bank, a claim document's bank details, else another record."""
    t = _flat(text)
    has_bank = bool(_IFSC_BARE_RE.search(t.upper()) or _MICR_RE.search(t) or _bank_name(t))
    if _FORM_BANK_LABEL_RE.search(t) and _FORM_OTHER_LABEL_RE.search(t) and _ACCT_LABEL_RE.search(t):
        return "claim_bank_details"
    if (_CHEQUE_DOC_RE.search(t) or (_LEAF_RE.search(t) and (_LEAF_MARK_RE.search(t) or _ACCT_LABEL_RE.search(t)))
            or (_CANCELLED_RE.search(t) and has_bank and re.search(r"(?i)\bcheque\b|\bpay\b", t))):
        return "cancelled_cheque"
    if _CERT_DOC_RE.search(t) and has_bank:
        return "bank_certificate"
    if _STATEMENT_DOC_RE.search(t) and has_bank:
        return "account_statement"
    if _LOAN_DOC_RE.search(t) and (has_bank or _ACCT_LABEL_RE.search(t)):
        return "loan_document"
    if _MANDATE_DOC_RE.search(t):
        return "claim_bank_details"
    return "other_record"


def _facility_name(v: str) -> str:
    s = re.sub(r"[\s.]+", " ", str(v or "")).strip().lower()
    return ("Cash Credit" if s.startswith(("cash", "c c", "cc")) else "Overdraft" if s.startswith(("over", "o d", "od"))
            else "Term Loan" if s.startswith("term") else "Working Capital" if s.startswith("working") else "Loan")


def bank_evidence(pages: Dict[str, Sequence[Tuple[Any, str]]],
                  doc_types: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Every bank reading the case's documents print, each a dict with `reading`:
      account    {document, page, kind, account_number, account_raw, ifsc, bank_name, branch, holder,
                  cheque_number, micr, excerpt} -- one per labelled account number;
      facility   {document, page, kind, facility, limit, account_number (the document's own account),
                  bank_name, branch, excerpt} -- a credit facility's limit a bank document prints;
      financier  {document, page, kind 'policy_financier', bank_name, branch, accounts, loan, excerpt} --
                  the financier entry of a POLICY (a policy is read for these alone).
    Every page is read through the markup flattener; a document's kind is its CONTENT's (a file name
    is never evidence). Deterministic, idempotent, zero AI."""
    from backend.rag.doc_repo import looks_like_schedule
    out: List[Dict[str, Any]] = []
    for doc in sorted(pages or {}):
        pp = [(p, _flat(t)) for p, t in pages[doc] if str(t or "").strip()]
        whole = "\n".join(t for _, t in pp)
        if not whole.strip():
            continue
        if str((doc_types or {}).get(doc) or "").upper() in _POLICY_TYPES and looks_like_schedule(whole):
            for page, text in pp:
                for m in _FIN_RE.finditer(text):
                    accts = [a for a in re.split(r"\s*(?:&|,|\band\b)\s*", m.group("acct"), flags=re.I)
                             if sum(ch.isdigit() for ch in a) >= 4]
                    if accts and _bankish(_s(m.group("bank"))):
                        out.append({"reading": "financier", "document": doc, "page": page, "kind": "policy_financier",
                                    "account_number": "", "accounts": accts, "bank_name": _s(m.group("bank")),
                                    "branch": _s(m.group("br1") or m.group("br2")), "loan": bool(m.group("loan")),
                                    "excerpt": _s(m.group(0))})
            continue
        kind = _doc_kind(whole)
        bank, hint = _bank_name(whole), _bank_label(whole)[1]
        branch = _branch(whole, bank, hint)
        m = _IFSC_LABEL_RE.search(whole)
        ifsc = (m.group(1).upper()[:4] + "0" + m.group(1).upper()[5:]) if m else ""
        if not ifsc:
            m = _IFSC_BARE_RE.search(whole)
            ifsc = m.group(1) if m else ""
        cheque = (_CHEQUE_NO_RE.search(whole) or _MICR_BAND_RE.search(whole))
        micr = _MICR_RE.search(whole) or _MICR_BAND_RE.search(whole)
        holder = _holder(whole, kind)
        seen, first = set(), ""
        for page, text in pp:
            for lm in _ACCT_LABEL_RE.finditer(text):
                digits, raw = _account_at(text, lm.end())
                if not digits or digits in seen:
                    continue
                # never the cheque number, the MICR code or a figure the page prints as one
                if (cheque and digits == cheque.group(1)) or (micr and digits == micr.group(micr.lastindex)):
                    continue
                seen.add(digits)
                first = first or digits
                out.append({"reading": "account", "document": doc, "page": page, "kind": kind,
                            "account_number": digits, "account_raw": raw, "ifsc": ifsc, "bank_name": bank,
                            "branch": branch, "holder": holder, "cheque_number": cheque.group(1) if cheque else "",
                            "micr": micr.group(micr.lastindex) if micr else "",
                            "excerpt": re.sub(r"\s+", " ", text[max(0, lm.start() - 60):lm.end() + 40]).strip()})
        if kind == "other_record" and not bank:
            continue                 # a facility limit is a BANK document's: never a figure of another record
        for page, text in pp:
            for fm in _FACILITY_RE.finditer(text):
                try:
                    amt = int(float(fm.group("amt").replace(",", "")))
                except ValueError:
                    continue
                if amt < 1000:
                    continue
                out.append({"reading": "facility", "document": doc, "page": page, "kind": kind,
                            "facility": _facility_name(fm.group("fac")), "limit": str(amt), "account_number": first,
                            "bank_name": bank, "branch": branch, "excerpt": re.sub(r"\s+", " ", fm.group(0)).strip()})
    return out


def bank_evidence_of(repo: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The case's bank readings: the ones doc_repo stored from every active document's pages,
    else (a repo built before) the narrative bundle's claim documents. A read; deterministic."""
    got = (repo or {}).get(BANK_EVIDENCE_KEY)
    if isinstance(got, list):
        return got
    from backend.rag.narrative_guard import passages_from_bundle
    from backend.rag.repo_fill import _schedule_docs
    pages: Dict[str, List[Tuple[Any, str]]] = {}
    for d, p, t in passages_from_bundle(str((repo or {}).get("_cache_bundle") or ""), _schedule_docs(repo or {})):
        pages.setdefault(d, []).append((p, t))
    dt = {n: str((x or {}).get("doc_type") or "") for n, x in ((repo or {}).get("documents") or {}).items()
          if isinstance(x, dict)}
    return bank_evidence(pages, dt)


_PARTY_STOP = {"m", "s", "ms", "mr", "mrs", "pvt", "private", "ltd", "limited", "llp", "co", "company",
               "the", "and", "of", "india", "inc", "corp", "corporation", "firm"}


def _party_words(v: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", str(v or "").lower()) if w not in _PARTY_STOP and len(w) > 1}


def same_party(a: str, b: str) -> bool:
    """Two readings of one party's name: every distinctive word of the shorter in the longer,
    and at least one of them (legal form, 'M/s.' and punctuation aside) -- or the same letters
    with the words run together or split ('QZETA GEN STORE' / 'Qzetagen Store')."""
    wa, wb = _party_words(a), _party_words(b)
    if not wa or not wb:
        return False
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    run = lambda v: "".join(w for w in re.findall(r"[a-z0-9]+", str(v or "").lower()) if w not in _PARTY_STOP)
    return short <= long_ or run(a) == run(b)


def _accounts(cands: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [c for c in cands or [] if isinstance(c, dict) and c.get("reading", "account") == "account"
            and c.get("account_number")]


def bank_choice(cands: Iterable[Dict[str, Any]], insured: str = "") -> Dict[str, Any]:
    """{status: selected | conflict | none, selected: {...}, accounts: [...], notes: [...]}.
    A reading the report may print: a cancelled cheque, a bank certificate / statement, a loan
    document of the bank, a claim document's bank details, or any other record whose holder is the
    insured (an invoice's bank details are its supplier's). One account -> it; several -> the ONE
    whose holder is the insured; otherwise none is chosen and every account is named. Never the first
    document. The chosen account's bank name, branch, IFSC and holder are read from EVERY document
    printing that number (the most authoritative first), and from a policy financier entry naming it."""
    cands = [c for c in cands or [] if isinstance(c, dict)]
    accts = _accounts(cands)
    usable = [c for c in accts if KIND_RANK.get(c.get("kind"), 1) >= 2
              or (insured and same_party(c.get("holder"), insured))]
    by_acct: Dict[str, List[Dict[str, Any]]] = {}
    for c in sorted(usable, key=lambda c: -KIND_RANK.get(c.get("kind"), 1)):
        by_acct.setdefault(c["account_number"], []).append(c)
    notes: List[str] = []
    accounts = list(by_acct)
    if not accounts:
        return {"status": "none", "selected": {}, "accounts": [], "notes": notes}
    pick = accounts[0] if len(accounts) == 1 else None
    if pick is None and insured:
        mine = [a for a in accounts if any(same_party(c.get("holder"), insured) for c in by_acct[a])]
        if len(mine) == 1:
            pick = mine[0]
    describe = lambda a: "%s (%s)" % (a, ", ".join(sorted({"%s: %s" % (c["kind"].replace("_", " "), c["document"])
                                                          for c in by_acct[a]})))
    if pick is None:
        notes.append(_note("BANK_ACCOUNT_CONFLICT", "the documents print %d bank accounts - %s - none is "
                           "established as the insured's account for this claim: the surveyor selects one"
                           % (len(accounts), " / ".join(describe(a) for a in accounts))))
        return {"status": "conflict", "selected": {}, "accounts": accounts, "notes": notes}
    rows = sorted([c for c in accts if c["account_number"] == pick], key=lambda c: -KIND_RANK.get(c.get("kind"), 1))
    rows += [c for c in cands if c.get("reading") == "financier" and pick in (c.get("accounts") or [])]
    sel = {"account_number": pick, "account_raw": rows[0].get("account_raw") or pick,
           "document": rows[0]["document"], "page": rows[0].get("page"), "kind": rows[0]["kind"],
           "sources": {"account_number": rows[0]["document"]}}       # the document each printed value is read from
    for f in ("bank_name", "branch", "ifsc", "holder"):
        vals = [_s(c.get(f)) for c in rows if _s(c.get(f))]
        sel[f] = vals[0] if vals else ""
        if vals:
            sel["sources"][f] = next(c["document"] for c in rows if _s(c.get(f)))
        flat = list(dict.fromkeys(re.sub(r"[^a-z0-9]", "", v.lower()) for v in vals))
        if f in ("bank_name", "ifsc") and any(not (a in b or b in a) for a in flat for b in flat):
            notes.append(_note("BANK_DETAIL_DIFFERS", "the %s of account %s is printed differently: %s"
                               % (f.replace("_", " "), pick, " / ".join(dict.fromkeys(vals)))))
    if insured and sel["holder"] and not same_party(sel["holder"], insured):
        notes.append(_note("BANK_HOLDER_DIFFERS", "account %s is printed in the name of '%s', not the insured "
                           "'%s' - confirm it is the insured's account" % (pick, sel["holder"], insured)))
    if len(accounts) > 1:
        notes.append(_note("BANK_OTHER_ACCOUNTS", "other accounts printed in the documents, not used: %s"
                           % " / ".join(describe(a) for a in accounts if a != pick)))
    return {"status": "selected", "selected": sel, "accounts": accounts, "notes": notes}


def _money(v: Any) -> str:
    from backend.rag.report_text import fmt_money
    return fmt_money(str(v))


def loan_limit(cands: Iterable[Dict[str, Any]], account: str = "") -> Dict[str, Any]:
    """{value, documents, basis, notes}: the CC limit / loan amount the BANK documents print -- the
    facility readings of the selected account (or of a bank document printing no account); one limit
    per facility ('Rs. 7,50,000 (Cash Credit)'); a facility printed with two different limits
    (existing vs enhanced, two documents) is named for the surveyor and nothing is printed."""
    facs = [c for c in cands or [] if isinstance(c, dict) and c.get("reading") == "facility" and c.get("limit")]
    use = [c for c in facs if not account or not c.get("account_number") or c.get("account_number") == account]
    by: Dict[str, List[Dict[str, Any]]] = {}
    for c in use:
        by.setdefault(c["facility"], []).append(c)
    parts, docs, notes = [], [], []
    for fac, rows in by.items():
        amts = sorted({int(r["limit"]) for r in rows})
        if len(amts) > 1:
            notes.append(_note("CC_LIMIT_CONFLICT", "the %s limit is printed as %s (%s) - the surveyor confirms it"
                               % (fac.lower(), " / ".join(_money(a) for a in amts),
                                  ", ".join(sorted({r["document"] for r in rows})))))
            return {"value": "", "documents": [], "basis": "", "notes": notes}
        parts.append((fac, amts[0]))
        docs = list(dict.fromkeys(docs + [r["document"] for r in rows]))
    if not parts:
        return {"value": "", "documents": [], "basis": "", "notes": notes}
    value = ("%s (%s)" % (_money(parts[0][1]), parts[0][0]) if len(parts) == 1
             else "; ".join("%s: %s" % (f, _money(a)) for f, a in parts))
    return {"value": value, "documents": docs, "basis": "the bank's facility limit (%s)" % ", ".join(docs),
            "notes": notes}


_STREET_RE = re.compile(r"\b(Road|Rd\.?|Street|St\.?|Marg|Lane|Chowk|Bazaa?r|Market|Highway)\s+(?=[A-Z])")


def hypothecation(cands: Iterable[Dict[str, Any]], selected: Optional[Dict[str, Any]] = None,
                  policy_docs: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """{value, documents, basis, source}: '<Bank>, <Branch>; loan A/c <account(s)>'. The policy's own
    financier entry first (`policy_docs`: this policy's schedule documents, when known -- a related
    policy's financier never), else the selected account when a bank document prints a credit facility
    on it; '' otherwise (the surveyor's)."""
    cands = [c for c in cands or [] if isinstance(c, dict)]
    fins = [c for c in cands if c.get("reading") == "financier" and c.get("bank_name") and c.get("accounts")]
    keep = set(policy_docs) if policy_docs is not None else None
    if keep is not None:
        fins = [c for c in fins if c["document"] in keep]

    def line(bank, branch, accts, loan):
        b = _STREET_RE.sub(r"\1, ", _title(branch)) if branch else ""
        return "%s%s; %sA/c %s" % (_title(bank, _BANK_KEEP), ", " + b if b else "", "loan " if loan else "",
                                   " & ".join(accts))
    # one entry per financier: an entry whose accounts another entry of the same bank and branch names
    # in full (the same list read twice, once cut short by a line break) is not a second financier
    key = lambda c: (re.sub(r"[^a-z]", "", c["bank_name"].lower()), re.sub(r"[^a-z]", "", str(c.get("branch") or "").lower()))
    fins = [c for c in fins if not any(o is not c and key(o) == key(c) and set(c["accounts"]) < set(o["accounts"])
                                       for o in fins)]
    lines = list(dict.fromkeys(line(c["bank_name"], c.get("branch"), c["accounts"], c.get("loan")) for c in fins))
    if lines:
        docs = list(dict.fromkeys(c["document"] for c in fins))
        return {"value": "\n".join(lines), "documents": docs, "source": "POLICY",
                "basis": "the policy's financier entry (%s)" % ", ".join(docs)}
    sel = selected or {}
    acct = sel.get("account_number") or ""
    tied = [c for c in cands if c.get("reading") == "facility" and acct and c.get("account_number") == acct]
    if acct and sel.get("bank_name") and tied:
        docs = list(dict.fromkeys(c["document"] for c in tied))
        return {"value": line(sel["bank_name"], sel.get("branch"), [acct], True), "documents": docs,
                "source": "CLAIM DOCUMENT", "basis": "the account the bank's credit facility is on (%s)" % ", ".join(docs)}
    return {"value": "", "documents": [], "source": "", "basis": ""}


# ═════════════════════════════════════════════════════════════════════════════
# PLACE OF LOSS, PIN, RISK LOCATION
# ═════════════════════════════════════════════════════════════════════════════
_PIN_RE = re.compile(r"(?<!\d)(\d{3}\s?\d{3})(?!\d)")
_HOUSE_RE = re.compile(r"\b(?:plot|house|shop|unit|khasra|survey|gala|door|flat|bldg|building)\s*(?:no\.?|number)?\s*[:.\-]?\s*"
                       r"([0-9]{1,5}[A-Z]?(?:\s*[/-]\s*[0-9A-Z]{1,4})?)\b", re.I)


def pins(text: Any) -> List[str]:
    """The distinct 6-digit PINs an address prints ('110 020' read as '110020'), in order."""
    out: List[str] = []
    for m in _PIN_RE.finditer(str(text or "")):
        p = m.group(1).replace(" ", "")
        if p[0] != "0" and p not in out:
            out.append(p)
    return out


def _house_numbers(text: Any) -> set:
    return {re.sub(r"\s+", "", m.group(1)).upper() for m in _HOUSE_RE.finditer(str(text or ""))}


def _more_detailed(doc: str, api: str) -> bool:
    from backend.rag.loc_match import _tokens
    return (len(_tokens(doc)) > len(_tokens(api)) or (bool(pins(doc)) and not pins(api))
            or len(_house_numbers(doc)) > len(_house_numbers(api)))


def loss_address(api_place: str, documentary: Sequence[Tuple[str, str]]) -> Dict[str, Any]:
    """{value, basis, source, notes}: the case record's place of loss as the address to print,
    COMPLETED by a claim document's fuller reading of the SAME place (same locality, no other
    PIN / plot number); a claim document placing the loss elsewhere never replaces it -- both are
    kept and the surveyor confirms. No case record value: the claim documents' reading.
    `documentary`: [(address, document)] -- the claim documents' own readings of where the loss
    occurred (never the survey site, never a repairer's address)."""
    from backend.rag.loc_match import location_match
    api = _s(api_place)
    docs = [(_s(a), _s(d)) for a, d in documentary or [] if _s(a)]
    notes: List[str] = []
    if not api and not docs:
        return {"value": "", "basis": "missing", "source": "", "notes": notes}
    if not api:
        best = max(docs, key=lambda x: len(x[0]))
        return {"value": best[0], "basis": "claim documents (the case record holds no place of loss)",
                "source": best[1], "notes": notes}
    same = [(a, d) for a, d in docs if location_match(api, a)[0]
            and not (pins(api) and pins(a) and not set(pins(api)) & set(pins(a)))
            and not (_house_numbers(api) and _house_numbers(a) and not _house_numbers(api) & _house_numbers(a))]
    other = [(a, d) for a, d in docs if (a, d) not in same]
    fuller = [(a, d) for a, d in same if _more_detailed(a, api)]
    best = max(fuller, key=lambda x: (len(pins(x[0])), len(x[0]))) if fuller else None
    for a, d in other:
        notes.append(_note("LOSS_ADDRESS_CONFLICT", "the case record's place of loss '%s' is printed%s; %s records "
                           "'%s' - the place of loss requires confirmation" % (
                               api, " as completed from %s ('%s')" % (best[1] or "a claim document", best[0])
                               if best else "", d or "a claim document", a)))
    if best:
        return {"value": best[0], "basis": "case record's place of loss, completed from %s" % (best[1] or "a claim document"),
                "source": best[1], "notes": notes}
    return {"value": api, "basis": "case record", "source": "case record", "notes": notes}


def pin_code(place: str, risk: str) -> Dict[str, Any]:
    """{value, basis, notes}: the PIN the place of loss prints (of several readings, the ONE the
    policy risk location of the same place also prints); else the policy risk location's, only when
    that location is the same premises (same locality, the same plot / house number where both
    print one) and prints exactly one PIN; else '' for the surveyor."""
    from backend.rag.loc_match import location_match
    notes: List[str] = []
    pp, rp = pins(place), pins(risk)
    if len(pp) == 1:
        if len(rp) == 1 and rp != pp:
            notes.append(_note("PIN_DIFFERS", "the place of loss prints PIN %s while the policy risk location prints "
                               "%s - confirm the loss occurred at the insured premises" % (pp[0], rp[0])))
        return {"value": pp[0], "basis": "place of loss", "notes": notes}
    if len(pp) > 1:
        # several 6-digit readings (a plot number split '417 986' reads like a PIN): the ONE the policy
        # risk location of the same place also prints is the PIN; otherwise the surveyor's
        both = [p for p in pp if p in rp]
        if len(both) == 1 and risk and location_match(place, risk)[0]:
            return {"value": both[0], "basis": "place of loss (the PIN the policy risk location also prints)",
                    "notes": notes}
        notes.append(_note("PIN_UNRESOLVED", "the place of loss prints several PINs (%s)" % ", ".join(pp)))
        return {"value": "", "basis": "", "notes": notes}
    hp, hr = _house_numbers(place), _house_numbers(risk)
    if (place and risk and len(rp) == 1 and location_match(place, risk)[0]
            and not (hp and hr and not hp & hr)):
        return {"value": rp[0], "basis": "policy risk location (the same premises as the place of loss)",
                "notes": notes}
    if place:
        notes.append(_note("PIN_UNRESOLVED", "the place of loss prints no PIN%s - the surveyor confirms it" % (
            "" if not rp else " and the policy risk location is not established as the same premises")))
    return {"value": "", "basis": "", "notes": notes}


# ═════════════════════════════════════════════════════════════════════════════
# SECTION-WISE SUM INSURED + THE DAMAGE REMARKS
# ═════════════════════════════════════════════════════════════════════════════
def _label(v: Any) -> str:
    from backend.rag.report_text import collapse_source_soft_wraps, smart_title
    return smart_title(collapse_source_soft_wraps(_s(v), phrase=True).rstrip(" ,;"), segments=True)


def _amount_text(v: Any) -> str:
    """Indian-grouped figure for the 'Sum Insured (RS)' column (its heading names the currency)."""
    from backend.rag.report_text import fmt_money
    return re.sub(r"^\s*Rs\.?\s*", "", fmt_money(_s(v))).strip()


def si_table(raw: Dict[str, Any]) -> Dict[str, Any]:
    """{rows: [{description, amount, level, kind: heading | item | limit, counted, section,
    source_file, source_pages}], total, total_basis, notes}. Every category the policy schedules
    (applicable to this loss or not): the policy's full structured read (`_fire_property_schedule`)
    in its own order -- hierarchy kept, a printed TOTAL line never a row, a limit / declared value
    never added, a component never counted twice (repo_fill.fire_si_counted). The total is the
    policy's own printed total; else the arithmetic of the counted rows; a printed total that the
    rows do not reproduce is named, never repaired."""
    from backend.rag.repo_fill import (is_si_amount, is_si_total, _si_level, LIMIT_KINDS, fire_si_counted,
                                       _amount_value, si_heading_has_children, _norm_name, _digits)
    from backend.rag import policy_particulars as _ppm
    notes: List[str] = []
    src = [r for r in _jl(raw.get("_fire_property_schedule")) if isinstance(r, dict)]
    basis = "the policy's structured read (every scheduled category)"
    if not src:
        prim = (_ppm.loads(raw.get(_ppm.PARTICULARS_KEY)).get("primary") or {})
        src = [dict(r, level=1) for r in prim.get("items") or [] if isinstance(r, dict) and r.get("description")]
        basis = "the policy schedule as printed"
    if not src:
        cand = [r for r in _jl(raw.get("_fire_candidates")) if isinstance(r, dict) and r.get("list") == "sum_insured"]
        src = [r for r in _jl(raw.get("fire_si_rows")) if isinstance(r, dict)] + cand
        basis = "the policy's sum insured rows"
    rows: List[Dict[str, Any]] = []
    printed_total: Optional[int] = None
    seen = set()
    for r in src:
        desc = _s(re.sub(r"\s+", " ", str(r.get("description") or "")))
        amt = _s(r.get("amount"))
        if not desc:
            continue
        if is_si_total(r):
            if is_si_amount(amt) and printed_total is None:
                printed_total = _amount_value(amt)
            continue
        lv, vk = _si_level(r), str(r.get("value_kind") or "")
        head = (lv <= 0 or vk == "section") and not is_si_amount(amt)
        if not head and not is_si_amount(amt):
            continue              # a basis of valuation / a percentage / wording: never a Sum Insured row
        k = (_norm_name(r.get("section")), _norm_name(desc), _digits(amt))
        if k in seen:
            continue
        seen.add(k)
        vt = str(r.get("value_type") or "")
        lim = vk in LIMIT_KINDS or vk == "sub_limit" or "limit" in vt.lower()
        rows.append({"description": desc, "amount": "" if head else amt, "level": lv,
                     "kind": "heading" if head else "limit" if lim else "item",
                     "value_kind": vk, "value_type": vt,
                     "section": _s(r.get("section")), "source_file": _s(r.get("source_file") or r.get("document")),
                     "source_pages": _s(r.get("source_pages") or r.get("page"))})
    rows = [r for i, r in enumerate(rows) if r["kind"] != "heading"
            or si_heading_has_children(rows, i, lambda x: x["kind"] == "heading")]
    counted = fire_si_counted(rows)
    for r, c in zip(rows, counted):
        r["counted"] = bool(c) and r["kind"] == "item"
    computed = sum(_amount_value(r["amount"]) or 0 for r in rows if r["counted"]) if any(
        r["counted"] for r in rows) else None
    prim = _ppm.loads(raw.get(_ppm.PARTICULARS_KEY)).get("primary") or {}
    pt = prim.get("total_si") if isinstance(prim.get("total_si"), dict) else {}
    pol_total = pt.get("figure") if str(pt.get("figure") or "").strip() else printed_total
    try:
        pol_total = int(float(str(pol_total).replace(",", ""))) if pol_total not in (None, "") else None
    except ValueError:
        pol_total = None
    if pol_total is not None:
        total, tbasis = _amount_text(str(pol_total)), "the policy's own printed total"
        if computed is not None and computed != pol_total:
            notes.append(_note("SI_TOTAL_MISMATCH", "the policy prints a total Sum Insured of %s while its "
                               "scheduled rows add up to %s - the printed total is shown, the difference "
                               "requires the surveyor's review" % (_amount_text(str(pol_total)), _amount_text(str(computed)))))
    elif computed is not None:
        total, tbasis = _amount_text(str(computed)), "the sum of the scheduled section sums insured (components and limits not added)"
    else:
        total, tbasis = "", "no scheduled sum insured"
    return {"rows": rows, "total": total, "total_basis": tbasis, "basis": basis, "notes": notes}


# The insured property CATEGORY a word names. Order is not precedence: an item is read by the
# LAST category word of its NAME (the head noun: 'inverter room roof sheets' is roofing), its
# specification / group only when the name names none.
_CATEGORY_RX = {
    # ('structure' alone is no category: a module mounting structure is plant, a shed's frame building)
    "building": r"\b(?:buildings?|roofs?|roofing|roof\s+sheets?|sheds?|walls?|civil\s+works?|plinths?|"
                r"foundations?|flooring|ceilings?|superstructure|building\s+structure)\b",
    "stock": r"\b(?:stocks?|raw\s+materials?|finished\s+goods|semi[\s-]finished(?:\s+goods)?|work[\s-]in[\s-]progress|"
             r"wip|goods|merchandise|inventory|stored\s+materials?|materials?\s+(?:stored|in\s+(?:the\s+)?store)|"
             r"packing\s+materials?|consumables)\b",
    "plant_machinery": r"\b(?:plant|machiner\w*|machines?|equipments?|inverters?|control\s+panels?|motors?|pumps?|"
                       r"compressors?|generators?|d\.?\s?g\.?\s?sets?|transformers?|boilers?|conveyors?|"
                       r"(?:pv|solar)\s+modules?|modules?|solar|ups|chillers?|cranes?|hoists?)\b",
    "electrical": r"\belectrical\s+install\w*|\bwiring\b|\bcables?\b|\bswitch\s*gears?\b|\bdistribution\s+boards?\b",
    "contents": r"\b(?:furniture|fixtures?|fittings?|f\.?\s?f\.?\s?(?:(?:&|and)\s?)?f\.?|contents?|office\s+equipment|"
                r"computers?|printers?|almirahs?|cupboards?)\b",
}
_CATEGORY_RE = {k: re.compile(v, re.I) for k, v in _CATEGORY_RX.items()}
_CATEGORY_LABEL = {"building": "Building", "stock": "Stocks", "plant_machinery": "Plant & Machinery",
                   "electrical": "Electrical Installation", "contents": "Furniture, Fixtures & Fittings / Contents"}


def categories(text: Any) -> set:
    """Every category a text names (a schedule row may name several: 'Plant, Machinery and Stocks')."""
    return {k for k, rx in _CATEGORY_RE.items() if rx.search(str(text or ""))}


_OF_RE = re.compile(r"\s+(?:of|for|in|at|on|inside|near|under|above|below|installed|kept|stored|fitted)\s+", re.I)


def item_category(name: Any, context: Any = "") -> str:
    """The ONE category an affected item belongs to: the head noun of its name -- the words
    before 'of / for / in ...' ('roof sheets of the inverter room' is roofing, 'inverter installed
    in the building' an inverter), else its last category word ('inverter room roof sheets');
    its context (specification, group heading) only when the name names none; '' otherwise."""
    def last(text):
        hits = [(m.end(), k) for k, rx in _CATEGORY_RE.items() for m in rx.finditer(str(text or ""))]
        return max(hits)[1] if hits else ""
    head = _OF_RE.split(str(name or ""), maxsplit=1)[0]
    return last(head) or last(name) or last(context)


def _distinct(text: Any) -> set:
    stop = {"and", "the", "of", "for", "with", "in", "at", "on", "to", "or", "including", "incl", "all", "other",
            "others", "nos", "no", "sum", "insured", "section", "item", "items", "type", "kind"}
    return {w for w in re.findall(r"[a-z]{3,}", str(text or "").lower()) if w not in stop}


def nature_extent_gaps(text: Any, items: List[Dict[str, Any]]) -> List[str]:
    """The Nature & Extent omission check (surveyor-only; the text is never rewritten): each
    affected-item row the report reads should be described there -- a distinctive word of its name
    (singular / plural alike) and its recorded quantity when above one. Conservative: a paraphrase
    may be flagged for review, an unrecorded fact is never asked for."""
    t = str(text or "")
    if not t.strip() or t.strip() == USER_FILL:
        return []
    stems = {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", t.lower())}
    nums = set(re.findall(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])", t.replace(",", "")))
    generic = {"stock", "good", "material", "item", "content", "article", "equipment", "propertie", "property"}
    gaps = []
    for it in items or []:
        name = _s(it.get("item"))
        # the item is its HEAD ('Motor' of 'Motor of rice polishing machine' -- 'rice' elsewhere in the
        # text is not the motor); a generic head ('Stock of readymade garments') is named by the rest
        head = {w.rstrip("s") for w in _distinct(_OF_RE.split(name, 1)[0])}
        words = (head - generic) or {w.rstrip("s") for w in _distinct(name)} - generic
        if words and not words & stems:
            gaps.append("'%s' is not described" % name)
            continue
        q = re.search(r"\d+(?:\.\d+)?", _s(it.get("quantity")).replace(",", ""))
        if q and float(q.group(0)) > 1 and q.group(0) not in nums:
            gaps.append("the recorded quantity of '%s' (%s) is not stated" % (name, _s(it.get("quantity"))))
    return gaps


def damage_remarks(si_rows: List[Dict[str, Any]], items: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{remarks: {row index: text}, mapped: [...], unmapped: [...], notes}. Each affected item
    (the affected-items rows: item, specification, quantity, condition, verification status) is
    joined to the ONE scheduled row of its category -- the most specific (a deeper row sharing a
    word of the item's name before its parent; one category before a row naming several); an
    item whose category names no row, or several rows equally, is named for the surveyor and
    joined to none. A category the policy schedules with no affected item carries no remark.
    Preliminary presentation only -- never a coverage or admissibility decision."""
    remarks: Dict[int, List[str]] = {}
    mapped, unmapped, notes = [], [], []
    row_cats = [categories(r.get("description")) or categories(r.get("section")) for r in si_rows]
    for it in items or []:
        name = _s(it.get("item"))
        if not name:
            continue
        cat = item_category(name, " ".join(_s(it.get(k)) for k in ("specification", "category")))
        cand = [i for i, r in enumerate(si_rows) if r.get("kind") != "heading" and cat and cat in row_cats[i]]
        if len(cand) > 1:
            small = min(len(row_cats[i]) for i in cand)
            cand = [i for i in cand if len(row_cats[i]) == small]
        if len(cand) > 1:
            words = _distinct(name)
            score = {i: len(words & _distinct(si_rows[i].get("description"))) for i in cand}
            best = max(score.values())
            top = [i for i in cand if score[i] == best]
            if len(top) > 1:
                deep = max(int(si_rows[i].get("level") or 1) for i in top)
                top = [i for i in top if int(si_rows[i].get("level") or 1) == deep] if best else top
            if len(top) > 1 and not best:
                # one parent and its components: the parent (the general category) when no
                # component names the item
                parents = [i for i in top if int(si_rows[i].get("level") or 1) == min(
                    int(si_rows[j].get("level") or 1) for j in top)]
                top = parents if len(parents) == 1 else top
            cand = top
        if len(cand) != 1:
            unmapped.append(name)
            notes.append(_note("SI_REMARK_UNMAPPED", "'%s' %s - its remark is left to the surveyor" % (
                name, "names no insured category the schedule lists" if not cand
                else "fits several scheduled rows (%s)" % ", ".join(_s(si_rows[i]["description"]) for i in cand))))
            continue
        qty = _s(it.get("quantity"))
        cond = _s(it.get("condition")) or "affected (condition not recorded)"
        st = str(it.get("verification_status") or "")
        status = (" (reported; not physically verified)" if st == "NOT_PHYSICALLY_VERIFIED" else
                  " (partly verified)" if st == "PARTLY_VERIFIED" else "")
        # each condition the documents record for the item, as recorded, in sentence flow; one that
        # another recorded condition of the item already says in full ('found wet' beside 'found wet
        # - 15 more bags ...') is stated once
        segs = [x.strip() for x in cond.split(";") if x.strip()]
        words = [set(re.findall(r"[a-z0-9]+", x.lower())) for x in segs]
        segs = [x for i, x in enumerate(segs) if not any(j != i and words[i] < words[j] for j in range(len(segs)))]
        cond = "; ".join(c if re.match(r"[A-Z]{2}|\d", c) else c[:1].lower() + c[1:] for c in segs)
        text = "%s%s: %s%s" % (name, " (%s)" % qty if qty else "", cond, status)
        remarks.setdefault(cand[0], []).append(text)
        mapped.append({"item": name, "row": cand[0], "category": cat})
    return {"remarks": {i: "\n".join(v) for i, v in remarks.items()}, "mapped": mapped,
            "unmapped": unmapped, "notes": notes}


def item_rows(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The affected-items rows the Fire profile reads (the same rows the Fire ILA prints): the
    structured source list as extracted, else the composed item text -- disputed ratings
    stripped, an item merely present never an affected one."""
    from backend.rag import affected_items as _AI
    from backend.rag.repo_fill import fire_strip_contested, fire_affected_semantics, loss_kind, PHYSICAL_DAMAGE
    from backend.api import report as R
    conflicts = [c for c in _jl(raw.get("fire_spec_conflicts")) if isinstance(c, dict)]
    src = [r for r in _jl(raw.get("fire_item_rows_source")) if isinstance(r, dict)]
    if src:
        rows = _AI.mark_unclear(_AI.rows_from_source(src))
        return [dict(r, specification=fire_strip_contested(r.get("specification") or "", conflicts))
                for r in rows] if conflicts else rows
    text, _ = fire_affected_semantics(fire_strip_contested(R._debold(R._compose_affected_items(raw)), conflicts),
                                      physical=loss_kind(raw) == PHYSICAL_DAMAGE)
    return _AI.rows_from_text(text.strip(), lambda ln: bool(R._SPEC_HDR_LINE_RE.match(ln)))


# ═════════════════════════════════════════════════════════════════════════════
# THE INSURER THIS FORMAT IS FOR
# ═════════════════════════════════════════════════════════════════════════════
# The words most insurers' names share; an insurer is named by the rest (its brand).
_INSURER_GENERIC = {"general", "insurance", "assurance", "company", "co", "limited", "ltd", "the", "of", "india",
                    "indian", "corporation", "corp", "pvt", "private", "and", "ms", "insurer", "insurers"}
_INSURER_RELATIONS = ("case_record", "primary_schedule", "primary_policy")      # party_resolver


def _brand(name: Any) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", str(name or "").lower()) if len(w) > 1 and w not in _INSURER_GENERIC}


def is_template_insurer(name: Any) -> Optional[bool]:
    """Match the template's legal identity, including its recorded former name.
    A shared brand alone is insufficient: a life insurer or intermediary is another entity.
    None means the reading names no insurer ('General Insurance Company')."""
    b = _brand(name)
    if not b:
        return None
    words = re.findall(r"[a-z0-9]+", re.sub(r"(?i)^\s*m\s*/\s*s\.?\s*", "", str(name or "")).lower())
    legal = " ".join(w for w in words if w not in {"the", "company", "co", "limited", "ltd"})
    return legal in {"bajaj general insurance", "bajaj allianz general insurance"}


def insurer_readings(raw: Dict[str, Any], prov: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """[{name, sources}] -- the POLICY's insurer as the case record and the primary policy's own
    documents read it (party_resolver's candidates, the policy particulars), one entry per name.
    A related policy's insurer, an office address or a reading naming no insurer is none."""
    from backend.rag.report_text import split_party
    from backend.rag import policy_particulars as _ppm
    out: Dict[str, Dict[str, Any]] = {}

    def add(value: Any, source: str) -> None:
        name = re.sub(r"(?i)^m\s*/\s*s\.?\s*", "", split_party(str(value or "").strip())[0]).strip(" .,")
        if not name or is_template_insurer(name) is None:
            return
        # Distinct entities may share a brand after generic words are removed. Never
        # collapse a primary-policy mismatch behind a matching case-record insurer.
        identity = ("template" if is_template_insurer(name) is True else
                    re.sub(r"[^a-z0-9]", "", name.lower()))
        rec = out.setdefault(identity, {"name": name, "sources": []})
        if source not in rec["sources"]:
            rec["sources"].append(source)
    for c in _jl(raw.get("_party_candidates")):
        if isinstance(c, dict) and c.get("party_role") == "insurer" and c.get("relationship") in _INSURER_RELATIONS:
            add(c.get("legal_name"), "case record" if c.get("relationship") == "case_record"
                else _s(c.get("source_document")) or "the policy schedule")
    prim = _ppm.loads(raw.get(_ppm.PARTICULARS_KEY)).get("primary") or {}
    add(str(prim.get("insurer") or "").split("\n")[0], _s(prim.get("source_document")) or "the policy schedule")
    if not out:                       # an older field set: the insurer field itself, by its provenance
        src = str(((prov or {}).get("insurer") or {}).get("source") or "")
        add(str(raw.get("insurer") or "").split("\n")[0],
            "case record" if src in ("website_api", "api") else "the insurer field")
    return list(out.values())


def insurer_check(raw: Dict[str, Any], prov: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """{status: consistent | mismatch | unknown, readings, conflicts, notes}. This format prints its
    own insurer whatever a document says; a policy of ANOTHER insurer is never treated as one of
    its policies silently: one CRITICAL `_fact_conflicts` note naming every reading (the release gate
    holds a FINAL issue until the surveyor's attributed confirmation). No reading at all is named
    (FSR_INSURER_UNCONFIRMED). Pure; zero AI."""
    readings = insurer_readings(raw, prov)
    other = [r for r in readings if is_template_insurer(r["name"]) is False]
    if other:
        said = " / ".join("'%s' (%s)" % (r["name"], ", ".join(r["sources"])) for r in other)
        note = ("%s / policy) - this format prints '%s' / the policy's insurer reads %s - the %s format is for "
                "%s's own policies only: confirm the policy's insurer, or choose the report format of the "
                "policy's insurer" % (INSURER_CONFLICT_TAG, INSURER, said, TEMPLATE_ID, INSURER))
        return {"status": "mismatch", "readings": readings, "conflicts": [note.replace(";", ",")], "notes": []}
    if not readings:
        return {"status": "unknown", "readings": [], "conflicts": [], "notes": [_note(
            "INSURER_UNCONFIRMED", "neither the case record nor a policy document names the policy's insurer - "
            "confirm the policy was issued by %s before this format is issued" % INSURER)]}
    return {"status": "consistent", "readings": readings, "conflicts": [], "notes": []}


# What resolves the insurer conflict for a FINAL issue of THIS format: an AFFIRMATIVE, documented
# record that the policy's insurer IS the insurer this format prints -- the original document
# sighted, a written confirmation or a physical verification, its basis note naming the evidence,
# attributed. 'Acknowledged as unresolved' (which lets the generic gate issue other reports with the
# readings stated) or a confirmation naming another insurer never issues this format FINAL for
# another insurer's policy.
INSURER_AFFIRMATIVE_BASES = ("ORIGINAL_DOCUMENT_SIGHTED", "WRITTEN_CONFIRMATION", "PHYSICAL_VERIFICATION")


def insurer_release_blockers(conflicts: Sequence[str], confirmations: Any) -> List[Dict[str, str]]:
    """[{code, field, detail}] -- one per insurer conflict (insurer_check's, from the SERVER's copy
    of the case) that no affirmative record resolves. Pure."""
    from backend.rag.evidence_reconcile import conflict_id
    recs = [r for r in _jl(confirmations) if isinstance(r, dict)]
    out: List[Dict[str, str]] = []
    for note in conflicts or []:
        cid = conflict_id(note)
        rec = next((r for r in reversed(recs) if str(r.get("conflict_id") or "") == cid), None)
        said = re.sub(r"\s+", " ", str((rec or {}).get("readings") or "")).strip()
        if rec is None:
            why = "no confirmation is recorded"
        elif said and said != re.sub(r"\s+", " ", note).strip():
            why = "the confirmation was made against other readings"
        elif str(rec.get("basis") or "") not in INSURER_AFFIRMATIVE_BASES:
            why = ("acknowledging the conflict as unresolved is not a confirmation of the insurer"
                   if str(rec.get("basis") or "") == "ACKNOWLEDGED_UNRESOLVED" else "the basis is not affirmative")
        elif is_template_insurer(rec.get("confirmed_value")) is not True:
            why = "the confirmed insurer ('%s') is not %s" % (_s(rec.get("confirmed_value")), INSURER)
        elif not _s(rec.get("basis_note")):
            why = "the evidence of the insurer's identity is not documented (name the document or confirmation)"
        elif not (_s(rec.get("confirmed_by")) and _s(rec.get("confirmed_at"))):
            why = "the confirmation is not attributed (who, when)"
        else:
            continue
        out.append({"code": "FSR_INSURER_UNRESOLVED", "field": "Insurance Company",
                    "detail": "the policy's insurer is not confirmed as %s (%s) - record the original policy "
                              "document sighted or the written confirmation that names %s, or choose the "
                              "report format of the policy's insurer" % (INSURER, why, INSURER)})
    return out


# ═════════════════════════════════════════════════════════════════════════════
# ENCLOSURES -- the documents this report relied upon, under professional names
# ═════════════════════════════════════════════════════════════════════════════
# The document repository's own CONTENT classification (doc_repo.classify_document's type, the
# source roles, the policy-schedule selection, the bank reading's kind) refined from each document's
# OWN title / wording into a professional name -- never its file name, upload id or path. RELIANCE is
# the provenance of what this report prints (the narrative's located support, the affected-item
# rows, the appointment / bank / place / policy readings, the water level, the insured's formal
# claim): a document that was only processed is no enclosure and is named to the surveyor.
DOCUMENTS_REPO_KEY = "_fsr_document_kinds"        # repo level (doc_repo, every Fire build)
DOCUMENTS_KEY = "_fsr_documents"                  # fields (read time, server-derived): the active documents
SUGGESTIONS_KEY = "_fsr_enclosure_suggestions"    # fields (Builder hand-over, server-derived)
ENCLOSURE_BASIS_KEY = "_fsr_enclosure_basis"      # Builder metadata: the suggestion an edited list was made against
ENCLOSURE_KEY = "bfsr_enclosures"

# kind -> (singular, plural, group). Print order: 1 claim and intimation documents, 2 the policy,
# 3 survey / JIR records, 4 statements, 5 technical and damage records, 6 estimates, invoices and
# financial records, 7 bank documents, 8 other material evidence; within a group, this order.
ENCLOSURE_KINDS: Dict[str, Tuple[str, str, int]] = {
    "claim_intimation": ("Claim Intimation Copy", "Claim Intimation Copies", 1),
    "appointment": ("Surveyor Appointment Letter", "Surveyor Appointment Letters", 1),
    "appointment_email": ("Surveyor Appointment Email", "Surveyor Appointment Emails", 1),
    "claim_form": ("Claim Form", "Claim Forms", 1),
    "claim_bill": ("Claim Bill", "Claim Bills", 1),
    "policy": ("Insurance Policy Copy", "Insurance Policy Copies", 2),
    "endorsement": ("Policy Endorsement Copy", "Policy Endorsement Copies", 2),
    "jir": ("Joint Inspection Report", "Joint Inspection Reports", 3),
    "survey_report": ("Survey Inspection Report", "Survey Inspection Reports", 3),
    "mom": ("Minutes of Meeting", "Minutes of Meetings", 3),
    "insured_statement": ("Insured's Statement", "Insured's Statements", 4),
    "eyewitness_statement": ("Eyewitness Statement", "Eyewitness Statements", 4),
    "written_statement": ("Written Statement", "Written Statements", 4),
    "technical_report": ("Technical Inspection Report", "Technical Inspection Reports", 5),
    "service_report": ("Service Engineer's Report", "Service Engineer's Reports", 5),
    "test_report": ("Testing Report", "Testing Reports", 5),
    "incident_report": ("Incident Report", "Incident Reports", 5),
    "damage_inventory": ("Damage Inventory", "Damage Inventories", 5),
    "photographs": ("Damage Photographs", "Damage Photographs", 5),
    "claim_estimate": ("Claim Estimate", "Claim Estimates", 6),
    "repair_estimate": ("Repair Estimate", "Repair Estimates", 6),
    "replacement_quotation": ("Replacement Quotation", "Replacement Quotations", 6),
    "repair_invoice": ("Repair Invoice", "Repair Invoices", 6),
    "purchase_invoice": ("Purchase Invoice", "Purchase Invoices", 6),
    "stock_statement": ("Stock Statement", "Stock Statements", 6),
    "stock_register": ("Stock Register Extract", "Stock Register Extracts", 6),
    "cancelled_cheque": ("Cancelled Cheque Copy", "Cancelled Cheque Copies", 7),
    "bank_certificate": ("Bank Certificate", "Bank Certificates", 7),
    "bank_confirmation": ("Bank Account Confirmation", "Bank Account Confirmations", 7),
    "bank_statement": ("Bank Account Statement", "Bank Account Statements", 7),
    "bank_mandate": ("Bank Mandate Form", "Bank Mandate Forms", 7),
    "sanction_letter": ("Loan Sanction Letter", "Loan Sanction Letters", 7),
    "fire_brigade": ("Fire Brigade Report", "Fire Brigade Reports", 8),
    "fir": ("FIR Copy", "FIR Copies", 8),
    "police_complaint": ("Police Complaint Copy", "Police Complaint Copies", 8),
    "newspaper": ("Newspaper Cutting", "Newspaper Cuttings", 8),
    "gst_certificate": ("GST Registration Certificate", "GST Registration Certificates", 8),
    "lorry_receipt": ("Lorry Receipt Copy", "Lorry Receipt Copies", 8),
    "correspondence": ("Correspondence Copy", "Correspondence Copies", 8),
    "other": ("Supporting Document", "Supporting Documents", 8),    # a titled one carries its own title
}
_KIND_RANK = {k: i for i, k in enumerate(ENCLOSURE_KINDS)}
# a document's OWN title: one of its first lines, read from the line's start ('Copy of', numbering,
# markup and punctuation aside) -- a phrase inside a sentence is no title
_LEAD = r"^[\W\d_]*(?:(?:true\s+|certified\s+|attested\s+)?cop(?:y|ies)\s+of\s+(?:the\s+)?)?"
_TITLE_KINDS = [(k, re.compile(_LEAD + rx, re.I)) for k, rx in (
    ("jir", r"joint\s+(?:site\s+)?inspection\s+report|j\.?\s?i\.?\s?r\b"),
    ("mom", r"minutes\s+of\s+(?:the\s+)?meeting|m\.?\s?o\.?\s?m\b"),
    ("technical_report", r"technical\s+(?:inspection\s+|assessment\s+)?report|root\s+cause\s+analysis|"
                         r"failure\s+(?:analysis\s+)?report|damage\s+certificate|o\.?\s?e\.?\s?m\.?\s+report"),
    ("service_report", r"(?:field\s+)?service\s+(?:engineer'?s?\s+)?(?:visit\s+)?report|service\s+engineer"),
    ("test_report", r"(?:test(?:ing)?|insulation\s+resistance|megger|i\.?\s?r\.?\s+test)\s+(?:test\s+)?"
                    r"(?:report|certificate|results?)"),
    ("incident_report", r"incident\s+(?:report|note)"),
    ("survey_report", r"(?:preliminary\s+|site\s+|spot\s+)?(?:survey|inspection)\s+report"),
    ("fire_brigade", r"fire\s+(?:brigade|service|station|department|(?:and|&)\s+emergency\s+services?)\b[^\n]{0,40}?"
                     r"(?:report|certificate)|fire\s+(?:report|certificate)"),
    ("fir", r"first\s+information\s+report|f\.?\s?i\.?\s?r\b"),
    ("police_complaint", r"police\s+(?:complaint|report|intimation)|complaint\s+to\s+(?:the\s+)?(?:police|s\.?\s?h\.?\s?o)|"
                         r"e-?complaint|daily\s+diary"),
    ("newspaper", r"news\s*paper|news\s+(?:cutting|clipping)|press\s+(?:cutting|clipping)"),
    ("eyewitness_statement", r"statement\s+of\s+(?:the\s+|an\s+)?(?:eye\s*-?\s*witness|witness)|"
                             r"(?:eye\s*-?\s*witness|witness)(?:'s)?\s+statement"),
    ("insured_statement", r"statement\s+of\s+(?:the\s+)?(?:insured|claimant|proprietor|owner)|"
                          r"(?:insured|claimant)(?:'?s)?\s+statement"),
    ("bank_statement", r"(?:bank\s+)?statement\s+of\s+account|(?:bank\s+)?account\s+statement|pass\s*book"),
    ("stock_statement", r"stock\s+statement|statement\s+of\s+stock|stock\s+(?:position|details|summary)\b"),
    ("stock_register", r"stock\s+(?:register|ledger)"),
    ("claim_form", r"claim\s+form"),
    ("claim_bill", r"claim\s+bill|bill\s+of\s+claim|statement\s+of\s+claim|claim\s+statement"),
    ("statement", r"(?:written\s+)?statement(?:\s+of\s+(?:incident|facts?|events?|loss))?\s*$|बयान"),
    ("claim_intimation", r"(?:claim|loss)\s+intimation|intimation\s+of\s+(?:the\s+)?(?:claim|loss)"),
    ("claim_estimate", r"(?:loss|claim)\s+estimate|estimate\s+of\s+(?:the\s+)?(?:loss|claim)"),
    ("estimate", r"(?:repair\s+|rewinding\s+|restoration\s+|reinstatement\s+)?estimate"),
    ("quotation", r"quotation|pro-?\s?forma\s+invoice"),
    ("invoice", r"(?:tax\s+|retail\s+|commercial\s+|gst\s+)?invoice|bill\s+of\s+supply|cash\s+memo"),
    ("damage_inventory", r"(?:list|inventory|schedule|details)\s+of\s+(?:the\s+)?(?:damaged|affected|lost|burnt)\b|"
                         r"damaged?\s+(?:items?|goods|stock|materials?)\s+(?:list|inventory|details)"),
    ("photographs", r"(?:damage\s+|site\s+)?photo(?:graph)?s?(?:\s+(?:of|showing)\b|\s*$)|photo\s+(?:sheet|album)"),
    ("cancelled_cheque", r"cancel+ed\s+cheque"),
    ("bank_certificate", r"bank(?:er'?s)?\s+certificate"),
    ("bank_confirmation", r"(?:bank\s+)?account\s+(?:confirmation|verification)|bank\s+(?:confirmation|verification)"),
    ("sanction_letter", r"(?:letter\s+of\s+sanction|(?:loan\s+|credit\s+)?sanction\s+letter)"),
    ("gst_certificate", r"(?:gst|goods\s+and\s+services\s+tax)\s+registration\s+certificate|form\s+gst\s+reg-?\s?0?6"),
    ("endorsement", r"endorsement"),
    ("policy", r"policy\s+schedule|schedule\s+of\s+(?:the\s+)?policy"),
    ("lorry_receipt", r"lorry\s+receipt|consignment\s+note|goods\s+receipt"),
)]
_REPAIR_RE = re.compile(r"\b(?:repair\w*|rewind\w*|servic(?:e|ing)\s+charges?|labou?r\s+charges?|recondition\w*|"
                        r"overhaul\w*|restor\w*|refurbish\w*|replacement\s+of)\b", re.I)
_APPOINT_TEXT_RE = re.compile(
    r"\b(?:appoint(?:ed|ing)?\s+(?:you|m/s\.?[^\n]{0,60}?)\s+(?:as\s+(?:the\s+)?surveyors?|to\s+(?:carry\s+out|conduct|"
    r"undertake))|appointed\s+as\s+(?:the\s+)?surveyors?|survey(?:or)?\s+appointment|appointment\s+(?:letter|of\s+"
    r"(?:the\s+)?surveyor)|deput(?:e|ed)\s+(?:you|to)|request(?:ed)?\s+(?:you\s+)?to\s+(?:carry\s+out|conduct|"
    r"undertake)\s+(?:the\s+)?survey)", re.I)
_INTIMATE_TEXT_RE = re.compile(r"\b(?:(?:claim|loss)\s+intimation|intimat(?:e|ed|ing|ion)\s+(?:you\s+)?(?:of\s+|about\s+)?"
                               r"(?:the\s+|a\s+|our\s+)?(?:claim|loss|incident)|wish\s+to\s+intimate|hereby\s+intimate)", re.I)
_MAIL_HEAD_RE = re.compile(r"\b(From|Sent|To|Cc|Subject|Date)\s*:")
_FIR_RE = re.compile(r"\bfirst\s+information\s+report\b|\bF\.?\s?I\.?\s?R\.?\s*(?:no|number)\b", re.I)
_OWNER_RE = re.compile(r"\bI\s+am\s+(?:the\s+)?(?:sole\s+)?(?:proprietor|owner|partner|director|managing\s+director|"
                       r"authori[sz]ed\s+signatory)\b|\bon\s+behalf\s+of\s+(?:the\s+)?(?:insured|company|firm)\b", re.I)
_WITNESS_RE = re.compile(r"\b(?:eye\s*-?\s*witness|witness(?:ed)?|I\s+(?:saw|noticed|observed|heard)|I\s+was\s+present)\b", re.I)
_DOC_NOUN_RE = re.compile(r"\b(?:certificate|report|register|statement|letter|list|record|receipt|note|form|bill|"
                          r"estimate|quotation|invoice|challan|order|declaration|affidavit|undertaking|agreement|deed|"
                          r"licen[cs]e|permit|notice|memo|sheet|ledger|card|schedule|voucher)s?\b", re.I)
_ROLE_KINDS = (("FORMAL_CLAIM", "claim_form"), ("REPAIR_ESTIMATE", "repair_estimate"),
               ("TECHNICAL_REPORT", "technical_report"), ("POLICE_RECORD", "police_complaint"),
               ("MEETING_RECORD", "mom"), ("SURVEY_OBSERVATION", "survey_report"),
               ("INCIDENT_ACCOUNT", "incident_report"), ("CLAIM_INTIMATION", "claim_intimation"),
               ("MOVEMENT_RECORD", "lorry_receipt"), ("DOCUMENT_REQUEST", "correspondence"))


_COMMON_WORDS = {"about", "after", "their", "there", "which", "where", "while", "found", "during", "insured",
                 "stated", "reported", "under", "other", "these", "those", "being", "would", "could", "should",
                 "before", "since", "until", "within", "without", "following", "subsequently", "approximately",
                 "survey", "inspection", "observed", "damage", "damaged", "recorded", "document", "report"}


def _title_lines(text: str, n: int = 4) -> List[str]:
    out = []
    for ln in str(text or "").split("\n"):
        ln = re.sub(r"</?[a-z][^>]*>", " ", ln)
        ln = re.sub(r"\s+", " ", ln).strip(" |*#")
        if re.search(r"[A-Za-zऀ-ॿ]{2}", ln):
            out.append(ln)
        if len(out) >= n:
            break
    return out


def _refine(kind: str, text: str) -> str:
    """A title's family named by the document's own wording (an estimate / a quotation / an
    invoice / a statement)."""
    head = str(text or "")[:2500]
    if kind == "estimate":
        return "claim_estimate" if re.search(r"\b(?:loss|claim)\s+(?:estimate|amount)\b", head, re.I) else "repair_estimate"
    if kind == "quotation":
        return "repair_estimate" if _REPAIR_RE.search(head) else "replacement_quotation"
    if kind == "invoice":
        return "repair_invoice" if _REPAIR_RE.search(head) else "purchase_invoice"
    if kind == "statement":
        return ("insured_statement" if _OWNER_RE.search(text or "") else
                "eyewitness_statement" if _WITNESS_RE.search(text or "") else "written_statement")
    return kind


def document_kind(text: str, doc_type: str = "", roles: Sequence[str] = ()) -> Dict[str, str]:
    """{kind, title, basis} of ONE document by its CONTENT: its own title (one of its first lines),
    then the repository's classification (doc_type, source roles) refined by its wording, the bank
    reading's kind, a mail header, a title line naming a document; else 'other'. A file name is
    never read. Deterministic."""
    t = str(text or "")
    dt = str(doc_type or "").upper()
    roles = [str(r) for r in roles or ()]
    for ln in _title_lines(t):
        for k, rx in _TITLE_KINDS:
            if rx.search(ln):
                return {"kind": _refine(k, t), "title": "", "basis": "its own title ('%s')" % ln[:80]}
    head = t[:3000]
    if dt == "JIR":
        return {"kind": "jir" if re.search(r"joint\s+inspection", t, re.I) else "survey_report", "title": "",
                "basis": "classified as a survey / inspection record"}
    simple = {"MOM": "mom", "ENDORSEMENT": "endorsement", "GR_LR": "lorry_receipt"}
    if dt in simple:
        return {"kind": simple[dt], "title": "", "basis": "classified %s" % dt}
    if dt == "POLICE":
        return {"kind": "fir" if _FIR_RE.search(t) else "police_complaint", "title": "", "basis": "classified POLICE"}
    if dt == "STATEMENT":
        return {"kind": _refine("statement", t), "title": "", "basis": "classified STATEMENT"}
    if dt == "POLICY" and "FORMAL_CLAIM" not in roles:
        return {"kind": "policy", "title": "", "basis": "classified POLICY"}
    bank = _doc_kind(t)
    if bank in ("cancelled_cheque", "bank_certificate", "account_statement"):
        k = {"account_statement": "bank_statement"}.get(bank, bank)
        if k == "bank_certificate" and not re.search(r"\bcertif(?:y|icate)\b", t, re.I):
            k = "bank_confirmation"
        return {"kind": k, "title": "", "basis": "bank record by its content (%s)" % bank.replace("_", " ")}
    mail = len(set(_MAIL_HEAD_RE.findall(head))) >= 3
    if (dt == "INTIMATION" or mail or (dt in ("", "GENERAL")
                                       and (_APPOINT_TEXT_RE.search(head) or _INTIMATE_TEXT_RE.search(head)))):
        k = ("appointment_email" if _APPOINT_TEXT_RE.search(t) and mail else "appointment" if _APPOINT_TEXT_RE.search(t)
             else "claim_intimation" if _INTIMATE_TEXT_RE.search(t) else "correspondence")
        return {"kind": k, "title": "", "basis": "correspondence by its content" + (" (an e-mail)" if mail else "")}
    if dt == "INVOICE":
        k = "claim_bill" if re.search(r"\bclaim\s+bill\b", head, re.I) else _refine("invoice", t)
        return {"kind": k, "title": "", "basis": "classified INVOICE"}
    if bank == "claim_bank_details":
        return {"kind": "bank_mandate", "title": "", "basis": "the insured's bank details (mandate)"}
    # the OCR's own heading markup below a letterhead ('## STATEMENT OF STOCK POSITION') names the
    # document as its title line does -- before the content roles (a stock statement written 'we give
    # herebelow ...' reads as first-person content, never testimony)
    for ln in head.split("\n"):
        if ln.lstrip().startswith("#"):
            ln = re.sub(r"\s+", " ", re.sub(r"</?[a-z][^>]*>", " ", ln)).strip(" |*#")
            for k, rx in _TITLE_KINDS:
                if rx.search(ln):
                    return {"kind": _refine(k, t), "title": "", "basis": "its own heading ('%s')" % ln[:80]}
    for role, k in _ROLE_KINDS:
        if role in roles:
            if k == "police_complaint" and _FIR_RE.search(t):
                k = "fir"
            return {"kind": k, "title": "", "basis": "content role %s" % role}
    if "STATEMENT_CONTENT" in roles:
        return {"kind": _refine("statement", t), "title": "", "basis": "content role STATEMENT_CONTENT"}
    if "INVENTORY" in roles and re.search(r"\bstock\b", head, re.I):
        return {"kind": "stock_register" if re.search(r"\b(?:register|ledger)\b", head, re.I) else "stock_statement",
                "title": "", "basis": "content role INVENTORY"}
    for ln in _title_lines(t, 3):
        words = re.findall(r"[A-Za-z][A-Za-z'&.-]*", ln)
        if (2 <= len(words) <= 8 and len(ln) <= 70 and _DOC_NOUN_RE.search(ln)
                and not re.search(r"\d{3,}|@|\bpvt\b|\bltd\b|\blimited\b", ln, re.I)):
            return {"kind": "other", "title": _title(re.sub(_LEAD, "", ln, flags=re.I).strip(" .:-")),
                    "basis": "its own title"}
    return {"kind": "other", "title": "", "basis": "no kind could be read from its content"}


def document_catalogue(pages: Dict[str, Sequence[Tuple[Any, str]]], doc_types: Optional[Dict[str, str]] = None,
                       roles: Optional[Dict[str, Sequence[str]]] = None) -> Dict[str, Dict[str, Any]]:
    """{document: {kind, title, basis, copy_of}} over the case's documents (their own page texts).
    `copy_of`: a document whose text is (near) identical to another of the same kind is a COPY of it
    -- one enclosure, never a second entry. Stored by doc_repo on every Fire build (no re-billing)."""
    import difflib
    out: Dict[str, Dict[str, Any]] = {}
    norm: Dict[str, str] = {}
    numbers: Dict[str, set] = {}
    for doc in sorted(pages or {}):
        text = "\n".join(str(t or "") for _, t in pages[doc])
        out[doc] = dict(document_kind(text, (doc_types or {}).get(doc, ""), (roles or {}).get(doc) or ()), copy_of="")
        norm[doc] = re.sub(r"\s+", " ", text).strip().lower()
        # Similar wording alone cannot make another visit or changed finding a copy.
        # Compare every page and retain dates, quantities and reference numbers as
        # identity signals. Punctuation/spacing noise in an OCR copy remains harmless.
        numbers[doc] = {re.sub(r"\D", "", n) for n in re.findall(r"\b\d+(?:[.,/-]\d+)*\b", text)}
    kept: Dict[str, List[str]] = {}
    for doc in sorted(out, key=lambda d: (norm[d], d)):          # content order: a name never decides
        k = (out[doc]["kind"], out[doc]["title"])
        orig = next((o for o in kept.get(k, []) if norm[doc] and norm[o] and numbers[doc] == numbers[o]
                     and difflib.SequenceMatcher(None, norm[doc], norm[o]).ratio() >= 0.9), "")
        if orig:
            out[doc]["copy_of"] = orig
        else:
            kept.setdefault(k, []).append(doc)
    return out


def documents_of(repo: Dict[str, Any], active: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """[{document, kind, title, label, plural, group, schedule, policy_no, doc_type, copy_of, basis}] --
    the case's ACTIVE documents by kind, in content order (never by name). A document read AS the
    policy schedule is the policy (or its endorsement); the kinds doc_repo stored, else (a repo built
    before) the classification alone. A read; deterministic."""
    from backend.rag.repo_fill import _schedule_docs, content_key
    docs = {n: d for n, d in ((repo or {}).get("documents") or {}).items() if isinstance(d, dict)}
    pack = (repo or {}).get(DOCUMENTS_REPO_KEY)
    if not isinstance(pack, dict):
        pack = document_catalogue({n: [] for n in docs}, {n: d.get("doc_type") for n, d in docs.items()},
                                  {n: d.get("source_roles") or () for n, d in docs.items()})
    sched = _schedule_docs(repo or {})
    act = None if active is None else set(active)
    out = []
    for name in sorted(docs, key=lambda n: content_key(repo or {}, n)):
        if act is not None and name not in act:
            continue
        d, rec = docs[name], dict(pack.get(name) or {"kind": "other", "title": "", "basis": "", "copy_of": ""})
        dt = str(d.get("doc_type") or "").upper()
        if name in sched:
            rec.update(kind="endorsement" if dt == "ENDORSEMENT" else "policy", title="",
                       basis="read as the policy schedule")
        kind = rec.get("kind") if rec.get("kind") in ENCLOSURE_KINDS else "other"
        one, many, grp = ENCLOSURE_KINDS[kind]
        title = _s(rec.get("title")) if kind == "other" else ""
        pno = _s((d.get("fields") or {}).get("policy_no")) if dt in _POLICY_TYPES else ""
        out.append({"document": name, "kind": kind, "title": title, "label": title or one,
                    "plural": title or many, "group": grp, "schedule": name in sched,
                    "policy_no": re.sub(r"[^A-Za-z0-9]", "", pno).upper(), "doc_type": dt,
                    "copy_of": (_s(rec.get("copy_of")) if rec.get("copy_of") in docs
                                and (act is None or rec.get("copy_of") in act) else ""),
                    "basis": _s(rec.get("basis"))})
    return out


def _enc_norm(label: Any) -> str:
    """An enclosure line compared by its words: numbering, 'copy of', 'copy' / 'copies' and plurals
    aside ('2. Joint Inspection Reports' == 'Joint inspection report')."""
    words = re.findall(r"[a-z0-9']+", re.sub(r"^\s*\d+[.)]\s*", "", str(label or "")).lower())
    words = [w for w in words if w not in ("copy", "copies", "of", "the", "a", "an")]
    return " ".join(re.sub(r"(?<=[a-z]{3})(?:ies|es|s)$", "", w) for w in words)


def parse_enclosures(text: Any) -> List[str]:
    """The lines of an enclosure list as printed (bullets / numbering aside)."""
    out = [ln.strip(" •-\t") for ln in str(text or "").split("\n") if ln.strip(" •-\t")]
    return [re.sub(r"^\d+[.)]\s*", "", x).strip() for x in out if re.sub(r"^\d+[.)]\s*", "", x).strip()]


def enclosure_entries(catalogue: Sequence[Dict[str, Any]],
                      use: Dict[str, Sequence[str]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """(entries, notes). One entry per KIND of document this report relied upon (`use`: document ->
    the printed components resting on it): several documents of one kind share it ('Joint
    Inspection Reports' when two different reports), a copy never counts twice, a titled document
    of no known kind keeps its own title, the internal link to every source file kept. A document
    on record that nothing printed rests on is named to the surveyor (never listed); so is a relied
    document no longer active, and one whose kind its content does not show."""
    notes: List[str] = []
    by: Dict[str, Dict[str, Any]] = {}
    known = {c["document"] for c in catalogue}
    for i, c in enumerate(catalogue):
        name = c["document"]
        comps = list(use.get(name) or [])
        if not comps and c.get("copy_of") and use.get(c["copy_of"]):
            comps = ["copy of a document relied upon"]
        if not comps:
            notes.append(_note("ENCLOSURE_NOT_RELIED", "'%s' (%s) is on record but no entry of this report rests "
                               "on it - not listed as an enclosure: add it if the assessment relied on it"
                               % (c["label"], name)))
            continue
        key = c["kind"] if not c["title"] else "other:" + _enc_norm(c["title"])
        e = by.setdefault(key, {"key": key, "kind": c["kind"], "title": c["title"], "group": c["group"],
                                "rank": _KIND_RANK.get(c["kind"], 99), "first": i, "documents": [],
                                "copies": [], "components": [], "one": c["label"], "many": c["plural"]})
        (e["copies"] if c.get("copy_of") in known else e["documents"]).append(name)
        e["components"] += [x for x in comps if x not in e["components"]]
        if c["kind"] == "other" and not c["title"]:
            notes.append(_note("ENCLOSURE_UNIDENTIFIED", "'%s' was relied upon (%s) but its kind could not be read "
                               "from its content - listed as '%s': name it" % (name, ", ".join(comps), c["label"])))
    for name, comps in use.items():
        if name not in known:
            notes.append(_note("ENCLOSURE_SOURCE_INACTIVE", "the report relies on '%s' (%s), which is not an active "
                               "document of the case - not listed: Re-Extract" % (name, ", ".join(comps))))
    entries = sorted(by.values(), key=lambda e: (e["group"], e["rank"], e["first"]))
    for e in entries:
        e["label"] = e["many"] if len(e["documents"]) > 1 else e["one"]
        for k in ("one", "many", "first", "rank"):
            e.pop(k, None)
    return entries, notes


def enclosure_merge(listed: Sequence[str], suggestions: Sequence[Dict[str, Any]],
                    basis: Optional[Dict[str, Any]]) -> Tuple[List[str], List[Dict[str, Any]], List[str]]:
    """(printed lines, entries added, notes) for an enclosure list the SURVEYOR edited. Their lines
    print as typed; a suggestion whose key is not in `basis` (the suggestion their list was made
    against) is new evidence and is added after them, named for review -- one already in their list
    (any wording of it) is not repeated, and one they removed never comes back. With no basis the
    list is never extended; a suggestion missing from it is named."""
    lines = list(listed)
    have = {_enc_norm(x) for x in lines}
    keys = (basis or {}).get("keys")
    added, notes = [], []
    for e in suggestions:
        if _enc_norm(e["label"]) in have or _enc_norm(ENCLOSURE_KINDS.get(e["kind"], ("",))[0]) in have:
            continue
        docs = ", ".join(e.get("documents") or [])
        if isinstance(keys, dict) and e["key"] not in keys:
            lines.append(e["label"])
            have.add(_enc_norm(e["label"]))
            added.append(e)
            notes.append(_note("ENCLOSURE_ADDED", "'%s' (%s) is relied upon since your enclosure list was edited - "
                               "added to it: review" % (e["label"], docs)))
        elif not isinstance(keys, dict):
            notes.append(_note("ENCLOSURE_SUGGESTED", "'%s' (%s) is relied upon by this report but is not in your "
                               "enclosure list - review" % (e["label"], docs)))
    if isinstance(keys, dict):
        now = {e["key"] for e in suggestions}
        for k, lbl in keys.items():
            if k not in now and _enc_norm(lbl) in {_enc_norm(x) for x in listed}:
                notes.append(_note("ENCLOSURE_SOURCE_GONE", "'%s' in your enclosure list: the report no longer rests "
                                   "on its document(s) - review" % lbl))
    return lines, added, notes


def enclosure_handover(fields: Dict[str, Any], saved: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[str]]:
    """(fields, keys): the Builder's enclosure list after the evidence moved on -- a READ that saves
    nothing. `fields`: the hand-over (builder_fields); `saved`: the surveyor's saved Builder values
    for this report. A saved list that is an untouched older suggestion shows the current one; a list
    the surveyor EDITED shows their lines plus the suggestions relied upon since (enclosure_merge),
    named in the reconciliation panel. `keys`: what the Builder takes from this hand-over over its
    saved copy."""
    from backend.api.report import _fire_fp, _gc, _replace_notes
    s_text, s_basis = (saved or {}).get(ENCLOSURE_KEY), _jd((saved or {}).get(ENCLOSURE_BASIS_KEY))
    if not isinstance(s_text, str) or not s_basis.get("fp"):
        return fields, []
    now = str((fields or {}).get(ENCLOSURE_KEY) or "")
    if _fire_fp(_gc(s_text)) == s_basis["fp"]:
        return fields, ([ENCLOSURE_KEY, ENCLOSURE_BASIS_KEY] if _fire_fp(_gc(s_text)) != _fire_fp(now) else [])
    sugg = [e for e in _jl((fields or {}).get(SUGGESTIONS_KEY)) if isinstance(e, dict) and e.get("key")]
    lines, added, notes = enclosure_merge(parse_enclosures(s_text), sugg, s_basis)
    if not added:
        return fields, []
    cur = _jd((fields or {}).get(ENCLOSURE_BASIS_KEY))
    out = dict(fields)
    out[ENCLOSURE_KEY] = "\n".join(lines)
    out[ENCLOSURE_BASIS_KEY] = json.dumps({"keys": dict(s_basis.get("keys") or {}, **(cur.get("keys") or {})),
                                           "fp": s_basis["fp"]}, ensure_ascii=False)
    out["_coverage_notes"] = _replace_notes(out.get("_coverage_notes"), (), notes)
    return out, [ENCLOSURE_KEY, ENCLOSURE_BASIS_KEY]


# ═════════════════════════════════════════════════════════════════════════════
# THE TEMPLATE'S STANDARD WORDING -- its variables, read from the facts
# ═════════════════════════════════════════════════════════════════════════════
# A policy occupancy naming a tariff CLASS, not the insured's business: '<class> - Others', 'Others
# (<class>)', 'Other <class>', '... otherwise not provided for', 'Miscellaneous', 'General'. A specific
# class ('Dwellings other than Co-operative Housing Society') is the policy's occupancy as printed.
_GENERIC_OCC_RE = re.compile(
    r"(?i)^\W*(?:[\w&/.,' ]+?\s*[-–:(/]\s*)?others?\W*$|^\W*others?\b|\botherwise\s+not\s+provided\b|"
    r"^\W*(?:misc(?:ellaneous)?|general|not\s+specified|as\s+per\s+(?:proposal|schedule))\W*$")
# '... operates a hardware store at ...', '... is engaged in the business of ...' (Nature of Business)
_BIZ_RE = re.compile(
    r"\b(?:operates|operating|runs|running|owns|carries\s+on|conducts|is\s+engaged\s+in|deals\s+in|trades\s+in)"
    r"\s+(?:a|an|the|its|his|her|their)?\s*(?:business\s+of\s+)?([A-Za-z][A-Za-z&\s-]{2,50}?)"
    r"(?=\s+(?:at|in|from|since|with|having|for|on|which|that)\b|[.,;(]|$)", re.I)


def generic_occupancy(occupancy: Any) -> bool:
    return bool(_GENERIC_OCC_RE.search(_s(occupancy)))


def insured_business(raw: Dict[str, Any]) -> str:
    """The insured's business as the evidence states it: the Fire semantic record's short phrase, else
    what About the Insured / Nature of Business say the insured is engaged in / operates. '' when none
    states one -- never guessed."""
    from backend.api import report as R
    biz = R._fire_business(_jd(raw.get("fire_semantic")), raw)
    if not biz:
        m = _BIZ_RE.search(re.sub(r"<[^>]+>", " ", R._gc(raw.get(NATURE_OF_BUSINESS_KEY))))
        biz = m.group(1).strip() if m else ""
    return re.sub(r"^(?:the|a|an)\s+", "", _s(biz), flags=re.I)


# the documented peril as the liability sentence words it (storm family: the word the record uses)
_PERIL_ORDER = ("storm", "flood", "fire", "lightning", "water_damage", "burglary", "earthquake", "impact",
                "explosion", "riot_malicious", "aircraft", "landslide", "missile")
_PERIL_WORDS = {"flood": "water inundation", "fire": "fire", "lightning": "lightning",
                "water_damage": "bursting / overflowing of water tanks or pipes", "burglary": "burglary",
                "earthquake": "earthquake", "impact": "impact damage", "explosion": "explosion",
                "riot_malicious": "riot / malicious damage", "aircraft": "aircraft damage",
                "landslide": "landslide / subsidence", "missile": "missile testing operations"}
_STORM_WORD_RE = re.compile(r"\b(cyclone|hurricane|typhoon|tornado|tempest|storm|gale)", re.I)


def peril_phrase(raw: Dict[str, Any]) -> str:
    """The loss's peril(s) as the case's evidence records them (narrative_guard.perils_of: the claim
    documents' cause first, else the case record's), worded for the liability sentence: 'water
    inundation', 'cyclone and water inundation'. '' when nothing records a peril -- never the
    department or the template."""
    from backend.rag.narrative_guard import perils_of
    per = perils_of(raw or {})
    txt = " ".join(str((raw or {}).get(k) or "") for k in ("_fire_documented_cause", "cause_of_loss_short",
                                                            "_fire_loss_brief", "cause_of_loss_brief"))
    words = []
    for p in _PERIL_ORDER:
        if p in per:
            m = _STORM_WORD_RE.search(txt) if p == "storm" else None
            words.append(m.group(1).lower() if m else ("storm" if p == "storm" else _PERIL_WORDS[p]))
    return (", ".join(words[:-1]) + " and " + words[-1]) if len(words) > 1 else (words[0] if words else "")


def within_period(loss: str, start: str, end: str) -> Optional[bool]:
    """Whether the date of loss (dd-mm-yyyy) lies inside the policy period; None when any is unknown."""
    try:
        d, a, b = (datetime.strptime(_s(x), "%d-%m-%Y") for x in (loss, start, end))
    except ValueError:
        return None
    return a <= d <= b


_YES_RE = re.compile(r"(?i)^\s*(?:yes|y|true|confirmed|received)\s*$")
_NO_RE = re.compile(r"(?i)^\s*(?:no|n|false|not received|declined)\s*$")
_DEAD_ROW_RE = re.compile(r"(?i)\b(?:dead|slow[\s-]*moving|non[\s-]*moving)\b")


def dead_stock_pct(entered: Any) -> str:
    """The surveyor's own dead-stock percentage ('5' / '5%' / '5 %' -> '5%'); '' when none is entered.
    NEVER the policy excess percentage: an excess and a slow-moving allowance are separate deductions."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%?\s*", _s(entered))
    return (m.group(1) + "%") if m else ""


def dead_stock_in_adjustment(rows: Sequence[Dict[str, Any]]) -> bool:
    """Whether the surveyor's Adjustment of Loss carries a dead / slow-moving / non-moving stock row."""
    return any(_DEAD_ROW_RE.search(" ".join(_s(v) for v in (r or {}).values())) for r in rows or [])


def entered_date(v: Any) -> str:
    """dd-mm-yyyy of a date the surveyor entered ('' when it is no calendar date)."""
    from backend.api import report as R
    t = _s(v)
    d = (R._fire_date(t) or t) if t else ""
    try:
        datetime.strptime(d, "%d-%m-%Y")
    except ValueError:
        return ""
    return d


def overall_remark(cause: str, coverage: Any, basis: Any, net: Any, shared: Any, consent: Any,
                   report_date: str) -> Tuple[str, List[Tuple[str, str]]]:
    """(text, [(code, detail)]) -- the surveyor's two-paragraph Remark on Overall Survey with each
    conclusion printed only when ESTABLISHED: coverage + admissibility only on the surveyor's coverage
    confirmation WITH its documented basis; the Net Adjusted Loss only as the surveyor entered it; the
    assessment 'shared' only with the mail's real date (never after the report's own date); the
    insured's consent only when recorded as received. Every other conclusion is the red slot. Pure."""
    from backend.rag.report_text import fmt_money
    issues: List[Tuple[str, str]] = []
    cz = _s(cause) or USER_FILL
    if _YES_RE.match(_s(coverage)) and _s(basis):
        p1 = REMARK_P1_INTRO + REMARK_P1_COVERED.format(cause=cz)
    else:
        p1 = REMARK_P1_INTRO + REMARK_P1_OPEN.format(cause=cz, fill=USER_FILL)
        issues.append(("COVERAGE_UNCONFIRMED", (
            "coverage is recorded as confirmed without its documented basis" if _YES_RE.match(_s(coverage))
            else "the coverage of the peril and the admissibility of the claim are not confirmed")
            + " - the remark states no coverage / admissibility conclusion until the surveyor records them"))
    n = _s(net)
    p2 = REMARK_P2_NET.format(net=re.sub(r"^\s*Rs\.?\s*", "", fmt_money(n)) if re.search(r"\d", n) else USER_FILL)
    d = entered_date(shared)
    try:
        future = bool(d) and datetime.strptime(d, "%d-%m-%Y") > datetime.strptime(_s(report_date), "%d-%m-%Y")
    except ValueError:
        future = False
    if future:
        issues.append(("CONSENT_DATE_FUTURE", "the assessment-shared date %s is after the report date %s - it is "
                       "never printed as an event already completed" % (d, report_date)))
        d = ""
    if d:
        p2 += REMARK_P2_SHARED.format(date=d) + (
            REMARK_P2_CONSENT if _YES_RE.match(_s(consent)) else REMARK_P2_AWAITED if _NO_RE.match(_s(consent))
            else REMARK_P2_CONSENT_OPEN.format(fill=USER_FILL))
    else:
        p2 += REMARK_P2_UNSHARED.format(fill=USER_FILL)
        if _YES_RE.match(_s(consent)):
            issues.append(("CONSENT_UNSUPPORTED", "the insured's consent is recorded but no date the assessment "
                           "was shared on - the consent is not printed"))
    return p1 + "\n\n" + p2, issues


_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_RS_RE = re.compile(r"(?:Rs\.?|INR|₹)\s*([\d,]+(?:\.\d+)?)", re.I)


def applicable_excess(raw: Dict[str, Any]) -> Dict[str, Any]:
    """{status: one | none | several, amount, percent, text, document}: the ONE excess provision the
    policy decision found APPLICABLE to this loss (fire_excess_rows: policy_decision or the surveyor's
    selection) -- 'Rs. 5,000' for a fixed excess, the clause as printed for a percentage one ('5% of
    claim amount subject to minimum Rs. 10,000'), its percentage. Nothing is picked among several."""
    from backend.rag.report_text import money_in_text
    rows = [r for r in _jl(raw.get("fire_excess_rows")) if isinstance(r, dict) and _s(r.get("text"))]
    texts = list(dict.fromkeys(_s(r["text"]) for r in rows))
    if len(texts) != 1:
        return {"status": "several" if texts else "none", "amount": "", "percent": "", "text": " / ".join(texts),
                "document": ""}
    t = texts[0]
    pct = _PCT_RE.search(t)
    rs = _RS_RE.search(t)
    if pct:
        amount = money_in_text(re.sub(r"(?i)^\s*(?:excess|deductible)\s*[:\-–]\s*", "", t)).strip().rstrip(".")
    else:
        amount = _money(rs.group(1)) if rs else ""
    return {"status": "one" if amount else "none", "amount": amount, "percent": (pct.group(1) + "%") if pct else "",
            "text": t, "document": _s(rows[0].get("source_file"))}


def stock_involved(items: Sequence[Dict[str, Any]], raw: Dict[str, Any], nature: str = "") -> Optional[bool]:
    """Whether the affected property holds STOCK: an affected item of the stock category, the semantic
    record's insured category / damaged items, or the Nature & Extent naming stock. False only when
    the affected property is KNOWN (items or the semantic record) and none of it is stock; None when
    nothing tells."""
    if any(item_category(it.get("item"), " ".join(_s(it.get(k)) for k in ("specification", "category"))) == "stock"
           for it in items or []):
        return True
    pm = _jd(_jd(raw.get("fire_semantic")).get("property_match"))
    sem = " ".join(_s(pm.get(k)) for k in ("insured_category", "damaged_items"))
    if "stock" in categories(sem) or "stock" in categories("" if nature == USER_FILL else nature):
        return True
    return False if (items or sem.strip()) else None


def water_reading(record: Any) -> Optional[Tuple[str, str]]:
    """(value, unit) of the water level the FSR's water section GROUNDED in a document (fire_sections:
    its quote on its page) -- one numeric reading (several readings agreeing are one); None otherwise."""
    rd = []
    for f in _jd(record).get("facts") or []:
        if not (isinstance(f, dict) and f.get("grounded") and str(f.get("status") or "present") != "absent"):
            continue
        v, u = _s(f.get("value")), _s(f.get("unit")).lower().rstrip(".")
        if not re.fullmatch(r"\d+(?:\.\d+)?", v) or not u:
            continue
        u = ({"ft": "feet", "feet": "feet", "foot": "feet", "inch": "inches", "inches": "inches", "in": "inches"}
             .get(u, u))
        rd.append((v, "foot" if u == "feet" and float(v) == 1 else u))
    rd = list(dict.fromkeys(rd))
    return rd[0] if len(rd) == 1 else None


def with_water_opening(text: str, record: Any) -> str:
    """Circumstances of Loss OPENS with the recorded water height (the template's standard opening):
    the model's own opening sentence wherever it put it moves to the front; none written -> the standard
    opening from the grounded reading. Unchanged without one grounded reading."""
    from backend.rag.report_text import split_sentences
    t = str(text or "").strip()
    rd = water_reading(record)
    if not t or not rd or t.lower().startswith(WATER_OPENING.lower()):
        return text
    paras = [p.strip() for p in re.split(r"\n\s*\n", t) if p.strip()]
    opening = "%s %s %s." % (WATER_OPENING, rd[0], rd[1])
    for i, p in enumerate(paras):
        sents = split_sentences(p)
        hit = next((j for j, s in enumerate(sents) if s.strip().lower().startswith(WATER_OPENING.lower())), None)
        if hit is not None:
            opening = sents[hit].strip()
            left = " ".join(s.strip() for j, s in enumerate(sents) if j != hit).strip()
            paras = paras[:i] + ([left] if left else []) + paras[i + 1:]
            break
    return "\n\n".join([(opening + " " + paras[0]) if paras else opening] + paras[1:])


# ═════════════════════════════════════════════════════════════════════════════
# THE MODEL (both renderers) + THE BUILDER HAND-OVER
# ═════════════════════════════════════════════════════════════════════════════
# The template's single-value rows, in its order: (template label, model key). The DOCX filler
# finds each row by this label in the template itself; the PDF draws them in this order.
PART1 = (("Insurance Company", "insurance_company"), ("Surveyor Reference Number", "ref_no"),
         ("Claim Number", "claim_no"), ("Date of Loss", "date_of_loss"),
         ("Date of Intimation", "date_of_intimation"), ("Date of Surveyor Appointment", "appointment_date"),
         ("Surveyor Contact Person", "contact_person"), ("Contact Number", "contact_number"))
BANK = (("Bank Name", "bank_name"), ("Bank Account Number", "bank_account_no"),
        ("Bank Branch Name", "bank_branch"), ("CC Limit / Loan amount", "cc_limit"))
POLICY = (("Insured's Name", "insured_name"), ("Place of Loss Detailed Address", "loss_address"),
          ("Pin Code", "pin_code"), ("Risk Location", "risk_location"), ("Type of Policy", "policy_type"),
          ("Insurance Policy Number", "policy_no"), ("Occupancy", "occupancy"))
SURVEY = (("Nature of Business", "nature_of_business"), ("Circumstances of Loss", "circumstances"),
          ("Cause of Loss", "cause"), ("Nature & Extent of damage", "nature_extent"),
          ("Water level inside the premises", "water_level"), ("Insured's Claimed Amount", "claimed_amount"),
          ("Our comment on Liability", "liability_comment"), ("Dead Stock, Slow moving factor", "dead_stock"),
          ("Salvage Component", "salvage"))
TAIL = (("Hypothecation Clause", "hypothecation_clause"), ("Endorsements", "endorsements"))
CLOSE = (("Enclosures Documents", "enclosures"), ("Remark on Overall Survey", "overall_remark"))
HEADINGS = ("Hypothecations / Loan Particulars", "Insurance Policy Particulars", "Adjustment of loss")
# multi-paragraph prose rows (left-aligned paragraphs; never a line break inside one)
PROSE_ROWS = ("nature_of_business", "circumstances", "cause", "nature_extent", "water_level",
              "liability_comment", "dead_stock", "salvage", "hypothecation_clause", "endorsements",
              "overall_remark", "loss_address", "risk_location")


def norm_label(v: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(v or "").lower()).strip()


def _rows_of(raw: Any, cols: Sequence[str]) -> List[Dict[str, str]]:
    rows = []
    for r in _jl(raw):
        if isinstance(r, dict):
            rows.append({c: _s(r.get(c)) for c in cols})
        elif isinstance(r, (list, tuple)):
            rows.append({c: _s(r[i]) if i < len(r) else "" for i, c in enumerate(cols)})
    return rows


def _filled(rows: List[Dict[str, str]]) -> List[Dict[str, str]]:
    return [r for r in rows if any(v for v in r.values())]


def compose(report: Dict[str, Any]) -> Dict[str, Any]:
    """The complete Bajaj General Fire FSR model + its provenance. Pure; zero AI. Every value the
    report prints, the Builder key it comes from, and the surveyor-only notes (never printed)."""
    from backend.api import report as R
    raw = dict((report or {}).get("raw_fields") or {})
    prov = {k: (dict(v) if isinstance(v, dict) else v)
            for k, v in ((report or {}).get("field_provenance") or {}).items()}
    # API display precedence (the Fire department's rule): the case record's values print in their
    # fields; only an attributed override record prints another. On this composition's copies.
    changed = R.fire_api_display(raw, prov)
    if changed:
        raw.update(R._apply_fmt({k: raw[k] for k in changed if k in raw}))
    hdr = (report or {}).get("header_overrides") or raw.get("_header_overrides") or {}
    hdr = _jd(hdr) if isinstance(hdr, str) else (hdr if isinstance(hdr, dict) else {})
    seed = _jd(raw.get("_fire_seed"))
    P: List[Dict[str, str]] = []
    V: Dict[str, str] = {}
    notes: List[str] = []
    use: Dict[str, List[str]] = {}            # document -> the printed components resting on it (enclosures)

    def rely(doc, what):
        doc = _s(doc)
        if doc and doc.lower() not in ("case record", "the case record") and what not in use.setdefault(doc, []):
            use[doc].append(what)

    def rec(field, value, source, doc="", kind=""):
        P.append({"field": field, "value": value, "source": source, "source_document": doc,
                  "deterministic_or_llm": kind})
        return value

    def typed(key):
        return str((prov.get(key) or {}).get("source") or "") in ("manual", "user", "user_saved")

    def edited(key):
        """The surveyor's own value of a derived key ('' while it is the value the Builder was
        handed): a table is read cell by cell, never through the text backstop as one line."""
        v = (R._gc_payload if key in TABLE_KEYS else R._gc)(raw.get(key)).strip()
        if v in ("[]", "{}"):
            v = ""
        return v if v and R._fire_fp(v) != seed.get(key) else ""

    def derived(key, computed, label, source, doc=""):
        e = edited(key)
        if e:
            V[key] = e
            return rec(label, e, "USER", "Report Builder edit", "user_edit")
        V[key] = computed
        return rec(label, computed or USER_FILL, source if computed else "missing", doc,
                   "deterministic" if computed else "user_fill")

    def manual(key, label):
        v = R._gc(raw.get(key)).strip()
        return rec(label, v or USER_FILL, "USER" if v else "missing", "Report Builder" if v else "",
                   "user_edit" if v else "user_fill")

    def prose(key, label, *titles):
        v = R._gc(raw.get(key)).strip()
        if not v:
            return rec(label, USER_FILL, "missing", "the narrative is not prepared / nothing recorded", "user_fill")
        paras = R._fire_drop_title(R._fire_paras(v, typed(key)), *titles)
        src = R._fire_source(prov, key)
        return rec(label, "\n\n".join(paras) or USER_FILL, "USER" if typed(key) else src[0],
                   src[1], "user_edit" if typed(key) else "llm_narrative")

    # ── Survey Report (first part) ───────────────────────────────────────────
    date = R._fire_hdr(hdr, "date") or _s((report or {}).get("issue_date")) or issue_date()
    date = R._fire_date(date) or date
    rec("Survey Report Date", date, "USER" if R._fire_hdr(hdr, "date") else "DETERMINISTIC",
        "header override" if R._fire_hdr(hdr, "date") else "the date of issue (Asia/Kolkata)", "deterministic")
    received = manual("bfsr_report_received_date", "Report Received Date")
    received = R._fire_date(received) if received != USER_FILL else received
    ref = (R._fire_hdr(hdr, "ref_no") or R._gc(raw.get("ref_no") or raw.get("akg_ref"))).strip()
    rec("Surveyor Reference Number", ref or USER_FILL, "API" if ref else "missing", "case reference (jobNo)")
    claim, cres = R.report_claim_no(raw, prov, hdr, api_first=True)
    if cres.get("status") == "conflict":
        notes.append(_note("CLAIM_NO_CONFLICT", str(cres.get("basis") or "claim numbers compete for this policy")))
    rec("Claim Number", claim or USER_FILL, "API" if claim else "missing", str(cres.get("basis") or ""))
    dol = R._fire_date(raw.get("date_of_loss")) if R._gc(raw.get("date_of_loss")).strip() else ""
    doi = R._fire_date(raw.get("date_of_intimation")) if R._gc(raw.get("date_of_intimation")).strip() else ""
    rec("Date of Loss", dol or USER_FILL, R._fire_source(prov, "date_of_loss")[0] if dol else "missing")
    rec("Date of Intimation", doi or USER_FILL, R._fire_source(prov, "date_of_intimation")[0] if doi else "missing")
    # the APPOINTMENT: the case record's (website API) survey date -- this template's rule; none on
    # the case record -> the surveyor's (a document's date is never put in its place)
    sdate = R.api_value(raw, prov, "date_of_survey")
    appoint = derived("bfsr_appointment_date", (R._fire_date(sdate) or "") if sdate else "",
                      "Date of Surveyor Appointment", "API", "the case record's survey date (surveyDate)")
    # the SURVEYOR's contact: the template's standard values
    derived("bfsr_contact_person", CONTACT_PERSON, "Surveyor Contact Person", "TEMPLATE", "standard value")
    derived("bfsr_contact_number", CONTACT_NUMBER, "Contact Number", "TEMPLATE", "standard value")

    # ── Hypothecations / Loan Particulars ────────────────────────────────────
    insured_line = R._party_caps(R._gc(R.canonical_party(raw.get("insured")))).split("\n")[0].strip()
    bank_reads = _jl(raw.get(BANK_CANDIDATES_KEY))
    bank = bank_choice(bank_reads, insured_line)
    notes += bank["notes"]
    sel = bank["selected"]
    bdoc = "%s (%s, page %s)" % (sel.get("document"), str(sel.get("kind") or "").replace("_", " "),
                                 sel.get("page")) if sel else ""
    derived("bfsr_bank_name", _title(sel.get("bank_name") or "", _BANK_KEEP) if sel else "", "Bank Name",
            "CLAIM DOCUMENT", bdoc)
    derived("bfsr_bank_account_no", sel.get("account_number") or "", "Bank Account Number", "CLAIM DOCUMENT", bdoc)
    derived("bfsr_bank_branch", _title(sel.get("branch") or "") if sel else "", "Bank Branch Name",
            "CLAIM DOCUMENT", bdoc)
    for key, f in (("bfsr_bank_name", "bank_name"), ("bfsr_bank_account_no", "account_number"),
                   ("bfsr_bank_branch", "branch")):
        if sel and not edited(key):
            rely((sel.get("sources") or {}).get(f), "bank details")
    # the CC limit / loan amount: the credit facility the bank's own documents print for this account
    loan = loan_limit(bank_reads, sel.get("account_number") or "")
    notes += loan["notes"]
    derived("bfsr_cc_limit", loan["value"], "CC Limit / Loan amount", "CLAIM DOCUMENT", loan["basis"])
    if loan["value"] and not edited("bfsr_cc_limit"):
        for d in loan["documents"]:
            rely(d, "cc limit / loan amount")

    # ── Insurance Policy Particulars ─────────────────────────────────────────
    rec("Insured's Name", insured_line or USER_FILL, R._fire_source(prov, "insured")[0] if insured_line else "missing")
    api_place = R._fire_api_text(raw, prov, "location_of_loss")
    docs_place = []
    if str((prov.get("fire_loss_location") or {}).get("source") or "").startswith("repo:"):
        docs_place.append((R._gc(raw.get("fire_loss_location")), str(prov["fire_loss_location"]["source"])[5:]))
    docs_place += [(R._gc(r.get("value")), _s(r.get("document"))) for r in _jl(raw.get("_incident_locations"))
                   if isinstance(r, dict) and _s(r.get("value"))]
    la = loss_address(api_place or ("" if docs_place else R._gc(raw.get("fire_loss_location") or raw.get("location_of_loss"))),
                      docs_place)
    notes += la["notes"]
    place = derived("bfsr_loss_address", _addr(la["value"]) if la["value"] else "",
                    "Place of Loss Detailed Address", "API" if la["source"] == "case record" else "CLAIM DOCUMENT",
                    la["basis"])
    if la["value"] and la["source"] != "case record" and not edited("bfsr_loss_address"):
        rely(la["source"], "place of loss")

    def repo_doc(key):
        """The document a field was read from (provenance 'repo:<document>'), '' otherwise."""
        src = str((prov.get(key) or {}).get("source") or "")
        return src[5:] if src.startswith("repo:") else ""
    risk_all = _addr(raw.get("fire_risk_location"))
    risk_ref = bool(risk_all and re.search(
        r"^\s*(?:as\s+per|refer\s+(?:to\s+)?|see)\s+(?:the\s+)?(?:attached\s+)?(?:annexure|schedule)\b", risk_all, re.I))
    risk_pick = R._relevant_risk_locations(R._gc(raw.get("fire_risk_location")), place if place != USER_FILL else "")
    risk = (_addr(risk_pick) if risk_pick else risk_all) if not risk_ref else risk_all
    # the insurer's own office is never the insured risk (a schedule prints both near its top)
    ins_addr = "\n".join(R._gc(raw.get("insurer")).split("\n")[1:])
    if risk and ins_addr.strip():
        from backend.rag.loc_match import location_match
        if location_match(risk, ins_addr)[0] and set(pins(risk)) & set(pins(ins_addr)):
            notes.append(_note("RISK_LOCATION_REVIEW", "the risk location read from the policy ('%s') is the "
                               "insurer's office address - not printed" % risk))
            risk = ""
    if risk_all and not risk_pick and len(R._loc_candidates(R._gc(raw.get("fire_risk_location")))) > 1:
        notes.append(_note("RISK_LOCATION_REVIEW", "the policy schedules several risk locations and none is "
                           "established as the place of loss - all are shown for the surveyor's confirmation"))
    risk = derived("bfsr_risk_location", risk, "Risk Location", "POLICY", "policy schedule (risk location)")
    if risk and risk != USER_FILL and not edited("bfsr_risk_location"):
        rely(repo_doc("fire_risk_location"), "risk location")
    pc = pin_code(place if place != USER_FILL else "", risk if risk != USER_FILL else "")
    notes += pc["notes"]
    derived("bfsr_pin_code", pc["value"], "Pin Code", "DETERMINISTIC", pc["basis"])
    from backend.rag import policy_particulars as _ppm
    pp = _ppm.loads(raw.get(_ppm.PARTICULARS_KEY))
    ptype = R._smart_caps(R._gc(_ppm.report_policy_type(raw, pp, prov, api_first=True)), True).strip().rstrip(".,")
    rec("Type of Policy", ptype or USER_FILL, R._fire_source(prov, "type_of_policy")[0] if ptype else "missing")
    pno = (R._fire_api_text(raw, prov, "policy_no") or R._gc(hdr.get("policy_no") or raw.get("policy_no"))).split("\n")[0].strip()
    rec("Insurance Policy Number", pno or USER_FILL, R._fire_source(prov, "policy_no")[0] if pno else "missing")
    occ = R._gc(raw.get("fire_policy_occupancy")).strip()
    if R._FIRE_OCC_BLANK_RE.match(occ.rstrip(".")):
        occ = ""
    biz = insured_business(raw)
    biz_v = " ".join(w[:1].upper() + w[1:] for w in biz.split())
    if occ and biz_v and generic_occupancy(occ):
        # a policy occupancy naming only a tariff CLASS ('Shops-Others') says nothing of the business:
        # the insured's business as the documents state it prints instead
        notes.append(_note("OCCUPANCY_GENERIC", "the policy prints the occupancy '%s' (a general class) - the "
                           "insured's business as the documents state it ('%s') is printed" % (occ, biz)))
        occ = ""
    occ_v = _title(occ) if occ else biz_v
    occupancy = derived("bfsr_occupancy", occ_v, "Occupancy", "POLICY" if occ else "CLAIM DOCUMENT",
                        "occupancy printed in the policy" if occ else "the insured's business as the documents state it")
    if occ and not edited("bfsr_occupancy"):
        rely(repo_doc("fire_policy_occupancy"), "occupancy")
    per = R._dates_in(raw.get("policy_period"))
    start, end = ((per[0].strftime("%d-%m-%Y"), per[-1].strftime("%d-%m-%Y")) if len(per) >= 2 else
                  (per[0].strftime("%d-%m-%Y"), "") if per else ("", ""))
    rec("Policy Period - Start Date", start or USER_FILL, R._fire_source(prov, "policy_period")[0] if start else "missing")
    rec("Policy Period - End Date", end or USER_FILL, R._fire_source(prov, "policy_period")[0] if end else "missing")

    # ── Section-wise Sum Insured, with the damaged property's recorded condition ──
    sit = si_table(raw)
    notes += sit["notes"]
    items = item_rows(raw)
    dm = damage_remarks(sit["rows"], items)
    notes += dm["notes"]
    computed_si = [{"description": _label(r["description"]) + (
                        " (%s)" % (r["value_type"] or {"sub_limit": "sub-limit", "declared_value": "declared value"}
                                   .get(r["value_kind"], "limit")) if r["kind"] == "limit" else ""),
                    "amount": _amount_text(r["amount"]) if r["amount"] else "",
                    "remark": dm["remarks"].get(i, ""), "level": r["level"], "kind": r["kind"],
                    "counted": r.get("counted", False), "section": r["section"],
                    "source_file": r["source_file"], "source_pages": r["source_pages"]}
                   for i, r in enumerate(sit["rows"])]
    si_edit = edited("bfsr_si_rows")
    if si_edit:
        si_rows = [dict(r) for r in _jl(si_edit) if isinstance(r, dict)]
        V["bfsr_si_rows"] = si_edit
        rec("Section Wise Sum Insured", "%d row(s)" % len(si_rows), "USER", "Report Builder edit", "user_edit")
    else:
        si_rows = computed_si
        V["bfsr_si_rows"] = json.dumps(computed_si, ensure_ascii=False)
        for r in computed_si:
            rec("Sum Insured: " + r["description"], r["amount"], "POLICY", r["source_file"], "deterministic")
            if r["remark"]:
                rec("Sum Insured remark: " + r["description"], r["remark"], "DETERMINISTIC",
                    "affected items joined to their scheduled category (preliminary, not a coverage decision)",
                    "deterministic")
    si_total = derived("bfsr_si_total", sit["total"], "Total Sum Insured", "POLICY", sit["total_basis"])
    for r in si_rows:                          # a printed schedule row rests on the document it was read from
        if _s(r.get("description")) and _s(r.get("description")) != USER_FILL:
            rely(r.get("source_file"), "sum insured")
    remarks_txt = " ".join(_s(r.get("remark")) for r in si_rows).lower()
    for it in items:                           # the damaged property a printed remark names
        if _s(it.get("item")) and _s(it.get("item")).lower() in remarks_txt:
            rely(it.get("source_document"), "damaged items")

    # ── Survey particulars (second part) ─────────────────────────────────────
    nob = prose(NATURE_OF_BUSINESS_KEY, "Nature of Business", "NATURE OF BUSINESS")
    circ = prose("fire_circumstances", "Circumstances of Loss", "CIRCUMSTANCES OF LOSS")
    # the template's standard Cause of Loss (no model call writes it)
    cause = derived("bfsr_cause", CAUSE_TEXT, "Cause of Loss", "TEMPLATE", "standard wording")
    ned = prose("fire_nature_extent", "Nature & Extent of Damage", "NATURE & EXTENT OF DAMAGE",
                "NATURE AND EXTENT OF DAMAGE")
    for gap in nature_extent_gaps(ned, items):
        notes.append(_note("NATURE_EXTENT_INCOMPLETE", gap + " in Nature & Extent of damage - review"))
    water = prose(WATER_KEY, "Water level inside the premises", "WATER LEVEL INSIDE THE PREMISES", "WATER LEVEL")
    # the narrative rests on the documents its PRINTED sentences are supported by (the evidence
    # contract's support record): the ONE document whose own text records a whole sentence (a copy
    # and its original are one), the statement an attributed claim was located in, a claim's located
    # document that also records its sentence; a sentence no single document records credits a located
    # document only on two of the claim's own words in its excerpt (a bare figure matching elsewhere --
    # the first of several documents printing it -- is no reliance)
    cat = [c for c in _jl(raw.get(DOCUMENTS_KEY)) if isinstance(c, dict) and c.get("document")]
    orig = {c["document"]: c["copy_of"] for c in cat if c.get("copy_of")}
    _flat = lambda t: re.sub(r"[\W_]+", " ", str(t or "")).strip().lower()
    printed_prose = {NATURE_OF_BUSINESS_KEY: ("nature of business", nob),
                     "fire_circumstances": ("circumstances of loss", circ),
                     "fire_nature_extent": ("nature & extent of damage", ned), WATER_KEY: ("water level", water)}
    for s in _jd(raw.get("_narrative_support")).get("sentences") or []:
        what, txt = printed_prose.get(str((s or {}).get("section") or ""), ("", USER_FILL))
        if not what or txt == USER_FILL or s.get("status") != "kept" or _flat(s.get("text")) not in _flat(txt):
            continue
        recd = list(dict.fromkeys(orig.get(d, d) for d in s.get("recorded_docs") or [] if _s(d)))
        docs = recd if len(recd) == 1 else []
        for c in s.get("claims") or []:
            d, ct = _s((c or {}).get("source_document")), str((c or {}).get("claim_text") or "")
            if not d or d.lower() == "case record" or c.get("support_type") not in (
                    "SUPPORTED", "ATTRIBUTED_TESTIMONY", "DERIVED"):
                continue
            words = set(re.findall(r"[a-z]{5,}", ct.lower())) - _COMMON_WORDS
            shared = words & set(re.findall(r"[a-z]{5,}", str(c.get("source_excerpt") or "").lower()))
            if (c.get("support_type") == "ATTRIBUTED_TESTIMONY" or orig.get(d, d) in recd
                    or (not recd and len(shared) >= 2)):
                docs.append(d)
        for d in docs:
            rely(d, what)
    if water != USER_FILL and not typed(WATER_KEY):
        for f in _jd(raw.get(WATER_FACTS_KEY)).get("facts") or []:
            if isinstance(f, dict) and f.get("grounded") and _s(f.get("value")) and _s(f.get("value")) in water:
                rely(f.get("document"), "water level")
    # the case record's ESTIMATED loss (estimatedLoss) -- never the formal claim, an assessment
    # or a reserve; a formal claim of another figure is named for the surveyor
    from backend.rag.report_text import fmt_money
    src_l = str((prov.get("md_intimated_loss") or {}).get("source") or "")
    est = (fmt_money(R._gc(raw.get("md_intimated_loss")))
           if src_l in ("website_api", "api", "authorized_override", "manual", "user", "user_saved")
           and re.search(r"\d", R._gc(raw.get("md_intimated_loss"))) else "")
    rec("Insured's Claimed Amount", est or USER_FILL, "API" if src_l in ("website_api", "api") else
        ("USER" if est else "missing"), "estimatedLoss (the case record's estimated loss)" if est else "")
    bill = R._gc(raw.get("claim_bill_amount")).strip()
    if est and re.search(r"\d", bill):
        from backend.rag.repo_fill import _amount_value
        if _amount_value(bill) is not None and _amount_value(bill) != _amount_value(R._gc(raw.get("md_intimated_loss"))):
            notes.append(_note("CLAIM_AMOUNT_DIFFERS", "the case record's estimated loss %s is printed as the "
                               "insured's claimed amount; a formal claim of %s is on record (%s) - review"
                               % (est, fmt_money(bill), R._fire_source(prov, "claim_bill_amount")[1] or "documents")))
    if re.search(r"\d", bill):                 # the insured's formal claim this report assesses
        rely(repo_doc("claim_bill_amount"), "insured's claim")
    # ── Our comment on Liability / Dead Stock: the template's standard sentences, their variables
    #    from the facts -- the documented peril, the date of loss against the policy period, the ONE
    #    excess provision the policy decision found applicable (its amount, its percentage)
    words, inside, ex = peril_phrase(raw), within_period(dol, start, end), applicable_excess(raw)
    if inside is not True:
        notes.append(_note("POLICY_PERIOD_REVIEW", (
            "the date of loss %s lies outside the policy period printed (%s to %s)" % (dol, start, end)
            if inside is False else "the date of loss or the policy period is not established")
            + " - 'during the policy period' in the liability comment is left to the surveyor"))
    if ex["status"] == "several":
        notes.append(_note("EXCESS_WHICH", "several excess provisions are decided applicable to this loss (%s) - "
                           "the liability comment names none: the surveyor states it" % ex["text"]))
    liab = derived("bfsr_liability_comment", LIABILITY_TEXT.format(
        cause=words or USER_FILL, period=" during the policy period" if inside else " " + USER_FILL,
        excess=ex["amount"] or "Rs. " + USER_FILL), "Our comment on Liability", "TEMPLATE",
        "standard wording (the documented peril, the policy period, the applicable excess)")
    if ex["amount"] and not edited("bfsr_liability_comment"):
        rely(ex["document"], "applicable excess")
    # dead stock: an allowance on STOCK -- none among the affected property, the row is not applicable
    has_stock = stock_involved(items, raw, ned)
    #    the allowance's percentage is the SURVEYOR's own entry -- never the policy excess percentage
    #    (separate deductions); 'has been considered' needs it in the Adjustment of Loss
    salv = manual("bfsr_salvage", "Salvage Component")
    var_rows = _filled(_rows_of(raw.get("bfsr_var_rows"), VAR_COLS))
    adj_rows = _filled(_rows_of(raw.get("bfsr_adjustment_rows"), ADJ_COLS))
    dpct = dead_stock_pct(raw.get(DEAD_STOCK_PCT_KEY))
    dead = derived("bfsr_dead_stock", DEAD_STOCK_NA if has_stock is False else DEAD_STOCK_TEXT.format(
        pct=dpct or USER_FILL), "Dead Stock, Slow moving factor", "USER" if dpct else "TEMPLATE",
        ("standard wording (the surveyor's dead-stock percentage)" if dpct else
         "standard wording (the dead-stock percentage is the surveyor's)") if has_stock is not False
        else "no stock among the affected property")
    if re.search(r"(?i)has been considered", dead) and USER_FILL not in dead and not dead_stock_in_adjustment(adj_rows):
        notes.append(_note("DEAD_STOCK_NOT_IN_ADJUSTMENT", "the dead-stock row says a deduction 'has been "
                           "considered' but no Adjustment of Loss row carries it - add the row or edit the sentence"))
    heads = [R._gc(x) for x in _jl(raw.get("bfsr_adjustment_headers"))]
    heads = [heads[i] if i < len(heads) and heads[i] is not None else d for i, d in enumerate(ADJ_HEADERS)]
    # ── Enclosures: the documents relied upon, by professional name ─────────
    # the policy terms: every schedule document of THIS policy (its endorsements included) once a
    # printed policy value rests on one of them -- another policy's never
    pkey = re.sub(r"[^A-Za-z0-9]", "", pno).upper()
    if pkey and any(c.get("schedule") and c["document"] in use for c in cat):
        for c in cat:
            cp = str(c.get("policy_no") or "")
            if c.get("schedule") and cp and (cp.startswith(pkey) or pkey.startswith(cp)):
                rely(c["document"], "policy terms")
    entries, enc_notes = enclosure_entries(cat, use) if cat else ([], [])
    notes += enc_notes
    cur_basis = {"keys": {e["key"]: e["label"] for e in entries},
                 "fp": R._fire_fp("\n".join(e["label"] for e in entries))}
    basis = _jd(raw.get(ENCLOSURE_BASIS_KEY))
    listed = R._gc(raw.get(ENCLOSURE_KEY)) if ENCLOSURE_KEY in raw else None
    # the surveyor's own list: anything other than the suggestion it was handed (a blank included);
    # a list handed before the basis existed is read through the generic seed
    mine = (listed is not None and R._fire_fp(listed) != basis["fp"]) if basis.get("fp") else bool(edited(ENCLOSURE_KEY))
    added: List[Dict[str, Any]] = []
    if mine:
        encl, added, enc_merge = enclosure_merge(parse_enclosures(listed), entries, basis if basis.get("fp") else None)
        notes += enc_merge
    else:
        encl = [e["label"] for e in entries]
    V[ENCLOSURE_KEY] = "\n".join(encl)
    rec("Enclosures Documents", V[ENCLOSURE_KEY] or USER_FILL, "USER" if mine else ("DETERMINISTIC" if encl else "missing"),
        "Report Builder edit" if mine else "the documents this report relied upon",
        "user_edit" if mine else ("deterministic" if encl else "user_fill"))
    # internal only: each printed line linked to the source files it stands for (never printed)
    enclosure_sources = []
    for ln in encl:
        e = next((x for x in entries if _enc_norm(ln) in (_enc_norm(x["label"]),
                                                         _enc_norm(ENCLOSURE_KINDS[x["kind"]][0]))), None)
        enclosure_sources.append({"label": ln, "key": e["key"] if e else "",
                                  "documents": (e["documents"] + e["copies"]) if e else [],
                                  "components": list(e["components"]) if e else [],
                                  "origin": ("suggested" if not mine else "added after your edit" if e in added
                                             else "surveyor")})
    # ── Hypothecation Clause: '<Bank>, <Branch>; loan A/c <account>' -- the primary policy's own
    #    financier entry (a RELATED policy's never), else the account the bank's credit facility is on
    related = {_s((r or {}).get("source_document")) for r in pp.get("related") or [] if isinstance(r, dict)}
    hyp = hypothecation([c for c in bank_reads if not (isinstance(c, dict) and c.get("document") in related)], sel)
    hypo = derived("bfsr_hypothecation_clause", hyp["value"], "Hypothecation Clause", hyp["source"] or "CLAIM DOCUMENT",
                   hyp["basis"])
    if hyp["value"] and not edited("bfsr_hypothecation_clause"):
        for d in hyp["documents"]:
            rely(d, "hypothecation clause")
    # ── Remark on Overall Survey: the standard remark; its Net Adjusted Loss is the surveyor's own
    #    figure in the Adjustment of Loss (never computed), the consent mail's date the surveyor's
    #    each conclusion (coverage / admissibility, the assessment shared, the insured's consent) only
    #    as the surveyor's own records establish it -- otherwise the red slot (overall_remark)
    net = R._gc(raw.get("bfsr_net_adjusted_loss")).strip()
    rtext, rissues = overall_remark(words, raw.get(COVERAGE_KEY), R._gc(raw.get(COVERAGE_BASIS_KEY)), net,
                                    R._gc(raw.get(SHARED_DATE_KEY)), raw.get(CONSENT_KEY), date)
    remark = derived("bfsr_overall_remark", rtext, "Remark on Overall Survey", "TEMPLATE",
                     "standard wording (the surveyor's coverage, Net Adjusted Loss and consent records)")
    if not edited("bfsr_overall_remark"):
        notes += [_note(c, d) for c, d in rissues]
    # the standard Cause / Remark name a cyclone's rain and flood: a loss the documents give another
    # peril is named for the surveyor while either stands untouched
    from backend.rag.narrative_guard import perils_of
    per = perils_of(raw)
    if per and not per & {"flood", "storm"} and not edited("bfsr_cause"):
        notes.append(_note("STANDARD_TEXT_REVIEW", "the standard Cause of Loss names rain and flooding during a "
                           "cyclone, while the documents record %s - edit it to this loss" % ", ".join(sorted(per))))
    surveyor = derived("bfsr_surveyor_name", SURVEYOR_NAME, "Surveyor name (For :)", "TEMPLATE", "standard value")
    # the Claim Discharge cum Satisfaction Voucher: the template's last page, printed with every report
    # unless the surveyor leaves it out; claim / policy number and the date of loss prefilled, the
    # settlement (amount, property) the surveyor's -- never signed or executed
    derived("bfsr_voucher_print", "Yes", "Voucher: print", "TEMPLATE", "the template's last page")
    voucher_on = not re.match(r"(?i)^\s*(?:no|false|0|exclude)\s*$", V["bfsr_voucher_print"])
    vclaim = derived("bfsr_voucher_claim_no", claim, "Voucher: Claim No.", "API")
    vpol = derived("bfsr_voucher_policy_no", pno, "Voucher: Policy Number", "API")
    derived("bfsr_voucher_loss_date", dol, "Voucher: on (date of loss)", "API")
    vamt = R._gc(raw.get("bfsr_voucher_amount")).strip()
    vloss = R._gc(raw.get("bfsr_voucher_loss")).strip()
    vdate = V["bfsr_voucher_loss_date"]

    # the Fire narrative's cross-section consistency check (fire_evidence.check) over THIS report's
    # own sections and the affected items it reads -- surveyor-only findings, never printed
    try:
        from backend.rag import fire_evidence as _FE
        _paras = lambda t: [] if t == USER_FILL else [p for p in str(t or "").split("\n\n") if p.strip()]
        consistency = _FE.check([{"key": "circumstances", "paras": _paras(circ)},
                                 {"key": "nature", "paras": _paras(ned)},
                                 {"key": "purview", "subsections": [{"title": "CAUSE OF LOSS", "paras": _paras(cause)}]}],
                                items, raw)
        # this report prints no Observations section: a finding about one is the ILA's, not this report's
        consistency = [f for f in consistency if f.get("section") != "observations"]
    except Exception as _ce:                 # a check that cannot run is named, never a failed report
        consistency = []
        notes.append(_note("CONSISTENCY_CHECK_SKIPPED", type(_ce).__name__))

    values = {
        "insurance_company": INSURER, "ref_no": ref or USER_FILL, "claim_no": claim or USER_FILL,
        "date_of_loss": dol or USER_FILL, "date_of_intimation": doi or USER_FILL,
        "appointment_date": appoint or USER_FILL, "contact_person": V["bfsr_contact_person"] or USER_FILL,
        "contact_number": V["bfsr_contact_number"] or USER_FILL,
        "bank_name": V["bfsr_bank_name"] or USER_FILL, "bank_account_no": V["bfsr_bank_account_no"] or USER_FILL,
        "bank_branch": V["bfsr_bank_branch"] or USER_FILL, "cc_limit": V["bfsr_cc_limit"] or USER_FILL,
        "insured_name": insured_line or USER_FILL, "loss_address": place or USER_FILL,
        "pin_code": V["bfsr_pin_code"] or USER_FILL, "risk_location": risk or USER_FILL,
        "policy_type": ptype or USER_FILL, "policy_no": pno or USER_FILL, "occupancy": occupancy or USER_FILL,
        "nature_of_business": nob, "circumstances": circ, "cause": cause, "nature_extent": ned,
        "water_level": water, "claimed_amount": est or USER_FILL, "liability_comment": liab,
        "dead_stock": dead, "salvage": salv, "hypothecation_clause": hypo,
        "endorsements": R._gc(raw.get("bfsr_endorsements")).strip() or USER_FILL,
        "overall_remark": remark,
    }
    model = {
        "version": VERSION, "template": TEMPLATE_ID, "date": date, "received_date": received,
        "values": values,
        "period": {"start": start or USER_FILL, "end": end or USER_FILL},
        "si": {"rows": [{"description": _s(r.get("description")), "amount": _s(r.get("amount")),
                         "remark": _s(r.get("remark")), "kind": _s(r.get("kind")) or "item",
                         "level": r["level"] if isinstance(r.get("level"), int) else 1} for r in si_rows],
               "total": si_total or USER_FILL},
        "var": {"rows": var_rows, "total": R._gc(raw.get("bfsr_var_total")).strip(),
                "total_remark": R._gc(raw.get("bfsr_var_total_remark")).strip()},
        "adequacy": [R._gc(raw.get(k)).strip() for k in ("bfsr_adequacy_var", "bfsr_adequacy_si",
                                                          "bfsr_adequacy_under_rs", "bfsr_adequacy_under_pct")],
        "adjustment": {"headers": heads, "rows": adj_rows,
                       "net": [R._gc(raw.get("bfsr_net_adjusted_loss")).strip(),
                               R._gc(raw.get("bfsr_net_adjusted_other")).strip()]},
        "enclosures": encl, "enclosure_sources": enclosure_sources, "enclosure_suggestions": entries,
        "enclosure_basis": basis if mine and basis.get("fp") else cur_basis,
        "surveyor_name": surveyor or USER_FILL,
        "voucher": {"include": voucher_on, "claim_no": vclaim if vclaim != USER_FILL else "",
                    "policy_no": vpol if vpol != USER_FILL else "", "amount": vamt, "loss": vloss, "date": vdate},
        # every Builder key -> the value THIS report prints (SCREEN == REPORT)
        "builder": V, "provenance": P, "notes": list(dict.fromkeys(notes)), "consistency": consistency,
    }
    # the insurer this format prints vs the policy's own (its conflict joins the release gate) --
    # surveyor-only, never printed
    ins = insurer_check(raw, prov)
    model["insurer"] = {"status": ins["status"], "readings": ins["readings"], "conflicts": ins["conflicts"]}
    model["notes"] = list(dict.fromkeys(model["notes"] + ins["notes"]))
    # what a FINAL issue still waits for; the AKG stamp is the template's standard presentation and
    # prints on every issue (draft or FINAL) -- it neither releases nor approves anything
    model["release_blockers"] = release_blockers(model)
    model["seal"] = True
    return model


# What a FINAL issue waits for beyond the red slots: the surveyor's assessment conclusion.
# (model path, label) -- an entry is complete when it holds the surveyor's value ('Nil' / 'Not
# applicable' included); a blank cell prints as an unfinished assessment.
_ASSESSMENT_REQUIRED = ((("var", "total"), "Value at Risk - total"),
                        (("adequacy", 0), "Adequacy of Sum Insured - Value at risk"),
                        (("adequacy", 1), "Adequacy of Sum Insured - Sum Insured"),
                        (("adequacy", 2), "Adequacy of Sum Insured - Underinsurance (Rs.)"),
                        (("adequacy", 3), "Adequacy of Sum Insured - Underinsurance (%)"),
                        (("adjustment", "net", 0), "Net Adjusted Loss"))


def release_blockers(model: Dict[str, Any]) -> List[Dict[str, str]]:
    """[{code, field, detail}] -- what a FINAL issue of this report still waits for: every value
    that prints the red placeholder (a manual entry, or a fact no source supplied), the Section-wise
    Sum Insured, the assessment's conclusion (Value at Risk total, the adequacy row, the Net Adjusted
    Loss) and the enclosures. A draft is issued with them open, unsigned. Pure."""
    out: List[Dict[str, str]] = []

    def slot(label: str, value: Any) -> None:
        if USER_FILL in str(value or ""):
            out.append({"code": "FSR_PLACEHOLDER_UNRESOLVED", "field": label,
                        "detail": "'%s' still prints %s" % (label, USER_FILL)})
    vals = model.get("values") or {}
    labels = dict((k, lbl) for lbl, k in PART1 + BANK + POLICY + SURVEY + TAIL + CLOSE)
    slot("Report Received Date", model.get("received_date"))
    for k, v in vals.items():
        slot(labels.get(k, k), v)
    slot("Policy Period - Start Date", (model.get("period") or {}).get("start"))
    slot("Policy Period - End Date", (model.get("period") or {}).get("end"))
    si = model.get("si") or {}
    if not si.get("rows"):
        out.append({"code": "FSR_PLACEHOLDER_UNRESOLVED", "field": "Section Wise Detailed Description & Sum Insured",
                    "detail": "the Section-wise Sum Insured has no row"})
    slot("Total Sum Insured", si.get("total"))
    slot("Surveyor name (For :)", model.get("surveyor_name"))
    for path, label in _ASSESSMENT_REQUIRED:
        node: Any = model
        for p in path:
            node = (node[p] if isinstance(node, (list, tuple)) and isinstance(p, int) and p < len(node)
                    else node.get(p) if isinstance(node, dict) else "")
        if not _s(node):
            out.append({"code": "FSR_ASSESSMENT_INCOMPLETE", "field": label,
                        "detail": "'%s' is blank (enter the value, or 'Nil' / 'Not applicable')" % label})
    if not model.get("enclosures"):
        out.append({"code": "FSR_ASSESSMENT_INCOMPLETE", "field": "Enclosures Documents",
                    "detail": "no enclosure is listed (enter each document, or 'Nil')"})
    if (model.get("insurer") or {}).get("status") == "unknown":
        out.append({"code": "FSR_INSURER_UNCONFIRMED", "field": "Insurance Company",
                    "detail": "no case record or primary policy identifies the insurer"})
    return out


def stale_autosaves(handed: Dict[str, Any], saved: Optional[Dict[str, Any]]) -> List[str]:
    """The SAVED Builder values that are only autosaves of an EARLIER composition -- each still the
    exact value its own saved `_fire_seed` fingerprinted, while today's composition hands another --
    plus that seed itself when it is not today's. The Builder shows the handed value for them
    (restore_superseded); a surveyor's real edit (any other saved value) is never among them. A read."""
    from backend.api.report import _fire_fp, _gc, _gc_payload
    saved = saved or {}
    old, new = _jd(saved.get("_fire_seed")), _jd((handed or {}).get("_fire_seed"))
    out = [k for k, fp in old.items() if k in saved and k != "_fire_seed"
           and (_gc_payload if k in TABLE_KEYS else _gc)(saved.get(k)).strip()
           and _fire_fp((_gc_payload if k in TABLE_KEYS else _gc)(saved.get(k)).strip()) == fp != new.get(k)]
    return out + (["_fire_seed"] if "_fire_seed" in saved and old != new else [])


def builder_fields(fields: Dict[str, Any], prov: Optional[Dict[str, Any]] = None,
                   header: Optional[Dict[str, Any]] = None, issue: str = "") -> Dict[str, Any]:
    """The Bajaj General Fire FSR fields the Report Builder is handed: every derived key the
    value THIS report prints (compose), its fingerprint in `_fire_seed` (an untouched value keeps
    following the facts, an edited one prints as typed), the surveyor-only notes in
    `_coverage_notes`. SCREEN == REPORT; zero AI; never mutates its inputs."""
    from backend.api import report as R
    out = {k: v for k, v in (fields or {}).items() if k not in DERIVED_KEYS}
    try:
        model = compose({"raw_fields": dict(out), "field_provenance": dict(prov or {}),
                         "header_overrides": dict(header or {}), "issue_date": issue})
    except Exception as e:                      # the hand-over never fails a read
        import logging
        logging.getLogger(__name__).warning("Fire FSR builder values skipped: %s", e)
        return dict(fields or {})
    out.update({k: model["builder"].get(k, "") for k in DERIVED_KEYS})
    # the enclosure suggestion with its source documents (surveyor-only) and the basis an edit of the
    # list is made against (the Builder carries it with the list: enclosure_merge / enclosure_handover)
    out[SUGGESTIONS_KEY] = json.dumps(model.get("enclosure_suggestions") or [], ensure_ascii=False)
    out[ENCLOSURE_BASIS_KEY] = json.dumps(model.get("enclosure_basis") or {}, ensure_ascii=False)
    out["_coverage_notes"] = R._replace_notes(out.get("_coverage_notes"), (NOTE_TAG,), model["notes"])
    # a policy of another insurer: the Builder's 'Documents disagree' + material-conflict confirmation
    # (the same note the generation's release gate holds)
    out["_fact_conflicts"] = R._replace_notes(out.get("_fact_conflicts"), (INSURER_CONFLICT_TAG,),
                                              model["insurer"]["conflicts"])
    # the narrative's consistency findings over this report, named in the reconciliation panel
    from backend.rag import fire_evidence as _FE
    out[_FE.FINDINGS_KEY] = json.dumps(model.get("consistency") or [], ensure_ascii=False)
    out["_coverage_notes"] = _FE.with_notes(out.get("_coverage_notes"), model.get("consistency") or [])
    seed = {k: R._fire_fp(out[k]) for k in DERIVED_KEYS if str(out.get(k) or "").strip()}
    seed.update({k: R._fire_fp(out[k]) for k in PROSE_KEYS if str(out.get(k) or "").strip()})
    out["_fire_seed"] = json.dumps(seed)
    return out


if __name__ == "__main__":                                   # self-check, offline
    acc = bank_evidence({"cheque.pdf": [(1, "STATE BANK OF INDIA\nBRANCH: SECTOR 18, NOIDA\nIFSC: SBIN0001234\n"
                                            "PAY ____ OR BEARER\nRUPEES\nA/c No. 00000031234567890\n"
                                            "FOR QZETA AGRO PROCESSORS PVT LTD\nAuthorised Signatory\nCANCELLED\n"
                                            "⑈000123⑈ 110002005⑆ 123456⑈ 31")]})
    assert len(acc) == 1 and acc[0]["account_number"] == "00000031234567890", acc
    assert acc[0]["kind"] == "cancelled_cheque" and acc[0]["ifsc"] == "SBIN0001234", acc
    assert acc[0]["bank_name"] == "STATE BANK OF INDIA" and acc[0]["branch"].startswith("SECTOR 18"), acc
    assert not bank_evidence({"x": [(1, "Cheque No. 000123 MICR 110002005 customer id 99887766")]})
    ch = bank_choice(acc, "M/s. Qzeta Agro Processors Private Limited")
    assert ch["status"] == "selected" and not ch["notes"], ch
    assert pins("Plot 12, Qzpur 400 701") == ["400701"]
    assert item_category("Inverter room roof sheets") == "building"
    assert item_category("Solar inverter 50 kW") == "plant_machinery"
    print("fire_fsr self-check OK")
