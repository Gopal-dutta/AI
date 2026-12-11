"""DOCINT-1A/B/C compact semantic authority (final correction), offline, synthetic.

ONE cell authority (`tables.cell_authority`) feeds `tables.semantic_summary`, the card's `evidence_authority`,
the table-cell DocumentFact `semantic_status` (-> GEF provenance) and the ledger row semantic. A cell with no
proved column (col < 0) is UNRESOLVED; a blank `semantic_status` never confers authority.
Run: venv\\Scripts\\python.exe tools\\test_docint_semantic_summary.py
"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.docint import analysis, chat, gef, service, tables  # noqa: E402
from backend.docint.schemas import ExtractedTable, SourceRef, TableCell  # noqa: E402

CHECKS = {"n": 0}


def doc(text, name="ss.txt"):
    return dict(name=name, sha256=hashlib.sha256(text.encode()).hexdigest(), modality="text", grids=[], abstained=[],
                pages=[dict(page=1, text=text, method="txt", sheet="", ocr_required=False, ocr_available=False)])


def cell(row, col, text, status="SOURCE_EXACT", sem="SUPPORTED", reason="", header="H"):
    return TableCell(row=row, col=col, text=text, ref=SourceRef(document="d", source_hash="h", line=row + 1),
                     status=status, semantic_status=sem if text else "", review_reason=reason,
                     semantic_header=header if col >= 0 and sem else "")


def table(rows, header_row=0):
    return ExtractedTable(table_id="t1", document="d", source_hash="h", kind="pipe", header_row=header_row, rows=rows)


UNPLACED = ("TAX INVOICE\nSupplier: Rowan Fittings\nInvoice No: RF-3\n\nITEM        QTY      RATE      AMOUNT\n"
            "Cable extra heavy duty armoured     2                  100.00\ncontinuation text\n"
            "Pipe        1        10.00      10.00\n\nGrand Total: 110.00")


class Base(unittest.TestCase):
    def ok(self, cond, msg=""):
        CHECKS["n"] += 1
        self.assertTrue(cond, msg)


class SummaryRules(Base):
    def test_A_fully_supported(self):
        s = tables.semantic_summary(table([[cell(0, 0, "Item"), cell(0, 1, "Qty")], [cell(1, 0, "Seal"), cell(1, 1, "3")]]))
        self.ok(s["status"] == "SUPPORTED" and s["unresolved_cells"] == 0 and s["review_cells"] == 0, s)

    def test_B_unproved_placement(self):
        t = [t for t in tables.extract_tables(doc(UNPLACED)) if t.kind == "aligned"][0]
        s = tables.semantic_summary(t)
        unplaced = [c for r in t.rows for c in r if c.text and c.col < 0]
        # ORIGINAL: unresolved_cells == len(unplaced). rules 1.17: 'Invoice No: RF-3' above the labels is unresolved
        # header context, so the placed cells below it count too; the unplaced cells are still counted, once each
        context = [c for r in t.rows for c in r if c.text and c.col >= 0 and c.review_reason in (
            tables.HEADER_CONTEXT_UNRESOLVED, tables.GROUPED_HEADER_UNRESOLVED)]
        self.ok(unplaced and s["status"] == "UNRESOLVED" and s["unresolved_cells"] == len(unplaced) + len(context), s)
        self.ok("UNPROVED_COLUMN_PLACEMENT" in s["review_reasons"])

    def test_C_several_cells_one_row(self):
        rows = [[cell(0, 0, "Item"), cell(0, 1, "Qty"), cell(0, 2, "Amt")],
                [cell(1, -1, "Bolt", "REQUIRES_REVIEW", ""), cell(1, -1, "2", "REQUIRES_REVIEW", ""),
                 cell(1, -1, "8.00", "REQUIRES_REVIEW", "")]]
        s = tables.semantic_summary(table(rows))
        self.ok(s["unresolved_cells"] == 3 and s["unresolved_rows"] == [2], s)

    def test_D_several_rows(self):
        rows = [[cell(0, 0, "Item"), cell(0, 1, "Qty")], [cell(1, -1, "Bolt", "REQUIRES_REVIEW", "")],
                [cell(2, 0, "Nut"), cell(2, 1, "4")], [cell(3, -1, "Pin", "REQUIRES_REVIEW", ""), cell(3, -1, "9", "REQUIRES_REVIEW", "")]]
        s = tables.semantic_summary(table(rows))
        self.ok(s["unresolved_cells"] == 3 and s["unresolved_rows"] == [2, 4], s)

    def test_E_multiple_reasons_counted_once(self):
        c = cell(1, -1, "Bolt", "REQUIRES_REVIEW", "UNRESOLVED", "POSSIBLE_HEADER")    # status + reason + col < 0
        s = tables.semantic_summary(table([[cell(0, 0, "Item")], [c]]))
        self.ok(s["unresolved_cells"] == 1 and s["unresolved_rows"] == [2], s)

    def test_F_blank_cells_not_counted(self):
        rows = [[cell(0, 0, "Item"), cell(0, 1, "Qty")], [cell(1, 0, "Seal"), cell(1, 1, "")],
                [cell(2, -1, "", "REQUIRES_REVIEW", "")]]
        s = tables.semantic_summary(table(rows))
        self.ok(s["unresolved_cells"] == 0 and s["status"] == "SUPPORTED", s)

    def test_G_header_and_repeated_header(self):
        # ORIGINAL: with the title line 'Stock Register' -> SUPPORTED, 0 unresolved. rules 1.17: a plain line above the
        # labels is unresolved header context (only that reason); without it the repeated header is still no issue
        c = analysis.analyse_document(doc("Stock Register\nItem | Qty\nSeal | 3\nItem | Qty\nRing | 4"))
        t = c["tables"][0]
        self.ok(t["semantic"]["review_reasons"] == [tables.GROUPED_HEADER_UNRESOLVED], t["semantic"])
        c = analysis.analyse_document(doc("Item | Qty\nSeal | 3\nItem | Qty\nRing | 4"))
        t = c["tables"][0]
        self.ok(t["semantic"]["unresolved_cells"] == 0 and t["semantic"]["status"] == "SUPPORTED", t["semantic"])

    def test_H_wrapped_description_not_unresolved(self):
        wrap = cell(2, 0, "armoured grade", "LAYOUT_INFERRED", "REVIEW")
        rows = [[cell(0, 0, "Item"), cell(0, 1, "Qty")], [cell(1, 0, "Cable"), cell(1, 1, "2")], [wrap, cell(2, 1, "", "LAYOUT_INFERRED", "")]]
        s = tables.semantic_summary(table(rows))
        self.ok(s["unresolved_cells"] == 0 and s["review_cells"] == 1 and s["status"] == "REVIEW", s)
        self.ok(tables.cell_authority(rows[1][0]) == "SUPPORTED")

    def test_I_candidate_header_visible(self):
        c = analysis.analyse_document(doc("Stock Register\nItem | Condition | Quantity\nBush | Damp | 3\n"
                                          "Replacement | Repair | Stock\nSleeve | Dry | 7"))
        sem = [t["semantic"] for t in c["tables"]]
        self.ok(any(s["status"] == "UNRESOLVED" and "POSSIBLE_HEADER" in s["review_reasons"] for s in sem), sem)

    def test_J_headerless_not_authoritative(self):
        rows = [[cell(0, 0, "Seal", sem=""), cell(0, 1, "3", sem="")], [cell(1, 0, "Ring", sem=""), cell(1, 1, "4", sem="")]]
        s = tables.semantic_summary(table(rows, header_row=None))
        self.ok(s["status"] == "NO_HEADER" and s["status"] != "SUPPORTED", s)
        rows[1][1] = cell(1, -1, "4", "REQUIRES_REVIEW", "")
        s = tables.semantic_summary(table(rows, header_row=None))
        self.ok(s["status"] == "UNRESOLVED" and s["unresolved_cells"] == 1, s)
        rows[1][1] = cell(1, 1, "4", "REQUIRES_REVIEW", "")       # placed but physically non-exact, no header
        self.ok(tables.cell_authority(rows[1][1]) == "REVIEW")


class Projection(Base):
    def test_K_L_compact_equals_full(self):
        c = analysis.analyse_document(doc(UNPLACED))
        full = sum(1 for t in c["full_extraction"]["tables"] for r in t["rows"] for x in r
                   if x["text"] and (x["col"] < 0 or x["semantic_status"] == "UNRESOLVED"
                                     or x["review_reason"] in tables.UNRESOLVED_SEMANTIC_REASONS))
        v = service.card_view(c)
        self.ok(full > 0)
        self.ok(sum(t["semantic"]["unresolved_cells"] for t in v["tables"]) == full)
        self.ok(sum(t["unresolved_cells"] for t in v["evidence_authority"]["tables"]) == full)          # L
        self.ok(all(t["status"] != "SUPPORTED" for t in v["evidence_authority"]["tables"] if t["unresolved_cells"]))
        self.ok(any("unproved" in r or "semantic" in r for r in v["review_points"]))
        self.ok("Semantic reliability UNRESOLVED" in chat.render_summary(dict(cards=[c], classification_counts={})))
        facts = [f for f in c["facts"] if f["key"].startswith("table.") and f["ref"]["column"] is None]
        self.ok(facts and all(f["semantic_status"] == "UNRESOLVED" for f in facts))
        ev = gef.case_evidence([c], "ss")
        self.ok(sum("semantic:UNRESOLVED" in f.provenance_chain for f in ev["facts"]) >= len(facts))
        led = [e for e in c["full_extraction"]["source_accounting"]["entries"] if e["structural"] == "TABLE_UNRESOLVED_ROW"]
        self.ok(led and all(e["semantic"] == "UNRESOLVED" for e in led))
        # the arithmetic contract is untouched: the unplaced row keeps the invoice set PARTIAL
        self.ok(c["invoice"]["item_coverage"]["status"] == "PARTIAL")

    def test_M_cache_cannot_keep_old_summary(self):
        tmp = tempfile.mkdtemp(prefix="docint-ss-")
        old = os.environ.get("DOCINT_DIR")
        os.environ["DOCINT_DIR"] = tmp
        try:
            p = Path(tmp) / "unplaced.txt"
            p.write_text(UNPLACED, encoding="utf-8")
            d = [dict(name=p.name, path=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest())]
            reader = lambda _: None
            service.analyse_documents("ss-case", d, ocr_reader=reader)
            store = Path(service.store_path("ss-case")); stored = json.loads(store.read_text())
            entry = stored["documents"][p.name]
            entry["dep"] = "stale-dependency-of-an-earlier-rules-version"       # an older rules version's card
            for t in entry["card"]["tables"]:
                t["semantic"] = dict(status="SUPPORTED", unresolved_cells=0)
            store.write_text(json.dumps(stored))
            r = service.analyse_documents("ss-case", d, ocr_reader=reader)
            self.ok(r["stats"]["analysed"] == [p.name], r["stats"])
            self.ok(any(t["semantic"]["status"] == "UNRESOLVED" for t in r["cards"][0]["tables"]))
            r2 = service.analyse_documents("ss-case", d, ocr_reader=reader)
            self.ok(r2["stats"]["reused"] == [p.name])                         # unchanged document reused
        finally:
            if old is None:
                os.environ.pop("DOCINT_DIR", None)
            else:
                os.environ["DOCINT_DIR"] = old
        # 1.4 introduced the cell-authority summary; 1.5 (missing item amounts, num->text schema shift) superseded
        # it; 1.6 (dimensional validity of quantity x rate, type shift never header identity alone) supersedes 1.5;
        # 1.7 (complete pricing basis, geometry never header proof, unresolved item scope) supersedes 1.6;
        # 1.8 (capability containment: no derived missing amount, anchored pricing grammar, document header context,
        # whole-document item scope, stated-component completeness) supersedes 1.7; 1.9 (canonical source
        # accountability: open components without figures, every grid row, field-level consumption) supersedes 1.8.
        # ORIGINAL (rules 1.8): self.ok("docint-rules-1.8" == analysis.DOCINT_RULES_VERSION)
        # ORIGINAL (rules 1.9): self.ok("docint-rules-1.9" == analysis.DOCINT_RULES_VERSION); 1.10 (exact source-unit
        # authority) moves the identity again.
        # ORIGINAL (rules 1.10): self.ok("docint-rules-1.10" == analysis.DOCINT_RULES_VERSION); 1.11 (extraction-first
        # isolation: document-wide authority withdrawn) moves the identity again.
        # ORIGINAL (rules 1.12): the rules 1.12 / invoice 1.13 / tables 1.11 pins; DOCINT-P1 (CSV intake, metadata-row header,
        # ISLA header / column aliases, GSTIN party candidates, source inventory) moves the cache identity again.
        # ORIGINAL (rules 1.16): self.ok("docint-rules-1.16" == ...); 1.17 (final metadata exemption removal) moves it.
        self.ok("docint-rules-1.27" == analysis.DOCINT_RULES_VERSION)  # rules 1.19 version pin, was "docint-rules-1.18"; rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"


if __name__ == "__main__":
    r = unittest.main(exit=False, verbosity=1).result
    print("SEMANTIC_SUMMARY_CHECKS %d" % CHECKS["n"])
    sys.exit(0 if r.wasSuccessful() else 1)
