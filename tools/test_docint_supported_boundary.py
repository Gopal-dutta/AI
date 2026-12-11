"""DOCINT-1A/B/C strict supported interpretation boundary (rules 1.7; capability containment rules 1.8), offline, synthetic, metamorphic.

P1  an unresolved pricing suffix never increases calculation certainty
P2  an unsupported denominator scale never keeps an unconditional derived PASS
P3  a recognised unit changed to an unsupported / conflicting / ambiguous one never keeps dimensional authority
P4  changed spacing alone never establishes a new header
P5  an alphanumeric item code changed to a numeric one never establishes a new header
P6  spacing + item-code change together never establish header identity
P7  a supported inline rate changed to an unsupported expression never makes the material item row disappear
P8  adding unresolved material evidence never increases document-total certainty
P9  compact card / GEF / chat are never more authoritative than the card
P10 clearly supported ordinary calculations and headers stay usable
Source truth (expected values, which cases may derive, which rows are material) is written here from the source
text and its arithmetic, never read from a production helper.
Run: venv\\Scripts\\python.exe tools\\test_docint_supported_boundary.py
"""
import hashlib
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.docint import analysis, chat, gef, service  # noqa: E402
from tools._docint_restricted import restricted_relation, context_relation, context_authorized, scope_restricted, context_coverage  # noqa: E402  (rules 1.11)

CHECKS = {"n": 0}
GOOD = ("PASS", "PASS_ROUNDED")
FINALS = ("SUM_OF_LINES", "GRAND_TOTAL", "PAYABLE_VS_COMPUTED")
ITEM_SCOPES = ("DOCUMENT_SUBTOTAL", "TAXABLE_BASE", "FINAL_PAYABLE")


def render(rows, style):
    if style == "aligned":
        return "\n".join("".join(v.ljust(30) for v in r[:-1]) + r[-1] for r in rows)
    return "\n".join(" | ".join(r) for r in rows)


def invoice(head, rows, total, style="pipe", name="inv"):
    text = ("TAX INVOICE\nSupplier: Larkspur Fittings\nInvoice No: LF-7\nCurrency: INR\n\n" + render([head] + rows, style)
            + "\n\nSubtotal: %s\nGrand Total: %s\nAmount Payable: %s\n" % (total, total, total))
    grids = []
    if style == "native":
        grids = [dict(kind="xlsx", page=1, sheet="Lines", rows=[[("%d:%d" % (i + 1, j + 1), v) for j, v in enumerate(r)]
                                                                  for i, r in enumerate([head] + rows)])]
    return dict(name="%s_%s.txt" % (name, style), sha256=hashlib.sha256((style + name + text).encode()).hexdigest(),
                modality="text", grids=grids, abstained=[],
                pages=[dict(page=1, text=text, method="xlsx" if grids else "txt", sheet="Lines" if grids else "",
                            structured=bool(grids), ocr_required=False, ocr_available=False)])


def text_doc(text, name="reg.txt"):
    return dict(name=name, sha256=hashlib.sha256(text.encode()).hexdigest(), modality="text", grids=[], abstained=[],
                pages=[dict(page=1, text=text, method="txt", sheet="", structured=False, ocr_required=False,
                            ocr_available=False)])


def checks(card):
    return {c["check"]: c for c in (card.get("invoice") or {}).get("checks", []) if c["scope"] == "document"}


def certainty(card):
    """0..3 per final check: 3 PASS+AUTHORIZED, 2 PASS, 1 checkable MISMATCH, 0 withheld -- summed."""
    # ORIGINAL (rules <= 1.10): read from the check's own status / authorization. Rules 1.11 (W3): every final is
    # withheld by the document-wide restriction, so the UNDERLYING certainty is read through `restricted_relation`
    # (a relation reached only as the unverified diagnostic of an otherwise-authorized scope counts as before); the
    # monotonicity property itself is unchanged -- unresolved evidence must still lower it.
    s = 0
    for k, c in checks(card).items():
        if k in FINALS:
            rel = context_relation(c)
            authorized = c["authorization"]["status"] == "AUTHORIZED" or rel != c["status"]
            s += (3 if rel in GOOD and authorized else
                  2 if rel in GOOD else 1 if rel == "MISMATCH" else 0)
    return s


H3 = ["Item code", "Condition", "Quantity"]


class Base(unittest.TestCase):
    def ok(self, cond, msg=""):
        CHECKS["n"] += 1
        self.assertTrue(cond, msg)

    def abstains(self, c, tag):
        """No unsupported derived amount, no final PASS, no AUTHORIZED item-dependent scope."""
        inv = c["invoice"]
        self.ok(not any(l["amount_basis"] == "DERIVED" for l in inv["lines"]), (tag, [l["amount_basis"] for l in inv["lines"]]))
        for k, x in checks(c).items():
            if k in FINALS:
                self.ok(x["status"] not in GOOD and x["authorization"]["status"] != "AUTHORIZED", (tag, k, x["status"]))
        auth = inv["calculation_authorization"]
        self.ok(all(auth[s]["status"] != "AUTHORIZED" for s in ITEM_SCOPES), (tag, {s: auth[s]["status"] for s in ITEM_SCOPES}))
        self.consumers(c, tag)

    def consumers(self, c, tag):
        """P9: every consumer copies the card's authority; none raises it."""
        v = service.card_view(c)
        ea, va = c["evidence_authority"].get("invoice"), (v.get("evidence_authority") or {}).get("invoice")
        self.ok(ea == va, (tag, "compact != card"))
        if ea:
            card_st = {x["check_id"]: (x["status"], x["authorization"]["status"]) for x in c["invoice"]["checks"]
                       if x["scope"] == "document"}
            self.ok({x["check_id"]: (x["status"], x["authorization"]) for x in ea["checks"]} == card_st, tag)
            txt = chat.render_summary(dict(cards=[c], classification_counts={}))
            for s, st in ea["authorization"].items():
                if st != "AUTHORIZED":
                    self.ok("%s AUTHORIZED" % s not in txt, (tag, s))
        ev = gef.case_evidence([c], "sb")
        self.ok(set(ev["links"]) == {f["fact_id"] for f in c["facts"]}, tag)
        efs = {f.fact_id: f for f in ev["facts"]}
        for f in c["facts"]:
            if f.get("semantic_status") == "UNRESOLVED" and f["key"].startswith("table."):
                self.ok("semantic:UNRESOLVED" in efs[ev["links"][f["fact_id"]]].provenance_chain, (tag, f["key"]))
        self.ok(all(c["full_extraction"]["source_accounting"]["invariants"].values()), tag)

    def supported(self, c, tag, total):
        inv = c["invoice"]
        self.ok(inv["lines"] and context_coverage(inv) == "COMPLETE", (tag, inv["item_coverage"]["status"]))  # ORIGINAL: item_coverage status (rules 1.17)
        dc = checks(c)
        for k in FINALS:
            # ORIGINAL: dc[k]["status"] in GOOD and authorization AUTHORIZED. Rules 1.11 (W3): withheld by the
            # restriction alone; the same computation reaches PASS as an unverified diagnostic.
            self.ok(context_relation(dc[k]) in GOOD, (tag, k, dc[k]["status"]))
        self.ok(Decimal(dc["SUM_OF_LINES"]["expected"]) == Decimal(total), (tag, dc["SUM_OF_LINES"]["expected"]))
        self.consumers(c, tag)

    def restricted(self, c, tag):
        """CAPABILITY CONTAINMENT, Restriction A (rules 1.8): a line with NO printed amount is never given q x r as
        its contribution. Quantity and rate stay located facts, the amount stays UNRESOLVED with the restriction
        reason, every item-dependent final is NOT_CHECKABLE with an UNRESOLVED authorization."""
        inv = c["invoice"]
        for ln in inv["lines"]:
            self.ok(ln["amount_basis"] == "UNRESOLVED" and {"quantity", "rate"} <= set(ln["fields"]), (tag, ln["amount_basis"]))
            self.ok(any(m.startswith("ITEM_AMOUNT_DERIVATION_RESTRICTED") for m in ln["unresolved_inputs"]), tag)
        dc = checks(c)
        for k in FINALS:
            self.ok(dc[k]["status"] == "NOT_CHECKABLE" and dc[k]["authorization"]["status"] == "UNRESOLVED",
                    (tag, k, dc[k]["status"], dc[k]["authorization"]["status"]))
        self.consumers(c, tag)


class Pricing(Base):
    def test_P1_unresolved_suffix_never_increases_certainty(self):
        # ORIGINAL (rules 1.7): the missing-amount base derived 2 x 30.00 = 60.00 and was supported. CAPABILITY
        # CONTAINMENT A (rules 1.8): it is restricted; the supported reference now PRINTS its amount (B: 'per kg'
        # with '2 kg' verifies 2 x 30.00 against the printed 60.00).
        self.restricted(analysis.analyse_document(invoice(["Description", "Quantity", "Rate per kg", "Amount"],
                                                          [["Brass rod", "2 kg", "30.00", ""]], "60.00", name="p1base")), "p1base")
        base = analysis.analyse_document(invoice(["Description", "Quantity", "Rate per kg", "Amount"],
                                                 [["Brass rod", "2 kg", "30.00", "60.00"]], "60.00", name="p1base_printed"))
        self.supported(base, "p1base_printed", "60.00")
        self.ok(any(x["check"] == "LINE_AMOUNT" and context_relation(x) in GOOD for x in base["invoice"]["checks"]), "p1base")                                       # 2 x 30.00 = 60.00  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
        for i, suffix in enumerate((" per day", " per month", "/m", " approx", " (x 10)")):
            c = analysis.analyse_document(invoice(["Description", "Quantity", "Rate per kg" + suffix, "Amount"],
                                                  [["Brass rod", "2 kg", "30.00", ""]], "60.00", name="p1_%d" % i))
            self.abstains(c, "p1" + suffix)
            self.ok(certainty(c) < certainty(base), ("p1" + suffix, certainty(c), certainty(base)))
            un = c["invoice"]["lines"][0]["unit_basis"]["unresolved_pricing"]
            self.ok(un and un[0]["raw"].startswith("kg") and suffix.strip(" ()/")[:3] in un[0]["raw"], (suffix, un))  # all wording kept

    def test_P2_denominator_scale_never_derives(self):
        for style in ("pipe", "native"):
            for i, head in enumerate(("Rate per 10 kg", "Rate per 100 kg", "Rate per 1,000 kg", "Rate/100 kg",
                                      "Price per 12 pcs")):
                qty = "2 pcs" if "pcs" in head else "2 kg"
                c = analysis.analyse_document(invoice(["Description", "Quantity", head, "Amount"],
                                                      [["Brass rod", qty, "30.00", ""]], "60.00", style, "p2_%d" % i))
                tag = "p2/%s/%s" % (style, head)
                self.abstains(c, tag)
                ub = c["invoice"]["lines"][0]["unit_basis"]
                self.ok(ub["status"] == "UNRESOLVED" and not ub["derivable"], (tag, ub["status"]))
                self.ok(ub["unresolved_pricing"] and ub["unresolved_pricing"][0]["scale"] not in ("", "1"), (tag, ub))
                # the denominator's own source location is the HEADER cell, never the data cell
                ref = ub["unresolved_pricing"][0]["ref"]
                self.ok(ref and ref.get("excerpt") == head, (tag, ref))
                ci = c["invoice"]["item_coverage"]["calculation_inputs"]
                self.ok([x["line_no"] for x in ci["unit_unresolved_lines"]] == [1], tag)
                self.ok(any(head.split(" ", 1)[1][:3] in d["reason"] or head[4:] in d["reason"]
                            for d in c["evidence_authority"]["invoice"]["unit_unresolved_detail"]), tag)

    def test_P3_unit_changed_to_unsupported_never_keeps_authority(self):
        # ORIGINAL (rules 1.7): the missing-amount base derived 2 x 30.00 = 60.00 and was supported. CAPABILITY
        # CONTAINMENT A (rules 1.8): it is restricted; the supported reference now PRINTS its amount (B: 'per kg'
        # with '2 kg' verifies 2 x 30.00 against the printed 60.00).
        self.restricted(analysis.analyse_document(invoice(["Description", "Quantity", "Rate per kg", "Amount"],
                                                          [["Brass rod", "2 kg", "30.00", ""]], "60.00", name="p3base")), "p3base")
        base = analysis.analyse_document(invoice(["Description", "Quantity", "Rate per kg", "Amount"],
                                                 [["Brass rod", "2 kg", "30.00", "60.00"]], "60.00", name="p3base_printed"))
        self.supported(base, "p3base_printed", "60.00")
        self.ok(any(x["check"] == "LINE_AMOUNT" and context_relation(x) in GOOD for x in base["invoice"]["checks"]), "p3base")  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
        for i, (qty, head) in enumerate((("2 tons", "Rate per tonne"), ("2 kg", "Rate per bag"),
                                         ("2 kg", "Rate per frobnitz"), ("2 dozen", "Rate per piece"),
                                         ("2 kg", "Rate per kg"))):
            extra = i == 4                   # explicit conflicting UOM column beside the same quantity
            head_row = ["Description", "Quantity", "UOM", head, "Amount"] if extra else ["Description", "Quantity", head, "Amount"]
            row = ["Brass rod", qty, "pcs", "30.00", ""] if extra else ["Brass rod", qty, "30.00", ""]
            c = analysis.analyse_document(invoice(head_row, [row], "60.00", name="p3_%d" % i))
            self.abstains(c, "p3/%s/%s" % (qty, head))
            self.ok(certainty(c) < certainty(base), (qty, head))


class Headers(Base):
    def candidate(self, text, material, following, tag):
        c = analysis.analyse_document(text_doc(text, tag + ".txt"))
        ts = c["full_extraction"]["tables"]
        cells = [(t, x) for t in ts for r in t["rows"] for x in r if x["text"]]
        for v in material + following:
            hits = [(t, x) for t, x in cells if x["text"] == v]
            self.ok(hits, (tag, "value lost", v))                                         # nothing dropped
            for t, x in hits:
                self.ok(t["header_row"] != x["row"], (tag, v, "authoritative header"))
                self.ok(x["semantic_status"] == "UNRESOLVED", (tag, v, x["semantic_status"]))
        led = c["full_extraction"]["source_accounting"]
        for v in material:
            e = [x for x in led["entries"] if x["ref"]["table_id"] and v in x["excerpt"]]
            self.ok(e and all(x["disposition"] != "HEADER" and x["materiality"] != "NOT_MATERIAL" for x in e), (tag, v))
        self.consumers(c, tag)
        return c

    def aligned(self, rows, w):
        return "\n".join("".join(v.ljust(w) for v in r[:-1]) + r[-1] for r in rows)

    def test_P4_spacing_alone(self):
        m, n = ["Replacement", "Repair", "Stock"], ["ZX-20", "Dry", "7"]                  # alphanumeric code kept
        for w in (16, 20, 44):
            text = "Stock Register\n" + self.aligned([H3, ["ZX-19", "Wet", "4"]], 36) + "\n" + self.aligned([m, n], w)
            self.candidate(text, m, n, "p4_%d" % w)

    def test_P5_code_type_change_alone(self):
        m, n = ["Replacement", "Repair", "Stock"], ["00519", "Dry", "7"]                  # same geometry
        self.candidate("Stock Register\n" + self.aligned([H3, ["ZX-19", "Wet", "4"], m, n], 36), m, n, "p5_aligned")
        self.candidate("Stock Register\n" + "\n".join(" | ".join(r) for r in [H3, ["ZX-19", "Wet", "4"], m, n]), m, n,
                       "p5_pipe")

    def test_P6_spacing_and_code_change_together(self):
        m, n = ["Replacement", "Repair", "Stock"], ["00519", "Dry", "7"]
        head = self.aligned([H3, ["ZX-19", "Wet", "4"]], 36)
        for tag, tail in (("shift16", self.aligned([m, n], 16)),
                          ("right", "%-12s%16s%10s\n%-12s%16s%10s" % tuple(m + n)),
                          ("shift24", self.aligned([m, n], 24))):
            self.candidate("Stock Register\n" + head + "\n" + tail, m, n, "p6_" + tag)


class Scope(Base):
    def test_P7_unsupported_inline_rate_keeps_item_material(self):
        head = ["Description", "Quantity", "Unit Price", "Amount"]
        # ORIGINAL (rules 1.7): the missing-amount base was supported. CONTAINMENT A: restricted; printed reference.
        self.restricted(analysis.analyse_document(invoice(head, [["Brass rod", "2 pcs", "30.00", ""]], "60.00",
                                                          name="p7base")), "p7base")
        good = analysis.analyse_document(invoice(head, [["Brass rod", "2 pcs", "30.00", "60.00"]], "60.00", name="p7printed"))
        self.supported(good, "p7printed", "60.00")
        for i, rate in enumerate(("30.00 / 100 pcs", "30.00 per kg per day", "@ 30 per 100", "30.00/10 pcs")):
            c = analysis.analyse_document(invoice(head, [["Brass rod", "2 pcs", rate, ""]], "60.00", name="p7_%d" % i))
            tag = "p7/" + rate
            self.abstains(c, tag)
            inv = c["invoice"]
            cov = inv["item_coverage"]
            texts = [u["text"] for u in cov["unresolved_rows"]] + [
                l["fields"].get("description", {}).get("value", "") for l in inv["lines"]]
            self.ok(any("Brass rod" in t for t in texts), (tag, "material item row not in item scope", cov["status"]))
            self.ok(cov["status"] != "NOT_APPLICABLE", (tag, cov["status"]))
            led = c["full_extraction"]["source_accounting"]["entries"]
            row = [e for e in led if "Brass rod" in e["excerpt"]]
            self.ok(row and all(e["materiality"] != "NOT_MATERIAL" for e in row), (tag, row))
            # ORIGINAL (rules 1.7): I13 printed subtotal = printed total stayed PASS here. CAPABILITY CONTAINMENT E
            # (rules 1.8): the retained UNRESOLVED item row above the subtotal is a potentially applicable component
            # whose place (inside the subtotal or added to it) is not established -> the identity abstains, cited.
            st = [x for x in inv["checks"] if x["check"] == "STATED_TOTAL_COMPONENTS"]
            self.ok(st and all(x["status"] == "NOT_CHECKABLE" and x["authorization"]["status"] == "UNRESOLVED"
                               and "STATED_COMPONENT_UNRESOLVED" in x["authorization"]["blockers"] for x in st), (tag, st))

    def test_P8_unresolved_evidence_never_increases_total_certainty(self):
        head = ["Description", "Quantity", "Unit Price", "Amount"]
        rows = [["Brass rod", "2", "30.00", "60.00"], ["Steel pin", "4", "5.00", "20.00"]]
        base = analysis.analyse_document(invoice(head, rows, "80.00", name="p8base"))
        self.supported(base, "p8base", "80.00")                                       # 60 + 20 = 80
        for i, extra in enumerate((["Copper lug", "3 pcs", "12.00 / 10 pcs", ""], ["Copper lug", "pending", "", ""],
                                   ["Copper lug", "3", "", ""], ["", "3", "12.00", "36.00"])):
            c = analysis.analyse_document(invoice(head, rows + [extra], "80.00", name="p8_%d" % i))
            self.ok(certainty(c) < certainty(base), (extra, certainty(c), certainty(base)))
            for k, x in checks(c).items():
                if k in FINALS:
                    self.ok(x["status"] not in GOOD, (extra, k, x["status"]))
            self.consumers(c, "p8_%d" % i)


class SupportedControls(Base):
    def test_P10_supported_calculations_and_headers(self):
        cases = [(["Description", "Quantity", "Unit Price", "Amount"], ["Brass rod", "2", "30.00", ""], "60.00"),
                 (["Description", "Quantity", "Rate per piece", "Amount"], ["Brass rod", "2 pcs", "30.00", ""], "60.00"),
                 (["Description", "Quantity", "Rate/kg", "Amount"], ["Brass rod", "2.5 kg", "30.00", ""], "75.00"),
                 (["Description", "Quantity", "Rate per unit", "Amount"], ["Brass rod", "2 pcs", "30.00", ""], "60.00"),
                 (["Description", "Quantity", "Rate per box of 12 pcs", "Amount"], ["Brass rod", "2 boxes", "30.00", ""], "60.00"),
                 (["Description", "Quantity", "Unit Price (per piece)", "Amount"], ["Brass rod", "3 nos", "30.00", ""], "90.00"),
                 (["Description", "Quantity", "Rate", "Amount"], ["Brass rod", "2", "30.00", "60.00"], "60.00")]
        for style in ("pipe", "native"):
            for i, (head, row, total) in enumerate(cases):
                if not row[-1]:
                    # ORIGINAL (rules 1.7): the blank amount derived q x r and was supported. CONTAINMENT A: restricted
                    # (pipe); the same pricing basis with its amount PRINTED stays supported (B) in both styles.
                    if style == "pipe":
                        self.restricted(analysis.analyse_document(invoice(head, [row], total, style, "p10_%d" % i)),
                                        "p10/%s/%d/blank" % (style, i))
                    row = row[:-1] + [total]
                c = analysis.analyse_document(invoice(head, [row], total, style, "p10p_%d" % i))
                self.supported(c, "p10/%s/%d" % (style, i), total)
                self.ok(any(x["check"] == "LINE_AMOUNT" and context_relation(x) in GOOD for x in c["invoice"]["checks"]),  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
                        ("p10 line arithmetic", style, i))
        # supported headers: initial, repeated, markdown rule, native grid header
        # ORIGINAL (rules 1.7) also: a different cell count after data was a supported new header. CAPABILITY
        # CONTAINMENT C (rules 1.8): a width change is not header identity -- that table is a candidate, every cell
        # retained UNRESOLVED (asserted below).
        rep = [H3, ["ZX-19", "Wet", "4"], H3, ["00519", "Dry", "7"]]
        for text in ("\n".join(" | ".join(r) for r in rep),
                     "\n".join("".join(v.ljust(36) for v in r[:-1]) + r[-1] for r in rep),
                     "| Item code | Condition | Quantity |\n|---|---|---|\n| ZX-19 | Wet | 4 |\n\n"
                     "| Code | Description | Rate |\n|---|---|---|\n| 8549 | Fuse | 17.00 |"):
            # ORIGINAL: with the 'Stock Register' title line -> every body cell SUPPORTED. rules 1.17: a plain line
            # above the labels is unresolved header context (that reason only); the supported control is the same
            # table opening its page
            c = analysis.analyse_document(text_doc("Stock Register\n" + text))
            ts = c["full_extraction"]["tables"]
            self.ok(ts and all(t["header_row"] is not None for t in ts), [(t["header_row"]) for t in ts])
            first = ts[0]
            self.ok(all(x["review_reason"] in ("HEADER_CONTEXT_UNRESOLVED", "GROUPED_HEADER_UNRESOLVED")
                        for r in first["rows"][first["header_row"] + 1:] for x in r
                        if x["text"] and x["semantic_status"] != "SUPPORTED"), text[:30])
            self.consumers(c, "p10hdr")
            c = analysis.analyse_document(text_doc(text))
            ts = c["full_extraction"]["tables"]
            self.ok(ts and all(t["header_row"] is not None for t in ts), [(t["header_row"]) for t in ts])
            self.ok(all(x["semantic_status"] == "SUPPORTED" for t in ts[:1] for r in t["rows"][t["header_row"] + 1:]
                        for x in r if x["text"] and r != t["rows"][t["header_row"]]), text[:30])
            self.consumers(c, "p10hdr")
        wide = "\n".join(" | ".join(r) for r in [H3, ["ZX-19", "Wet", "4"], ["Code", "Description", "Rate", "Amount"],
                                                  ["8549", "Fuse", "17.00", "17.00"]])
        c = analysis.analyse_document(text_doc("Stock Register\n" + wide))
        t2 = [t for t in c["full_extraction"]["tables"] if any(x["text"] == "Code" for r in t["rows"] for x in r)]
        self.ok(t2 and t2[0]["header_row"] is None, [t["header_row"] for t in t2])
        self.ok(all(x["semantic_status"] == "UNRESOLVED" for r in t2[0]["rows"] for x in r if x["text"]), "wide candidate")
        self.ok({"Code", "8549", "Fuse", "17.00"} <= {x["text"] for r in t2[0]["rows"] for x in r}, "wide cells kept")
        self.consumers(c, "p10wide")
        nat = dict(text_doc("x"), grids=[dict(kind="xlsx", page=1, sheet="S", rows=[
            [("A1", "Item code"), ("B1", "Condition"), ("C1", "Quantity")], [("A2", "ZX-19"), ("B2", "Wet"), ("C2", 4)],
            [("A3", "00519"), ("B3", "Dry"), ("C3", 7)]])])
        nat["pages"][0].update(method="xlsx", sheet="S", structured=True)
        c = analysis.analyse_document(nat)
        g = [t for t in c["full_extraction"]["tables"] if t["kind"] == "xlsx"]
        self.ok(g and g[0]["header_row"] == 0 and all(x["semantic_status"] == "SUPPORTED" for r in g[0]["rows"][1:]
                                                      for x in r if x["text"]))


if __name__ == "__main__":
    r = unittest.main(exit=False, verbosity=1).result
    print("SUPPORTED_BOUNDARY_CHECKS %d" % CHECKS["n"])
    sys.exit(0 if r.wasSuccessful() else 1)
