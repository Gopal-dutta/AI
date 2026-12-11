"""Policy-particulars pass -- offline regression suite (Fire AND Engineering).

The loss is understood first, every policy candidate is classified, and only
the applicable ones become report-facing. Covers:
  S  Sum Insured: one / several sections, section + sub-limit, section +
     add-on limit, cash-in-safe vs money-in-transit, the largest figure never
     chosen for its size, claim > SI, liability / annual-estimated limits,
     an excess in the SI column, an unjudged unrelated section, Engineering
     and Fire hierarchy, a SECTION row carrying its own SI with no sub-row
     (printed when applicable, a candidate when not -- never silently lost),
     the same label + figure under two sections (two covers, not a repeat)
  X  Excess: explicit % / fixed, several section excesses, one applicable +
     unrelated, a percentage that is NOT an excess, none in the policy,
     conflicting values (both kept, reported), Fire, Engineering, excess of an
     engaged add-on section
  P  Policy identity: the schedule's own period for the printed policy, a
     differing API period reported, a different policy reference kept as a
     reference, validity VALID / NOT_VALID / UNRESOLVED, a surveyor's edit
     never replaced, a renewal suffix = same policy, 'dd-MON-yy' dates
  N  Party: a person's name the API shortened is completed only on agreeing
     document evidence; an entity / trade name / single document / two
     different completions never
  K  Kind of loss and the Fire composer: non-physical wording, statement
     attribution (never the intimating official), actual use, property
     covered from the applicable section, claim wording, claim > SI, excess
     not evidenced, provenance on every policy-facing value, SCREEN == REPORT
  Z  zero network / provider calls; no case literal in production code

Synthetic, generic data only.

    venv\\Scripts\\python.exe tools\\test_policy_particulars.py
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
import re
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

CALLS = {"net": 0, "provider": 0}


def _boom(*a, **k):
    CALLS["net"] += 1
    raise RuntimeError("network call attempted in an offline suite")


def _pboom(*a, **k):
    CALLS["provider"] += 1
    raise RuntimeError("provider call attempted in an offline suite")


import socket  # noqa: E402
socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom
urllib.request.urlopen = _boom

_TMP = Path(tempfile.mkdtemp(prefix="policy_particulars_"))
for _k, _sub in (("REPORTS_DIR", "reports"), ("UPLOAD_DIR", "uploads"),
                 ("DOC_REPO_DIR", "doc_repo"), ("FIELD_CACHE_DIR", "field_cache"),
                 ("OCR_CACHE_DIR", "ocr_cache")):
    os.environ[_k] = str(_TMP / _sub)
import backend.env_loader as _EL  # noqa: E402
_EL.load_project_env = lambda *a, **k: None

import backend.llm.router as LR  # noqa: E402
LR._cloud_complete = LR._openai_complete = LR._claude_complete = _pboom

import backend.rag.repo_fill as RF  # noqa: E402
from backend.rag import report_text as RT  # noqa: E402
from backend.rag import report_prefetch as RP  # noqa: E402
from backend.api import report as R  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  ok   " if cond else "  FAIL ") + label)
    if not cond:
        CHECKS[1] += 1


def make_repo(docs, profile=""):
    documents, by_field = {}, {}
    for fn, (dt, f) in docs.items():
        documents[fn] = {"doc_type": dt, "fields": copy.deepcopy(f)}
        for k, v in f.items():
            by_field.setdefault(k, []).append({"value": copy.deepcopy(v), "source": fn,
                                               "doc_type": dt})
    repo = {"documents": documents, "by_field": by_field,
            "doc_types": {fn: dt for fn, (dt, _) in docs.items()}, "_cache_bundle": ""}
    if profile:
        repo["_profile"] = profile
    return repo


def si(desc, amt, v, level=1, section="", vk="main_si", **kw):
    r = {"description": desc, "amount": amt, "level": level, "section": section,
         "value_kind": vk, "source_pages": "2"}
    if v is not None:
        r["applies_to_loss"] = v
    r.update(kw)
    return r


def eng(ps, fields=None):
    """(printed SI rows [(desc, amount, level)], fields) -- Engineering."""
    repo = make_repo({"Qzz schedule.pdf": ("POLICY", {"policy_structure": ps})})
    f, p = RF.fill_exact_fields(repo, dict(fields or {}), {})
    rows = json.loads(f.get("si_ai_rows") or "[]")
    kept = R._si_keep_relevant(rows)
    return [(r["description"], r["amount"], RF._si_level(r)) for r in kept], f


def fire(ps, fields=None):
    repo = make_repo({"Qzz schedule.pdf": ("POLICY", {"policy_structure": ps})}, "fire")
    f, p = RF.fill_exact_fields(repo, dict(fields or {}), {})
    return json.loads(f.get("fire_si_rows") or "[]"), f, p


def descs(rows):
    return [r[0] if isinstance(r, tuple) else r["description"] for r in rows]


FIRE, BURG, MONEY, MB, EE = ("Qzz Section 1 Fire", "Qzz Section 2 Burglary",
                             "Qzz Section 3 Money", "Qzz Section I Machinery Breakdown",
                             "Qzz Section II Electronic Equipment")

# ═══ S — Sum Insured ═════════════════════════════════════════════════════════
print("\nS. Sum Insured (classified, then applicable, never the largest)")
ps1 = {"sum_insured_rows": [si("Qzz Building", "10,00,000", True, section=FIRE)]}
for tag, fn in (("Engineering", lambda p: eng(p)[0]), ("Fire", lambda p: fire(p)[0])):
    ok(descs(fn(ps1)) == ["Qzz Building"], f"S1 {tag}: one clear section SI prints")
ps2 = {"sum_insured_rows": [si("Qzz Stock", "5,00,000", True, section=FIRE),
                            si("Qzz Burglary Stock", "80,00,000", False, section=BURG)]}
ok(descs(eng(ps2)[0]) == ["Qzz Stock"] and descs(fire(ps2)[0]) == ["Qzz Stock"],
   "S2/S6 several sections: the applicable one, not the largest figure")
ps3 = {"sum_insured_rows": [si("Qzz Plant", "50,00,000", True, section=MB),
                            si("Qzz Motors sub-limit", "5,00,000", True, level=2,
                               section=MB, vk="sub_limit")]}
_f3 = fire(ps3)[0]
ok(descs(eng(ps3)[0]) == ["Qzz Plant", "Qzz Motors sub-limit"],
   "S3 section SI + its relevant sub-limit keep the hierarchy")
ok(RF.fire_si_total(_f3) == 5000000, "S3 Fire total counts the nested sub-limit once")
ps4 = {"sum_insured_rows": [si("Qzz Plant", "50,00,000", True, section=MB)],
       "addon_covers": [{"name": "Qzz Debris Removal", "limit": "2,00,000",
                         "applies_to_loss": True, "section": MB},
                        {"name": "Qzz Escalation", "limit": "3,00,000",
                         "applies_to_loss": False, "section": MB}]}
_e4 = eng(ps4)[0]
ok("Qzz Debris Removal" in descs(_e4) and "Qzz Escalation" not in descs(_e4),
   "S4 a relevant add-on limit joins as a sub-limit; an unrelated one does not")
ps5 = {"sum_insured_rows": [si("Qzz Money Insurance", "", None, level=0, section=MONEY),
                            si("Qzz Money in Transit", "3,00,000", True, level=1, section=MONEY),
                            si("Qzz Cash in Safe", "2,00,000", False, level=1, section=MONEY)]}
ok(descs(eng(ps5)[0]) == ["Qzz Money Insurance", "Qzz Money in Transit"]
   and descs(fire(ps5)[0]) == ["Qzz Money in Transit"],
   "S5 money-in-transit loss: the transit limit, never the cash-in-safe limit")
# A SECTION row carrying its own figure and no sub-row (the regression).
ps5b = {"sum_insured_rows": [si("Qzz Fire and Allied Perils", "3,00,000", False, level=0, section=FIRE),
                             si("Qzz Money Insurance", "3,00,000", True, level=0, section=MONEY),
                             si("Qzz Public Liability", "1,00,000", False, level=0,
                                section="Qzz Section 10 Liability")]}
_e5b, _ef5b = eng(ps5b)
_f5b, _ff5b, _ = fire(ps5b)
ok(descs(_e5b) == ["Qzz Money Insurance"] and descs(_f5b) == ["Qzz Money Insurance"],
   "S5 a section's own applicable SI on the section line prints (both departments)")
_cands = json.loads(_ef5b.get("_clause_candidates") or "[]")
ok({c["name"] for c in _cands if c["list"] == "sum_insured"} >=
   {"Qzz Fire and Allied Perils", "Qzz Public Liability"},
   "S5 the unrelated section SIs are candidates, never silently lost (Engineering)")
ok({c["description"] for c in json.loads(_ff5b.get("_fire_candidates") or "[]")} >=
   {"Qzz Fire and Allied Perils", "Qzz Public Liability"},
   "S5 ... and in Fire")
ok(RF.fire_si_total(_f5b) == 300000, "S5 Fire total = the applicable section figure")
# A breakup line + the same cover under its own section: counted once.
ps5c = {"sum_insured_rows": [si("Qzz Money Insurance", "3,00,000", True, level=1,
                                section="Qzz Section Wise Breakup"),
                             si("Qzz Money Insurance", "3,00,000", True, level=2,
                                section="3. Qzz Money Insurance")]}
ok(RF.fire_si_total(fire(ps5c)[0]) == 300000,
   "S5 a breakup line and its own section row are not added twice")
ps8 = {"sum_insured_rows": [si("Qzz Stock", "5,00,000", True, section=FIRE),
                            si("Qzz Public Liability", "10,00,000", False, section=BURG),
                            si("Qzz Annual Estimated Carrying", "50,00,000", False, section=MONEY)]}
_e8, _ef8 = eng(ps8)
ok(descs(_e8) == ["Qzz Stock"], "S8/S9 liability and annual-estimated limits do not print unjudged-applicable")
ok(RF.candidate_type(ps8["sum_insured_rows"][1], "sum_insured") == "LIABILITY_LIMIT"
   and RF.candidate_type(ps8["sum_insured_rows"][2], "sum_insured") == "ANNUAL_ESTIMATED_LIMIT"
   and RF.candidate_type(si("x", "1,00,000", True, level=0), "sum_insured") == "SECTION_SI"
   and RF.candidate_type(si("x", "1,00,000", True, vk="sub_limit"), "sum_insured") == "SUBLIMIT"
   and RF.candidate_type({"text": "Deductible Rs 5,000"}, "excess") == "DEDUCTIBLE",
   "S8/S9 every candidate carries an explicit type from its label, not its size")
ok(not RF.is_si_amount("5% of claim amount subject to minimum Rs. 10,000")
   and not RF.is_si_amount("Rs. 10,000 each and every claim excess"),
   "S10 an excess / percentage in the SI column is never a Sum Insured")
ps11 = {"sum_insured_rows": [si("Qzz Plant", "50,00,000", True, section=MB),
                             si("Qzz Computers", "20,00,000", None, section=EE)]}
ok(descs(eng(ps11)[0]) == ["Qzz Plant"] and descs(fire(ps11)[0]) == ["Qzz Plant"],
   "S11 an unjudged row of an unengaged section never prints")
ps12 = {"sum_insured_rows": [si(MB, "", None, level=0, section=MB),
                             si("Qzz Plant", "50,00,000", True, section=MB),
                             si(EE, "", None, level=0, section=EE),
                             si("Qzz Computers", "20,00,000", False, section=EE)]}
ok(descs(eng(ps12)[0]) == [MB, "Qzz Plant"], "S12 Engineering: engaged section + row; the other heading gone")
ps13 = {"sum_insured_rows": [si("Qzz Fire Section", "8,00,000", True, level=0, section=FIRE),
                             si("Qzz Contents", "8,00,000", True, level=2, section=FIRE)]}
ok(RF.fire_si_total(fire(ps13)[0]) == 800000, "S13 Fire: section figure + its component counted once")
ps13b = {"sum_insured_rows": [si("Qzz Plant", "67,36,601", True, section=MB),
                              si("Total Sum Insured", "67,36,601", None, level=0, section="")]}
ok(descs(fire(ps13b)[0]) == ["Qzz Plant"] and RF.fire_si_total(fire(ps13b)[0]) == 6736601
   and "Total Sum Insured" not in descs(eng(ps13b)[0])
   and RF.candidate_type(ps13b["sum_insured_rows"][1], "sum_insured") == "TOTAL",
   "S13 a schedule TOTAL line is never a section Sum Insured (no double count)")
ps14 = {"sum_insured_rows": [si("Qzz Contents", "3,00,000", True, section=FIRE),
                             si("Qzz Contents", "3,00,000", True, section=BURG)]}
ok(len(eng(ps14)[0]) == 2 and len(fire(ps14)[0]) == 2,
   "S14 the same label + figure under two sections are two covers, not a duplicate")

# ═══ X — Excess ═════════════════════════════════════════════════════════════
print("\nX. Excess / deductible (explicit, classified, applicable only)")


def ex(ct, text, v, section=MB):
    return {"claim_type": ct, "text": text, "section": section, "applies_to_loss": v}


base = [si("Qzz Plant", "50,00,000", True, section=MB), si("Qzz Computers", "20,00,000", False, section=EE)]
psx = {"sum_insured_rows": base,
       "excess": [ex("Qzz MB claims", "5% of claim amount subject to minimum Rs. 25,000", True),
                  ex("Qzz EE claims", "Rs. 10,000 each and every loss", False, EE),
                  ex("Qzz Architects fees", "In excess of 3% of claim amount", True),
                  ex("Qzz Burglary", "Rs. 5,000 each and every claim", False)]}
_, _efx = eng(psx)
_px = str(_efx.get("policy_excess") or "")
ok("5% of claim amount" in _px, "X1/X9 explicit percentage excess of the engaged section prints (Engineering)")
ok("10,000" not in _px, "X3/X4 an excess of an unengaged section does not print")
ok("3% of claim amount" not in _px, "X5 an extension percentage is never an excess")
ok(RF.excess_misclassified(psx["excess"][2]) == "architects"
   and RF.excess_misclassified({"claim_type": "Theft", "text": "Rs. 5,000 each claim"}) == ""
   and RF.excess_misclassified({"text": "Co-insurance 20% borne by the insured"}) == "co-insurance"
   and RF.excess_misclassified({"text": "1% of Sum Insured subject to minimum Rs. 25,000"}) == "",
   "X5 classification: role named without excess wording -> not an excess; AOG '% of SI' stays one")
_ffx = fire(psx)[1]
_fx = [r["text"] for r in json.loads(_ffx.get("fire_excess_rows") or "[]")]
ok(_fx == ["5% of claim amount subject to minimum Rs. 25,000"], "X8 Fire: only the applicable excess")
ok(any("not an excess" in c.get("reason", "") for c in json.loads(_ffx.get("_fire_candidates") or "[]")),
   "X5 the misclassified row stays a candidate with its reason")
psx2 = {"sum_insured_rows": [si("Qzz Plant", "50,00,000", True, section=MB)],
        "excess": [ex("Qzz Theft", "Rs. 10,000", True), ex("Qzz Theft", "Rs. 25,000", True)]}
_, _efx2 = eng(psx2)
ok("10,000" in str(_efx2.get("policy_excess")) and "25,000" in str(_efx2.get("policy_excess"))
   and "EXCESS_CONFLICT" in str(_efx2.get("_policy_discrepancies")),
   "X7 conflicting applicable excess values: both kept, conflict reported (Engineering)")
ok("FIRE_EXCESS_CONFLICT" in str(fire(psx2)[1].get("_policy_discrepancies")), "X7 ... and Fire")
ok("Rs. 10,000" in str(eng({"sum_insured_rows": base, "excess": [ex("Qzz Fixed", "Rs. 10,000 each and every loss", True)]})[1].get("policy_excess")),
   "X2 explicit fixed excess prints")
psx10 = {"sum_insured_rows": base,
         "addon_covers": [{"name": "Qzz Loss of Rent", "limit": "1,00,000", "section": "Qzz Addon Sec",
                           "applies_to_loss": True}],
         "excess": [ex("Qzz Loss of Rent", "7 days", True, "Qzz Addon Sec")]}
ok("7 days" in str(eng(psx10)[1].get("policy_excess")), "X10 excess of an engaged add-on section prints")
ok(not eng({"sum_insured_rows": base})[1].get("policy_excess"), "X6 no excess in the policy -> none printed")

# ═══ P — policy identity, period, validity ══════════════════════════════════
print("\nP. Policy identity / period / validity (common)")


def ident(sched, claim_docs, fields, prov=None):
    docs = {"Qzz schedule.pdf": ("POLICY", dict(sched, policy_structure={"sum_insured_rows": []}))}
    docs.update(claim_docs)
    repo = make_repo(docs)
    f = dict(fields)
    p = dict(prov or {k: {"source": "website_api"} for k in f})
    return RF.apply_policy_identity(repo, f, p), f, p


SCH = {"policy_no": "QZ-11-2222-0001", "policy_period": "From 01-JUL-25 To 30-JUN-26 Midnight"}
API = {"policy_no": "QZ-11-2222-0001", "policy_period": "From 23 Jul 2026 To 22 Jul 2027",
       "date_of_loss": "27 Aug 2026"}
i1, f1, p1 = ident(SCH, {"Qzz mail.pdf": ("INTIMATION", {"policy_no": "QZ-12-3333-0009"})}, API)
ok(f1["policy_period"] == "From 01-07-2025 To 30-06-2026"
   and p1["policy_period"]["source"] == "repo:Qzz schedule.pdf"
   and p1["policy_period"]["replaced_value"] == API["policy_period"],
   "P1 the schedule's own period prints; the API value kept in provenance")
ok("FACT_CONFLICT: policy period" in f1.get("_fact_conflicts", ""), "P1 the differing period is reported")
ok(i1["validity"] == RF.POLICY_UNRESOLVED and i1["references"][0]["policy_no"] == "QZ-12-3333-0009"
   and "POLICY_VALIDITY_UNRESOLVED" in f1["_fact_conflicts"],
   "P2 loss outside the supplied period + another policy reference -> UNRESOLVED")
ok(f1["policy_no"] == API["policy_no"], "P2 the other reference is never adopted as the policy number")
i2, f2, _ = ident(SCH, {}, dict(API, policy_period="From 01 Jul 2025 To 30 Jun 2026"))
ok(i2["validity"] == RF.POLICY_NOT_VALID, "P3 outside the period, nothing pointing elsewhere -> not valid")
i3, _, _ = ident(SCH, {"Qzz mail.pdf": ("INTIMATION", {"policy_no": "QZ-12-3333-0009"})},
                 dict(API, date_of_loss="10 Mar 2026"))
ok(i3["validity"] == RF.POLICY_VALID and i3["references"], "P4 inside the period: valid, the other reference still recorded")
_, f4, _ = ident(SCH, {}, API, {"policy_period": {"source": "manual"}, "policy_no": {"source": "website_api"}})
ok(f4["policy_period"] == API["policy_period"], "P5 a surveyor's own period is never replaced")
i5, _, _ = ident(SCH, {"Qzz mail.pdf": ("INTIMATION", {"policy_no": "QZ-11-2222-0001/01"})}, API)
ok(not i5["references"], "P6 a renewal/endorsement suffix is the same policy")
_, f6, _ = ident(dict(SCH, policy_no="QZ-99-0000-0000"), {}, API)
ok(f6["policy_period"] == API["policy_period"], "P7 a schedule of ANOTHER policy never supplies the period")
# P9 the Fire ILA's API display precedence (api_display=True; P1 above stays the rule of
# every other report family): the API period stays in its field, the schedule's is kept
# beside it, and validity is still decided on the contract's period
_d = make_repo({"Qzz schedule.pdf": ("POLICY", dict(SCH, policy_structure={"sum_insured_rows": []})),
                "Qzz mail.pdf": ("INTIMATION", {"policy_no": "QZ-12-3333-0009"})})
f9, p9 = dict(API), {k: {"source": "website_api"} for k in API}
i9 = RF.apply_policy_identity(_d, f9, p9, api_display=True)
ok(f9["policy_period"] == API["policy_period"] and p9["policy_period"]["source"] == "website_api"
   and p9["policy_period"]["document_value"] == "From 01-07-2025 To 30-06-2026"
   and i9["document_period"] == "From 01-07-2025 To 30-06-2026" and not i9["replaced_period"],
   "P9 Fire: the API period stays displayed, the schedule's period kept beside it")
ok("FACT_CONFLICT: policy period" in f9["_fact_conflicts"] and "case record's period is displayed"
   in f9["_fact_conflicts"] and "schedule's period is printed" not in f9["_fact_conflicts"],
   "P9 Fire: the differing period is a conflict naming what is displayed")
ok(i9["validity"] == RF.POLICY_UNRESOLVED and i9["period"] == ["01-07-2025", "30-06-2026"],
   "P9 Fire: validity is decided on the contract's period, never on the displayed API value")
f9b = dict(f9)
RF.apply_policy_identity(_d, f9b, p9, api_display=True)
ok(f9b == f9, "P9 Fire: idempotent")
ok(R._dates_in("From 01-JUL-25 To 30-JUN-26")[-1].isoformat() == "2026-06-30"
   and RF._date_key("01-JUL-25") == (2025, 7, 1) and R._parse_dmy("27 Aug 2026").day == 27,
   "P8 'dd-MON-yy' schedule dates parse; existing formats unchanged")

# ═══ N — party names ═════════════════════════════════════════════════════════
print("\nN. Party names (common)")
ok(RT.extend_person_name("Qzra Pal", ["QZRA PAL SINGH", "Mr. Qzra Pal Singh", "QZRAPALSINGH"])[0]
   == "Qzra Pal Singh", "N1 a person's shortened name is completed on agreeing documents")
ok(RT.extend_person_name("Qzra Pal", ["QZRA PAL SINGH"])[0] == "Qzra Pal", "N2 one document is not enough")
ok(RT.extend_person_name("Qzra Pal", ["QZRA PAL SINGH", "Qzra Pal Verma", "Qzra Pal Singh"])[0] == "Qzra Pal",
   "N3 two different completions -> unchanged")
ok(RT.extend_person_name("Qzra Pal", ["Qzra Pal Enterprises", "QZRA PAL ENTERPRISES"])[0] == "Qzra Pal",
   "N4 a trade name is another party")
ok(RT.extend_person_name("Qzra Industries Ltd.", ["Qzra Industries Ltd. Unit II", "x"])[0]
   == "Qzra Industries Ltd.", "N5 an entity's legal name is never altered")
ok(RT.extend_person_name("QZR", ["QZR PAL SINGH", "QZR PAL SINGH"])[0] == "QZR",
   "N6 a too-short name is never extended")
_fp, _pp = {}, {}
_rp = make_repo({"Qzz a.pdf": ("MOM", {"insured": "QZRA PAL SINGH\nQzz village"}),
                 "Qzz b.pdf": ("GENERAL", {"insured": "Qzra Pal Singh\nQzz road"})})
RP._canonical_parties(_fp, _pp, {"insured": "Qzra Pal\nQzz API address"}, _rp)
ok(_fp["insured"].split("\n")[0] == "Qzra Pal Singh" and _fp["insured_name"] == "Qzra Pal Singh"
   and "Qzz API address" in _fp["insured"] and _pp["insured"]["api_name"] == "Qzra Pal",
   "N7 prefetch: completed name, the API's address, provenance names the API value")

# ═══ K — kind of loss + Fire composer ═══════════════════════════════════════
print("\nK. Kind of loss and the Fire composer")
ok(RF.loss_kind({"cause_of_loss_brief": "ROBBERY", "affected_item_name": "Cash"}) == RF.NON_PHYSICAL_LOSS,
   "K1 cash robbery -> NON_PHYSICAL_LOSS")
ok(RF.loss_kind({"cause_of_loss_brief": "Fire due to short circuit"}) == RF.PHYSICAL_DAMAGE,
   "K2 fire -> PHYSICAL_DAMAGE")
ok(RF.loss_kind({"cause_of_loss_brief": "Burglary, lock broken, stock stolen"}) == RF.MIXED_LOSS,
   "K3 burglary with a broken lock -> MIXED_LOSS")
ok(RF.loss_kind({}) == RF.LOSS_UNRESOLVED, "K4 no evidence -> UNRESOLVED")
ok(RF.loss_kind({"cause_of_loss_brief": "Theft", "fire_nature_extent": "not physical damage"})
   == RF.NON_PHYSICAL_LOSS, "K4 narrative prose never flips the classification")

FIRE_PS = {"sum_insured_rows": [si("Qzz Money Insurance", "3,00,000", True, level=0, section=MONEY),
                                si("Qzz Fire and Allied", "3,00,000", False, level=0, section=FIRE)]}
_repo = make_repo({
    "Qzz schedule.pdf": ("POLICY", {"policy_structure": FIRE_PS, "policy_no": "QZ-11-2222-0001",
                                    "policy_period": "From 01-JUL-25 To 30-JUN-26",
                                    "fire_occupancy": "Office premises"}),
    "Qzz police.pdf": ("POLICE", {"item_quantities": [
        {"item": "Cash", "quantity": "3,40,000", "unit": "rupees", "condition": "Reported stolen",
         "context": "withdrawn by cheque from the bank; kept in the vehicle storage box"}]}),
    "Qzz mail.pdf": ("INTIMATION", {"policy_no": "QZ-12-3333-0009"}),
}, "fire")
_api = {"policy_no": "QZ-11-2222-0001", "policy_period": "From 23 Jul 2026 To 22 Jul 2027",
        "date_of_loss": "27 Aug 2026", "cause_of_loss_brief": "ROBBERY", "md_intimated_loss": "340000",
        "held_in_presence_of": "Qzra Pal Singh (9999999999)", "intimate_person": "Qzz Official",
        "appointed_by": "Mr. Qzz Official", "insured": "Qzra Pal Singh\nQzz village",
        "date_of_survey": "2026-09-17", "date_of_intimation": "15 Sep 2026",
        "location_of_loss": "Qzz market road"}
_f, _p = RF.fill_exact_fields(_repo, dict(_api), {k: {"source": "website_api"} for k in _api})
RP._restore_api_authoritative(_f, _p, _api)
RF.apply_policy_identity(_repo, _f, _p)
_f.update(fire_semantic=json.dumps({"insured_business_short": "bank customer service point",
                                    "loss_nature": "theft", "occupancy_conforms": "undetermined",
                                    "property_match": {"damaged_items": "Cash",
                                                       "comes_under_definition": "undetermined"}}),
          fire_eyewitness="I withdrew the cash and kept it in the storage box.")
_p["fire_semantic"] = {"source": "fire_narrative"}
_p['fire_eyewitness'] = {'source': 'manual'}  # explicit surveyor-confirmed fixture
_rep = {"raw_fields": R._apply_fmt(dict(_f)), "field_provenance": _p}
M = R.compose_fire_ila(_rep)
V = M["values"]
_txt = json.dumps(M, ensure_ascii=False)
ok("Cash — Rs. 3,40,000 (Reported stolen; withdrawn by cheque" in V["fire_affected_items"],
   "K5 affected item: money formatted, the row's recorded condition first, evidence context kept")
_att_review = lambda M_: any(f.get("code") in ("PREAMBLE_ATTENDANCE_REVIEW", "SURVEY_ATTENDANCE_SOURCE_REVIEW",
                                                 "SURVEY_EVIDENCE_NOT_ESTABLISHED")
                                for f in json.loads(M_["values"].get("_narrative_consistency") or "[]"))
# the narrative contract (2026-11-20): the approved preamble template is never rewritten; an
# attendance no survey record of ours verifies is a release-review item (FINAL waits for it)
ok(V["fire_preamble"].startswith("Pursuant to the instructions received from your office") and _att_review(M),
   "K6 a survey date without attendance evidence is named for review (approved preamble kept)")
_stmt = next(s for s in M["sections"] if s["key"] == "eyewitness")
# 2026-10-06: a statement is attributed to the author it RECORDS (fire_statement_by);
# the person present at the survey is named only when the statement names them, and
# the intimating official never.
ok("Qzra Pal Singh" not in _stmt["intro"] and "Qzz Official" not in _txt.split('"sections"')[1].split('"values"')[0],
   "K7 a statement that records no author names nobody -- not the survey contact, never the intimating official")
_f7 = dict(_f, fire_statement_by="Qzra Pal Singh")
_stmt7 = next(s for s in R.compose_fire_ila({"raw_fields": R._apply_fmt(_f7), "field_provenance": _p})
              ["sections"] if s["key"] == "eyewitness")
ok("Qzra Pal Singh" in _stmt7["intro"],
   "K7 the survey contact is named when the statement itself records them as its author")
# 2026-10-15 (root-cause pass): the AKG introduction (statement_fidelity.introduction) --
# the maker as the statement records them; "we met" only for a meeting record's attendees
from backend.rag.statement_fidelity import introduction as _intro  # noqa: E402
ok(_intro({"speaker_role": "Representative of the insured"}).startswith(
       "The written statement of the representative of the insured was obtained")
   and _intro({"speaker_role": "Insured"}).startswith("The written statement of the insured was obtained"),
   "K7 the role follows the evidence (insured vs representative)")
ok(V["fire_total_sum_insured"] == "Rs. 3,00,000", "K8 applicable SI total from the section's own figure")
ok("Not evidenced in the supplied policy documents" in _txt, "K9 no excess in the policy -> 'not evidenced'")
ok("cannot be established" in V["fire_pp_validity"] and "QZ-12-3333-0009" in V["fire_pp_validity"]
   and "01-07-2025" in V["fire_pp_validity"] and "valid and in force" not in V["fire_pp_validity"],
   "K10 validity UNRESOLVED names the supplied period, the other reference and what is required")
ok("Qzz Money Insurance" in V["fire_pp_property"] and "Rs. 3,00,000" in V["fire_pp_property"]
   and "subject to verification" in V["fire_pp_property"],
   "K11 property covered: the applicable cover, definition question left open")
# 2026-10-22: the use is stated as REPORTED (never 'as per the available documents') and its
# conformity left to verification -- never concluded either way
ok("bank customer service point" in V["fire_pp_occupancy"] and "reported" in V["fire_pp_occupancy"]
   and "subject to verification" in V["fire_pp_occupancy"]
   and not re.search(r"\bis in (?:non-)?conformity", V["fire_pp_occupancy"])
   and "available documents" not in V["fire_pp_occupancy"]
   and R.FIRE_USER_FILL not in V["fire_pp_occupancy"],
   "K12 actual use as reported; conformity subject to verification, never concluded")
# 2026-10-14 (Fire ILA pass): the Insured's Claim is ONE amount sentence; the affected
# property is the AFFECTED ITEMS row it refers to, never appended (it used to read
# 'towards theft of Cash')
ok(re.fullmatch(r"The insured has intimated an estimated loss of Rs\. [\d,]+ towards the affected items "
                r"mentioned above\.", V["fire_insured_claim"]) and "contents of the" not in V["fire_insured_claim"]
   and "Cash" in V["fire_affected_items"],
   "K13 insured's claim: one amount sentence referring to the affected items (Cash)")
# 2026-10-23: PROVISION AMOUNT is the ONE standard AKG reserve sentence for every Fire ILA
# (its wording exactly as instructed, whatever the loss); no estimate, no Sum Insured
# The fixture has no verified survey package. Retain the reserve slot and every
# substantive term, qualifying only the unsupported physical-inspection premise.
ok(V["fire_provision_text"] == R.FIRE_PROVISION_TEXT.format(amount="Rs. [To Be Filled By User]")
   and any(f.get("code") == "RESERVE_DECISION_REQUIRED" and f.get("severity") == "critical"
           for f in json.loads(V.get("_narrative_consistency") or "[]"))
   and "exceeds" not in V["fire_provision_text"] and "estimated" not in V["fire_provision_text"],
   "K14 a missing reserve awaits an explicit surveyor decision: %r"
   % V["fire_provision_text"])
_nat = next(s for s in M["sections"] if s["key"] == "nature")
ok(_nat["title"] == "NATURE & EXTENT OF LOSS", "K15 non-physical section title")
_prov = {e["field"]: e for e in M["provenance"]}
ok(all(_prov[k]["source"] not in ("", "missing") for k in (
    "Period of Insurance", "Purview: Policy Validity", "Total Sum Insured", "Excess",
    "Purview: Property (Item Covered)", "Purview: Risk Occupancy", "Statement given by")),
   "K16 every policy-facing value carries provenance")
_shown = R.fire_builder_fields(dict(_f), _p)
_M2 = R.compose_fire_ila({"raw_fields": R._apply_fmt(dict(_shown)), "field_provenance": _p})
ok(all(_M2["values"][k] == V[k] for k in R.FIRE_DERIVED_KEYS), "K17 SCREEN == REPORT for every derived key")
# Physical Fire loss keeps the approved template wording.
_rep2 = {"raw_fields": R._apply_fmt(dict(_f, cause_of_loss_brief="Fire due to short circuit",
                                         fire_semantic=json.dumps({"loss_nature": "fire damage"}),
                                         item_quantities="")), "field_provenance": _p}
_M2 = R.compose_fire_ila(_rep2)
_V2 = _M2["values"]
# CLAUDE.md 6.7: photographs only when the report CARRIES them -- a template never
# establishes that any were taken (the post-real-test contract; the approved
# wording is kept whenever a photograph is in the report).
ok(_V2["fire_preamble"].startswith("Pursuant to the instructions received from your office")
   and "photographs" not in _V2["fire_preamble"] and _att_review(_M2),
   "K18 reported physical damage alone proves neither attendance nor photographs")
import tempfile as _tf
from PIL import Image as _Img
_ph = Path(_tf.mkdtemp(prefix="k18_")) / "k18.jpg"
_Img.new("RGB", (8, 8), "white").save(_ph)
_M3 = R.compose_fire_ila(dict(_rep2, photo_paths=[str(_ph)]))
_V3 = _M3["values"]
ok(_V3["fire_preamble"].startswith("Pursuant to the instructions received from your office") and _att_review(_M3),
   "K18 an uploaded photograph alone does not prove our physical attendance")
# Positive counterpart: verified survey evidence restores the existing approved
# wording; a photograph is mentioned only when actually carried by the report.
_verified = copy.deepcopy(_rep2)
_verified['raw_fields']['_fire_evidence_package'] = json.dumps({'survey': {'our_observation_allowed': True}})
_v4 = R.compose_fire_ila(_verified)['values']
_v5 = R.compose_fire_ila(dict(_verified, photo_paths=[str(_ph)]))['values']
ok('physical inspection' in _v4['fire_preamble'] and 'photographs' not in _v4['fire_preamble']
   and 'physical inspection' in _v5['fire_preamble'] and 'photographs evidencing the damage' in _v5['fire_preamble'],
   'K18 verified survey retains attendance and report-photo safeguards')

# ═══ Z — safety ═════════════════════════════════════════════════════════════
print("\nZ. Safety")
_prod = "".join((ROOT / p).read_text(encoding="utf-8", errors="ignore").lower() for p in (
    "backend/rag/repo_fill.py", "backend/api/report.py", "backend/rag/report_text.py",
    "backend/rag/report_prefetch.py", "backend/rag/doc_repo.py", "backend/rag/repo_narrative.py"))
ok(not any(x in _prod for x in ("03989", "naresh", "rajaun", "kamtaul", "shiv mobile",
                                "og-26-1316", "og-27-1301", "3,40,000", "sanapati")),
   "Z1 no case literal in production code")
ok(CALLS == {"net": 0, "provider": 0}, "Z2 zero network and provider calls: %r" % CALLS)
print(f"\n{CHECKS[0]} checks, {CHECKS[1]} failed")
sys.exit(1 if CHECKS[1] else 0)
