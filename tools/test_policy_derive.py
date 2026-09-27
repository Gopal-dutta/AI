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
  K / Q  closure-audit regressions (A1 - A36)
  P  P6 normalisation: C10 'mixed' (combine lattice, events, interests) and A37 - A43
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
import tempfile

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


def _raises(fn):
    try:
        fn()
    except Exception:  # noqa: BLE001
        return True
    return False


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


def bare(pt):
    """A policy truth WITHOUT its grounded wording — insuring clauses dropped, provision wording and stated
    scopes removed: what the catalogue alone can say about it (the A25 / A26 fixtures). The normative
    goldens carry that evidence since the P6 normalisation; these variants keep the no-evidence behaviour tested."""
    d = copy.deepcopy(pt)
    d["provisions"] = [{k: v for k, v in x.items() if k not in ("wording", "scopes")} for x in d.get("provisions", [])
                       if x["provision_type"] not in D._tx("insuring_provision_types")]
    return d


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
dS1 = run(M.PolicyModel.from_dict(bare(PKG["policy_truth"])), RP.inputs(PKG)[1])
ok(secs(dS1) == [] and sd(dS1, "S1").engaged == "false" and sd(dS1, "S1").reason_code == "SECTION_NOT_INSURED",
   "S  a printed heading with a NIL sum insured is not cover")
ok(sd(dS1, "S2").engaged == "unknown" and role(dS1, "v2") == "operative_primary_candidate"
   and dS1.coverage_status == "requires_confirmation" and missing(dS1, "insuring wording", "burglary"),
   "S  the burglary FAMILY's non-response to fire is a candidate only: the section stays open, its wording named (A26)")
_pk = bare(PKG["policy_truth"])
_pk["sections"][1]["scopes"] = {"peril_scope": ["theft_burglary"]}
dS1b = run(M.PolicyModel.from_dict(_pk), RP.inputs(PKG)[1])
ok(sd(dS1b, "S2").engaged == "false" and rcode(dS1b, "v2") == "PERIL_NOT_TRIGGERED" and dS1b.coverage_status == "not_granted",
   "S  ... with the burglary section's peril scope STATED by the policy, fire is definitively outside it")
dS1c = run(*RP.inputs(PKG))
ok(sd(dS1c, "S2").engaged == "false" and rcode(dS1c, "v2") == "PERIL_NOT_TRIGGERED" and dS1c.coverage_status == "not_granted"
   and "x1" in sd(dS1c, "S2").derivation.policy_ids,
   "S  the golden itself: its Section II insuring clause STATES the burglary peril scope — fire outside it, from that clause")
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
GF = PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_F_alop_only.json"))
_fc = {k: v for k, v in copy.deepcopy(GF["claim_truth"]).items() if k != "interests"}   # the claim WITHOUT its MD fact
dF = run(RP.inputs(GF)[0], M.ClaimModel.from_dict(_fc))
ok(sd(dF, "S4").engaged == "unknown" and dF.coverage_status == "requires_confirmation" and missing(dF, "material damage"),
   "S  ALOP / BI responds only to interruption caused by insured material damage — which this claim neither states nor denies: open (A25)")
dFg = run(*RP.inputs(GF))
ok(sd(dFg, "S4").engaged == "false" and sd(dFg, "S4").reason_code == "TRIGGER_NOT_MET" and dFg.coverage_status == "not_granted"
   and dFg.claim_admissibility == "prima_facie_not_admissible" and dFg.operative_value.status == "none",
   "S  the golden itself STATES no material damage (a ClaimInterest fact): ALOP definitively not engaged, not granted")
dF2 = run(RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_mce_F_alop_only.json")))[0],
          full({"kind": "interest", "interest": "material_damage", "occurred": False, "claimed": False, "source": src("claim_form")},
               {"kind": "interest", "interest": "business_interruption", "occurred": True, "claimed": True, "source": src("claim_form")},
               {"kind": "cause", "text": "the supplier delayed delivery of the turbine", "source": src("claim_form")}))
ok(sd(dF2, "S4").engaged == "false" and sd(dF2, "S4").reason_code == "TRIGGER_NOT_MET",
   "S  ... a claim that STATES no material damage: the ALOP section is definitively not engaged")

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
ok(role(d11, "v5") == "competitor" and addon(d11, "v5").state == "not_determined" and addon(d11, "v5").dims["triggered"] == "unknown",
   "O  #5 an add-on limit is never the primary SI (its own lifecycle: triggered only once the damage is shown insured)")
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
dC0 = run(M.PolicyModel.from_dict(bare(MCE)), g_c[1])
ok(sub(dC0, "v5").state == "not_triggered" and sub(dC0, "v6").state == "potentially_applicable",
   "L  erected works: the conveyance limit does not apply (stage stated); a Location Clause with no wording in the model stays "
   "wording-dependent (its catalogue regime is a candidate)")
ok(sub(dC, "v6").state == "not_triggered" and sub(dC, "v6").reason_code == "STAGE_NOT_TRIGGERED"
   and "x1" in sub(dC, "v6").derivation.policy_ids and sub(dC, "v6").scope.stage_scope,
   "L  ... the golden's Location Clause STATES its scope (before shipment / after discharge): erected works lie outside it")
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
FIRE_INS = prov("i1", "Insuring clause", "insuring_clause", "S1", wording="loss or damage to the property insured by fire")
ADD_VALS = [val("v1", "Stock", 50000000, subject_matter="stock"), val("v2", "Removal of debris", 5000000, "addon_limit"),
            val("v3", "Professional fees", 1000000, "addon_limit"), val("v4", "Air freight", 0, "addon_limit", state="declared_zero")]
ADD = sfsp(ADD_VALS, provisions=[FIRE_INS])        # the fire grant is policy evidence (A26), so the lifecycle is exercised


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
_add_sc = sec("S1", "Section I - Fire", "property_damage", sms=("building", "stock"))
_add_sc["scopes"] = {"peril_scope": ["fire", "flood_inundation"]}
d_nt = run(pol("standard_fire_special_perils", [_add_sc], ADD_VALS), brief("theft_burglary", [("stock", "stock")]))
ok(addon(d_nt, "v2").state == "not_triggered",
   "D  the section's STATED peril scope excludes the loss (no insured material damage) -> the add-on is not triggered")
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
   "E  #24 percentage of claim: the base is a claim-side amount -> FORMULA_BASE_UNRESOLVED, never a figure")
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
   and any("stated rate" in n for n in d29.excess.computation.derivation.notes),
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
                                                         ["derivation"], "v12").dims["triggered"] == "unknown",
   "M  an unknown phase cannot trigger a testing provision or an off-site storage extension (nor rule it out)")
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
ok(excl(dk6, "x1").effect == "unknown_pending_facts" and sd(dk6, "S1").coverage != "excluded",
   "K  a consequential-loss exclusion with BI claimed: its effect is the wording's (open question C6); MD cover never excluded by it")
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
_pkx1 = sec("S1", "Section I - Fire", "property_damage", sms=("stock",))
_pkx1["scopes"] = {"peril_scope": ["fire"]}                 # the fire section's scope is STATED (policy evidence)
PKX = pol("office_shop_business_package", [_pkx1, sec("S2", "Section II - Burglary", "burglary_housebreaking", sms=("stock",))],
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

# ═══ Q — reopened closure audit (A22 – A28 and the generic anti-patterns) ══════
print("\nQ  reopened closure audit (A22 - A28)")


def q(label, fn):
    """A regression that may reach a structure the pre-fix engine did not have: an
    exception is a FAIL with its reason, never a crash of the suite."""
    try:
        res = bool(fn())
    except Exception as e:  # noqa: BLE001
        res, label = False, "%s  [%s: %s]" % (label, type(e).__name__, str(e)[:90])
    ok(res, label)


def ear(values=(), provisions=(), sms=("contract_works",), **kw):
    return pol("erection_all_risks", [sec("S1", "Section I - Material Damage", "erection_material_damage", sms=sms)],
               [val("v1", "Contract works", 50000000, subject_matter="contract_works")] + list(values), provisions, **kw)


def ded(vid, label, raw="Rs 1,00,000", **kw):
    return val(vid, label, None, "deductible", raw=raw, state="wording", lt="monetary", **kw)


def ev(d, eid):
    return next((e.derivation for e in d.events if e.event_id == eid), None)


WORKS = [("works", "contract_works")]
UNK_PERIL = {"value": "unexplained damage", "recognition": "unknown"}

# A22 — excess scope dimensions are conjunctive (peril AND stage AND item)
AOGT, GEN = ded("vA", "Acts of God claims during testing", "Rs 5,00,000"), ded("vG", "Excess", "Rs 50,000")
q22a = run(ear([AOGT, GEN]), brief("flood_inundation", WORKS, stage="testing"))
q("Q  A22 AOG + testing excess, AOG during testing -> a candidate, and it governs",
  lambda: q22a.excess.vid == "vA" and "vA" in q22a.excess.candidates)
q22b = run(ear([AOGT, GEN]), brief("flood_inundation", WORKS, stage="site_storage"))
q("Q  A22 AOG + testing excess, AOG during STORAGE -> NOT a candidate (the stage dimension fails)",
  lambda: "vA" not in q22b.excess.candidates and q22b.excess.vid == "vG"
  and any(r.ref == "vA" and r.reason_code == "STAGE_NOT_TRIGGERED" for r in q22b.excess.rejected))
q22c = run(ear([AOGT, GEN]), brief("fire", WORKS, stage="testing"))
q("Q  A22 AOG + testing excess, FIRE during testing -> NOT a candidate (the peril dimension fails)",
  lambda: "vA" not in q22c.excess.candidates and q22c.excess.vid == "vG"
  and any(r.ref == "vA" and r.reason_code == "PERIL_NOT_TRIGGERED" for r in q22c.excess.rejected))
q22d = run(ear([AOGT, GEN]), brief("flood_inundation", WORKS, stage="unknown"))
q("Q  A22 AOG known + stage UNKNOWN -> maybe: requires_confirmation (vA, vG) naming the stage",
  lambda: q22d.excess.status == "requires_confirmation" and set(q22d.excess.candidates) == {"vA", "vG"}
  and "test" in (q22d.excess.missing_fact or ""))
q22e = run(ear([AOGT, GEN]), brief(UNK_PERIL, WORKS, stage="testing"))
q("Q  A22 testing known + peril UNKNOWN -> maybe: requires_confirmation (vA, vG)",
  lambda: q22e.excess.status == "requires_confirmation" and set(q22e.excess.candidates) == {"vA", "vG"})
q22f = run(ear([ded("vM", "For Acts of God claims / maintenance period claims", "Rs 5,00,000"), GEN]),
           brief("flood_inundation", WORKS, stage="unknown"))
q("Q  A22 a '/'-separated label lists ALTERNATIVES ('AOG claims / maintenance claims'): an AOG loss meets it whatever the stage",
  lambda: q22f.excess.vid == "vM")
q22g = run(ear([ded("vX", "Excess for transformers during testing", "Rs 3,00,000"), GEN]),
           brief("fire", [("transformer", "contract_works", "transformer")], stage="construction_erection"))
q("Q  A22 item AND stage: a transformer damaged during erection is outside a 'transformers during testing' excess",
  lambda: "vX" not in q22g.excess.candidates and q22g.excess.vid == "vG")

# A23 — 'storage and erection' never silently includes testing (open question C5)
SE, TST = ded("vSE", "Storage & erection claims"), ded("vT", "Testing period claims", "Rs 2,00,000")
SET = ded("vSET", "Storage, erection and testing claims", "Rs 1,50,000")
q23a = run(ear([SE]), brief("mechanical_electrical_breakdown", WORKS, stage="testing"))
q("Q  A23 a 'storage and erection' excess alone does NOT automatically apply to a testing loss",
  lambda: q23a.excess.status != "selected" and "vSE" in q23a.excess.candidates
  and any("test" in m.fact.lower() and "storage" in m.fact.lower() for m in q23a.missing_information))
q23b = run(ear([SET]), brief("mechanical_electrical_breakdown", WORKS, stage="testing"))
q("Q  A23 explicit wording 'storage, erection and testing' establishes the testing scope",
  lambda: q23b.excess.status == "selected" and q23b.excess.vid == "vSET")
q23c = run(ear([SE, TST]), brief("mechanical_electrical_breakdown", WORKS, stage="awaiting_integrated_testing"))
q("Q  A23 storage/erection + testing provisions, boundary unclear (awaiting integrated testing) -> requires_confirmation",
  lambda: q23c.excess.status == "requires_confirmation" and set(q23c.excess.candidates) == {"vSE", "vT"})
q23d = run(ear([SE, TST]), brief("mechanical_electrical_breakdown", WORKS, stage="testing"))
q("Q  A23 a loss IN testing: the provision naming that stage governs whichever way C5 is answered",
  lambda: q23d.excess.vid == "vT" and "vSE" in q23d.excess.candidates)
q("Q  A23 the taxonomy never maps storage / erection wording onto testing / commissioning as a literal scope",
  lambda: not any({"testing", "commissioning", "awaiting_integrated_testing"} & set(e.get("stages", []))
                  for e in D._tx("excess_stage_signals") if any("erection" in x or "storage" in x for x in e["signals"])))

# A24 — a consequential-loss exclusion's effect is never decided by its title (open question C6)
FIREWORD = prov("i1", "Insuring clause", "insuring_clause", "S1", wording="loss or damage by fire, lightning or explosion")
_iar = IAR.to_dict()
q24a = run(pol("industrial_all_risks", _iar["sections"], _iar["values"],
               [FIREWORD, prov("x1", "Consequential loss exclusion", "exclusion", "S1")]), MDBI)
q("Q  A24 consequential-loss exclusion (title only), BI claimed: effect NOT 'restricts' — unknown_pending_facts",
  lambda: excl(q24a, "x1").effect == "unknown_pending_facts")
q("Q  A24 ... its effect on the claimed interest is named missing; the MD section's cover is not demoted by it",
  lambda: missing(q24a, "consequential") and sd(q24a, "S1").coverage == "covered")
q24b = run(pol("industrial_all_risks", _iar["sections"], _iar["values"],
               [FIREWORD, prov("x1", "Consequential loss exclusion", "exclusion", "S1",
                               wording="the insurers shall not be liable for consequential loss or loss of profit of any kind")]), MDBI)
q("Q  A24 ... even with wording naming consequential loss the effect on this claim stays open (no hidden answer)",
  lambda: excl(q24b, "x1").effect == "unknown_pending_facts")
q24c = run(pol("industrial_all_risks", _iar["sections"], _iar["values"],
               [FIREWORD, prov("x1", "Consequential loss exclusion", "exclusion", "S1")]),
           brief("fire", [("generator", "plant_machinery")], bi="false"))
q("Q  A24 no business interruption (stated): the consequential-loss exclusion is not triggered",
  lambda: excl(q24c, "x1").engagement == "not_triggered")

# A25 — an unknown stage (or any absent fact) never becomes 'not triggered'
OFFS = val("v7", "Offsite storage / fabrication", 5000000, "addon_limit")
q25a = run(ear([OFFS]), brief("fire", WORKS, stage="unknown"))
q("Q  A25 unknown stage: the off-site storage extension is NOT 'not_triggered' (trigger unknown)",
  lambda: addon(q25a, "v7").state != "not_triggered" and addon(q25a, "v7").dims["triggered"] == "unknown")
q25b = run(ear([OFFS]), brief("fire", [("installed transformer", "contract_works", "transformer")], stage="unknown",
                             cause="fire at the installed transformer"))
q("Q  A25 ... an independent grounded fact (the item is INSTALLED) rules the off-site trigger out",
  lambda: addon(q25b, "v7").state == "not_triggered")
q25c = run(ear([OFFS]), brief("fire", WORKS, stage="offsite_storage_fabrication"))
q("Q  A25 ... a KNOWN off-site stage triggers it, and the granted extension extends its section to that stage",
  lambda: addon(q25c, "v7").dims["triggered"] == "true" and sd(q25c, "S1").engaged == "true")
q25d = run(ear([OFFS]), brief("fire", WORKS, stage="construction_erection"))
q("Q  A25 ... a KNOWN incompatible stage -> not_triggered", lambda: addon(q25d, "v7").state == "not_triggered")
MCEP = mce()
q25e = run(MCEP, brief("impact", [("transformer", "contract_works", "transformer")], stage="unknown"))
q("Q  A25 unknown stage, no conveyance evidence: the transit section is OPEN (engaged unknown) and the fact named",
  lambda: sd(q25e, "S3").engaged == "unknown" and missing(q25e, "transit"))
q("Q  A25 ... and its conveyance limit is never 'not_triggered'", lambda: sub(q25e, "v5").state != "not_triggered")
q25f = run(MCEP, brief("impact", [("installed transformer", "contract_works", "transformer")], stage="unknown",
                       cause="crane swing hit the installed transformer"))
q("Q  A25 ... the item INSTALLED at site: the conveyance limit is not triggered and the transit section not engaged",
  lambda: sub(q25f, "v5").state == "not_triggered" and sd(q25f, "S3").engaged != "true")
OPEN = pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",))],
           [val("v1", "Stock", 40000000, subject_matter="stock"), val("v2", "Excess", 10000, "deductible")],
           [prov("x1", "Exclusion of theft", "exclusion", "S1"), prov("w1", "Watch and ward warranty", "warranty", "S1")])
q25g = run(OPEN, brief("theft_burglary", [("stock", "stock")]))
q("Q  A25 an OPEN section keeps its exclusion open for the facts (never 'not triggered' because the section is open)",
  lambda: sd(q25g, "S1").engaged == "unknown" and excl(q25g, "x1").engagement != "not_triggered")
q("Q  A25 ... its warranty applicability stays 'unknown' (never 'false' for an open section)",
  lambda: warr(q25g, "w1").applicable == "unknown")
q("Q  A25 ... with no section engaged and one open, neither the operative value nor the excess is 'none'",
  lambda: q25g.operative_value.status != "none" and q25g.excess.status != "none")
EXT = pol("standard_fire_special_perils", [sec("S1", "Section I - Fire", "property_damage", sms=("stock",)),
                                           sec("S9", "Add-on covers", "add_on_covers")],
          [val("v1", "Stock", 40000000, subject_matter="stock"), val("v9", "Removal of debris", 1000000, "addon_limit", sid="S9")])
q25h = run(EXT, brief(UNK_PERIL, [("stock", "stock")]))
q("Q  A25 an extension section attached to an OPEN primary section is open too (never 'not engaged')",
  lambda: sd(q25h, "S9").engaged == "unknown")
q25i = run(IAR, brief({"value": "supplier delay", "recognition": "unknown"}, [("gross profit", "gross_profit")], bi="true"))
q("Q  A25 BI with material-damage occurrence NOT stated: the BI section is open (never 'no damage, not triggered')",
  lambda: sd(q25i, "S2").engaged == "unknown" and q25i.coverage_status != "not_granted")
q("Q  A25 ... and the MD section is open, not 'different interest' (the claim never says no damage occurred)",
  lambda: sd(q25i, "S1").engaged == "unknown")
q25j = run(PL, M.ClaimModel.from_dict({"loss_date": "2026-06-15", "reported_cause": "fire", "normalized_peril": "fire",
                                       "affected": [{"item": "stock", "subject_matter": "stock"}]}))
q("Q  A25 third-party loss NOT stated either way: the liability section is open, not 'no third-party loss'",
  lambda: sd(q25j, "S2").engaged == "unknown")
AIRF = sfsp([val("v1", "Stock", 50000000, subject_matter="stock"), val("v2", "Air freight", 500000, "addon_limit")])
q25k = run(AIRF, brief("fire", [("stock", "stock")]))
q("Q  A25 an expense-triggered extension with no expense fact is NOT 'not_triggered' (trigger unknown)",
  lambda: addon(q25k, "v2").dims["triggered"] == "unknown" and addon(q25k, "v2").state != "not_triggered")
q25l = run(AIRF, brief("fire", [("stock", "stock")], expenses=[exp("air_freight", "false", "false")]))
q("Q  A25 ... a stated 'no air freight incurred' rules it out", lambda: addon(q25l, "v2").state == "not_triggered")
CUS = sfsp([val("v1", "Stock", 50000000, subject_matter="stock"), val("v2", "Additional customs duty", 500000, "addon_limit")])
q25m = run(CUS, brief("fire", [("stock", "stock")]))
q("Q  A25 customs-duty extension: nothing states the property's origin -> trigger unknown, never 'not triggered'",
  lambda: addon(q25m, "v2").dims["triggered"] == "unknown")
q25n = run(CUS, brief("fire", [("indigenous stock", "stock")], cause="fire in the store of indigenous material"))
q("Q  A25 ... 'indigenous' material rules it out; 'imported' triggers it",
  lambda: addon(q25n, "v2").state == "not_triggered"
  and addon(run(CUS, brief("fire", [("imported stock", "stock")])), "v2").dims["triggered"] == "true")
q25o = run(sfsp([val("v1", "Stock", 50000000, subject_matter="stock")], provisions=[prov("x1", "War exclusion", "exclusion")]),
           brief(UNK_PERIL, [("stock", "stock")]))
q("Q  A25 an unknown cause never rules out a war exclusion (insufficient facts, not 'not triggered')",
  lambda: excl(q25o, "x1").engagement == "insufficient_facts")
q("Q  A25 the Location Clause's catalogue regime never decides it: erected works -> potentially applicable",
  lambda: sub(dC0, "v6").state == "potentially_applicable")


# A26 — reference taxonomy proposes candidates; it never creates a grant, exclusion, condition or breach
def sfsp2(extra=(), provisions=(), sscopes=None):
    s1 = sec("S1", "Section I - Fire", "property_damage", sms=("stock",))
    if sscopes:
        s1["scopes"] = sscopes
    return pol("standard_fire_special_perils", [s1], [val("v1", "Stock", 40000000, subject_matter="stock")] + list(extra), provisions)


q26a = run(sfsp2(), brief("fire", [("stock", "stock")]))
q("Q  A26 property_damage family + granted section + NO peril wording / indicator: the taxonomy does NOT prove fire cover",
  lambda: q26a.coverage_status == "requires_confirmation" and sd(q26a, "S1").coverage == "requires_confirmation"
  and q26a.claim_admissibility != "prima_facie_admissible")
q("Q  A26 ... the section stays the route (engaged) and its insuring wording is the missing fact",
  lambda: sd(q26a, "S1").engaged == "true" and missing(q26a, "insuring wording"))
q26b = run(sfsp2(), brief("flood_inundation", [("stock", "stock")]))
q("Q  A26 ... nor flood cover", lambda: q26b.coverage_status == "requires_confirmation")
q26c = run(sfsp2(provisions=[prov("i1", "Insuring clause", "insuring_clause", "S1",
                                  wording="loss or damage by fire, lightning, explosion, storm, flood and inundation")]),
           brief("flood_inundation", [("stock", "stock")]))
q("Q  A26 ... grounded insuring WORDING naming the peril resolves it (covered)", lambda: q26c.coverage_status == "covered")
q26d = run(sfsp2([val("v9", "STFI cover", None, "cover_indicator", state="yes", lt="wording", code=None, raw="Yes")]),
           brief("flood_inundation", [("stock", "stock")]))
q("Q  A26 ... an explicit cover INDICATOR resolves it", lambda: q26d.coverage_status == "covered")
q26e = run(sfsp2(sscopes={"peril_scope": ["fire"]}), brief("fire", [("stock", "stock")]))
q26e2 = run(sfsp2(sscopes={"peril_scope": ["fire"]}), brief("theft_burglary", [("stock", "stock")]))
q("Q  A26 ... a grounded PERIL SCOPE resolves it (fire covered; theft outside the stated scope -> not engaged)",
  lambda: q26e.coverage_status == "covered" and sd(q26e2, "S1").engaged == "false"
  and sd(q26e2, "S1").reason_code == "PERIL_NOT_TRIGGERED")
q26f = run(sfsp2(), brief("theft_burglary", [("stock", "stock")]))
q("Q  A26 the family's catalogue NON-response is a candidate too: theft under a fire section with no wording is OPEN",
  lambda: sd(q26f, "S1").engaged == "unknown" and q26f.coverage_status != "not_granted"
  and q26f.claim_admissibility != "prima_facie_not_admissible")
IARW = lambda provisions=(): pol("industrial_all_risks", [sec("S1", "Section I - Material Damage", "property_damage", sms=("stock",))],  # noqa: E731
                                  [val("v1", "Stock", 40000000, subject_matter="stock")], provisions)
q26g = run(IARW(), brief("fire", [("stock", "stock")]))
q26g2 = run(IARW([prov("i1", "Insuring clause", "insuring_clause", "S1",
                       wording="all risks of physical loss or damage to the property insured")]), brief("fire", [("stock", "stock")]))
q("Q  A26 an all-risks PROGRAM family is a candidate basis only; all-risks insuring wording resolves it",
  lambda: q26g.coverage_status == "requires_confirmation" and q26g2.coverage_status == "covered")
q26h = run(sfsp2(provisions=[prov("i1", "Insuring clause", "insuring_clause", "S1",
                                  wording="loss by fire or lightning but excluding explosion")]), brief("explosion", [("stock", "stock")]))
q("Q  A26 a peril the insuring wording EXCLUDES is never read as granted", lambda: q26h.coverage_status != "covered")
BURG = lambda provisions=(): pol("burglary_housebreaking", [sec("S1", "Burglary", "burglary_housebreaking", sms=("stock",))],  # noqa: E731
                                  [val("v1", "Stock", 3000000, subject_matter="stock"),
                                   val("v2", "Burglary cover", None, "cover_indicator", state="yes", lt="wording", code=None,
                                       raw="Yes")], provisions)
q26i = run(BURG(), brief("theft_burglary", [("stock", "stock")], cause="stock found missing from the shop"))
q("Q  A26 burglary family with NO forcible-entry wording: the taxonomy never manufactures the condition",
  lambda: adm(q26i, "trigger_conditions") == "ok" and not missing(q26i, "forcible"))
q("Q  A26 ... the catalogue's candidate condition is only a surveyor note (a finding), never an admissibility input",
  lambda: any("forcible" in (f.why or "").lower() for f in q26i.findings))
FEC = prov("c1", "Forcible entry condition", "condition_precedent", "S1",
           wording="theft shall be covered only following forcible and violent entry into the premises")
q26j = run(BURG([FEC]), brief("theft_burglary", [("stock", "stock")], cause="stock found missing from the shop"))
q26j2 = run(BURG([FEC]), brief("theft_burglary", [("stock", "stock")], cause="thieves broke open the shutter lock and stole stock"))
q("Q  A26 ... policy WORDING establishing the condition imposes it: no forcible evidence -> requires_confirmation; 'broke open' -> met",
  lambda: adm(q26j, "trigger_conditions") == "requires_confirmation" and adm(q26j2, "trigger_conditions") == "ok")
q26k = run(MCEP, brief("transit_accident", [("transformer in transit", "contract_works", "transformer")], stage="inland_transit"))
q("Q  A26 a known transit loss under the erection section, whose stage scope the policy does not state: OPEN, not 'not engaged'",
  lambda: sd(q26k, "S1").engaged == "unknown")
_mces = copy.deepcopy(MCE)
_mces["sections"][0]["scopes"] = {"stage_scope": ["site_storage", "construction_erection", "testing", "commissioning"]}
q26k2 = run(M.PolicyModel.from_dict(_mces), brief("transit_accident", [("transformer in transit", "contract_works", "transformer")],
                                                   stage="inland_transit"))
q("Q  A26 ... with a STATED stage scope the same loss is definitively outside it (not engaged, STAGE_NOT_TRIGGERED)",
  lambda: sd(q26k2, "S1").engaged == "false" and sd(q26k2, "S1").reason_code == "STAGE_NOT_TRIGGERED")
q26l = run(sfsp2(), full({"kind": "subject", "ref": "t", "description": "transformer", "source": src("claim_form")},
                         {"kind": "cause", "text": "fire in the yard", "source": src("claim_form")},
                         {"kind": "date", "role": "occurrence", "raw": "01/06/2026", "source": src("claim_form")}))
q("Q  A26 a CANDIDATE subject family (P5) outside the section's stated subjects is open, never 'not insured'",
  lambda: sd(q26l, "S1").engaged != "false" and q26l.claim_admissibility != "prima_facie_not_admissible")

# A27 — facts from different claim events never cross-trigger each other
TRN = pol("inland_transit", [sec("S1", "Inland transit", "marine_transit", "marine_transit", sms=("cargo",))],
          [val("v1", "Cargo sum insured", 5000000, subject_matter="cargo"),
           ded("vth", "For theft / pilferage claims", "Rs 25,000"), ded("vg", "Excess", "Rs 10,000")])
_ev2 = [{"kind": "event", "event": "E1", "event_type": "accident", "source": src("police_record", "fir.pdf")},
        {"kind": "event", "event": "E2", "event_type": "theft", "source": src("police_record", "fir.pdf")},
        {"kind": "relation", "relation": "theft_after_event", "from": "E1", "to": "E2"},
        {"kind": "date", "event": "E1", "role": "occurrence", "raw": "2026-05-10", "source": src("police_record", "fir.pdf")},
        {"kind": "cause", "event": "E1", "text": "the truck overturned on the road", "source": src("police_record", "fir.pdf")},
        {"kind": "phase", "event": "E1", "phase": "inland_transit", "raw": "in transit", "source": src("claim_form")},
        {"kind": "cause", "event": "E2", "text": "cartons were stolen from the truck during the night", "source": src("police_record", "fir.pdf")},
        {"kind": "phase", "event": "E2", "phase": "inland_transit", "raw": "in transit", "source": src("claim_form")},
        {"kind": "subject", "event": "E1", "ref": "G", "description": "cartons of packed goods", "source": src("carrier_document")},
        {"kind": "subject", "event": "E2", "ref": "G", "description": "cartons of packed goods", "source": src("police_record", "fir.pdf")}]
q27a = run(TRN, full(*_ev2))
q("Q  A27 accident + post-accident theft: two event-scoped derivations", lambda: [e.event_id for e in q27a.events] == ["E1", "E2"])
q("Q  A27 ... the theft peril does not reach the accident event (E1: general excess; theft excess rejected on the peril)",
  lambda: ev(q27a, "E1").excess.vid == "vg"
  and any(r.ref == "vth" and r.reason_code == "PERIL_NOT_TRIGGERED" for r in ev(q27a, "E1").excess.rejected))
q("Q  A27 ... the theft event bears the theft excess", lambda: ev(q27a, "E2").excess.vid == "vth")
q("Q  A27 ... claim level: each event keeps its own excess (never one chosen from mixed facts)",
  lambda: q27a.excess.status == "not_determined" and q27a.excess.reason_code == "SEVERAL_EVENTS")
SFW = sfsp2(provisions=[prov("i1", "Insuring clause", "insuring_clause", "S1", wording="loss or damage to the property insured by fire")])
_evfw = [{"kind": "event", "event": "E1", "event_type": "fire", "source": src("claim_form")},
         {"kind": "event", "event": "E2", "event_type": "water_ingress", "source": src("claim_form")},
         {"kind": "relation", "relation": "results_in", "from": "E1", "to": "E2"},
         {"kind": "date", "event": "E1", "role": "occurrence", "raw": "01/06/2026", "source": src("claim_form")},
         {"kind": "cause", "event": "E1", "text": "fire broke out in the godown", "source": src("claim_form")},
         {"kind": "cause", "event": "E2", "text": "stock soaked by water from the burst sprinkler line", "source": src("claim_form")},
         {"kind": "subject", "event": "E1", "ref": "a", "description": "stock in bay 1", "source": src("claim_form")},
         {"kind": "subject", "event": "E2", "ref": "b", "description": "stock in bay 2", "source": src("claim_form")}]
q27b = run(SFW, full(*_evfw))
q("Q  A27 fire followed by water damage: the fire event is covered on its own facts",
  lambda: ev(q27b, "E1").coverage_status == "covered")
q("Q  A27 ... the water event does not inherit the fire peril (its own peril; not covered by fire wording alone)",
  lambda: ev(q27b, "E2").coverage_status != "covered" and "fire" not in ev(q27b, "E2").trigger_graph[1].value["claim_perils"])
q("Q  A27 ... claim level stays open; whether E2 is a consequence of E1 (one occurrence or two) is named missing",
  lambda: q27b.coverage_status == "requires_confirmation" and missing(q27b, "E2", "E1"))
IARF = pol("industrial_all_risks", _iar["sections"], _iar["values"], [FIREWORD])
_evmb = [{"kind": "event", "event": "E1", "event_type": "fire", "source": src("claim_form")},
         {"kind": "event", "event": "E2", "event_type": "shutdown", "source": src("scada", "scada.csv")},
         {"kind": "relation", "relation": "bi_results_from_md", "from": "E1", "to": "E2"},
         {"kind": "date", "event": "E1", "role": "occurrence", "raw": "15/06/2026", "source": src("claim_form")},
         {"kind": "cause", "event": "E1", "text": "generator caught fire", "source": src("claim_form")},
         {"kind": "subject", "event": "E1", "ref": "g", "description": "generator", "source": src("oem_report")},
         {"kind": "interest", "event": "E1", "interest": "material_damage", "occurred": True, "claimed": True, "source": src("claim_form")},
         {"kind": "interest", "event": "E2", "interest": "business_interruption", "occurred": True, "claimed": True,
          "source": src("claim_form")}]
q27c = run(IARF, full(*_evmb))
q("Q  A27 MD event -> BI consequence: the BI event engages the BI section THROUGH the explicit relation",
  lambda: sd(ev(q27c, "E2"), "S2").engaged == "true" and sd(ev(q27c, "E2"), "S2").coverage == "covered")
q("Q  A27 ... claim level: MD and BI sections, each interest measured by its own value",
  lambda: secs(q27c) == [("S1", "material_damage", "primary"), ("S2", "business_interruption", "consequential")]
  and q27c.operative_value.status == "resolved_per_subject" and set(q27c.operative_value.vids) == {"v1", "v2"})
q27c2 = run(IARF, full(*[x for x in _evmb if x["kind"] != "relation"]))
q("Q  A27 ... without the relation the BI event cannot borrow E1's damage (its BI section is not engaged)",
  lambda: sd(ev(q27c2, "E2"), "S2").engaged != "true")
_evst = [{"kind": "event", "event": "E1", "event_type": "natural_event", "source": src("claim_form")},
         {"kind": "event", "event": "E2", "event_type": "overturning", "source": src("carrier_document")},
         {"kind": "relation", "relation": "follows", "from": "E1", "to": "E2"},
         {"kind": "cause", "event": "E1", "text": "pipes at site were flooded", "source": src("claim_form")},
         {"kind": "phase", "event": "E1", "phase": "site_storage", "raw": "at site storage", "source": src("claim_form")},
         {"kind": "subject", "event": "E1", "ref": "p", "description": "pipes", "source": src("claim_form")},
         {"kind": "cause", "event": "E2", "text": "the truck carrying the transformer overturned", "source": src("carrier_document")},
         {"kind": "phase", "event": "E2", "phase": "inland_transit", "raw": "in transit", "source": src("carrier_document")},
         {"kind": "subject", "event": "E2", "ref": "t", "description": "transformer", "source": src("carrier_document")},
         {"kind": "date", "event": "E1", "role": "occurrence", "raw": "18/08/2026", "source": src("claim_form")},
         {"kind": "date", "event": "E2", "role": "occurrence", "raw": "20/08/2026", "source": src("carrier_document")}]
q27d = run(MCEP, full(*_evst))
q("Q  A27 two events at different stages: the site event routes to the erection section, the transit event to the transit section",
  lambda: sd(ev(q27d, "E1"), "S1").engaged == "true" and sd(ev(q27d, "E1"), "S3").engaged != "true"
  and sd(ev(q27d, "E2"), "S3").engaged == "true" and sd(ev(q27d, "E2"), "S1").engaged != "true")
q("Q  A27 ... each event its own excess (site flood: AOG; transit: cargo); the claim level never picks one",
  lambda: ev(q27d, "E1").excess.vid == "v11" and ev(q27d, "E2").excess.vid == "v12" and q27d.excess.status == "not_determined")
_evcu = [{"kind": "event", "event": "E1", "event_type": "fire", "source": src("claim_form")},
         {"kind": "event", "event": "E2", "event_type": "unknown", "source": src("claim_form")},
         {"kind": "relation", "relation": "follows", "from": "E1", "to": "E2"},
         {"kind": "cause", "event": "E1", "text": "fire broke out in the godown", "source": src("claim_form")},
         {"kind": "subject", "event": "E1", "ref": "a", "description": "stock in bay 1", "source": src("claim_form")},
         {"kind": "cause", "event": "E2", "text": "damage to stock noticed on inspection", "source": src("survey_observation")},
         {"kind": "subject", "event": "E2", "ref": "b", "description": "stock in bay 2", "source": src("survey_observation")},
         {"kind": "date", "event": "E1", "role": "occurrence", "raw": "01/06/2026", "source": src("claim_form")}]
q27e = run(SFW, full(*_evcu))
q("Q  A27 one event covered, another unresolved: E1 covered, E2 open, the claim level requires confirmation",
  lambda: ev(q27e, "E1").coverage_status == "covered" and ev(q27e, "E2").coverage_status != "covered"
  and q27e.coverage_status == "requires_confirmation")
WEARP = pol("industrial_all_risks", [sec("S1", "Section I - Material Damage", "property_damage", sms=("plant_machinery", "building"))],
            [val("v1", "Plant & machinery", 90000000, subject_matter="plant_machinery"),
             val("v2", "Building", 50000000, subject_matter="building")],
            [prov("i1", "Insuring clause", "insuring_clause", "S1", wording="all risks of physical loss or damage"),
             prov("x1", "Wear and tear exclusion", "exclusion", "S1",
                  wording="loss or damage caused by wear and tear or gradual deterioration")])
_evex = [{"kind": "event", "event": "E1", "event_type": "breakdown", "source": src("claim_form")},
         {"kind": "event", "event": "E2", "event_type": "fire", "source": src("claim_form")},
         {"kind": "relation", "relation": "follows", "from": "E1", "to": "E2"},
         {"kind": "cause", "event": "E1", "text": "motor breakdown", "source": src("claim_form")},
         {"kind": "cause", "event": "E1", "level": "rca_conclusion", "text": "wear and tear of the bearing", "source": src("oem_report")},
         {"kind": "subject", "event": "E1", "ref": "m", "description": "motor", "source": src("claim_form")},
         {"kind": "cause", "event": "E2", "text": "fire in the store building", "source": src("claim_form")},
         {"kind": "subject", "event": "E2", "ref": "b", "description": "store building", "source": src("claim_form")},
         {"kind": "date", "event": "E1", "role": "occurrence", "raw": "05/05/2026", "source": src("claim_form")},
         {"kind": "date", "event": "E2", "role": "occurrence", "raw": "09/05/2026", "source": src("claim_form")}]
q27f = run(WEARP, full(*_evex))
q("Q  A27 exclusion evidence in E1 (confirmed wear and tear) excludes E1 only; the unrelated fire (E2) stays covered",
  lambda: ev(q27f, "E1").coverage_status == "excluded" and ev(q27f, "E2").coverage_status == "covered"
  and excl(ev(q27f, "E2"), "x1").engagement == "not_triggered")
q("Q  A27 ... at claim level the exclusion never excludes the whole claim",
  lambda: q27f.coverage_status != "excluded" and excl(q27f, "x1").effect != "excludes")


# A28 — DerivationInfo.missing holds genuinely missing dependencies only
def _infos(d):
    recs = [d.operative_value] + list(d.derivation_roles) + list(d.sublimits) + list(d.addons) + list(d.exclusions) \
        + list(d.warranties) + list(d.section_decisions) + list(d.subject_values) + list(d.trigger_graph) \
        + [e for e in [d.excess] + list(d.excesses) if e]
    out = [r.derivation for r in recs if getattr(r, "derivation", None)]
    return out + [e.computation.derivation for e in [d.excess] + list(d.excesses) if e and e.computation and e.computation.derivation]


def _refuses_undeclared():
    dd = json.loads(json.dumps(dC.to_dict()))
    dd["operative_value"]["derivation"]["missing"] = ["converted at the stated rate 83.25 INR/USD"]
    try:
        M.Derivation.from_dict(dd)
    except M.ModelError:
        return True
    return False


q("Q  A28 a stated-rate conversion is an evidence NOTE, never a 'missing' dependency",
  lambda: not any("stated rate" in m for m in d29.excess.computation.derivation.missing)
  and any("stated rate" in n for n in d29.excess.computation.derivation.notes))
q("Q  A28 every DerivationInfo.missing entry in every fixture derivation is a declared missing-information fact",
  lambda: not [(m, d.missing_information) for _, _, d in ALL for i in _infos(d) for m in i.missing
               if m not in {x.fact for x in d.missing_information}])
q("Q  A28 the model refuses a derivation whose trail lists an undeclared 'missing' entry", _refuses_undeclared)
q("Q  A28 a claim-amount excess base names the claim amount as its missing dependency; the explanation is a note",
  lambda: missing(d24b, "claim amount", "base") and any("claim-side" in n for n in d24b.excess.computation.derivation.notes)
  and not any("claim-side" in m for m in d24b.excess.computation.derivation.missing))

# A29 – A31 — found by the complete re-audit (same anti-pattern families)
q29 = run(ear([ded("vX", "Excess for transformers", "Rs 3,00,000"), GEN]),
          brief("fire", [("transformer", "contract_works", "transformer"), ("cable", "contract_works", "ac_cable")],
                stage="construction_erection"))
q("Q  A29 an item-scoped excess matches only when EVERY damaged item is within it (transformer + cable -> maybe, not 'yes')",
  lambda: q29.excess.status == "requires_confirmation" and set(q29.excess.candidates) == {"vX", "vG"})
q29b = run(ear([ded("vX", "Excess for transformers", "Rs 3,00,000"), GEN]),
           brief("fire", [("transformer", "contract_works", "transformer")], stage="construction_erection"))
q("Q  A29 ... a loss to the transformer alone meets it", lambda: q29b.excess.vid == "vX")
MLOP = pol("machinery_loss_of_profit", [sec("S1", "Machinery loss of profit", "machinery_loss_of_profit", "business_interruption")],
           [val("v1", "Gross profit", 30000000, subject_matter="gross_profit")])
q30 = run(MLOP, full({"kind": "interest", "interest": "material_damage", "occurred": True, "claimed": False, "source": src("claim_form")},
                     {"kind": "interest", "interest": "business_interruption", "occurred": True, "claimed": True, "source": src("claim_form")},
                     {"kind": "cause", "text": "gearbox failure of the kiln drive", "source": src("oem_report")}))
q("Q  A30 a BI policy with NO material-damage section in the model: the damage proviso is open, never 'not insured damage'",
  lambda: sd(q30, "S1").engaged == "unknown" and q30.coverage_status != "not_granted")
q31 = run(sfsp([val("v1", "Stock", 40000000, subject_matter="stock"),
                val("v9", "Third party liability limit", 1000000, "liability_limit", sid=None)]),
          M.ClaimModel.from_dict({"loss_date": "2026-06-15", "reported_cause": "fire", "normalized_peril": "fire",
                                  "affected": [{"item": "stock", "subject_matter": "stock"}]}))
q("Q  A31 a sectionless liability limit with third-party loss NOT stated either way is not 'not triggered'",
  lambda: sub(q31, "v9").state != "not_triggered")
q31b = run(sfsp([val("v1", "Stock", 40000000, subject_matter="stock"),
                 val("v9", "Third party liability limit", 1000000, "liability_limit", sid=None)]), brief("fire", [("stock", "stock")]))
q("Q  A31 ... a claim stating no third-party loss rules it out", lambda: sub(q31b, "v9").state == "not_triggered")

# A32 – A34 — found by the second complete re-audit (same anti-pattern families)
# A32: a stated list of damaged items is what WAS damaged, never a statement that nothing else was
SURR = val("v8", "Surrounding property", 2000000, "addon_limit")
q32a = run(ear([SURR]), brief("fire", [("transformer", "contract_works", "transformer")], stage="construction_erection"))
q("Q  A32 damaged items stated WITHOUT surrounding property: the surrounding-property extension is not 'not_triggered'",
  lambda: addon(q32a, "v8").state != "not_triggered" and addon(q32a, "v8").dims["triggered"] == "unknown")
q32b = run(ear([SURR]), brief("fire", [("transformer", "contract_works", "transformer"),
                                      ("boundary wall of the existing plant", "surrounding_property")], stage="construction_erection"))
q("Q  A32 ... surrounding property among the damaged items triggers it", lambda: addon(q32b, "v8").dims["triggered"] == "true")
PP = val("v9", "Limit any one person", 500000, "liability_limit", sid=None)
q32c = run(sfsp([val("v1", "Stock", 40000000, subject_matter="stock"), PP]),
           M.ClaimModel.from_dict({"loss_date": "2026-06-15", "reported_cause": "fire", "normalized_peril": "fire",
                                   "affected": [{"item": "stock", "subject_matter": "stock"}]}))
q("Q  A32 a per-person limit: stated property damage with injury NOT stated either way is not 'not_triggered'",
  lambda: sub(q32c, "v9").state != "not_triggered")
q32d = run(sfsp([val("v1", "Stock", 40000000, subject_matter="stock"), PP]), brief("fire", [("stock", "stock")]))
q("Q  A32 ... a claim stating no third-party loss rules it out", lambda: sub(q32d, "v9").state == "not_triggered")
q32e = run(sfsp([val("v1", "Stock", 40000000, subject_matter="stock"), PP]),
           brief("fire", [("stock", "stock"), ("injured passer-by", "third_party_bodily_injury")], tp="true"))
q("Q  A32 ... a stated bodily injury triggers it", lambda: sub(q32e, "v9").state == "triggered")
# A33: a policy model holding NO material-damage section never concludes 'no material-damage section is engaged'
ADDONLY = pol("standard_fire_special_perils", [sec("S1", "Add-on covers", "add_on_covers")],
              [val("v2", "Debris removal", 1000000, "addon_limit")])
q33a = run(ADDONLY, brief("fire", [("stock", "stock")]))
q("Q  A33 an add-on-covers section with no material-damage section in the model is OPEN, never 'not engaged'",
  lambda: sd(q33a, "S1").engaged == "unknown" and addon(q33a, "v2").state != "not_triggered")
q33b = run(pol("machinery_loss_of_profit", [sec("S1", "Machinery loss of profit", "machinery_loss_of_profit", "business_interruption")],
               [val("v1", "Gross profit", 30000000, subject_matter="gross_profit"),
                val("v2", "Debris removal", 1000000, "addon_limit", sid=None)]),
           brief("mechanical_electrical_breakdown", [("kiln drive gearbox", "plant_machinery")], bi="true"))
q("Q  A33 an extension triggered by insured material damage, with no material-damage cover in the model: trigger open",
  lambda: addon(q33b, "v2").dims["triggered"] == "unknown" and addon(q33b, "v2").state != "not_triggered")
# A34: the claim-level result across several carrying sections is conjunctive
FLOODW = prov("i1", "Insuring clause", "insuring_clause", "S1", wording="loss or damage by fire, storm, flood and inundation")
XF = prov("x2", "Flood exclusion", "exclusion", "S2", wording="loss of profit arising from flood or inundation")
q34a = run(pol("industrial_all_risks", _iar["sections"], _iar["values"], [FLOODW, XF]),
           brief("flood_inundation", [("generator", "plant_machinery")], bi="true"))
q("Q  A34 MD covered + BI excluded (a section-specific exclusion): claim-level coverage is NOT 'covered' — it is the "
  "known mixture 'mixed' (C10), never requires_confirmation merely because the parts differ",
  lambda: sd(q34a, "S1").coverage == "covered" and sd(q34a, "S2").coverage == "excluded"
  and q34a.coverage_status == "mixed")
q("Q  A34 ... and one section's exclusion does not make the WHOLE claim prima facie not admissible (a known mixture)",
  lambda: adm(q34a, "exclusions") == "mixed" and q34a.claim_admissibility == "mixed")
q("Q  A34 ... the split is a SEVERAL_SECTIONS finding naming both sections (an explanation, never a 'missing' fact)",
  lambda: any(f.reason_code == "SEVERAL_SECTIONS" and {"S1", "S2"} <= set(f.ids) for f in q34a.findings)
  and not missing(q34a, "S1", "S2"))
q34b = run(pol("industrial_all_risks", _iar["sections"], _iar["values"],
               [FLOODW, prov("x2", "Flood exclusion", "exclusion", wording="loss or damage arising from flood or inundation")]),
           brief("flood_inundation", [("generator", "plant_machinery")], bi="true"))
q("Q  A34 ... a general exclusion excluding EVERY carrying section: 'excluded' and the exclusions input fails",
  lambda: q34b.coverage_status == "excluded" and adm(q34b, "exclusions") == "fails")
q("Q  A34 a BI-only claim (material damage stated UNCLAIMED): the unclaimed damaged subject never fails the claim",
  lambda: adm(d13, "insured_subject") != "fails" and d13.claim_admissibility != "prima_facie_not_admissible")
q34e = run(sfsp([val("v1", "Building", 30000000, subject_matter="building"), val("v2", "Stock", 40000000, subject_matter="stock")],
                [FIRE_INS]), brief("fire", [("stock", "stock"), ("delivery van", "other")]))
q("Q  A34 stock insured + a damaged van no value measures: insured_subject is NOT 'ok' and the van's question is named",
  lambda: adm(q34e, "insured_subject") == "requires_confirmation" and missing(q34e, "whether the damaged", "insured")
  and q34e.operative_value.vids == ["v2"])
q34f = run(sfsp([val("v1", "Stock", 40000000, subject_matter="stock")], [FIRE_INS]),
           full({"kind": "subject", "ref": "s", "description": "stock of finished goods", "source": src("claim_form")},
                {"kind": "cause", "text": "fire in the godown", "source": src("claim_form")},
                {"kind": "date", "role": "occurrence", "raw": "15/06/2026", "source": src("claim_form")},
                {"kind": "interest", "interest": "material_damage", "occurred": True, "claimed": True, "source": src("claim_form")},
                {"kind": "interest", "interest": "business_interruption", "occurred": True, "claimed": True, "source": src("claim_form")}))
q("Q  A34 MD + BI both CLAIMED under a policy with no BI section: claimed_interest is NOT 'ok' (the BI part is carried by nothing)",
  lambda: adm(q34f, "claimed_interest") == "requires_confirmation" and finding(q34f, "SEVERAL_SECTIONS"))
q34g = run(pol("machinery_loss_of_profit",
               [sec("S1", "Machinery loss of profit", "machinery_loss_of_profit", "business_interruption"),
                sec("S2", "Third party liability", "third_party_liability", "liability")],
               [val("v1", "Gross profit", 30000000, subject_matter="gross_profit"),
                val("v2", "TPL limit", 1000000, "liability_limit", sid="S2")],
               [prov("i2", "Insuring clause", "insuring_clause", "S2",
                     wording="legal liability of the insured for accidental damage to third party property")]),
           brief("mechanical_electrical_breakdown", [("kiln drive gearbox", "plant_machinery"),
                                                     ("neighbour's wall", "third_party_property")], tp="true", bi="true"))
q("Q  A34 a live liability section never stands for an established BI part only an OPEN section may carry",
  lambda: sd(q34g, "S2").engaged == "true" and sd(q34g, "S1").engaged == "unknown" and q34g.coverage_status == "requires_confirmation"
  and missing(q34g, "material-damage proviso"))
q("Q  A34 ... the uninsured damaged gearbox (claim status unknown) is a question, never a failed claim",
  lambda: adm(q34g, "insured_subject") == "requires_confirmation" and missing(q34g, "whether the insured claims the damage")
  and q34g.claim_admissibility != "prima_facie_not_admissible")
q34c = run(pol("industrial_all_risks", _iar["sections"], _iar["values"], [FLOODW, XF]),
           brief("flood_inundation", [("generator", "plant_machinery")], bi="unknown"))
q("Q  A34 ... an exclusion of an OPEN section never fails a claim a live section covers",
  lambda: sd(q34c, "S1").coverage == "covered" and adm(q34c, "exclusions") != "fails"
  and q34c.claim_admissibility != "prima_facie_not_admissible")

# A35: a site-regime section whose loss stage is NOT established never answers the stage silently
EARW = prov("i1", "Insuring clause", "insuring_clause", "S1", wording="all risks of physical loss or damage to the contract works")
q35a = run(ear(provisions=[EARW]), brief("fire", WORKS, stage="unknown"))
q("Q  A35 site regime + grounded all-risks wording + stage UNKNOWN: routed, but coverage requires_confirmation naming the stage",
  lambda: sd(q35a, "S1").engaged == "true" and sd(q35a, "S1").coverage == "requires_confirmation"
  and q35a.coverage_status == "requires_confirmation" and missing(q35a, "stage"))
q35b = run(ear(provisions=[EARW]), brief("fire", WORKS, stage="construction_erection"))
q("Q  A35 ... a KNOWN stage within the regime: covered", lambda: sd(q35b, "S1").coverage == "covered" and not missing(q35b, "stage"))
q35c = run(ear(provisions=[EARW]), brief("fire", WORKS, stage="unknown", cause="fire at the site store during erection works"))
q("Q  A35 ... conflicting / unstated stage evidence never becomes 'covered'",
  lambda: q35c.coverage_status != "covered")

# A36: open question C7 — which claim amount a '% of claim amount' base means is never presumed
q("Q  A36 C7: a '% of claim amount' base never presumes WHICH claim amount (claimed / assessed / adjusted) — it stays the question",
  lambda: missing(d24b, "claim amount", "claimed", "assessed", "adjusted")
  and not any(m.fact.lower().startswith("the assessed claim amount") for m in d24b.missing_information)
  and not any("fixed at assessment" in n for n in d24b.excess.computation.derivation.notes))

# ═══ P — P6 normalisation: C10 'mixed' and A37 – A43 ═══════════════════════
print("\nP  P6 normalisation (C10 mixed, A37 - A43)")
# C10 — one lattice for a claim made of parts (sections, interests, events): coverage AND admissibility
_C = D.combine
q("P  C10 combine: equal definite parts keep their result",
  lambda: all(_C([r, r]) == r for r in ("covered", "excluded", "not_granted", "prima_facie_admissible", "prima_facie_not_admissible")))
q("P  C10 combine: DIFFERENT definite parts are a known mixture, 'mixed' (covered + excluded, covered + not_granted, "
  "excluded + not_granted, admissible + not admissible)",
  lambda: all(_C(rs) == "mixed" for rs in (["covered", "excluded"], ["covered", "not_granted"], ["excluded", "not_granted"],
                                           ["prima_facie_admissible", "prima_facie_not_admissible"], ["mixed", "covered"])))
q("P  C10 combine: an OPEN part keeps the whole open — covered + requires_confirmation and mixed + requires_confirmation are "
  "requires_confirmation; not_determined wins over both; nothing to combine is not_determined (never a default)",
  lambda: _C(["covered", "requires_confirmation"]) == "requires_confirmation" and _C(["mixed", "requires_confirmation"]) == "requires_confirmation"
  and _C(["mixed", "requires_confirmation", "not_determined"]) == "not_determined" and _C([]) == "not_determined" and _C([None]) == "not_determined")
q("P  C10 'mixed' is a control value of coverage_status / claim_admissibility / admissibility_outcome, documented INTERNAL",
  lambda: all("mixed" in O.values(k) for k in ("coverage_status", "claim_admissibility", "admissibility_outcome"))
  and all("INTERNAL" in O.load()[k]["doc"] for k in ("coverage_status", "claim_admissibility")))
TRNW = pol("inland_transit", [sec("S1", "Inland transit", "marine_transit", "marine_transit", sms=("cargo",))],
           [val("v1", "Cargo sum insured", 5000000, subject_matter="cargo"), ded("vg", "Excess", "Rs 10,000")],
           [prov("i1", "Insuring clause", "insuring_clause", "S1", wording="all risks of loss of or damage to the goods whilst in transit by road"),
            prov("x1", "Theft exclusion", "exclusion", "S1", wording="loss or damage caused by theft or pilferage")])
_fir = src("police_record", "fir.pdf")
_evx = [{"kind": "event", "event": "E1", "event_type": "accident", "source": _fir},
        {"kind": "event", "event": "E2", "event_type": "theft", "source": _fir},
        {"kind": "relation", "relation": "theft_after_event", "from": "E1", "to": "E2"},
        {"kind": "date", "event": "E1", "role": "occurrence", "raw": "2026-05-10", "source": _fir},
        {"kind": "date", "event": "E2", "role": "occurrence", "raw": "2026-05-11", "source": _fir},
        {"kind": "cause", "event": "E1", "text": "the truck overturned on the road", "source": _fir},
        {"kind": "phase", "event": "E1", "phase": "inland_transit", "raw": "in transit", "source": src("claim_form")},
        {"kind": "cause", "event": "E2", "text": "cartons were stolen from the truck during the night", "source": _fir},
        {"kind": "phase", "event": "E2", "phase": "inland_transit", "raw": "in transit", "source": src("claim_form")},
        {"kind": "subject", "event": "E1", "ref": "G", "description": "cargo", "source": src("carrier_document")},
        {"kind": "subject", "event": "E2", "ref": "G", "description": "cargo", "source": _fir}]
p10a = run(TRNW, full(*_evx))
q("P  C10 E1 accident covered + E2 subsequent theft excluded: each event keeps its own result",
  lambda: (ev(p10a, "E1").coverage_status, ev(p10a, "E1").claim_admissibility) == ("covered", "prima_facie_admissible")
  and (ev(p10a, "E2").coverage_status, ev(p10a, "E2").claim_admissibility) == ("excluded", "prima_facie_not_admissible"))
q("P  C10 ... the claim level is the known mixture: coverage AND admissibility 'mixed', never requires_confirmation merely "
  "because the events differ, and no missing fact is invented for it",
  lambda: p10a.coverage_status == "mixed" and p10a.claim_admissibility == "mixed" and adm(p10a, "coverage") == "mixed"
  and adm(p10a, "exclusions") == "mixed" and not p10a.missing_information)
q("P  C10 ... no cross-triggering: the theft exclusion excludes the theft event only; the accident event is untouched by it",
  lambda: excl(ev(p10a, "E1"), "x1").engagement == "not_triggered" and excl(ev(p10a, "E2"), "x1").effect == "excludes"
  and finding(p10a, "SEVERAL_EVENTS"))
q("P  C10 E1 covered + E2 unresolved: requires_confirmation (an open part is never a 'mixed' result)",
  lambda: ev(q27e, "E1").coverage_status == "covered" and q27e.coverage_status == "requires_confirmation")
_iarn = {"sections": [sec("S1", "Section I - Material Damage", "property_damage", sms=("plant_machinery",)),
                      sec("S2", "Section II - Business Interruption", "business_interruption", "business_interruption",
                          status="not_applicable_to_policy")],
         "values": [val("v1", "Plant & Machinery", 200000000, subject_matter="plant_machinery")]}
_mdbi_flood = full({"kind": "subject", "ref": "g", "description": "generator", "source": src("oem_report")},
                   {"kind": "cause", "text": "the generator was damaged by flood", "source": src("claim_form")},
                   {"kind": "date", "role": "occurrence", "raw": "15/06/2026", "source": src("claim_form")},
                   {"kind": "interest", "interest": "material_damage", "occurred": True, "claimed": True, "source": src("claim_form")},
                   {"kind": "interest", "interest": "business_interruption", "occurred": True, "claimed": True,
                    "source": src("claim_form")})
p10b = run(pol("industrial_all_risks", _iarn["sections"], _iarn["values"], [FLOODW]), _mdbi_flood)
q("P  C10 MD covered + BI not granted (its section printed, not insured): each part keeps its result — S1 covered, S2 not "
  "engaged / not granted",
  lambda: (sd(p10b, "S1").engaged, sd(p10b, "S1").coverage) == ("true", "covered")
  and (sd(p10b, "S2").engaged, sd(p10b, "S2").reason_code) == ("false", "SECTION_NOT_INSURED"))
q("P  C10 ... claim level 'mixed' for coverage and admissibility; the claimed-interest input is 'mixed' (BI definitively "
  "carried by no section), never 'ok' and never requires_confirmation",
  lambda: p10b.coverage_status == "mixed" and p10b.claim_admissibility == "mixed" and adm(p10b, "coverage") == "mixed"
  and adm(p10b, "claimed_interest") == "mixed" and not p10b.missing_information)
q("P  C10 ... the SEVERAL_SECTIONS finding names the covered section and the not-granted interest with its reason",
  lambda: any(f.reason_code == "SEVERAL_SECTIONS" and {"S1", "S2"} <= set(f.ids) and "not granted" in f.why
              and "business interruption" in f.why for f in p10b.findings))
p10c = run(pol("industrial_all_risks", _iarn["sections"], _iarn["values"],
               [FLOODW, prov("x2", "Flood exclusion", "exclusion", "S1", wording="loss or damage arising from flood or inundation")]),
           brief("flood_inundation", [("generator", "plant_machinery")], bi="true"))
q("P  C10 MD excluded + BI not granted: coverage 'mixed' (two different definite results) — and with no covered part the "
  "coverage input FAILS: prima facie NOT admissible",
  lambda: sd(p10c, "S1").coverage == "excluded" and p10c.coverage_status == "mixed" and adm(p10c, "coverage") == "fails"
  and p10c.claim_admissibility == "prima_facie_not_admissible")

# A37 — a P4 scope node is read through the same tables as the label it came from
_RD, _GD, _EVS = ded("vR", "Deductible R", "Rs 2,00,000"), ded("vG", "Excess", "Rs 50,000"), ("deductible_label", "scope_wording")
_SE = [rel("deductible_for", "vR", "stage:storage", ev=_EVS), rel("deductible_for", "vR", "stage:erection", ev=_EVS)]
p37a = run(ear([_RD, _GD], [EARW], relations=_SE), brief("fire", WORKS, stage="testing"))
q("P  A37 P4 nodes 'stage:storage' + 'stage:erection' on a TESTING loss: the boundary question (C5) is named, never answered",
  lambda: p37a.excess.status == "requires_confirmation" and set(p37a.excess.candidates) == {"vR", "vG"}
  and "test" in (p37a.excess.missing_fact or ""))
p37b = run(ear([_RD, _GD], [EARW], relations=_SE), brief("fire", WORKS, stage="construction_erection"))
q("P  A37 ... an ERECTION loss meets the 'erection' node (never dropped for not being a literal risk-stage name)",
  lambda: p37b.excess.status == "selected" and p37b.excess.vid == "vR")
_mbn = [rel("deductible_for", "vR", "peril:machinery_breakdown", ev=_EVS)]
p37c = run(ear([_RD, _GD], [EARW], relations=_mbn), brief("mechanical_electrical_breakdown", WORKS, stage="testing"))
p37d = run(ear([_RD, _GD], [EARW], relations=_mbn), brief("fire", WORKS, stage="testing"))
q("P  A37 a peril node in P4's words ('peril:machinery_breakdown') is read through the excess peril table: a breakdown loss "
  "meets it, a fire loss is rejected on the peril",
  lambda: p37c.excess.vid == "vR" and p37d.excess.vid == "vG"
  and any(r.ref == "vR" and r.reason_code == "PERIL_NOT_TRIGGERED" for r in p37d.excess.rejected))
p37e = run(ear([_RD, _GD], [EARW], relations=[rel("deductible_for", "vR", "peril:theft", ev=_EVS)]),
           brief("theft_burglary", WORKS, stage="construction_erection"))
q("P  A37 ... 'peril:theft' meets a theft / burglary loss", lambda: p37e.excess.vid == "vR")
p37f = run(ear([_RD, _GD], [EARW], relations=[rel("deductible_for", "vR", "peril:gremlin_activity", ev=_EVS)]),
           brief("fire", WORKS, stage="construction_erection"))
q("P  A37 a scope node NO table reads is a question naming it (requires_confirmation), never 'no'",
  lambda: p37f.excess.status == "requires_confirmation" and "vR" in p37f.excess.candidates
  and "gremlin" in (p37f.excess.missing_fact or ""))

# A38 — admissibility is never concluded past an input the model does not supply
p38a = run(sfsp([val("v1", "Stock", 40000000, subject_matter="stock")], [FIRE_INS], period=None), brief("fire", [("stock", "stock")]))
p38b = run(sfsp([val("v1", "Stock", 40000000, subject_matter="stock")], [FIRE_INS]), brief("fire", [("stock", "stock")]))
q("P  A38 no policy state in the model: the period input is not_supplied and admissibility stays requires_confirmation, "
  "naming the policy period",
  lambda: p38a.coverage_status == "covered" and adm(p38a, "policy_period") == "not_supplied"
  and p38a.claim_admissibility == "requires_confirmation" and missing(p38a, "policy period"))
q("P  A38 ... the same claim with the period supplied (loss inside it) is prima facie admissible",
  lambda: adm(p38b, "policy_period") == "ok" and p38b.claim_admissibility == "prima_facie_admissible")

# A39 — a stated peril scope is read by kind, never widened into its umbrella groups
_STK = [("stock", "stock")]


def _scoped(scope, peril):
    return run(sfsp2(sscopes={"peril_scope": scope}), brief(peril, _STK))


p39a, p39b = _scoped(["earthquake"], "flood_inundation"), _scoped(["storm"], "flood_inundation")
q("P  A39 a stated 'earthquake' scope never covers a flood, a stated 'storm' scope never covers a flood (a shared acts-of-god "
  "/ STFI umbrella is not a grant): the section is outside its stated scope",
  lambda: all((sd(d, "S1").engaged, sd(d, "S1").reason_code) == ("false", "PERIL_NOT_TRIGGERED") and d.coverage_status == "not_granted"
              for d in (p39a, p39b)))
p39c, p39d = _scoped(["storm"], "cyclone"), _scoped(["flood_inundation"], "flood_inundation")
q("P  A39 ... a loss peril OF the stated kind is inside it (cyclone within storm; flood within flood)",
  lambda: p39c.coverage_status == "covered" and p39d.coverage_status == "covered")
p39e = _scoped(["bursting_overflowing"], "leakage")
q("P  A39 ... a loss peril only POSSIBLY of the stated kind (leakage vs bursting / overflowing) is the wording's question, named",
  lambda: sd(p39e, "S1").coverage == "requires_confirmation" and sd(p39e, "S1").reason_code == "PERIL_MAPPING_AMBIGUOUS"
  and missing(p39e, "stated peril scope"))
_lim39 = val("v7", "Storm damage limit", 5000000, "sublimit", scopes={"peril_scope": ["storm"]})
p39f = run(sfsp2([_lim39], [prov("i1", "Insuring clause", "insuring_clause", "S1",
                                 wording="loss or damage to the stock by fire, storm, tempest, flood or inundation")]), brief("cyclone", _STK))
q("P  A39 a limit stated for 'storm' is never ruled out for a cyclone (a kind of storm)", lambda: sub(p39f, "v7").state != "not_triggered")
_ex39 = ded("vS", "Deductible S", "Rs 5,00,000", scopes={"peril_scope": ["storm"]})
p39g = run(sfsp2([_ex39, ded("vG", "Excess", "Rs 50,000")], [prov("i1", "Insuring clause", "insuring_clause", "S1",
                                                                   wording="loss or damage to the stock by fire, storm, tempest, flood or inundation")]),
           brief("flood_inundation", _STK))
q("P  A39 an excess stated for 'storm' is not a flood excess (rejected on the peril; the general excess governs)",
  lambda: p39g.excess.vid == "vG" and any(r.ref == "vS" and r.reason_code == "PERIL_NOT_TRIGGERED" for r in p39g.excess.rejected))

# A40 — a specific policy word names its specific group ('flood' is not 'storm', 'collision' is not 'derailment')
_FW = prov("i1", "Insuring clause", "insuring_clause", "S1", wording="loss or damage to the property insured by flood or inundation")
p40a, p40b = run(sfsp2(provisions=[_FW]), brief("storm", _STK)), run(sfsp2(provisions=[_FW]), brief("flood_inundation", _STK))
q("P  A40 wording naming flood grants a flood loss, never a storm loss",
  lambda: p40b.coverage_status == "covered" and p40a.coverage_status != "covered")
_IND = val("v9", "Flood cover", None, "cover_indicator", state="no", lt="wording", code=None, raw="NO")
_SW = prov("i1", "Insuring clause", "insuring_clause", "S1", wording="loss or damage to the property insured by fire, storm or tempest")
p40c, p40d = run(sfsp2([_IND], [_SW]), brief("storm", _STK)), run(sfsp2([_IND], [_SW]), brief("flood_inundation", _STK))
q("P  A40 a 'Flood cover: NO' indicator denies a flood loss, never a storm loss the wording grants",
  lambda: p40c.coverage_status == "covered" and (sd(p40d, "S1").engaged, p40d.coverage_status) == ("false", "not_granted"))
_XFL = prov("x1", "Flood exclusion", "exclusion", "S1", wording="loss or damage caused by flood or inundation")
_SFW = prov("i1", "Insuring clause", "insuring_clause", "S1",
            wording="loss or damage to the property insured by fire, storm, tempest, flood or inundation")
p40e, p40f = run(sfsp2(provisions=[_SFW, _XFL]), brief("storm", _STK)), run(sfsp2(provisions=[_SFW, _XFL]), brief("flood_inundation", _STK))
q("P  A40 a flood exclusion excludes a flood loss, never engages a storm loss",
  lambda: excl(p40e, "x1").engagement == "not_triggered" and p40e.coverage_status == "covered"
  and excl(p40f, "x1").effect == "excludes" and p40f.coverage_status == "excluded")
_FX = [ded("vF", "For fire claims", "Rs 2,00,000"), ded("vG", "Excess", "Rs 50,000")]
_EXW = prov("i1", "Insuring clause", "insuring_clause", "S1", wording="loss or damage to the property insured by fire or explosion")
p40g, p40h = run(sfsp2(_FX, [_EXW]), brief("explosion", _STK)), run(sfsp2(_FX, [_EXW]), brief("fire", _STK))
q("P  A40 a fire excess is not an explosion excess (rejected on the peril); it governs a fire loss",
  lambda: p40g.excess.vid == "vG" and any(r.ref == "vF" and r.reason_code == "PERIL_NOT_TRIGGERED" for r in p40g.excess.rejected)
  and p40h.excess.vid == "vF")
_CT = pol("inland_transit", [sec("S1", "Inland transit", "marine_transit", "marine_transit", sms=("cargo",))],
          [val("v1", "Cargo sum insured", 5000000, subject_matter="cargo")],
          [prov("i1", "Insuring clause", "insuring_clause", "S1", wording="loss of or damage to the goods caused by collision of the carrying vehicle")])
p40i = run(_CT, brief("derailment", [("cartons", "cargo")], stage="inland_transit"))
p40j = run(_CT, brief("collision", [("cartons", "cargo")], stage="inland_transit"))
q("P  A40 wording naming collision grants a collision, never a derailment",
  lambda: p40j.coverage_status == "covered" and p40i.coverage_status != "covered")

# A41 — a stated stage scope may leave a BOUNDARY to its wording; a clause's own stated scope outranks the catalogue
def _ear_scoped(scopes, values=(), provisions=(EARW,)):
    s1 = sec("S1", "Section I - Material Damage", "erection_material_damage", sms=("contract_works",))
    s1["scopes"] = scopes
    return pol("erection_all_risks", [s1], [val("v1", "Contract works", 50000000, subject_matter="contract_works")] + list(values),
               list(provisions))


_SB = {"stage_scope": ["construction_erection", "site_storage"], "stage_boundary": ["testing"]}
p41a = run(_ear_scoped(_SB), brief("fire", WORKS, stage="testing"))
q("P  A41 a section's stated stage scope with a BOUNDARY: a loss at the boundary stage is open (WORDING_AMBIGUOUS), its "
  "question named — never covered, never 'not engaged'",
  lambda: (sd(p41a, "S1").engaged, sd(p41a, "S1").reason_code) == ("unknown", "WORDING_AMBIGUOUS")
  and p41a.coverage_status == "requires_confirmation" and missing(p41a, "stated stage scope", "testing"))
p41b = run(_ear_scoped(_SB), brief("fire", WORKS, stage="construction_erection"))
p41c = run(_ear_scoped(_SB), brief("fire", WORKS, stage="operational"))
p41d = run(_ear_scoped({"stage_scope": ["construction_erection", "site_storage"]}), brief("fire", WORKS, stage="testing"))
q("P  A41 ... a stage named literally is inside (covered); a stage beyond scope AND boundary is outside; without a stated "
  "boundary the same testing loss is outside the stated scope",
  lambda: p41b.coverage_status == "covered" and sd(p41c, "S1").reason_code == "STAGE_NOT_TRIGGERED"
  and sd(p41d, "S1").reason_code == "STAGE_NOT_TRIGGERED")
_L41 = val("v5", "Limit for stored materials", 2000000, "sublimit",
           scopes={"stage_scope": ["site_storage"], "stage_boundary": ["storage"]})
p41e, p41f = run(ear([_L41], [EARW]), brief("fire", WORKS, stage="storage")), run(ear([_L41], [EARW]), brief("fire", WORKS, stage="construction_erection"))
q("P  A41 a limit's stated scope with a boundary: a boundary-stage loss is potentially_applicable (WORDING_AMBIGUOUS, named); "
  "beyond it not_triggered; the boundary is kept on the decision's scope",
  lambda: (sub(p41e, "v5").state, sub(p41e, "v5").reason_code) == ("potentially_applicable", "WORDING_AMBIGUOUS")
  and missing(p41e, "stated scope", "storage") and sub(p41f, "v5").state == "not_triggered"
  and sub(p41e, "v5").scope.stage_boundary == ["storage"])
_LC41 = prov("x1", "Location Clause", "limit_clause", wording="limit at any one location before shipment or after discharge")
_LC41["scopes"] = {"stage_scope": ["pre_despatch", "port_warehouse"], "stage_boundary": ["site_storage"]}
_LV41 = val("v6", "Limit as per Location Clause", 3000000, "sublimit", sid=None)
p41g = run(ear([_LV41], [EARW, _LC41]), brief("fire", WORKS, stage="construction_erection"))
p41h = run(ear([_LV41], [EARW, _LC41]), brief("fire", WORKS, stage="site_storage"))
p41i = run(ear([_LV41], [EARW, {k: v for k, v in _LC41.items() if k != "scopes"}]), brief("fire", WORKS, stage="construction_erection"))
q("P  A41 a limit 'as per' a named clause takes that clause's STATED scope: outside it not_triggered (the clause in the "
  "decision's policy ids); at its boundary potentially_applicable",
  lambda: (sub(p41g, "v6").state, sub(p41g, "v6").reason_code) == ("not_triggered", "STAGE_NOT_TRIGGERED")
  and "x1" in sub(p41g, "v6").derivation.policy_ids and sub(p41g, "v6").scope.stage_scope == ["port_warehouse", "pre_despatch"]
  and sub(p41h, "v6").state == "potentially_applicable" and "boundary" in sub(p41h, "v6").trigger)
q("P  A41 ... the same clause WITHOUT a stated scope: the catalogue regime is a candidate only — never 'not_triggered' (C4)",
  lambda: sub(p41i, "v6").state == "potentially_applicable" and "wording-dependent" in sub(p41i, "v6").trigger)
_X41 = ded("vS", "Deductible S", "Rs 3,00,000", scopes={"stage_scope": ["construction_erection"], "stage_boundary": ["testing"]})
p41j = run(ear([_X41, ded("vG", "Excess", "Rs 50,000")], [EARW]), brief("fire", WORKS, stage="testing"))
p41k = run(ear([_X41, ded("vG", "Excess", "Rs 50,000")], [EARW]), brief("fire", WORKS, stage="site_storage"))
q("P  A41 an excess's stated scope with a boundary: a boundary-stage loss is a named question; beyond it the excess is rejected",
  lambda: p41j.excess.status == "requires_confirmation" and "test" in (p41j.excess.missing_fact or "")
  and p41k.excess.vid == "vG" and any(r.ref == "vS" and r.reason_code == "STAGE_NOT_TRIGGERED" for r in p41k.excess.rejected))
q("P  A41 the model refuses a boundary with no stated scope, and a stage named both literally and at the boundary",
  lambda: all(_raises(lambda sc=sc: M.Scopes.from_dict(sc)) for sc in ({"stage_boundary": ["testing"]},
                                                                       {"stage_scope": ["testing"], "stage_boundary": ["testing"]})))

# A42 — placing facts NARROW each other: their stage sets intersect, in any order
_IMP = lambda item, cause: brief("impact", [(item, "contract_works")], stage="unknown", cause=cause)  # noqa: E731
p42a = run(ear(provisions=[EARW]), _IMP("installed transformer, not yet taken over", "crane swing hit the transformer"))
p42b = run(ear(provisions=[EARW]), _IMP("transformer, not yet taken over", "crane swing hit the installed transformer"))
q("P  A42 'installed' + 'not yet taken over': the placing facts intersect inside the site regime — covered, in either order",
  lambda: p42a.coverage_status == "covered" and p42b.coverage_status == "covered"
  and D.claim_context(_IMP("installed transformer, not yet taken over", "x")).position_stages
  == D.claim_context(_IMP("transformer, not yet taken over", "the installed transformer")).position_stages)
p42c = run(ear(provisions=[EARW]), _IMP("transformer, not yet taken over", "crane swing hit the transformer"))
p42d = run(ear(provisions=[EARW]), _IMP("installed transformer", "crane swing hit the transformer"))
q("P  A42 ... either placing fact ALONE still leaves the stage open (A35): requires_confirmation, the stage named",
  lambda: all(d.coverage_status == "requires_confirmation" and missing(d, "stage") for d in (p42c, p42d)))


def _probe_kind():
    """An empty intersection of placing facts decides nothing (a probe kind added to the loaded reference data, then removed)."""
    ps = D.taxonomy()["position_signals"]
    ps["zz_probe_kind"] = {"phrases": ["held at the dockyard"], "stages": ["port_warehouse"]}
    try:
        x = D.claim_context(_IMP("installed transformer held at the dockyard", "crane swing hit it"))
        return x.position is None and not x.position_stages and x.in_conveyance == "unknown" and len(x.position_ids) >= 1
    finally:
        del ps["zz_probe_kind"]


q("P  A42 ... contradictory placing facts (an EMPTY intersection) decide nothing: no position, the stage stays open",
  _probe_kind)
q("P  A42 every placing kind's stages are ontology risk stages; the not-taken-over kind reaches transit (it never places the "
  "property at the site on its own)",
  lambda: all(s in O.values("risk_stage") for k, v in D._entries("position_signals").items() for s in v["stages"])
  and {"inland_transit", "construction_erection"} <= set(D._entries("position_signals")["not_taken_over"]["stages"])
  and "zz_probe_kind" not in D.taxonomy()["position_signals"])

# A43 — an exclusion no concept reads, whose OWN words name the loss peril, is potential — never silently not engaged
_X43 = lambda w, t="Exclusion 7": prov("x1", t, "exclusion", "S1", wording=w)  # noqa: E731
p43a = run(sfsp2(provisions=[_EXW, _X43("loss or damage caused by explosion of any boiler")]), brief("explosion", _STK))
q("P  A43 an uncharacterised exclusion whose wording names the loss peril (explosion): potential, effect for its wording — the "
  "section and the claim require confirmation, the exclusions input is open and the question is named",
  lambda: (excl(p43a, "x1").engagement, excl(p43a, "x1").effect) == ("potential", "unknown_pending_facts")
  and sd(p43a, "S1").coverage == "requires_confirmation" and p43a.coverage_status == "requires_confirmation"
  and adm(p43a, "exclusions") == "requires_confirmation" and missing(p43a, "Exclusion 7", "explosion"))
p43b = run(sfsp2(provisions=[_EXW, _X43("loss or damage caused by explosion of any boiler")]), brief("fire", _STK))
p43c = run(sfsp2(provisions=[_EXW, _X43("loss or damage caused by vermin")]), brief("explosion", _STK))
q("P  A43 ... one naming ANOTHER peril, or none, stays insufficient_facts and does not demote the cover (prima facie)",
  lambda: all(excl(d, "x1").engagement == "insufficient_facts" and d.coverage_status == "covered" for d in (p43b, p43c)))
p43d = run(sfsp2(provisions=[_EXW, prov("x1", "Explosion exclusion", "exclusion", "S1")]), brief("explosion", _STK))
q("P  A43 ... a present exclusion whose TITLE names the loss peril is potential too (its wording decides the effect)",
  lambda: excl(p43d, "x1").engagement == "potential" and excl(p43d, "x1").effect == "unknown_pending_facts")
p43e = run(sfsp2(provisions=[_EXW, _X43("loss or damage caused by explosion of any boiler")]), brief(UNK_PERIL, _STK))
q("P  A43 ... an unknown loss peril never engages it (A25)", lambda: excl(p43e, "x1").engagement == "insufficient_facts")

# ═══ G — golden replay ═══════════════════════════════════════════════════════
print("\nG  golden replay (tools/policy_replay.py)")
_files = RP.golden_files()
_hash = {f: hashlib.sha256(io.open(f, "rb").read()).hexdigest() for f in glob.glob(os.path.join(PG.GOLDEN_DIR, "**", "*.json"), recursive=True)}
RES = [RP.replay(f) for f in _files]
normative = [r for r in RES if r["normative"]]
for r in normative:
    ok(r["result"] in ("PASS", "REVIEW") and not r["unflagged"] and not r["stale_flags"],
       "G  normative %-44s %s" % (r["id"], r["result"] if r["result"] != "FAIL" else
                                  (r["unflagged"] + r["stale_flags"] + r["must_not_infer_failed"] + r["must_not_infer_unchecked"]
                                   + r["uncertainty_failed"])[:3]))
ok(len(normative) == 17 and all(not r["must_not_infer_unchecked"] for r in normative),
   "G  17 normative goldens, every must_not_infer statement machine-checked (none UNCHECKED)")
ok(all(r["result"] == "PASS" for r in normative),
   "G  17 / 17 normative goldens PASS — every definite expectation rests on the golden's OWN policy / claim evidence "
   "(P6 normalisation); none REVIEW, none FAIL")
_reg = RP.review_flags()
ok(set(_reg) == {r["id"] for r in normative if r["result"] == "REVIEW"} and all(not r["stale_flags"] for r in normative)
   and all(len(r["flagged"]) >= len(_reg[r["id"]]) for r in normative if r["id"] in _reg),
   "G  a normative golden is REVIEW only through derivation_review.json, and every listed flag still mismatches (none stale)")
ok(not _reg, "G  the review registry holds no active flag (every expectation of the reopened audit is supported by evidence)")
ok(all(re.match(r"^A\d+$", fl["rule"]) and fl["reason"] and fl["resolve"] for g in _reg.values() for fl in g.values()),
   "G  every review flag names its rule, why the golden's own truth does not support it, and how to resolve it")


def _review_mechanism():
    """The REVIEW verdict stays a working mechanism with an empty registry: a flagged mismatch is REVIEW, an
    unflagged one FAIL, a stale flag FAIL, and a gate (must_not_infer / uncertainty / links) is never flaggable."""
    src = os.path.join(PG.GOLDEN_DIR, "synthetic", "syn_claim_value_trap.json")
    out, saved = {}, RP.REVIEW_PATH
    with tempfile.TemporaryDirectory() as td:
        g = json.load(io.open(src, encoding="utf-8"))
        g["expected_derivation"]["coverage_status"] = "requires_confirmation"       # a derivation mismatch
        gp = os.path.join(td, "golden.json")
        json.dump(g, io.open(gp, "w", encoding="utf-8"))
        g2 = copy.deepcopy(g)
        g2["must_not_infer"] = ["sum insured is 5 crore"]                        # a gate the replay FAILS on (v1 = 5 Cr)
        gp2 = os.path.join(td, "golden_gate.json")
        json.dump(g2, io.open(gp2, "w", encoding="utf-8"))
        reg = os.path.join(td, "review.json")
        try:
            RP.REVIEW_PATH = reg
            for name, fields in (("flagged", ["coverage_status"]), ("stale", ["coverage_status", "claim_admissibility"]),
                                 ("none", [])):
                json.dump({"flags": [{"golden": g["id"], "fields": fields, "rule": "A26", "reason": "r", "resolve": "r"}]
                           if fields else []}, io.open(reg, "w", encoding="utf-8"))
                out[name] = RP.replay(gp)["result"]
            json.dump({"flags": [{"golden": g["id"], "fields": ["coverage_status"], "rule": "A26", "reason": "r",
                                  "resolve": "r"}]}, io.open(reg, "w", encoding="utf-8"))
            out["gate"] = RP.replay(gp2)["result"]
        finally:
            RP.REVIEW_PATH = saved
    return out == {"flagged": "REVIEW", "stale": "FAIL", "none": "FAIL", "gate": "FAIL"}, out


_rm = _review_mechanism()
ok(_rm[0], "G  the REVIEW mechanism still works: flagged mismatch REVIEW, stale flag FAIL, unflagged FAIL, a failed gate "
           "never flaggable %s" % (_rm[1],))
ok(all(not r["must_not_infer_failed"] and not r["uncertainty_failed"] and not r["check_links"] for r in normative),
   "G  no must_not_infer / uncertainty / link gate is ever flagged: all hold on every normative golden")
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
ok(sub(d86, "v6").state != "triggered" and sub(d86, "v7").state != "triggered" and role(d86, "v6") == "limit"
   and role(d86, "v7") == "limit",
   "R  rail / road and air / sea transit limits never primary, and never triggered without evidence of carriage")
ok(role(d86, "v9") == "competitor" and rcode(d86, "v9") == "LIABILITY_NOT_MD", "R  TPL never primary")
ok(all(role(d86, v) == "competitor" and rcode(d86, v) == "ADDON_NOT_PRIMARY_SI" for v in ("v10", "v11", "v12")),
   "R  debris / professional fees / off-site storage remain separate add-on nodes")
ok(sub(d86, "v8").state == "potentially_applicable", "R  the Location Clause is only potentially applicable (wording-dependent)")
ok(missing(d86, "Memo 6", "wording") and d86.excess.vid == "v17", "R  Memo 6 stays missing; the AOG excess governs the flood")
ok(addon(d86, "v14").state == "requires_confirmation" and addon(d86, "v14").dims["claimed"] == "true"
   and addon(d86, "v14").dims["triggered"] == "unknown" and missing(d86, "risk stage on the loss date"),
   "R  the price-rise element is claimed; its trigger (insured damage) waits on the open loss stage (A25 / A35)")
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
# every fixture — incl. the multi-event (A27) and A22-A35 regressions — re-derived from its SERIALISED
# inputs in fresh interpreters under three hash seeds must equal the in-process derivation
_fxh = hashlib.sha256()
for _, _, d in ALL:
    _fxh.update(json.dumps(d.to_dict(), sort_keys=True).encode())
with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as _fh:
    json.dump([(p.to_dict(), c.to_dict()) for p, c, _ in ALL], _fh)
_code2 = ("import sys,json,hashlib;sys.path.insert(0,%r);from backend.policy_engine import derive as D, model as M;"
          "h=hashlib.sha256()\n"
          "for p,c in json.load(open(%r,encoding='utf-8')):\n"
          " h.update(json.dumps(D.derive(M.PolicyModel.from_dict(p),M.ClaimModel.from_dict(c)).to_dict(),sort_keys=True).encode())\n"
          "print(h.hexdigest())" % (_ROOT, _fh.name))
_fouts = {subprocess.run([sys.executable, "-c", _code2], capture_output=True, text=True,
                         env=dict(os.environ, PYTHONHASHSEED=seed, PYTHONPATH=_ROOT)).stdout.strip() for seed in ("1", "7", "123")}
os.unlink(_fh.name)
ok(_fouts == {_fxh.hexdigest()} and any(d.events for _, _, d in ALL),
   "J  deterministic: all %d fixture derivations (multi-event included) identical under three hash seeds and in-process" % len(ALL))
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
ok(all(m.startswith("backend.policy_engine") or m in ("__future__", "copy", "io", "json", "os", "re", "dataclasses", "functools", "typing")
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
