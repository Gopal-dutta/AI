"""DOCINT-P1 final counterfactual authority removal (rules 1.18), offline.

P1-FINAL-B1: a candidate line under unresolved header context ('Gross: | Zorvex' above the labels) whose own row also
holds 'pending' under an unmapped 'Adjustment' column. Rules 1.17 ran a second, hypothetical gate
(`header_context.if_confirmed`) that reported PASS / AUTHORIZED with no blockers -- the pending cell was lost. Rules
1.18 withdraws hypothetical authorization: no `if_confirmed`, no authority-bearing status inside any header-context
record, the pending cell stays one of the line's CURRENT reasons and an independent dependency, the numerical
comparison stays an UNVERIFIED_DIAGNOSTIC, and genuine open-table PASS / MISMATCH stay authorized. No provider, no
network, temp files only.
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

import openpyxl  # noqa: E402

from backend.docint import analysis, chat, gef, invoice, loader, schemas, service  # noqa: E402
sys.path.insert(0, str(ROOT / "tools"))  # rules 1.19
from _docint_restricted import item_text_restricted  # noqa: E402  (rules 1.19)

HEAD = ["S.No", "Description", "Qty", "Rate", "Amount"]
AUTH = {"AUTHORIZED", "PASS", "PASS_ROUNDED", "MISMATCH"}
CONTEXT = [["TAX INVOICE"], ["Gross:", "Zorvex"]]


def walk(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield path + "/" + str(k), k, v
            yield from walk(v, path + "/" + str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from walk(v, "%s[%d]" % (path, i))


def hypothetical(blob):
    """Every `if_confirmed` key and every authority-bearing status inside a header-context record."""
    return ([p for p, k, _ in walk(blob) if k == "if_confirmed"]
            + [(p, v) for p, k, v in walk(blob) if "header_context" in p and k == "status" and v in AUTH])


class CounterfactualRemoval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="docint_cf_"))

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
    def lines(c):
        return [k for k in (c.get("invoice") or {}).get("checks", []) if k["scope"] != "document"]

    def withheld(self, c):
        ls = self.lines(c)
        self.assertTrue(ls)
        for k in ls:
            self.assertEqual((k["status"], k["authorization"]["status"]), ("NOT_CHECKABLE", "UNRESOLVED"))
        self.assertEqual(c["invoice"]["calculation_authorization"]["LINE_ARITHMETIC"]["status"], "UNRESOLVED")
        self.assertEqual(hypothetical(c), [])
        return ls

    def test_01_exact_witness_no_hypothetical_authority_pending_kept(self):
        c = self.card("w_context", CONTEXT + [HEAD + ["Adjustment"], [1, "Bearing", 2, 9, 18, "pending"]])
        (k,) = self.withheld(c)
        self.assertIn("pending", json.dumps(k["authorization"]["reasons"]))
        h = k["diagnostic"]["header_context"]
        self.assertEqual((h["withheld"], h["status"], h["kind"]), (True, "UNRESOLVED", "UNVERIFIED_DIAGNOSTIC"))
        self.assertNotIn("if_confirmed", h)
        self.assertTrue(any("pending" in r for r in h["independent_dependencies"]))
        self.assertEqual(h["unresolved_dependencies"], k["authorization"]["blockers"])
        sc = c["invoice"]["calculation_authorization"]["LINE_ARITHMETIC"]["header_context"]
        self.assertEqual(sc["status"], "UNRESOLVED")
        self.assertTrue(any("pending" in r for r in sc["independent_dependencies"]["line 1"]))

    def test_02_paired_open_table_control_unresolved(self):
        c = self.card("w_open", [HEAD + ["Adjustment"], [1, "Bearing", 2, 9, 18, "pending"], [], ["TAX INVOICE"]])
        (k,) = self.withheld(c)
        self.assertIn("pending", json.dumps(k["authorization"]["reasons"]))
        self.assertNotIn("header_context", k["diagnostic"])

    def test_03_numerical_diagnostic_preserved_not_verification(self):
        c = self.card("w_500", CONTEXT + [HEAD + ["Adjustment"], [1, "Bearing", 2, 500, 1000, "pending"]])
        (k,) = self.withheld(c)
        d = k["diagnostic"]
        self.assertEqual((d["kind"], d["computed_relation"], d["expected"], d["stated"], d["difference"]),
                         ("UNVERIFIED_DIAGNOSTIC", "PASS", "1000", "1000", "0"))
        self.assertTrue(d["math_inputs"] and d["targets"])
        self.assertIn("not a verification", d["note"])
        self.assertTrue(any("pending" in r for r in d["header_context"]["independent_dependencies"]))
        # a missing operand is never invented
        m = self.card("w_missing", CONTEXT + [HEAD, [1, "Bearing", 2, 500, None]])
        for x in self.lines(m):
            self.assertNotEqual(x["status"], "PASS")
            self.assertNotEqual((x["diagnostic"] or {}).get("stated"), "0")
        self.assertEqual(hypothetical(m), [])

    def test_04_context_only_line_lists_no_independent_dependency(self):
        c = self.card("w_clean", CONTEXT + [HEAD, [1, "Bearing", 2, 9, 18]])
        (k,) = self.withheld(c)
        # ORIGINAL: independent_dependencies == [] (rules 1.19: the list also carries the registered item-text
        # restriction entries; no OTHER dependency may appear)
        self.assertEqual([u for u in k["diagnostic"]["header_context"]["independent_dependencies"]
                          if not u.startswith(invoice.ITEM_TEXT_RESTRICTION)], [])
        self.assertEqual(k["diagnostic"]["computed_relation"], "PASS")

    def test_05_genuine_current_pass_and_mismatch(self):
        for row, rel in (([1, "Bearing", 2, 9, 18], "PASS"), ([1, "Bearing", 2, 9, 19], "MISMATCH")):
            c = self.card("open_" + rel, [HEAD, row, [], ["TAX INVOICE"]])
            (k,) = self.lines(c)
            # ORIGINAL: (status, authorization) == (rel, "AUTHORIZED") and LINE_ARITHMETIC "AUTHORIZED" (rules 1.19:
            # line authority withdrawn by the registered item-text restriction alone; the numerical relation is kept)
            self.assertTrue(item_text_restricted(k))
            self.assertEqual(k["diagnostic"]["computed_relation"], rel)
            self.assertEqual(c["invoice"]["calculation_authorization"]["LINE_ARITHMETIC"]["status"], "UNRESOLVED")
            self.assertEqual(hypothetical(c), [])
            # document-wide verification stays restricted
            for d in (x for x in c["invoice"]["checks"] if x["scope"] == "document"):
                self.assertNotEqual(d["authorization"].get("status"), "AUTHORIZED")

    def test_06_mixed_open_table_keeps_individual_authority(self):
        c = self.card("mixed", [HEAD + ["Adjustment"], [1, "Bearing", 2, 9, 18, ""], [2, "Washer", 4, 9, 36, "pending"],
                                [], ["TAX INVOICE"]])
        got = {k["scope"]: (k["status"], k["authorization"]["status"]) for k in self.lines(c)}
        # ORIGINAL: line 1 ("PASS", "AUTHORIZED") (rules 1.19: withdrawn by the registered restriction alone, its PASS
        # kept as the diagnostic); line 2 keeps its INDEPENDENT pending blocker
        self.assertEqual(got, {"line 1": ("NOT_CHECKABLE", "UNRESOLVED"), "line 2": ("NOT_CHECKABLE", "UNRESOLVED")})
        k1, k2 = sorted(self.lines(c), key=lambda k: k["scope"])
        self.assertTrue(item_text_restricted(k1))
        self.assertEqual(k1["diagnostic"]["computed_relation"], "PASS")
        self.assertFalse(item_text_restricted(k2))
        self.assertTrue(any("pending" in u and not u.startswith(invoice.ITEM_TEXT_RESTRICTION)
                            for u in k2["authorization"]["unresolved_units"]))

    def test_07_formula_restriction_kept_with_context(self):
        p = self.tmp / "formula.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        for r in CONTEXT + [HEAD, [1, "Bearing", 2, 9, "=C4*D4"]]:
            ws.append(r)
        wb.save(p)
        c = analysis.analyse_document(loader.load_document(str(p), ocr_reader=lambda _: None))
        self.assertEqual(hypothetical(c), [])
        for k in self.lines(c):
            self.assertNotEqual(k["authorization"].get("status"), "AUTHORIZED")

    def test_08_consumers_carry_no_hypothetical_authority(self):
        c = self.card("w_cons", CONTEXT + [HEAD + ["Adjustment"], [1, "Bearing", 2, 9, 18, "pending"]])
        compact = service.card_view(c)
        self.assertEqual(hypothetical(compact), [])
        ev = [x.to_dict() if hasattr(x, "to_dict") else x for x in gef.case_evidence([c], "cf")["facts"]]
        self.assertEqual(hypothetical(ev), [])
        self.assertFalse([f for f in ev if f.get("verification_state") == "SOURCE_EXACT"
                          and str(f.get("fact_key", "")).startswith("docint.line")])
        text = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.assertNotIn("if_confirmed", text)

    def test_09_stale_rules_card_not_served_refresh_replaces_reuse(self):
        case = self.tmp / "case"
        case.mkdir()
        src = self.book("stale_src", CONTEXT + [HEAD + ["Adjustment"], [1, "Bearing", 2, 9, 18, "pending"]])
        shutil.copy2(src, case / src.name)
        docs = [dict(name=src.name, path=str(case / src.name), sha256=loader._sha256(str(case / src.name)))]
        with patch.dict(os.environ, DOCINT_DIR=str(self.tmp / "docint")):
            with patch.object(service, "DOCINT_RULES_VERSION", "docint-rules-1.17"), \
                    patch.object(invoice, "PARSER_VERSION", "docint-invoice-1.18"):
                service.analyse_documents("cf-stale", docs, ocr_reader=lambda _: None)
            path = Path(service.store_path("cf-stale"))
            stored = json.loads(path.read_text(encoding="utf-8"))
            # plant the withdrawn 1.17 hypothetical record in the stale card
            for rec in stored["documents"].values():
                for k in rec["card"]["invoice"]["checks"]:
                    if k.get("diagnostic"):
                        k["diagnostic"]["header_context"] = dict(withheld=True, if_confirmed=dict(
                            status="PASS", authorization=dict(status="AUTHORIZED", blockers=[])))
            path.write_text(json.dumps(stored), encoding="utf-8")
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            ro = service.analyse_documents("cf-stale", docs, persist=False, ocr_reader=lambda _: None)
            self.assertEqual(before, hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(ro["stats"]["analysed"], [src.name])
            self.assertEqual(hypothetical(ro["cards"]), [])
            rw = service.analyse_documents("cf-stale", docs, ocr_reader=lambda _: None)
            self.assertEqual(hypothetical(rw["cards"]), [])
            after = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(hypothetical(after["documents"]), [])
            self.assertEqual(after["rules_version"], schemas.DOCINT_RULES_VERSION)
            again = service.analyse_documents("cf-stale", docs, ocr_reader=lambda _: None)
            self.assertEqual(again["stats"]["reused"], [src.name])

    def test_10_no_runtime_hypothetical_emitter(self):
        src = (ROOT / "backend" / "docint" / "invoice.py").read_text(encoding="utf-8")
        self.assertNotIn("if_confirmed", src)
        self.assertNotIn("calc_cf", src)
        self.assertEqual(schemas.DOCINT_RULES_VERSION, "docint-rules-1.27")  # rules 1.19 version pin, was "docint-rules-1.18"; rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual(invoice.PARSER_VERSION, "docint-invoice-1.21")  # rules 1.19 version pin, was "docint-invoice-1.19"; rules 1.20 version pin, was "docint-invoice-1.20"


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=2).result
    print("RESULT: %d tests, %d failures, %d errors" % (result.testsRun, len(result.failures), len(result.errors)))
    sys.exit(0 if result.wasSuccessful() else 1)
