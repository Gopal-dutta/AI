"""Bajaj General Fire FSR -- the Enclosures Documents, the AKG seal's place and the insurer safeguard.
Offline, synthetic, zero network.

  A  document kinds by CONTENT (doc_repo's own classification + the document's own title): one
     synthetic document of every common type; a file name is never read
  B  the catalogue: copies, the documents read as the policy schedule, the active set, content order
  C  the entries and the merge (pure): reliance, one entry per kind, plurals, a copy once, the print
     order, the surveyor notes; the surveyor's list (rename / delete / add / reorder / blank / Nil),
     evidence relied upon after an edit added and named, a removed entry never back, no duplicate
  D  compose over a real case's report data: untouched / edited / basis / blank / Nil, the FINAL gate
  E  the REAL path (tools/_bajaj_fsr_fixture.py): misleading file names, a scanned copy, a duplicate
     upload, a superseded version, an unrelated and an unused document; all-at-once == initial batch +
     later documents + Re-Extract; the surveyor's edits saved through the REAL overrides router and
     loaded by the Builder's own rules across a Re-Extract; DOCX / PDF numbering and parity
  F  the AKG seal beside 'Authorised Signatory' and the firm's line: the template's geometry, the DOCX
     anchor and unsplittable sign-off row, the PDF offsets, a long narrative / expanded tables / a long
     enclosure list, once on EVERY issue (draft and FINAL alike), never on the voucher; the Word rendering
     (BFSR_WORD=0 skips it -- a skip is printed, never counted as a pass)
  G  the insurer safeguard: only an affirmative, documented confirmation that the policy IS the
     template insurer's issues the format FINAL; acknowledgement / another insurer / no evidence never

Expected results are written from the synthetic SOURCES (which document records what), never copied
from a generated report.

Run: venv\\Scripts\\python.exe tools\\test_bajaj_fsr_enclosures.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import io
import json
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

CHECKS, FAILS, SKIPS = [0], [], []


def check(msg, cond, detail=""):
    CHECKS[0] += 1
    print(("PASS " if cond else "FAIL ") + msg + ("" if cond or not detail else "  -- " + str(detail)[:500]))
    if not cond:
        FAILS.append(msg)


def skip(msg, why):
    SKIPS.append(msg)
    print("SKIP " + msg + "  -- " + why)


import _bajaj_fsr_fixture as BF                        # noqa: E402  (the offline environment first)
from backend.rag import fire_fsr as F                  # noqa: E402
from backend.rag import fire_fsr_render as FR          # noqa: E402
from backend.rag import doc_repo as DR                 # noqa: E402
from backend.rag.source_roles import classify_source_roles  # noqa: E402
from backend.rag import evidence_reconcile as ER       # noqa: E402
from backend.api import overrides as OV                # noqa: E402
from services import workspace as WS                   # noqa: E402  (the Builder's own load rule)
from fastapi import HTTPException                      # noqa: E402
import docx                                            # noqa: E402
import fitz                                            # noqa: E402

R = BF.R
U = F.USER_FILL
K = F.ENCLOSURE_KEY


def kind_of(text):
    """The kind as build_repo reads it under the Fire profile: the content-only type, the source
    roles, then the document's own wording."""
    return F.document_kind(text, DR.classify_document(text), classify_source_roles(text))


# ═════════════════════════════════════════════════════════════════════════════
print("\nA  document kinds by content")
SAMPLES = {
    "claim_intimation": "To,\nThe Manager,\nQz General Insurance Ltd.\nSub: Intimation of loss under policy QZ/1\n"
                        "Dear Sir, we wish to intimate the loss due to fire at our godown on 12-07-2026.",
    "appointment_email": BF.MAIL,
    "appointment": "QZ GENERAL INSURANCE LTD\nRef: QZ/CL/88\nTo M/s Property Claims Surveyors\nWe have appointed "
                   "you as surveyors to assess the loss reported by Qzeta Agro Processors.",
    "claim_form": BF.CLAIM_FORM,
    "claim_bill": "CLAIM BILL\nName of insured: Qzeta Agro Processors\n1. Rice bags 55 x 2,000 = 1,10,000\n"
                  "Total claim: Rs. 1,10,000",
    "policy": BF.POLICY,
    "endorsement": "ENDORSEMENT NO. 2\nPolicy No: QZ/SFSP/2026/7711\nIt is hereby agreed and declared that the sum "
                   "insured on stock is increased by Rs. 25,00,000.",
    "jir": BF.JIR1,
    "survey_report": "SURVEY REPORT\nDate of survey: 25-07-2026\nThe godown was inspected in the presence of the insured.",
    "mom": "MINUTES OF MEETING\nHeld on 26-07-2026 at the insured's office\nPresent: the insured and the surveyor.",
    "insured_statement": "STATEMENT OF THE INSURED\nI, Q. Kumar, am the proprietor of Qz Traders. On 12-07-2026 the "
                         "shop was flooded.",
    "eyewitness_statement": BF.STATEMENT,
    "technical_report": "TECHNICAL INSPECTION REPORT\nMotor make: Qz Motors\nFindings: the winding insulation was found "
                        "damaged by water ingress.",
    "service_report": "SERVICE REPORT\nService engineer: R. Qz\nThe inverter was tested and found not working.",
    "test_report": "INSULATION RESISTANCE TEST REPORT\nMotor 15 HP\nWinding to earth: 0.2 megaohm (failed)",
    "damage_inventory": "LIST OF DAMAGED ITEMS\n1. Rice bags - 55 Nos - wet\n2. Roof sheets - 6 Nos - displaced",
    "photographs": "PHOTOGRAPHS OF THE DAMAGED STOCK\nPhoto 1: wet rice bags in the godown",
    "claim_estimate": "ESTIMATE OF LOSS\nStock: Rs. 1,25,000\nMachinery: Rs. 22,000",
    "repair_estimate": "ESTIMATE\nFor rewinding of 15 HP motor\nLabour charges and material: Rs. 22,000",
    "replacement_quotation": "QUOTATION\nSupply of a new 15 HP motor, 1 No: Rs. 48,000",
    "repair_invoice": "TAX INVOICE\nQz Electricals\nRewinding of 15 HP motor - labour charges Rs. 18,500",
    "purchase_invoice": BF.INVOICE,
    "stock_statement": "STOCK STATEMENT AS ON 19-07-2026\nRice: 400 bags\nPulses: 120 bags",
    "stock_register": "STOCK REGISTER\nDate | Receipt | Issue | Balance\n18-07-2026 | 40 | 10 | 430",
    "cancelled_cheque": BF.CHEQUE,
    "bank_certificate": BF.BANK_LETTER,
    "bank_confirmation": "ACCOUNT CONFIRMATION\nQzpur Co-operative Bank Ltd\nWe confirm that A/c No. 000120004567891 "
                         "stands in the name of Qzeta Agro Processors Pvt Ltd.",
    "bank_statement": "STATEMENT OF ACCOUNT\nQzpur Co-operative Bank Ltd\nA/c No. 000120004567891\nOpening balance",
    "fire_brigade": "FIRE SERVICE REPORT\nQzpur Fire Station\nCall received at 02:10 hrs on 20-07-2026.",
    "fir": "FIRST INFORMATION REPORT\n(Under Section 154 Cr.P.C.)\nP.S. Qzpur, District Qzpur",
    "police_complaint": "COMPLAINT TO THE POLICE\nTo, The SHO, Qzpur Police Station\nSir, our shop was burgled.",
    "newspaper": "NEWSPAPER CUTTING\nQz Times, 21-07-2026\nHeavy rain floods Qzpur industrial area",
    "gst_certificate": "FORM GST REG-06\nRegistration Certificate\nGSTIN: 27ABCDE1234F1Z5",
    "correspondence": "From: Qzeta Agro\nSent: 30 July 2026\nTo: Surveyor\nSubject: Documents\nPlease find attached "
                      "the stock statement.",
}
for want, text in SAMPLES.items():
    got = kind_of(text)
    label = F.ENCLOSURE_KINDS[want][0]
    check("A1 a %s is read as '%s' by its content" % (want.replace("_", " "), label),
          got["kind"] == want, (got, DR.classify_document(text)))
udyam = kind_of("UDYAM REGISTRATION CERTIFICATE\nUDYAM-QZ-00-0001234\nName of enterprise: Qzeta Agro Processors")
check("A2 a document of no listed kind keeps its OWN title as its name ('Udyam Registration Certificate'), never "
      "'Other Documents'", udyam["kind"] == "other" and udyam["title"] == "Udyam Registration Certificate", udyam)
blank_kind = kind_of("Rice 40 bags\nPulses 10 bags")
check("A2 a document whose content names no kind is 'other' with no title (named to the surveyor if relied upon)",
      blank_kind["kind"] == "other" and not blank_kind["title"], blank_kind)
check("A3 the kind never reads a file name (no name parameter; the same text gives the same kind)",
      "filename" not in F.document_kind.__code__.co_varnames
      and kind_of(BF.CHEQUE) == kind_of(BF.CHEQUE))
check("A4 a claim form the coarse classifier typed POLICY is a Claim Form by its own title",
      DR.classify_document(BF.CLAIM_FORM) == "POLICY" and kind_of(BF.CLAIM_FORM)["kind"] == "claim_form",
      DR.classify_document(BF.CLAIM_FORM))
check("A5 every kind has a professional singular and plural name and a print group 1-8",
      all(isinstance(v[0], str) and v[0] and v[1] and 1 <= v[2] <= 8 for v in F.ENCLOSURE_KINDS.values()))

# ═════════════════════════════════════════════════════════════════════════════
print("\nB  the catalogue")
scan_copy = BF.JIR1.replace("Observations:", "Observations :").replace("processing hall", "processing ha1l")
pages = {"a.txt": [(1, BF.JIR1)], "b.txt": [(1, scan_copy)], "c.txt": [(1, BF.JIR2)], "d.pdf": [(1, BF.CHEQUE)]}
cat = F.document_catalogue(pages, {n: DR.classify_document(t[0][1]) for n, t in pages.items()},
                           {n: classify_source_roles(t[0][1]) for n, t in pages.items()})
check("B1 a scanned copy of a JIR (near-identical text) is a COPY of it; the second visit's JIR is not",
      {cat["a.txt"]["copy_of"], cat["b.txt"]["copy_of"]} == {"", "a.txt"} or
      {cat["a.txt"]["copy_of"], cat["b.txt"]["copy_of"]} == {"", "b.txt"}, cat)
check("B1 ... and the different JIR / the cheque are nobody's copy", not cat["c.txt"]["copy_of"]
      and not cat["d.pdf"]["copy_of"])
renamed = {"x1": pages["d.pdf"], "zz": pages["a.txt"], "m": pages["c.txt"], "q": pages["b.txt"]}
cat2 = F.document_catalogue(renamed, {n: DR.classify_document(t[0][1]) for n, t in renamed.items()},
                            {n: classify_source_roles(t[0][1]) for n, t in renamed.items()})
check("B2 the same documents under other names give the same kinds and the same copy relation",
      sorted(v["kind"] for v in cat.values()) == sorted(v["kind"] for v in cat2.values())
      and sum(1 for v in cat2.values() if v["copy_of"]) == 1)
dated = F.document_catalogue({"first.txt": [(1, BF.JIR1)],
                              "later.txt": [(1, BF.JIR1.replace("25-07-2026", "06-08-2026"))]})
check("B2 nearly identical JIR wording on DIFFERENT survey dates is two genuine reports, never a copy",
      all(not c["copy_of"] for c in dated.values()), dated)
long_prefix = ("JOINT INSPECTION REPORT\nCommon inspection procedure and site particulars.\n" * 60)
late_pages = F.document_catalogue({"a.txt": [(1, long_prefix), (2, "Date of survey: 25-07-2026. 40 bags damaged.")],
                                   "b.txt": [(1, long_prefix), (2, "Date of survey: 06-08-2026. 55 bags damaged.")]})
check("B2 copy detection reads later pages too: identical opening pages never hide different dated findings",
      all(not c["copy_of"] for c in late_pages.values()), late_pages)
repo = {"documents": {
    "p.txt": {"doc_type": "POLICY", "fields": {"policy_no": "QZ/SFSP/2026/7711"}, "src_hash": "2"},
    "e.txt": {"doc_type": "ENDORSEMENT", "fields": {"policy_no": "QZ/SFSP/2026/7711"}, "src_hash": "3"},
    "cf.txt": {"doc_type": "POLICY", "fields": {}, "ps_skipped": "only 0 of 3 signals", "src_hash": "1"},
    "j.txt": {"doc_type": "JIR", "fields": {}, "src_hash": "4"}},
    F.DOCUMENTS_REPO_KEY: {"p.txt": {"kind": "policy", "title": "", "copy_of": ""},
                           "e.txt": {"kind": "endorsement", "title": "", "copy_of": ""},
                           "cf.txt": {"kind": "claim_form", "title": "", "copy_of": ""},
                           "j.txt": {"kind": "jir", "title": "", "copy_of": ""}}}
docs = {d["document"]: d for d in F.documents_of(repo)}
check("B3 the documents read AS the policy schedule are the policy and its endorsement (with the policy number); "
      "a policy-typed claim form that failed the schedule gate stays a Claim Form",
      docs["p.txt"]["kind"] == "policy" and docs["p.txt"]["schedule"] and docs["p.txt"]["policy_no"] == "QZSFSP20267711"
      and docs["e.txt"]["kind"] == "endorsement" and docs["e.txt"]["schedule"]
      and docs["cf.txt"]["kind"] == "claim_form" and not docs["cf.txt"]["schedule"], docs)
check("B4 only ACTIVE documents are catalogued (a removed / pending / failed one is no enclosure)",
      [d["document"] for d in F.documents_of(repo, ["p.txt", "j.txt"])] == ["p.txt", "j.txt"])
check("B5 the catalogue's order is the documents' CONTENT order, never their names",
      [d["document"] for d in F.documents_of(repo)] == ["cf.txt", "p.txt", "e.txt", "j.txt"])
old = dict(repo)
old.pop(F.DOCUMENTS_REPO_KEY)
check("B6 a repo built before the kinds were stored falls back to the classification (a JIR, the policy)",
      {d["document"]: d["kind"] for d in F.documents_of(old)}.get("j.txt") == "survey_report"
      or {d["document"]: d["kind"] for d in F.documents_of(old)}.get("j.txt") == "jir")
copy_repo = {"documents": {"original.txt": {"doc_type": "JIR", "src_hash": "1", "fields": {}},
                           "copy.txt": {"doc_type": "JIR", "src_hash": "2", "fields": {}}},
             F.DOCUMENTS_REPO_KEY: {"original.txt": {"kind": "jir", "copy_of": ""},
                                    "copy.txt": {"kind": "jir", "copy_of": "original.txt"}}}
active_copy = F.documents_of(copy_repo, ["copy.txt"])
check("B7 an active copy remains a legitimate source after its original is removed from active evidence",
      len(active_copy) == 1 and active_copy[0]["document"] == "copy.txt" and not active_copy[0]["copy_of"], active_copy)


# ═════════════════════════════════════════════════════════════════════════════
print("\nC  entries and the merge")


def cat_rec(name, kind, title="", copy_of="", schedule=False, pno=""):
    one, many, grp = F.ENCLOSURE_KINDS[kind]
    return {"document": name, "kind": kind, "title": title, "label": title or one, "plural": title or many,
            "group": grp, "schedule": schedule, "policy_no": pno, "doc_type": "", "copy_of": copy_of, "basis": ""}


CAT = [cat_rec("chq.pdf", "cancelled_cheque"), cat_rec("jir1.txt", "jir"), cat_rec("pol.pdf", "policy", schedule=True),
       cat_rec("jir2.txt", "jir"), cat_rec("jir1-scan.pdf", "jir", copy_of="jir1.txt"),
       cat_rec("intim.txt", "claim_intimation"), cat_rec("inv.txt", "purchase_invoice"),
       cat_rec("udyam.pdf", "other", title="Udyam Registration Certificate"), cat_rec("x.pdf", "other"),
       cat_rec("stmt.txt", "eyewitness_statement"), cat_rec("bill.txt", "claim_bill")]
USE = {"chq.pdf": ["bank details"], "jir1.txt": ["nature & extent of damage"], "pol.pdf": ["sum insured"],
       "jir2.txt": ["nature & extent of damage"], "jir1-scan.pdf": ["circumstances of loss"],
       "intim.txt": ["circumstances of loss"], "udyam.pdf": ["nature of business"], "x.pdf": ["cause of loss"],
       "stmt.txt": ["circumstances of loss"], "bill.txt": ["insured's claim"], "gone.txt": ["place of loss"]}
ents, notes = F.enclosure_entries(CAT, USE)
labels = [e["label"] for e in ents]
check("C1 one entry per kind relied upon, in the print order (claim / intimation, policy, survey, statements, bank, "
      "other), two different JIRs plural, the scanned copy counted once",
      labels == ["Claim Intimation Copy", "Claim Bill", "Insurance Policy Copy", "Joint Inspection Reports",
                 "Eyewitness Statement", "Cancelled Cheque Copy", "Udyam Registration Certificate",
                 "Supporting Document"], labels)
jir = next(e for e in ents if e["key"] == "jir")
check("C2 each entry keeps the link to its source files internally (the copy beside its original)",
      jir["documents"] == ["jir1.txt", "jir2.txt"] and jir["copies"] == ["jir1-scan.pdf"]
      and "nature & extent of damage" in jir["components"], jir)
check("C3 a document on record that nothing printed rests on is NOT listed, and named to the surveyor",
      "Purchase Invoice" not in labels and any(n.startswith("FSR_ENCLOSURE_NOT_RELIED") and "inv.txt" in n for n in notes),
      notes)
check("C3 a relied document whose kind its content does not show is named for the surveyor to name it",
      any(n.startswith("FSR_ENCLOSURE_UNIDENTIFIED") and "x.pdf" in n for n in notes))
check("C3 a relied document that is no longer active is never listed, and named (Re-Extract)",
      any(n.startswith("FSR_ENCLOSURE_SOURCE_INACTIVE") and "gone.txt" in n for n in notes)
      and not any("gone" in str(e["documents"]) for e in ents))
check("C3 every note is one tagged, ';'-free line, never printed", all(n.startswith("FSR_") and ";" not in n for n in notes))
check("C4 no duplicate enclosure line", len(labels) == len(set(labels)))
copy_first, _ = F.enclosure_entries([cat_rec("copy.txt", "jir", copy_of="original.txt"),
                                    cat_rec("original.txt", "jir")],
                                   {"copy.txt": ["circumstances"], "original.txt": ["damage"]})
check("C4 a copy encountered before its original is still ONE report, with both source links retained",
      len(copy_first) == 1 and copy_first[0]["label"] == "Joint Inspection Report"
      and copy_first[0]["documents"] == ["original.txt"] and copy_first[0]["copies"] == ["copy.txt"], copy_first)
basis = {"keys": {e["key"]: e["label"] for e in ents if e["key"] != "claim_bill"},
         "fp": "older"}                          # the list was edited before the claim bill was relied upon
mine = ["Insurance Policy Copy", "Joint inspection reports", "Cancelled cheque (Qzpur Co-op Bank)", "Fire brigade "
        "certificate", "Claim Intimation Copy"]          # reordered, renamed, one added, statement removed
lines, added, mnotes = F.enclosure_merge(mine, ents, basis)
check("C5 the surveyor's edited list prints as typed (renamed / reordered / added kept), the removed statement "
      "never comes back, a suggestion they kept under other words is not repeated",
      lines[:5] == mine and "Eyewitness Statement" not in lines and "Udyam Registration Certificate" not in lines,
      lines)
check("C5 evidence relied upon AFTER the edit (the claim bill) is added after their lines and named for review",
      lines[5:] == ["Claim Bill"] and [e["key"] for e in added] == ["claim_bill"]
      and any(n.startswith("FSR_ENCLOSURE_ADDED") and "bill.txt" in n for n in mnotes), (lines, mnotes))
lines2, added2, _n2 = F.enclosure_merge(["Claim bill", "Policy"], ents, dict(basis, keys=dict(basis["keys"])))
check("C6 a new suggestion the surveyor already typed (any wording / case) is not added twice",
      lines2.count("Claim bill") == 1 and "Claim Bill" not in lines2, lines2)
lines3, added3, n3 = F.enclosure_merge(["Nil"], ents, None)
check("C7 an edited list with no recorded basis is never extended; every suggestion missing from it is named",
      lines3 == ["Nil"] and not added3 and sum(1 for n in n3 if n.startswith("FSR_ENCLOSURE_SUGGESTED")) == len(ents), n3)
_l4, _a4, n4 = F.enclosure_merge(["Insurance Policy Copy", "Lorry Receipt Copy"], ents,
                                 {"keys": dict(basis["keys"], lorry_receipt="Lorry Receipt Copy"), "fp": "x"})
check("C8 an entry of the surveyor's list whose documents the report no longer rests on is named for review "
      "(never removed)", "Lorry Receipt Copy" in _l4 and any(n.startswith("FSR_ENCLOSURE_SOURCE_GONE") for n in n4), n4)
check("C9 numbering / bullets are read as such ('1. Claim Form' == 'Claim Form'), never as words",
      F.parse_enclosures("1. Claim Form\n• Policy copy\n\n  3) JIR ") == ["Claim Form", "Policy copy", "JIR"])


# ═════════════════════════════════════════════════════════════════════════════
print("\nE  the REAL path")
from backend.rag.ingestion import session_upload_dir     # noqa: E402

ROUTER = BF.ROUTER


def builder_open(sid):
    """The Builder opening the report: the GET hand-over, the saved edits applied on top by the
    Builder's own rule (workspace.load_overrides: a value, or an attributed intentional blank), then
    the keys the read names as superseded taken from the hand-over (workspace.restore_superseded)."""
    pf = BF.read(sid)
    fields = dict(pf.get("fields") or {})
    handed = dict(fields)
    ov = BF.INC._drive(OV.get_overrides_endpoint(sid, department="Fire", report_type="FSR"))["overrides"]
    for k, v in (ov.get("field_overrides") or {}).items():
        if v or WS._saved_fire_narrative_blank(k, v, ov, "Fire", "FSR"):
            fields[k] = v
    for k in pf.get("narrative_superseded_keys") or []:
        fields[k] = handed.get(k, "")
    return pf, fields


def builder_save(sid, fields):
    """The Builder's save: the WHOLE field set it holds, through the real overrides router."""
    BF.INC._drive(OV.save_overrides_endpoint(sid, OV.OverrideSaveRequest(
        field_overrides=dict(fields), department="Fire", report_type="FSR")))


def gen(sid, fields, finalize=False):
    builder_save(sid, fields)                   # the Download tab saves before it generates
    return BF.generate(sid, manual=fields, finalize=finalize)


def refused(sid, fields):
    try:
        gen(sid, fields, finalize=True)
    except HTTPException as e:
        return e
    return None


def sources(model):
    return {s["label"]: sorted(s["documents"]) for s in model.get("enclosure_sources") or []}


def docx_list(path):
    """The DOCX enclosure cell's paragraphs: (text, numbered) -- Word numbers them itself."""
    trs = docx.Document(path).tables[0]._tbl.findall(FR._q("tr"))
    cell = FR._tcs(trs[FR._find(trs, "Enclosures Documents")])[-1]
    return [(FR._text(p).strip(), p.find(".//" + FR._q("numPr")) is not None) for p in cell.findall(FR._q("p"))]


def pdf_list(path):
    with fitz.open(path) as doc:
        text = "\n".join(pg.get_text() for pg in doc)
    block = text.split("Enclosures Documents", 1)[-1].split("Remark on Overall Survey", 1)[0]
    return [re.sub(r"\s+", " ", m.group(1)).strip() for m in re.finditer(r"(?m)^\s*\d+\.\s+(.+)$", block)]


COMPLETE = {"bfsr_report_received_date": "28-10-2026", "bfsr_cc_limit": "Nil (as stated by the insured)",
            "bfsr_liability_comment": "Subject to the policy terms, the loss is assessed below.",
            "bfsr_dead_stock": "Nil", "bfsr_salvage": "Rs. 13,750", "bfsr_var_total": "4,24,40,000",
            "bfsr_adequacy_var": "4,24,40,000", "bfsr_adequacy_si": "4,10,00,000",
            "bfsr_adequacy_under_rs": "14,40,000", "bfsr_adequacy_under_pct": "3.39",
            "bfsr_hypothecation_clause": "Qzpur Co-operative Bank Ltd (Agreed Bank Clause)", "bfsr_endorsements": "Nil",
            "bfsr_net_adjusted_loss": "1,29,950", "bfsr_overall_remark": "The survey was carried out with the "
            "insured's cooperation.", "bfsr_surveyor_name": "Q. Surveyor (fictional)"}

# E1 all at once (the template's own insurer): the documents relied upon, from the synthetic sources --
# the claim form (the insured's formal claim), the policy schedule (risk location, occupancy, Sum
# Insured), both JIRs (place, items, narrative, water level), the plant manager's statement (attributed
# testimony) and the cancelled cheque (bank details). The appointment mail is no enclosure: the
# appointment date is the case record's survey date, nothing printed rests on the mail (2026-11-03).
EXPECT = ["Claim Form", "Insurance Policy Copy", "Joint Inspection Reports", "Eyewitness Statement",
          "Cancelled Cheque Copy"]
EXPECT_SRC = {"Claim Form": ["07-Claim form.txt"],
              "Insurance Policy Copy": ["02-Policy schedule.txt"],
              "Joint Inspection Reports": ["03-JIR first visit.txt", "06-JIR second visit.txt"],
              "Eyewitness Statement": ["04-Statement of plant manager.txt"],
              "Cancelled Cheque Copy": ["05-Cancelled cheque.pdf"]}
sid_a = BF.fresh_sid("encl_all")
BF.write_api(sid_a, insurer=F.INSURER)
BF.upload_docs(sid_a, BF.ALL, BF.insurer_contents(F.INSURER))
BF.prepare(sid_a)
n0 = len(ROUTER.calls)
pf_a, b_a = builder_open(sid_a)
g_a = gen(sid_a, b_a)
m_a = g_a["model"]
check("E1 first-time: the enclosures are the documents the report relied upon, professionally named, in order",
      m_a["enclosures"] == EXPECT, m_a["enclosures"])
check("E1 each line is linked internally to its source files (and only to them)", sources(m_a) == EXPECT_SRC,
      sources(m_a))
check("E1 SCREEN == REPORT: the Builder was handed the same list, with its basis",
      F.parse_enclosures(b_a.get(K)) == EXPECT and json.loads(b_a.get(F.ENCLOSURE_BASIS_KEY) or "{}").get("keys"))
check("E1 the Builder read, the generation and both renders make ZERO provider calls and no network attempt",
      len(ROUTER.calls) == n0 and BF.FX.NET["calls"] == 0, ROUTER.calls[n0:])
check("E1 no raw file name, extension or internal path is printed in either file",
      not any(s in g_a["docx"] or s in g_a["pdf"] for s in (".txt", ".pdf", "Appointment mail", "storage", "uploads")))
dl, pl = docx_list(g_a["docx_path"]), pdf_list(g_a["pdf_path"])
check("E1 DOCX: one paragraph per enclosure, each a numbered list item of the template's own numbering, in order",
      [t for t, _ in dl] == EXPECT and all(n for _, n in dl), dl)
check("E1 PDF: the same enclosures numbered 1..n in the same order (DOCX == PDF)", pl == EXPECT, pl)
check("E1 the documents' extraction is not re-paid and every surveyor note stays out of the files",
      "FSR_ENCLOSURE" not in g_a["docx"] and "FSR_ENCLOSURE" not in g_a["pdf"])

# E2 misleading file names, a scanned copy, a duplicate upload, an unrelated and an unused document,
# then a superseded version of the claim form
MIS = {"ClaimBill_July_Final.txt": BF.POLICY.replace(BF.INSURER, F.INSURER),        # the policy schedule
       "Policy_Copy_2026_Updated.pdf": BF.CHEQUE,                                    # the cancelled cheque
       "03-JIR first visit - scanned copy.txt": BF.JIR1.replace("Observations:", "Observations :"),
       "10-Stationery order.txt": "PURCHASE ORDER\nQz Office Supplies\nPrinter cartridges and ruled registers for the "
                                  "accounts office.\nDelivery: next week."}
names_e = ("01-Appointment mail.txt", "ClaimBill_July_Final.txt", "03-JIR first visit.txt",
           "04-Statement of plant manager.txt", "Policy_Copy_2026_Updated.pdf", "06-JIR second visit.txt",
           "07-Claim form.txt", "09-Motor invoice.txt", "10-Stationery order.txt", "03-JIR first visit - scanned copy.txt")
sid_e = BF.fresh_sid("encl_names")
BF.write_api(sid_e, insurer=F.INSURER)
BF.upload_docs(sid_e, names_e, MIS)
dup = BF.upload_docs(sid_e, ("03-JIR first visit (1).txt",), {"03-JIR first visit (1).txt": BF.JIR1})
check("E2 a duplicate upload (the same bytes under another name) is never ingested",
      any(s.get("reason") == "duplicate" for s in dup.get("skipped") or []) and not dup.get("files"), dup)
BF.prepare(sid_e)
_pf, b_e = builder_open(sid_e)
g_e = gen(sid_e, b_e)
m_e = g_e["model"]
src_e = sources(m_e)
check("E2 misleading file names: the documents are named by CONTENT -- the policy uploaded as 'ClaimBill...' is "
      "the Insurance Policy Copy, the cheque uploaded as 'Policy_Copy...' the Cancelled Cheque Copy",
      src_e.get("Insurance Policy Copy") == ["ClaimBill_July_Final.txt"]
      and src_e.get("Cancelled Cheque Copy") == ["Policy_Copy_2026_Updated.pdf"] and "Claim Bill" not in m_e["enclosures"],
      src_e)
check("E2 the same enclosure list as the honestly named case (names never decide)", m_e["enclosures"] == EXPECT,
      m_e["enclosures"])
check("E2 the scanned copy of the first JIR is one source of the SAME entry, never a second line",
      m_e["enclosures"].count("Joint Inspection Reports") == 1
      and "03-JIR first visit - scanned copy.txt" in json.dumps(m_e["enclosure_sources"])
      and not any("cop" in x.lower() and "joint" in x.lower() for x in m_e["enclosures"][4:]), m_e["enclosure_sources"])
check("E2 the purchase invoice (processed, nothing printed rests on it) and the unrelated order are NOT enclosures "
      "-- both named to the surveyor", not any(x in m_e["enclosures"] for x in ("Purchase Invoice", "Purchase Order"))
      and sum(1 for n in m_e["notes"] if n.startswith("FSR_ENCLOSURE_NOT_RELIED")
              and ("09-Motor invoice.txt" in n or "10-Stationery order.txt" in n)) == 2,
      [n for n in m_e["notes"] if "ENCLOSURE" in n])
# a superseded version of the claim form: the case keeps ONE claim form (the new one), so one entry
BF.upload_docs(sid_e, ("07-Claim form.txt",), {"07-Claim form.txt": BF.CLAIM_FORM.replace("16,80,000", "16,90,000")})
check("E2 the earlier version is kept aside as superseded (never deleted)",
      any(p.name.endswith("__07-Claim form.txt") for p in Path(session_upload_dir(sid_e), ".superseded").glob("*")))
BF.reextract(sid_e)
_pf, b_e2 = builder_open(sid_e)
g_e2 = gen(sid_e, b_e2)
check("E2 after the superseded version: still ONE 'Claim Form', linked to the current document only",
      g_e2["model"]["enclosures"].count("Claim Form") == 1 and sources(g_e2["model"]).get("Claim Form") == ["07-Claim form.txt"],
      g_e2["model"]["enclosure_sources"])

# E3 incremental with the surveyor's edits (the fixture's own policy: another insurer -- section G)
sid_b = BF.fresh_sid("encl_incremental")
BF.write_api(sid_b)
BF.upload_docs(sid_b, BF.FIRST)
BF.prepare(sid_b)
_pf, b1 = builder_open(sid_b)
first = F.parse_enclosures(b1.get(K))
check("E3 the first batch (no claim form, one JIR): its own documents only, singular JIR",
      first == ["Insurance Policy Copy", "Joint Inspection Report", "Eyewitness Statement",
                "Cancelled Cheque Copy"], first)
MINE = ["Insurance Policy Copy", "Surveyor Appointment Email", "Joint Inspection Report",
        "Cancelled Cheque (Qzpur Co-operative Bank)", "Fire Brigade Certificate"]
b1[K] = "\n".join(MINE)                       # reordered, the cheque renamed, the statement removed, one added
g_b1 = gen(sid_b, b1)
check("E3 manual edits print exactly as typed: reordered, renamed, removed, added", g_b1["model"]["enclosures"] == MINE,
      g_b1["model"]["enclosures"])
check("E3 ... in both files", [t for t, _ in docx_list(g_b1["docx_path"])] == MINE and pdf_list(g_b1["pdf_path"]) == MINE)
BF.upload_docs(sid_b, BF.LATER)
BF.reextract(sid_b)
BF.prepare(sid_b, regenerate=True)
pf_b2, b2 = builder_open(sid_b)
merged = F.parse_enclosures(b2.get(K))
check("E3 Re-Extract: the Builder shows the surveyor's list as typed PLUS the newly relied-upon claim form -- the "
      "removed statement does not come back, the kept JIR line is not repeated",
      merged == MINE + ["Claim Form"], merged)
check("E3 the new entry is named for review in the reconciliation panel, and the read names the list as one the "
      "Builder takes from the hand-over", any(n.startswith("FSR_ENCLOSURE_ADDED") and "Claim Form" in n
                                              for n in str(b2.get("_coverage_notes") or "").split("; "))
      and K in (pf_b2.get("narrative_superseded_keys") or []), pf_b2.get("narrative_superseded_keys"))
g_b2 = gen(sid_b, b2)
check("E3 SCREEN == REPORT after Re-Extract: the printed list is the Builder's merged list, in both files",
      g_b2["model"]["enclosures"] == merged and [t for t, _ in docx_list(g_b2["docx_path"])] == merged
      and pdf_list(g_b2["pdf_path"]) == merged, g_b2["model"]["enclosures"])
b2[K] = "\n".join(x for x in merged if x != "Claim Form")        # the surveyor removes the added entry
g_b3 = gen(sid_b, b2)
_pf, b3 = builder_open(sid_b)
check("E3 an entry the surveyor removed after it was added is never restored (report and Builder)",
      "Claim Form" not in g_b3["model"]["enclosures"] and "Claim Form" not in F.parse_enclosures(b3.get(K))
      and "Eyewitness Statement" not in F.parse_enclosures(b3.get(K)), (g_b3["model"]["enclosures"], b3.get(K)))

# E4 incremental, list untouched: the same result as all at once
sid_c = BF.fresh_sid("encl_untouched")
BF.write_api(sid_c, insurer=F.INSURER)
BF.upload_docs(sid_c, BF.FIRST, BF.insurer_contents(F.INSURER))
BF.prepare(sid_c)
_pf, c1 = builder_open(sid_c)
builder_save(sid_c, c1)                       # an autosave of the untouched suggestion
BF.upload_docs(sid_c, BF.LATER)
BF.reextract(sid_c)
BF.prepare(sid_c, regenerate=True)
_pf, c2 = builder_open(sid_c)
g_c = gen(sid_c, c2)
check("E4 an untouched list follows the evidence: first batch + later documents + Re-Extract == all at once "
      "(the list, its order and every source link)", F.parse_enclosures(c2.get(K)) == EXPECT
      and g_c["model"]["enclosures"] == m_a["enclosures"] and sources(g_c["model"]) == sources(m_a),
      (c2.get(K), sources(g_c["model"])))

# E5 the surveyor's intentional blank, 'Nil', and the FINAL gate (the template's own insurer)
blank = dict(b_a, **COMPLETE)
blank[K] = ""
g_bl = gen(sid_a, blank)
_pf, b_bl = builder_open(sid_a)
check("E5 a deliberately emptied list prints empty (never refilled) and the Builder keeps it empty on reopening",
      g_bl["model"]["enclosures"] == [] and (b_bl.get(K) or "") == "", (g_bl["model"]["enclosures"], b_bl.get(K)))
e5 = refused(sid_a, dict(blank))
check("E5 ... and a FINAL issue waits for it (409 FSR_FINAL_INCOMPLETE naming the Enclosures Documents)",
      e5 is not None and e5.detail.get("code") == "FSR_FINAL_INCOMPLETE"
      and [b["field"] for b in e5.detail.get("fsr_blockers") or []] == ["Enclosures Documents"],
      getattr(e5, "detail", None))
nil = dict(blank, **{K: "Nil"})
g_nil = gen(sid_a, nil, finalize=True)
check("E5 'Nil' is the surveyor's explicit entry and completes it: issued FINAL and sealed",
      g_nil["model"]["enclosures"] == ["Nil"] and (g_nil["report"].get("release") or {}).get("state") == "FINAL"
      and g_nil["report"]["release"].get("seal_applied") is True)
fin = dict(b_a, **COMPLETE)
fin[K] = "\n".join(EXPECT)
g_fin = gen(sid_a, fin, finalize=True)
check("E5 the automatic list completes the FINAL gate like any surveyor's list: FINAL, sealed, the list as handed",
      g_fin["model"]["enclosures"] == EXPECT and g_fin["report"]["release"].get("state") == "FINAL"
      and g_fin["report"]["release"].get("seal_applied") is True)

# D compose over a real case's report data (pure; the basis rules)
raw_a, prov_a = dict(g_a["report"]["raw_fields"]), dict(g_a["report"]["field_provenance"])


def comp(raw, release=None):
    return F.compose({"raw_fields": raw, "field_provenance": copy.deepcopy(prov_a), "issue_date": "03-11-2026",
                      **({"release": release} if release else {})})


print("\nD  compose (a real case's data)")
base = {k: v for k, v in raw_a.items() if k not in (K, F.ENCLOSURE_BASIS_KEY)}
check("D1 no list handed yet: the suggestion", comp(dict(base))["enclosures"] == EXPECT)
bas = comp(dict(base))["enclosure_basis"]
check("D2 the handed list posted back untouched follows the facts (the basis' fingerprint)",
      comp(dict(base, **{K: "\n".join(EXPECT), F.ENCLOSURE_BASIS_KEY: json.dumps(bas)}))["enclosures"] == EXPECT)
old_basis = json.dumps({"keys": {k: v for k, v in bas["keys"].items() if k != "claim_form"}, "fp": "an older list"})
md = comp(dict(base, **{K: "Insurance Policy Copy\nJIR", F.ENCLOSURE_BASIS_KEY: old_basis}))
check("D3 an edited list + a basis without the claim form: as typed, the claim form added and named",
      md["enclosures"] == ["Insurance Policy Copy", "JIR", "Claim Form"]
      and any(n.startswith("FSR_ENCLOSURE_ADDED") for n in md["notes"]), md["enclosures"])
check("D4 an edited list with no basis at all (an older Builder) prints as typed, nothing added",
      comp(dict(base, **{K: "Policy copy"}))["enclosures"] == ["Policy copy"])
mb = comp(dict(base, **{K: "", F.ENCLOSURE_BASIS_KEY: json.dumps(bas)}))
check("D5 an intentional blank (a basis, an empty list) prints empty and is a FINAL blocker",
      mb["enclosures"] == [] and any(b["field"] == "Enclosures Documents" for b in mb["release_blockers"]))
check("D6 the internal source links never reach the printed values", all(
    not any(".txt" in str(x) for x in comp(dict(base))["values"].values()) for _ in (0,)))

# A located source of one field never gains credit for unrelated prose simply because a
# number or generic words coincide. Two independently located sources may both support it.
support_base = dict(base, **{F.DOCUMENTS_KEY: json.dumps([
    cat_rec("inspection.txt", "jir"), cat_rec("invoice.txt", "purchase_invoice")]),
    F.WATER_FACTS_KEY: "{}", "fire_circumstances": "The insured reported damage to 2 bags."})
for claim_text, excerpt in (("2", "Invoice quantity 2"),
                            ("The insured reported damage", "The insured reported other damage"),
                            ("Survey inspection observed damage", "Invoice supplied for survey inspection")):
    support = {"sentences": [{"section": "fire_circumstances", "status": "kept",
        "text": support_base["fire_circumstances"], "recorded_docs": [], "claims": [{
            "source_document": "invoice.txt", "claim_text": claim_text,
            "source_excerpt": excerpt, "support_type": "SUPPORTED"}]}]}
    sm = comp(dict(support_base, _narrative_support=json.dumps(support)))
    check("D7 a shared number or generic wording does not make an unrelated invoice a narrative source: " + claim_text,
          "Purchase Invoice" not in sm["enclosures"], sm["enclosure_suggestions"])
support["sentences"][0].update(recorded_docs=["inspection.txt"], claims=[{
    "source_document": "invoice.txt", "claim_text": "The insured reported damage to 2 bags.",
    "source_excerpt": "Invoice quantity 2", "support_type": "SUPPORTED"}])
sm = comp(dict(support_base, _narrative_support=json.dumps(support)))
check("D7 credit for another field never credits an invoice with the JIR's narrative fact",
      "Purchase Invoice" not in sm["enclosures"] and "Joint Inspection Report" in sm["enclosures"])
support["sentences"][0].update(recorded_docs=["inspection.txt", "invoice.txt"], claims=[{
    "source_document": d, "claim_text": "The insured reported damage to 2 bags.",
    "source_excerpt": "The insured reported damage to 2 bags.", "support_type": "SUPPORTED"}
    for d in ("inspection.txt", "invoice.txt")])
sm = comp(dict(support_base, _narrative_support=json.dumps(support)))
check("D7 independently located support from two documents retains BOTH legitimately relied sources",
      "Purchase Invoice" in sm["enclosures"] and "Joint Inspection Report" in sm["enclosures"])


# ═════════════════════════════════════════════════════════════════════════════
print("\nF  the AKG seal beside the signatory")
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
with zipfile.ZipFile(FR.TEMPLATE) as _z:
    STAMP = _z.read("word/media/" + FR.STAMP_MEDIA)
    TXML = _z.read("word/document.xml").decode("utf-8")
from PIL import Image as _PIL                            # noqa: E402
STAMP_PX = _PIL.open(io.BytesIO(STAMP)).size
anc = TXML[TXML.rfind("<wp:anchor", 0, TXML.find('name="Picture 12"')):]
t_h = int(re.search(r"<wp:positionH[^>]*><wp:posOffset>(-?\d+)", anc).group(1))
t_v = int(re.search(r"<wp:positionV[^>]*><wp:posOffset>(-?\d+)", anc).group(1))
t_ext = tuple(int(x) for x in re.search(r'<wp:extent cx="(\d+)" cy="(\d+)"', anc).groups())
check("F1 the renderer's seal geometry IS the template's own (size, horizontal place, offset below its anchor)",
      (t_h, t_v, t_ext) == (FR.SEAL_OFFSET_H_EMU, FR.SEAL_OFFSET_V_EMU, FR.SEAL_EXTENT_EMU), (t_h, t_v, t_ext))


def signoff(path):
    """(row trPr has cantSplit, paragraph text holding the seal anchor, posOffsetH, posOffsetV, extent, seals)"""
    d = docx.Document(path)
    for tr in d.tables[0]._tbl.findall(FR._q("tr")):
        if "Authorised Signatory" not in FR._text(tr):
            continue
        cant = tr.find(FR._q("trPr")) is not None and tr.find(FR._q("trPr")).find(FR._q("cantSplit")) is not None
        a = next(tr.iter(_WP + "anchor"), None)
        if a is None:
            return cant, "", None, None, None
        p = next(a.iterancestors(FR._q("p")))
        return (cant, FR._text(p).strip(), int(a.find(_WP + "positionH/" + _WP + "posOffset").text),
                int(a.find(_WP + "positionV/" + _WP + "posOffset").text),
                (int(a.find(_WP + "extent").get("cx")), int(a.find(_WP + "extent").get("cy"))))
    return None


def seals(path):
    dd = docx.Document(path)
    blip, emb = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip", \
        "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
    pics = [b for b in dd.element.body.iter(blip) if getattr(dd.part.related_parts.get(b.get(emb)), "blob", None) == STAMP]
    with zipfile.ZipFile(path) as z:
        carried = any(z.read(n) == STAMP for n in z.namelist() if n.startswith("word/media/"))
    return len(pics), carried


so = signoff(g_fin["docx_path"])
check("F2 DOCX FINAL: the seal is anchored IN the 'Authorised Signatory' paragraph, its offset the template's "
      "re-expressed against that line (3 lines up), its size and horizontal place the template's; the sign-off row "
      "never splits across pages", so and so[0] and so[1].startswith("Authorised Signatory")
      and so[2] == t_h and so[3] == t_v - 3 * FR.SEAL_LINE_EMU and so[4] == t_ext, so)
check("F2 ... exactly one seal, the template's own image", seals(g_fin["docx_path"]) == (1, True))
dr = signoff(g_a["docx_path"])
check("F3 a draft (%s): the same one seal, anchored in the signatory paragraph exactly as a FINAL issue's, the "
      "signatory line intact, the release state still a draft" % (g_a["report"].get("release") or {}).get("state"),
      seals(g_a["docx_path"]) == (1, True) and dr == so and
      "Authorised Signatory  : " + "_" * 40 in g_a["docx"]
      and str((g_a["report"].get("release") or {}).get("state") or "").startswith("DRAFT"),
      (seals(g_a["docx_path"]), dr))

# the seal's top against the signatory line's TEXT top, as the template's own Word rendering prints it: the
# template's offset re-expressed against that line, less the gap from the line's top to its glyphs (Calibri
# 11 pt: its line ascent 10.47 pt less its glyph ascent 8.25 pt) -- -29.4 pt
REL_TOP = (FR.SEAL_OFFSET_V_EMU - 3 * FR.SEAL_LINE_EMU) / 12700.0 - (10.47 - 8.25)


def geometry(pdf, bottom_margin_pt):
    """The sign-off as printed: the page of each line, the seal rectangle(s) and what they touch."""
    out = {"seals": [], "pages": {}}
    with fitz.open(pdf) as doc:
        for i, pg in enumerate(doc):
            for key, needle in (("auth", "Authorised Signatory"), ("firm", "For: AKG INSURANCE"),
                                ("closing", "This report is issued subject"), ("surveyor", "For : ")):
                hits = pg.search_for(needle)
                if hits:
                    out["pages"].setdefault(key, (i, hits[0]))
            for im in pg.get_images(full=True):
                if (im[2], im[3]) != STAMP_PX:
                    continue
                for r in pg.get_image_rects(im[0]):
                    words = [w for w in pg.get_text("words") if fitz.Rect(w[:4]).intersects(r + (2, 2, -2, -2))]
                    vlines = [it for d in pg.get_drawings() for it in d["items"]
                              if it[0] == "l" and abs(it[1].x - it[2].x) < 0.5 and r.x0 + 1 < it[1].x < r.x1 - 1
                              and min(it[1].y, it[2].y) < r.y1 and max(it[1].y, it[2].y) > r.y0]
                    out["seals"].append({"page": i, "rect": r, "words": [w[4] for w in words], "vlines": len(vlines),
                                         "bottom_ok": r.y1 <= pg.rect.height - bottom_margin_pt + 0.5})
    return out


def seal_ok(geo, tag):
    """Checks shared by the PDF and the Word rendering. Returns (ok, detail)."""
    s = geo["seals"]
    if len(s) != 1:
        return False, "%s: %d seals" % (tag, len(s))
    s = s[0]
    pa, pf_ = geo["pages"].get("auth"), geo["pages"].get("firm")
    if not pa or not pf_:
        return False, "%s: signatory lines not found" % tag
    r, ar, fr_ = s["rect"], pa[1], pf_[1]
    det = {"seal": [round(v, 1) for v in r], "auth": [round(v, 1) for v in ar], "firm": [round(v, 1) for v in fr_],
           "words": s["words"], "vlines": s["vlines"], "bottom_ok": s["bottom_ok"]}
    ok = (s["page"] == pa[0] == pf_[0]                                          # one page
          and r.x0 > max(ar.x1, fr_.x1) and r.x0 - ar.x0 > 380                   # to the RIGHT of both lines
          and r.y0 < ar.y0 and r.y1 > fr_.y1                                      # beside both (spans them)
          and abs((r.y0 - ar.y0) - REL_TOP) <= 1.5                               # the template's vertical place
          and abs(r.width - FR.SEAL_EXTENT_EMU[0] / 12700.0) <= 0.6               # its size and aspect
          and abs(r.height - FR.SEAL_EXTENT_EMU[1] / 12700.0) <= 0.6
          and not s["words"] and not s["vlines"] and s["bottom_ok"])            # no text / border / footer
    return ok, det


PDF_BM = 2.25 * 72 / 2.54
geo_fin = geometry(g_fin["pdf_path"], PDF_BM)
ok, det = seal_ok(geo_fin, "pdf")
check("F4 PDF FINAL: one seal, right of 'Authorised Signatory' and the firm's line, spanning both at the template's "
      "vertical place and size, on their page, over no text / border / footer", ok, det)
ok, det = seal_ok(geometry(g_a["pdf_path"], PDF_BM), "pdf draft")
check("F4 PDF draft: the same one seal at the same place beside both lines", ok, det)

# F5 reflow: a long Nature & Extent, an expanded assessment table and a long enclosure list
LONG = copy.deepcopy(g_fin["model"])
LONG["values"]["nature_extent"] = "\n\n".join(
    ("Paragraph %d of the detailed damage description: the rice bags in bay %d were found wet up to the third "
     "layer, the gunny bags torn and the grain discoloured; the roof sheets above the bay were displaced. " % (i, i)) * 3
    for i in range(1, 9))
LONG["adjustment"]["rows"] = [{"c1": "Item %d" % i, "c2": "%d Nos" % i, "c3": "1,000", "assessment": "%d,000" % i,
                               "c5": "", "remark": "as verified"} for i in range(1, 31)]
LONG["enclosures"] = ["Enclosure document number %d" % i for i in range(1, 26)]
tmp = Path(tempfile.mkdtemp(prefix="bfsr_encl_"))
variants = {"long": LONG}
DLONG = copy.deepcopy(g_a["model"])                      # the same expansion on a DRAFT (open entries, conflicts)
for _k in ("values", "adjustment", "enclosures"):
    DLONG[_k] = copy.deepcopy(LONG[_k])
variants["draft_long"] = DLONG
SHIFTS = list(range(0, 31, 3))        # the sign-off pushed down, line by line, across a page boundary
for shift in SHIFTS:
    v = copy.deepcopy(g_fin["model"])
    v["values"]["overall_remark"] = "\n".join("Remark line %d." % i for i in range(shift)) or "Nil."
    variants["shift%d" % shift] = v
paths = {}
for tag, mdl in variants.items():
    dpath, ppath = FR.render_docx(mdl, str(tmp / (tag + ".docx"))), FR.render_pdf(mdl, str(tmp / (tag + ".pdf")))
    ok, det = seal_ok(geometry(ppath, PDF_BM), tag)
    check("F5 %s: the PDF keeps the seal beside the two lines on their page after the reflow" % tag, ok, det)
    so2 = signoff(dpath)
    check("F5 %s: the DOCX keeps the anchor in the signatory paragraph and the row unsplittable" % tag,
          so2 and so2[0] and so2[1].startswith("Authorised Signatory") and so2[3] == t_v - 3 * FR.SEAL_LINE_EMU, so2)
    paths[tag] = (dpath, ppath)
with fitz.open(paths["long"][1]) as _d:
    _t = "\n".join(p.get_text() for p in _d)
check("F5 a long enclosure list: every entry printed, numbered 1..25 in order (PDF), nothing clipped",
      pdf_list(paths["long"][1]) == LONG["enclosures"], pdf_list(paths["long"][1])[:5])
check("F5 ... and the DOCX numbers all 25 with the template's list numbering",
      [t for t, n in docx_list(paths["long"][0]) if n] == LONG["enclosures"])

# F6 the voucher is never sealed or signed
vch = copy.deepcopy(g_fin["model"])
vch["voucher"]["include"] = True
dv, pv = FR.render_docx(vch, str(tmp / "voucher.docx")), FR.render_pdf(vch, str(tmp / "voucher.pdf"))
gv = geometry(pv, PDF_BM)
check("F6 a FINAL issue with the voucher: the seal prints ONCE, beside the report's sign-off -- the voucher carries "
      "none", seals(dv) == (1, True) and len(gv["seals"]) == 1 and seal_ok(gv, "voucher")[0], gv["seals"])


def word_pdf(path):
    if os.getenv("BFSR_WORD", "1") == "0":
        return None, "BFSR_WORD=0"
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return None, "no pywin32"
    out = Path(path).with_suffix(".word.pdf")
    pythoncom.CoInitialize()
    try:
        w = win32com.client.DispatchEx("Word.Application")
    except Exception as e:
        pythoncom.CoUninitialize()
        return None, "Word unavailable (%s)" % type(e).__name__
    d = None
    try:
        w.Visible, w.DisplayAlerts = False, 0
        d = w.Documents.Open(str(Path(path).resolve()), ReadOnly=True, AddToRecentFiles=False)
        d.SaveAs2(str(out.resolve()), FileFormat=17)
    finally:
        try:
            if d is not None:
                d.Close(0)
        finally:
            try:
                w.Quit(0)
            finally:
                pythoncom.CoUninitialize()
    return out, ""


WORD_BM = docx.Document(FR.TEMPLATE).sections[0].bottom_margin.pt
signoff_pages, word_ran = set(), False
for tag, dpath, ppath in [("final", g_fin["docx_path"], g_fin["pdf_path"])] + [(t, *paths[t]) for t in paths]:
    wp, why = word_pdf(dpath)
    if wp is None:
        skip("F7 %s: Word renders the seal beside the two lines on their page" % tag, why)
        continue
    word_ran = True
    gw = geometry(str(wp), WORD_BM)
    ok, det = seal_ok(gw, "word " + tag)
    check("F7 %s: Word renders one seal right of the signatory and firm lines, spanning both at the template's place "
          "and size, on their page, over no text / border / footer" % tag, ok, det)
    pages = {k: v[0] for k, v in gw["pages"].items()}
    check("F7 %s: Word keeps the whole sign-off (closing line, signatory, firm, surveyor) on ONE page" % tag,
          len({pages.get(k) for k in ("closing", "auth", "firm", "surveyor")}) == 1, pages)
    if tag.startswith("shift"):
        signoff_pages.add(pages.get("auth"))
    gp = geometry(ppath, PDF_BM)
    if gw["seals"] and gp["seals"]:
        dw = (gw["seals"][0]["rect"].y0 - gw["pages"]["auth"][1].y0, gw["seals"][0]["rect"].x0 - gw["pages"]["auth"][1].x0)
        dp = (gp["seals"][0]["rect"].y0 - gp["pages"]["auth"][1].y0, gp["seals"][0]["rect"].x0 - gp["pages"]["auth"][1].x0)
        check("F7 %s: DOCX (Word) == PDF -- the seal's place relative to the signatory line agrees within 1.5 pt" % tag,
              abs(dw[0] - dp[0]) <= 1.5 and abs(dw[1] - dp[1]) <= 1.5, (dw, dp))
if word_ran:
    check("F7 the sweep moved the sign-off to a LATER page (the page boundary was exercised)", len(signoff_pages) >= 2,
          signoff_pages)
    # the defect this fixes: the template's own anchoring (three empty lines above the signatory, in a row Word
    # may split) strands the seal on the previous page -- past its footer -- in at least one of the same layouts
    stranded, _place = [], FR._place_seal
    FR._place_seal = lambda tbl: False
    try:
        for shift in SHIFTS:
            wp, _w = word_pdf(FR.render_docx(variants["shift%d" % shift], str(tmp / ("old%d.docx" % shift))))
            if wp is None:
                continue
            go = geometry(str(wp), WORD_BM)
            if go["seals"] and go["pages"].get("auth") and (go["seals"][0]["page"] != go["pages"]["auth"][0]
                                                            or go["pages"]["auth"][0] != go["pages"].get("firm", (-1,))[0]
                                                            or not go["seals"][0]["bottom_ok"]):
                stranded.append(shift)
    finally:
        FR._place_seal = _place
    check("F7 regression proof: with the template's original anchoring Word separates the seal from the signatory "
          "lines (or prints it past the page's bottom margin) in at least one of these layouts -- the fixed renderer "
          "never does", bool(stranded), stranded)
    print("F7 original-anchor failing shifts:", stranded, "; corrected sign-off pages:", sorted(signoff_pages))


# ═════════════════════════════════════════════════════════════════════════════
print("\nG  the insurer safeguard")
check("G0 a shared brand is not legal identity: life insurers, agents and prefixed unrelated names never match",
      all(F.is_template_insurer(n) is False for n in (
          "Bajaj Life Insurance Limited", "Bajaj Allianz Life Insurance Company Limited",
          "Bajaj General Insurance Brokers Limited", "Not Bajaj General Insurance Limited")))
same_brand = F.insurer_check({"_party_candidates": json.dumps([
    {"party_role": "insurer", "legal_name": F.INSURER, "relationship": "case_record"},
    {"party_role": "insurer", "legal_name": "Bajaj General Assurance Limited",
     "relationship": "primary_schedule", "source_document": "Synthetic primary policy.txt"}])})
check("G0 a matching case insurer never masks a distinct primary-policy entity sharing only its brand",
      same_brand["status"] == "mismatch" and len(same_brand["readings"]) == 2, same_brand)
NOTE = F.insurer_check({"insurer": BF.INSURER}, {"insurer": {"source": "website_api"}})["conflicts"][0]
CID = ER.conflict_id(NOTE)


def conf(**kw):
    rec = {"conflict_id": CID, "readings": NOTE, "confirmed_value": F.INSURER, "basis": "WRITTEN_CONFIRMATION",
           "basis_note": "the insurer's written confirmation dated 01-11-2026 (synthetic)",
           "confirmed_by": "Q. Surveyor", "confirmed_at": "2026-11-03T10:00:00"}
    rec.update(kw)
    return json.dumps([rec])


bl = lambda **kw: F.insurer_release_blockers([NOTE], conf(**kw))
check("G1 no record: the insurer is unresolved", F.insurer_release_blockers([NOTE], "[]") != [])
check("G1 'acknowledged as unresolved' never confirms the insurer",
      bl(basis="ACKNOWLEDGED_UNRESOLVED", confirmed_value="") and "acknowledging" in bl(
          basis="ACKNOWLEDGED_UNRESOLVED")[0]["detail"])
check("G1 an affirmative basis confirming ANOTHER insurer never issues this format",
      bl(confirmed_value=BF.INSURER) != [] and "is not" in bl(confirmed_value=BF.INSURER)[0]["detail"])
check("G1 an affirmative confirmation without its documented evidence is not enough", bl(basis_note="") != [])
check("G1 an unattributed record, or one made against other readings, is not enough",
      bl(confirmed_by="") != [] and bl(readings=NOTE + " (older)") != [])
check("G1 the template's insurer confirmed on the original document sighted / a written confirmation / physical "
      "verification, documented and attributed: resolved",
      not bl() and not bl(basis="ORIGINAL_DOCUMENT_SIGHTED") and not bl(basis="PHYSICAL_VERIFICATION"))
check("G1 no insurer conflict, nothing to resolve", F.insurer_release_blockers([], "[]") == [])

# G2 the REAL path: the incremental case's policy is ANOTHER insurer's (the fixture's own)
REPORTS = Path(os.getenv("REPORTS_DIR") or "")
snaps = lambda sid: len(list(REPORTS.glob("report_%s_*.json" % sid))) if REPORTS.is_dir() else -1
_pf, gb = builder_open(sid_b)
gb.update(COMPLETE)
e0 = refused(sid_b, dict(gb))
ins = [c for c in ((e0.detail or {}).get("conflicts") or []) if c["note"].startswith(F.INSURER_CONFLICT_TAG)] if e0 else []
check("G2 no record: FINAL refused by the generic gate (the insurer conflict open)",
      e0 is not None and e0.detail.get("code") == "CONFLICT_CONFIRMATION_REQUIRED" and len(ins) == 1,
      getattr(e0, "detail", None))
if ins:
    note = ins[0]["note"]
    mk = lambda **kw: json.dumps([dict({"conflict_id": ins[0]["id"], "readings": note, "confirmed_value": F.INSURER,
                                        "basis": "WRITTEN_CONFIRMATION",
                                        "basis_note": "Bajaj General's written confirmation of the policy (synthetic)",
                                        "confirmed_by": "Q. Surveyor", "confirmed_at": "2026-11-03T10:00:00"}, **kw)])
    n_b = snaps(sid_b)
    e1 = refused(sid_b, dict(gb, _conflict_confirmations=mk(basis="ACKNOWLEDGED_UNRESOLVED", confirmed_value="")))
    check("G2 an acknowledgement passes the generic gate but this format's FINAL is refused (409 "
          "FSR_INSURER_UNRESOLVED) and nothing is written", e1 is not None and e1.status_code == 409
          and e1.detail.get("code") == "FSR_INSURER_UNRESOLVED" and snaps(sid_b) == n_b, getattr(e1, "detail", None))
    e2 = refused(sid_b, dict(gb, _conflict_confirmations=mk(confirmed_value=BF.INSURER)))
    check("G2 a written confirmation that the insurer IS the other insurer: refused (409 FSR_INSURER_UNRESOLVED)",
          e2 is not None and e2.detail.get("code") == "FSR_INSURER_UNRESOLVED", getattr(e2, "detail", None))
    forged = dict(gb, _fact_conflicts="", _party_candidates="[]", insurer=F.INSURER,
                  _conflict_confirmations=mk(basis="ACKNOWLEDGED_UNRESOLVED", confirmed_value=""))
    e3 = refused(sid_b, forged)
    check("G2 a Builder post that empties the conflicts / candidates and types the template's insurer never clears it",
          e3 is not None and e3.detail.get("code") in ("FSR_INSURER_UNRESOLVED", "CONFLICT_CONFIRMATION_REQUIRED"),
          getattr(e3, "detail", None))
    d_ack = gen(sid_b, dict(gb, _conflict_confirmations=mk(basis="ACKNOWLEDGED_UNRESOLVED", confirmed_value="")))
    rel = d_ack["report"].get("release") or {}
    check("G2 the draft with an acknowledgement: still a draft (stamped), the insurer an open FINAL blocker in its "
          "release record", rel.get("seal_applied") is True and rel.get("state") != "FINAL"
          and any(b.get("code") == "FSR_INSURER_UNRESOLVED" for b in rel.get("fsr_blockers") or [])
          and seals(d_ack["docx_path"]) == (1, True), rel.get("fsr_blockers"))
    g_ok = gen(sid_b, dict(gb, _conflict_confirmations=mk()), finalize=True)
    check("G2 the template's insurer confirmed in writing, documented and attributed: FINAL, sealed",
          (g_ok["report"].get("release") or {}).get("state") == "FINAL" and g_ok["report"]["release"].get("seal_applied")
          and seals(g_ok["docx_path"]) == (1, True))
check("G3 a policy of the template's own insurer needs no confirmation (E5 issued it FINAL)",
      (g_fin["report"].get("release") or {}).get("insurer_check", {}).get("status") == "consistent")

sid_unknown = BF.fresh_sid("encl_unknown_insurer")
g_unknown = BF.build_case(sid_unknown, insurer="General Insurance Company")
unknown_release = g_unknown["report"].get("release") or {}
check("G4 no insurer identity on record: draft remains possible (stamped, not FINAL), with an explicit identity blocker",
      unknown_release.get("seal_applied") is True and unknown_release.get("state") != "FINAL"
      and unknown_release.get("insurer_check", {}).get("status") == "unknown"
      and any(b["code"] == "FSR_INSURER_UNCONFIRMED" for b in unknown_release.get("fsr_blockers") or []),
      unknown_release.get("fsr_blockers"))
e_unknown = refused(sid_unknown, dict(g_unknown["handed"], **COMPLETE, insurer=F.INSURER,
                                      _party_candidates="[]", _fact_conflicts=""))
check("G4 typing the template insurer over missing SERVER identity cannot issue FINAL",
      e_unknown is not None and e_unknown.status_code == 409
      and e_unknown.detail.get("code") == "FSR_INSURER_UNRESOLVED"
      and any(b["code"] == "FSR_INSURER_UNCONFIRMED" for b in e_unknown.detail.get("fsr_blockers") or []),
      getattr(e_unknown, "detail", None))

print("\n%d checks, %d failed, %d skipped" % (CHECKS[0], len(FAILS), len(SKIPS)))
for f in FAILS:
    print("  FAILED:", f)
sys.exit(1 if FAILS else 0)
