"""DOCINT-P2.1 final conservative provenance closure (rules 1.23), offline, bounded.

The three independently demonstrated defects of the final targeted acceptance, each on hand-written OOXML (the native
source state is known exactly) or on the exact retained reviewer input when the review package is present:

 P21-FINAL-B1  a worksheet of THIS workbook named like a file ('Budget.xlsx') is an INTERNAL_WORKSHEET; external
               identity needs explicit syntax ('[n]Sheet', '[Book]Sheet', a path); a file-like qualifier that is no
               sheet is UNRESOLVED, never EXTERNAL by its suffix.
 P21-FINAL-B2  a defined name's REGISTRATION (LOCAL_DEFINED_NAME, name, scope, original definition) is kept apart
               from its DEPENDENCY: an external target -> external_reference True; an unestablished target -> None;
               a registered name alone never yields False. Worksheet scope shadows workbook scope, both kept.
 P21-FINAL-B3  a vertical merge is a column's own label (ESTABLISHED VERTICAL_MERGED_LABEL) only when the leaf row's
               native cell lies inside the native merge range; band positions / extracted row counts never decide.

Plus the bounded formula controls (section 9), header controls (section 13), the two earlier witnesses and the
unchanged P1 restrictions. Nothing is evaluated, no linked workbook is opened, no provider, no network.
"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("DOCINT_DIR", tempfile.mkdtemp(prefix="docint_p21f_"))
import backend.env_loader as _env  # noqa: E402
_env.load_project_env = lambda *a, **k: None   # .env (override=True) would point UPLOAD_DIR back at real storage
import test_docint_p2_1_provenance_closure as F  # noqa: E402  (hand-written OOXML builder; its tests are not collected here)
from backend.docint import invoice, loader, provenance, schemas, tables  # noqa: E402
from backend.docint.schemas import ExtractedTable, SourceRef, TableCell  # noqa: E402

FINAL = Path("D:/ClaimBrain_review/docint_p2_1_final_targeted_acceptance_20261206")
INDEP = Path("D:/ClaimBrain_review/docint_p2_1_independent_acceptance_20261205")
cell, row, s, package = F.cell, F.row, F.s, F.package


def fcell(ref, formula):
    return cell(ref, "<f>%s</f>" % formula)


def by_addr(p):
    d = loader.load_document(str(p), ocr_reader=lambda _: None)
    reg, _ = provenance.native_cells(d)
    return {r["address"]: r for r in reg.values()}


NAMES = dict(sheets={"items", "budget.xlsx", "my sheet"}, tables={"table1"},
             names={"internalamount", "externalamount", "rate", "chained", "brokenname", "constant", "dynname"},
             name_defs={"internalamount": [dict(name="InternalAmount", scope="WORKBOOK", definition="'Budget.xlsx'!$A$1")],
                        "externalamount": [dict(name="ExternalAmount", scope="WORKBOOK",
                                                definition="'[Other.xlsx]Sheet1'!$A$1")],
                        "rate": [dict(name="Rate", scope="WORKBOOK", definition="'[1]Sheet1'!$B$2"),
                                 dict(name="Rate", scope="Items", definition="Items!$B$1")],
                        "chained": [dict(name="Chained", scope="WORKBOOK", definition="InternalAmount*2")],
                        "brokenname": [dict(name="BrokenName", scope="WORKBOOK", definition="#REF!")],
                        "constant": [dict(name="Constant", scope="WORKBOOK", definition="0.18")],
                        "dynname": [dict(name="DynName", scope="WORKBOOK", definition='INDIRECT("A1")')]},
             external_links=1)


def fr(formula, sheet="Items", table=None, names=NAMES):
    return loader.formula_references(formula, names, table, sheet=sheet)


class FormulaReferenceControls(unittest.TestCase):
    """Section 9: qualifier identity, defined-name registration vs dependency, the tri-state invariant."""

    @classmethod
    def setUpClass(cls):
        data = "".join([
            row(1, fcell("A1", "'Budget.xlsx'!A1"), cell("B1", "<v>3</v>")),
            row(2, fcell("A2", "ExternalAmount")),
            row(3, fcell("A3", "InternalAmount")),
            row(4, fcell("A4", "Rate*2")),
            row(5, fcell("A5", "Budget.xlsx!A1")),
        ])
        # the second definedName carries localSheetId (worksheet scope, Items): written through the builder's name slot
        cls.wb = package("p21f_qualifier_names.xlsx",
                         [("Items", data, []), ("Budget.xlsx", row(1, cell("A1", "<v>5</v>")), []),
                          ("Other", row(1, fcell("A1", "Rate")), [])],
                         names=[("ExternalAmount", "'[Other.xlsx]Sheet1'!$A$1"), ("InternalAmount", "'Budget.xlsx'!$A$1"),
                                ("Rate", "'[Other.xlsx]Sheet1'!$B$2"), ('Rate" localSheetId="0', "Items!$B$1")])
        cls.by = by_addr(cls.wb)

    def formula(self, addr):
        rec = self.by[addr]["formula"]
        self.assertEqual(rec["interpretation"], "NOT_EVALUATED")
        return rec

    # ── P21-FINAL-B1 ─────────────────────────────────────────────────────────────────────────────────────────────
    def test_b1_internal_sheet_named_like_a_file(self):
        f = self.formula("Items!A1")
        self.assertEqual(f["formula"], "='Budget.xlsx'!A1")                          # exact original text
        self.assertEqual((f["reference_status"], f["reference_classes"], f["external_reference"]),
                         ("LOCAL", ["INTERNAL_WORKSHEET"], False))
        self.assertEqual((f["references"][0]["qualifier"], f["references"][0]["qualifier_basis"]),
                         ("Budget.xlsx", "WORKBOOK_SHEET_LIST"))
        f = self.formula("Items!A5")                                                 # unquoted form, same sheet
        self.assertEqual((f["reference_classes"], f["external_reference"]), (["INTERNAL_WORKSHEET"], False))

    def test_b1_explicit_external_syntax(self):
        for formula, idx in (("='[Budget.xlsx]Sheet1'!A1", None), ("=[1]Sheet1!A1", 1), ("='C:\\d\\[Budget.xlsx]S'!A1", None)):
            r = fr(formula)
            self.assertEqual((r["reference_classes"], r["external_reference"]), (["EXTERNAL_WORKBOOK"], True), formula)
            self.assertEqual(r["references"][0]["qualifier_basis"], "EXPLICIT_EXTERNAL_SYNTAX")
            if idx:
                self.assertEqual(r["references"][0]["external_link_index"], idx)

    def test_b1_file_like_qualifier_that_is_no_sheet_is_unresolved(self):
        r = fr("='Forecast.xlsx'!A1")                                                 # no explicit external syntax
        self.assertEqual((r["reference_status"], r["external_reference"]), ("UNRESOLVED", None))
        self.assertEqual((r["references"][0]["reason"], r["references"][0]["qualifier"]),
                         ("QUALIFIER_NOT_ESTABLISHED", "Forecast.xlsx"))
        r = fr("=Ghost!A1")
        self.assertEqual((r["references"][0]["reason"], r["external_reference"]), ("SHEET_NOT_IN_WORKBOOK", None))

    def test_ordinary_and_quoted_internal_sheets(self):
        self.assertEqual(fr("=Items!A1")["reference_classes"], ["INTERNAL_WORKSHEET"])
        r = fr("='My Sheet'!$B$5+A1:B2")
        self.assertEqual((r["reference_classes"], r["external_reference"]), (["INTERNAL_WORKSHEET", "LOCAL_RANGE"], False))

    def test_structured_references(self):
        r = fr("=SUM(Table1[Amount])")
        self.assertEqual((r["reference_classes"], r["external_reference"]), (["LOCAL_STRUCTURED_TABLE"], False))
        r = fr("=[@Qty]*[@Rate]", table="Table1")
        self.assertTrue(all(x["implicit_table"] for x in r["references"]))
        self.assertIs(r["external_reference"], False)

    # ── P21-FINAL-B2 ─────────────────────────────────────────────────────────────────────────────────────────────
    def test_b2_defined_name_with_external_target(self):
        f = self.formula("Items!A2")
        self.assertEqual(f["formula"], "=ExternalAmount")
        self.assertIs(f["external_reference"], True)                                 # never False
        self.assertEqual((f["reference_status"], f["reference_classes"]), ("EXTERNAL", ["LOCAL_DEFINED_NAME"]))
        ref = f["references"][0]
        self.assertEqual((ref["name"], ref["name_scope"], ref["definition"], ref["dependency_external"]),
                         ("ExternalAmount", "WORKBOOK", "'[Other.xlsx]Sheet1'!$A$1", True))
        self.assertEqual(ref["dependency_classes"], ["EXTERNAL_WORKBOOK"])

    def test_b2_defined_name_with_internal_target(self):
        f = self.formula("Items!A3")
        self.assertEqual((f["reference_status"], f["external_reference"]), ("LOCAL", False))
        ref = f["references"][0]
        self.assertEqual((ref["definition"], ref["dependency_status"], ref["dependency_external"]),
                         ("'Budget.xlsx'!$A$1", "LOCAL", False))

    def test_b2_worksheet_scope_shadows_workbook_scope_both_kept(self):
        f = self.formula("Items!A4")                                  # Items' own Rate -> Items!$B$1 (internal)
        ref = f["references"][0]
        self.assertEqual((ref["name_scope"], ref["definition"], ref["shadows_workbook_name"]), ("Items", "Items!$B$1", True))
        self.assertIs(f["external_reference"], False)
        f = self.formula("Other!A1")                                  # another sheet sees the workbook Rate (external)
        ref = f["references"][0]
        self.assertEqual((ref["name_scope"], ref["dependency_external"]), ("WORKBOOK", True))
        self.assertIs(f["external_reference"], True)
        r = fr("=Rate", sheet=None)                                   # containing sheet unknown: scope not established
        self.assertEqual((r["external_reference"], r["references"][0]["reason"]), (None, "NAME_SCOPE_NOT_ESTABLISHED"))
        self.assertEqual(len(r["references"][0]["candidate_definitions"]), 2)
        r = fr("=Items!Rate", sheet="Other")                         # qualified: that sheet's scope only
        self.assertEqual((r["references"][0]["name_scope"], r["external_reference"]), ("Items", False))

    def test_b2_unknown_or_unestablished_dependency_is_null(self):
        names = dict(NAMES, names=NAMES["names"] | {"bare"})          # registered, no definition available
        r = fr("=Bare*2", names=names)
        self.assertEqual((r["reference_status"], r["external_reference"]), ("UNRESOLVED", None))
        self.assertEqual(r["references"][0]["reason"], "NAME_DEFINITION_UNAVAILABLE")
        for formula, reason in (("=Chained", "NAME_TARGET_NOT_ESTABLISHED"), ("=BrokenName", "NAME_TARGET_NOT_ESTABLISHED"),
                                ("=DynName", "NAME_TARGET_NOT_ESTABLISHED")):
            r = fr(formula)
            self.assertIsNone(r["external_reference"], formula)
            self.assertEqual(r["references"][0]["reason"], reason, formula)
        self.assertEqual(fr("=Chained")["references"][0]["definition_references"][0]["reason"], "NESTED_NAME_NOT_TRAVERSED")
        r = fr("=Constant*B2")                                         # a constant definition: no reference at all
        self.assertEqual((r["references"][0]["dependency_status"], r["external_reference"]), ("NO_REFERENCES", False))
        # the legacy names shape (no definitions) never yields a confirmed local dependency
        r = loader.formula_references("=TaxRate*B2", dict(sheets={"items"}, tables=set(), names={"taxrate"},
                                                          external_links=0))
        self.assertEqual((r["reference_classes"], r["external_reference"]), (["LOCAL_CELL", "LOCAL_DEFINED_NAME"], None))

    def test_mixed_external_and_unresolved_keeps_external_visible(self):
        r = fr("=ExternalAmount+Chained")
        self.assertEqual((r["reference_status"], r["external_reference"]), ("UNRESOLVED", True))
        r = fr("=[1]Sheet1!A1+INDIRECT(\"A1\")")
        self.assertEqual((r["reference_status"], r["external_reference"]), ("UNRESOLVED", True))

    def test_dynamic_and_unsupported(self):
        r = fr("=OFFSET(A1,1,0)")
        self.assertEqual((r["external_reference"], "DYNAMIC_REFERENCE" in r["reference_classes"]), (None, True))
        r = fr("=A1+'unterminated")
        self.assertEqual((r["external_reference"], r["references"][-1]["reason"]), (None, "FORMULA_SYNTAX_UNRECOGNISED"))

    def test_exact_reviewer_witnesses(self):
        p = FINAL / "fixtures" / "qualifier_and_names.xlsx"
        if not p.exists():
            self.skipTest("final acceptance review package not present")
        by = by_addr(p)
        a, b = by["Items!A1"]["formula"], by["Items!A2"]["formula"]
        self.assertEqual((a["formula"], a["reference_classes"], a["external_reference"]),
                         ("='Budget.xlsx'!A1", ["INTERNAL_WORKSHEET"], False))
        self.assertEqual((b["formula"], b["reference_classes"], b["external_reference"]),
                         ("=ExternalAmount", ["LOCAL_DEFINED_NAME"], True))
        self.assertEqual(by["Items!A3"]["formula"]["external_reference"], False)
        s3 = by_addr(FINAL / "fixtures" / "structured.xlsx")["Items!B3"]["formula"]
        self.assertEqual((s3["formula"], s3["reference_classes"], s3["external_reference"], s3["stored_result"]),
                         ("=SUM(Table1[Amount])", ["LOCAL_STRUCTURED_TABLE"], False, "NOT_STORED"))
        b7 = by_addr(FINAL / "fixtures" / "formula_controls.xlsx")["Items!B7"]
        self.assertEqual((b7["presence"], b7["value_state"], b7["raw_value"], b7["xml_type"]),
                         ("STORED", "EMPTY_TEXT", "", "inlineStr"))


def native_table(spec, kind="xlsx"):
    """spec: rows of (text, A1 cell or '') in table column order -> an ExtractedTable of native worksheet cells."""
    rows = []
    for ri, r in enumerate(spec):
        out = []
        for ci, (text, ref) in enumerate(r):
            p = tables._a1(ref) if ref else None
            out.append(TableCell(ri, ci, text, ref=SourceRef("h.xlsx", "control", method=kind, page=1, sheet="S",
                                                             cell=ref, row=p[1] if p else None, column=p[0] if p else None),
                                 col_span=1))
        rows.append(out)
    return ExtractedTable("h", "h.xlsx", "control", kind, page=1, sheet="S", rows=rows)


def column(h, n):
    return next(c for c in h["columns"] if c["column"] == n)


class NativeVerticalHeaderControls(unittest.TestCase):
    """Section 13: native merge coverage read against actual worksheet coordinates."""

    def test_1_exact_independent_witness(self):
        src = INDEP / "direct_vertical_geometry.json"
        spec = ([[(c["text"], c["cell"]) for c in r] for r in json.loads(src.read_text())["input_rows"]]
                if src.exists() else [[("Description", "A1"), ("Qty", "B1"), ("Amount", "C1")],
                                      [("", "A3"), ("Nos", "B3"), ("Rs", "C3")], [("Pump", "A4"), ("2", "B4"), ("100", "C4")]])
        h = tables.header_hierarchy(native_table(spec), ["A1:A2"])
        c0 = column(h, 0)
        self.assertIsNone(c0["leaf"])                                                 # no false VERTICAL_MERGED_LABEL
        self.assertNotEqual(c0["relationship_status"], "ESTABLISHED")
        self.assertIn("NATIVE_MERGE_DOES_NOT_REACH_LEAF_ROW", c0["unresolved"])
        self.assertEqual([(p["text"], p["cell"], p["status"]) for p in c0["path"]], [("Description", "A1", "CANDIDATE")])
        node = h["nodes"][0]                                                           # native merge metadata kept
        self.assertEqual((node["merged_range"], node["cell"], node["native_merge"]),
                         ("A1:A2", "A1", dict(c1=1, r1=1, c2=1, r2=2)))

    def test_2_ordinary_contiguous_vertical_merge(self):
        h = tables.header_hierarchy(native_table([[("Description", "A1"), ("Qty", "B1"), ("Amount", "C1")],
                                                  [("", "A2"), ("Nos", "B2"), ("Rs", "C2")],
                                                  [("Pump", "A3"), ("2", "B3"), ("200", "C3")]]), ["A1:A2"])
        leaf = column(h, 0)["leaf"]
        self.assertEqual((leaf["cell"], leaf["status"], leaf["basis"], leaf["leaf_row_cell"]),
                         ("A1", "ESTABLISHED", "VERTICAL_MERGED_LABEL", "A2"))

    def test_3_vertical_merge_spanning_an_omitted_native_row(self):
        h = tables.header_hierarchy(native_table([[("Description", "A1"), ("Qty", "B1"), ("Amount", "C1")],
                                                  [("", "A3"), ("Nos", "B3"), ("Rs", "C3")],
                                                  [("Pump", "A4"), ("2", "B4"), ("200", "C4")]]), ["A1:A3"])
        self.assertEqual(column(h, 0)["leaf"]["basis"], "VERTICAL_MERGED_LABEL")     # A3 really is inside A1:A3

    def test_4_band_with_omitted_rows_horizontal_coverage(self):
        h = tables.header_hierarchy(native_table([[("Item", "A1"), ("Cost", "B1"), ("", "C1")],
                                                  [("Code", "A3"), ("Qty", "B3"), ("Rate", "C3")],
                                                  [("P1", "A4"), ("2", "B4"), ("5", "C4")]]), ["B1:C1"])
        for n in (1, 2):
            p = column(h, n)["path"]
            self.assertEqual([(x["cell"], x["status"], x["basis"]) for x in p], [("B1", "ESTABLISHED", "NATIVE_MERGED_RANGE")])
        self.assertEqual(column(h, 0)["relationship_status"], "CANDIDATE")           # Item over Code: alignment only

    def test_5_leaf_row_outside_merge(self):
        h = tables.header_hierarchy(native_table([[("Description", "A1"), ("Qty", "B1")], [("Code", "A4"), ("Nos", "B4")],
                                                  [("P1", "A5"), ("2", "B5")]]), ["A1:A2"])
        c0 = column(h, 0)
        self.assertEqual((c0["leaf"]["cell"], c0["leaf"]["basis"]), ("A4", "LEAF_CELL"))
        self.assertEqual([(p["cell"], p["status"]) for p in c0["path"]], [("A1", "CANDIDATE")])
        self.assertEqual(c0["relationship_status"], "CANDIDATE")

    def test_6_adjacent_horizontal_and_vertical_merges(self):
        h = tables.header_hierarchy(native_table([[("Item", "A1"), ("Original Cost", "B1"), ("", "C1")],
                                                  [("", "A2"), ("Qty", "B2"), ("Rate", "C2")],
                                                  [("Pump", "A3"), ("2", "B3"), ("5", "C3")]]), ["A1:A2", "B1:C1"])
        self.assertEqual(column(h, 0)["leaf"]["basis"], "VERTICAL_MERGED_LABEL")
        self.assertEqual([column(h, n)["relationship_status"] for n in (1, 2)], ["ESTABLISHED", "ESTABLISHED"])

    def test_7_repeated_children_under_different_parents(self):
        h = tables.header_hierarchy(native_table([[("Item", "A1"), ("Original", "B1"), ("", "C1"), ("Replacement", "D1"), ("", "E1")],
                                                  [("", "A2"), ("Qty", "B2"), ("Rate", "C2"), ("Qty", "D2"), ("Rate", "E2")],
                                                  [("Pump", "A3"), ("2", "B3"), ("5", "C3"), ("2", "D3"), ("6", "E3")]]),
                                    ["A1:A2", "B1:C1", "D1:E1"])
        self.assertEqual(column(h, 1)["path_labels"], ["Original", "Qty"])
        self.assertEqual(column(h, 3)["path_labels"], ["Replacement", "Qty"])
        self.assertTrue(all(r["distinguished_by_path"] for r in h["repeated_labels"]))
        self.assertEqual({column(h, n)["leaf"]["cell"] for n in (1, 3)}, {"B2", "D2"})

    def test_8_missing_native_location(self):
        h = tables.header_hierarchy(native_table([[("Description", "A1"), ("Qty", "B1"), ("Amount", "C1")],
                                                  [("", ""), ("Nos", "B2"), ("Rs", "C2")],
                                                  [("Pump", "A3"), ("2", "B3"), ("200", "C3")]]), ["A1:A2"])
        c0 = column(h, 0)
        self.assertIsNone(c0["leaf"])
        self.assertIn("LEAF_ROW_NATIVE_LOCATION_UNKNOWN", c0["unresolved"])
        self.assertNotEqual(c0["relationship_status"], "ESTABLISHED")

    def test_real_workbook_vertical_merge_and_registry(self):
        p = package("p21f_vertical.xlsx", [("Sheet1", row(1, s("A1", "Description"), s("B1", "Qty"), s("C1", "Amount")) +
                                            row(2, s("B2", "Nos"), s("C2", "Rs")) +
                                            row(3, s("A3", "Pump"), cell("B3", "<v>2</v>"), cell("C3", "<v>200</v>")),
                                            ["A1:A2"])])
        d = loader.load_document(str(p), ocr_reader=lambda _: None)
        t = [x for x in tables.extract_tables(d) if x.kind == "xlsx"][0]
        h = t.quality["header_hierarchy"]
        self.assertEqual((column(h, 0)["leaf"]["cell"], column(h, 0)["leaf"]["basis"]), ("A1", "VERTICAL_MERGED_LABEL"))
        reg, _ = provenance.native_cells(d)
        by = {r["address"]: r for r in reg.values()}
        a2 = provenance.resolve_cell(d, "Sheet1", "A2")  # P2.2-A: resolved through the merge index (no covered-coordinate record); ORIGINAL: by["Sheet1!A2"]
        self.assertEqual((a2["presence"], a2["merge"]["anchor"], a2["merge"]["range"]),
                         ("MERGE_COVERED", "A1", "A1:A2"))


class P1RestrictionsAndVersions(unittest.TestCase):
    def test_versions_and_p1_unchanged(self):
        self.assertEqual((schemas.DOCINT_RULES_VERSION, loader.EXTRACTOR_VERSION, tables.EXTRACTOR_VERSION),
                         ("docint-rules-1.27", "docint-loader-1.12", "docint-tables-1.20"))  # P2.2 version pin, was "docint-rules-1.23", "docint-loader-1.8"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 targeted closure version pin, was "docint-loader-1.9"; P2.2 final geometry closure version pin, was "docint-rules-1.25", "docint-loader-1.10"; P2.3 version pin, was "docint-rules-1.26"; universal analyser D-001 version pin, was "docint-tables-1.18"; universal analyser D-003 version pin, was "docint-loader-1.11"; universal analyser final closure D-002 version pin, was "docint-tables-1.19"
        self.assertEqual((invoice.PARSER_VERSION, provenance.PROVENANCE_VERSION, schemas.DOCINT_SCHEMA_VERSION),
                         ("docint-invoice-1.21", "docint-provenance-1.5", "docint-1.5"))  # P2.2 version pin, was "docint-provenance-1.1", "docint-1.3"; P2.3 version pin, was "docint-1.4"; P2.3 source-validity version pin, was "docint-provenance-1.2"; P2.3 common-validation version pin, was "docint-provenance-1.3"; P2.3 strict-equivalence version pin, was "docint-provenance-1.4"
        src = Path(invoice.__file__).read_text(encoding="utf-8")
        for code in ("LINE_ARITHMETIC_AUTHORITY_RESTRICTED", "DOCUMENT_WIDE_AUTHORITY_RESTRICTED"):
            self.assertIn(code, src)
        accepted = FINAL / "end_source_hashes.json"
        if accepted.exists():
            want = json.loads(accepted.read_text(encoding="utf-8")).get("backend/docint/invoice.py")
            self.assertEqual(hashlib.sha256(Path(invoice.__file__).read_bytes()).hexdigest(), want)


if __name__ == "__main__":
    unittest.main(verbosity=2)
