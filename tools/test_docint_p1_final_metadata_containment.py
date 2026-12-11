"""DOCINT-P1 final metadata authority containment (rules 1.16) and FINAL EXEMPTION REMOVAL (rules 1.17), offline.

THE INVARIANT: an unproved metadata interpretation cannot remove material header context or authorize dependent
financial semantics. Shape (two cells, adjacent, single-column, no merge, a left-margin key, short / familiar /
unfamiliar wording, a currency- or reference-like value) and PUNCTUATION (':', a full-width colon, ';', '-') never
prove that a row above the column labels is a key / value line (rules 1.17: the 1.16 colon exemption is withdrawn --
see MAINTAINED_TEST_CHANGE_REGISTER.md). A plain page line above a text table, a row a blank row separates from the
labels and a ruled table whose page position is unknown are context too. Rows under unresolved context are still
read as CANDIDATE lines (REQUIRES_REVIEW) whose quantity x rate comparison is an UNVERIFIED_DIAGNOSTIC.

1  exact unmerged 'Gross | Zorvex' witness: no authorized check, label / header readings candidates, cells exact
2  original merged adjacent-parent witness            3  the other three grouped-header witnesses
4  two ordinary text cells above the labels          5  ambiguous two-cell rows carrying figures
6  potential parents resembling metadata ('Currency | INR', 'Invoice No | NEW-1', 'Invoice Date | ...')
7  source-declared metadata ('Invoice No: | XL-92', 'Currency: | INR'): 1.16 positive control, now NEGATIVE (contained,
   candidate lines, unverified diagnostics)
8  ordinary item table opening its sheet / page, no preceding context     9 / 10  supported local PASS / MISMATCH
13 plain-line / blank-row / CSV / punctuation variants: contained, candidates + diagnostics kept
11 source accountability: the context row and its dependent cells stay accounted, never dropped
12 actual consumers: GEF, compact card, chat summary, in-process HTTP (full + bulk), persisted store, reader view
Document-wide verification stays restricted throughout. No provider, no network.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "frontend"))
os.environ.setdefault("DOCINT_DIR", tempfile.mkdtemp(prefix="docint_fmc_"))
import openpyxl  # noqa: E402
from backend.docint import analysis, chat, gef, invoice, loader, schemas, service, tables  # noqa: E402
sys.path.insert(0, str(ROOT / "tools"))  # rules 1.19
from _docint_restricted import line_reading  # noqa: E402  (rules 1.19)

T = Path(tempfile.mkdtemp(prefix="docint_fmc_"))
BASE = [["TAX INVOICE"], ["Invoice No:", "NEW-1"], []]
ROWS = [["S.No", "Description", "Qty", "Rate", "Amount"], [1, "Bearing", 2, 9, 9], [2, "Washer", 4, 9, 9]]
DONE = ("PASS", "PASS_ROUNDED", "MISMATCH")
SUPPORTED_ROLES = ("docint.line.rate", "docint.line.amount", "docint.line.quantity", "docint.line.sl")


def _no_network(event, args):
    """Offline guard: any non-loopback connect / name lookup fails (asyncio's own loopback self-pipe is allowed)."""
    if event == "socket.getaddrinfo" and str(args[0]) not in ("127.0.0.1", "::1", "localhost"):
        raise AssertionError("network forbidden in this suite: %r" % (args[:2],))
    if event == "socket.connect" and isinstance(args[1], tuple) and str(args[1][0]) not in ("127.0.0.1", "::1"):
        raise AssertionError("network forbidden in this suite: %r" % (args[1],))


sys.addaudithook(_no_network)


def book(name, rows, merges=()):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoice"
    for r in rows:
        ws.append(r)
    for m in merges:
        ws.merge_cells(m)
    p = T / name
    wb.save(p)
    return p


def card(path):
    return analysis.analyse_document(loader.load_document(str(path), ocr_reader=lambda _: None))


def checks(c):
    return [(x["scope"], x["status"], x["authorization"].get("status")) for x in (c.get("invoice") or {}).get("checks", [])]


def authorized(c):
    return [x for x in checks(c) if x[2] == "AUTHORIZED" and x[1] in DONE]


def gef_facts(c):
    return [f.to_dict() for f in gef.case_evidence([c], "FMC")["facts"]]


def text(name, body, suffix=None):
    p = T / name
    p.write_text(body, encoding="utf-8")
    return p


def diagnostics(c):
    return [(x["scope"], x["diagnostic"]["kind"], x["diagnostic"].get("computed_relation"))
            for x in (c.get("invoice") or {}).get("checks", []) if x["scope"] != "document" and x.get("diagnostic")]


class Base(unittest.TestCase):
    def candidates(self, c, n):
        """Rows under unresolved context are still extracted: candidate lines, no field SOURCE_EXACT, semantics UNRESOLVED."""
        lines = c["invoice"]["lines"]
        self.assertEqual(len([ln for ln in lines if ln.get("candidate")]), n)
        for ln in lines:
            if ln.get("candidate"):
                self.assertEqual(ln["semantic_status"], "UNRESOLVED")
                self.assertTrue(all(f["status"] != "SOURCE_EXACT" and f["semantic_status"] == "UNRESOLVED"
                                    for f in ln["fields"].values()), ln)

    def restricted(self, c):
        for scope, status, auth in checks(c):
            if not scope.startswith("line "):
                self.assertFalse(status in DONE or auth == "AUTHORIZED", (scope, status, auth))

    def contained(self, c, parent_texts, gef_values=None):
        """Context kept (exact cells, UNRESOLVED group), no dependent authority anywhere downstream."""
        self.assertEqual(authorized(c), [])
        self.restricted(c)
        groups = [g for t in c["full_extraction"]["tables"] for g in t["quality"].get("header_groups") or []]
        self.assertTrue(groups, "the preceding row is retained as header context")
        self.assertEqual([x["text"] for x in groups[0]["cells"]], parent_texts)
        self.assertEqual(groups[0]["status"], "UNRESOLVED")
        for f in c["facts"]:
            if f["key"].startswith("label.") and f["ref"].get("line") is not None:
                text = f["ref"].get("excerpt") or ""
                if all(p in text for p in parent_texts):
                    self.assertEqual(f["status"], "REQUIRES_REVIEW", f)
        ev = gef_facts(c)
        self.assertEqual([f for f in ev if f["fact_key"] in SUPPORTED_ROLES and f["verification_state"] == "SOURCE_EXACT"], [])
        for text in gef_values or parent_texts:         # the original source evidence survives in GEF
            self.assertTrue(any(str(f["value"]) == text for f in ev), text)
        return groups[0]


class A_ExactWitness(Base):
    def test_1_unmerged_gross_zorvex(self):
        p = book("unmerged.xlsx", BASE + [["Gross", "Zorvex"]] + ROWS)
        c = card(p)
        g = self.contained(c, ["Gross", "Zorvex"])
        self.assertEqual([x["col_span"] for x in g["cells"]], [1, 1], "native single-column spans kept")
        self.assertEqual([x["cell"] for x in g["cells"]], ["A4", "B4"], "native coordinates kept")
        lab = [f for f in c["facts"] if f["key"] == "label.gross"]
        self.assertEqual([(f["value"], f["status"], f["semantic_status"]) for f in lab],
                         [("Zorvex", "REQUIRES_REVIEW", "UNRESOLVED")])
        self.assertIn("HEADER_CONTEXT_ROW", lab[0]["basis"])
        # every item cell stays exact source evidence under its candidate label, with its semantics withheld
        t = [t for t in loader_tables(p) if t.quality.get("header_groups")][0]
        cells = [cl for r in t.rows[t.header_row + 1:] for cl in r if cl.text]
        self.assertEqual([cl.text for cl in cells], ["1", "Bearing", "2", "9", "9", "2", "Washer", "4", "9", "9"])
        self.assertTrue(all(cl.semantic_status == "UNRESOLVED" for cl in cells))
        self.assertFalse(hasattr(tables, "_metadata_line"), "rules 1.17: no punctuation / shape metadata predicate")


def loader_tables(p):
    return tables.extract_tables(loader.load_document(str(p), ocr_reader=lambda _: None))


class B_GroupedWitnesses(Base):
    WITNESSES = dict(adjacent_merged=(["Gross", "Zorvex"], ["B4:E4"]),
                     single_parent_col0=(["CGST"], ["A4:E4"]),
                     long_parent=([None, None, None, "Central goods and services tax component"], ["D4:E4"]),
                     digit_parent=([None, None, None, "CGST section 9"], ["D4:E4"]))

    def test_2_3_four_previous_witnesses_stay_contained(self):
        for name, (parent, merge) in self.WITNESSES.items():
            c = card(book(name + ".xlsx", BASE + [parent] + ROWS, merge))
            self.contained(c, [x for x in parent if x])


class C_AmbiguousRows(Base):
    def test_4_two_ordinary_text_cells(self):
        self.contained(card(book("goods_value.xlsx", BASE + [["Goods", "Value"]] + ROWS)), ["Goods", "Value"])

    def test_5_two_cell_rows_with_figures(self):
        for name, row in (("gross18", ["Gross", "18"]), ("total_code", ["Total", "A-19"])):
            c = card(book(name + ".xlsx", BASE + [row] + ROWS))
            self.contained(c, [str(x) for x in row])
            self.assertFalse([f for f in c["facts"] if f["key"].startswith("total.") and f["status"] == "SOURCE_EXACT"])

    def test_6_parents_resembling_metadata(self):
        for name, row, key in (("currency", ["Currency", "INR"], "currency"),
                               ("invno", ["Invoice No", "NEW-1"], "invoice_number"),
                               ("invdate", ["Invoice Date", "01-02-2026"], "invoice_date")):
            c = card(book(name + ".xlsx", [["TAX INVOICE"], []] + [row] + ROWS))
            self.contained(c, row)
            h = c["invoice"]["header"].get(key)
            self.assertTrue(h, key)
            self.assertEqual((h["value"], h["status"], h["semantic_status"]), (row[1], "REQUIRES_REVIEW", "UNRESOLVED"))
            ev = [f for f in gef_facts(c) if f["fact_key"] == "docint." + key]
            self.assertTrue(ev and all(f["verification_state"] != "SOURCE_EXACT" for f in ev), key)


class D_SupportedControls(Base):
    def test_7_source_declared_metadata_is_now_contained(self):
        # rules 1.17: was the 1.16 positive control (AUTHORIZED MISMATCH / PASS, positive_metadata_rows [1]); the colon
        # never grants authority now. Original assertions preserved in the review package's pre_edit copy + register.
        c = card(book("xl92.xlsx", [["TAX INVOICE"], ["Invoice No:", "XL-92"],
                                    ["Description", "Quantity", "Rate", "Amount"], ["Bearing", 2, 50, 101]]))
        self.contained(c, ["Invoice No:", "XL-92"])
        self.assertEqual(checks(c)[:1], [("line 1", "NOT_CHECKABLE", "UNRESOLVED")])
        self.assertEqual(diagnostics(c)[:1], [("line 1", "UNVERIFIED_DIAGNOSTIC", "MISMATCH")])
        self.assertEqual(c["invoice"]["header"]["invoice_number"]["status"], "REQUIRES_REVIEW")
        c = card(book("cur_decl.xlsx", [["TAX INVOICE"], ["Currency:", "INR"],
                                        ["S.No", "Description", "Quantity", "Rate per piece", "Amount"],
                                        [1, "Bearing", "2 pcs", 30, 60], [2, "Washer", "4 pcs", 5, 20]]))
        self.contained(c, ["Currency:", "INR"])
        self.assertEqual(diagnostics(c), [("line 1", "UNVERIFIED_DIAGNOSTIC", "PASS"),
                                          ("line 2", "UNVERIFIED_DIAGNOSTIC", "PASS")])
        q = [t["quality"] for t in c["full_extraction"]["tables"]][0]
        self.assertNotIn("positive_metadata_rows", q)
        self.assertEqual(c["invoice"]["header"]["currency"]["status"], "REQUIRES_REVIEW")
        self.candidates(c, 2)

    def test_8_9_10_ordinary_table_pass_and_mismatch(self):
        # rules 1.17: the supported control is a table OPENING its sheet (no preceding row at all); invoice
        # particulars follow it. (1.16 used BASE + blank above the labels -- now external context, withheld.)
        c = card(book("plain.xlsx", [ROWS[0], [1, "Bearing", 2, 9, 18], [2, "Washer", 4, 9, 9], [],
                                     ["TAX INVOICE"], ["Invoice No:", "NEW-1"], ["GSTIN:", "27AAACO1234F1Z5"]]))
        # ORIGINAL: [("line 1", "PASS", "AUTHORIZED"), ("line 2", "MISMATCH", "AUTHORIZED")] (rules 1.19: withdrawn by
        # the registered item-text restriction alone; PASS / MISMATCH kept as the diagnostic)
        self.assertEqual([(x["scope"],) + line_reading(x) for x in c["invoice"]["checks"] if x["scope"].startswith("line ")],
                         [("line 1", "PASS", "ITEM_TEXT_WITHDRAWN"), ("line 2", "MISMATCH", "ITEM_TEXT_WITHDRAWN")])
        self.assertFalse([t for t in c["full_extraction"]["tables"] if t["quality"].get("header_groups")])
        ev = gef_facts(c)
        self.assertTrue([f for f in ev if f["fact_key"] == "docint.line.rate" and f["verification_state"] == "SOURCE_EXACT"])
        self.restricted(c)
        c = card(text("open.txt", "S.No | Description | Qty | Rate | Amount\n1 | Bearing | 2 | 9 | 18\n"
                                  "2 | Washer | 4 | 9 | 30\n\nTAX INVOICE\nInvoice No: Q-1\n"))
        # ORIGINAL: [("line 1", "PASS", "AUTHORIZED"), ("line 2", "MISMATCH", "AUTHORIZED")] (rules 1.19: withdrawn by
        # the registered item-text restriction alone; PASS / MISMATCH kept as the diagnostic)
        self.assertEqual([(x["scope"],) + line_reading(x) for x in c["invoice"]["checks"] if x["scope"].startswith("line ")],
                         [("line 1", "PASS", "ITEM_TEXT_WITHDRAWN"), ("line 2", "MISMATCH", "ITEM_TEXT_WITHDRAWN")])
        self.restricted(c)


class E_Accountability(Base):
    def test_11_context_and_dependents_accounted(self):
        c = card(book("acct.xlsx", BASE + [["Gross", "Zorvex"]] + ROWS))
        ledger = c["full_extraction"]["source_accounting"]
        text = json.dumps(ledger)
        rows = {e["excerpt"]: e for e in ledger["entries"] if e["ref"].get("table_id")}
        self.assertEqual(rows["Gross | Zorvex"]["materiality"], "POTENTIALLY_MATERIAL_UNRESOLVED")
        for ex in ("1 | Bearing | 2 | 9 | 9", "2 | Washer | 4 | 9 | 9"):
            self.assertEqual((rows[ex]["materiality"], rows[ex]["structural"]),
                             ("POTENTIALLY_MATERIAL_UNRESOLVED", "GROUPED_HEADER_UNRESOLVED"), ex)
        self.assertEqual(len(ledger["unresolved"]), 3)
        self.assertTrue(ledger["invariants"]["every_line_once"])
        doc = loader.load_document(str(T / "acct.xlsx"), ocr_reader=lambda _: None)
        src = [str(v) for g in doc["grids"] for r in g["rows"] for _, v in r if v not in (None, "")]
        self.assertTrue({"Gross", "Zorvex", "Bearing", "Washer"} <= set(src), "original evidence retained")


class H_ExemptionRemoval(Base):
    """rules 1.17: no punctuation, layout segmentation or file kind re-opens the exemption."""

    def test_13_punctuation_variants_xlsx(self):
        for name, row in (("colon", ["Gross:", "Zorvex"]), ("fullwidth", ["Gross\uff1a", "Zorvex"]),
                          ("semicolon", ["Gross;", "Zorvex"]), ("dash", ["Gross -", "Zorvex"]),
                          ("cur_colon", ["Currency:", "INR"]), ("cur", ["Currency", "INR"])):
            c = card(book("p_%s.xlsx" % name, BASE + [row] + ROWS))
            self.contained(c, row)
            self.assertEqual(diagnostics(c), [("line 1", "UNVERIFIED_DIAGNOSTIC", "MISMATCH"),
                                              ("line 2", "UNVERIFIED_DIAGNOSTIC", "MISMATCH")], name)
            self.candidates(c, 2)
            # the CANDIDATE label reading never depends on punctuation: colon / full-width colon / semicolon / dash
            # give the same reading as the bare label
            # ORIGINAL: semicolon / dash were not asserted ("a semicolon / dash is not a label separator and gives none")
            want = {"cur_colon": [("label.currency", "INR")], "cur": [("label.currency", "INR")]}.get(name, [("label.gross", "Zorvex")])
            if want is not None:
                got = [(f["key"], f["value"], f["status"], f["semantic_status"]) for f in c["facts"] if f["key"].startswith("label.")]
                self.assertEqual(got, [(k, v, "REQUIRES_REVIEW", "UNRESOLVED") for k, v in want], name)

    def test_14_plain_line_above_text_table(self):
        for name, line in (("gross", "Gross: Zorvex"), ("gstin", "GSTIN: 27AAACO1234F1Z5")):
            c = card(text("pl_%s.txt" % name, "TAX INVOICE\n%s\nS.No | Description | Qty | Rate | Amount\n"
                                              "1 | Bearing | 2 | 9 | 18\n2 | Washer | 4 | 9 | 30\n" % line))
            self.contained(c, [line], [line.split(": ")[1]])     # a plain line reaches GEF as its label reading
            self.assertIn(line, json.dumps(c["full_extraction"]["source_accounting"]))
            self.assertEqual(diagnostics(c), [("line 1", "UNVERIFIED_DIAGNOSTIC", "PASS"),
                                              ("line 2", "UNVERIFIED_DIAGNOSTIC", "MISMATCH")])
            self.candidates(c, 2)
            self.assertFalse([f for f in gef_facts(c) if f["verification_state"] == "SOURCE_EXACT"
                              and f["fact_key"].startswith(("docint.label.", "docint.line."))])

    def test_15_blank_separated_parent_xlsx_and_csv(self):
        c = card(book("blank.xlsx", [["TAX INVOICE"], ["Gross", "Zorvex"], []] + ROWS))
        self.contained(c, ["Gross", "Zorvex"])
        c = card(text("blank.csv", "TAX INVOICE\nGross,Zorvex\n\nS.No,Description,Qty,Rate,Amount\n"
                                   "1,Bearing,2,9,18\n2,Washer,4,9,30\n"))
        self.contained(c, ["Gross", "Zorvex"])
        self.assertEqual([f["status"] for f in c["facts"] if f["key"] == "label.gross"], ["REQUIRES_REVIEW"])
        self.candidates(c, 2)


class F_Consumers(Base):
    def test_12_http_store_compact_chat_reader(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from components.document_analysis import build_view
        tmp = Path(tempfile.mkdtemp(prefix="docint_fmc_http_"))
        case = tmp / "uploads" / "fmc-parent"
        case.mkdir(parents=True)
        src = book("http_parent.xlsx", BASE + [["Gross", "Zorvex"]] + ROWS)
        shutil.copy2(src, case / src.name)
        before = hashlib.sha256((case / src.name).read_bytes()).hexdigest()
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, UPLOAD_DIR=str(tmp / "uploads"), DOCINT_DIR=str(tmp / "docint")), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider:
            with TestClient(app) as client:
                full = client.get("/docint/fmc-parent/document", params=dict(name=src.name))
                bulk = client.get("/docint/fmc-parent", params=dict(persist=False))
                stored = client.get("/docint/fmc-parent")
            self.assertEqual((full.status_code, bulk.status_code, stored.status_code), (200, 200, 200))
            c = full.json()
            persisted = json.loads(Path(service.store_path("fmc-parent")).read_text(encoding="utf-8"))
        self.assertEqual(provider.call_count, 0)
        self.assertEqual(before, hashlib.sha256((case / src.name).read_bytes()).hexdigest())
        self.contained(c, ["Gross", "Zorvex"])
        for blob in (bulk.json(), stored.json(), persisted):
            self.assertNotIn('"AUTHORIZED"', json.dumps([x for x in json.loads(json.dumps(blob, default=str)).get("cards", [])
                                                        for x in (x.get("invoice") or {}).get("checks", [])
                                                        if x.get("status") in DONE]) if isinstance(blob, dict) and "cards" in blob else "")
            ev = blob.get("evidence_facts") or []
            self.assertFalse([f for f in ev if f["fact_key"] in SUPPORTED_ROLES and f["verification_state"] == "SOURCE_EXACT"])
            self.assertFalse([f for f in ev if f["fact_key"] == "docint.label.gross" and f["verification_state"] == "SOURCE_EXACT"])
        stored_cards = [d["card"] for d in persisted["documents"].values()]
        self.assertTrue(stored_cards and all(x["rules_version"] == "docint-rules-1.27" for x in stored_cards))  # rules 1.19 version pin, was "docint-rules-1.18"; rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual([x for sc in stored_cards for x in authorized(sc)], [])
        compact = service.card_view(c)
        self.assertNotIn("invoice", compact)
        self.assertFalse([f for f in compact["key_facts"] if f.get("key") == "label.gross" and f.get("status") == "SOURCE_EXACT"])
        self.assertGreater(compact["evidence_authority"]["source_regions"]["potentially_material_unresolved"], 0)
        summary = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.assertNotIn("do not reconcile", summary)
        view = build_view(c)
        local = {"unverified diagnostic - not a verification"}
        self.assertTrue(all(x["result"] in local for x in view["checks"]), view["checks"])
        self.assertFalse([x for x in view["particulars"] if x["field"].lower().startswith("gross")
                          and "review" not in str(x).lower() and "unresolved" not in str(x).lower()])


class G_Versions(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(schemas.DOCINT_RULES_VERSION, "docint-rules-1.27")  # rules 1.19 version pin, was "docint-rules-1.18"; rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual(tables.EXTRACTOR_VERSION, "docint-tables-1.20")  # P2.1 version pin, was "docint-tables-1.16"; P2.1 conservative closure version pin, was "docint-tables-1.17"; universal analyser D-001 version pin, was "docint-tables-1.18"; universal analyser final closure D-002 version pin, was "docint-tables-1.19"
        self.assertEqual(invoice.PARSER_VERSION, "docint-invoice-1.21")  # rules 1.19 version pin, was "docint-invoice-1.19"; rules 1.20 version pin, was "docint-invoice-1.20"
        self.assertEqual(loader.EXTRACTOR_VERSION, "docint-loader-1.12")  # P2.1 version pin, was "docint-loader-1.5"; P2.1 closure version pin, was "docint-loader-1.6"; P2.1 conservative closure version pin, was "docint-loader-1.7"; P2.2 version pin, was "docint-loader-1.8"; P2.2 targeted closure version pin, was "docint-loader-1.9"; P2.2 final geometry closure version pin, was "docint-loader-1.10"; universal analyser D-003 version pin, was "docint-loader-1.11"
        self.assertEqual(gef.GEF_ADAPTER_VERSION, "docint-gef-1.7")  # P2.1 version pin, was "docint-gef-1.2"; P2.2 version pin, was "docint-gef-1.3"; P2.3 version pin, was "docint-gef-1.4"; P2.3 strict-equivalence version pin, was "docint-gef-1.5"; P2.3 positive-evidence version pin, was "docint-gef-1.6"


if __name__ == "__main__":
    unittest.main(verbosity=2)
