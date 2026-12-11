"""DOCINT-P2.3 final source-validity closure -- the three-gate source contract (units 1.2, provenance 1.3).

Offline maintained suite (no provider, no network, no case storage). The two independent witnesses of the final
targeted acceptance are replayed from their EXACT bytes (single.xlsx: `tools/fixtures/docint_p2_3_source_validity/`;
lanes.xlsx / crossing.xlsx / continued.pdf: `tools/fixtures/docint_p2_3_closure/`, sha256-checked). Every expectation
is read from the SOURCE (openpyxl over the fixture bytes, or the fixture's own written content), never from DOCINT.

  A  Gate A -- source existence and identity (sheet, native cell, stored coordinate, page, line, instance, version)
  B  Gate B -- native correspondence of a worksheet text-mirror reading (the printed value, never a position)
  C  composite provenance (every constituent exists, prints its part and lies in one unit)
  D  accepted native source states (zero, empty string, explicit blank, formula, merge-covered, missing)
  X  the bounded invariant matrix (identity x value x composite x single / multi unit), through membership AND GEF
  W  the exact WB-719 witness through HTTP full / bulk / compact, the persisted store, GEF, chat and the reader
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_3_source_validity.py [A|B|C|D|X|W ...]
"""
import base64
import copy
import hashlib
import itertools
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
T = Path(tempfile.mkdtemp(prefix="docint_p23s_"))
os.environ["DOCINT_DIR"] = str(T / "store")
from openpyxl import Workbook, load_workbook  # noqa: E402
from openpyxl.styles import Font  # noqa: E402
from backend.docint import analysis, gef, loader, provenance, service, units  # noqa: E402
from docint_p2_3_fixtures import write_pdf, write_xlsx  # noqa: E402

E, C, U = units.ESTABLISHED, units.CANDIDATE, units.UNRESOLVED
FIX = ROOT / "tools" / "fixtures"
WIT = dict(json.loads((FIX / "docint_p2_3_closure" / "independent_witnesses.json").read_text(encoding="utf-8")),
           **json.loads((FIX / "docint_p2_3_source_validity" / "independent_witnesses.json").read_text(encoding="utf-8")))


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


def native(path, sheet):
    """{A1: value} the workbook STORES with a value (independent truth, openpyxl)."""
    wb = load_workbook(path)
    out = {c.coordinate: c.value for row in wb[sheet].iter_rows() for c in row if c.value is not None}
    wb.close()
    return out


def st(c, f):
    return {m["unit_id"]: m["status"] for m in units.membership(c, f)}


def cell_fact(c, cell):
    at = [f for f in c["facts"] if (f.get("ref") or {}).get("cell") == cell]
    return next((f for f in at if f["key"].startswith("line.")), at[0])        # the item reading, else the cell's own


def inject(base, ref=None, value=None, refs=None, **top):
    """A fault-injected copy of a real fact (the reviewer's construction: its own provenance payload removed, so the
    supplied source claim is what is tested)."""
    g = copy.deepcopy(base)
    g.pop("source_provenance", None)
    g["ref"].update(ref or {})
    if value is not None:
        g.update(value=value, raw_text=value)
    if refs is not None:
        g["refs"] = refs
    g.update(top)
    return g


def unit_with(c, ident):
    return next(u for u in c["full_extraction"]["logical_units"]["units"] if ident in [i["value"] for i in u["identifiers"]])


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sp, cls.lp = witness("single.xlsx"), witness("lanes.xlsx")
        cls.single, cls.lanes = card(cls.sp), card(cls.lp)
        cls.sn, cls.ln = native(cls.sp, "Actual"), native(cls.lp, "Invoices")
        cls.b4 = cell_fact(cls.single, "B4")
        cls.b5 = cell_fact(cls.lanes, "B5")


# ── A: source existence and identity ─────────────────────────────────────────────────────────────────────────────
class A_SourceExistence(_Base):
    def test_a01_valid_sheet_and_stored_cell(self):
        self.assertEqual(self.sn["B4"], self.b4["value"])                     # the source prints it
        self.assertEqual(list(st(self.single, inject(self.b4)).values()), [E])

    def test_a02_nonexistent_worksheet(self):
        self.assertNotIn("DOES_NOT_EXIST", load_workbook(self.sp).sheetnames)
        self.assertEqual(units.membership(self.single, inject(self.b4, dict(sheet="DOES_NOT_EXIST"))), [])
        self.assertEqual(units.membership(self.lanes, inject(self.b5, dict(sheet="DOES_NOT_EXIST"))), [])

    def test_a03_valid_worksheet_nonexistent_cell(self):
        self.assertNotIn("ZZ4", self.sn)
        g = inject(self.b4, dict(cell="ZZ4", source_cell="ZZ4", column=702))
        self.assertEqual(units.membership(self.single, g), [])
        self.assertEqual(units.membership(self.lanes, inject(self.b5, dict(cell="ZZ5", source_cell="ZZ5"))), [])

    def test_a04_coordinate_inside_dimensions_not_stored(self):
        """Row 5 prints 'Grand Total' in A5 and 339 in E5: C5 lies inside the sheet's dimension and inside the text
        mirror's row, yet the file stores no C5 -- a position is not a stored source cell."""
        wb = load_workbook(self.sp)
        self.assertIsNone(wb["Actual"]["C5"].value)
        self.assertEqual(wb["Actual"].max_column, 5)
        g = inject(self.b4, dict(cell="C5", source_cell="C5", row=5, column=3), value="CopperRotor")
        self.assertEqual(units.membership(self.single, g), [])
        loc, _ = units._locator_of(self.single["full_extraction"]["logical_units"], self.single)
        self.assertEqual(loc.missing(g["ref"]), "SOURCE_CELL_NOT_STORED")

    def test_a05_nonexistent_page_or_line(self):
        self.assertEqual(units.membership(self.single, inject(self.b4, dict(page=999, sheet=""))), [])
        mirror = next(f for f in self.lanes["facts"] if f["key"] == "invoice_number" and f["value"] == "WA-313")
        self.assertEqual(units.membership(self.lanes, inject(mirror, dict(line=999))), [])
        self.assertEqual(units.membership(self.lanes, inject(mirror, dict(page=999))), [])

    def test_a06_incorrect_document_instance(self):
        self.assertEqual(units.membership(self.single, inject(self.b4, dict(document="another.xlsx"))), [])
        self.assertEqual(units.membership(self.single, inject(self.b4, document="another.xlsx")), [])

    def test_a07_incorrect_document_version(self):
        self.assertEqual(units.membership(self.single, inject(self.b4, source_hash="f" * 64)), [])

    def test_a08_incorrect_content_hash_on_a_constituent(self):
        other = dict(self.b4["ref"], cell="C4", source_hash="0" * 64)
        self.assertNotIn(E, st(self.single, inject(self.b4, value="CopperRotor 3", refs=[other])).values())

    def test_a09_sheet_on_another_page(self):
        self.assertEqual(units.membership(self.single, inject(self.b4, dict(page=2))), [])


# ── B: text-mirror native correspondence ─────────────────────────────────────────────────────────────────────────
def _layout(path, sheet):
    doc = loader.load_document(str(path))
    return doc, provenance._line_layout(doc), provenance.native_cells(doc)[1]


def _line_of(lay, sheet, row):
    return next((k, v) for k, v in lay.items() if k[1] == sheet and v["row"] == row)


def _mirror(path, sheet, row, value, raw=None, column=1):
    doc, lay, index = _layout(path, sheet)
    (page, _, line), rec = _line_of(lay, sheet, row)
    f = dict(value=value, raw_text=raw if raw is not None else value, ref=dict(page=page, sheet=sheet, line=line,
                                                                               column=column))
    return provenance._mirror(f, rec, index, page, sheet)


class B_Correspondence(_Base):
    def test_b01_valid_source_supported_printed_value(self):
        f = next(x for x in self.lanes["facts"] if x["key"] == "invoice_number" and x["value"] == "WA-313")
        corr = f["source_provenance"]["correspondence"]
        self.assertEqual(corr["status"], "ESTABLISHED")
        self.assertTrue(all("WA-313" in str(self.ln[c]) for c in corr["cells"]), corr)

    def test_b02_unrelated_value_at_the_column_position(self):
        """lanes row 2 prints 'Invoice No: WA-313' (A2) and 'Invoice No: WB-719' (H2): a reading the line does not
        print is never placed on its column's cell."""
        self.assertFalse(any("ZQ-404" in str(v) for v in self.ln.values()))
        corr = _mirror(self.lp, "Invoices", 2, "ZQ-404")
        self.assertEqual(corr["status"], "UNRESOLVED")
        self.assertEqual(corr["source_cell_ids"], [])

    def test_b03_documented_normalization(self):
        p = write_xlsx(T / "norm.xlsx", [dict(name="N", grid={"A1": "Amount", "B1": "1,234.50"})])
        self.assertEqual(native(p, "N")["B1"], "1,234.50")
        corr = _mirror(p, "N", 1, "1234.50", raw="1,234.50", column=2)
        self.assertEqual((corr["status"], corr["cells"]), ("ESTABLISHED", ["B1"]))

    def test_b04_same_looking_value_in_an_unrelated_cell(self):
        """'QX-77' is printed on row 1 only: a row-2 reading of it is never given row 1's cell."""
        p = write_xlsx(T / "unrel.xlsx", [dict(name="Q", grid={"A1": "Ref: QX-77", "A2": "Note", "B2": "Other"})])
        self.assertEqual([k for k, v in native(p, "Q").items() if "QX-77" in str(v)], ["A1"])
        corr = _mirror(p, "Q", 2, "QX-77")
        self.assertEqual(corr["status"], "UNRESOLVED")
        self.assertNotIn("A1", corr.get("candidates") or [])

    def test_b05_text_mirror_reading_with_unresolved_native_correspondence(self):
        corr = _mirror(self.lp, "Invoices", 2, "WA-313 WB-719")              # a composed reading of two cells
        self.assertEqual(corr["status"], "UNRESOLVED")
        self.assertEqual(corr["source_cell_ids"], [])

    def test_b06_several_candidates_on_one_line(self):
        p = write_xlsx(T / "many.xlsx", [dict(name="M", grid={"A1": "QX-77", "B1": "QX-77"})])
        corr = _mirror(p, "M", 1, "QX-77", column=3)
        self.assertEqual(corr["status"], "AMBIGUOUS")
        self.assertEqual(sorted(corr["candidates"]), ["A1", "B1"])
        self.assertEqual(corr["source_cell_ids"], [])

    def test_b07_independent_horizontal_lanes(self):
        a, b = unit_with(self.lanes, "WA-313")["unit_id"], unit_with(self.lanes, "WB-719")["unit_id"]
        i5 = cell_fact(self.lanes, "I5")
        self.assertEqual((self.ln["B5"], self.ln["I5"]), (self.b5["value"], i5["value"]))
        self.assertEqual(st(self.lanes, self.b5), {a: E})
        self.assertEqual(st(self.lanes, i5), {b: E})

    def test_b08_exact_wb719_correspondence_witness(self):
        """F2: Invoices!A2 prints 'Invoice No: WA-313'; only H2 prints WB-719. WB-719's text-mirror reading keeps its
        own evidence (page 1 / line 3); its native correspondence is never A2 and, where established, is a cell that
        prints WB-719."""
        self.assertEqual(self.ln["A2"], "Invoice No: WA-313")
        printing = sorted(k for k, v in self.ln.items() if "WB-719" in str(v))
        self.assertEqual(printing, ["H2"])
        fs = [f for f in self.lanes["facts"] if f["key"] == "invoice_number" and f["value"] == "WB-719"]
        self.assertTrue(fs)
        reg = self.lanes["full_extraction"]["native_cells"]
        for f in fs:
            sp = f["source_provenance"]
            corr = sp["correspondence"]
            self.assertNotIn("A2", corr.get("cells") or [])
            self.assertNotIn("Invoices!A2", [n["address"] for n in sp.get("native") or []])
            if corr["status"] == "ESTABLISHED":
                self.assertTrue(set(corr["cells"]) <= set(printing), corr)
                self.assertTrue(all(reg[i]["cell"] in printing for i in corr["source_cell_ids"]))
            self.assertEqual(sp["locator_kind"], "WORKSHEET_TEXT_MIRROR_LINE")
            self.assertEqual((f["ref"]["page"], f["ref"]["line"], f["raw_text"]), (1, 3, "WB-719"))
            self.assertIn("WB-719", f["ref"]["excerpt"])


# ── C: composite provenance ──────────────────────────────────────────────────────────────────────────────────────
class C_Composite(_Base):
    def test_c01_valid_complete_composite(self):
        self.assertEqual(str(self.sn["C4"]), "3")
        g = inject(self.b4, value="CopperRotor 3", refs=[dict(self.b4["ref"], cell="C4", source_cell="C4", column=3)])
        self.assertEqual(list(st(self.single, g).values()), [E])

    def test_c02_missing_constituent_source(self):
        """'Grand Total' is printed (A5) but no recorded locator names it."""
        self.assertEqual(self.sn["A5"], "Grand Total")
        g = inject(self.b4, value="CopperRotor Grand Total")
        mem = units.membership(self.single, g)
        self.assertEqual([m["status"] for m in mem], [U])
        self.assertTrue(any(i["issue"] == "VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES" for i in mem[0]["constituent_issues"]))

    def test_c03_unsupported_additional_text(self):
        self.assertFalse(any("NeverPrintedComponent" in str(v) for v in self.sn.values()))
        self.assertEqual(list(st(self.single, inject(self.b4, value="CopperRotor NeverPrintedComponent")).values()), [U])

    def test_c04_composite_crossing_logical_boundaries(self):
        c = card(witness("crossing.xlsx"))
        f = next(x for x in c["facts"] if x["key"] == "line.description" and "TAX INVOICE" in str(x["value"]))
        self.assertNotIn(E, st(c, f).values())

    def test_c05_equal_looking_tokens_from_unrelated_sources(self):
        """'CobaltCoil' is printed in the other invoice's lane (I5): unnamed it is unaccounted, named it competes."""
        self.assertEqual(self.ln["I5"], "CobaltCoil")
        g = inject(self.b5, value="AmberRotor CobaltCoil")
        self.assertEqual(list(st(self.lanes, g).values()), [U])
        g2 = inject(self.b5, value="AmberRotor CobaltCoil", refs=[dict(self.b5["ref"], cell="I5", source_cell="I5")])
        self.assertNotIn(E, st(self.lanes, g2).values())

    def test_c06_constituent_naming_absent_source(self):
        g = inject(self.b4, refs=[dict(self.b4["ref"], cell="ZZ9", source_cell="ZZ9")])
        mem = units.membership(self.single, g)
        self.assertEqual([m["status"] for m in mem], [U])
        self.assertIn("SOURCE_CELL_NOT_STORED", [i.get("reason") for i in mem[0]["constituent_issues"]])

    def test_c07_valid_wrapped_description(self):
        lines = ["TAX INVOICE", "Invoice No: WR-1", "Sl | Description | Qty | Rate | Amount",
                 "1 | Copper rotor | 2 | 10 | 20", "assembly kit", "Grand Total 20", "Authorised Signatory"]
        c = card(write_pdf(T / "wrap.pdf", [lines]))
        page = c["full_extraction"]["pages"][0]["text"].splitlines()
        ln = next(i for i, x in enumerate(page, 1) if "assembly kit" in x)       # the source's own wrapped line
        f = next(x for x in c["facts"] if "Copper rotor" in str(x["value"]) and (x.get("ref") or {}).get("line"))
        base = st(c, inject(f, value="Copper rotor"))
        self.assertEqual(list(base.values()), [E])
        g = inject(f, value="Copper rotor assembly kit", refs=[dict(page=1, line=ln)])
        self.assertEqual(st(c, g), base)

    def test_c08_composite_spanning_an_established_continuation(self):
        c = card(witness("continued.pdf"))
        lu = c["full_extraction"]["logical_units"]
        spanning = [u for u in lu["units"] if {s["page"] for s in lu["spans"] for m in s["memberships"]
                                               if m["unit_id"] == u["unit_id"] and m["status"] == E} >= {1, 2}]
        self.assertTrue(spanning)                                              # the reviewer's valid continuation
        uid = spanning[0]["unit_id"]
        pick = lambda pg: next(x for x in c["facts"] if (x.get("ref") or {}).get("page") == pg and
                               (x.get("ref") or {}).get("line") and st(c, x) == {uid: E} and
                               len(str(x["value"]).split()) == 1 and not str(x["value"]).isdigit())
        f1, f2 = pick(1), pick(2)
        g = inject(f1, value="%s %s" % (f1["raw_text"] or f1["value"], f2["raw_text"] or f2["value"]),
                   refs=[f2["ref"]])
        self.assertEqual(st(c, g), {uid: E})


# ── D: accepted native source states ─────────────────────────────────────────────────────────────────────────────
class D_NativeStates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = T / "states.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.title = "States"
        for r in (["TAX INVOICE"], ["Invoice No: NS-1"], ["Sl", "Description", "Qty", "Rate", "Amount"],
                  [1, "BrassValve", 0, 5, "=C4*D4"], [2, "SteelPin", None, 7, 14], [3, "MergedLabel", None, 2, 6]):
            ws.append(r)
        ws["C5"].font = Font(bold=True)                                       # an explicit blank: styled, no value
        ws.merge_cells("B6:C6")
        ws.append(["Grand Total", "", "", "", 20])
        ws.append(["Authorised Signatory"])
        wb.save(cls.p)
        cls.c = card(cls.p)
        cls.base = cell_fact(cls.c, "B4")
        cls.q = write_xlsx(T / "texts.xlsx", [dict(name="S", grid={
            "A1": "TAX INVOICE", "A2": "Invoice No: NS-2", "A3": "Sl", "B3": "Description", "C3": "Amount",
            "A4": 1, "B4": "Widget", "C4": 14, "B5": "", "C5": ("=C4", 14), "C6": ("=C4", None),
            "A7": "Authorised Signatory"})])
        cls.cq = card(cls.q)
        cls.qbase = cell_fact(cls.cq, "B4")

    def at(self, cell, value, c=None, base=None):
        c, base = c or self.c, base or self.base
        return st(c, inject(base, dict(cell=cell, source_cell=cell), value=value))

    def test_d00_precondition(self):
        self.assertEqual(list(self.at("B4", "BrassValve").values()), [E])
        self.assertEqual(list(self.at("B4", "Widget", self.cq, self.qbase).values()), [E])

    def test_d01_explicit_zero(self):
        self.assertEqual(load_workbook(self.p)["States"]["C4"].value, 0)
        self.assertEqual(list(self.at("C4", "0").values()), [E])
        self.assertEqual(list(self.at("C4", "7").values()), [U])

    def test_d02_explicit_empty_string(self):
        rec = provenance.resolve_cell(self.cq, "S", "B5")
        self.assertIsNotNone(rec)                                              # stored, not missing
        self.assertEqual(list(self.at("B5", "", self.cq, self.qbase).values()), [E])
        self.assertEqual(list(self.at("B5", "Widget", self.cq, self.qbase).values()), [U])

    def test_d03_explicit_blank(self):
        rec = provenance.resolve_cell(self.c, "States", "C5")
        self.assertEqual(rec["value_state"], "EXPLICIT_BLANK")
        self.assertEqual(list(self.at("C5", "").values()), [E])
        self.assertEqual(list(self.at("C5", "SteelPin").values()), [U])       # never fabricated into a value

    def test_d04_formula_only_and_formula_with_cached_result(self):
        self.assertEqual(provenance.resolve_cell(self.c, "States", "E4")["value_state"], "FORMULA_NO_STORED_RESULT")
        self.assertEqual(list(self.at("E4", "0").values()), [U])              # no stored result supports a value
        self.assertEqual(list(self.at("C5", "14", self.cq, self.qbase).values()), [E])
        self.assertEqual(list(self.at("C6", "14", self.cq, self.qbase).values()), [U])

    def test_d05_merge_covered_coordinate(self):
        """C6 lies in the merge B6:C6 whose anchor B6 prints 'MergedLabel' (accepted P2.2-A resolver)."""
        self.assertEqual(provenance.resolve_cell(self.c, "States", "C6")["merge"]["anchor"], "B6")
        self.assertEqual(list(self.at("C6", "MergedLabel").values()), [E])
        self.assertEqual(list(self.at("C6", "SteelPin").values()), [U])

    def test_d06_missing_coordinate_never_a_stored_value(self):
        self.assertIsNone(load_workbook(self.p)["States"]["D1"].value)
        self.assertEqual(units.membership(self.c, inject(self.base, dict(cell="D1", source_cell="D1"),
                                                         value="BrassValve")), [])


# ── X: the bounded invariant matrix ──────────────────────────────────────────────────────────────────────────────
class X_Matrix(_Base):
    def test_x01_matrix_through_membership_and_gef(self):
        """identity {valid, sheet, cell, hash} x value {printed, unprinted} x composite {none, complete, incomplete,
        cross-lane} x {single, multi}. Expected ESTABLISHED exactly when every gate holds by the SOURCE: the cells
        exist in the workbook (openpyxl), they print every word of the value, and they lie in one invoice's lane."""
        cases = 0
        for doc, c, base, nat, lane in (("single", self.single, self.b4, self.sn, "ABCDE"),
                                        ("multi", self.lanes, self.b5, self.ln, "ABCDE")):
            row = base["ref"]["cell"][1:]
            qty = "C" + row
            for ident, val, comp in itertools.product(("valid", "sheet", "cell", "hash"), ("printed", "unprinted"),
                                                      ("none", "complete", "incomplete", "cross")):
                if comp == "cross" and doc == "single":
                    continue
                ref = {"valid": {}, "sheet": dict(sheet="NOPE"), "cell": dict(cell="ZZ" + row, source_cell="ZZ" + row),
                       "hash": dict(source_hash="e" * 64)}[ident]
                cells = [ref.get("cell", base["ref"]["cell"])]
                words = [str(base["value"])]
                refs = []
                if comp in ("complete", "incomplete", "cross"):
                    extra = {"complete": qty, "incomplete": "ZY" + row, "cross": "J" + row}[comp]
                    refs = [dict(base["ref"], cell=extra, source_cell=extra)]
                    cells.append(extra)
                    words.append(str(nat.get(extra, "Unprinted")))
                if val == "unprinted":
                    words.append("QuxNeverPrinted")
                g = inject(base, ref, value=" ".join(words), refs=refs)
                g["fact_id"] = "mx%d" % cases
                # the SOURCE's verdict, read independently of DOCINT
                exists = ident == "valid" and all(x in nat for x in cells)
                printed = all(any(w in str(nat.get(x, "")) for x in cells) for w in words)
                one_lane = all(x[0] in lane for x in cells)
                expect = exists and printed and one_lane
                got = st(c, g)
                self.assertEqual(E in got.values(), expect, (doc, ident, val, comp, got))
                if E in got.values():
                    self.assertEqual(len(got), 1)
                cc = copy.deepcopy(c)
                cc["facts"].append(g)
                ev, _ = gef.to_evidence(cc, "mx")
                e = next(x for x in ev if x.source_record_id == g["fact_id"])
                marked = any(m.startswith("logical_unit:") and m.endswith(":" + E) for m in e.provenance_chain)
                self.assertEqual(marked, expect, (doc, ident, val, comp, e.provenance_chain))
                # a separate document entity exists only where the file holds several printed documents (GEF 1.5)
                self.assertEqual(e.entity_id.startswith("invoice-unit:"), expect and doc == "multi", (doc, ident))
                cases += 1
        self.assertEqual(cases, 2 * 4 * 2 * 3 + 4 * 2)

    def test_x02_stored_claims_recheck_clean(self):
        for c in (self.single, self.lanes):
            self.assertEqual(units.verify_card(c), [])


# ── W: the exact WB-719 witness through every consumer ───────────────────────────────────────────────────────────
class W_Consumers(_Base):
    def test_w01_wb719_never_established_on_a_cell_that_does_not_print_it(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from backend.docint import chat
        from components.document_analysis import build_view
        up = T / "uploads"
        (up / "lanes").mkdir(parents=True, exist_ok=True)
        (up / "lanes" / "lanes.xlsx").write_bytes(self.lp.read_bytes())
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(T / "store_http"), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                TestClient(app) as client:
            full = client.get("/docint/lanes/document", params={"name": "lanes.xlsx"}).json()
            bulk = client.get("/docint/lanes").json()
            compact = client.get("/docint/lanes", params={"persist": False}).json()
            stored = json.loads(Path(service.store_path("lanes")).read_text(encoding="utf-8"))
            self.assertEqual(provider.call_count, 0)
        printing = {k for k, v in self.ln.items() if "WB-719" in str(v)}
        reg = full["full_extraction"]["native_cells"]
        fids = {f["fact_id"] for f in full["facts"] if f["key"] == "invoice_number" and f["value"] == "WB-719"}
        self.assertTrue(fids)
        seen = 0

        def walk(o):
            nonlocal seen
            if isinstance(o, dict):
                if o.get("fact_id") in fids and isinstance(o.get("source_provenance"), dict):
                    seen += 1
                    corr = o["source_provenance"]["correspondence"]
                    status = corr if isinstance(corr, str) else corr.get("status")
                    addrs = [n["address"].rpartition("!")[2] for n in o["source_provenance"].get("native") or []]
                    if status == "ESTABLISHED":
                        self.assertTrue(set(addrs) <= printing, addrs)
                    self.assertEqual(o.get("raw_text", "WB-719"), "WB-719")
                if o.get("source_record_id") in fids and isinstance(o.get("provenance_chain"), list):
                    seen += 1
                    chain = o["provenance_chain"]
                    ids = [x.split(":", 1)[1] for x in chain if x.startswith("native_cell:")]
                    if "correspondence:ESTABLISHED" in chain:
                        self.assertTrue(ids and all(reg[i]["cell"] in printing for i in ids), chain)
                    self.assertIn("locator:WORKSHEET_TEXT_MIRROR_LINE", chain)
                    self.assertIn("WB-719", o["source_excerpt"])
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)

        for x in (full, bulk, compact, stored):
            walk(x)
        self.assertGreaterEqual(seen, 6)
        ev, _ = gef.to_evidence(full, "lanes")
        walk([e.to_dict() for e in ev])
        from components.document_analysis import _native as reader_native
        for f in (f for f in full["facts"] if f["fact_id"] in fids):
            for shown in (reader_native(f), chat._native(f)):                 # the reader's / chat's native label
                self.assertNotIn("Invoices!A2", shown)
        self.assertIn("WB-719", json.dumps(build_view(full)))
        self.assertIn("WB-719", chat.render_summary(dict(cards=[full], classification_counts={})))

    def test_w02_single_unit_witness_through_the_store(self):
        """The stored single-unit card states no per-fact index; every read re-derives through the gates."""
        c = service.analyse_documents("single", [dict(name="single.xlsx", path=str(self.sp),
                                                      sha256=hashlib.sha256(self.sp.read_bytes()).hexdigest())],
                                      ocr_reader=lambda _p: None)["cards"][0]
        lu = c["full_extraction"]["logical_units"]
        self.assertIsNone(lu["memberships"])
        b4 = cell_fact(c, "B4")
        self.assertEqual(list(st(c, b4).values()), [E])
        self.assertEqual(units.membership(c, inject(b4, dict(cell="ZZ4", source_cell="ZZ4"))), [])
        ev, _ = gef.to_evidence(c, "single")
        chain = next(x for x in ev if x.source_record_id == b4["fact_id"]).provenance_chain
        self.assertIn("logical_unit:%s:%s" % (lu["units"][0]["unit_id"], E), chain)


if __name__ == "__main__":
    groups = {"A": A_SourceExistence, "B": B_Correspondence, "C": C_Composite, "D": D_NativeStates, "X": X_Matrix,
              "W": W_Consumers}
    picked = [a for a in sys.argv[1:] if a in groups] or list(groups)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(groups[g]) for g in picked)
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
