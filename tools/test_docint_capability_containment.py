"""DOCINT-1A/B/C fail-closed capability containment (rules 1.8), offline, synthetic, bounded.

Verifies CONTAINMENT, not parser coverage: each restricted capability (A-E) keeps its source evidence and can no
longer emit automatic authority, through the ACTUAL entry points (analysis.analyse_document -> card, compact card
service.card_view, gef.case_evidence, chat.render_summary) and the direct helpers a caller could reach.
  A  a missing printed item amount is never derived (q x r) for document totals
  B  line quantity x rate is verified only under a completely interpreted pricing basis
  C  a header after ANY earlier data in the document is a candidate unless declared or an exact repeat
  D  every potentially material region of the document is inside the item-set scope
  E  STATED_TOTAL_COMPONENTS needs positive completeness of its printed components
  G  the gate: direct helpers fail closed; consumers never exceed the card; cache versions moved
Supported controls (printed amounts, explicit zero, true mismatch, markdown / <th> / repeated headers, explicit
zero round-off, document-initial header) must stay usable. Source truth is written here from the source text.
Run: venv\\Scripts\\python.exe tools\\test_docint_capability_containment.py
"""
import hashlib
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.docint import analysis, chat, gef, invoice, schemas, service, tables  # noqa: E402
from tools._docint_restricted import restricted_relation, context_relation, context_authorized, scope_restricted, context_coverage  # noqa: E402  (rules 1.11)

GOOD = ("PASS", "PASS_ROUNDED")
FINALS = ("SUM_OF_LINES", "GRAND_TOTAL", "PAYABLE_VS_COMPUTED")
CHECKS = {"n": 0}


def doc(text, name="c.txt"):
    pages = [dict(page=i + 1, text=p, method="txt", sheet="", structured=False, ocr_required=False,
                  ocr_available=False) for i, p in enumerate(text.split("\f"))]
    return dict(name=name, sha256=hashlib.sha256((name + text).encode()).hexdigest(), modality="text", grids=[],
                abstained=[], pages=pages)


def inv(head="Unit Price", qty="2 pcs", rate="30.00", amount="", total="60.00", extra="", before="", after=""):
    return ("TAX INVOICE\nSupplier: Boundary Workshop\nInvoice No: CC-1\nCurrency: INR\n" + before +
            "\nDescription | Quantity | %s | Amount\nCeramic bearing | %s | %s | %s\n\nSubtotal: %s\n%sGrand Total: %s\n"
            "Amount Payable: %s\n" % (head, qty, rate, amount, total, extra, total, total) + after)


def card(text, name="c.txt"):
    return analysis.analyse_document(doc(text, name))


def doc_checks(c):
    return [x for x in (c.get("invoice") or {}).get("checks", []) if x["scope"] == "document"]


def line_checks(c):
    return [x for x in (c.get("invoice") or {}).get("checks", []) if x["scope"].startswith("line")]


class Base(unittest.TestCase):
    def ok(self, cond, msg=""):
        CHECKS["n"] += 1
        self.assertTrue(cond, msg)

    def no_item_authority(self, c, why):
        for x in doc_checks(c):
            if x["check"] in FINALS:
                self.ok(x["status"] not in GOOD and x["status"] != "MISMATCH", "%s: %s %s" % (why, x["check"], x["status"]))
                self.ok(x["authorization"]["status"] not in ("AUTHORIZED", "NOT_APPLICABLE"), "%s: %s auth" % (why, x["check"]))
        for ln in (c.get("invoice") or {}).get("lines", []):
            self.ok(ln["amount_basis"] != "DERIVED", why + ": derived amount")

    def consumers_not_more(self, c, why):
        """I12: compact card, GEF and chat carry no authority the card does not."""
        comp = service.card_view(c)
        auth = {x["check"]: x["status"] for x in doc_checks(c)}
        comp_inv = comp.get("invoice") or {}
        for x in comp_inv.get("checks", []):
            if x.get("scope") == "document":
                self.ok(x["status"] == auth.get(x["check"], x["status"]) or x["status"] not in GOOD, why + ": compact")
        ev = gef.case_evidence([c], "containment")
        by_id = {e.source_record_id: e for e in ev["facts"]}
        unresolved = {f["fact_id"] for f in c["facts"] if f.get("semantic_status") in ("UNRESOLVED", "REVIEW")}
        for fid in unresolved:      # every card uncertainty reaches GEF as a semantic tag (never dropped)
            self.ok(fid in by_id and any(t.startswith("semantic:") for t in by_id[fid].provenance_chain),
                    why + ": GEF lost uncertainty of " + fid)
        self.ok(set(ev["links"]) == {f["fact_id"] for f in c["facts"]} or not c["facts"], why + ": GEF lineage")
        text = chat.render_summary(dict(cards=[c], classification_counts={}))
        for x in doc_checks(c):
            if x["check"] in FINALS and x["status"] not in GOOD:
                self.ok("%s PASS" % x["check"] not in text, why + ": chat claims " + x["check"])
        return unresolved


class A_MissingAmount(Base):
    def test_missing_amount_never_derived_through_the_card(self):
        for head, qty in (("Unit Price", "2"), ("Rate per piece", "2 pcs"), ("Rate per unit", "2 pcs"),
                          ("Rate per box of 12 pcs", "2 boxes")):
            c = card(inv(head=head, qty=qty))
            ln = c["invoice"]["lines"][0]
            self.ok(ln["amount_basis"] == "UNRESOLVED", head)
            self.ok(any(m.startswith("ITEM_AMOUNT_DERIVATION_RESTRICTED") for m in ln["unresolved_inputs"]), head)
            # evidence kept: quantity, rate and the printed pricing wording
            self.ok("quantity" in ln["fields"] and "rate" in ln["fields"], head)
            self.ok(ln["fields"]["rate"]["value"] in ("30.00", "30"), head)
            self.ok(ln["fields"]["rate"]["ref"]["line"] is not None, head + ": source row located")
            self.no_item_authority(c, head)
            blk = c["invoice"]["calculation_authorization"]["DOCUMENT_SUBTOTAL"]["blockers"]
            self.ok(any(b["code"] == "ITEM_AMOUNT_UNRESOLVED" for b in blk), head)
            self.consumers_not_more(c, head)

    def test_helper_never_derives_even_with_a_compatible_basis(self):
        d = doc(inv())
        lf = {k: invoice._num_fact(d, "line.1." + k, Decimal(v), invoice._ref(d, dict(page=1, line=6, text="x")))
              for k, v in (("quantity", "2"), ("rate", "30"))}
        compat = dict(status="COMPATIBLE", quantity_units=[], pricing_units=[], unresolved_pricing=[], reason="",
                      derivable=True)
        _, vals = invoice._line_checks(lf, 1, basis_units=compat)
        self.ok(vals["net"] is None and vals["amount_basis"] == "UNRESOLVED", "helper derived a missing amount")
        _, vals = invoice._line_checks(lf, 1)
        self.ok(vals["net"] is None, "helper without evaluation derived")

    def test_printed_amount_control(self):
        c = card(inv(head="Rate per piece", amount="60.00"))
        st = {x["check"]: context_relation(x) for x in doc_checks(c)}   # ORIGINAL: x["status"] (rules 1.11 W3)
        self.ok(all(st.get(k) in GOOD for k in FINALS), str(st))
        self.ok(any(x["check"] == "LINE_AMOUNT" and context_relation(x) in GOOD for x in line_checks(c)), "line check lost")  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
        c = card(inv(head="Unit Price", rate="0.00", amount="0.00", total="0.00"))
        self.ok(all(context_relation(x) in GOOD for x in doc_checks(c) if x["check"] in FINALS),
                "explicit zero lost")   # ORIGINAL: x["status"] in GOOD (rules 1.11 W3)


class B_Pricing(Base):
    UNSUPPORTED = ("Rate per (100 pcs)", "Rate / (100 pcs)", "Rate per -100 pcs", "Rate per 100 pcs", "Rate/100",
                   "Rate per kg per day", "Rate per kg/m", "Rate per kg (INR)", "Rate per USD", "Rate per",
                   "Rate per piece approx", "Rate per [pcs]", "Rate per unit of 5 kg")

    def test_unsupported_expressions_are_unresolved_never_absent(self):
        for h in self.UNSUPPORTED:
            pb = invoice.pricing_basis(h)
            self.ok(pb is not None and pb["status"] == "UNRESOLVED", "%s -> %s" % (h, pb and pb["status"]))
            self.ok(pb["raw"] is not None and pb["reason"], h)

    def test_unsupported_expression_never_verifies_q_x_r_against_printed_amount(self):
        for h in self.UNSUPPORTED[:6]:
            c = card(inv(head=h, amount="60.00"))
            la = [x for x in line_checks(c) if x["check"] == "LINE_AMOUNT"]
            self.ok(la and all(x["status"] == "NOT_CHECKABLE" for x in la), h)
            ln = c["invoice"]["lines"][0]
            self.ok(ln["amount_basis"] == "PRINTED" and ln["unit_basis"]["status"] == "UNRESOLVED", h)
            self.ok(ln["unit_basis"]["unresolved_pricing"][0]["ref"], h + ": header ref kept")

    def test_package_identity_is_unit_and_contents(self):
        t = ("TAX INVOICE\nCurrency: INR\nDescription | Quantity | Rate per box of 12 pcs | Per | Amount\n"
             "Bearing | 2 boxes | 30.00 | box of 24 pcs | 60.00\n\nSubtotal: 60.00\nGrand Total: 60.00\n")
        ln = card(t)["invoice"]["lines"][0]
        self.ok(ln["unit_basis"]["status"] == "UNRESOLVED" and not ln["unit_basis"]["derivable"], "package conflict")
        la = [x for x in line_checks(card(t)) if x["check"] == "LINE_AMOUNT"]
        self.ok(la and la[0]["status"] == "NOT_CHECKABLE", "package conflict verified")

    def test_supported_grammar_and_amount_suffix(self):
        for h, unit in (("Rate per piece", "piece"), ("Rate/kg", "kilogram"), ("Rate (Rs/Kg)", "kilogram"),
                        ("Unit Price (per piece)", "piece"), ("Rate per box of 12 pcs", "box")):
            pb = invoice.pricing_basis(h)
            self.ok(pb["status"] == "SUPPORTED" and pb["unit"] == unit, h)
        self.ok(invoice.pricing_basis("Rate/Unit")["status"] == "GENERIC", "generic")
        self.ok(invoice.pricing_basis("30.00/-") is None, "an amount's /- suffix is not pricing wording")
        c = card(inv(head="Unit Price", rate="30.00/-", amount="61.00", total="61.00"))
        self.ok(any(x["check"] == "LINE_AMOUNT" and context_relation(x) == "MISMATCH" for x in line_checks(c)), "mismatch lost")  # ORIGINAL: status / authorization (rules 1.17 header-context reading)


REG = "Stock Register\nItem code | Condition | Quantity\nZX-19 | Wet | 4\n"


class C_Header(Base):
    def header_of(self, c, word):
        for t in c["full_extraction"]["tables"]:
            for r in t["rows"]:
                for x in r:
                    if x["text"] == word:
                        return t["header_row"] == x["row"], t, x
        self.fail("cell %s missing" % word)

    def test_later_headers_are_candidates_whatever_width_page_or_block(self):
        for name, text in (("trailing_empty", REG + "Replacement | Repair | Stock |\n00519 | Dry | 7 |\n"),
                           ("wider", REG + "Replacement | Repair | Stock | Bin\n00519 | Dry | 7 | B2\n"),
                           ("page", REG + "\f\nReplacement | Repair | Stock\n00519 | Dry | 7\n"),
                           ("page_wider", REG + "\fReplacement | Repair | Stock | Bin\n00519 | Dry | 7 | B2\n"),
                           ("same", REG + "Replacement | Repair | Stock\n00519 | Dry | 7\n")):
            c = card(text, name + ".txt")
            is_head, t, cell = self.header_of(c, "Replacement")
            self.ok(not is_head, name + ": became header")
            for r in t["rows"]:
                for x in r:
                    if x["text"] in ("Replacement", "00519", "Dry"):
                        self.ok(x["semantic_status"] == "UNRESOLVED", "%s: %s %s" % (name, x["text"], x["semantic_status"]))
            # the candidate labels stay visible (own text as candidate, or the established label beside it)
            self.ok(cell["review_reason"] == "POSSIBLE_HEADER" and cell["candidate_header"], name + ": candidate kept")
            texts = [x["text"] for tb in c["full_extraction"]["tables"] for r in tb["rows"] for x in r]
            self.ok("00519" in texts and "7" in texts, name + ": following row lost")
            self.consumers_not_more(c, name)
            led = [l for l in c["full_extraction"]["source_accounting"]["entries"]
                   if (l.get("excerpt") or "").startswith("Replacement")]
            self.ok(bool(led), name + ": ledger entry missing")
            for l in led:
                self.ok(l["materiality"] == "POTENTIALLY_MATERIAL_UNRESOLVED", name + ": candidate header " + l["materiality"])

    def test_context_follows_source_order_not_extraction_order(self):
        # HTML tables are extracted before a page's line tables; the context must still follow the PRINTED order
        c = card(REG + "<table><tr><td>Bin</td><td>Count</td></tr><tr><td>B4</td><td>3</td></tr></table>\n", "o.txt")
        html_t = [t for t in c["full_extraction"]["tables"] if t["kind"] == "html"]
        self.ok(html_t and html_t[0]["header_row"] is None, [(t["kind"], t["header_row"]) for t in c["full_extraction"]["tables"]])
        pipe_t = [t for t in c["full_extraction"]["tables"] if t["kind"] == "pipe"]
        self.ok(pipe_t and pipe_t[0]["header_row"] == 0, "document-initial pipe header lost")

    def test_native_grid_after_data_is_candidate(self):
        d = doc("Stock\n", "g.xlsx")
        d["pages"][0].update(structured=True)
        mk = lambda rows, sheet, page: dict(kind="xlsx", page=page, sheet=sheet,
                                            rows=[[("%s%d" % ("ABC"[j], i + 1), v) for j, v in enumerate(r)]
                                                  for i, r in enumerate(rows)])
        d["grids"] = [mk([["Item code", "Condition", "Quantity"], ["ZX-19", "Wet", 4]], "S1", 1),
                      mk([["Replacement", "Repair", "Stock"], ["00519", "Dry", 7]], "S2", 2)]
        ts = tables.extract_tables(d)
        self.ok(ts[0].header_row == 0, "document-initial grid header (control)")
        self.ok(ts[1].header_row is None, "second grid's first row became a header because it is first")

    def test_declared_and_repeated_headers_stay_supported(self):
        md = "Stock Register\n" + REG.split("\n", 1)[1] + "\n| Code | Description | Quantity |\n|---|---|---|\n| ZX-20 | Bearing | 4 |\n"
        c = card(md, "md.txt")
        is_head, _, _ = self.header_of(c, "Description")
        self.ok(is_head, "markdown-ruled header after data lost")
        th = REG + "<table><tr><th>Code</th><th>Bin</th><th>Count</th></tr><tr><td>ZX-21</td><td>B4</td><td>3</td></tr></table>\n"
        is_head, _, _ = self.header_of(card(th, "th.txt"), "Bin")
        self.ok(is_head, "<th>-declared header lost")
        rep = REG + "\f" + "Item code | Condition | Quantity\nZX-22 | Dry | 5\n"
        c = card(rep, "rep.txt")
        heads = [t["header_row"] for t in c["full_extraction"]["tables"]]
        self.ok(heads == [0, 0], "exact repeated header lost: %s" % heads)
        is_head, _, _ = self.header_of(card(REG, "init.txt"), "Condition")
        self.ok(is_head, "document-initial header lost (retained limitation)")


class D_Scope(Base):
    def test_material_regions_anywhere_stay_in_scope(self):
        cases = {
            "labelled_only": "TAX INVOICE\nCurrency: INR\nItem: Ceramic bearing 2 pcs at 30.00 per 100 pcs\n"
                             "Subtotal: 60.00\nGrand Total: 60.00\nAmount Payable: 60.00\n",
            "before_table": inv(amount="60.00", before="Additional bearing | 2 pcs | 30.00 / 100 pcs |\n"),
            "labelled_before": inv(amount="60.00", before="Extra: bearing set 1 no 15.00\n"),
            "after_total": inv(amount="60.00", after="Additional bearing | 2 pcs | 30.00 / 100 pcs |\n"),
            "text_row_before": inv(amount="60.00", before="Spare kit | quantity pending | rate pending\n"),
        }
        for name, t in cases.items():
            c = card(t, name + ".txt")
            cov = c["invoice"]["item_coverage"]["status"]
            self.ok(cov in ("PARTIAL", "UNRESOLVED"), "%s coverage %s" % (name, cov))
            self.no_item_authority(c, name)
            self.consumers_not_more(c, name)

    def test_unresolved_grid_rows_are_not_excluded_through_their_copies(self):
        # an HTML table (rows located by table + row, its markup lines are copies) whose rows are unresolved
        # candidates (a header after data): the item set is not complete while they are unaccounted
        t = inv(amount="60.00", after="<table><tr><td>Charge</td><td>Status</td><td>Basis</td></tr>"
                                      "<tr><td>Other charges</td><td>pending</td><td>lump sum</td></tr></table>\n")
        c = card(t, "html_rows.txt")
        self.ok(c["invoice"]["item_coverage"]["status"] == "PARTIAL", c["invoice"]["item_coverage"]["status"])
        self.no_item_authority(c, "html_rows")
        self.consumers_not_more(c, "html_rows")

    def test_unrelated_narrative_and_metadata_stay_excluded(self):
        t = inv(amount="60.00", before="Thank you for your business\nPlace of Supply: Delhi\n",
                after="Terms and conditions apply\nAuthorised Signatory\n")
        c = card(t)
        self.ok(context_coverage(c["invoice"]) == "COMPLETE", c["invoice"]["item_coverage"]["status"])  # ORIGINAL: item_coverage status (rules 1.17)
        self.ok(all(context_relation(x) in GOOD for x in doc_checks(c) if x["check"] in FINALS),
                "supported control lost")   # ORIGINAL: x["status"] in GOOD (rules 1.11 W3)


class E_Stated(Base):
    def stated(self, c):
        return [x for x in doc_checks(c) if x["check"] == "STATED_TOTAL_COMPONENTS"]

    def test_pending_components_block_the_identity(self):
        for extra in ("Round off: pending\n", "Discount: pending\n", "Freight: pending\n", "Packing charges: TBD\n",
                      "Other charges: to be advised\n"):
            c = card(inv(head="Rate per 100 pcs", extra=extra), "s.txt")
            st = self.stated(c)
            self.ok(all(x["status"] not in GOOD and x["status"] != "MISMATCH" for x in st), extra)
            self.ok(all(x["authorization"]["status"] == "UNRESOLVED" and "STATED_COMPONENT_UNRESOLVED" in
                        x["authorization"]["blockers"] for x in st), extra)
            # the scope-level projection (compact card / chat) never shows the blocked identity as authorised
            auth = c["evidence_authority"]["invoice"]["authorization"]
            self.ok(auth["STATED_TOTAL"] == "UNRESOLVED", (extra, auth))
            self.ok("STATED_TOTAL AUTHORIZED" not in chat.render_summary(dict(cards=[c], classification_counts={})), extra)
        c = card(inv(head="Rate per 100 pcs", before="Discount: pending\n"), "s2.txt")
        self.ok(all(x["status"] not in GOOD for x in self.stated(c)), "pending discount above the subtotal")

    def test_supported_independent_identity_controls(self):
        for extra in ("", "Round off: 0.00\n"):
            c = card(inv(head="Rate per 100 pcs", extra=extra), "z.txt")
            st = self.stated(c)
            # ORIGINAL: every stated check PASS + AUTHORIZED and the compact STATED_TOTAL "AUTHORIZED".
            # Rules 1.11 (W3): withheld by the restriction alone; underneath the identity is complete (AUTHORIZED).
            self.ok(st and all(context_relation(x) in GOOD for x in st), "stated control lost: %r" % extra)
            self.ok(c["evidence_authority"]["invoice"]["authorization"]["STATED_TOTAL"] == "UNRESOLVED", extra)
            self.ok(scope_restricted(c["invoice"]["calculation_authorization"]["STATED_TOTAL"], "AUTHORIZED"), extra)
        # a scope with no computed identity is never reported as authorised
        c = card(inv(head="Rate per piece", amount="60.00"), "n.txt")
        auth = c["evidence_authority"]["invoice"]["authorization"]
        # ORIGINAL: auth["STATED_TOTAL"] == auth["STATED_COMPONENTS"] == "NOT_APPLICABLE" -- rules 1.11: restricted
        # (UNRESOLVED), the underlying NOT_APPLICABLE kept
        full = c["invoice"]["calculation_authorization"]
        self.ok(auth["STATED_TOTAL"] == "UNRESOLVED" and auth["STATED_COMPONENTS"] == "UNRESOLVED", auth)
        self.ok(scope_restricted(full["STATED_TOTAL"], "NOT_APPLICABLE")
                and scope_restricted(full["STATED_COMPONENTS"], "NOT_APPLICABLE"), full)

    def test_adjacent_candidate_tax_table_never_authoritative(self):
        t = ("TAX INVOICE\nCurrency: INR\nDescription | Quantity | Rate | Amount\nBearing | 1 | 30.00 | 30.00\n"
             "HSN | TAXABLE | CGST | SGST\n8536 | 30.00 | 2.70 | 2.70\n\nSubtotal: 30.00\nGrand Total: 35.40\n")
        c = card(t, "hsn.txt")
        for x in self.stated(c):
            self.ok(x["status"] not in GOOD + ("MISMATCH",), "candidate tax table: stated %s" % x["status"])
        self.no_item_authority(c, "hsn")

    def test_gate_fails_closed_without_completeness_evaluation(self):
        c = card(inv(head="Rate per 100 pcs"))
        self.ok(any(context_relation(x) in GOOD for x in self.stated(c)), "control")   # ORIGINAL: x["status"]
        d = doc(inv(head="Rate per 100 pcs"))
        ts = tables.extract_tables(d)
        parsed = invoice.parse_invoice(d, ts)
        self.ok(any(x["check"] == "STATED_TOTAL_COMPONENTS" for x in parsed["checks"]), "parse path")
        sub = invoice._num_fact(d, "total.subtotal", Decimal(60), invoice._ref(d, dict(page=1, line=9, text="x")))
        gt = invoice._num_fact(d, "total.grand_total", Decimal(60), invoice._ref(d, dict(page=1, line=10, text="y")))
        blk = invoice._stated_prerequisites([], {}, [], [sub], [gt])
        self.ok(blk and blk[0]["code"] == "STATED_COMPONENT_UNRESOLVED", "no records must fail closed")
        chk = invoice._check("STATED_TOTAL_COMPONENTS", "document", Decimal(60), gt, [sub], "f")
        invoice._authorize([chk], [], "PARTIAL", [], dict(state="NO_TAX_EVIDENCE"), [], [], dict(blockers=[]))
        self.ok(chk.status == "NOT_CHECKABLE" and chk.authorization["status"] == "UNRESOLVED",
                "a caller that never evaluated completeness kept the identity")


class G_Versions(Base):
    def test_cache_identity_moved(self):
        # ORIGINAL (rules 1.8): == "docint-rules-1.8". Rules 1.9 (canonical source accountability) moves the cache
        # identity: a 1.8 card may hold authority the 1.9 accounting withdraws.
        # Rules 1.10 (exact source-unit authority) moves it again: a 1.9 card may hold authority 1.10 withdraws.
        # ORIGINAL (rules 1.10): "docint-rules-1.10" / "docint-invoice-1.11". Rules 1.11 (extraction-first isolation)
        # moves it again: a 1.10 card may hold document-wide authority the restriction withdraws.
        # ORIGINAL (rules 1.12): the rules 1.12 / invoice 1.13 / tables 1.11 pins; DOCINT-P1 (CSV intake, metadata-row header,
        # ISLA header / column aliases, GSTIN party candidates, source inventory) moves the cache identity again.
        self.ok(schemas.DOCINT_RULES_VERSION == "docint-rules-1.27", schemas.DOCINT_RULES_VERSION)  # ORIGINAL: 1.16; rules 1.19 version pin, was "docint-rules-1.18"; rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.ok(invoice.PARSER_VERSION == "docint-invoice-1.21", invoice.PARSER_VERSION)  # ORIGINAL: "docint-invoice-1.17" (rules 1.17 version pin); rules 1.19 version pin, was "docint-invoice-1.19"; rules 1.20 version pin, was "docint-invoice-1.20"
        self.ok(tables.EXTRACTOR_VERSION == "docint-tables-1.20", tables.EXTRACTOR_VERSION)  # ORIGINAL: "docint-tables-1.15" (rules 1.17 version pin); P2.1 version pin, was "docint-tables-1.16"; P2.1 conservative closure version pin, was "docint-tables-1.17"; universal analyser D-001 version pin, was "docint-tables-1.18"; universal analyser final closure D-002 version pin, was "docint-tables-1.19"


if __name__ == "__main__":
    r = unittest.main(exit=False, verbosity=2).result
    print("CAPABILITY CONTAINMENT CHECKS: %d" % CHECKS["n"])
    sys.exit(0 if r.wasSuccessful() else 1)
