"""P6 — the Derivation engine (S9): backend/policy_engine/derive.py,
backend/data/policy_taxonomy.json, tools/policy_replay.py.

PolicyModel x ClaimModel -> Derivation, deterministic and offline. Providers poisoned,
sockets blocked; the golden replay reads committed goldens only.

  A  taxonomy: generic, candidates only, every term listed in the ontology, no literal
  T  trigger graph: 12 steps in order, every step names its inputs
  S  section mapping: plural, heading != cover, peril / stage / interest, MD + TPL, MD + BI
  I  insured interest / item mapping: identifiers, prefixes, locations, never by amount
  O  primary operative value + parents / components / caps (the 40-scenario matrix, 1 - 11, 37 - 40)
  L  limits / sublimits / location limits / floater
  D  add-on lifecycle
  X  exclusions
  W  warranties / conditions
  E  excess engine + formula bases
  C  multi-currency, co-insurance
  N  endorsement state
  F  conflicts, requires-confirmation, confidence gate, policy period
  M  must_not_infer (the 14 negative guarantees)
  G  golden replay (synthetic = normative, draft real = advisory)
  R  03986 regression (the committed golden; the stored case is local-only)
  J  JSON round trip, check_links, determinism, inputs unmodified
  Z  no case / insurer / family literal, offline, POLICY_ENGINE v1, v2 unwired

    venv/bin/python tools/test_policy_derive.py
"""
from __future__ import annotations

import ast
import copy
import glob
import hashlib
import io
import json
import logging
import os
import re
import socket
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
logging.disable(logging.CRITICAL)


def _boom(*a, **k):
    raise AssertionError("network / provider access attempted — this suite must be offline")


socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TOOLS)
sys.path.insert(0, _ROOT)
sys.path.insert(0, _TOOLS)

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom

from backend.policy_engine import claim as CL  # noqa: E402
from backend.policy_engine import derive as D  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402
from backend.policy_engine import ontology as O  # noqa: E402
import policy_golden as PG  # noqa: E402
import policy_replay as RP  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


# ── fixture builders (synthetic figures only) ────────────────────────────────
DOC = "schedule.pdf"


def cur(code="INR"):
    return {"code": code, "status": "explicit", "evidence": {"quote": "Sum Insured (%s)" % code, "page": 1}} \
        if code else {"code": None, "status": "unknown"}


def val(vid, label, amount, concept="policy_si", sid="S1", state=None, lt="monetary", code="INR", raw=None,
        src="policy_document", doc=DOC, **kw):
    d = {"vid": vid, "label": label, "amount": amount, "currency": cur(code), "value_concept": concept,
         "value_state": state or ("figure" if amount is not None else "wording"), "limit_type": lt,
         "origin": {"source_type": src, "document_id": doc, "page": 1}, "sid": sid}
    d["raw"] = raw if raw is not None else ("" if amount is None else ("%d" % amount if float(amount).is_integer() else str(amount)))
    d.update(kw)
    return d


def sec(sid, title, family, interest="material_damage", status="granted", sms=(), cb=()):
    d = {"sid": sid, "title": title, "family": family, "interest": interest, "insuring_status": status, "heading_present": True}
    if sms:
        d["subject_matters"] = list(sms)
    if cb:
        d["coverage_basis"] = list(cb)
    return d


def prov(pid, title, ptype, sid=None, wording=None, status="present"):
    d = {"pid": pid, "title": title, "provision_type": ptype, "wording_status": status,
         "origin": {"source_type": "policy_document", "document_id": DOC, "page": 2}}
    if sid:
        d["sid"] = sid
    if wording:
        d["wording"] = wording
    return d


def rel(t, s, tg, strength="strong", ev=("same_section", "total_like_label", "exact_arithmetic"), **kw):
    d = {"type": t, "source": s, "target": tg, "strength": strength, "evidence": list(ev)}
    d.update(kw)
    return d


def pol(program, sections, values, provisions=(), relations=(), references=(), period=("2026-01-01", "2026-12-31"),
        status="in_period", docs=None, breaks=(), **extra):
    d = {"program_family": program, "recognition_level": "known_family",
         "documents": docs or [{"doc": DOC, "role": "schedule"}], "sections": sections, "values": values}
    if provisions:
        d["provisions"] = list(provisions)
    if relations:
        d["relations"] = list(relations)
    if references:
        d["references"] = list(references)
    if period is not None:
        d["state"] = {"period": list(period), "status_at_loss": status, "break_periods": [list(b) for b in breaks]}
    d.update(extra)
    return M.PolicyModel.from_dict(d)


def brief(peril, affected, stage="operational", loss="2026-06-15", cause="", tp="false", bi="false", expenses=(), values=()):
    aff = []
    for a in affected:
        item = {"item": a[0], "subject_matter": a[1]}
        if len(a) > 2 and a[2]:
            item["property_category"] = a[2]
        if len(a) > 3 and a[3]:
            item["identifier"] = a[3]
        aff.append(item)
    d = {"loss_date": loss, "reported_cause": cause or str(peril), "normalized_peril": peril, "affected": aff,
         "risk_stage": stage, "third_party_damage": tp, "bi_loss": bi, "expense_heads": list(expenses), "values": list(values)}
    return M.ClaimModel.from_dict(d)


def src(cat, doc=None, page=1):
    return {"category": cat, "document_id": doc or cat + ".pdf", "page": page}


def full(*sts):
    return CL.build_claim_model(list(sts))


def run(p, c):
    before = (json.dumps(p.to_dict(), sort_keys=True), json.dumps(c.to_dict(), sort_keys=True))
    d = D.derive(p, c)
    rt = M.Derivation.from_dict(json.loads(json.dumps(d.to_dict())))
    assert rt.to_dict() == d.to_dict(), "round trip"
    assert not M.check_links(p, d), M.check_links(p, d)
    assert (json.dumps(p.to_dict(), sort_keys=True), json.dumps(c.to_dict(), sort_keys=True)) == before, "inputs modified"
    ALL.append((p, c, d))
    return d


ALL = []


def role(d, vid):
    return next((r.role for r in d.derivation_roles if r.vid == vid), None)


def rcode(d, vid):
    return next((r.reason_code for r in d.derivation_roles if r.vid == vid), None)


def sub(d, vid):
    return next((s for s in d.sublimits if s.vid == vid), None)


def addon(d, pid):
    return next((a for a in d.addons if a.pid == pid), None)


def excl(d, pid):
    return next((x for x in d.exclusions if x.pid == pid), None)


def warr(d, pid):
    return next((w for w in d.warranties if w.pid == pid), None)


def sd(d, sid):
    return next((s for s in d.section_decisions if s.sid == sid), None)


def adm(d, check):
    return next((a.outcome for a in d.admissibility_inputs if a.check == check), None)


def missing(d, *words):
    return any(all(w.lower() in m.fact.lower() for w in words) for m in d.missing_information)


def finding(d, code):
    return any(f.reason_code == code for f in d.findings)


def secs(d):
    return sorted((s.sid, s.interest, s.role) for s in d.applicable_sections)


# reusable policies ──────────────────────────────────────────────────────────
def sfsp(values, provisions=(), sms=("building", "stock"), **kw):
    return pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=sms)], values,
               provisions, **kw)


MB_ITEMS = [val("v1", "Machinery breakdown total", 5000000), val("v2", "Motor M-1 55 kW", 400000, item_id="M-1", subject_matter="plant_machinery"),
            val("v3", "Motor M-2 55 kW", 500000, item_id="M-2", subject_matter="plant_machinery")]
MB = lambda values=MB_ITEMS, **kw: pol("machinery_breakdown", [sec("S1", "Machinery Breakdown", "machinery_breakdown",  # noqa: E731
                                                                    sms=("plant_machinery",))], values, **kw)
MCE = PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_C_flood_erected.json"))["policy_truth"]


def mce(extra_provisions=()):
    d = copy.deepcopy(MCE)
    d["provisions"] = d.get("provisions", []) + list(extra_provisions)
    return M.PolicyModel.from_dict(d)


# ═══ A — taxonomy ════════════════════════════════════════════════════════════
print("\nA  policy_taxonomy.json")
TX = D.taxonomy()
_raw_tx = io.open(D.TAXONOMY_PATH, encoding="utf-8").read()
ok(TX.get("_doc") and any("never declares coverage" in x.lower() for x in TX["_doc"]),
   "A  the taxonomy declares itself advisory: candidates only, never coverage")
ok(not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", _raw_tx), "A  no control characters (heredoc-safe reference data)")
_onto = O.load()


def _listed(key, v):
    return v in _onto[key]["values"]


_bad = [p for p in D._entries("peril_groups") if not _listed("normalized_peril", p)]
_bad += [f for f in D._entries("section_families") if not _listed("section_family", f)]
_bad += [s for st in D._entries("regimes").values() for s in st if not _listed("risk_stage", s)]
_bad += [c for c in D._entries("property_category_signals") if not _listed("property_category", c)]
_bad += [x for x in D._entries("subject_parents") if not _listed("subject_matter", x)]
_bad += [a.get("expense_head") for a in TX["addons"] if a.get("expense_head") and not _listed("expense_head", a["expense_head"])]
_bad += [k for k in D._entries("valuation_signals") if not _listed("valuation_basis", k)]
_bad += [k for k in D._entries("limit_kind_by_aggregation") if not _listed("aggregation_basis", k)]
_bad += [v for v in D._entries("limit_kind_by_aggregation").values() if not _listed("limit_kind", v)]
ok(not _bad, "A  every peril / family / stage / category / subject / expense / basis the taxonomy names is an ontology value %s" % _bad)
ok(len(TX["peril_groups"]["flood_inundation"]["direct"]) >= 2 and "possible" in TX["peril_groups"]["rain"],
   "A  peril -> policy peril groups are one-to-many and 'possible' mappings exist (candidates, not decisions)")
ok(not re.search(r"\b(AKG|26-27|0\d{4})\b|\d{5,}", _raw_tx), "A  no case literal in the taxonomy")
_vs = set(O.values("value_state"))                  # printed value states ('covered', 'nil' ...) are vocabulary, not decisions
_nodoc = json.dumps({k: v for k, v in TX.items() if k not in ("_doc", "indicator_states")})
ok(not re.search(r"\"(covered|not_covered|admissible|prima_facie\w*|breached|excluded|applies)\"", _nodoc),
   "A  no coverage / admissibility / breach decision stored as taxonomy data")
ok(not O.load()["normalized_peril"]["values"] or all(p in TX["peril_groups"] or p in ("unknown",)
                                                     for p in O.values("normalized_peril")),
   "A  every listed claim peril has a mapping entry (unknown stays unknown)")

# ═══ T — trigger graph ═══════════════════════════════════════════════════════
print("\nT  trigger graph")
g_c = RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_C_flood_erected.json")))
dC = run(*g_c)
ok([s.step for s in dC.trigger_graph] == list(O.values("trigger_step")),
   "T  claim fact -> peril -> insuring -> exclusions -> section -> extensions -> conditions -> interest -> "
   "operative value -> valuation -> limits -> deductible, in that order")
ok(all(s.derivation and s.derivation.inputs for s in dC.trigger_graph), "T  every step names its inputs")
ok(dC.trigger_graph[1].derivation.method == "ontology_mapping" and "flood" in dC.trigger_graph[1].value["policy_groups_direct"],
   "T  peril step: claim peril -> policy peril groups by ontology_mapping")
ok(dC.operative_value.derivation and set(dC.operative_value.derivation.policy_ids) >= {"v4"}
   and dC.operative_value.derivation.claim_ids and dC.operative_value.derivation.status == "resolved",
   "T  the operative value keeps policy ids, claim fact ids, method, status, confidence")
ok(all(x.derivation and x.derivation.reason_codes for x in dC.sublimits + dC.addons + dC.section_decisions),
   "T  every sublimit / add-on / section conclusion carries its reason codes")

# ═══ S — section mapping ═════════════════════════════════════════════════════
print("\nS  section mapping")
PKG = PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_package_fire.json"))
dS1 = run(*RP.inputs(PKG))
ok(secs(dS1) == [] and sd(dS1, "S1").engaged == "false" and sd(dS1, "S1").reason_code == "SECTION_NOT_INSURED",
   "S  a printed heading with a NIL sum insured is not cover")
ok(role(dS1, "v2") == "competitor" and rcode(dS1, "v2") == "PERIL_NOT_TRIGGERED",
   "S  the burglary section does not respond to fire (peril response from the family)")
# 12 — claim with multiple applicable sections (MD + TPL)
PL = pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",)),
                                          sec("S2", "Section II - Public Liability", "public_liability", "liability")],
         [val("v1", "Stock", 40000000, subject_matter="stock"),
          val("v2", "Public liability any one accident", 10000000, "liability_limit", "S2", aggregation_basis="any_one_accident")])
d12 = run(PL, brief("fire", [("stock", "stock"), ("neighbour's house", "third_party_property")], tp="true"))
ok(secs(d12) == [("S1", "material_damage", "primary"), ("S2", "liability", "liability")],
   "S  #12 one fire engages MD AND liability: applicable_sections stays a LIST with roles")
ok(d12.operative_value.status == "resolved" and d12.operative_value.vids == ["v1"] and role(d12, "v2") == "limit"
   and sub(d12, "v2").state == "triggered" and sub(d12, "v2").relationship == "governing_limit",
   "S  #12 MD measured by the stock value; the TPL limit governs the liability part (never an SI)")
# 13 — BI-only claim with physical MD present
IAR = pol("industrial_all_risks", [sec("S1", "Section I - Material Damage", "property_damage", sms=("plant_machinery",)),
                                   sec("S2", "Section II - Business Interruption", "business_interruption", "business_interruption")],
          [val("v1", "Plant & Machinery", 200000000, subject_matter="plant_machinery"),
           val("v2", "Gross profit", 50000000, sid="S2", subject_matter="gross_profit"),
           val("v3", "Excess", None, "deductible", raw="Rs 50,000 each and every loss", state="wording"),
           val("v4", "Time excess", None, "deductible", sid="S2", lt="time", raw="7 days", state="wording", code=None)])
BIONLY = full({"kind": "subject", "ref": "g", "description": "generator", "source": src("oem_report")},
              {"kind": "cause", "text": "generator caught fire", "source": src("claim_form")},
              {"kind": "date", "role": "occurrence", "raw": "15/06/2026", "source": src("claim_form")},
              {"kind": "interest", "interest": "material_damage", "occurred": True, "claimed": False, "source": src("claim_form")},
              {"kind": "interest", "interest": "business_interruption", "occurred": True, "claimed": True, "source": src("claim_form")})
d13 = run(IAR, BIONLY)
ok(secs(d13) == [("S2", "business_interruption", "consequential")] and sd(d13, "S1").reason_code == "NOT_CLAIMED",
   "S  #13 BI-only claim: the MD section is NOT engaged (not claimed) although damage occurred")
ok(d13.trigger_graph[0].value["interests"]["material_damage"] == {"occurred": "true", "claimed": "false"},
   "S  #13 the physical MD event is retained in the trigger graph (occurred true, claimed false)")
ok(d13.operative_value.vids == ["v2"] and role(d13, "v1") == "competitor" and rcode(d13, "v1") == "NOT_CLAIMED",
   "S  #13 the gross-profit value measures the claimed interest; the MD value is a competitor (not claimed)")
# 14 — MD + BI claim
MDBI = full({"kind": "subject", "ref": "g", "description": "generator", "source": src("oem_report")},
            {"kind": "cause", "text": "generator caught fire", "source": src("claim_form")},
            {"kind": "date", "role": "occurrence", "raw": "15/06/2026", "source": src("claim_form")},
            {"kind": "interest", "interest": "material_damage", "occurred": True, "claimed": True, "source": src("claim_form")},
            {"kind": "interest", "interest": "business_interruption", "occurred": True, "claimed": True, "source": src("claim_form")})
d14 = run(IAR, MDBI)
ok(secs(d14) == [("S1", "material_damage", "primary"), ("S2", "business_interruption", "consequential")],
   "S  #14 MD + BI: both sections, each with its role")
ok(d14.operative_value.status == "resolved_per_subject" and d14.operative_value.vids == ["v1", "v2"],
   "S  #14 each interest measured by its OWN value (resolved per subject; values of different interests never added)")
ok(len(d14.excesses) == 2 and d14.excess.vid == "v3" and {e.vid for e in d14.excesses} == {"v3", "v4"}
   and next(e for e in d14.excesses if e.vid == "v4").computation.result == "7 days",
   "S  #14 each engaged section keeps its own excess (MD monetary, BI time excess)")
# F golden: BI without insured MD
dF = run(*RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_F_alop_only.json"))))
ok(sd(dF, "S4").engaged == "false" and sd(dF, "S4").reason_code == "TRIGGER_NOT_MET" and dF.coverage_status == "not_granted",
   "S  ALOP / BI responds only to interruption caused by insured material damage")

# ═══ I — insured interest / item mapping ════════════════════════════════════
print("\nI  insured interest / item mapping")
d1 = run(MB(), brief("mechanical_electrical_breakdown", [("55 kW motor", "plant_machinery", "induction_motor", "M-2")]))
ok(d1.operative_value.vids == ["v3"] and role(d1, "v1") == "parent_limit" and role(d1, "v2") == "competitor"
   and d1.subject_values[0].status == "item_matched",
   "I  #1 the exact scheduled item value is selected over the section total (total kept as parent)")
d32 = run(MB([MB_ITEMS[0], val("v2", "Motor M-101", 400000, item_id="M-101", subject_matter="plant_machinery"),
              val("v3", "Motor M-102", 450000, item_id="M-102", subject_matter="plant_machinery")]),
          full({"kind": "subject", "ref": "m", "description": "55 kW motor",
                "identifiers": [{"kind": "machine_number", "raw": "M-10", "partial": True}], "source": src("survey_observation")},
               {"kind": "cause", "text": "motor breakdown", "source": src("claim_form")},
               {"kind": "date", "role": "occurrence", "raw": "05/05/2026", "source": src("claim_form")}))
ok(d32.operative_value.status == "item_unresolved" and set(d32.operative_value.vids) == {"v2", "v3"}
   and role(d32, "v1") == "parent_limit" and missing(d32, "serial", "motor"),
   "I  #32 a partial identifier matching two scheduled items -> item_unresolved (both kept, parent kept)")
d32b = run(MB([MB_ITEMS[0], val("v2", "Unit X-12", 400000, item_id="X-12", subject_matter="plant_machinery"),
               val("v3", "Unit X-1", 300000, item_id="X-1", subject_matter="plant_machinery")]),
           brief("mechanical_electrical_breakdown", [("unit", "plant_machinery", None, "X-1")]))
ok(d32b.operative_value.vids == ["v3"], "I  identifier matching is boundary-safe: X-1 never matches X-12")
d_amt = run(sfsp([val("v1", "Building", 60000000, subject_matter="building"), val("v2", "Stock", 60000000, subject_matter="stock")]),
            brief("fire", [("finished goods", "finished_goods")]))
ok(d_amt.operative_value.vids == ["v2"] and rcode(d_amt, "v1") == "NOT_INSURED_SUBJECT",
   "I  two equal amounts: the subject decides (finished goods -> stock), never the figure")
# 31 — location ambiguity
LOCP = dict(locations=[{"loc_id": "L1", "kind": "warehouse", "address": "Warehouse 1 Plot 5"},
                       {"loc_id": "L2", "kind": "warehouse", "address": "Warehouse 2 Plot 9"}],
            relations=[rel("applies_to_location", "v1", "L1", ev=("location_list",)),
                       rel("applies_to_location", "v2", "L2", ev=("location_list",))])
LP = pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",))],
         [val("v1", "Stock at Warehouse 1", 30000000, subject_matter="stock"),
          val("v2", "Stock at Warehouse 2", 50000000, subject_matter="stock")], **LOCP)
d31 = run(LP, brief("fire", [("stock", "stock")]))
ok(d31.operative_value.status == "item_unresolved" and missing(d31, "insured location"),
   "I  #31 per-location values and no claim location -> unresolved, the location is the missing fact")
d31b = run(LP, full({"kind": "location", "role": "incident", "raw": "Warehouse 2, Plot 9, Industrial Estate", "source": src("claim_form")},
                    {"kind": "subject", "ref": "s", "description": "stock", "source": src("claim_form")},
                    {"kind": "cause", "text": "fire in the warehouse", "source": src("claim_form")},
                    {"kind": "date", "role": "occurrence", "raw": "01/06/2026", "source": src("claim_form")}))
ok(d31b.operative_value.vids == ["v2"], "I  ... the claim's own location resolves it (every address word matched)")
# 37 — insured interest not found
d37 = run(sfsp([val("v1", "Building", 10000000, subject_matter="building"), val("v2", "Stock", 5000000, subject_matter="stock")]),
          brief("fire", [("computer", "electronic_equipment", "computer_hardware")]))
ok(sd(d37, "S1").engaged == "false" and sd(d37, "S1").reason_code == "NOT_INSURED_SUBJECT" and d37.coverage_status == "not_granted"
   and d37.claim_admissibility == "prima_facie_not_admissible",
   "I  #37 the section insures building / stock only: the damaged computer is not an insured subject")
d37b = run(pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage")],
               [val("v1", "Building", 10000000, subject_matter="building"), val("v2", "Stock", 5000000, subject_matter="stock")]),
           brief("fire", [("computer", "electronic_equipment")]))
ok(d37b.operative_value.status == "not_determined" and d37b.subject_values[0].status == "not_found"
   and adm(d37b, "insured_subject") == "requires_confirmation" and missing(d37b, "electronic_equipment", "insured"),
   "I  #37 no scheduled value measures the subject and the section scope is unstated -> not found, never guessed")

# ═══ O — primary operative value ═════════════════════════════════════════════
print("\nO  primary operative value")
d2 = run(MB([val("v1", "Machinery Breakdown", 5000000)]), brief("mechanical_electrical_breakdown", [("motor", "plant_machinery")]))
ok(d2.operative_value.vids == ["v1"] and d2.subject_values[0].status == "section_matched"
   and d2.operative_value.derivation.confidence == "medium",
   "O  #2 the section value is selected when no narrower value exists (confidence medium, confirmable)")
SAME = [val("v1", "Building", 60000000, subject_matter="building"), val("v2", "Stock", 40000000, subject_matter="stock"),
        val("v3", "Total Sum Insured", 100000000), val("v4", "Limit any one location", 100000000, "sublimit", aggregation_basis="any_one_location"),
        val("v5", "Removal of debris", 100000000, "addon_limit"), val("v6", "Premium", 100000000, "premium_tax", sid=None),
        val("v7", "Excess", 100000000, "deductible", raw="Rs 10,00,00,000")]
d11 = run(sfsp(SAME, relations=[rel("component_of", "v1", "v3"), rel("component_of", "v2", "v3")]),
          brief("fire", [("stock", "stock")], values=[{"label": "Claim estimate", "amount": 100000000, "currency": cur(None),
                                                       "value_concept": "claim_value", "origin": {"source_type": "claim_document", "document_id": "est.pdf"}}]))
ok(d11.operative_value.vids == ["v2"] and role(d11, "v3") == "parent_limit" and role(d11, "v4") == "limit"
   and rcode(d11, "v5") == "ADDON_NOT_PRIMARY_SI" and rcode(d11, "v6") == "PREMIUM_NOT_SI" and rcode(d11, "v7") == "DEDUCTIBLE_NOT_SI",
   "O  #11 six nodes print 10 Cr: the 4 Cr stock value is operative; total parent, limit, add-on, premium, deductible each apart")
ok(role(d11, "v5") == "competitor" and addon(d11, "v5").state == "triggered_not_claimed",
   "O  #5 an add-on limit is never the primary SI (its own lifecycle instead)")
ok(role(d11, "v7") == "competitor" and d11.excess.vid == "v7", "O  #6 a deductible is never the SI (it is the excess)")
ok(rcode(d11, "v6") == "PREMIUM_NOT_SI", "O  #7 a premium is never the SI")
ok(d11.claim_value_ids and not any(r.vid.startswith("brief") for r in d11.derivation_roles),
   "O  #8 the claim estimate stays claim-side: listed as a claim value, never a derivation role")
# 40 — conflict between policy values
d40 = run(pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage")],
              [val("v1", "Stock", 50000000, subject_matter="stock"),
               val("v2", "Stock", 60000000, subject_matter="stock", doc="schedule_copy.pdf")],
              docs=[{"doc": DOC, "role": "schedule"}, {"doc": "schedule_copy.pdf", "role": "schedule"}]),
          brief("fire", [("stock", "stock")]))
ok(d40.operative_value.status == "conflict_unresolved" and set(d40.operative_value.vids) == {"v1", "v2"}
   and d40.claim_admissibility == "not_determined" and missing(d40, "which value measures"),
   "O  #40 two grounded values for one subject, no relation -> conflict_unresolved, both kept, nothing chosen")

# ═══ L — limits / sublimits / location / floater ════════════════════════════
print("\nL  limits / sublimits / floater")
FLOAT = pol("floater", [sec("S1", "Section I - Fire (floater)", "property_damage", sms=("stock",), cb=("floater",))],
            [val("v1", "Stock floater", 200000000, subject_matter="stock", coverage_basis="floater"),
             val("v2", "Limit any one location", 80000000, "sublimit", aggregation_basis="any_one_location")],
            relations=[rel("limits", "v2", "v1", ev=("scope_wording",)), rel("shares_floater_si", "G1", "v1", ev=("floater_wording",))],
            locations=[{"loc_id": "L1", "kind": "warehouse", "address": "Warehouse 1 Plot 5"},
                       {"loc_id": "L2", "kind": "warehouse", "address": "Warehouse 2 Plot 9"}],
            location_groups=[{"group_id": "G1", "members": ["L1", "L2"]}])
d3 = run(FLOAT, full({"kind": "location", "role": "incident", "raw": "Warehouse 2 Plot 9", "source": src("claim_form")},
                     {"kind": "subject", "ref": "s", "description": "stock", "source": src("claim_form")},
                     {"kind": "cause", "text": "flood at the warehouse", "source": src("claim_form")},
                     {"kind": "date", "role": "occurrence", "raw": "01/09/2026", "source": src("claim_form")}))
ok(d3.operative_value.vids == ["v1"] and len(FLOAT.values) == 2 and all(m.vids == ["v1"] for m in d3.subject_values),
   "L  #3 the shared floater value measures the stock; no per-location value is invented or allocated")
ok("shared floater" in d3.subject_values[0].why and "L2" in d3.subject_values[0].why
   and d3.subject_values[0].derivation.relation_ids,
   "L  #3 the floater mapping says 'shared', names the matched member location and cites the floater relation")
ok(sub(d3, "v2").state == "triggered" and sub(d3, "v2").limit_kind == "location" and sub(d3, "v2").relationship == "narrower_cap"
   and role(d3, "v2") == "limit",
   "L  #4 the location limit is a separate narrower cap on the operative value (triggered: loss at a location)")
dA = run(*RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_A_inland_transit.json"))))
ok(sub(dA, "v5").state == "triggered" and sub(dA, "v5").limit_kind == "conveyance" and sub(dA, "v6").state == "not_triggered"
   and sub(dA, "v6").reason_code == "LOCATION_NOT_TRIGGERED",
   "L  transit: the rail / road per-conveyance limit triggers; the location limit does not (the loss is in a conveyance)")
ok(sub(dC, "v6").state == "not_triggered" and sub(dC, "v6").reason_code == "STAGE_NOT_TRIGGERED"
   and sub(dC, "v5").state == "not_triggered", "L  erected works: neither transit nor location-clause limits apply")
dB = run(*RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_B_flood_site_storage.json"))))
ok(sub(dB, "v6").state == "potentially_applicable" and sub(dB, "v6").reason_code == "WORDING_AMBIGUOUS"
   and "wording" in sub(dB, "v6").trigger,
   "L  site storage: the location clause is only potentially applicable (wording-dependent, never definite)")
ok(all(s.amount == (FLOAT.value(s.vid).amount) for s in d3.sublimits) and sub(d3, "v2").currency.code == "INR",
   "L  a sublimit keeps its own amount and currency; nothing is recomputed")
dTPL = run(*RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_E_third_party.json"))))
ok(dTPL.operative_value.status == "none" and role(dTPL, "v7") == "limit" and role(dTPL, "v4") == "competitor",
   "L  a liability claim is measured by the liability limit; no insured value is operative")

# ═══ D — add-on lifecycle ════════════════════════════════════════════════════
print("\nD  add-on lifecycle")
ADD = sfsp([val("v1", "Stock", 50000000, subject_matter="stock"), val("v2", "Removal of debris", 5000000, "addon_limit"),
            val("v3", "Professional fees", 1000000, "addon_limit"), val("v4", "Air freight", 0, "addon_limit", state="declared_zero")])


def exp(head, incurred="unknown", claimed="unknown", supported=None):
    e = {"head": head, "incurred": incurred, "claimed": claimed}
    if supported:
        e["supported"] = supported
    return e


d35 = run(ADD, brief("fire", [("stock", "stock")], expenses=[exp("debris_removal", "true", "false")]))
ok(addon(d35, "v2").state == "triggered_not_claimed" and addon(d35, "v2").dims["incurred"] == "true"
   and addon(d35, "v2").dims["claimed"] == "false",
   "D  #35 incurred but not claimed stays not claimed (incurred never implies claimed)")
d36 = run(ADD, brief("fire", [("stock", "stock")], expenses=[exp("professional_fees", "unknown", "true")]))
ok(addon(d36, "v3").state == "claimed_pending_support" and addon(d36, "v3").dims["supported"] == "unknown"
   and addon(d36, "v3").reason_code == "NOT_SUPPORTED",
   "D  #36 claimed but unsupported -> claimed_pending_support (claimed never implies supported)")
d34 = run(ADD, brief("fire", [("stock", "stock")], expenses=[exp("dewatering", "true", "true"), exp("debris_removal", "true", "true", "false")]))
ok(finding(d34, "NOT_GRANTED") and addon(d34, "v2").state == "claimed_pending_support",
   "D  #34 an expense claimed with no extension in the policy is surfaced; an unsupported expense stays pending")
d34b = run(ADD, brief("fire", [("stock", "stock")], expenses=[exp("debris_removal", "true", "true", "true")]))
ok(addon(d34b, "v2").state == "applicable" and all(addon(d34b, "v2").dims[k] == "true" for k in ("granted", "triggered", "claimed", "supported")),
   "D  'applicable' only when granted, triggered, claimed AND supported")
ok(addon(d35, "v4").state == "not_granted", "D  an extension printed 0 is not granted")
d_nt = run(ADD, brief("theft_burglary", [("stock", "stock")]))
ok(addon(d_nt, "v2").state == "not_triggered", "D  no insured material damage (peril outside the section) -> the add-on is not triggered")
ok(addon(dC, "v8").state == "triggered_not_claimed" and addon(dC, "v8").dims["claimed"] == "unknown",
   "D  debris after a flood: granted and triggered, not claimed — and 'claimed' is never set without claim evidence")
with_md = D._Engine(ADD, brief("fire", [("stock", "stock")]))
ok(with_md.x.expenses == {}, "D  a policy grant never creates an expense fact")

# ═══ X — exclusions ══════════════════════════════════════════════════════════
print("\nX  exclusions")
WT = MB([MB_ITEMS[0]], provisions=[prov("x1", "Exclusion of wear and tear", "exclusion", "S1"),
                                   prov("x2", "Exclusion as per Memo 9", "exclusion", "S1", status="referenced_unavailable"),
                                   prov("x3", "Terrorism exclusion", "exclusion"),
                                   prov("x4", "Exclusion of the hovercraft clause", "exclusion")])
d19 = run(WT, full({"kind": "cause", "text": "motor breakdown due to worn bearings", "source": src("claim_form")},
                   {"kind": "subject", "ref": "m", "description": "motor", "source": src("claim_form")},
                   {"kind": "date", "role": "occurrence", "raw": "05/05/2026", "source": src("claim_form")}))
ok(excl(d19, "x1").engagement == "potential" and excl(d19, "x1").effect == "unknown_pending_facts"
   and d19.claim_admissibility == "requires_confirmation",
   "X  #19 a REPORTED cause mentioning wear -> potential engagement, effect pending facts (never 'excludes')")
d19b = run(WT, full({"kind": "cause", "text": "motor breakdown", "source": src("claim_form")},
                    {"kind": "cause", "level": "rca_conclusion", "text": "wear and tear of the bearing", "source": src("oem_report")},
                    {"kind": "subject", "ref": "m", "description": "motor", "source": src("claim_form")},
                    {"kind": "date", "role": "occurrence", "raw": "05/05/2026", "source": src("claim_form")}))
ok(excl(d19b, "x1").engagement == "direct" and excl(d19b, "x1").effect == "unknown_pending_facts"
   and d19b.coverage_status == "requires_confirmation" and missing(d19b, "full wording", "wear and tear"),
   "X  a CONFIRMED wear-and-tear cause engages the exclusion; with only its TITLE in the model the effect waits for the wording")
WTW = MB([MB_ITEMS[0]], provisions=[prov("x1", "Exclusion of wear and tear", "exclusion", "S1",
                                         wording="loss or damage caused by wear and tear, rust or gradual deterioration")])
d19w = run(WTW, full({"kind": "cause", "text": "motor breakdown", "source": src("claim_form")},
                     {"kind": "cause", "level": "rca_conclusion", "text": "wear and tear of the bearing", "source": src("oem_report")},
                     {"kind": "subject", "ref": "m", "description": "motor", "source": src("claim_form")},
                     {"kind": "date", "role": "occurrence", "raw": "05/05/2026", "source": src("claim_form")}))
ok(excl(d19w, "x1").engagement == "direct" and excl(d19w, "x1").effect == "excludes" and d19w.coverage_status == "excluded"
   and d19w.claim_admissibility == "prima_facie_not_admissible",
   "X  ... with the exclusion's WORDING in the model and a confirmed cause: direct engagement, excludes")
d19c = run(WT, brief("mechanical_electrical_breakdown", [("motor", "plant_machinery")], cause="pump seized"))
ok(excl(d19c, "x1").engagement == "insufficient_facts" and missing(d19c, "wear and tear") and d19c.claim_admissibility != "prima_facie_not_admissible",
   "X  breakdown with no cause shown -> insufficient facts + the missing fact; presence is not engagement")
ok(excl(d19, "x2").engagement == "insufficient_facts" and excl(d19, "x2").reason_code == "REFERENCE_UNRESOLVED"
   and missing(d19, "Memo 9", "wording") and WT.provisions[1].wording is None,
   "X  #20 exclusion wording referenced but absent: unresolved, listed missing, never filled from a catalogue")
ok(excl(d19, "x3").engagement == "not_triggered" and excl(d19, "x3").effect == "none",
   "X  an exclusion whose peril the claim does not name is not triggered")
ok(excl(d19, "x4").engagement == "insufficient_facts" and excl(d19, "x4").reason_code == "WORDING_NOT_CHARACTERISED"
   and excl(d19, "x4").derivation.confidence == "low",
   "X  an exclusion the taxonomy cannot characterise stays open (low confidence), never engaged")

# ═══ W — warranties / conditions ═════════════════════════════════════════════
print("\nW  warranties / conditions")
TARP = [prov("x9", "Tarpaulin warranty - goods to be covered with tarpaulin", "warranty", "S3")]


def transit_claim(extra):
    return full({"kind": "cause", "text": "truck overturned on the highway", "source": src("claim_form")},
                {"kind": "phase", "phase": "inland_transit", "raw": "in transit", "source": src("claim_form")},
                {"kind": "subject", "ref": "t", "description": "transformer", "source": src("claim_form")},
                {"kind": "date", "role": "occurrence", "raw": "10/03/2026", "source": src("claim_form")}, *extra)


d21 = run(mce(TARP), transit_claim([{"kind": "attribute", "attribute": "tarpaulin_condition", "raw": "covered with tarpaulin",
                                      "source": src("joint_inspection")}]))
ok(warr(d21, "x9").applicable == "true" and warr(d21, "x9").compliance == "verified" and adm(d21, "warranties_conditions") == "ok",
   "W  #21 warranty present, compliance OBSERVED (joint inspection) -> verified")
d22 = run(mce(TARP), transit_claim([{"kind": "attribute", "attribute": "tarpaulin_condition", "raw": "tarpaulin was torn",
                                      "source": src("survey_observation")}]))
ok(warr(d22, "x9").compliance == "unknown" and finding(d22, "NONCOMPLIANCE_CANDIDATE")
   and d22.claim_admissibility == "requires_confirmation",
   "W  #22 evidence of a torn tarpaulin is a non-compliance CANDIDATE; compliance stays unknown (breach never inferred)")
d22b = run(mce(TARP), transit_claim([]))
ok(warr(d22b, "x9").compliance == "unknown" and missing(d22b, "compliance", "tarpaulin"),
   "W  #22 no evidence -> compliance unknown, the missing fact named")
d22c = run(mce(TARP), transit_claim([{"kind": "attribute", "attribute": "tarpaulin_condition", "raw": "covered with tarpaulin",
                                       "source": src("insured_statement")}]))
ok(warr(d22c, "x9").compliance == "unknown" and finding(d22c, "CONFIRMATION_PENDING"),
   "W  the insured's own statement of compliance is not an observation: stays unknown")
ok(warr(dC, "x2").applicable == "false", "W  the storage warranty does not apply to erected works (stage outside its scope)")
ok(all(w.compliance != "breached" for _, _, d in ALL for w in d.warranties), "W  no fixture ever infers a breach")

# ═══ E — excess engine ═══════════════════════════════════════════════════════
print("\nE  excess engine")


def xs(raw, label="Excess", lt="percentage", **kw):
    return val("vx", label, None, "deductible", raw=raw, state="wording", lt=lt, **kw)


SI = val("v1", "Stock", 1000000, subject_matter="stock")
d23 = run(sfsp([SI, xs("Rs. 25,000 for each and every loss", lt="monetary")]), brief("fire", [("stock", "stock")]))
ok(d23.excess.status == "selected" and d23.excess.computation.result == "25000" and d23.excess.computation.result_currency == "INR",
   "E  #23 fixed excess: Rs 25,000 computed from its own printed marker")
d24 = run(sfsp([SI, xs("5% of the sum insured")]), brief("fire", [("stock", "stock")]))
ok(d24.excess.computation.result == "50000" and d24.excess.computation.base_vid == "v1",
   "E  #24 percentage of SI: computed on the uniquely grounded operative value")
d24b = run(sfsp([SI, xs("5% of claim amount")]), brief("fire", [("stock", "stock")]))
ok(d24b.excess.computation.status == "unresolved" and d24b.excess.computation.reason_code == "FORMULA_BASE_UNRESOLVED"
   and d24b.excess.computation.result is None,
   "E  #24 percentage of claim: the base is fixed at assessment -> FORMULA_BASE_UNRESOLVED, never a figure")
d25 = run(sfsp([val("v1", "Stock", 10000000, subject_matter="stock"),
                xs("5% of the sum insured subject to a minimum of Rs 50,000 and a maximum of Rs 2,00,000")]),
          brief("fire", [("stock", "stock")]))
ok(d25.excess.computation.result == "200000", "E  #25 min / max applied (5% of 1 Cr capped at the stated maximum)")
AOGP = sfsp([SI, val("v8", "For Testing period claims", 200000, "deductible", raw="Rs 2,00,000"),
             val("v9", "For Acts of God claims", None, "deductible", raw="10% of the sum insured subject to minimum of testing period excess",
                 state="wording", lt="percentage")],
            references=[{"text": "minimum of testing period excess", "from": "v9", "target_type": "value", "target_id": "v8",
                         "resolution_status": "resolved"}])
d26 = run(AOGP, brief("flood_inundation", [("stock", "stock")], stage="unknown"))
ok(d26.excess.vid == "v9" and d26.excess.reason_code == "SPECIFIC_PERIL_OVERRIDES" and d26.excess.computation.result == "200000"
   and d26.excess.computation.minimum_vid == "v8",
   "E  #26 referenced minimum resolved through the P4 reference (10% of 10 L < testing excess 2 L -> 2 L)")
d27 = run(sfsp([SI, xs("0.5% of consignment value subject to minimum Rs 25,000")]), brief("fire", [("stock", "stock")]))
ok(d27.excess.status == "selected" and d27.excess.computation.reason_code == "FORMULA_BASE_UNRESOLVED",
   "E  #27 unresolved base: the provision is selected, its figure is not computed")
d_none = run(sfsp([SI]), brief("fire", [("stock", "stock")]))
ok(d_none.excess.status == "none", "E  no excess provision -> status none (never invented)")
dG = run(*RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_G_excess_requires_confirmation.json"))))
ok(dG.excess.status == "requires_confirmation" and set(dG.excess.candidates) == {"v9", "v10"} and "testing" in dG.excess.missing_fact
   and missing(dG, "testing commencement"),
   "E  #18 testing phase unknown: storage/erection vs testing excess -> requires_confirmation, missing testing commencement")
dD = run(*RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_D_testing_failure.json"))))
ok(dD.excess.vid == "v10" and dD.excess.reason_code == "TRIGGER_MET" and any(r.ref == "v9" and r.reason_code == "MORE_SPECIFIC_GOVERNS"
                                                                             for r in dD.excess.rejected),
   "E  #17 testing claim: the testing-period excess (narrower stage scope) governs; the general one is rejected with its reason")
ok(dB.excess.vid == "v11" and dB.excess.reason_code == "SPECIFIC_PERIL_OVERRIDES" and "v10" not in dB.excess.candidates,
   "E  #16 storage flood: the Acts-of-God excess overrides; the testing excess is not a candidate (stage known)")
ok(dA.excess.vid == "v12" and not {"v9", "v10", "v11"} & set(dA.excess.candidates),
   "E  #15 transit: the cargo excess of the transit section; site excesses never considered")
d_amb = run(sfsp([SI, xs("Rs 10,000", label="Excess A", lt="monetary"), val("vy", "Excess B", None, "deductible", raw="Rs 20,000",
                                                                              state="wording")]),
            brief("fire", [("stock", "stock")]))
ok(d_amb.excess.status == "requires_confirmation" and set(d_amb.excess.candidates) == {"vx", "vy"},
   "E  two equally general excess provisions -> requires_confirmation (never the numerically convenient one)")

# ═══ C — multi-currency, co-insurance ═══════════════════════════════════════
print("\nC  currency / co-insurance")
USD_SI = val("v1", "Imported plant", 1000000, subject_matter="stock", code="USD")
d28 = run(sfsp([USD_SI, xs("1% of the sum insured subject to minimum Rs 25,000")]),
          brief("fire", [("stock", "stock")], values=[{"label": "Estimate", "amount": 5000000, "currency": cur("INR"),
                                                       "value_concept": "claim_value", "origin": {"source_type": "claim_document", "document_id": "est.pdf"}}]))
ok(d28.excess.computation.status == "unresolved" and d28.excess.computation.reason_code == "CURRENCY_NOT_CONVERTED"
   and finding(d28, "CURRENCY_NOT_CONVERTED"),
   "C  #28 USD sum insured, INR minimum and INR claim: no arithmetic across currencies without a stated rate")
USD_RATED = dict(USD_SI, exchange_rate={"rate": 83.25, "from_code": "USD", "to_code": "INR",
                                        "evidence": {"document_id": DOC, "page": 1, "quote": "1 USD = 83.25 INR"}})
d29 = run(sfsp([USD_RATED, xs("1% of the sum insured subject to minimum Rs 25,000")]), brief("fire", [("stock", "stock")]))
ok(d29.excess.computation.result == "832500" and d29.excess.computation.result_currency == "INR"
   and any("stated rate" in m for m in d29.excess.computation.derivation.missing),
   "C  #29 a rate the policy STATES converts (1% of USD 10 L at 83.25 = Rs 8,32,500), and the conversion is recorded")
d_unk = run(sfsp([val("v1", "Stock", 1000000, subject_matter="stock", code=None), xs("5% of the sum insured")]),
            brief("fire", [("stock", "stock")]))
ok(d_unk.excess.computation.result is None and d_unk.excess.computation.status == "unresolved",
   "C  an unknown-currency sum insured is never given a currency to compute with")
d30 = run(sfsp([val("v1", "Stock", 100000000, subject_matter="stock")],
               core={"co_insurance": {"risk_basis": "100%", "shares": [{"insurer": "Insurer A", "share_pct": 50, "role": "leader"},
                                                                       {"insurer": "Insurer B", "share_pct": 50}]}}),
          brief("fire", [("stock", "stock")]))
ok(d30.participation and d30.participation.risk_basis == "100%" and d30.participation.reason_code == "SHARE_NOT_SI"
   and len(d30.participation.shares) == 2 and d30.operative_value.vids == ["v1"],
   "C  #30 co-insurance: the 100% value stays operative; the shares are exposed separately")

# ═══ N — endorsement state ═══════════════════════════════════════════════════
print("\nN  endorsement state")


def endorsed(strength="strong", frm="2026-06-01", to="2026-12-31", **kw):
    r = {"type": "modifies", "source": "v2", "target": "v1", "strength": strength, "evidence": ["modifying_wording", "same_section"]}
    if strength == "strong":
        r.update(effective={"from": frm, "to": to}, scope_match="confirmed",
                 wording_support="the sum insured on stock under Section I is revised to")
    else:
        r.update(scope_match="unproven", evidence=["same_policy_number", "later_document_date"])
    return pol("industrial_all_risks", [sec("S1", "Section I - Material Damage", "property_damage", sms=("stock",))],
               [val("v1", "Stock", 200000000, subject_matter="stock"),
                val("v2", "Stock (revised)", 250000000, subject_matter="stock", src="endorsement", doc="endorsement.pdf")],
               relations=[r], docs=[{"doc": DOC, "role": "schedule"}, {"doc": "endorsement.pdf", "role": "endorsement"}], **kw)


d9 = run(endorsed(), brief("fire", [("stock", "stock")], loss="2026-08-01"))
ok(d9.operative_value.vids == ["v2"] and rcode(d9, "v1") == "MODIFIED_BY_EFFECT",
   "N  #9 a strong (P4-proven) effect in force on the loss date: the revised value is operative")
d10 = run(endorsed("unresolved"), brief("fire", [("stock", "stock")], loss="2026-08-01"))
ok(d10.operative_value.status == "conflict_unresolved" and missing(d10, "later document", "modifies"),
   "N  #10 same number + later document, effect unproven -> conflict_unresolved (never latest-wins)")
d38 = run(endorsed(frm="2026-10-01"), brief("fire", [("stock", "stock")], loss="2026-08-01"))
ok(d38.operative_value.vids == ["v1"] and rcode(d38, "v2") == "EFFECT_NOT_YET_EFFECTIVE",
   "N  #38 an endorsement effective AFTER the loss: the original value stays operative")
d38b = run(endorsed(frm="2026-01-01", to="2026-05-31"), brief("fire", [("stock", "stock")], loss="2026-08-01"))
ok(d38b.operative_value.vids == ["v1"] and rcode(d38b, "v2") == "EFFECT_EXPIRED", "N  an expired effect never governs")
d39 = run(endorsed(), brief("fire", [("stock", "stock")], loss=None))
ok(d39.operative_value.status == "requires_confirmation" and d39.operative_value.reason_code == "LOSS_DATE_MISSING"
   and adm(d39, "loss_date") == "requires_confirmation" and missing(d39, "date of loss"),
   "N  #39 loss date missing: an effect's force cannot be judged -> requires_confirmation, the date named")
st = endorsed()
st_d = st.to_dict()
st_d["relations"][0]["rid"] = "R9"
st_d["state"]["effects"] = [{"relation_id": "R9", "state": "unresolved", "reason_code": "EFFECT_UNPROVEN"}]
d_es = run(M.PolicyModel.from_dict(st_d), brief("fire", [("stock", "stock")], loss="2026-08-01"))
ok(d_es.operative_value.status == "conflict_unresolved",
   "N  the P4 effect state governs: an effect P4 left unresolved stays unresolved in P6")

UNLINKED = pol("industrial_all_risks", [sec("S1", "Section I - Material Damage", "property_damage", sms=("stock",))],
               [val("v1", "Stock", 200000000, subject_matter="stock"),
                val("v2", "Applicable sum insured", 150000000, src="endorsement", doc="endorsement.pdf")],
               docs=[{"doc": DOC, "role": "schedule"}, {"doc": "endorsement.pdf", "role": "endorsement"}])
d_ul = run(UNLINKED, brief("fire", [("stock", "stock")], loss="2026-08-01"))
ok(d_ul.operative_value.status == "conflict_unresolved" and set(d_ul.operative_value.vids) == {"v1", "v2"}
   and finding(d_ul, "SI_CONFLICT"),
   "N  an amending document's sum insured with no stated scope and no relation competes: the base never wins silently either")

# ═══ F — conflicts, requires-confirmation, confidence, period ════════════════
print("\nF  conflicts / confirmation / confidence / period")
d33 = run(sfsp([SI]), brief({"value": "unexplained damage", "recognition": "unknown"}, [("stock", "stock")]))
ok(sd(d33, "S1").engaged == "unknown" and d33.coverage_status == "requires_confirmation"
   and d33.operative_value.status == "requires_confirmation" and missing(d33, "cause of loss"),
   "F  #33 unknown peril under a named-peril section: nothing definite; the value stays a candidate; cause named missing")
d_exp = run(sfsp([SI], period=("2025-01-01", "2025-12-31"), status="after_expiry"), brief("fire", [("stock", "stock")]))
ok(d_exp.operative_value.status == "requires_confirmation" and d_exp.operative_value.reason_code == "OPERATIVE_POLICY_UNCONFIRMED"
   and d_exp.coverage_status == "requires_confirmation" and missing(d_exp, "policy in force"),
   "F  the supplied policy expired before the loss: operative policy unconfirmed (never assumed renewed)")
d_brk = run(sfsp([SI], breaks=[("2026-06-01", "2026-06-30")], status="in_break"), brief("fire", [("stock", "stock")], loss="2026-06-15"))
d_brk2 = run(sfsp([SI], breaks=[("2026-06-01", "2026-06-30")], status="in_period"), brief("fire", [("stock", "stock")], loss="2026-06-15"))
ok(adm(d_brk2, "policy_period") == "requires_confirmation" and finding(d_brk2, "FACT_CONFLICT"),
   "F  a stated policy position that the loss date contradicts is a FACT_CONFLICT, never silently resolved")
ok(d_brk.coverage_status == "not_granted" and d_brk.claim_admissibility == "prima_facie_not_admissible"
   and adm(d_brk, "policy_period") == "fails",
   "F  a loss inside a printed break period is not covered (policy period input fails)")
d_nost = run(sfsp([SI], period=None), brief("fire", [("stock", "stock")]))
ok(adm(d_nost, "policy_period") == "not_supplied" and d_nost.confidence != "high",
   "F  no policy state supplied: the period input says 'not_supplied' (never 'ok') and confidence is capped")
ok(dC.confidence == "high" and d40.confidence == "low" and d32.confidence == "low",
   "F  confidence gate: resolved on grounded dependencies is high; conflicts / unresolved items are low")
ok(all(not (x.derivation and x.derivation.status == "resolved" and x.derivation.confidence in ("low", "unknown"))
       for _, _, d in ALL for x in d.sublimits + d.addons + d.exclusions + d.warranties + d.section_decisions + d.derivation_roles),
   "F  no conclusion is 'resolved' at low / unknown confidence (model-enforced)")
ok(d33.coverage_status != "covered" and d33.claim_admissibility != "prima_facie_admissible",
   "F  a covered peril is never inferred from an unknown cause")
ok(dB.coverage_status == "covered" and dB.claim_admissibility == "requires_confirmation",
   "F  coverage status != admissibility: a covered flood with an open storage warranty is not yet admissible")

# ═══ M — must_not_infer ══════════════════════════════════════════════════════
print("\nM  must_not_infer")
ok(role(d11, "v4") == "limit" and role(d11, "v3") == "parent_limit" and d11.operative_value.vids == ["v2"],
   "M  amount equality cannot prove an SI relation (the 10 Cr limit / total / premium stay apart)")
ok(d11.operative_value.vids == ["v2"] and all(v in {x.vid for x in sfsp(SAME).values} for v in d11.operative_value.vids),
   "M  a claim value cannot become the policy SI")
ok(d10.operative_value.status == "conflict_unresolved", "M  the latest endorsement cannot win by date / order alone")
d_uloc = run(pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",))],
                 [val("v1", "Stock", 40000000, subject_matter="stock"),
                  val("v2", "Limit any one location", 10000000, "sublimit", sid=None, aggregation_basis="any_one_location")]),
             brief("fire", [("stock", "stock")]))
ok(sub(d_uloc, "v2").state != "triggered", "M  an unknown / untied location cannot trigger a location limit")
ok(dG.excess.status != "selected" and dC.addons and addon(RP.replay(os.path.join(PG.GOLDEN_DIR, "cases", "AKG_MB_26-27_03986.json"))
                                                         ["derivation"], "v12").state == "not_triggered",
   "M  an unknown phase cannot trigger a testing provision or an off-site storage extension")
ok(excl(d19, "x2").engagement != "direct" and WT.provisions[1].wording is None,
   "M  missing wording cannot be replaced from a catalogue")
ok(sd(d13, "S1").engaged == "false" and d13.operative_value.vids == ["v2"],
   "M  physical damage cannot imply an MD claim when the insured claims BI only")
ok(addon(dC, "v8").dims["incurred"] == "unknown", "M  a policy grant cannot imply the expense was incurred")
ok(addon(d35, "v2").dims["claimed"] == "false" and addon(d35, "v2").state != "claimed_pending_support",
   "M  an incurred expense cannot imply it is claimed")
ok(addon(d36, "v3").state != "applicable", "M  a claimed expense cannot imply it is supported")
ok(excl(d19, "x3").engagement == "not_triggered" and excl(d19, "x4").engagement != "direct",
   "M  exclusion presence cannot imply engagement")
ok(warr(d22, "x9").compliance != "breached", "M  warranty presence (or a torn tarpaulin) cannot imply breach")
ok(d30.operative_value.vids == ["v1"] and d30.participation.reason_code == "SHARE_NOT_SI",
   "M  an insurer's share cannot reduce the 100% risk SI")
ok(d_amt.operative_value.vids == ["v2"], "M  the same number in several nodes cannot select by value")

# ═══ K — closure-audit regressions (each a defect the P6 audit found and fixed) ═
print("\nK  closure-audit regressions")
IARX = pol("industrial_all_risks", [sec("S1", "Section I - Material Damage", "property_damage", sms=("stock",))],
           [val("v1", "Stock", 40000000, subject_matter="stock"),
            val("v2", "Earthquake cover", None, "cover_indicator", state="no", lt="wording", code=None, raw="No")],
           [prov("x1", "General exclusion", "exclusion", "S1", wording="The insurers shall not be liable for loss by theft")])
dk1 = run(IARX, brief("theft_burglary", [("stock", "stock")]))
ok(excl(dk1, "x1").engagement == "direct" and excl(dk1, "x1").effect == "excludes",
   "K  exclusion wording phrased negatively ('shall not be liable for ... theft') is still read (policy text is never negation-filtered)")
dk2 = run(IARX, brief("earthquake", [("stock", "stock")]))
ok(sd(dk2, "S1").engaged == "false" and sd(dk2, "S1").reason_code == "NOT_GRANTED" and dk2.coverage_status == "not_granted",
   "K  a cover indicator printed NO denies its peril group")
dk3 = run(MB([MB_ITEMS[0], val("v2", "Item 1", 400000, item_id="1", subject_matter="plant_machinery"),
              val("v3", "Item 2", 450000, item_id="2", subject_matter="plant_machinery")]),
          brief("mechanical_electrical_breakdown", [("1 motor burnt", "plant_machinery")]))
ok(dk3.operative_value.status == "item_unresolved",
   "K  a schedule item number '1' is never 'found' in free text ('1 motor burnt'): only real identifiers are searched")
AMB = full({"kind": "date", "role": "occurrence", "raw": "05/08/2026", "source": src("claim_form")},
           {"kind": "subject", "ref": "s", "description": "stock", "source": src("claim_form")},
           {"kind": "cause", "text": "fire in the store", "source": src("claim_form")})
dk4 = run(endorsed(frm="2026-01-01", to="2026-12-31"), AMB)
ok(dk4.operative_value.vids == ["v2"] and adm(dk4, "loss_date") == "requires_confirmation",
   "K  an ambiguous loss date whose every reading falls in the effect window still decides the effect")
dk5 = run(endorsed(frm="2026-06-01", to="2026-12-31"), AMB)
ok(dk5.operative_value.status == "requires_confirmation" and dk5.operative_value.reason_code == "DATE_PARSE_AMBIGUOUS"
   and next(a for a in dk5.admissibility_inputs if a.check == "loss_date").reason_code == "DATE_PARSE_AMBIGUOUS",
   "K  readings on both sides of the effective date -> requires_confirmation (DATE_PARSE_AMBIGUOUS, not 'missing')")
IARC = pol("industrial_all_risks", IAR.to_dict()["sections"], IAR.to_dict()["values"],
           [prov("x1", "Consequential loss exclusion", "exclusion", "S1")])
dk6 = run(IARC, MDBI)
ok(excl(dk6, "x1").effect == "restricts" and sd(dk6, "S1").coverage == "covered" and dk6.coverage_status == "covered",
   "K  a consequential-loss exclusion restricts the MD section when BI is claimed; MD cover is not demoted")
TWO = sfsp([val("v1", "Stock", 40000000, subject_matter="stock"), val("v2", "Unit A-11", 300000, item_id="A-11", subject_matter="plant_machinery"),
            val("v3", "Unit A-12", 300000, item_id="A-12", subject_matter="plant_machinery")], sms=())
dk7 = run(TWO, brief("fire", [("stock", "stock"), ("unit", "plant_machinery", None, "A-1")]))
ok(dk7.operative_value.status == "item_unresolved" and role(dk7, "v1") == "operative_primary"
   and role(dk7, "v2") == "operative_primary_candidate",
   "K  one subject resolved + one unresolved: the resolved subject's value keeps its operative role")
UNK = pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",))],
          [val("v1", "Stock", 40000000, subject_matter="stock"), val("v2", "Limit per event", 5000000, "sublimit", aggregation_basis="any_one_event")])
dk8 = run(UNK, brief({"value": "unexplained damage", "recognition": "unknown"}, [("stock", "stock")]))
ok(sub(dk8, "v2").state == "not_determined", "K  a limit of a section whose response is open is not_determined (never 'not triggered')")
ok(next(r for r in d1.derivation_roles if r.vid == "v1").derivation.confidence == "medium"
   and next(r for r in d11.derivation_roles if r.vid == "v3").derivation.confidence == "high",
   "K  parent confidence follows its evidence: inferred (same section + total label) medium, strong relation high")
dk9 = run(sfsp([SI]), M.ClaimModel.from_dict({"loss_date": "2026-06-15", "reported_cause": "fire", "normalized_peril": "fire"}))
ok(sd(dk9, "S1").engaged == "unknown" and dk9.claim_admissibility != "prima_facie_not_admissible" and missing(dk9, "damaged property"),
   "K  a claim that does not say what was damaged is never 'different interest / not admissible' — the fact is missing")
dk10 = run(M.PolicyModel.from_dict({"program_family": "standard_fire_special_perils", "recognition_level": "known_family",
                                    "documents": [{"doc": DOC, "role": "schedule"}], "sections": [],
                                    "values": [val("v1", "Stock", 1000000, sid=None, subject_matter="stock")]}),
           brief("fire", [("stock", "stock")]))
ok(dk10.operative_value.status == "not_determined" and dk10.coverage_status == "not_determined",
   "K  a policy model with no sections is not evaluated as 'not insured'")
MIX = pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",))],
          [val("v1", "Stock", 40000000, subject_matter="stock"),
           val("v2", "Breakdown cover", None, "cover_indicator", state="no", lt="wording", code=None, raw="No")])
dk11 = run(MIX, full({"kind": "cause", "text": "fire due to short circuit", "source": src("claim_form")},
                     {"kind": "subject", "ref": "s", "description": "stock", "source": src("claim_form")},
                     {"kind": "date", "role": "occurrence", "raw": "01/06/2026", "source": src("claim_form")}))
ok(sd(dk11, "S1").engaged == "true" and dk11.coverage_status == "requires_confirmation" and missing(dk11, "which peril governs"),
   "K  one of several candidate perils denied by an indicator: the section stays engaged, coverage requires confirmation")
MULTI = MB([MB_ITEMS[0]], provisions=[prov("x1", "General exclusions", "exclusion", "S1",
                                           wording="wear and tear, or faulty design, material or workmanship")])
dk12 = run(MULTI, full({"kind": "cause", "text": "motor breakdown", "source": src("claim_form")},
                       {"kind": "cause", "level": "rca_conclusion", "text": "manufacturing defect in the rotor", "source": src("oem_report")},
                       {"kind": "subject", "ref": "m", "description": "motor", "source": src("claim_form")},
                       {"kind": "date", "role": "occurrence", "raw": "05/05/2026", "source": src("claim_form")}))
ok(excl(dk12, "x1").engagement == "direct" and excl(dk12, "x1").effect == "excludes" and not missing(dk12, "wear and tear"),
   "K  every concept an exclusion names is judged: faulty design (confirmed) governs; the losing concept adds no noise")
PKX = pol("office_shop_business_package", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",)),
                             sec("S2", "Section II - Burglary", "burglary_housebreaking", sms=("stock",))],
          [val("v1", "Stock (fire)", 40000000, sid="S1", subject_matter="stock"),
           val("v2", "Stock (burglary)", 40000000, sid="S2", subject_matter="stock"),
           val("v3", "Fire section excess", 5000, "deductible", sid="S1"),
           val("v4", "Burglary section excess", 10000, "deductible", sid="S2")])
dk13 = run(PKX, brief("theft_burglary", [("stock", "stock")]))
_rej = {r.ref: r for r in dk13.excess.rejected}
ok(dk13.excess.status == "selected" and dk13.excess.vid == "v4" and "v3" in _rej
   and _rej["v3"].reason_code != "TRIGGER_MET" and "not engaged" in (_rej["v3"].why or ""),
   "K  the excess of a section the loss does not engage is named as rejected with its reason (negative reasoning)")
ok(sd(d21, "S3").engaged == "true" and sub(d21, "v5").state == "triggered" and d21.excess.vid == "v12"
   and d21.operative_value.vids == ["v4"],
   "K  #15 transit through a FULL P5 claim model (phase + cause + vehicle wording): transit section, conveyance limit, cargo excess")
_trailless = []
for _p, _c, _d in ALL:
    recs = list(_d.derivation_roles) + list(_d.sublimits) + list(_d.addons) + list(_d.exclusions) + list(_d.warranties) \
        + list(_d.section_decisions) + list(_d.subject_values) + [_d.operative_value] + [e for e in [_d.excess] + list(_d.excesses) if e]
    for r in recs:
        dv = r.derivation
        if dv is None or not dv.method or not dv.inputs or not dv.confidence or not dv.status or not dv.reason_codes:
            _trailless.append((type(r).__name__, getattr(r, "vid", None) or getattr(r, "pid", None) or getattr(r, "sid", None)))
ok(not _trailless, "K  every derived conclusion carries method, inputs, status, confidence and reason codes %s" % _trailless[:5])

# ═══ G — golden replay ═══════════════════════════════════════════════════════
print("\nG  golden replay (tools/policy_replay.py)")
_files = RP.golden_files()
_hash = {f: hashlib.sha256(io.open(f, "rb").read()).hexdigest() for f in glob.glob(os.path.join(PG.GOLDEN_DIR, "**", "*.json"), recursive=True)}
RES = [RP.replay(f) for f in _files]
normative = [r for r in RES if r["normative"]]
for r in normative:
    ok(r["result"] == "PASS", "G  normative %-44s %s" % (r["id"], "PASS" if r["result"] == "PASS" else
                                                        (r["mismatches"] + r["must_not_infer_failed"] + r["must_not_infer_unchecked"]
                                                         + r["uncertainty_failed"])[:3]))
ok(len(normative) == 17 and all(not r["must_not_infer_unchecked"] for r in normative),
   "G  17 normative goldens, every must_not_infer statement machine-checked (none UNCHECKED)")
adv = [r for r in RES if not r["normative"]]
ok(len(adv) == 7 and all(r["review_status"] == "draft" for r in adv), "G  7 real goldens replayed as DRAFT / advisory, never normative")
for r in adv:
    print("        advisory %-24s %s" % (r["id"], "agrees" if r["result"] == "PASS" else "; ".join(
        (r["mismatches"] + r["must_not_infer_failed"])[:3])))
ok(all(not r["banned_primary"] and not r["must_extract_missing"] and not r["check_links"] for r in RES),
   "G  no golden's banned label is ever operative primary; every must_extract present; links clean")
ok(_hash == {f: hashlib.sha256(io.open(f, "rb").read()).hexdigest() for f in _hash}, "G  the replay never modifies a golden")

# ═══ R — 03986 regression ════════════════════════════════════════════════════
print("\nR  03986 regression (the committed golden; no case literal in the engine)")
R86 = next(r for r in RES if r["id"].endswith("03986"))
d86 = R86["derivation"]
P86 = RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "cases", "AKG_MB_26-27_03986.json")))[0]
lab = lambda vid: P86.value(vid).label  # noqa: E731
ok(all(role(d86, v) == "component" for v in ("v1", "v2", "v3")), "R  CEV components stay structurally related (component roles)")
ok(d86.operative_value.status == "conflict_unresolved" and set(d86.operative_value.vids) == {"v4", "v5"},
   "R  the extension SI does NOT replace the CEV: conflict_unresolved, both kept")
ok(sub(d86, "v6").state == "not_triggered" and sub(d86, "v7").state == "not_triggered" and role(d86, "v6") == "limit",
   "R  rail / road and air / sea transit limits never primary and not triggered for a site flood")
ok(role(d86, "v9") == "competitor" and rcode(d86, "v9") == "LIABILITY_NOT_MD", "R  TPL never primary")
ok(all(role(d86, v) == "competitor" and rcode(d86, v) == "ADDON_NOT_PRIMARY_SI" for v in ("v10", "v11", "v12")),
   "R  debris / professional fees / off-site storage remain separate add-on nodes")
ok(sub(d86, "v8").state == "potentially_applicable", "R  the Location Clause is only potentially applicable (wording-dependent)")
ok(missing(d86, "Memo 6", "wording") and d86.excess.vid == "v17", "R  Memo 6 stays missing; the AOG excess governs the flood")
ok(addon(d86, "v14").state == "claimed_pending_support", "R  the price-rise element is claimed, pending support")
_eng_src = io.open(os.path.join(_ROOT, "backend", "policy_engine", "derive.py"), encoding="utf-8").read()
ok(not re.search(r"03986|Rukura|sluice|AKG", _eng_src + _raw_tx), "R  none of it is encoded by case (no case literal)")
_local = os.path.isdir(os.path.join(_ROOT, "storage", "doc_repo"))
print("  %s  stored 03986 replay: %s" % ("SKIP" if not _local else "NOTE",
                                         "storage/ absent in this checkout (local-only data) — the committed golden above is the "
                                         "regression; nothing pretends a local replay happened" if not _local else
                                         "storage/ present; replaying the stored v1 extraction needs the v1 -> model converter (P7)"))

# ═══ J — serialisation, links, determinism, inputs ══════════════════════════
print("\nJ  model / serialisation / determinism")
ok(all(M.Derivation.from_dict(json.loads(json.dumps(d.to_dict()))).to_dict() == d.to_dict() for _, _, d in ALL),
   "J  every fixture derivation round-trips through JSON (%d)" % len(ALL))
ok(all(not M.check_links(p, d) for p, _, d in ALL), "J  check_links clean on every fixture")
ok(all(len({r.vid for r in d.derivation_roles}) == len(d.derivation_roles) for _, _, d in ALL), "J  one role per value")
_nev = set(O.values("never_operative_primary"))
ok(all(p.value(r.vid).value_concept not in _nev for p, _, d in ALL for r in d.derivation_roles if r.role.startswith("operative_primary")),
   "J  no never_operative_primary concept ever takes an operative role")
_det = os.path.join(_ROOT, "tools", "policy_replay.py")
_outs = set()
for seed in ("1", "7"):
    env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONPATH=_ROOT)
    code = ("import sys,json,hashlib;sys.path.insert(0,%r);import policy_replay as R,policy_golden as PG;"
            "from backend.policy_engine import derive as D;h=hashlib.sha256()\n"
            "for f in R.golden_files():\n p,c=R.inputs(PG.load_golden(f));h.update(json.dumps(D.derive(p,c).to_dict(),sort_keys=True).encode())\n"
            "print(h.hexdigest())" % _TOOLS)
    _outs.add(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env).stdout.strip())
ok(len(_outs) == 1 and "" not in _outs, "J  deterministic: identical derivations under different hash seeds")
try:
    D.derive({"values": []}, brief("fire", [("stock", "stock")]))
    ok(False, "J  a non-model input is refused")
except D.DerivationInputError:
    ok(True, "J  a non-model input is refused")

# ═══ Z — no literal / offline / unwired ══════════════════════════════════════
print("\nZ  no case / family literal, offline, unwired")
_tree = ast.parse(_eng_src)
_consts = {n.value for n in ast.walk(_tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
_control_ok = set(O.values("section_interest")) | set(O.values("claim_location_role")) | set(O.values("claim_attribute_kind")) \
    | set(O.values("value_concept")) | {"unknown"}
_domain = set()
for k in ("program_family", "section_family", "normalized_peril", "risk_stage", "subject_matter", "property_category",
          "expense_head", "valuation_basis", "coverage_basis"):
    _domain |= set(O.values(k))
_hard = sorted(c for c in _consts if c in _domain and c not in _control_ok)
ok(not _hard, "Z  derive.py holds no family / peril / stage / subject / category literal — they live in the taxonomy %s" % _hard)
ok(not re.search(r"AKG|/26-27/|\b0\d{4}\b|\d{7,}|New India|Bajaj|IFFCO|SBI General", _eng_src),
   "Z  no case / insurer literal in derive.py")
ok(not re.search(r"(program_family|insurer|policy_no|case)\s*==\s*['\"]", _eng_src), "Z  no family- / insurer- / case-specific branch")
_imp = {(n.module or "") for n in ast.walk(_tree) if isinstance(n, ast.ImportFrom)} | \
       {a.name for n in ast.walk(_tree) if isinstance(n, ast.Import) for a in n.names}
ok(all(m.startswith("backend.policy_engine") or m in ("__future__", "io", "json", "os", "re", "dataclasses", "functools", "typing")
       for m in _imp), "Z  derive.py imports no provider / pipeline / network module %s" % sorted(_imp))
ok(list(__import__("inspect").signature(CL.build_claim_model).parameters) == ["statements"],
   "Z  P5 still takes no policy input (the claim model stays policy-independent)")
from backend.policy_engine import engine_version  # noqa: E402
_old = os.environ.pop("POLICY_ENGINE", None)
ok(engine_version() == "v1", "Z  POLICY_ENGINE still defaults to v1")
if _old is not None:
    os.environ["POLICY_ENGINE"] = _old
_wired = [p for p in glob.glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True)
          if os.sep + "policy_engine" + os.sep not in p and "policy_engine" in io.open(p, encoding="utf-8", errors="ignore").read()]
_wired += [p for p in glob.glob(os.path.join(_ROOT, "frontend", "**", "*.py"), recursive=True)
           if "policy_engine" in io.open(p, encoding="utf-8", errors="ignore").read()]
ok(not _wired, "Z  nothing in the pipeline / frontend imports the engine (v2 unwired) %s" % _wired)
ok(not any(m.startswith(("backend.rag", "backend.ocr", "backend.api")) for m in sys.modules),
   "Z  no pipeline / OCR / API module was loaded by the derivation")
ok("router" not in _eng_src and "requests" not in _imp and "openai" not in _eng_src.lower(),
   "Z  no provider path in P6 (deterministic only)")

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
