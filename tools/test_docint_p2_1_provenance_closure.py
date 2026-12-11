"""DOCINT-P2.1 targeted provenance closure (rules 1.22), offline, bounded.

The two independently demonstrated defects, each on workbooks whose worksheet XML is WRITTEN BY HAND (so the native
source state under test is known exactly and re-read from the package itself, never assumed from a library writer):

 P21-B1  a bracket alone is never an external workbook: `=SUM(Table1[Amount])` over the workbook's own Table1 is a LOCAL
         structured reference. Reference classes A-J: structured / current-row / nested-bracket structured, internal
         and quoted internal worksheets, a path-qualified and an indexed external workbook (with and without its
         externalLink part), local + external mixed, brackets inside a string literal, a dynamic target -- formula text,
         stored-result state and NOT_EVALUATED kept, nothing evaluated, no external file opened.
 P21-B2  a physically stored empty STRING (`<c t="inlineStr"><is><t></t></is></c>`, an empty shared string) is a
         native cell (EMPTY_TEXT), distinct from a missing cell, a stored blank, zero, text, the formula states and a
         merge-covered coordinate; `<c t="inlineStr"/>` (no value element) is BLANK_OR_EMPTY_TEXT_UNRESOLVED.
 SPARSE  widely separated stored cells: one registry record per stored <c> (+ merge-covered), never the gaps.

Plus the exact independent fixtures (when the external review package is present), the card / compact / persisted /
full + bulk HTTP / GEF / chat / reader consumers, the cache lifecycle and the unchanged P1 restrictions. No provider,
no network.
"""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "frontend"))
os.environ.setdefault("DOCINT_DIR", tempfile.mkdtemp(prefix="docint_p21c_"))
import backend.env_loader as _env  # noqa: E402
_env.load_project_env = lambda *a, **k: None   # .env (override=True) would point UPLOAD_DIR back at real storage
from backend.docint import analysis, chat, gef, invoice, loader, provenance, schemas, service, tables  # noqa: E402

T = Path(tempfile.mkdtemp(prefix="docint_p21c_"))
REVIEW = Path("D:/ClaimBrain_review/docint_p2_1_independent_acceptance_20261205/fixtures")
NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" ' \
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CT = "application/vnd.openxmlformats-officedocument.spreadsheetml"


def package(name, sheets, shared=(), table=None, external=False, names=()):
    """A hand-written .xlsx. sheets: [(title, sheetData inner XML, mergeCells refs)]; shared: shared strings; table:
    (sheet no, displayName, ref, [column names]); external: one externalLink part ([1] = Book.xlsx); names: defined
    names [(name, formula)]."""
    p = T / name
    o = ['<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
         '<Default Extension="xml" ContentType="application/xml"/>',
         '<Override PartName="/xl/workbook.xml" ContentType="%s.sheet.main+xml"/>' % CT]
    wrels, sheets_xml, parts = [], [], {}
    for i, (title, data, merges) in enumerate(sheets, start=1):
        o.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="%s.worksheet+xml"/>' % (i, CT))
        wrels.append('<Relationship Id="rId%d" Type="%s/worksheet" Target="worksheets/sheet%d.xml"/>' % (i, REL, i))
        sheets_xml.append('<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (title, i, i))
        mc = ('<mergeCells count="%d">%s</mergeCells>' % (len(merges), "".join('<mergeCell ref="%s"/>' % m for m in merges))
              if merges else "")
        tp = '<tableParts count="1"><tablePart r:id="rT1"/></tableParts>' if table and table[0] == i else ""
        parts["xl/worksheets/sheet%d.xml" % i] = '<worksheet %s><sheetData>%s</sheetData>%s%s</worksheet>' % (NS, data, mc, tp)
        if tp:
            parts["xl/worksheets/_rels/sheet%d.xml.rels" % i] = (
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rT1" Type="%s/table" Target="../tables/table1.xml"/></Relationships>' % REL)
    n = len(sheets)
    if shared:
        n += 1
        o.append('<Override PartName="/xl/sharedStrings.xml" ContentType="%s.sharedStrings+xml"/>' % CT)
        wrels.append('<Relationship Id="rId%d" Type="%s/sharedStrings" Target="sharedStrings.xml"/>' % (n, REL))
        parts["xl/sharedStrings.xml"] = '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="%d" ' \
            'uniqueCount="%d">%s</sst>' % (len(shared), len(shared), "".join("<si><t>%s</t></si>" % s for s in shared))
    if table:
        _, disp, ref, cols = table
        o.append('<Override PartName="/xl/tables/table1.xml" ContentType="%s.table+xml"/>' % CT)
        parts["xl/tables/table1.xml"] = (
            '<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="1" name="%s" displayName="%s" '
            'ref="%s"><autoFilter ref="%s"/><tableColumns count="%d">%s</tableColumns></table>' % (
                disp, disp, ref, ref, len(cols), "".join('<tableColumn id="%d" name="%s"/>' % (k, c)
                                                          for k, c in enumerate(cols, start=1))))
    ext = ""
    if external:
        n += 1
        o.append('<Override PartName="/xl/externalLinks/externalLink1.xml" ContentType="%s.externalLink+xml"/>' % CT)
        wrels.append('<Relationship Id="rId%d" Type="%s/externalLink" Target="externalLinks/externalLink1.xml"/>' % (n, REL))
        parts["xl/externalLinks/externalLink1.xml"] = (
            '<externalLink xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="%s">'
            '<externalBook r:id="rId1"><sheetNames><sheetName val="Sheet1"/></sheetNames></externalBook></externalLink>' % REL)
        parts["xl/externalLinks/_rels/externalLink1.xml.rels"] = (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="%s/externalLinkPath" Target="Book.xlsx" TargetMode="External"/>'
            '</Relationships>' % REL)
        ext = '<externalReferences><externalReference r:id="rId%d"/></externalReferences>' % n
    dn = ('<definedNames>%s</definedNames>' % "".join('<definedName name="%s">%s</definedName>' % x for x in names)
          if names else "")
    parts["[Content_Types].xml"] = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">%s</Types>' % "".join(o)
    parts["_rels/.rels"] = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                            '<Relationship Id="rId1" Type="%s/officeDocument" Target="xl/workbook.xml"/></Relationships>' % REL)
    parts["xl/workbook.xml"] = '<workbook %s><sheets>%s</sheets>%s%s</workbook>' % (NS, "".join(sheets_xml), ext, dn)
    parts["xl/_rels/workbook.xml.rels"] = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                           '%s</Relationships>' % "".join(wrels))
    with zipfile.ZipFile(p, "w") as z:
        for k, v in parts.items():
            z.writestr(k, v)
    return p


def xml_of(p, sheet=1):
    return zipfile.ZipFile(p).read("xl/worksheets/sheet%d.xml" % sheet).decode()


def cell(ref, inner="", t=None):
    return '<c r="%s"%s>%s</c>' % (ref, ' t="%s"' % t if t else "", inner) if inner else \
        '<c r="%s"%s/>' % (ref, ' t="%s"' % t if t else "")


def s(ref, text):
    return cell(ref, "<is><t>%s</t></is>" % text, "inlineStr")


def row(r, *cells):
    return '<row r="%d">%s</row>' % (r, "".join(cells))


def load(p):
    return loader.load_document(str(p), ocr_reader=lambda _: None)


def registry(p):
    d = load(p)
    reg, idx = provenance.native_cells(d)
    by = {r["address"]: r for r in reg.values()}
    return d, reg, by


def stored_refs(p, sheet=1):
    import re
    return set(re.findall(r'<c r="([A-Z]+\d+)"', xml_of(p, sheet)))


class Closure(unittest.TestCase):
    # ── P21-B1: formula reference classes ──────────────────────────────────────────────────────────────────────
    @classmethod
    def setUpClass(cls):
        f = lambda ref, formula, v=None: cell(ref, "<f>%s</f>%s" % (formula, "" if v is None else "<v>%s</v>" % v))
        data = "".join([
            row(1, s("A1", "Description"), s("B1", "Qty"), s("C1", "Rate"), s("D1", "Amount"), s("F1", "Kind")),
            row(2, s("A2", "Pump"), cell("B2", "<v>2</v>"), cell("C2", "<v>50</v>"),
                f("D2", "[@Qty]*[@Rate]", 100), s("F2", "B")),
            row(3, s("A3", "Motor"), cell("B3", "<v>1</v>"), cell("C3", "<v>30</v>"),
                f("D3", "Table1[[#This Row],[Qty]]*Table1[[#This Row],[Rate]]", 30), s("F3", "C")),
            row(5, s("A5", "A"), f("B5", "SUM(Table1[Amount])", 130)),
            row(6, s("A6", "D"), f("B6", "Sheet2!B5", 7)),
            row(7, s("A7", "E"), f("B7", "'My Sheet'!$B$5+A1:B2", 9)),
            row(8, s("A8", "F"), f("B8", "'C:\\data\\[Book.xlsx]Sheet1'!A1")),
            row(9, s("A9", "G"), f("B9", "[1]Sheet1!A1", 5)),
            row(10, s("A10", "H"), f("B10", "SUM(Table1[Amount])+[1]Sheet1!A1", 135)),
            row(11, s("A11", "I"), cell("B11", '<f>"[Book.xlsx]Sheet1!A1"&amp;A2</f><v>x</v>', "str")),
            row(12, s("A12", "J"), f("B12", 'INDIRECT("B"&amp;B2)', 2)),
            row(13, s("A13", "G2"), f("B13", "[2]Sheet1!A1")),
            row(14, s("A14", "N"), f("B14", "TaxRate*B2", 1)),
            row(15, s("A15", "U"), f("B15", "NotAName+1")),
            row(16, s("A16", "Z"), f("B16", "1+2", 3)),
        ])
        cls.formulas = package("formula_refs.xlsx",
                               [("Items", data, []), ("Sheet2", row(5, cell("B5", "<v>7</v>")), []),
                                ("My Sheet", row(5, cell("B5", "<v>4</v>")), [])],
                               table=(1, "Table1", "A1:D3", ["Description", "Qty", "Rate", "Amount"]), external=True,
                               names=[("TaxRate", "Sheet2!$B$5")])
        cls.d, cls.reg, cls.by = registry(cls.formulas)

    def fr(self, ref):
        rec = self.by["Items!" + ref]
        self.assertEqual(rec["formula"]["interpretation"], "NOT_EVALUATED")
        self.assertIn("<c r=\"%s\"" % ref, xml_of(self.formulas))              # physically stored formula cell
        return rec["formula"]

    def test_a_local_structured_reference(self):
        f = self.fr("B5")
        self.assertEqual(f["formula"], "=SUM(Table1[Amount])")                   # exact original text
        self.assertIs(f["external_reference"], False)
        self.assertEqual((f["reference_status"], f["reference_classes"]), ("LOCAL", ["LOCAL_STRUCTURED_TABLE"]))
        self.assertEqual(f["references"][0]["table"], "Table1")
        self.assertEqual((f["stored_result"], f["cached_value"]), ("STORED", 130))   # file's stored result, not computed

    def test_b_current_row_structured_reference(self):
        f = self.fr("D2")
        self.assertEqual(f["formula"], "=[@Qty]*[@Rate]")
        self.assertIs(f["external_reference"], False)
        self.assertEqual([r["text"] for r in f["references"]], ["[@Qty]", "[@Rate]"])
        self.assertTrue(all(r["reference_class"] == "LOCAL_STRUCTURED_TABLE" and r["table"] == "Table1"
                            and r["implicit_table"] for r in f["references"]))

    def test_b2_current_row_outside_any_table_unresolved(self):
        r = loader.formula_references("=[@Qty]*2", dict(sheets={"items"}, tables={"table1"}, names=set(),
                                                         external_links=0), None)
        self.assertEqual((r["reference_status"], r["external_reference"]), ("UNRESOLVED", None))

    def test_c_nested_bracket_structured_reference(self):
        f = self.fr("D3")
        self.assertIs(f["external_reference"], False)
        self.assertEqual([r["text"] for r in f["references"]],
                         ["Table1[[#This Row],[Qty]]", "Table1[[#This Row],[Rate]]"])

    def test_d_e_internal_worksheets(self):
        f = self.fr("B6")
        self.assertEqual((f["reference_status"], f["reference_classes"], f["external_reference"]),
                         ("LOCAL", ["INTERNAL_WORKSHEET"], False))
        f = self.fr("B7")
        self.assertEqual(f["formula"], "='My Sheet'!$B$5+A1:B2")
        self.assertEqual(f["reference_classes"], ["INTERNAL_WORKSHEET", "LOCAL_RANGE"])
        self.assertIs(f["external_reference"], False)

    def test_f_path_qualified_external_workbook(self):
        f = self.fr("B8")
        self.assertEqual(f["formula"], "='C:\\data\\[Book.xlsx]Sheet1'!A1")
        self.assertEqual((f["reference_status"], f["external_reference"]), ("EXTERNAL", True))
        self.assertEqual((f["stored_result"], f["cached_value_available"]), ("NOT_STORED", False))

    def test_g_indexed_external_workbook(self):
        f = self.fr("B9")
        self.assertEqual((f["reference_status"], f["external_reference"]), ("EXTERNAL", True))
        self.assertEqual((f["references"][0]["external_link_index"], f["references"][0]["external_link_part"]), (1, "PRESENT"))
        self.assertIn("xl/externalLinks/externalLink1.xml", zipfile.ZipFile(self.formulas).namelist())
        f = self.fr("B13")                                                          # [2]: no such part in the package
        self.assertEqual((f["external_reference"], f["references"][0]["external_link_part"]), (True, "NOT_IN_PACKAGE"))

    def test_h_mixed_local_and_external(self):
        f = self.fr("B10")
        self.assertEqual(f["reference_status"], "MIXED_LOCAL_AND_EXTERNAL")
        self.assertEqual(f["reference_classes"], ["EXTERNAL_WORKBOOK", "LOCAL_STRUCTURED_TABLE"])
        self.assertIs(f["external_reference"], True)

    def test_i_brackets_only_inside_string_literal(self):
        f = self.fr("B11")
        self.assertEqual(f["formula"], '="[Book.xlsx]Sheet1!A1"&A2')
        self.assertEqual((f["reference_status"], f["reference_classes"], f["external_reference"]),
                         ("LOCAL", ["LOCAL_CELL"], False))

    def test_j_dynamic_reference_unresolved(self):
        f = self.fr("B12")
        self.assertEqual(f["reference_status"], "UNRESOLVED")
        self.assertIn("DYNAMIC_REFERENCE", f["reference_classes"])
        self.assertIsNone(f["external_reference"])                                 # neither confirmed internal nor external

    def test_defined_unknown_and_no_reference(self):
        self.assertEqual(self.fr("B14")["reference_classes"], ["LOCAL_CELL", "LOCAL_DEFINED_NAME"])
        f = self.fr("B15")
        self.assertEqual((f["reference_status"], f["external_reference"]), ("UNRESOLVED", None))
        self.assertEqual(self.fr("B16")["reference_status"], "NO_REFERENCES")

    def test_nothing_evaluated_or_opened(self):
        opened = []
        hook_on = [True]

        def hook(event, args):
            if hook_on[0] and event == "open" and args and "Book.xlsx" in str(args[0]):
                opened.append(args[0])
        sys.addaudithook(hook)
        try:
            d = load(self.formulas)
        finally:
            hook_on[0] = False
        self.assertEqual(opened, [])                                              # no external workbook opened
        g = next(g for g in d["grids"] if g["sheet"] == "Items")
        self.assertEqual(g["formula_cells"]["B8"]["cached_value"], None)            # no value computed for it
        self.assertNotIn("B8", [ref for r in g["rows"] for ref, v in r if v is not None])

    def test_exact_independent_structured_fixture(self):
        p = REVIEW / "structured.xlsx"
        if not p.exists():
            self.skipTest("independent review fixture not present")
        self.assertIn('<c r="B3"><f>SUM(Table1[Amount])</f><v></v></c>', xml_of(p))
        f = registry(p)[2]["Items!B3"]["formula"]
        self.assertEqual((f["formula"], f["external_reference"], f["reference_classes"], f["stored_result"],
                          f["cached_value"], f["interpretation"]),
                         ("=SUM(Table1[Amount])", False, ["LOCAL_STRUCTURED_TABLE"], "NOT_STORED", None, "NOT_EVALUATED"))

    # ── P21-B2: native cell states ─────────────────────────────────────────────────────────────────────────────
    def states(self):
        data = "".join([
            row(1, s("A1", "Kind"), s("B1", "Value")),
            row(2, s("A2", "blank"), cell("B2")),
            row(3, s("A3", "empty inline"), cell("B3", "<is><t></t></is>", "inlineStr")),
            row(4, s("A4", "empty shared"), cell("B4", "<v>0</v>", "s")),
            row(5, s("A5", "zero"), cell("B5", "<v>0</v>")),
            row(6, s("A6", "text"), s("B6", "Pump")),
            row(7, s("A7", "formula no result"), cell("B7", "<f>1+1</f>")),
            row(8, s("A8", "formula empty"), cell("B8", '<f>""</f><v></v>', "str")),
            row(9, s("A9", "formula zero"), cell("B9", "<f>1-1</f><v>0</v>")),
            row(10, s("A10", "formula error"), cell("B10", "<f>1/0</f><v>#DIV/0!</v>", "e")),
            row(11, s("A11", "merge"), s("B11", "Anchor")),
            row(12, s("A12", "typed no value"), cell("B12", t="inlineStr")),
            row(13, s("A13", "missing")),
        ])
        return package("states.xlsx", [("Items", data, ["B11:C11"])], shared=[""])

    def test_native_state_distinctions(self):
        p = self.states()
        x = xml_of(p)
        self.assertIn('<c r="B3" t="inlineStr"><is><t></t></is></c>', x)
        self.assertNotIn('r="B13"', x)
        d, reg, by = registry(p)
        st = lambda ref: (by["Items!" + ref]["presence"], by["Items!" + ref]["value_state"])
        self.assertNotIn("Items!B13", by)                                               # A missing
        self.assertEqual(provenance.cell_state(d, "Items", "B13"), "MISSING")
        self.assertEqual(st("B2"), ("STORED_EMPTY", "EXPLICIT_BLANK"))                  # B stored blank
        self.assertEqual(st("B3"), ("STORED", "EMPTY_TEXT"))                            # C stored empty string
        self.assertEqual((by["Items!B3"]["raw_value"], by["Items!B3"]["xml_type"], by["Items!B3"]["xml_value_element"]),
                         ("", "inlineStr", True))
        self.assertEqual(provenance.cell_state(d, "Items", "B3"), "STORED")
        self.assertEqual(st("B4"), ("STORED", "EMPTY_TEXT"))                            # C' empty shared string
        self.assertEqual((st("B5"), by["Items!B5"]["raw_value"]), (("STORED", "NUMERIC_ZERO"), 0))   # D zero
        self.assertEqual(st("B6"), ("STORED", "TEXT"))                                  # E text
        self.assertEqual(st("B7"), ("STORED", "FORMULA_NO_STORED_RESULT"))              # F
        self.assertEqual(st("B8"), ("STORED", "FORMULA_EMPTY_RESULT"))                  # G
        self.assertEqual(st("B9"), ("STORED", "FORMULA_WITH_STORED_RESULT"))            # H
        self.assertEqual(by["Items!B9"]["formula"]["cached_value"], 0)
        self.assertEqual(st("B10"), ("STORED", "FORMULA_ERROR_RESULT"))                 # I
        j = provenance.resolve_cell(d, "Items", "C11")  # P2.2-A: a covered coordinate the file does not store resolves through the merge index (no registry record)
        self.assertEqual((j["presence"], j["value_state"]), ("MERGE_COVERED", "MERGE_COVERED"))  # J; ORIGINAL: self.assertEqual(st("C11"), ("MERGE_COVERED", "MERGE_COVERED"))
        self.assertIsNone(j["raw_value"])  # never a copy of the anchor; ORIGINAL: self.assertIsNone(by["Items!C11"]["raw_value"])
        self.assertEqual(st("B12"), ("STORED_EMPTY", "BLANK_OR_EMPTY_TEXT_UNRESOLVED"))  # not decidable: unresolved
        self.assertEqual((by["Items!B12"]["xml_type"], by["Items!B12"]["xml_value_element"]), ("inlineStr", False))
        self.assertFalse(any(r["value_state"] == "NUMERIC_ZERO" for a, r in by.items() if a in
                             ("Items!B2", "Items!B3", "Items!B4", "Items!B7", "Items!B8", "Items!B12")))
        self.assertEqual({r["cell"] for r in reg.values()}, stored_refs(p))  # exactly the stored cells (P2.2-A: no covered-coordinate record); ORIGINAL: stored_refs(p) | {"C11"}

    def test_empty_string_in_middle_of_row_and_text_unchanged(self):
        data = row(1, s("A1", "Item"), cell("B1", "<is><t></t></is>", "inlineStr"), s("C1", "Pump"))
        p = package("mid.xlsx", [("Items", data, [])])
        d, reg, by = registry(p)
        self.assertEqual(by["Items!B1"]["value_state"], "EMPTY_TEXT")
        self.assertEqual(d["pages"][0]["text"].splitlines()[1], "Item |  | Pump")      # page text as before

    def test_exact_independent_empty_string_fixture(self):
        p = REVIEW / "formula_controls.xlsx"
        if not p.exists():
            self.skipTest("independent review fixture not present")
        self.assertIn('<c r="B7" t="inlineStr"><is><t></t></is></c>', xml_of(p))
        d, reg, by = registry(p)
        r = by["Items!B7"]
        self.assertEqual((r["presence"], r["value_state"], r["raw_value"], r["xml_type"], r["native_type"]),
                         ("STORED", "EMPTY_TEXT", "", "inlineStr", "s"))
        self.assertEqual(provenance.cell_state(d, "Items", "B7"), "STORED")
        self.assertEqual(r["cell_id"], provenance.cell_id(d["sha256"], "WORKSHEET_CELL", 1, "Items", "B7"))
        self.assertEqual(by["Items!B8"]["value_state"], "NUMERIC_ZERO")
        self.assertEqual(by["Items!B5"]["value_state"], "FORMULA_EMPTY_RESULT")
        self.assertEqual(by["Items!B4"]["value_state"], "FORMULA_NO_STORED_RESULT")

    # ── sparse worksheet ───────────────────────────────────────────────────────────────────────────────────────
    def test_sparse_worksheet_no_gap_records(self):
        data = "".join([row(2, s("C2", "Head")), row(40, cell("H40", "<v>5</v>")), row(100, cell("K100")),
                        row(250, cell("T250", "<is><t></t></is>", "inlineStr")), row(300, s("AD300", "End"))])
        p = package("sparse.xlsx", [("Items", data, [])])
        d, reg, by = registry(p)
        self.assertEqual({r["cell"] for r in reg.values()}, {"C2", "H40", "K100", "T250", "AD300"})
        self.assertEqual(by["Items!T250"]["value_state"], "EMPTY_TEXT")
        self.assertEqual(by["Items!K100"]["value_state"], "EXPLICIT_BLANK")
        self.assertEqual(provenance.cell_state(d, "Items", "D3"), "MISSING")
        g = d["grids"][0]
        self.assertEqual((g["empty_text_cells"], g["explicit_blank_cells"]), (["T250"], ["K100"]))
        self.assertEqual(set(g["empty_cell_evidence"]), {"K100", "T250"})               # evidence only for stored cells

    # ── consumers ──────────────────────────────────────────────────────────────────────────────────────────────
    def test_card_compact_persisted_http_gef_chat_reader(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from components.document_analysis import build_view
        case = "P21CLOSURE"
        up = T / "uploads"
        p = self.states()
        (up / case).mkdir(parents=True, exist_ok=True)
        dest = up / case / p.name
        dest.write_bytes(p.read_bytes())
        (up / case / self.formulas.name).write_bytes(self.formulas.read_bytes())
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(T / "consumer_store"), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                TestClient(app) as client:
            full = client.get("/docint/%s/document" % case, params={"name": p.name})
            ffull = client.get("/docint/%s/document" % case, params={"name": self.formulas.name})
            bulk = client.get("/docint/" + case)
            compact = client.get("/docint/" + case, params={"persist": False})
            stored = json.loads(Path(service.store_path(case)).read_text(encoding="utf-8"))
        self.assertEqual([r.status_code for r in (full, ffull, bulk, compact)], [200] * 4)
        self.assertEqual(provider.call_count, 0)
        c = full.json()
        cells = c["full_extraction"]["native_cells"]
        rec = next(r for r in cells.values() if r["address"] == "Items!B3")
        self.assertEqual((rec["presence"], rec["value_state"], rec["raw_value"]), ("STORED", "EMPTY_TEXT", ""))
        frec = next(r for r in ffull.json()["full_extraction"]["native_cells"].values() if r["address"] == "Items!B5")
        self.assertEqual((frec["formula"]["external_reference"], frec["formula"]["reference_classes"]),
                         (False, ["LOCAL_STRUCTURED_TABLE"]))
        pcard = next(d["card"] for d in stored["documents"].values()
                     if d["card"]["identification"]["sha256"] == c["identification"]["sha256"])
        self.assertEqual(pcard["full_extraction"]["native_cells"][rec["cell_id"]], rec)   # persisted round trip
        self.assertIn(c["identification"]["sha256"], json.dumps(bulk.json()))
        self.assertIn(c["identification"]["sha256"], json.dumps(compact.json()))
        ev, _ = gef.to_evidence(c, case)                                                   # GEF stays canonical
        self.assertTrue(ev)
        self.assertTrue(chat.render_summary(dict(cards=[c], classification_counts={})))
        self.assertTrue(build_view(c))
        self.assertEqual(loader._sha256(str(dest)), loader._sha256(str(p)))               # source immutable

    # ── cache lifecycle ────────────────────────────────────────────────────────────────────────────────────────
    def test_stale_rules_121_card_refreshed_not_served(self):
        import shutil
        case = T / "life"
        case.mkdir(exist_ok=True)
        src = REVIEW / "formula_controls.xlsx" if (REVIEW / "formula_controls.xlsx").exists() else self.states()
        shutil.copy2(src, case / src.name)
        docs = [dict(name=src.name, path=str(case / src.name), sha256=loader._sha256(str(case / src.name)))]
        with patch.dict(os.environ, DOCINT_DIR=str(T / "life_store")):
            with patch.object(service, "DOCINT_RULES_VERSION", "docint-rules-1.21"), \
                    patch.object(loader, "EXTRACTOR_VERSION", "docint-loader-1.6"):
                service.analyse_documents("p21c-life", docs, ocr_reader=lambda _: None)
            path = Path(service.store_path("p21c-life"))
            before = path.read_bytes()
            ro = service.analyse_documents("p21c-life", docs, persist=False, ocr_reader=lambda _: None)
            self.assertEqual(path.read_bytes(), before)                                    # read-only keeps bytes
            self.assertEqual(ro["stats"]["reused"], [])                                    # the old card is not current
            rw = service.analyse_documents("p21c-life", docs, ocr_reader=lambda _: None)
            self.assertEqual(rw["stats"]["analysed"], [src.name])
            again = service.analyse_documents("p21c-life", docs, ocr_reader=lambda _: None)
            self.assertEqual(again["stats"]["reused"], [src.name])                         # corrected card reused
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(stored["rules_version"], "docint-rules-1.27")  # P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual(loader._sha256(str(case / src.name)), docs[0]["sha256"])

    # ── unchanged P1 contract ──────────────────────────────────────────────────────────────────────────────────
    def test_p1_restrictions_and_versions(self):
        c = analysis.analyse_document(load(self.formulas))
        for chk in c.get("invoice_checks") or []:
            self.assertNotIn(chk.get("status"), ("PASS", "PASS_ROUNDED", "MISMATCH"))
            self.assertNotEqual(chk.get("calculation_authorization"), "AUTHORIZED")
        self.assertEqual(invoice.LINE_CAPABILITY_RESTRICTION, "LINE_ARITHMETIC_AUTHORITY_RESTRICTED")
        self.assertEqual(invoice.DOCUMENT_WIDE_RESTRICTION, "DOCUMENT_WIDE_AUTHORITY_RESTRICTED")
        self.assertEqual(invoice.PARSER_VERSION, "docint-invoice-1.21")
        self.assertEqual(schemas.DOCINT_RULES_VERSION, "docint-rules-1.27")  # P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual(loader.EXTRACTOR_VERSION, "docint-loader-1.12")  # P2.1 conservative closure version pin, was "docint-loader-1.7"; P2.2 version pin, was "docint-loader-1.8"; P2.2 targeted closure version pin, was "docint-loader-1.9"; P2.2 final geometry closure version pin, was "docint-loader-1.10"; universal analyser D-003 version pin, was "docint-loader-1.11"
        self.assertEqual(provenance.PROVENANCE_VERSION, "docint-provenance-1.5")  # P2.2 version pin, was "docint-provenance-1.1"; P2.3 source-validity version pin, was "docint-provenance-1.2"; P2.3 common-validation version pin, was "docint-provenance-1.3"; P2.3 strict-equivalence version pin, was "docint-provenance-1.4"
        self.assertEqual(tables.EXTRACTOR_VERSION, "docint-tables-1.20")  # P2.1 conservative closure version pin, was "docint-tables-1.17"; universal analyser D-001 version pin, was "docint-tables-1.18"; universal analyser final closure D-002 version pin, was "docint-tables-1.19"


if __name__ == "__main__":
    unittest.main(verbosity=1)
