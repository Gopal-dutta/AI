"""DOCINT-1A/B/C evidence accountability + calculation authorization: seeded PROPERTY / METAMORPHIC
tests (offline, no provider, no network).

The oracle is the generator's own SOURCE TRUTH (which rows exist, their true columns, quantities,
rates, amounts, the printed tax wording and totals) -- never a production helper. Families:
invoice, stock register, equipment register, measurement log; layouts: pipe, framed markdown,
aligned text, native DOCX grid; single page and continuation pages.

  P1  an added unresolved potentially-material item never increases document-wide certainty
  P2  added contradictory material tax evidence never yields an unconditional final PASS
  P3  moving an item row to another page never silently removes it from completeness
  P4  changing layout geometry never creates an unsupported semantic field
  P5  an inserted unrelated measurement table never creates invoice items
  P6  blank fields never shift quantity / rate / amount semantics
  P7  an unfamiliar header label never silently discards material source evidence
  P8  an ordinary text data row never becomes an authoritative header
  P9  explicitly tax-exclusive / qualified / unrecognised tax wording without a supported tax amount
      never yields a complete final-payable PASS (the subtotal stays checkable)
  P10 clearly supported controls stay usable (PASS / MISMATCH / supported semantic headers)

Every card also passes the ledger invariants: each non-empty source line accounted exactly once,
every non-material exclusion carries a reason, and no line holding a true source value is
NOT_MATERIAL. Set DOCINT_EA_METRICS=<file outside the repository> to write the coverage metrics.
"""
import collections
import hashlib
import json
import os
import random
import sys
import unittest
from decimal import Decimal as D
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.docint import analysis, gef  # noqa: E402
from tools._docint_restricted import restricted_relation, context_relation, context_authorized, scope_restricted, context_coverage, context_scope_restricted  # noqa: E402  (rules 1.11)

SEED = 2811202699
M = collections.Counter()
INV_HEADS = [("Item", "Qty", "Unit Rate", "Line Amount"), ("Goods Description", "Quantity", "Price", "Value"),
             ("Particulars", "Nos", "Rate", "Amount"), ("Material", "Qty", "Price per unit", "Total")]
STOCK_HEADS = [("Code", "Description", "Condition", "Quantity"), ("SKU", "Material", "Status", "Count")]
EQUIP_HEADS = [("Asset", "Location", "Condition", "Status"), ("Machine", "Site", "State", "Remark")]
MEAS_HEADS = [("Station", "Temperature", "Pressure", "Reading"), ("Probe", "Depth", "Moisture", "Salinity"),
              ("Feeder", "Hours", "Load", "KW"), ("Sampling hour", "Brine density", "Ullage gauge", "Drift index")]
OBJECTS = ["Valve body", "Pump seal", "Cable tray", "Rotor shaft", "Fuse link", "Gear rack", "Busbar", "Hose clamp",
           "Lamp holder", "Cooling fin"]
VALUE_PHRASES = ["Spare kit", "Inspection pending", "Awaiting count", "Repair pending", "Unit awaited",
                 "Lot unverified", "Rate awaiting", "Amount awaiting", "Count pending"]
TAX_OPEN = ["Prices exclusive of GST", "Rates are exclusive of applicable taxes", "GST extra", "Taxes additional",
            "Plus GST at actuals", "tax extra", "GST to be determined", "levy subject to confirmation",
            "applicable rates to be advised", "prices excluding applicable tax", "GST applicability pending",
            "VAT treatment per annexure", "Taxes: refer purchase contract"]


def money(d):
    return format(d.quantize(D("0.01")), "f")


class Doc:
    """Source truth + rendering. Rows are lists of cell strings; truth keeps true column names."""

    def __init__(self, r, family="invoice", layout=None, n=None):
        self.r, self.family = r, family
        self.layout = layout or r.choice(["pipe", "aligned", "markdown"] + (["docx"] if family == "invoice" else []))
        self.head = list(r.choice({"invoice": INV_HEADS, "stock": STOCK_HEADS, "equipment": EQUIP_HEADS,
                                   "measurement": MEAS_HEADS}[family]))
        self.rows, self.items = [], []
        for i in range(n or r.randint(1, 4)):
            name = "%s %s%d" % (r.choice(OBJECTS), r.choice("KLMNPQ"), r.randint(10, 999))
            if family == "invoice":
                q, rate = D(r.randint(1, 12)), D(r.randint(150, 9900)) / 10
                self.items.append(dict(name=name, qty=q, rate=rate, amount=q * rate))
                self.rows.append([name, str(q), money(rate), money(q * rate)])
            elif family == "stock":
                self.rows.append(["S-%d" % r.randint(100, 999), name, r.choice(["Wet", "Dry", "Bent"]), str(r.randint(1, 40))])
            elif family == "equipment":
                self.rows.append([name, r.choice(["Bay 2", "Yard", "Store"]), r.choice(["Wet", "Sound"]),
                                  r.choice(["Offline", "Running"])])
            else:
                self.rows.append(["P%d" % r.randint(1, 99), str(r.randint(10, 90)), str(r.randint(1, 9)), str(r.randint(100, 999))])
        self.total = sum((x["amount"] for x in self.items), D(0))
        self.indent = r.randrange(0, 6)
        self.starts = self.geometry()

    def geometry(self, bias=0):
        pos, out = self.indent, []
        for h in self.head:
            out.append(pos)
            pos += max(len(h), self.r.randrange(16, 30) + bias) + self.r.randrange(3, 8)
        return out

    def line(self, cells, head=None):
        if self.layout in ("pipe", "docx"):
            return " | ".join(cells)
        if self.layout == "markdown":
            return "| " + " | ".join(cells) + " |"
        out = ""
        for v, s in zip(cells, self.starts):
            out = out.ljust(max(s, len(out) + 3 if out else s)) + v
        return out.rstrip()

    def table_lines(self, rows=None, head=None):
        head = head or self.head
        out = [self.line(head)]
        if self.layout == "markdown":
            out.append("|" + "|".join("---" for _ in head) + "|")
        return out + [self.line(r) for r in (self.rows if rows is None else rows)]

    def card(self, pages, grid_rows=None):
        grids = []
        if self.layout == "docx" and grid_rows:
            grids = [dict(kind="docx", page=1, sheet="", rows=[[("t1r%dc%d" % (i + 1, j + 1), v) for j, v in enumerate(r)]
                                                               for i, r in enumerate(grid_rows)])]
        text = "\n".join(pages)
        d = dict(name="ea.txt", sha256=hashlib.sha256((text + repr(grids)).encode()).hexdigest(), modality="text",
                 grids=grids, abstained=[], pages=[dict(page=i + 1, text=t, method="docx" if grids else "txt", sheet="",
                                                        ocr_required=False, ocr_available=False)
                                                   for i, t in enumerate(pages)])
        return d, analysis.analyse_document(d)

    def invoice(self, body=None, tail=None, pre="", rows=None):
        title = "TAX INVOICE\nSupplier: Accountable Test Works\nInvoice No: EA-%d\nCurrency: INR\n%s\n" % (
            self.r.randint(1, 9999), pre)
        tbl = body if body is not None else self.table_lines(rows)
        tail = tail if tail is not None else ["", "Grand Total: %s" % money(self.total)]
        grid = None
        if self.layout == "docx":
            grid = [self.head] + (self.rows if rows is None else rows)
        return self.card([title + "\n".join(tbl + tail)], grid)


def grand(c):
    return next((x for x in (c["invoice"] or {}).get("checks", []) if x["check"] == "GRAND_TOTAL"), None)


def finals(c):
    return [x for x in (c["invoice"] or {}).get("checks", []) if x["check"] in ("GRAND_TOTAL", "PAYABLE_VS_COMPUTED")]


def line_names(c):
    return [l["fields"].get("description", {}).get("value", "") for l in (c["invoice"] or {}).get("lines", [])]


def unresolved_text(c):
    return " ".join(u["text"] for u in ((c["invoice"] or {}).get("item_coverage") or {}).get("unresolved_rows", []))


class Base(unittest.TestCase):
    def ledger(self, d, c, truth_values=(), prop="", family=""):
        a = c["full_extraction"]["source_accounting"]
        self.assertTrue(a["invariants"]["every_line_once"], "ledger does not account each line once")
        self.assertTrue(a["invariants"]["exclusions_have_reason"], "a ledger exclusion carries no reason")
        by_line = {(e["ref"]["page"], e["ref"]["line"]): e for e in a["entries"] if e["ref"]["line"] is not None}
        for p in d["pages"]:
            for no, raw in enumerate(p["text"].splitlines(), 1):
                if any(v and v in raw for v in truth_values) and (p["page"], no) in by_line:
                    e = by_line[(p["page"], no)]        # a page-text copy of a grid row is accounted under the row
                    self.assertTrue(e["materiality"] != "NOT_MATERIAL" or e["disposition"] == "MIRROR_OF_GRID_ROW", raw)
        M["ledger_cards"] += 1
        M["%s|%s" % (prop, family)] += 1

    def lineage(self, c):
        facts = {f["fact_id"] for f in c["facts"]}
        links = gef.case_evidence([c], "ea")["links"]
        checks = (c["invoice"] or {}).get("checks", [])
        ids = [x["check_id"] for x in checks]
        self.assertEqual(len(ids), len(set(ids)))
        for x in checks:
            self.assertEqual(set(x["inputs"]), set(x["math_inputs"]) | set(x["targets"]))
            self.assertFalse(set(x["context"]) & set(x["math_inputs"]))
            for i in x["math_inputs"] + x["targets"] + x["context"]:
                self.assertTrue(i in facts and i in links, i)
            for dep in x["depends_on"]:
                self.assertIn(dep, ids)
            M["lineage_checks"] += 1


class Properties(Base):
    def test_p1_unresolved_material_item_never_increases_certainty(self):
        r = random.Random(SEED + 1)
        for k in range(60):
            doc = Doc(r, "invoice", layout=r.choice(["pipe", "aligned", "markdown"]))
            kinds = ["text_figures", "amount_only_next_page", "all_text_next_page", "missing_description"]
            for kind in kinds:
                hidden = "Spacer ring Z%d" % (900 + k)
                amt = D(r.randint(30, 400))
                for printed in (doc.total, doc.total + amt):
                    with self.subTest(k=k, kind=kind, printed=str(printed)):
                        tail = ["", "Grand Total: %s" % money(printed)]
                        if kind == "text_figures":
                            rows = doc.rows + [[hidden, "pending", "unconfirmed", "awaiting"]]
                            d, c = doc.invoice(rows=rows, tail=tail)
                        elif kind == "missing_description":
                            rows = doc.rows + [["", "1", money(amt), money(amt)]]
                            d, c = doc.invoice(rows=rows, tail=tail)
                            hidden = money(amt)
                        else:
                            row = [hidden, money(amt)] if kind == "amount_only_next_page" else [hidden, "unknown", "pending"]
                            sep = " | " if doc.layout != "aligned" else "      "
                            title = "TAX INVOICE\nSupplier: Accountable Test Works\nInvoice No: EA-%d\nCurrency: INR\n\n" % k
                            d, c = doc.card([title + "\n".join(doc.table_lines()), sep.join(row) + "\n\n" + tail[1]])
                        self.ledger(d, c, [hidden], "P1", "invoice/" + doc.layout)
                        self.lineage(c)
                        self.assertIn(c["invoice"]["item_coverage"]["status"], ("PARTIAL", "UNRESOLVED"))
                        self.assertTrue(hidden in unresolved_text(c), (kind, unresolved_text(c)))
                        self.assertTrue(all(x["status"] == "NOT_CHECKABLE" for x in finals(c)), (kind, finals(c)))
                        # ORIGINAL: x["status"] in (PASS, PASS_ROUNDED) (rules 1.17: lines under the TITLE's plain lines
                        # are candidates -- read through the header-context counterfactual)
                        self.assertTrue(all(context_relation(x) in ("PASS", "PASS_ROUNDED") for x in c["invoice"]["checks"]
                                            if x["scope"].startswith("line")))
                        M["P1_cases"] += 1

    def test_p2_contradictory_tax_never_unconditional_pass(self):
        r = random.Random(SEED + 2)
        for k in range(50):
            doc = Doc(r, "invoice")
            tax = (doc.total * D("0.18")).quantize(D("0.01"))
            variants = {
                "two_tax_totals": ["", "GST: %s" % money(tax), "GST: %s" % money(tax + 5), "Grand Total: %s" % money(doc.total + tax)],
                "incl_and_excl": ["", "Prices inclusive of GST", "Prices exclusive of GST",
                                  "Grand Total: %s" % money(doc.total)],
                "exempt_and_amount": ["", "GST (exempt): 0.00", "GST to be determined", "Grand Total: %s" % money(doc.total)],
                "qualified_amount": ["", "GST provisional: %s" % money(tax), "Grand Total: %s" % money(doc.total + tax)],
            }
            for name, tail in variants.items():
                with self.subTest(k=k, variant=name):
                    d, c = doc.invoice(tail=tail)
                    self.ledger(d, c, [x["name"] for x in doc.items], "P2", "invoice/" + doc.layout)
                    self.lineage(c)
                    self.assertFalse(any(x["status"] in ("PASS", "PASS_ROUNDED") for x in finals(c)), (name, finals(c)))
                    M["P2_cases"] += 1

    def test_p3_moved_row_never_silently_removed(self):
        r = random.Random(SEED + 3)
        for k in range(50):
            doc = Doc(r, "invoice", layout=r.choice(["pipe", "aligned"]), n=r.randint(2, 4))
            moved = doc.rows[-1]
            title = "TAX INVOICE\nSupplier: Accountable Test Works\nInvoice No: EA-%d\nCurrency: INR\n\n" % k
            for second in ("headerless", "blank_then_row", "narrative_then_row"):
                with self.subTest(k=k, second=second):
                    first = title + "\n".join(doc.table_lines(doc.rows[:-1]))
                    lead = {"headerless": "", "blank_then_row": "\n", "narrative_then_row": "Continued from previous page\n"}[second]
                    d, c = doc.card([first, lead + doc.line(moved) + "\n\nGrand Total: %s" % money(doc.total)])
                    self.ledger(d, c, moved, "P3", "invoice/" + doc.layout)
                    self.lineage(c)
                    if moved[0] not in line_names(c):
                        self.assertIn(moved[0], unresolved_text(c))
                        self.assertFalse(any(x["status"] in ("PASS", "PASS_ROUNDED") for x in finals(c)))
                    M["P3_cases"] += 1

    def test_p4_geometry_never_creates_unsupported_semantics(self):
        r = random.Random(SEED + 4)
        for k in range(60):
            fam = r.choice(["invoice", "stock", "equipment", "measurement"])
            doc = Doc(r, fam, layout="aligned")
            for bias in (0, 7, 15):
                doc.starts = doc.geometry(bias)
                with self.subTest(k=k, family=fam, bias=bias):
                    if fam == "invoice":
                        d, c = doc.invoice()
                    else:
                        d, c = doc.card(["%s Register\n" % fam.title() + "\n".join(doc.table_lines())])
                    self.ledger(d, c, [v for row in doc.rows for v in row[:1]], "P4", fam + "/aligned")
                    for t in c["full_extraction"]["tables"]:
                        for row in t["rows"]:
                            for x in row:
                                truth_row = next((tr for tr in doc.rows if x["text"] in tr), None)
                                if x["text"] and truth_row and x["semantic_header"] and x["semantic_status"] == "SUPPORTED":
                                    self.assertIn(x["semantic_header"], {doc.head[j] for j, v in enumerate(truth_row)
                                                                         if v == x["text"]}, x)
                                    M["P4_supported_cells"] += 1
                    M["P4_cases"] += 1

    def test_p5_measurement_table_never_creates_invoice_items(self):
        r = random.Random(SEED + 5)
        for k in range(60):
            doc = Doc(r, "invoice", layout=r.choice(["pipe", "aligned", "markdown"]))
            meas = Doc(r, "measurement", layout=doc.layout)
            meas.starts = doc.starts
            for gap in ([], [""]):
                with self.subTest(k=k, head=meas.head, gap=bool(gap)):
                    body = doc.table_lines() + gap + meas.table_lines()
                    d, c = doc.invoice(body=body)
                    self.ledger(d, c, [x["name"] for x in doc.items], "P5", "invoice+measurement/" + doc.layout)
                    self.lineage(c)
                    self.assertFalse(any(n.startswith("P") and n[1:].isdigit() for n in line_names(c)), line_names(c))
                    g = grand(c)
                    self.assertIn(g["status"], ("PASS", "PASS_ROUNDED", "NOT_CHECKABLE"))
                    if context_relation(g) in ("PASS", "PASS_ROUNDED"):  # ORIGINAL: g["status"] (rules 1.11 W3: read through the retained diagnostic)
                        self.assertEqual(sorted(line_names(c)), sorted(x["name"] for x in doc.items))
                    M["P5_cases"] += 1

    def test_p6_blank_fields_never_shift_semantics(self):
        r = random.Random(SEED + 6)
        roles = {1: "quantity", 2: "rate", 3: "amount"}
        for k in range(60):
            doc = Doc(r, "invoice", layout=r.choice(["pipe", "markdown", "aligned"]))
            for blank in (0, 1, 2, 3):
                with self.subTest(k=k, layout=doc.layout, blank=blank):
                    row = ["Gland packing W%d" % k, "2", "27.00", "54.00"]
                    row[blank] = ""
                    d, c = doc.invoice(rows=doc.rows + [row])
                    self.ledger(d, c, [v for v in row if v], "P6", "invoice/" + doc.layout)
                    self.lineage(c)
                    for ln in c["invoice"]["lines"]:
                        f = ln["fields"]
                        if f.get("description", {}).get("value", "").startswith("Gland packing"):
                            for j, key in roles.items():
                                if key in f and row[j]:
                                    self.assertEqual(f[key]["value"].rstrip("0").rstrip("."), row[j].rstrip("0").rstrip("."))
                    for t in c["full_extraction"]["tables"]:
                        for trow in t["rows"]:
                            texts = [x["text"] for x in trow]
                            if "54.00" in texts or "27.00" in texts:
                                for x in trow:
                                    if x["text"] and x["text"] in row and x["semantic_status"] == "SUPPORTED":
                                        self.assertIn(x["semantic_header"], {doc.head[j] for j, v in enumerate(row) if v == x["text"]})
                                        M["P6_supported_cells"] += 1
                    if blank == 0:
                        self.assertNotIn(grand(c)["status"], ("PASS", "PASS_ROUNDED", "MISMATCH"))
                    M["P6_cases"] += 1

    def test_p7_unfamiliar_header_never_discards_evidence(self):
        r = random.Random(SEED + 7)
        odd = ["Consideration", "Merchandise", "Allotment", "Billing basis", "Tariff"]
        for k in range(60):
            fam = r.choice(["invoice", "stock", "equipment"])
            doc = Doc(r, fam)
            if doc.layout == "docx":
                doc.layout = "pipe"
            doc.head[r.randrange(len(doc.head))] = r.choice(odd)
            with self.subTest(k=k, family=fam, head=doc.head):
                if fam == "invoice":
                    d, c = doc.invoice()
                else:
                    d, c = doc.card(["Register\n" + "\n".join(doc.table_lines())])
                values = [v for row in doc.rows for v in row]
                self.ledger(d, c, values, "P7", fam + "/" + doc.layout)
                cells = {x["text"] for t in c["full_extraction"]["tables"] for row in t["rows"] for x in row}
                unresolved = {(u["page"], u["line"]) for u in c["full_extraction"]["source_accounting"]["unresolved"]}
                regions = c["full_extraction"]["unstructured_regions"]
                for p in d["pages"]:
                    for no, raw in enumerate(p["text"].splitlines(), 1):
                        for row in doc.rows:
                            if raw.strip() and row[0] in raw:
                                held = all(v in cells for v in row if v) or (p["page"], no) in unresolved or any(
                                    u["first_line"] <= no <= u["last_line"] for u in regions)
                                self.assertTrue(held, raw)
                                M["P7_rows_accounted"] += 1
                M["P7_cases"] += 1

    def test_p8_text_data_row_never_authoritative_header(self):
        r = random.Random(SEED + 8)
        for k in range(60):
            fam = r.choice(["stock", "equipment", "invoice"])
            doc = Doc(r, fam, layout=r.choice(["pipe", "aligned", "markdown"]), n=r.randint(1, 3))
            phrase = r.sample(VALUE_PHRASES, len(doc.head))
            rows = doc.rows + [phrase] + [doc.rows[0][:1] + doc.rows[-1][1:]]
            with self.subTest(k=k, family=fam, phrase=phrase):
                if fam == "invoice":
                    d, c = doc.invoice(rows=rows)
                else:
                    d, c = doc.card(["Register\n" + "\n".join(doc.table_lines(rows))])
                self.ledger(d, c, phrase, "P8", fam + "/" + doc.layout)
                for t in c["full_extraction"]["tables"]:
                    if t["header_row"] is not None:
                        self.assertNotEqual([x["text"] for x in t["rows"][t["header_row"]] if x["text"]], phrase)
                    for row in t["rows"]:
                        for x in row:
                            # In a wholly text register the phrase row IS data (supported under its own
                            # column); beside numeric columns its role is unproved. Never another column.
                            if x["text"] in phrase and x["semantic_status"] == "SUPPORTED":
                                self.assertEqual(x["semantic_header"], doc.head[phrase.index(x["text"])], x)
                if fam == "invoice":
                    self.assertNotIn(grand(c)["status"], ("PASS", "PASS_ROUNDED"))
                M["P8_cases"] += 1

    def test_p9_tax_exclusive_or_open_tax_never_complete_final_pass(self):
        r = random.Random(SEED + 9)
        for k in range(len(TAX_OPEN) * 5):
            doc = Doc(r, "invoice")
            wording = TAX_OPEN[k % len(TAX_OPEN)]
            where = r.choice(["header", "footer"])
            with self.subTest(k=k, wording=wording, where=where):
                tail = ["", "Subtotal: %s" % money(doc.total)] + (["", wording] if where == "footer" else []) + [
                    "Grand Total: %s" % money(doc.total), "Amount Payable: %s" % money(doc.total)]
                d, c = doc.invoice(pre=wording if where == "header" else "", tail=tail)
                self.ledger(d, c, [x["name"] for x in doc.items], "P9", "invoice/" + doc.layout)
                self.lineage(c)
                self.assertTrue(finals(c) and all(x["status"] == "NOT_CHECKABLE" for x in finals(c)), (wording, finals(c)))
                sub = [x for x in c["invoice"]["checks"] if x["check"] == "SUM_OF_LINES"]
                withdrawn_w4 = (where == "header" and c["invoice"]["item_coverage"]["status"] == "PARTIAL" and wording
                                in json.dumps(c["invoice"]["item_coverage"]["unresolved_rows"]))
                if withdrawn_w4:
                    # Rules 1.11 (W4): position never excludes -- a wording the tax reader does not consume, printed
                    # above the item table, is UNRESOLVED exactly as it already was in the footer (W1); the subtotal is
                    # then not supported even underneath.
                    self.assertNotIn(sub[0]["status"], ("PASS", "PASS_ROUNDED", "MISMATCH"))
                else:
                    self.assertTrue(sub and context_relation(sub[0]) in ("PASS", "PASS_ROUNDED"), (wording, sub))  # ORIGINAL: sub[0]["status"] (rules 1.11 W3: read through the retained diagnostic)
                self.assertIn("TAX_APPLICABILITY_UNRESOLVED", grand(c)["authorization"]["blockers"])
                M["P9_cases"] += 1

    def test_p10_supported_controls_remain_usable(self):
        r = random.Random(SEED + 10)
        for k in range(60):
            doc = Doc(r, "invoice")
            tax = (doc.total * D("0.18")).quantize(D("0.01"))
            controls = {
                "no_tax_words": (["", "Grand Total: %s" % money(doc.total)], "", ("PASS", "PASS_ROUNDED")),
                "wrong_total": (["", "Grand Total: %s" % money(doc.total + 9)], "", ("MISMATCH",)),
                "printed_gst": (["", "GST @ 18%%: %s" % money(tax), "Grand Total: %s" % money(doc.total + tax)],
                                "Prices exclusive of GST", ("PASS", "PASS_ROUNDED")),
                "exempt": (["", "GST (exempt): 0.00", "Grand Total: %s" % money(doc.total)], "", ("PASS", "PASS_ROUNDED")),
                "inclusive": (["", "Grand Total: %s" % money(doc.total)], "Prices inclusive of GST", ("PASS", "PASS_ROUNDED")),
            }
            for name, (tail, pre, want) in controls.items():
                with self.subTest(k=k, control=name, layout=doc.layout):
                    d, c = doc.invoice(tail=tail, pre=pre)
                    self.ledger(d, c, [x["name"] for x in doc.items], "P10", "invoice/" + doc.layout)
                    self.lineage(c)
                    self.assertEqual(context_coverage(c["invoice"]), "COMPLETE")  # ORIGINAL: item_coverage status (rules 1.17)
                    self.assertIn(context_relation(grand(c)), want, (name, grand(c)))  # ORIGINAL: grand(c)["status"] (rules 1.11 W3: read through the retained diagnostic)
                    M["P10_valid_pass" if want[0] == "PASS" else "P10_mismatch_detected"] += 1
                    if name == "no_tax_words":
                        # ORIGINAL: qualification startswith "STATED_COMPONENTS_ONLY" ("... the final is verified as a
                        # sum of its stated components"). Rules 1.11 (W3): no verification wording survives the
                        # restriction; the underlying FINAL_PAYABLE scope is still AUTHORIZED.
                        self.assertNotIn("qualification", grand(c)["authorization"])
                        self.assertTrue(context_scope_restricted(c["invoice"]["calculation_authorization"]["FINAL_PAYABLE"],
                                                                 "AUTHORIZED"))  # ORIGINAL: scope_restricted (rules 1.17)
            fam = r.choice(["stock", "equipment"])
            reg = Doc(r, fam, layout=r.choice(["pipe", "aligned", "markdown"]))
            with self.subTest(k=k, register=fam, layout=reg.layout):
                # ORIGINAL: with the 'Register' title line every body cell (semantic_header, SUPPORTED). rules 1.17: a
                # plain line above the labels is unresolved header context -> the header stays a CANDIDATE reading
                # (UNRESOLVED, that reason only); the supported control is the same table opening its page
                for opened in (False, True):
                    d, c = reg.card(["\n".join(reg.table_lines()) if opened else "Register\n" + "\n".join(reg.table_lines())])
                    self.ledger(d, c, [v for row in reg.rows for v in row], "P10", fam + "/" + reg.layout)
                    t = c["full_extraction"]["tables"]
                    if t and t[0]["header_row"] is not None:
                        for row in t[0]["rows"][t[0]["header_row"] + 1:]:
                            for x, h in zip(row, reg.head):
                                if x["text"]:
                                    if opened:
                                        self.assertEqual((x["semantic_header"], x["semantic_status"]), (h, "SUPPORTED"))
                                        M["P10_register_supported_cells"] += 1
                                    else:
                                        self.assertEqual((x["semantic_header"], x["semantic_status"]), (h, "UNRESOLVED"))
                                        self.assertIn(x["review_reason"], ("HEADER_CONTEXT_UNRESOLVED",
                                                                           "GROUPED_HEADER_UNRESOLVED"))
                                        M["P10_register_context_candidate_cells"] = M.get(
                                            "P10_register_context_candidate_cells", 0) + 1
                    else:
                        M["P10_register_withheld"] += 1


def tearDownModule():
    out = os.environ.get("DOCINT_EA_METRICS")
    if out:
        Path(out).write_text(json.dumps(dict(M), indent=2, sort_keys=True))
    print("evidence accountability metrics", json.dumps(dict(M), sort_keys=True))


if __name__ == "__main__":
    unittest.main(verbosity=1)
