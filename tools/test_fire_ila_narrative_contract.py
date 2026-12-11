"""tools/test_fire_ila_narrative_contract.py -- the Fire ILA section-writing contract, offline.

Zero provider / network calls (the report-quality fixture poisons every provider path).

  A  NO DOCUMENT NAMES in normal narrative sections, attribution kept: our survey record's
     physical observation -> 'During our survey, we observed'; the insured's account keeps
     its attribution; another firm's / any other document's content -> 'It was reported';
     an account of how the fire happened is never our observation; annexure citations and
     extraction scaffolding go; Policy Purview and the statement are outside the rule;
     manual text untouched; idempotent.
  B  SECTION BOUNDARIES: About = business only, Construction = building only, Nature =
     damage only; an off-scope sentence is moved to the surveyor record, a section is never
     emptied by the rule.
  C  OBSERVATIONS: at most ten numbered points in total; visit headings 'Visit N — Dated:
     DD.MM.YYYY' only with two or more verified visits; numbering continuous; points over
     the limit held + a MAJOR release item; the Builder text round-trips.
  D  REAL PATH (prepare -> GET -> generation -> DOCX + PDF): approved static wording printed
     (Policy Particulars intro, Provision, Status, Insured's Claim, Declaration, six purview
     subsections); no document name / annexure citation in the narrative sections; the AKG
     statement introduction; no translation / transcription status notice printed, the
     statement gate still refuses FINAL; observations numbered in DOCX + PDF; no raw HTML.
  E  _saved_narrative: a saved report with a blank required section (plus metadata keys)
     never shadows the complete asset (the blank Nature & Extent defect).
  F  CONSTRUCTION evidence reads table markup by cells: a label cell is never a value,
     'Steel framed structure' is a steel frame, a 'roof of GI Sheet' a GI sheet roof; the
     prose carries no qualification sentence (those are release items).
  G  OUR survey site comes from our survey record, never another party's report.
  H  A survey date read from another party's report is no discrepancy of ours; a later date
     only our unverified record states is SURVEY_VISIT_UNVERIFIED, never an AKG visit.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                    # noqa: E402

TMP = FX.tmpdir("fire_contract_")
FX.offline(TMP)
from backend.api import report as R                      # noqa: E402
from backend.rag import fire_ila_contract as C           # noqa: E402
from backend.rag import fire_ila_intelligence as FII     # noqa: E402

CHECKS, FAILS = 0, []


def check(ok, detail):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILS.append(detail)
        print("FAIL", detail, flush=True)


# ── A: document names ─────────────────────────────────────────────────────────────
def da(s, ours=True):
    return C.deattribute(s, ours)[0]

check(da("As per JIR, the roof was found damaged.") ==
      "During our survey, we observed that the roof was found damaged.", "A1 our record observation")
check(da("As per JIR, the roof was found damaged.", ours=False) ==
      "It was reported that the roof was found damaged.", "A2 no reliable survey record of ours -> reported")
t = da("According to the MOM, the Insured stated that the power supply was off.")
check(t == "The Insured stated that the power supply was off." and "we observed" not in t, "A3 insured keeps attribution")
t = da("As per JIR, the fire started in the packing area.")
check(t.startswith("It was reported that the fire started") and "we observed" not in t, "A4 account never our observation")
t = da("As per the earlier surveyor's report, the roof had collapsed.")
check(t.startswith("It was reported that") and "we observed" not in t, "A5 another firm never ours: " + t)
t = da("As per ILA dated 02.11.2026, the godown roof had collapsed.")
check("we observed" not in t and "ILA" not in t, "A5b other report dated: " + t)
t = da("As mentioned in Annexure 3, the stock was stored in the godown.")
check("Annexure" not in t and t.startswith("It was reported that the stock"), "A6 annexure lead-in: " + t)
t = da("The fire was brought under control by 7:00 AM, as recorded in the joint inspection report (Annexure: 03-JIR.pdf).")
check("joint inspection" not in t.lower() and "Annexure" not in t and t.startswith("It was reported that the fire"),
      "A7 trailing reference, account -> reported: " + t)
t = da("The joint inspection report records that the yarn was burnt.")
check(t == "During our survey, we observed that the yarn was burnt.", "A8 subject form: " + t)
t = da("The uploaded document shows that the racks buckled.")
check("uploaded" not in t and "document" not in t, "A9 extraction scaffolding: " + t)
t = da("The yarn was burnt (Annexure 2).")
check(t == "The yarn was burnt.", "A10 bare citation: " + t)
plain = "Fire damage to the godown was extensive. The winding area was unaffected."
check(da(plain) == plain, "A11 plain prose unchanged")
once = da("As per JIR, the roof was found damaged.")
check(da(once) == once, "A12 idempotent")
f = {"fire_circumstances": "As per JIR, the fire started at 1 AM.", "fire_pp_cause": "As per the policy, fire is covered.",
     "fire_nature_extent": "As per MOM, the stock was burnt.", "about_the_insured": "The insured is a mill."}
p = {"fire_nature_extent": {"source": "manual"}}
C.apply(f, p, ours_available=True)
check(f["fire_pp_cause"] == "As per the policy, fire is covered.", "A13 purview untouched")
check(f["fire_nature_extent"] == "As per MOM, the stock was burnt.", "A14 manual untouched")
check(f["fire_circumstances"].startswith("It was reported that the fire started"), "A15 circumstances de-attributed")
check(C.LOG_KEY in f and "DOCUMENT_NAME_REMOVED" in f[C.LOG_KEY], "A16 change recorded for the surveyor")
bl = "• As per JIR, the roof was found damaged.\n• Photographs were taken."
check(da(bl).split("\n")[0].startswith("• During our survey"), "A17 bullet marker kept")
st = "According to the written statement on record, the shutter keys were handed over to the manager."
check(da(st) == st, "A18 statement attribution (testimony) is kept, never treated as a document name")
t, moved = C.enforce_boundary("about_the_insured",
    "The insured dismantled the unit for inspection as part of its servicing business.")
check(not moved, "A19 About keeps a business sentence that mentions inspection")

# ── B: section boundaries ────────────────────────────────────────────────────────
t, moved = C.enforce_boundary("about_the_insured",
    "The insured manufactures yarn. The godown was damaged by fire on 27-10-2026.")
check(t == "The insured manufactures yarn." and moved, "B1 About keeps business only")
t, moved = C.enforce_boundary("fire_construction",
    "The building is a steel-framed structure. The fire broke out at 1 AM.")
check(t == "The building is a steel-framed structure." and moved, "B2 Construction keeps building only")
t, moved = C.enforce_boundary("fire_nature_extent",
    "The yarn stock was burnt. The underwriters may maintain a reserve of Rs. 10 lakh.")
check(t == "The yarn stock was burnt." and moved, "B3 Nature keeps damage only")
t, moved = C.enforce_boundary("about_the_insured", "The godown was damaged by fire.")
check(t == "The godown was damaged by fire." and not moved, "B4 never empties a section")

# ── C: observations ──────────────────────────────────────────────────────────────
pts = ["P%d during the survey." % i for i in range(1, 13)]
r1 = C.observation_points(pts, [{"dates": [[2026, 11, 4]]}])
check(len(r1["items"]) == 10 and len(r1["held"]) == 2 and not r1["groups"], "C1 ten points, two held, no heading")
visits = [{"dates": [[2026, 11, 4]]}, {"dates": [[2026, 11, 5]]}]
r2 = C.observation_points(["During our initial survey on 04-11-2026, we inspected the premises.",
                           "We observed fire damage to the stock.",
                           "During our subsequent visit on 05-11-2026, we reviewed segregation.",
                           "Quantity verification remained in progress."], visits)
check(r2["groups"] == [(0, "Visit 1 — Dated: 04.11.2026"), (2, "Visit 2 — Dated: 05.11.2026")],
      "C2 visit headings: %s" % r2["groups"])
txt = C.render_points(r2["items"], r2["groups"])
check("4. Quantity verification" in txt and txt.startswith("Visit 1 — Dated: 04.11.2026\n1. "), "C3 continuous numbering")
back = C.parse_points(txt)
check(back[0] == r2["items"] and back[1] == r2["groups"], "C4 Builder text round-trips")
r3 = C.observation_points(["A second visit point.", "x"] * 6, visits)
check(sum(1 for _ in r3["items"]) <= 10, "C5 limit holds across visits")
check(C.observation_finding(r1["held"])[0]["severity"] == "major", "C6 held points are a MAJOR release item")
r4 = C.observation_points(["During our second visit we saw X."], [{"dates": [[2026, 11, 4]]}])
check(not r4["groups"], "C7 one verified visit -> no visit heading, whatever the text says")

# ── D: real path ─────────────────────────────────────────────────────────────────
case = FX.fire_case()
H = FX.Harness(case, "zqx_fire_contract")
H.prepare_narrative()
handed = H.handed()
rep = H.generate(dict(handed))
model = rep["fire_ila"]
by = {s["key"]: s for s in model["sections"]}

def stext(key):
    s = by.get(key) or {}
    return " ".join(str(x) for x in (s.get("paras") or s.get("items") or []))

check(by["policy_particulars"].get("intro") == R._FIRE_PP_INTRO, "D1 Policy Particulars intro")
check(R.FIRE_PROVISION_TEXT.split("{")[0] in stext("provision"), "D2 Provision standard wording")
check(R.FIRE_LOR_STATUS.split("{")[0] in stext("status"), "D3 Status standard wording")
check(stext("insured_claim").startswith("The insured has intimated an estimated loss of")
      or stext("insured_claim").startswith("The insured has lodged a formal claim")
      or stext("insured_claim").startswith("The amount of the insured's estimate"), "D4 Insured's Claim sentence")
check(by["declaration"]["paras"] == list(R.FIRE_DECLARATION), "D5 Declaration unchanged")
check([s["title"] for s in by["purview"]["subsections"]] == ["CAUSE OF LOSS", "POLICY VALIDITY",
      "PLACE (RISK LOCATION)", "PROPERTY (ITEM COVERED)", "RISK OCCUPANCY", "INSURABLE INTEREST"],
      "D6 six purview subsections")
leak = re.compile(r"\bJIR\b|joint inspection report|minutes of meeting|\bMOM\b|Annexure|\bAs per\b|uploaded document",
                  re.I)
for key in ("about", "construction", "circumstances", "nature", "observations", "preamble",
            "insured_claim", "provision", "status"):
    check(not leak.search(stext(key)), "D7 no document name in %s: %s" % (key, stext(key)[:200]))
check(by["observations"].get("numbered") is True, "D8 observations numbered")
findings = json.loads(model["values"].get("_narrative_consistency") or "[]")
check(not [x for x in findings if x.get("code") == "STATIC_WORDING_ALTERED"], "D9 clean report: no static finding")
check(not [x for x in findings if x.get("code") in ("DOCUMENT_REFERENCE", "ROUTINE_DOCUMENT_ATTRIBUTION")],
      "D10 no document-led narrative findings left")
blk = (by.get("eyewitness") or {}).get("blocks") or []
check(blk and not any(b.get("note") for b in blk), "D11 no statement status notice in the model")
docx, pdf = H.render(rep)
dt, pt = FX.docx_text(docx), FX.pdf_text(pdf)
for label, body in (("DOCX", dt), ("PDF", pt)):
    check(not re.search(r"pending verification|translation needed|transcription incomplete|translation not approved",
                        body, re.I), "D12 %s prints no statement review status" % label)
    check("<td" not in body and "<br" not in body, "D13 %s has no raw HTML" % label)
    check(re.search(r"(?m)^\s*1\.\s", body) is not None or "1.\t" in body or "1. " in body, "D14 %s numbered points" % label)
    check(R.FIRE_DECLARATION[1][:60] in FX.flat(body), "D15 %s declaration printed" % label)
# the statement gate still refuses FINAL for an unapproved draft (internal safeguard kept)
if any(b.get("draft") for b in blk):
    from fastapi import HTTPException
    try:
        H.generate(dict(handed), finalize=True)
        check(False, "D16 FINAL refused while the statement awaits review")
    except HTTPException as e:
        check(e.status_code == 409, "D16 FINAL refused (409)")
# an altered static sentence is a CRITICAL release item
bad = copy.deepcopy(model["sections"])
for s in bad:
    if s["key"] == "provision":
        s["paras"] = ["The reserve amount awaits the surveyor's decision."]
check([x["severity"] for x in C.static_findings(bad)] == ["critical"], "D17 altered Provision wording is critical")
check(not C.static_findings(bad, protected={"provision"}), "D18 a surveyor's edit is not an alteration")

# ── E: _saved_narrative shadowing ────────────────────────────────────────────────
with tempfile.TemporaryDirectory(dir=TMP) as d:
    ws, asset = os.path.join(d, "ILA.json"), os.path.join(d, "ILA.narrative.json")
    keys = R._narrative_keys("ILA", "Fire")
    full = {k: "Text for %s." % k for k in keys}
    full["fire_semantic"] = json.dumps({"loss_nature": "fire"})
    full.update({"narrative_asset": "fire-n8:ILA", "source_revision": "r1"})
    blank = dict(full, fire_nature_extent="", _lifecycle_gates="[]", _narrative_removed="[]")
    json.dump({"department": "Fire", "fields": blank}, open(ws, "w", encoding="utf-8"))
    json.dump(full, open(asset, "w", encoding="utf-8"))
    old_ws, old_as = R._workspace_report_path, R._narrative_asset_path
    R._workspace_report_path = lambda *a, **k: ws
    R._narrative_asset_path = lambda *a, **k: asset
    try:
        got = R._saved_narrative("zqx_x", "ILA", keys, department="Fire", source_revision="r1")
    finally:
        R._workspace_report_path, R._narrative_asset_path = old_ws, old_as
    check(got.get("fire_nature_extent") == "Text for fire_nature_extent." and got.get("narrative_asset"),
          "E1 complete asset fills the saved blank section")

# ── F: construction evidence ─────────────────────────────────────────────────────
page = ("<table><tr><td>Type of construction</td><td>Dyeing Section (Steel framed structure)</td></tr>"
        "<tr><td>Total nos. of floors occupied by<br/>Insured</td><td></td></tr>"
        "<tr><td>Floors</td><td>NA (only Ground Floor)</td></tr></table>\nhaving roof of GI Sheet supported on the MS Structure")
facts = FII.construction_evidence([("JIR.pdf", 1, page)], {"JIR.pdf": {"doc_type": "JIR"}})
check(not any("<" in f["value"] for f in facts), "F1 no markup in any value")
check(any(f["attribute"] == "structural_frame" for f in facts), "F2 'Steel framed' is a frame")
txt = FII.construction_text(facts)
check("ground floor" in txt.lower() and "<" not in txt and "GI sheet roof" in txt, "F3 prose: " + txt)
check(not re.search(r"requires clarification|unconfirmed|requires confirmation", txt), "F4 no qualifier sentence")
check(FII.construction_review([dict(attribute="area_unspecified", value="1248 sq.ft")]), "F5 area basis is a release item")

# ── G: our survey site ───────────────────────────────────────────────────────────
from backend.rag import repo_fill as RF
repo = {"documents": {"old.pdf": {"doc_type": "POLICY"}, "jir.pdf": {"doc_type": "JIR"}},
        "doc_types": {"old.pdf": "POLICY", "jir.pdf": "JIR"},
        "by_field": {"place_held_at": [{"value": "Insurer Business Office, Banswara", "source": "old.pdf",
                                        "doc_type": "POLICY"}]}}
check(RF._fire_locations(repo, {"location_of_loss": "Unit BTM, Banswara"}, set())[1] == "",
      "G1 another party's report never supplies our survey site")
repo["by_field"]["place_held_at"].append({"value": "Warehouse 7, Jaipur", "source": "jir.pdf", "doc_type": "JIR"})
check("Warehouse 7" in RF._fire_locations(repo, {"location_of_loss": "Unit BTM, Banswara"}, set())[1],
      "G2 our survey record does")

P = "Unit - Btm Including Dye House, Industrial Area Thikariya, Banswara, 327001, Rajasthan, India"
check(R._fire_same_premises(P, "Packing area of the dye house winding department, B.T.M., Banswara"),
      "G3 an area inside the premises is the same place")
check(not R._fire_same_premises("Plot 7, Sector 5, Noida", "Plot 9, Sector 5, Noida"),
      "G4 another plot number is another place")
check(not R._fire_same_premises(P, "Banswara Business Office, Udaipur Road, Banswara"),
      "G5 an office in the same town is another place")

# ── H: survey date readings ──────────────────────────────────────────────────────
raw = {"date_of_survey": "04-11-2026",
       "_fire_ila_document_inventory": json.dumps([{"document": "old.pdf", "doc_type": "POLICY"},
                                                   {"document": "mom.pdf", "doc_type": "MOM"}]),
       "_event_facts": json.dumps([
           {"field": "date_of_survey", "event_type": "SURVEY", "status": "RECORDED_IN_DOCUMENT",
            "value": "28-10-2026", "source": "old.pdf", "pages": "6"},
           {"field": "date_of_survey", "event_type": "SURVEY", "status": "RECORDED_IN_DOCUMENT",
            "value": "05-11-2026", "source": "mom.pdf", "pages": "1"}])}
prov = {"date_of_survey": {"source": "website_api"}}
check("date_of_survey" not in R._fire_chronology_discrepancies(raw, prov), "H1 no false survey-date discrepancy")
later = R._fire_later_survey_readings(raw)
check([x["code"] for x in later] == ["SURVEY_VISIT_UNVERIFIED"], "H2 unverified later visit named: %s" % later)

print("\ntest_fire_ila_narrative_contract: %d checks, %d failures" % (CHECKS, len(FAILS)))
raise SystemExit(1 if FAILS else 0)
