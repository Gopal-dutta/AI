"""P0A / P0A.1 — policy golden specification: ontology + golden schema + validator.

Offline. Imports nothing from backend/ and opens no socket.

  A  ontology integrity: control vocabulary closed, domain vocabulary open, canonical
     value_concept list, derivation roles and derived states kept out of value_concept
     and out of source_type, no case literals
  B  golden.schema.json resolves: every x-ontology key exists, valid Draft 2020-12
  C  every golden on disk validates (examples/, synthetic/, cases/)
  D  every rule the spec promises REJECTS its violation
  E  unseen domain vocabulary stays parseable (recognition 'unknown'), control does not
  F  the P0B corpus: coverage, scenario variance, scorecard
  G  the golden-sufficiency guard (P6 normalisation): a NORMATIVE golden asserts a definite contractual
     result only with evidence of the kind it needs in its OWN policy / claim truth — never a family name
  Z  zero network, zero backend imports

    venv\\Scripts\\python.exe tools\\test_policy_golden_spec.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import glob
import io
import json
import os
import re
import socket
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")


def _boom(*a, **k):
    raise AssertionError("network access attempted — this suite must be offline")


socket.socket.connect = _boom
socket.socket.connect_ex = _boom
socket.create_connection = _boom

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import policy_golden as PG  # noqa: E402
import jsonschema  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


ONTO = PG.load_ontology()
SCHEMA = PG.resolved_schema(ONTO)
GOLDEN_FILES = sorted(
    p for sub in ("examples", "synthetic", "cases")
    for p in glob.glob(os.path.join(PG.GOLDEN_DIR, sub, "*.json"))
    if not os.path.basename(p).startswith("policy_"))      # shared policy-truth files
RESOLVED = PG.load_golden(os.path.join(PG.GOLDEN_DIR, "examples", "ex_resolved_sfsp_stock_fire.json"))
UNCERTAIN = PG.load_golden(os.path.join(PG.GOLDEN_DIR, "examples", "ex_uncertain_base_vs_extension_si.json"))


def errs(g):
    return PG.validate(g, ONTO, SCHEMA)


def rejects(g, label, needle=""):
    e = errs(g)
    hit = bool(e) and (not needle or any(needle in x for x in e))
    ok(hit, label + ("" if hit else "  -> errors: %s" % (e[:3] or "none")))


def accepts(g, label):
    e = errs(g)
    ok(not e, label + ("" if not e else "  -> %s" % e[:3]))


# ═══ A — ontology integrity ═════════════════════════════════════════════════
print("\nA  policy_ontology.json")
_snake = re.compile(r"^[a-z][a-z0-9_]*$|^[A-Z][A-Z0-9_]*$")
for key, ent in ONTO.items():
    vals = ent["values"]
    ok(len(vals) == len(set(vals)) and all(_snake.match(v) for v in vals),
       "A  %s: unique, snake/upper case" % key)
    ok(ent.get("kind") in ("control", "domain") and ent.get("doc"), "A  %s declares kind + doc" % key)

DOMAIN = {"program_family", "section_family", "subject_matter", "property_category", "location_type",
          "coverage_basis", "valuation_basis", "aggregation_basis", "document_subrole",
          "temporal_trigger", "risk_stage", "normalized_peril", "expense_head",
          "claim_event_type"}                                   # P5: what kind of event claim evidence describes
_dom = {k for k, e in ONTO.items() if e["kind"] == "domain"}
ok(_dom == DOMAIN, "A  domain (open) vocabulary is exactly %s" % sorted(DOMAIN))
MUST_CLOSE = {"value_concept", "limit_type", "value_state", "coverage_status", "claim_admissibility",
              "derivation_role", "addon_state", "reference_resolution", "confidence", "source_type",
              "derivation_method", "reason_code", "insuring_status", "section_interest", "document_role"}
ok(MUST_CLOSE <= {k for k, e in ONTO.items() if e["kind"] == "control"},
   "A  control semantics are closed: %s" % sorted(MUST_CLOSE))

CANON = ["policy_si", "si_component", "declared_value", "sublimit", "addon_limit",
         "liability_limit", "deductible", "premium_tax", "invoice_value",
         "replacement_value", "market_value", "claim_value", "assessed_value",
         "cover_indicator", "unknown"]
ok(ONTO["value_concept"]["values"] == CANON, "A  value_concept is exactly the canonical list")
ok(not set(ONTO["derivation_role"]["values"]) & set(CANON),
   "A  no derivation role is a value_concept (operative_primary is a role only)")
_never = set(ONTO["never_operative_primary"]["values"])
ok(_never <= set(CANON) and not _never & {"policy_si", "declared_value"},
   "A  never_operative_primary excludes policy_si / declared_value")
ok(set(ONTO["policy_side_concepts"]["values"]) <= set(CANON), "A  policy_side_concepts ⊂ value_concept")
ok(set(ONTO["source_type"]["values"]) == {"policy_document", "endorsement", "claim_document",
                                          "website_api", "user_manual", "system_default", "unknown"},
   "A  source_type answers WHERE only (no derived states)")
ok(not set(ONTO["source_type"]["values"]) & set(ONTO["derivation_method"]["values"]),
   "A  source_type and derivation_method share no value")
ok("claim_policy_derivation" in ONTO["derivation_method"]["values"],
   "A  claim_policy_derivation is a derivation METHOD")
ok(ONTO["claim_admissibility"]["values"] == ["prima_facie_admissible", "prima_facie_not_admissible",
                                             "requires_confirmation", "not_determined", "mixed"],
   "A  admissibility is prima facie; not_admissible no longer exists; 'mixed' is the C10 known mixture")
ok(all("mixed" in ONTO[k]["values"] for k in ("coverage_status", "claim_admissibility", "admissibility_outcome"))
   and all("INTERNAL" in ONTO[k]["doc"] for k in ("coverage_status", "claim_admissibility")),
   "A  C10: coverage / admissibility / an admissibility input can be a KNOWN mixture, documented as internal (P7 words it)")
for key in ("operative_value_status", "excess_status", "sublimit_state", "coverage_status",
            "claim_admissibility", "addon_state"):
    ok("not_determined" in ONTO[key]["values"], "A  %s distinguishes not_determined" % key)
for code in ("DIFFERENT_INTEREST", "DIFFERENT_SECTION", "SI_COMPONENT", "SUBLIMIT_NOT_PRIMARY_SI",
             "ADDON_NOT_PRIMARY_SI", "LIABILITY_NOT_MD", "STAGE_NOT_TRIGGERED", "PERIL_NOT_TRIGGERED",
             "NOT_CLAIMED", "NOT_SUPPORTED", "REFERENCE_UNRESOLVED", "ITEM_MATCH_UNRESOLVED",
             "SI_CONFLICT", "WORDING_AMBIGUOUS"):
    ok(code in ONTO["reason_code"]["values"], "A  reason_code %s defined" % code)
ok(set(ONTO["currency_status"]["values"]) == {"explicit", "unknown"}, "A  currency: explicit or unknown")
ok(not set(ONTO["claim_amount_kind"]["values"]) & set(ONTO["policy_side_concepts"]["values"])
   and set(ONTO["confirming_source_categories"]["values"]) <= set(ONTO["claim_source_category"]["values"])
   and "confirmed" not in ONTO["cause_status"]["values"],
   "A  P5 claim vocabularies: no claim amount kind is policy-side; only OEM / RCA sources confirm a cause")
_raw = io.open(PG.ONTOLOGY_PATH, encoding="utf-8").read()
ok(not re.search(r"\d{5,}|AKG|/26-27/", _raw), "A  no case literal in the ontology")

# ═══ B — schema ═════════════════════════════════════════════════════════════
print("\nB  golden.schema.json")
_sraw = io.open(PG.SCHEMA_PATH, encoding="utf-8").read()
_refs = set(re.findall(r'"x-ontology":\s*"([a-z_]+)"', _sraw))
ok(_refs and _refs <= set(ONTO), "B  every x-ontology key exists (%d keys)" % len(_refs))


def _has_marker(n):
    if isinstance(n, dict):
        return "x-ontology" in n or any(_has_marker(v) for v in n.values())
    return isinstance(n, list) and any(_has_marker(v) for v in n)


ok(not _has_marker(SCHEMA), "B  resolved schema carries no unresolved marker")
try:
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    ok(True, "B  resolved schema is a valid Draft 2020-12 schema")
except jsonschema.SchemaError as e:
    ok(False, "B  resolved schema is a valid Draft 2020-12 schema: %s" % e.message)

# ═══ C — every golden on disk validates ═════════════════════════════════════
print("\nC  goldens on disk")
ok(len(GOLDEN_FILES) >= 2, "C  goldens found: %d" % len(GOLDEN_FILES))
for p in GOLDEN_FILES:
    e = errs(PG.load_golden(p))
    ok(not e, "C  %s validates%s" % (os.path.relpath(p, PG.GOLDEN_DIR), "" if not e else ": %s" % e[:3]))
ok(UNCERTAIN["expected_derivation"]["operative_value"]["status"] == "conflict_unresolved",
   "C  the uncertainty example expects conflict_unresolved")

# ═══ D — each promised rule rejects its violation ═══════════════════════════
print("\nD  violations are rejected")
V0 = lambda g: g["policy_truth"]["values"][0]  # noqa: E731

g = copy.deepcopy(RESOLVED); V0(g)["value_concept"] = "primary_si"
rejects(g, "D  out-of-ontology value_concept ('primary_si')", "value_concept")
g = copy.deepcopy(RESOLVED); V0(g)["currency"] = {"code": "INR", "status": "explicit", "evidence": None}
rejects(g, "D  explicit currency without evidence (a defaulted INR)", "currency")
g = copy.deepcopy(UNCERTAIN); V0(g)["currency"] = {"code": "INR", "status": "unknown", "evidence": None}
rejects(g, "D  unknown currency that still carries a code", "currency")
g = copy.deepcopy(RESOLVED)
V0(g)["currency"] = {"code": "INR", "status": "explicit", "evidence": {"page": 1}, "source": "default"}
rejects(g, "D  currency 'source' default key", "source")
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["applicable_section"] = "S1"
rejects(g, "D  singular applicable_section", "applicable_section")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["values"][1]["derivation_role"] = "operative_primary"
rejects(g, "D  derivation_role stored on a policy value", "derivation_role")

# provenance: WHERE vs HOW
g = copy.deepcopy(RESOLVED); V0(g)["origin"]["source_type"] = "derived_deterministically"
rejects(g, "D  a derived state used as an origin source_type", "source_type")
g = copy.deepcopy(RESOLVED); V0(g)["origin"]["source_type"] = "model_classified"
rejects(g, "D  'model_classified' used as an origin source_type", "source_type")
g = copy.deepcopy(RESOLVED); V0(g)["derivation"] = {"method": "arithmetic"}
rejects(g, "D  a derived record without input evidence references", "inputs")
g = copy.deepcopy(RESOLVED); V0(g)["derivation"] = {"method": "arithmetic", "inputs": ["v1", "v2"], "confidence": "high"}
accepts(g, "D  (control) a derived record naming its inputs is accepted")

# admissibility + resolution vocabulary
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["claim_admissibility"] = "not_admissible"
rejects(g, "D  absolute 'not_admissible' (must be prima_facie_not_admissible)", "claim_admissibility")
g = copy.deepcopy(RESOLVED)
g["expected_derivation"]["operative_value"] = {"status": "requires_confirmation", "vids": [], "reason_code": "FACT_MISSING"}
rejects(g, "D  requires_confirmation without the missing fact")
g["expected_derivation"]["operative_value"]["missing_fact"] = "which stock block burnt"
accepts(g, "D  (control) requires_confirmation naming the missing fact")
g = copy.deepcopy(RESOLVED)
g["expected_derivation"]["operative_value"] = {"status": "not_determined", "vids": [], "reason_code": "WORDING_AMBIGUOUS"}
accepts(g, "D  (control) not_determined needs no missing fact (the contract itself is indeterminate)")

# reason codes
g = copy.deepcopy(RESOLVED); del g["expected_derivation"]["addons"][0]["reason_code"]
rejects(g, "D  a 'why' without its stable reason_code", "reason_code")
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["addons"][0]["reason_code"] = "NOT_RELEVANT"
rejects(g, "D  an out-of-ontology reason_code", "reason_code")

# claim-side values never become policy values
g = copy.deepcopy(RESOLVED); V0(g)["origin"] = {"source_type": "claim_document", "document_id": "claim_form.pdf", "page": 1}
rejects(g, "D  a policy_si grounded only in a claim document", "source_type")
g = copy.deepcopy(RESOLVED); V0(g)["origin"] = {"source_type": "website_api"}
rejects(g, "D  a policy_si grounded only in the website API", "source_type")
g = copy.deepcopy(RESOLVED); g["claim_truth"]["values"][0]["value_concept"] = "policy_si"
rejects(g, "D  a claim-side amount classified policy_si", "value_concept")
g = copy.deepcopy(RESOLVED); g["claim_truth"]["values"][0]["origin"]["source_type"] = "policy_document"
rejects(g, "D  a claim-side amount attributed to a policy source", "source_type")

# endorsement effects
_rel = {"type": "modifies", "source": "v4", "target": "v3", "strength": "strong"}
g = copy.deepcopy(UNCERTAIN); g["policy_truth"]["relations"].append(dict(_rel, evidence=["same_policy_number", "later_document_date"]))
rejects(g, "D  a strong 'modifies' from same policy number + later date alone", "effective")
g = copy.deepcopy(UNCERTAIN); g["policy_truth"]["relations"].append(dict(
    _rel, effective={"from": "2026-02-19"}, scope_match="unproven", wording_support="revised sum insured"))
rejects(g, "D  a strong 'modifies' whose scope match is unproven", "confirmed")
g = copy.deepcopy(UNCERTAIN); g["policy_truth"]["relations"].append(dict(
    _rel, type="supersedes", effective={"from": "2026-02-19"}, scope_match="confirmed", wording_support=""))
rejects(g, "D  a strong 'supersedes' with no modifying wording", "wording_support")
g = copy.deepcopy(UNCERTAIN); g["policy_truth"]["relations"].append(dict(
    _rel, target="v99", effective={"from": "2026-02-19"}, scope_match="confirmed", wording_support="x"))
rejects(g, "D  an effect whose target does not exist", "v99")
g = copy.deepcopy(UNCERTAIN); g["policy_truth"]["relations"].append(dict(
    _rel, effective={"from": "2026-02-19", "to": "2027-01-31"}, scope_match="confirmed",
    wording_support="the sum insured under Section I is revised to"))
accepts(g, "D  (control) a fully evidenced strong 'modifies' is accepted")

# section presence is not cover
g = copy.deepcopy(RESOLVED); g["policy_truth"]["sections"][0]["insuring_status"] = "zero_si"
rejects(g, "D  an engaged section whose insuring_status is zero_si", "not cover")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["sections"][0]["insuring_status"] = "optional_not_selected"
rejects(g, "D  an engaged section that is optional_not_selected", "not cover")
g = copy.deepcopy(RESOLVED); del g["policy_truth"]["sections"][0]["heading_present"]
rejects(g, "D  a section without heading_present", "heading_present")

# carried over from P0A
g = copy.deepcopy(UNCERTAIN); del g["expected_uncertain"]
rejects(g, "D  uncertainty golden without expected_uncertain", "expected_uncertain")
g = copy.deepcopy(UNCERTAIN); g["expected_derivation"]["derivation_roles"].append(
    {"vid": "v5", "role": "operative_primary", "reason_code": "MEASURES_DAMAGED_INTEREST"})
rejects(g, "D  a liability_limit as operative_primary", "cannot be")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["values"][2]["value_concept"] = "policy_si"
g["expected_derivation"]["derivation_roles"][1] = {"vid": "v3", "role": "operative_primary", "reason_code": "MEASURES_DAMAGED_INTEREST"}
rejects(g, "D  a must_never_be_primary_si label as operative_primary", "must_never_be_primary_si")
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["operative_value"]["vids"] = ["v1", "v2"]
rejects(g, "D  a 'resolved' operative value naming two values")
g = copy.deepcopy(UNCERTAIN); g["expected_derivation"]["operative_value"]["vids"] = ["v3"]
rejects(g, "D  a 'conflict_unresolved' operative value naming one value")
g = copy.deepcopy(RESOLVED)
g["expected_derivation"]["excess"] = {"status": "requires_confirmation", "candidates": ["v5"]}
rejects(g, "D  requires_confirmation excess without two candidates and the missing fact")
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["addons"][0]["state"] = "not_applicable"
rejects(g, "D  a binary 'not_applicable' add-on state", "state")
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["operative_value"]["vids"] = ["v99"]
rejects(g, "D  an operative value id that does not exist", "v99")

# evidence fields a golden states its grants / scopes / claim facts with (P6 normalisation)
_ins = lambda g: next(x for x in g["policy_truth"]["provisions"] if x["provision_type"] == "insuring_clause")  # noqa: E731
g = copy.deepcopy(RESOLVED); _ins(g)["wording_status"] = "referenced_unavailable"
rejects(g, "D  a provision whose wording is referenced but unavailable cannot carry wording")
g = copy.deepcopy(RESOLVED); _ins(g)["wording"] = ""
rejects(g, "D  an empty wording string", "wording")
g = copy.deepcopy(RESOLVED); _ins(g)["scopes"] = {"stage_boundary": ["site_storage"]}
rejects(g, "D  a stage boundary without the stated stage scope it is the edge of", "stage_scope")
g = copy.deepcopy(RESOLVED); _ins(g)["scopes"] = {"stage_scope": ["pre_despatch"], "stage_boundary": ["site_storage"]}
accepts(g, "D  (control) a stated stage scope with its boundary")
g = copy.deepcopy(RESOLVED); _ins(g)["scopes"] = {"peril_scope": ["fire"], "stage_scope": ["not_a_stage"]}
rejects(g, "D  a stated scope names ontology terms (bare unseen stage)", "stage_scope")
g = copy.deepcopy(RESOLVED); _ins(g)["scopes"] = {"stated_by_family": ["fire"]}
rejects(g, "D  scopes carry only the model's scope dimensions", "stated_by_family")
_fact = {"interest": "business_interruption", "occurred": "false",
         "sources": [{"category": "claim_form", "document_id": "claim.pdf", "page": 1}]}
g = copy.deepcopy(RESOLVED); g["claim_truth"]["interests"] = [dict(_fact)]
accepts(g, "D  (control) a claim interest fact with its claim source")
g = copy.deepcopy(RESOLVED); g["claim_truth"]["interests"] = [dict(_fact, sources=[])]
rejects(g, "D  a claim interest fact without a source", "sources")
g = copy.deepcopy(RESOLVED); g["claim_truth"]["interests"] = [dict(_fact, sources=[{"category": "claim_form"}])]
rejects(g, "D  a claim source naming neither a document nor a quote", "interests")
g = copy.deepcopy(RESOLVED)
g["claim_truth"]["interests"] = [dict(_fact, sources=[dict(_fact["sources"][0], source_type="policy_document")])]
rejects(g, "D  a claim fact sourced from the policy", "source_type")
g = copy.deepcopy(RESOLVED); g["claim_truth"]["interests"] = [dict(_fact, occurred="probably")]
rejects(g, "D  a claim interest fact is tri-state", "occurred")

# ═══ E — domain open, control closed ════════════════════════════════════════
print("\nE  unseen vocabulary")
g = copy.deepcopy(RESOLVED)
g["policy_truth"]["program_family"] = {"value": "renewable_energy_package", "recognition": "unknown"}
g["policy_truth"]["recognition_level"] = "unknown_family_known_interest"
g["policy_truth"]["sections"][0]["family"] = {"value": "battery_storage_damage", "recognition": "unknown"}
g["policy_truth"]["values"][1]["subject_matter"] = {"value": "battery_energy_storage_system", "recognition": "unknown"}
g["policy_truth"]["values"][1]["property_category"] = {"value": "electrolyser", "recognition": "unknown"}
g["policy_truth"]["values"][0]["aggregation_basis"] = {"value": "any_one_string", "recognition": "unknown"}
g["claim_truth"]["normalized_peril"] = {"value": "thermal_runaway", "recognition": "unknown"}
g["claim_truth"]["risk_stage"] = {"value": "grid_synchronisation", "recognition": "unknown"}
_e = errs(g)
ok(not [x for x in _e if not x.startswith("sufficiency: ")],
   "E  unseen program / section family / subject matter / asset / basis / peril / stage parse  -> %s"
   % [x for x in _e if not x.startswith("sufficiency: ")][:3])
ok(any("unknown cause is never covered" in x for x in _e),
   "E  ... and an unseen peril is never evidence: the guard refuses 'covered' for a peril no wording names")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["values"][1]["subject_matter"] = "battery_energy_storage_system"
rejects(g, "E  an unseen domain value must say recognition 'unknown' (not a bare string)", "subject_matter")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["values"][1]["subject_matter"] = {"value": "stock", "recognition": "unknown"}
rejects(g, "E  a LISTED value written as unknown", "write it plainly")
g = copy.deepcopy(RESOLVED); V0(g)["value_concept"] = {"value": "new_money_thing", "recognition": "unknown"}
rejects(g, "E  control vocabulary (value_concept) does not accept unknown terms", "value_concept")

# policy_truth_ref (scenario goldens share one policy truth)
with tempfile.TemporaryDirectory() as td:
    json.dump(RESOLVED["policy_truth"], io.open(os.path.join(td, "policy_x.json"), "w", encoding="utf-8"))
    sg = {k: v for k, v in RESOLVED.items() if k != "policy_truth"}
    sg["policy_truth_ref"] = "policy_x.json"
    json.dump(sg, io.open(os.path.join(td, "scenario.json"), "w", encoding="utf-8"))
    accepts(PG.load_golden(os.path.join(td, "scenario.json")), "E  policy_truth_ref is inlined and validates")

# ═══ F — P0B corpus: coverage, scenario variance, scorecard ════════════════
print("\nF  P0B corpus")
_all = {os.path.basename(p): PG.load_golden(p) for p in GOLDEN_FILES}
_real = [g for g in _all.values() if g["kind"] == "real"]
ok(len(_real) >= 7, "F  real-case goldens: %d" % len(_real))
ok(all(g.get("review", {}).get("status") in ("draft", "confirmed") for g in _real), "F  every real golden carries a review status")
_mce = [g for n, g in _all.items() if n.startswith("syn_mce_")]
_sig = {json.dumps([sorted((s["sid"], s["role"]) for s in g["expected_derivation"]["applicable_sections"]),
                    g["expected_derivation"]["operative_value"]["status"],
                    (g["expected_derivation"].get("excess") or {}).get("vid"),
                    (g["expected_derivation"].get("excess") or {}).get("status"),
                    g["expected_derivation"]["claim_admissibility"]]) for g in _mce}
ok(len(_mce) >= 6 and len(_sig) == len(_mce),
   "F  the %d MCE scenarios on ONE policy all expect different derivations" % len(_mce))
_unc = {g["expected_derivation"]["operative_value"]["status"] for g in _all.values() if g["uncertainty"]}
_unc |= {(g["expected_derivation"].get("excess") or {}).get("status") for g in _all.values() if g["uncertainty"]}
ok({"conflict_unresolved", "item_unresolved", "requires_confirmation"} <= _unc,
   "F  uncertainty goldens cover conflict_unresolved, item_unresolved, requires_confirmation")
_pkg = _all.get("syn_package_theft.json")
ok(_pkg and {s["insuring_status"] for s in _pkg["policy_truth"]["sections"]} >= {"zero_si", "optional_not_selected", "granted"}
   and all(s["heading_present"] for s in _pkg["policy_truth"]["sections"]),
   "F  package fixture: every heading printed; zero-SI, not-selected and granted sections coexist")
_trap = _all.get("syn_claim_value_trap.json")
ok(_trap and all(v["value_concept"] not in ONTO["policy_side_concepts"]["values"] for v in _trap["claim_truth"]["values"])
   and _trap["expected_derivation"]["operative_value"]["vids"] == ["v1"],
   "F  claim-value trap: larger claim-side 'sum' figures stay claim-side; the policy value is operative")

import policy_scorecard as SC  # noqa: E402
_rows = [{"list": "sum_insured_rows", "label": "Stocks - Finished Goods", "raw": "7,00,00,000", "amount": 70000000.0, "doc": "x"},
         {"list": "sum_insured_rows", "label": "Total Sum Insured", "raw": "12,00,00,000", "amount": 120000000.0, "doc": "x"}]
_pr = {"si": [{"label": "Total Sum Insured", "amount": 120000000.0}], "excess": "", "addons": [], "profile": "engineering"}
_r = SC.score(RESOLVED, _rows, _pr)
ok(_r["extraction"]["values_found"] == "2/5" and _r["derivation"]["operative_printed"] is False
   and _r["derivation"]["banned_printed"] == ["Total Sum Insured"],
   "F  scorecard: counts found values, detects a missing operative value and a banned label printed")
ok(SC.score(UNCERTAIN, None, {"si": [{"label": "x", "amount": 1.0}], "excess": "", "addons": [], "profile": ""})
   ["derivation"]["nothing_auto_printed_when_uncertain"] is False,
   "F  scorecard: printing anything on an unresolved conflict fails")
_draft = dict(_real[0], review=dict(_real[0]["review"], status="draft"))
_conf = dict(_real[0], review=dict(_real[0]["review"], status="confirmed"))
ok(SC.score(_draft, None, None)["normative"] is False and SC.score(_conf, None, None)["normative"] is True
   and SC.score(RESOLVED, None, None)["normative"] is (RESOLVED["kind"] == "synthetic"),
   "F  scorecard: a DRAFT real golden is advisory, never normative; only a confirmed one is")
_base = json.load(io.open(os.path.join(PG.GOLDEN_DIR, "baseline_v1.json"), encoding="utf-8"))
_status = {g["id"]: g["review"]["status"] for g in _real}
ok(_base and all(b.get("review_status") == _status.get(b["id"]) and b.get("normative") is (_status.get(b["id"]) == "confirmed")
                 for b in _base),
   "F  baseline_v1.json labels every case with its golden's review status (drafts not normative)")

# ═══ G — the golden-sufficiency guard (P6 normalisation) ════════════════════
print("\nG  golden sufficiency")
_norm_g = [g for g in _all.values() if PG.normative(g)]
ok(len(_norm_g) >= 17 and not [g["id"] for g in _norm_g if PG.sufficiency_errors(g, ONTO)],
   "G  every normative golden on disk (%d) carries the evidence its definite results need" % len(_norm_g))
_G = lambda name: copy.deepcopy(_all[name])  # noqa: E731


def refused(g, label, needle):
    e = [x for x in errs(g) if x.startswith("sufficiency: ")]
    hit = any(needle in x for x in e)
    ok(hit, label + ("" if hit else "  -> %s" % (e[:3] or errs(g)[:3] or "accepted")))


def _drop_insuring(g, sid=None):
    g["policy_truth"]["provisions"] = [x for x in g["policy_truth"]["provisions"]
                                       if not (x["provision_type"] == "insuring_clause" and sid in (None, x.get("sid")))]
    return g


_NOGRANT = "rests on no grant evidence"
# grant — the policy's own evidence, never its family name
refused(_drop_insuring(copy.deepcopy(RESOLVED)),
        "G  'covered' on a fire-policy FAMILY name alone (insuring wording removed)", _NOGRANT)
g = copy.deepcopy(RESOLVED); _ins(g)["wording"] = "The insurers will indemnify the insured against loss or damage by burglary."
refused(g, "G  'covered' on insuring wording that names another peril", _NOGRANT)
g = copy.deepcopy(RESOLVED)
_ins(g)["wording"] = "The insurers will indemnify the insured against physical loss or damage to the stock, excluding loss caused by fire."
refused(g, "G  wording read literally: a peril named only after an exclusion marker is not granted", _NOGRANT)
g = copy.deepcopy(RESOLVED); _ins(g)["wording_status"] = "referenced_unavailable"; del _ins(g)["wording"]
refused(g, "G  referenced-but-unavailable insuring wording grants nothing", _NOGRANT)
g = copy.deepcopy(RESOLVED); _ins(g)["origin"] = {"source_type": "claim_document", "document_id": "claim.pdf", "page": 1}
refused(g, "G  insuring wording quoted in a CLAIM document is not policy evidence", _NOGRANT)
refused(_drop_insuring(_G("syn_mce_D_testing_failure.json"), "S1"),
        "G  an indicator naming OTHER perils (an STFI 'YES') never grants a breakdown loss", _NOGRANT)
refused(_drop_insuring(_G("syn_mce_A_inland_transit.json"), "S3"),
        "G  a transit section's family name never grants a transit loss", _NOGRANT)
refused(_drop_insuring(_G("syn_mce_E_third_party.json"), "S2"),
        "G  a liability section's family name never grants a liability loss", _NOGRANT)
g = copy.deepcopy(RESOLVED); g["claim_truth"]["normalized_peril"] = "unknown"
refused(g, "G  'covered' for an unknown cause", "unknown cause is never covered")
g = copy.deepcopy(RESOLVED); del g["policy_truth"]["state"]
refused(g, "G  prima facie admissibility past a policy period the golden does not supply", "policy period")
# stage — never answered silently (A35), a named clause's own stated scope (C4 / C5 stay open)
g = _G("syn_mce_G_excess_requires_confirmation.json"); g["claim_truth"]["affected"][0]["item"] = "installed transformer"
refused(g, "G  site-regime cover 'covered' with the loss stage unstated and nothing placing the property", "A35")
g = _G("syn_mce_G_excess_requires_confirmation.json"); g["claim_truth"]["affected"][0]["item"] = "transformer, not yet taken over"
g["claim_truth"]["reported_cause"] = "crane swing hit the transformer"
refused(g, "G  one placing fact whose stages exceed the regime (not yet taken over) does not answer the stage", "A35")
g = _G("syn_mce_C_flood_erected.json")
_lc = next(x for x in g["policy_truth"]["provisions"] if x["provision_type"] == "limit_clause")
del _lc["wording"], _lc["scopes"]
refused(g, "G  a limit 'as per' a clause whose wording / stated scope is absent (catalogue regime only)", "catalogue regime is a candidate only")
g = _G("syn_mce_C_flood_erected.json"); g["claim_truth"]["risk_stage"] = "unknown"
refused(g, "G  a stage-specific limit result with the loss stage unknown", "stated loss stage")
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["section_decisions"][0].update(engaged="false", reason_code="STAGE_NOT_TRIGGERED")
refused(g, "G  a section 'outside its stage scope' with no stated stage scope", "outside its stage scope")
# negative results — a stated fact, never an unknown (A25)
g = _G("syn_mce_F_alop_only.json"); del g["claim_truth"]["interests"]
refused(g, "G  'not_granted' with the material-damage fact unstated (an unknown is never a 'no')", "coverage 'not_granted'")
g = _G("syn_package_fire.json")
for _x in g["policy_truth"]["provisions"]:
    _x.pop("scopes", None)
refused(g, "G  'not_granted' where a granted section's peril scope is not stated", "section S2 has no stated negating fact")
# liability / consequential — a stated loss of that interest
g = _G("syn_mce_E_third_party.json"); g["claim_truth"]["third_party_damage"] = "unknown"
g["claim_truth"]["affected"] = [{"item": "crane boom", "subject_matter": "plant_machinery"}]
refused(g, "G  a liability section responding to an unstated third-party loss", "STATED third-party loss")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["sections"][1]["insuring_status"] = "granted"
g["expected_derivation"]["applicable_sections"].append({"sid": "S2", "interest": "business_interruption", "role": "consequential"})
refused(g, "G  a consequential section responding to an unstated interruption", "STATED interruption")
# exclusions / warranties — wording and observed facts, never presence alone
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["exclusions"][0]["effect"] = "excludes"
refused(g, "G  a definite exclusion effect without the exclusion's wording", "exclusion's own wording")
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["coverage_status"] = "excluded"
refused(g, "G  coverage 'excluded' with no exclusion expected to exclude", "whose effect is 'excludes'")
g = copy.deepcopy(RESOLVED); g["claim_truth"]["normalized_peril"] = "unknown"
g["expected_derivation"].update(coverage_status="requires_confirmation", claim_admissibility="requires_confirmation")
refused(g, "G  a definite exclusion engagement with the cause unknown", "definite engagement")
_W = {"pid": "x9", "title": "Storage warranty", "provision_type": "warranty", "wording_status": "present", "sid": "S1",
      "origin": {"source_type": "policy_document", "document_id": "synthetic_schedule.pdf", "page": 3},
      "wording": "Warranted that stock is stored at least 15 cm above floor level."}
for _comp, _needle in (("breached", "never inferred"), ("verified", "OBSERVED claim fact")):
    g = copy.deepcopy(RESOLVED); g["policy_truth"]["provisions"].append(dict(_W))
    g["expected_derivation"]["warranties"] = [{"pid": "x9", "present": True, "applicable": "unknown", "compliance": _comp,
                                               "consequence_known": True}]
    refused(g, "G  a warranty expected '%s'" % _comp, _needle)
g = copy.deepcopy(RESOLVED); g["policy_truth"]["provisions"].append({k: v for k, v in _W.items() if k != "wording"})
g["expected_derivation"]["warranties"] = [{"pid": "x9", "present": True, "applicable": "unknown", "compliance": "unknown",
                                           "consequence_known": True}]
refused(g, "G  a warranty's consequence 'known' without its wording", "known consequence")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["provisions"].append(dict(_W, wording_status="referenced_unavailable"))
del g["policy_truth"]["provisions"][-1]["wording"]
g["expected_derivation"]["warranties"] = [{"pid": "x9", "present": False, "applicable": "true", "compliance": "unknown",
                                           "consequence_known": False}]
refused(g, "G  a definite warranty applicability without the provision present", "definite applicability")
# add-ons and excess choices
g = copy.deepcopy(RESOLVED); g["policy_truth"]["values"][3].update(value_state="nil", raw="NIL", amount=None)
refused(g, "G  an add-on 'triggered' that the policy does not grant", "extension granted")
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["addons"][0]["state"] = "claimed_pending_support"
refused(g, "G  an add-on 'claimed' with no expense stated as claimed", "expense stated as claimed")
g = _G("syn_mce_C_flood_erected.json"); g["claim_truth"].update(normalized_peril="unknown", risk_stage="unknown")
refused(g, "G  one excess chosen among several with the peril and the stage unknown", "choosing one provision")
# ── A44 – A47: the guard checks the DIRECTION of the evidence, never its mere presence ──
def sufficient(g, label):
    e = errs(g)
    ok(not e, label + ("" if not e else "  -> %s" % e[:3]))


def _iso(g):
    """Only the expectation under test stays definite."""
    g["expected_derivation"].update(applicable_sections=[], coverage_status="not_determined",
                                    claim_admissibility="not_determined", section_decisions=[], exclusions=[],
                                    addons=[], sublimits=[], excess={"status": "not_determined"})
    return g


def _neg(g, sid="S1", reason="PERIL_NOT_TRIGGERED"):
    _iso(g)["expected_derivation"]["section_decisions"] = [{"sid": sid, "engaged": "false", "reason_code": reason}]
    return g


def _sc(peril=None, stage=None, **scopes):
    g = copy.deepcopy(RESOLVED)
    if peril:
        g["claim_truth"]["normalized_peril"] = peril
    if stage:
        g["claim_truth"]["risk_stage"] = stage
    g["policy_truth"]["sections"][0]["scopes"] = scopes
    return g


_SRC = {"source_type": "policy_document", "document_id": "synthetic_schedule.pdf", "page": 2}
_CS = [{"category": "claim_form", "document_id": "synthetic_claim_form.pdf", "page": 1, "quote": "as stated"}]


def _ind(g, label, state, sid="S1"):
    g["policy_truth"]["values"].append({"vid": "v%d" % (len(g["policy_truth"]["values"]) + 1), "sid": sid, "label": label,
                                        "raw": state.upper(), "amount": None, "currency": {"code": None, "status": "unknown",
                                                                                          "evidence": None},
                                        "value_concept": "cover_indicator", "value_state": state, "limit_type": "wording",
                                        "origin": dict(_SRC)})
    return g


def _excl(g, title, wording=None, sid="S1", pid="x9"):
    pr = {"pid": pid, "title": title, "provision_type": "exclusion", "wording_status": "present", "sid": sid,
          "origin": dict(_SRC)}
    if wording:
        pr["wording"] = wording
    g["policy_truth"]["provisions"].append(pr)
    return g


def _xexp(g, pid, engagement, effect):
    g["expected_derivation"]["exclusions"] = [{"pid": pid, "present": True, "engagement": engagement, "effect": effect}]
    return g


_NEG1 = "section S1: 'not engaged'"
# A44 — a scope-based negative needs the claim fact DEFINITIVELY outside the stated scope
refused(_neg(_sc(peril_scope=["fire"])), "A44  fire scope + fire claim + 'not engaged'", _NEG1)
sufficient(_neg(_sc("flood_inundation", peril_scope=["fire"])), "A44  fire scope + flood claim + 'not engaged' (outside)")
refused(_neg(_sc("unknown", peril_scope=["fire"])), "A44  fire scope + unknown peril + 'not engaged'", _NEG1)
refused(_neg(_sc("impact", peril_scope=["accidental_damage"])),
        "A44  a claim peril OF THE KIND of the stated peril (impact within accidental damage) is inside", _NEG1)
refused(_neg(_sc("rain", peril_scope=["accidental_damage"])),
        "A44  a peril only POSSIBLY within the stated scope is for the wording, never 'outside'", _NEG1)
sufficient(_neg(_sc("flood_inundation", peril_scope=["storm"])),
           "A44  a sibling under a shared umbrella (storm scope, flood claim) is outside (A39)")
g = _neg(_sc("fire", peril_scope=["flood_inundation"])); _ins(g)["scopes"] = {"peril_scope": ["fire"]}
refused(g, "A44  every stated scope of the section counts (an insuring clause's fire scope beside a flood one)", _NEG1)
refused(_neg(_sc(stage="testing", stage_scope=["testing"]), reason="STAGE_NOT_TRIGGERED"),
        "A44  testing scope + testing claim + 'not engaged'", _NEG1)
sufficient(_neg(_sc(stage="inland_transit", stage_scope=["testing"]), reason="STAGE_NOT_TRIGGERED"),
           "A44  testing scope + transit claim + 'not engaged' (outside)")
refused(_neg(_sc(stage="unknown", stage_scope=["testing"]), reason="STAGE_NOT_TRIGGERED"),
        "A44  testing scope + unknown stage + 'not engaged'", _NEG1)
refused(_neg(_sc(stage="testing", stage_scope=["construction_erection"], stage_boundary=["testing"]),
             reason="STAGE_NOT_TRIGGERED"), "A44  a claim stage at the scope's BOUNDARY is open, never 'not engaged'", _NEG1)
# A45 — a denying indicator counts only for THIS loss's peril
refused(_neg(_ind(_sc(), "Earthquake cover", "no"), reason="NOT_GRANTED"),
        "A45  an unrelated denying indicator (earthquake NO) never negates a fire loss", _NEG1)
sufficient(_neg(_ind(_sc("flood_inundation"), "Flood cover", "no"), reason="NOT_GRANTED"),
           "A45  a related denying indicator (flood NO, flood claim) negates")
refused(_neg(_ind(_ind(_sc("flood_inundation"), "Flood cover", "no"), "STFI cover", "yes"), reason="NOT_GRANTED"),
        "A45  a denying indicator beside a grant of the same peril is a clash, never 'not engaged'", _NEG1)
refused(_neg(_ind(_sc("flood_inundation"), "Flood cover", "no", sid="S2"), reason="NOT_GRANTED"),
        "A45  another section's denying indicator never negates this one", _NEG1)
sufficient(_ind(copy.deepcopy(RESOLVED), "Earthquake cover", "no"), "A45  an unrelated denying indicator leaves 'covered' standing")
refused(_ind(_ind(_sc("flood_inundation"), "STFI cover", "yes"), "Flood cover", "no"),
        "A45  'covered' while an indicator denies cover for this loss's peril", "denies cover for this loss's peril")
# A46 — an interest is not a cause
g = copy.deepcopy(RESOLVED); g["claim_truth"]["normalized_peril"] = "unknown"
g["claim_truth"]["interests"] = [{"interest": "material_damage", "occurred": "true", "claimed": "true", "sources": _CS}]
for _eng, _eff in (("direct", "unknown_pending_facts"), ("not_triggered", "none")):
    refused(_xexp(_iso(copy.deepcopy(g)), "x1", _eng, _eff),
            "A46  interest known, cause unknown, exclusion '%s'" % _eng, "interest is not a cause")
sufficient(_xexp(_iso(_excl(copy.deepcopy(RESOLVED), "Fire exclusion", "Loss or damage caused by fire.")), "x9", "direct", "excludes"),
           "A46  a stated cause the exclusion's own wording names: 'direct' is sufficient")
refused(_xexp(_iso(_excl(copy.deepcopy(RESOLVED), "Fire exclusion", "Loss or damage caused by fire.")), "x9", "not_triggered", "none"),
        "A46  a stated cause the exclusion names, expected 'not_triggered'", "exclusion x9")
sufficient(_xexp(_iso(copy.deepcopy(RESOLVED)), "x1", "not_triggered", "none"),
           "A46  a stated cause outside a clearly named exclusion (theft vs fire): 'not_triggered'")
refused(_xexp(_iso(_sc("theft_burglary")), "x1", "not_triggered", "none"),
        "A46  the claim's cause IS the exclusion's (theft), expected 'not_triggered'", "exclusion x1")
refused(_xexp(_iso(_excl(copy.deepcopy(RESOLVED), "General exclusions")), "x9", "not_triggered", "none"),
        "A46  an exclusion nothing characterises is never 'not_triggered' by a stated cause", "exclusion x9")
refused(_xexp(_iso(copy.deepcopy(RESOLVED)), "x1", "direct", "unknown_pending_facts"),
        "A46  'direct' for an exclusion that does not name the claim's cause", "exclusion x1")
sufficient(_xexp(_iso(_excl(copy.deepcopy(RESOLVED), "Consequential loss exclusion")), "x9", "not_triggered", "none"),
           "A46  an INTEREST exclusion is decided on the interest (BI stated not lost)")
g = _excl(copy.deepcopy(RESOLVED), "Consequential loss exclusion")
g["claim_truth"]["interests"] = [{"interest": "business_interruption", "occurred": "true", "claimed": "true", "sources": _CS}]
g["claim_truth"]["bi_loss"] = "true"
refused(_xexp(_iso(g), "x9", "not_triggered", "none"), "A46  an interest exclusion 'not_triggered' while that interest is claimed",
        "exclusion x9")
# A47 — every definite result in its direction
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["claim_admissibility"] = "prima_facie_not_admissible"
refused(g, "A47  the policy period contains the loss, expected 'not admissible'", "not admissible")
g = copy.deepcopy(RESOLVED); g["claim_truth"]["loss_date"] = "2027-06-01"; del g["policy_truth"]["state"]["status_at_loss"]
refused(g, "A47  the policy period excludes the loss, expected 'admissible'", "outside the policy period")
g["expected_derivation"]["claim_admissibility"] = "prima_facie_not_admissible"
refused(g, "A47  a loss after expiry leaves the operative policy unconfirmed — never 'not admissible' either",
        "operative policy unconfirmed")
g["policy_truth"]["state"]["break_periods"] = [["2027-05-01", "2027-07-01"]]
g["policy_truth"]["state"]["period"] = ["2026-04-01", "2028-03-31"]
sufficient(g, "A47  a loss in a stated break period, expected 'not admissible'")
g["expected_derivation"]["claim_admissibility"] = "prima_facie_admissible"
refused(g, "A47  a loss in a stated break period, expected 'admissible'", "outside the policy period")
g = copy.deepcopy(RESOLVED); g["claim_truth"]["loss_date"] = "2027-06-01"
refused(g, "A47  a stated status at loss the dates contradict decides nothing", "disagree")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["state"] = {"status_at_loss": "after_expiry"}
refused(g, "A47  a stated status 'after expiry', expected 'admissible'", "outside the policy period")
g = _sc(peril_scope=["flood_inundation"])
refused(g, "A47  an applicable / engaged section its own stated scope rules out", "S1: expected to respond")
g = _G("syn_mce_A_inland_transit.json")
g["expected_derivation"]["section_decisions"] = [{"sid": "S3", "engaged": "false", "reason_code": "NOT_INSURED_SUBJECT"}]
refused(g, "A47  a transit section insuring cargo is never 'outside' its subjects for property carried", "section S3: 'not engaged'")
g = _xexp(_excl(copy.deepcopy(RESOLVED), "Fire exclusion", "Loss or damage caused by fire."), "x9", "not_triggered", "excludes")
g["expected_derivation"]["coverage_status"] = "excluded"
refused(g, "A47  an exclusion that 'excludes' without being engaged", "needs engagement 'direct'")
g = _G("syn_mce_C_flood_erected.json"); g["claim_truth"]["risk_stage"] = "port_warehouse"
refused(g, "A47  a stage limit 'not triggered' with the loss stage INSIDE its stated scope", "sublimit v6: 'not_triggered'")
g = _G("syn_mce_C_flood_erected.json"); g["claim_truth"]["risk_stage"] = "site_storage"
refused(g, "A47  a stage limit 'not triggered' with the loss stage at its boundary", "sublimit v6: 'not_triggered'")
g = copy.deepcopy(RESOLVED)
g["policy_truth"]["values"].append(dict(g["policy_truth"]["values"][3], vid="v9", label="Limit any one location",
                                        value_concept="sublimit", scopes={"location_scope": ["Godown 2"]}))
g["expected_derivation"]["sublimits"] = [{"vid": "v9", "state": "not_triggered", "reason_code": "LOCATION_NOT_TRIGGERED"}]
refused(g, "A47  a location limit 'not triggered' — claim_truth carries no loss location to compare", "sublimit v9")
g = _G("syn_mce_D_testing_failure.json"); g["claim_truth"]["risk_stage"] = "maintenance"
refused(g, "A47  an excess selected whose own label scope (testing) does not reach the loss (maintenance)", "excess v10")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["values"][4]["scopes"] = {"peril_scope": ["flood_inundation"]}
refused(g, "A47  an excess selected whose stated peril scope excludes the loss peril", "excess v5")
g = copy.deepcopy(RESOLVED); g["claim_truth"]["expense_heads"][0].update(incurred="true", claimed="true")
refused(g, "A47  an add-on 'triggered_not_claimed' whose expense IS claimed", "is stated as claimed")
g = copy.deepcopy(RESOLVED); g["expected_derivation"]["addons"][0].update(state="not_granted", reason_code="NOT_GRANTED")
refused(g, "A47  an add-on 'not_granted' that the policy grants", "grants it")
g = copy.deepcopy(RESOLVED); g["policy_truth"]["provisions"].append(dict(_W, sid="S2"))
g["expected_derivation"]["warranties"] = [{"pid": "x9", "present": True, "applicable": "true", "compliance": "unknown",
                                           "consequence_known": False}]
refused(g, "A47  a warranty 'applicable' in a section the claim does not engage", "warranty x9")
# draft real goldens are advisory; confirming one makes the guard apply
_conf_bad = [g for g in _real if PG.sufficiency_errors(dict(g, review=dict(g["review"], status="confirmed")), ONTO)]
ok(_conf_bad and all(not errs(g) for g in _conf_bad)
   and all(any(x.startswith("sufficiency: ") for x in errs(dict(g, review=dict(g["review"], status="confirmed"))))
           for g in _conf_bad),
   "G  %d DRAFT real golden(s) validate as advisory; the same golden CONFIRMED is refused until its evidence is in"
   % len(_conf_bad))
# generic: reads record kinds and reference tables — names no golden, case, insurer or family
import inspect  # noqa: E402
_gsrc = "".join(inspect.getsource(f) for f in (PG.sufficiency_errors, PG._grant_reading, PG._found, PG._has, PG._norm,
                                              PG._txv, PG.normative))
_ids = {g["id"] for g in _all.values()}
ok("program_family" not in _gsrc and not re.search(r"""family["')\]]*\s*(==|!=|\bin\b)\s*["'(\[{]""", _gsrc)
   and not re.search(r"\d{5,}|AKG|/26-27/", _gsrc) and not [i for i in _ids if i in _gsrc],
   "G  the guard never branches on a program / section family and names no golden or case")
_fams = set(ONTO["program_family"]["values"]) | set(ONTO["section_family"]["values"])
_lits = {n.value for n in __import__("ast").walk(__import__("ast").parse(__import__("textwrap").dedent(_gsrc)))
         if isinstance(n, __import__("ast").Constant) and isinstance(n.value, str)}
ok(not (_lits & _fams) - set(ONTO["section_interest"]["values"]),
   "G  no family value is a literal in the guard (an interest named like a family is an interest)")

# ═══ Z — offline ═══════════════════════════════════════════════════════════
print("\nZ  offline")
ok(not any(m == "backend" or m.startswith("backend.") for m in sys.modules),
   "Z  nothing from backend/ was imported")

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
