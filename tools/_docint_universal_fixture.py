"""Synthetic, FICTIONAL document set for the universal Document Analyser suites (no real party, claim or value).

`build(dirpath)` writes the files and returns {name: path}. Every expected answer in the suites is written by hand
from the text below -- never copied from the parser's output.

  estimate.pdf        repair estimate EST-2026-118 (native PDF, item table: 3 rows)
  invoice.pdf         final repair invoice INV-7781 (native PDF, item table: 4 rows -- one extra, one changed qty)
  oem_report.docx     OEM inspection report (paragraphs + equipment table, serial number inside a paragraph)
  stock_register.xlsx stock register (opening / receipts / issues / closing, a total row, one formula)
  bank.csv            bank statement (date, narration, withdrawal, deposit, balance)
  fir.txt             police intimation (date of loss 14-02-2026)
  incident.txt        incident report (date of loss 15-02-2026 -- a deliberate contradiction with fir.txt)
  photo.png           a photograph (no text layer, no OCR cache: must be disclosed as not read)
"""
from __future__ import annotations

import os

ESTIMATE_ROWS = [("ACB-01", "Air circuit breaker 800A", "2", "Nos", "45000.00", "90000.00"),
                 ("CT-11", "Current transformer 800/5A", "3", "Nos", "6500.00", "19500.00"),
                 ("LAB-1", "Labour charges", "1", "Job", "12000.00", "12000.00")]
INVOICE_ROWS = [("ACB-01", "Air circuit breaker 800A", "2", "Nos", "45000.00", "90000.00"),
                ("CT-11", "Current transformer 800/5A", "4", "Nos", "6500.00", "26000.00"),
                ("LAB-1", "Labour charges", "1", "Job", "12000.00", "12000.00"),
                ("TRN-9", "Transportation to site", "1", "Trip", "3500.00", "3500.00")]


def _pdf(path, title, ref_label, ref, date, rows, total, extra=()):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(path, pagesize=A4)
    y = 800
    for line in (title, "Vendor: Zorvex Electricals Pvt. Ltd.", "Buyer: Fictional Solar Park LLP",
                 "%s: %s" % (ref_label, ref), "Date: %s" % date) + tuple(extra):
        c.drawString(50, y, line)
        y -= 18
    y -= 10
    head = ("Item Code", "Description", "Qty", "Unit", "Rate", "Amount")
    xs = (50, 120, 330, 370, 420, 490)
    for x, h in zip(xs, head):
        c.drawString(x, y, h)
    y -= 18
    for r in rows:
        for x, v in zip(xs, r):
            c.drawString(x, y, v)
        y -= 18
    y -= 6
    c.drawString(420, y, "Total")
    c.drawString(490, y, total)
    c.showPage()
    c.save()


def build(d: str) -> dict:
    os.makedirs(d, exist_ok=True)
    out = {}
    p = os.path.join(d, "estimate.pdf")
    _pdf(p, "REPAIR ESTIMATE", "Estimate No", "EST-2026-118", "03-03-2026", ESTIMATE_ROWS, "121500.00",
         extra=("Validity: 30 days. Transport at actuals, crane to be arranged by the insured.",))
    out["estimate.pdf"] = p
    p = os.path.join(d, "invoice.pdf")
    _pdf(p, "TAX INVOICE", "Invoice No", "INV-7781", "21-03-2026", INVOICE_ROWS, "131500.00",
         extra=("Special condition: goods to be transported in covered vehicle only.",))
    out["invoice.pdf"] = p

    from docx import Document
    doc = Document()
    doc.add_heading("OEM INSPECTION REPORT", 1)
    doc.add_paragraph("Report No: OEM-INSP-552   Date of inspection: 10-03-2026")
    doc.add_paragraph("The inverter bearing serial number INV-SN-88231-K was inspected at site. The IGBT module "
                      "was found burnt. Root cause: lightning surge entered through the DC side.")
    doc.add_paragraph("Recommendation: replace the IGBT stack; warranty does not cover surge damage.")
    t = doc.add_table(rows=3, cols=3)
    for i, row in enumerate((("Parameter", "Original", "Replacement"),
                             ("Rated power", "1250 kW", "1250 kW"),
                             ("DC input voltage", "1500 V", "1100 V"))):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    p = os.path.join(d, "oem_report.docx")
    doc.save(p)
    out["oem_report.docx"] = p

    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Stock"
    ws.append(["STOCK REGISTER - March 2026"])
    ws.append(["Date", "Item", "Unit", "Opening", "Receipts", "Issues", "Closing"])
    ws.append(["01-03-2026", "Cement bags", "Bags", 120, 80, 50, 150])
    ws.append(["01-03-2026", "Steel rods", "Kg", 500, 0, 120, 380])
    ws.append(["01-03-2026", "Paint drums", "Nos", 40, 10, 5, 46])     # 40+10-5 = 45: deliberate difference
    ws.append(["01-03-2026", "Cable reels", "Nos", 12, None, 2, 10])   # receipts blank: not checkable
    ws.append(["Total", None, None, 672, 90, 177, "=SUM(G3:G6)"])
    p = os.path.join(d, "stock_register.xlsx")
    wb.save(p)
    out["stock_register.xlsx"] = p

    p = os.path.join(d, "bank.csv")
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write("Date,Narration,Withdrawal,Deposit,Balance\n"
                "01-03-2026,Opening balance,,,250000.00\n"
                "05-03-2026,Payment to Zorvex Electricals,90000.00,,160000.00\n"
                "21-03-2026,Insurance advance received,,50000.00,210000.00\n")
    out["bank.csv"] = p
    p = os.path.join(d, "fir.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write("POLICE INTIMATION\nFIR No: 0147/2026\nPolice Station: Fictional Nagar\n"
                "Date of loss: 14-02-2026\nThe complainant reported that the inverter room was struck by lightning "
                "at about 23:40 hours.\n")
    out["fir.txt"] = p
    p = os.path.join(d, "incident.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write("INCIDENT REPORT\nSite: Fictional Solar Park\nDate of loss: 15-02-2026\nTime: 23:40\n"
                "Equipment affected: Central inverter serial INV-SN-88231-K\nReported by: Site engineer\n")
    out["incident.txt"] = p
    from PIL import Image
    p = os.path.join(d, "photo.png")
    Image.new("RGB", (64, 48), (120, 140, 160)).save(p)
    out["photo.png"] = p
    return out
