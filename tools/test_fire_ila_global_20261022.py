"""Offline source snapshots + production Fire composer/release/rendering regressions.

Original scanned statements require human review. These fixtures do not certify
translation quality, endorsement applicability, or a real provider's prose.
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import _report_quality_fixture as FX

TMP = FX.tmpdir("fire_global_20261022_")
FX.offline(TMP)
from backend.rag import fire_evidence as FE, narrative_guard as NG
from backend.rag import policy_particulars as PP, repo_narrative as RN
from backend.rag import repo_fill as RF, statement_fidelity as SF
from backend.rag.report_prefetch import _restore_api_authoritative
from backend.api import report as R

checks = 0


def ok(condition, message):
    global checks
    checks += 1
    assert condition, message


_FIXTURES = ROOT / "tools/fixtures/fire_ila_20261022"
_SNAPSHOTS = ("04990", "04936") if all((_FIXTURES / (c + ".json")).exists() for c in ("04990", "04936")) else ()
if not _SNAPSHOTS:
    # the frozen real-case snapshots are local evidence (claim records), never committed:
    # their checks are skipped, the synthetic checks below still run
    print("SKIP: frozen real-case snapshots absent (%s) -- snapshot checks not run" % _FIXTURES)
for cid in _SNAPSHOTS:
    fixture = json.loads((_FIXTURES / (cid + ".json")).read_text(encoding="utf-8"))
    repo = copy.deepcopy(fixture["repo"])
    candidates = RN.statement_sources(repo)
    ok([s["document"] for s in candidates] == ["stetment " + cid + ".pdf"],
       "printed JIR field and MOM are not additional witness quotations")
    ok(all(x["document"] == "stetment " + cid + ".pdf" for x in RF.statement_detection(repo)),
       "rejected forms cannot leave phantom missing-statement release blockers")
    picked = RF.pick_loss_item_list(repo)
    item_fields = {RF.AFFECTED_ITEMS_STRUCTURED_KEY: picked[1]}
    source_rows = RF._fire_source_item_rows(repo, item_fields, {})
    expected_quantity = "8" if cid == "04990" else "9"
    modules = [r for r in source_rows if "solar" in r["item"].lower()
               and any(w in r["item"].lower() for w in ("module", "panel"))]
    ok(any(r["quantity"] == expected_quantity for r in modules), "source module count survives structured projection")
    ok(any("structure" in r["item"].lower() for r in source_rows), "separately sourced supporting structure is not omitted")
    ok(not any(r["quantity"] == "1" and "panel" in r["item"].lower() for r in source_rows),
       "unaffected module is not an additional damaged item")
    if cid == "04936":
        ok(all(r["verification_status"] == "NOT_PHYSICALLY_VERIFIED" for r in modules),
           "MOM removal evidence applies to original modules despite panel/module wording variation")
    if cid == "04990":
        ok(any(r.get("supplementary_component") and "structure" in r["item"].lower() for r in source_rows),
           "supplemental component keeps its distinct source identity")
    pages = fixture["policy_native_pages"]
    entries = PP.coverage_schedule_entries(pages)
    ok(len(entries) == 4, "base and dated entries retained separately for Fire/Burglary")
    ok(PP.coverage_schedule_entries(pages + pages) == entries, "reprinted entries never double-count")
    summary = PP.fire_schedule_summary({"coverage_schedule": entries})
    ok(summary["total"] == 1079642943, "Fire arithmetic excludes Burglary and liability")
    ok(summary["requires_review"] and summary["location_reference"], "arithmetic is not location coverage")
    # 2026-10-22: an addition effective AFTER the date of loss is shown, never counted
    later = PP.fire_schedule_summary({"coverage_schedule": entries}, "01-05-2026")
    ok(later["total"] == 1029727299 and not later["rows"][1]["in_force"],
       "an addition effective after the date of loss is not in force for this loss")
    ok(PP.fire_schedule_summary({"coverage_schedule": entries}, "22-05-2026", "Burglary")["total"] == 1079642943,
       "a theft reads the Burglary section's own entries")
    policy_name = next(n for n in repo["documents"] if n.startswith("Policy"))
    pp = PP.build_policy_particulars(repo, [(policy_name, p, t) for p, t in pages],
                                    fixture["api_record"]["mapped_fields"]["policy_no"])   # the snapshot's own
    ok(pp["primary"]["coverage_schedule"] == [dict(e, document=policy_name) for e in entries],
       "actual particulars processing retains the complete schedule")
    ok(any("5,000" in r["condition"] for r in pp["primary"]["recorded_excess"]),
       "omitted general excess survives through the existing source locator")
    f = dict(fixture["api_record"]["mapped_fields"])
    f.update(policy_particulars=PP.dumps(pp), fire_risk_location="As per annexure",
             fire_circumstances="The insured reported storm damage to the solar installation.",
             fire_nature_extent="Reported damage affected the solar modules and supporting structure.")
    prov = {k: {"source": "website_api"} for k in fixture["api_record"]["mapped_fields"]}
    model = R.compose_fire_ila({"raw_fields": R._apply_fmt(f), "field_provenance": prov, "photo_paths": []})
    flat_model = FE._flat(model)
    ok("1,07,96,42,943" in flat_model, "actual composer displays conditional combined Fire SI")
    ok("5,000" in flat_model, "actual composer no longer leaves a located excess blank")
    ok("does not match" not in next(s for s in model["sections"] if s["key"] == "purview")["subsections"][2]["paras"][0],
       "annexure reference is not an address mismatch")
    findings = FE.check(model["sections"], [], f, pkg={})
    codes = {x["code"] for x in findings}
    ok({"POLICY_SCHEDULE_RECONCILIATION", "POLICY_EXCESS_UNRESOLVED", "LOCATION_ANNEXURE_UNRESOLVED"} <= codes,
       "material policy applicability questions reach existing Release Review")
    # The production renderers consume the same composed report, without providers.
    report = {"department": "Fire", "report_type": "ILA", "sub_type": "Solar",
              "raw_fields": R._apply_fmt(f), "field_provenance": prov, "photo_paths": []}
    for renderer, reader in ((R._render_docx, FX.docx_text), (R._render_pdf, FX.pdf_text)):
        output = renderer(copy.deepcopy(report), "frozen_" + cid)
        rendered = reader(output)
        ok("1,07,96,42,943" in rendered and "5,000" in rendered,
           "DOCX/PDF print schedule reconciliation and recorded excess")

ok(not SF.statement_source_role("Survey Particulars\nTotal Project Capacity\n"
                                "Occurrence of loss/Statement of Eyewitness\n"
                                "I was at the site when the storm began. I saw the roof fall."),
   "a sustained genuine firsthand statement embedded in a survey form remains a candidate")
ok(not any(x["code"] == "EMBEDDED_QUOTATION_MARKERS" for x in SF.structure_findings(
    {"transcription_original": "I requested a repair quote.", "translation_english": "I requested a repair quote.",
     "source_language": "English"})), "ordinary use of quote is not banned")

missing_model = R.compose_fire_ila({"raw_fields": {}, "field_provenance": {}, "photo_paths": []})
missing_narratives = [s for s in missing_model["sections"] if s["key"] not in ("claim_details", "policy_particulars")]
# 2026-10-22: a missing value keeps the visible red slot in a draft (SCREEN == REPORT), and
# every slot is a release blocker until completed or reviewed
ok("To Be Filled By User" in FE._flat(missing_narratives),
   "automatic missing narrative fields keep the visible editable slot")
ok(any(x["code"] == "UNRESOLVED_REPORT_PLACEHOLDER" for x in FE.check(missing_narratives, [], {}, pkg={})),
   "the slot remains a release blocker")

# A faithful copy of corrupt OCR must still be reviewed, not auto-verified.
rec = {"transcription_original": "I saw damage on 09/11/026.",
       "translation_english": "I saw damage on 09/11/026.", "source_language": "English"}
result = SF.check(rec, rec["transcription_original"], False)
ok(result["status"] == SF.REQUIRES and any(x["code"] == "INVALID_STATEMENT_DATE" for x in result["structure"]),
   "three-digit year is retained and flagged, never silently corrected")
rec["translation_english"] = "Quote I saw damage. Unquote Quote I saw damage. Unquote"
ok(any(x["code"] == "EMBEDDED_QUOTATION_MARKERS" for x in SF.structure_findings(rec)),
   "statement body cannot duplicate renderer delimiters unnoticed")

fields = {"type_of_policy": "Document product", "insured": "Document party", "date_of_loss": "10-01-2026"}
api = {"type_of_policy": "API product", "insured": "API party", "date_of_loss": "09-01-2026"}
prov = {}
_restore_api_authoritative(fields, prov, api, fire_ila=True)
ok(fields == api and all(p["source"] == "website_api" for p in prov.values()), "API ownership enforced in code")
ok(RF.verification_status("damaged", "", "took away the damaged panels") == "NOT_PHYSICALLY_VERIFIED",
   "removal context is not lost when item condition only says damaged")

sections = [{"key": "nature", "paras": ["As per JIR, panels were damaged. As per MOM, the structure was bent."]},
            {"key": "observations", "items": ["We physically verified the original modules."]},
            {"key": "provision", "paras": ["To Be Filled By User"]}]
rows = [{"item": "original modules", "verification_status": "NOT_PHYSICALLY_VERIFIED"}]
findings = FE.check(sections, rows, {}, pkg={"survey": {"our_observation_allowed": True}})
codes = {f["code"] for f in findings}
ok({"ROUTINE_DOCUMENT_ATTRIBUTION", "VERIFICATION_STATUS_CONFLICT", "UNRESOLVED_REPORT_PLACEHOLDER"} <= codes,
   "a reliable JIR never overrides item-specific unavailability; placeholders and mechanical prose reach review")
ok(all(f["severity"] in ("major", "critical") for f in findings if f["code"] in codes),
   "material findings use the existing blocking severities")
good = [{"key": "nature", "paras": ["The insured reported damage to the original modules. The modules were unavailable for inspection."]}]
ok(not any(x["code"] in ("ROUTINE_DOCUMENT_ATTRIBUTION", "DOCUMENT_COMPARISON_LEAKAGE", "VERIFICATION_STATUS_CONFLICT")
           for x in FE.check(good, rows, {}, pkg={})), "necessary attribution remains allowed")
ok("5-7" in RN._p_fire_observations("", "Solar") and "up to 10" in RN._p_fire_observations("", "Solar"),
   "Fire observation count guides without padding")
ok("no minimum or maximum" in RN._OBS_COUNT_RULE, "Engineering observation guidance unchanged")

# Synthetic variations exercise a future faithfully extracted case without
# changing or regenerating either frozen real-case cache.
for peril, quantity, component in (("Windstorm", "9", "supporting structure"),
                                   ("STFI", "8", "inverter"),
                                   ("Fire", "3", "controller")):
    rows = [{"item": "original modules", "quantity": quantity, "unit": "Nos.",
             "condition": "damaged; not physically verified", "verification_status": "NOT_PHYSICALLY_VERIFIED"},
            {"item": component, "condition": "damaged"}]
    pkg = {"survey": {"our_observation_allowed": True}, "inventory": rows,
           "other_damage": [{"item": component, "condition": "damaged", "label": "reported damage"}]}
    findings = FE.check([], rows, {"cause_of_loss_brief": peril}, pkg=pkg)
    ok(not any(f["code"] == "COMPONENT_NOT_IN_TABLE" for f in findings), "complete supported equipment inventory accepted")
    incomplete = FE.check([], rows[:1], {"cause_of_loss_brief": peril}, pkg=pkg)
    ok(any(f["code"] == "COMPONENT_NOT_IN_TABLE" for f in incomplete), "missing material accessory blocked across perils")

if not _SNAPSHOTS:
    # everything below reads the snapshots' schedule entries and policy particulars
    ok(FX.NET["calls"] == 0, "no provider/network calls")
    print("Fire global source regressions: %d synthetic checks passed, snapshot checks skipped; "
          "zero provider calls" % checks)
    sys.exit(0)

# A second dated Fire entry is not blindly additive: its effect may overlap.
extra = copy.deepcopy(entries)
extra.append(dict(extra[2], effective_date="09 June 2026", amount=123456, figure="1,23,456"))
ok(PP.fire_schedule_summary({"coverage_schedule": extra})["total"] is None,
   "overlapping/multiple dated endorsements require reconciliation")

# Production preparation, Builder hand-over, generation and server-side FINAL
# gate, with scripted provider responses and all real provider edges poisoned.
from fastapi import HTTPException
case = FX.fire_case()
case["fields"]["policy_particulars"] = PP.dumps(pp)
case["fields"]["fire_risk_location"] = "As per annexure"
harness = FX.Harness(case, "synthetic_global_release")
harness.prepare_narrative()
handed = harness.handed()
handed[SF.APPROVAL_KEY] = json.dumps([
    SF.make_approval(rec, handed.get(SF.text_key(i)), "Synthetic QA", "2026-10-22T10:00:00",
                     accept_marked_unreadable=True)
    for i, rec in enumerate(SF.container(handed.get(SF.STATEMENT_KEY))["statements"])])
draft = harness.generate(handed)
release_codes = {item.get("code") for item in draft["release"]["review_items"]}
ok("POLICY_SCHEDULE_RECONCILIATION" in release_codes, "new schedule defect reaches production Release Review")
try:
    harness.generate(handed, finalize=True)
except HTTPException as exc:
    ok(exc.status_code == 409 and exc.detail.get("code") == "NARRATIVE_REVIEW_REQUIRED",
       "new material findings block actual FINAL generation")
else:
    raise AssertionError("FINAL issued with unresolved material findings")
ok(FX.NET["calls"] == 0, "no provider/network calls")
print("Fire global source regressions: %d checks passed; zero provider calls" % checks)
