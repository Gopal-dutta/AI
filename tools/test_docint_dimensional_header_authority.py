"""DOCINT-1A/B/C dimensional validity + header authority closure (rules 1.6), offline, synthetic.

D  Prerequisites of a DERIVED item amount (quantity x rate): supported quantity, supported rate, the quantity's
   unit, the rate's pricing basis, their compatibility. Two explicit DIFFERENT units (dozen / piece, kg / tonne,
   m / roll, bag / kg, box / piece, pallet / module), a conflicting or unrecognised unit, or a package conversion
   no authorised rule supports is NEVER multiplied (a missing conversion is never a factor of one): the line is
   UNRESOLVED, both raw numbers and units are kept, every dependent sum is NOT_CHECKABLE / UNRESOLVED, and the
   compact card + chat say quantity x rate was not validated. A PRINTED amount stays source evidence (its sums
   stay checkable) but quantity x rate is never validated against it. Same / implicit units keep the ordinary
   arithmetic.
H  A data-type change below a same-width label row ('AX-713' -> '98142', 'Ceramic impeller' -> '98142') is a
   supporting observation only: the row stays a reviewable CANDIDATE (POSSIBLE_HEADER, UNRESOLVED) with every row
   accounted for, unless independent structure (a repeated header, a markdown rule, a different width, native
   structure) supports it. Rules 1.7: distinct column geometry is supporting evidence only, never that structure.
Expected values are written from the source arithmetic, never from a production helper.
Run: venv\\Scripts\\python.exe tools\\test_docint_dimensional_header_authority.py
"""
import hashlib
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.docint import analysis, chat, gef, service, tables  # noqa: E402
from tools._docint_restricted import restricted_relation, context_relation, context_authorized, context_coverage  # noqa: E402  (rules 1.11)

CHECKS = {"n": 0}
GOOD = ("PASS", "PASS_ROUNDED")
FINALS = ("SUM_OF_LINES", "GRAND_TOTAL", "PAYABLE_VS_COMPUTED")
STYLES = ("pipe", "aligned", "native")


def render(rows, style):
    if style == "aligned":
        return "\n".join("".join(v.ljust(34) for v in r[:-1]) + r[-1] for r in rows)
    return "\n".join(" | ".join(r) for r in rows)


def invoice(head, rows, total, style, name, grand=None):
    grand = total if grand is None else grand
    text = ("TAX INVOICE\nSupplier: Kestrel Mills\nInvoice No: KM-31\nCurrency: INR\n\n" + render([head] + rows, style)
            + "\n\nSubtotal: %s\nGrand Total: %s\nAmount Payable: %s\n" % (total, grand, grand))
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


def doc_checks(card):
    return {c["check"]: c for c in (card.get("invoice") or {}).get("checks", []) if c["scope"] == "document"}


class Base(unittest.TestCase):
    def ok(self, cond, msg=""):
        CHECKS["n"] += 1
        self.assertTrue(cond, msg)

    def interpreted(self, c, tag, style):
        """True when the item line was interpreted with COMPLETE coverage. A sparse aligned / native row
        (blank cell) may instead be retained unresolved -- then it must be a SAFE abstention, never a pass.
        The pipe layout always interprets these fixtures."""
        inv = c["invoice"]
        if inv["lines"] and context_coverage(inv) == "COMPLETE":  # ORIGINAL: item_coverage status (rules 1.17)
            return True
        self.ok(style != "pipe", (tag, "pipe line not interpreted"))
        dc = doc_checks(c)
        self.ok("GRAND_TOTAL" in dc, (tag, sorted(dc)))
        for k in FINALS:
            if k in dc:
                self.ok(dc[k]["status"] == "NOT_CHECKABLE" and dc[k]["authorization"]["status"] != "AUTHORIZED", (tag, k))
        return False


H = ["Description", "Quantity", "Unit Price (per piece)", "Amount"]
# (name, header, line, printed subtotal) -- every row's units differ and no authorised conversion exists.
INCOMPATIBLE = [
    ("dozen_piece", H, ["Ceramic impeller", "2 dozen", "17.25", ""], "34.50", "dozen", "piece"),
    ("piece_dozen", ["Description", "Quantity", "Rate per dozen", "Amount"], ["Hex bolt", "36 pcs", "60.00", ""],
     "2160.00", "pcs", "dozen"),
    ("kg_tonne", ["Description", "Quantity", "Rate per MT", "Amount"], ["Cement", "500 kg", "6400.00", ""],
     "3200000.00", "kg", "MT"),
    ("metre_roll", ["Description", "Quantity", "Price per roll", "Amount"], ["PVC cable", "30 m", "2100.00", ""],
     "63000.00", "m", "roll"),
    ("bag_kg", ["Description", "Quantity", "Rate/kg", "Amount"], ["Fertiliser", "20 bags", "18.00", ""],
     "360.00", "bags", "kg"),
    ("box_piece", H, ["Fuse", "5 boxes", "12.00", ""], "60.00", "boxes", "piece"),
    ("pallet_module", ["Description", "Quantity", "Price per module", "Amount"], ["Solar module", "2 pallets",
                                                                                  "9500.00", ""], "19000.00",
     "pallets", "module"),
    ("package_conversion", ["Description", "Quantity", "Rate (per box of 12 pcs)", "Amount"],
     ["Spark plug", "24 pcs", "540.00", ""], "12960.00", "pcs", "box of"),
    ("missing_factor", H, ["Glass sheet", "3 cartons", "250.00", ""], "750.00", "cartons", "piece"),
]


class DimensionalValidity(Base):
    def blocked(self, c, tag, qty_raw, qty_unit_raw, price_raw, style="pipe"):
        if not self.interpreted(c, tag, style):
            return
        inv = c["invoice"]
        ln = inv["lines"][0]
        self.ok(ln["amount_basis"] == "UNRESOLVED", (tag, ln["amount_basis"]))
        self.ok(any(m.startswith("unit compatibility") for m in ln["unresolved_inputs"]), (tag, ln["unresolved_inputs"]))
        ub = ln["unit_basis"]
        self.ok(ub["status"] in ("INCOMPATIBLE", "UNRESOLVED") and not ub["derivable"], (tag, ub))
        self.ok(any(u["raw"] == qty_unit_raw for u in ub["quantity_units"]), (tag, ub["quantity_units"]))
        self.ok(any(u["raw"].casefold().startswith(price_raw.casefold()) for u in ub["pricing_units"]),
                (tag, ub["pricing_units"]))
        self.ok(all(u["ref"] for u in ub["quantity_units"] + ub["pricing_units"]), tag)   # source location kept
        q = ln["fields"]["quantity"]
        self.ok(q["raw_text"] == qty_raw and q["unit"] == qty_unit_raw, (tag, q))         # raw number + unit kept
        self.ok(ln["fields"]["rate"]["normalized"] not in ("", None), tag)
        dc = doc_checks(c)
        for k in FINALS:
            self.ok(k in dc and dc[k]["status"] == "NOT_CHECKABLE", (tag, k, dc.get(k, {}).get("status")))
            self.ok(dc[k]["authorization"]["status"] not in ("AUTHORIZED", "NOT_APPLICABLE"), (tag, k))
            self.ok(dc[k]["expected"] in ("", None), (tag, k, dc[k]["expected"]))         # no derived amount
        cov = inv["item_coverage"]["calculation_inputs"]
        self.ok(cov["status"] == "INCOMPLETE" and [x["line_no"] for x in cov["unit_unresolved_lines"]] == [1], tag)
        self.ok(1 not in cov["derived_lines"], tag)
        led = c["full_extraction"]["source_accounting"]
        self.ok(all(led["invariants"].values()), tag)
        auth = c["evidence_authority"]["invoice"]
        self.ok(auth["calculation_inputs"] == "INCOMPLETE" and auth["unit_unresolved_lines"] == [1], (tag, auth))
        self.ok(auth["authorization"]["FINAL_PAYABLE"] != "AUTHORIZED", tag)
        v = service.card_view(c)
        self.ok((v.get("evidence_authority") or {}).get("invoice", {}).get("unit_unresolved_lines") == [1], tag)
        txt = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.ok("quantity x rate not validated on line(s) 1" in txt and "FINAL_PAYABLE AUTHORIZED" not in txt, tag)
        ev = gef.case_evidence([c], "dim")
        self.ok(len(ev["facts"]) == len(c["facts"]), tag)                                  # GEF canonical handoff

    def test_A_exact_counterexample_and_incompatible_units(self):
        for name, head, line, total, qu, pu in INCOMPATIBLE:
            for st in STYLES:
                c = analysis.analyse_document(invoice(head, [line], total, st, name))
                self.blocked(c, name + "/" + st, line[1], qu, pu, st)

    def test_B_conflicting_and_unknown_basis(self):
        for st in STYLES:
            c = analysis.analyse_document(invoice(["Description", "Quantity", "UOM", "Rate", "Amount"],
                                                  [["Copper rod", "4 kg", "Nos", "50.00", ""]], "200.00", st, "conflict"))
            if not self.interpreted(c, "conflict", st):
                continue
            ub = c["invoice"]["lines"][0]["unit_basis"]
            self.ok(ub["status"] == "UNRESOLVED" and "conflicting" in ub["reason"], (st, ub))
            self.ok(doc_checks(c)["GRAND_TOTAL"]["status"] == "NOT_CHECKABLE", st)
            c = analysis.analyse_document(invoice(["Description", "Quantity", "Unit Price (per kit)", "Amount"],
                                                  [["Washer", "4 sets", "30.00", ""]], "120.00", st, "unknown_basis"))
            if not self.interpreted(c, "unknown", st):
                continue
            ub = c["invoice"]["lines"][0]["unit_basis"]
            self.ok(ub["status"] == "UNRESOLVED", (st, ub))
            self.ok(doc_checks(c)["GRAND_TOTAL"]["status"] == "NOT_CHECKABLE", st)

    def test_C_tally_per_column(self):
        head = ["Description", "Quantity", "Rate", "per", "Amount"]
        for st in STYLES:
            c = analysis.analyse_document(invoice(head, [["Ceramic impeller", "2 dozen", "17.25", "pcs", ""]],
                                                  "34.50", st, "per_bad"))
            if not self.interpreted(c, "per_bad", st):
                continue
            self.ok(c["invoice"]["lines"][0]["unit_basis"]["status"] == "INCOMPATIBLE", st)
            self.ok(doc_checks(c)["GRAND_TOTAL"]["status"] == "NOT_CHECKABLE", st)
            # ORIGINAL (rules 1.7): the blank amount derived 4 x 17.25 = 69.00 and every final PASSED. CAPABILITY
            # CONTAINMENT A (rules 1.8): no derived contribution -- finals NOT_CHECKABLE / UNRESOLVED; the same 'per'
            # column with the amount PRINTED keeps the unit basis COMPATIBLE and every final PASS (B).
            c = analysis.analyse_document(invoice(head, [["Ceramic impeller", "4 pcs", "17.25", "Nos", ""]],
                                                  "69.00", st, "per_ok"))           # 4 x 17.25 = 69.00, one unit
            if not self.interpreted(c, "per_ok", st):
                continue
            self.ok(c["invoice"]["lines"][0]["unit_basis"]["status"] == "COMPATIBLE", st)
            self.ok(c["invoice"]["lines"][0]["amount_basis"] == "UNRESOLVED" and all(
                doc_checks(c)[k]["status"] == "NOT_CHECKABLE" and doc_checks(c)[k]["authorization"]["status"] == "UNRESOLVED"
                for k in FINALS), (st, doc_checks(c)))
            c = analysis.analyse_document(invoice(head, [["Ceramic impeller", "4 pcs", "17.25", "Nos", "69.00"]],
                                                  "69.00", st, "per_ok_printed"))
            if not self.interpreted(c, "per_ok_printed", st):
                continue
            self.ok(c["invoice"]["lines"][0]["unit_basis"]["status"] == "COMPATIBLE", st)
            self.ok(all(context_relation(doc_checks(c)[k]) in GOOD for k in FINALS), (st, doc_checks(c)))  # ORIGINAL: doc_checks(c)[k]["status"] in GOOD (rules 1.11 W3: read through the retained diagnostic)

    def test_D_same_and_implicit_units_still_derive(self):
        cases = [  # (header, line, independent subtotal)
            (H, ["Ceramic impeller", "4 pcs", "17.25", ""], "69.00"),                # 4 x 17.25
            (["Description", "Quantity", "Rate/kg", "Amount"], ["Copper scrap", "12.5 kg", "8.00", ""], "100.00"),
            (["Description", "Quantity", "Unit Price", "Amount"], ["Bronze coupling", "2", "11.50", ""], "23.00"),
            (["Description", "Quantity", "Rate per MT", "Amount"], ["Cement", "3", "6400.00", ""], "19200.00"),
        ]
        for st in STYLES:
            for i, (head, line, total) in enumerate(cases):
                c = analysis.analyse_document(invoice(head, [line], total, st, "same%d" % i))
                if not self.interpreted(c, "same%d" % i, st):
                    continue
                ln = c["invoice"]["lines"][0]
                # ORIGINAL (rules 1.7): amount_basis DERIVED (q x r) and every final PASS / AUTHORIZED. CAPABILITY
                # CONTAINMENT A (rules 1.8): the unit basis stays derivable (B) but a missing printed amount is never
                # replaced by q x r -- UNRESOLVED, finals NOT_CHECKABLE / UNRESOLVED.
                self.ok(ln["amount_basis"] == "UNRESOLVED" and ln["unit_basis"]["derivable"], (st, i, ln["unit_basis"]))
                dc = doc_checks(c)
                self.ok(all(dc[k]["status"] == "NOT_CHECKABLE" and dc[k]["authorization"]["status"] == "UNRESOLVED"
                            for k in FINALS), (st, i, {k: (dc[k]["status"], dc[k]["authorization"]["status"]) for k in FINALS}))
                q, r = Decimal(ln["fields"]["quantity"]["normalized"]), Decimal(ln["fields"]["rate"]["normalized"])
                self.ok(q * r == Decimal(total), (st, i))      # the source truth itself is unchanged
                self.ok(not any(f["key"] == "line.amount" for f in c["facts"]), (st, i))   # nothing printed invented
                # The same basis with the amount PRINTED: q x r is verified against it and every final passes (B).
                c = analysis.analyse_document(invoice(head, [line[:-1] + [total]], total, st, "same%dp" % i))
                if not self.interpreted(c, "same%dp" % i, st):
                    continue
                dc = doc_checks(c)
                # ORIGINAL: dc[k]["status"] in GOOD and authorization AUTHORIZED (rules 1.11 W3: withheld by the
                # restriction alone, the same computation reaches PASS as its unverified diagnostic)
                self.ok(all(context_relation(dc[k]) in GOOD for k in FINALS),
                        (st, i, "printed", {k: dc[k]["status"] for k in FINALS}))
                self.ok(Decimal(dc["SUM_OF_LINES"]["expected"]) == Decimal(total), (st, i))
                # ORIGINAL (rules 1.7) lineage: the DERIVED sum cited exactly the quantity and rate facts. Under
                # containment A no derived sum exists; the printed-amount sum cites the printed amount fact, and the
                # line check LINE_AMOUNT cites the quantity and rate it verified.
                lp = c["invoice"]["lines"][0]
                self.ok(lp["fields"]["amount"]["fact_id"] in dc["SUM_OF_LINES"]["math_inputs"], (st, i))
                la = [x for x in c["invoice"]["checks"] if x["check"] == "LINE_AMOUNT"]
                ids = {lp["fields"]["quantity"]["fact_id"], lp["fields"]["rate"]["fact_id"]}
                self.ok(la and context_relation(la[0]) in GOOD and ids <= set(la[0]["math_inputs"]), (st, i, la))  # ORIGINAL: status / authorization (rules 1.17 header-context reading)

    def test_E_printed_amount_with_unresolved_units(self):
        for st in STYLES:
            c = analysis.analyse_document(invoice(H, [["Ceramic impeller", "2 dozen", "17.25", "414.00"]], "414.00",
                                                  st, "printed"))
            if not self.interpreted(c, "printed", st):
                continue
            inv = c["invoice"]
            la = [x for x in inv["checks"] if x["check"] == "LINE_AMOUNT"]
            self.ok(la and la[0]["status"] == "NOT_CHECKABLE" and "unit compatibility" in la[0]["note"], (st, la))
            self.ok(inv["lines"][0]["amount_basis"] == "PRINTED", st)
            dc = doc_checks(c)          # stated-component summation over the PRINTED amount stays checkable
            self.ok(all(context_relation(dc[k]) in GOOD for k in FINALS), (st, {k: dc[k]["status"] for k in FINALS}))  # ORIGINAL: dc[k]["status"] in GOOD (rules 1.11 W3: read through the retained diagnostic)
            self.ok(c["evidence_authority"]["invoice"]["unit_unresolved_lines"] == [1], st)
            self.ok("quantity x rate not validated on line(s) 1" in chat.render_summary(dict(cards=[c],
                                                                                                classification_counts={})))

    def test_F_zero_controls_and_unrelated_missing(self):
        head = ["Description", "Quantity", "Unit Price", "Amount"]
        p = ["Ceramic impeller", "4", "17.25", "69.00"]
        for st in STYLES:
            c = analysis.analyse_document(invoice(head, [p, ["Titanium spacer", "3", "0.00", "0.00"]], "69.00", st, "zero"))
            self.ok(all(context_relation(doc_checks(c)[k]) in GOOD for k in FINALS), st)  # ORIGINAL: doc_checks(c)[k]["status"] in GOOD (rules 1.11 W3: read through the retained diagnostic)
            c = analysis.analyse_document(invoice(head, [p, ["Bronze coupling", "2", "11.50", "23.00"]], "92.00", st, "ok"))
            self.ok(all(context_relation(doc_checks(c)[k]) in GOOD for k in FINALS), st)  # 69 + 23 = 92  # ORIGINAL: doc_checks(c)[k]["status"] in GOOD (rules 1.11 W3: read through the retained diagnostic)
            c = analysis.analyse_document(invoice(head, [p, ["Bronze coupling", "2", "11.50", "23.00"]], "92.00", st,
                                                  "bad", grand="101.00"))
            self.ok(context_relation(doc_checks(c)["GRAND_TOTAL"]) == "MISMATCH", st)  # ORIGINAL: ["status"] (rules 1.11 W3)
            # unrelated missing header fields (no invoice number) never block same-unit arithmetic
            d = invoice(head, [p], "69.00", st, "nonum")
            d["pages"][0]["text"] = d["pages"][0]["text"].replace("Invoice No: KM-31\n", "")
            self.ok(all(context_relation(doc_checks(analysis.analyse_document(d))[k]) in GOOD for k in FINALS), st)  # ORIGINAL: [k]["status"] in GOOD (rules 1.11 W3: read through the retained diagnostic)
            # a missing printed amount with incompatible units next to a complete line still blocks the sum
            c = analysis.analyse_document(invoice(H, [["Bronze coupling", "2 pcs", "11.50", "23.00"],
                                                      ["Ceramic impeller", "2 dozen", "17.25", ""]], "57.50", st, "mix"))
            self.ok(doc_checks(c)["GRAND_TOTAL"]["status"] == "NOT_CHECKABLE", st)
            if not c["invoice"]["lines"]:
                continue
            la = [x for x in c["invoice"]["checks"] if x["check"] == "LINE_AMOUNT" and x["scope"] == "line 1"]
            self.ok(la and context_relation(la[0]) in GOOD, (st, la))                                 # 2 x 11.50 = 23.00  # ORIGINAL: status / authorization (rules 1.17 header-context reading)


def aligned(rows, w=36):
    return "\n".join("".join(v.ljust(w) for v in r[:-1]) + r[-1] for r in rows)


def pipe(rows):
    return "\n".join(" | ".join(r) for r in rows)


class HeaderAuthority(Base):
    def material(self, text, material, below, tag):
        c = analysis.analyse_document(text_doc(text, tag + ".txt"))
        ts = c["full_extraction"]["tables"]
        cells = {}
        for t in ts:
            for r in t["rows"]:
                for x in r:
                    if x["text"]:
                        cells.setdefault(x["text"], []).append((t, x))
        for w in material + below:
            self.ok(w in cells, (tag, w, sorted(cells)))                                      # every value kept
            for t, x in cells.get(w, []):
                self.ok(t["header_row"] != x["row"], (tag, w))                                # never a header
                self.ok(x["semantic_status"] == "UNRESOLVED", (tag, w, x["semantic_status"], x.get("semantic_header")))
        led = c["full_extraction"]["source_accounting"]
        self.ok(all(led["invariants"].values()), tag)
        for w in material + below:
            e = [x for x in led["entries"] if x["ref"]["table_id"] and (w in x["excerpt"].split(" | ")
                                                                         or w in x["excerpt"].split("  "))]
            self.ok(e and all(x["disposition"] != "HEADER" and x["materiality"] != "NOT_MATERIAL" for x in e), (tag, w, e))
        facts = [f for f in c["facts"] if f["key"].startswith("table.") and f["raw_text"] in material + below]
        self.ok(facts and all(f["semantic_status"] == "UNRESOLVED" for f in facts), tag)
        ev = gef.case_evidence([c], "hdr")
        ef = {f.fact_id: f for f in ev["facts"]}
        self.ok(all("semantic:UNRESOLVED" in ef[ev["links"][f["fact_id"]]].provenance_chain for f in facts), tag)
        v = service.card_view(c)
        self.ok(any(t["semantic"]["status"] == "UNRESOLVED" for t in v["tables"]), tag)
        self.ok("Semantic reliability UNRESOLVED" in chat.render_summary(dict(cards=[c], classification_counts={})), tag)

    CASES = [  # (tag, header, first data row, candidate row, following row)
        ("numeric_after_alnum", ["Item code", "Condition", "Quantity"], ["AX-713", "Wet", "4"],
         ["Replacement", "Repair", "Stock"], ["98142", "Dry", "7"]),
        ("alnum_after_numeric", ["Item code", "Condition", "Quantity"], ["98142", "Wet", "4"],
         ["Replacement", "Repair", "Stock"], ["AX-713", "Dry", "7"]),
        ("leading_zeros", ["Item code", "Condition", "Quantity"], ["BX-0042", "Wet", "4"],
         ["Spare", "Store", "Balance"], ["000731", "Dry", "2"]),
        ("serial_mixed", ["Serial", "Status", "Hours"], ["SN-A1-77", "Idle", "12"],
         ["Type", "Condition", "Unit"], ["448210", "Running", "30"]),
        ("item_name_then_code", ["Item", "Condition", "Quantity"], ["Ceramic impeller", "Wet", "4"],
         ["Replacement", "Repair", "Stock"], ["98142", "Dry", "7"]),
        ("equipment_register", ["Asset", "Status", "Hours"], ["Drive motor", "Idle", "12"],
         ["Type", "Condition", "Unit"], ["50331", "Running", "8"]),
        ("stock_condition", ["Description", "Condition", "Quantity"], ["Woven sacks", "Damp", "40"],
         ["Opening", "Closing", "Balance"], ["7710", "Dry", "15"]),
        ("far_schedule", ["Asset", "Location", "Value"], ["Boiler", "Shed A", "125000"],
         ["Category", "Block", "Cost"], ["2210", "Shed B", "4300"]),
        ("measurement", ["Point", "Reading", "Value"], ["A1-North", "Low", "4.2"],
         ["Reference", "Level", "Mark"], ["117", "High", "5.1"]),
        ("invoice_rows", ["Item", "Quantity", "Rate"], ["Fuse holder", "4", "12.50"],
         ["Product", "Price", "Amount"], ["8536", "2", "9.00"]),
    ]

    def test_A_exact_counterexamples(self):
        for fmt in (pipe, lambda r: aligned(r)):
            rows = [["Item code", "Condition", "Quantity"], ["AX-713", "Wet", "4"], ["Replacement", "Repair", "Stock"],
                    ["98142", "Dry", "7"]]
            self.material("Stock and Equipment Register\n" + fmt(rows), rows[2], rows[3], "exact")
            self.material("Stock Register\n" + fmt(rows), rows[2], rows[3], "exact_classified")

    def test_B_type_transitions_never_prove_a_header(self):
        for tag, h, first, cand, last in self.CASES:
            for name, fmt in (("pipe", pipe), ("aligned", aligned)):
                self.material("Register\n" + fmt([h, first, cand, last]), cand, last, tag + "_" + name)

    def test_C_valid_headers_retained(self):
        rep = [["Item", "Condition", "Quantity"], ["Ceramic impeller", "Wet", "4"], ["Item", "Condition", "Quantity"],
               ["Bronze coupling", "Dry", "8"]]
        for fmt in (pipe, aligned):                                                           # repeated header
            ts = tables.extract_tables(text_doc(fmt(rep)))
            self.ok(all(tables.semantic_summary(t)["status"] == "SUPPORTED" for t in ts), [tables.semantic_summary(t) for t in ts])
            self.ok(any("Bronze coupling" in [c.text for r in t.rows for c in r] for t in ts))
        md = ("| Item | Condition | Quantity |\n|---|---|---|\n| Ceramic impeller | Wet | 4 |\n\n"
              "| Code | Description | Rate |\n|---|---|---|\n| 8548 | Ceramic fuse | 14.50 |\n")     # explicit rule
        ts = tables.extract_tables(text_doc(md))
        self.ok(len(ts) == 2 and all(t.header_row == 0 for t in ts), [t.header_row for t in ts])
        wide = pipe([["Item", "Condition", "Quantity"], ["Ceramic impeller", "Wet", "4"],
                     ["Code", "Description", "Rate", "Amount"], ["8548", "Ceramic fuse", "14.50", "29.00"]])
        ts = tables.extract_tables(text_doc(wide))                                            # different width
        second = [t for t in ts if t.rows and t.rows[0][0].text == "Code"]
        # ORIGINAL (rules 1.7): header_row 0 (a different cell count confirmed a new header). CAPABILITY CONTAINMENT C
        # (rules 1.8): a width change after data is never header identity -- candidate, every cell kept UNRESOLVED.
        self.ok(second and second[0].header_row is None, [(t.header_row, [c.text for c in t.rows[0]]) for t in ts])
        self.ok(second and {"Code", "8548", "Ceramic fuse", "29.00"} <= {c.text for r in second[0].rows for c in r}
                and all(tables.cell_authority(c) == "UNRESOLVED" for r in second[0].rows for c in r if c.text))
        geo = "\n".join([aligned([["Item", "Condition", "Quantity"], ["Ceramic impeller", "Wet", "4"]]),
                         "%-12s%16s%10s" % ("Code", "Description", "Rate"), "%-12s%16s%10s" % ("8548", "Ceramic fuse", "14.50")])
        ts = tables.extract_tables(text_doc(geo))                                              # distinct geometry
        # Rules 1.7 (I5 / I6): changed geometry + a type change is supporting evidence only, never header identity
        # (the 1.6 assertion here expected header_row 0 + SUPPORTED cells). The row is a reviewable candidate and
        # every source value is retained.
        cells = {c.text: c for t in ts for r in t.rows for c in r if c.text}
        self.ok(all(v in cells for v in ("Code", "Description", "Rate", "8548", "Ceramic fuse", "14.50")), sorted(cells))
        self.ok(cells["Code"].review_reason == "POSSIBLE_HEADER" and not any(
            t.header_row is not None and t.rows[t.header_row][0].text == "Code" for t in ts))
        self.ok(all(tables.cell_authority(cells[v]) == "UNRESOLVED" for v in ("8548", "Ceramic fuse", "14.50")))
        nat = dict(text_doc("x"), grids=[dict(kind="xlsx", page=1, sheet="S", rows=[
            [("A1", "Item code"), ("B1", "Condition"), ("C1", "Quantity")], [("A2", "AX-713"), ("B2", "Wet"), ("C2", 4)],
            [("A3", "98142"), ("B3", "Dry"), ("C3", 7)]])])
        nat["pages"][0].update(method="xlsx", sheet="S", structured=True)
        g = [t for t in tables.extract_tables(nat) if t.kind == "xlsx"]                       # native structure
        self.ok(g and g[0].header_row == 0 and tables.semantic_summary(g[0])["status"] == "SUPPORTED")
        ts = tables.extract_tables(text_doc(aligned([["AX-7", "Wet", "4"], ["BY-8", "Dry", "2"]])))   # ordinal
        self.ok(ts and all(t.header_row is None for t in ts))

    def test_D_genuine_same_geometry_change_is_reviewable_candidate(self):
        rows = [["Item", "Condition", "Quantity"], ["Ceramic impeller", "Wet", "4"], ["Code", "Description", "Rate"],
                ["8548", "Ceramic fuse", "14.50"]]
        for fmt in (pipe, aligned):
            ts = tables.extract_tables(text_doc(fmt(rows)))
            cells = {c.text: c for t in ts for r in t.rows for c in r if c.text}
            self.ok(all(v in cells for r in rows for v in r))
            self.ok(cells["Code"].review_reason == "POSSIBLE_HEADER" and cells["8548"].candidate_header == "Item")


if __name__ == "__main__":
    r = unittest.main(exit=False, verbosity=1).result
    print("DIMENSIONAL_HEADER_AUTHORITY_CHECKS %d" % CHECKS["n"])
    sys.exit(0 if r.wasSuccessful() else 1)
