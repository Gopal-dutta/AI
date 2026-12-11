"""Synthetic, UNRELATED DOCINT fixtures + ground truth (no real claimant, insurer,
supplier or layout). `build(out_dir) -> truth` writes every fixture and returns the
expected classification / invoice values / arithmetic outcomes / duplicates.

Fixture `inv_scanned.png` is an image whose transcription a real run would need a
provider for: its OCR is supplied as a RECORDED transcription through the loader's
`ocr_reader` (truth['ocr_transcripts']) -- marked provider_required, never sent.
"""
from __future__ import annotations

import os
import shutil
from typing import Any, Dict

SUP_A = "Northwind Fasteners Pvt Ltd"
GST_A = "27AAACN1234D1Z5"     # check character recomputed below
BUY_A = "Lakeview Agro Processors LLP"
GST_B = "27AAFFL5678K1Z2"
SUP_C = "Copperline Cable Works"
GST_C = "24AABCC4321M1Z8"


def _fix_gstin(g: str) -> str:
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    total = 0
    for i, ch in enumerate(g[:14]):
        v = chars.index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    return g[:14] + chars[(36 - total % 36) % 36]


GST_A, GST_B, GST_C = _fix_gstin(GST_A), _fix_gstin(GST_B), _fix_gstin(GST_C)
GST_BAD = GST_C[:14] + ("A" if GST_C[14] != "A" else "B")


def _pdf(path, pages):
    """pages: [[flowable spec]] -- ('p', text) paragraph, ('t', rows) ruled table."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    st = getSampleStyleSheet()["Normal"]
    story = []
    for i, page in enumerate(pages):
        if i:
            story.append(PageBreak())
        for kind, val in page:
            if kind == "p":
                story.append(Paragraph(val, st))
            else:
                t = Table(val, repeatRows=0)
                t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                                       ("FONTSIZE", (0, 0), (-1, -1), 8)]))
                story.append(t)
            story.append(Spacer(1, 4))
    SimpleDocTemplate(path, pagesize=A4, invariant=1).build(story)


def _docx(path, paras_before, rows, paras_after):
    from docx import Document
    d = Document()
    for p in paras_before:
        d.add_paragraph(p)
    if rows:
        t = d.add_table(rows=len(rows), cols=len(rows[0]))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                t.cell(r, c).text = str(v)
    for p in paras_after:
        d.add_paragraph(p)
    d.core_properties.created = __import__("datetime").datetime(2026, 1, 1)
    d.save(path)


def _xlsx(path, sheets):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    wb.save(path)


def build(out: str) -> Dict[str, Any]:
    os.makedirs(out, exist_ok=True)
    truth: Dict[str, Any] = dict(classification={}, invoices={}, checks={}, duplicates=[], ocr_transcripts={},
                                 provider_required=["inv_scanned.png"])

    # 1. clean digital GST invoice, intra-state, unlabelled letterhead supplier
    _pdf(os.path.join(out, "inv_clean_gst.pdf"), [[
        ("p", SUP_A), ("p", "Plot 14, MIDC Industrial Area, Pune 411019"), ("p", "GSTIN: " + GST_A),
        ("p", "TAX INVOICE"), ("p", "Invoice No: NF/2026/0412"), ("p", "Invoice Date: 14-03-2026"),
        ("p", "Place of Supply: 27-Maharashtra"),
        ("p", "Bill To: " + BUY_A), ("p", "Survey 88, Nashik Road, Nashik"), ("p", "GSTIN: " + GST_B),
        ("t", [["S.No", "Description of Goods", "HSN", "Qty", "Rate", "Taxable Value", "CGST %", "CGST Amt",
                "SGST %", "SGST Amt", "Total"],
               ["1", "Hex Bolt M12 x 50", "7318", "200", "12.50", "2,500.00", "9", "225.00", "9", "225.00", "2,950.00"],
               ["2", "Spring Washer M12", "7318", "400", "1.75", "700.00", "9", "63.00", "9", "63.00", "826.00"],
               ["3", "Anchor Fastener 16mm", "7318", "50", "38.00", "1,900.00", "9", "171.00", "9", "171.00",
                "2,242.00"]]),
        ("p", "Taxable Value: 5,100.00"), ("p", "CGST: 459.00"), ("p", "SGST: 459.00"),
        ("p", "Round Off: 0.00"), ("p", "Grand Total: Rs. 6,018.00"),
        ("p", "Rupees Six Thousand Eighteen Only")]])
    truth["classification"]["inv_clean_gst.pdf"] = "TAX_INVOICE"
    truth["invoices"]["inv_clean_gst.pdf"] = dict(
        header=dict(invoice_number="NF/2026/0412", invoice_date="14-03-2026", supplier_name=SUP_A,
                    supplier_gstin=GST_A, buyer_name=BUY_A, buyer_gstin=GST_B, currency="INR",
                    place_of_supply="27-Maharashtra"),
        lines=[dict(description="Hex Bolt M12 x 50", quantity="200", rate="12.5", taxable="2500"),
               dict(description="Spring Washer M12", quantity="400", rate="1.75", taxable="700"),
               dict(description="Anchor Fastener 16mm", quantity="50", rate="38", taxable="1900")],
        totals=dict(taxable_total="5100", cgst_total="459", sgst_total="459", grand_total="6018"))
    truth["checks"]["inv_clean_gst.pdf"] = dict(mismatch=0)

    # 2. DOCX, inter-state IGST, discount % and freight, labelled seller / buyer
    _docx(os.path.join(out, "inv_igst_discount_freight.docx"),
          ["TAX INVOICE", "Seller: " + SUP_C, "GSTIN: " + GST_C, "State: Gujarat",
           "Buyer: " + BUY_A, "GSTIN: " + GST_B, "Invoice No. CCW-7781", "Invoice Date: 02/02/2026",
           "Place of Supply: Maharashtra (27)"],
          [["Sl", "Item Description", "HSN/SAC", "Quantity", "Unit", "Rate", "Disc %", "Taxable Value", "IGST %",
            "IGST Amount", "Amount"],
           ["1", "XLPE Armoured Cable 3C x 95 sqmm", "8544", "120", "Mtr", "850.00", "5", "96,900.00", "18",
            "17,442.00", "1,14,342.00"],
           ["2", "Cable Lug 95 sqmm", "8536", "60", "Nos", "45.00", "0", "2,700.00", "18", "486.00", "3,186.00"]],
          ["Taxable Value: 99,600.00", "Freight: 1,500.00", "IGST: 18,198.00", "Round Off: 0.00",
           "Grand Total: INR 1,19,298.00"])
    truth["classification"]["inv_igst_discount_freight.docx"] = "TAX_INVOICE"
    truth["invoices"]["inv_igst_discount_freight.docx"] = dict(
        header=dict(invoice_number="CCW-7781", invoice_date="02/02/2026", supplier_name=SUP_C, supplier_gstin=GST_C,
                    buyer_name=BUY_A, buyer_gstin=GST_B, currency="INR"),
        lines=[dict(description="XLPE Armoured Cable 3C x 95 sqmm", quantity="120", rate="850", taxable="96900"),
               dict(description="Cable Lug 95 sqmm", quantity="60", rate="45", taxable="2700")],
        totals=dict(taxable_total="99600", freight="1500", igst_total="18198", grand_total="119298"))
    truth["checks"]["inv_igst_discount_freight.docx"] = dict(mismatch=0)

    # 3. non-GST plain-text invoice, whitespace-aligned columns
    with open(os.path.join(out, "inv_nongst.txt"), "w", encoding="utf-8") as f:
        f.write("Harbourside Stationery Mart\nMarket Road, Kochi\n\nINVOICE\n"
                "Bill No: 3391\nDate: 05-01-2026\nCustomer: Riverbend Clinic\n\n"
                "Item                     Qty     Rate      Amount\n"
                "A4 Copier Paper Ream      10    240.00    2400.00\n"
                "Box File                  25     55.00    1375.00\n"
                "Whiteboard Marker Set      4    160.00     640.00\n\n"
                "Total: Rs. 4415.00\n")
    truth["classification"]["inv_nongst.txt"] = "TAX_INVOICE"
    truth["invoices"]["inv_nongst.txt"] = dict(
        header=dict(invoice_number="3391", invoice_date="05-01-2026", supplier_name="Harbourside Stationery Mart",
                    buyer_name="Riverbend Clinic", currency="INR"),
        lines=[dict(description="A4 Copier Paper Ream", quantity="10", rate="240", amount="2400"),
               dict(description="Box File", quantity="25", rate="55", amount="1375"),
               dict(description="Whiteboard Marker Set", quantity="4", rate="160", amount="640")],
        totals=dict(grand_total="4415"))
    truth["checks"]["inv_nongst.txt"] = dict(mismatch=0)

    # 4. multi-page invoice (header repeated on page 2), totals on page 2
    rows1 = [["S.No", "Description", "Qty", "Rate", "Amount"]]
    rows2 = [["S.No", "Description", "Qty", "Rate", "Amount"]]
    lines4, total4 = [], 0
    for i in range(1, 31):
        q, r = i % 7 + 1, 100 + i * 5
        row = [str(i), "Spare Part Kit %02d" % i, str(q), "%d.00" % r, "%d.00" % (q * r)]
        (rows1 if i <= 22 else rows2).append(row)
        lines4.append(dict(description="Spare Part Kit %02d" % i, quantity=str(q), rate=str(r), amount=str(q * r)))
        total4 += q * r
    rows2.append(["", "Sub Total", "", "", "%d.00" % total4])
    _pdf(os.path.join(out, "inv_multipage.pdf"), [
        [("p", "Meridian Pump Services Pvt Ltd"), ("p", "TAX INVOICE"), ("p", "Invoice No: MPS-0093"),
         ("p", "Invoice Date: 21-04-2026"), ("p", "Buyer: Tidewater Desalination Ltd"), ("t", rows1)],
        [("p", "Invoice No: MPS-0093 (continued)"), ("t", rows2), ("p", "CGST @ 9%%: %.2f" % (total4 * 0.09)),
         ("p", "SGST @ 9%%: %.2f" % (total4 * 0.09)), ("p", "Grand Total: Rs. %.2f" % (total4 * 1.18))]])
    truth["classification"]["inv_multipage.pdf"] = "TAX_INVOICE"
    truth["invoices"]["inv_multipage.pdf"] = dict(
        header=dict(invoice_number="MPS-0093", invoice_date="21-04-2026", supplier_name="Meridian Pump Services Pvt Ltd",
                    buyer_name="Tidewater Desalination Ltd", currency="INR"),
        lines=lines4, totals=dict(subtotal=str(total4), grand_total=format(round(total4 * 1.18, 2), "f").rstrip("0").rstrip(".")))
    truth["checks"]["inv_multipage.pdf"] = dict(mismatch=0)

    # 5. XLSX invoice with a wrong CGST total (tax mismatch)
    _xlsx(os.path.join(out, "inv_tax_mismatch.xlsx"), [("Invoice", [
        ["Granite Ridge Electricals"], ["TAX INVOICE"], ["Invoice No", "GRE-221"], ["Invoice Date", "2026-05-09"],
        ["Bill To", "Saltmarsh Cold Storage Pvt Ltd"], [],
        ["Sl No", "Description", "Qty", "Rate", "Taxable Value", "CGST Rate", "CGST Amount", "SGST Rate", "SGST Amount"],
        [1, "LED Flood Light 150W", 20, 2400, 48000, 9, 4320, 9, 4320],
        [2, "Junction Box IP65", 40, 310, 12400, 9, 1116, 9, 1116], [],
        ["Taxable Value", 60400], ["CGST", 5536], ["SGST", 5436], ["Grand Total (Rs.)", 71372]])])
    truth["classification"]["inv_tax_mismatch.xlsx"] = "TAX_INVOICE"
    truth["invoices"]["inv_tax_mismatch.xlsx"] = dict(
        header=dict(invoice_number="GRE-221", invoice_date="2026-05-09", supplier_name="Granite Ridge Electricals",
                    buyer_name="Saltmarsh Cold Storage Pvt Ltd", currency="INR"),
        lines=[dict(description="LED Flood Light 150W", quantity="20", rate="2400", taxable="48000"),
               dict(description="Junction Box IP65", quantity="40", rate="310", taxable="12400")],
        totals=dict(taxable_total="60400", cgst_total="5536", sgst_total="5436", grand_total="71372"))
    truth["checks"]["inv_tax_mismatch.xlsx"] = dict(mismatch_codes=["CGST_EQUALS_SGST", "TAX_TOTAL_VS_LINES"])

    # 6. a line whose qty x rate does not give its amount + an invalid GSTIN
    _pdf(os.path.join(out, "inv_line_mismatch.pdf"), [[
        ("p", "Supplier: Foxglove Hydraulics"), ("p", "GSTIN: " + GST_BAD), ("p", "Tax Invoice"),
        ("p", "Invoice No: FH-55"), ("p", "Invoice Date: 11-06-2026"), ("p", "Customer: Pinecrest Foundry"),
        ("t", [["#", "Particulars", "Qty", "Rate", "Amount"],
               ["1", "Hydraulic Hose 1 inch", "15", "420.00", "6,300.00"],
               ["2", "Pressure Gauge 0-400 bar", "3", "1,150.00", "3,750.00"]]),
        ("p", "Sub Total: 10,050.00"), ("p", "Grand Total: Rs. 10,050.00")]])
    truth["classification"]["inv_line_mismatch.pdf"] = "TAX_INVOICE"
    truth["invoices"]["inv_line_mismatch.pdf"] = dict(
        header=dict(invoice_number="FH-55", invoice_date="11-06-2026", supplier_name="Foxglove Hydraulics",
                    supplier_gstin=GST_BAD, buyer_name="Pinecrest Foundry", currency="INR"),
        lines=[dict(description="Hydraulic Hose 1 inch", quantity="15", rate="420", amount="6300"),
               dict(description="Pressure Gauge 0-400 bar", quantity="3", rate="1150", amount="3750")],
        totals=dict(subtotal="10050", grand_total="10050"))
    truth["checks"]["inv_line_mismatch.pdf"] = dict(mismatch_codes=["LINE_AMOUNT"], gstin_invalid=True)

    # 7. the same file renamed
    shutil.copyfile(os.path.join(out, "inv_clean_gst.pdf"), os.path.join(out, "scan_final_copy.pdf"))
    truth["classification"]["scan_final_copy.pdf"] = "TAX_INVOICE"
    truth["duplicates"].append(dict(code="RENAMED_COPY", documents=["inv_clean_gst.pdf", "scan_final_copy.pdf"]))

    # 8. same supplier / number / date as #1, different layout and a different total
    _docx(os.path.join(out, "inv_reissued.docx"),
          [SUP_A, "GSTIN " + GST_A, "TAX INVOICE", "Invoice No: NF/2026/0412", "Invoice Date: 14-03-2026",
           "Bill To: " + BUY_A],
          [["S.No", "Description", "Qty", "Rate", "Amount"], ["1", "Hex Bolt M12 x 50", "200", "12.50", "2,500.00"]],
          ["Grand Total: Rs. 2,500.00"])
    truth["classification"]["inv_reissued.docx"] = "TAX_INVOICE"
    truth["duplicates"].append(dict(code="INVOICE_NUMBER_REUSED_DIFFERENT_AMOUNT",
                                    documents=["inv_clean_gst.pdf", "inv_reissued.docx", "scan_final_copy.pdf"]))

    # 9. scanned invoice (image) -- recorded OCR transcription (HTML table markup)
    from PIL import Image
    Image.new("RGB", (64, 64), "white").save(os.path.join(out, "inv_scanned.png"))
    truth["ocr_transcripts"]["inv_scanned.png"] = (
        "Bluebell Seeds & Agro Traders\nTAX INVOICE\nInvoice No: BSA/88\nDate: 03-07-2026\n"
        "Billed To: Greenacre Farms\n"
        "<table><tr><th>Sr No</th><th>Description</th><th>Qty</th><th>Rate</th><th>Amount</th></tr>"
        "<tr><td>1</td><td>Hybrid Maize Seed 4kg</td><td>30</td><td>1,250.00</td><td>37,500.00</td></tr>"
        "<tr><td>2</td><td>Drip Lateral 16mm</td><td>500</td><td>9.00</td><td>4,500.00</td></tr></table>\n"
        "Total Amount Payable: Rs. 42,000.00")
    truth["classification"]["inv_scanned.png"] = "TAX_INVOICE"
    truth["invoices"]["inv_scanned.png"] = dict(
        header=dict(invoice_number="BSA/88", invoice_date="03-07-2026", supplier_name="Bluebell Seeds & Agro Traders",
                    buyer_name="Greenacre Farms", currency="INR"),
        lines=[dict(description="Hybrid Maize Seed 4kg", quantity="30", rate="1250", amount="37500"),
               dict(description="Drip Lateral 16mm", quantity="500", rate="9", amount="4500")],
        totals=dict(grand_total="42000"))
    truth["checks"]["inv_scanned.png"] = dict(mismatch=0)

    # 10. USD commercial invoice (another currency, no GST)
    _pdf(os.path.join(out, "inv_usd.pdf"), [[
        ("p", "Exporter: Alderbrook Turbine Components Inc"), ("p", "COMMERCIAL INVOICE"),
        ("p", "Invoice No: ATC-3302"), ("p", "Invoice Date: 15-08-2026"), ("p", "Consignee: Ironvale Wind Farms"),
        ("t", [["Item", "Description", "Qty", "Unit Price", "Amount"],
               ["1", "Pitch Bearing Seal Kit", "6", "USD 1,480.00", "USD 8,880.00"],
               ["2", "Yaw Brake Pad Set", "12", "USD 215.50", "USD 2,586.00"]]),
        ("p", "Freight: USD 640.00"), ("p", "Total Invoice Value: USD 12,106.00")]])
    truth["classification"]["inv_usd.pdf"] = "TAX_INVOICE"
    truth["invoices"]["inv_usd.pdf"] = dict(
        header=dict(invoice_number="ATC-3302", invoice_date="15-08-2026", currency="USD",
                    supplier_name="Alderbrook Turbine Components Inc", consignee_name="Ironvale Wind Farms"),
        lines=[dict(description="Pitch Bearing Seal Kit", quantity="6", rate="1480", amount="8880"),
               dict(description="Yaw Brake Pad Set", quantity="12", rate="215.5", amount="2586")],
        totals=dict(freight="640", grand_total="12106"))
    truth["checks"]["inv_usd.pdf"] = dict(mismatch=0)

    # ── non-invoice classification fixtures ──
    _pdf(os.path.join(out, "policy_schedule.pdf"), [[
        ("p", "MACHINERY BREAKDOWN POLICY SCHEDULE"), ("p", "Policy No: 3104/MB/88120/00/000"),
        ("p", "Insured's Name: Sunfield Renewables Pvt Ltd"),
        ("p", "Period of Insurance: 01-04-2026 to 31-03-2027"), ("p", "Risk Location: Khasra 12, Village Dhanora"),
        ("t", [["Item", "Description", "Sum Insured (Rs.)"], ["1", "Inverter Transformers", "4,50,00,000"],
               ["2", "String Inverters", "2,10,00,000"]]),
        ("p", "Deductible: 5% of claim amount subject to minimum Rs. 1,00,000"), ("p", "Premium: Rs. 3,12,400")]])
    truth["classification"]["policy_schedule.pdf"] = "POLICY_SCHEDULE"
    _docx(os.path.join(out, "jir.docx"),
          ["JOINT INSPECTION REPORT", "Date of Inspection: 18-09-2026", "Present: insured's plant manager, surveyor",
           "Observations: two inverter cabinets found with soot deposits; inspection carried out jointly."], [], [])
    truth["classification"]["jir.docx"] = "JIR"
    _xlsx(os.path.join(out, "stock_statement.xlsx"), [("Stock", [
        ["STOCK STATEMENT AS ON 30-09-2026"], ["Item", "Opening Stock", "Receipts", "Issues", "Closing Stock"],
        ["Cotton Yarn 40s (kg)", 1200, 800, 950, 1050], ["Polyester Blend (kg)", 600, 300, 420, 480]])])
    truth["classification"]["stock_statement.xlsx"] = "STOCK_STATEMENT"
    _xlsx(os.path.join(out, "scada_export.xlsx"), [("Data", [
        ["SCADA Export - WTG Alarm and Power Log"], ["Timestamp", "WTG ID", "Wind Speed (m/s)", "Active Power (kW)",
                                                     "Status", "Alarm Code"],
        ["2026-10-02 10:00", "WTG-07", 9.8, 1650, "RUN", ""], ["2026-10-02 10:10", "WTG-07", 10.4, 0, "STOP", "A-311"],
        ["2026-10-02 10:20", "WTG-07", 10.1, 0, "STOP", "A-311"]])])
    truth["classification"]["scada_export.xlsx"] = "SCADA"
    with open(os.path.join(out, "fir.txt"), "w", encoding="utf-8") as f:
        f.write("FIRST INFORMATION REPORT\nPolice Station: Sector 9\nFIR No: 214/2026\nUnder Section 379 IPC\n"
                "Complainant: warehouse in-charge\nDate of occurrence: 12-10-2026\n")
    truth["classification"]["fir.txt"] = "FIR"
    with open(os.path.join(out, "electricity_bill.txt"), "w", encoding="utf-8") as f:
        f.write("ELECTRICITY BILL\nConsumer No: 600123987\nMeter No: MTR-55102\nBilling Period: 01-08-2026 to "
                "31-08-2026\nUnits Consumed (kWh): 18,420\nSanctioned Load: 150 kW\nContract Demand: 160 kVA\n"
                "Power Factor: 0.96\nBill Amount: Rs. 1,62,880\n")
    truth["classification"]["electricity_bill.txt"] = "ELECTRICITY_BILL"
    _docx(os.path.join(out, "purchase_order.docx"),
          ["PURCHASE ORDER", "PO Number: PO-7713", "Vendor: Northwind Fasteners Pvt Ltd",
           "Delivery Date: 30-03-2026", "Terms and Conditions apply."],
          [["Item", "Qty", "Rate"], ["Hex Bolt M12 x 50", "200", "12.50"]], [])
    truth["classification"]["purchase_order.docx"] = "PURCHASE_ORDER"
    with open(os.path.join(out, "claim_intimation.txt"), "w", encoding="utf-8") as f:
        f.write("CLAIM INTIMATION\nTo, The Claims Manager\nPolicy No: 3104/MB/88120/00/000\nDate of Loss: 02-10-2026\n"
                "We hereby intimate a loss at our plant. Copy of invoice enclosed and the FIR will be submitted.\n")
    truth["classification"]["claim_intimation.txt"] = "CLAIM_INTIMATION"
    _xlsx(os.path.join(out, "trial_balance.xlsx"), [("TB", [
        ["TRIAL BALANCE AS AT 31-03-2026"], ["Account", "Debit", "Credit"], ["Purchases", 4500000, None],
        ["Sales", None, 6100000], ["Closing Stock", 820000, None]])])
    truth["classification"]["trial_balance.xlsx"] = "TRIAL_BALANCE"
    with open(os.path.join(out, "unclear_note.txt"), "w", encoding="utf-8") as f:
        f.write("Please call back regarding the matter discussed.\nThanks\n")
    truth["classification"]["unclear_note.txt"] = "UNRESOLVED"
    return truth


if __name__ == "__main__":
    import json
    import sys
    d = sys.argv[1] if len(sys.argv) > 1 else "docint_fixtures_out"
    print(json.dumps(build(d), indent=1)[:2000])
