"""tools/test_claim_resolution.py -- the claim number <-> policy resolver, offline.

Zero provider / network calls. The claim number is chosen by RELATIONSHIP, never
first / last / latest / largest / filename / a model:
  C1 the matrix: one policy + one claim; one policy + two claims; two policies + two
     claims (never swapped); paired + unpaired; the case record's claim for the
     primary policy; the case record's claim for a related policy; missing;
     duplicate references; correspondence vs case record disagreeing
  C2 report_claim_no: a surveyor's selection (header / manual) wins
  C3 the REAL path. Engineering ILA: a conflict hands the Builder no pre-chosen
     number and the candidates; untouched -> both renderers print the user slot and
     neither candidate; selection 1 prints, selection 2 replaces it.
     Fire ILA (API display precedence, the changed requirement): the case record's
     claim number is handed and printed in both renderers whatever a document pairs
     with the policy; the documents' number is a CLAIM_NO_CONFLICT for the release
     gate (FINAL refused); a header echo or a Builder value never displaces it (the
     typed value is named, API_DISPLAY_KEPT); only an explicit attributed override
     record prints another number, and one made against another API value does not
  C5 claim_resolution(api_first=True): the API number is displayed, the disagreeing
     documents named; no API number -> the relationship rule unchanged
  C4 the Builder's candidate view is plain values (claim, policy, source, reason)
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "frontend"))
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                    # noqa: E402

TMP = FX.tmpdir("claimres_")
FX.offline(TMP)
from backend.rag import policy_particulars as PP        # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


A, B = "QZ/POL/A/0001", "QZ/POL/B/0002"


def ref(claim, pol="", docs=("mail.pdf",)):
    return {"claim_no": claim, "policy_no": pol, "documents": list(docs)}


CR = PP.claim_resolution
print("C1. The matrix")
r = CR([ref("CLM-A-001", A)], A)
ok(r["claim_no"] == "CLM-A-001" and r["status"] == "resolved", "C1 one policy + one paired claim")
r = CR([ref("CLM-A-001", A), ref("CLM-A-777", A, ("other.pdf",))], A)
ok(r["claim_no"] == "" and r["status"] == "conflict" and "CLAIM_NO_CONFLICT" in r["basis"],
   "C1 one policy + two claims paired with it -> CLAIM_NO_CONFLICT")
two = [ref("CLM-A-001", A), ref("CLM-B-002", B)]
ok(CR(two, A, n_policies=2)["claim_no"] == "CLM-A-001" and CR(two, B, n_policies=2)["claim_no"] == "CLM-B-002",
   "C1 two policies + two claims: each policy gets its own, never swapped")
ok(CR([ref("CLM-A-001", A), ref("CLM-X-900")], A)["claim_no"] == "CLM-A-001", "C1 paired beats unpaired")
r = CR([], A, api_claim="CLM-API-5", api_policy=A)
ok(r["claim_no"] == "CLM-API-5" and "case record" in r["basis"], "C1 the case record's claim for the primary policy")
r = CR([ref("CLM-B-002", B)], A, api_claim="CLM-B-002", api_policy=B, n_policies=2)
ok(r["claim_no"] == "" and r["status"] == "missing", "C1 the case record's claim for a RELATED policy is never borrowed")
ok(CR([], A)["status"] == "missing", "C1 nothing -> missing")
ok(CR([ref("CLM-X-900")], A)["claim_no"] == "CLM-X-900", "C1 one policy + one unpaired claim")
ok(CR([ref("CLM-X-900")], A, n_policies=2)["status"] == "conflict", "C1 two policies + one unpaired claim -> conflict")
r = CR([ref("CLM-A-001", A), ref("CLM-A-001", A, ("dup.pdf",)), ref("clm-a-001", A, ("dup2.pdf",))], A)
ok(r["claim_no"] == "CLM-A-001" and r["status"] == "resolved", "C1 duplicate references are one claim")
r = CR([ref("CLM-A-001", A)], A, api_claim="CLM-A-999", api_policy=A)
ok(r["status"] == "conflict" and "CLM-A-999" in r["basis"] and "CLM-A-001" in r["basis"],
   "C1 correspondence and case record disagree -> conflict, both named")
ok(all(set(c) >= {"claim_no", "policy_no", "source", "relationship", "reason"} for c in r["candidates"]),
   "C1 every candidate: claim, policy, source, relationship, reason")

print("\nC2. The surveyor's selection")
from backend.api.report import report_claim_no          # noqa: E402
raw = {"insurer_claim_no": "CLM-A-999", "policy_no": A,
       PP.PARTICULARS_KEY: json.dumps({"primary": {"policy_no": A}, "related": [],
                                       "claim_references": [ref("CLM-A-001", A)]})}
prov = {"insurer_claim_no": {"source": "website_api"}, "policy_no": {"source": "website_api"}}
ok(report_claim_no(raw, prov, {})[0] == "", "C2 untouched conflict: nothing printed as settled")
ok(report_claim_no(raw, prov, {"insurer_claim_no": "CLM-A-001"})[0] == "CLM-A-001", "C2 header selection wins")
ok(report_claim_no(raw, prov, {"insurer_claim_no": "Awaited"})[0] == "", "C2 an echoed 'Awaited' is not a selection")
ok(report_claim_no(dict(raw, insurer_claim_no="CLM-A-001"), {"insurer_claim_no": {"source": "manual"}},
                   {})[0] == "CLM-A-001", "C2 a Builder edit (manual) wins")

print("\nC3. The real path")
for dept, case, sid in (("Fire ILA", FX.fire_case(), "zqx_claim_fire"),
                        ("Engineering ILA", FX.eng_case("ILA"), "zqx_claim_eng")):
    pol = case["fields"].get("policy_no") or A
    api_claim = case["fields"]["insurer_claim_no"]
    pp = json.loads(case["fields"].get(PP.PARTICULARS_KEY) or "{}") or {"primary": {}, "related": []}
    pp.setdefault("primary", {})["policy_no"] = pol
    pp["claim_references"] = [ref("QZCLM-CORR-0001", pol, ("Claim correspondence.pdf",))]
    case["fields"][PP.PARTICULARS_KEY] = json.dumps(pp)
    case["prov"]["insurer_claim_no"] = {"source": "website_api"}
    case["prov"]["policy_no"] = {"source": "website_api"}
    H = FX.Harness(case, sid)
    H.prepare_narrative()
    handed = H.handed()
    res = json.loads(handed.get("_claim_resolution") or "{}")
    if dept.startswith("Fire"):
        corr = "QZCLM-CORR-0001"
        ok(res.get("status") == "api_displayed" and handed.get("insurer_claim_no") == api_claim
           and corr in json.dumps(res), "C3 Fire ILA the Builder is handed the case record's number, "
           "the documents' one listed as a candidate")
        ok("CLAIM_NO_CONFLICT" in str(handed.get("_fact_conflicts")), "C3 Fire ILA the disagreement is "
           "a material conflict on the Builder's screen")
        for label, mf, hd in (("untouched", dict(handed), {"insurer_claim_no": ""}),
                              ("header echo of the documents' number", dict(handed), {"insurer_claim_no": corr}),
                              ("a Builder value", dict(handed, insurer_claim_no=corr), {"insurer_claim_no": corr})):
            rep = H.generate(mf, header=hd)
            dx, pf = H.render(rep)
            dtx, ptx = FX.flat(FX.docx_text(dx)), FX.flat(FX.pdf_text(pf))
            ok(api_claim in ptx and api_claim in dtx and corr not in ptx + dtx
               and rep["fire_ila"]["page1"]["claim_no"] == api_claim,
               "C3 Fire ILA %s: the case record's number prints in DOCX and PDF, the documents' never" % label)
            ok("CLAIM_NO_CONFLICT" in rep["raw_fields"].get("_fact_conflicts", ""),
               "C3 Fire ILA %s: CLAIM_NO_CONFLICT kept for the release gate" % label)
        ok("API_DISPLAY_KEPT" in rep["raw_fields"].get("_coverage_notes", "") and corr in
           rep["raw_fields"]["_coverage_notes"], "C3 Fire ILA the typed value is named to the surveyor")
        ok(rep["field_provenance"]["insurer_claim_no"].get("displaced_value") == corr,
           "C3 Fire ILA the typed value is kept in provenance")
        try:
            H.generate(dict(handed), finalize=True)
            ok(False, "C3 Fire ILA FINAL refused while the claim numbers disagree")
        except Exception as e:
            ok(getattr(e, "status_code", 0) == 409 and "CLAIM_NO_CONFLICT" in json.dumps(
                getattr(e, "detail", "")), "C3 Fire ILA FINAL refused while the claim numbers disagree")
        ovr = {"insurer_claim_no": {"value": corr, "api_value": api_claim, "basis": "insurer's written "
               "confirmation", "by": "QZ Surveyor", "at": "2026-10-15T10:00:00"}}
        rep = H.generate(dict(handed, _api_display_overrides=json.dumps(ovr)))
        dx, pf = H.render(rep)
        dtx, ptx = FX.flat(FX.docx_text(dx)), FX.flat(FX.pdf_text(pf))
        ok(corr in ptx and corr in dtx and api_claim not in ptx + dtx
           and rep["field_provenance"]["insurer_claim_no"]["source"] == "authorized_override"
           and rep["field_provenance"]["insurer_claim_no"]["api_value"] == api_claim,
           "C3 Fire ILA an explicit attributed override prints, auditable (who / basis / API value)")
        stale = {"insurer_claim_no": dict(ovr["insurer_claim_no"], api_value="QZ-OLD-API")}
        rep = H.generate(dict(handed, _api_display_overrides=json.dumps(stale)))
        ok(rep["fire_ila"]["page1"]["claim_no"] == api_claim,
           "C3 Fire ILA an override made against another API value is withdrawn")
        bad = {"insurer_claim_no": {"value": corr, "api_value": api_claim}}
        rep = H.generate(dict(handed, _api_display_overrides=json.dumps(bad)))
        ok(rep["fire_ila"]["page1"]["claim_no"] == api_claim,
           "C3 Fire ILA an override without basis / who / when is no override")
        ok(FX.NET["calls"] == 0, "C3 Fire ILA zero provider / network calls")
        H2 = FX.Harness(FX.fire_case(), sid + "_plain")
        H2.prepare_narrative()
        rep = H2.generate(dict(H2.handed()))
        dx, pf = H2.render(rep)
        ok(FX.FIRE_FIELDS["insurer_claim_no"] in FX.flat(FX.pdf_text(pf))
           and FX.FIRE_FIELDS["insurer_claim_no"] in FX.flat(FX.docx_text(dx))
           and "CLAIM_NO_CONFLICT" not in rep["raw_fields"].get("_fact_conflicts", ""),
           "C3 Fire ILA no competition: the case record's claim number prints, no conflict")
        continue
    ok(res.get("status") == "conflict" and handed.get("insurer_claim_no") == "",
       "C3 %s a conflict hands the Builder candidates and no pre-chosen number" % dept)
    rep = H.generate(dict(handed), header={"insurer_claim_no": ""})
    dx, pf = H.render(rep)
    dtx, ptx = FX.flat(FX.docx_text(dx)), FX.flat(FX.pdf_text(pf))
    ok(api_claim not in dtx + ptx and "QZCLM-CORR-0001" not in dtx + ptx
       and "to be filled by user" in ptx.lower() and "to be filled by user" in dtx.lower(),
       "C3 %s untouched: the user slot prints, neither candidate" % dept)
    for pick, other in (("QZCLM-CORR-0001", api_claim), (api_claim, "QZCLM-CORR-0001")):
        rep = H.generate(dict(handed, insurer_claim_no=pick), header={"insurer_claim_no": pick})
        dx, pf = H.render(rep)
        dtx, ptx = FX.flat(FX.docx_text(dx)), FX.flat(FX.pdf_text(pf))
        ok(pick in ptx and pick in dtx and other not in ptx + dtx,
           "C3 %s selection %s prints identically in DOCX and PDF, the other never" % (dept, pick))
    # a case with no competing number is unchanged: the case record's claim prints
    case2 = FX.fire_case() if dept.startswith("Fire") else FX.eng_case("ILA")
    H2 = FX.Harness(case2, sid + "_plain")
    H2.prepare_narrative()
    h2 = H2.handed()
    rep = H2.generate(dict(h2))
    dx, pf = H2.render(rep)
    ok(case2["fields"]["insurer_claim_no"] in FX.flat(FX.pdf_text(pf))
       and case2["fields"]["insurer_claim_no"] in FX.flat(FX.docx_text(dx)),
       "C3 %s no competition: the case record's claim number prints as before" % dept)

print("\nC5. claim_resolution(api_first=True)")
r = CR([ref("CLM-A-001", A)], A, api_claim="CLM-A-999", api_policy=A, api_first=True)
ok(r["claim_no"] == "CLM-A-999" and r["status"] == "api_displayed" and "CLM-A-001" in r["basis"]
   and "CLAIM_NO_CONFLICT" in r["basis"], "C5 API number displayed, the documents' named in the conflict")
r = CR([ref("CLM-A-999", A)], A, api_claim="CLM-A-999", api_policy=A, api_first=True)
ok(r["status"] == "resolved" and r["claim_no"] == "CLM-A-999", "C5 agreeing documents: resolved")
r = CR([ref("CLM-B-002", B)], A, api_claim="CLM-A-999", api_policy=A, n_policies=2, api_first=True)
ok(r["status"] == "resolved", "C5 a related policy's claim is not a disagreement")
r = CR([ref("CLM-A-001", A), ref("CLM-A-777", A)], A, api_first=True)
ok(r["status"] == "conflict" and r["claim_no"] == "", "C5 no API number: the relationship rule unchanged")

print("\nC4. The Builder's candidate view")
from views.report.header import claim_choices            # noqa: E402
st_, rows = claim_choices(json.dumps(PP.claim_resolution([ref("CLM-A-001", A)], A, "CLM-A-999", A)))
ok(st_ == "conflict" and rows[0] == ("CLM-A-001", A, "mail.pdf", "paired with policy %s in the claim "
                                                              "correspondence" % A)
   and rows[1][0] == "CLM-A-999" and rows[1][2] == "case record", "C4 claim / policy / source / reason, plain")
ok(claim_choices("not json") == ("", []), "C4 a malformed value shows nothing")
ok(FX.NET["calls"] == 0, "zero provider / network calls")

print("\nclaim resolution: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
