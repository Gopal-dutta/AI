"""DOCINT-1A/B/C unified authority: the architectural invariants I1-I10, offline, synthetic.

ONE source-accountability result governs every dependent calculation and projection:
`accounting.region_records` (stages 1-4) -> `accounting.scope_view` (the invoice item-set scope, via
`invoice._item_scope`) -> `invoice.calculation_prerequisites` (shared by `_doc_checks` and `_authorize`)
-> `accounting.source_ledger` / `analysis.evidence_authority` / `service.card_view` / chat / GEF.
Run: venv\\Scripts\\python.exe tools\\test_docint_unified_authority.py
"""
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.docint import accounting, analysis, chat, gef, invoice, service, tables  # noqa: E402
from tools._docint_restricted import restricted_relation, context_relation, context_authorized, scope_restricted, context_coverage, context_scope_restricted  # noqa: E402  (rules 1.11)

GOOD = ("PASS", "PASS_ROUNDED")
CHECKS = {"n": 0}


def doc(text, name="ua.txt", pages=None):
    pages = pages or text.split("\n\f\n")
    return dict(name=name, sha256=hashlib.sha256(json.dumps(pages).encode()).hexdigest(), modality="text",
                grids=[], abstained=[], pages=[dict(page=i + 1, text=t, method="txt", sheet="", ocr_required=False,
                                                   ocr_available=False) for i, t in enumerate(pages)])


HEAD = "TAX INVOICE\nSupplier: Larch Instruments\nInvoice No: LI-9\nCurrency: INR\n\n"
ITEMS = "Description | Quantity | Unit Price | Amount\nGraphite seal | 3 | 12.00 | 36.00\n\n"
TOT = "Subtotal: 36.00\nGrand Total: 36.00\nAmount Payable: 36.00"


def card(text, pages=None):
    return analysis.analyse_document(doc(text, pages=pages))


def final(c):
    return [x for x in c["invoice"]["checks"] if x["check"] in ("GRAND_TOTAL", "PAYABLE_VS_COMPUTED")]


class Base(unittest.TestCase):
    def ok(self, cond, msg=""):
        CHECKS["n"] += 1
        self.assertTrue(cond, msg)

    def consistent(self, c):
        """I3 + I10 on every document check of a card."""
        for x in (c.get("invoice") or {}).get("checks", []):
            a = x["authorization"]
            self.ok(a.get("basis"), "authorization without basis: %s" % x["check_id"])
            if x["scope"] != "document":
                continue
            if a["status"] in ("INCOMPLETE", "UNRESOLVED", "CONTRADICTED"):
                self.ok(x["status"] not in GOOD, "withheld scope kept PASS: %s" % x["check_id"])
                self.ok(a["blockers"], "withheld without blocker: %s" % x["check_id"])
            if a["status"] in ("INCOMPLETE", "UNRESOLVED"):
                self.ok(x["status"] == "NOT_CHECKABLE", "unauthorized arithmetic kept a result: %s" % x["check_id"])
            if x["status"] == "NOT_CHECKABLE":
                self.ok(a["status"] not in ("AUTHORIZED", "NOT_APPLICABLE"),
                        "NOT_CHECKABLE but %s: %s" % (a["status"], x["check_id"]))
            for ev in a.get("evidence", []):
                # Rules 1.11: DOCUMENT_WIDE_AUTHORITY_RESTRICTED is a CAPABILITY restriction carried with its explicit
                # reason, not an evidence blocker -- it cites no fact by design (ORIGINAL: no such exemption).
                self.ok(ev["fact_ids"] or ev["refs"] or ev["check_ids"] or ev["code"].startswith("ITEM_COVERAGE")
                        or ev["code"] == "TAX_TREATMENT_CONTRADICTED"
                        or ev["code"] == "DOCUMENT_WIDE_AUTHORITY_RESTRICTED", "untraceable blocker %s" % ev)
            if a["blockers"] and "DOCUMENT_WIDE_AUTHORITY_RESTRICTED" in a["blockers"]:
                self.ok(any("capability restriction" in r for r in a["reasons"]), "restriction without its reason")


class I1_SharedAccountability(Base):
    """I1 / I2 / I6: material evidence anywhere after the item table -- after totals, on a later page,
    colon-labelled -- is in the completeness decision; the ledger and the calculation read ONE disposition."""

    CASES = {
        "after_grand_total_page": (HEAD + ITEMS + TOT, "Additional billable items\nResidual actuator | 38.00"),
        "after_total_same_page": (HEAD + ITEMS + TOT + "\n\nFurther items to be billed\nResidual actuator | 38.00", None),
        "colon_label_row": (HEAD + ITEMS + "Additional billable actuator: | 38.00\n\n" + TOT, None),
        "colon_label_line": (HEAD + ITEMS + "Additional billable actuator: 38.00\n\n" + TOT, None),
        "words_not_figures": (HEAD + ITEMS + TOT, "Residual actuator | quantity pending"),
        "aligned_no_figures": (HEAD + ITEMS + TOT, "Residual actuator      unknown      unconfirmed      pending"),
        "intermediate_subtotal": (HEAD + ITEMS + "Subtotal: 36.00\nResidual actuator | 38.00\nGrand Total: 36.00", None),
        "appendix": (HEAD + ITEMS + TOT, "Appendix A: components of this invoice\nResidual actuator | 38.00"),
    }

    def test_material_rows_block_and_ledger_agrees(self):
        for name, (p1, p2) in self.CASES.items():
            with self.subTest(name):
                c = card(None, pages=[p1] + ([p2] if p2 else []))
                inv = c["invoice"]
                self.ok(inv["item_coverage"]["status"] == "PARTIAL", name)
                self.ok(not any(x["status"] in GOOD for x in final(c)), name)
                self.ok("Residual actuator" in json.dumps(inv["item_coverage"]["unresolved_rows"])
                        or "Additional billable actuator" in json.dumps(inv["item_coverage"]["unresolved_rows"]), name)
                led = c["full_extraction"]["source_accounting"]
                scope = inv["item_coverage"]["scope_dispositions"]
                for e in led["entries"]:          # ledger disposition == the scope view's, record for record
                    k = "%s:%s:%s" % (e["ref"]["page"], e["ref"]["line"], e.get("part", 0))
                    if e["ref"]["line"] is not None and scope.get(k, [""])[0] == "UNRESOLVED_MATERIAL":
                        self.ok(e["disposition"] == "INVOICE_SCOPE_UNRESOLVED"
                                and e["materiality"] == "POTENTIALLY_MATERIAL_UNRESOLVED", (name, e))
                self.ok(all(led["invariants"].values()), name)
                self.consistent(c)

    def test_exclusions_carry_scope_reasons(self):
        c = card(HEAD + ITEMS + TOT + "\n\nBank: State Bank, A/c No: 33114455, IFSC: SBIN0001122\n"
                 "Terms: payment within 30 days\nAuthorised Signatory")
        # ORIGINAL (rules <= 1.10): item coverage COMPLETE ("metadata footer must not abstain") and
        #   self.ok(final(c)[0]["status"] in GOOD)
        # Rules 1.11 (W5): a metadata label never proves a free-text value -- the combined bank line (several values
        # in one unit) and 'Terms: payment within 30 days' are UNRESOLVED; 'Authorised Signatory' stays excluded.
        units = {u[0]: (u[1], e["excerpt"]) for e in c["full_extraction"]["source_accounting"]["entries"]
                 for u in e.get("units") or []}
        self.ok(any(d == "UNRESOLVED_MATERIAL" and x.startswith("Bank: State Bank") for d, x in units.values()), units)
        self.ok(any(d == "UNRESOLVED_MATERIAL" and x.startswith("Terms: payment") for d, x in units.values()), units)
        self.ok(any(d == "EXCLUDED_FURNITURE" and x.startswith("Authorised Signatory") for d, x in units.values()),
                units)
        self.ok(final(c)[0]["status"] not in GOOD)
        for k, (d, why) in c["invoice"]["item_coverage"]["scope_dispositions"].items():
            if d.startswith("EXCLUDED_"):
                self.ok(why, "exclusion without reason %s" % k)
        self.consistent(c)

    def test_adding_unresolved_evidence_never_increases_certainty(self):   # I6
        base = card(HEAD + ITEMS + TOT)
        more = card(HEAD + ITEMS + TOT + "\n\nResidual actuator | 38.00")
        rank = {"PASS": 2, "PASS_ROUNDED": 2, "MISMATCH": 2, "NOT_CHECKABLE": 0}
        for a, b in zip(final(base), final(more)):
            self.ok(rank[b["status"]] <= rank[a["status"]])

    def test_scope_view_is_the_only_completeness_source(self):
        src = (Path(__file__).resolve().parents[1] / "backend/docint/invoice.py").read_text(encoding="utf-8")
        self.ok("def _item_region(" not in src, "a second item-region classifier exists")
        self.ok("accounting.scope_view(" in src and "accounting.region_records(" in src)
        asrc = (Path(__file__).resolve().parents[1] / "backend/docint/analysis.py").read_text(encoding="utf-8")
        self.ok("records=records" in asrc and "source_ledger(doc, tables, unstructured, labelled_lines, inv, records)" in asrc)


class I5_SemanticAuthority(Base):
    """I5: vocabulary alone never makes a header authoritative; candidate headers stay unresolved."""

    def test_stock_label_word_rows(self):
        rows = [["Item", "Condition", "Quantity"], ["Borosilicate cradle", "Damp", "3"],
                ["Replacement", "Repair", "Stock"], ["Woven sleeve", "Dry", "7"]]
        renders = {
            "pipe": "\n".join(" | ".join(r) for r in rows),
            "markdown": "\n".join(["| " + " | ".join(rows[0]) + " |", "|---|---|---|"] + ["| " + " | ".join(r) + " |" for r in rows[1:]]),
            "aligned": "\n".join("".join(v.ljust(28) for v in r[:-1]) + r[-1] for r in rows),
        }
        for k, body in renders.items():
            with self.subTest(k):
                c = card("Stock Register\n" + body)
                for t in c["full_extraction"]["tables"]:
                    for ri, row in enumerate(t["rows"]):
                        texts = [x["text"] for x in row]
                        if "Replacement" in texts:
                            self.ok(t["header_row"] != ri, "data row promoted to header (%s)" % k)
                        if "Replacement" in texts or "Woven sleeve" in texts:
                            self.ok(all(x["semantic_status"] != "SUPPORTED" for x in row if x["text"]),
                                    "unsupported authority (%s) %s" % (k, texts))

    def test_markdown_rule_supports_a_new_header(self):
        body = ("| Item | Condition | Quantity |\n|---|---|---|\n| Cradle | Damp | 3 |\n"
                "| Station | Temperature | Reading |\n|---|---|---|\n| North | 41 | 7 |")
        c = card("Stock Register\n" + body)
        t = [t for t in c["full_extraction"]["tables"] if any(x["text"] == "North" for r in t["rows"] for x in r)][0]
        north = [x for r in t["rows"] for x in r if x["text"] == "41"][0]
        self.ok(north["semantic_status"] == "SUPPORTED" and north["semantic_header"] == "Temperature",
                "a structurally supported header keeps its authority")

    def test_invoice_header_collision_blocks(self):
        c = card(HEAD + ITEMS + "Repair | Quantity | Rate | Value\nLathe coupling | 1 | 29.00 | 29.00\n\n" + TOT)
        u = json.dumps(c["invoice"]["item_coverage"]["unresolved_rows"])
        self.ok("Repair" in u and "Lathe coupling" in u)
        self.ok(not any(x["status"] in GOOD for x in final(c)))
        self.consistent(c)

    def test_qualified_tax_is_not_authoritative(self):
        for line in ("GST: 0.00 (applicability to be confirmed)", "GST: 6.00 (subject to confirmation)",
                     "GST: 0.00 (if applicable)", "Tax amount: 24.00, subject to confirmation"):
            with self.subTest(line):
                c = card(HEAD + ITEMS + line + "\n" + TOT)
                q = [f for f in c["facts"] if f.get("semantic_role") in ("TAX_TOTAL", "CGST_TOTAL")]
                self.ok(not q, "qualified tax became confirmed tax: %s" % line)
                self.ok(c["invoice"]["tax_state"]["state"] == "UNRESOLVED", line)
                self.ok(not any(x["status"] in GOOD for x in final(c)), line)
                self.consistent(c)


class I3_AuthorizationConsistency(Base):
    BASE = HEAD + "Description | Quantity | Unit Price | Amount\nCobalt shim | 3 | 20.00 | 60.00\n\n"

    def test_missing_material_inputs_block_explicitly(self):
        for name, tail, code in (
                ("taxable_charge", "Freight (taxable): 10.00\nGrand Total: 70.00", "CHARGE_TAX_INPUT_UNRESOLVED"),
                ("inclusive_charge", "Freight (tax inclusive): 10.00\nGrand Total: 70.00", "CHARGE_TAX_INPUT_UNRESOLVED"),
                ("taxable_discount", "Discount (taxable): 2.00\nGrand Total: 58.00", "DISCOUNT_TAX_INPUT_UNRESOLVED"),
                ("unknown_charge", "Freight: 10.00\nGrand Total: 70.00", "CHARGE_TAX_INPUT_UNRESOLVED")):
            with self.subTest(name):
                c = card(self.BASE + tail)
                g = [x for x in c["invoice"]["checks"] if x["check"] == "GRAND_TOTAL"][0]
                self.ok(g["status"] == "NOT_CHECKABLE" and g["authorization"]["status"] == "UNRESOLVED", name)
                self.ok(code in g["authorization"]["blockers"], (name, g["authorization"]))
                self.consistent(c)

    def test_supported_controls_and_mismatch(self):                      # I7
        for tail, want in (("Freight (non-taxable): 10.00\nGrand Total: 70.00", GOOD),
                           ("Round off: -0.10\nGrand Total: 59.90", GOOD),
                           ("Subtotal: 60.00\nGrand Total: 64.63", ("MISMATCH",)),
                           ("Prices exclusive of GST\nGST @ 10%: 6.00\nGrand Total: 66.00", GOOD),
                           ("GST: 0.00\nGrand Total: 60.00", GOOD),
                           ("Prices inclusive of GST\nGrand Total: 60.00", GOOD)):
            with self.subTest(tail):
                c = card(self.BASE + tail)
                g = [x for x in c["invoice"]["checks"] if x["check"] == "GRAND_TOTAL"][0]
                # ORIGINAL: self.ok(g["status"] in want, ...) -- rules 1.11 (W3): read through the diagnostic
                self.ok(context_relation(g) in want, (tail, g["status"], g["note"]))
                self.consistent(c)

    def test_exclusive_open_tax_abstains_but_subtotal_checks(self):
        c = card(self.BASE + "All prices exclusive of GST.\nSubtotal: 60.00\nGrand Total: 60.00")
        checks = {x["check"]: x for x in c["invoice"]["checks"]}
        self.ok(context_relation(checks["SUM_OF_LINES"]) in GOOD)   # ORIGINAL: ["status"] in GOOD (rules 1.11 W3)
        self.ok(checks["GRAND_TOTAL"]["status"] == "NOT_CHECKABLE")
        self.consistent(c)

    def test_upstream_contradiction(self):
        c = card(HEAD + "Prices exclusive of GST\nITEM | QTY | RATE | Taxable Amount | GST Rate\nRotor | 2 | 50.00 | "
                 "100.00 | 18%\n\nTaxable Total: 900.00\nGST: 18.00\nGrand Total: 118.00")
        checks = {x["check"]: x for x in c["invoice"]["checks"]}
        # ORIGINAL: TAXABLE_TOTAL_VS_BASE status == "MISMATCH"; TAX / GRAND_TOTAL authorization "CONTRADICTED".
        # Rules 1.11 (W3): every document scope is withheld (UNRESOLVED); the contradiction is kept underneath: the
        # UPSTREAM_CONTRADICTED blocker on the check and the scope's unrestricted status CONTRADICTED.
        self.ok(context_relation(checks["TAXABLE_TOTAL_VS_BASE"]) == "MISMATCH")
        auth = c["invoice"]["calculation_authorization"]
        for n, sc in (("TAX_TOTAL_VS_LINES", "TAX"), ("GRAND_TOTAL", "FINAL_PAYABLE")):
            self.ok(checks[n]["status"] == "NOT_CHECKABLE" and checks[n]["authorization"]["status"] == "UNRESOLVED"
                    and "UPSTREAM_CONTRADICTED" in checks[n]["authorization"]["blockers"], n)
            self.ok(context_scope_restricted(auth[sc], "CONTRADICTED"), (n, auth[sc].get("unrestricted_status")))  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
        self.consistent(c)

    def test_one_prerequisite_record(self):
        src = (Path(__file__).resolve().parents[1] / "backend/docint/invoice.py").read_text(encoding="utf-8")
        # ORIGINAL (rules <= 1.16): "len(abstained_rows), prereq)" -- rules 1.17 passes the rows that are NOT header-context
        # candidates (`calc_rows`); candidate rows stay in coverage / accountability, their figures in the diagnostics
        self.ok("prereq = calculation_prerequisites(" in src and "len(calc_rows), prereq)" in src
                and "total_readings,\n                               prereq, line_withheld)" in src)
        # ORIGINAL (rules <= 1.10): "total_readings,\n                               prereq)" -- rules 1.11 passes the
        # per-line withholding record to the same ONE gate call


class I4_Projection(Base):
    """I4 / I9: compact card, bulk view, chat and GEF keep the uncertainty the full analysis holds."""

    def test_compact_and_chat_keep_uncertainty(self):
        c = card("Stock Register\nItem | Condition | Quantity\nMolybdenum bush | Damp | 3\n"
                 "Replacement kit | Inspection pending | Awaiting count\nWoven sleeve | Dry | 7")
        full = sum(1 for t in c["full_extraction"]["tables"] for r in t["rows"] for x in r
                   if x["semantic_status"] == "UNRESOLVED")
        v = service.card_view(c)
        self.ok(full > 0)
        self.ok(sum(t["semantic"]["unresolved_cells"] for t in v["tables"]) == full)
        self.ok(sum(t["unresolved_cells"] for t in v["evidence_authority"]["tables"]) == full)
        self.ok(any("semantic" in r for r in v["review_points"]))
        self.ok("Semantic reliability UNRESOLVED" in chat.render_summary(dict(cards=[c], classification_counts={})))
        ev = gef.case_evidence([c], "ua")
        self.ok(sum("semantic:UNRESOLVED" in f.provenance_chain for f in ev["facts"]) == full)
        self.ok(set(f["fact_id"] for f in c["facts"]) <= set(ev["links"]))

    def test_compact_invoice_authority(self):
        c = card(HEAD + ITEMS + TOT + "\n\nResidual actuator | 38.00")
        a = service.card_view(c)["evidence_authority"]["invoice"]
        # ORIGINAL: a["authorization"]["FINAL_PAYABLE"] == "INCOMPLETE" -- rules 1.11 (W3): UNRESOLVED (restricted),
        # the underlying INCOMPLETE kept in the full authorization record
        self.ok(a["item_coverage"] == "PARTIAL" and a["authorization"]["FINAL_PAYABLE"] == "UNRESOLVED")
        self.ok(scope_restricted(c["invoice"]["calculation_authorization"]["FINAL_PAYABLE"], "INCOMPLETE"))
        self.ok(any(x["blockers"] for x in a["checks"]))


class I8_HtmlAndLineIdentity(Base):
    def test_html_supported_control_is_usable(self):                     # one line identity across readers
        c = card(HEAD + "<table>\n<tr><td>Description</td><td>Quantity</td><td>Unit Price</td><td>Amount</td></tr>\n"
                 "<tr><td>Kevlar packing</td><td>6</td><td>27.75</td><td>166.50</td></tr>\n</table>\n\n"
                 "Subtotal: 166.50\nGrand Total: 166.50\nAmount Payable: 166.50")
        self.ok(context_coverage(c["invoice"]) == "COMPLETE")  # ORIGINAL: item_coverage status (rules 1.17)
        self.ok(context_relation(final(c)[0]) in GOOD)   # ORIGINAL: final(c)[0]["status"] in GOOD (rules 1.11 W3)
        self.ok(all(c["full_extraction"]["source_accounting"]["invariants"].values()))

    def test_text_lines_are_raw_numbered(self):
        d = doc("a\n<table>\n<tr><td>x</td><td>y</td></tr>\n</table>\nSubtotal: 1.00")
        lines = {ln["text"]: ln["line"] for ln in invoice.text_lines(d)}
        self.ok(lines["Subtotal: 1.00"] == 5, lines)


if __name__ == "__main__":
    r = unittest.main(exit=False, verbosity=1).result
    print("UNIFIED_AUTHORITY_CHECKS %d" % CHECKS["n"])
    sys.exit(0 if r.wasSuccessful() else 1)
