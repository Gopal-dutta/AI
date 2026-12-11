"""DOCINT-P2.3 logical document units -- offline maintained suite (no provider, no network, no case storage).

Every fixture is written by hand in `tools/docint_p2_3_fixtures.py`; each expectation below states what the SOURCE
prints (titles, identifiers, parties, item rows, totals and which printed document they belong to), written here
independently of DOCINT output.

  A  logical identity and boundaries     one / several documents per file, pages, continuation, ambiguity, mixed types
  B  invoice-specific evidence           particulars, party roles, lines, tax / totals, zero, missing, carry-forward
  C  continuation, workbooks, contamination, competing membership, repeated documents, the containment invariant
  D  GEF / consumers / cache / history   (see the D section)
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_3_units.py [A|B|C|D ...]
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "frontend"))
import backend.env_loader as _env  # noqa: E402

_env.load_project_env = lambda *a, **k: None
T = Path(tempfile.mkdtemp(prefix="docint_p23_"))
os.environ["DOCINT_DIR"] = str(T / "store")
from backend.docint import analysis, loader, units  # noqa: E402
from docint_p2_3_fixtures import (ALPHA, BETA, GAMMA, KAPPA, SIGMA, invoice_text, rows_grid, write_csv,  # noqa: E402
                                  write_docx, write_pdf, write_txt, write_xlsx)

E, C, U = units.ESTABLISHED, units.CANDIDATE, units.UNRESOLVED

IT_A = [(1, "Motor 5 HP", 2, 1000, 2000), (2, "Cable", 10, 50, 500)]
IT_B = [(1, "Starter", 1, 900, 900)]
INV_A = invoice_text(number="AT/101", date="01-04-2026", items=IT_A,
                     totals=[("CGST @9%", "225"), ("SGST @9%", "225"), ("Grand Total", "2950")], **ALPHA, **KAPPA)
INV_B = invoice_text(number="BE-77", date="03-04-2026", items=IT_B, totals=[("Grand Total", "900")], **BETA, **SIGMA)


def card(path):
    return analysis.analyse_document(loader.load_document(str(path)))


def LU(c):
    return c["full_extraction"]["logical_units"]


def units_of(c):
    return LU(c)["units"]


def vals(group):
    return [x["value"] for x in group or []]


def own(inv, key):
    return [x["value"] for x in (inv.get("particulars") or {}).get(key, [])
            if x.get("reading_role") != "REFERENCE_TO_OTHER_DOCUMENT"]


def party(inv, role, attr):
    return [x for x in (inv.get("parties") or {}).get(role, []) if x["observed_attribute"] == attr]


def descriptions(inv):
    return [ln["fields"]["description"]["value"] for ln in inv.get("lines") or [] if "description" in ln["fields"]]


def summary(inv, role):
    return [x["value"] for x in inv.get("summary_readings") or [] if x["summary_role"] == role]


class Common:
    def invariants(self, c):
        """The structural guarantees every card holds, whatever its layout."""
        lu = LU(c)
        self.assertEqual(units.verify_card(c), [])                        # every stored ESTABLISHED claim re-checks
        self.assertFalse(lu.get("containment_violations"))
        ident = c["identification"]
        self.assertEqual(lu["document"], dict(name=ident["name"], sha256=ident["sha256"]))   # physical identity kept
        ids = {f["fact_id"] for f in c["facts"]}
        self.assertEqual(len(ids), len(c["facts"]))                       # one canonical record per fact
        for u in lu["units"]:
            for grp in list((u.get("invoice") or {}).get("particulars", {}).values()) + list(
                    (u.get("invoice") or {}).get("parties", {}).values()):
                for r in grp:
                    self.assertIn(r["fact_id"], ids)                      # references, never a second evidence copy
            auth = (u.get("invoice") or {}).get("calculation_authorization") or {}
            self.assertFalse({v["status"] for v in auth.values()} & {"PASS", "MISMATCH", "AUTHORIZED", "AUTHORISED"})
            for d in (u.get("invoice") or {}).get("diagnostics") or []:
                self.assertNotIn(d["authorization"], ("AUTHORIZED", "AUTHORISED", "PASS"))
        # nothing read is lost: every read page line lies in a span (owned, competing or unassigned)
        covered = {(s["page"], ln) for s in lu["spans"] for ln in range(s["line_start"], s["line_end"] + 1)}
        for p in c["full_extraction"]["pages"]:
            if p.get("ocr_required") and not p.get("ocr_available"):
                continue
            for i, text in enumerate(str(p.get("text") or "").splitlines(), start=1):
                if text.strip().strip("|").strip():
                    self.assertIn((p.get("page"), i), covered, (p.get("page"), i, text))
        # the accepted P1 restrictions stay unconditional on the document-level parse
        if c.get("invoice"):
            ca = c["invoice"]["calculation_authorization"]
            self.assertEqual(ca["LINE_ARITHMETIC"]["restriction"], "LINE_ARITHMETIC_AUTHORITY_RESTRICTED")
        return lu


# ══ A: logical identity and boundaries ═══════════════════════════════════════════════════════════════════════════
class A_Boundaries(Common, unittest.TestCase):
    def test_a01_single_invoice_is_one_full_unit(self):
        c = card(write_pdf(T / "a01.pdf", [INV_A]))
        lu = self.invariants(c)
        self.assertEqual(len(lu["units"]), 1)
        u = lu["units"][0]
        self.assertEqual((u["document_type"], u["boundary_status"]), ("TAX_INVOICE", E))
        self.assertEqual(vals(u["identifiers"]), ["AT/101"])
        self.assertEqual(u["invoice"]["status"], "DOCUMENT_PARSE_EQUIVALENT")   # the accepted parse is the unit's
        self.assertTrue(units.single_full_unit(lu))
        self.assertIsNone(lu["memberships"])
        self.assertEqual(lu["legacy_projection"]["state"], "SINGLE_UNIT")

    def test_a02_two_invoices_one_pdf(self):
        c = card(write_pdf(T / "a02.pdf", [INV_A, INV_B]))
        lu = self.invariants(c)
        self.assertEqual([(u["document_type"], vals(u["identifiers"]), u["pages"], u["boundary_status"])
                          for u in lu["units"]],
                         [("TAX_INVOICE", ["AT/101"], [1], E), ("TAX_INVOICE", ["BE-77"], [2], E)])
        self.assertEqual(lu["legacy_projection"]["state"], "COMBINED_ACROSS_LOGICAL_UNITS")
        self.assertTrue(any("2 logical document unit" in r for r in c["review_points"]))
        self.assertNotEqual(lu["units"][0]["unit_id"], lu["units"][1]["unit_id"])

    def test_a03_two_invoices_one_page(self):
        c = card(write_txt(T / "a03.txt", INV_A + INV_B))
        lu = self.invariants(c)
        self.assertEqual([vals(u["identifiers"]) for u in lu["units"]], [["AT/101"], ["BE-77"]])
        self.assertEqual({u["pages"][0] for u in lu["units"]}, {1})
        # the second document's letterhead follows the first one's closing on the same page: candidate, not proved
        head = [s for s in lu["spans"] if s["line_start"] == len(INV_A) + 1]
        self.assertEqual(head[0]["memberships"], [dict(unit_id=lu["units"][1]["unit_id"], status=C, columns=None)])

    def test_a04_one_invoice_three_numbered_pages(self):
        p1 = invoice_text(number="GP-9", date="05-04-2026", items=[(1, "Pump", 1, 5000, 5000)], closing=False,
                          page_no=(1, 3), **GAMMA, **KAPPA)
        p2 = ["Sl | Description | Qty | Rate | Amount", "2 | Impeller | 2 | 750 | 1500", "Page 2 of 3"]
        p3 = ["3 | Gasket | 4 | 25 | 100", "", "Grand Total: 6600", "Page 3 of 3", "Authorised Signatory"]
        c = card(write_pdf(T / "a04.pdf", [p1, p2, p3]))
        lu = self.invariants(c)
        self.assertEqual(len(lu["units"]), 1)
        u = lu["units"][0]
        self.assertEqual((u["pages"], u["boundary_status"]), ([1, 2, 3], E))
        self.assertEqual(sorted(e["at"]["page"] for e in u["continuation"] if e["status"] == E), [2, 3])

    def test_a05_invoice_number_only_on_first_page(self):
        p1 = invoice_text(number="GP-10", date="06-04-2026", items=[(1, "Pump", 1, 5000, 5000)], closing=False,
                          **GAMMA, **KAPPA)
        p2 = ["2 | Impeller | 2 | 750 | 1500", "", "Grand Total: 6500", "Authorised Signatory"]
        c = card(write_pdf(T / "a05.pdf", [p1, p2]))
        lu = self.invariants(c)
        self.assertEqual(len(lu["units"]), 1)                    # a page break is not a new document
        u = lu["units"][0]
        self.assertEqual(u["pages"], [1, 2])
        # nothing on page 2 proves it continues GP-10: a CANDIDATE continuation, the unit's end not established
        self.assertEqual([(e["at"]["page"], e["status"]) for e in u["continuation"]], [(2, C)])
        self.assertEqual((u["start_status"], u["end_status"]), (E, C))
        self.assertEqual({m["status"] for s in lu["spans"] if s["page"] == 2 for m in s["memberships"]}, {C})

    def test_a06_repeated_title_and_number_on_continuation(self):
        p1 = invoice_text(number="GP-11", date="07-04-2026", items=[(1, "Pump", 1, 5000, 5000)],
                          totals=[("Total c/f", "5000")], closing=False, page_no=(1, 2), **GAMMA, **KAPPA)
        p2 = ["Gamma Pumps LLP", "TAX INVOICE", "Invoice No: GP-11", "B/F: 5000",
              "Sl | Description | Qty | Rate | Amount", "2 | Impeller | 2 | 750 | 1500", "", "Grand Total: 6500",
              "Page 2 of 2", "Authorised Signatory"]
        c = card(write_pdf(T / "a06.pdf", [p1, p2]))
        lu = self.invariants(c)
        self.assertEqual(len(lu["units"]), 1)                    # one invoice, not two
        u = lu["units"][0]
        self.assertEqual((u["pages"], u["boundary_status"]), ([1, 2], E))
        self.assertTrue(any(e.get("repeated_title") for e in u["continuation"]))

    def test_a07_independent_invoices_same_supplier_and_total(self):
        a = invoice_text(number="GP-21", date="08-04-2026", items=[(1, "Pump", 1, 900, 900)],
                         totals=[("Grand Total", "900")], **GAMMA, **KAPPA)
        b = invoice_text(number="GP-22", date="09-04-2026", items=[(1, "Valve", 1, 900, 900)],
                         totals=[("Grand Total", "900")], **GAMMA, **KAPPA)
        c = card(write_pdf(T / "a07.pdf", [a, b]))
        lu = self.invariants(c)
        self.assertEqual([vals(u["identifiers"]) for u in lu["units"]], [["GP-21"], ["GP-22"]])
        self.assertEqual({u["boundary_status"] for u in lu["units"]}, {E})
        self.assertEqual(lu["relationships"], [])                # equal supplier / total is no relationship

    def test_a08_ambiguous_boundary_without_identity(self):
        a = invoice_text(number=None, items=[(1, "Pump", 1, 900, 900)], totals=[("Grand Total", "900")], **GAMMA)
        b = invoice_text(number=None, items=[(1, "Valve", 1, 400, 400)], totals=[("Grand Total", "400")],
                         letterhead=False)
        c = card(write_pdf(T / "a08.pdf", [a, b]))
        lu = self.invariants(c)
        self.assertEqual(len(lu["units"]), 2)                    # never merged, never forced apart
        first, second = lu["units"]
        self.assertEqual((first["start_status"], second["start_status"]), (C, U))
        rel = [r for r in lu["relationships"] if r["kind"] == "CONTINUATION_OR_REPEAT_CANDIDATE"]
        self.assertEqual(len(rel), 1)
        self.assertEqual(set(rel[0]["competing"]), {"CONTINUATION_OF_PREVIOUS", "INDEPENDENT_DOCUMENT"})
        self.assertEqual(second["boundary_status"], U)
        self.assertEqual(LU(c)["status"], "MULTI_UNIT_UNRESOLVED_BOUNDARIES")

    def test_a09_invoice_with_quotation(self):
        q = ["Gamma Pumps LLP", "QUOTATION", "Quotation No: Q-55", "Quotation Date: 12-04-2026", "To: Kappa Mills",
             "Sl | Description | Qty | Rate | Amount", "1 | Replacement pump | 1 | 5200 | 5200", "",
             "Total: 5200", "Authorised Signatory"]
        c = card(write_pdf(T / "a09.pdf", [INV_A, q]))
        lu = self.invariants(c)
        self.assertEqual([(u["document_type"], vals(u["identifiers"])) for u in lu["units"]],
                         [("TAX_INVOICE", ["AT/101"]), ("QUOTATION", ["Q-55"])])
        self.assertIn("never proof of purchase", lu["units"][1]["evidential_note"])
        self.assertEqual(lu["units"][1]["invoice"]["parse_class"], "QUOTATION")      # never parsed as an invoice

    def test_a10_invoice_challan_payment_advice(self):
        dc = ["Alpha Traders Pvt Ltd", "DELIVERY CHALLAN", "Challan No: DC-301", "Date: 01-04-2026",
              "Sl | Description | Qty", "1 | Motor 5 HP | 2", "2 | Cable | 10", "", "Received in good condition",
              "Authorised Signatory"]
        pa = ["Kappa Mills", "PAYMENT ADVICE", "Paid to: Alpha Traders Pvt Ltd", "Reference: AT/101",
              "Amount paid: 2950", "Mode: NEFT UTR 998877", "Authorised Signatory"]
        c = card(write_pdf(T / "a10.pdf", [INV_A, dc, pa]))
        lu = self.invariants(c)
        self.assertEqual([u["document_type"] for u in lu["units"]], ["TAX_INVOICE", "DELIVERY_CHALLAN",
                                                                     "PAYMENT_ADVICE"])
        self.assertEqual([u["pages"] for u in lu["units"]], [[1], [2], [3]])
        self.assertEqual(vals(lu["units"][1]["identifiers"]), ["DC-301"])
        for u in lu["units"][1:]:
            self.assertEqual(u["invoice"]["status"], "NOT_PARSED")           # never an invoice parse
            self.assertIn("never proof", u["evidential_note"])

    def test_a11_no_title_is_one_physical_unit(self):
        c = card(write_txt(T / "a11.txt", ["Kappa Mills", "Stock statement as on 31-03-2026",
                                           "Item | Qty", "Cotton bales | 120", "Yarn cones | 400"]))
        lu = self.invariants(c)
        self.assertTrue(lu["whole_document_unit"])
        self.assertEqual(lu["units"][0]["basis"], ["PHYSICAL_FILE_BOUNDARY"])
        self.assertTrue(any(x["code"] == "NO_INTERNAL_BOUNDARY_EVIDENCE" for x in lu["units"][0]["limitations"]))

    def test_a12_legacy_card_unchanged_by_units(self):
        """Units are additive: the accepted document-level reading (facts, invoice, items, totals) is unchanged."""
        path = write_pdf(T / "a12.pdf", [INV_A, INV_B])
        with_units = card(path)
        with patch.object(units, "analyse_units", lambda *a, **k: None):
            without = card(path)
        keep = {f["fact_id"] for f in without["facts"]}
        self.assertTrue(keep <= {f["fact_id"] for f in with_units["facts"]})
        for k in ("invoice", "items", "financial", "key_facts", "classification", "identification"):
            self.assertEqual(with_units[k], without[k], k)
        added = [f for f in with_units["facts"] if f["fact_id"] not in keep]
        self.assertTrue(all("logical-unit reading" in f["basis"] for f in added))

    def test_a13_bounded_work(self):
        pages = [invoice_text(number="X-%d" % i, date="01-04-2026", items=[(1, "Item %d" % i, 1, 10, 10)],
                              totals=[("Grand Total", "10")], supplier="Seller %d" % i) for i in range(70)]
        c = card(write_pdf(T / "a13.pdf", pages))
        lu = self.invariants(c)
        self.assertEqual(len(lu["units"]), 70)
        st = [u["invoice"]["status"] for u in lu["units"]]
        self.assertEqual(st.count("PARSED"), units.MAX_UNIT_PARSES)
        self.assertEqual(st.count("RESOURCE_LIMITED"), 70 - units.MAX_UNIT_PARSES)   # disclosed, never silent
        self.assertTrue(any(x["code"] == "UNIT_PARSE_RESOURCE_LIMITED" for x in lu["limitations"]))

    def test_a06b_continuation_marker_closing_previous_page(self):
        """The marker closes page 1 ('Continued on next page'); page 2 reprints the title and the SAME number."""
        p1 = invoice_text(number="DS-502", date="12-04-2026", items=IT_A[:1], closing=False, **ALPHA, **KAPPA) +             ["Continued on next page"]
        p2 = invoice_text(number="DS-502", date="12-04-2026", items=[(2, "Cable", 10, 50, 500)],
                          totals=[("Grand Total", "2500")], **ALPHA)
        c = card(write_pdf(T / "a06b.pdf", [p1, p2]))
        lu = self.invariants(c)
        self.assertEqual([(u["pages"], u["boundary_status"]) for u in lu["units"]], [([1, 2], E)])
        self.assertEqual([(e["status"], e["evidence"]) for e in lu["units"][0]["continuation"]],
                         [(E, ["CONTINUATION_MARKER", "SAME_IDENTIFIER"])])
        self.assertEqual(lu["unassigned"], [])

    def test_a06c_title_echoed_on_adjacent_line_is_one_title(self):
        """'GST INVOICE' printed and echoed on the next line ('GST Invoice') is ONE document's title, never two."""
        inv = ["GST INVOICE", "GST Invoice"] + invoice_text(title="Invoice No context", number="AT/111",
                                                           date="01-04-2026", items=IT_A, totals=[("Grand Total", "2500")],
                                                           letterhead=False)[1:]
        c = card(write_pdf(T / "a06c.pdf", [INV_B, inv]))
        lu = self.invariants(c)
        self.assertEqual([(vals(u["identifiers"]), u["pages"]) for u in lu["units"]], [(["BE-77"], [1]), (["AT/111"], [2])])


# ══ B: invoice-specific evidence ═════════════════════════════════════════════════════════════════════════════════
LAB_A = invoice_text(number="AT/301", date="11-04-2026", letterhead=False, items=IT_A,
                     extra=["Supplier: Alpha Traders Pvt Ltd", "Supplier GSTIN: 27AAACA1111A1Z5"],
                     totals=[("CGST @9%", "225"), ("SGST @9%", "225"), ("Grand Total", "2950")], **KAPPA)
LAB_B = invoice_text(number="BE-302", date="12-04-2026", letterhead=False,
                     items=[(1, "Starter", 1, 900, 900), (2, "Free sample", 1, 0, 0), (3, "Labour charges", "", "", 300)],
                     extra=["Supplier: Beta Electricals", "Supplier GSTIN: 29BBBCB2222B1Z7"],
                     totals=[("CGST @9%", "108"), ("SGST @9%", "108"), ("Grand Total", "1416")], **SIGMA)


class B_InvoiceEvidence(Common, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = card(write_pdf(T / "b_pair.pdf", [LAB_A, LAB_B]))
        cls.u1, cls.u2 = [u["invoice"] for u in units_of(cls.c)]

    def test_b00_invariants(self):
        self.invariants(self.c)
        self.assertEqual([self.u1["status"], self.u2["status"]], ["PARSED", "PARSED"])

    def test_b11_supplier_and_customer_per_invoice(self):
        self.assertEqual(vals(party(self.u1, "SUPPLIER", "name")), ["Alpha Traders Pvt Ltd"])
        self.assertEqual(vals(party(self.u1, "SUPPLIER", "gstin")), ["27AAACA1111A1Z5"])
        self.assertEqual(vals(party(self.u1, "BUYER", "name")), ["Kappa Mills"])
        self.assertEqual(vals(party(self.u2, "SUPPLIER", "name")), ["Beta Electricals"])
        self.assertEqual(vals(party(self.u2, "SUPPLIER", "gstin")), ["29BBBCB2222B1Z7"])
        self.assertEqual(vals(party(self.u2, "BUYER", "name")), ["Sigma Agro"])
        self.assertEqual(vals(party(self.u1, "BUYER", "gstin")), ["27KKKKK4444K1Z1"])
        self.assertEqual(vals(party(self.u2, "BUYER", "gstin")), ["33SSSSS5555S1Z2"])
        self.assertEqual({r["role_status"] for r in party(self.u1, "SUPPLIER", "gstin")}, {E})   # labelled on its line
        for inv in (self.u1, self.u2):
            for recs in inv["parties"].values():
                for r in recs:
                    self.assertEqual(r["membership"], E)                 # each from its own document's source
        self.assertEqual(own(self.u1, "invoice_number"), ["AT/301"])
        self.assertEqual(own(self.u2, "invoice_number"), ["BE-302"])
        self.assertEqual(own(self.u2, "invoice_date"), ["12-04-2026"])

    def test_b12_competing_gstins_never_chosen_by_position(self):
        a = ["Alpha Traders Pvt Ltd", "GSTIN: 27AAACA1111A1Z5", "GSTIN: 24AAACA1111A2Z3", "TAX INVOICE",
             "Invoice No: AT/401", "Invoice Date: 02-04-2026", "Buyer: Kappa Mills",
             "Sl | Description | Qty | Rate | Amount", "1 | Motor 5 HP | 2 | 1000 | 2000", "",
             "Grand Total: 2000", "Authorised Signatory"]
        c = card(write_pdf(T / "b12.pdf", [a, INV_B]))
        self.invariants(c)
        inv = units_of(c)[0]["invoice"]
        readings = {x["value"] for x in inv["tax_identifier_readings"]}
        self.assertEqual(readings, {"27AAACA1111A1Z5", "24AAACA1111A2Z3"})       # both kept
        self.assertNotIn(E, {r["role_status"] for r in party(inv, "SUPPLIER", "gstin")})
        self.assertTrue(all(r["competing"] for r in party(inv, "SUPPLIER", "gstin")))
        self.assertTrue(any("COMPETING_TAX_IDENTIFIERS" in x for x in inv["review"]))
        self.assertNotIn("29BBBCB2222B1Z7", readings)                              # the next invoice's never

    def test_b13_missing_particulars_never_borrowed(self):
        bare = ["TAX INVOICE", "Invoice No: ZZ-9", "Invoice Date: 15-04-2026", "Sl | Description | Qty | Rate | Amount",
                "1 | Fan | 1 | 700 | 700", "", "Grand Total: 700", "Authorised Signatory"]
        c = card(write_pdf(T / "b13.pdf", [LAB_A, bare]))
        self.invariants(c)
        inv = units_of(c)[1]["invoice"]
        self.assertEqual(inv["parties"], {})                              # nothing printed, nothing supplied
        self.assertEqual(inv["tax_identifier_readings"], [])
        self.assertEqual(own(inv, "invoice_number"), ["ZZ-9"])

    def test_b14_independent_item_rows(self):
        self.assertEqual(descriptions(self.u1), ["Motor 5 HP", "Cable"])
        self.assertEqual(descriptions(self.u2), ["Starter", "Free sample", "Labour charges"])

    def test_b15_independent_tax_summaries(self):
        self.assertEqual(summary(self.u1, "CGST_TOTAL"), ["225"])
        self.assertEqual(summary(self.u1, "SGST_TOTAL"), ["225"])
        self.assertEqual(summary(self.u2, "CGST_TOTAL"), ["108"])
        self.assertEqual(summary(self.u2, "SGST_TOTAL"), ["108"])

    def test_b16_independent_totals(self):
        self.assertEqual(summary(self.u1, "GRAND_TOTAL"), ["2950"])
        self.assertEqual(summary(self.u2, "GRAND_TOTAL"), ["1416"])
        for inv, page in ((self.u1, 1), (self.u2, 2)):
            for x in inv["summary_readings"]:
                self.assertEqual((x["locator"]["page"], x["membership"]), (page, E))
        # no total is selected or authorised: readings only
        self.assertNotIn("selected_total", self.u1)

    def test_b17_zero_valued_item_kept(self):
        free = [ln["fields"] for ln in self.u2["lines"] if ln["fields"].get("description", {}).get("value") == "Free sample"]
        self.assertEqual((free[0]["rate"]["value"], free[0]["amount"]["value"]), ("0", "0"))

    def test_b18_missing_quantity_never_one(self):
        lab = [ln["fields"] for ln in self.u2["lines"] if ln["fields"].get("description", {}).get("value") == "Labour charges"]
        self.assertEqual(lab[0]["amount"]["value"], "300")
        self.assertNotIn("quantity", lab[0])
        self.assertNotIn("rate", lab[0])

    def test_b19_carry_forward_is_not_a_total(self):
        p1 = invoice_text(number="GP-31", date="07-04-2026", items=[(1, "Pump", 1, 5000, 5000)],
                          totals=[("Total c/f", "5000")], closing=False, page_no=(1, 2), **GAMMA, **KAPPA)
        p2 = ["Gamma Pumps LLP", "TAX INVOICE", "Invoice No: GP-31", "B/F: 5000", "Sl | Description | Qty | Rate | Amount",
              "2 | Impeller | 2 | 750 | 1500", "", "CGST @9%: 585", "SGST @9%: 585", "Grand Total: 7670",
              "Page 2 of 2", "Authorised Signatory"]
        c = card(write_pdf(T / "b19.pdf", [p1, p2, INV_B]))
        self.invariants(c)
        inv = units_of(c)[0]["invoice"]
        self.assertEqual(vals(inv["carry_forward"]), ["5000"])
        self.assertEqual(inv["carry_forward"][0]["summary_role"], "CARRY_FORWARD")
        self.assertNotIn("5000", vals(inv["summary_readings"]))
        # B20: the final summary printed on the continuation page belongs to the same invoice
        self.assertEqual(summary(inv, "GRAND_TOTAL"), ["7670"])
        self.assertEqual({x["locator"]["page"] for x in inv["summary_readings"]}, {2})
        self.assertEqual({x["membership"] for x in inv["summary_readings"]}, {E})
        self.assertEqual(units_of(c)[0]["pages"], [1, 2])

    def test_b21_identical_values_in_two_invoices_stay_two_records(self):
        a = invoice_text(number="GP-41", date="01-05-2026", items=[(1, "Valve", 1, 900, 900)],
                         totals=[("Grand Total", "900")], **GAMMA, **KAPPA)
        b = invoice_text(number="GP-42", date="01-05-2026", items=[(1, "Valve", 1, 900, 900)],
                         totals=[("Grand Total", "900")], **GAMMA, **KAPPA)
        c = card(write_pdf(T / "b21.pdf", [a, b]))
        self.invariants(c)
        t1, t2 = [summary(u["invoice"], "GRAND_TOTAL") for u in units_of(c)]
        self.assertEqual((t1, t2), (["900"], ["900"]))
        f1, f2 = [[x["fact_id"] for x in u["invoice"]["summary_readings"] if x["summary_role"] == "GRAND_TOTAL"]
                  for u in units_of(c)]
        self.assertNotEqual(f1, f2)                                       # distinct source records, never deduplicated
        self.assertEqual(LU(c)["relationships"], [])

    def test_b22_no_financial_authority_from_units(self):
        for inv in (self.u1, self.u2):
            for d in inv["diagnostics"]:
                self.assertEqual(d["kind"], "UNVERIFIED_DIAGNOSTIC")
                self.assertIn(d["authorization"], ("UNRESOLVED", "RESTRICTED", "NOT_AUTHORIZED", None))
            for k, v in inv["calculation_authorization"].items():
                self.assertNotIn(v["status"], ("AUTHORIZED", "PASS", "MISMATCH"), k)
            self.assertIn(inv["calculation_authorization"]["LINE_ARITHMETIC"]["restriction"],
                          ("LINE_ARITHMETIC_AUTHORITY_RESTRICTED",))


# ══ C: continuation, workbooks, repeated documents, competing membership, containment, contamination ════════════
WB_A = [["Alpha Traders Pvt Ltd"], ["TAX INVOICE"], ["Invoice No:", "AT/501"], ["Invoice Date:", "01-06-2026"],
        ["Buyer:", "Kappa Mills"], ["Sl", "Description", "Qty", "Rate", "Amount"], [1, "Motor 5 HP", 2, 1000, 2000],
        [2, "Cable", 10, 50, 500], [], ["Grand Total", "", "", "", 2500], ["Authorised Signatory"]]
WB_B = [["Beta Electricals"], ["TAX INVOICE"], ["Invoice No:", "BE-502"], ["Invoice Date:", "02-06-2026"],
        ["Buyer:", "Sigma Agro"], ["Sl", "Description", "Qty", "Rate", "Amount"], [1, "Starter", 1, 900, 900], [],
        ["Grand Total", "", "", "", 900], ["Authorised Signatory"]]


def unit_values(c, u):
    """Every value the unit's own readings reference (particulars, parties, lines, summary, carry-forward)."""
    inv = u["invoice"]
    out = [x["value"] for g in list(inv.get("particulars", {}).values()) + list(inv.get("parties", {}).values())
           for x in g if x.get("reading_role") != "REFERENCE_TO_OTHER_DOCUMENT"]
    out += [f["value"] for ln in inv.get("lines", []) for f in ln["fields"].values()]
    out += [x["value"] for x in inv.get("summary_readings", []) + inv.get("carry_forward", [])]
    return set(map(str, out))


class C_ContinuationWorkbookContainment(Common, unittest.TestCase):
    def per_unit(self, c, expected):
        """expected: [(identifier, sheet or None, descriptions, grand total)] in unit order."""
        us = units_of(c)
        self.assertEqual(len(us), len(expected))
        for u, (ident, sheet, desc, total) in zip(us, expected):
            self.assertEqual(vals(u["identifiers"]), [ident])
            if sheet is not None:
                self.assertEqual(u["sheets"], [sheet])
            self.assertEqual(descriptions(u["invoice"]), desc)
            self.assertEqual(summary(u["invoice"], "GRAND_TOTAL"), [total])
            self.assertEqual(u["boundary_status"], E)

    def test_c21_two_invoices_one_worksheet(self):
        c = card(write_xlsx(T / "c21.xlsx", [dict(name="Invoices", grid=rows_grid(WB_A + [[], []] + WB_B))]))
        self.invariants(c)
        self.per_unit(c, [("AT/501", "Invoices", ["Motor 5 HP", "Cable"], "2500"),
                          ("BE-502", "Invoices", ["Starter"], "900")])
        rows = [[(s["native_rows"], m["status"]) for s in LU(c)["spans"] for m in s["memberships"]
                 if m["unit_id"] == u["unit_id"]] for u in units_of(c)]
        # the native rows of each printed document; the second one's letterhead row follows the first one's closing
        self.assertEqual(rows, [[([1, 11], E)], [([14, 14], C), ([15, 23], E)]])
        self.assertTrue(all(u["regions"] for u in units_of(c)))            # bound to P2.2 regions, not copied

    def test_c22_invoices_on_separate_worksheets(self):
        c = card(write_xlsx(T / "c22.xlsx", [dict(name="Inv A", grid=rows_grid(WB_A)),
                                              dict(name="Inv B", grid=rows_grid(WB_B))]))
        self.invariants(c)
        self.per_unit(c, [("AT/501", "Inv A", ["Motor 5 HP", "Cable"], "2500"), ("BE-502", "Inv B", ["Starter"], "900")])
        self.assertEqual(sorted(LU(c)["streams"]), ["sheet:Inv A", "sheet:Inv B"])

    def test_c23_c26_working_sheet_and_hidden_sheet(self):
        work = {"A1": "Working - summary of claim", "A2": "Invoice AT/501 value", "B2": ("='Inv A'!E10", 2500),
                "A3": "Less salvage", "B3": 200, "A4": "Net", "B4": ("=B2-B3", 2300)}
        c = card(write_xlsx(T / "c23.xlsx", [dict(name="Inv A", grid=rows_grid(WB_A)), dict(name="Working", grid=work),
                                              dict(name="Notes", grid={"A1": "internal note", "A2": "do not print"},
                                                   state="hidden")]))
        lu = self.invariants(c)
        self.assertEqual(len(lu["units"]), 1)                              # a working sheet is not an invoice
        uid = lu["units"][0]["unit_id"]
        free = {x["sheet"]: x for x in lu["unassigned"]}
        self.assertEqual(set(free), {"Working", "Notes"})                  # read, kept, owned by no unit
        self.assertEqual(free["Working"]["related_units"], [uid])           # via the native formula reference only
        self.assertNotIn("related_units", free["Notes"])                   # hidden, unrelated: never attached
        rel = [r for r in lu["relationships"] if r["kind"] == "UNASSIGNED_REGION_REFERENCES_UNIT"]
        self.assertEqual([(r["to_unit"], r["status"]) for r in rel], [(uid, C)])
        hidden = [s for s in c["workbook"]["sheets"] if s["name"] == "Notes"][0]
        self.assertEqual(hidden["visibility"], "hidden")                   # P2.2 representation unchanged
        self.assertNotIn("2300", unit_values(c, lu["units"][0]))            # the working's figures are not the invoice's
        wfacts = [f for f in c["facts"] if (f.get("ref") or {}).get("sheet") == "Working"]
        self.assertTrue(wfacts)
        for f in wfacts:
            self.assertEqual(units.membership(c, f), [])

    def test_c24_hierarchical_headers_and_workbook_unchanged(self):
        a = WB_A[:5] + [["Sl", "Description", "Qty", "Value", ""], ["", "", "", "Rate", "Amount"]] + WB_A[6:]
        path = write_xlsx(T / "c24.xlsx", [dict(name="Inv", grid=rows_grid(a + [[], []] + WB_B))])
        c = card(path)
        self.invariants(c)
        self.assertEqual([vals(u["identifiers"]) for u in units_of(c)], [["AT/501"], ["BE-502"]])
        with patch.object(units, "analyse_units", lambda *a, **k: None):
            base = card(path)
        wb = lambda x: {k: v for k, v in x["full_extraction"]["workbook"].items() if k != "binding"}
        self.assertEqual(wb(base), wb(c))                                       # P2.2 structures unchanged
        self.assertEqual([t["quality"].get("header_hierarchy") for t in base["full_extraction"]["tables"]],
                         [t["quality"].get("header_hierarchy") for t in c["full_extraction"]["tables"]])

    def test_c25_side_by_side_invoices_identical_headings(self):
        g = rows_grid(WB_A)
        g.update(rows_grid(WB_B, first_col=8))
        c = card(write_xlsx(T / "c25.xlsx", [dict(name="Side", grid=g)]))
        self.invariants(c)
        self.per_unit(c, [("AT/501", "Side", ["Motor 5 HP", "Cable"], "2500"), ("BE-502", "Side", ["Starter"], "900")])
        self.assertEqual([u["columns"] for u in units_of(c)], [[1, 7], [8, 16384]])
        a, b = units_of(c)
        self.assertFalse(unit_values(c, a) & {"Starter", "Sigma Agro", "BE-502", "900"})
        self.assertFalse(unit_values(c, b) & {"Motor 5 HP", "Kappa Mills", "AT/501", "2500"})
        # a cell of lane B never belongs to lane A, by the one containment check
        h7 = [f for f in c["facts"] if (f.get("ref") or {}).get("cell") == "H7"]
        self.assertTrue(h7)
        for f in h7:
            self.assertEqual([m["unit_id"] for m in units.membership(c, f)], [b["unit_id"]])

    def test_c25b_side_by_side_without_blank_separator_not_established(self):
        g = rows_grid(WB_A)
        g.update(rows_grid(WB_B, first_col=6))
        g["F15"] = "x"
        c = card(write_xlsx(T / "c25b.xlsx", [dict(name="Tight", grid=g)]))
        lu = self.invariants(c)
        self.assertEqual([u["columns"] for u in lu["units"]], [[1, 5], [6, 16384]])
        self.assertTrue(any(x["code"] == "SIDE_BY_SIDE_SEPARATION_NOT_ESTABLISHED" for x in lu["limitations"]))
        self.assertEqual({u["start_status"] for u in lu["units"]}, {C})           # lanes kept, never established
        self.assertEqual(lu["membership_counts"][E], 0)

    def test_c27_malformed_native_table_metadata(self):
        sheets = [dict(name="Inv", grid=rows_grid(WB_A + [[], []] + WB_B),
                       tables=[("Broken", "Z9:A1", ["Sl", "Description"])])]
        c = card(write_xlsx(T / "c27.xlsx", sheets))
        self.invariants(c)
        self.assertEqual([vals(u["identifiers"]) for u in units_of(c)], [["AT/501"], ["BE-502"]])
        nt = c["full_extraction"]["workbook"]["native_tables"]
        self.assertEqual([t["name"] for t in nt], ["Broken"])
        self.assertNotEqual(nt[0]["geometry"]["status"], "VALID")             # the P2.2 finding is kept, never repaired

    def test_c_csv_and_docx_multi_invoice(self):
        c = card(write_csv(T / "cc.csv", [[str(x) for x in r] for r in WB_A + [[]] + WB_B]))
        self.invariants(c)
        self.per_unit(c, [("AT/501", None, ["Motor 5 HP", "Cable"], "2500"), ("BE-502", None, ["Starter"], "900")])
        d = card(write_docx(T / "cd.docx", [
            "Alpha Traders Pvt Ltd", "TAX INVOICE", "Invoice No: AT/601", "Invoice Date: 05-06-2026", "Buyer: Kappa Mills",
            [["Sl", "Description", "Qty", "Rate", "Amount"], ["1", "Motor 5 HP", "2", "1000", "2000"]],
            "Grand Total: 2000", "Authorised Signatory", "Beta Electricals", "TAX INVOICE", "Invoice No: BE-602",
            "Invoice Date: 06-06-2026", "Buyer: Sigma Agro",
            [["Sl", "Description", "Qty", "Rate", "Amount"], ["1", "Starter", "1", "900", "900"]],
            "Grand Total: 900", "Authorised Signatory"]))
        self.invariants(d)
        self.per_unit(d, [("AT/601", None, ["Motor 5 HP"], "2000"), ("BE-602", None, ["Starter"], "900")])
        # the DOCX table cell of the second document is the second document's (native cell id kept)
        cells = {ln["fields"]["description"]["fact_id"] for ln in units_of(d)[1]["invoice"]["lines"]}
        cref = {f["ref"]["cell"] for f in d["facts"] if f["fact_id"] in cells}
        self.assertEqual(cref, {"t2r2c2"})

    def test_c_same_page_pdf(self):
        c = card(write_pdf(T / "csp.pdf", [INV_A + INV_B]))
        self.invariants(c)
        self.assertEqual([(vals(u["identifiers"]), u["pages"]) for u in units_of(c)], [(["AT/101"], [1]), (["BE-77"], [1])])
        self.assertEqual(summary(units_of(c)[1]["invoice"], "GRAND_TOTAL"), ["900"])

    def test_d28_repeated_representation(self):
        orig = invoice_text(title="TAX INVOICE (ORIGINAL FOR RECIPIENT)", number="AT/101", date="01-04-2026", items=IT_A,
                            totals=[("Grand Total", "2950")], **ALPHA, **KAPPA)
        dup = invoice_text(title="TAX INVOICE (DUPLICATE FOR TRANSPORTER)", number="AT/101", date="01-04-2026",
                           items=IT_A, totals=[("Grand Total", "2950")], **ALPHA, **KAPPA)
        c = card(write_pdf(T / "d28.pdf", [orig, dup]))
        lu = self.invariants(c)
        self.assertEqual(len(lu["units"]), 2)                               # never discarded, never merged
        self.assertEqual([u["copy_markers"] for u in lu["units"]], [["ORIGINAL FOR RECIPIENT"],
                                                                     ["DUPLICATE FOR TRANSPORTER"]])
        rel = [r for r in lu["relationships"] if r["kind"] == "CONTINUATION_OR_REPEAT_CANDIDATE"]
        self.assertEqual(len(rel), 1)
        self.assertIn("REPEATED_REPRESENTATION", rel[0]["competing"])
        self.assertIn("COPY_MARKER:DUPLICATE FOR TRANSPORTER", rel[0]["evidence"])
        self.assertEqual(lu["units"][1]["start_status"], U)
        t = [x["fact_id"] for u in lu["units"] for x in u["invoice"]["summary_readings"] if x["summary_role"] == "GRAND_TOTAL"]
        self.assertEqual(len(set(t)), 2)                                    # two printed records of 2950, both kept

    def test_d29_credit_note_references_invoice(self):
        cn = ["Alpha Traders Pvt Ltd", "GSTIN: 27AAACA1111A1Z5", "CREDIT NOTE", "Credit Note No: CN-5",
              "Date: 10-04-2026", "Against Invoice No: AT/101 dated 01-04-2026", "Buyer: Kappa Mills",
              "Reason: short supply of cable returned to supplier", "Sl | Description | Qty | Rate | Amount",
              "1 | Cable returned | 4 | 50 | 200", "", "Total Credit: 200", "Authorised Signatory"]
        c = card(write_pdf(T / "d29.pdf", [INV_A, cn]))
        lu = self.invariants(c)
        inv_u, cn_u = lu["units"]
        self.assertEqual((cn_u["document_type"], vals(cn_u["identifiers"])), ("CREDIT_NOTE", ["CN-5"]))
        self.assertEqual(own(cn_u["invoice"], "invoice_number"), ["CN-5"])
        refs = [x for x in cn_u["invoice"]["particulars"]["invoice_number"]
                if x.get("reading_role") == "REFERENCE_TO_OTHER_DOCUMENT"]
        self.assertEqual(vals(refs), ["AT/101"])                             # quoted, kept, labelled
        rel = [r for r in lu["relationships"] if r["kind"] == "REFERENCES_DOCUMENT"]
        self.assertEqual([(r["from_unit"], r["to_unit"], r["status"]) for r in rel],
                         [(cn_u["unit_id"], inv_u["unit_id"], C)])
        self.assertEqual(descriptions(inv_u["invoice"]), ["Motor 5 HP", "Cable"])   # never merged

    def test_d31_text_side_by_side_competing_membership(self):
        side = ["TAX INVOICE | TAX INVOICE", "Invoice No: AT/701 | Invoice No: BE-702", "Motor | 2000 | Starter | 900",
                "Authorised Signatory | Authorised Signatory"]
        c = card(write_txt(T / "d31.txt", side))
        lu = self.invariants(c)
        self.assertEqual([u["start_status"] for u in lu["units"]], [U, U])
        self.assertEqual({u["invoice"]["reason"] for u in lu["units"]}, {"UNIT_SOURCE_NOT_SEPARABLE"})
        self.assertEqual(lu["unassigned"][0]["status"], U)
        self.assertEqual(sorted(lu["unassigned"][0]["candidates"]), sorted(u["unit_id"] for u in lu["units"]))
        self.assertEqual(lu["membership_counts"][E], 0)                     # nothing established for either
        self.assertTrue(lu["membership_counts"][U] > 0)

    def test_d32_unreadable_page_inside_bundle(self):
        c = card(write_pdf(T / "d32.pdf", [INV_A[:12], [], INV_B], blank_pages=[1]))
        lu = self.invariants(c)
        self.assertEqual(lu["units"][0]["end_status"], U)
        self.assertTrue(any(x["code"] == "UNREADABLE_PAGE_IN_OR_AFTER_SPAN" for x in lu["units"][0]["limitations"]))
        self.assertIn(dict(page=2, sheet="", status="UNPROCESSED", candidates=[],
                           reason="PAGE_NOT_READ (no cached transcription)"), lu["unassigned"])

    def test_c_cover_letter_never_absorbed(self):
        cover = ["Kappa Mills", "To the Surveyor", "Please find enclosed the invoices for the damaged motor and starter.",
                 "We request early settlement of the claim lodged with the insurer.", "Yours faithfully"]
        c = card(write_pdf(T / "ccl.pdf", [cover, INV_A, INV_B]))
        lu = self.invariants(c)
        self.assertEqual([u["pages"] for u in lu["units"]], [[2], [3]])
        self.assertEqual([(x["page"], x["status"]) for x in lu["unassigned"]], [(1, units.UNASSIGNED)])

    # §23 contamination list, on one bundle
    def test_c_contamination_prevention(self):
        q = ["Gamma Pumps LLP", "QUOTATION", "Quotation No: Q-55", "Quotation Date: 12-04-2026", "To: Kappa Mills",
             "Sl | Description | Qty | Rate | Amount", "1 | Replacement pump | 1 | 5200 | 5200", "", "Total: 5200",
             "Authorised Signatory"]
        c = card(write_pdf(T / "c23x.pdf", [LAB_A, LAB_B, q]))
        lu = self.invariants(c)
        a, b, qu = lu["units"]
        va, vb, vq = unit_values(c, a), unit_values(c, b), unit_values(c, qu)
        self.assertFalse(vb & {"Alpha Traders Pvt Ltd", "27AAACA1111A1Z5", "AT/301", "2950", "225"})
        self.assertFalse(va & {"Beta Electricals", "29BBBCB2222B1Z7", "BE-302", "1416", "108"})
        self.assertNotIn("5200", va | vb)                                    # a quotation amount is never invoiced
        self.assertEqual(qu["invoice"]["parse_class"], "QUOTATION")
        index = lu["memberships"]
        for u in (a, b):
            for ln in u["invoice"]["lines"]:
                owners = {m["unit_id"] for f in ln["fields"].values() for m in index[f["fact_id"]]}
                self.assertEqual(owners, {u["unit_id"]})                    # quantity and rate of one line, one unit
            for x in u["invoice"]["summary_readings"]:
                self.assertEqual({m["unit_id"] for m in index[x["fact_id"]]}, {u["unit_id"]})
        self.assertNotIn("Description", descriptions(a["invoice"]) + descriptions(b["invoice"]))

    def test_c_containment_refuses_tampered_membership(self):
        c = card(write_txt(T / "ctamper.txt", ["TAX INVOICE | TAX INVOICE", "Invoice No: AT/1 | Invoice No: B/2",
                                               "Authorised Signatory"] + INV_A))
        lu = LU(c)
        fid, mem = next((k, v) for k, v in lu["memberships"].items() if v and v[0]["status"] == U)
        lu["memberships"][fid] = [dict(unit_id=mem[0]["unit_id"], status=E)]        # a forged stored claim
        bad = units.verify_card(c)
        self.assertTrue(any(x["fact_id"] == fid and x["actual"] == U for x in bad))
        fact = next(f for f in c["facts"] if f["fact_id"] == fid)
        self.assertNotIn(E, {m["status"] for m in units.membership(c, fact)})   # consumers re-derive, never trust
        other = dict(fact, source_hash="0" * 64)
        self.assertEqual(units.membership(c, other), [])                       # another document's fact: none


# ══ D: canonical GEF, consumers, cache, history and logical-unit lineage ═════════════════════════════════════════
import hashlib  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import zipfile  # noqa: E402

from backend.docint import chat, gef, schemas, service  # noqa: E402

QUOTE = ["Gamma Pumps LLP", "QUOTATION", "Quotation No: Q-55", "Quotation Date: 12-04-2026", "To: Kappa Mills",
         "Sl | Description | Qty | Rate | Amount", "1 | Replacement pump | 1 | 5200 | 5200", "", "Total: 5200",
         "Authorised Signatory"]
ARCHIVE = Path(os.environ.get("DOCINT_P2_2_ACCEPTED_ARCHIVE", r"D:\ClaimBrain_review\docint_p2_2_final_geometry_acceptance"
                              r"_20261206\frozen_reviewed_source.zip"))
H = lambda x: hashlib.sha256(schemas.canonical_json(x).encode()).hexdigest()


def no_quotation_title():
    """An EARLIER segmentation that did not know a quotation title (a parser / rules revision)."""
    return [patch.object(units, "_TITLE_RE", [(t, r) for t, r in units._TITLE_RE if t != "QUOTATION"]),
            patch.object(units, "UNITS_VERSION", "docint-units-0.9-test")]


class D_GefConsumersLifecycle(Common, unittest.TestCase):
    def setUp(self):
        self.store = Path(tempfile.mkdtemp(prefix="p23_store_", dir=T))
        os.environ["DOCINT_DIR"] = str(self.store)

    def docs(self, *ps, names=None):
        return [dict(name=(names[i] if names else p.name), path=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                for i, p in enumerate(ps)]

    def store_json(self, case):
        return json.loads(Path(service.store_path(case)).read_text(encoding="utf-8"))

    # -- GEF ------------------------------------------------------------------------------------------------------
    def test_d_gef_unit_entities_and_no_cross_invoice_conflict(self):
        c = card(write_pdf(T / "dg.pdf", [INV_A, INV_B]))
        ev, links = gef.to_evidence(c, "case-g")
        self.assertEqual(len(ev), len(c["facts"]))                        # one EvidenceFact per card fact, no copies
        self.assertEqual(set(links), {f["fact_id"] for f in c["facts"]})
        a, b = units_of(c)
        by_val = {}
        for e in ev:
            if e.fact_key == "docint.invoice_number":
                by_val[e.value] = e
        self.assertEqual(by_val["AT/101"].entity_id, "invoice-unit:" + a["unit_id"])
        self.assertEqual(by_val["BE-77"].entity_id, "invoice-unit:" + b["unit_id"])
        self.assertIn("logical_unit:%s:%s" % (a["unit_id"], E), by_val["AT/101"].provenance_chain)
        for e in ev:                                                       # a marker never upgrades verification
            mem = [x for x in e.provenance_chain if x.startswith("logical_unit:")]
            if e.entity_id.startswith("invoice-unit:"):
                self.assertEqual(mem, ["logical_unit:%s:%s" % (e.entity_id.split(":", 1)[1], E)])
        res = gef.case_evidence([c], "case-g")
        for g in res["conflicts"]:
            vals_ = {f.value for f in res["facts"] if f.conflict_group == g}
            self.assertFalse({"AT/101", "BE-77"} <= vals_)                 # two documents' numbers: never one conflict
        single = card(write_pdf(T / "dg1.pdf", [INV_A]))
        ev1, _ = gef.to_evidence(single, "case-g")
        self.assertFalse(any(e.entity_id.startswith("invoice-unit:") for e in ev1))   # single document unchanged
        side = card(write_txt(T / "dgs.txt", ["TAX INVOICE | TAX INVOICE", "Invoice No: AT/701 | Invoice No: BE-702",
                                              "Authorised Signatory | Authorised Signatory"]))
        evs, _ = gef.to_evidence(side, "case-g")
        self.assertFalse(any(e.entity_id.startswith("invoice-unit:") for e in evs))   # unresolved: never promoted
        self.assertTrue(any(x.endswith(":" + U) for e in evs for x in e.provenance_chain if x.startswith("logical_unit:")))

    # -- HTTP, chat, reader ---------------------------------------------------------------------------------------
    def test_d_http_full_bulk_compact_chat_reader(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from components.document_analysis import build_view
        up = T / "uploads"
        case = "p23-consumers"
        (up / case).mkdir(parents=True, exist_ok=True)
        bundle = write_pdf(up / case / "bundle.pdf", [INV_A, INV_B, QUOTE])
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(T / "consumer_store"), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                TestClient(app) as client:
            full = client.get("/docint/%s/document" % case, params={"name": bundle.name})
            bulk = client.get("/docint/" + case)
            compact = client.get("/docint/" + case, params={"persist": False})
        self.assertEqual([r.status_code for r in (full, bulk, compact)], [200] * 3)
        self.assertEqual(provider.call_count, 0)
        c = full.json()
        (T / "raw_full_response.json").write_text(json.dumps(c, indent=1, default=str), encoding="utf-8")
        (T / "raw_bulk_response.json").write_text(json.dumps(bulk.json(), indent=1, default=str), encoding="utf-8")
        full_lu = c["full_extraction"]["logical_units"]
        self.assertEqual([vals(u["identifiers"]) for u in full_lu["units"]], [["AT/101"], ["BE-77"], ["Q-55"]])
        self.assertTrue(full_lu["memberships"])                              # the full card carries the index
        for resp in (bulk.json(), compact.json()):
            cv = resp["cards"][0]
            self.assertNotIn("full_extraction", cv)
            lu = cv["logical_units"]
            self.assertEqual([u["document_type"] for u in lu["units"]], ["TAX_INVOICE", "TAX_INVOICE", "QUOTATION"])
            self.assertNotIn("memberships", lu)                               # compact: no per-fact index
            self.assertEqual(lu["binding"]["filename"], "bundle.pdf")
            facts = {f["fact_id"]: f for f in c["facts"]}
            for u in lu["units"]:                                              # every compact reading retrievable
                inv = u.get("invoice") or {}
                for g in list((inv.get("particulars") or {}).values()) + list((inv.get("parties") or {}).values()):
                    for r in g:
                        self.assertEqual(str(facts[r["fact_id"]]["value"]), str(r["value"]))
        ents = {e["value"]: e["entity_id"] for e in c["evidence_facts"] if e["fact_key"] == "docint.invoice_number"}
        self.assertEqual(ents["AT/101"], "invoice-unit:" + full_lu["units"][0]["unit_id"])
        md = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.assertIn("Documents inside this file", md)
        for x in ("AT/101", "BE-77", "Q-55", "never proof of purchase"):
            self.assertIn(x, md)
        self.assertIn("no figure is verified", md)
        v = build_view(c)
        self.assertEqual([x["identifier"] for x in v["logical_units"]], ["AT/101", "BE-77", "Q-55"])
        u2 = {x["value"] for x in v["unit_readings"] if x["unit"] == "2"}
        self.assertIn("BE-77", u2)
        self.assertFalse(u2 & {"AT/101", "Alpha Traders Pvt Ltd", "Q-55"})

    # -- cache, migration, history and lineage --------------------------------------------------------------------
    def test_d33_d34_d38_genuine_migration_from_accepted_p2_2(self):
        if not ARCHIVE.exists():
            self.skipTest("accepted P2.2 source archive not present (%s)" % ARCHIVE)
        src = T / "p22src"
        if not src.exists():
            with zipfile.ZipFile(ARCHIVE) as z:
                z.extractall(src, [n for n in z.namelist() if n.startswith("backend/")])
        bundle = write_pdf(T / "m_bundle.pdf", [INV_A, INV_B])
        single = write_pdf(T / "m_single.pdf", [INV_A])
        docs = self.docs(bundle, single)
        script = (
            "import sys, os, json, types\n"
            "sys.path.insert(0, %r)\n"
            "import backend.env_loader as e; e.load_project_env = lambda *a, **k: None\n"
            "from backend.docint import service, schemas\n"
            "assert not os.path.exists(os.path.join(%r, 'backend', 'docint', 'units.py'))\n"
            "r = service.analyse_documents('p23mig', json.loads(%r), ocr_reader=lambda _: None)\n"
            "ev = r['reconciliation']['active_evidence_ids']\n"
            "service.register_derived_dependency('p23mig', 'approved-report', 'REPORT', ev[:3], report=True,"
            " metadata={'approved': True})\n"
            "print(json.dumps(dict(rules=schemas.DOCINT_RULES_VERSION, schema=schemas.DOCINT_SCHEMA_VERSION)))\n"
        ) % (str(src), str(src), json.dumps(docs))
        env = dict(os.environ, DOCINT_DIR=str(self.store), PYTHONPATH=str(src))
        out = subprocess.run([sys.executable, "-I", "-c", script], cwd=str(src), env=env, capture_output=True, text=True,
                             timeout=600)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        self.assertEqual(json.loads(out.stdout.strip().splitlines()[-1]),
                         dict(rules="docint-rules-1.26", schema="docint-1.4"))     # genuinely the accepted P2.2 code
        path = Path(service.store_path("p23mig"))
        accepted = path.read_bytes()
        old_st = json.loads(accepted)
        old_cards = {n: H(r["card"]) for n, r in old_st["documents"].items()}
        self.assertFalse(any("logical_units" in r["card"] for r in old_st["documents"].values()))
        ro = service.analyse_documents("p23mig", docs, persist=False, ocr_reader=lambda _: None)
        self.assertEqual(path.read_bytes(), accepted)                              # a read never writes
        self.assertEqual(sorted(ro["stats"]["analysed"]), ["m_bundle.pdf", "m_single.pdf"])   # stale never served
        rw = service.analyse_documents("p23mig", docs, ocr_reader=lambda _: None)
        st = self.store_json("p23mig")
        cur = {c["identification"]["name"]: c for c in rw["cards"]}
        self.assertEqual(len(cur["m_bundle.pdf"]["logical_units"]["units"]), 2)
        for name, rec in st["documents"].items():
            v = st["document_versions"][rec["version_id"]]
            self.assertEqual([h["rules_version"] for h in v["analysis_history"]][-2:],
                             ["docint-rules-1.26", schemas.DOCINT_RULES_VERSION])
            self.assertEqual(H(v["analysis_history"][-2]["card"]), old_cards[name])   # accepted card byte-for-byte
            self.assertEqual(v["analysis_history"][-1]["units_version"], units.UNITS_VERSION)
            lin = v["unit_lineage"][-1]
            self.assertEqual(lin["state"], "FIRST_INTERPRETATION")
            self.assertEqual(sorted(x["unit_id"] for x in lin["units"]),
                             sorted(u["unit_id"] for u in rec["card"]["logical_units"]["units"]))
            self.assertTrue(v["mapping_lineage"])
        dep = st["reconciliation"]["derived_dependencies"]["approved-report"]
        self.assertEqual(dep["metadata"]["approved"], True)                         # never rewritten
        self.assertEqual(dep["status"], "STALE_DUE_TO_NEW_EVIDENCE")              # approved output stales, kept
        self.migration_dependency_status = dep["status"]
        (T / "migration_dependency_status.txt").write_text(dep["status"], encoding="utf-8")
        before = path.read_bytes()
        again = service.analyse_documents("p23mig", docs, ocr_reader=lambda _: None)
        self.assertEqual(sorted(again["stats"]["reused"]), ["m_bundle.pdf", "m_single.pdf"])   # compatible reuse
        self.assertEqual(path.read_bytes(), before)
        st2 = self.store_json("p23mig")
        for name, rec in st2["documents"].items():
            v = st2["document_versions"][rec["version_id"]]
            self.assertEqual(H(service.history_card(st2, v["version_id"], -2)), old_cards[name])
        with patch.object(units, "UNITS_VERSION", "docint-units-changed"):          # the units version stales a card
            r = service.analyse_documents("p23mig", docs, persist=False, ocr_reader=lambda _: None)
        self.assertEqual(sorted(r["stats"]["analysed"]), ["m_bundle.pdf", "m_single.pdf"])

    def test_d35_d36_boundary_change_split_and_merge_lineage(self):
        p = write_pdf(T / "dl.pdf", [INV_A, QUOTE])
        docs = self.docs(p)
        with no_quotation_title()[0], no_quotation_title()[1]:
            r1 = service.analyse_documents("p23lin", docs, ocr_reader=lambda _: None)
        old_units = [u["unit_id"] for u in r1["cards"][0]["logical_units"]["units"]]
        self.assertEqual(len(old_units), 1)                                          # earlier reading: one document
        r2 = service.analyse_documents("p23lin", docs, ocr_reader=lambda _: None)
        new_units = [u["unit_id"] for u in r2["cards"][0]["logical_units"]["units"]]
        self.assertEqual(len(new_units), 2)
        st = self.store_json("p23lin")
        v = st["document_versions"][r2["cards"][0]["document_version_id"]]
        lin = v["unit_lineage"][-1]
        self.assertEqual(lin["state"], "LINEAGE")
        self.assertEqual({x["unit_id"]: (x["status"], x["previous_ids"]) for x in lin["units"]},
                         {u: ("SPLIT", old_units) for u in new_units})
        hist = service.history_card(st, v["version_id"], -2)                         # the earlier reading kept
        self.assertEqual([u["unit_id"] for u in hist["logical_units"]["units"]], old_units)
        with no_quotation_title()[0], no_quotation_title()[1]:
            service.analyse_documents("p23lin", docs, ocr_reader=lambda _: None)
        st = self.store_json("p23lin")
        lin = st["document_versions"][v["version_id"]]["unit_lineage"][-1]
        self.assertEqual([(x["unit_id"], x["status"], x["previous_ids"]) for x in lin["units"]],
                         [(old_units[0], "MERGED", sorted(new_units))])
        self.assertEqual(len(st["document_versions"][v["version_id"]]["analysis_history"]), 3)

    def test_d37_replace_remove_reappear_and_equal_bytes(self):
        a = write_pdf(T / "r1.pdf", [INV_A, INV_B])
        r1 = service.analyse_documents("p23rr", self.docs(a, names=["bundle.pdf"]), ocr_reader=lambda _: None)
        vid1 = r1["cards"][0]["document_version_id"]
        b_changed = invoice_text(number="BE-77", date="03-04-2026", items=IT_B, totals=[("Grand Total", "950")],
                                 **BETA, **SIGMA)
        b = write_pdf(T / "r2.pdf", [INV_A, b_changed])
        r2 = service.analyse_documents("p23rr", self.docs(b, names=["bundle.pdf"]), ocr_reader=lambda _: None)
        st = self.store_json("p23rr")
        self.assertEqual(st["document_versions"][vid1]["status"], "SUPERSEDED")
        old = st["document_versions"][vid1]["analysis_history"][-1]["card"]
        self.assertEqual(summary(old["logical_units"]["units"][1]["invoice"], "GRAND_TOTAL"), ["900"])
        self.assertEqual(summary(r2["cards"][0]["logical_units"]["units"][1]["invoice"], "GRAND_TOTAL"), ["950"])
        self.assertEqual(old["logical_units"]["binding"]["document_version_id"], vid1)
        r3 = service.analyse_documents("p23rr", [], ocr_reader=lambda _: None)
        self.assertEqual(r3["stats"]["dropped"], ["bundle.pdf"])
        vid2 = r2["cards"][0]["document_version_id"]
        st = self.store_json("p23rr")
        self.assertEqual(st["document_versions"][vid2]["status"], "REMOVED")
        self.assertIn("logical_units", st["document_versions"][vid2]["analysis_history"][-1]["card"])
        r4 = service.analyse_documents("p23rr", self.docs(b, names=["bundle.pdf"]), ocr_reader=lambda _: None)
        self.assertEqual(r4["cards"][0]["document_version_id"], vid2)                 # the same version reappears
        self.assertEqual(r4["cards"][0]["logical_units"]["binding"]["document_version_id"], vid2)
        twin = T / "r_twin.pdf"
        twin.write_bytes(a.read_bytes())
        r5 = service.analyse_documents("p23tw", self.docs(a, twin), ocr_reader=lambda _: None)
        x, y = sorted(r5["cards"], key=lambda c: c["identification"]["name"])
        self.assertEqual([u["unit_id"] for u in x["logical_units"]["units"]],
                         [u["unit_id"] for u in y["logical_units"]["units"]])          # one immutable content
        self.assertNotEqual(x["logical_units"]["binding"]["document_version_id"],
                            y["logical_units"]["binding"]["document_version_id"])      # two bound instances
        self.assertEqual((x["logical_units"]["binding"]["filename"], y["logical_units"]["binding"]["filename"]),
                         ("r1.pdf", "r_twin.pdf"))

    def test_d39_approved_report_stale_and_manual_correction_kept(self):
        a = write_pdf(T / "ap.pdf", [INV_A, INV_B])
        first = service.analyse_documents("p23ap", self.docs(a, names=["bundle.pdf"]), ocr_reader=lambda _: None)
        ev = first["reconciliation"]["active_evidence_ids"]
        service.register_derived_dependency("p23ap", "approved-report", "REPORT", ev[:3], report=True,
                                            metadata={"approved": True, "text": "Flood due to Cyclone Arnab."})
        findings = first["reconciliation"]["findings"]
        fid = next(iter(findings)) if findings else None
        if fid:
            service.update_finding_state("p23ap", fid, "RESOLVED", "surveyor reviewed", "surveyor:test")
        path = Path(service.store_path("p23ap"))
        hist_before = H(json.loads(path.read_text(encoding="utf-8"))["reconciliation"].get("evidence_history"))
        b = write_pdf(T / "ap2.pdf", [INV_A, invoice_text(number="BE-77", date="03-04-2026", items=IT_B,
                                                          totals=[("Grand Total", "990")], **BETA, **SIGMA)])
        service.analyse_documents("p23ap", self.docs(b, names=["bundle.pdf"]), ocr_reader=lambda _: None)
        st = self.store_json("p23ap")
        dep = st["reconciliation"]["derived_dependencies"]["approved-report"]
        self.assertEqual(dep["status"], "STALE_DUE_TO_NEW_EVIDENCE")
        self.assertEqual({k: dep["metadata"][k] for k in ("approved", "text")},
                         {"approved": True, "text": "Flood due to Cyclone Arnab."})            # never rewritten
        if fid:
            hist = st["reconciliation"]["findings"][fid]["history"]
            self.assertTrue(any(h["actor"] == "surveyor:test" and h["status"] == "RESOLVED" for h in hist))
        snaps = [x for v in st["reconciliation"]["evidence_history"].values() for x in v]
        self.assertTrue(snaps and all("fact" in x or x.get("fact_ref") for x in snaps))
        self.assertNotEqual(hist_before, H(st["reconciliation"]["evidence_history"]))


if __name__ == "__main__":
    groups = [a for a in sys.argv[1:] if a in ("A", "B", "C", "D")]
    loader_ = unittest.TestLoader()
    suite = unittest.TestSuite()
    for name, obj in sorted(globals().items()):
        if isinstance(obj, type) and issubclass(obj, unittest.TestCase) and (not groups or name[0] in groups):
            suite.addTests(loader_.loadTestsFromTestCase(obj))
    res = unittest.TextTestRunner(verbosity=1).run(suite)
    print("CHECKS RUN: %d, FAILURES: %d, ERRORS: %d" % (res.testsRun, len(res.failures), len(res.errors)))
    sys.exit(0 if res.wasSuccessful() else 1)
