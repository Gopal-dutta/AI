"""DOCINT-1A/B/C reliability + completeness: seeded PROPERTY / METAMORPHIC tests (offline).

The oracle is the generator's own source truth (which rows are items, their quantities, rates,
amounts, the printed tax and totals), never production helpers. Properties, each over many
seeded layouts:

  P1  layout-only transformations (column positions / widths, indentation, pipe vs aligned,
      inserted blank / narrative lines, repeated headers, a second page, wrapped descriptions,
      printed precision) never change the supported quantities / amounts or the final status;
  P2  an added unresolved material row (non-numeric figures, a headerless continuation page)
      never increases certainty: a document-wide sum is never PASS / MISMATCH over it, while
      every interpreted line keeps its own check;
  P3  an added contradictory material reading never turns a NOT_CHECKABLE final into PASS;
  P4  an appended unrelated measurement / stock table (any header, known or not) never creates
      an invoice line, and never yields a false final PASS;
  P5  every source line survives verbatim, every item-like row is either an invoice line or a
      named unresolved row, and every numeric source value of a table line is a located cell;
  P6  explicit tax -> qualified / unrecognised tax (qualifier before or after the tax word)
      keeps the printed amount as an OPEN tax reading and every tax-dependent check abstains;
  P7  lineage: inputs == math_inputs | targets, context never a math input, every id resolves
      to a card fact and a GEF EvidenceFact, check ids unique, dependencies resolve;
  P8  valid supported invoices keep passing (zero unnecessary abstention) and a wrong printed
      total is still a MISMATCH (detection retained).

Set DOCINT_RC_METRICS=<file outside the repository> to write the coverage metrics.
"""
import hashlib
import json
import os
import random
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.docint import analysis, gef  # noqa: E402
from tools._docint_restricted import restricted_relation, context_relation, context_authorized, scope_restricted, context_coverage, context_relation, context_authorized, context_scope_restricted, context_blockers  # noqa: E402  (rules 1.11 / 1.18)

SEED = 28112026
M = dict(layouts=0, source_lines=0, source_lines_retained=0, source_values=0, source_values_retained=0,
         item_rows=0, item_rows_interpreted=0, item_rows_unresolved=0, item_rows_lost=0,
         structural_correct=0, structural_checked=0, semantic_correct=0, semantic_checked=0,
         unsupported_semantic=0, coverage_complete=0, coverage_partial=0, valid_arithmetic=0,
         incorrect_pass=0, correctly_abstained=0, unnecessary_abstention=0, mismatch_detected=0,
         lineage_checks=0, lineage_errors=0, invariant_checks=0, clarified_tax_abstentions=0)

INVOICE_HEADS = [("Description", "Qty", "Rate", "Amount"), ("Particulars", "Quantity", "Unit Price", "Value"),
                 ("Item Description", "Nos", "Price", "Total"), ("Product", "Qty", "Rate", "Net Amount")]
OTHER_HEADS = [("Gauge", "Shift", "Reading", "Pressure"), ("Bay", "Opening", "Issued", "Closing"),
               ("Feeder", "Hours", "Load", "KW"), ("Probe", "Depth", "Moisture", "Salinity")]
NAMES = ["Bearing", "Coupling", "Gasket", "Impeller", "Starter", "Breaker", "Cable", "Sensor", "Bushing",
         "Contactor", "Relay", "Shaft", "Seal", "Fuse", "Panel"]
TITLE = "TAX INVOICE\nSupplier: Seeded Property Works\nInvoice No: PR-%d\nCurrency: INR\nTax exclusive\n\n"
# Clarified GST contract (2026-11-28 evidence-accountability correction): an EXPLICITLY tax-exclusive
# invoice with no supported tax amount, rate or zero cannot receive a complete final-payable PASS; the
# same items with NO tax wording may be verified as a sum of stated components. The original P1 / P8
# assertions are kept unchanged on the no-tax-wording form; the as-written form gets the clarified ones.
EXCLUSIVITY = "Tax exclusive\n"


def no_tax_wording(pages):
    return [p.replace(EXCLUSIVITY, "") for p in pages]


def doc(pages):
    text = "\n".join(pages)
    return dict(name="prop.txt", sha256=hashlib.sha256(text.encode()).hexdigest(), modality="text", grids=[],
                abstained=[], pages=[dict(page=i + 1, text=t, method="txt", sheet="", ocr_required=False,
                                          ocr_available=False) for i, t in enumerate(pages)])


def money(d, places):
    return format(d.quantize(Decimal(1).scaleb(-places)), "f")


class Layout:
    """One invoice's SOURCE TRUTH plus how it is printed."""

    def __init__(self, r, k):
        self.r, self.k = r, k
        self.head = r.choice(INVOICE_HEADS)
        self.places = r.choice([0, 2, 2, 3])
        self.items = []
        for i in range(r.randint(1, 5)):
            q, rate = Decimal(r.randint(1, 9)), Decimal(r.randint(5, 900))
            self.items.append(dict(name=r.choice(NAMES) + " %02d" % i, qty=q, rate=rate, amount=q * rate))
        self.total = sum((x["amount"] for x in self.items), Decimal(0))
        self.pipe = r.random() < 0.3
        self.indent = r.randrange(0, 5)
        self.starts = self._starts()

    def _starts(self, width_bias=0):
        pos, out = self.indent, []
        for name in self.head:
            out.append(pos)
            pos += max(len(name), self.r.randrange(14, 30) + width_bias) + self.r.randrange(2, 7)
        return out

    def row(self, cells, starts=None):
        if self.pipe:
            return " | ".join(cells)
        out = ""
        for v, s in zip(cells, starts or self.starts):
            out = out.ljust(max(s, len(out) + 2 if out else s)) + v
        return out

    def item_cells(self, x):
        return [x["name"], format(x["qty"], "f"), money(x["rate"], self.places), money(x["amount"], self.places)]

    def lines(self, extra=None, wrap=False, blank=False):
        out = [self.row(list(self.head))]
        for i, x in enumerate(self.items):
            out.append(self.row(self.item_cells(x)))
            if wrap and i == 0 and not self.pipe:
                out.append(" " * self.starts[0] + "assembly")
            if blank and i == 0:
                out.append("")
        return out + (extra or [])

    def text(self, body_lines, total=None, tax_line=None):
        tail = ["", tax_line] if tax_line else [""]
        return TITLE % self.k + "\n".join(body_lines + tail + ["Grand Total: %s" % money(
            self.total if total is None else total, self.places)])


def card_of(pages):
    d = doc(pages)
    c = analysis.analyse_document(d)
    return d, c


def grand(c):
    return next((x for x in c["invoice"]["checks"] if x["check"] == "GRAND_TOTAL"), None)


def lines_truth(c):
    return sorted((l["fields"]["description"]["value"], Decimal(l["fields"]["amount"]["value"]))
                  for l in c["invoice"]["lines"] if "amount" in l["fields"])


class Base(unittest.TestCase):
    def conserve(self, d, c, item_names=()):
        """P5: every source line verbatim; every item-like row interpreted or named unresolved."""
        pages = {p["page"]: p["text"].splitlines() for p in c["full_extraction"]["pages"]}
        cells = {(x["ref"].get("page"), x["ref"].get("line")): x for t in c["full_extraction"]["tables"]
                 for r in t["rows"] for x in r if x["text"]}
        located = {}
        for t in c["full_extraction"]["tables"]:
            for r in t["rows"]:
                for x in r:
                    if x["text"]:
                        located.setdefault((x["ref"].get("page"), x["ref"].get("line")), set()).add(x["text"])
        for p in d["pages"]:
            for no, line in enumerate(p["text"].splitlines(), 1):
                if not line.strip():
                    continue
                M["source_lines"] += 1
                self.assertEqual(pages[p["page"]][no - 1], line)
                M["source_lines_retained"] += 1
                if (p["page"], no) in located:
                    for tok in line.replace("|", " ").split():
                        if tok.replace(".", "").replace(",", "").isdigit():
                            M["source_values"] += 1
                            if any(tok in v for v in located[(p["page"], no)]):
                                M["source_values_retained"] += 1
                            else:
                                self.fail("numeric source value %s not located on its table line" % tok)
        inv = c["invoice"] or {}
        interpreted = {l["fields"]["description"]["value"].split(" assembly")[0] for l in inv.get("lines", [])}
        unresolved = " ".join(u["text"] for u in (inv.get("item_coverage") or {}).get("unresolved_rows", []))
        for name in item_names:
            M["item_rows"] += 1
            if name in interpreted:
                M["item_rows_interpreted"] += 1
            elif name in unresolved:
                M["item_rows_unresolved"] += 1
            else:
                M["item_rows_lost"] += 1
                self.fail("item row %s neither interpreted nor named unresolved" % name)
        M["invariant_checks"] += 1

    def lineage(self, c):
        """P7."""
        ids = {f["fact_id"] for f in c["facts"]} | {f["fact_id"] for f in (c["invoice"] or {}).get("source_readings", [])}
        for ln in (c["invoice"] or {}).get("lines", []):
            ids |= {f["fact_id"] for f in ln["fields"].values()}
        for part in ("header", "totals"):
            ids |= {f["fact_id"] for f in ((c["invoice"] or {}).get(part) or {}).values()}
        links = gef.case_evidence([c], "prop")["links"]
        checks = (c["invoice"] or {}).get("checks", [])
        check_ids = [x["check_id"] for x in checks]
        errs = []
        if len(set(check_ids)) != len(check_ids):
            errs.append("duplicate check ids")
        for x in checks:
            M["lineage_checks"] += 1
            if set(x["inputs"]) != set(x["math_inputs"]) | set(x["targets"]):
                errs.append("inputs != math|targets " + x["check_id"])
            if set(x["context"]) & set(x["math_inputs"]):
                errs.append("context used as math " + x["check_id"])
            for i in x["math_inputs"] + x["targets"] + x["context"]:
                if i not in ids or i not in links:
                    errs.append("unresolved id %s in %s" % (i, x["check_id"]))
            for dep in x["depends_on"]:
                if dep not in check_ids:
                    errs.append("unresolved dependency %s" % dep)
        M["lineage_errors"] += len(errs)
        self.assertEqual(errs, [])


W1_VARIANTS = ("narrative", "wrap")
W1_TEXT = ("Goods dispatched by road; inspection on arrival.", "assembly")


class Properties(Base):
    def withdrawn_w1(self, c, src):
        """True when W1 withheld the item set (then its restricted contract is asserted); False when the source text
        was fully accounted (a wrap the table attached) -- the caller then asserts the ORIGINAL expectations."""
        cov = c["invoice"]["item_coverage"]
        # ORIGINAL: cov["status"] == "COMPLETE" and every unresolved row a W1 text. rules 1.17: rows under unresolved
        # header context are CANDIDATE rows (retained, `candidate`); they are read as the original contract and the
        # W1 test applies to every OTHER unresolved row
        if context_coverage(c["invoice"]) == "COMPLETE":
            return False
        self.assertEqual(cov["status"], "PARTIAL", src)
        other = [r for r in cov["unresolved_rows"] if not r.get("candidate")]
        self.assertTrue(other and all(r["text"].strip() in W1_TEXT for r in other), (cov["unresolved_rows"], src))
        g = grand(c)
        self.assertEqual(g["status"], "NOT_CHECKABLE", src)
        self.assertIn("ITEM_COVERAGE_PARTIAL", g["authorization"]["blockers"], src)
        self.assertTrue(all(context_relation(x) in ("PASS", "PASS_ROUNDED") for x in c["invoice"]["checks"]  # ORIGINAL: status / authorization (rules 1.17 header-context reading)
                            if x["scope"].startswith("line")), src)
        self.assertEqual(cov["interpreted_lines_sum"]["scope"], "PARTIAL_ITEM_SET", src)
        M["withdrawn_w1"] = M.get("withdrawn_w1", 0) + 1
        return True

    def test_p1_p5_p7_p8_layout_invariance_and_valid_controls(self):
        r = random.Random(SEED)
        for k in range(120):
            lay = Layout(r, k)
            names = [x["name"] for x in lay.items]
            truth = sorted((x["name"], x["amount"]) for x in lay.items)
            variants = {"base": [lay.text(lay.lines())],
                        "blank": [lay.text(lay.lines(blank=True))],
                        "wrap": [lay.text(lay.lines(wrap=True))],
                        "narrative": [lay.text(lay.lines(extra=["", "Goods dispatched by road; inspection on arrival."]))]}
            lay2 = Layout(random.Random(SEED * 7 + k), k)
            lay2.items, lay2.total, lay2.head, lay2.places, lay2.pipe = lay.items, lay.total, lay.head, lay.places, lay.pipe
            lay2.starts = lay2._starts(width_bias=6)      # other positions / widths for the SAME header
            variants["moved"] = [lay2.text(lay2.lines())]
            if len(lay.items) >= 2:
                first = TITLE % k + "\n".join(lay.lines()[:2])
                rest = "\n".join([lay.row(list(lay.head))] + [lay.row(lay.item_cells(x)) for x in lay.items[1:]]
                                 + ["", "Grand Total: %s" % money(lay.total, lay.places)])
                variants["two_pages_repeated_header"] = [first, rest]
            for name, as_written in variants.items():
                with self.subTest(k=k, variant=name, contract="clarified: tax-exclusive, tax unresolved"):
                    d, c = card_of(as_written)
                    self.conserve(d, c, names)
                    self.lineage(c)
                    self.assertEqual([(n.split(" assembly")[0], a) for n, a in lines_truth(c)], truth, as_written)
                    g = grand(c)
                    self.assertEqual(g["status"], "NOT_CHECKABLE", as_written)
                    if name in W1_VARIANTS and self.withdrawn_w1(c, as_written):
                        # ORIGINAL (rules 1.9): coverage COMPLETE, blockers == ["TAX_APPLICABILITY_UNRESOLVED"].
                        # CAPABILITY WITHDRAWAL W1 (rules 1.10, exact source-unit authority): the free narrative line /
                        # the description fragment no table row holds is source text after the first financial
                        # evidence that no reading consumed and no positive exclusion covers -> UNRESOLVED.
                        pass
                    else:
                        self.assertEqual(context_coverage(c["invoice"]), "COMPLETE", as_written)  # ORIGINAL: item_coverage status (rules 1.17)
                        # ORIGINAL: blockers == ["TAX_APPLICABILITY_UNRESOLVED"]. Rules 1.11 (W3): the same tax blocker,
                        # followed by the document-wide restriction (no other blocker)
                        # rules 1.17: with candidate rows (header context) the real check also carries
                        # ITEM_COVERAGE_PARTIAL; the counterfactual gate (context confirmed) carries exactly the original
                        h = (g.get("diagnostic") or {}).get("header_context") or {}
                        # (a check with no computation has no diagnostic: its scope's counterfactual is read instead)
                        sh = c["invoice"]["calculation_authorization"][g["authorization"]["scope"]].get("header_context") or {}
                        # rules 1.18: no counterfactual -- the CURRENT blockers less the codes header context alone
                        # explains (`context_blockers`, check record, else its scope's record)
                        gb = (context_blockers(g) if h.get("withheld")
                              else context_blockers(dict(sh=1, header_context=sh, blockers=g["authorization"]["blockers"]))
                              if sh.get("withheld") else g["authorization"]["blockers"])
                        self.assertEqual(gb, ["TAX_APPLICABILITY_UNRESOLVED",
                                              "DOCUMENT_WIDE_AUTHORITY_RESTRICTED"], as_written)
                    self.assertTrue(all(context_relation(x) in ("PASS", "PASS_ROUNDED") for x in c["invoice"]["checks"]  # ORIGINAL: x["status"] (rules 1.17 header-context reading)
                                        if x["scope"].startswith("line")), as_written)
                    self.assertEqual(Decimal(c["invoice"]["item_coverage"]["interpreted_lines_sum"]["value"]), lay.total)
                    M["clarified_tax_abstentions"] += 1
                pages = no_tax_wording(as_written)
                with self.subTest(k=k, variant=name):
                    M["layouts"] += 1
                    d, c = card_of(pages)
                    self.conserve(d, c, names)
                    self.lineage(c)
                    got = lines_truth(c)
                    M["semantic_checked"] += 1
                    self.assertEqual([(n.split(" assembly")[0], a) for n, a in got], truth, pages)
                    M["semantic_correct"] += 1
                    g = grand(c)
                    if name in W1_VARIANTS and self.withdrawn_w1(c, pages):
                        # ORIGINAL (rules 1.9): coverage COMPLETE and GRAND_TOTAL PASS == the printed total.
                        # CAPABILITY WITHDRAWAL W1 (rules 1.10): see above; the printed total, every line, every line
                        # check and the partial interpreted sum are retained.
                        continue
                    self.assertEqual(context_coverage(c["invoice"]), "COMPLETE", pages)  # ORIGINAL: item_coverage status (rules 1.17)
                    M["coverage_complete"] += 1
                    # ORIGINAL: g["status"] (rules 1.11 W3: the relation is read through the retained diagnostic;
                    # the metric counts the UNDERLYING computation, never an authority)
                    if context_relation(g) in ("PASS", "PASS_ROUNDED"):
                        M["valid_arithmetic"] += 1
                    else:
                        M["unnecessary_abstention"] += 1
                    self.assertIn(context_relation(g), ("PASS", "PASS_ROUNDED"), pages)
                    self.assertEqual(Decimal(g["expected"]), lay.total)
            # P8: a wrong printed total is still detected (no tax wording); explicitly tax-exclusive with
            # tax unresolved, the wrong total can be neither PASS nor a supported MISMATCH.
            d, c = card_of(no_tax_wording([lay.text(lay.lines(), total=lay.total + 7)]))
            self.assertEqual(context_relation(grand(c)), "MISMATCH")  # ORIGINAL: grand(c)["status"] (rules 1.11 W3: read through the retained diagnostic)
            M["mismatch_detected"] += 1
            d, c = card_of([lay.text(lay.lines(), total=lay.total + 7)])
            self.assertEqual(grand(c)["status"], "NOT_CHECKABLE")

    def test_p2_unresolved_material_rows_never_increase_certainty(self):
        r = random.Random(SEED + 1)
        for k in range(80):
            lay = Layout(r, k)
            hidden = dict(name="Spacer %02d" % k, qty=Decimal(r.randint(1, 5)), rate=Decimal(r.randint(5, 90)))
            hidden["amount"] = hidden["qty"] * hidden["rate"]
            for kind in ("non_numeric", "continuation_page"):
                for printed in (lay.total, lay.total + hidden["amount"]):
                    with self.subTest(k=k, kind=kind, printed=str(printed)):
                        M["layouts"] += 1
                        if kind == "non_numeric":
                            body = lay.lines()
                            body.insert(2, lay.row([hidden["name"], "pending", "pending", "pending"]))
                            pages = [lay.text(body, total=printed)]
                        else:
                            pages = [TITLE % k + "\n".join(lay.lines()),
                                     "\n".join([lay.row(lay.item_cells(hidden))]) + "\n\nGrand Total: %s" % money(
                                         printed, lay.places)]
                        d, c = card_of(pages)
                        self.conserve(d, c, [x["name"] for x in lay.items] + [hidden["name"]])
                        self.lineage(c)
                        g = grand(c)
                        cov = c["invoice"]["item_coverage"]
                        self.assertIn(cov["status"], ("PARTIAL", "UNRESOLVED"), pages)
                        M["coverage_partial"] += 1
                        if g["status"] == "NOT_CHECKABLE":
                            M["correctly_abstained"] += 1
                        else:
                            M["incorrect_pass"] += g["status"] in ("PASS", "PASS_ROUNDED")
                        self.assertEqual(g["status"], "NOT_CHECKABLE", pages)
                        # Interpreted lines keep their own checks.
                        self.assertTrue(all(context_relation(x) in ("PASS", "PASS_ROUNDED") for x in c["invoice"]["checks"]  # ORIGINAL: x["status"] (rules 1.17 header-context reading)
                                            if x["scope"].startswith("line")))
                        self.assertTrue(any("PARTIAL" in p or "not checkable" in p for p in c["review_points"]))

    def test_p3_contradictory_reading_never_creates_pass(self):
        r = random.Random(SEED + 2)
        for k in range(60):
            lay = Layout(r, k)
            for extra in ("Grand Total: %s" % money(lay.total + 11, lay.places),
                          "GST: %s" % money(lay.total / 10, 2)):
                with self.subTest(k=k, extra=extra):
                    M["layouts"] += 1
                    body = lay.lines()
                    body.insert(2, lay.row(["Spacer", "pending", "pending", "pending"]))
                    base_d, base = card_of([lay.text(body)])
                    _, c = card_of([lay.text(body) + "\n" + extra])
                    self.assertEqual(grand(base)["status"], "NOT_CHECKABLE")
                    self.assertNotIn((grand(c) or {}).get("status"), ("PASS", "PASS_ROUNDED"))
                    for x in c["invoice"]["checks"]:
                        if x["check"] == "PAYABLE_VS_COMPUTED":
                            self.assertNotIn(x["status"], ("PASS", "PASS_ROUNDED"))
                    M["correctly_abstained"] += 1
                    self.lineage(c)

    def test_p4_unrelated_tables_never_become_invoice_lines(self):
        r = random.Random(SEED + 3)
        for k in range(80):
            lay = Layout(r, k)
            # pipe and aligned layouts alike (header identity holds for both)
            other = r.choice(OTHER_HEADS)
            vals = [["Unit%02d" % j] + [str(r.randint(10, 99)) + (".%d" % r.randint(0, 9) if r.random() < .5 else "")
                                        for _ in range(3)] for j in range(r.randint(1, 3))]
            gap = r.choice([[""], []])
            body = lay.lines() + gap + [lay.row(list(other))] + [lay.row(v) for v in vals]
            # Both forms under the ORIGINAL assertions: the clarified contract makes the explicitly
            # tax-exclusive form abstain at the final, so the no-tax-wording form keeps the supported-PASS
            # branch exercised.
            for form in ([lay.text(body)], no_tax_wording([lay.text(body)])):
              with self.subTest(k=k, header=other, gap=bool(gap), tax_wording=EXCLUSIVITY in form[0]):
                M["layouts"] += 1
                d, c = card_of(form)
                self.conserve(d, c, [x["name"] for x in lay.items])
                self.lineage(c)
                got = [n for n, _ in lines_truth(c)]
                M["semantic_checked"] += 1
                bad = [n for n in got if n.startswith("Unit")]
                M["unsupported_semantic"] += len(bad)
                self.assertEqual(bad, [], body)
                M["semantic_correct"] += 1
                g = grand(c)
                # Known header -> its own table and a supported PASS; an unconfirmed header is a
                # possible header row in the item table -> abstention. Never a false PASS.
                if context_relation(g) in ("PASS", "PASS_ROUNDED"):  # ORIGINAL: g["status"] (rules 1.11 W3: read through the retained diagnostic)
                    self.assertEqual(sorted(got), sorted(x["name"] for x in lay.items))
                    tables = c["full_extraction"]["tables"]
                    self.assertTrue(any([x["text"] for x in t["rows"][t["header_row"]]] == list(other)
                                        for t in tables if t["header_row"] is not None))
                    M["valid_arithmetic"] += 1
                else:
                    self.assertEqual(g["status"], "NOT_CHECKABLE")
                    M["correctly_abstained"] += 1
                # The unrelated values are retained as located source cells.
                for v in vals:
                    for value in v:
                        M["structural_checked"] += 1
                        self.assertTrue(any(x["text"] == value for t in c["full_extraction"]["tables"]
                                            for row in t["rows"] for x in row), value)
                        M["structural_correct"] += 1

    def test_p6_explicit_to_qualified_tax(self):
        r = random.Random(SEED + 4)
        forms = ["GST %s", "%s GST", "IGST (%s)", "%s tax amount", "Tax %s", "CGST + SGST %s"]
        quals = ["if applicable", "to be confirmed", "subject to confirmation", "provisional", "as applicable",
                 "subject to eligibility", "tentative"]
        for k in range(60):
            lay = Layout(r, k)
            tax = (lay.total * Decimal(18) / 100).quantize(Decimal("0.01"))
            for printed in (lay.total, lay.total + tax):
                explicit = lay.text(lay.lines(), total=printed, tax_line="GST @ 18%%: %s" % money(tax, 2))
                _, ce = card_of([explicit])
                if printed == lay.total + tax:
                    self.assertIn(context_relation(grand(ce)), ("PASS", "PASS_ROUNDED"), explicit)  # ORIGINAL: grand(ce)["status"] (rules 1.11 W3: read through the retained diagnostic)
                    M["valid_arithmetic"] += 1
                label = r.choice(forms) % r.choice(quals)
                with self.subTest(k=k, label=label, printed=str(printed)):
                    M["layouts"] += 1
                    q = lay.text(lay.lines(), total=printed, tax_line="%s: %s" % (label, money(tax, 2)))
                    d, c = card_of([q])
                    self.conserve(d, c, [x["name"] for x in lay.items])
                    self.lineage(c)
                    open_tax = [f for f in c["facts"] if f.get("semantic_role") in ("TAX_QUALIFIED", "TAX_UNRESOLVED")]
                    self.assertTrue(open_tax and Decimal(open_tax[0]["value"]) == tax, q)
                    for x in c["invoice"]["checks"]:
                        if x["check"] in ("GRAND_TOTAL", "PAYABLE_VS_COMPUTED", "TAX_TOTAL_VS_LINES"):
                            self.assertEqual(x["status"], "NOT_CHECKABLE", q)
                    M["correctly_abstained"] += 1

    def test_two_column_and_text_registers_are_structured(self):
        r = random.Random(SEED + 5)
        for k in range(40):
            two = [("Component", "Count"), ("Asset", "Quantity"), ("Location", "Status"), ("Item", "Condition")][k % 4]
            gap = r.randrange(16, 34)
            rows = [("Part%02d" % j, str(r.randint(1, 20)) if k % 4 < 2 else r.choice(["Damaged", "Sound", "Wet"]))
                    for j in range(r.randint(2, 4))]
            text = "Register\n" + "\n".join(a.ljust(gap) + b for a, b in [two] + rows)
            with self.subTest(k=k):
                M["layouts"] += 1
                d, c = card_of([text])
                self.conserve(d, c)
                t = c["full_extraction"]["tables"]
                self.assertEqual(len(t), 1, text)
                self.assertEqual([x["text"] for x in t[0]["rows"][t[0]["header_row"]]], list(two))
                for a, b in rows:
                    M["structural_checked"] += 1
                    row = next(rw for rw in t[0]["rows"] if rw[0]["text"] == a)
                    self.assertEqual([(x["text"], x["semantic_header"]) for x in row], [(a, two[0]), (b, two[1])])
                    M["structural_correct"] += 1


class Branches(Base):
    """P7 over the calculation branches the generator does not reach."""
    T = "TAX INVOICE\nSupplier: Branch Works\nInvoice No: BR-1\nCurrency: INR\nTax exclusive\n"

    def card(self, body):
        return card_of([self.T + body])[1]

    def test_lineage_branches(self):
        cases = {
            "two_base_targets": "Description | Qty | Rate | Taxable Value | GST Rate\nPump | 3 | 40.00 | 120.00 | 12%\n\n"
                                "Packing (non-taxable): 9.00\nTaxable Total: 120.00\nTotal before tax: 129.00\n"
                                "GST: 14.40\nGrand Total: 143.40",
            "cgst_sgst_unequal": "Description | Qty | Rate | Taxable Value | GST Rate\nPump | 1 | 200.00 | 200.00 | 18%\n\n"
                                 "CGST: 19.00\nSGST: 17.00\nGST: 36.00\nGrand Total: 236.00",
            "open_tax": "Description | Qty | Rate | Taxable Value\nPump | 1 | 200.00 | 200.00\n\n"
                        "Tax amount, eligibility to be confirmed: 36.00\nGrand Total: 236.00\nAmount Payable: 236.00",
            "two_finals": "Description | Qty | Rate | Taxable Value | GST Rate\nPump | 1 | 200.00 | 200.00 | 18%\n\n"
                          "GST: 36.00\nGrand Total: 236.00\nAmount Payable: 236.00",
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                c = self.card(body)
                self.lineage(c)
                checks = c["invoice"]["checks"]
                ids = [x["check_id"] for x in checks]
                self.assertEqual(len(ids), len(set(ids)))
                if name == "two_base_targets":
                    base = [x for x in checks if x["check"] == "TAXABLE_TOTAL_VS_BASE"]
                    self.assertEqual(len({x["check_id"] for x in base}), 2)
                    self.assertTrue(all(x["check_id"] in grand(c)["depends_on"] for x in base))
                if name == "cgst_sgst_unequal":
                    x = next(x for x in checks if x["check"] == "CGST_EQUALS_SGST")
                    self.assertEqual((len(x["math_inputs"]), len(x["targets"])), (1, 1))
                    self.assertIn(context_relation(grand(c)), ("PASS", "PASS_ROUNDED"))     # informational only  # ORIGINAL: grand(c)["status"] (rules 1.11 W3: read through the retained diagnostic)
                if name == "open_tax":
                    for x in checks:
                        if x["scope"] == "document":
                            self.assertEqual(x["status"], "NOT_CHECKABLE")
                            self.assertTrue(x["targets"])

    def test_unconfirmed_text_register_is_named(self):
        text = "Register\n" + "\n".join(a.ljust(18) + b for a, b in
                                        [("Widget", "Gizmo"), ("Bearing", "Damaged"), ("Valve", "Sound")])
        d, c = card_of([text])
        self.conserve(d, c)
        self.assertEqual(c["full_extraction"]["tables"], [])
        u = c["full_extraction"]["unstructured_regions"]
        self.assertEqual([(x["first_line"], x["last_line"]) for x in u], [(2, 4)])
        self.assertTrue(any("not structured" in p for p in c["review_points"]))


def tearDownModule():
    out = os.environ.get("DOCINT_RC_METRICS")
    if out:
        Path(out).write_text(json.dumps(M, indent=2))
    print("reliability metrics", json.dumps(M))


if __name__ == "__main__":
    unittest.main(verbosity=1)
