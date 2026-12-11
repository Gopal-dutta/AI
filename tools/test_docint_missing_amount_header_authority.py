"""DOCINT-1A/B/C final two-blocker closure, offline, synthetic, independent source truth.

U1  Row coverage is not operand coverage: an INTERPRETED invoice item whose amount is unsupported (blank,
    unreadable, pending -- never zero) leaves every sum over the item set incomplete. SUM_OF_LINES, the taxable
    base, tax and the finals are NOT_CHECKABLE / UNRESOLVED (ITEM_AMOUNT_UNRESOLVED, located to the line and its
    missing operands), even when the printed subtotal equals the supported subset. A printed zero is a value; an
    amount derived from supported quantity x rate is DERIVED (operands cited), never a printed reading.
U2  A word under an established NUMBER column ('3' -> 'pending') is an unresolved figure, never schema-shift proof:
    a same-width label-vocabulary row after data stays a CANDIDATE header (POSSIBLE_HEADER, UNRESOLVED), its row and
    the rows below stay potentially material data, through DocumentFact -> GEF -> compact card -> chat.
Expected values below are written from the source arithmetic, never from a production helper.
Run: venv\\Scripts\\python.exe tools\\test_docint_missing_amount_header_authority.py
"""
import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.docint import analysis, chat, gef, service, tables  # noqa: E402
from tools._docint_restricted import restricted_relation, context_relation, context_authorized, context_coverage, context_scope_restricted  # noqa: E402  (rules 1.11 / 1.18)

CHECKS = {"n": 0}
GOOD = ("PASS", "PASS_ROUNDED")
HEAD = ["Description", "Quantity", "Unit Price", "Amount"]
STYLES = ("pipe", "aligned", "native")


def render(rows, style):
    if style == "aligned":
        return "\n".join("".join(v.ljust(34) for v in r[:-1]) + r[-1] for r in rows)
    return "\n".join(" | ".join(r) for r in rows)


def invoice(rows, tail, style, head=HEAD, name="inv"):
    text = ("TAX INVOICE\nSupplier: Hollin Gauges\nInvoice No: HG-7\nCurrency: INR\n\n" + render([head] + rows, style)
            + "\n\n" + tail + "\n")
    grids = []
    if style == "native":
        grids = [dict(kind="xlsx", page=1, sheet="Lines", rows=[[("%d:%d" % (i + 1, j + 1), v) for j, v in enumerate(r)]
                                                                  for i, r in enumerate([head] + rows)])]
    return dict(name="%s_%s.txt" % (name, style), sha256=hashlib.sha256((style + text).encode()).hexdigest(),
                modality="text", grids=grids, abstained=[],
                pages=[dict(page=1, text=text, method="xlsx" if grids else "txt", sheet="Lines" if grids else "",
                            structured=bool(grids), ocr_required=False, ocr_available=False)])


def text_doc(text, name="reg.txt"):
    return dict(name=name, sha256=hashlib.sha256(text.encode()).hexdigest(), modality="text", grids=[], abstained=[],
                pages=[dict(page=1, text=text, method="txt", sheet="", structured=False, ocr_required=False,
                            ocr_available=False)])


def totals(sub, grand=None):
    grand = sub if grand is None else grand
    return "Subtotal: %s\nGrand Total: %s\nAmount Payable: %s" % (sub, grand, grand)


def checks_of(card):
    return {c["check"]: c for c in (card.get("invoice") or {}).get("checks", []) if c["scope"] == "document"}


class Base(unittest.TestCase):
    def ok(self, cond, msg=""):
        CHECKS["n"] += 1
        self.assertTrue(cond, msg)

    def finals_withheld(self, card, tag):
        ch = checks_of(card)
        finals = [ch[k] for k in ("GRAND_TOTAL", "PAYABLE_VS_COMPUTED") if k in ch]
        self.ok(finals, (tag, ch.keys()))
        for c in finals + [ch[k] for k in ("SUM_OF_LINES",) if k in ch]:
            self.ok(c["status"] == "NOT_CHECKABLE", (tag, c["check"], c["status"]))                   # never PASS
            self.ok(c["authorization"]["status"] in ("UNRESOLVED", "INCOMPLETE"), (tag, c["authorization"]))
        return ch

    def amount_blocker(self, card, lines, tag):
        inv = card["invoice"]
        ci = inv["item_coverage"]["calculation_inputs"]
        self.ok(ci["status"] == "INCOMPLETE", (tag, ci))
        self.ok(sorted(x["line_no"] for x in ci["unresolved_lines"]) == sorted(lines), (tag, ci))
        for x in ci["unresolved_lines"]:
            self.ok(x["missing"] and x["refs"] and all(r.get("line") or r.get("cell") for r in x["refs"]), (tag, x))
        for c in checks_of(card).values():
            if c["check"] in ("SUM_OF_LINES", "GRAND_TOTAL", "PAYABLE_VS_COMPUTED"):
                self.ok("ITEM_AMOUNT_UNRESOLVED" in c["authorization"]["blockers"], (tag, c["authorization"]))
                ev = [e for e in c["authorization"]["evidence"] if e["code"] == "ITEM_AMOUNT_UNRESOLVED"]
                self.ok(ev and all(e["fact_ids"] and e["refs"] for e in ev), (tag, ev))
        auth = inv["calculation_authorization"]
        # ORIGINAL: self.ok(auth["LINE_ARITHMETIC"]["status"] in ("AUTHORIZED", "NOT_APPLICABLE")). rules 1.17: a scope
        # whose every line is withheld (header-context candidates) reads UNRESOLVED; the original expectation holds
        # on its counterfactual `header_context.if_confirmed`. Rules 1.18: that counterfactual is WITHDRAWN -- the scope
        # is UNRESOLVED with withheld lines, its header-context record UNRESOLVED (no hypothetical outcome) and no
        # candidate line lists an independent dependency (current record only; the original authority is withdrawn)
        la = auth["LINE_ARITHMETIC"]
        self.ok(la["status"] in ("AUTHORIZED", "NOT_APPLICABLE") or (la["status"] == "UNRESOLVED" and la.get("withheld_lines")
                and context_scope_restricted(la, "AUTHORIZED")), la)
        self.ok(auth["INTERPRETED_ITEM_SUM"]["status"] != "AUTHORIZED", auth["INTERPRETED_ITEM_SUM"])
        # compact / chat / ledger carry it
        ea = service.card_view(card)["evidence_authority"]["invoice"]
        self.ok(ea["calculation_inputs"] == "INCOMPLETE" and sorted(ea["unresolved_amount_lines"]) == sorted(lines), ea)
        self.ok("item amounts INCOMPLETE" in chat.render_summary(dict(cards=[card], classification_counts={})))
        led = card["full_extraction"]["source_accounting"]
        self.ok(all(led["invariants"].values()), led["invariants"])
        # ORIGINAL: disposition == INVOICE_ITEM_INPUT_UNRESOLVED. rules 1.17: under unresolved header context the
        # whole row is a retained candidate (INVOICE_ITEM_UNRESOLVED) -- still accounted, still material
        unres = [e for e in led["entries"] if e["disposition"] in ("INVOICE_ITEM_INPUT_UNRESOLVED",
                                                                    "INVOICE_ITEM_UNRESOLVED")]
        self.ok(unres and all(e["materiality"] == "POTENTIALLY_MATERIAL_UNRESOLVED" for e in unres), tag)


Z = ["Zircon spindle", "3", "14.00", "42.00"]       # 3 x 14.00 = 42.00
K = ["Kyanite collar", "1", "8.00", "8.00"]         # 1 x 8.00 = 8.00


class MissingAmounts(Base):
    def run_missing(self, rows, sub, lines, tag):
        for style in STYLES:
            c = analysis.analyse_document(invoice(rows, totals(sub), style, name=tag))
            cov = c["invoice"]["item_coverage"]
            self.finals_withheld(c, (tag, style))
            if cov["status"] == "COMPLETE":             # interpreted row, missing operand
                self.amount_blocker(c, lines, (tag, style))
            else:                                       # aligned form may retain the row unplaced instead
                self.ok(cov["unresolved_item_rows"] >= 1, (tag, style, cov))
            # every supported line keeps its own check
            self.ok(all(context_relation(x) in GOOD for x in c["invoice"]["checks"] if x["check"] == "LINE_AMOUNT"), (tag, style))  # ORIGINAL: status / authorization (rules 1.17 header-context reading)

    def test_01_first_item(self):
        self.run_missing([["Tantalum ferrule", "2", "", ""], Z], "42.00", [1], "first")

    def test_02_middle_item(self):
        self.run_missing([Z, ["Tantalum ferrule", "2", "", ""], K], "50.00", [2], "middle")

    def test_03_final_item(self):
        self.run_missing([Z, K, ["Tantalum ferrule", "2", "", ""]], "50.00", [3], "final")

    def test_04_explicit_zero_is_a_value(self):
        for style in STYLES:
            c = analysis.analyse_document(invoice([Z, ["Tantalum ferrule", "2", "0.00", "0.00"]], totals("42.00"), style))
            ch = checks_of(c)
            self.ok(context_relation(ch["GRAND_TOTAL"]) in GOOD and context_relation(ch["SUM_OF_LINES"]) in GOOD,
                    (style, ch))  # ORIGINAL: ["status"] in GOOD (rules 1.11 W3: read through the retained diagnostic)
            self.ok(c["invoice"]["item_coverage"]["calculation_inputs"]["status"] == "COMPLETE", style)

    def test_05_derived_from_quantity_and_rate(self):
        for style in STYLES:
            c = analysis.analyse_document(invoice([Z, ["Tantalum ferrule", "2", "14.00", ""]], totals("70.00"), style))
            inv = c["invoice"]
            if context_coverage(inv) != "COMPLETE":  # ORIGINAL: item_coverage status (rules 1.17)
                self.finals_withheld(c, style)          # aligned: unplaced -> abstain is also safe
                continue
            ch = checks_of(c)
            # ORIGINAL (rules 1.7): line 2 (no printed amount) was DERIVED 2 x 14.00 = 28.00, SUM_OF_LINES PASSED
            # (42 + 28 = 70) citing the derivation's operands, and a printed 77 was a MISMATCH. CAPABILITY CONTAINMENT
            # A (rules 1.8): the missing amount stays UNRESOLVED; every item-dependent final is withheld -- neither
            # PASS nor MISMATCH -- with ITEM_AMOUNT_UNRESOLVED naming line 2; quantity and rate stay located facts.
            line2 = inv["lines"][1]
            self.ok(line2["amount_basis"] == "UNRESOLVED" and "amount" not in line2["fields"]
                    and {"quantity", "rate"} <= set(line2["fields"]), (style, line2))
            self.ok(any(m.startswith("ITEM_AMOUNT_DERIVATION_RESTRICTED") for m in line2["unresolved_inputs"]), style)
            ci = inv["item_coverage"]["calculation_inputs"]
            self.ok(ci["status"] != "COMPLETE" and ci["derived_lines"] == [], ci)
            self.finals_withheld(c, style)
            self.amount_blocker(c, [2], style)
            m = analysis.analyse_document(invoice([Z, ["Tantalum ferrule", "2", "14.00", ""]], totals("77.00"), style))
            self.ok(checks_of(m)["SUM_OF_LINES"]["status"] == "NOT_CHECKABLE", style)

    def test_06_unsupported_quantity_or_rate(self):
        self.run_missing([Z, ["Tantalum ferrule", "2", "pending", ""]], "42.00", [2], "rate_pending")
        self.run_missing([Z, ["Tantalum ferrule", "", "14.00", ""]], "42.00", [2], "qty_blank")

    def test_07_unresolved_discount(self):
        head = ["Description", "Quantity", "Unit Price", "Discount", "Amount"]
        for style in STYLES:
            c = analysis.analyse_document(invoice([["Zircon spindle", "3", "14.00", "0", "42.00"],
                                                   ["Tantalum ferrule", "2", "14.00", "tbd", ""]],
                                                  totals("70.00"), style, head=head))
            self.finals_withheld(c, style)               # retained-unresolved row or unresolved operand: never PASS
            if context_coverage(c["invoice"]) == "COMPLETE":  # ORIGINAL: item_coverage status (rules 1.17)
                self.amount_blocker(c, [2], style)
        # the line contract itself: 2 x 14.00 with a printed, unreadable discount has NO net (never 28.00)
        from decimal import Decimal
        from backend.docint import invoice as inv
        from backend.docint.schemas import SourceRef
        d = dict(name="d", sha256="h")
        ref = SourceRef(document="d", source_hash="h", line=1)
        lf = dict(quantity=inv._num_fact(d, "line.quantity", Decimal(2), ref),
                  rate=inv._num_fact(d, "line.rate", Decimal(14), ref), discount=inv._fact(d, "line.discount", "tbd", ref))
        _, vals = inv._line_checks(lf, 2)
        self.ok(vals["net"] is None and vals["amount_basis"] == "UNRESOLVED" and "discount" in vals["missing"], vals)
        lf.pop("discount")
        # Rules 1.7: the helper fails closed without a unit / pricing-basis evaluation (the 1.6 assertion called it
        # with none and expected DERIVED 28); with the evaluation of this unitless line it derives as before.
        _, vals = inv._line_checks(lf, 2)
        self.ok(vals["net"] is None and vals["amount_basis"] == "UNRESOLVED", vals)
        # ORIGINAL (rules 1.7): with the evaluation of this unitless line it DERIVED net 28. CAPABILITY CONTAINMENT A
        # (rules 1.8): even a derivable basis never turns q x r into the line's contribution.
        _, vals = inv._line_checks(lf, 2, basis_units=inv.unit_basis(dict(quantity=dict(value="2"), rate=dict(value="14"))))
        self.ok(vals["net"] is None and vals["amount_basis"] == "UNRESOLVED" and any(
            m.startswith("ITEM_AMOUNT_DERIVATION_RESTRICTED") for m in vals["missing"]), vals)

    def test_08_subset_total_is_partial(self):
        c = analysis.analyse_document(invoice([Z, ["Tantalum ferrule", "2", "", ""]], totals("42.00"), "pipe"))
        s = c["invoice"]["item_coverage"]["interpreted_lines_sum"]
        self.ok(s["value"] == "" and s["supported_amounts_sum"]["partial"] is True, s)
        self.ok(s["supported_amounts_sum"]["value"] in ("42.00", "42"), s)

    def test_09_complete_positive_control(self):
        for style in STYLES:
            c = analysis.analyse_document(invoice([Z, ["Tantalum ferrule", "2", "14.00", "28.00"]], totals("70.00"), style))
            ch = checks_of(c)
            # ORIGINAL: ch[k]["status"] in GOOD and authorization AUTHORIZED (rules 1.11 W3: read through the diagnostic)
            self.ok(all(context_relation(ch[k]) in GOOD
                        for k in ("SUM_OF_LINES", "GRAND_TOTAL", "PAYABLE_VS_COMPUTED")), (style, ch))

    def test_10_complete_negative_control(self):
        for style in STYLES:
            c = analysis.analyse_document(invoice([Z, ["Tantalum ferrule", "2", "14.00", "28.00"]],
                                                  totals("70.00", "77.00"), style))
            self.ok(context_relation(checks_of(c)["GRAND_TOTAL"]) == "MISMATCH", style)  # ORIGINAL: ["status"] == "MISMATCH" (rules 1.11 W3: read through the retained diagnostic)

    def test_11_irrelevant_missing_field(self):
        for style in STYLES:                             # rate blank, amount printed: the subtotal needs the amount
            c = analysis.analyse_document(invoice([Z, ["Tantalum ferrule", "2", "", "28.00"]], totals("70.00"), style))
            if context_coverage(c["invoice"]) != "COMPLETE":  # ORIGINAL: item_coverage status (rules 1.17)
                continue                                 # aligned: the sparse row may stay unplaced (safe)
            ch = checks_of(c)
            self.ok(context_relation(ch["GRAND_TOTAL"]) in GOOD, (style, ch["GRAND_TOTAL"]))  # ORIGINAL: ["status"] in GOOD (rules 1.11 W3: read through the retained diagnostic)
            self.ok(c["invoice"]["item_coverage"]["calculation_inputs"]["status"] == "COMPLETE", style)
        head = ["Description", "HSN", "Quantity", "Unit Price", "Amount"]
        for style in ("pipe", "native"):                 # a blank code column is no calculation operand
            c = analysis.analyse_document(invoice([["Zircon spindle", "8483", "3", "14.00", "42.00"],
                                                   ["Tantalum ferrule", "", "2", "14.00", "28.00"]],
                                                  totals("70.00"), style, head=head))
            self.ok(context_relation(checks_of(c)["GRAND_TOTAL"]) in GOOD, style)  # ORIGINAL: ["status"] (rules 1.11 W3)

    def test_12_several_rows_different_missing_fields(self):
        self.run_missing([Z, ["Tantalum ferrule", "2", "", ""], ["Beryl washer", "", "3.00", ""]], "42.00", [2, 3], "several")

    def test_13_adding_unresolved_row_never_increases_certainty(self):
        rank = {"PASS": 2, "PASS_ROUNDED": 2, "MISMATCH": 2, "NOT_CHECKABLE": 0}
        for style in STYLES:
            base = checks_of(analysis.analyse_document(invoice([Z], totals("42.00"), style)))
            more = checks_of(analysis.analyse_document(invoice([Z, ["Tantalum ferrule", "2", "", ""]], totals("42.00"), style)))
            for k in ("GRAND_TOTAL", "PAYABLE_VS_COMPUTED"):
                self.ok(rank[more[k]["status"]] <= rank[base[k]["status"]], (style, k))
                self.ok(more[k]["status"] not in GOOD, (style, k))


# ── U2: header authority ─────────────────────────────────────────────────────
STOCK = ("Stock Register\n"
         "Item                              Condition                         Quantity\n"
         "Zircon spindle                    Damp                              3\n"
         "Replacement                       Repair                            Stock\n"
         "Tantalum ferrule                  Dry                               pending\n\n")


def aligned(rows):
    return "\n".join("".join(v.ljust(30) for v in r[:-1]) + r[-1] for r in rows)


class HeaderAuthority(Base):
    def candidate_row(self, text, material, below, tag):
        c = analysis.analyse_document(text_doc(text, tag + ".txt"))
        ts = [t for t in c["full_extraction"]["tables"]]
        cells = {x["text"]: x for t in ts for r in t["rows"] for x in r if x["text"]}
        for w in material + below:
            self.ok(w in cells, (tag, w))                                       # retained, values preserved
            self.ok(cells[w]["semantic_status"] == "UNRESOLVED", (tag, w, cells[w]))
        for w in material:
            self.ok(cells[w]["review_reason"] == "POSSIBLE_HEADER", (tag, w))
        for t in ts:                                                            # never an authoritative header
            if any(x["text"] in material for r in t["rows"] for x in r):
                hr = t["header_row"]
                self.ok(hr is None or not any(x["text"] in material for x in t["rows"][hr]), (tag, hr))
        led = c["full_extraction"]["source_accounting"]["entries"]
        for w in material + below:
            e = [x for x in led if w in x["excerpt"].split(" | ")]
            self.ok(e and all(x["materiality"] == "POTENTIALLY_MATERIAL_UNRESOLVED" and x["disposition"] != "HEADER"
                              for x in e), (tag, w, e))
        facts = [f for f in c["facts"] if f["key"].startswith("table.") and f["raw_text"] in material + below]
        self.ok(facts and all(f["semantic_status"] == "UNRESOLVED" for f in facts), tag)
        ev = gef.case_evidence([c], "hdr")
        ef = {f.fact_id: f for f in ev["facts"]}
        self.ok(all("semantic:UNRESOLVED" in ef[ev["links"][f["fact_id"]]].provenance_chain for f in facts), tag)
        v = service.card_view(c)
        self.ok(any(t["semantic"]["status"] == "UNRESOLVED" for t in v["tables"]), tag)
        self.ok("Semantic reliability UNRESOLVED" in chat.render_summary(dict(cards=[c], classification_counts={})), tag)
        return c

    def test_A_exact_counterexample(self):
        self.candidate_row(STOCK, ["Replacement", "Repair", "Stock"], ["Tantalum ferrule", "Dry", "pending"], "stock")

    def test_B_pipe_form(self):
        self.candidate_row("Stock Register\nItem | Condition | Quantity\nZircon spindle | Damp | 3\nReplacement | Repair | Stock\n"
                           "Tantalum ferrule | Dry | pending\n", ["Replacement", "Repair", "Stock"],
                           ["Tantalum ferrule", "Dry", "pending"], "stock_pipe")

    def test_C_other_placeholders_and_domains(self):
        cases = [  # (header, data, label-vocabulary data row, row with a non-numeric figure)
            (["Asset", "Condition", "Hours"], ["Feed pump", "Wet", "12"], ["Spare", "Store", "Unit"], ["Gate valve", "Dry", "n/a"]),
            (["Point", "Reading", "Value"], ["A1", "Low", "4.2"], ["Reference", "Gauge", "Level"], ["B2", "High", "nil"]),
            (["Item", "Condition", "Quantity"], ["Rotor", "Bent", "2"], ["Opening", "Closing", "Balance"], ["Stator", "Burnt", "to be advised"]),
            (["Description", "Remarks", "Qty"], ["Bolt set", "Rusted", "4"], ["Type", "Status", "Total"], ["Nut set", "Missing", "awaiting"]),
        ]
        for i, (h, d, lab, nxt) in enumerate(cases):
            self.candidate_row(aligned([h, d, lab, nxt]), lab, nxt, "dom%d" % i)
            self.candidate_row(" | ".join(h) + "\n" + "\n".join(" | ".join(r) for r in (d, lab, nxt)), lab, nxt, "domp%d" % i)

    def test_D_genuine_subsequent_header_still_usable(self):
        # Rules 1.6 (I4): TEXT -> NUMBER under the first column is a SUPPORTING observation only. At the SAME
        # column positions nothing structural tells 'Code | Description | Rate' from a material data row
        # ('Replacement | Repair | Stock' over '98142'): the row stays a reviewable CANDIDATE, every row kept.
        rows = [["Item", "Condition", "Quantity"], ["Zircon spindle", "Damp", "3"],
                ["Code", "Description", "Rate"], ["8536", "Fuse holder", "12.50"], ["8544", "Cable gland", "9.00"]]
        ts = tables.extract_tables(text_doc(aligned(rows)))
        cells = {c.text: c for t in ts for r in t.rows for c in r if c.text}
        self.ok(all(v in cells for r in rows for v in r), sorted(cells))
        self.ok(cells["Code"].review_reason == "POSSIBLE_HEADER" and cells["Code"].semantic_status == "UNRESOLVED")
        self.ok(all(tables.cell_authority(cells[v]) == "UNRESOLVED" for v in ("8536", "Fuse holder", "12.50")))
        self.ok(cells["8536"].candidate_header == "Item")
        # Rules 1.7 (I5 / I6): changed column geometry beside the type change is supporting evidence only (the 1.6
        # assertion here expected header_row 0 + SUPPORTED cells): still a reviewable candidate, every value kept.
        head2 = "%-12s%14s%12s" % ("Code", "Description", "Rate")
        text = "\n".join([aligned(rows[:2]), head2, "%-12s%14s%12s" % ("8536", "Fuse holder", "12.50")])
        ts = tables.extract_tables(text_doc(text))
        cells = {c.text: c for t in ts for r in t.rows for c in r if c.text}
        self.ok(all(v in cells for v in ("Code", "Description", "Rate", "8536", "Fuse holder", "12.50")), sorted(cells))
        self.ok(cells["Code"].review_reason == "POSSIBLE_HEADER", [(t.header_row, [c.text for c in t.rows[0]]) for t in ts])
        self.ok(all(tables.cell_authority(cells[v]) == "UNRESOLVED" for v in ("8536", "Fuse holder", "12.50")))
        # Supported subsequent headers remain usable: a repeated header (test_E), a markdown rule / native header
        # (test_F). ORIGINAL (rules 1.7) also: a label row of a DIFFERENT cell count was a new table with header_row 0
        # and SUPPORTED cells. CAPABILITY CONTAINMENT C (rules 1.8, the reviewer's NOT_ACCEPTABLE positive control): a
        # width change after data is never header identity -- candidate, every cell retained UNRESOLVED.
        wide = "\n".join([" | ".join(r) for r in rows[:2]] + [" | ".join(["Code", "Description", "Rate", "Amount"]),
                                                             " | ".join(["8536", "Fuse holder", "12.50", "25.00"])])
        ts = tables.extract_tables(text_doc(wide))
        second = [t for t in ts if t.rows and t.rows[0][0].text == "Code"]
        self.ok(second and second[0].header_row is None, [(t.header_row, [c.text for c in t.rows[0]]) for t in ts])
        self.ok({"Code", "8536", "Fuse holder", "25.00"} <= {c.text for r in second[0].rows for c in r})
        self.ok(all(tables.cell_authority(c) == "UNRESOLVED" for r in second[0].rows for c in r if c.text))

    def test_E_repeated_header(self):
        text = aligned([["Item", "Condition", "Quantity"], ["Zircon spindle", "Damp", "3"],
                        ["Item", "Condition", "Quantity"], ["Tantalum ferrule", "Dry", "2"]])
        ts = tables.extract_tables(text_doc(text))
        self.ok(all(tables.semantic_summary(t)["status"] == "SUPPORTED" for t in ts), [tables.semantic_summary(t) for t in ts])
        self.ok(any("Tantalum ferrule" in [c.text for r in t.rows for c in r] for t in ts))

    def test_F_markdown_rule_and_native_header(self):
        md = ("| Item | Condition | Quantity |\n|---|---|---|\n| Zircon spindle | Damp | 3 |\n\n"
              "| Asset | Hours | Serial |\n|---|---|---|\n| Feed pump | 12 | pending |\n")   # explicit rule: a header
        ts = tables.extract_tables(text_doc(md))
        self.ok(len(ts) == 2 and all(t.header_row == 0 for t in ts), [(t.header_row) for t in ts])
        self.ok(all(tables.semantic_summary(t)["status"] == "SUPPORTED" for t in ts))
        nat = dict(text_doc("x"), grids=[dict(kind="xlsx", page=1, sheet="S", rows=[
            [("A1", "Item"), ("B1", "Condition"), ("C1", "Quantity")], [("A2", "Rotor"), ("B2", "Bent"), ("C2", 2)]])])
        nat["pages"][0].update(method="xlsx", sheet="S", structured=True)
        g = [t for t in tables.extract_tables(nat) if t.kind == "xlsx"]
        self.ok(g and g[0].header_row == 0 and tables.semantic_summary(g[0])["status"] == "SUPPORTED")

    def test_G_headerless_ordinal_and_distinct_width(self):
        ts = tables.extract_tables(text_doc(aligned([["A1", "Low", "4.2"], ["B2", "High", "5.1"]])))
        self.ok(ts and all(t.header_row is None and tables.semantic_summary(t)["status"] in ("NO_HEADER", "UNRESOLVED") for t in ts))
        text = aligned([["Item", "Condition", "Quantity"], ["Zircon spindle", "Damp", "3"]]) + "\n\n" + aligned(
            [["Asset", "Serial"], ["Feed pump", "pending"]])
        ts = tables.extract_tables(text_doc(text))
        self.ok(ts and tables.semantic_summary(ts[0])["status"] == "SUPPORTED")

    def test_H_native_register_keeps_candidate(self):
        nat = dict(text_doc("x"), grids=[dict(kind="xlsx", page=1, sheet="S", rows=[
            [("A%d" % i, a), ("B%d" % i, b), ("C%d" % i, c)] for i, (a, b, c) in enumerate(
                [("Item", "Condition", "Quantity"), ("Zircon spindle", "Damp", 3), ("Replacement", "Repair", "Stock"),
                 ("Tantalum ferrule", "Dry", "pending")], start=1)])])
        nat["pages"][0].update(method="xlsx", sheet="S", structured=True)
        g = [t for t in tables.extract_tables(nat) if t.kind == "xlsx"][0]
        rep = [c for r in g.rows for c in r if c.text in ("Replacement", "Tantalum ferrule")]
        self.ok(rep and all(tables.cell_authority(c) == "UNRESOLVED" for c in rep), [(c.text, c.semantic_status) for c in rep])


if __name__ == "__main__":
    r = unittest.main(exit=False, verbosity=1).result
    print("MISSING_AMOUNT_HEADER_AUTHORITY_CHECKS %d" % CHECKS["n"])
    sys.exit(0 if r.wasSuccessful() else 1)
