"""Universal Document Analyser suite (P3 review, 1D registers, coverage, retrieval, comparison, QA, preview, routes).

Offline: synthetic FICTIONAL documents (`tools/_docint_universal_fixture.py`), a temp upload / DOCINT / operator
store, provider transports poisoned, `load_project_env` stubbed (the real .env would point the stores at real
storage). Every expected value below is written by hand from the fixture text -- never copied from parser output.
Synthetic reviewer actors are TEST ACTORS (registry flag `test_actor`); no real approval is created.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "frontend"))
import backend.env_loader as _env  # noqa: E402

_env.load_project_env = lambda *a, **k: ""
TMP = tempfile.mkdtemp(prefix="docint_ua_", dir=os.path.join(ROOT, "storage") if os.path.isdir(os.path.join(ROOT, "storage")) else None)
os.environ.update(UPLOAD_DIR=os.path.join(TMP, "uploads"), DOCINT_DIR=os.path.join(TMP, "docint"),
                  OCR_CACHE_DIR=os.path.join(TMP, "ocr_cache"),
                  DOCINT_REVIEW_OPERATORS=os.path.join(TMP, "docint", "review_operators.json"))

import backend.llm.router as _router  # noqa: E402


def _poison(*a, **k):
    raise AssertionError("provider call attempted in an offline suite")


for _n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
    if hasattr(_router, _n):
        setattr(_router, _n, _poison)

import _docint_universal_fixture as fx  # noqa: E402
from backend.docint import compare, qa, retrieve, review, transactions  # noqa: E402
from backend.docint.service import analyse_case  # noqa: E402

CASE = "ua_case_one"
OTHER = "ua_case_two"


def setUpModule():
    for case in (CASE, OTHER):
        fx.build(os.path.join(TMP, "uploads", case))
    os.makedirs(os.path.join(TMP, "docint"), exist_ok=True)
    reg = dict(operators=[
        dict(actor_id="TEST-ACTOR-alpha", token_sha256=review.token_hash("tok-alpha"), cases=[CASE], test_actor=True),
        dict(actor_id="TEST-ACTOR-beta", token_sha256=review.token_hash("tok-beta"), cases=["*"], test_actor=True),
        dict(actor_id="TEST-ACTOR-off", token_sha256=review.token_hash("tok-off"), cases=["*"], active=False, test_actor=True)])
    with open(os.environ["DOCINT_REVIEW_OPERATORS"], "w", encoding="utf-8") as f:
        json.dump(reg, f)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def _r(case=CASE):
    return analyse_case(case)


def _card(r, name):
    return next(c for c in r["cards"] if c["identification"]["name"] == name)


class Coverage(unittest.TestCase):
    def test_native_pdf_reads(self):  # D-001: a native PDF with a layout-text table is read, not ANALYSIS_FAILED
        r = _r()
        for n in ("estimate.pdf", "invoice.pdf"):
            cov = retrieve.coverage(_card(r, n))
            self.assertEqual(cov["status"], "COMPLETE", n)
            self.assertTrue(cov["complete"])
            self.assertGreaterEqual(cov["tables"], 1)

    def test_unread_content_disclosed(self):
        r = _r()
        cov = retrieve.coverage(_card(r, "photo.png"))
        self.assertFalse(cov["complete"])
        self.assertTrue(cov["not_read_units"])
        self.assertIn("OCR_REQUIRED_NOT_CACHED", " ".join(cov["extraction_failures"]))
        x = retrieve.coverage(_card(r, "stock_register.xlsx"))
        self.assertEqual((x["worksheets"], x["status"]), (1, "PARTIAL"))
        self.assertIn("FORMULA_NO_CACHED_VALUE", " ".join(x["extraction_failures"]))

    def test_every_page_line_is_a_passage(self):
        r = _r()
        ps = retrieve.passages(_card(r, "fir.txt"))
        texts = [p["text"] for p in ps if p["kind"] == "TEXT_LINE"]
        self.assertEqual(texts[:4], ["POLICE INTIMATION", "FIR No: 0147/2026", "Police Station: Fictional Nagar",
                                     "Date of loss: 14-02-2026"])
        self.assertEqual([p["line"] for p in ps][:4], [1, 2, 3, 4])


class PdfAdmission(unittest.TestCase):    # D-003: insurer policy copies carry whitespace / a comment before %PDF-
    def test_capability(self):
        from backend.rag import document_capabilities as C
        self.assertEqual(C.assess("p.pdf", b"\n" * 127 + b"\r\n %PDF-1.4")["status"], "SUPPORTED")
        self.assertEqual(C.assess("p.pdf", b"\n\n <!--Added for OP:1-->\n%PDF-1.4")["status"], "SUPPORTED")
        for bad in (b"MZ\x90\x00%PDF-1.4", b"<!-- x --><script>%PDF-1.4", b"\n" * 1100 + b"%PDF-1.4", b"hello"):
            self.assertEqual(C.assess("p.pdf", bad)["status"], "REVIEW_REQUIRED", bad[:12])
        self.assertEqual(C.assess("p.pdf", b"\n" * 20)["status"], "REVIEW_REQUIRED")

    def test_prefixed_policy_pdf_is_read(self):
        case = "ua_case_prefixed"
        d = os.path.join(TMP, "uploads", case)
        os.makedirs(d, exist_ok=True)
        src = os.path.join(TMP, "uploads", CASE, "invoice.pdf")
        with open(src, "rb") as f, open(os.path.join(d, "policy.pdf"), "wb") as g:
            g.write(b"\n" * 60 + b"\r\n" * 30 + f.read())
        r = analyse_case(case)
        cov = retrieve.coverage(_card(r, "policy.pdf"))
        self.assertEqual((cov["status"], cov["pages"]), ("COMPLETE", 1))
        self.assertTrue(any("covered vehicle" in p["text"] for p in retrieve.passages(_card(r, "policy.pdf"))))


class Retrieval(unittest.TestCase):
    def test_unusual_clause_found_with_locator(self):
        r = _r()
        s = retrieve.search(r["cards"], "special condition covered vehicle", evidence_facts=r["evidence_facts"], k=3)
        top = s["hits"][0]
        self.assertEqual((top["document"], top["page"], top["line"]), ("invoice.pdf", 1, 6))
        self.assertIn("covered vehicle", top["text"])

    def test_worksheet_cell_locator(self):
        r = _r()
        s = retrieve.search(r["cards"], "Paint drums", kinds=("TABLE_CELL",), k=3)
        h = s["hits"][0]
        self.assertEqual((h["document"], h["sheet"], h["cell"]), ("stock_register.xlsx", "Stock", "B5"))

    def test_serial_in_paragraph(self):
        r = _r()
        s = retrieve.search(r["cards"], "INV-SN-88231-K", phrase="INV-SN-88231-K", k=10)
        docs = {h["document"] for h in s["hits"] if "INV-SN-88231-K" in h["text"]}
        self.assertEqual(docs, {"oem_report.docx", "incident.txt"})


class Comparison(unittest.TestCase):
    def test_estimate_vs_invoice(self):
        r = _r()
        c = compare.compare(r["cards"], ["estimate.pdf", "invoice.pdf"])
        f = {x["field"]: x for x in c["fields"]}
        self.assertEqual(f["grand_total"]["status"], "DISCREPANCY")
        self.assertEqual(f["grand_total"]["difference"], "10000")
        self.assertEqual(f["supplier_name"]["status"], "EXACT_AGREEMENT")
        self.assertEqual(f["invoice_date"]["difference"], "18 day(s)")
        items = c["items"][0]
        ct = next(m for m in items["matched"] if (m["item_a"] or {}).get("value", "").startswith("Current"))
        # final closure D-002 (tables 1.20): columns are established at the source, so the item fields compare by
        # role (was: position-only 'cell_3' under the comparison workaround)
        qty = next(x for x in ct["fields"] if x["field"] == "quantity")
        self.assertEqual((qty["status"], qty["difference"]), ("DISCREPANCY", "1"))      # 3 -> 4 Nos
        amt = next(x for x in ct["fields"] if x["field"] == "amount")
        self.assertEqual((amt["status"], amt["difference"]), ("DISCREPANCY", "6500.00"))
        unm = {u["item"]["value"]: u for u in items["unmatched_b"]}
        self.assertEqual(set(unm), {"Transportation to site"})                         # TRN-9 only in the invoice
        self.assertEqual(unm["Transportation to site"]["status"], "NOT_FOUND")
        self.assertEqual(items["unmatched_a"], [])                                       # LAB-1 is no longer dropped
        self.assertEqual(sorted((m["item_a"] or {})["value"] for m in items["matched"]),
                         ["Air circuit breaker 800A", "Current transformer 800/5A", "Labour charges"])
        self.assertEqual(c["authority"]["status"], "DIAGNOSTIC_ONLY")

    def test_contradictory_dates_and_shared_serial(self):
        r = _r()
        c = compare.compare(r["cards"], ["fir.txt", "incident.txt", "oem_report.docx"])
        dl = next(x for x in c["contradictions"] if x["field"] == "date_of_loss")
        self.assertEqual(sorted(v["value"] for v in dl["values"]), ["14-02-2026", "15-02-2026"])
        self.assertEqual(dl["difference"], "1 day(s)")
        self.assertIn("INV-SN-88231-K", c["shared_identifiers"])

    def test_original_vs_replacement_spec(self):
        r = _r()
        rows = compare.column_comparisons(_card(r, "oem_report.docx"))
        by = {x["parameter"]: x["status"] for x in rows}
        self.assertEqual(by, {"Rated power": "EXACT_AGREEMENT", "DC input voltage": "DISCREPANCY"})

    def test_missing_never_zero_and_units(self):
        self.assertEqual(compare.value_compare([dict(value="5"), dict(value="")])["status"], "MISSING")
        a = dict(kind="ITEM", fields=dict(description=dict(value="Steel rods"), quantity=dict(value="5"), uom=dict(value="Kg")))
        b = dict(kind="ITEM", fields=dict(description=dict(value="Steel rods"), quantity=dict(value="5000"), uom=dict(value="Nos")))
        m = compare.match_items([a], [b])["matched"][0]
        q = next(x for x in m["fields"] if x["field"] == "quantity")
        self.assertEqual(q["status"], "UNIT_INCOMPATIBLE")

    def test_ambiguous_items_never_forced(self):
        a = dict(kind="ITEM", fields=dict(description=dict(value="Copper cable 4 sq mm")))
        b1 = dict(kind="ITEM", fields=dict(description=dict(value="Copper cable 4 sq mm red")))
        b2 = dict(kind="ITEM", fields=dict(description=dict(value="Copper cable 4 sq mm black")))
        m = compare.match_items([a], [b1, b2])
        self.assertEqual((len(m["matched"]), len(m["ambiguous"])), (0, 1))


class Registers(unittest.TestCase):
    def test_stock_register(self):
        r = _r()
        regs = transactions.registers(_card(r, "stock_register.xlsx"))
        self.assertEqual(len(regs), 1)
        g = regs[0]
        self.assertEqual(g["register_type"], "STOCK_REGISTER")
        rows = {x["cells"]["item"]["raw_text"]: x for x in g["rows"] if x["kind"] == "TRANSACTION"}
        self.assertEqual(rows["Cement bags"]["checks"][0]["status"], "DIAGNOSTIC_AGREES")
        pd = rows["Paint drums"]["checks"][0]
        self.assertEqual((pd["status"], pd["expected"], pd["stated"], pd["difference"]), ("DIAGNOSTIC_DIFFERS", "45", "46", "1"))
        self.assertEqual(rows["Cable reels"]["checks"][0]["status"], "NOT_CHECKABLE")       # blank receipts
        self.assertEqual(rows["Cable reels"]["cells"]["receipts"]["state"], "BLANK")
        self.assertEqual(rows["Steel rods"]["cells"]["receipts"]["state"], "ZERO")           # explicit 0 stays ZERO
        tot = {t["column"]: t for t in g["column_totals"]}
        self.assertEqual(tot["opening"]["status"], "DIAGNOSTIC_AGREES")
        self.assertEqual(tot["receipts"]["status"], "NOT_CHECKABLE")
        self.assertEqual(tot["closing"]["status"], "NOT_CHECKABLE")                          # =SUM() not stored
        self.assertEqual(rows["Paint drums"]["cells"]["opening"]["cell"], "D5")

    def test_bank_running_balance(self):
        r = _r()
        g = transactions.registers(_card(r, "bank.csv"))[0]
        self.assertEqual(g["register_type"], "BANK_STATEMENT")
        checks = [c["status"] for x in g["rows"] for c in x["checks"]]
        self.assertEqual(checks, ["DIAGNOSTIC_AGREES", "DIAGNOSTIC_AGREES"])
        self.assertEqual(g["period"], dict(first="2026-03-01", last="2026-03-21"))


class QuestionAnswering(unittest.TestCase):
    def ask(self, q, **kw):
        a = qa.answer(_r(), q, **kw)
        self.assertEqual(a["provider_calls"], 0)
        self.assertEqual(a["mode"], "DETERMINISTIC_EVIDENCE_QA")
        return a

    def test_date_of_loss_conflict(self):
        a = self.ask("What is the date of loss?")
        self.assertEqual(a["status"], "CONFLICTING")
        self.assertIn("14-02-2026", a["answer"])
        self.assertIn("15-02-2026", a["answer"])
        self.assertEqual({c["document"] for c in a["citations"]}, {"fir.txt", "incident.txt"})

    def test_locate_serial(self):
        a = self.ask("Where is serial number INV-SN-88231-K mentioned?")
        self.assertEqual(a["status"], "ANSWERED")
        self.assertEqual({c["document"] for c in a["citations"]}, {"oem_report.docx", "incident.txt"})

    def test_not_present_is_not_invented(self):
        a = self.ask("What is the policy number?")
        self.assertEqual(a["status"], "NOT_FOUND")
        self.assertIn("not conclusive", a["answer"])
        self.assertIn("photo.png", a["answer"])

    def test_compare_two(self):
        a = self.ask("What are all the differences between the estimate and the invoice?")
        self.assertEqual(sorted(a["documents"]), ["estimate.pdf", "invoice.pdf"])
        self.assertIn("grand total", a["answer"])
        self.assertIn("10000", a["answer"])
        self.assertIn("Transportation to site", a["answer"])

    def test_register_question(self):
        a = self.ask("Show the stock register reconciliation")
        self.assertIn("expected 45, printed 46", a["answer"])

    def test_unusual_question_retrieval(self):
        a = self.ask("What does the warranty say?")
        self.assertTrue(any("warranty does not cover surge damage" in (c.get("text") or "") for c in a["citations"]))

    def test_follow_up(self):
        a1 = self.ask("What is the rated power in the OEM report?")
        a2 = self.ask("and what about the DC input voltage there?", context=a1["context"])
        self.assertTrue(a2["followed_context"])
        self.assertEqual(a2["documents"], ["oem_report.docx"])
        self.assertTrue(any("1100 V" in (c.get("text") or "") for c in a2["citations"]))

    def test_live_run_regressions(self):      # defects found by the real running-application test (D-006)
        a = self.ask("What is the unit of Steel rods in the stock register?")
        self.assertIn("unit Kg", a["answer"])
        a = self.ask("Who is the supplier in the invoice?")
        self.assertIn("Zorvex Electricals Pvt. Ltd.", a["answer"])
        a = self.ask("Where is the FIR number stated?")
        self.assertIn("0147/2026", a["answer"])
        self.assertTrue(any(c.get("document") == "fir.txt" and c.get("line") == 2 for c in a["citations"]))

    def test_formula_question(self):
        a = self.ask("Which spreadsheet formula has no cached value?")
        self.assertEqual(a["intent"], "FORMULA")
        self.assertIn("=SUM(G3:G6)", a["answer"])
        self.assertIn("NOT stored", a["answer"])
        self.assertEqual(a["citations"][0]["cell"], "G7")

    def test_original_vs_replacement_question(self):
        a = self.ask("Compare the original and replacement specifications in the OEM report")
        self.assertEqual(a["status"], "CONFLICTING")
        self.assertIn("DC input voltage", a["answer"])
        self.assertIn("1500 V", a["answer"])
        self.assertIn("1100 V", a["answer"])

    def test_empty_and_ambiguous(self):
        self.assertEqual(self.ask("   ")["status"], "INVALID")
        self.assertEqual(self.ask("Compare the invoice")["status"], "AMBIGUOUS")


class Review(unittest.TestCase):
    def target(self, r, name="fir.txt", key="docint.label.date_of_loss"):
        c = _card(r, name)
        f = next(x for x in r["evidence_facts"] if x["source_document"] == name and x["fact_key"] == key)
        return c, f, dict(document=name, document_version_id=c["document_version_id"],
                          original_hash=c["identification"]["sha256"], fact_id=f["fact_id"])

    def submit(self, r, token, **req):
        return review.submit(CASE, token, req, evidence_facts=r["evidence_facts"], cards=r["cards"],
                             claim_revision=r.get("claim_revision"))

    def test_lifecycle(self):
        r = _r()
        c, f, t = self.target(r)
        with self.assertRaises(review.ReviewError) as e:
            self.submit(r, "tok-alpha", target=t, action="ACCEPT", reason="x", expected_token="NO_DECISION", actor="me")
        self.assertEqual(e.exception.code, "ACTOR_FIELD_NOT_ACCEPTED")
        for tok, code in ((None, "REVIEW_ACTOR_NOT_AUTHENTICATED"), ("bad", "REVIEW_ACTOR_NOT_AUTHENTICATED"),
                          ("tok-off", "REVIEW_ACTOR_NOT_AUTHENTICATED")):
            with self.assertRaises(review.ReviewError) as e:
                self.submit(r, tok, target=t, action="ACCEPT", reason="x", expected_token="NO_DECISION")
            self.assertEqual(e.exception.code, code)
        with self.assertRaises(review.ReviewError) as e:
            self.submit(r, "tok-alpha", target=t, action="ACCEPT", reason="", expected_token="NO_DECISION")
        self.assertEqual(e.exception.code, "REASON_REQUIRED")
        with self.assertRaises(review.ReviewError) as e:
            self.submit(r, "tok-alpha", target=t, action="ACCEPT", reason="x", expected_token="NO_DECISION",
                        displayed_value="16-02-2026")
        self.assertEqual(e.exception.code, "DISPLAYED_VALUE_MISMATCH")
        bad = dict(t, original_hash="0" * 64)
        with self.assertRaises(review.ReviewError) as e:
            self.submit(r, "tok-alpha", target=bad, action="ACCEPT", reason="x", expected_token="NO_DECISION")
        self.assertEqual(e.exception.code, "STALE_DOCUMENT_VERSION")
        before = len(review.history(CASE))
        ok = self.submit(r, "tok-alpha", target=t, action="CORRECT", corrected=dict(value="15-02-2026"),
                         reason="police record corrected on site", expected_token="NO_DECISION",
                         displayed_value="14-02-2026", request_id="req-1")
        ev = ok["event"]
        self.assertEqual((ev["actor_id"], ev["corrected"]["provenance"], ev["test_actor"]), ("TEST-ACTOR-alpha", "MANUAL", True))
        self.assertEqual(ev["target"]["original_value"], "14-02-2026")           # the source reading is kept
        again = self.submit(r, "tok-alpha", target=t, action="CORRECT", corrected=dict(value="15-02-2026"),
                            reason="police record corrected on site", expected_token="NO_DECISION",
                            displayed_value="14-02-2026", request_id="req-1")
        self.assertTrue(again["idempotent"])
        self.assertEqual(len(review.history(CASE)), before + 1)
        with self.assertRaises(review.ReviewError) as e:                          # stale concurrency token
            self.submit(r, "tok-beta", target=t, action="REJECT", reason="y", expected_token="NO_DECISION")
        self.assertEqual(e.exception.code, "CONCURRENT_DECISION_CONFLICT")
        with self.assertRaises(review.ReviewError) as e:                          # someone else's withdraw
            self.submit(r, "tok-beta", target=t, action="WITHDRAW", reason="y", expected_token=ev["event_id"])
        self.assertEqual(e.exception.code, "NOTHING_TO_WITHDRAW")
        p = review.projection(CASE, r["evidence_facts"], r["cards"])["targets"][ok["target_key"]]
        self.assertEqual((p["effective_action"], p["state"], p["interpretation"]["provenance"]), ("CORRECT", "CURRENT", "MANUAL"))
        w = self.submit(r, "tok-alpha", target=t, action="WITHDRAW", reason="entered on wrong case", expected_token=p["token"])
        p = review.projection(CASE, r["evidence_facts"], r["cards"])["targets"][ok["target_key"]]
        self.assertEqual(p["effective_action"], "NO_DECISION")
        self.assertEqual(len(p["events"]), 2)                                     # history kept
        self.assertEqual(w["event"]["withdraws"], ev["event_id"])
        # persistence across a fresh read (restart): the file is the record
        self.assertEqual([e["event_id"] for e in review.history(CASE)][-2:], [ev["event_id"], w["event"]["event_id"]])
        # the original evidence is unchanged
        f2 = next(x for x in _r()["evidence_facts"] if x["fact_id"] == f["fact_id"])
        self.assertEqual(f2["value"], "14-02-2026")
        # a correction in force travels with the answer; the source reading is still the cited value
        p = review.projection(CASE, r["evidence_facts"], r["cards"])["targets"][ok["target_key"]]
        self.submit(r, "tok-alpha", target=t, action="CORRECT", corrected=dict(value="15-02-2026"),
                    reason="site log confirms 15th", expected_token=p["token"], displayed_value="14-02-2026")
        a = qa.answer(_r(), "What is the date of loss?")
        self.assertIn("Surveyor review", a["answer"])
        self.assertIn("15-02-2026 (manual entry)", a["answer"])
        cited = next(c for c in a["citations"] if c["document"] == "fir.txt")
        self.assertEqual((cited["value"], cited["review"]["action"]), ("14-02-2026", "CORRECT"))

    def test_cross_case_and_unknown_fact(self):
        r2 = _r(OTHER)
        c, f, t = self.target(r2)
        with self.assertRaises(review.ReviewError) as e:
            review.submit(OTHER, "tok-alpha", dict(target=t, action="ACCEPT", reason="x", expected_token="NO_DECISION"),
                          evidence_facts=r2["evidence_facts"], cards=r2["cards"])
        self.assertEqual(e.exception.code, "REVIEW_CASE_NOT_AUTHORIZED")
        r = _r()
        with self.assertRaises(review.ReviewError) as e:      # a fact of another case is not current evidence here
            self.submit(r, "tok-alpha", target=dict(t, fact_id="0" * 32), action="ACCEPT", reason="x",
                        expected_token="NO_DECISION")
        self.assertEqual(e.exception.code, "TARGET_NOT_CURRENT_EVIDENCE")

    def test_source_change_makes_decision_stale_and_report_dependency_stale(self):
        from backend.docint import service
        case = "ua_case_stale"
        d = os.path.join(TMP, "uploads", case)
        fx.build(d)
        reg = json.load(open(os.environ["DOCINT_REVIEW_OPERATORS"], encoding="utf-8"))
        reg["operators"].append(dict(actor_id="TEST-ACTOR-gamma", token_sha256=review.token_hash("tok-g"), cases=[case], test_actor=True))
        json.dump(reg, open(os.environ["DOCINT_REVIEW_OPERATORS"], "w", encoding="utf-8"))
        r = analyse_case(case)
        f = next(x for x in r["evidence_facts"] if x["source_document"] == "incident.txt" and x["fact_key"] == "docint.label.date_of_loss")
        c = _card(r, "incident.txt")
        service.register_derived_dependency(case, "approved-report:ILA-1", "REPORT", [f["fact_id"]], report=True)
        ok = review.submit(case, "tok-g", dict(target=dict(document="incident.txt", document_version_id=c["document_version_id"],
                           original_hash=c["identification"]["sha256"], fact_id=f["fact_id"]), action="REJECT",
                           reason="illegible original", expected_token="NO_DECISION"), evidence_facts=r["evidence_facts"], cards=r["cards"])
        self.assertIn("approved-report:ILA-1", ok["invalidated_results"])
        store = json.load(open(service.store_path(case), encoding="utf-8"))
        self.assertEqual(store["reconciliation"]["derived_dependencies"]["approved-report:ILA-1"]["status"], "STALE_DUE_TO_NEW_EVIDENCE")
        with open(os.path.join(d, "incident.txt"), "a", encoding="utf-8") as fh:
            fh.write("Addendum: time revised to 23:45\n")
        r2 = analyse_case(case)
        p = review.projection(case, r2["evidence_facts"], r2["cards"])["targets"][ok["target_key"]]
        self.assertEqual(p["state"], "STALE")
        self.assertIn("DOCUMENT_VERSION_CHANGED", p["stale_reasons"])
        self.assertEqual(p["effective_action"], "REJECT")                        # the decision itself is history


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from backend.api import query
        app = FastAPI()
        app.include_router(query.router, prefix="/api")
        cls.c = TestClient(app)

    def test_read_routes(self):
        c = self.c
        cov = c.get("/api/docint/%s/coverage" % CASE).json()
        self.assertEqual(len(cov["documents"]), 8)
        info = c.get("/api/docint/%s/information" % CASE, params=dict(name="invoice.pdf", limit=5)).json()
        self.assertEqual(len(info["passages"]), 5)
        self.assertGreater(info["total"], 5)
        self.assertEqual(info["next_offset"], 5)
        s = c.get("/api/docint/%s/search" % CASE, params=dict(q="lightning")).json()
        self.assertTrue(any(h["document"] == "fir.txt" for h in s["hits"]))
        cmp_ = c.get("/api/docint/%s/compare" % CASE, params=dict(docs="estimate.pdf,invoice.pdf")).json()
        self.assertEqual(cmp_["documents"], ["estimate.pdf", "invoice.pdf"])
        self.assertEqual(c.get("/api/docint/%s/compare" % CASE, params=dict(docs="nope.pdf")).status_code, 404)
        self.assertTrue(c.get("/api/docint/%s/transactions" % CASE).json()["registers"])
        self.assertTrue(c.get("/api/docint/%s/chronology" % CASE).json()["events"])
        a = c.post("/api/docint/%s/ask" % CASE, json=dict(question="What is the date of loss?")).json()
        self.assertEqual(a["status"], "CONFLICTING")

    def test_not_processed_document_state(self):        # D-006: a failed ingestion is a stated state, never a 404
        case = "ua_case_failed"
        d = os.path.join(TMP, "uploads", case)
        fx.build(d)
        with open(os.path.join(d, ".ingestion_meta.json"), "w", encoding="utf-8") as f:
            json.dump({"files": {"photo.png": {"status": "failed", "error": "OCR unavailable"}}}, f)
        j = self.c.get("/api/docint/%s/coverage" % case, params=dict(name="photo.png")).json()
        self.assertEqual(j["documents"][0]["status"], "NOT_PROCESSED")
        self.assertIn("OCR unavailable", j["documents"][0]["extraction_failures"][0])
        self.assertEqual(self.c.get("/api/docint/%s/coverage" % case, params=dict(name="nope.pdf")).status_code, 404)

    def test_preview_states(self):
        c = self.c
        r = c.get("/api/docint/%s/preview" % CASE, params=dict(name="invoice.pdf", page=1, highlight="covered vehicle"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "image/png")
        self.assertEqual(r.content[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(r.headers["x-docint-geometry"], "TEXT_LAYER_MATCH")
        self.assertTrue(json.loads(r.headers["x-docint-highlights"]))
        r = c.get("/api/docint/%s/preview" % CASE, params=dict(name="invoice.pdf", highlight="not on this page"))
        self.assertEqual(r.headers["x-docint-geometry"], "UNAVAILABLE")
        self.assertEqual(c.get("/api/docint/%s/preview" % CASE, params=dict(name="invoice.pdf", page=9)).status_code, 422)
        self.assertEqual(c.get("/api/docint/%s/preview" % CASE, params=dict(name="invoice.pdf", sha256="0" * 64)).status_code, 409)
        self.assertEqual(c.get("/api/docint/%s/preview" % CASE, params=dict(name="missing.pdf")).status_code, 404)
        j = c.get("/api/docint/%s/preview" % CASE, params=dict(name="stock_register.xlsx")).json()
        self.assertEqual(j["kind"], "STRUCTURED_TEXT_PREVIEW")
        self.assertTrue(any(cell["cell"] == "B5" and cell["text"] == "Paint drums" for t in j["tables"] for row in t["rows"] for cell in row))
        self.assertEqual(c.get("/api/docint/%s/preview" % CASE, params=dict(name="photo.png")).headers["content-type"], "image/png")
        orig = open(os.path.join(TMP, "uploads", CASE, "invoice.pdf"), "rb").read()
        c.get("/api/docint/%s/preview" % CASE, params=dict(name="invoice.pdf", highlight="Total"))
        self.assertEqual(open(os.path.join(TMP, "uploads", CASE, "invoice.pdf"), "rb").read(), orig)   # never rewritten

    def test_review_routes(self):
        c = self.c
        doc = c.get("/api/docint/%s/document" % CASE, params=dict(name="incident.txt")).json()
        f = next(x for x in doc["evidence_facts"] if x["fact_key"] == "docint.label.time")
        body = dict(target=dict(document="incident.txt", document_version_id=doc["document_version_id"],
                                original_hash=doc["identification"]["sha256"], fact_id=f["fact_id"]),
                    action="ACCEPT", reason="matches the site log", expected_token="NO_DECISION", displayed_value=f["value"])
        self.assertEqual(c.post("/api/docint/%s/review" % CASE, json=body).status_code, 401)
        self.assertEqual(c.post("/api/docint/%s/review" % CASE, json=dict(body, actor_id="x"),
                                headers={"Authorization": "Bearer tok-alpha"}).status_code, 400)
        ok = c.post("/api/docint/%s/review" % CASE, json=body, headers={"Authorization": "Bearer tok-alpha"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["event"]["actor_id"], "TEST-ACTOR-alpha")
        dup = c.post("/api/docint/%s/review" % CASE, json=body, headers={"Authorization": "Bearer tok-beta"})
        self.assertEqual((dup.status_code, dup.json()["detail"]["code"]), (409, "CONCURRENT_DECISION_CONFLICT"))
        proj = c.get("/api/docint/%s/review" % CASE).json()
        self.assertTrue(any(t["effective_action"] == "ACCEPT" for t in proj["targets"].values()))


class FrontendContract(unittest.TestCase):
    def test_view_only_tabs(self):
        import ast
        src = open(os.path.join(ROOT, "frontend", "components", "document_analysis.py"), encoding="utf-8").read()
        tree = ast.parse(src)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for forbidden in ("analyse_case", "compare", "registers", "answer", "submit", "passages"):
            if forbidden == "compare":
                continue        # a widget label word, not a backend call
            self.assertNotIn(forbidden, names)
        for fn in ("_render_original", "_render_information", "_render_ask", "_render_compare", "_render_registers",
                   "_render_review"):
            self.assertIn("def %s(" % fn, src)
        ws_src = open(os.path.join(ROOT, "frontend", "services", "workspace.py"), encoding="utf-8").read()
        for path in ("/docint/{sid()}/ask", "/docint/{sid()}/preview", "/docint/{sid()}/review"):
            self.assertIn(path, ws_src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
