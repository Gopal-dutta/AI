"""DOCINT-P1 unconditional invoice-line authority withdrawal (rules 1.20), offline.

P1-EXTRACTION-B1: the item-text restriction of rules 1.19 was recorded only for CLOSED item text; an open cell the
shared unit rule excluded as furniture ('Signature;') reached neither record, so `_authorize` assigned AUTHORIZED and
a printed 1001 against 2 x 500 became an authoritative ARITHMETIC_LINE_AMOUNT finding.

Rules 1.20: the ONE authorization gate (`invoice._authorize`) withdraws LINE_ARITHMETIC as a CAPABILITY, with no branch
on any source reading: every line check is UNRESOLVED with `LINE_ARITHMETIC_AUTHORITY_RESTRICTED`, its numerical
comparison kept only as its UNVERIFIED_DIAGNOSTIC; independent source blockers stay beside it. These tests assert the
gate directly with checks whose every source prerequisite passes, then the exact witnesses through every consumer.
No provider, no network, temp files only.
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
from backend.docint.schemas import MISMATCH, NOT_CHECKABLE, PASS, PASS_ROUNDED, ArithmeticCheck  # noqa: E402

HEAD = ["S.No", "Description", "Qty", "Rate", "Amount"]
TAIL = [[], ["TAX INVOICE"]]
AUTH = {"AUTHORIZED", "PASS", "PASS_ROUNDED", "MISMATCH"}
RX = invoice.LINE_CAPABILITY_RESTRICTION


def walk(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield path + "/" + str(k), k, v
            yield from walk(v, path + "/" + str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from walk(v, "%s[%d]" % (path, i))


def authority(blob):
    """Every current authority-bearing status and every hypothetical record."""
    return [(p, v) for p, k, v in walk(blob) if (k == "status" and v in AUTH) or k in ("if_confirmed", "calc_cf",
                                                                                          "cf_scopes")]


def gate(line_checks, line_withheld=None, coverage="COMPLETE"):
    """The real gate, every source-specific prerequisite passing: complete coverage, no unresolved row, no tax
    evidence, no charges, no readings, no prerequisite blocker."""
    return invoice._authorize([], line_checks, coverage, [], dict(state="NO_TAX_EVIDENCE", facts=[]), [], [],
                              dict(blockers=[], stated_blockers=[]), line_withheld)


def line_check(n, status, expected, stated, diff):
    return ArithmeticCheck(check="LINE_AMOUNT", scope="line %d" % n, status=status, formula="quantity x rate - discount",
                           expected=expected, stated=stated, difference=diff, inputs=["q%d" % n, "r%d" % n, "a%d" % n],
                           math_inputs=["q%d" % n, "r%d" % n], targets=["a%d" % n], check_id="line %d:LINE_AMOUNT" % n)


class CentralGate(unittest.TestCase):
    def test_01_every_relation_restricted_with_no_source_blocker(self):
        cases = [(PASS, "1000", "1000", "0"), (PASS_ROUNDED, "1000.004", "1000", "0.004"), (MISMATCH, "1000", "1001", "1")]
        checks = [line_check(i + 1, *c) for i, c in enumerate(cases)]
        scopes = gate(checks)
        la = scopes["LINE_ARITHMETIC"]
        self.assertEqual((la["status"], [b["code"] for b in la["blockers"]], la["restriction"]), ("UNRESOLVED", [RX], RX))
        self.assertNotIn("unrestricted_status", la)
        for c, (rel, exp, st, diff) in zip(checks, cases):
            self.assertEqual((c.status, c.difference), (NOT_CHECKABLE, ""))
            self.assertEqual((c.authorization["status"], c.authorization["blockers"]), ("UNRESOLVED", [RX]))
            d = c.diagnostic
            self.assertEqual((d["kind"], d["computed_relation"], d["expected"], d["stated"], d["difference"]),
                             ("UNVERIFIED_DIAGNOSTIC", rel, exp, st, diff))
            self.assertEqual((d["underlying_authorization"], d["underlying_blockers"], d["restriction"]),
                             ("UNRESOLVED", [], RX))
            self.assertEqual((d["math_inputs"], d["targets"]), (c.math_inputs, c.targets))
        self.assertEqual(authority({n: s for n, s in scopes.items() if n == "LINE_ARITHMETIC"}), [])

    def test_02_independent_blocker_kept_beside_restriction(self):
        a, b = line_check(1, PASS, "1000", "1000", "0"), line_check(2, MISMATCH, "1000", "1001", "1")
        scopes = gate([a, b], {"line 1": "an adjustment cell reads 'pending'"})
        self.assertEqual(a.authorization["blockers"], ["LINE_SOURCE_UNRESOLVED", RX])
        self.assertIn("an adjustment cell reads 'pending'", a.authorization["reasons"])
        self.assertEqual(b.authorization["blockers"], [RX])
        la = scopes["LINE_ARITHMETIC"]
        self.assertEqual((la["status"], la["withheld_lines"], [x["code"] for x in la["blockers"]]),
                         ("UNRESOLVED", ["line 1"], [RX]))
        scopes = gate([line_check(1, PASS, "1000", "1000", "0")], {"line 1": "held"})
        self.assertEqual([x["code"] for x in scopes["LINE_ARITHMETIC"]["blockers"]], ["LINE_SOURCE_UNRESOLVED", RX])

    def test_03_no_line_checks_not_applicable(self):
        self.assertEqual(gate([])["LINE_ARITHMETIC"]["status"], "NOT_APPLICABLE")

    def test_04_document_scopes_still_restricted(self):
        for name, s in gate([line_check(1, PASS, "1000", "1000", "0")]).items():
            self.assertNotEqual(s["status"], "AUTHORIZED", name)

    def test_05_no_switch(self):
        src = (ROOT / "backend" / "docint" / "invoice.py").read_text(encoding="utf-8")
        self.assertNotIn('status="AUTHORIZED", blockers=[], reasons=[], evidence=[]', src)
        self.assertNotIn("if_confirmed", src)
        self.assertNotIn("os.environ", src)


WITNESSES = {
    "signature": [1, "Signature", 2, 500, None],
    "signature_semicolon": [1, "Signature;", 2, 500, None],
    "ordinary": [1, "Bearing", 2, 500, None],
    "numeric_description": [1, 12345, 2, 500, None],
    "mapped_pending": [1, "Bearing rebate pending", 2, 500, None],
}


class Witnesses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="docint_uncond_"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def book(self, name, rows):
        wb = openpyxl.Workbook()
        for r in rows:
            wb.active.append(r)
        p = self.tmp / (name + ".xlsx")
        wb.save(p)
        return p

    def card(self, name, rows):
        return analysis.analyse_document(loader.load_document(str(self.book(name, rows)), ocr_reader=lambda _: None))

    def restricted(self, c, rel, stated, diff, desc):
        inv = c["invoice"]
        (k,) = [k for k in inv["checks"] if k["scope"].startswith("line")]
        self.assertEqual((k["status"], k["authorization"]["status"]), ("NOT_CHECKABLE", "UNRESOLVED"))
        self.assertIn(RX, k["authorization"]["blockers"])
        d = k["diagnostic"]
        self.assertEqual((d["kind"], d["computed_relation"], d["expected"], d["stated"], d["difference"]),
                         ("UNVERIFIED_DIAGNOSTIC", rel, "1000", stated, diff))
        self.assertEqual(inv["calculation_authorization"]["LINE_ARITHMETIC"]["status"], "UNRESOLVED")
        self.assertEqual([f for f in inv["findings"] if f["code"].startswith("ARITHMETIC_")], [])
        (ln,) = inv["lines"]
        self.assertEqual(str(ln["fields"]["description"]["raw_text"]), desc)
        self.assertEqual(authority(c), [])
        self.assertEqual(authority(service.card_view(c)), [])
        return k

    def test_06_exact_witnesses_pass_and_mismatch(self):
        for name, row in WITNESSES.items():
            for amount, rel, diff in ((1000, "PASS", "0"), (1001, "MISMATCH", "1")):
                with self.subTest(name=name, amount=amount):
                    c = self.card("%s_%d" % (name, amount), [HEAD, row[:4] + [amount]] + TAIL)
                    self.restricted(c, rel, str(amount), diff, str(row[1]))

    def test_07_semicolon_restricted_without_item_text_or_source_blocker(self):
        c = self.card("semi", [HEAD, [1, "Signature;", 2, 500, 1001]] + TAIL)
        k = self.restricted(c, "MISMATCH", "1001", "1", "Signature;")
        self.assertEqual(k["authorization"]["blockers"], [RX])        # no ITEM_TEXT / LINE_SOURCE dependency
        self.assertNotIn("withheld_lines", c["invoice"]["calculation_authorization"]["LINE_ARITHMETIC"])

    def test_08_structural_controls(self):
        wrapped = self.card("wrap", [HEAD, [1, "Bearing", 2, 500, 1001], [None, "assembly; rebate pending"]] + TAIL)
        self.restricted(wrapped, "MISMATCH", "1001", "1", "Bearing assembly; rebate pending")
        ctx = self.card("ctx", [["TAX INVOICE"], ["Gross:", "Zorvex"], HEAD, [1, "Bearing", 2, 500, 1001]])
        k = self.restricted(ctx, "MISMATCH", "1001", "1", "Bearing")
        self.assertEqual(k["authorization"]["blockers"], ["LINE_SOURCE_UNRESOLVED", RX])
        adj = self.card("adj", [HEAD + ["Adjustment"], [1, "Bearing", 2, 500, 1001, "pending"]] + TAIL)
        k = self.restricted(adj, "MISMATCH", "1001", "1", "Bearing")
        self.assertEqual(k["authorization"]["blockers"], ["LINE_SOURCE_UNRESOLVED", RX])
        self.assertTrue(any("pending" in u for u in k["authorization"]["unresolved_units"]))
        for name, row in (("nodesc", [HEAD, [1, None, 2, 500, 1000]]),
                          ("nocol", [["S.No", "Qty", "Rate", "Amount"], [1, 2, 500, 1000]])):
            c = self.card(name, row + TAIL)
            self.assertEqual(c["invoice"]["lines"], [])               # no line invented, no verification invented
            self.assertEqual(authority(c), [])

    def test_09_consumers_cannot_restore_authority(self):
        c = self.card("cons", [HEAD, [1, "Signature;", 2, 500, 1001]] + TAIL)
        ev = [x.to_dict() if hasattr(x, "to_dict") else x for x in gef.case_evidence([c], "cs")["facts"]]
        self.assertEqual(authority(ev), [])
        text = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.assertNotIn("AUTHORIZED", text.replace("UNAUTHORIZED", ""))
        self.assertNotIn("MISMATCH 1", text)
        docs_dir = self.tmp / "case"
        docs_dir.mkdir(exist_ok=True)
        src = self.book("cons_src", [HEAD, [1, "Signature;", 2, 500, 1001]] + TAIL)
        shutil.copy2(src, docs_dir / src.name)
        docs = [dict(name=src.name, path=str(docs_dir / src.name), sha256=loader._sha256(str(docs_dir / src.name)))]
        with patch.dict(os.environ, DOCINT_DIR=str(self.tmp / "docint")):
            res = service.analyse_documents("cs-cons", docs, ocr_reader=lambda _: None)
            self.assertEqual(authority(res["cards"]), [])
            stored = json.loads(Path(service.store_path("cs-cons")).read_text(encoding="utf-8"))
            self.assertEqual(authority(stored["documents"]), [])
            self.assertEqual([f for f in json.dumps(stored).split('"code": "')[1:] if f.startswith("ARITHMETIC_")], [])

    def test_10_stale_rules_card_not_served_refresh_replaces_reuse(self):
        case = self.tmp / "stale_case"
        case.mkdir()
        src = self.book("stale_src", [HEAD, [1, "Signature;", 2, 500, 1001]] + TAIL)
        shutil.copy2(src, case / src.name)
        docs = [dict(name=src.name, path=str(case / src.name), sha256=loader._sha256(str(case / src.name)))]
        with patch.dict(os.environ, DOCINT_DIR=str(self.tmp / "docint_stale")):
            with patch.object(service, "DOCINT_RULES_VERSION", "docint-rules-1.19"), \
                    patch.object(invoice, "PARSER_VERSION", "docint-invoice-1.20"):
                service.analyse_documents("cs-stale", docs, ocr_reader=lambda _: None)
            path = Path(service.store_path("cs-stale"))
            stored = json.loads(path.read_text(encoding="utf-8"))
            for rec in stored["documents"].values():      # the rules-1.19 bypass, planted as it was emitted
                for k in rec["card"]["invoice"]["checks"]:
                    if k["scope"].startswith("line"):
                        k["status"], k["authorization"] = "MISMATCH", dict(scope="LINE_ARITHMETIC",
                                                                           status="AUTHORIZED", blockers=[], reasons=[])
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

    def test_12_helpers_never_disguise_authority_or_an_independent_blocker(self):
        sys.path.insert(0, str(ROOT / "tools"))
        from _docint_restricted import context_authorized, item_text_restricted, item_text_scope_restricted, line_reading
        c = self.card("helper", [HEAD, [1, "Signature;", 2, 500, 1001]] + TAIL)
        (k,) = [k for k in c["invoice"]["checks"] if k["scope"].startswith("line")]
        sc = c["invoice"]["calculation_authorization"]["LINE_ARITHMETIC"]
        self.assertTrue(item_text_restricted(k))        # identified by the restriction code, no item-text entry
        self.assertTrue(item_text_scope_restricted(sc))
        self.assertEqual(line_reading(k), ("MISMATCH", "ITEM_TEXT_WITHDRAWN"))
        forged = json.loads(json.dumps(k))
        forged["status"], forged["authorization"]["status"] = "MISMATCH", "AUTHORIZED"
        self.assertFalse(item_text_restricted(forged))
        self.assertEqual(line_reading(forged), ("MISMATCH", "AUTHORIZED"))
        for extra in (dict(units=["independent pending adjustment"]), dict(blocker="TAX_APPLICABILITY_UNRESOLVED"),
                      dict(drop=True)):
            b = json.loads(json.dumps(k))
            if "units" in extra:
                b["authorization"]["blockers"].insert(0, "LINE_SOURCE_UNRESOLVED")
                b["authorization"]["unresolved_units"] = extra["units"]
            elif "blocker" in extra:
                b["authorization"]["blockers"].append(extra["blocker"])
            else:
                b["authorization"]["blockers"] = []
            self.assertFalse(item_text_restricted(b), extra)
            self.assertEqual(line_reading(b), ("NOT_CHECKABLE", "UNRESOLVED"), extra)
        bad = json.loads(json.dumps(sc))
        bad["status"] = "AUTHORIZED"
        self.assertFalse(item_text_scope_restricted(bad))
        self.assertTrue(context_authorized(forged))     # an actual AUTHORIZED is reported as such, never hidden

    def test_11_versions(self):
        self.assertEqual(schemas.DOCINT_RULES_VERSION, "docint-rules-1.27")  # P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual(invoice.PARSER_VERSION, "docint-invoice-1.21")


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=2).result
    print("RESULT: %d tests, %d failures, %d errors" % (result.testsRun, len(result.failures), len(result.errors)))
    sys.exit(0 if result.wasSuccessful() else 1)
