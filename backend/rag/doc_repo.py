"""
doc_repo.py — AKG AI ClaimBrain — Document Repository builder
=============================================================
THE FOUNDATION of the rebuilt pipeline.

Old approach (problem):
  ~2,000 lines of insurer-specific regex in report_prefetch.py tried to pull
  exact values (dates, amounts, item lines, policy clauses) out of every
  document. It was brittle: a new policy format = blank/wrong fields = manual
  fixes in ChatGPT. It was also hardcoded per insurer, violating the
  "must work globally" rule.

New approach (this module):
  Read every document ONCE. For each document, a single cheap Haiku call
  returns a strict JSON object containing only the exact 1-2 line values that
  actually live in that document, each tagged with its source filename so any
  value in the final report is verifiable against the source.

  The result is the "repo": one structured dict per session that downstream
  code reads from to fill EXACT fields (no AI), while Sonnet uses the repo +
  the cached document text to write the NARRATIVE fields (Section 8/9, About
  the Insured, item description).

Cost control:
  Every Haiku call here goes through router.cached_complete() with the SAME
  document bundle as the cache_context. The bundle is billed at full price
  once and at ~10% for every subsequent document's extraction and for the
  later Sonnet narrative calls. This is why per-doc extraction is cheap even
  though each call "sees" all documents for cross-reference.

This module produces ONLY exact data. It never writes narrative prose.
"""
from __future__ import annotations
from backend import strict_runtime as SR

import hashlib
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

# ── Bounded concurrency ──────────────────────────────────────────────────────
# Documents are extracted in parallel AND so are the windows inside one long
# document. Without a single gate those two levels multiply (6 documents x N
# windows), so one 200-page policy could open dozens of concurrent calls.
#
# P1-H (2026-09-06): the gate is no longer this module's own. It lives in
# llm/router.py and every provider call in the application passes through it,
# because a semaphore here bounded extraction ONLY — narrative, the legacy
# prefetch calls, field_extraction and chat each opened their own pools and
# their ceilings added up. The router's gate is re-entrant per thread, so
# holding it here and re-entering it inside _cloud_complete is a pass-through,
# not a deadlock.
def _max_concurrent() -> int:
    from backend.llm.router import _max_llm_concurrency
    return _max_llm_concurrency()


def _CALL_GATE():
    if SR.enabled():
        # Strict boundaries own admission before acquiring the network governor.
        # Holding this outer gate while waiting for the run lock would invert
        # lock order against an independent narrative/embedding caller.
        from contextlib import nullcontext
        return nullcontext()
    from backend.llm.router import llm_gate
    return llm_gate()

# Page tuple shape used everywhere in the codebase: (filename, page_no, text)
Page = Tuple[str, int, str]


# ─────────────────────────────────────────────────────────────────────────────
# Document classification — cheap, local, no AI.
# We only need a coarse type to pick the right extraction question set.
# ─────────────────────────────────────────────────────────────────────────────
_DOC_TYPE_SIGNALS: List[Tuple[str, List[str]]] = [
    # (doc_type, [substrings/patterns that strongly indicate it])
    ("JIR", [
        r"joint\s+inspection", r"survey\s+particulars", r"occurrence\s+of\s+loss",
        r"observations?\s*(?:&|and)\s*findings?", r"date\s+of\s+survey",
        r"held\s+in\s+presence", r"akg\s+ref",
    ]),
    ("MOM", [r"minutes\s+of\s+meeting", r"\bMOM\b"]),
    ("POLICE", [
        r"first\s+information\s+report", r"\bF\.?I\.?R\.?\b", r"police\s+station",
        r"e-?complaint", r"daily\s+diary", r"\bNCR\b",
    ]),
    ("INTIMATION", [
        r"claim\s+intimation", r"intimation\s+(?:mail|email|letter)",
        r"we\s+wish\s+to\s+intimate", r"loss\s+intimation", r"appointed\s+as\s+surveyor",
        r"appointment\s+(?:letter|of\s+surveyor)",
    ]),
    ("INVOICE", [
        r"tax\s+invoice", r"\binvoice\s+no\b", r"\bGST\b.*\binvoice\b",
        r"\be-?invoice\b", r"\bIRN\b", r"bill\s+of\s+supply",
    ]),
    ("POLICY", [
        r"policy\s+(?:no|number|schedule)", r"sum\s+insured", r"policy\s+period",
        r"insured\s+name", r"erection\s+all\s+risks?", r"industrial\s+all\s+risks?",
        r"standard\s+fire", r"warranties?", r"exclusions?", r"clauses?\b",
    ]),
    # P9-2: an endorsement AMENDS the schedule it attaches to, so it must be a
    # type of its own — merged into POLICY it competed with the schedule's own
    # values with no supersede rule and no record of what it replaced.
    ("ENDORSEMENT", [
        r"endorsement\s+(?:no|number|schedule|slip)", r"\bendorsement\b.{0,40}\bpolicy\s*no",
        r"it\s+is\s+hereby\s+(?:agreed|declared|understood)\s+and\s+(?:declared|agreed)",
        r"all\s+other\s+terms\s+and\s+conditions\s+remain\s+unaltered",
        r"in\s+consideration\s+of\s+(?:the\s+)?additional\s+premium",
    ]),
    ("STATEMENT", [r"statement\s+of\s+(?:eyewitness|witness)", r"eyewitness"]),
    ("GR_LR", [r"lorry\s+receipt", r"\bL\.?R\.?\s+no\b", r"goods\s+receipt", r"\bGR\s+no\b"]),
]


# DECISIVE content: what a document IS by its own title / structure, near its head.
# (A filename, an upload label or a ZIP folder name is never evidence of a type.)
_TITLE_SIGNALS: List[Tuple[str, str, int]] = [
    ("MOM", r"minutes\s+of\s+(?:the\s+)?meeting", 6),
    ("JIR", r"joint\s+inspection\s+report|\bJ\.?I\.?R\.?\b", 6),
    ("POLICE", r"first\s+information\s+report|\bF\.?I\.?R\.?\s+no\b|e-?complaint|daily\s+diary", 6),
    ("INVOICE", r"tax\s+invoice|bill\s+of\s+supply|\binvoice\s+no\b", 5),
    ("ENDORSEMENT", r"endorsement\s+(?:no|number|schedule|slip)", 5),
    ("POLICY", r"policy\s+schedule|schedule\s+of\s+(?:the\s+)?policy", 4),
    ("STATEMENT", r"statement\s+of\s+(?:eyewitness|witness|incident)|\bबयान\b", 4),
]
# content patterns the content-only classifier adds (a bill names itself only so)
_CONTENT_SIGNALS: List[Tuple[str, List[str]]] = [
    ("INVOICE", [r"\bbill\s+(?:no|number|date|amount)\b", r"electricity\s+bill", r"amount\s+payable"]),
]
# an e-mail trail: its own header block (From / Sent / To / Subject) near the head --
# counted as DISTINCT labels, because a page's text often arrives flattened onto one line
_MAIL_HEADER_RE = re.compile(r"\b(From|Sent|To|Cc|Subject)\s*:")
_APPOINT_RE = re.compile(r"\b(?:we\s+(?:hereby\s+|have\s+)?appoint(?:ed)?\s+you|appointed\s+you|"
                         r"claim\s+(?:has\s+been\s+)?(?:assigned|intimated)|regret\s+to\s+note\s+about\s+the\s+loss|"
                         r"receipt\s+of\s+(?:the\s+)?claim)", re.I)
_FILENAME_HINTS: List[Tuple[str, str]] = [
    ("JIR", r"jir|inspection"), ("POLICY", r"policy|schedule"), ("ENDORSEMENT", r"endorse|endt"),
    ("INTIMATION", r"intim|mail|appoint|deputa"), ("INVOICE", r"invoice|bill"),
    ("POLICE", r"\bfir\b|police|complaint"), ("MOM", r"\bmom\b|minutes"),
]


def filename_type_hint(filename: str) -> str:
    """The type a file's NAME suggests ('' when none) -- a routing hint, never evidence."""
    fn = os.path.basename(str(filename or "")).lower()
    return next((t for t, rx in _FILENAME_HINTS if re.search(rx, fn)), "")


def classify_document(text: str, filename: str = "", content_only: bool = True) -> str:
    """Coarse document type. No AI.

    `content_only` (the Fire ILA's rule; build_repo passes it for the Fire profile): the
    document's CONTENT alone. Decisive evidence first: its own title / structure near
    the head (a 'Minutes of Meeting' title, an e-mail header block, a 'Joint Inspection
    Report' title ...); then the weaker content patterns anywhere in the text. A tie is
    settled by the fixed signal order, a document with no signal is GENERAL, so the same
    document uploaded under any name gets the same type: a claim form named 'Policy', a
    statement named 'Survey Report' or a mail named 'Fire' is typed by its content. The
    file name is provenance (`filename_type_hint` names a disagreement for the surveyor)
    and never decides. Otherwise (every other report family, unchanged): the original
    file-name-assisted classification (`_classify_with_name`)."""
    if not content_only:
        return _classify_with_name(text, filename)
    # Scan a large slice (not just the first 4k chars) — in OCR'd multi-page docs
    # the identifying tables (Survey Particulars, Security Details, Minutes of
    # Meeting, etc.) frequently sit tens of thousands of characters down the page.
    body = str(text or "")
    hay = body[:200000].lower()
    head = body[:1500]
    scores: Dict[str, float] = {}
    for dtype, pats in _DOC_TYPE_SIGNALS:
        s = sum(1 for p in pats if re.search(p, hay, re.I))
        if s:
            scores[dtype] = float(s)
    for dtype, pats in _CONTENT_SIGNALS:
        s = sum(1 for p in pats if re.search(p, hay, re.I))
        if s:
            scores[dtype] = scores.get(dtype, 0.0) + s
    for dtype, rx, w in _TITLE_SIGNALS:
        if re.search(rx, head[:600], re.I):
            scores[dtype] = scores.get(dtype, 0.0) + w
    if len(set(_MAIL_HEADER_RE.findall(head)) & {"From", "Sent", "To", "Subject"}) >= 3:
        # a mail QUOTES the policy number and the survey: it is the correspondence
        scores["INTIMATION"] = scores.get("INTIMATION", 0.0) + 5 + (3 if _APPOINT_RE.search(hay) else 0)
    if not scores:
        return "GENERAL"
    return max(scores, key=scores.get)            # first of equals in the fixed signal order


def _classify_with_name(text: str, filename: str = "") -> str:
    """The original coarse classifier (file name + content), kept byte-for-byte for every
    report family but the Fire ILA."""
    # Scan a large slice (not just the first 4k chars) — in OCR'd multi-page docs
    # the identifying tables (Survey Particulars, Security Details, Minutes of
    # Meeting, etc.) frequently sit tens of thousands of characters down the page.
    hay = f"{filename}\n{text[:200000]}".lower()
    scores: Dict[str, int] = {}
    for dtype, pats in _DOC_TYPE_SIGNALS:
        s = 0
        for p in pats:
            if re.search(p, hay, re.I):
                s += 1
        # filename hint bonus
        fn = filename.lower()
        if dtype == "JIR" and ("jir" in fn or "inspection" in fn): s += 2
        if dtype == "POLICY" and ("policy" in fn or "schedule" in fn): s += 2
        if dtype == "ENDORSEMENT" and ("endorse" in fn or "endt" in fn): s += 3
        if dtype == "INTIMATION" and ("intim" in fn or "mail" in fn or "appoint" in fn): s += 2
        if dtype == "INVOICE" and ("invoice" in fn or "bill" in fn): s += 2
        if dtype == "POLICE" and ("fir" in fn or "police" in fn or "complaint" in fn): s += 2
        if s:
            scores[dtype] = s
    if not scores:
        return "GENERAL"
    return max(scores, key=scores.get)


# ─────────────────────────────────────────────────────────────────────────────
# Per-doc-type extraction question sets.
# These ask ONLY for exact values that physically live in that document type.
# Keys align with report_schema.py field keys wherever a 1:1 mapping exists.
# Values must be verbatim from the document or null — never inferred, never
# narrative. The model is told to return null rather than guess.
# ─────────────────────────────────────────────────────────────────────────────
_COMMON_RULES = (
    "You are extracting EXACT values from ONE insurance document for a survey "
    "report data repository. Rules:\n"
    "- Return ONLY values that appear VERBATIM in THIS document. If a value is "
    "not present in this document, return null. NEVER guess, infer, or fill "
    "from general knowledge.\n"
    "- Copy figures EXACTLY: '5970 metres' stays '5970 metres', not "
    "'approximately 6 km'. Keep all digits in amounts.\n"
    "- Dates: return exactly as written in the document (do not reformat).\n"
    "- Do NOT write sentences or narrative. Single values / short lines only.\n"
    "- SOURCE ROLES: distinguish policy contract/endorsement, survey observation, "
    "incident account, statement body, movement record, cargo tally, inventory, "
    "repair estimate, formal claim and financial document. One document may have "
    "multiple roles. A filename or document type alone proves no fact.\n"
    "- PROPERTY: item_quantities must carry the printed category and condition. "
    "Safe stock, cargo tally, shortage and insured inventory are not damage. "
    "affected_item_name requires explicit observed/reported/claimed damage or repair linkage.\n"
    "- READING QUALITY (item_quantities): the text may be an OCR reading of handwriting. "
    "Copy every row exactly as read. When a word of a row (item, specification or condition) "
    "is probably a misreading -- not a meaningful word there (e.g. 'Fim' where a fin is meant, "
    "'Range' where a damage condition belongs, a phrase that makes no sense) -- add "
    "\"reading_uncertain\": [those words, exactly as read] and \"suggested_reading\": the most "
    "likely intended reading of that cell. Never change the row's own values; never guess a "
    "brand, rating, serial or quantity.\n"
    "- TRANSCRIPTION QUALITY: if this document's text reads as a garbled transcription "
    "(names, places or sentences that make no sense in context), add the key "
    "\"transcription_quality\": \"garbled\" and copy nothing from the garbled parts as a "
    "name, place or person; otherwise omit the key.\n"
    "- EVENTS: meeting, arrival, discovery, incident, intimation, survey and repair "
    "dates/times are distinct. Never put a meeting time in time_of_loss. "
    "Keep preliminary estimates, intimated loss, formal claim and assessed loss distinct.\n"
    "- TESTIMONY: 'statement recorded: yes' is metadata, never statement content. "
    "Do not convert an incident summary or meeting discussion to testimony.\n"
    "- If the document lists items individually (e.g. Male MC4, Female MC4, "
    "conduit pipe), list ALL of them with their exact quantities — never lump "
    "as 'accessories'.\n"
    "- LANGUAGE: the report is written in ENGLISH regardless of the document's "
    "language. A document may be in Hindi, Bengali, Assamese, Marathi, "
    "Gujarati, Tamil, Telugu or a mixture, or carry OCR transliteration. "
    "Return every DESCRIPTIVE value (item names, specifications, descriptions, "
    "business, locations stated in words, reasons) in English. Return "
    "IDENTIFIERS and official names exactly as printed, untranslated: policy, "
    "claim, case, model, serial, registration and GST numbers, e-mail "
    "addresses, company names. If a term has no faithful English equivalent, "
    "transliterate it; if a detail cannot be rendered faithfully at all, return "
    "null for it. NEVER invent a translation and never return source-language "
    "prose as a descriptive value.\n"
    "- Output STRICT JSON only. No markdown, no commentary, no code fences."
)

# Field "menus" per doc type. The model fills only what THIS doc contains.
_DOC_FIELDS: Dict[str, Dict[str, str]] = {
    "POLICY": {
        "insured": "Insured/Principal/Assured full name AND postal address, two lines 'NAME\\nADDRESS WITH PINCODE'. May be labelled Insured/Principal/Assured/Policyholder/Contractor.",
        "insurer": ("Insurance company name AND office address as 'NAME\\nADDRESS'. "
                    "CRITICAL ADDRESS RULE — a policy usually prints SEVERAL addresses: "
                    "(a) Registered/Head Office (often on page 1 and in the footer, e.g. "
                    "'Bajaj Allianz House, Airport Road, Yerawada, Pune'), and (b) a "
                    "'Policy issuing office' / 'Correspondence address for communication by "
                    "policyholder for claim, service request, notice' — usually inside the "
                    "Policy Schedule pages. You MUST return the POLICY ISSUING OFFICE / "
                    "CORRESPONDENCE address, NOT the Registered/Head Office. If no "
                    "issuing/correspondence label exists anywhere, return the insurer branch "
                    "address in the same city or state as the insured's address; only if the "
                    "head office is the ONLY address printed may you return it. For "
                    "co-insurance use the leader (highest share)."),
        "policy_no": "Policy number exactly as printed.",
        "policy_period": "Policy period / period of insurance (from and to).",
        "type_of_policy": "Policy type from the document title (e.g. ERECTION ALL RISKS, INDUSTRIAL ALL RISKS, STANDARD FIRE AND SPECIAL PERILS, BURGLARY).",
        "sum_insured": "Sum insured / total sum insured. Return the figure as a STRING exactly as printed in the document, KEEPING the original comma grouping and decimals (e.g. '84,00,00,000.00' — NOT 8400000000 or 8400000000.0). If the policy breaks it into sections (MD Fire, MD MB, BI Fire, BI MB, LoI), return a JSON object {label: amount-string} with each amount as a string in the same exact format.",
        "policy_excess": ("ALL policy excess / deductible clauses printed ANYWHERE in the "
                          "policy — every section's excess separately (e.g. Fire/Material "
                          "Damage excess, Burglary excess, Business Interruption excess, "
                          "each-and-every-claim excess, act-of-God/AOG excess, terrorism "
                          "excess). Return a JSON array of strings, each the EXACT clause "
                          "wording as printed, one entry per distinct excess. If only one "
                          "excess exists in the whole policy, return an array with that one "
                          "entry. Do NOT add commentary about what was not found."),
        "clause_names": "List of clause/endorsement NAMES only (e.g. '50:50 Clause', '72 Hours Clause', 'Escalation Clause'). Names only — NOT their full text. Return as a JSON array of strings.",
        "warranties": "Warranties — the EXACT wording as printed in the policy (full text). Return as a JSON array of strings, one per warranty.",
        "conditions": "Special conditions — exact wording. JSON array of strings.",
        "exclusions": "Exclusions — exact wording. JSON array of strings.",
        "covers": "Covers / add-on covers / extensions listed. JSON array of strings.",
        "co_insurance": "Co-insurance details if any (insurer names and their share %). JSON array of {insurer, share} or null.",
        "risk_location": "Risk location / site of erection / premises address as per policy, with pincode.",
        "project_capacity": "Project capacity if stated (e.g. 'AC: 50 MW / DC: 65 MW' or '40 MW').",
        "commissioning_date": "Commissioning date if stated.",
        "insured_business": "Business / occupation of the insured if stated.",
        "wtg_total_capacity": "For WIND projects: total capacity of the wind project (e.g. '50.4 MW'), if stated.",
        "wtg_total_nos": "For WIND projects: total number of wind turbine generators (WTGs), if stated.",
        "erection_principal": "For ERECTION/EAR projects: the Principal / Employer / Owner named in the policy.",
        "erection_contractor": "For ERECTION/EAR projects: the Contractor / Principal Contractor named in the policy.",
        "erection_project_name": "For ERECTION/EAR projects: the name/title of the project or contract works as printed.",
        "erection_contract_value": "For ERECTION/EAR projects: the contract value / contract price, figure exactly as printed.",
        "deductible_excess": "The excess/deductible that applies to THIS claim's section, verbatim, if the schedule names one specific to the insured section. Otherwise null.",
    },
    "JIR": {
        "affected_item_name": "The FULL 'Occurrence of loss' / affected-items line VERBATIM with ALL quantities and item types (e.g. 'Cable & Connector - 263 Nos / Conduit Pipe 1500 mtr / 5.07 KM Cable'). Do not summarise.",
        "item_quantities": ("EVERY distinct stolen/damaged/affected item listed anywhere in "
                            "this document, one entry each, exactly as printed. JSON array of "
                            "{item, specification, quantity, unit, category, condition, context}. "
                            "'condition' is the source's exact damage/safe/shortage wording for this row, else null. 'context' "
                            "is where / how the item was held, carried or used and where it came "
                            "from, in a few words, ONLY as this document states it (e.g. "
                            "'withdrawn by cheque no. 123 from the bank; kept in the vehicle's "
                            "storage box'), else null -- never inferred. 'item' is the item "
                            "name; 'specification' is its model/make/rating/size as printed and is "
                            "null when the document prints none; 'quantity' is the bare number and "
                            "is null when the document does not state one -- NEVER guess, infer or "
                            "carry a quantity over from another line; 'unit' is the unit as printed "
                            "(Nos, Pcs, Mtr, Kg, Set, ...) or null; 'category' is the grouping "
                            "heading the document itself prints above the item, or null when it "
                            "prints none -- never invent a grouping. Do not summarise, do not merge "
                            "two printed lines into one, and do not drop an item because its "
                            "quantity is unclear. A machine and each component the document "
                            "states was damaged (its blower, control panel, ...) are items even "
                            "with no quantity printed. An item recorded only as installed or "
                            "present (fire extinguishers, hose reels, sprinklers) is not an "
                            "affected item unless the document says it was damaged or affected. "
                            "A total and its subsets ('20 cartons, of which 4 totally and 6 "
                            "partially damaged') is ONE entry: the total, with the subsets in "
                            "its context."),
        "date_of_loss": "Date of loss exactly as written.",
        "date_of_survey": "Date of survey exactly as written.",
        "location_of_loss": "Location of loss / site address.",
        "held_in_presence_of": "Persons in whose presence the survey was held (designations if given).",
        "place_held_at": "Place where the survey/inspection was held.",
        "estimated_loss": "The INITIAL ESTIMATE of the loss — an amount the document itself labels as estimated / estimate / approximate / intimated loss. Keep all digits. This is NOT the amount later claimed: never put a figure labelled claim bill, claim amount, final claim or revised claim here, and never put an invoice total here.",
        "repair_estimate": "The amount a REPAIRER / service provider quotes or estimates for repairing or replacing the damaged property (a repair estimate / repair quotation), exactly as printed. Never an initial loss estimate, an intimated loss, a claim bill, a reserve or an invoice for the original purchase. If the document states no repair estimate, return null.",
        "cause_of_loss_short": "Cause of loss as stated in the JIR (short, verbatim — not your own words).",
        "security_guards": "Security guard count if stated, e.g. 'Day: 11, Night: 11'. Verbatim. If not stated, null.",
        "cctv_detail": "Complete CCTV count AND functionality/footage status with all negations and attribution. Do not truncate after the camera count. If absent, null.",
        "security_arrangement": "Name of the security agency / arrangement if stated (e.g. 'Mahalaxmi Security Agency'). If not stated, null.",
        "project_capacity": "Project capacity (AC/DC) if stated.",
        "commissioning_date": "Commissioning date if stated.",
        "wtg_total_capacity": "For WIND projects: total project capacity (e.g. '50.4 MW'), if stated.",
        "wtg_total_nos": "For WIND projects: total number of WTGs, if stated.",
        "wtg_affected_capacity": "For WIND projects: affected/damaged WTG capacity, if stated.",
        "erection_principal": "For ERECTION/EAR projects: the Principal / Employer / Owner.",
        "erection_contractor": "For ERECTION/EAR projects: the Contractor.",
        "erection_project_name": "For ERECTION/EAR projects: name/title of the project or contract works.",
        "erection_contract_value": "For ERECTION/EAR projects: contract value if stated. Keep all digits.",
        "documents_collected": "Documents collected / handed over at the time of survey, as listed in the document. JSON array of strings. If none listed, null.",
        "documents_requested": "Documents requested from the insured / still awaited, as listed. JSON array of strings. If none listed, null.",
        "reason_of_delay": "Reason recorded for any delay in intimation or survey, verbatim. If none stated, null.",
        "akg_ref": "AKG / surveyor reference number if present.",
        "incident_count": "If the document states this was the Nth incident in N days, capture that statement verbatim.",
    },
    "POLICE": {
        "police_doc_type": "Is this an 'FIR' or an 'e-complaint' or 'NCR' or 'daily diary entry'? Return the exact term used.",
        "police_ref_no": "FIR / complaint / DD reference number.",
        "police_date": "Date of filing exactly as written.",
        "police_station": "Police station name.",
        "reported_loss": "Loss/theft described in the police document (verbatim, short).",
    },
    "INTIMATION": {
        "appointed_by": "Name and/or designation of the person who appointed the surveyor (intimator). May be a broker or insurer official.",
        "intimation_date": "Date of intimation / appointment exactly as written.",
        "broker": "Broker name if mentioned.",
        "internal_file_no": "Insurer's internal file/claim number if mentioned.",
        "reported_loss_amount": "Loss amount reported at first notification, if any. Keep all digits. This is an initial figure, not an amount later claimed.",
        "loss_site": "Loss site / location mentioned in the intimation.",
    },
    "INVOICE": {
        "invoice_no": "Invoice number exactly as printed.",
        "invoice_date": "Invoice date exactly as written.",
        "invoice_amount": "Invoice total / value. Keep all digits.",
        "claim_bill_amount": "The amount CLAIMED, taken only from a figure the document itself identifies as a claim bill, claim amount, amount claimed, final claim or revised claim. Keep all digits, exactly as printed. Never put an estimated / approximate / intimated loss figure here, and never infer this from an invoice total, a sum insured or any other amount that is not labelled as claimed. If the document does not label an amount that way, return null.",
        "repair_estimate": "The amount a REPAIRER quotes or estimates for repairing or replacing the damaged property (a repair estimate / repair quotation), exactly as printed. Never the invoice for the original purchase, a claimed amount or an intimated loss. If this document is not a repair estimate / quotation, return null.",
        "supplier": "Supplier / seller / consignor name.",
        "buyer": "Buyer / consignee name.",
        "line_items": "Line items with quantity and amount. JSON array of {description, quantity, amount}.",
    },
    "GR_LR": {
        "lr_no": "LR / GR number.",
        "lr_date": "LR / GR date.",
        "transporter": "Transporter / carrier name.",
        "consignor": "Consignor name.",
        "consignee": "Consignee name.",
        "vehicle_no": "Vehicle / truck registration number exactly as printed.",
        "cargo_description": "Description of the goods / cargo as printed (nature of goods, packing).",
        "packages": "Number of packages / quantity of the goods as printed, with its unit.",
        "transit_from": "Place of dispatch / origin of the transit as printed.",
        "transit_to": "Destination of the transit as printed.",
    },
    "STATEMENT": {
        "statement_by": "Designation of person giving the statement (NOT full name).",
        "statement_summary": "Key factual points stated, verbatim short bullets. JSON array of strings.",
        "statement_date": "Date of statement.",
    },
    "MOM": {
        "meeting_date": "Date of meeting.",
        "attendees": ("Every person the document records as PRESENT at / MET during the meeting or survey "
                      "('Person Present', 'we met ...'): JSON array of {name, designation, representing}, "
                      "each exactly as written; name null when only a designation is written. Never a "
                      "person the document only mentions."),
        "survey_locations": ("Every place the document records the survey / inspection was carried out "
                             "at, each verbatim as its own string (a survey at two sites lists both). JSON "
                             "array of strings, or null."),
        "decisions": "Key decisions / agreed points, verbatim short. JSON array of strings.",
    },
    "GENERAL": {
        "key_values": "Any clearly-labelled exact values (dates, amounts, names, reference numbers) present in this document. JSON object of {label: value}.",
    },
}

# An endorsement is a policy document that AMENDS an earlier schedule, so it is
# asked the same questions as a POLICY plus what only an endorsement carries.
# It is built here rather than typed out again so the two can never drift.
_DOC_FIELDS["ENDORSEMENT"] = dict(_DOC_FIELDS["POLICY"])
_DOC_FIELDS["ENDORSEMENT"].update({
    "endorsement_no": "Endorsement number / reference exactly as printed.",
    "endorsement_date": "Endorsement effective date exactly as written.",
    "endorsement_effect": ("What this endorsement CHANGES, in the document's own "
                           "words — e.g. 'Sum Insured revised to ...', 'Policy "
                           "period extended to ...', 'Warranty XYZ added'. JSON "
                           "array of short verbatim strings."),
})

# ── FIRE ILA PROFILE: what the CLAIM documents are additionally asked ────────
# Added to the field menu ONLY under the "fire" extraction profile, so the
# Engineering menu (and every Engineering prompt) stays byte-identical. These
# are exact values in claim documents; a policy document is never asked them —
# under the Fire profile it gets _FIRE_POLICY_QUESTION instead of any menu.
_FIRE_DOC_FIELDS: Dict[str, str] = {
    "statement_by": ("The maker's explicitly stated designation in a genuine personal statement, "
                     "else null. A printed eyewitness field on a survey form, an attendee/contact, "
                     "or a kinship reference inside the account does not establish its maker or role. "
                     "Never substitute 'Mother'/'Father' for an unreadable author name."),
    "statement_summary": ("Only an actual personal statement's account, retaining uncertainty, "
                          "negations, quantities and chronology. A JIR/MOM field caption or incident "
                          "fragment is not a distinct witness statement. This summary is internal "
                          "evidence, never the English verbatim quotation or its translation."),
    "item_quantities": (_DOC_FIELDS["JIR"]["item_quantities"] +
        " FIRE: retain every material component, including associated supporting structures and "
        "separately claimed controllers/accessories. Distinguish original damaged items, unaffected "
        "items and replacements as SEPARATE rows with equipment_role ORIGINAL_DAMAGED / "
        "UNAFFECTED / REPLACEMENT / CLAIMED_ACCESSORY / UNRESOLVED. Record safe/unaffected "
        "condition explicitly; replacements are never extra damaged originals. Preserve row-specific "
        "inspection evidence in verification_status (OBSERVED / REPORTED / NOT_PHYSICALLY_VERIFIED / "
        "CONFLICTED), context, source_text and page. Removed/unavailable originals were not inspected. "
        "Record supplied, installed and commissioned status separately in context, only as evidenced. "
        "Do not turn an installation count or equipment rating into a damaged quantity. "
        "Keep uncertain digits unchanged and mark reading_uncertain; never guess a quantity."),
    "stock_total_value": ("FIRE / stock claims: the total VALUE of stock held "
                          "immediately before the loss, as stated in a stock "
                          "statement, stock register, inventory or valuation "
                          "list. Figure exactly as printed. Never from a policy."),
    "stock_damaged_value": ("FIRE / stock claims: the VALUE of stock the document "
                            "states was damaged / burnt / destroyed / lost. "
                            "Figure exactly as printed."),
    "stock_safe_value": ("FIRE / stock claims: the VALUE of stock the document "
                         "states was safe / sound / unaffected / salvaged. "
                         "Figure exactly as printed."),
    "claimed_contents": ("The insured's CLAIMED loss broken down by item or "
                         "category, ONLY from a claim form, claim bill, claim "
                         "letter or loss estimate made for THIS claim -- never "
                         "from a policy and never from an invoice for the "
                         "original purchase. JSON array of {description, "
                         "amount}, each amount exactly as printed."),
    "insured_items": ("ONLY from a policy schedule, a policy annexure or a list "
                      "of insured items attached to a policy: every INDIVIDUALLY "
                      "listed insured item as a JSON array of {identifier (its "
                      "serial / tag / machine number as printed), description, "
                      "make, year, amount (its sum insured as printed)}, "
                      "VERBATIM. Never from a claim form, estimate or challan."),
    "time_of_loss": ("Time at which the incident occurred or was first noticed, "
                     "exactly as written (e.g. 'about 5:00 AM', 'early "
                     "morning'), if the document states it."),
    "repair_location": ("Where the damaged property was SENT FOR REPAIR / "
                        "rewinding / servicing -- the repairer's name and "
                        "address exactly as written -- if the document states "
                        "it. Never the place where the loss occurred and never "
                        "the insured's own premises."),
}


# ─────────────────────────────────────────────────────────────────────────────
# Structured POLICY extraction (AI-first, P5).
#
# The flat `_DOC_FIELDS["POLICY"]` menu above answers "what is the sum insured"
# with a single string. A real policy schedule is a HIERARCHY (Section I ->
# item 1 -> sub-item 1(a) -> component "Invoice Cost"), and its add-on covers,
# warranties, exclusions and clauses each may carry their own monetary limit.
# Regex cannot see that structure; the model can. This second call runs ONLY for
# documents classified POLICY, shares the same cached document bundle as the
# flat extraction (so the input tokens are prompt-cached, not re-billed), and is
# cached per document by src_hash exactly like the flat fields.
# ─────────────────────────────────────────────────────────────────────────────
_POLICY_STRUCTURE_QUESTION = """Read the WHOLE policy schedule for '{fn}' and return its
structure as STRICT JSON. This is a structure-preserving extraction: keep the
document's own rows, order and hierarchy. Never invent a value.

Return exactly this shape:

{{
  "sum_insured_rows": [
    {{"sl_no": "1(c)", "description": "<row label VERBATIM>", "amount": "<figure exactly as printed, or empty string>",
      "level": 2, "section": "SECTION I - MATERIAL DAMAGE", "source_label": "<the printed label the amount sat under>",
      "value_kind": "main_si"}}
  ],
  "co_insurance": [{{"sl_no": "1", "insurer": "<company>", "office": "<issuing office or empty>", "share": "75%", "role": "<leader|follower|empty>"}}],
  "excess":        [{{"claim_type": "<e.g. Acts of God / Testing / Theft / Policy Excess>", "text": "<clause VERBATIM>"}}],
  "clauses":       [{{"name": "<clause name>", "code": "<endorsement code or empty>", "limit": "<amount or empty>"}}],
  "warranties":    [{{"name": "<warranty name/wording>", "code": "", "limit": ""}}],
  "conditions":    [{{"name": "<condition>", "code": "", "limit": ""}}],
  "exclusions":    [{{"name": "<exclusion>", "code": "", "limit": ""}}],
  "addon_covers":  [{{"name": "<cover name>", "code": "", "limit": "<limit of indemnity, verbatim>", "excess": "<excess text or empty>"}}],
  "coverage_status": {{"Earthquake Cover": "YES", "Terrorism Cover": "NO"}},
  "premium":       {{"net": "<net/base premium>", "tax": "<GST/IGST total>", "total": "<total premium payable>"}}
}}

RULES — follow every one:
1. NEVER decide what a number means from its size. Decide from its printed
   label, its table column header, its row description and its section heading.
   The main Sum Insured is the value declared for the insured property/project
   under the main damage section. A figure under a "Limit of Indemnity" column
   inside an add-on table is that add-on's sub-limit, NOT the sum insured.
2. NEVER return a premium, GST/IGST/CGST/SGST, stamp duty, loading, discount,
   tax or refund as a sum insured or as a cover limit.
3. PRESERVE EMPTY ROWS. If the schedule prints a row, sub-item or a table
   heading with no figure against it, still return it with "amount": "".
   Do not delete it and do not guess a value for it. If the policy itself
   prints "N/A", "Not Covered", "Nil" or "0", return that text verbatim.
4. "level" is the nesting depth: 0 = section heading row (e.g. "SECTION I -
   MATERIAL DAMAGE"), 1 = numbered item, 2 = lettered sub-item, 3 = component
   line under a sub-item. "sl_no" is the printed serial ("1", "1(a)", "2") or
   "" when the row has none. Keep the document's reading order.
5. "value_kind" is one of: main_si, sub_limit, first_loss, loi,
   percentage_limit. Use sub_limit for add-on / extension / clause limits.
6. Percentage or formula limits ("Up to 10% of SI", "30% of net claim amount",
   "5% of claim amount subject to minimum Rs. 50,000") are returned VERBATIM as
   the amount/limit string. Do not convert them to a number.
7. Amounts keep the document's own formatting, including Indian comma grouping
   and decimals (e.g. "5,36,90,00,000.00").
8. Every add-on / warranty / exclusion / clause keeps BOTH its name and its
   limit here. Do not drop the limit because the item is not a sum insured.
9. Anything the policy does not state stays an empty list / empty string.
10. CO-INSURANCE: "role" is "leader" for the leading/administering insurer and
   "follower" for the others. Use the policy's own wording ("Leader",
   "Lead Insurer", "Follower", "Co-insurer"). If the policy does not say which
   is the leader, return "" — do NOT infer it from the largest share.
11. Every item in "clauses", "warranties", "conditions", "exclusions" and
   "addon_covers" also carries "kind": "heading" for a section heading row,
   "item" for a real separate item, "continuation" for a line that is the
   CONTINUATION of the previous item's sentence. A policy PDF wraps sentences
   across lines and OCR turns those wraps into line breaks — do NOT return a
   wrapped half-sentence as its own item; mark it "continuation" (or, better,
   join it onto the item it belongs to). Only start a new "item" where the
   source is genuinely a separate clause/warranty/condition/exclusion/cover.
12. CLASSIFY EACH ITEM ONCE, into the list where it belongs. An exclusion goes
   in "exclusions" only, a warranty in "warranties" only. Do not repeat the
   same item across lists because the policy mentions it in more than one place.
13. NO RELEVANCE JUDGEMENT HERE. Return every row the schedule prints, with
   no "applies_to_loss" and no "relevance" key. Whether a row governs THIS
   claim is decided ONCE, later, by the relevance stage, against the finished
   reading of the case -- this pass is a structure-preserving extraction and
   nothing more. Deciding it twice cost a deep-model verdict per row that was
   always overwritten.

14. CLASSIFY BEFORE YOU VALUE. Decide first which category a printed row
   belongs to -- excess/deductible, clause, warranty, condition, exclusion,
   cover/add-on -- and only then, from what is LEFT, decide whether it is a
   sum insured. "sum_insured_rows" carries DECLARED MONETARY SUM INSURED
   VALUES only. It must NEVER contain a percentage ("5% of claim amount"),
   a formula ("in excess of 1% claim amount"), a cover caption with no figure
   ("Add On Covers", "Professional Fees Cover"), a "COVERED UPTO INR 5 CR
   AOA;AOY" style limit marker, a time excess ("7 Days of Standard Gross
   Profit"), a deductible, or a bare "Nil". Those belong in "excess",
   "addon_covers", "clauses", "warranties", "conditions" or "exclusions",
   each carrying its own "limit" verbatim.
15. WRITE EVERY VALUE IN FULL. Never abbreviate a clause, warranty, condition,
   exclusion or cover, never end one with "..." and never summarise a list as
   "and N more". If the policy prints the whole sentence, return the whole
   sentence.

Return ONLY the JSON object."""


# ── FIRE ILA PROFILE: the ONE policy read ────────────────────────────────────
# Under the "fire" extraction profile a policy document is read by THIS call
# and nothing else: it replaces both the flat field menu and the Engineering
# structure pass above, so the raw policy reaches the provider once per window
# and never again. It asks for the MINIMUM a Fire ILA prints or reasons over;
# the Engineering lists (clauses, warranties, conditions, exclusions, add-on
# covers, co-insurance, premium, coverage status) are not extracted at all.
# Every sum-insured and excess row IS extracted: which of them applies to this
# loss is the relevance stage's decision, made later from the claim.
_FIRE_POLICY_QUESTION = """Read the policy schedule '{fn}' and return ONLY the facts a
FIRE / property Immediate Loss Advice needs, as STRICT JSON. This is a verbatim,
structure-preserving extraction. Never invent a value.

Return exactly this shape:

{{
  "facts": {{
    "insured": "<insured name AND postal address, as 'NAME\\nADDRESS'>",
    "insurer": "<insurer name AND the policy-issuing office address, as 'NAME\\nADDRESS'>",
    "policy_no": "<policy number exactly as printed>",
    "type_of_policy": "<policy type, from the document title>",
    "policy_period": "<period of insurance, from and to, as printed>",
    "risk_location": "<risk location / insured premises address as printed in the schedule; when the schedule states its locations instead (e.g. 'Total 51 locations as per annexure'), that statement verbatim>",
    "occupancy": "<the occupancy / type of shop / trade / nature of business / occupation / industry the POLICY prints for the risk, verbatim>"
  }},
  "sum_insured_rows": [
    {{"sl_no": "2", "description": "<insured item or property category VERBATIM>",
      "amount": "<figure exactly as printed, or empty string>", "level": 1,
      "section": "<policy section / cover heading>", "value_kind": "main_si"}}
  ],
  "excess": [{{"claim_type": "<peril or section the excess applies to>", "text": "<excess clause VERBATIM>", "section": "<section or empty>"}}],
  "property_definitions": [{{"name": "<insured property term, e.g. Contents>", "definition": "<the policy's own definition VERBATIM>"}}],
  "insured_items": [{{"identifier": "<the item's own serial / tag / machine number as printed>", "description": "<item description VERBATIM>", "make": "<maker as printed, or empty>", "year": "<year as printed, or empty>", "amount": "<its sum insured exactly as printed, or empty>"}}],
  "section_terms": [{{"section": "<the section EXACTLY as written in sum_insured_rows>", "kind": "<cover_wording | limit | condition | warranty | clause | exclusion | qualifier>", "text": "<the term VERBATIM>", "limit": "<its monetary limit as printed, or empty>"}}]
}}

RULES — follow every one:
1. Return ONLY these keys. Do NOT return the policy's GENERAL clauses,
   warranties, conditions, exclusions or add-on covers (the ones that apply to
   the whole policy), co-insurance, premium or tax data. The only policy terms
   returned are "section_terms" (rule 15).
2. "sum_insured_rows": EVERY sum-insured line the schedule prints, in every
   section (building, contents, stock, plant and machinery, money, burglary,
   electronic equipment, ...), in the schedule's own order, with its level and
   section. A section's own MONETARY sub-limit (per transit, per event, per
   item, in safe, in till) is a row of that section with "value_kind":
   "sub_limit", one level below the row it limits. Return all of them: which
   ones apply to this loss is decided later from the claim, never here.
3. NEVER decide what a number means from its size. Decide from its printed
   label, its column header, its row description and its section heading.
4. NEVER return a premium, GST/IGST/CGST/SGST, stamp duty, discount or tax as a
   sum insured.
5. PRESERVE EMPTY ROWS: a row the schedule prints with no figure is returned
   with "amount": "". If the policy prints "Not Covered", "Nil", "N/A" or "0",
   return that text verbatim.
6. "level" is the nesting depth: 0 = section heading row, 1 = numbered item,
   2 = sub-item, 3 = component line. "sl_no" is the printed serial or "".
7. Amounts keep the document's own formatting, including Indian comma grouping
   and decimals (e.g. "7,00,000.00").
8. "sum_insured_rows" carries DECLARED MONETARY VALUES only. A percentage, a
   formula, an excess or a "covered upto" limit marker is not a sum insured.
9. "excess": every excess / deductible the policy prints, each with the peril
   or section it applies to, VERBATIM -- the SCHEDULE's own deductible included, also
   when the schedule prints it in a cell under another heading (a "Warranties" or
   "Special conditions" row that reads "Deductibles - Excess of ..."), besides the
   standard wording's general excess clauses.
10. "property_definitions": only definitions the policy ITSELF prints of an
   insured property term (what "Contents" or "Stock" includes and excludes),
   VERBATIM.
11. "occupancy": ONLY what the POLICY prints as the occupancy / type of shop /
   trade of the insured risk. Never infer it from the insured's name or from
   any other document. Any of its labels counts (occupancy, type of shop,
   trade, nature of business, occupation, industry). A placeholder such as
   "Others" or "N.A." is not an occupancy. If the policy prints none, return "".
12. NO RELEVANCE JUDGEMENT HERE: no "applies_to_loss" and no "relevance" key.
13. WRITE EVERY VALUE IN FULL — never abbreviate, never end with "...".
14. "insured_items": ONLY when the schedule or an annexure lists insured
   items INDIVIDUALLY (machines, equipment, vehicles, assets), one entry per
   listed item, VERBATIM, in the printed order. A category total ("Plant and
   Machinery") is a sum insured row, not an insured item. None listed -> [].
15. "section_terms": for each section that carries a sum-insured row, ONLY the
   terms the schedule prints FOR THAT SECTION and that say what the section
   covers or how it responds: its cover wording / scope (what property, where,
   in what circumstances -- e.g. in transit, in safe, in premises), its limits
   (per transit, per event, per item, in safe, in till), and the conditions,
   warranties, clauses, exclusions and qualifiers written specifically for it.
   "section" is copied exactly from that section's sum_insured_rows entry.
   Never a term that applies to the whole policy, never boilerplate, never a
   premium or tax line. A section with no such terms gets none. VERBATIM.

Return ONLY the JSON object."""


# -- Step 13: the reported-loss brief the relevance judgement reads ----------
# Rule 13 of _POLICY_STRUCTURE_QUESTION asks the model to decide, per policy
# row, whether that row governs THIS claim. It used to have to infer the loss
# from the raw intimation/JIR text sitting in the cached bundle. This hands it
# the case as the rest of the pipeline already understands it -- the website API
# values, the exact fields and, once they exist, the narrative sections -- so
# ILA and FSR judge relevance from ONE shared reading of the case instead of
# each re-interpreting the documents. Deterministic string building, no AI call.
_LOSS_CTX_FIELDS: List[Tuple[str, Tuple[str, ...]]] = [
    ("Insured",                     ("insured",)),
    ("Date of loss",                ("date_of_loss",)),
    ("Location of loss",            ("location_of_loss", "place_of_loss")),
    ("Type of policy",              ("type_of_policy",)),
    # The brief is the LOSS as the case documents establish it. Policy values
    # (the extracted sum insured / excess) are not loss evidence: handing the
    # classifier the extracted excess to judge the excess rows is circular,
    # and the figures are what it must never judge from.
    ("Affected item",               ("affected_item_name",)),
    ("Cause of loss (as reported; not established unless the survey confirms it)",
                                    ("cause_of_loss",)),
    ("Incident in brief",           ("incident_in_brief",)),
    ("Nature and extent of damage", ("nature_extent_of_damage",)),
    ("Observation and findings",    ("observation_and_findings",)),
    ("Affected items / equipment",  ("affected_items_specification",
                                     "item_description", "affected_item_spec")),
    # Fire ILA only (repo_fill composes it from claim evidence, no AI). The
    # key is absent on every other case, so no other brief changes.
    ("Reported loss (claim evidence)", ("_fire_loss_brief",)),
    # Whose property the affected property is, ONLY when a claim document names
    # another owner (evidence_reconcile.property_interest). Absent otherwise, so
    # no other brief -- and no other relevance cache key -- changes.
    ("Insured interest in the affected property", ("_insured_interest",)),
]
_LOSS_CTX_FIELD_MAX = 900
_LOSS_CTX_MAX = 6000
_LOSS_CTX_HDR = "===== REPORTED LOSS (this claim) ====="


def build_loss_context(fields: Dict[str, Any]) -> str:
    """A short, stable brief of the reported loss, built from fields the
    pipeline already holds. Returns "" when nothing is known yet."""
    lines: List[str] = []
    for label, keys in _LOSS_CTX_FIELDS:
        val = ""
        for k in keys:
            v = fields.get(k)
            if isinstance(v, str) and v.strip():
                val = v.strip()
                break
        if not val:
            continue
        val = re.sub(r"<[^>]+>", " ", val)
        val = re.sub(r"\s+", " ", val).strip()
        if len(val) > _LOSS_CTX_FIELD_MAX:
            val = val[:_LOSS_CTX_FIELD_MAX].rstrip() + " ..."
        lines.append("%s: %s" % (label, val))
    if not lines:
        return ""
    body = "\n".join(lines)
    if len(body) > _LOSS_CTX_MAX:
        body = body[:_LOSS_CTX_MAX].rstrip() + " ..."
    return _LOSS_CTX_HDR + "\n" + body


# Stable evidence used to decide whether a previously-built relevance context
# is still the same CASE. Report-specific narrative prose is deliberately not
# part of this key: ILA and FSR can phrase the same loss differently, and that
# must not force a second policy re-judgement. Source-document fingerprinting
# still forces re-judgement when new/changed evidence arrives.
_LOSS_CONTEXT_STABLE_KEYS = (
    "insured", "date_of_loss", "location_of_loss", "place_of_loss",
    "type_of_policy", "sum_insured", "policy_excess", "deductible_excess",
    "cause_of_loss", "nature_of_loss", "affected_item_name",
    "item_description", "affected_item_spec", "affected_items_specification",
    "_fire_loss_brief", "_insured_interest",
)


def build_loss_context_key(fields: Dict[str, Any]) -> str:
    """Stable hash of claim facts, excluding report-specific narrative prose."""
    parts: List[str] = []
    for key in _LOSS_CONTEXT_STABLE_KEYS:
        value = fields.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            value = re.sub(r"\s+", " ", str(value)).strip()
            parts.append("%s=%s" % (key, value[:900]))
    return hashlib.md5(
        "\n".join(parts).encode("utf-8", "ignore")
    ).hexdigest()


def _policy_source_fingerprint(repo: Dict[str, Any]) -> str:
    """Fingerprint policy/endorsement source versions only."""
    rows = []
    for fn, doc in sorted((repo.get("documents") or {}).items()):
        if not isinstance(doc, dict):
            continue
        dtype = str(doc.get("doc_type") or "").upper()
        if dtype in ("POLICY", "ENDORSEMENT"):
            rows.append((fn, str(doc.get("src_hash") or "")))
    return hashlib.md5(
        json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()



def extract_policy_structure(fn: str, cache_bundle: str, router,
                             max_tokens: int = 9000,
                             loss_context: str = "",
                             window: Optional[Tuple[int, int, str]] = None,
                             domain_hints: str = "",
                             return_status: bool = False,
                             profile: str = "",
                             ) -> Dict[str, Any]:
    """One structured pass over a POLICY document. Returns {} on any failure —
    the caller keeps the flat fields and the legacy regex fallback.

    `window` (U-3): when the policy is longer than one extraction window, the
    caller passes (first_page, last_page, text) and this reads THAT slice
    verbatim instead of the bundle's truncated head copy. Results are merged by
    the caller, so a 200-page schedule is read end to end.

    `profile="fire"` asks _FIRE_POLICY_QUESTION instead: the ONE read of a Fire
    case's policy, returning its facts, sum-insured rows, excess and property
    definitions and nothing else. Same windowing, same completion contract.
    """
    _fire = profile == "fire"
    if window and window[2]:
        _p0, _p1, _wtext = window
        _span = f"page {_p0}" if _p0 == _p1 else f"pages {_p0}-{_p1}"
        src = (
            f"\n\nThe text of '{fn}', {_span}, is reproduced below. Extract the "
            f"policy structure from THIS TEXT ONLY: everything present here, and "
            f"nothing that is not here — the other parts of this document are "
            f"extracted separately and merged."
            f"\n\n===== {fn} ({_span}) =====\n{_wtext}"
        )
    else:
        src = (
            f"\n\nThe full text of '{fn}' is in the cached context above under "
            f"'===== DOCUMENT: {fn} ====='. Extract the policy structure from THAT "
            f"document only."
        )
    prompt = (_FIRE_POLICY_QUESTION if _fire
              else _POLICY_STRUCTURE_QUESTION).format(fn=fn) + src
    if domain_hints and not _fire:
        # Engineering-insurance VOCABULARY only (backend/rag/engineering_domain).
        # It says what a policy of this class may print and what wordings the
        # same concept hides behind, so a term is RECOGNISED when it is there.
        # It carries its own disclaimer: nothing in it may be assumed to exist,
        # and it can never be the source of a value.
        prompt += "\n\n" + domain_hints
    # `loss_context` is deliberately NOT sent. This pass no longer judges
    # relevance (rule 13), so the claim brief is not an input to it -- and a
    # prompt carrying text the answer cannot use is input billed for nothing.
    _ = loss_context
    def _call(mt: int) -> Tuple[Dict[str, Any], bool]:
        """(structure, complete). P0-A: `complete` is False when the provider
        cut the answer off (finish_reason=length) or the JSON had to be
        salvaged — a policy structure missing its tail of clauses looks exactly
        like a policy that has none."""
        try:
            from backend.llm.router import call_with_completion
            with _CALL_GATE():
                outcome = call_with_completion(
                    router, "cached_complete", prompt,
                    cache_context=cache_bundle, task="deep", max_tokens=mt,
                    system=_COMMON_RULES)
            raw = outcome.text
        except Exception as e:
            log.warning("policy_structure call failed for %s: %s", fn, e)
            return {}, False
        parsed, whole = _parse_json_checked(raw)
        return (parsed or {}), bool(whole and outcome.complete)

    data, complete = _call(max_tokens)
    # Completion recovery belongs to extract_policy_structure_all, which can
    # DECOMPOSE the affected source window. This leaf never promotes a partial
    # object by re-sending the same logical unit with a larger budget, and the
    # partial it returns is diagnostic: `complete` is False, and every caller
    # reads that flag before merging anything (P0-A / U-6).
    if data and not complete:
        log.warning("policy_structure for %s is INCOMPLETE (answer truncated) "
                    "— stored as far as it was read; the tail of the schedule "
                    "may be missing", fn)
    if not isinstance(data, dict):
        return ({}, False) if return_status else {}
    # Keep only the keys we asked for, and only in the shapes we asked for.
    out: Dict[str, Any] = {}
    for k in (("sum_insured_rows", "excess", "property_definitions", "insured_items",
               "section_terms") if _fire
              else ("sum_insured_rows", "co_insurance", "excess", "clauses",
                    "warranties", "conditions", "exclusions", "addon_covers")):
        v = data.get(k)
        if isinstance(v, list):
            rows = [r for r in v if isinstance(r, dict)]
            if rows:
                out[k] = rows
    for k in (("facts",) if _fire else ("coverage_status", "premium")):
        d = data.get(k)
        if isinstance(d, dict) and d:
            kept = {str(a): str(b) for a, b in d.items()
                    if b is not None and str(b).strip()}
            if kept:
                out[k] = kept
    if return_status:
        return out, complete
    return out if complete else {}


# M-1 (2026-09-06) — recovery decomposition is bounded.
# An incomplete policy window is halved and re-extracted; without a bound that
# recursion runs until the text is indivisible (60k -> 30k -> 15k -> 7.5k ->
# ~4k), i.e. up to 63 leaf calls for ONE original window. A binary split at
# depth 2 is 1 + 2 + 4 = 7 calls, which is the ceiling below. The budget is
# allocated PER ORIGINAL WINDOW, never per case, so one bad window cannot
# starve the rest of the document or the other documents.
_RECOVERY_MAX_DEPTH = 2
_RECOVERY_MAX_CALLS = 7


def extract_policy_structure_all(fn: str, cache_bundle: str, router,
                                 loss_context: str = "",
                                 windows: Optional[List[Tuple[int, int, str]]] = None,
                                 domain_hints: str = "",
                                 single_pass: bool = False,
                                 profile: str = "",
                                 ) -> Dict[str, Any]:
    """extract_policy_structure over EVERY window of a long policy, merged.

    One window (the common case) is one call and behaves exactly as before.
    `single_pass=True` is the small-case route: the whole document is already
    in the cached prefix, so the window text is not repeated in the request.

    Windows are INDEPENDENT jobs, so they run concurrently (bounded by
    `_CALL_GATE`) and are merged afterwards in window order — the merge is
    order-deterministic regardless of completion order.
    """
    from backend.llm.router import UNAVAILABLE_KINDS, last_call_failure
    _why: List[str] = []            # router.FAILURE_KINDS the window calls met (same thread)

    if not windows:
        data, ok = extract_policy_structure(
            fn, cache_bundle, router, loss_context=loss_context,
            domain_hints=domain_hints, return_status=True, profile=profile)
        if ok:
            return data
        _cause = last_call_failure()
        return dict({"_incomplete_windows": ["unknown"]}, **({"_incomplete_reason": _cause} if _cause else {}))

    def _recover_window(w, use_bundle=False, depth=0, budget=None):
        """Return only complete subresults plus labels of unresolved pieces.

        M-1 cost safety: the decomposition is BOUNDED per original window by
        `_RECOVERY_MAX_DEPTH` and `_RECOVERY_MAX_CALLS`. The budget list is
        created per original window, so one pathological window can never
        starve the other windows or the other documents of the case.

        Exhausting the budget is a cost stop, NOT permission to accept partial
        business data: the unresolved piece is labelled and merged into
        nothing, exactly as an indivisible incomplete window already was.
        """
        if budget is None:
            budget = [_RECOVERY_MAX_CALLS]
        label = str(w[0]) if w[0] == w[1] else "%s-%s" % (w[0], w[1])
        if budget[0] <= 0:
            log.warning("policy_structure for %s window %s: recovery budget of "
                        "%d call(s) exhausted; this window stays INCOMPLETE and "
                        "contributes no rows", fn, label, _RECOVERY_MAX_CALLS)
            return {}, [label]
        budget[0] -= 1
        data, ok = extract_policy_structure(
            fn, cache_bundle, router, loss_context=loss_context,
            window=None if use_bundle else w,
            domain_hints=domain_hints, return_status=True, profile=profile)
        if ok:
            # Provenance: every row carries the pages it was read from (the
            # window that produced it), so a printed Sum Insured / excess /
            # provision can be traced to its page. No call, no row changed.
            for _rows in (data or {}).values():
                for _r in (_rows if isinstance(_rows, list) else []):
                    if isinstance(_r, dict):
                        _r.setdefault("source_pages", label)
            return data, []
        SR.fail("STRICT_POLICY_EXTRACTION_INCOMPLETE")
        _cause = last_call_failure()
        if _cause:
            _why.append(_cause)
        if _cause in UNAVAILABLE_KINDS:
            # refused by the spending limit / the provider: halves are refused the same way
            return {}, [label]
        halves =(_split_window(w, max(4000, len(w[2]) // 2))
                  if depth < _RECOVERY_MAX_DEPTH else [w])
        if len(halves) <= 1:
            log.warning("policy_structure for %s window %s remains INCOMPLETE; "
                        "partial rows are diagnostic only and will not be merged",
                        fn, label)
            return {}, [label]
        merged: Dict[str, Any] = {}
        incomplete: List[str] = []
        for half in halves:
            part, missing = _recover_window(half, use_bundle=False,
                                            depth=depth + 1, budget=budget)
            if part:
                _merge_policy_structure(merged, part)
            incomplete.extend(missing)
        return merged, incomplete

    from backend.llm.router import get_case as _ps_case1
    if single_pass:
        # The legal single-pass route has one complete document in the cached
        # prefix. If that response is incomplete, decompose this document only.
        from backend.llm.router import case_scope as _ps_scope1
        with _ps_scope1(_ps_case1(), "policy_structure", document=fn, window=0):
            data, incomplete = _recover_window(windows[0], use_bundle=True)
        if incomplete:
            data.setdefault("_incomplete_windows", incomplete)
            if _why:
                data["_incomplete_reason"] = _main_cause(_why)
        return data

    from backend.llm.router import case_scope as _ps_scope, get_case as _ps_case
    _ps_ledger_case = _ps_case()

    def _one(iw):
        wi, w = iw
        try:
            # A pool worker starts with an empty thread-local, so these calls
            # were attributed to no case and no operation at all — the most
            # expensive stage of the policy path was missing from the ledger.
            with _ps_scope(_ps_ledger_case, "policy_structure",
                           document=fn, window=wi):
                data, incomplete = _recover_window(w)
            return wi, data, incomplete
        except Exception as e:
            log.warning("policy_structure window %s-%s failed for %s: %s",
                        w[0], w[1], fn, e)
            return wi, {}, [str(w[0]) if w[0] == w[1]
                            else "%s-%s" % (w[0], w[1])]

    workers = min(len(windows), _max_concurrent())
    if SR.enabled():
        workers = 1
    parts: Dict[int, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        incomplete_by_window: Dict[int, List[str]] = {}
        for wi, part, missing in ex.map(_one, list(enumerate(windows))):
            parts[wi] = part or {}
            incomplete_by_window[wi] = missing
    out: Dict[str, Any] = {}
    _empty = []
    for wi in range(len(windows)):
        if parts.get(wi):
            _merge_policy_structure(out, parts[wi])
        if incomplete_by_window.get(wi):
            _empty.extend(incomplete_by_window[wi])
        elif not parts.get(wi):
            _empty.append("%s-%s" % (windows[wi][0], windows[wi][1]))
    if _empty:
        # A window that produced nothing is a HOLE in the policy structure and
        # looks exactly like a policy that has no clauses there. Say so.
        log.warning("policy_structure for %s: %d of %d window(s) returned "
                    "nothing (pages %s) — clauses printed on those pages are "
                    "NOT in this structure", fn, len(_empty), len(windows),
                    ", ".join(_empty))
        out.setdefault("_incomplete_windows", _empty)
        if _why:
            out["_incomplete_reason"] = _main_cause(_why)
    log.info("policy_structure for %s merged over %d window(s)", fn, len(windows))
    return out


def _build_all_fields() -> Dict[str, str]:
    """Union of EVERY field across all document types, so any uploaded document
    — whatever it is classified as, or even a completely unknown / unnamed OCR
    document — is asked for ALL possible fields. This removes the previous
    hard-coding where, e.g., security/held-at/capacity were only ever asked of
    a document classified 'JIR'. For a key that appears in several menus, the
    most detailed (longest) description is kept."""
    merged: Dict[str, str] = {}
    # GENERAL's key_values catch-all is added last so it always survives.
    order = [dt for dt in _DOC_FIELDS if dt != "GENERAL"] + ["GENERAL"]
    for dt in order:
        for k, desc in _DOC_FIELDS[dt].items():
            if k not in merged or len(desc) > len(merged[k]):
                merged[k] = desc
    return merged

_ALL_FIELDS: Dict[str, str] = _build_all_fields()


_MENU_BLOCK_CACHE: Dict[str, str] = {}


def _field_menu_block(profile: str = "") -> str:
    """The JSON shape every document extraction must return.

    ~17k characters of field vocabulary that is kept in the shared cached
    prefix. The vocabulary remains complete so an invoice can still supply item
    specs and an unnamed OCR document can still yield any field it actually
    contains. The IMPORTANT cost rule is that the RESPONSE is sparse: the model
    returns only keys for values it actually found and omits missing/null keys.
    This preserves evidence coverage while avoiding thousands of repeated null
    JSON values in every extraction response.
    """
    # _ALL_FIELDS is a module constant, so this ~17k-character block is the
    # same string every time. It was rebuilt on every call — once per
    # build_repo, again per build_plan.
    # The "fire" profile appends _FIRE_DOC_FIELDS; the default block is the
    # same string it always was.
    if profile in _MENU_BLOCK_CACHE:
        return _MENU_BLOCK_CACHE[profile]
    menu = dict(_ALL_FIELDS, **(_FIRE_DOC_FIELDS if profile == "fire" else {}))
    lines = [f'  "{k}": null,  // {desc}' for k, desc in menu.items()]
    block = ("===== REQUIRED JSON SHAPE =====\n"
             "Every extraction answer must be a JSON object in exactly this "
             "shape. Replace a null with the value only when it appears in the "
             "document text you are given; keep every field you cannot find as "
             "null.\n{\n" + "\n".join(lines) + "\n}")
    _MENU_BLOCK_CACHE[profile] = block
    return block


def _build_doc_question(doc_type: str, filename: str, fire: bool = False) -> str:
    # Keep the FULL field vocabulary in the shared cached prefix so no evidence
    # category is removed.  But make the response SPARSE: returning hundreds of
    # null keys on every document was pure output-token overhead.  A missing key
    # means the same thing as an explicit null to the parser, while a present key
    # still carries the exact value found in this document.
    # Fire ILA: the type is the content's own and the upload name is provenance only;
    # every other family keeps its question byte-for-byte.
    head = (f"This document was auto-classified from its content as: {doc_type}; its upload "
            f"file name is '{filename}'. Neither limits you, and the FILE NAME IS NEVER EVIDENCE: "
            f"never take a document's role, a party, a date, a cause, an amount or any other "
            f"value from its file name -- only from the text below.\n"
            f"LANGUAGE: the report is written in English. An item list printed in Hindi or another "
            f"language gives each item_quantities row in English -- item, specification, condition, "
            f"category and context as the English technical description of the SAME component and "
            f"condition, never another component whose name looks alike -- with every figure, unit, "
            f"make, model, rating and serial number exactly as printed, plus \"source_text\": the row's "
            f"own cells exactly as printed in their script (without its serial number), and "
            f"\"translation_uncertain\": [the words you could not render in English with certainty]. "
            f"A person's or place's name keeps the English spelling the documents give it; a "
            f"handwritten name you cannot read with certainty is copied as written, never guessed.\n\n"
            ) if fire else (
        f"This document was auto-classified as: {doc_type} (file: {filename}), "
        f"but do NOT let that limit you.\n\n")
    return head + (
        f"Extract EVERY field from the REQUIRED FIELD VOCABULARY given in the "
        f"cached context that actually appears anywhere in the text below. "
        f"Return ONLY fields for which the value is explicitly supported by "
        f"THIS document. OMIT fields that are missing; do NOT emit nulls. "
        f"Never invent, infer, or borrow a value from another document. "
        f"Read the WHOLE text, including tables and sections far down the page "
        f"(survey particulars, security details, project capacity, held-at, etc. "
        f"are often deep in the text).\n\n"
        f"Return ONLY one valid JSON object containing the found fields."
    )


# ─────────────────────────────────────────────────────────────────────────────
# Robust JSON parsing (newline-in-string tolerant) — proven approach reused
# from the existing observation parser.
# ─────────────────────────────────────────────────────────────────────────────
def _provider_truncated() -> bool:
    """True when the completion this thread just made was cut off by the token
    budget. Router-side flag (P0-A); False if the router predates it."""
    try:
        from backend.llm.router import last_call_truncated
        return bool(last_call_truncated())
    except Exception:
        return False


def _parse_json_lenient(raw: str) -> Optional[dict]:
    """Parse, salvaging a truncated object. Callers that must not accept a
    partial answer use _parse_json_checked instead."""
    return _parse_json_checked(raw)[0]


def _parse_json_checked(raw: str) -> Tuple[Optional[dict], bool]:
    """(parsed, complete).

    P0-A: `complete` is False when the object had to be SALVAGED — i.e. the
    model was cut off mid-JSON. A salvaged object parses and looks like a
    normal result, which is exactly why it used to be stored as a document's
    finished extraction; every field the model had not reached yet was silently
    absent and nothing said so.
    """
    if not raw:
        return None, False
    raw = re.sub(r"```json\s*", "", raw)
    raw = re.sub(r"```\s*$", "", raw).strip()
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if m:
        raw = m.group(0)
    try:
        return json.loads(raw), True
    except json.JSONDecodeError:
        pass
    # Escape raw newlines/tabs that sit INSIDE quoted string values. We walk the
    # text tracking whether we're inside a JSON string; any newline seen while
    # inside a string is replaced with the literal escape \n so json.loads works.
    out, in_str, esc = [], False, False
    for ch in raw:
        if esc:
            out.append(ch); esc = False; continue
        if ch == "\\":
            out.append(ch); esc = True; continue
        if ch == '"':
            in_str = not in_str; out.append(ch); continue
        if in_str and ch == "\n":
            out.append("\\n"); continue
        if in_str and ch == "\r":
            continue
        if in_str and ch == "\t":
            out.append("\\t"); continue
        out.append(ch)
    fixed = "".join(out)
    try:
        return json.loads(fixed), True
    except json.JSONDecodeError:
        pass
    # Last resort: the JSON was TRUNCATED (model hit the token cap mid-object).
    # Take from the first '{', drop any trailing partial key/value, and close
    # all still-open strings, objects and arrays so we salvage what arrived.
    start = fixed.find("{")
    if start < 0:
        return None, False
    s = fixed[start:]
    # If we're in the middle of a string, cut back to the last completed value.
    in_str, esc, depth_stack, last_safe = False, False, [], None
    res = []
    for ch in s:
        res.append(ch)
        if esc:
            esc = False; continue
        if ch == "\\":
            esc = True; continue
        if ch == '"':
            in_str = not in_str; continue
        if in_str:
            continue
        if ch in "{[":
            depth_stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if depth_stack:
                depth_stack.pop()
        elif ch == ",":
            last_safe = len(res)  # a complete key:value just ended
    salvage = "".join(res)
    if in_str:
        # cut at last completed value (before the dangling comma point)
        if last_safe:
            salvage = "".join(res[:last_safe]).rstrip().rstrip(",")
        else:
            salvage = salvage.rsplit('"', 2)[0]
    else:
        salvage = salvage.rstrip().rstrip(",")
    # close any still-open brackets
    closers = []
    in_str2, esc2 = False, False
    st = []
    for ch in salvage:
        if esc2: esc2=False; continue
        if ch=="\\": esc2=True; continue
        if ch=='"': in_str2=not in_str2; continue
        if in_str2: continue
        if ch in "{[": st.append("}" if ch=="{" else "]")
        elif ch in "}]":
            if st: st.pop()
    salvage += "".join(reversed(st))
    try:
        # SALVAGED, therefore INCOMPLETE — never report this as a whole answer.
        return json.loads(salvage), False
    except json.JSONDecodeError:
        return None, False


def _clean_value(v: Any) -> Any:
    """Drop nulls and obvious non-answers; keep structure for lists/dicts."""
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip()
        if s.lower() in ("", "null", "none", "n/a", "na", "not mentioned",
                         "not available", "not present", "not found", "-"):
            return None
        return s
    if isinstance(v, (list, dict)):
        return v if v else None
    return v


# ─────────────────────────────────────────────────────────────────────────────
# The repo builder.
# ─────────────────────────────────────────────────────────────────────────────
def _group_pages_by_file(pages: List[Page]) -> Dict[str, List[Page]]:
    groups: Dict[str, List[Page]] = {}
    for fn, pn, tx in pages:
        groups.setdefault(fn, []).append((fn, pn, tx))
    for fn in groups:
        groups[fn].sort(key=lambda p: p[1])
    return groups


def _doc_text(file_pages: List[Page], max_chars: int = 60000) -> str:
    """One document's text for the SHARED cross-reference bundle, bounded.

    This is context, never the extraction source: every value is extracted from
    the document's own page WINDOWS, which cover it in full (U-3). The bundle
    exists so one document can be disambiguated against the others, and it is
    sent as the prefix of many calls, so it has to stay bounded.

    P0-B (2026-09-06): the bound used to be a HEAD cap — the tail of a long
    document simply did not exist as far as the bundle was concerned, and a
    policy's endorsements, schedules and signature pages live at the END. It
    now keeps the head AND the tail and says, in the text, exactly what was left
    out, so nothing is missing silently.
    """
    chunks = []
    for _, pn, tx in file_pages:
        t = (tx or "").strip()
        if t:
            chunks.append(f"[p{pn}]\n{t}")
    whole = "\n\n".join(chunks)
    if len(whole) <= max_chars:
        return whole
    head_n = int(max_chars * 0.6)
    tail_n = max_chars - head_n
    omitted = len(whole) - max_chars
    return (whole[:head_n]
            + f"\n\n[... {omitted} characters from the middle of this document "
              f"are not reproduced in this shared index. They ARE read: this "
              f"document is extracted separately, page window by page window. "
              f"Never conclude that something is absent from the document "
              f"because it is absent here ...]\n\n"
            + whole[-tail_n:])


def _split_oversized(text: str, win_chars: int) -> List[str]:
    """Split one over-long page at paragraph boundaries, then at line
    boundaries, then (last resort) hard. Never silently drops anything: the
    concatenation of the parts is the whole text."""
    parts, cur = [], ""
    for block in re.split(r"(\n\s*\n)", text):
        if not block:
            continue
        if cur and len(cur) + len(block) > win_chars:
            parts.append(cur)
            cur = ""
        if len(block) > win_chars:
            for line in block.splitlines(keepends=True):
                if cur and len(cur) + len(line) > win_chars:
                    parts.append(cur)
                    cur = ""
                while len(line) > win_chars:          # a single monstrous line
                    parts.append(line[:win_chars])
                    line = line[win_chars:]
                cur += line
            continue
        cur += block
    if cur.strip():
        parts.append(cur)
    return [p for p in parts if p.strip()] or [text]


def _window_overlap_pages() -> int:
    try:
        return max(0, int(os.getenv("REPO_WINDOW_OVERLAP_PAGES", "1")))
    except ValueError:
        return 1


def _doc_windows(file_pages: List[Page], win_chars: int) -> List[Tuple[int, int, str]]:
    """U-3: split a document into consecutive PAGE windows, losing nothing.

    `_doc_text` head-caps, so on a 200-page policy every schedule, endorsement
    and clause list past ~60k characters was invisible to extraction - silently.
    This splits on page boundaries instead: the caller extracts each window and
    merges, so a document of any length is read end to end.

    OVERLAP (2026-09-05): a policy schedule, an SI table or a clause routinely
    runs across a page break, so a hard boundary can cut a row in half and lose
    it from BOTH windows. The last REPO_WINDOW_OVERLAP_PAGES page(s) of a window
    are therefore repeated at the head of the next one. Duplicates are harmless:
    `_merge_flat` is fill-if-empty and `_merge_policy_structure` de-duplicates
    on `_ps_row_key`. Set the env var to 0 to disable.

    Returns [(first_page, last_page, text)]; always at least one window.
    """
    pages = []
    for _, pn, tx in file_pages:
        t = (tx or "").strip()
        if not t:
            continue
        # A DOCX / TXT / image is extracted as ONE page, so a 300k-character
        # policy wording delivered as .docx had no page boundary to split on and
        # went to the model whole. Split an over-long page at paragraph
        # boundaries (never mid-sentence) and label every part with its page.
        if len(t) > win_chars:
            for k, part in enumerate(_split_oversized(t, win_chars), start=1):
                pages.append((pn, "[p%d.%d]\n%s" % (pn, k, part)))
        else:
            pages.append((pn, "[p%d]\n%s" % (pn, t)))
    if not pages:
        return [(0, 0, "")]

    ov = _window_overlap_pages()
    wins: List[Tuple[int, int, str]] = []
    cur: List[Tuple[int, str]] = []
    used = 0
    for pn, chunk in pages:
        if cur and used + len(chunk) > win_chars:
            wins.append((cur[0][0], cur[-1][0], "\n\n".join(c for _, c in cur)))
            # Carry the tail page(s) forward so a table or clause that spans the
            # break is seen whole by at least one window.
            carry = cur[-ov:] if ov else []
            # Never carry so much that the next window has no room for new text.
            while carry and sum(len(c) for _, c in carry) > win_chars // 2:
                carry = carry[1:]
            cur = list(carry)
            used = sum(len(c) for _, c in cur)
        cur.append((pn, chunk))
        used += len(chunk)
    if cur:
        wins.append((cur[0][0], cur[-1][0], "\n\n".join(c for _, c in cur)))
    return wins or [(0, 0, "")]


# The extraction SCHEMA a document record was asked under; part of its src_hash, so a
# schema change re-reads every document once (never on a model or wording change).
_EXTRACTION_SCHEMA = "roles-events-1"


def _deep_model_name() -> str:
    """The model the deep extraction tier calls now (recorded with a record; never a
    reason to re-read one)."""
    try:
        from backend.llm.router import task_model
        return str(task_model("deep") or "")
    except Exception:
        return ""


def _incomplete_pages(labels) -> set:
    """The page numbers a record's incomplete window labels name ('5', '3-4'); a P8 unit id
    names none."""
    out = set()
    for lab in labels or ():
        m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*", str(lab))
        if m:
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            out.update(range(min(a, b), max(a, b) + 1))
    return out


def _main_cause(kinds) -> str:
    """The failure kind (router.FAILURE_KINDS) met most often -- the cause a note names."""
    kinds = [k for k in kinds or () if k]
    return max(sorted(set(kinds)), key=kinds.count) if kinds else ""


def _policy_windows_unread(rec: Dict[str, Any]) -> list:
    """The windows a record's policy-structure read left incomplete ([] = none)."""
    ps = (rec.get("fields") or {}).get("policy_structure") if isinstance(rec, dict) else None
    return list((ps or {}).get("_incomplete_windows") or []) if isinstance(ps, dict) else []


def fire_policy_read_incomplete(rec: Dict[str, Any]) -> bool:
    """A v1 Fire policy record whose ONE read (_FIRE_POLICY_QUESTION) left windows unread: the
    explicit Re-Extract reads it again (a reused record never re-read it, so a read the
    spending limit refused stayed unread for good)."""
    return (isinstance(rec, dict) and not rec.get("policy_read")
            and str(rec.get("extraction_profile") or "") == "fire"
            and str(rec.get("doc_type") or "").upper() in ("POLICY", "ENDORSEMENT")
            and bool(_policy_windows_unread(rec)))


_WIN_PAGE_RE = re.compile(r"^\[p\d+(?:\.\d+)?\]$", re.M)


def _split_window(win: Tuple[int, int, str], win_chars: int
                  ) -> List[Tuple[int, int, str]]:
    """Split ONE extraction window in half. Lossless.

    Used when a window's answer came back empty - the usual cause is a JSON
    reply truncated by the completion budget. Re-sending the same giant request
    with a doubled budget is the uncontrolled retry loop this architecture
    forbids; halving the request both shrinks the answer and keeps every
    character covered.

    Splits on the page markers `_doc_windows` writes ([p12] / [p12.3]). A
    window that is one indivisible page part is split at paragraph boundaries
    by `_split_oversized`. The concatenation of the parts is the input, so
    nothing is dropped. Returns [win] unchanged when it cannot be split.
    """
    p0, p1, text = win
    if not text or len(text) < 2000:
        return [win]
    blocks = [b for b in re.split(r"\n\n(?=\[p\d)", text) if b.strip()]
    if len(blocks) > 1:
        mid = len(blocks) // 2
        a, b = "\n\n".join(blocks[:mid]), "\n\n".join(blocks[mid:])
        if a.strip() and b.strip():
            return [(p0, p0, a), (p0, p1, b)]
    parts = _split_oversized(text, max(4000, len(text) // 2))
    if len(parts) > 1:
        return [(p0, p1, t) for t in parts]
    return [win]


def _merge_flat(dst: Dict[str, Any], src: Dict[str, Any],
                pages: Optional[Dict[str, str]] = None,
                page_label: str = "") -> Dict[str, Any]:
    """Fill-if-empty merge across windows of the SAME document. An earlier
    window's value wins (documents read head to tail); a field only a later
    page carries is picked up instead of being lost.

    U-16: when `pages` is given, each field taken here records the page range
    of the window it came from — document-level provenance becomes page-level
    at window granularity, with no extra model call."""
    for k, v in (src or {}).items():
        if v is None:
            continue
        cur = dst.get(k)
        if cur is None or (isinstance(cur, str) and not cur.strip()):
            dst[k] = v
            if pages is not None and page_label:
                pages[k] = page_label
    return dst


def _ps_row_key(r: Dict[str, Any]) -> str:
    """Identity of a policy-structure row, for cross-window de-duplication."""
    name = str(r.get("description") or r.get("name") or r.get("claim_type")
               or r.get("insurer") or "")
    if r.get("identifier"):            # two identical machines differ by tag
        name = str(r["identifier"]) + " " + name
    if not name and r.get("text"):     # a section term: its section + wording
        name = "%s %s %s" % (r.get("section") or "", r.get("kind") or "", r["text"])
    val = str(r.get("amount") or r.get("value") or r.get("limit")
              or r.get("share") or "")
    # The same wording under two SECTIONS (or interests) is two provisions. The
    # window a row was read from is not part of its identity: overlapping
    # windows read the same printed row twice.
    context = "|".join(re.sub(r"\s+", " ", str(r.get(k) or "")).strip().lower()
                       for k in ("section", "interest"))
    return (context + "|" + re.sub(r"\s+", " ", name).strip().lower() + "|"
            + re.sub(r"[^\w.%]", "", val).lower())


def _merge_policy_structure(dst: Dict[str, Any], src: Dict[str, Any]) -> Dict[str, Any]:
    """Union the list-valued policy structure across windows of one policy.
    Nothing is dropped; an identical row seen twice is kept once."""
    for k, v in (src or {}).items():
        if isinstance(v, list):
            have = {_ps_row_key(r) for r in dst.get(k, []) if isinstance(r, dict)}
            merged = list(dst.get(k, []))
            for r in v:
                if not isinstance(r, dict):
                    continue
                rk = _ps_row_key(r)
                if rk in have:
                    continue
                have.add(rk)
                merged.append(r)
            if merged:
                dst[k] = merged
        elif isinstance(v, dict):
            cur = dict(dst.get(k) or {})
            for a, b in v.items():
                if a not in cur or not str(cur.get(a) or "").strip():
                    cur[a] = b
            if cur:
                dst[k] = cur
    return dst


# Narrative-relevance order for the shared bundle. Evidence documents first;
# POLICY intentionally LAST (narrative sections must not source from it, and
# if the budget ever pinches, the policy text is what gets trimmed).
_BUNDLE_PRIORITY = ["JIR", "MOM", "POLICE", "INTIMATION", "INVOICE",
                    "STATEMENT", "GR_LR", "GENERAL", "POLICY", "ENDORSEMENT"]

def _policy_bundle_cap() -> int:
    """Per-POLICY-document ceiling for the NARRATIVE bundle. 0 disables it.

    The narrative prompts forbid sourcing from the policy — `_ALL_DOCS_RULE`
    says in so many words "Do NOT use the POLICY document as a source for these
    sections; it is included for reference only" — yet on a real 10-document
    case the POLICY-classified documents were 77% of the bundle, and the bundle
    is the cached prefix of every narrative call. The one narrative section that
    legitimately wants the policy (`about_the_insured`, for the insured's
    business/occupancy) reads it off the SCHEDULE HEAD, and `_doc_text` keeps
    the head. So the reference copy is capped rather than carried whole.
    """
    try:
        return max(0, int(os.getenv("REPO_BUNDLE_POLICY_MAX_CHARS", "12000")))
    except ValueError:
        return 12000


def _build_cache_bundle(groups: Dict[str, List[Page]], max_chars: int = 0,
                        doc_types: Optional[Dict[str, str]] = None,
                        policy_cap: int = 0) -> str:
    """The shared, cached document bundle sent with EVERY extraction call so
    the model can cross-reference ALL uploaded documents.

    v2 — the old builder capped the whole bundle at 60k chars and BROKE out of
    the loop, so on big cases only the first 4-5 documents were visible to the
    narrative (FIR/JIR/invoices later in the loop were silently dropped —
    "content from only 1-2 documents"). Now:
      • budget default 360k chars (~90-100k tokens; Sonnet's 200k context and
        Anthropic prompt-caching keep this cheap: full price once, ~10% after)
      • EVERY document is guaranteed a minimum slice — nothing is invisible
      • remaining budget is dealt in evidence-priority order (JIR/MOM, FIR,
        intimation, invoices, statements, ... POLICY last)
    Tunables: REPO_BUNDLE_MAX_CHARS, REPO_BUNDLE_DOC_MAX_CHARS.
    """
    if not groups:
        return ""
    budget   = max_chars or int(os.getenv("REPO_BUNDLE_MAX_CHARS", "600000"))
    doc_cap  = int(os.getenv("REPO_BUNDLE_DOC_MAX_CHARS", "60000"))
    min_each = 4000

    docs = []   # (priority_idx, fn, dtype, full_text)
    for fn, fpages in groups.items():
        # P7-3: reuse the caller's classification. Classifying again here ran
        # on the CAPPED text while build_repo classified the FULL text, so the
        # two could disagree — and the label the model is told is this one.
        dtype = (doc_types or {}).get(fn) or classify_document(
            _doc_text(fpages, max_chars=doc_cap), fn)
        _cap = doc_cap
        if policy_cap and dtype in ("POLICY", "ENDORSEMENT"):
            _cap = min(doc_cap, policy_cap)
        text = _doc_text(fpages, max_chars=_cap)
        try:
            pr = _BUNDLE_PRIORITY.index(dtype)
        except ValueError:
            pr = _BUNDLE_PRIORITY.index("GENERAL")
        docs.append((pr, fn, dtype, text))
    docs.sort(key=lambda d: d[0])

    # pass 1 — guaranteed minimum slice for every document
    alloc = {fn: min(len(t), min_each) for _, fn, _, t in docs}
    used  = sum(alloc.values()) + 60 * len(docs)   # + headers estimate
    # pass 2 — grow docs to full (capped) size in priority order
    for _, fn, _, t in docs:
        want = len(t) - alloc[fn]
        if want <= 0:
            continue
        room = budget - used
        if room <= 0:
            break
        give = min(want, room)
        alloc[fn] += give
        used += give

    parts = []
    for _, fn, dtype, t in docs:
        parts.append(f"===== DOCUMENT: {fn} (TYPE: {dtype}) =====\n{t[:alloc[fn]]}")
    return "\n\n".join(parts)


# ─────────────────────────────────────────────────────────────────────────────
# Cross-reference DIGEST — the extraction context (2026-09-05).
#
# Until now every per-document extraction call carried the FULL document bundle
# (up to 600k chars / ~150k tokens) as its cached prefix, while the prompt told
# the model to fill values from ONE document only and to use the others "to
# disambiguate". So the whole case was re-sent on every call to serve a
# disambiguation role that a few identity lines per document already fill, the
# document being extracted was sent twice once it needed windowing (once in the
# bundle, once in the prompt), and the prompt the model actually had to reason
# over was two orders of magnitude larger than the task.
#
# Extraction now gets: this compact digest as the shared cached prefix + the
# COMPLETE text of the window being extracted in the prompt. Nothing is lost —
# every document is still read end to end, by its own call. The full bundle is
# still built and still used by the narrative stage, which genuinely writes
# from all documents at once.
# ─────────────────────────────────────────────────────────────────────────────
_XREF_IDENT_RE = re.compile(
    r"^.{0,120}\b("
    r"polic(?:y|ies)\s*(?:no|number)|claim\s*(?:no|number)|"
    r"insured|insurer|name\s+of\s+(?:the\s+)?insured|"
    r"period\s+of\s+insurance|policy\s+period|"
    r"date\s+of\s+(?:loss|survey|appointment|accident|incident)|"
    r"sum\s+insured|invoice\s*no|fir\s*no|ref(?:erence)?\s*no"
    r")\b.{0,160}$",
    re.I)


def _xref_ident_lines(text: str, limit: int = 8) -> List[str]:
    """Identity lines from deeper in a document — the handful of facts another
    document's extraction may legitimately need to disambiguate against."""
    out: List[str] = []
    seen = set()
    for ln in text.splitlines():
        ln = re.sub(r"\s+", " ", ln).strip()
        if not (12 <= len(ln) <= 200) or ln.lower() in seen:
            continue
        if _XREF_IDENT_RE.match(ln):
            seen.add(ln.lower())
            out.append(ln)
            if len(out) >= limit:
                break
    return out


def _build_xref_digest(groups: Dict[str, List[Page]],
                       doc_types: Optional[Dict[str, str]] = None,
                       per_doc: int = 0, total: int = 0) -> str:
    """Compact "what else is in this case" context for per-document extraction.

    Per document: name, type, page count, the opening slice (letterhead,
    schedule header, subject line — where identity almost always lives) and up
    to 8 identity lines found deeper in. Tunables: REPO_XREF_DOC_CHARS,
    REPO_XREF_MAX_CHARS.
    """
    if not groups:
        return ""
    per_doc = per_doc or int(os.getenv("REPO_XREF_DOC_CHARS", "2500"))
    total = total or int(os.getenv("REPO_XREF_MAX_CHARS", "60000"))
    parts: List[str] = [
        "===== CASE DOCUMENT INDEX (cross-reference only) =====",
        "These are the OTHER documents uploaded for this case, in summary. Use "
        "them ONLY to disambiguate what you read in the document you are asked "
        "to extract. NEVER copy a value from here into your answer — the "
        "document you must extract is reproduced in full in the request.",
    ]
    used = sum(len(p) for p in parts)
    for fn, fpages in groups.items():
        dtype = (doc_types or {}).get(fn) or "GENERAL"
        head = _doc_text(fpages, max_chars=per_doc)
        joined = "\n".join((tx or "") for _, _, tx in fpages)
        idents = [ln for ln in _xref_ident_lines(joined) if ln not in head]
        block = (f"\n----- {fn} (TYPE: {dtype}, {len(fpages)} page(s)) -----\n"
                 f"{head[:per_doc]}")
        if idents:
            block += "\n[key lines] " + " | ".join(idents)
        if used + len(block) > total:
            block = block[:max(0, total - used)]
            if block:
                parts.append(block)
            break
        parts.append(block)
        used += len(block)
    return "\n".join(parts)


# -----------------------------------------------------------------------------
# Relevance RE-JUDGEMENT (2026-09-06)
#
# Rule 13 of the policy-structure prompt tags every sum-insured row, excess and
# add-on with `applies_to_loss`. That judgement is a function of the reported
# loss, which the pipeline only understands fully once the narrative exists --
# so a policy extracted under a thinner loss context has to be re-judged.
#
# It used to be re-judged by RE-RUNNING THE WHOLE STRUCTURED EXTRACTION over
# every window of the policy: on a 200-page schedule that is N deep calls over
# ~60k characters each, repeated on every prefetch whose narrative moved, to
# change nothing but a boolean flag.
#
# Rule 13 says the verdict is judged from "the row's LABEL and SECTION and from
# the reported cause and affected property" -- all of which are already in the
# extracted rows. So this re-judges from the ROWS, in one small call, and
# writes back ONLY the flag and its reason. Amounts, wordings, order, serials
# and every other field are untouched, and on any failure the existing flags
# are kept (and a missing flag still means relevant).
# -----------------------------------------------------------------------------
# Every list whose rows carry a relevance verdict. The four policy-wording
# lists were NOT here, so a policy's whole exclusion / condition / clause /
# warranty inventory reached Policy Particulars unjudged and printed in full —
# a communicable-disease exclusion under a stolen-cable claim. The verdict is
# what decides what prints (repo_fill._relevant); the rows themselves are
# never deleted.
_REJUDGE_LISTS = ("sum_insured_rows", "excess", "addon_covers",
                  "clauses", "warranties", "conditions", "exclusions")
_REJUDGE_BATCH = 120

_REJUDGE_PROMPT = """You are re-checking which rows of an ALREADY EXTRACTED policy
structure govern ONE reported loss. You are NOT extracting anything: every row
below was copied verbatim from the policy and is final.

For EVERY row id listed, decide whether that row applies to the reported loss.

Judge from the row's own label, its section and its kind, against the reported
cause and the affected property. NEVER judge from the size of a figure and
never from whether words like "sum", "loss" or "premium" appear near it, and
never from a single shared word ("motor" in a clause does not make it apply to
a motor loss). A section heading applies when any of its children do.

THREE answers, not two:
  true         -- the reported loss (what was affected, how, the cause, the
                  section that responds) materially connects this row to it;
  false        -- it does not: another property, another peril, another
                  section, or administrative boilerplate;
  "uncertain"  -- the reported loss does not say enough to decide either way.
Never answer true merely to be safe: an uncertain row is kept for the
surveyor, one click away, and is not printed as applicable.

A REPORTED, ALLEGED or SUSPECTED cause is not an established cause. Judge
against what the reported loss actually establishes; a row that applies only
if an unconfirmed cause is true is "uncertain", not true.

EXCLUSIONS are the exception to that default. A policy prints dozens of
standard exclusions and almost none of them bears on any one loss. An
exclusion applies ONLY when the reported cause, the affected property or a
survey finding creates a GENUINE connection a surveyor would have to address.
A communicable-disease, cyber, marine, cold-storage, unoccupied-premises,
boiler, aircraft-pressure-wave, ground-works or confiscation exclusion does
not apply to a theft of cable; an electrical short-circuit exclusion does not
apply when the documented cause is theft. Not enough evidence to connect an
exclusion to this loss = false. Never mark an exclusion true merely because a
word in it matches a word in the case.

CLAUSES, WARRANTIES and CONDITIONS apply when they are materially connected to
this loss, the affected property, the coverage that responds or the assessment
of this claim; administrative boilerplate with no bearing on it does not.

INSURED INTEREST. A section that insures the insured's OWN property (material
damage, machinery breakdown, the insured's equipment, stock or building) is
connected to a loss only when the damaged property is the insured's own, or the
section's own wording extends to property of others (held in trust, in the
insured's care, custody or control). When the reported loss records the damaged
property as another party's -- its owner named apart from the insured, a
customer's, carrier's or shipping line's goods, equipment or container held by
the insured -- an own-property section is "uncertain", and a liability or
care-and-custody section is true only when its own trigger (the insured's legal
or contractual liability) is established, otherwise "uncertain". A row label
that merely resembles the damaged property ("equipment", "container",
"handling") is never by itself a connection.

Return STRICT JSON only, no commentary:
{"rows": [{"id": "<id exactly as given>",
           "applies_to_loss": true | false | "uncertain",
           "relevance": "<max 12 words>"}]}

"relevance" is REQUIRED on a row you answer true or "uncertain", and on every sum_insured_rows
row whatever you answer -- those two are the only reasons anything reads. OMIT
"relevance" entirely on any other row you answer false: the verdict is the
answer there, and a sentence explaining a rejected exclusion is never shown to
anyone.

Every id must appear exactly once. Do not add, remove, reword or re-value any
row -- your answer changes a flag and a reason, nothing else.
"""

# Appended ONLY for a policy read under the Fire extraction profile: the Fire
# ILA states only the cover that responds to THIS loss, so a Fire schedule row
# the reported loss does not connect to the damaged property is false, not
# "uncertain".
_FIRE_REJUDGE_ADDENDUM = """
FIRE / PROPERTY POLICY. A sum_insured_rows row applies ONLY
when the property it insures is part of what was damaged or claimed in this
loss AND its section's peril is this loss's peril: a burglary, money or theft
section does not respond to a fire unless the reported loss says so, and a
building row applies only when the building itself is damaged or claimed. An
excess row applies only to a section that responds to this loss. When the
reported loss does not connect a row to what was damaged, answer false.
"""


def _rejudge_rows_block(ps: Dict[str, Any]) -> List[Tuple[str, str]]:
    """[(id, one-line description)] for every row a verdict is wanted on."""
    out: List[Tuple[str, str]] = []
    for lk in _REJUDGE_LISTS:
        for i, r in enumerate(ps.get(lk) or []):
            if not isinstance(r, dict):
                continue
            name = str(r.get("description") or r.get("name")
                       or r.get("claim_type") or "").strip()
            if not name:
                continue
            if str(r.get("kind") or "").strip().lower() == "continuation":
                # Not an item of its own — repo_fill folds it into the item
                # above it before anything reads the list.
                continue
            bits = [name]
            if lk not in ("sum_insured_rows", "excess", "addon_covers"):
                bits.append("list: " + lk)
            sec = str(r.get("section") or "").strip()
            if sec:
                bits.append("section: " + sec)
            kind = str(r.get("value_kind") or "").strip()
            if kind:
                bits.append("kind: " + kind)
            # NO amount. The figure is deliberately withheld: the verdict is
            # "does this row govern this loss", and a model that can see the
            # number judges by its size — which is the one thing the prompt
            # forbids. Whether a Sum Insured row carries a genuine monetary
            # value is decided DETERMINISTICALLY (repo_fill.is_si_amount), not
            # by the classifier, so the figure is not an input it needs.
            lim = str(r.get("limit") or "").strip()
            if lim:
                bits.append("limit: " + lim)
            out.append(("%s:%d" % (lk, i), " | ".join(bits)))
    return out


# ── Section evidence for the relevance judgement ─────────────────────────────
# A row label alone ("<cover name> | section: <section heading>") does not
# say what the section covers. Whether it responds to a loss often depends on
# the section's OWN wording -- in transit / in safe / in premises, its per-
# transit or per-event limit, the conditions and warranties written for it --
# and a classifier that is never shown them can only answer "uncertain". A
# policy read that keeps those terms (the Fire read's `section_terms`, rule 15)
# gets them handed to the judgement, grouped by section, for the sections the
# batch is judging. Evidence only: the terms are not rows to answer, nothing is
# printed from them, and a policy that carries none sends the prompt unchanged.
_SECTION_TERM_MAX = 10          # terms per section
_SECTION_TERM_CHARS = 300       # characters per term

_SECTION_EVIDENCE_ADDENDUM = """
POLICY SECTION EVIDENCE. After the rows, some sections carry the terms the
schedule prints for THAT section: what it covers (which property, where, in
what circumstances), its limits, and the conditions, warranties, clauses and
exclusions written for it. They are evidence for judging that section's rows;
they are NOT rows and get no answer. Judge a sum_insured_rows or excess row
from the reported loss AND its section's evidence: a section whose own wording
covers the property and the circumstances of this loss is connected to it; a
section whose wording covers neither is not. A condition or warranty of the
section is part of what the section says -- it does not by itself make a row
true or false. Answer "uncertain" only when the loss and the section's
evidence together still leave the connection open.
"""


def _norm_section(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def _section_terms_by_section(ps: Dict[str, Any]) -> Dict[str, List[Tuple[str, Dict[str, Any]]]]:
    """{normalised section: [(term id, term row)]} of a policy's section terms."""
    out: Dict[str, List[Tuple[str, Dict[str, Any]]]] = {}
    for i, t in enumerate(ps.get("section_terms") or []):
        if not isinstance(t, dict) or not str(t.get("text") or "").strip():
            continue
        sec = _norm_section(t.get("section"))
        if sec:
            out.setdefault(sec, []).append(("section_terms:%d" % i, t))
    return out


def _terms_for_section(terms: Dict[str, List[Tuple[str, Dict[str, Any]]]],
                       section: Any) -> Tuple[str, List[Tuple[str, Dict[str, Any]]]]:
    """(matched section key, its terms) -- the exact section, else the one
    section whose name contains / is contained in this one."""
    sec = _norm_section(section)
    if not sec or not terms:
        return "", []
    if sec in terms:
        return sec, terms[sec][:_SECTION_TERM_MAX]
    near = [k for k in terms if len(k) >= 4 and (k in sec or sec in k)]
    if len(near) == 1:
        return near[0], terms[near[0]][:_SECTION_TERM_MAX]
    return "", []


def _section_evidence_block(ps: Dict[str, Any], batch_rows: List[Dict[str, Any]],
                            terms: Dict[str, List[Tuple[str, Dict[str, Any]]]]) -> str:
    """The evidence listing for the sections this batch's rows belong to."""
    seen, parts = set(), []
    for r in batch_rows:
        key, got = _terms_for_section(terms, r.get("section"))
        if not got or key in seen:
            continue
        seen.add(key)
        head = str(got[0][1].get("section") or r.get("section") or "").strip()
        lines = ["[%s]" % head]
        for tid, t in got:
            txt = re.sub(r"\s+", " ", str(t.get("text") or "")).strip()
            if len(txt) > _SECTION_TERM_CHARS:
                txt = txt[:_SECTION_TERM_CHARS].rstrip() + " ..."
            kind = str(t.get("kind") or "term").strip() or "term"
            lines.append("  - %s :: %s: %s" % (tid, kind, txt))
        parts.append("\n".join(lines))
    return "\n".join(parts)


# Exceptions that mean the CODE is wrong, not that the provider or the
# document was. Never swallowed silently (R-5).
_BUG_EXC = (NameError, AttributeError, ImportError, TypeError, IndexError,
            SyntaxError, AssertionError)


def rejudge_policy_relevance(ps: Dict[str, Any], loss_context: str, router,
                             cache_context: str = "", fn: str = "",
                             stale: Optional[List[str]] = None,
                             profile: str = "") -> bool:
    """Re-decide `applies_to_loss` on an already-extracted policy structure.

    Mutates `ps` in place. Returns True when at least one verdict was applied.
    Never changes an amount, a wording, an order or a serial.
    """
    if not ps or not loss_context or router is None:
        return False
    rows = _rejudge_rows_block(ps)
    if not rows:
        return False
    changed = False
    # R-2: a rejected batch leaves every row on its previous verdict and used
    # to say so only in the log. The ids that kept a stale flag are reported
    # through `stale` (never written into `ps` - the policy structure carries
    # business data only). The flags themselves are never invented.
    _stale_rows: List[str] = [] if stale is None else stale
    _terms = _section_terms_by_section(ps)

    def _row_of(rid: str):
        lk, _, idx = rid.rpartition(":")
        try:
            r = (ps.get(lk) or [])[int(idx)]
        except (ValueError, IndexError, TypeError):
            return None
        return r if isinstance(r, dict) else None

    for start in range(0, len(rows), _REJUDGE_BATCH):
        batch = rows[start:start + _REJUDGE_BATCH]
        listing = "\n".join("%s :: %s" % (rid, desc) for rid, desc in batch)
        evidence = _section_evidence_block(
            ps, [r for r in (_row_of(rid) for rid, _ in batch) if r], _terms) if _terms else ""
        prompt = (_REJUDGE_PROMPT
                  + (_FIRE_REJUDGE_ADDENDUM if profile == "fire" else "")
                  + (_SECTION_EVIDENCE_ADDENDUM if evidence else "")
                  + "\n\n===== REPORTED LOSS =====\n" + loss_context
                  + "\n\n===== POLICY ROWS (id :: label) =====\n" + listing
                  + ("\n\n===== POLICY SECTION EVIDENCE (not rows; no answer) =====\n"
                     + evidence if evidence else ""))
        try:
            from backend.llm.router import call_with_completion
            with _CALL_GATE():
                # NO document bundle. Measured on a real case: this pass sent
                # the whole 46k-token case bundle as the cached prefix of every
                # batch, to classify a list of `id :: label` lines the prompt
                # already carries in full — the first batch paid for 46k tokens
                # at full price and each later one at the cached rate, for a
                # prefix the prompt never tells the model to read. The verdict
                # is judged from the row's own label, its section and its kind
                # against the REPORTED LOSS block below, exactly as the prompt
                # says; nothing in the bundle was an input to it.
                #
                # "classify" tier: this is grouped classification over labels,
                # not extraction. It is the middle tier (OPENAI_CLASSIFY_MODEL,
                # which defaults to the FAST tier), never the reasoning model.
                outcome = call_with_completion(
                    router, "cached_complete", prompt,
                    cache_context="", task="classify",
                    max_tokens=1200 + 24 * len(batch), system=_COMMON_RULES)
            raw = outcome.text
        except Exception as e:
            log.warning("relevance re-judge call failed for %s: %s", fn, e)
            return changed
        data, _whole = _parse_json_checked(raw)
        data = data or {}
        if not _whole or not outcome.complete:
            log.warning("relevance re-judge answer for %s was truncated — only "
                        "the verdicts that arrived are applied; the rest keep "
                        "their existing flag", fn)
            _stale_rows.extend(rid for rid, _ in batch)
            # A partial verdict list is not a completed logical batch. Applying
            # its prefix would silently leave tail rows with a different
            # completion contract, so retain every prior verdict in this batch.
            continue
        verdicts = data.get("rows")
        if not isinstance(verdicts, list):
            log.warning("relevance re-judge returned no usable verdicts for %s", fn)
            _stale_rows.extend(rid for rid, _ in batch)
            continue
        valid = {rid for rid, _ in batch}
        for v in verdicts:
            if not isinstance(v, dict):
                continue
            rid = str(v.get("id") or "")
            if rid not in valid or ":" not in rid:
                continue
            lk, _, idx = rid.rpartition(":")
            try:
                row = (ps.get(lk) or [])[int(idx)]
            except (ValueError, IndexError, TypeError):
                continue
            if not isinstance(row, dict):
                continue
            if "applies_to_loss" not in v:
                # A verdict the answer simply did not contain is NOT a verdict.
                # Defaulting it to True here re-introduced fail-open inclusion
                # through the back door: the row must stay unjudged so the
                # report withholds it and the surveyor is offered it.
                continue
            # Three states. `bool()` is wrong here: bool("false") is True, and
            # an "uncertain" answer is neither verdict.
            _av = v.get("applies_to_loss")
            _as = str(_av).strip().lower()
            if _av is True or _as in ("true", "yes", "1"):
                row["applies_to_loss"] = True
            elif _av is False or _as in ("false", "no", "0"):
                row["applies_to_loss"] = False
            elif _as in ("uncertain", "unsure", "unknown", "undetermined"):
                row["applies_to_loss"] = "uncertain"
            else:
                continue                      # not a verdict: the row stays unjudged
            rel = str(v.get("relevance") or "").strip()
            if rel:
                row["relevance"] = rel[:120]
            # Provenance: the section terms this verdict was judged with.
            _, _shown = _terms_for_section(_terms, row.get("section")) if evidence else ("", [])
            if _shown:
                row["section_evidence"] = [
                    {"term": tid, "kind": str(t.get("kind") or ""),
                     "document": fn or str(t.get("source_file") or ""),
                     "pages": str(t.get("source_pages") or "")}
                    for tid, t in _shown]
            else:
                row.pop("section_evidence", None)
            changed = True
    return changed


def _refresh_relevance_over(documents: Dict[str, Any], loss_context: str,
                            router, cache_context: str = "") -> bool:
    """Re-judge `applies_to_loss` on every POLICY/ENDORSEMENT in `documents`
    whose stored verdict was decided under a DIFFERENT loss context.

    ONE implementation, two callers: build_repo (for documents it reused) and
    report_prefetch once the narrative exists (§2: relevance is judged after
    the case is understood, not before). Mutates the document dicts in place —
    the rows are the same objects the repo's `by_field` index points at, so a
    re-judged verdict is visible to every reader without rebuilding the index.
    Returns True when at least one document's verdicts changed.
    """
    if not documents or not loss_context or router is None:
        return False
    ctx_hash = hashlib.md5(loss_context.encode("utf-8", "ignore")).hexdigest()
    changed = False
    for fn, d in documents.items():
        if not isinstance(d, dict):
            continue
        if d.get("doc_type") not in ("POLICY", "ENDORSEMENT"):
            continue
        if d.get("ps_ctx") == ctx_hash:
            continue
        ps = dict((d.get("fields") or {}).get("policy_structure") or {})
        if not ps:
            # Nothing extracted to re-judge (an old repo, or a document the
            # structured pass never produced anything for). Leave it alone
            # rather than paying for a full re-extraction on a flag change.
            d["ps_ctx"] = ctx_hash
            continue
        try:
            _stale: List[str] = []
            _rj = rejudge_policy_relevance(ps, loss_context, router,
                                           cache_context=cache_context, fn=fn,
                                           stale=_stale,
                                           profile=str(d.get("extraction_profile") or ""))
            # Surveyor-visible only, alongside `incomplete_windows`; never
            # a statement about the policy itself.
            d["relevance_incomplete"] = _stale
            if _rj:
                d.setdefault("fields", {})["policy_structure"] = ps
                changed = True
                log.info("policy relevance re-judged for %s (rows only, "
                         "no re-extraction)", fn)
        except Exception as e:
            log.warning("policy relevance refresh failed for %s: %s", fn, e)
            continue
        d["ps_ctx"] = ctx_hash
    return changed


def refresh_policy_relevance(repo: Dict[str, Any], loss_context: str, router,
                             session_id: str = "", context_key: str = "") -> bool:
    """Run the ONE authoritative policy relevance stage.

    ILA and FSR may generate different narrative prose for the same loss. Reuse
    the first rich relevance context when stable claim facts and policy source
    versions are unchanged; invalidate it when new/changed policy evidence or
    stable claim facts arrive.
    """
    if not repo:
        return False

    source_fp = _policy_source_fingerprint(repo)
    cache = repo.get("_relevance_cache") or {}
    can_reuse = bool(
        context_key
        and cache.get("core_hash") == context_key
        and cache.get("source_fp") == source_fp
        and cache.get("context")
    )
    effective_context = (
        str(cache.get("context") or "") if can_reuse else loss_context
    )
    changed = False
    if effective_context:
        changed = _refresh_relevance_over(
            repo.get("documents") or {},
            effective_context, router,
            repo.get("_cache_bundle", "") or "")
    if effective_context and context_key:
        repo["_relevance_cache"] = {
            "core_hash": context_key,
            "source_fp": source_fp,
            "context": effective_context,
        }
    if (changed or (effective_context and context_key)) and session_id:
        try:
            _save_repo(session_id, repo)
        except Exception as e:
            log.warning("repo persist after relevance refresh failed: %s", e)
    return changed


# ── Is there a SCHEDULE here to structure? ───────────────────────────────────
# `classify_document` is a coarse router: it decides which field menu a document
# is asked for, and being generous there costs nothing. The structured POLICY
# pass is different — it is a second, expensive call per window with a 9,000
# token budget, and on a real case it ran over a Udyam registration certificate
# and an intimation letter that classify_document had scored POLICY.
#
# These are the phrases an Indian policy SCHEDULE always prints. Measured on
# real documents: the two genuine policies scored 8 and 5; the certificate and
# the intimation scored 1 and 2.
_SCHEDULE_SIGNALS = (
    r"sum\s+insured",
    r"period\s+of\s+insurance|policy\s+period",
    r"\bpremium\b",
    r"\bexcess\b|\bdeductible\b",
    r"co-?insurance",
    r"\bwarrant(?:y|ies)\b|\bexclusion",
    r"\bschedule\b",
    r"limit\s+of\s+indemnity",
)
_SCHEDULE_MIN_SIGNALS = 3


def schedule_signal_count(text: str) -> int:
    """How many distinct policy-schedule signals this document carries."""
    t = text or ""
    return sum(1 for p in _SCHEDULE_SIGNALS if re.search(p, t, re.I))


def looks_like_schedule(text: str, only_policy_in_case: bool = False) -> bool:
    """Whether the expensive structured POLICY pass is worth making.

    `only_policy_in_case=True` always passes. build_repo sets it for the
    BEST-SCORING document of each policy class (which a case's only policy
    document trivially is), so a case can never end up with NO policy structure
    because its schedule scored low on bad OCR or unusual wording. The gate can
    therefore only ever skip a document that has a better-qualified sibling,
    which is exactly the case it was written for.
    """
    if only_policy_in_case:
        return True
    return schedule_signal_count(text) >= _SCHEDULE_MIN_SIGNALS


def _measured_from_full(groups: Dict[str, List[Page]]) -> Dict[str, str]:
    """Measurements as the SOURCE documents state them, read from every page.

    repo_narrative pins one value per measured fact across all its sections so
    independent calls cannot drift ("1.1 metres" in one section, "1.2" in the
    next). It used to read them off the cached bundle; the bundle is a capped
    reference copy, so the pinning is done from the full text instead and
    travels with the repo.
    """
    try:
        from backend.rag.repo_narrative import measured_facts
        return measured_facts("\n\n".join(
            (tx or "") for fp in groups.values() for _, _, tx in fp))
    except Exception as e:
        log.debug("measured facts skipped: %s", e)
        return {}


def build_repo(
    pages: List[Page],
    router,
    session_id: str = "",
    persist: bool = True,
    incremental: bool = True,
    loss_context: str = "",
    profile: str = "",
    retry_incomplete: bool = False,
    ref_no: str = "",
    file_hashes: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Build the structured data repository from all uploaded document pages.

    THE PER-DOCUMENT FACT CACHE: a document's extracted facts are reused while its record
    was read from the SAME text (`src_hash`: the page texts + the extraction schema) under
    this profile / reader version -- under any file name (a renamed copy of a claim
    document reuses its record). `retry_incomplete` (the explicit Re-Extract): a reused
    claim document whose earlier extraction left page windows incomplete has ONLY those
    pages read again from its stored text (no OCR, no embedding) and merged in. Every
    record carries `fact_cache` (schema, source hash, profile, model, when, status). The
    case-level facts (by_field, bundle, measured values) are rebuilt from ALL documents
    on every build. `ref_no`: the case reference the field cache is keyed by.

    profile="fire" (department Fire): each policy document is read by ONE
    call, _FIRE_POLICY_QUESTION, instead of the flat menu plus the Engineering
    structure pass; claim documents get the menu plus _FIRE_DOC_FIELDS. The
    raw policy text is kept out of every other prompt: extraction is always
    windowed (a single-pass prefix is the whole bundle, policy included), the
    cross-reference digest and the narrative bundle carry claim documents
    only. A document extracted under a different profile is re-extracted.

    incremental=True (default): if a repo JSON already exists for this session,
    only NEW documents (filenames not already in the repo) are sent to the LLM
    for extraction; previously-extracted documents are reused as-is. This is
    what lets FSR-time uploads (Bills, GR Copy, MOM, FAR, ...) ADD to the repo
    that was first built at ILA time, without re-paying for the old documents.
    The merged repo (old + new) is what gets persisted and returned, so the
    FSR narrative can reference EVERY document.

    Set incremental=False to force a full rebuild from scratch.

    Returns:
      {
        "documents": { filename: {"doc_type": ..., "fields": {...}} },
        "by_field":  { field_key: [ {"value":..., "source": filename}, ... ] },
        "doc_types": { filename: doc_type },
        "built_at":  iso8601,
        "elapsed_s": float,
      }

    `by_field` lets downstream code pick a value AND know which document it came
    from (verifiability). When several documents supply the same field, all are
    listed; the caller applies the priority rules (e.g. JIR wins for amounts).
    """
    t0 = time.time()
    groups = _group_pages_by_file(pages)
    ingest_gate = {'stage': 'POST_INGEST', 'documents': len(groups), 'accounted': 0,
                   'material_facts': None, 'status': 'AWAITING_EXTRACTION',
                   'source_pages': [{'source': fn, 'page': pn,
                                    'sha256': hashlib.sha256(tx.encode('utf-8')).hexdigest()}
                                   for fn, pn, tx in pages]}
    if not groups:
        # Nothing uploaded now — but if an incremental repo exists, keep it.
        if incremental and session_id:
            prev = load_repo(session_id)
            if prev:
                return prev
        return {"documents": {}, "by_field": {}, "doc_types": {},
                "built_at": datetime.utcnow().isoformat(), "elapsed_s": 0.0}

    # ── Incremental: reuse already-extracted documents ───────────────────────
    prev_docs: Dict[str, Any] = {}
    if incremental and session_id:
        prev = load_repo(session_id) or {}
        prev_docs = prev.get("documents", {}) or {}

    # Coarse-classify every document (local, no AI).
    doc_types: Dict[str, str] = {}
    for fn, fpages in groups.items():
        joined = " ".join(tx for _, _, tx in fpages)  # full text — signal tables sit deep
        # the Fire ILA types a document by its CONTENT alone; other families unchanged
        doc_types[fn] = classify_document(joined, fn, content_only=profile == "fire")

    # Files that still need extraction = new files, files whose previous
    # extraction came back empty, AND files whose source text changed since
    # they were extracted (e.g. OCR improved after a pipeline fix — without
    # the hash check, garbage fields extracted from bad OCR live forever).
    src_hash = {
        fn: hashlib.md5((_EXTRACTION_SCHEMA + "\n" + " ".join(str(pn) + ":" + tx for _, pn, tx in fpages))
                        .encode("utf-8", "ignore")).hexdigest()
        for fn, fpages in groups.items()
    }
    # POLICY_ENGINE=v2 (read at call time): the Policy Intelligence Engine's native
    # policy read (P8) REPLACES the v1 policy reads of a policy document. Under v1
    # (the default) the engine's reader is never imported and nothing below changes.
    from backend.policy_engine import engine_version as _pe_version
    _pe_v2 = _pe_version() == "v2"
    _pe_extract = None
    _ok_profiles = {profile}
    if _pe_v2:
        from backend.policy_engine import extract as _pe_extract
        # a native read (profile + "+p8") is current under v2; a v1 extraction is reused
        # as it is (the P7 converter reads it) — re-reading it is the billed
        # rebuild_case --extraction decision, never automatic. Under v1 a native read is
        # not v1's own extraction, so it is re-extracted.
        _ok_profiles.add(profile + _pe_extract.PROFILE_SUFFIX)
    to_extract = [
        fn for fn in groups
        if fn not in prev_docs
        or not (prev_docs.get(fn, {}) or {}).get("fields")
        or (prev_docs.get(fn, {}) or {}).get("src_hash") != src_hash[fn]
        or (prev_docs.get(fn, {}) or {}).get("extraction_profile", "") not in _ok_profiles
        # a native read made by another version of the reader is not this reader's output
        or (_pe_extract is not None and not _pe_extract.read_current(prev_docs.get(fn, {}) or {}))
        # the explicit Re-Extract: a Fire policy whose ONE read left windows unread is read
        # again -- whole, because that read merges its windows into one set of facts and rows
        # ponytail: whole-document re-read; a window-level merge if partial policy reads recur
        or (retry_incomplete and profile == "fire" and not _pe_v2
            and fire_policy_read_incomplete(prev_docs.get(fn, {}) or {}))
    ]
    # The fact cache is CONTENT-keyed: a claim document uploaded again under another name
    # (the earlier name no longer in the case) is the same text -- its record is reused,
    # never re-read. A policy-class record is not carried over (its policy read and its
    # structure rows name their document).
    _by_hash: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    for _n, _d in prev_docs.items():
        if (_n not in groups and isinstance(_d, dict) and _d.get("fields") and not _d.get("policy_read")
                and str(_d.get("doc_type") or "").upper() not in ("POLICY", "ENDORSEMENT")
                and _d.get("extraction_profile", "") in _ok_profiles):
            _by_hash.setdefault(str(_d.get("src_hash") or ""), (_n, _d))
    for fn in list(to_extract):
        _hit = _by_hash.get(src_hash[fn])
        if _hit and fn not in prev_docs and doc_types.get(fn) not in ("POLICY", "ENDORSEMENT"):
            prev_docs[fn] = dict(_hit[1], renamed_from=_hit[0])
            to_extract.remove(fn)
            log.info("repo incremental: %s is %s under another name - its facts are reused", fn, _hit[0])
    reused = [fn for fn in groups if fn not in to_extract]
    if reused:
        log.info("repo incremental: reusing %d doc(s), extracting %d new",
                 len(reused), len(to_extract))
    # The explicit Re-Extract re-reads what an earlier extraction never completed: ONLY
    # the incomplete page windows of a reused claim document, from its stored text.
    _retry: Dict[str, set] = {}
    if retry_incomplete:
        for fn in reused:
            _d = prev_docs.get(fn) or {}
            _miss = _incomplete_pages(_d.get("incomplete_windows"))
            if (_miss and not _d.get("policy_read")
                    and not (_d.get("fields") or {}).get("policy_structure")):
                _retry[fn] = _miss
    # A document already extracted keeps the type it was extracted under: its bundle
    # header, its routing and every saved narrative's source revision stay as they were
    # (a re-extraction re-types it). A new or changed document is typed by its CONTENT.
    # Where the type, the content reading and the file name disagree, the disagreement is
    # kept for the surveyor (`_doc_type_review`) -- the file name itself is never rewritten.
    # (the Fire profile's rule; every other family keeps re-classifying as before)
    _content_types, _type_review = dict(doc_types), {}
    if profile == "fire":
        for fn in reused:
            _t = str((prev_docs.get(fn) or {}).get("doc_type") or "")
            if _t:
                doc_types[fn] = _t
        _type_review = {fn: {"type": doc_types[fn], "content": _content_types[fn],
                             "name_hint": filename_type_hint(fn)}
                        for fn in groups
                        if doc_types[fn] != _content_types[fn]
                        or filename_type_hint(fn) not in ("", doc_types[fn])}

    # Shared cached bundle — must cover ALL current docs so cross-reference and
    # later narrative have full context (old + new).
    # Two contexts, two jobs (2026-09-05):
    #   cache_bundle — the full document text. The NARRATIVE stage genuinely
    #                  writes from every document at once, so it keeps this.
    #   xref         — a compact per-document digest (name, type, opening
    #                  slice, identity lines). EXTRACTION uses this as its
    #                  shared cached prefix, and the document being extracted
    #                  is reproduced IN FULL in the request. Extraction was
    #                  never allowed to fill a value from another document, so
    #                  the full bundle was ~150k tokens of prefix serving a
    #                  disambiguation role a few lines per document fill.
    _fire = profile == "fire"
    # Fire: CLAIM documents only. The policy's own text reaches the provider in
    # its one extraction call and in no other prompt or cached prefix.
    _claim_groups = ({fn: fp for fn, fp in groups.items()
                      if doc_types.get(fn) not in ("POLICY", "ENDORSEMENT")}
                     if _fire else groups)
    cache_bundle = _build_cache_bundle(groups, doc_types=doc_types)
    xref = _build_xref_digest(_claim_groups, doc_types=doc_types)
    # Flat extraction adds the constant field menu to the shared prefix. The
    # policy-structure pass keeps `xref` alone — which is a strict PREFIX of
    # this string, so it still hits the same cached tokens.
    _menu = _field_menu_block(profile)
    xref_flat = xref + "\n\n" + _menu

    # -- Case AI Orchestrator: plan before spending --------------------
    # Decides the window size from the model's real context budget and picks
    # SINGLE-PASS vs WINDOWED extraction from the measured character counts
    # of THIS case, under one hard rule that cost can never overrule: a
    # document longer than one window MUST be windowed, because the shared
    # bundle head-caps per document and that is the silent truncation U-3
    # exists to prevent. See case_orchestrator.build_plan.
    _plan = None
    _single_pass = False
    _domain_hints = ""
    try:
        from backend.rag.case_orchestrator import build_plan
        # Hand it the two prefixes we just built — build_plan only needs their
        # LENGTHS, and rebuilding a 600k-character bundle to measure it is a
        # second full pass over every document.
        _plan = build_plan(pages, doc_types=doc_types, session_id=session_id,
                           xref=xref, bundle=cache_bundle)
        _single_pass = (_plan.extraction_context == "bundle")
        log.info("case plan: %s, %d doc(s), %d window(s), extraction=%s (%s); "
                 "ESTIMATED %d extraction call(s), ~$%.3f",
                 _plan.workload, len(_plan.documents), _plan.total_windows,
                 _plan.extraction_context, _plan.context_reason,
                 _plan.est_extraction_calls, _plan.est_cost_usd)
        from backend.rag import engineering_domain as _ed
        _domain_hints = _ed.extraction_hints(_plan.profile)
    except Exception as e:
        log.warning("case plan unavailable (%s) - using windowed defaults", e)
    if _fire:
        # A single-pass prefix is the whole bundle, policy included, riding in
        # every claim document's call. The engineering vocabulary is not Fire's.
        _single_pass = False
        _domain_hints = ""

    # SINGLE-PASS: the whole case is small enough that the full bundle is the
    # cheaper cached prefix, so the request points at it instead of repeating
    # the document text. WINDOWED: the compact digest is the prefix and each
    # window carries its own text in full. Both produce the SAME schema.
    _prefix = (cache_bundle + "\n\n" + _menu) if _single_pass else xref_flat
    _ps_prefix = cache_bundle if _single_pass else xref
    # The document being extracted is read in full, one page-window at a time;
    # a document that fits in one window is one call, exactly as before.
    _doc_win = (_plan.win_chars if _plan is not None
                else int(os.getenv("REPO_BUNDLE_DOC_MAX_CHARS", "60000")))

    # The BEST-QUALIFIED policy document of each class always runs the
    # structured pass, so the schedule gate can only ever skip a document that
    # has a better-scoring sibling of its own class — never leave the case with
    # no policy structure at all. Counting the policy documents was not enough:
    # with TWO policy-classified documents that both score low (bad OCR of the
    # real schedule next to a certificate), every one of them was skipped and
    # the case ended up with no policy structure, which is exactly the outcome
    # the gate's safety property promises can never happen. ENDORSEMENT is
    # forced separately because an endorsement supersedes the schedule (§5.4)
    # and is often short enough to score low on schedule phrasing.
    _ps_forced: set = set()
    for _cls in ("POLICY", "ENDORSEMENT"):
        _cands = [f for f, t in doc_types.items() if t == _cls]
        if _cands:
            _ps_forced.add(max(_cands, key=lambda f: schedule_signal_count(
                " ".join(tx for _, _, tx in groups.get(f, [])))))

    documents: Dict[str, Any] = {}
    # Carry forward previously-extracted documents that are still present.
    for fn in reused:
        documents[fn] = prev_docs[fn]

    # P1-K: a worker thread starts with an empty thread-local, so the case id
    # is captured here (on the caller's thread) and re-entered per document.
    from backend.llm.router import case_scope as _case_scope, get_case as _get_case
    _ledger_case = _get_case() or (session_id or "")

    def _extract_one(fn: str, prime: bool = False, only_pages: Optional[set] = None
                     ) -> Tuple[str, Dict[str, Any]]:
        with _case_scope(_ledger_case, "extract", document=fn):
            _fn, _rec = _extract_one_inner(fn, prime, only_pages)
        if isinstance(_rec, dict):
            # what THIS record is: the schema it was asked, the text it was read from, the
            # profile / model, when, and whether every window completed -- the policy read's
            # own windows included (a Fire policy read that left every window unread was
            # stamped 'complete')
            _rec["fact_cache"] = {
                "schema": _EXTRACTION_SCHEMA, "src_hash": src_hash.get(fn, ""),
                "profile": _rec.get("extraction_profile", profile), "model": _deep_model_name(),
                "extracted_at": datetime.utcnow().isoformat(timespec="seconds"),
                "status": "incomplete" if (_rec.get("incomplete_windows")
                                           or _policy_windows_unread(_rec)) else "complete",
                "pages": sorted(only_pages) if only_pages else len(groups.get(fn) or [])}
        return _fn, _rec

    def _fire_policy_doc(fn: str, dtype: str, windows) -> Dict[str, Any]:
        """The ONE read of a Fire case's policy. Its facts become the document's
        flat fields; its rows become the policy structure the relevance stage
        judges. Nothing else ever sends this document's text again."""
        ps = extract_policy_structure_all(fn, _ps_prefix, router,
                                          windows=windows, single_pass=False,
                                          profile="fire") or {}
        facts = ps.pop("facts", None) or {}
        flat = {k: str(facts[k]).strip() for k in (
                    "insured", "insurer", "policy_no", "type_of_policy",
                    "policy_period", "risk_location")
                if str(facts.get(k) or "").strip()}
        if str(facts.get("occupancy") or "").strip():
            flat["fire_occupancy"] = str(facts["occupancy"]).strip()
        if ps:
            flat["policy_structure"] = ps
        _pgs = [p for _, p, _ in groups[fn]]
        _span = (f"{min(_pgs)}" if min(_pgs) == max(_pgs)
                 else f"{min(_pgs)}-{max(_pgs)}") if _pgs else ""
        return {"doc_type": dtype, "fields": flat,
                "field_pages": {k: _span for k in flat},
                "incomplete_windows": [], "ps_skipped": "",
                "src_hash": src_hash.get(fn, ""), "ps_ctx": "",
                "extraction_profile": "fire"}

    def _p8_policy_doc(fn: str, dtype: str, lay, rt) -> Dict[str, Any]:
        """POLICY_ENGINE=v2: the ONE read of a policy document (P8, backend.policy_engine
        .extract) — it replaces the flat menu call, the structured policy pass and the Fire
        policy read for this document. The prompt carries the document's own text and its
        S0 role only (never the case digest: it holds claim documents). The flat policy
        facts and `policy_structure` are its one-way back-compat projection."""
        def _p8_call(prompt: str, prefix: str, mt: int) -> Tuple[str, bool]:
            try:
                from backend.llm.router import call_with_completion
                with _case_scope(_ledger_case, _pe_extract.READ_OP, document=fn):
                    with _CALL_GATE():
                        oc = call_with_completion(router, "cached_complete", prompt,
                                                  cache_context=prefix, task="deep",
                                                  max_tokens=mt, system=_pe_extract.SYSTEM)
                return oc.text, oc.complete
            except _BUG_EXC as e:
                log.error("policy read BUG for %s: %s: %s", fn, type(e).__name__, e, exc_info=True)
                return "", False
            except Exception as e:
                log.warning("policy read call failed for %s: %s", fn, e)
                return "", False
        read = _pe_extract.read_document(
            fn, [], _p8_call, layout=lay, workers=_max_concurrent(),
            window_chars=int(os.getenv("POLICY_READ_WINDOW_CHARS") or 0) or None,
            max_depth=_RECOVERY_MAX_DEPTH, max_calls=_RECOVERY_MAX_CALLS)
        flat, fpages = _pe_extract.legacy_fields(read, profile)
        if read.incomplete_units:
            log.warning("policy read of %s: unit(s) %s NOT completed — their content is not in "
                        "the model", fn, ", ".join(read.incomplete_units))
        return {"doc_type": dtype, "fields": flat, "field_pages": fpages,
                "incomplete_windows": list(read.incomplete_units), "ps_skipped": "",
                "src_hash": src_hash.get(fn, ""), "ps_ctx": "",
                "extraction_profile": profile + _pe_extract.PROFILE_SUFFIX,
                "policy_route": rt, "policy_read": read.to_dict()}

    def _extract_one_inner(fn: str, prime: bool = False, only_pages: Optional[set] = None
                           ) -> Tuple[str, Dict[str, Any]]:
        dtype = doc_types[fn]
        _p8_route = None
        if _pe_v2 and dtype in ("POLICY", "ENDORSEMENT") and not only_pages:
            # S0 routes the read: a document P2 does not establish as policy-class
            # (claim form, not_policy, unknown) is claim evidence and keeps the menu
            # below — but no v1 policy read runs on it under v2.
            _lay = _pe_extract.layout_for(fn, [{"page_no": p, "text": tx}
                                              for _, p, tx in groups[fn]])
            _p8_route = _pe_extract.route(_lay)
            if _p8_route["read"]:
                return fn, _p8_policy_doc(fn, dtype, _lay, _p8_route)
        question = _build_doc_question(dtype, fn, fire=profile == "fire")
        from backend.rag.source_roles import classify_source_roles
        roles = classify_source_roles('\n'.join(tx for _, _, tx in groups[fn]))
        question += '\nContent-derived source roles (a document may have several): ' + ', '.join(roles or ['SOURCE_ROLE_AMBIGUOUS'])
        # U-3: read the WHOLE document. One window = one call, exactly as
        # before. A document longer than the window is split on page boundaries
        # and each part extracted, then merged — instead of being head-truncated
        # at REPO_BUNDLE_DOC_MAX_CHARS and losing everything past it.
        windows = _doc_windows(groups[fn] if not only_pages else
                               [pg for pg in groups[fn] if pg[1] in only_pages], _doc_win)
        if len(windows) > 1:
            log.info("repo extract %s: %d page-windows (%d pages)",
                     fn, len(windows), len(groups[fn]))
        # FIRE: a policy schedule is read ONCE, by the Fire question alone. A
        # policy-classified document that carries no schedule (a registration
        # certificate) is an ordinary claim document and takes the menu below.
        if _fire and not _pe_v2 and not only_pages and dtype in ("POLICY", "ENDORSEMENT") and looks_like_schedule(
                " ".join(tx for _, _, tx in groups[fn]), fn in _ps_forced):
            return fn, _fire_policy_doc(fn, dtype, windows)

        def _prompt_for(win) -> str:
            p0, p1, wt = win
            span = f"page {p0}" if p0 == p1 else f"pages {p0}-{p1}"
            if _single_pass:
                # SMALL case: the complete text of every document is already the
                # cached prefix, so repeating this one in the request would send
                # it twice. Nothing is lost - the document IS in the context.
                return (
                    f"{question}"
                    f"\n\nThe full text of '{fn}' is in the cached context above "
                    f"under '===== DOCUMENT: {fn} ====='. Extract from THAT "
                    f"document only. The other documents in the context may be "
                    f"read ONLY to disambiguate, never to fill a value that is "
                    f"not in '{fn}'."
                )
            if len(windows) == 1:
                whole = (
                    f"The COMPLETE text of '{fn}' ({span}) is reproduced below. "
                    f"Extract from THIS TEXT.")
            else:
                whole = (
                    f"The text of '{fn}', {span}, is reproduced below. This is "
                    f"ONE PART of a longer document; the other parts are "
                    f"extracted separately and merged. Fill a field only if it "
                    f"appears in THIS TEXT.")
            return (
                f"{question}\n\n{whole} The case document index in the cached "
                f"context lists the other uploaded documents; read it ONLY to "
                f"disambiguate, never to fill a value that is not in the text "
                f"below."
                f"\n\n===== {fn} ({span}) =====\n{wt}"
            )
        # POLICY documents (esp. IAR/EAR) carry very long clause/exclusion/
        # warranty text, so a small token cap truncates the JSON and the parse
        # returns nothing. Give policies a much larger budget; others stay lean.
        # Every doc is now asked the full union of fields, so the JSON is larger
        # even for non-policy docs — give it enough room not to truncate.
        _mt = 5000 if dtype in ("POLICY", "ENDORSEMENT") else 4000

        _why: List[str] = []          # router.FAILURE_KINDS met by this document's calls

        def _call(prompt, mt):
            """(fields, complete, failure).

            P0-A: `complete` is False when the provider stopped on the token
            budget or the JSON had to be salvaged. A salvaged object parses and
            reads like a finished extraction, so without this flag a document
            cut off at field 12 of 40 was stored as if it had only 12 values.
            `failure`: why NO text came back (router.FAILURE_KINDS), else "".
            """
            try:
                from backend.llm.router import call_with_completion
                # "deep" tier: this is the exact-field extraction that every
                # report value is copied from verbatim — accuracy beats speed
                # here, so it runs on the big model (OPENAI_DEEP_MODEL).
                with _CALL_GATE():
                    outcome = call_with_completion(
                        router, "cached_complete", prompt,
                        cache_context=_prefix, task="deep", max_tokens=mt,
                        system=_COMMON_RULES)
                raw = outcome.text
            except _BUG_EXC as e:
                # R-5: a provider/network failure is an EXPECTED outcome the
                # window decomposition below handles. A programming error is
                # not, and returning ({}, False) for it made a broken call site
                # look exactly like a document that yielded nothing - which is
                # how a missing import once emptied every extraction in the
                # product while nothing above DEBUG said so. Same resilient
                # return, but logged as the defect it is.
                log.error("repo extract BUG for %s: %s: %s",
                          fn, type(e).__name__, e, exc_info=True)
                return {}, False, ""
            except Exception as e:
                log.warning("repo extract failed for %s: %s", fn, e)
                return {}, False, ""
            if outcome.failure:
                _why.append(outcome.failure)
            parsed, whole = _parse_json_checked(raw)
            cl = {k: _clean_value(v) for k, v in (parsed or {}).items()}
            return ({k: v for k, v in cl.items() if v is not None},
                    bool(whole and outcome.complete), outcome.failure)

        def _one_window(iw):
            with _case_scope(_ledger_case, "extract",
                             document=fn, window=iw[0]):
                return _one_window_inner(iw)

        def _one_window_inner(iw):
            """One window -> its flat fields. Independent of every other window,
            so a failure here can never make another window (or the whole case)
            re-run."""
            _wi, _w = iw
            part, complete, _failure = _call(_prompt_for(_w), _mt)
            if part and complete:
                return _wi, part, []
            SR.fail("STRICT_DOCUMENT_EXTRACTION_INCOMPLETE")
            from backend.llm.router import UNAVAILABLE_KINDS
            if _failure in UNAVAILABLE_KINDS:
                # the spending limit / the provider refused it: a smaller request is refused the
                # same way -- the window stays incomplete, named with its cause (the explicit
                # Re-Extract reads it once the cause is resolved)
                return _wi, {}, [str(_w[0]) if _w[0] == _w[1] else "%s-%s" % (_w[0], _w[1])]
            # Either NOTHING came back, or what came back was CUT OFF mid-JSON.
            # Both mean the answer did not cover the window; a partial object is
            # NOT a result (P0-A) — it just happens to parse. Re-sending the
            # SAME giant request with a doubled budget is the retry loop this
            # architecture forbids, so DECOMPOSE first: split this window and
            # extract the halves, which shrinks each answer AND keeps every
            # character covered. Only a window that cannot be split falls back
            # to a larger budget, and only once, on the first window (U-6).
            if part and not complete:
                log.warning("repo extract for %s window %s was TRUNCATED - "
                            "decomposing rather than accepting a partial "
                            "extraction as complete", fn, _wi)
            halves = _split_window(_w, _doc_win)
            if len(halves) > 1:
                log.info("repo extract incomplete for %s %s - decomposing into "
                         "%d part(s) instead of retrying the same request",
                         fn, _wi, len(halves))
                merged: Dict[str, Any] = {}
                missing_parts: List[str] = []
                for h in halves:
                    sub, _sub_ok, _ = _call(_prompt_for(h), _mt)
                    if sub and _sub_ok:
                        _merge_flat(merged, sub)
                    else:
                        missing_parts.append(str(h[0]) if h[0] == h[1]
                                             else "%s-%s" % (h[0], h[1]))
                # Neither the original partial object nor an incomplete
                # subresult is a business result. Only complete halves merge.
                return _wi, merged, missing_parts
            if part:
                log.warning("repo extract for %s window %s could not be "
                            "completed - partial fields are diagnostic only",
                            fn, _wi)
            _label = str(_w[0]) if _w[0] == _w[1] else "%s-%s" % (_w[0], _w[1])
            return _wi, {}, [_label]

        cleaned: Dict[str, Any] = {}
        field_pages: Dict[str, str] = {}
        # Windows are independent jobs: run them concurrently (globally bounded
        # by _CALL_GATE) and merge afterwards IN WINDOW ORDER, so the result is
        # identical whatever order they finish in (_merge_flat is fill-if-empty
        # and an earlier window must keep winning).
        _parts: Dict[int, Dict[str, Any]] = {}
        _incomplete_flat: List[str] = []
        if len(windows) > 1:
            _todo = list(enumerate(windows))
            if prime:
                # P11-1 completion: the caller primes the shared prompt prefix
                # with this document, but a MULTI-WINDOW document then fanned
                # its windows out concurrently — so every one of them was a
                # first call and every one paid full input price for the
                # prefix. Run window 0 alone; the rest read the written cache.
                _wi, _part, _missing = _one_window(_todo[0])
                _parts[_wi] = _part or {}
                _incomplete_flat.extend(_missing)
                _todo = _todo[1:]
            if _todo:
                _w_workers = min(len(_todo), _max_concurrent())
                if SR.enabled():
                    _w_workers = 1
                with ThreadPoolExecutor(max_workers=max(1, _w_workers)) as _wex:
                    for _wi, _part, _missing in _wex.map(_one_window, _todo):
                        _parts[_wi] = _part or {}
                        _incomplete_flat.extend(_missing)
        else:
            _wi, _part, _missing = _one_window((0, windows[0]))
            _parts[_wi] = _part or {}
            _incomplete_flat.extend(_missing)
        for _wi in range(len(windows)):
            _w = windows[_wi]
            _plabel = (f"{_w[0]}" if _w[0] == _w[1] else f"{_w[0]}-{_w[1]}")
            _merge_flat(cleaned, _parts.get(_wi) or {}, field_pages, _plabel)
        # ── AI-first structured policy pass (P5) ─────────────────────────
        # POLICY docs get one extra structured call that preserves the
        # schedule's hierarchy, per-row serials and per-cover limits. Shares
        # the same cached bundle, and is cached by src_hash with everything
        # else, so it costs once per document version.
        _ps_skipped = ""
        if _p8_route is not None:
            _ps_skipped = _p8_route["reason"]
        elif dtype in ("POLICY", "ENDORSEMENT") and not only_pages:
            _full = " ".join(tx for _, _, tx in groups[fn])
            if not looks_like_schedule(_full, fn in _ps_forced):
                _ps_skipped = ("only %d of %d policy-schedule signal(s)"
                               % (schedule_signal_count(_full),
                                  _SCHEDULE_MIN_SIGNALS))
                log.info("policy_structure NOT run for %s — it carries %s, so "
                         "there is no schedule here to structure (its flat "
                         "fields are still extracted in full)", fn, _ps_skipped)
            else:
                try:
                    ps = extract_policy_structure_all(
                        fn, _ps_prefix, router,
                        loss_context=loss_context, windows=windows,
                        domain_hints=_domain_hints, single_pass=_single_pass)
                    if ps:
                        cleaned["policy_structure"] = ps
                        log.info("policy_structure for %s: %s", fn,
                                 {k: len(v) if isinstance(v, list) else 1
                                  for k, v in ps.items()})
                except Exception as e:
                    log.warning("policy_structure skipped for %s: %s", fn, e)
        # a v2-routed policy-class record is marked as v2's: v1 never reuses it as its own (v1 would
        # also have run its structure pass on it). Under v1 this is exactly `profile`.
        _xp = profile + (_pe_extract.PROFILE_SUFFIX if _p8_route is not None else "")
        return fn, {"doc_type": dtype, "fields": cleaned,
                    "field_pages": field_pages,
                    "incomplete_windows": _incomplete_flat,
                    # why those windows came back empty (router.FAILURE_KINDS), for the surveyor
                    **({"incomplete_reason": _main_cause(_why)} if _incomplete_flat and _why else {}),
                    "ps_skipped": _ps_skipped,
                    "src_hash": src_hash.get(fn, ""),
                    # NEVER JUDGED YET. The extraction pass no longer decides
                    # rule 13 (its verdicts were always overwritten by the
                    # relevance stage), so a freshly extracted policy carries
                    # no loss-context stamp — which is exactly what makes the
                    # ONE relevance stage run for it. Stamping ctx_hash here
                    # would let that stage skip a document nothing had judged.
                    "ps_ctx": "",
                    **({"extraction_profile": _xp} if _xp else {}),
                    **({"policy_route": _p8_route} if _p8_route is not None else {})}

    # Parallel — extraction calls are independent. Only NEW documents are sent.
    #
    # P11-1: prime the prompt cache with the FIRST document serially before
    # fanning out. Every call sends the same digest as its prompt prefix; fired
    # concurrently they ALL miss the cache and each pays full input price. One
    # serial call writes the prefix, then the rest read it at ~10%.
    _extracted = list(to_extract)                 # every document read now (the prime included)
    if to_extract:
        # Prime whenever there is a shared prefix at all: a SINGLE document with
        # eight windows is eight concurrent first calls, which is the same cache
        # miss the multi-document prime exists to avoid.
        if _prefix:
            _first = to_extract[0]
            try:
                fn, result = _extract_one(_first, prime=True)
                documents[fn] = result
            except Exception as e:
                log.warning("repo cache-prime extract failed for %s: %s", _first, e)
                documents[_first] = {"doc_type": doc_types.get(_first, "GENERAL"),
                                     "fields": {}}
            to_extract = to_extract[1:]

    if to_extract:
        workers = min(6, max(1, len(to_extract)))
        if SR.enabled():
            workers = 1
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(_extract_one, fn): fn for fn in to_extract}
            for fut in as_completed(futs):
                try:
                    # P0-2: no future timeout. OPENAI_TIMEOUT (300s) x retries is
                    # the real bound; a 90s future timeout discarded answers the
                    # call had already been billed for, and the executor waited
                    # for the thread anyway.
                    fn, result = fut.result()
                    documents[fn] = result
                except Exception as e:
                    fn = futs[fut]
                    log.warning("repo future failed for %s: %s", fn, e)
                    documents[fn] = {"doc_type": doc_types.get(fn, "GENERAL"), "fields": {}}

    # The explicit Re-Extract's retry: only the pages a reused record never completed,
    # merged into it (an earlier window's value still wins, as on the first read); the
    # windows that stay incomplete are named again, never stored as complete.
    for fn, pages_missing in _retry.items():
        try:
            _fn, part = _extract_one(fn, only_pages=pages_missing)
        except Exception as e:
            log.warning("incomplete-page retry failed for %s: %s", fn, e)
            continue
        old = dict(documents.get(fn) or prev_docs.get(fn) or {})
        f, fp = dict(old.get("fields") or {}), dict(old.get("field_pages") or {})
        _merge_flat(f, (part or {}).get("fields") or {})
        for k in (part or {}).get("fields") or {}:
            if k not in (old.get("fields") or {}) and ((part or {}).get("field_pages") or {}).get(k):
                fp[k] = part["field_pages"][k]
        left = list((part or {}).get("incomplete_windows") or [])
        old.pop("incomplete_reason", None)
        if left and (part or {}).get("incomplete_reason"):
            old["incomplete_reason"] = part["incomplete_reason"]
        old.update(fields=f, field_pages=fp, incomplete_windows=left,
                   fact_cache=dict(old.get("fact_cache") or {}, status="incomplete" if left else "complete",
                                   retried_pages=sorted(pages_missing),
                                   retried_at=datetime.utcnow().isoformat(timespec="seconds")))
        documents[fn] = old
        _extracted.append(fn)
        log.info("repo retry %s: pages %s re-read, %d window(s) still incomplete",
                 fn, sorted(pages_missing), len(left))

    # -- Relevance is NOT judged here ----------------------------------------
    # It used to be judged three times over: once inside the deep extraction
    # prompt, once here for reused documents against the pre-narrative loss
    # context, and once more in the prefetch against the finished one. Only the
    # last survived. There is now ONE authoritative stage — `report_prefetch`
    # calls `refresh_policy_relevance` once the case is understood — and every
    # policy document reaches it, reused or freshly extracted, because a
    # document nobody has judged carries `ps_ctx == ""`.

    # A re-extracted document means its old extraction was wrong (source text
    # changed, e.g. after an OCR fix). The field cache may still hold verbatim
    # copies of those wrong values — refresh them so the fix actually reaches
    # the report. API/user-edited values differ from the old extraction and
    # are left alone (priority chain intact).
    # Only when the evidence CHANGED (a document read now, or one no longer in the case):
    # an unchanged case keeps every cached value exactly as it is.
    if session_id and prev_docs and (_extracted or set(prev_docs) - set(groups)):
        try:
            repl: Dict[str, List[Tuple[Optional[str], Optional[str]]]] = {}
            for fn in _extracted:
                old_f = (prev_docs.get(fn) or {}).get("fields") or {}
                new_f = (documents.get(fn) or {}).get("fields") or {}
                for k, ov in old_f.items():
                    if isinstance(ov, str) and ov.strip():
                        nv = new_f.get(k)
                        repl.setdefault(k, []).append(
                            (ov, nv if isinstance(nv, str) else None))
            # Cached AI narrative was written from the OLD document text, so it
            # is stale too — drop it and let it regenerate from the new text.
            try:
                from backend.rag.repo_narrative import _NARRATIVE_SPEC
                narr_keys = [k for k, *_ in _NARRATIVE_SPEC]
            except Exception:
                narr_keys = []
            if repl or narr_keys:
                from backend.rag.field_cache import refresh_stale_values
                # the field cache is keyed by the CASE REFERENCE (the case record's
                # ref_no), not by the session id -- keyed by the session alone this
                # never reached a real case's cache
                for _ref in dict.fromkeys(r for r in (ref_no, session_id) if r):
                    refresh_stale_values(_ref, repl, drop_keys=narr_keys)
            # Same treatment for user overrides — they outrank everything, so a
            # stale copy of the old extraction would freeze the fixed values.
            try:
                from backend.db.user_overrides_db import drop_stale_field_overrides
                stale = {k: pairs[0][0] for k, pairs in repl.items() if pairs}
                drop_stale_field_overrides(session_id, stale, drop_keys=narr_keys)
            except Exception as e:
                log.debug("override cleanup skipped: %s", e)
        except Exception as e:
            log.debug("field cache refresh skipped: %s", e)

    if _fire:
        # Fire ILA: the documents in an order no FILE NAME and no upload / completion order
        # decides -- their own content (src_hash: the page texts). Every reader that takes
        # the first of equally ranked documents (by_field below) then follows the content,
        # so the same documents under other names or uploaded in another order give the
        # same facts. A name is only the tie of two IDENTICAL copies. The narrative bundle
        # keeps its own order (`groups`), so a saved narrative's source revision is unchanged.
        documents = dict(sorted(documents.items(), key=lambda kv: (
            str((kv[1] or {}).get("src_hash") or src_hash.get(kv[0], "")), kv[0])))
    # Invert into by_field for source-tagged lookup (from ALL docs old+new).
    by_field: Dict[str, List[Dict[str, Any]]] = {}
    for fn, data in documents.items():
        if (file_hashes or {}).get(fn):
            # the uploaded file this record was read from (the Re-Extract plan compares it)
            data["file_sha256"] = file_hashes[fn]
        # ensure doc_types reflects every doc we kept
        doc_types.setdefault(fn, data.get("doc_type", "GENERAL"))
        if str(doc_types[fn]).upper() in ("POLICY", "ENDORSEMENT"):
            # The documentary excess inventory: every excess / deductible clause
            # located in the document's own text, whatever the model returned.
            # Deterministic and recomputed on every build, cached documents
            # included, so it never re-bills an extraction. Kept OUT of the
            # extracted fields: it is not a reader's answer, and a policy-typed
            # claim document must not look like a read schedule.
            from backend.policy_engine import extract as _excess_reader
            data["excess_candidates"] = _excess_reader.source_excess_candidates(
                fn, [{"page": pn, "text": tx} for _, pn, tx in groups.get(fn, [])])
        else:
            data.pop("excess_candidates", None)
        from backend.rag.source_roles import classify_source_roles, ROLE_VERSION
        data["source_roles"] = classify_source_roles("\n".join(tx for _, _, tx in groups.get(fn, [])))
        data["source_role_version"] = ROLE_VERSION
        _fp = data.get("field_pages") or {}
        for k, v in (data.get("fields") or {}).items():
            by_field.setdefault(k, []).append({"value": v, "source": fn,
                                               "pages": _fp.get(k, ""),
                                               "source_roles": data["source_roles"],
                                               "fact_status": "RECORDED_IN_DOCUMENT",
                                               "doc_type": data.get("doc_type")})

    # ── The bundle the NARRATIVE gets ────────────────────────────────────────
    # In WINDOWED mode the narrative is the bundle's only consumer (extraction
    # reads the compact digest plus each window's own text), so the policy's
    # reference copy can be capped — see _policy_bundle_cap. In SINGLE-PASS
    # mode the bundle IS the extraction source, and capping it there would be
    # the silent truncation windowing exists to prevent, so it is left whole.
    narrative_bundle = cache_bundle
    _pol_cap = _policy_bundle_cap()
    if _pol_cap and not _single_pass:
        narrative_bundle = _build_cache_bundle(groups, doc_types=doc_types,
                                               policy_cap=_pol_cap)
        if len(narrative_bundle) < len(cache_bundle):
            log.info("narrative bundle: %d -> %d chars (policy reference copy "
                     "capped at %d; extraction still reads every page)",
                     len(cache_bundle), len(narrative_bundle), _pol_cap)
    if _fire:
        # The Fire narrative reads the claim documents; what it needs from the
        # policy arrives as the structured facts of the ONE policy read.
        narrative_bundle = _build_cache_bundle(
            fire_narrative_groups(groups, _claim_groups, documents), doc_types=doc_types)
    _section_pack = None
    if _fire:
        # CONSTRUCTION / NEWSPAPER-POLICE evidence (fire_sections, zero AI): located in EVERY
        # active document's own pages -- a policy on its schedule pages only -- on every
        # build, cached documents included, so it never re-bills an extraction
        try:
            from backend.rag import fire_sections as _FS
            from backend.rag.evidence_reconcile import doc_label as _dl
            _section_pack = _FS.evidence_pack(
                {fn: [(pn, tx) for _, pn, tx in fp] for fn, fp in groups.items()}, doc_types,
                {fn: _dl({"documents": documents}, fn) for fn in groups})
        except Exception as _spe:
            log.warning("fire section evidence not located: %s", _spe)
    _bank_pack = None
    if _fire:
        # the Bajaj General Fire FSR's bank readings (fire_fsr.bank_evidence, zero AI): every labelled
        # account a cancelled cheque / bank letter / statement prints, by CONTENT, from every active
        # document's own pages on every build -- cached documents included, nothing re-billed
        try:
            from backend.rag.fire_fsr import bank_evidence as _bank_ev
            _bank_pack = _bank_ev({fn: [(pn, tx) for _, pn, tx in fp] for fn, fp in groups.items()}, doc_types)
        except Exception as _bpe:
            log.warning("bank readings not located: %s", _bpe)
    _kind_pack = None
    if _fire:
        # the Fire FSR's enclosure kinds (fire_fsr.document_catalogue, zero AI): each document's kind by
        # its own content and the copies among them, on every build -- cached documents included
        try:
            from backend.rag.fire_fsr import document_catalogue as _doc_cat
            _kind_pack = _doc_cat({fn: [(pn, tx) for _, pn, tx in fp] for fn, fp in groups.items()}, doc_types,
                                  {fn: (documents.get(fn) or {}).get("source_roles") or () for fn in groups})
        except Exception as _kpe:
            log.warning("document kinds not read: %s", _kpe)

    repo = {
        '_ingest_gate': ingest_gate,
        "documents": documents,
        "by_field": by_field,
        "doc_types": doc_types,
        "_cache_bundle": narrative_bundle,
        # Measured values are pinned from the FULL text of every document, not
        # from the (possibly capped) narrative bundle, so a trimmed reference
        # copy can never cost the narrative a canonical measurement.
        "_measured": _measured_from_full(groups),
        # {file: {type, content, name_hint}}: a document whose type, content reading and
        # file name disagree (provenance for the surveyor; never a fact)
        **({"_doc_type_review": _type_review} if _type_review else {}),
        **({"_fire_section_evidence": _section_pack} if _section_pack else {}),
        **({"_fsr_bank_evidence": _bank_pack} if _bank_pack is not None else {}),
        **({"_fsr_document_kinds": _kind_pack} if _kind_pack is not None else {}),
        "built_at": datetime.utcnow().isoformat(),
        "elapsed_s": round(time.time() - t0, 2),
        **({"_profile": profile} if profile else {}),
    }
    log.info("⏱ repo built: %d docs (%d new, %d reused), %d distinct fields, %.1fs",
             len(documents), len(to_extract), len(reused), len(by_field),
             repo["elapsed_s"])

    if persist and session_id:
        try:
            _save_repo(session_id, repo)
        except Exception as e:
            log.debug("repo persist skipped: %s", e)
        # GEF v1 shadow sidecar (GEF_SHADOW_ENABLED only; never raises, never read by a report)
        from backend.rag.evidence_shadow import emit_after_build
        emit_after_build(session_id, repo)

    return repo


# ─────────────────────────────────────────────────────────────────────────────
# Lookup helpers used by the exact-field filler (Stage 2).
# ─────────────────────────────────────────────────────────────────────────────
def repo_get(
    repo: Dict[str, Any],
    field_key: str,
    prefer_doc_types: Optional[List[str]] = None,
) -> Optional[Tuple[Any, str]]:
    """Return (value, source_filename) for a field, applying doc-type priority.

    prefer_doc_types: ordered list, e.g. ['JIR'] for amounts so the JIR figure
    wins over the policy/intimation figure, per the report rules. If none of
    the preferred types supplied the field, the first available value is used.
    """
    candidates = repo.get("by_field", {}).get(field_key, [])
    if not candidates:
        return None
    # P9-2: an ENDORSEMENT amends the schedule it attaches to, so where both
    # supply the same field the endorsement's value is the operative one. The
    # superseded value is NOT discarded — it stays in by_field and
    # repo_get_all() still returns it, so repo_fill's discrepancy pass can
    # report what was replaced. Callers that explicitly prefer another document
    # type (e.g. JIR for loss amounts) keep their own priority.
    if not prefer_doc_types or "ENDORSEMENT" not in prefer_doc_types:
        for c in candidates:
            if c.get("doc_type") == "ENDORSEMENT" and c.get("value") is not None:
                return c["value"], c["source"]
    if prefer_doc_types:
        for dt in prefer_doc_types:
            for c in candidates:
                if c.get("doc_type") == dt and c.get("value") is not None:
                    return c["value"], c["source"]
    first = candidates[0]
    return first["value"], first["source"]


_FIRE_LOSS_EVIDENCE_KEYS = ("date_of_loss", "location_of_loss", "affected_item_name",
                            "cause_of_loss_short", "time_of_loss")


def fire_narrative_groups(groups: Dict[str, Any], claim_groups: Dict[str, Any],
                          documents: Dict[str, Any]) -> Dict[str, Any]:
    """The documents the Fire narrative reads: every claim document, plus a
    POLICY-classified document that was NOT read as the schedule (ps_skipped)
    and carries loss evidence -- a claim form the classifier called POLICY.
    Leaving it out lost its facts from every section. The schedule itself
    stays out: its facts arrive structured from the one policy read."""
    def _loss_doc(fn):
        d = documents.get(fn) or {}
        return bool(d.get("ps_skipped")) and any(
            (d.get("fields") or {}).get(k) for k in _FIRE_LOSS_EVIDENCE_KEYS)
    return {fn: fp for fn, fp in groups.items() if fn in claim_groups or _loss_doc(fn)}


def repo_get_all(repo: Dict[str, Any], field_key: str) -> List[Dict[str, Any]]:
    """All source-tagged values for a field (for discrepancy reconciliation)."""
    return list(repo.get("by_field", {}).get(field_key, []))


def has_doc_type(repo: Dict[str, Any], doc_type: str) -> bool:
    return doc_type in set(repo.get("doc_types", {}).values())


# ─────────────────────────────────────────────────────────────────────────────
# Persistence — one JSON file per session, inspectable & reusable.
# ─────────────────────────────────────────────────────────────────────────────
def _repo_dir() -> str:
    d = os.getenv("DOC_REPO_DIR", "./storage/doc_repo")
    if not os.path.isabs(d):
        try:
            from backend.rag.ingestion import PROJECT_ROOT
            d = os.path.join(PROJECT_ROOT, d)
        except Exception:
            d = os.path.abspath(d)
    os.makedirs(d, exist_ok=True)
    return d


def _repo_path(session_id: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_\-]", "_", session_id)[:80] or "workspace"
    return os.path.join(_repo_dir(), f"{safe}.json")


def _save_repo(session_id: str, repo: Dict[str, Any]) -> None:
    """Write the repo atomically.

    A plain open("w") truncates first, so a crash or a kill mid-write leaves
    invalid JSON — and load_repo() swallows the parse error and returns None,
    which reads exactly like "this case was never extracted". The next run then
    re-extracts every document of the case: real provider spend, caused by a
    partial write. Same failure and same fix as .ingestion_meta.json.
    """
    path = _repo_path(session_id)
    tmp = None
    try:
        import tempfile
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".",
                                   prefix=".repo_", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(repo, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def load_repo(session_id: str) -> Optional[Dict[str, Any]]:
    p = _repo_path(session_id)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None
