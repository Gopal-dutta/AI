"""DOCINT-P1 consumed-source accountability closure (rules 1.19), offline.

P1-BOUNDED-B1: a wrapped description continuation ('assembly; rebate pending', cell B under the item row) was appended
to the line's description and to `consumed_refs`, but `_item_scope` read a consumed ref's text from the line's MAPPED
fields only -- the continuation has none, the empty fallback looked closed, the cell was consumed and its pending rebate
left accountability: the open table authorized PASS, the candidate line listed no independent dependency.

Rules 1.19: (1) every consumed ref is judged on its OWN source cell text (the open continuation stays its own UNRESOLVED
unit, an independent blocker of the line); (2) FINAL CAPABILITY RESTRICTION -- consuming an item TEXT cell is
extraction, never financial resolution: no structural boundary separates 'Bearing' from 'Bearing rebate pending', so
every line's arithmetic is withheld (`ITEM_TEXT_FINANCIAL_CONTENT_UNESTABLISHED` units), its numerical comparison kept
as an UNVERIFIED_DIAGNOSTIC; extraction, item association and coverage are unchanged. No provider, no network, temp
files only.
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
sys.path.insert(0, str(ROOT / "tools"))

import openpyxl  # noqa: E402

from backend.docint import analysis, chat, gef, invoice, loader, schemas, service  # noqa: E402
from _docint_restricted import context_blockers, context_relation, item_text_restricted  # noqa: E402

HEAD = ["S.No", "Description", "Qty", "Rate", "Amount"]
CONTEXT = [["TAX INVOICE"], ["Gross:", "Zorvex"]]
TAIL = [[], ["TAX INVOICE"]]
MATERIAL = [None, "assembly; rebate pending", None, None, None]
ITEM = [1, "Bearing", 2, 500, 1000]
AUTH = {"AUTHORIZED", "PASS", "PASS_ROUNDED", "MISMATCH"}
R = invoice.ITEM_TEXT_RESTRICTION


def walk(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield path + "/" + str(k), k, v
            yield from walk(v, path + "/" + str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from walk(v, "%s[%d]" % (path, i))


def authority(blob):
    """Every authority-bearing status, every hypothetical record."""
    return [(p, v) for p, k, v in walk(blob) if (k == "status" and v in AUTH) or k in ("if_confirmed", "calc_cf")]


class ConsumedSource(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="docint_consumed_"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def book(self, name, rows):
        wb = openpyxl.Workbook()
        ws = wb.active
        for r in rows:
            ws.append(r)
        p = self.tmp / (name + ".xlsx")
        wb.save(p)
        return p

    def card(self, name, rows):
        return analysis.analyse_document(loader.load_document(str(self.book(name, rows)), ocr_reader=lambda _: None))

    @staticmethod
    def line(c):
        (k,) = [k for k in c["invoice"]["checks"] if k["scope"].startswith("line")]
        return k

    def withheld(self, c):
        k = self.line(c)
        self.assertEqual((k["status"], k["authorization"]["status"], k["authorization"]["blockers"]),
                         ("NOT_CHECKABLE", "UNRESOLVED", ["LINE_SOURCE_UNRESOLVED", "LINE_ARITHMETIC_AUTHORITY_RESTRICTED"]))  # rules 1.20: the unconditional line capability restriction sits beside the independent blocker; ORIGINAL: == ["LINE_SOURCE_UNRESOLVED"]
        self.assertEqual(c["invoice"]["calculation_authorization"]["LINE_ARITHMETIC"]["status"], "UNRESOLVED")
        self.assertEqual(authority(c), [])
        return k

    def independent(self, k):
        return [u for u in k["authorization"]["unresolved_units"] if not u.startswith(R)]

    def diagnostic(self, k, rel="PASS", expected="1000", stated="1000", diff="0"):
        d = k["diagnostic"]
        self.assertEqual((d["kind"], d["computed_relation"], d["expected"], d["stated"], d["difference"]),
                         ("UNVERIFIED_DIAGNOSTIC", rel, expected, stated, diff))
        self.assertTrue(d["math_inputs"] and d["targets"])
        self.assertIn("not a verification", d["note"])

    def extraction(self, c, desc, cells):
        (ln,) = c["invoice"]["lines"]
        self.assertEqual(ln["fields"]["description"]["value"], desc)
        got = [(r["cell"], r["excerpt"]) for r in ln["refs"]]
        for cell in cells:
            self.assertIn(cell, got)

    # -- the exact reviewer witness and its paired open table ------------------------------------------------------
    def test_01_wrapped_material_candidate(self):
        c = self.card("wm_ctx", CONTEXT + [HEAD, ITEM, MATERIAL])
        k = self.withheld(c)
        self.extraction(c, "Bearing assembly; rebate pending", [("B4", "Bearing"), ("B5", "assembly; rebate pending")])
        self.assertIn("rebate pending", json.dumps(k["authorization"]["reasons"]))
        self.assertTrue(any("assembly; rebate pending" in u for u in self.independent(k)), k["authorization"])
        h = k["diagnostic"]["header_context"]
        self.assertEqual(h["status"], "UNRESOLVED")
        self.assertTrue(any("rebate pending" in u and not u.startswith(R) for u in h["independent_dependencies"]))
        self.assertFalse(item_text_restricted(k))
        self.assertEqual(context_relation(k), "NOT_CHECKABLE")
        self.assertIn("LINE_SOURCE_UNRESOLVED", context_blockers(k))
        self.diagnostic(k)

    def test_02_wrapped_material_open_table(self):
        c = self.card("wm_open", [HEAD, ITEM, MATERIAL] + TAIL)
        k = self.withheld(c)
        self.extraction(c, "Bearing assembly; rebate pending", [("B2", "Bearing"), ("B3", "assembly; rebate pending")])
        self.assertTrue(any("assembly; rebate pending" in u for u in self.independent(k)), k["authorization"])
        self.assertNotIn("header_context", k["diagnostic"])
        self.assertFalse(item_text_restricted(k))
        self.assertEqual(context_relation(k), "NOT_CHECKABLE")
        # the open continuation is its own unresolved unit of the item region (source identity kept)
        cov = c["invoice"]["item_coverage"]
        self.assertTrue(any("rebate pending" in (r.get("text") or "") for r in cov["unresolved_rows"]), cov)
        self.diagnostic(k)

    # -- the mapped-description witness ----------------------------------------------------------------------------
    def test_03_mapped_material_description(self):
        for name, prefix, tail in (("mm_ctx", CONTEXT, []), ("mm_open", [], TAIL)):
            c = self.card(name, prefix + [HEAD, [1, "Bearing rebate pending", 2, 500, 1000]] + tail)
            k = self.withheld(c)
            self.extraction(c, "Bearing rebate pending", [])
            self.assertIn("Bearing rebate pending", json.dumps(k["authorization"]["reasons"]))
            self.assertTrue(any("Bearing rebate pending" in u for u in k["authorization"]["unresolved_units"]))
            # no structural boundary separates the clause inside a mapped description: it is held by the
            # registered restriction unit that names the exact source text (runtime authority withheld above)
            self.assertTrue(item_text_restricted(k))
            if prefix:
                deps = k["diagnostic"]["header_context"]["independent_dependencies"]
                self.assertTrue(any("rebate pending" in u and u.startswith(R) for u in deps))
            self.diagnostic(k)

    # -- previously corrected P1-FINAL-B1 witness stays contained --------------------------------------------------
    def test_04_pending_adjustment_contained(self):
        for name, prefix, tail, rate, amt in (("b1_ctx", CONTEXT, [], 9, 18), ("b1_open", [], TAIL, 9, 18),
                                              ("b1_500", CONTEXT, [], 500, 1000)):
            c = self.card(name, prefix + [HEAD + ["Adjustment"], [1, "Bearing", 2, rate, amt, "pending"]] + tail)
            k = self.withheld(c)
            self.assertTrue(any("'pending'" in u for u in self.independent(k)), k["authorization"])
            self.assertFalse(item_text_restricted(k))
            self.assertEqual(context_relation(k), "NOT_CHECKABLE")
            self.diagnostic(k, expected=str(amt), stated=str(amt))

    # -- ordinary controls: the deliberate, registered authority withdrawal -----------------------------------------
    def test_05_ordinary_wrapped_continuation_abstains_extraction_kept(self):
        for name, prefix, tail, cells in (("ow_ctx", CONTEXT, [], [("B5", "assembly")]),
                                          ("ow_open", [], TAIL, [("B3", "assembly")])):
            c = self.card(name, prefix + [HEAD, ITEM, [None, "assembly", None, None, None]] + tail)
            k = self.withheld(c)
            self.extraction(c, "Bearing assembly", cells)
            self.assertEqual(self.independent(k), [])          # no false independent blocker
            self.assertTrue(item_text_restricted(k))
            self.assertEqual(context_relation(k), "PASS")      # numerical reading only
            self.diagnostic(k)

    def test_06_plain_open_pass_and_mismatch_are_diagnostics(self):
        for row, rel, diff in ((ITEM, "PASS", "0"), ([1, "Bearing", 2, 500, 1001], "MISMATCH", "1")):
            c = self.card("plain_" + rel, [HEAD, row] + TAIL)
            k = self.withheld(c)
            self.assertTrue(item_text_restricted(k))
            self.diagnostic(k, rel, stated=str(row[4]), diff=diff)

    def test_07_no_unresolved_adjustment_becomes_zero(self):
        c = self.card("missing", [HEAD, [1, "Bearing", 2, 500, None], [None, "assembly; rebate pending", None, None, None]]
                      + TAIL)
        for k in [k for k in c["invoice"]["checks"] if k["scope"].startswith("line")]:
            self.assertNotIn(k["status"], AUTH)
            self.assertNotEqual((k.get("diagnostic") or {}).get("stated"), "0")
        self.assertEqual(authority(c), [])

    def test_08_consumers_carry_no_authority(self):
        c = self.card("cons", CONTEXT + [HEAD, ITEM, MATERIAL])
        self.assertEqual(authority(service.card_view(c)), [])
        ev = [x.to_dict() if hasattr(x, "to_dict") else x for x in gef.case_evidence([c], "cs")["facts"]]
        self.assertEqual([f for f in ev if str(f.get("fact_key", "")).startswith("docint.line")
                          and f.get("verification_state") == "SOURCE_EXACT"], [])
        text = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.assertNotIn("if_confirmed", text)
        self.assertNotIn("AUTHORIZED", text.replace("UNAUTHORIZED", ""))

    def test_09_stale_rules_card_not_served_refresh_replaces_reuse(self):
        case = self.tmp / "case"
        case.mkdir()
        src = self.book("stale_src", [HEAD, ITEM, MATERIAL] + TAIL)
        shutil.copy2(src, case / src.name)
        docs = [dict(name=src.name, path=str(case / src.name), sha256=loader._sha256(str(case / src.name)))]
        with patch.dict(os.environ, DOCINT_DIR=str(self.tmp / "docint")):
            with patch.object(service, "DOCINT_RULES_VERSION", "docint-rules-1.18"), \
                    patch.object(invoice, "PARSER_VERSION", "docint-invoice-1.19"):
                service.analyse_documents("cs-stale", docs, ocr_reader=lambda _: None)
            path = Path(service.store_path("cs-stale"))
            stored = json.loads(path.read_text(encoding="utf-8"))
            # plant the withdrawn rules-1.18 authority over the material continuation in the stale card
            for rec in stored["documents"].values():
                for k in rec["card"]["invoice"]["checks"]:
                    if k["scope"].startswith("line"):
                        k["status"], k["authorization"] = "PASS", dict(scope="LINE_ARITHMETIC", status="AUTHORIZED",
                                                                       blockers=[], reasons=[])
            path.write_text(json.dumps(stored), encoding="utf-8")
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            ro = service.analyse_documents("cs-stale", docs, persist=False, ocr_reader=lambda _: None)
            self.assertEqual(before, hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(ro["stats"]["analysed"], [src.name])
            self.assertEqual(authority(ro["cards"]), [])
            rw = service.analyse_documents("cs-stale", docs, ocr_reader=lambda _: None)
            self.assertEqual(authority(rw["cards"]), [])
            after = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(after["rules_version"], schemas.DOCINT_RULES_VERSION)
            self.assertEqual(authority(after["documents"]), [])
            again = service.analyse_documents("cs-stale", docs, ocr_reader=lambda _: None)
            self.assertEqual(again["stats"]["reused"], [src.name])

    def test_10_versions(self):
        self.assertEqual(schemas.DOCINT_RULES_VERSION, "docint-rules-1.27")  # rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual(invoice.PARSER_VERSION, "docint-invoice-1.21")  # rules 1.20 version pin, was "docint-invoice-1.20"
        src = (ROOT / "backend" / "docint" / "invoice.py").read_text(encoding="utf-8")
        self.assertNotIn("if_confirmed", src)


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=2).result
    print("RESULT: %d tests, %d failures, %d errors" % (result.testsRun, len(result.failures), len(result.errors)))
    sys.exit(0 if result.wasSuccessful() else 1)
