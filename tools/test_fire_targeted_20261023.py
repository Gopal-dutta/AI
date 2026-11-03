"""Frozen responses + synthetic Fire regressions; no provider or live case writes."""
import copy
import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import _report_quality_fixture as FX
from backend.ocr import sarvam_ocr as SO
cached_image_reader = SO.sarvam_ocr_image_bytes
TMP = FX.tmpdir("fire_targeted_")
FX.offline(TMP)
from backend.api import report as R
from backend.rag import fire_coverage as FC, fire_evidence as FE, repo_fill as RF
from backend.rag import statement_fidelity as SF, repo_narrative as RN, evidence_reconcile as ER
from backend.rag import policy_particulars as PP, affected_items as AI
from backend.rag.fire_source_review import date_key
from backend.rag.report_prefetch import _restore_api_authoritative
from backend.ocr.sarvam_ocr import _normalize_job_pages

checks = 0


def ok(value, message):
    global checks
    checks += 1
    assert value, message


# Always exercise the release-critical contracts with fictional evidence. Optional
# private snapshots below add corpus checks; their absence must not skip this suite.
synthetic_fields = {FC.SCHEDULE_KEY: json.dumps([
    {"description": "Contents", "amount": "9,87,650", "level": 1},
    {"description": "Plant and Machinery", "amount": "9,87,650", "level": 2},
    {"description": "Floater Stocks", "amount": "1,20,000", "level": 1}])}
for name, category in (("raw material stock", "stock"), ("roof sheets", "building"),
                       ("office furniture", "contents"), ("computer", "plant/machinery")):
    allocation = FC.assessment(synthetic_fields, [name])[0]
    ok(category in allocation["property_categories"], "synthetic: property category " + name)
    ok(allocation["status"] == "REQUIRES_REVIEW", "synthetic: category never certifies coverage " + name)
ok(not FC.assessment(synthetic_fields, ["roof sheets"])[0]["potential_schedule_entries"],
   "synthetic: an unscheduled building interest is unresolved, never invented or denied")
ok(not FC.assessment({FC.SCHEDULE_KEY: [{"description": "Burglary Contents", "applies_to_loss": False}]},
                     ["Contents"])[0]["potential_schedule_entries"],
   "synthetic: an unrelated peril supplies no candidate coverage")
denial = [{"key": "purview", "subsections": [{"paras": [
    "Hence, we found the damaged items are not covered under the policy."]}]}]
ok("BLANKET_NON_COVERAGE" in {r["code"] for r in FE.check(denial, [], synthetic_fields, pkg={})},
   "synthetic: blanket non-coverage remains a release-review finding")
for value in ("12/10/2026", "12 October 2026", "2026-10-12", "१२/१०/२०२६"):
    ok(date_key(value) == (2026, 10, 12), "synthetic: date normalization " + value)
ok(date_key("31/02/2026") is None and date_key("1210/12026") is None,
   "synthetic: impossible or garbled dates are never guessed")
api = {"date_of_loss": "12-10-2026", "insured": "Synthetic Targeted Unit Limited"}
edited = {"date_of_loss": "11-10-2026", "insured": "Another fictional name"}
_restore_api_authoritative(edited, {}, api, fire_ila=True)
ok(edited == api, "synthetic: API dates and insured identity retain display precedence")
ambiguous = {"source_document": "Synthetic witness statement.txt", "source_pages": "1",
             "source_language": "English", "speaker_role": "Witness", "speaker_name": "",
             "transcription_original": "I installed an S HP pump.",
             "translation_english": "I installed an S HP pump."}
before_review = copy.deepcopy(ambiguous)
ok("EQUIPMENT_RATING_AMBIGUOUS" in {h["code"] for h in SF.review_hints(ambiguous)},
   "synthetic: alphabetic equipment rating requires human review")
ok(ambiguous == before_review, "synthetic: review preserves the original and English readings")
ambiguous["fidelity"] = SF.check(ambiguous, ambiguous["transcription_original"], False)
statement_fields = {SF.STATEMENT_KEY: json.dumps({"statements": [ambiguous]})}
views = SF.statement_views(statement_fields)
ok(views[0]["draft"] and any(b["code"] == "STATEMENT_REVIEW_REQUIRED" for b in SF.release_blockers(views)),
   "synthetic: equal English OCR cannot auto-approve an ambiguous rating for FINAL")
approved_text = "I installed a 5 HP pump."
statement_fields[SF.text_key(0)] = approved_text
statement_fields[SF.APPROVAL_KEY] = json.dumps([
    SF.make_approval(ambiguous, approved_text, "Synthetic reviewer", "2026-11-03")])
approved = SF.statement_views(statement_fields, {SF.text_key(0): {"source": "manual"}})[0]
ok(approved["verification"] == SF.HUMAN_APPROVED and approved["text"] == approved_text,
   "synthetic: attributed approval preserves the human correction verbatim")
ok(FX.NET["calls"] == 0, "synthetic: zero provider/network calls")


_FIXTURES = ROOT / "tools/fixtures/fire_targeted_20261023"
if not all((_FIXTURES / (cid + ".json")).exists() for cid in ("05089", "04932")):
    # the frozen real-case snapshots are local evidence (claim records), never committed
    print("SKIP: frozen real-case snapshots absent (%s) -- private snapshot checks not run" % _FIXTURES)
    print("%d checks, 0 failed; zero paid provider calls" % checks)
    sys.exit(0)
fixtures = {cid: json.loads((_FIXTURES / (cid + ".json")).read_text(encoding="utf-8"))
            for cid in ("05089", "04932")}

case = fixtures["05089"]
report = copy.deepcopy(case["report"])
fields, prov = report["raw_fields"], report["field_provenance"]
schedule = FC.schedule(case["repo"])
fields[FC.SCHEDULE_KEY] = json.dumps(schedule)
ok(len(schedule) == 3, "Contents, Floater Stocks and machinery detail all retained")
ok([r["amount"] for r in schedule] == ["1,000,000.00", "300,000.00", "1,000,000.00"],
   "scheduled parent and child values preserved without summation")
model = R.compose_fire_ila(report)
purview = FE._flat(next(s for s in model["sections"] if s["key"] == "purview"))
ok("damaged items are not covered" not in purview, "05089 false blanket denial removed in real composer")
ok(all(x in purview for x in ("Floater", "Plant and Machinery", "Contents")), "all potential schedule categories reach purview")
ok("No final coverage conclusion" in purview, "preliminary allocation remains qualified")
ok("13,00,000" in FE._flat(model) and "23,00,000" not in FE._flat(model), "parent Contents SI and machinery child are not double counted")
codes = {x["code"] for x in FE.check(model["sections"], [], fields, pkg={})}
ok("PROPERTY_COVERAGE_UNRESOLVED" in codes, "unresolved coverage reaches Release Review")
bad = [{"key": "purview", "subsections": [{"paras": ["Hence, we found the damaged items are not covered under the policy."]}]}]
ok("BLANKET_NON_COVERAGE" in {x["code"] for x in FE.check(bad, [], fields, pkg={})},
   "manual or cached blanket denial cannot bypass release guard")
for name, category in (("raw material stock", "stock"), ("roof sheets", "building"),
                       ("office furniture", "contents"), ("computer", "plant/machinery"),
                       ("cutting machinery", "plant/machinery"), ("sculpture", "other assets")):
    result = FC.assessment(fields, [name])[0]
    ok(category in result["property_categories"], "correct possible property category: " + name)
    ok(result["status"] == "REQUIRES_REVIEW", "category recognition does not certify cover")
roof = FC.assessment(fields, ["roof sheets"])[0]
ok(not roof["potential_schedule_entries"], "an unscheduled building interest is unresolved, never denied or invented")
for cat in ("Building", "Stock", "Contents", "Plant and Machinery"):
    synthetic = {FC.SCHEDULE_KEY: json.dumps([{"description": cat, "amount": "987654"}])}
    ok(FC.assessment(synthetic, [cat])[0]["potential_schedule_entries"] == [cat], "synthetic scheduled category " + cat)
ok(not FC.assessment({FC.SCHEDULE_KEY: [{"description": "Burglary Contents", "applies_to_loss": False}]},
                     ["Contents"])[0]["potential_schedule_entries"], "unrelated peril category retained internally but not proposed for this loss")

case = fixtures["04932"]
repo = copy.deepcopy(case["repo"])
report = copy.deepcopy(case["report"])
fields, prov = report["raw_fields"], report["field_provenance"]
before_api = fields["date_of_loss"]
RF.reconcile_facts(repo, fields, prov)
ok(fields["date_of_loss"] == before_api == "24-05-2026", "API loss date protected")
notes = fields["_fact_conflicts"]
ok("23-05-2026" in notes and "24-05-2026" in notes, "actual date discrepancy retained")
source_notes = fields["_fire_source_review_notes"]
ok("incident date OCR reading" in source_notes and "2310/12026" in source_notes, "malformed MOM date kept distinct from genuine contradiction")
ok("supporting structure reported damaged" in source_notes and "not damaged" in source_notes, "structure contradiction reaches review")
ok("SOURCE_EVIDENCE_REVIEW" in {r["code"] for r in FE.check([], [], fields, pkg={})}, "source issues reach Fire ILA Release Review")
ok(any(x["critical"] for x in ER.material_conflicts(fields)), "date/source conflicts remain material release blockers")
for value in ("23/05/2026", "23 May 2026", "2026-05-23", "२३/०५/२०२६"):
    ok(date_key(value) == (2026, 5, 23), "date normalization " + value)
ok(date_key("31/02/2026") is None, "impossible calendar date rejected")
ok(date_key("2310/12026") is None, "garbled date not guessed")
source_record = SF.container(fields[SF.STATEMENT_KEY])["statements"][0]
original = source_record["transcription_original"]
english = source_record["translation_english"]
ok("S HP" in original and any("\u0900" <= ch <= "\u097f" for ch in original), "original-language stored reading preserved")
hints = SF.review_hints(source_record)
ok({"EQUIPMENT_RATING_AMBIGUOUS", "PROPER_NAME_READINGS_DIFFER", "TRANSLATION_GRAMMAR_REVIEW"} <= {h["code"] for h in hints},
   "rating, proper nouns and unnatural translation explicitly flagged")
ok(source_record["transcription_original"] == original and source_record["translation_english"] == english,
   "review does not rewrite original or translated text")
ok(not any(h["code"] == "PROPER_NAME_READINGS_DIFFER" for h in SF.review_hints(
    {"translation_english": "Acme Company supplied the pump. Zenith Company repaired it."})),
   "distinct companies are not automatically treated as conflicting spellings")
views = SF.statement_views(fields, prov)
ok(len(views) == 1 and views[0]["draft"], "exactly one genuine statement remains DRAFT")
ok(any(x["code"] == "STATEMENT_REVIEW_REQUIRED" for x in SF.release_blockers(views)), "unverified translation blocks FINAL")
marked = copy.deepcopy(source_record)
marked.update(source_language="English", transcription_original="I installed an S HP pump.", translation_english="I installed an S HP pump.")
marked["fidelity"] = SF.check(marked, marked["transcription_original"], False)
f = {SF.STATEMENT_KEY: json.dumps({"statements": [marked]})}
ok(SF.statement_views(f)[0]["draft"], "equal English OCR cannot auto-verify alphabetic rating")
approved_text = "I installed a 5 HP pump."
f[SF.text_key(0)] = approved_text
f[SF.APPROVAL_KEY] = json.dumps([SF.make_approval(marked, approved_text, "Offline reviewer", "2026-10-23")])
approved = SF.statement_views(f, {SF.text_key(0): {"source": "manual"}})[0]
ok(approved["verification"] == SF.HUMAN_APPROVED and approved["text"] == approved_text,
   "manually approved correction is kept verbatim without a new model translation")
clean = copy.deepcopy(marked)
clean.update(transcription_original="I installed a 5 HP pump.", translation_english="I installed a 5 HP pump.")
ok(not any(h["code"] == "EQUIPMENT_RATING_AMBIGUOUS" for h in SF.review_hints(clean)), "5 HP is not marked as S HP")
prompt = RN._p_fire_statement_pages("unrelated.pdf", [(1, original)])
ok("natural English" in prompt and "Do not silently convert" in prompt, "translation prompt handles grammar and ambiguous units")
terms = RN._statement_terminology(repo, source_record["source_document"])
_insured = str(case["report"]["raw_fields"].get("insured_name") or "").upper()   # the snapshot's own name
ok(_insured and _insured in terms and "5.00 HP" in terms, "corroborating name and rating available to statement translation")
ok("never silently correct testimony" in terms, "candidate terminology does not certify a changed source reading")
ok(_normalize_job_pages([original], 1) == [original.strip()], "OCR normalization retains source characters and boundaries")
with patch.object(SO, "_api_key", return_value="offline-placeholder"), patch.object(SO, "_cache_get", return_value={"pages": [original], "meta": {}}), patch.object(SO.SR, "enabled", return_value=False), patch.object(SO, "_run_one_job", side_effect=AssertionError("paid OCR forbidden")):
    ok(cached_image_reader(b"cached-image") == original, "image cache returns original transcription, never dictionary keys")
equipment = json.loads(fields["_fire_equipment_evidence"])
replacements = [r for r in equipment["source_rows"] if r.get("equipment_role") == "REPLACEMENT" and r["source_document"].startswith("MOM")]
ok(len(replacements) == 8, "eight MOM replacement serial readings retained separately")
ok(all(r.get("specification") for r in replacements), "replacement identity evidence retained")
picked = RF.pick_loss_item_list(repo)
fields[RF.AFFECTED_ITEMS_STRUCTURED_KEY] = picked[1]
rows = RF._fire_source_item_rows(repo, fields, prov)
ok(not any("replacement" in str(r.get("original", "")).lower() for r in rows), "replacements excluded from damage table")
ok(not any(r.get("equipment_role") == "UNAFFECTED" for r in rows), "unaffected equipment excluded")
ok(any(r.get("quantity") == "8" for r in rows), "eight original damaged panels retained")
ok(not any(r.get("quantity") == "1" for r in rows), "garbled one-panel reading cannot displace coherent eight-panel inventory")
ok(all(r.get("verification_status") == "NOT_PHYSICALLY_VERIFIED" for r in rows if "solar" in r.get("item", "").lower()),
   "removed original panels are not presented as physically inspected")
ok(equipment["structure_condition_readings"], "negative structure evidence retained even without extracted item row")
pp = PP.build_policy_particulars(repo, [(next(n for n in repo["documents"] if n.startswith("Policy")), p, t)
                                      for p, t in case["policy_native_pages"]], fields["policy_no"])
summary = PP.fire_schedule_summary(pp["primary"], fields["date_of_loss"])
ok(summary["total"] == 1079642943, "Fire SI excludes Burglary and public liability duplicates")
ok(summary["requires_review"], "overall SI is not the location SI")
ok(any("5,000" in r["condition"] for r in pp["primary"]["recorded_excess"]), "documentary excess retained")
api = {"date_of_loss": "24-05-2026", "insured": "API insured"}
f = {"date_of_loss": "23-05-2026", "insured": "other"}
_restore_api_authoritative(f, {}, api, fire_ila=True)
ok(f == api, "API authoritative restoration unchanged")
model = R.compose_fire_ila(report)
statement_section = next(s for s in model["sections"] if s["key"] == "eyewitness")
ok(len([b for b in statement_section.get("blocks", []) if b.get("quote")]) == 1, "one statement quotation block")
for renderer, reader in ((R._render_docx, FX.docx_text), (R._render_pdf, FX.pdf_text)):
    path = renderer(copy.deepcopy(report), "frozen_targeted")
    print("OFFLINE_ARTIFACT", path)
    rendered = reader(path)
    ok("24-05-2026" in rendered, "rendered API date intact")
    ok("DECLARATION" in rendered and "POLICY PURVIEW" in rendered, "approved report structure retained")
    ok(rendered.count("Unquote") == 1 and rendered.count("Quote") == 1, "one rendered Quote/Unquote block")
# Release Review integrity on the REAL path (GET hand-over -> generation): the source review the
# prefetch wrote is server-derived -- an emptied Builder echo never clears its findings
import backend.rag.report_prefetch as RP
import backend.db.user_overrides_db as UO
RP._report_count_dir = lambda sid: str(Path(TMP) / "report_count" / sid)
UO._DB_PATH = str(Path(TMP) / "chat.db")
case = fixtures["04932"]
fields, prov = copy.deepcopy(case["report"]["raw_fields"]), copy.deepcopy(case["report"]["field_provenance"])
RF.reconcile_facts(copy.deepcopy(case["repo"]), fields, prov)


class NoProvider:
    def complete(self, *a, **k):
        raise AssertionError("provider call attempted")
    cached_complete = complete


H = FX.Harness(dict(fields=fields, prov=prov, repo=copy.deepcopy(case["repo"]), department="Fire",
                    report_type="ILA", sub_type="Fire", router=NoProvider()), "fire_targeted_gate")
handed = R.get_prefetch_status("fire_targeted_gate", **H.args())["prefetch"]["fields"]


def gate_codes(payload):
    return {i["code"] for i in H.generate(payload)["release"].get("review_items") or []}


expected = {"SOURCE_EVIDENCE_REVIEW", "EQUIPMENT_IDENTITY_REVIEW"}
ok(expected <= gate_codes(dict(handed)), "source and equipment review reach the generation's Release Review")
ok(expected <= gate_codes(dict(handed, _fire_source_review_notes="[]", _fire_equipment_evidence="{}",
                               _fire_property_schedule="[]")),
   "an emptied echo of the server's source review never clears its findings")
ok(FX.NET["calls"] == 0, "zero provider/network calls")
print("%d checks, 0 failed; zero paid provider calls" % checks)
