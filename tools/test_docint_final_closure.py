"""Universal Document Analyser FINAL FUNCTIONAL CLOSURE suite (2026-12-10).

Offline: synthetic FICTIONAL documents (`_docint_family_fixture`, `_docint_universal_fixture`, inline OCR-shaped text
served by an injected OCR reader), temp upload / DOCINT stores, provider transports poisoned, `load_project_env`
stubbed. Every expected value is written by hand from the fixture text -- never copied from parser output.

  Tables          D-002 at the source (tables 1.20): header split only on proven column starts, blank layout lines,
                  a discarded run never swallows the header, the layout reading kept when it holds more rows
  OcrReadings     form question | answer rows, split identifiers, OCR-split dates, split-amount arithmetic, cross-document
                  identifier candidates -- every derived reading marked and the original kept
  Families        policy schedule / wording / endorsement, incidents, operating records, engineering reports
  Linkage         DOCINT-1D movements: references, shortages, register rows, missing / duplicate / unmatched
  QuestionAnswer  family answers augment the routed answer; premise check; derived readings
  Assisted        model-assisted QA: off by default (no call), injected call validated, every failure falls back
  Routes          /families, /links, /ask assisted flag
  Frontend        view-only Families tab, bounded pagination, mode shown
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
TMP = tempfile.mkdtemp(prefix="docint_fc_", dir=os.path.join(ROOT, "storage") if os.path.isdir(os.path.join(ROOT, "storage")) else None)
os.environ.update(UPLOAD_DIR=os.path.join(TMP, "uploads"), DOCINT_DIR=os.path.join(TMP, "docint"),
                  OCR_CACHE_DIR=os.path.join(TMP, "ocr_cache"))
os.environ.pop("DOCINT_ASSISTED_QA_ENABLED", None)

import backend.llm.router as _router  # noqa: E402

CALLS = []


def _poison(*a, **k):
    CALLS.append(a[:1])
    raise AssertionError("provider call attempted in an offline suite")


for _n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
    if hasattr(_router, _n):
        setattr(_router, _n, _poison)

import _docint_family_fixture as ffx  # noqa: E402
import _docint_universal_fixture as ufx  # noqa: E402
from backend.docint import assisted, families, loader, qa, retrieve, tables, transactions  # noqa: E402
from backend.docint.service import analyse_case, analyse_documents  # noqa: E402

CASE = "fc_case"
EX = ffx.EXPECTED

# OCR-shaped text of a fictional scanned claim form and a scanned stock statement (route OCR via the injected reader)
FORM_OCR = """FIRE CLAIM FORM
## Name of Insured

FICTIONAL GRAIN STORES
Policy No. FXP0L20260O91
FX-27-2403-4056
Claims No. : 00000777
<table><tbody>
<tr><td>1. What was the nature of the occurrence and when did it take<br/>place?</td><td>14-02-20 26 8:30<br/>At ____ p.m.</td></tr>
<tr><td>2. At what address did it take place?</td><td></td></tr>
</tbody></table>
"""
STOCK_OCR = """STATEMENT OF STOCK POSITION
<table><tbody>
<tr><td>Rice bags</td><td></td><td>2</td><td>10</td><td>500/-</td></tr>
<tr><td>Pulses</td><td></td><td>1</td><td>4</td><td>300/-</td></tr>
<tr><td>Sugar</td><td></td><td></td><td>45</td><td>900/-</td></tr>
<tr><td></td><td></td><td>3</td><td>70</td><td>700/-</td></tr>
</tbody></table>
"""
OCR_TEXT = {"claim_form_scan.png": FORM_OCR, "stock_scan.png": STOCK_OCR}


def _reader(path):
    t = OCR_TEXT.get(os.path.basename(path))
    return dict(pages=[dict(page=1, text=t)], method="ocr_cache") if t else None


def setUpModule():
    global R, RO
    d = os.path.join(TMP, "uploads", CASE)
    out = dict(ufx.build(d))
    out.update(ffx.build(d))
    from PIL import Image
    for n in OCR_TEXT:
        Image.new("RGB", (40, 30), (200, 200, 200)).save(os.path.join(d, n))
    os.makedirs(os.environ["DOCINT_DIR"], exist_ok=True)
    R = analyse_case(CASE)
    ocr_docs = [dict(name=n, path=os.path.join(d, n), sha256=loader._sha256(os.path.join(d, n)))
                for n in list(OCR_TEXT) + ["policy_schedule.txt"]]
    RO = analyse_documents("fc_ocr", ocr_docs, persist=False, ocr_reader=_reader)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def _card(r, name):
    return next(c for c in r["cards"] if c["identification"]["name"] == name)


def _lt(text):
    doc = dict(name="x.pdf", sha256="0" * 64)
    return [[[c.text for c in r] for r in rows] for k, rows, _ in tables._line_tables(doc, 1, "native_pdf", text)
            if k == "aligned"]


class Tables(unittest.TestCase):
    def test_version(self):
        self.assertEqual(tables.EXTRACTOR_VERSION, "docint-tables-1.20")

    def test_estimate_and_invoice_rows_complete_and_aligned(self):
        for name, codes in (("estimate.pdf", ["ACB-01", "CT-11", "LAB-1"]), ("invoice.pdf", ["ACB-01", "CT-11", "LAB-1", "TRN-9"])):
            ts = _card(R, name)["full_extraction"]["tables"]
            self.assertEqual(len(ts), 1, name)                                   # one table, no split continuation
            rows = ts[0]["rows"]
            head = [c["raw_text"] for c in rows[0]]
            self.assertEqual(head, ["Item Code", "Description", "Qty", "Unit", "Rate", "Amount"])
            self.assertEqual([r[0]["raw_text"] for r in rows[1:-1]], codes)       # every item row, in order
            self.assertTrue(all(c["col"] >= 0 for r in rows[1:-1] for c in r))   # columns established
            self.assertEqual(rows[-1][4]["raw_text"], "Total")                   # the total row stays in the table
            self.assertEqual(rows[0][0]["review_reason"], tables.HEADER_SPLIT)   # the cut header label is marked

    def test_header_split_needs_alignment_proof(self):
        # data rows whose description does NOT start where a header word starts: no cut, columns stay unproved
        t = ("Item Code Description         Qty\n"
             "AB-1   Widget alpha one       2   9\n"
             "AB-2   Widget beta two        3   8\n")
        for tb in _lt(t):
            self.assertNotIn("Item Code", tb[0])                                # never cut without proof

    def test_blank_line_between_header_and_rows(self):
        t = ("       Date: 02-02-2026\n\n"
             "       Item Code Description                  Qty  Unit   Rate      Amount\n\n"
             "       CEM-53    Cement OPC 53 bag 50kg       200  Bags   380.00    76000.00\n"
             "       STL-12    Steel TMT bar 12 mm          2.5  MT     62000.00  155000.00\n\n"
             "                                                          Total     231000.00\n")
        rows = _lt(t)[0]
        self.assertEqual(rows[0], ["Item Code", "Description", "Qty", "Unit", "Rate", "Amount"])
        self.assertEqual([r[0] for r in rows[1:3]], ["CEM-53", "STL-12"])
        self.assertEqual(rows[-1][-2:], ["Total", "231000.00"])

    def test_discarded_title_run_never_swallows_header(self):
        t = ("       PURCHASE  ORDER\n\n       PO No: PO-1\n\n"
             "       Item Code Description                  Qty  Unit   Rate      Amount\n"
             "       CEM-53    Cement OPC 53 bag 50kg       200  Bags   380.00    76000.00\n"
             "       STL-12    Steel TMT bar 12 mm          2.5  MT     62000.00  155000.00\n")
        self.assertEqual(_lt(t)[0][0][:2], ["Item Code", "Description"])

    def test_single_row_split_only_with_strict_alignment(self):
        ok = ("       Item Code Description                  Qty  Unit\n"
              "       PNT-01    Enamel paint drum            4    Nos\n")
        self.assertEqual(_lt(ok)[0][0], ["Item Code", "Description", "Qty", "Unit"]) if _lt(ok) else self.fail("no table")
        glued = ("       Item Code Description                  Qty  Unit\n"
                 "       PNT-01    Enamel paint drum for site    4  Nos\n")
        self.assertFalse(any(tb[0][:2] == ["Item Code", "Description"] for tb in _lt(glued)))   # not provable: never cut

    def test_glued_overflow_stays_unaligned_and_disclosed(self):
        t = ("       Item Code Description                  Qty  Unit   Rate      Amount\n"
             "       CEM-53    Cement OPC 53 grade 50 kg bag 200 Bags   380.00    76000.00\n"
             "       STL-12    Steel TMT bar 12 mm          2.5  MT     62000.00  155000.00\n")
        doc = dict(name="x.pdf", sha256="0" * 64)
        rows = [r for k, r, _ in tables._line_tables(doc, 1, "native_pdf", t)][0]
        glued = next(r for r in rows if any("Cement" in c.text for c in r))
        self.assertTrue(all(c.col == -1 and c.status == "REQUIRES_REVIEW" for c in glued))   # kept, never guessed
        self.assertIn("Cement OPC 53 grade 50 kg bag 200 Bags", [c.text for c in glued])


class CoverageDisplay(unittest.TestCase):
    def test_unresolved_examples_carry_locator_and_text(self):
        # defect seen in the real-browser run: every unresolved example printed page / line / excerpt as None
        ex = [e for c in R["cards"] for e in retrieve.coverage(c)["unresolved_examples"]]
        self.assertTrue(ex)
        for e in ex:
            self.assertTrue(e["page"] is not None or e["sheet"], e)              # a page or a worksheet
            self.assertTrue(e["line"] is not None or e["row"] is not None or e["cell"], e)
            self.assertTrue(e["excerpt"], e)


class OcrReadings(unittest.TestCase):
    def test_form_answer_composed_identifier_normalised_date(self):
        fr = families.form_readings(_card(RO, "claim_form_scan.png"))
        ans = next(f for f in fr if f["kind"] == "FORM_ANSWER" and "occurrence" in f["label"])
        self.assertEqual(ans["status"], "SOURCE_EXACT")
        self.assertIn("14-02-20 26 8:30", ans["value"])                          # the answer cell AS READ
        comp = next(f for f in fr if f["kind"] == "COMPOSED_IDENTIFIER")
        self.assertEqual((comp["value"], comp["status"]), ("FX-27-2403-4056-00000777", "COMPOSED_CANDIDATE"))
        self.assertEqual(comp["fragments"], ["FX-27-2403-4056", "00000777"])
        self.assertTrue(comp["requires_review"] and "INFERRED" in comp["transformation"])
        nd = next(f for f in fr if f["kind"] == "NORMALISED_DATE")
        self.assertEqual((nd["value"], nd["read_as"], nd["status"]), ("14-02-2026", "14-02-20 26", "OCR_NORMALISED_CANDIDATE"))

    def test_native_text_never_normalised(self):
        fr = families.form_readings(_card(R, "fir_full.txt"))
        self.assertFalse([f for f in fr if f["kind"] == "NORMALISED_DATE"])

    def test_split_amount_table_names_suspect_rows(self):
        chk = families.ocr_consistency(_card(RO, "stock_scan.png"))[0]
        # 2|10|500 + 1|4|300 + 45|900 = 210500 + 14300(read) + 45900 = 270700 vs printed total 3|70|700 = 370700
        self.assertEqual((chk["sum_of_rows"], chk["stated_total"], chk["difference"]), ("270700", "370700", "100000"))
        self.assertEqual(chk["status"], "DOES_NOT_RECONCILE")
        self.assertEqual([m["label"] for m in chk["malformed"]], ["Pulses"])     # '4' cannot be a thousands group
        self.assertEqual(chk["authority"]["status"], "DIAGNOSTIC_ONLY")

    def test_identifier_alternative_candidate_never_a_correction(self):
        c = families.identifier_candidates(RO["cards"])
        x = next(x for x in c if x["read_as"] == "FXP0L20260O91")   # O/0 misread twice
        self.assertEqual((x["candidate"], x["status"]), ("FX-POL-2026-0091", "UNVERIFIED_ALTERNATIVE"))
        self.assertLessEqual(x["edit_distance"], 3)
        self.assertIn("FXP0L20260O91", _card(RO, "claim_form_scan.png")["full_extraction"]["pages"][0]["text"])


class Families(unittest.TestCase):
    def test_policy_schedule(self):
        p = families.policy_profile(_card(R, "policy_schedule.txt"))
        f = {k: v[0]["value"] for k, v in p["fields"].items()}
        for k in ("policy_number", "insured_name", "total_sum_insured"):
            self.assertEqual(f[k], EX["policy"][k])
        self.assertIn(EX["policy"]["period_from"], f["period_of_insurance"])
        cl = p["clauses"]
        self.assertEqual([c["title"] for c in cl if c["kind"] == "CLAUSE"], EX["policy"]["clauses"])
        self.assertEqual([c["title"] for c in cl if c["kind"] == "WARRANTY"], EX["policy"]["warranties"])
        child = next(c for c in cl if c["number"] == "1.1")
        self.assertEqual(child["parent"], next(c for c in cl if c["kind"] == "EXCLUSION" and c["number"] == "1")["id"])
        foot = next(c for c in cl if c["kind"] == "FOOTNOTE")
        self.assertIn(EX["policy"]["footnote"], foot["wording"])
        cond = next(c for c in cl if c["kind"] == "CONDITION")
        self.assertNotIn("Earthquake", cond["wording"])                         # a footnote is never a clause's text

    def test_endorsement_effects_candidates_never_applied(self):
        p = families.policy_profile(_card(R, "endorsement.txt"))
        effs = {e for x in p["endorsement_effects"] for e in x["effects"]}
        self.assertEqual(effs, EX["endorsement"]["effects"])
        si = next(x for x in p["endorsement_effects"] if "REPLACEMENT" in x["effects"])
        self.assertIn(EX["endorsement"]["revised_si"], si["figures"])
        cp = families.compare_policies([_card(R, "policy_schedule.txt"), _card(R, "endorsement.txt")])
        self.assertEqual({r["field"]: r["status"] for r in cp["fields"]}["policy_number"], "EXACT_AGREEMENT")
        self.assertIn("never applied", cp["note"])

    def test_non_policy_mail_is_not_a_policy(self):
        self.assertIsNone(families.policy_profile(_card(R, "fir_full.txt")))

    def test_incident_dates_by_role_and_accounts(self):
        fir = families.incident_profile(_card(R, "fir_full.txt"))
        self.assertEqual(fir["dates_by_role"]["INCIDENT"], [EX["fir"]["incident"]])
        self.assertEqual(fir["dates_by_role"]["REPORTED"], [EX["fir"]["reported"]])
        self.assertEqual([r["value"] for r in fir["references"] if r["kind"] == "FIR"], [EX["fir"]["fir_no"]])
        self.assertEqual([q["quantity"] for q in fir["quantities"]], [EX["fir"]["stolen"]])
        self.assertTrue(fir["reported_statements"] and not fir["observations"])
        jir = families.incident_profile(_card(R, "jir_full.txt"))
        self.assertEqual(jir["dates_by_role"]["SURVEY"], [EX["jir"]["survey"]])
        self.assertEqual([q["quantity"] for q in jir["quantities"]], [EX["jir"]["observed_missing"]])
        self.assertTrue(any(EX["jir"]["reported_statement"] in s["text"] for s in jir["reported_statements"]))
        self.assertTrue(any("we observed" in s["text"] for s in jir["observations"]))

    def test_technical_zero_vs_missing(self):
        rec = families.technical_records(_card(R, "dgr.xlsx"))[0]
        self.assertEqual([(x["equipment"], x["date_parsed"]) for x in rec["zero"]], EX["dgr"]["zero"])
        self.assertEqual([(x["equipment"], x["date_parsed"]) for x in rec["missing"]], EX["dgr"]["missing"])
        self.assertEqual([x["fault"] for x in rec["faults"]], [EX["dgr"]["fault"]])
        cmpr = families.compare_technical([_card(R, "dgr.xlsx"), _card(R, "scada.csv")])
        st = {(r["equipment"], r["date"]): r["status"] for r in cmpr["rows"]}
        self.assertEqual(st[EX["technical_compare"]["discrepancy"][0]], "DISCREPANCY")
        self.assertEqual(st[EX["technical_compare"]["missing_in_one"][0]], "MISSING_IN_ONE")   # never 'zero'
        self.assertEqual(st[("INV-07", "2026-05-01")], "AGREEMENT")

    def test_engineering_needs_identity_evidence(self):
        # defect seen in the real-corpus sweep: one stray 'S. No.' / 'Model' in a mail or a bill made an engineering profile
        for n in ("fir_full.txt", "jir_full.txt", "po_4410.pdf", "invoice.pdf", "policy_schedule.txt", "incident.txt"):
            self.assertIsNone(families.engineering_profile(_card(R, n)), n)

    def test_engineering(self):
        e = families.engineering_profile(_card(R, "oem_service.docx"))
        a = {k: v[0]["value"] for k, v in e["attributes"].items()}
        self.assertEqual((a["make"], a["model"], a["serial_number"], a["ratio"]),
                         (EX["oem"]["make"], EX["oem"]["model"], EX["oem"]["serial"], EX["oem"]["ratio"]))
        spec = next(x for x in e["original_vs_replacement"] if x["parameter"] == EX["oem"]["replacement_param"])
        self.assertEqual((spec["original"], spec["replacement"], spec["status"]), ("1200 A", "1400 A", "DISCREPANCY"))
        self.assertTrue(e["failure_mechanism"] and e["recommendations"])


class Linkage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.L = transactions.link(R["cards"])

    def test_edges_by_printed_reference(self):
        got = {(e["from_document"], e["to_document"]) for e in self.L["edges"]}
        self.assertTrue(EX["link"]["edges"] <= got, EX["link"]["edges"] - got)

    def test_shortage_on_consignment_edges_only(self):
        item, got, ordered = EX["link"]["grn_short"]
        e = next(e for e in self.L["edges"] if (e["from_document"], e["to_document"]) == ("grn_77.pdf", "po_4410.pdf"))
        q = e["quantity_differences"][0]
        self.assertEqual((q["item"], q["status"], q["difference"]), (item, "DISCREPANCY", "10"))
        self.assertEqual([v["value"] for v in q["values"]], [got, ordered])
        miv = next(e for e in self.L["edges"] if e["from_document"] == "miv_12.pdf")
        self.assertEqual(miv["quantity_differences"], [])                     # an issue is a different movement
        self.assertFalse(miv["quantities_compared"])

    def test_register_rows(self):
        st = {x["reference"]: x["status"] for x in self.L["register_links"]}
        self.assertEqual(st["GRN-77"], "QUANTITY_AGREES")
        self.assertEqual(st["MIV-12"], "QUANTITY_AGREES")
        self.assertEqual(st[EX["link"]["missing_register_ref"]], "MISSING_SUPPORTING_DOCUMENT")
        self.assertNotIn("OB", st)                                             # an opening row names no document

    def test_duplicates_unmatched_reconciliation(self):
        self.assertIn(EX["link"]["duplicate_ref"], [x.get("reference") for x in self.L["duplicates"]])
        self.assertIn(EX["link"]["unmatched"], [x["document"] for x in self.L["unmatched"]])
        rc = next(x for x in self.L["reconciliation"] if x["register"] == "stock_cement.csv")
        self.assertEqual((rc["opening"], rc["receipts"], rc["issues"], rc["closing"], rc["closing_status"]),
                         ("40", "190", "90", "140", "AGREES"))
        self.assertEqual((rc["documented_receipts"], rc["receipts_status"]), ("190", "AGREES"))
        self.assertEqual((rc["documented_issues"], rc["issues_status"]), ("60", "DIFFERS"))   # MIV-13 is absent
        self.assertEqual(self.L["authority"]["status"], "DIAGNOSTIC_ONLY")


class QuestionAnswer(unittest.TestCase):
    def ask(self, q, docs=None):
        a = qa.answer(R, q, documents=docs)
        self.assertEqual(a["provider_calls"], 0)
        return a

    def test_policy_questions(self):
        a = self.ask("Which warranties are in the policy schedule?")
        self.assertIn("Fire Extinguisher Warranty", a["answer"])
        self.assertIn("Basement Warranty", a["answer"])
        a = self.ask("What does the footnote say about earthquake cover?")
        self.assertIn("separate excess of 10%", a["answer"])
        a = self.ask("What changed in the endorsement?")
        self.assertIn("2,75,00,000.00", a["answer"])
        self.assertIn("NOT applied", a["answer"])

    def test_incident_and_premise(self):
        a = self.ask("How many solar modules were stolen according to the FIR?")
        self.assertIn("24 Nos", a["answer"])
        a = self.ask("Why were 30 modules stolen?")
        self.assertEqual(a["premise_not_found"], ["30"])
        self.assertTrue(a["answer"].startswith("Premise check"))
        a = self.ask("Why were 24 modules stolen?")
        self.assertNotIn("premise_not_found", a)

    def test_technical_and_linkage(self):
        a = self.ask("On which dates was generation zero?")
        self.assertIn("01-05-2026", a["answer"])
        self.assertNotIn("02-05-2026: Generation (kWh) = (blank) (zero)", a["answer"])
        a = self.ask("Compare the DGR and the SCADA export")
        self.assertIn("missing in one", a["answer"])
        a = self.ask("Which register entries have no supporting document?")
        self.assertIn("MIV-13", a["answer"])
        self.assertNotIn("Payment to Zorvex", a["answer"])                       # the register noise is dropped
        a = self.ask("Is the GRN quantity different from the purchase order?")
        self.assertIn("difference 10", a["answer"])
        self.assertNotIn("has no document in the case", a["answer"])              # the whole case is linked

    def test_engineering(self):
        a = self.ask("What is the serial number in the OEM service report?")
        self.assertIn("FPS-11-00872", a["answer"])

    def test_derived_readings_in_answers(self):
        a = qa.answer(RO, "What is the claim number?")
        self.assertIn("FX-27-2403-4056-00000777", a["answer"])
        self.assertIn("composed identifier candidate", a["answer"])
        a = qa.answer(RO, "When did the occurrence take place?")
        self.assertIn("14-02-2026", a["answer"])
        a = qa.answer(RO, "What is the value of Pulses?")
        self.assertIn("WARNING", a["answer"])                                    # the table does not reconcile

    def test_one_word_file_stem_names_a_document_only_as_a_name(self):
        # defect found by the expanded corpus: 'the bank clause' resolved to bank.csv and hid the policy's clause
        self.assertNotIn("bank.csv", qa.resolve_documents(R, "Who is the financier named in the bank clause?"))
        self.assertIn("bank.csv", qa.resolve_documents(R, "What does the bank statement show?"))
        self.assertIn("scada.csv", qa.resolve_documents(R, "Compare the DGR and the SCADA export"))
        a = self.ask("Who is the financier named in the bank clause?")
        self.assertIn("Fictional Bank Ltd", a["answer"])

    def test_split_amount_check_is_ocr_only(self):
        # defect found by the expanded corpus: a native workbook register was read as split rupee groups
        self.assertEqual(families.ocr_consistency(_card(R, "stock_register.xlsx")), [])
        self.assertEqual(families.ocr_consistency(_card(R, "stock_cement.csv")), [])

    def test_workbook_comparison_duplicates_units_and_wording(self):
        from backend.docint import compare
        c = compare.compare(R["cards"], ["quote_a.xlsx", "quote_b.xlsx"])["items"][0]
        dup = next(u for u in c["unmatched_a"] if (u["item"] or {}).get("value") == "Solar module 540 Wp mono PERC")
        self.assertEqual(dup["status"], "AMBIGUOUS_DUPLICATE_DESCRIPTION")      # never NOT_FOUND
        cable = next(m for m in c["matched"] if (m["item_a"] or {}).get("value") == "DC cable 4 sq mm")
        self.assertEqual(next(f for f in cable["fields"] if f["field"] == "quantity")["status"], "UNIT_INCOMPATIBLE")
        self.assertEqual([(u["item"] or {}).get("value") for u in c["unmatched_b"]], ["Earthing kit"])
        inv = next(m for m in c["matched"] if (m["item_a"] or {}).get("value") == "String inverter 50 kW")
        self.assertEqual((inv["item_b"] or {}).get("value"), "Inverter, string type, 50 kW")   # same item, other words

    def test_label_with_value_on_the_next_line(self):
        # defect found by the accuracy benchmark: an OCR form prints the label as a heading and the value below it
        a = qa.answer(RO, "What is the name of the insured?", documents=["claim_form_scan.png"])
        self.assertIn('"## Name of Insured" -> "FICTIONAL GRAIN STORES"', a["answer"])
        self.assertIn("OCR reading, unverified", a["answer"])                   # an OCR passage says so

    def test_absent_stays_not_found(self):
        a = qa.answer(R, "What is the vessel name?")    # 'name' alone never makes the insured / vendor name the answer
        self.assertEqual(a["status"], "NOT_FOUND")


def _fake(reply, complete=True):
    seen = []

    def call(prompt_text):
        seen.append(prompt_text)
        return dict(text=reply if isinstance(reply, str) else json.dumps(reply), complete=complete)
    call.seen = seen
    return call


class Assisted(unittest.TestCase):
    Q = "How many modules were observed missing in the joint inspection?"

    def test_disabled_by_default_no_call(self):
        n = len(CALLS)
        a = assisted.answer(R, self.Q)
        self.assertFalse(a["assisted"]["invoked"])
        self.assertEqual((a["provider_calls"], a["mode"]), (0, qa.MODE))
        self.assertEqual(len(CALLS), n)

    def _pack_id(self, text):
        det = qa.answer(R, self.Q)
        pack = assisted.evidence_pack(R, self.Q, None, det)
        return next(x["id"] for x in pack if text in x["text"])

    def test_grounded_reply_accepted(self):
        e = self._pack_id("22 Nos. modules")
        call = _fake(dict(status="ANSWERED", statements=[dict(text="22 Nos. modules were observed missing from Block B.",
                                                               evidence=[e])]))
        a = assisted.answer(R, self.Q, call=call)
        self.assertTrue(a["assisted"]["accepted"])
        self.assertEqual((a["mode"], a["provider_calls"]), (assisted.MODE, 1))
        self.assertIn("22 Nos. modules", a["answer"])
        self.assertIn("Deterministic evidence answer", a["answer"])
        self.assertIn("ONLY the numbered evidence", call.seen[0])

    def test_fabricated_citation_and_value_rejected(self):
        e = self._pack_id("22 Nos. modules")
        call = _fake(dict(status="ANSWERED", statements=[dict(text="25 modules were missing.", evidence=[e]),
                                                         dict(text="22 Nos. modules were missing.", evidence=["E999"])]))
        a = assisted.answer(R, self.Q, call=call)
        self.assertFalse(a["assisted"]["accepted"])
        reasons = {x["reason"] for x in a["assisted"]["rejected"]}
        self.assertEqual(reasons, {"VALUE_NOT_IN_CITED_EVIDENCE", "CITATION_NOT_IN_EVIDENCE"})
        self.assertEqual(a["mode"], qa.MODE)                                     # the deterministic answer stands

    def test_conclusion_malformed_incomplete_fall_back(self):
        e = self._pack_id("22 Nos. modules")
        a = assisted.answer(R, self.Q, call=_fake(dict(status="ANSWERED", statements=[
            dict(text="The claim is admissible for 22 Nos. modules.", evidence=[e])])))
        self.assertEqual(a["assisted"]["rejected"][0]["reason"], "UNSUPPORTED_CLAIM_CONCLUSION")
        a = assisted.answer(R, self.Q, call=_fake("```json\n{}\n```"))
        self.assertEqual(a["assisted"]["reason"], "MALFORMED_REPLY")
        a = assisted.answer(R, self.Q, call=_fake("", complete=False))
        self.assertEqual(a["assisted"]["reason"], "PROVIDER_INCOMPLETE")
        self.assertEqual(a["mode"], qa.MODE)

    def test_enabled_router_path_is_the_one_entry_point(self):
        os.environ["DOCINT_ASSISTED_QA_ENABLED"] = "true"
        try:
            n = len(CALLS)
            a = assisted.answer(R, self.Q)          # poisoned transport: the refusal is disclosed, never pretended
            self.assertTrue(a["assisted"]["invoked"])
            self.assertFalse(a["assisted"].get("accepted"))
            self.assertEqual(a["mode"], qa.MODE)
            self.assertGreater(len(CALLS), n)
        finally:
            os.environ.pop("DOCINT_ASSISTED_QA_ENABLED", None)


class Routes(unittest.TestCase):
    def test_routes(self):
        import asyncio
        from backend.api import query
        fam = asyncio.run(query.docint_families(CASE, name="dgr.xlsx"))
        self.assertEqual(fam["documents"][0]["families"], ["technical_records"])
        lk = asyncio.run(query.docint_links(CASE))
        self.assertTrue(lk["edges"])
        resp = asyncio.run(query.docint_ask(CASE, query.AskRequest(question="Which warranties are in the policy schedule?",
                                                                   assisted=True)))
        body = json.loads(resp.body)
        self.assertFalse(body["assisted"]["invoked"])
        self.assertEqual(body["provider_calls"], 0)


class Frontend(unittest.TestCase):
    def test_view_only_families_and_pagination(self):
        import ast
        src = open(os.path.join(ROOT, "frontend", "components", "document_analysis.py"), encoding="utf-8").read()
        tree = ast.parse(src)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for forbidden in ("analyse_case", "registers", "answer", "submit", "passages", "link", "case_profile", "policy_profile"):
            self.assertNotIn(forbidden, names)
        self.assertIn("def _render_families(", src)
        self.assertIn('"Families"', src)
        self.assertIn("INFO_PAGE = 500", src)
        self.assertNotIn("limit=1000", src)
        ws = open(os.path.join(ROOT, "frontend", "services", "workspace.py"), encoding="utf-8").read()
        self.assertIn("assisted=bool(assisted)", ws)


if __name__ == "__main__":
    unittest.main(verbosity=2)
