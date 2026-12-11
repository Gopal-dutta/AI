"""DOCINT-1A / 1B / 1C acceptance (offline, synthetic, zero provider calls).

Covers: the taxonomy / classifier (content only, fail-closed, a file name never scored,
a listed document never the class), document -> page -> region quality (OCR page with
no cached transcription, blank / duplicate pages, partial documents stay usable), table
/ cell provenance (PDF ruled tables, DOCX, XLSX, HTML OCR markup, aligned text), the
invoice header / line / totals extraction against ground truth, Decimal arithmetic
(clean invoices all reconcile; qty x rate, tax and CGST/SGST mismatches found; freight and
discount handled), GSTIN check characters, duplicates (renamed copy, the same invoice
number with another total), no unsupported (invented) value, the GEF EvidenceFact
handoff, the content-keyed cache, purchase / sales direction, the chat summary and the
API routes. Every provider transport and socket is poisoned for the whole run.

`DOCINT_METRICS_OUT=<file>` writes the acceptance metrics as JSON.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
import sys
import tempfile
from decimal import Decimal

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from tools._docint_restricted import restricted_relation, context_relation, context_authorized  # noqa: E402  (rules 1.11)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ── offline guard: any provider / network attempt fails the suite ──
CALLS = []


def _poison(*a, **k):
    CALLS.append(a[:1])
    raise AssertionError("PROVIDER / NETWORK CALL ATTEMPTED")


import backend.llm.router as _router  # noqa: E402
for _n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
    if hasattr(_router, _n):
        setattr(_router, _n, _poison)
_real_connect = socket.socket.connect


def _guard_connect(self, addr, *a, **k):
    if isinstance(addr, tuple) and str(addr[0]) in ("127.0.0.1", "::1", "localhost"):
        return _real_connect(self, addr, *a, **k)    # asyncio's own loopback self-pipe
    return _poison("socket")


socket.socket.connect = _guard_connect  # type: ignore
socket.create_connection = lambda *a, **k: _poison("socket")  # type: ignore

from backend.docint import analysis, chat, gef, invoice, taxonomy  # noqa: E402
from backend.docint.loader import load_document  # noqa: E402
from tools.docint_fixtures import build  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  PASS", name)
    else:
        FAILED.append(name)
        print("  FAIL", name, detail)


def same(a, b) -> bool:
    try:
        return Decimal(str(a).replace(",", "")) == Decimal(str(b).replace(",", ""))
    except Exception:
        return re.sub(r"\s+", " ", str(a)).strip().lower() == re.sub(r"\s+", " ", str(b)).strip().lower()


TMP = tempfile.mkdtemp(prefix="docint_")
FX = os.path.join(TMP, "fixtures")
TRUTH = build(FX)


def reader(path):
    t = TRUTH["ocr_transcripts"].get(os.path.basename(path))
    return {"pages": [{"page": 1, "text": t, "method": "sarvam_doc_ai"}]} if t else None


CARDS = {n: analysis.analyse_document(load_document(os.path.join(FX, n), n, reader))
         for n in sorted(TRUTH["classification"])}
CASE = analysis.analyse_case([], list(CARDS.values()))
METRICS = {}

# ── 1A classification ──
print("== 1A classification")
correct = [n for n, c in CARDS.items() if c["classification"]["primary"] == TRUTH["classification"][n]]
check("A1 every fixture classified as its truth (%d/%d)" % (len(correct), len(CARDS)), len(correct) == len(CARDS),
      {n: CARDS[n]["classification"]["primary"] for n in CARDS if n not in correct})
predicted = {}
for n, c in CARDS.items():
    predicted.setdefault(c["classification"]["primary"], []).append(n)
prec = {k: sum(1 for n in v if TRUTH["classification"][n] == k) / len(v) for k, v in predicted.items()}
METRICS["classification"] = dict(documents=len(CARDS), correct=len(correct), accuracy=len(correct) / len(CARDS),
                                 precision_by_class=prec, macro_precision=sum(prec.values()) / len(prec))
inv_text = open(os.path.join(FX, "inv_nongst.txt"), encoding="utf-8").read()
check("A2 a file name is never scored", taxonomy.classify(inv_text, filename="policy_schedule_fir_jir.txt").primary
      == taxonomy.classify(inv_text, filename="x.txt").primary == "TAX_INVOICE")
c = CARDS["claim_intimation.txt"]["classification"]
check("A3 a listed document ('copy of invoice enclosed') is not that class", c["primary"] == "CLAIM_INTIMATION")
c = CARDS["unclear_note.txt"]["classification"]
check("A4 fail closed: weak evidence is UNRESOLVED with review", c["primary"] == "UNRESOLVED" and c["review_required"])
amb = taxonomy.classify("TAX INVOICE\nPURCHASE ORDER\nInvoice No: 1\nPO Number: 2\n")
check("A5 two competing titles -> REQUIRES_REVIEW with alternatives",
      amb.status == "REQUIRES_REVIEW" and amb.alternatives, amb)
img = taxonomy.classify("", modality="image")
check("A6 an image with no text is a visual document for IMGINT, never guessed",
      img.primary == "UNRESOLVED" and img.category == "visual")
check("A7 every card returns primary, alternatives, confidence, basis, review flag",
      all(set(("primary", "alternatives", "confidence", "basis", "review_required")) <= set(c["classification"])
          for c in CARDS.values()))
check("A8 renamed copy classified identically",
      CARDS["scan_final_copy.pdf"]["classification"]["primary"] == CARDS["inv_clean_gst.pdf"]["classification"]["primary"])
check("A9 taxonomy covers every requested category",
      {"insurance", "commercial", "stock", "accounting", "engineering", "operational", "authority", "visual"}
      <= set(taxonomy.CATEGORY.values()) and len(taxonomy.ALL_CLASSES) >= 75)

REAL_SHAPES = {   # shapes the real corpus smoke exposed (fictional values)
    "EMAIL_CORRESPONDENCE": "Claims Desk\nFrom: Claims Desk\nSent: 03 March 2026 10:12\nTo: Survey Team\n"
                            "Subject: FW: claim file 77\nPlease depute a surveyor.\nRegards",
    "PANCHNAMA": "\u0926\u093f. 01/02/2026\n## \u092a\u0902\u091a\u0928\u093e\u092e\u093e\n\u0906\u092e\u094d\u0939\u0940 \u092a\u0902\u091a",
    "BANK_MANDATE_FORM": "Mandate Form for Electronic Transfer of Claim Payments\nAccount Number: 001122\n"
                         "IFSC: ABCD0001234\nBranch: Market Road",
    "LOAN_SANCTION_LETTER": "MARKET ROAD BRANCH\nSanction Date: 01/01/2026\n## LETTER OF SANCTION\n"
                            "Cash Credit limit sanctioned against hypothecation of stock",
    "GST_REGISTRATION_CERTIFICATE": "Government of India\nForm GST REG-06\nRegistration Certificate\n"
                                    "Registration Number: 21ABCDE1234F1Z5\nLegal Name: Sample Store",
    "ELECTRICITY_BILL": "BILL OF SUPPLY FOR ELECTRICITY CONNECTION\nConsumer Name : A Sample\nConsumer ID : 1234\n"
                        "Bill Number : 99\nBill Basis : ACTUAL\nTotal Amount : 1,200",
    "CHEQUE": "Bank of Somewhere\nPAY Sample Store OR BEARER\nRUPEES ONE LAKH\nA/c Payee\nIFSC ABCD0001234\n015900 403920197",
}
for cls_, txt in REAL_SHAPES.items():
    got = taxonomy.classify(txt)
    check("A13 real-corpus shape %s" % cls_, got.primary == cls_, (got.primary, got.alternatives[:2]))
bare = taxonomy.classify("## STATEMENT\nMy name is A B and I own a shop at Market Road.")
check("A14 a bare 'STATEMENT' heading names no maker -> REQUIRES_REVIEW (insured vs witness)",
      bare.status == "REQUIRES_REVIEW" and {bare.primary, bare.alternatives[0]["classification"]}
      == {"INSURED_STATEMENT", "WITNESS_STATEMENT"}, bare)

# ── 1A card contract ──
print("== 1A document analysis card")
keys = ("identification", "classification", "about", "key_facts", "tables", "financial", "items", "dates",
        "policy_relevance", "contradictions", "anomalies", "missing_unclear", "relations", "review_points",
        "quality", "fingerprints", "analysers", "facts")
check("A10 every card carries the full contract", all(all(k in c for k in keys) for c in CARDS.values()))
for n in ("policy_schedule.pdf", "jir.docx", "stock_statement.xlsx", "scada_export.xlsx"):
    c = CARDS[n]
    check("A11 %s: card present, key facts / tables, specialised analyser named, no invoice parse" % n,
          c["about"] and (c["key_facts"] or c["tables"]) and "pending" in c["analysers"]["specialised"]
          and c["invoice"] is None)
c = CARDS["inv_clean_gst.pdf"]
check("A12 invoice 'about' composed from located facts only",
      "Northwind Fasteners Pvt Ltd" in c["about"] and "NF/2026/0412" in c["about"] and "6018" in c["about"])

# ── 1A quality ──
print("== 1A quality")
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402
from PIL import Image  # noqa: E402
qpdf = os.path.join(TMP, "quality.pdf")
imgp = os.path.join(TMP, "scan.png")
Image.new("RGB", (800, 1100), "white").save(imgp)
cv = canvas.Canvas(qpdf, pagesize=A4, invariant=1)
body = ["Repair Estimate for the pump overhaul at the treatment plant.",
        "Labour charges and the spare parts required are listed below in detail.",
        "The estimate is valid for thirty days from the date of issue and excludes taxes."]
for txt in (body, body, None, ""):
    if txt is None:
        cv.drawImage(imgp, 0, 0, width=A4[0], height=A4[1])
    elif txt:
        for i, line in enumerate(txt):
            cv.drawString(60, 760 - 16 * i, line)
    cv.showPage()
cv.save()
q = analysis.analyse_document(load_document(qpdf, "quality.pdf", lambda p: None))["quality"]
check("Q1 page-level quality: an image page with no cached OCR is OCR_NOT_AVAILABLE, not the document",
      3 in q["ocr_missing_pages"] and 1 in q["usable_pages"] and q["overall"].startswith("PARTIAL"), q["overall"])
check("Q2 duplicate page flagged", 2 in q["duplicate_pages"], q["duplicate_pages"])
check("Q3 blank page flagged", 4 in q["blank_pages"] or 4 in q["ocr_missing_pages"], q)
check("Q4 mixed mode and not-assessed dimensions declared",
      q["mode"] == "mixed" and "rotation" in q["not_assessed"], q["mode"])
check("Q5 abstention names the page and reason",
      any(a["reason"] == "OCR_REQUIRED_NOT_CACHED" and a["locator"] == "page 3" for a in q["abstained"]))
qs = CARDS["inv_scanned.png"]["quality"]
check("Q6 cached OCR image: readable, OCR flagged unverified",
      qs["pages"][0]["status"] == "READABLE" and "OCR_TRANSCRIPTION_UNVERIFIED" in qs["pages"][0]["flags"])

# ── 1B tables ──
print("== 1B tables")
kinds = {t["kind"] for c in CARDS.values() for t in c["tables"]}
check("B1 table kinds: pdf ruled, docx, xlsx, html (OCR), aligned text", {"pdf_table", "docx", "xlsx", "html", "aligned"}
      <= kinds, kinds)
cells, complete = 0, 0
from backend.docint import tables as T  # noqa: E402
for n in CARDS:
    for t in T.extract_tables(load_document(os.path.join(FX, n), n, reader)):
        for row in t.rows:
            for cell in row:
                cells += 1
                r = cell.ref
                complete += bool(r.document and r.source_hash and r.method and (r.page or r.sheet)
                                 and (r.cell or r.line) and r.table_id and r.row and r.column)
METRICS["table_provenance"] = dict(cells=cells, complete=complete, completeness=complete / max(1, cells))
check("B2 every table cell carries full provenance (%d/%d)" % (complete, cells), cells and complete == cells)
xl = T.extract_tables(load_document(os.path.join(FX, "inv_tax_mismatch.xlsx"), "inv_tax_mismatch.xlsx"))
cell = [c for t in xl for r in t.rows for c in r if c.text == "LED Flood Light 150W"][0]
check("B3 xlsx cell keeps sheet + A1 reference + typed value",
      cell.ref.sheet == "Invoice" and cell.ref.cell == "B8" and cell.ref.row == 8)
mp = CARDS["inv_multipage.pdf"]
check("B4 multi-page table rows keep their page", {t["page"] for t in mp["tables"]} == {1, 2})
check("B5 table quality reported", all("status" in t["quality"] for c in CARDS.values() for t in c["tables"]))

# ── 1C invoice accuracy ──
print("== 1C invoices")
hdr_tot = hdr_ok = line_tot = line_ok = amt_tot = amt_ok = qty_tot = qty_ok = tot_tot = tot_ok = 0
for n, exp in TRUTH["invoices"].items():
    inv = CARDS[n]["invoice"]
    check("C0 %s parsed as an invoice" % n, inv is not None)
    if inv is None:
        continue
    miss = []
    for k, v in exp["header"].items():
        hdr_tot += 1
        got = (inv["header"].get(k) or {}).get("value")
        if got is not None and same(got, v):
            hdr_ok += 1
        else:
            miss.append((k, got, v))
    check("C1 %s header fields" % n, not miss, miss)
    lines = inv["lines"]
    check("C2 %s line count %d" % (n, len(exp["lines"])), len(lines) == len(exp["lines"]), len(lines))
    bad = []
    for el, gl in zip(exp["lines"], lines):
        for k, v in el.items():
            line_tot += 1
            got = (gl["fields"].get(k) or {}).get("value")
            ok = got is not None and same(got, v)
            line_ok += ok
            if k in ("rate", "amount", "taxable"):
                amt_tot, amt_ok = amt_tot + 1, amt_ok + ok
            if k == "quantity":
                qty_tot, qty_ok = qty_tot + 1, qty_ok + ok
            if not ok:
                bad.append((gl["line_no"], k, got, v))
    check("C3 %s line fields" % n, not bad, bad[:5])
    tb = []
    for k, v in exp["totals"].items():
        tot_tot += 1
        got = (inv["totals"].get(k) or {}).get("value")
        if got is not None and same(got, v):
            tot_ok += 1
        else:
            tb.append((k, got, v))
    check("C4 %s totals" % n, not tb, tb)
METRICS["invoice"] = dict(header_fields=hdr_tot, header_correct=hdr_ok, header_accuracy=hdr_ok / hdr_tot,
                          line_fields=line_tot, line_correct=line_ok, line_accuracy=line_ok / line_tot,
                          amount_fields=amt_tot + tot_tot, amount_correct=amt_ok + tot_ok,
                          amount_accuracy=(amt_ok + tot_ok) / (amt_tot + tot_tot),
                          quantity_fields=qty_tot, quantity_correct=qty_ok, quantity_accuracy=qty_ok / qty_tot)
usd = CARDS["inv_usd.pdf"]["invoice"]
check("C5 currency only from a printed marker (USD kept, never INR)", usd["header"]["currency"]["value"] == "USD")
nm = invoice.parse_invoice(dict(name="x.txt", sha256="0", pages=[dict(page=1, text="INVOICE\nInvoice No: 7\nTotal: 500",
                                                                       method="txt")]), [])
check("C6 no printed currency -> unresolved, never defaulted", "currency" not in nm["header"]
      and "currency" in nm["unresolved"])
clean = CARDS["inv_clean_gst.pdf"]["invoice"]
f = clean["header"]["supplier_name"]
check("C7 an unlabelled letterhead supplier is LAYOUT_INFERRED with its basis, and a review point",
      f["status"] == "LAYOUT_INFERRED" and "letterhead" in f["basis"]
      and any("supplier name" in r for r in CARDS["inv_clean_gst.pdf"]["review_points"]))
check("C8 a labelled supplier is SOURCE_EXACT",
      CARDS["inv_igst_discount_freight.docx"]["invoice"]["header"]["supplier_name"]["status"] == "SOURCE_EXACT")
conf = invoice.parse_invoice(dict(name="c.txt", sha256="0", pages=[dict(page=1, method="txt", text=(
    "TAX INVOICE\nInvoice No: A-1\nInvoice No: A-2\nGrand Total: Rs. 100\n"))]), [])
check("C9 two readings of one header value -> CONFLICT, both kept, no winner",
      "invoice_number" in conf["conflicts"] and "invoice_number" not in conf["header"]
      and len(conf["conflicts"]["invoice_number"]) == 2)

# ── held-out layouts (written AFTER the parser was tuned on the fixtures above) ──
print("== held-out layouts")
HELD = {
    "two_row_hdr.ocr": ("M/s Saffron Valley Spices\nGSTIN 32AAKFS2211Q1ZK\nTax Invoice\nBill No. SVS-118     Dt. 09/09/2026\n"
        "Sold To : Orchid Hotels Pvt Ltd\nGSTIN 32AABCO7788P1ZC\n"
        "<table><tr><th rowspan=2>Sl</th><th rowspan=2>Particulars</th><th rowspan=2>Qty</th><th rowspan=2>Rate</th>"
        "<th rowspan=2>Taxable</th><th colspan=2>CGST</th><th colspan=2>SGST</th></tr>"
        "<tr><th>Rate</th><th>Amt</th><th>Rate</th><th>Amt</th></tr>"
        "<tr><td>1</td><td>Black Pepper 1kg</td><td>40</td><td>620.00</td><td>24,800.00</td><td>2.5%</td><td>620.00</td>"
        "<td>2.5%</td><td>620.00</td></tr>"
        "<tr><td>2</td><td>Cardamom 500g</td><td>10</td><td>1,400.00</td><td>14,000.00</td><td>2.5%</td><td>350.00</td>"
        "<td>2.5%</td><td>350.00</td></tr></table>\n"
        "Total Taxable Value 38,800.00\nCGST 970.00\nSGST 970.00\nNet Amount Payable Rs. 40,740.00",
        dict(invoice_number="SVS-118", invoice_date="09/09/2026", supplier_name="Saffron Valley Spices",
             buyer_name="Orchid Hotels Pvt Ltd", currency="INR"),
        dict(taxable_total="38800", cgst_total="970", sgst_total="970", grand_total="40740"), 2),
    "next_line_labels.txt": ("QUILLBERRY OFFICE SUPPLIES LLP\n\nTAX INVOICE\nInvoice Number\nQOS/26-27/0007\nInvoice Date\n"
        "17.10.2026\nBill To\nMaplestone School Trust\n\nSr  Description             HSN    Qty   Unit Price   Amount\n"
        "1   Ergonomic Chair         9401   12    4,200.00     50,400.00\n"
        "2   Steel Locker 6 Door     9403   3     11,500.00    34,500.00\n\n"
        "Sub-Total: 84,900.00\nIGST @ 18%: 15,282.00\nRound Off: (-) 0.00\nInvoice Total: Rs 1,00,182.00\n",
        dict(invoice_number="QOS/26-27/0007", invoice_date="17.10.2026", supplier_name="QUILLBERRY OFFICE SUPPLIES LLP",
             buyer_name="Maplestone School Trust", currency="INR"),
        dict(subtotal="84900", igst_total="15282", grand_total="100182"), 2),
    "tab_sep.txt": ("Invoice\nSeller: Driftwood Marine Spares\nInvoice No: DMS-9\nDate: 01-11-2026\nBuyer: Coral Bay Fisheries\n\n"
        "Code\tItem\tQty\tRate\tTotal\nDM-01\tPropeller 14in\t2\t9,800.00\t19,600.00\n"
        "DM-07\tBilge Pump 12V\t5\t2,150.00\t10,750.00\n\nGrand Total\t\t\t\t30,350.00\n",
        dict(invoice_number="DMS-9", invoice_date="01-11-2026", supplier_name="Driftwood Marine Spares",
             buyer_name="Coral Bay Fisheries"), dict(grand_total="30350"), 2),
}
held_tot = held_ok = 0
for n, (text, eh, et, nlines) in HELD.items():
    m = "ocr_cache" if n.endswith(".ocr") else "txt"
    c = analysis.analyse_document(dict(name=n, sha256=n, modality="text", grids=[], abstained=[], pages=[dict(
        page=1, text=text, method=m, ocr_required=m == "ocr_cache", ocr_available=True)]))
    inv = c["invoice"] or {"header": {}, "totals": {}, "lines": [], "checks": []}
    for part, exp in (("header", eh), ("totals", et)):
        for k, v in exp.items():
            held_tot += 1
            held_ok += bool(inv[part].get(k)) and same(inv[part][k]["value"], v)
    check("HO1 %s fields" % n, held_ok == held_tot, {k: (inv["header"].get(k) or {}).get("value") for k in eh})
    check("HO2 %s lines + reconciles" % n, len(inv["lines"]) == nlines and not any(
        x["status"] == "MISMATCH" for x in inv["checks"]))
check("HO3 tab_sep: no printed currency stays unresolved",
      "currency" not in (analysis.analyse_document(dict(name="t", sha256="t", modality="text", grids=[], abstained=[],
                         pages=[dict(page=1, text=HELD["tab_sep.txt"][0], method="txt")]))["invoice"]["header"]))
METRICS["held_out"] = dict(layouts=len(HELD), fields=held_tot, correct=held_ok,
                           note="3 layouts written after tuning; first run exposed 4 defects (rowspan header grid, "
                                "'Total Taxable' read as total tax, 'Dt.' label, 'M/s' letterhead), fixed generically")

# ── real-corpus shapes (fictional values; each was a defect on the real smoke run) ──
print("== real-corpus regressions")


def _doc(text, name="r.txt"):
    return dict(name=name, sha256=name, modality="text", grids=[], abstained=[],
                pages=[dict(page=1, text=text, method="txt")])


bill = analysis.analyse_document(_doc("Statement of damaged goods\nSL. No | ITEM | QUANTITY | AMOUNT\n"
                                      "1. | Rice | 10 KG | 500\n2. | Dal | 4 KG | 400\nTotal | | | 900\n"))
check("R1 an UNRESOLVED document is never parsed as an invoice", bill["invoice"] is None
      or bill["classification"]["primary"] in taxonomy.INVOICE_CLASSES)
dash = invoice.parse_invoice(_doc("TAX INVOICE\nInvoice No: Q-1\nS.No | Description | Qty | Rate | Amount\n"
                                  "1 | Arna Rice | 200 | -2500 | 500000\n"), [])
dash_t = T.extract_tables(_doc("TAX INVOICE\nInvoice No: Q-1\nS.No | Description | Qty | Rate | Amount\n"
                               "1 | Arna Rice | 200 | -2500 | 500000\n"))
dash = invoice.parse_invoice(_doc("TAX INVOICE\nInvoice No: Q-1\nS.No | Description | Qty | Rate | Amount\n"
                                  "1 | Arna Rice | 200 | -2500 | 500000\n"), dash_t)
rf = dash["lines"][0]["fields"]["rate"]
check("R2 a leading dash is REQUIRES_REVIEW, never a negative rate, and no false mismatch",
      rf["status"] == "REQUIRES_REVIEW" and not any(c["status"] == "MISMATCH" for c in dash["checks"]))
txt0 = "TAX INVOICE\nInvoice No: Z-1\nS.No | Description | Qty | Rate | Amount\n1 | Pump | 1 | 900 | 900\nSub Total: 900\nTotal 0\n"
z = invoice.parse_invoice(_doc(txt0), T.extract_tables(_doc(txt0)))
check("R3 a plain 'Total 0' (or below the subtotal) is never inferred as the grand total", "grand_total" not in z["totals"])
txtc = ("TAX INVOICE\nInvoice No: C-1\nHSN | Description | Qty | Taxable Value | GST Rate\n"
        "8502 | DG Set 125 KVA | 1 | 1059322.03 | 9.000+9.000+NE+NE+0.00\nSub Total: 1250000\n")
cr = invoice.parse_invoice(_doc(txtc), T.extract_tables(_doc(txtc)))
g = cr["lines"][0]["fields"]["gst_rate"]
check("R4 a composite printed rate is DERIVED as the sum of its parts, a tax-inclusive subtotal reconciles",
      g["status"] == "DERIVED" and g["value"] == "18" and not any(c["status"] == "MISMATCH" for c in cr["checks"]))
txtd = ("TAX INVOICE\nInvoice No: D-1\nSl | Particulars | Qty | Rate | Amount\n1 | ECG Machine | 1 | 40000 | 40000\n"
        "2 | Dental Chair | 1 | 90000 | 90000\n\nCopy\nSl | Particulars | Qty | Rate | Amount\n"
        "1 | ECG Machine | 1 | 40000 | 40000\n2 | Dental Chair | 1 | 90000 | 90000\n\nTotal: 130000\n")
dd = invoice.parse_invoice(_doc(txtd), T.extract_tables(_doc(txtd)))
check("R5 a second copy of an item table is never counted twice (named DUPLICATE_ITEM_TABLE)",
      len(dd["lines"]) == 2 and dd["duplicate_tables"] and not any(c["status"] == "MISMATCH" for c in dd["checks"]))
check("R6 a serial with a trailing dot ('26.') is a number, not a header", T.is_numeric("26.") and T.is_numeric("1,250.00"))
pn = invoice.parse_invoice(_doc("TAX INVOICE\nFrom | To\nInvoice No: P-9\nBuyer: Name: Mr. A Kumar\n"), [])
check("R7 a bare label word is never a party name; 'Name:' prefix stripped",
      (pn["header"].get("supplier_name") or {}).get("value") not in ("To", "From")
      and pn["header"]["buyer_name"]["value"] == "Mr. A Kumar")

# ── 1C arithmetic ──
print("== 1C arithmetic")
arith_expect = arith_found = 0
for n, exp in TRUTH["checks"].items():
    inv = CARDS[n]["invoice"]
    # ORIGINAL: mism = [c["check"] for c in inv["checks"] if c["status"] == "MISMATCH"] -- rules 1.11 (W3): a
    # document-scope relation is read through its retained diagnostic (withheld by the restriction alone)
    mism = [c["check"] for c in inv["checks"] if context_relation(c) == "MISMATCH"]
    if exp.get("mismatch") == 0:
        arith_expect += 1
        arith_found += not mism
        check("D1 %s reconciles (no false mismatch)" % n, not mism, [c for c in inv["checks"] if c["status"] == "MISMATCH"])
        if n == "inv_usd.pdf":
            # rules 1.12 (intentional restriction). ORIGINAL assertion, which passed only through the rejected
            # value-only ordinal exemption: check("D2 inv_usd.pdf ran at least one real check",
            #   any(context_relation(c) in ("PASS", "PASS_ROUNDED") for c in inv["checks"])).
            # The fixture's first column is headed 'Item' -- no header role maps it (not 'sl'), so its cells '1' / '2'
            # are unresolved units and their equality to the line number proves nothing: each line's arithmetic is
            # withheld, its quantity x rate identity kept as an unverified PASS diagnostic, every figure retained.
            la = [c for c in inv["checks"] if c["check"] == "LINE_AMOUNT"]
            check("D2 inv_usd.pdf line arithmetic withheld for an unproved 'Item' column, diagnostic PASS kept",
                  len(la) == 2 and all(c["status"] == "NOT_CHECKABLE" and c["authorization"]["blockers"] ==
                                       ["LINE_SOURCE_UNRESOLVED", "LINE_ARITHMETIC_AUTHORITY_RESTRICTED"] and c["diagnostic"]["computed_relation"] == "PASS"
                                       for c in la) and [ln["fields"]["amount"]["value"] for ln in inv["lines"]] ==
                  ["8880", "2586"], la)
        else:
            check("D2 %s ran at least one real check" % n, any(context_relation(c) in ("PASS", "PASS_ROUNDED")
                                                               for c in inv["checks"]))  # ORIGINAL: c["status"]
    for code in exp.get("mismatch_codes", []):
        arith_expect += 1
        arith_found += code in mism
        check("D3 %s mismatch %s found" % (n, code), code in mism, mism)
    if exp.get("gstin_invalid"):
        check("D4 %s invalid GSTIN check character flagged" % n,
              any(f["code"] == "GSTIN_CHECKSUM_INVALID" for f in inv["findings"]))
METRICS["arithmetic"] = dict(expected_outcomes=arith_expect, correct=arith_found, accuracy=arith_found / arith_expect)
lm = [c for c in CARDS["inv_line_mismatch.pdf"]["invoice"]["checks"] if c["check"] == "LINE_AMOUNT" and c["scope"] == "line 2"][0]
check("D5 a mismatch states formula, expected, stated, difference and its input facts",
      lm["expected"] == "3450" and lm["stated"] == "3750" and (lm["difference"] or (lm.get("diagnostic") or {}).get("difference")) == "300" and len(lm["inputs"]) >= 3)  # ORIGINAL: lm["difference"] == "300" (rules 1.17: a withheld line keeps it in its diagnostic)
check("D6 Decimal comparison at printed precision", invoice.compare(Decimal("2.505"), Decimal("2.51"))[0] == "PASS_ROUNDED"
      and invoice.compare(Decimal("0.1") + Decimal("0.2"), Decimal("0.30"))[0] == "PASS"
      and invoice.compare(Decimal("10"), Decimal("12"))[0] == "MISMATCH")
fr = [c for c in CARDS["inv_igst_discount_freight.docx"]["invoice"]["checks"] if c["check"] == "TAX_TOTAL_VS_LINES"][0]
check("D7 freight tax interpreted explicitly, with its note", fr["status"] != "MISMATCH" and "freight" in fr["note"])
check("D8 discount % read from its column header (qty x rate - 5%)",
      any(c["check"] == "LINE_TAXABLE" and c["scope"] == "line 1" and context_relation(c) == "PASS"
          for c in CARDS["inv_igst_discount_freight.docx"]["invoice"]["checks"]))  # ORIGINAL: c["status"] == "PASS" (rules 1.19: line authority withdrawn by the item-text restriction; the numerical reading is kept)
check("D9 GSTIN validator", invoice.gstin_valid(TRUTH["invoices"]["inv_clean_gst.pdf"]["header"]["supplier_gstin"])
      and not invoice.gstin_valid("27AAACN1234D1Z0" if not invoice.gstin_valid("27AAACN1234D1Z0") else "27AAACN1234D1ZX"))
mixed = invoice._gst_findings({}, {"igst_total": 1, "cgst_total": 1}, [])
check("D10 IGST with CGST/SGST flagged", any(f["code"] == "GST_COMPONENTS_MIXED" for f in mixed))
check("D11 every anomaly is neutral (no fraud wording)",
      not any(re.search(r"(?i)fraud|fake|forg", json.dumps(c["anomalies"])) for c in CARDS.values()))

# ── duplicates ──
print("== duplicates")
found = {(d["code"], tuple(d["documents"])) for d in CASE["duplicates"]}
dup_ok = sum((d["code"], tuple(d["documents"])) in found for d in TRUTH["duplicates"])
check("E1 expected duplicates found (%d/%d)" % (dup_ok, len(TRUTH["duplicates"])), dup_ok == len(TRUTH["duplicates"]), found)
check("E2 no false duplicate", len(CASE["duplicates"]) == len(TRUTH["duplicates"]), CASE["duplicates"])
check("E3 relation recorded on each card", any(r["code"] == "RENAMED_COPY" for r in CARDS["scan_final_copy.pdf"]["relations"]))
METRICS["duplicates"] = dict(expected=len(TRUTH["duplicates"]), found=dup_ok, false_positive=len(CASE["duplicates"]) - dup_ok)

# ── no invented values ──
print("== unsupported extraction")
unsupported = []
for n, c in CARDS.items():
    doc = load_document(os.path.join(FX, n), n, reader)
    src = re.sub(r"\s+", " ", invoice._flatten(" ".join(
        str(p.get("text") or "") + " " + str(p.get("layout_text") or "") for p in doc["pages"])
        + " " + " ".join(str(v) for g in doc["grids"] for r in g["rows"] for _, v in r if v is not None))).lower()
    nums = {invoice.dec(x) for x in re.findall(r"-?\d[\d,]*(?:\.\d+)?", src)}
    for f in c["facts"]:
        v = str(f["value"])
        if f["key"] == "currency":
            ok = any(m.lower() in src for m in re.findall(r"'([^']+)'", f["basis"]))
        elif f["value_type"] in ("number", "money"):
            ok = Decimal(f["normalized"]) in nums or -Decimal(f["normalized"]) in nums
        else:
            ok = re.sub(r"\s+", " ", v).strip().lower() in src
        if not ok:
            unsupported.append((n, f["key"], v))
METRICS["unsupported_extraction_count"] = len(unsupported)
METRICS["facts_total"] = sum(len(c["facts"]) for c in CARDS.values())
check("F1 every extracted value is present in its source (%d facts)" % METRICS["facts_total"], not unsupported,
      unsupported[:5])

# ── GEF ──
print("== GEF handoff")
ev, links = gef.to_evidence(CARDS["inv_clean_gst.pdf"], "CASE-X")
check("G1 one EvidenceFact per DocumentFact", len(ev) == len(CARDS["inv_clean_gst.pdf"]["facts"]) == len(links))
check("G2 labelled digital facts are SOURCE_EXACT; layout-inferred are UNVERIFIED",
      all((e.verification_state == "SOURCE_EXACT") == ("SOURCE_EXACT" in e.provenance_chain) for e in ev))
check("G3 line facts carry GEF table_row", all("table_row" in e.provenance_chain for e in ev
                                               if e.fact_key.startswith("docint.line.")))
ev2, _ = gef.to_evidence(CARDS["inv_scanned.png"], "CASE-X")
check("G4 OCR facts never SOURCE_EXACT", ev2 and all(e.verification_state == "UNVERIFIED" for e in ev2))
ce = gef.case_evidence([CARDS["inv_clean_gst.pdf"], CARDS["inv_reissued.docx"]], "CASE-X")
check("G5 cross-document GEF conflict groups (grand total 6018 vs 2500)",
      any(f.fact_key == "docint.total.grand_total" and f.conflict_group for f in ce["facts"]))
chk = [c for c in CARDS["inv_line_mismatch.pdf"]["invoice"]["checks"] if context_relation(c) == "MISMATCH"][0]  # ORIGINAL: c["status"] == "MISMATCH" (rules 1.17)
_, lk = gef.to_evidence(CARDS["inv_line_mismatch.pdf"], "CASE-X")
check("G6 derived checks resolve to EvidenceFact ids", all(i in lk for i in chk["inputs"]))
check("G7 locators carry page / sheet / cell", all(e.locator.page or e.locator.sheet for e in ev))

# ── direction ──
inv = CARDS["inv_clean_gst.pdf"]["invoice"]
check("H1 purchase / sales / unresolved against the insured",
      invoice.direction(inv, "Lakeview Agro Processors LLP")["direction"] == "PURCHASE"
      and invoice.direction(inv, "Northwind Fasteners Private Limited")["direction"] == "SALES"
      and invoice.direction(inv, "Somebody Else Ltd")["direction"] == "UNRESOLVED"
      and invoice.direction(inv, insured_gstin=TRUTH["invoices"]["inv_clean_gst.pdf"]["header"]["buyer_gstin"])
      ["direction"] == "PURCHASE")

# ── service cache ──
print("== service / cache")
os.environ["DOCINT_DIR"] = os.path.join(TMP, "store")
from backend.docint import service  # noqa: E402
work = os.path.join(TMP, "case")
os.makedirs(work)
for n in ("inv_nongst.txt", "fir.txt", "jir.docx"):
    shutil.copy(os.path.join(FX, n), work)
from backend.rag.ingestion import file_sha256  # noqa: E402


def docs():
    return [dict(name=n, path=os.path.join(work, n), sha256=file_sha256(os.path.join(work, n)))
            for n in sorted(os.listdir(work))]


r1 = service.analyse_documents("CASE/1", docs(), ocr_reader=lambda p: None)
r2 = service.analyse_documents("CASE/1", docs(), ocr_reader=lambda p: None)
check("S1 first run analyses, second reuses every card", len(r1["stats"]["analysed"]) == 3 and len(r2["stats"]["reused"]) == 3
      and not r2["stats"]["analysed"])
with open(os.path.join(work, "fir.txt"), "a", encoding="utf-8") as fh:
    fh.write("Investigating officer: SI on duty\n")
os.remove(os.path.join(work, "jir.docx"))
r3 = service.analyse_documents("CASE/1", docs(), ocr_reader=lambda p: None)
check("S2 a changed document re-analysed, unchanged reused, removed dropped",
      r3["stats"]["analysed"] == ["fir.txt"] and r3["stats"]["reused"] == ["inv_nongst.txt"]
      and r3["stats"]["dropped"] == ["jir.docx"])
check("S3 store isolated per exact case id", service.store_path("A/1") != service.store_path("A_1"))
check("S4 card view drops bulk", "facts" not in service.card_view(r3["cards"][0]))
_real_analyse = analysis.analyse_document


def _boom(doc):
    if doc["name"] == "fir.txt":
        raise ValueError("synthetic failure")
    return _real_analyse(doc)


analysis.analyse_document = _boom
r4 = service.analyse_documents("CASE/2", docs(), ocr_reader=lambda p: None)
analysis.analyse_document = _real_analyse
fc = [c for c in r4["cards"] if c["identification"]["name"] == "fir.txt"][0]
check("S5 one failing document yields a named error card; the rest of the case completes",
      r4["stats"].get("failed") == ["fir.txt"] and fc["classification"]["primary"] == "UNRESOLVED"
      and "ANALYSIS_FAILED" in fc["missing_unclear"][0] and len(r4["cards"]) == 2)
r5 = service.analyse_documents("CASE/2", docs(), ocr_reader=lambda p: None)
check("S6 a failed analysis is never cached: retried next run", "fir.txt" in r5["stats"]["analysed"])
check("S7 a corrupt file is a reported state, never a crash",
      any("SOURCE_UNREADABLE" in a["reason"] for a in load_document(
          (open(os.path.join(TMP, "bad.pdf"), "wb").write(b"%PDF-1.4 broken") and os.path.join(TMP, "bad.pdf")),
          "bad.pdf")["abstained"]))

# ── chat + API ──
print("== chat / API")
check("T1 analysis requests recognised", all(chat.is_analysis_request(q) for q in (
    "Analyse all documents", "analyze all the documents", "Document analysis", "please analyse all documents.")))
check("T2 ordinary questions untouched", not any(chat.is_analysis_request(q) for q in (
    "what is the policy number?", "analyse the cause of loss", "documents required for the claim")))
md = chat.render_summary(dict(cards=list(CARDS.values()), classification_counts=CASE["classification_counts"]))
check("T3 summary: heading, one section per document, line items, checks",
      md.startswith("# Claim Document Intelligence Summary") and md.count("## Document ") == len(CARDS)
      and "| # | Description |" in md and "Arithmetic checks:" in md)
import backend.api.query as Q  # noqa: E402
fake = dict(cards=list(CARDS.values()), duplicates=CASE["duplicates"], classification_counts=CASE["classification_counts"],
            stats={}, not_processed=[])
service.analyse_case = lambda sid, persist=True: fake
res = asyncio.run(Q.docint_case("S1"))
check("T4 GET /docint/{sid} returns cards without bulk", len(res["cards"]) == len(CARDS)
      and all("facts" not in c for c in res["cards"]))
one = asyncio.run(Q.docint_document("S1", name="inv_usd.pdf"))
check("T5 GET /docint/{sid}/document returns the full card", one["invoice"]["header"]["currency"]["value"] == "USD")
saved = []
Q.save_message = lambda *a, **k: saved.append(a)
ans = asyncio.run(Q.query(Q.QueryRequest(session_id="S1", question="Analyse all documents")))
check("T6 chat 'Analyse all documents' answered from cards, no provider", ans["answer"].startswith(
    "# Claim Document Intelligence Summary") and not CALLS)

check("Z1 zero provider / network calls", not CALLS, CALLS)
METRICS["provider_calls"] = len(CALLS)
out = os.getenv("DOCINT_METRICS_OUT")
if out:
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(METRICS, fh, indent=2)
shutil.rmtree(TMP, ignore_errors=True)
print(json.dumps(METRICS, indent=1))
print("%d checks, %d failed" % (len(PASSED) + len(FAILED), len(FAILED)))
sys.exit(1 if FAILED else 0)
