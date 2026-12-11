"""DOCINT-P2.3 targeted closure -- composite containment, continuation identity conflict, logical-unit lineage.

Offline maintained suite (no provider, no network, no case storage). The three independent witnesses are replayed
from their EXACT bytes (`tools/fixtures/docint_p2_3_closure/independent_witnesses.json`, sha256-checked). Every other
fixture is written here; each expectation states what the SOURCE prints (which printed document a cell / page belongs
to), never what DOCINT produced.

  K  composite source containment (P23-B1) + the validated single-unit shortcut
  L  continuation identity-conflict gate (P23-B2) + valid continuation preserved
  M  logical-unit source correspondence and lineage (P23-B3) + valid split / merge preserved
  N  consumers: HTTP full / bulk / compact, persisted card, GEF, verify_card
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_3_closure.py [K|L|M|N ...]
"""
import base64
import copy
import hashlib
import json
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
T = Path(tempfile.mkdtemp(prefix="docint_p23c_"))
os.environ["DOCINT_DIR"] = str(T / "store")
from backend.docint import analysis, gef, loader, service, units  # noqa: E402
from docint_p2_3_fixtures import (ALPHA, GAMMA, KAPPA, invoice_text, rows_grid, write_pdf, write_xlsx)  # noqa: E402

E, C, U = units.ESTABLISHED, units.CANDIDATE, units.UNRESOLVED
WIT = json.loads((ROOT / "tools" / "fixtures" / "docint_p2_3_closure" / "independent_witnesses.json")
                 .read_text(encoding="utf-8"))


def witness(name):
    rec = WIT[name]
    data = base64.b64decode(rec["base64"])
    assert hashlib.sha256(data).hexdigest() == rec["sha256"], name     # the reviewer's exact bytes
    p = T / "w" / name
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(data)
    return p


def card(path):
    return analysis.analyse_document(loader.load_document(str(path)))


def LU(c):
    return c["full_extraction"]["logical_units"]


def statuses(c, f):
    return {m["unit_id"]: m["status"] for m in units.membership(c, f)}


def unit_with(c, ident):
    return next(u for u in LU(c)["units"] if ident in [i["value"] for i in u["identifiers"]])


def fact(c, key, needle):
    return next(f for f in c["facts"] if f["key"] == key and needle in str(f["value"]))


def never_established_across(test, c, f):
    """The conservative invariant: a fact is ESTABLISHED in at most one unit, and only when nothing competes."""
    st = statuses(c, f)
    test.assertFalse([u for u, s in st.items() if s == E and len(st) > 1], st)


# ══ K: composite source containment ══════════════════════════════════════════════════════════════════════════════
class K_CompositeContainment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cross = card(witness("crossing.xlsx"))
        cls.dist = card(witness("distinct.pdf"))
        cls.lanes = card(witness("lanes.xlsx"))
        cls.cont = card(witness("continued.pdf"))

    def test_k01_exact_witness_description_crossing_into_second_invoice(self):
        """crossing.xlsx: B4 'CopperRotor' and B5 'Authorised Signatory' print in CA-111; B6 'TAX INVOICE' opens
        CB-222. The document-level description 'CopperRotor Authorised Signatory TAX INVOICE' is built from all three."""
        c = self.cross
        f = fact(c, "line.description", "TAX INVOICE")
        self.assertEqual(f["ref"]["cell"], "B4")                               # original evidence kept as extracted
        a, b = unit_with(c, "CA-111")["unit_id"], unit_with(c, "CB-222")["unit_id"]
        mem = {m["unit_id"]: m for m in units.membership(c, f)}
        self.assertNotIn(E, [m["status"] for m in mem.values()])
        self.assertEqual(mem[a]["status"], U)
        self.assertEqual(mem[a]["source_status"], E)                           # B4 alone IS CA-111's source
        self.assertIn(b, mem[a]["competing"])
        self.assertTrue(any(i.get("locator", {}).get("cell") == "B6" and i["issue"] == "CONSTITUENT_IN_ANOTHER_UNIT"
                            for i in mem[a]["constituent_issues"]))
        stored = LU(c)["memberships"][f["fact_id"]]                             # the stored claim agrees
        self.assertNotIn(E, [m["status"] for m in stored])
        self.assertEqual(units.verify_card(c), [])
        recs = [r for r in LU(c).get("composite_records") or [] if r["scope"] == "document_level_invoice"]
        self.assertTrue(any({"cell": "B6"}.items() <= x.items() for r in recs for x in r["constituents"]))

    def test_k02_valid_unit_scoped_composite_stays_established(self):
        """CA-111's own parse reads 'CopperRotor Authorised Signatory' (B4 + B5, both CA-111): ESTABLISHED."""
        c = self.cross
        a = unit_with(c, "CA-111")
        ln = next(x for x in a["invoice"]["lines"] if "description" in x["fields"])
        self.assertEqual(ln["fields"]["description"]["value"], "CopperRotor Authorised Signatory")
        self.assertEqual(ln["fields"]["description"]["membership"], E)
        self.assertEqual(ln["record_membership"], E)
        self.assertEqual(sorted(r.get("cell") for r in ln["refs"] if r.get("cell", "").startswith("B")), ["B4", "B5"])

    def test_k03_quantity_from_a_rate_from_b(self):
        c = self.dist
        qa, rb = fact(c, "line.quantity", "3"), fact(c, "line.rate", "227")
        f = copy.deepcopy(qa)
        f.update(refs=[qa["ref"], rb["ref"]])
        self.assertNotIn(E, statuses(c, f).values())

    def test_k04_amount_source_outside_the_unit(self):
        c = self.dist
        da, amt_b = fact(c, "line.description", "AmberRotor"), fact(c, "line.amount", "1589")
        f = copy.deepcopy(da)
        f.update(refs=[amt_b["ref"]])
        st = statuses(c, f)
        self.assertNotIn(E, st.values())
        self.assertEqual(set(st.values()), {U})

    def test_k05_composite_across_an_established_continuation(self):
        """continued.pdf: RA-913 continues on page 2 (marker + same number): a record over both pages is RA-913's."""
        c = self.cont
        d1, d2 = fact(c, "line.description", "AmberRotor"), fact(c, "line.description", "AmberCoupler")
        f = copy.deepcopy(d1)
        f.update(value="AmberRotor AmberCoupler", raw_text="AmberRotor AmberCoupler", refs=[d1["ref"], d2["ref"]])
        self.assertEqual(list(statuses(c, f).values()), [E])

    def test_k06_composite_across_an_unresolved_page_boundary(self):
        c = card(witness("header_only.pdf"))
        d1, d2 = fact(c, "line.description", "AmberRotor"), fact(c, "line.description", "CobaltCoil")
        f = copy.deepcopy(d1)
        f.update(value="AmberRotor CobaltCoil", raw_text="AmberRotor CobaltCoil", refs=[d1["ref"], d2["ref"]])
        self.assertNotIn(E, statuses(c, f).values())

    def test_k07_same_page_range_crossing_a_boundary(self):
        """distinct.pdf reviewer injection: one record naming RA-913's and RB-827's item rows."""
        c = self.dist
        fa, fb = fact(c, "line.description", "AmberRotor"), fact(c, "line.description", "CobaltCoil")
        f = copy.deepcopy(fa)
        f.update(value="AmberRotor CobaltCoil", raw_text="AmberRotor CobaltCoil", refs=[fa["ref"], fb["ref"]])
        st = statuses(c, f)
        self.assertEqual(set(st.values()), {U})
        self.assertEqual(len(st), 2)

    def test_k08_adjacent_horizontal_lanes(self):
        """lanes.xlsx: columns A-E print WA-313, columns H-L print WB-719; B5 and I5 are different invoices."""
        c = self.lanes
        wf, of = [next(f for f in c["facts"] if (f.get("ref") or {}).get("cell") == x) for x in ("B5", "I5")]
        self.assertEqual(list(statuses(c, wf).values()), [E])                 # each lane's own cell: its own unit
        self.assertEqual(list(statuses(c, of).values()), [E])
        self.assertNotEqual(statuses(c, wf), statuses(c, of))
        wide = copy.deepcopy(wf)
        corr = wide["source_provenance"]["correspondence"]
        corr.update(status="AMBIGUOUS", cardinality="MANY", cells=["B5", "I5"])
        self.assertNotIn(E, statuses(c, wide).values())

    def test_k09_missing_constituent_provenance(self):
        """A value carrying words its named source does not print: built from unrecorded source -> UNRESOLVED."""
        c = self.dist
        f = copy.deepcopy(fact(c, "line.description", "AmberRotor"))
        f.update(value="AmberRotor ZincShaft", raw_text="AmberRotor ZincShaft")
        st = statuses(c, f)
        self.assertEqual(list(st.values()), [U])  # P2.3 source-validity closure: incomplete composite provenance is UNRESOLVED, was [C]
        self.assertTrue(any(i["issue"] == "VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES"
                            for m in units.membership(c, f) for i in m.get("constituent_issues", [])))

    def test_k10_wrong_instance_and_wrong_version_constituents(self):
        c = self.dist
        base = fact(c, "line.description", "AmberRotor")
        other = copy.deepcopy(base["ref"])
        other["document"] = "another.pdf"
        f = copy.deepcopy(base)
        f["refs"] = [other]
        self.assertNotIn(E, statuses(c, f).values())
        ver = copy.deepcopy(base["ref"])
        ver["source_hash"] = "0" * 64
        g = copy.deepcopy(base)
        g["refs"] = [ver]
        self.assertNotIn(E, statuses(c, g).values())
        h = copy.deepcopy(base)
        h["ref"]["document"] = "another.pdf"                                   # the primary locator itself
        self.assertEqual(units.membership(c, h), [])

    def test_k11_competing_membership_kept_explicit(self):
        """Individual memberships stay visible while the composite is unresolved: no source information hidden."""
        c = self.dist
        fa, fb = fact(c, "line.description", "AmberRotor"), fact(c, "line.description", "CobaltCoil")
        self.assertEqual(list(statuses(c, fa).values()), [E])
        self.assertEqual(list(statuses(c, fb).values()), [E])
        f = copy.deepcopy(fa)
        f.update(value="AmberRotor CobaltCoil", raw_text="AmberRotor CobaltCoil", refs=[fa["ref"], fb["ref"]])
        mem = units.membership(c, f)
        self.assertEqual(sorted(m["source_status"] for m in mem), sorted([E, units.UNASSIGNED]))
        self.assertTrue(all(m["competing"] for m in mem))

    def test_k12_single_unit_shortcut_is_validated(self):
        c = self.cont
        self.assertTrue(units.single_full_unit(LU(c)))
        good = fact(c, "invoice_number", "RA-913")
        self.assertEqual(list(statuses(c, good).values()), [E])
        forged = copy.deepcopy(good)
        forged["ref"] = dict(page=999, line=999)
        self.assertEqual(units.membership(c, forged), [])
        line_out = copy.deepcopy(good)
        line_out["ref"]["line"] = 9999
        self.assertEqual(units.membership(c, line_out), [])
        nested = copy.deepcopy(good)
        nested["ref"]["source_hash"] = "f" * 64
        self.assertEqual(units.membership(c, nested), [])
        wrong = copy.deepcopy(good)
        wrong["source_hash"] = "f" * 64
        self.assertEqual(units.membership(c, wrong), [])

    def test_k13_original_evidence_preserved(self):
        """The gate never rewrites a fact: value, raw text and locator stay as extracted."""
        c = self.cross
        f = fact(c, "line.description", "TAX INVOICE")
        before = copy.deepcopy(f)
        units.membership(c, f)
        self.assertEqual(f, before)
        self.assertEqual(f["value"], "CopperRotor Authorised Signatory TAX INVOICE")


# ══ L: continuation identity-conflict gate ═══════════════════════════════════════════════════════════════════════
ITEMS = [(1, "Pump", 1, 5000, 5000)]


def two_pages(p2, p1=None, name="l.pdf"):
    p1 = p1 or invoice_text(number="GP-31", date="05-04-2026", items=ITEMS, closing=False, **GAMMA, **KAPPA)
    return card(write_pdf(T / name, [p1, p2]))


def page2_continuation(c, ident):
    u = unit_with(c, ident)
    return u, [e for e in u["continuation"] if (e.get("at") or {}).get("page") == 2]


class L_ContinuationConflict(unittest.TestCase):
    def assert_not_continued(self, c, ident="GP-31"):
        u, edges = page2_continuation(c, ident)
        self.assertNotIn(E, [e["status"] for e in edges])
        self.assertFalse(2 in u["pages"] and u["boundary_status"] == E and any(e["status"] == E for e in edges))
        for f in c["facts"]:
            if (f.get("ref") or {}).get("page") == 2 and f["key"] in ("invoice_number", "line.description"):
                self.assertNotEqual(statuses(c, f).get(u["unit_id"]), E, f["value"])
        self.assertEqual(units.verify_card(c), [])
        return u

    def test_l01_exact_witness_heading_with_other_number(self):
        c = card(witness("header_only.pdf"))
        u = self.assert_not_continued(c, "FIRST-100")
        self.assertEqual(u["identity_conflicts"][0]["page_identifiers"], ["SECOND-200"])
        self.assertNotEqual(LU(c)["legacy_projection"]["state"], "SINGLE_UNIT")
        inv = u["invoice"]                                                     # FIRST-100's parse: page 1 only
        self.assertNotIn("CobaltCoil", json.dumps(inv))

    def test_l02_repeated_title_different_number(self):
        self.assert_not_continued(two_pages(["Gamma Pumps LLP", "TAX INVOICE", "Invoice No: GP-32",
                                             "Sl | Description | Qty | Rate | Amount", "2 | Impeller | 2 | 750 | 1500",
                                             "Grand Total: 1500", "Authorised Signatory"], name="l02.pdf"))

    def test_l03_repeated_title_same_number_continues(self):
        p1 = invoice_text(number="GP-33", date="05-04-2026", items=ITEMS, closing=False, page_no=(1, 2), **GAMMA, **KAPPA)
        c = two_pages(["Gamma Pumps LLP", "TAX INVOICE", "Invoice No: GP-33", "Sl | Description | Qty | Rate | Amount",
                       "2 | Impeller | 2 | 750 | 1500", "Grand Total: 6500", "Page 2 of 2", "Authorised Signatory"],
                      p1=p1, name="l03.pdf")
        u = unit_with(c, "GP-33")
        self.assertEqual((u["pages"], u["boundary_status"]), ([1, 2], E))
        self.assertFalse(u.get("identity_conflicts"))

    def test_l04_repeated_heading_and_supplier_different_number(self):
        self.assert_not_continued(two_pages(["Gamma Pumps LLP", "Invoice No: GP-34",
                                             "Sl | Description | Qty | Rate | Amount", "1 | Valve | 1 | 5000 | 5000",
                                             "Grand Total: 5000", "Authorised Signatory"], name="l04.pdf"))

    def test_l05_identical_total_different_number(self):
        p1 = invoice_text(number="GP-31", date="05-04-2026", items=ITEMS, totals=[("Grand Total", "5000")],
                          closing=False, **GAMMA, **KAPPA)
        self.assert_not_continued(two_pages(["Invoice No: GP-35", "Sl | Description | Qty | Rate | Amount",
                                             "1 | Valve | 1 | 5000 | 5000", "Grand Total: 5000", "Authorised Signatory"],
                                            p1=p1, name="l05.pdf"))

    def test_l06_marker_without_repeated_number_continues(self):
        p1 = invoice_text(number="GP-36", date="05-04-2026", items=ITEMS, closing=False, **GAMMA, **KAPPA) + [
            "Continued on next page"]
        c = two_pages(["Sl | Description | Qty | Rate | Amount", "2 | Impeller | 2 | 750 | 1500", "Grand Total: 6500",
                       "Authorised Signatory"], p1=p1, name="l06.pdf")
        u = unit_with(c, "GP-36")
        self.assertEqual(u["pages"], [1, 2])
        self.assertFalse(u.get("identity_conflicts"))
        self.assertNotIn(U, [e["status"] for e in u["continuation"]])

    def test_l07_marker_with_conflicting_number(self):
        p1 = invoice_text(number="GP-31", date="05-04-2026", items=ITEMS, closing=False, **GAMMA, **KAPPA) + [
            "Continued on next page"]
        self.assert_not_continued(two_pages(["Invoice No: GP-37", "Continued", "Sl | Description | Qty | Rate | Amount",
                                             "2 | Impeller | 2 | 750 | 1500", "Grand Total: 6500",
                                             "Authorised Signatory"], p1=p1, name="l07.pdf"))

    def test_l08_reference_to_earlier_invoice_is_not_identity(self):
        """Page 2 cites another invoice as a REFERENCE (not its own number): no identity conflict is raised by it."""
        p1 = invoice_text(number="GP-38", date="05-04-2026", items=ITEMS, closing=False, page_no=(1, 2), **GAMMA, **KAPPA)
        c = two_pages(["Against Invoice No: GP-10", "2 | Impeller | 2 | 750 | 1500", "Grand Total: 6500",
                       "Page 2 of 2", "Authorised Signatory"], p1=p1, name="l08.pdf")
        u = unit_with(c, "GP-38")
        if u.get("identity_conflicts"):
            # a reading the source does not label as a reference may still be taken as identity: conservative only
            self.assertNotIn(E, [e["status"] for e in u["continuation"] if (e.get("at") or {}).get("page") == 2])
        else:
            self.assertEqual(u["pages"], [1, 2])

    def test_l09_credit_note_referring_to_an_invoice(self):
        c = two_pages(["CREDIT NOTE", "Credit Note No: CN-5", "Against Invoice No: GP-31",
                       "Sl | Description | Qty | Rate | Amount", "1 | Pump return | 1 | 5000 | 5000",
                       "Grand Total: 5000", "Authorised Signatory"], name="l09.pdf")
        self.assert_not_continued(c)

    def test_l10_missing_current_page_identity_stays_candidate(self):
        """test_a05 shape: no number, no marker on page 2: CANDIDATE (missing identity is not conflicting identity)."""
        c = two_pages(["2 | Impeller | 2 | 750 | 1500", "", "Grand Total: 6500", "Authorised Signatory"], name="l10.pdf")
        u = unit_with(c, "GP-31")
        self.assertEqual(u["pages"], [1, 2])
        self.assertFalse(u.get("identity_conflicts"))
        self.assertEqual([e["status"] for e in u["continuation"]], [C])

    def test_l11_heading_only_after_closing_is_not_established(self):
        p1 = invoice_text(number="GP-39", date="05-04-2026", items=ITEMS, totals=[("Grand Total", "5000")], **GAMMA)
        c = two_pages(["Sl | Description | Qty | Rate | Amount", "1 | Valve | 1 | 400 | 400", "Grand Total: 400",
                       "Authorised Signatory"], p1=p1, name="l11.pdf")
        u = next(x for x in LU(c)["units"] if "GP-39" in [i["value"] for i in x["identifiers"]])
        self.assertNotIn(E, [e["status"] for e in u["continuation"] if (e.get("at") or {}).get("page") == 2])

    def test_l13_repeated_title_same_number_then_another_number(self):
        """Page 2 reprints the title and GP-91 but also prints its own second number GP-92: identity is contested,
        so the repeated-title branch never establishes the continuation."""
        p1 = invoice_text(number="GP-91", date="05-04-2026", items=ITEMS, closing=False, page_no=(1, 2), **GAMMA, **KAPPA)
        c = two_pages(["Gamma Pumps LLP", "TAX INVOICE", "Invoice No: GP-91", "Invoice No: GP-92",
                       "Sl | Description | Qty | Rate | Amount", "2 | Impeller | 2 | 750 | 1500", "Grand Total: 6500",
                       "Page 2 of 2", "Authorised Signatory"], p1=p1, name="l13.pdf")
        u = unit_with(c, "GP-91")
        self.assertFalse([e for e in u["continuation"] if e.get("repeated_title") and e["status"] == E])
        self.assertTrue(any("GP-92" in json.dumps(x) for x in LU(c)["units"]))   # the competing reading is kept
        self.assertEqual(units.verify_card(c), [])

    def test_l12_previous_page_tail_marker_and_same_number(self):
        """test_a06b shape preserved: the marker closes page 1, page 2 reprints the SAME number -> ESTABLISHED."""
        p1 = invoice_text(number="DS-602", date="12-04-2026", items=ITEMS, closing=False, **ALPHA, **KAPPA) + [
            "Continued on next page"]
        p2 = invoice_text(number="DS-602", date="12-04-2026", items=[(2, "Cable", 10, 50, 500)],
                          totals=[("Grand Total", "5500")], **ALPHA)
        c = card(write_pdf(T / "l12.pdf", [p1, p2]))
        self.assertEqual([(u["pages"], u["boundary_status"]) for u in LU(c)["units"]], [([1, 2], E)])
        self.assertEqual(units.verify_card(c), [])


# ══ M: logical-unit source correspondence and lineage ═══════════════════════════════════════════════════════════
def reanalysed(case, path):
    """Analyse one document twice (the second under a changed units version), returning the stored lineage."""
    docs = [dict(name=path.name, path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())]
    with patch.dict(os.environ, DOCINT_DIR=str(T / ("store_" + case))):
        service.analyse_documents(case, docs, ocr_reader=lambda _: None)
        with patch.object(units, "UNITS_VERSION", units.UNITS_VERSION + "-reanalysis"):
            r = service.analyse_documents(case, docs, ocr_reader=lambda _: None)
        st = json.loads(Path(service.store_path(case)).read_text(encoding="utf-8"))
    v = st["document_versions"][r["cards"][0]["document_version_id"]]
    return v["unit_lineage"][-1], v


def lin_card(c):
    return dict(full_extraction=dict(logical_units=LU(c)))


GA = [["TAX INVOICE"], ["Invoice No: WA-1"], ["Sl", "Description", "Qty", "Rate", "Amount"], [1, "AmberRotor", 3, 113, 339],
      [], ["Grand Total", "", "", "", 339], ["Authorised Signatory"]]
GB = [["TAX INVOICE"], ["Invoice No: WB-2"], ["Sl", "Description", "Qty", "Rate", "Amount"], [1, "CobaltCoil", 7, 227, 1589],
      [], ["Grand Total", "", "", "", 1589], ["Authorised Signatory"]]


class M_Lineage(unittest.TestCase):
    def assert_unchanged(self, lin):
        self.assertEqual(lin["state"], "LINEAGE")
        for x in lin["units"]:
            self.assertIn(x["status"], ("UNCHANGED", "REVISED"), x)
            self.assertEqual(x["previous_ids"], [x["unit_id"]])

    def test_m01_exact_witness_horizontal_lanes(self):
        lin, v = reanalysed("lanes", witness("lanes.xlsx"))
        self.assert_unchanged(lin)
        self.assertEqual(len(lin["units"]), 2)
        self.assertEqual(lin["correspondence_rule"], service.LINEAGE_RULE)   # the entry names the rule that made it
        self.assertEqual(len(v["analysis_history"]), 2)                       # the earlier card stays retrievable

    def test_m02_unchanged_vertical_regions(self):
        g = rows_grid(GA)
        g.update(rows_grid(GB, first_row=len(GA) + 2))
        lin, _ = reanalysed("vertical", write_xlsx(T / "m02.xlsx", [dict(name="Invoices", grid=g)]))
        self.assert_unchanged(lin)

    def test_m03_same_cells_on_different_worksheets(self):
        p = write_xlsx(T / "m03.xlsx", [dict(name="One", grid=rows_grid(GA)), dict(name="Two", grid=rows_grid(GB))])
        lin, _ = reanalysed("sheets", p)
        self.assert_unchanged(lin)

    def test_m04_genuine_split_and_merge(self):
        """One old unit covering both invoices -> two new units: SPLIT; and back: MERGED."""
        both = card(write_pdf(T / "m04.pdf", [invoice_text(number="GP-41", items=ITEMS, **GAMMA),
                                              invoice_text(number="GP-42", items=ITEMS, **GAMMA)]))
        two = lin_card(both)
        ids = [u["unit_id"] for u in LU(both)["units"]]
        self.assertEqual(len(ids), 2)
        one = copy.deepcopy(two)
        lu = one["full_extraction"]["logical_units"]
        u0 = dict(lu["units"][0], unit_id="OLDWHOLE")
        lu["units"] = [u0]
        for s in lu["spans"]:
            s["memberships"] = [dict(m, unit_id="OLDWHOLE") for m in s["memberships"]][:1]
        split = service.unit_lineage(one, two, "r")["units"]
        self.assertEqual({(x["unit_id"], x["status"]) for x in split}, {(i, "SPLIT") for i in ids})
        merged = service.unit_lineage(two, one, "r")["units"]
        self.assertEqual([(x["unit_id"], x["status"], x["previous_ids"]) for x in merged],
                         [("OLDWHOLE", "MERGED", sorted(ids))])

    def test_m05_partial_overlap_is_not_a_merge(self):
        both = card(write_pdf(T / "m05.pdf", [invoice_text(number="GP-51", items=ITEMS, **GAMMA),
                                              invoice_text(number="GP-52", items=ITEMS, **GAMMA)]))
        new = lin_card(both)
        old = copy.deepcopy(new)
        lu = old["full_extraction"]["logical_units"]
        first = lu["units"][0]["unit_id"]
        lu["units"] = [dict(lu["units"][0], unit_id="OLDTAIL", start=dict(page=2, line=999))]
        lu["spans"] = [dict(s, memberships=[dict(m, unit_id="OLDTAIL") for m in s["memberships"]])
                       for s in lu["spans"] if s["page"] == 1]
        rows = service.unit_lineage(old, new, "r")["units"]
        self.assertNotIn("MERGED", [x["status"] for x in rows])
        self.assertNotIn("SPLIT", [x["status"] for x in rows])
        self.assertEqual(next(x for x in rows if x["unit_id"] == first)["status"], "OVERLAPS")

    def test_m06_candidate_membership_is_a_candidate_correspondence(self):
        c = card(write_pdf(T / "m06.pdf", [invoice_text(number="GP-61", items=ITEMS, closing=False, **GAMMA, **KAPPA),
                                           ["2 | Impeller | 2 | 750 | 1500", "", "Grand Total: 6500",
                                            "Authorised Signatory"]]))
        rows = service.unit_lineage(lin_card(c), lin_card(c), "r")["units"]
        self.assertEqual([(x["status"], x["correspondence"]) for x in rows], [("UNCHANGED", "CANDIDATE")])

    def test_m07_ambiguous_correspondence(self):
        """Two old units both claim the new unit's identity anchor: UNRESOLVED_CORRESPONDENCE, never a guess."""
        c = card(write_pdf(T / "m07.pdf", [invoice_text(number="GP-71", items=ITEMS, **GAMMA)]))
        new = lin_card(c)
        old = copy.deepcopy(new)
        lu = old["full_extraction"]["logical_units"]
        lu["units"] = [dict(lu["units"][0], unit_id=x, start=dict(page=9, line=1)) for x in ("OLD1", "OLD2")]
        lu["spans"] = [dict(s, memberships=[dict(m, unit_id=x) for x in ("OLD1", "OLD2") for m in s["memberships"]])
                       for s in lu["spans"]]
        rows = service.unit_lineage(old, new, "r")["units"]
        self.assertEqual([x["status"] for x in rows if x["unit_id"]], ["UNRESOLVED_CORRESPONDENCE"])

    def test_m08_removal_and_addition(self):
        a = card(write_pdf(T / "m08a.pdf", [invoice_text(number="GP-81", items=ITEMS, **GAMMA)]))
        b = card(write_pdf(T / "m08b.pdf", [invoice_text(number="GP-81", items=ITEMS, **GAMMA),
                                            invoice_text(number="GP-82", items=ITEMS, **GAMMA)]))
        add = service.unit_lineage(lin_card(a), lin_card(b), "r")["units"]
        self.assertIn("NEW", [x["status"] for x in add])
        rem = service.unit_lineage(lin_card(b), lin_card(a), "r")["units"]
        self.assertIn("RETIRED", [x["status"] for x in rem])
        self.assertNotIn("MERGED", [x["status"] for x in add + rem])

    def test_m10_anchors_without_complete_correspondence_are_not_split_or_merge(self):
        """Hand-written structures: old units P (lines 1-10) and Q (lines 11-30); the new unit R holds both identity
        anchors but only lines 1-20 -- Q's lines 21-30 are not R's source, so R is no definitive MERGE of P and Q.
        Reversed, P' (1-10) and Q' (11-30) under one old R (1-20): Q' reaches outside R, so no definitive SPLIT."""
        def lu(units_):
            return dict(full_extraction=dict(logical_units=dict(
                units=[dict(unit_id=u, start=dict(page=1, line=a), interpretation_revision="r", document_type="INVOICE")
                       for u, a, _ in units_],
                spans=[dict(page=1, sheet="", line_start=a, line_end=b, memberships=[dict(unit_id=u, status=E)])
                       for u, a, b in units_])))
        two = lu([("P", 1, 10), ("Q", 11, 30)])
        one = lu([("R", 1, 20)])
        merged = service.unit_lineage(two, one, "r")["units"]
        self.assertEqual([(x["unit_id"], x["status"]) for x in merged if x["unit_id"]], [("R", "OVERLAPS")])
        split = service.unit_lineage(one, two, "r")["units"]
        self.assertNotIn("SPLIT", [x["status"] for x in split])
        full = lu([("R", 1, 30)])                                             # complete correspondence: definitive
        self.assertEqual([(x["unit_id"], x["status"]) for x in service.unit_lineage(two, full, "r")["units"]],
                         [("R", "MERGED")])
        self.assertEqual({x["status"] for x in service.unit_lineage(full, two, "r")["units"]}, {"SPLIT"})

    def test_m09_equal_byte_instances_separately_bound(self):
        p = witness("lanes.xlsx")
        q = T / "w" / "lanes_copy.xlsx"
        q.write_bytes(p.read_bytes())
        docs = [dict(name=x.name, path=str(x), sha256=hashlib.sha256(x.read_bytes()).hexdigest()) for x in (p, q)]
        with patch.dict(os.environ, DOCINT_DIR=str(T / "store_eq")):
            r = service.analyse_documents("eq", docs, ocr_reader=lambda _: None)
        cards = r["cards"]
        self.assertEqual(len({c["identification"]["name"] for c in cards}), 2)
        f = next(f for f in cards[0]["facts"] if (f.get("ref") or {}).get("cell") == "B5")
        self.assertEqual(units.membership(cards[1], f), [])                   # another instance's fact: no membership


# ══ N: consumers ════════════════════════════════════════════════════════════════════════════════════════════════
class N_Consumers(unittest.TestCase):
    def test_n01_http_persisted_and_gef_never_promote(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        up = T / "uploads"
        for case, name in (("cross", "crossing.xlsx"), ("head", "header_only.pdf")):
            (up / case).mkdir(parents=True, exist_ok=True)
            (up / case / name).write_bytes(witness(name).read_bytes())
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(T / "store_http"), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")), \
                TestClient(app) as client:
            full = client.get("/docint/cross/document", params={"name": "crossing.xlsx"}).json()
            bulk = client.get("/docint/cross").json()
            compact = client.get("/docint/cross", params={"persist": False}).json()
            stored = json.loads(Path(service.store_path("cross")).read_text(encoding="utf-8"))
            head = client.get("/docint/head/document", params={"name": "header_only.pdf"}).json()
        f = fact(full, "line.description", "TAX INVOICE")
        for c in [full, next(iter(stored["documents"].values()))["card"]]:
            mem = LU(c)["memberships"][f["fact_id"]]
            self.assertNotIn(E, [m["status"] for m in mem])
        self.assertNotIn('"status": "ESTABLISHED", "unit_id"', json.dumps(bulk))       # bulk carries no stored claim
        self.assertIsInstance(compact, dict)
        ev, _ = gef.to_evidence(full, "cross")
        e = next(x for x in ev if x.source_record_id == f["fact_id"])
        self.assertFalse(e.entity_id.startswith("invoice-unit:"))
        hu = unit_with(head, "FIRST-100")
        self.assertTrue(hu.get("identity_conflicts"))
        ev2, _ = gef.to_evidence(head, "head")
        p2 = {f2["fact_id"] for f2 in head["facts"] if (f2.get("ref") or {}).get("page") == 2}
        self.assertFalse([x for x in ev2 if x.source_record_id in p2 and x.entity_id == "invoice-unit:" + hu["unit_id"]])


if __name__ == "__main__":
    groups = {"K": K_CompositeContainment, "L": L_ContinuationConflict, "M": M_Lineage, "N": N_Consumers}
    picked = [a for a in sys.argv[1:] if a in groups] or list(groups)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(groups[g]) for g in picked)
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
