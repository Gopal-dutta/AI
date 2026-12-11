"""DOCINT-P2.3 common source-validation enforcement (units 1.3) -- the ONE gateway every attribution passes.

Offline maintained suite (no provider, no network, no case storage). The three blockers of the final source-validity
acceptance (P23-B6 DOCX exact cell, P23-B7 raw text masking an unsupported value, P23-B8 composite records bypassing
source existence) are replayed from the reviewer's EXACT bytes (native.docx: `tools/fixtures/
docint_p2_3_common_validation/`; single.xlsx / lanes.xlsx: the P2.3 fixture folders, sha256-checked). Every expectation
is read from the SOURCE (the DOCX's own word/document.xml, openpyxl over the workbook, or the text this suite writes),
never from DOCINT.

  R  the reviewer's fourteen controls (the nine that failed before units 1.3, and their passing companions)
  D  DOCX native source existence + correspondence (exact cell, merge-covered column, row text never a cell)
  V  extracted-value support (raw reading vs value, the supported normalizations, the unsupported ones)
  K  composite-record binding (record_validation in bind_card, record_status, verify_card; field evidence kept)
  P  PDF / CSV table cells (a named cell is its own text, never its line)
  M  the bounded common-invariant matrix (format x existence x value x record type x ownership), membership AND GEF
  H  consumers: HTTP full / bulk / compact, the persisted store, GEF, the reader, chat
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_3_common_validation.py [R|D|V|K|P|M|H ...]
"""
import base64
import copy
import hashlib
import json
import os
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "frontend"))
import backend.env_loader as _env  # noqa: E402

_env.load_project_env = lambda *a, **k: None
T = Path(tempfile.mkdtemp(prefix="docint_p23cv_"))
os.environ["DOCINT_DIR"] = str(T / "store")
from openpyxl import load_workbook  # noqa: E402
from backend.docint import analysis, gef, loader, service, units  # noqa: E402
from docint_p2_3_fixtures import write_csv, write_pdf  # noqa: E402

E, C, U = units.ESTABLISHED, units.CANDIDATE, units.UNRESOLVED
FIX = ROOT / "tools" / "fixtures"
WIT = {}
for _d in ("docint_p2_3_closure", "docint_p2_3_source_validity", "docint_p2_3_common_validation"):
    WIT.update(json.loads((FIX / _d / "independent_witnesses.json").read_text(encoding="utf-8")))
W_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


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


def docx_truth(path):
    """{t{n}r{r}c{c}: text} of the physical cells the DOCX's own XML holds (a gridSpan cell keeps ONE id; a column it
    covers has none) -- independent of DOCINT."""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    out = {}
    for tn, tbl in enumerate(root.iter("{%s}tbl" % W_NS["w"]), start=1):
        for rn, tr in enumerate(tbl.findall("w:tr", W_NS), start=1):
            col = 1
            for tc in tr.findall("w:tc", W_NS):
                out["t%dr%dc%d" % (tn, rn, col)] = "".join(tc.itertext())
                span = tc.find("w:tcPr/w:gridSpan", W_NS)
                col += int(span.get("{%s}val" % W_NS["w"])) if span is not None else 1
    return out


def xlsx_truth(path, sheet):
    wb = load_workbook(path)
    out = {c.coordinate: c.value for row in wb[sheet].iter_rows() for c in row if c.value is not None}
    wb.close()
    return out


def words(x):
    return [re.sub(r"[\W_]+", "", w).casefold() for w in str(x).split() if re.sub(r"[\W_]+", "", w)]


def printed_in_order(value, texts):
    """Handwritten truth: every word of `value` appears in the concatenated printed texts, in order."""
    joined = "".join(re.sub(r"[\W_]+", "", str(t)).casefold() for t in texts)
    pos = 0
    for w in words(value):
        i = joined.find(w, pos)
        if i < 0:
            return False
        pos = i + len(w)
    return True


def st(c, f):
    return {m["unit_id"]: m["status"] for m in units.membership(c, f)}


def established(c, f):
    return E in st(c, f).values()


def inject(base, ref=None, value=None, raw=None, refs=None, fid=None):
    """A fault-injected copy of a real fact (the reviewer's construction: its own provenance payload removed)."""
    g = copy.deepcopy(base)
    g.pop("source_provenance", None)
    g["ref"].update(ref or {})
    if value is not None:
        g["value"] = value
    if raw is not None:
        g["raw_text"] = raw
    if refs is not None:
        g["refs"] = refs
    if fid:
        g["fact_id"] = fid
    return g


def gef_of(c, g):
    cc = copy.deepcopy(c)
    cc["facts"].append(g)
    ev, _ = gef.to_evidence(cc, "p23cv")
    return next(e for e in ev if e.source_record_id == g["fact_id"])


def gef_established(e):
    return any(m.startswith("logical_unit:") and m.endswith(":" + E) for m in e.provenance_chain)


def fact_at(c, cell, prefix="line."):
    at = [f for f in c["facts"] if (f.get("ref") or {}).get("cell") == cell]
    return next((f for f in at if f["key"].startswith(prefix)), at[0])


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dp, cls.sp, cls.lp = witness("native.docx"), witness("single.xlsx"), witness("lanes.xlsx")
        cls.docx, cls.single, cls.lanes = card(cls.dp), card(cls.sp), card(cls.lp)
        cls.dt = docx_truth(cls.dp)
        cls.sn, cls.ln = xlsx_truth(cls.sp, "Actual"), xlsx_truth(cls.lp, "Invoices")
        cls.d2 = next(f for f in cls.docx["facts"] if f["key"] == "line.description" and f["value"] == "CopperRotor")
        cls.b4 = fact_at(cls.single, "B4")
        cls.b5 = next(f for f in cls.lanes["facts"] if (f.get("ref") or {}).get("cell") == "B5"
                      and f["value"] == "AmberRotor")


# ── R: the reviewer's fourteen controls ──────────────────────────────────────────────────────────────────────────
class R_ReviewerControls(_Base):
    def test_r01_truth_of_the_reviewer_docx(self):
        self.assertEqual(self.dt["t1r2c2"], "CopperRotor")
        self.assertEqual(self.dt["t1r2c3"], "3")
        self.assertNotIn("t1r2c999", self.dt)
        self.assertEqual(self.d2["ref"]["cell"], "t1r2c2")

    def test_r02_valid_docx_cell_established(self):
        self.assertTrue(established(self.docx, inject(self.d2, fid="r-valid")))
        g = inject(self.d2, dict(cell="t1r2c2", source_cell="t1r2c2", column=2), fid="r-valid-consistent")
        self.assertTrue(established(self.docx, g))
        self.assertTrue(gef_established(gef_of(self.docx, g)))

    def test_r03_missing_docx_cell_withholds_ownership(self):
        for ref in (dict(cell="t1r2c999"), dict(cell="t1r2c999", source_cell="t1r2c999", column=999)):
            g = inject(self.d2, ref, fid="r-missing")
            self.assertEqual(units.membership(self.docx, g), [], ref)
            e = gef_of(self.docx, g)
            self.assertFalse(gef_established(e), e.provenance_chain)
            self.assertEqual((e.value, e.raw_text, e.locator.cell), ("CopperRotor", "CopperRotor", "t1r2c999"))

    def test_r04_wrong_existing_docx_cell_withholds_ownership(self):
        for ref in (dict(cell="t1r2c3"), dict(cell="t1r2c3", source_cell="t1r2c3", column=3)):
            g = inject(self.d2, ref, fid="r-wrong")
            self.assertNotIn(E, st(self.docx, g).values(), ref)
            self.assertFalse(gef_established(gef_of(self.docx, g)))

    def test_r05_unprinted_value_despite_supported_raw_text(self):
        self.assertFalse(any("NeverPrintedComponent" in str(v) for v in self.sn.values()))
        g = inject(self.b4, value="CopperRotor NeverPrintedComponent", fid="r-value")
        self.assertEqual(g["raw_text"], "CopperRotor")                       # the raw reading stays the original
        self.assertNotIn(E, st(self.single, g).values())
        e = gef_of(self.single, g)
        self.assertFalse(gef_established(e))
        self.assertEqual((e.value, e.raw_text), ("CopperRotor NeverPrintedComponent", "CopperRotor"))

    def test_r06_unsupported_multi_unit_value_not_bound_to_a_unit(self):
        g = inject(self.b5, value="AmberRotor NeverPrintedComponent", fid="r-multi")
        self.assertNotIn(E, st(self.lanes, g).values())
        e = gef_of(self.lanes, g)
        self.assertFalse(e.entity_id.startswith("invoice-unit:"), e.entity_id)
        self.assertEqual(e.value, "AmberRotor NeverPrintedComponent")

    def test_r07_record_status_missing_cell_and_sheet(self):
        lu = self.single["full_extraction"]["logical_units"]
        loc, _ = units._locator_of(lu, self.single)
        uid, ident = lu["units"][0]["unit_id"], self.single["identification"]
        for ref, reason in ((dict(self.b4["ref"], cell="ZZ4", source_cell="ZZ4", column=702), "SOURCE_CELL_NOT_STORED"),
                            (dict(self.b4["ref"], sheet="DOES_NOT_EXIST"), "SOURCE_SHEET_NOT_FOUND")):
            self.assertEqual(loc.missing(ref), reason)
            self.assertNotEqual(units.record_status(loc, [ref], uid, ident["sha256"], ident["name"]), E)
            rv = units.record_validation(loc, [ref], uid, ident["sha256"], ident["name"])
            self.assertEqual(rv["status"], U)
            self.assertEqual(rv["issues"][0]["reason"], reason)

    def _bound(self, mutate):
        ld = loader.load_document(str(self.lp))
        c = analysis.analyse_document(ld)
        lu = c["full_extraction"]["logical_units"]
        u = next(u for u in lu["units"] if (u.get("invoice") or {}).get("lines"))
        ln = u["invoice"]["lines"][0]
        original = copy.deepcopy(ln)
        mutate(ln)
        units.bind_card(c, ld, lu)
        c["logical_units"] = units.compact(lu)
        return c, u, ln, original

    def test_r08_bind_card_record_with_missing_sheet(self):
        c, u, ln, original = self._bound(lambda ln: ln["refs"][0].update(sheet="DOES_NOT_EXIST"))
        self.assertEqual(original["record_membership"], E)
        self.assertEqual(ln["record_membership"], U)
        self.assertIn("SOURCE_SHEET_NOT_FOUND", [i.get("reason") for i in ln["record_issues"]])
        compact = next(x for x in c["logical_units"]["units"] if x["unit_id"] == u["unit_id"])["invoice"]["lines"][0]
        self.assertEqual(compact["record_membership"], U)
        view = service.card_view(c)
        vline = next(x for x in view["logical_units"]["units"] if x["unit_id"] == u["unit_id"])["invoice"]["lines"][0]
        self.assertEqual(vline["record_membership"], U)
        self.assertEqual(units.verify_card(c), [])
        for k, f in ln["fields"].items():                                     # independent field evidence is kept
            self.assertEqual((f["value"], f["membership"]), (original["fields"][k]["value"],
                                                             original["fields"][k]["membership"]))

    def test_r09_bind_card_record_with_missing_cell(self):
        def mutate(ln):
            r = next(r for r in ln["refs"] if r.get("cell"))
            r["cell"] = "ZZ" + re.search(r"\d+", r["cell"]).group()
        c, u, ln, _ = self._bound(mutate)
        self.assertNotEqual(ln["record_membership"], E)
        self.assertEqual(units.verify_card(c), [])

    def test_r10_bounded_locator_cache(self):
        units.clear_loc_cache()
        sizes = []
        for _ in range(12):
            cc = copy.deepcopy(self.single)
            units.membership(cc, cc["facts"][0])
            sizes.append(units.loc_cache_bytes())
        self.assertEqual(sizes, [0] * 12)            # P2.4: <= 8 entries / 32 MiB -- no index outlives its operation
        self.assertFalse(hasattr(units, "_LOC_CACHE"))


# ── D: DOCX source existence and correspondence ─────────────────────────────────────────────────────────────────
class D_Docx(_Base):
    def test_d01_registry_is_the_documents_physical_cells(self):
        loc, _ = units._locator_of(self.docx["full_extraction"]["logical_units"], self.docx)
        self.assertEqual({k: v for k, v in loc.docx_cells.items()}, self.dt)
        for cell, text in self.dt.items():
            ref = dict(self.d2["ref"], cell=cell)
            self.assertIsNone(loc.missing(ref))
            self.assertEqual(loc.source_text(ref, 1, None), (text, units.CELL_EXACT))
        self.assertEqual(loc.missing(dict(self.d2["ref"], cell="t1r2c999")), "SOURCE_DOCX_CELL_NOT_FOUND")
        self.assertEqual(loc.missing(dict(self.d2["ref"], cell="t1r9c2")), "SOURCE_DOCX_ROW_NOT_FOUND")
        self.assertEqual(loc.source_text(dict(self.d2["ref"], cell="t1r2c999"), 1, None), (None, units.UNAVAILABLE))

    def test_d02_row_text_never_a_cell(self):
        """Every word of the row line is printed somewhere in the row; only the named cell's own text counts."""
        for cell, text in self.dt.items():
            if not cell.startswith("t1r2"):
                continue
            g = inject(self.d2, dict(cell=cell, source_cell=cell, column=int(cell.rpartition("c")[2])), fid="d-" + cell)
            self.assertEqual(established(self.docx, g), printed_in_order("CopperRotor", [text]), cell)

    def test_d03_merged_docx_cell(self):
        from docx import Document
        d = Document()
        d.add_paragraph("TAX INVOICE")
        d.add_paragraph("Invoice No: DM-7")
        t = d.add_table(rows=3, cols=5)
        for i, v in enumerate(["Sl", "Description", "Qty", "Rate", "Amount"]):
            t.cell(0, i).text = v
        for i, v in enumerate(["1", "BrassGear", "2", "50", "100"]):
            t.cell(1, i).text = v
        t.cell(2, 0).merge(t.cell(2, 3)).text = "Grand Total"
        t.cell(2, 4).text = "100"
        d.add_paragraph("Authorised Signatory")
        p = T / "merged.docx"
        d.save(p)
        truth = docx_truth(p)
        self.assertEqual(truth["t1r3c1"], "Grand Total")
        self.assertNotIn("t1r3c3", truth)                                     # a column the merge covers: no cell
        c = card(p)
        base = next(f for f in c["facts"] if f["ref"].get("cell") == "t1r3c1")
        self.assertTrue(established(c, inject(base, fid="m-anchor")))
        self.assertEqual(units.membership(c, inject(base, dict(cell="t1r3c3"), fid="m-covered")), [])
        desc = next(f for f in c["facts"] if f["key"] == "line.description")
        self.assertTrue(established(c, desc))

    def test_d05_native_provenance_correspondence(self):
        """P2.1 native correspondence (provenance 1.4) of a DOCX table cell: the exact physical cell, printing the
        reading -- a missing / wrong cell is never ESTABLISHED, the natural cells all are."""
        from backend.docint import provenance, tables as tbl
        doc = loader.load_document(str(self.dp))
        c = copy.deepcopy(self.docx)
        for fid, ref in (("p-missing", dict(cell="t1r2c999")), ("p-wrong", dict(cell="t1r2c3")),
                         ("p-row", dict(cell="t1r9c2"))):
            c["facts"].append(inject(self.d2, ref, fid=fid))
        provenance.annotate_card(doc, c, tbl.extract_tables(doc))
        corr = {f["fact_id"]: f["source_provenance"]["correspondence"] for f in c["facts"]}
        for fid in ("p-missing", "p-wrong", "p-row"):
            self.assertEqual(corr[fid]["status"], "UNRESOLVED", fid)
            self.assertEqual(corr[fid]["cells"], [])
        self.assertEqual(corr["p-wrong"]["basis"], "DOCX_CELL_DOES_NOT_PRINT_READING")
        self.assertEqual(corr["p-missing"]["basis"], "DOCX_CELL_NOT_FOUND")
        for f in self.docx["facts"]:                                         # every natural cell reading stays exact
            if f["source_provenance"]["locator_kind"] == "DOCX_TABLE_CELL":
                self.assertEqual(f["source_provenance"]["correspondence"]["status"], "ESTABLISHED", f["fact_id"])
                self.assertTrue(printed_in_order(f["raw_text"], [self.dt[f["ref"]["cell"]]]))
        e = gef_of(c, next(f for f in c["facts"] if f["fact_id"] == "p-wrong"))
        self.assertIn("correspondence:UNRESOLVED", e.provenance_chain)

    def test_d04_registry_unavailable_abstains(self):
        lu = self.docx["full_extraction"]["logical_units"]
        loc = units.Locator.from_card(lu)                                     # no canonical tables attached
        self.assertEqual(loc.missing(self.d2["ref"]), "SOURCE_REGISTRY_UNAVAILABLE")


# ── V: extracted-value support ──────────────────────────────────────────────────────────────────────────────────
class V_ValueSupport(_Base):
    def vs(self, value, raw, texts):
        return units.value_support(dict(value=value, raw_text=raw), texts)

    def test_v01_supported_normalizations(self):
        self.assertEqual(self.vs("CopperRotor", "CopperRotor", ["CopperRotor"])[:2], (E, []))
        self.assertEqual(self.vs("copperrotor", "CopperRotor", [" CopperRotor "])[:2], (E, []))     # case / spaces
        self.assertEqual(self.vs("123456.50", "1,23,456.50", ["1,23,456.50"])[0], E)               # separators
        self.assertEqual(self.vs("339", "Rs. 339", ["Rs. 339"])[0], E)                              # currency marker
        self.assertEqual(self.vs("339.00", "339", ["339"]), (E, [], "NUMERIC_REPRESENTATION"))
        self.assertEqual(self.vs("", "", [""])[:2], (E, []))

    def test_v02_unsupported_transformations(self):
        for value, raw, text in (("CopperRotor NeverPrinted", "CopperRotor", "CopperRotor"),   # added constituent
                                 ("3390", "339", "339"),                                        # magnitude changed
                                 ("DX-102", "DX-101", "DX-101"),                                # identifier changed
                                 ("0", "", ""),                                                 # missing -> zero
                                 ("3 Nos", "3", "3"),                                           # assumed unit
                                 ("CopperRotor Gear", "CopperRotor", "CopperRotor")):           # joined word
            s, codes, _ = self.vs(value, raw, [text])
            self.assertEqual(s, U, value)
            self.assertIn("VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES", codes, value)

    def test_v03_raw_reading_must_be_printed(self):
        s, codes, _ = self.vs("CopperRotor", "CopperRotor X9", ["CopperRotor"])
        self.assertEqual((s, codes), (U, ["RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES"]))
        self.assertEqual(self.vs("x", "y", [None])[1], ["CONSTITUENT_SOURCE_TEXT_UNAVAILABLE"])

    def test_v04_fact_level_issue_named_and_evidence_kept(self):
        g = inject(self.b4, value="CopperRotor NeverPrintedComponent", fid="v-issue")
        mem = units.membership(self.single, g)
        self.assertEqual([m["status"] for m in mem], [U])
        self.assertIn("VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES", [i["issue"] for i in mem[0]["constituent_issues"]])
        self.assertEqual(mem[0]["source_status"], E)                         # the locator's own placement stays visible
        self.assertEqual(g["ref"]["cell"], "B4")


# ── K: composite-record binding ─────────────────────────────────────────────────────────────────────────────────
class K_Records(_Base):
    def ctx(self, c):
        lu = c["full_extraction"]["logical_units"]
        loc, _ = units._locator_of(lu, c)
        facts = {f["fact_id"]: f for f in c["facts"]}
        fu = lambda fid: {m["unit_id"]: m["status"] for m in units.membership(c, facts.get(fid) or {})}
        return lu, loc, facts, fu

    def lane_line(self, c, ident):
        u = next(u for u in c["full_extraction"]["logical_units"]["units"]
                 if ident in [i["value"] for i in u["identifiers"]])
        return u, u["invoice"]["lines"][0]

    def rv(self, c, u, refs, fields):
        lu, loc, facts, fu = self.ctx(c)
        i = c["identification"]
        return units.record_validation(loc, refs, u["unit_id"], i["sha256"], i["name"], fields, fu, facts)

    def test_k01_valid_records_stay_established(self):
        for ident, cols in (("WA-313", "ABCDE"), ("WB-719", "HIJKL")):
            u, ln = self.lane_line(self.lanes, ident)
            self.assertEqual([r["cell"] for r in ln["refs"]], [x + "5" for x in cols])
            self.assertTrue(all(r["cell"] in self.ln for r in ln["refs"]))    # every constituent printed (openpyxl)
            self.assertEqual(ln["record_membership"], E)
            self.assertNotIn("record_issues", ln)
            self.assertEqual(self.rv(self.lanes, u, ln["refs"], ln["fields"])["status"], E)

    def test_k02_each_constituent_failure_is_unresolved(self):
        u, ln = self.lane_line(self.lanes, "WA-313")
        cases = {"missing_sheet": dict(sheet="DOES_NOT_EXIST"), "missing_cell": dict(cell="ZZ5"),
                 "other_version": dict(source_hash="e" * 64), "other_document": dict(document="other.xlsx"),
                 "other_lane": dict(cell="I5")}
        for name, mut in cases.items():
            refs = copy.deepcopy(ln["refs"])
            refs[1].update(mut)
            r = self.rv(self.lanes, u, refs, ln["fields"])
            self.assertEqual(r["status"], U, name)
            self.assertTrue(r["issues"], name)

    def test_k03_empty_or_fabricated_reference_collections(self):
        u, ln = self.lane_line(self.lanes, "WA-313")
        self.assertEqual(self.rv(self.lanes, u, [], ln["fields"])["status"], U)
        self.assertEqual(self.rv(self.lanes, u, [dict(page=9, line=99)], ln["fields"])["status"], U)
        one = [r for r in ln["refs"] if r["cell"] == "B5"]                     # one valid constituent is not the record
        self.assertEqual(self.rv(self.lanes, u, one, ln["fields"])["status"], U)

    def test_k04_field_evidence_gates_the_record(self):
        u, ln = self.lane_line(self.lanes, "WA-313")
        fields = copy.deepcopy(ln["fields"])
        fields["description"]["fact_id"] = "no-such-fact"
        self.assertEqual(self.rv(self.lanes, u, ln["refs"], fields)["issues"][0]["issue"], "FIELD_FACT_NOT_FOUND")
        other_u, other = self.lane_line(self.lanes, "WB-719")
        fields = dict(copy.deepcopy(ln["fields"]), description=copy.deepcopy(other["fields"]["description"]))
        issues = {i["issue"] for i in self.rv(self.lanes, u, ln["refs"], fields)["issues"]}
        self.assertTrue({"FIELD_SOURCE_NOT_A_RECORD_CONSTITUENT", "FIELD_NOT_IN_UNIT"} <= issues, issues)

    def test_k05_record_status_without_fields_is_never_ownership(self):
        u, ln = self.lane_line(self.lanes, "WA-313")
        lu, loc, _, _ = self.ctx(self.lanes)
        i = self.lanes["identification"]
        self.assertEqual(units.record_status(loc, ln["refs"], u["unit_id"], i["sha256"], i["name"]), C)

    def test_k06_verify_card_rechecks_forged_record(self):
        c = copy.deepcopy(self.lanes)
        lu = c["full_extraction"]["logical_units"]
        u = next(u for u in lu["units"] if "WA-313" in [i["value"] for i in u["identifiers"]])
        u["invoice"]["lines"][0]["refs"][0]["sheet"] = "DOES_NOT_EXIST"      # stored claim left ESTABLISHED (forged)
        units.clear_loc_cache()
        bad = units.verify_card(c)
        self.assertTrue(any(b.get("record") == "line:1" and b["actual"] == U for b in bad), bad)

    def test_k07_single_unit_docx_record(self):
        lu = self.docx["full_extraction"]["logical_units"]
        u = lu["units"][0]
        line = [f for f in self.docx["facts"] if f["key"].startswith("line.") and f["ref"].get("cell", "").startswith("t1r2")]
        fields = {f["key"]: dict(fact_id=f["fact_id"]) for f in line}
        refs = [dict(page=1, cell=f["ref"]["cell"]) for f in line]
        self.assertEqual(self.rv(self.docx, u, refs, fields)["status"], E)
        refs[0]["cell"] = "t1r2c999"
        self.assertEqual(self.rv(self.docx, u, refs, fields)["status"], U)


# ── P: PDF / CSV table cells ────────────────────────────────────────────────────────────────────────────────────
class _Tables(_Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pdf_lines = ["TAX INVOICE", "Invoice No: P-101", "Sl | Description | Qty | Rate | Amount",
                         "1 | CopperRotor | 3 | 113 | 339", "Grand Total 339", "Authorised Signatory"]
        cls.pdf = card(write_pdf(T / "plain.pdf", [cls.pdf_lines]))
        cls.csv_rows = [["TAX INVOICE"], ["Invoice No: C-55"], ["Sl", "Description", "Qty", "Rate", "Amount"],
                        ["1", "SilverPin", "4", "25", "100"], ["Grand Total", "", "", "", "100"], ["Authorised Signatory"]]
        cls.csv = card(write_csv(T / "inv.csv", cls.csv_rows))



class P_TableCells(_Tables):
    def test_p01_pdf_named_cell_is_its_own_text(self):
        f = next(f for f in self.pdf["facts"] if f["key"] == "line.description")
        self.assertEqual((f["value"], f["ref"]["cell"], f["ref"]["line"]), ("CopperRotor", "p1t1r2c2", 4))
        self.assertTrue(established(self.pdf, f))
        # the row line prints CopperRotor, but the named quantity cell prints only '3' (this suite's own text)
        self.assertIn("CopperRotor", self.pdf_lines[3])
        g = inject(f, dict(cell="p1t1r2c3"), fid="p-wrong")
        self.assertNotIn(E, st(self.pdf, g).values())
        self.assertEqual(units.membership(self.pdf, inject(f, dict(cell="p1t1r2c99"), fid="p-missing")), [])

    def test_p02_csv_cells(self):
        f = next(f for f in self.csv["facts"] if f["key"] == "line.description")
        self.assertEqual((f["value"], f["ref"]["cell"]), ("SilverPin", "B4"))
        self.assertTrue(established(self.csv, f))
        self.assertNotIn(E, st(self.csv, inject(f, dict(cell="C4"), fid="c-wrong")).values())
        self.assertEqual(units.membership(self.csv, inject(f, dict(cell="ZZ4"), fid="c-missing")), [])
        self.assertNotIn(E, st(self.csv, inject(f, value="SilverPin NeverPrinted", fid="c-value")).values())


# ── M: the bounded common-invariant matrix ──────────────────────────────────────────────────────────────────────
class M_Matrix(_Tables):
    def test_m01_matrix(self):
        """Representative combinations covering every gateway stage and every attribution return path. Expected
        ESTABLISHED exactly when, by the SOURCE truth written above: the identity is this document's, every named cell
        exists, the raw reading and the complete value are printed by exactly the named cells (or the value is the
        raw number in another representation), and every cell lies in one unit (lanes: columns A-E vs H-L)."""
        pdf_truth = {"p1t1r2c%d" % (i + 1): v for i, v in enumerate(["1", "CopperRotor", "3", "113", "339"])}
        csv_truth = {"%s4" % "ABCDE"[i]: v for i, v in enumerate(self.csv_rows[3])}
        fmts = {
            "docx": (self.docx, self.d2, self.dt, "t1r2c3", "t1r2c999", None),
            "xlsx": (self.single, self.b4, {k: str(v) for k, v in self.sn.items()}, "C4", "ZZ4", None),
            "xlsx_multi": (self.lanes, self.b5, {k: str(v) for k, v in self.ln.items()}, "C5", "ZZ5", "I5"),
            "csv": (self.csv, next(f for f in self.csv["facts"] if f["key"] == "line.description"), csv_truth, "C4",
                    "ZZ4", None),
            "pdf": (self.pdf, next(f for f in self.pdf["facts"] if f["key"] == "line.description"), pdf_truth,
                    "p1t1r2c3", "p1t1r2c99", None)}
        n = 0
        for fmt, (c, base, truth, other, absent, cross) in fmts.items():
            own = base["ref"]["cell"]
            bv = str(base["value"])
            variants = [
                ("exists", "exact", "single", {}, bv, bv, []),
                ("exists", "normalized", "single", {}, bv.lower(), bv, []),
                ("absent", "exact", "single", dict(cell=absent), bv, bv, []),
                ("wrong_identity", "exact", "single", dict(source_hash="f" * 64), bv, bv, []),
                ("wrong_cell", "exact", "single", dict(cell=other), bv, bv, []),
                ("exists", "raw_masking", "single", {}, bv + " NeverPrintedComponent", bv, []),
                ("exists", "unsupported", "single", {}, "NeverPrintedComponent", "NeverPrintedComponent", []),
                ("exists", "exact", "composite", {}, bv + " " + truth[other], bv + " " + truth[other], [other]),
                ("exists", "raw_masking", "composite", {}, bv + " " + truth[other] + " Qux", bv + " " + truth[other],
                 [other]),
                ("absent", "exact", "composite", {}, bv + " " + truth[other], bv + " " + truth[other], [absent])]
            if cross:
                variants.append(("exists", "exact", "conflicting", {}, bv + " " + truth[cross], bv + " " + truth[cross],
                                 [cross]))
            for exist, val, kind, ref, value, raw, extra in variants:
                g = inject(base, dict(ref, source_cell=ref.get("cell", own)) if ref else None, value=value, raw=raw,
                           refs=[dict(base["ref"], cell=x, source_cell=x) for x in extra], fid="mx%d" % n)
                cells = [ref.get("cell", own)] + extra
                texts = [truth.get(x) for x in cells]
                ok_id = "source_hash" not in ref
                exists = all(t is not None for t in texts)
                printed = exists and printed_in_order(raw, texts) and printed_in_order(value, texts)
                lanes = {("A" <= x[0] <= "E") for x in cells} if fmt == "xlsx_multi" else {True}
                expect = ok_id and exists and printed and len(lanes) == 1
                got = st(c, g)
                self.assertEqual(E in got.values(), expect, (fmt, exist, val, kind, got))
                e = gef_of(c, g)
                self.assertEqual(gef_established(e), expect, (fmt, exist, val, kind, e.provenance_chain))
                self.assertEqual(e.entity_id.startswith("invoice-unit:"), expect and fmt == "xlsx_multi")
                self.assertEqual((e.value, e.raw_text), (value, raw))        # the original reading always survives
                if not exists and ref.get("cell") == absent:
                    self.assertEqual(units.membership(c, g), [])
                n += 1
        self.assertEqual(n, 5 * 10 + 1)

    def test_m02_unresolved_membership_control(self):
        """B1 crossing.xlsx: a composite crossing two invoices stays UNRESOLVED (competing), its value kept."""
        c = card(witness("crossing.xlsx"))
        f = next(f for f in c["facts"] if f["key"] == "line.description" and "TAX INVOICE" in str(f["value"]))
        got = st(c, f)
        self.assertTrue(got and E not in got.values(), got)
        self.assertEqual(units.verify_card(c), [])


# ── H: consumers ────────────────────────────────────────────────────────────────────────────────────────────────
class H_Consumers(_Base):
    def test_h01_http_store_gef_reader_chat(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from backend.docint import chat
        from components.document_analysis import build_view
        up, store = T / "uploads", T / "store_http"
        (up / "p23cv").mkdir(parents=True, exist_ok=True)
        for p in (self.dp, self.lp):
            (up / "p23cv" / p.name).write_bytes(p.read_bytes())
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(store), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                TestClient(app) as client:
            client.get("/docint/p23cv")                                       # persist the genuine cards
            path = Path(service.store_path("p23cv"))
            stored = json.loads(path.read_text(encoding="utf-8"))
            # forge the three blocker shapes INTO the persisted cards (the stored card is reused: same dependency)
            dc = stored["documents"]["native.docx"]["card"]
            d2 = next(f for f in dc["facts"] if f["key"] == "line.description" and f["value"] == "CopperRotor")
            dc["facts"] += [inject(d2, dict(cell="t1r2c999", source_cell="t1r2c999", column=999), fid="h-missing"),
                            inject(d2, dict(cell="t1r2c3", source_cell="t1r2c3", column=3), fid="h-wrong")]
            lc = stored["documents"]["lanes.xlsx"]["card"]
            b5 = next(f for f in lc["facts"] if f["ref"].get("cell") == "B5" and f["value"] == "AmberRotor")
            lc["facts"].append(inject(b5, value="AmberRotor NeverPrintedComponent", fid="h-value"))
            ld = loader.load_document(str(up / "p23cv" / "lanes.xlsx"))
            lu = lc["full_extraction"]["logical_units"]
            u = next(u for u in lu["units"] if "WA-313" in [i["value"] for i in u["identifiers"]])
            u["invoice"]["lines"][0]["refs"][0]["sheet"] = "DOES_NOT_EXIST"
            units.bind_card(lc, ld, lu)                                        # the actual binding caller
            lc["logical_units"] = units.compact(lu)
            path.write_text(json.dumps(stored), encoding="utf-8")
            full_d = client.get("/docint/p23cv/document", params={"name": "native.docx"}).json()
            full_l = client.get("/docint/p23cv/document", params={"name": "lanes.xlsx"}).json()
            bulk = client.get("/docint/p23cv").json()
            compact = client.get("/docint/p23cv", params={"persist": False}).json()
            self.assertEqual(provider.call_count, 0)
        self.assertEqual(sorted(bulk["stats"]["reused"]), ["lanes.xlsx", "native.docx"])
        for resp in (full_d, full_l, bulk, compact):
            for ef in resp["evidence_facts"]:
                if ef["source_record_id"] in ("h-missing", "h-wrong", "h-value"):
                    self.assertFalse(any(m.startswith("logical_unit:") and m.endswith(":" + E)
                                         for m in ef["provenance_chain"]), ef)
                    self.assertFalse(ef["entity_id"].startswith("invoice-unit:"))
                if ef["source_record_id"] == d2["fact_id"]:
                    self.assertTrue(any(m.endswith(":" + E) for m in ef["provenance_chain"] if m.startswith("logical")))
        hv = [ef for r in (full_l, bulk) for ef in r["evidence_facts"] if ef["source_record_id"] == "h-value"]
        self.assertTrue(hv and all(ef["value"] == "AmberRotor NeverPrintedComponent" and ef["raw_text"] == "AmberRotor"
                                   for ef in hv))
        for view in (full_l, next(c for c in bulk["cards"] if c["identification"]["name"] == "lanes.xlsx"),
                     next(c for c in compact["cards"] if c["identification"]["name"] == "lanes.xlsx")):
            ln = next(x for x in view["logical_units"]["units"] if x["unit_id"] == u["unit_id"])["invoice"]["lines"][0]
            self.assertEqual(ln["record_membership"], U)
        self.assertEqual(units.verify_card(full_l), [])
        self.assertEqual(units.verify_card(full_d), [])
        for f in (x for x in full_d["facts"] if x["fact_id"] in ("h-missing", "h-wrong")):
            self.assertNotIn(E, st(full_d, f).values())
        self.assertIn("CopperRotor", json.dumps(build_view(full_d)))
        self.assertIn("AmberRotor NeverPrintedComponent", [f["value"] for f in full_l["facts"]])   # evidence kept
        self.assertIn("WA-313", json.dumps(build_view(full_l)))           # the reader renders the served card
        chat.render_summary(dict(cards=[full_d, full_l], classification_counts={}))


if __name__ == "__main__":
    groups = {"R": R_ReviewerControls, "D": D_Docx, "V": V_ValueSupport, "K": K_Records, "P": P_TableCells,
              "M": M_Matrix, "H": H_Consumers}
    picked = [a for a in sys.argv[1:] if a in groups] or list(groups)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(groups[g]) for g in picked)
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
