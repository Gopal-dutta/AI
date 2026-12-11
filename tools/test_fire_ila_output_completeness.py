"""Fire presentation and substantive completion: real production path, zero network.

Synthetic evidence only. Negative answers exercise the actual generator, guard,
asset preservation and release gate, not merely section-heading presence.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import _report_quality_fixture as FX

TMP = FX.tmpdir("fire_output_completeness_")
FX.offline(TMP)
from backend.api import report as R
from backend.rag import repo_narrative as RN, fire_evidence as FE, narrative_quality as NQ
from backend.rag.fire_narrative_completeness import assess, unusable
from backend.rag import statement_fidelity as SF
from backend.rag import narrative_guard as NG

CHECKS, FAILS = 0, []
def ok(condition, message):
    global CHECKS
    CHECKS += 1
    if not condition:
        FAILS.append(message)
        print("FAIL", message)

# All details below are in this fixture's sources, not production constants.
CIRC = ("The insured reported that on 30-09-2026 a fire occurred at the showroom. "
        "The security guard noticed smoke from the first-floor spare store at about 04:50 AM. "
        "He informed the workshop manager at 05:00 AM and called the fire brigade on 101.\n\n"
        "The fire brigade reached at about 05:20 AM and brought the fire under control by 07:00 AM. "
        "The guard reported that nobody was inside the building. "
        "The exact cause of the fire remains to be established.")
NATURE = ("The first-floor spare store was burnt, with steel racks buckled and spare parts reduced to ash. "
          "The roof sheets above the store collapsed at two locations. Purlins showed heat distortion over "
          "about 40 sq.m. The ground-floor workshop walls carried soot deposits. "
          "The showroom display area was affected by smoke only.\n\n"
          "The electrical distribution board adjoining the store was charred. The glass door, hydraulic lift, "
          "CCTV cameras, server room AC and compressor were damaged. Seven new cars in the workshop bay "
          "had heat and soot damage to paint and interiors and were segregated for inspection.")

def case(nature=NATURE, circ=CIRC):
    c = FX.fire_case()
    c["repo"]["_cache_bundle"] += (
        "\n===== DOCUMENT: Incident chronology.txt (TYPE: INTIMATION) =====\n[p1]\n" + CIRC)
    c["repo"]["documents"]["Incident chronology.txt"] = {"doc_type": "INTIMATION"}
    for filename, kind, body in (
        ("Construction description.txt", "GENERAL", "Construction: G+1 RCC framed building with a GI sheet roof "
         "over the rear workshop shed on steel trusses."),
        ("News report.txt", "NEWSPAPER", "Newspaper cutting: Qz Times, dated 01-10-2026. A fire broke out at an "
         "automobile showroom in Sector 4, Faridabad, on 30-09-2026.")):
        c["repo"]["documents"][filename] = {"doc_type": kind}
        c["repo"]["_cache_bundle"] += "\n===== DOCUMENT: %s (TYPE: %s) =====\n[p1]\n%s" % (filename, kind, body)
    base = c["router"].cached_complete
    c["router"].requests = []
    def answer(prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        c["router"].requests.append((prompt, cache_context, max_tokens, system))
        if "'CONSTRUCTION' section" in prompt:
            return json.dumps({"facts": [{"attribute": "roof_material", "value": "GI sheet roof",
                "basis": "documentary", "status": "present", "document": "Construction description.txt", "page": 1,
                "quote": "G+1 RCC framed building with a GI sheet roof over the rear workshop shed on steel trusses"}],
                "paragraphs": ["The premises are described as a G+1 RCC framed building with a GI sheet roof "
                               "over the rear workshop shed on steel trusses."]})
        if "'NEWSPAPER CUTTING / POLICE REPORT' section" in prompt:
            return json.dumps({"records": [{"type": "media", "document": "News report.txt", "page": 1,
                "quote": "A fire broke out at an automobile showroom in Sector 4, Faridabad, on 30-09-2026.",
                "publication": "Qz Times", "published_date": "01-10-2026", "reported_incident_date": "30-09-2026",
                "insured_premises_named": "no"}], "paragraphs": ["The Qz Times report dated 01-10-2026 reports "
                "a fire at an automobile showroom in Sector 4, Faridabad, on 30-09-2026."]})
        if "Write the 'NATURE & EXTENT OF DAMAGE'" in prompt:
            return nature
        if "Write the 'CIRCUMSTANCES OF LOSS'" in prompt:
            return circ
        if "Write the 'OBSERVATIONS & FINDINGS'" in prompt:
            return ("- We observed that the spare parts stock in the first-floor store was burnt and the steel racks were buckled.\n"
                    "- The roof sheets above the store collapsed at two locations and purlins showed heat distortion over about 40 sq.m.\n"
                    "- The workshop walls carried soot deposits and the showroom display area was affected by smoke only.\n"
                    "- The electrical distribution board adjoining the store was charred.\n"
                    "- The glass door, hydraulic lift, CCTV cameras, server room AC and compressor were damaged.\n"
                    "- Seven new cars had heat and soot damage to paint and interiors and were segregated for inspection.\n"
                    "- The insured was advised to preserve the damaged parts and submit the stock register, purchase invoices and fire brigade report.")
        if "'CAUSE OF LOSS' for the POLICY PURVIEW" in prompt:
            return "The exact cause of the fire remains to be established."
        return base(prompt, cache_context, task, max_tokens, system, **kw)
    c["router"].cached_complete = answer
    return c

def generate(c, keys):
    return RN.generate_narrative(c["repo"], c["fields"], c["router"], sub_type="Fire",
                                 only_missing=False, keys=set(keys), depth="ila")

for value in (None, "", " \n\t", "N/A", "Not Available", "To Be Filled By User", "{{damage}}",
              '{"wrong_field": "not a narrative"}', "NATURE & EXTENT OF DAMAGE"):
    c = case(nature=value)
    result = generate(c, ["fire_nature_extent"])
    ok("fire_nature_extent" in result["failed"], "invalid Nature answer fails: %r" % value)
    ok(bool(result["failure_reasons"].get("fire_nature_extent")), "actual failure reason retained: %r" % value)

result = generate(case(circ=" \n"), ["fire_circumstances"])
ok("fire_circumstances" in result["failed"], "empty chronology is not completed")
result = generate(case(nature="The quantum reactor melted after a nuclear explosion."), ["fire_nature_extent"])
ok("fire_nature_extent" in result["failed"], "fully guard-rejected damage answer fails")

good = case()
H = FX.Harness(good, "syn_fire_output_complete")
handed = H.prepare_narrative()
ok(bool(handed.get(R.NARRATIVE_ASSET_KEY)), "good report marked generated")
ok("charred" in handed.get("fire_nature_extent", "") and "Seven new cars" in handed.get("fire_nature_extent", ""),
   "technical Nature facts survive guard into active Builder field")
ok(FX.flat(handed.get("fire_nature_extent")) == FX.flat(NATURE),
   "the complete grounded model Nature response reaches Builder without losing any words")
ok(all(t in handed.get("fire_circumstances", "") for t in ("04:50", "05:00", "05:20", "07:00", "30-09-2026")),
   "detailed incident sequence survives into Builder")
ok("GI sheet roof" in handed.get("fire_construction", "") and "Qz Times" in handed.get("fire_newspaper_police_report", ""),
   "both new sections populated without starving the existing narrative")
rep = H.generate(copy.deepcopy(handed))
model = rep["fire_ila"]
sections = {s["key"]: s for s in model["sections"]}
ok(FX.flat(" ".join(sections["nature"]["paras"])) == FX.flat(handed["fire_nature_extent"]),
   "Builder Nature reaches the shared rendering model unchanged")
docx, pdf = H.render(rep)
dt, pt = FX.docx_text(docx), FX.pdf_text(pdf)
for name, rendered in (("DOCX", dt), ("PDF", pt)):
    ok("passage(s) of the source" not in rendered, name + " omits unreadable count notice")
    ok("[illegible]" in rendered, name + " retains actual source uncertainty")
    ok("RELATED POLICY" not in rendered, name + " omits related-policy row")
    for key in ("nature", "circumstances", "construction", "newspaper_police"):
        expected = " ".join(sections[key]["paras"])
        ok(FX.flat(expected) in FX.flat(rendered), name + " carries complete composed " + key)
ok("fire_related_policies" not in R._FIRE_KEY_ROW, "no automatic Builder row mapping")
from frontend.views.report.schema import _FIRE_POLICY
ok(not any(k == "fire_related_policies" for k, _ in _FIRE_POLICY),
   "no Related Policies Builder control")
ok("SYN/PG/2026/2222" in model["values"].get("fire_related_policies", ""), "secondary policy evidence preserved")
ok(SF.release_blockers(SF.statement_views(rep["raw_fields"], rep.get("field_provenance") or {})),
   "uncertain statement still requires internal release review")

# A failed forced generation preserves the previous valid revision and actual reason.
old_nature = handed["fire_nature_extent"]
bad = case(nature=" \n")
Hbad = FX.Harness(bad, H.sid)
req = R.ReportRequest(session_id=H.sid, department="Fire", report_type="ILA", force_regenerate=True)
work, prov = copy.deepcopy(handed), copy.deepcopy(good["prov"])
failed = R._resolve_narrative(req, work, prov, {})
ok(failed and "fire_nature_extent" in failed, "forced failure exposed")
ok(work["fire_nature_extent"] == old_nature, "last valid active Nature preserved")
record = json.loads(Path(R._narrative_asset_path(H.sid, "ILA")).read_text(encoding="utf-8"))
ok(record[R.GENERATION_FAILED_KEY]["reasons"].get("fire_nature_extent") == "EMPTY_RESPONSE",
   "specific empty-response reason persisted")

H = FX.Harness(good, H.sid)
for key, section in (("fire_preamble", "preamble"), ("about_the_insured", "about"),
                     ("fire_circumstances", "circumstances"), ("fire_nature_extent", "nature"),
                     ("fire_observations_final", "observations"), ("fire_insured_claim", "insured_claim")):
    cleared = H.generate(dict(handed, **{key: ""}))
    block = next(s for s in cleared["fire_ila"]["sections"] if s["key"] == section)
    ok(not "".join(block.get("paras") or block.get("items") or []), "intentional manual blank prints blank: " + key)
    ok(cleared["field_provenance"].get(key, {}).get("source") == "manual", "manual-clear provenance retained: " + key)
from services.workspace import _saved_fire_narrative_blank
saved = {"field_edit_provenance": {"fire:ILA": {"fire_nature_extent": {
    "source": "manual", "value": "", "original_value": NATURE, "edited_at": "2026-10-24T12:00:00"}}}}
ok(_saved_fire_narrative_blank("fire_nature_extent", "", saved, "Fire", "ILA"), "attributed manual blank survives reload")
ok(not _saved_fire_narrative_blank("fire_nature_extent", "", {}, "Fire", "ILA"), "legacy empty autosave is not an intentional clear")
ok(not _saved_fire_narrative_blank("date_of_loss", "", saved, "Fire", "ILA"), "API field cannot be cleared by narrative-blank rule")
ok(not _saved_fire_narrative_blank("fire_nature_extent", "", saved, "Engineering", "ILA"), "other report families unchanged")

# Evidence-sensitive substantive release checks accept optional blanks and flag
# poor prose regardless of character count. Source records retain authority.
src = dict(document="survey.txt", page=1, label="joint inspection report", kind=FE.OURS)
pkg = {"inventory": [dict(src, item="Transformer", condition="Charred"), dict(src, item="Control panel", condition="Burnt")],
       "chronology": [dict(src, event="Loss occurred (date)", value="30-09-2026")],
       "survey": {"records": [dict(src, reliable=True)]}}
texts = {"nature": "The transformer was charred and the control panel was burnt.",
         "circumstances": "The insured reported a fire on 30-09-2026.",
         "observations": "We observed that the transformer was charred."}
ok(not list(assess(texts, pkg)), "complete grounded owner coverage passes")
ok(not list(assess({}, {})), "blank optional/no-evidence sections accepted")
for section in texts:
    defects = list(assess(dict(texts, **{section: "To Be Filled By User"}), pkg))
    ok(any(c == "EVIDENCE_SUPPORTED_NARRATIVE_MISSING" and s == section for c, s, _, _ in defects),
       "missing evidence-supported %s detected" % section)
ok(any(c == "DAMAGE_ITEM_NOT_NARRATED" for c, _, _, _ in assess(dict(texts, nature="The transformer was charred."), pkg)),
   "incomplete affected-item coverage detected")
ok(any(c == "TECHNICAL_FINDINGS_NOT_NARRATED" for c, _, _, _ in assess(dict(texts, observations="We inspected the premises."), pkg)),
   "generic observation detected using technical evidence")
ok(any(c == "INCIDENT_EVENT_NOT_NARRATED" for c, _, _, _ in assess(dict(texts, circumstances="A fire was reported."), pkg)),
   "generic chronology missing the sourced event detected")
timed_pkg = dict(pkg, chronology=pkg["chronology"] + [dict(src, event="Loss first noticed / discovered", value="04:50 AM")])
ok(any(c == "INCIDENT_EVENT_NOT_NARRATED" for c, _, _, _ in assess(texts, timed_pkg)),
   "dated one-line chronology still fails when recorded discovery time is omitted")
ok(any(c == "NARRATIVE_ENDS_INCOMPLETE" for c, _, _, _ in assess(dict(texts, nature="The transformer was charred and"), pkg)),
   "unfinished section ending is a release-review defect")

# A first matching number must not hide a whole-fact source in another document.
claim = "on 01-10-2026 flood water entered the warehouse at Plot 4, damaging the stored cartons."
ev = NG.Evidence([("survey.txt", 1, "Joint inspection: water mark at 2 feet, Plot 4."),
                  ("mail.txt", 1, "The insured reported that " + claim)],
                 doc_types={"survey.txt": "JIR", "mail.txt": "INTIMATION"},
                 doc_labels={"survey.txt": "joint inspection report", "mail.txt": "claim intimation"}, fire_ila=True)
retained, reason = NG._reattribute(claim, ev, {"flood"}, "fire_circumstances")
ok(retained and "claim intimation" in retained and "REATTRIBUTED" in str(reason),
   "unverified testimony cannot hide independent whole-fact documentary support")
without_mail = NG.Evidence(ev.passages[:1], doc_types={"survey.txt": "JIR"}, fire_ila=True)
ok(not NG._reattribute(claim, without_mail, {"flood"}, "fire_circumstances")[0],
   "shared location number alone never supports the incident account")
ev.intimation_dates = {(2026, 10, 3)}
cited_event = "As reported in the claim intimation, " + claim
ok(NG._check(cited_event, ev, {"flood"}, "fire_circumstances") is None,
   "citation of the intimation does not relabel the occurrence date")
ok("EVENT_DATE_RELABELLED" in str(NG._check(
    "The insurer was intimated on 01-10-2026.", ev, {"flood"}, "fire_circumstances")),
   "a genuine misdated insurer intimation still fails")
origin_sections = [{"key": "observations", "items": ["The fire originated in the spare store."]}]
ok(any(f["code"] == "IGNITION_ORIGIN_NOT_ESTABLISHED" for f in FE.check(
    origin_sections, [], {}, dict(pkg, origin_findings=[]))), "smoke discovery is not proven ignition origin")
for value, code in (("It is pertinent to mention that the transformer was damaged.", "FILLER"),
                    ("The main transformer was found physically damaged. The main transformer was found physically damaged.", "EXACT_REPEAT")):
    ok(any(f["code"] == code for f in NQ.validate({"fire_observations": value})["findings"]), code + " detected")

# The same missing-section finding reaches the actual FINAL gate, also when an
# intentional manual blank is retained. No silent rewrite to fill the blank.
bad_sections = copy.deepcopy(model["sections"])
next(s for s in bad_sections if s["key"] == "nature")["paras"] = [""]
findings = FE.check(bad_sections, [], handed, pkg)
ok(any(f["code"] == "EVIDENCE_SUPPORTED_NARRATIVE_MISSING" and f["section"] == "nature" for f in findings),
   "missing Nature is an actual release finding")
review_report = {"fire_ila": {"values": {FE.FINDINGS_KEY: json.dumps(findings)}}, "release": {"state": "DRAFT"}}
try:
    R._release_review(review_report, handed, "", [], [], finalize=True)
except R.HTTPException as e:
    ok(e.status_code == 409, "FINAL refuses substantive missing narration")
else:
    ok(False, "FINAL must refuse missing narration")
ok(next(s for s in bad_sections if s["key"] == "nature")["paras"] == [""], "manual blank not rewritten by quality check")

summary = dict(checks=CHECKS, failed=len(FAILS), failures=FAILS, docx=str(docx), pdf=str(pdf),
               builder_nature=handed.get("fire_nature_extent"), builder_circumstances=handed.get("fire_circumstances"),
               requests=[dict(prompt=p, context=b, max_tokens=t, system=s) for p,b,t,s in good["router"].requests],
               provider_calls=FX.NET["calls"])
Path(TMP, "output_completeness.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
ok(FX.NET["calls"] == 0, "zero real network/provider calls")
print("ARTIFACT", str(Path(TMP, "output_completeness.json")))
print("%d checks, %d failed" % (CHECKS, len(FAILS)))
raise SystemExit(bool(FAILS))
