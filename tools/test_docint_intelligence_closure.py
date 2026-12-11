"""Universal Document Analyser FINAL INTELLIGENCE CLOSURE suite (2026-12-11): the twelve independent blockers IA-01 ..
IA-12 as maintained controls (IA-12, the live runner, is `test_docint_live_runner.py`).

Offline: the synthetic FICTIONAL fixtures (`_docint_universal_fixture`, `_docint_family_fixture`) plus three inline
documents, temp upload / DOCINT / review stores, provider transports poisoned, `load_project_env` stubbed. Every
expected value is written by hand from the fixture text -- never copied from analyser output.

  Scope (IA-01)        explicit selection is the scope; a named excluded document is disclosed; follow-up context;
                       another case's documents never answer; the assisted path sends no refused / out-of-scope text
  Assisted (IA-02)     constrained extractive validation: negation, attribution, unit, role, OCR certainty, cause,
                       aggregation, financial paraphrase, quote; only the source clause is printed
  Movements (IA-03)    receipt shortfall answered with its documents; an unsupported register entry never borrows a
                       similar reference
  Units (IA-04)        incompatible units are never subtracted; specification comparison per attribute
  Completeness (IA-05) item-level changes and totals, clauses, footnotes, formulas, absence, every occurrence, a passage
                       after 1,000 lines, a short uploaded note
  Families (IA-06)     dates by role, reported vs observed vs explained quantities, endorsement subject, warranty wording,
                       original vs replacement
  Temporal (IA-07)     a missing reading is never zero; equipment + date narrowing; difference of printed values
  Candidates (IA-08)   a selected candidate must be a current reading of the target
  Review (IA-09)       a correction propagates beside the source into answers and comparisons; replacement makes it
                       STALE; a removed document answers nothing
  Premise (IA-10)      a false premise is rejected with the printed value
  Citations (IA-11)    every source citation binds the current document version and content hash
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
import backend.env_loader as _env  # noqa: E402

_env.load_project_env = lambda *a, **k: ""
TMP = tempfile.mkdtemp(prefix="docint_ic_", dir=os.path.join(ROOT, "storage") if os.path.isdir(os.path.join(ROOT, "storage")) else None)
os.environ.update(UPLOAD_DIR=os.path.join(TMP, "uploads"), DOCINT_DIR=os.path.join(TMP, "docint"),
                  OCR_CACHE_DIR=os.path.join(TMP, "ocr_cache"),
                  DOCINT_REVIEW_OPERATORS=os.path.join(TMP, "docint", "review_operators.json"))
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
from backend.docint import assisted, qa, review  # noqa: E402
from backend.docint.service import analyse_case  # noqa: E402

CASE, OTHER = "ic_case", "ic_other"


def setUpModule():
    global R
    d = os.path.join(TMP, "uploads", CASE)
    ufx.build(d)
    ffx.build(d)
    with open(os.path.join(d, "long_memo.txt"), "w", encoding="utf-8") as f:
        f.write("TECHNICAL MEMORANDUM\n" + "\n".join("UNIQUEPASSAGE%04d archived operating note." % i
                                                   for i in range(1, 1106)) + "\nFINALPASSAGE zirconium valve seal.")
    with open(os.path.join(d, "browser_upload.txt"), "w", encoding="utf-8") as f:
        f.write("BROWSER UPLOAD NOTE\nThe seal is violet.\n")
    o = os.path.join(TMP, "uploads", OTHER)
    os.makedirs(o)
    with open(os.path.join(o, "separate.txt"), "w", encoding="utf-8") as f:
        f.write("INSURER NOTE\nReference: DISTINCT-9981\nSpecial detail: saffron crane\n")
    os.makedirs(os.environ["DOCINT_DIR"], exist_ok=True)
    with open(os.environ["DOCINT_REVIEW_OPERATORS"], "w", encoding="utf-8") as f:
        json.dump(dict(operators=[dict(actor_id="TEST-ACTOR-ic", token_sha256=review.token_hash("tok-ic"),
                                       cases=[CASE], test_actor=True)]), f)
    R = analyse_case(CASE)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def ask(q, docs=None, ctx=None, r=None):
    return qa.answer(r or R, q, docs, ctx)


def flat(a):
    return " ".join(str(a.get(k) or "") for k in ("direct_answer", "answer"))


def card(r, name):
    return next(c for c in r["cards"] if c["identification"]["name"] == name)


def fake(reply, complete=True):
    seen = []

    def call(prompt_text):
        seen.append(prompt_text)
        return dict(text=reply(prompt_text) if callable(reply) else json.dumps(reply), complete=complete)
    call.seen = seen
    return call


class Scope(unittest.TestCase):
    def test_named_excluded_document_is_disclosed_never_read(self):
        a = ask("What special condition is printed in invoice.pdf?", ["estimate.pdf"])
        self.assertEqual(a["status"], "SCOPE_CONFLICT")
        self.assertNotIn("covered vehicle", flat(a))
        self.assertTrue(all(c.get("document") != "invoice.pdf" for c in a.get("citations") or []))

    def test_other_case_never_answers_and_own_case_does(self):
        a = ask("What detail about saffron crane is in this claim?")
        self.assertEqual(a["status"], "NOT_FOUND")
        self.assertNotIn("DISTINCT-9981", flat(a))
        b = qa.answer(analyse_case(OTHER), "What detail about saffron crane is stated?")
        self.assertIn("saffron crane", flat(b))

    def test_follow_up_keeps_the_selected_scope(self):
        a = ask("What arrangements for a crane are required by the repair quotation?", ["estimate.pdf"])
        b = ask("And what is its validity?", None, a.get("context"))
        self.assertIn("30 days", flat(b))
        self.assertEqual(set(b.get("documents") or []), {"estimate.pdf"})

    def test_assisted_sends_no_refused_or_out_of_scope_text(self):
        call = fake(dict(status="ANSWERED", statements=[]))
        a = assisted.answer(R, "What special condition is printed in invoice.pdf?", ["estimate.pdf"], call=call)
        self.assertEqual((a["assisted"]["invoked"], a["assisted"]["reason"], call.seen), (False, "SCOPE_REFUSED", []))
        q = "Explain the OEM warranty for surge damage."
        det = ask(q, ["oem_report.docx"])
        pack = assisted.evidence_pack(R, q, det.get("documents"), det)
        self.assertTrue(pack)
        self.assertEqual({x["document"] for x in pack}, {"oem_report.docx"})


PACK = [dict(id="E1", document="oem_report.docx", where="oem_report.docx p.1 line 4", route="NATIVE",
             text="Recommendation: replace the IGBT stack; warranty does not cover surge damage."),
        dict(id="E2", document="dgr.csv", where="dgr.csv row 2", route="NATIVE",
             text="INV-07 generation 1250 kWh; original voltage 1100 V; observed missing 22 modules."),
        dict(id="E3", document="scan.pdf", where="scan.pdf p.1 line 3", route="OCR",
             text="OCR reading, unverified: 720 bags reported damaged."),
        dict(id="E4", document="policy_schedule.txt", where="policy_schedule.txt p.1 line 22", route="NATIVE",
             text="* Earthquake cover, where opted, carries a separate excess of 10% of the claim amount.")]


class Assisted(unittest.TestCase):
    def check(self, text, ev, quote=None):
        st = dict(text=text, evidence=ev)
        if quote is not None:
            st["quote"] = quote
        v = assisted.validate(json.dumps(dict(status="ANSWERED", statements=[st])), PACK)
        return (v["rejected"][0]["reason"] if v["rejected"] else None), v

    def test_reviewer_witnesses_rejected_for_their_own_reason(self):
        for text, ev, reason in [
                ("The warranty covers surge damage.", ["E1"], "NEGATION_MISMATCH"),
                ("The insurer confirmed that the warranty covers surge damage.", ["E1"], "ATTRIBUTION_NOT_IN_EVIDENCE"),
                ("Generation was 1250 MW.", ["E2"], "WRONG_UNIT"),
                ("Generation was 9999 kWh.", ["E2"], "VALUE_NOT_IN_CITED_EVIDENCE"),
                ("Original voltage was 100 V.", ["E2"], "VALUE_NOT_IN_CITED_EVIDENCE"),
                ("The rated voltage was 1250 V.", ["E2"], "WRONG_UNIT"),
                ("The IGBT failed because of negligent maintenance.", ["E1"], "CAUSE_NOT_IN_EVIDENCE"),
                ("Exactly 720 bags were damaged.", ["E3"], "OCR_UNCERTAINTY_REMOVED"),
                ("The insurer must pay the full claim.", ["E1"], "UNSUPPORTED_CLAIM_CONCLUSION"),
                ("All modules were missing.", ["E2"], "UNSUPPORTED_AGGREGATION"),
                ("The warranty excludes surge damage.", ["E999"], "CITATION_NOT_IN_EVIDENCE"),
                ("720 bags were damaged.", ["E3"], "QUALIFIER_DROPPED"),
                ("Earthquake cover carries a separate excess of 10% of the claim amount.", ["E4"], "CONDITION_DROPPED"),
                ("The OEM is liable for the IGBT stack.", ["E1"], "UNSUPPORTED_CLAIM_CONCLUSION"),
                ("The voltage was 1250 kWh.", ["E2"], "VALUE_ROLE_MISMATCH")]:
            self.assertEqual(self.check(text, ev)[0], reason, text)

    def test_faithful_restatements_pass(self):
        for text, ev in [("The warranty does not cover surge damage.", ["E1"]), ("720 bags reported damaged.", ["E3"]),
                         ("The original voltage was 1100 V.", ["E2"]), ("22 modules were observed missing.", ["E2"]),
                         ("Earthquake cover, where opted, carries a separate excess of 10% of the claim amount.",
                          ["E4"])]:
            self.assertIsNone(self.check(text, ev)[0], text)
        self.assertEqual(self.check("The warranty does not cover surge damage.", ["E1"], "warranty excludes surge")[0],
                         "QUOTE_NOT_VERBATIM")
        for bad in ("```json\n{}\n```", "prose", json.dumps(dict(status="YES", statements=[]))):
            self.assertFalse(assisted.validate(bad, PACK)["ok"])

    def test_injected_negation_reversal_rejected_end_to_end(self):
        def reply(p):
            import re
            eid = next((m.group(1) for m in re.finditer(r"\[(E\d+)\][^\n]*does not cover surge damage", p)), "E1")
            return json.dumps(dict(status="ANSWERED", statements=[dict(text="The warranty covers surge damage.",
                                                                      evidence=[eid])]))
        a = assisted.answer(R, "Does the OEM warranty cover surge damage?", ["oem_report.docx"], call=fake(reply))
        self.assertFalse(a["assisted"]["accepted"])
        self.assertEqual(a["assisted"]["rejected"][0]["reason"], "NEGATION_MISMATCH")
        self.assertEqual(a["mode"], qa.MODE)
        self.assertNotIn("covers surge damage", a["answer"].replace("does not cover surge damage", ""))

    def test_accepted_answer_prints_the_source_clause_with_its_place(self):
        def reply(p):
            import re
            eid = next(m.group(1) for m in re.finditer(r"\[(E\d+)\][^\n]*does not cover surge damage", p))
            return json.dumps(dict(status="ANSWERED", statements=[dict(text="The warranty does not cover surge damage.",
                                                                      evidence=[eid])]))
        a = assisted.answer(R, "Does the OEM warranty cover surge damage?", ["oem_report.docx"], call=fake(reply))
        self.assertTrue(a["assisted"]["accepted"])
        self.assertIn('"warranty does not cover surge damage." — oem_report.docx', a["answer"])
        self.assertIn("not proof of meaning", a["answer"])
        self.assertIn(a["status"], ("ANSWERED", "PARTIAL"))


class Movements(unittest.TestCase):
    def test_receipt_shortfall(self):
        a = ask("Was every bag on PO-4410 received, and which source records the shortfall?",
                ["po_4410.pdf", "invoice_9001.pdf", "grn_77.pdf"])
        t = flat(a)
        self.assertTrue(t.lstrip().startswith("No"), t[:200])
        for s in ("190", "200", "10 Bags fewer"):
            self.assertIn(s, t)
        self.assertIn("grn_77.pdf", {c.get("document") for c in a["citations"]})

    def test_unsupported_entry_never_borrows_a_similar_reference(self):
        t = flat(ask("What supports the register entry MIV-13?", ["stock_cement.csv", "miv_12.pdf"]))
        self.assertIn("MIV-13", t)
        self.assertIn("not substituted", t)


class Units(unittest.TestCase):
    def test_incompatible_units_never_subtracted(self):
        t = flat(ask("Can the 0.5 km cable line be subtracted directly from the 500 m line?",
                     ["quote_a.xlsx", "quote_b.xlsx"]))
        self.assertNotIn("499.5", t)
        self.assertRegex(t.lower(), r"unit|conversion")

    def test_specification_comparison(self):
        t = flat(ask("Compare the copper and aluminium transformer schedules for voltage ratio and cooling.",
                     ["spec_a.txt", "spec_b.txt"]))
        for s in ("33/0.433", "33/0.415", "ONAN", "ONAF"):
            self.assertIn(s, t)


class Completeness(unittest.TestCase):
    def test_item_changes_extra_item_and_totals(self):
        t = flat(ask("For each line on the repair estimate and final invoice, give the quantity and rate changes and "
                     "list any extra billed item.", ["estimate.pdf", "invoice.pdf"])).replace(",", "")
        for s in ("CT-11", "TRN-9", "121500", "131500", "10000"):
            self.assertIn(s, t)

    def test_clauses_footnotes_formula_absence(self):
        self.assertIn("crane to be arranged by the insured",
                      flat(ask("What arrangements for a crane are required by the repair quotation?", ["estimate.pdf"])).lower())
        t = flat(ask("Read the earthquake excess footnote in the fire policy.", ["policy_schedule.txt"]))
        self.assertIn("where opted", t)
        self.assertIn("10%", t)
        t = flat(ask("Give the cache state and original formula in the Stock worksheet closing total.",
                     ["stock_register.xlsx"]))
        self.assertIn("=SUM(G3:G6)", t)
        a = ask("Which source identifies the shipping vessel?", ["estimate.pdf", "invoice.pdf"])
        self.assertEqual(a["status"], "NOT_FOUND")

    def test_every_occurrence_long_document_and_short_note(self):
        a = ask("Show every occurrence of INV-SN-88231-K and attribute the observation.", ["incident.txt", "oem_report.docx"])
        self.assertEqual({c.get("document") for c in a["citations"] if "INV-SN-88231-K" in str(c.get("text"))},
                         {"incident.txt", "oem_report.docx"})
        self.assertIn("zirconium valve seal", flat(ask("Retrieve the passage containing FINALPASSAGE.", ["long_memo.txt"])))
        a = ask("What colour is the seal in browser_upload.txt?")
        self.assertEqual(a["status"], "ANSWERED")
        self.assertIn("violet", flat(a))


class Families(unittest.TestCase):
    def test_dates_by_role(self):
        t = flat(ask("Do the incident and police intimation give the same day of loss? Cite both dates.",
                     ["fir.txt", "incident.txt"]))
        self.assertTrue(t.lstrip().startswith("No"), t[:200])
        self.assertIn("14-02-2026", t)
        self.assertIn("15-02-2026", t)

    def test_reported_observed_explained(self):
        t = flat(ask("Why were 24 stolen modules not all observed missing at the joint inspection?",
                     ["fir_full.txt", "jir_full.txt"]))
        for s in ("24", "22", "2 modules were removed earlier for repair"):
            self.assertIn(s, t)

    def test_endorsement_subject_and_warranty_wording(self):
        t = flat(ask("Has the endorsement removed the extinguisher maintenance warranty?",
                     ["policy_schedule.txt", "endorsement.txt"]))
        self.assertTrue(t.lstrip().startswith("No"), t[:200])
        self.assertIn("Basement", t)
        t = flat(ask("Explain what the OEM wrote about surge damage and the warranty.", ["oem_report.docx"]))
        self.assertIn("does not cover surge damage", t)

    def test_original_vs_replacement(self):
        t = flat(ask("How did the original DC voltage compare to the proposed replacement in the OEM report?",
                     ["oem_report.docx"]))
        for s in ("1500 V", "1100 V", "1250 kW"):
            self.assertIn(s, t)


class Temporal(unittest.TestCase):
    def test_missing_is_never_zero(self):
        t = flat(ask("How do the two records describe the INV-07 energy reading on 2 May 2026?", ["dgr.xlsx", "scada.csv"]))
        self.assertIn("MISSING", t)
        self.assertIn("1250", t)
        self.assertNotRegex(t, r"(?i)\bINV-07\b[^\n]{0,60}\b0(?:\.0+)? kWh")

    def test_equipment_and_date_narrowing_with_difference(self):
        t = flat(ask("On 1 May 2026, what do the DGR and SCADA print for INV-08 and by how much do they differ?",
                     ["dgr.xlsx", "scada.csv"]))
        self.assertIn("5020", t)
        self.assertIn("5022", t)
        self.assertRegex(t, r"\b2(?:\.0+)? kWh")


class Review(unittest.TestCase):
    """IA-08 + IA-09: one ordered lifecycle (candidate, correction, replacement, removal)."""

    def test_lifecycle(self):
        r = analyse_case(CASE)
        fact = next(f for f in r["evidence_facts"] if f["source_document"] == "invoice.pdf"
                    and f.get("fact_key") == "docint.total.total_unlabelled")
        c = card(r, "invoice.pdf")
        t = dict(fact_id=fact["fact_id"], document="invoice.pdf", document_version_id=c["document_version_id"],
                 original_hash=c["identification"]["sha256"])
        # IA-08: a value of one's own is never a 'reviewed source reading'
        other = next(f for f in r["evidence_facts"] if f["source_document"] == "fir.txt")
        oc = card(r, "fir.txt")
        with self.assertRaises(review.ReviewError) as e:
            review.submit(CASE, "tok-ic", dict(target=dict(fact_id=other["fact_id"], document="fir.txt",
                                                           document_version_id=oc["document_version_id"],
                                                           original_hash=oc["identification"]["sha256"]),
                                               action="SELECT_CANDIDATE", selected_value="INVENTED-CANDIDATE-998877",
                                               reason="test", expected_token="NO_DECISION"),
                          evidence_facts=r["evidence_facts"], cards=r["cards"])
        self.assertEqual(e.exception.code, "CANDIDATE_NOT_FOUND")
        # IA-09: the correction stands BESIDE the source value in answers and comparisons
        review.submit(CASE, "tok-ic", dict(target=t, action="CORRECT", corrected={"value": "132000.00"},
                                           displayed_value=fact["value"], expected_token="NO_DECISION",
                                           reason="TEST correction for propagation", request_id="ic-1"),
                      evidence_facts=r["evidence_facts"], cards=r["cards"])
        r = analyse_case(CASE)
        tx = flat(ask("What total amount does invoice.pdf state?", ["invoice.pdf"], r=r))
        self.assertIn("131500", tx.replace(",", ""))
        self.assertIn("132000", tx.replace(",", ""))
        self.assertIn("TEST-ACTOR-ic", tx)
        tx = flat(ask("Compare the invoice and estimate totals after the review correction.",
                      ["estimate.pdf", "invoice.pdf"], r=r)).replace(",", "")
        self.assertIn("132000", tx)
        self.assertIn("131500", tx)
        # replacement: the old value is not current and the correction is STALE, never applied
        ufx._pdf(os.path.join(TMP, "uploads", CASE, "invoice.pdf"), "TAX INVOICE", "Invoice No", "INV-7781", "21-03-2026",
                 ufx.INVOICE_ROWS, "141500.00", extra=("Special condition: goods to be transported in covered vehicle only.",))
        r = analyse_case(CASE)
        tx = flat(ask("What total is stated by invoice.pdf now?", ["invoice.pdf"], r=r)).replace(",", "")
        self.assertIn("141500", tx)
        self.assertNotIn("131500", tx)
        self.assertIn("NOT applied", tx)
        # removal: no previous total answers a question about the removed document
        os.remove(os.path.join(TMP, "uploads", CASE, "invoice.pdf"))
        r = analyse_case(CASE)
        a = ask("What total is stated by invoice.pdf after its removal?", ["invoice.pdf"], r=r)
        self.assertNotIn("141500", flat(a).replace(",", ""))
        self.assertNotIn("131500", flat(a).replace(",", ""))
        self.assertIn(a["status"], ("SCOPE_CONFLICT", "NOT_FOUND", "INVALID"))


class Premise(unittest.TestCase):
    def test_false_premise_rejected_with_the_printed_value(self):
        t = flat(ask("Why does the invoice charge 9 current transformers?", ["invoice.pdf"]))
        self.assertRegex(t, r"\b4 Nos\b")
        self.assertIn("9", t)
        self.assertRegex(t.lower(), r"not|no ")


class Generalisation(unittest.TestCase):
    """The common mechanisms corrected after the unseen-question controls (premise unit noun, 'A and its B',
    two-document set difference, printed quantities of a cross-movement edge) -- phrased differently from the controls."""

    def test_premise_with_a_unit_names_the_printed_value(self):
        t = flat(ask("Why does the GRN record 150 bags of cement?", ["grn_77.pdf"]))
        self.assertIn("'150'", t)
        self.assertIn("190", t)

    def test_two_attributes_of_one_subject_are_both_answered(self):
        a = ask("What is the invoice number and its date?", ["invoice.pdf"])
        self.assertEqual(a.get("intent"), "COMPOUND")
        self.assertIn("INV-7781", flat(a))
        self.assertIn("21-03-2026", flat(a))
        self.assertNotEqual(ask("What is the difference between the estimate and the invoice?",
                                ["estimate.pdf", "invoice.pdf"]).get("intent"), "COMPOUND")

    def test_set_difference_between_two_documents_is_a_comparison(self):
        a = ask("Which line is on the invoice but not in the estimate?", ["estimate.pdf", "invoice.pdf"])
        self.assertEqual(a.get("intent"), "COMPARE")
        self.assertIn("TRN-9", flat(a))
        self.assertNotEqual(ask("Is the crane not in the estimate?", ["estimate.pdf"]).get("intent"), "COMPARE")

    def test_relational_verb_is_never_an_absent_modifier(self):
        # 'concerns' frames the question; it is not an absent thing ('saffron crane' still is)
        a = ask("Which condition concerns notice of loss?", ["policy_schedule.txt"])
        self.assertNotEqual(a["status"], "NOT_FOUND")
        self.assertIn("within 7 days", flat(a))
        self.assertEqual(ask("What detail about saffron crane is in the estimate?", ["estimate.pdf"])["status"], "NOT_FOUND")

    def test_cross_movement_edge_prints_each_sides_quantity_uncompared(self):
        t = flat(ask("How many bags did MIV-12 issue against the GRN?", ["miv_12.pdf", "grn_77.pdf"]))
        self.assertIn("quantities not compared", t)
        self.assertRegex(t, r"miv_12\.pdf [^;]*\b60 Bags")
        self.assertNotIn("difference 130", t)


class Citations(unittest.TestCase):
    def test_source_citations_bind_version_and_hash(self):
        r = analyse_case(CASE)
        cards = {c["identification"]["name"]: c for c in r["cards"]}
        for q, docs in [("Show every occurrence of INV-SN-88231-K and attribute the observation.",
                         ["incident.txt", "oem_report.docx"]),
                        ("What arrangements for a crane are required by the repair quotation?", ["estimate.pdf"]),
                        ("How do the two records describe the INV-07 energy reading on 2 May 2026?",
                         ["dgr.xlsx", "scada.csv"])]:
            cites = [c for c in ask(q, docs, r=r)["citations"] if c.get("document") in cards and not c.get("derived")]
            self.assertTrue(cites, q)
            for c in cites:
                cd = cards[c["document"]]
                self.assertEqual((c.get("document_version_id"), c.get("source_hash")),
                                 (cd["document_version_id"], cd["identification"]["sha256"]), (q, c.get("where")))


class ZeroCalls(unittest.TestCase):
    def test_zz_no_provider_call(self):
        self.assertEqual(CALLS, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
