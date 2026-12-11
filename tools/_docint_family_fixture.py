"""Synthetic, fictional document families for the universal analyser final closure (2026-12-10).

Every expected value below is WRITTEN BY HAND from the text this module prints -- never copied from a parser's output.
No real insured, insurer, person or claim is represented.

  policy_schedule.txt   policy schedule: fields, clauses / warranties / exclusions (with a sub-clause) / conditions, footnote
  endorsement.txt       endorsement to the same policy: SI revised, a warranty deleted, a location and a cover added
  fir_full.txt          FIR: references, incident vs report date, place, complainant, 24 modules stolen (reported)
  jir_full.txt          JIR: inspection date, 22 modules observed missing, an attributed statement, a technical finding
  dgr.xlsx              DGR: INV-07 zero on 01-05 (fault E-217, 24 h down), MISSING on 02-05, INV-08 normal
  scada.csv             SCADA export: INV-07 01-05 0, 02-05 1250; INV-08 01-05 5022 (DGR says 5020)
  oem_service.docx      OEM service report: make / model / serial / ratings / CT ratio, findings, root cause, original vs
                        replacement table
  po_4410.pdf ... miv_12.pdf, stock_cement.csv, invoice_9001_copy.pdf, invoice_9050.pdf   the movement chain
  quote_a.xlsx / quote_b.xlsx   two workbooks: the same items described differently, a duplicate description, serials
  spec_a.txt / spec_b.txt       two technical specifications
"""
from __future__ import annotations

import os

POLICY = """POLICY SCHEDULE - STANDARD FIRE AND SPECIAL PERILS POLICY
Policy No: FX-POL-2026-0091
Insured Name: Fictional Agro Mills Pvt Ltd
Insured Address: 12 Fictional Road, Fictional City 400001
Period of Insurance: From 01-04-2026 To 31-03-2027
Risk Location: Plot 7, Fictional Industrial Area, Fictional City
Occupancy: Rice mill and godown
Total Sum Insured: 2,50,00,000.00
Excess: 5% of claim amount subject to minimum Rs. 25,000 for each claim
CLAUSES
1. Agreed Bank Clause: the claim amount is payable to Fictional Bank Ltd as financier.
2. Local Authorities Clause
WARRANTIES
1. Fire Extinguisher Warranty: warranted that portable extinguishers are maintained in working order.
2. Basement Warranty: warranted that no stock is kept in any basement.
EXCLUSIONS
1. Loss or damage caused by wear and tear.
1.1 Gradual deterioration of stock is also excluded.
2. Loss or damage caused by theft unless following an insured peril.
CONDITIONS
1. Notice of loss must be given to the insurer within 7 days.
* Earthquake cover, where opted, carries a separate excess of 10% of the claim amount.
"""
ENDORSEMENT = """ENDORSEMENT SCHEDULE
Endorsement No: END-02
Policy No: FX-POL-2026-0091
Insured Name: Fictional Agro Mills Pvt Ltd
Date: 15-06-2026
It is hereby declared and agreed that the Total Sum Insured is revised to Rs. 2,75,00,000.00 with effect from 15-06-2026.
It is further agreed that the Basement Warranty stands deleted.
It is hereby agreed that the Burglary extension is added for Plot 8, Fictional Industrial Area.
"""
FIR = """FIRST INFORMATION REPORT
FIR No: 0231/2026
Police Station: Fictional Nagar PS
Date of report: 03-05-2026 at 10:15 hrs
Complainant: Shri Ramesh Kumar (site in-charge)
The complainant stated that on the night of 01-05-2026 unknown persons stole 24 Nos. solar modules from Block B.
Place of occurrence: Block B, Fictional Solar Park
Accused: unknown persons
"""
JIR = """JOINT INSPECTION REPORT
JIR No: JIR-0099
Date of inspection: 05-05-2026
Present: Mr. Anil Rao (surveyor), Mr. Ramesh Kumar (site in-charge)
During joint inspection we observed that 22 Nos. modules were missing from Block B.
The insured stated that 2 modules were removed earlier for repair on 28-04-2026.
Inverter INV-07 was found tripped due to earth fault in the DC junction box.
"""
DGR = [["DAILY GENERATION REPORT - May 2026"],
       ["Date", "Inverter", "Generation (kWh)", "Status", "Fault Code", "Downtime (hrs)"],
       ["30-04-2026", "INV-07", 4810, "Running", "-", 0],
       ["01-05-2026", "INV-07", 0, "Tripped", "E-217", 24],
       ["02-05-2026", "INV-07", None, "Comm loss", "-", None],
       ["30-04-2026", "INV-08", 4950, "Running", "-", 0],
       ["01-05-2026", "INV-08", 5020, "Running", "-", 0]]
SCADA = ("Date,Equipment,Energy kWh,Availability\n30-04-2026,INV-07,4810,100\n01-05-2026,INV-07,0,0\n"
         "02-05-2026,INV-07,1250,40\n01-05-2026,INV-08,5022,100\n")
EXPECTED = dict(
    policy=dict(policy_number="FX-POL-2026-0091", insured_name="Fictional Agro Mills Pvt Ltd",
                total_sum_insured="2,50,00,000.00", period_from="01-04-2026", period_to="31-03-2027",
                clauses=["Agreed Bank Clause", "Local Authorities Clause"],
                warranties=["Fire Extinguisher Warranty", "Basement Warranty"], exclusion_children=["1.1"],
                footnote="separate excess of 10%"),
    endorsement=dict(effects={"REPLACEMENT", "DELETION", "ADDITION"}, revised_si="2,75,00,000.00"),
    fir=dict(fir_no="0231/2026", incident="2026-05-01", reported="2026-05-03", stolen="24"),
    jir=dict(survey="2026-05-05", observed_missing="22", reported_statement="The insured stated that 2 modules"),
    dgr=dict(zero=[("INV-07", "2026-05-01")], missing=[("INV-07", "2026-05-02")], fault="E-217"),
    technical_compare=dict(discrepancy=[("INV-08", "2026-05-01")], missing_in_one=[("INV-07", "2026-05-02")]),
    oem=dict(make="Fictional Power Systems", model="FPS-1100", serial="FPS-11-00872", ratio="800/5 A",
             replacement_param="IGBT module rating"),
    link=dict(edges={("invoice_9001.pdf", "po_4410.pdf"), ("grn_77.pdf", "invoice_9001.pdf"), ("grn_77.pdf", "po_4410.pdf"),
                     ("challan_310.pdf", "invoice_9001.pdf"), ("gatepass_55.pdf", "challan_310.pdf"),
                     ("miv_12.pdf", "grn_77.pdf")},
              grn_short=("Cement OPC 53 bag 50kg", "190", "200"), missing_register_ref="MIV-13",
              unmatched="invoice_9050.pdf", duplicate_ref="INV-9001"),
)


def _write(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


def build(d: str) -> dict:
    import _docint_universal_fixture as ufx
    os.makedirs(d, exist_ok=True)
    out = {n: _write(d, n, t) for n, t in (("policy_schedule.txt", POLICY), ("endorsement.txt", ENDORSEMENT),
                                          ("fir_full.txt", FIR), ("jir_full.txt", JIR), ("scada.csv", SCADA))}
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "DGR"
    for r in DGR:
        ws.append(r)
    out["dgr.xlsx"] = os.path.join(d, "dgr.xlsx")
    wb.save(out["dgr.xlsx"])

    from docx import Document
    doc = Document()
    doc.add_heading("OEM SERVICE REPORT", 1)
    for line in ("Make: Fictional Power Systems", "Model: FPS-1100", "Serial No: FPS-11-00872",
                 "Rated capacity: 1100 kW", "Rated voltage: 600 V", "CT ratio 800/5 A",
                 "On inspection the IGBT module of phase B was found shorted.",
                 "Root cause: earth fault due to moisture ingress in the DC junction box.",
                 "Recommendation: replace the IGBT module and seal the junction box."):
        doc.add_paragraph(line)
    t = doc.add_table(rows=3, cols=3)
    for i, row in enumerate((("Parameter", "Original", "Replacement"), ("IGBT module rating", "1200 A", "1400 A"),
                             ("Module make", "Fictional Semi", "Fictional Semi"))):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    out["oem_service.docx"] = os.path.join(d, "oem_service.docx")
    doc.save(out["oem_service.docx"])

    cement, steel = "Cement OPC 53 bag 50kg", "Steel TMT bar 12 mm"
    chain = [("po_4410.pdf", "PURCHASE ORDER", "PO No", "PO-4410", "02-02-2026",
              [("CEM-53", cement, "200", "Bags", "380.00", "76000.00"), ("STL-12", steel, "2.5", "MT", "62000.00", "155000.00")],
              "231000.00", ()),
             ("invoice_9001.pdf", "TAX INVOICE", "Invoice No", "INV-9001", "04-02-2026",
              [("CEM-53", cement, "200", "Bags", "380.00", "76000.00"), ("STL-12", steel, "2.5", "MT", "62000.00", "155000.00")],
              "231000.00", ("PO Ref: PO-4410",)),
             ("invoice_9001_copy.pdf", "TAX INVOICE", "Invoice No", "INV-9001", "04-02-2026",
              [("CEM-53", cement, "200", "Bags", "380.00", "76000.00"), ("STL-12", steel, "2.5", "MT", "62000.00", "155000.00")],
              "231000.00", ("PO Ref: PO-4410", "Duplicate copy for transporter")),   # differs in bytes: not an upload duplicate
             ("challan_310.pdf", "DELIVERY CHALLAN", "Challan No", "DC-310", "04-02-2026",
              [("CEM-53", cement, "200", "Bags", "0.00", "0.00")], "0.00", ("Invoice Ref: INV-9001",)),
             ("gatepass_55.pdf", "GATE PASS (INWARD)", "Gate Pass No", "GP-55", "05-02-2026",
              [("CEM-53", cement, "190", "Bags", "0.00", "0.00")], "0.00", ("DC Ref: DC-310",)),
             ("grn_77.pdf", "GOODS RECEIPT NOTE", "GRN No", "GRN-77", "05-02-2026",
              [("CEM-53", cement, "190", "Bags", "380.00", "72200.00"), ("STL-12", steel, "2.5", "MT", "62000.00", "155000.00")],
              "227200.00", ("Against Invoice: INV-9001", "PO Ref: PO-4410", "Remarks: 10 bags short received")),
             ("miv_12.pdf", "MATERIAL ISSUE VOUCHER", "MIV No", "MIV-12", "10-02-2026",
              [("CEM-53", cement, "60", "Bags", "0.00", "0.00")], "0.00", ("Issued to: Site A", "GRN Ref: GRN-77")),
             ("invoice_9050.pdf", "TAX INVOICE", "Invoice No", "INV-9050", "20-02-2026",
              [("PNT-01", "Enamel paint 20 litre drum", "4", "Nos", "5200.00", "20800.00")], "20800.00", ())]
    for name, title, lab, ref, date, rows, total, extra in chain:
        out[name] = os.path.join(d, name)
        ufx._pdf(out[name], title, lab, ref, date, rows, total, extra=extra)
    out["stock_cement.csv"] = _write(d, "stock_cement.csv",
                                     "Date,Item,Ref No,Opening,Receipts,Issues,Closing\n"
                                     "01-02-2026,%s,OB,40,0,0,40\n05-02-2026,%s,GRN-77,40,190,0,230\n"
                                     "10-02-2026,%s,MIV-12,230,0,60,170\n12-02-2026,%s,MIV-13,170,0,30,140\n" % ((cement,) * 4))
    for name, rows in (("quote_a.xlsx", [["Item", "Description", "Qty", "Unit", "Rate", "Amount"],
                                          ["1", "Solar module 540 Wp mono PERC", 10, "Nos", 11000, 110000],
                                          ["2", "Solar module 540 Wp mono PERC", 2, "Nos", 11000, 22000],
                                          ["3", "String inverter 50 kW", 1, "Nos", 210000, 210000],
                                          ["4", "DC cable 4 sq mm", 500, "m", 60, 30000]]),
                       ("quote_b.xlsx", [["Item", "Description", "Qty", "Unit", "Rate", "Amount"],
                                         ["1", "Mono PERC solar module 540 Wp", 10, "Nos", 11500, 115000],
                                         ["2", "Inverter, string type, 50 kW", 1, "Nos", 210000, 210000],
                                         ["3", "DC cable 4 sq mm", 0.5, "km", 60000, 30000],
                                         ["4", "Earthing kit", 3, "Sets", 4000, 12000]])):
        wb = Workbook()
        ws = wb.active
        ws.title = "Quote"
        for r in rows:
            ws.append(r)
        out[name] = os.path.join(d, name)
        wb.save(out[name])
    out["spec_a.txt"] = _write(d, "spec_a.txt", "TRANSFORMER SPECIFICATION A\nRating: 2500 kVA\nVoltage ratio: 33/0.433 kV\n"
                                                "Vector group: Dyn11\nCooling: ONAN\nWinding material: Copper\n")
    out["spec_b.txt"] = _write(d, "spec_b.txt", "TRANSFORMER SPECIFICATION B\nRating: 2500 kVA\nVoltage ratio: 33/0.415 kV\n"
                                                "Vector group: Dyn11\nCooling: ONAF\nWinding material: Aluminium\n")
    return out
