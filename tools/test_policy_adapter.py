"""P7 — Policy Intelligence Engine report adapter and v2 integration (backend/policy_engine/adapter.py).

    venv\\Scripts\\python.exe tools\\test_policy_adapter.py

Offline: the provider entry points, the embedding call, Sarvam and the socket layer are
poisoned at import. Every fixture is synthetic (the goldens' synthetic figures, or the
generic schedule below); the stored-case sections run only where the local-only storage/
exists (POLICY_ADAPTER_PREFETCH=0 skips the two real prefetch runs).

  A  POLICY_ENGINE unset / v1 / unknown -> the v1 path exactly; v2 -> the engine; never both
  B  the v1 -> model converter: grounded values only, quarantine, cells before flowing text,
     strong P4 components, incomplete input stays uncertain
  C  the Sum Insured projection (operative, components, conflict, confidence gate)
  D  limits / sub-limits: a separate block, never Sum Insured; add-on limits follow the add-on
  E  excess and deductible_excess: ONE decision; unresolved -> both blank
  F  add-on / exclusion / warranty / condition states
  G  interests and structures: BI-only, MD + BI, transit, liability, floater, co-insurance, currency
  H  mixed results and event isolation
  I  _policy_derivation, _policy_selection, notes, JSON round trip
  J  protected sources, API placeholders, field-cache refill, reassert, fail closed
  K  Fire and Engineering compatibility (composers / normalizers / renderers)
  L  stored-case converter replay + the 03986 regression (local storage only)
  M  the prefetch under v2: no v1 policy writer or call after the adapter (local storage only)
  Z  isolation, provider poison, P8 + P9 present, no case literal
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import importlib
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
os.environ.pop("POLICY_ENGINE", None)

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom
import backend.rag.embedding_factory as _EF  # noqa: E402
_EF._OpenAIEmbedding._call = _boom
import backend.ocr.sarvam_ocr as _SV  # noqa: E402
_SV._client = _SV._create_job = _boom

from backend.policy_engine import adapter as AD  # noqa: E402
from backend.policy_engine import derive as D  # noqa: E402
from backend.api import report as R  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402
import policy_golden as PG  # noqa: E402
import policy_replay as RP  # noqa: E402
import policy_isolation as PI  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def q(label, fn):
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001
        print("         (%s: %s)" % (type(e).__name__, e))
        r = False
    ok(bool(r), label)


def J(f, k):
    v = f.get(k)
    return json.loads(v) if v else []


def golden(name):
    import glob
    p = glob.glob(os.path.join(PG.GOLDEN_DIR, "*", name + ".json"))[0]
    return RP.inputs(PG.load_golden(p))


def project(p, c, dept="Engineering", cap=6, mutate=None):
    """derive + project (a projection test may adjust the derivation: the adapter reads it only)."""
    d = D.derive(p, c)
    if mutate:
        mutate(d)
    conv = AD.Conversion()
    conv.policy = p
    f, notes = AD.to_report_fields(conv, d, c, dept, cap)
    return f, notes, d


def printed_si(f):
    return [r for r in J(f, "si_ai_rows") if r.get("applies_to_loss") and r.get("level", 1) > 0]


def codes(notes):
    return {n.split(":", 1)[0] for n in notes}


GOLDENS = {n: golden(n) for n in (
    "ex_resolved_sfsp_stock_fire", "ex_uncertain_base_vs_extension_si", "syn_endorsement_unevidenced",
    "syn_floater_shared_si", "syn_identical_amounts", "syn_mb_item_unresolved", "syn_mce_A_inland_transit",
    "syn_mce_B_flood_site_storage", "syn_mce_C_flood_erected", "syn_mce_D_testing_failure", "syn_mce_E_third_party",
    "syn_mce_F_alop_only", "syn_mce_G_excess_requires_confirmation", "syn_package_theft", "syn_package_fire",
    "syn_claim_value_trap", "syn_endorsement_evidenced")}
PROJ = {n: project(p, c, "Fire" if n in ("ex_resolved_sfsp_stock_fire", "syn_package_fire") else "Engineering")
        for n, (p, c) in GOLDENS.items()}

# ── the generic synthetic schedule (converter + integration fixtures) ─────────
PAGE = """POLICY SCHEDULE
Industrial All Risks Policy
Policy No: SYN/IAR/0001
Period of Insurance: 01/04/2026 to 31/03/2027
Insured: Example Works Private Limited

SECTION I - MATERIAL DAMAGE

| Sl | Description | Sum Insured (Rs.) |
|---|---|---|
| 1 | Building | 1,00,00,000 |
| 2 | Plant & Machinery | 4,00,00,000 |
| 3 | Total | 5,00,00,000 |

Excess: 5% of claim amount subject to minimum Rs. 1,00,000 for each and every loss

Clauses: Earthquake Clause; Reinstatement Value Clause
Exclusions: Wear and tear exclusion
"""
SECT = "SECTION I - MATERIAL DAMAGE"
PS = {"sum_insured_rows": [
    {"sl_no": "1", "description": "Building", "amount": "1,00,00,000", "level": 1, "section": SECT, "value_kind": "main_si"},
    {"sl_no": "2", "description": "Plant & Machinery", "amount": "4,00,00,000", "level": 1, "section": SECT, "value_kind": "main_si"},
    {"sl_no": "3", "description": "Total", "amount": "5,00,00,000", "level": 1, "section": SECT, "value_kind": "main_si"},
    {"sl_no": "4", "description": "Stock", "amount": "9,99,000", "level": 1, "section": SECT, "value_kind": "main_si"}],
    "excess": [{"claim_type": "Material Damage", "text": "5% of claim amount subject to minimum Rs. 1,00,000 for each and every loss",
                "section": SECT}],
    "clauses": [{"name": "Earthquake Clause"}, {"name": "Reinstatement Value Clause"}],
    "exclusions": [{"name": "Wear and tear exclusion"}],
    "warranties": [], "conditions": [], "addon_covers": [], "co_insurance": [], "coverage_status": {}, "premium": {}}


def repo_fixture(ps=None, page=PAGE, api=None, profile=None):
    r = {"doc_types": {"schedule.pdf": "POLICY", "jir.pdf": "JIR"},
         "documents": {"schedule.pdf": {"doc_type": "POLICY",
                                        "fields": {"policy_structure": copy.deepcopy(PS if ps is None else ps),
                                                   "type_of_policy": "Industrial All Risks Policy",
                                                   "policy_no": "SYN/IAR/0001"}},
                       "jir.pdf": {"doc_type": "JIR", "fields": {"date_of_loss": "15/06/2026", "cause_of_loss_short": "fire",
                                                                  "affected_item_name": "Plant & Machinery - transformer"}}},
         "_v2_pages": {"schedule.pdf": [{"page_no": 1, "text": page, "method": "plumber"}]} if page else {},
         "_v2_api_record": api or {}}
    if profile:
        r["_profile"] = profile
    return r


def convert(repo):
    claim = AD.claim_from_repo(repo, repo.get("_v2_api_record"))
    return AD.convert_v1(repo, repo.get("_v2_pages") or {}, claim.loss_date), claim


def _sub(code, env_engine):
    """Run `code` in a fresh interpreter with POLICY_ENGINE set (None = unset); -> stdout."""
    env = dict(os.environ)
    env.pop("POLICY_ENGINE", None)
    if env_engine is not None:
        env["POLICY_ENGINE"] = env_engine
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-c", code], cwd=_ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", timeout=600)
    if r.returncode:
        print(r.stderr[-2000:])
    return r.stdout


# ═══ A — v1 unchanged, v2 behind the flag, never both ════════════════════════
print("\nA  POLICY_ENGINE: v1 default / explicit / unknown, v2 behind the flag")
_A_CODE = r'''
import sys, json, logging, socket
logging.disable(logging.CRITICAL)
sys.path.insert(0, "."); sys.path.insert(0, "tools")
def boom(*a, **k): raise AssertionError("provider")
socket.socket.connect = boom
from backend.llm import router as RT
RT._cloud_complete = RT._openai_complete = RT._claude_complete = boom
import test_policy_adapter_fixture as FX
from backend.rag import repo_fill as RF
repo = FX.repo()
fields, prov = {"sum_insured_table": "7,00,000"}, {}
RF._apply_policy_structure(repo, fields, prov)
f2, p2 = RF.fill_exact_fields(FX.repo(), {}, {})
print(json.dumps({"fields": fields, "fill": f2, "adapter": "backend.policy_engine.adapter" in sys.modules,
                  "derive": "backend.policy_engine.derive" in sys.modules}, sort_keys=True, default=str))
'''
# the fixture module the subprocess imports (the same synthetic repo, no case literal)
_FX = os.path.join(tempfile.mkdtemp(prefix="pe_adapter_"), "test_policy_adapter_fixture.py")
io.open(_FX, "w", encoding="utf-8").write(
    "import copy, json\nPS = json.loads(%r)\nPAGE = %r\n"
    "def repo():\n"
    "    return {'doc_types': {'schedule.pdf': 'POLICY', 'jir.pdf': 'JIR'},\n"
    "            'documents': {'schedule.pdf': {'doc_type': 'POLICY', 'fields': {'policy_structure': copy.deepcopy(PS),\n"
    "                                            'type_of_policy': 'Industrial All Risks Policy', 'policy_no': 'SYN/IAR/0001',\n"
    "                                            'policy_excess': 'Excess as per schedule', 'deductible_excess': 'Rs 5,000'}},\n"
    "                          'jir.pdf': {'doc_type': 'JIR', 'fields': {'date_of_loss': '15/06/2026', 'cause_of_loss_short': 'fire',\n"
    "                                                                   'affected_item_name': 'Plant & Machinery - transformer'}}},\n"
    "            '_v2_pages': {'schedule.pdf': [{'page_no': 1, 'text': PAGE, 'method': 'plumber'}]}, '_v2_api_record': {}}\n"
    % (json.dumps(PS), PAGE))
_A_CODE = _A_CODE.replace('sys.path.insert(0, "tools")', 'sys.path.insert(0, "tools"); sys.path.insert(0, %r)' % os.path.dirname(_FX))
_runs = {}
for _eng in (None, "v1", "banana", "v2"):
    try:
        _runs[_eng] = json.loads(_sub(_A_CODE, _eng).strip().splitlines()[-1])
    except Exception as _e:  # noqa: BLE001
        print("         (%s run failed: %s)" % (_eng, _e))
        _runs[_eng] = {}
q("A1 v1 default: POLICY_ENGINE unset runs the v1 selection — the engine's adapter / derivation are never imported, "
  "no v2 key is written",
  lambda: _runs[None] and not _runs[None]["adapter"] and not _runs[None]["derive"]
  and "_policy_derivation" not in _runs[None]["fields"] and "_policy_derivation" not in _runs[None]["fill"])
q("A2 explicit v1 and an unknown value produce EXACTLY the unset result (policy fields and the whole exact fill)",
  lambda: _runs[None] and _runs["v1"] == _runs[None] and _runs["banana"] == _runs[None])
q("A3 v1 keeps its own behaviour: the legacy flat Sum Insured key survives and 'As per Policy' still fills an absent list",
  lambda: _runs[None]["fields"].get("sum_insured_table") == "7,00,000"
  and any(_runs[None]["fill"].get(k) == "As per Policy" for k in ("policy_warranties", "policy_conditions",
                                                                  "policy_addon_covers")))
q("A4 v2: the engine writes the projection (_policy_derivation) — v1 and v2 are mutually exclusive (the v2 run imports "
  "the adapter, the v1 run never does)",
  lambda: _runs["v2"]["adapter"] and "_policy_derivation" in _runs["v2"]["fields"]
  and "_policy_derivation" in _runs["v2"]["fill"])
q("A5 v2: no 'As per Policy' placeholder — a list the engine left empty is a decision, never refilled",
  lambda: not any(v == "As per Policy" for v in _runs["v2"]["fill"].values()))
q("A6 v2: the legacy flat Sum Insured key is cleared (a v1 figure never stands in for a v2 'no operative value')",
  lambda: "sum_insured_table" not in _runs["v2"]["fields"])
q("A7 v2: the flat v1 reader's policy_excess / deductible_excess never survive beside the projection",
  lambda: _runs["v2"]["fill"].get("policy_excess") != "Excess as per schedule"
  and _runs["v2"]["fill"].get("deductible_excess") != "Rs 5,000")
from backend.rag import derived_version as DV  # noqa: E402
os.environ.pop("POLICY_ENGINE", None)
_s1 = DV.stamp({})
os.environ["POLICY_ENGINE"] = "v2"
_s2 = DV.stamp({})
q("A8 the derived stamp is engine-aware: v1 stays exactly DERIVED_VERSION, v2 carries the engine suffix, and a field set "
  "of one engine is never current for the other",
  lambda: _s1[DV.STAMP_KEY] == DV.DERIVED_VERSION and _s2[DV.STAMP_KEY] == DV.DERIVED_VERSION + DV.ENGINE_V2_SUFFIX
  and not DV.is_current(_s1) and DV.is_current(_s2))
os.environ.pop("POLICY_ENGINE", None)
q("A9 ... and back under v1 the v2 stamp is stale", lambda: DV.is_current(_s1) and not DV.is_current(_s2))

# ═══ B — the converter ═══════════════════════════════════════════════════════
print("\nB  the v1 -> model converter")
CONV, CLAIM = convert(repo_fixture())
_vals = {v.label: v for v in CONV.policy.values}
q("B1 a v1 figure the page prints is a GROUNDED value (verified, with its page)",
  lambda: _vals["Total"].origin.grounding == "verified" and _vals["Total"].origin.page == 1
  and _vals["Total"].amount == 50000000)
q("B2 a v1 figure the page does NOT print is QUARANTINED with its reason code — kept, never a value",
  lambda: "Stock" not in _vals and any(x.reason_code == "UNGROUNDED_VALUE" and (x.record or {}).get("row", {}).get(
      "description") == "Stock" for x in CONV.policy.quarantine))
q("B3 the table is authoritative for a value: a figure read from its CELL (never the duplicate flowing text)",
  lambda: _vals["Total"].origin.cell and _vals["Plant & Machinery"].origin.cell)
q("B4 a STRONG P4 component relation (structure + arithmetic) re-classifies the addends as si_component; the total stays",
  lambda: _vals["Building"].value_concept == "si_component" and _vals["Plant & Machinery"].value_concept == "si_component"
  and _vals["Total"].value_concept == "policy_si"
  and all(r.strength == "strong" for r in CONV.policy.relations if r.type == "component_of"))
_flow = PAGE.replace("| 1 | Building | 1,00,00,000 |\n| 2 | Plant & Machinery | 4,00,00,000 |\n| 3 | Total | 5,00,00,000 |",
                     "| 1 | Building | 1,00,00,000 |\n| 2 | Plant & Machinery | 4,00,00,000 |")
_ps_nt = copy.deepcopy(PS)
_ps_nt["sum_insured_rows"] = _ps_nt["sum_insured_rows"][:2]
_cv_nt, _ = convert(repo_fixture(_ps_nt, _flow))
q("B5 without a structural total no component is inferred (arithmetic alone never re-classifies)",
  lambda: all(v.value_concept == "policy_si" for v in _cv_nt.policy.values if v.label in ("Building", "Plant & Machinery")))
q("B6 v1's own classification is only an input: every converted value carries method llm_classification or a stronger "
  "rule, never a relevance verdict",
  lambda: all(v.derivation is not None and v.derivation.method in ("llm_classification", "rule") for v in CONV.policy.values)
  and "applies_to_loss" not in json.dumps(CONV.policy.to_dict()))
q("B7 the converted model is VALID (round-trips through JSON) and names what v1 never extracted",
  lambda: M.PolicyModel.from_dict(json.loads(json.dumps(CONV.policy.to_dict()))).to_dict() == CONV.policy.to_dict()
  and any(x.startswith("V1_NO_INSURING_WORDING") for x in CONV.limitations)
  and any(x.startswith("V1_NO_SCOPES") for x in CONV.limitations))
_ps_inc = copy.deepcopy(PS)
_ps_inc["_incomplete_windows"] = [3, 4]
_cv_inc, _cl_inc = convert(repo_fixture(_ps_inc))
_d_inc = D.derive(_cv_inc.policy, _cl_inc)
q("B8 incomplete converter input stays UNCERTAIN: incomplete windows named, no insuring wording -> coverage is never "
  "'covered', the operative value is never printed",
  lambda: any(x.startswith("V1_INCOMPLETE_WINDOWS") for x in _cv_inc.limitations)
  and _d_inc.coverage_status != "covered"
  and not printed_si(AD.to_report_fields(_cv_inc, _d_inc, _cl_inc)[0]))
_cv_np, _ = convert(repo_fixture(page=None))
q("B9 no stored page text: NOTHING is grounded — every v1 figure is quarantined, the document is named",
  lambda: not [v for v in _cv_np.policy.values if v.value_state == "figure"]
  and _cv_np.stats["quarantined"] >= 4 and any(x.startswith("NO_PAGE_TEXT") for x in _cv_np.limitations))
_r_ns = repo_fixture()
_r_ns["documents"]["schedule.pdf"]["fields"].pop("policy_structure")
_r_ns["documents"]["schedule.pdf"]["ps_skipped"] = "not a schedule"
_cv_ns, _ = convert(_r_ns)
q("B10 a policy document v1 never structured: named (NO_V1_STRUCTURE), nothing is filled in for it",
  lambda: any(x.startswith("NO_V1_STRUCTURE") for x in _cv_ns.limitations) and not _cv_ns.policy.values)
_ps_cl = copy.deepcopy(PS)
_ps_cl["sum_insured_rows"].append({"description": "Claimed amount", "amount": "12,34,567", "level": 1, "value_kind": "main_si"})
_cv_cl, _ = convert(repo_fixture(_ps_cl))
q("B11 a figure the policy does not print (a claim-side amount v1 filed as a sum insured) never becomes a policy value",
  lambda: not any(v.label == "Claimed amount" for v in _cv_cl.policy.values)
  and any((x.record or {}).get("row", {}).get("description") == "Claimed amount" for x in _cv_cl.policy.quarantine))
_dup = PAGE.replace("Excess:", "| Sl | Item | Sum Insured (Rs.) |\n|---|---|---|\n| 1 | Spare | 4,00,00,000 |\n\nExcess:")
_ps_dup = copy.deepcopy(PS)
_ps_dup["sum_insured_rows"] = [{"description": "Equipment", "amount": "4,00,00,000", "level": 1, "section": SECT,
                                "value_kind": "main_si"}]
_cv_dup, _ = convert(repo_fixture(_ps_dup, _dup))
q("B12 a figure printed at several places the v1 label cannot tell apart is quarantined (GROUNDING_CELL_MISMATCH), never "
  "guessed",
  lambda: any(x.reason_code == "GROUNDING_CELL_MISMATCH" for x in _cv_dup.policy.quarantine))
q("B13 the converter is deterministic (same input -> identical model)",
  lambda: convert(repo_fixture())[0].policy.to_dict() == CONV.policy.to_dict())
_cv_ref = convert(repo_fixture(page=PAGE + "\nFor Acts of God Claims: excess as per Memo 9\n"))[0]
q("B14 a memo / clause the policy cites in text v1 never extracted is NAMED (UNLINKED_REFERENCE), kept out of the model "
  "and never filled",
  lambda: any(x.startswith("UNLINKED_REFERENCE: 'as per Memo 9' (memo,") for x in _cv_ref.limitations)
  and not any("Memo 9" in (r.text or "") for r in _cv_ref.policy.references))

# ═══ C — Sum Insured ═════════════════════════════════════════════════════════
print("\nC  the Sum Insured projection")
fC, nC, dC = PROJ["syn_mce_C_flood_erected"]
q("C1 a RESOLVED operative value of HIGH confidence prints — and only it",
  lambda: [r["id"] for r in printed_si(fC)] == dC.operative_value.vids and dC.operative_value.status == "resolved")
q("C2 over every golden: a printed Sum Insured row IS the resolved, high-confidence operative value (never another row)",
  lambda: all(all(r["id"] in d.operative_value.vids and d.operative_value.status in ("resolved", "resolved_per_subject")
                  and AD._conf(d.operative_value) == "high" for r in printed_si(f)) for f, _n, d in PROJ.values()))
_fcomp, _ncomp, _dcomp = AD.to_report_fields(CONV, D.derive(CONV.policy, CLAIM), CLAIM) + (None,)
_rows = {r.get("description"): r for r in J(_fcomp, "si_ai_rows")}
q("C3 components are shown as NOT applicable with the structural reason; the section heading is level 0 and prints only "
  "under a printed row",
  lambda: _rows["Building"]["applicability"] == "not_applicable" and not _rows["Building"]["applies_to_loss"]
  and "component" in _rows["Building"]["relevance"] and _rows[SECT]["level"] == 0 and not _rows[SECT]["applies_to_loss"])
q("C4 the confidence gate: a MEDIUM operative value is shown for confirmation, never printed (CONFIDENCE_GATE)",
  lambda: not printed_si(_fcomp) and "CONFIDENCE_GATE" in codes(_ncomp))
for _n in ("ex_uncertain_base_vs_extension_si", "syn_endorsement_unevidenced"):
    _f, _nn, _d = PROJ[_n]
    q("C5 SI conflict (%s): NO automatic winner — neither value prints, both are candidates, SI_CONFLICT names both" % _n,
      lambda: _d.operative_value.status == "conflict_unresolved" and not printed_si(_f)
      and {c["id"] for c in J(_f, "_clause_candidates") if c["list"] == "sum_insured"} >= set(_d.operative_value.vids)
      and "SI_CONFLICT" in codes(_nn))
fU, nU, dU = PROJ["syn_mb_item_unresolved"]
q("C6 an item that cannot be matched: nothing prints (ITEM_MATCH_UNRESOLVED); the candidate values stay candidates",
  lambda: not printed_si(fU) and "ITEM_MATCH_UNRESOLVED" in codes(nU))
q("C7 every SI row keeps the section 5.7 metadata the Builder / renderers read",
  lambda: all({"sl_no", "description", "amount", "level", "section", "value_kind", "source_file", "applies_to_loss",
               "relevance", "selected"} <= set(r) for f, _n, _d in PROJ.values() for r in J(f, "si_ai_rows")))
q("C8 a claim-side amount is never a Sum Insured row (the claim-value trap)",
  lambda: [r["amount"] for r in printed_si(PROJ["syn_claim_value_trap"][0])] == ["50000000"])

# ═══ D — limits ══════════════════════════════════════════════════════════════
print("\nD  Applicable Limits / Sub-limits")
fF, nF, dF = PROJ["syn_floater_shared_si"]
q("D1 a TRIGGERED high-confidence sub-limit prints in its own block — never as a Sum Insured row",
  lambda: [x["description"] for x in J(fF, "policy_applicable_limits")] == ["Limit any one location"]
  and "Limit any one location" not in [r["description"] for r in J(fF, "si_ai_rows")])
f86, n86, d86 = RP.inputs(PG.load_golden(os.path.join(PG.GOLDEN_DIR, "cases", "AKG_MB_26-27_03986.json"))) + (None,)
f86, n86, d86 = project(f86, n86)
q("D2 an unresolved (location / transit) limit is never printed as definite: not in the block, LIMIT_REQUIRES_CONFIRMATION",
  lambda: not J(f86, "policy_applicable_limits") and "LIMIT_REQUIRES_CONFIRMATION" in codes(n86)
  and any(s.state in ("potentially_applicable", "not_determined") for s in d86.sublimits))
fR, nR, dR = PROJ["ex_resolved_sfsp_stock_fire"]
q("D3 an add-on's own limit follows the ADD-ON (plan 8.9): a triggered but UNCLAIMED debris limit never prints",
  lambda: any(a.state == "triggered_not_claimed" for a in dR.addons) and not J(fR, "policy_applicable_limits")
  and any(e["list"] == "limits" and not e["printed"] and "add-on" in e["reason"] for e in J(fR, "_policy_selection")))
_fI, _nI, _dI = PROJ["syn_identical_amounts"]
q("D4 ... the same over the identical-amounts trap: no debris limit printed while its add-on is not claimed",
  lambda: not J(_fI, "policy_applicable_limits"))


def _claimed(d):
    for a in d.addons:
        a.state = "applicable"


_fIc, _nIc, _dIc = project(*GOLDENS["syn_identical_amounts"], mutate=_claimed)
q("D5 ... and once the add-on is APPLICABLE (claimed, supported), its triggered limit prints in the block",
  lambda: [x["description"] for x in J(_fIc, "policy_applicable_limits")] == ["Removal of debris"])
q("D6 the block carries no Sum Insured concept, and the renderer text is one bullet per limit",
  lambda: all(x["value_concept"] in ("sublimit", "addon_limit", "liability_limit") for f, _n, _d in PROJ.values()
              for x in J(f, "policy_applicable_limits")))

# ═══ E — excess ══════════════════════════════════════════════════════════════
print("\nE  excess + deductible_excess")
fD, nD, dD = PROJ["syn_mce_D_testing_failure"]
q("E1 a SELECTED high-confidence excess prints verbatim (its own wording, nothing computed)",
  lambda: dD.excess.status == "selected" and "5% of claim amount subject to minimum Rs. 1,00,000" in (fD.get("policy_excess") or ""))
q("E2 deductible_excess is the SAME decision, verbatim",
  lambda: fD.get("deductible_excess") == "5% of claim amount subject to minimum Rs. 1,00,000")
fG, nG, dG = PROJ["syn_mce_G_excess_requires_confirmation"]
q("E3 excess requires confirmation: policy_excess AND deductible_excess are BLANK, never guessed",
  lambda: dG.excess.status == "requires_confirmation" and fG.get("policy_excess") is None and fG.get("deductible_excess") is None)
q("E4 ... the surveyor gets 'Applicable excess requires confirmation' and every excess candidate",
  lambda: any(n.startswith("EXCESS_REQUIRES_CONFIRMATION: Applicable excess requires confirmation") for n in nG)
  and [c for c in J(fG, "_clause_candidates") if c["list"] == "excess"])
q("E5 over every golden: deductible_excess is blank exactly when policy_excess is, and is contained in it",
  lambda: all(bool(f.get("policy_excess") or f.get("fire_excess_rows")) == bool(f.get("deductible_excess"))
              for f, _n, _d in PROJ.values())
  and all(not f.get("policy_excess") or all(x.lstrip("• ") in f["policy_excess"] for x in f["deductible_excess"].splitlines())
          for f, _n, _d in PROJ.values()))
q("E6 a selected excess below the print confidence is not printed (03986 golden: selected, low -> blank + note)",
  lambda: d86.excess is not None and f86.get("policy_excess") is None and f86.get("deductible_excess") is None
  and "EXCESS_REQUIRES_CONFIRMATION" in codes(n86))

# ═══ F — add-ons, exclusions, warranties / conditions ════════════════════════
print("\nF  add-on / exclusion / warranty / condition states")
q("F1 an add-on prints only 'applicable'; every other lifecycle state is a candidate carrying its state",
  lambda: not fR.get("policy_addon_covers") and all(
      (e["printed"] is False) for e in J(fR, "_policy_selection") if e["list"] == "addon_covers"))
q("F2 ... an applicable add-on prints by name",
  lambda: bool(_fIc.get("policy_addon_covers")))
q("F3 an exclusion whose facts are insufficient is never printed (candidate with engagement / effect)",
  lambda: any(x.engagement == "insufficient_facts" for x in dD.exclusions) and not fD.get("policy_exclusions")
  and any(c["list"] == "exclusions" and "insufficient" in c["state"] for c in J(fD, "_clause_candidates")))


def _engage(d):
    for x in d.exclusions:
        x.present, x.engagement, x.effect = True, "direct", "excludes"
        x.derivation.confidence = "high"


_fX, _nX, _dX = project(*GOLDENS["syn_mce_D_testing_failure"], mutate=_engage)
q("F4 ... a present, DIRECTLY engaged exclusion with a known effect prints", lambda: bool(_fX.get("policy_exclusions")))
fB, nB, dB = PROJ["syn_mce_B_flood_site_storage"]
q("F5 a warranty applicable to this loss prints; one not applicable (flood erected) or unknown (transit) does not",
  lambda: "Storage warranty" in (fB.get("policy_warranties") or "") and not fC.get("policy_warranties")
  and not PROJ["syn_mce_A_inland_transit"][0].get("policy_warranties"))
q("F6 a breach is never stated: no printed list carries a breach / non-compliance conclusion",
  lambda: not any(re.search(r"breach|not complied|non-complian", f.get(k) or "", re.I)
                  for f, _n, _d in PROJ.values() for k, _l in AD.LIST_FIELDS))
q("F7 the list cap is a ceiling: never more than `cap` bullets, the rest are candidates (POLICY_ITEMS_CAPPED)",
  lambda: len((project(*GOLDENS["syn_mce_B_flood_site_storage"], cap=0)[0].get("policy_warranties") or "").splitlines()) == 0
  and "POLICY_ITEMS_CAPPED" in codes(project(*GOLDENS["syn_mce_B_flood_site_storage"], cap=0)[1]))

# ═══ G — interests and structures ════════════════════════════════════════════
print("\nG  BI / MD + BI / transit / liability / floater / co-insurance / currency")
fBI, nBI, dBI = PROJ["syn_mce_F_alop_only"]
q("G1 BI-only claim on a policy with no BI grant: nothing printed (no SI, no excess, no limit)",
  lambda: dBI.coverage_status == "not_granted" and not printed_si(fBI) and not fBI.get("policy_excess")
  and not J(fBI, "policy_applicable_limits"))
fA, nA, dA = PROJ["syn_mce_A_inland_transit"]
q("G2 transit: the per-conveyance transit limit is an APPLICABLE LIMIT, never the Sum Insured; the medium operative value "
  "is held (CONFIDENCE_GATE)",
  lambda: [x["description"] for x in J(fA, "policy_applicable_limits")][:1] and not printed_si(fA)
  and "CONFIDENCE_GATE" in codes(nA))
fE, nE, dE = PROJ["syn_mce_E_third_party"]
q("G3 a liability limit is never a primary Sum Insured (it prints in the limits block only)",
  lambda: not printed_si(fE) and any("Third Party" in x["description"] for x in J(fE, "policy_applicable_limits"))
  and all(r.get("value_concept") != "liability_limit" for r in J(fE, "si_ai_rows")))
q("G4 floater: the shared floater value prints as the 100% value and is never allocated to a location",
  lambda: [r["amount"] for r in printed_si(fF)] == ["200000000"] and len(printed_si(fF)) == 1)
_pc, _cc = copy.deepcopy(GOLDENS["syn_mce_C_flood_erected"])
_pcd = _pc.to_dict()
_pcd["core"] = {"co_insurance": {"shares": [{"insurer": "Leader Insurer", "share_pct": 60.0, "role": "leader"},
                                            {"insurer": "Follower Insurer", "share_pct": 40.0, "role": "follower"}]}}
_fco, _nco, _dco = project(M.PolicyModel.from_dict(_pcd), _cc)
q("G5 co-insurance: the shares print as the policy states them; the Sum Insured stays the 100% value",
  lambda: [r["percent"] for r in J(_fco, "co_insurance_rows")] == ["60", "40"]
  and [r["amount"] for r in printed_si(_fco)] == [r["amount"] for r in printed_si(fC)])
_pmc = copy.deepcopy(_pcd)
_pmc.pop("core")
for _v in _pmc["values"]:
    if _v["vid"] in dC.operative_value.vids:
        _v["currency"] = {"code": "USD", "status": "explicit", "evidence": {"quote": "Sum Insured (USD)", "page": 1}}
_fmc, _nmc, _dmc = project(M.PolicyModel.from_dict(_pmc), _cc)
q("G6 multi-currency: a USD value prints as printed WITH its currency — never converted, never shown as Rs.",
  lambda: [r["amount"] for r in printed_si(_fmc)] == ["USD 1000000000"]
  and "Rs." not in R._si_amount_text(printed_si(_fmc)[0]["amount"]))
q("G7 ... an INR / unknown-currency value keeps the report's own convention (no marker added)",
  lambda: [r["amount"] for r in printed_si(fC)] == ["1000000000"])

# ═══ H — mixed and events ════════════════════════════════════════════════════
print("\nH  mixed results and event isolation")


def _v(vid, label, amount, concept="policy_si", sid="S1", **kw):
    d = {"vid": vid, "label": label, "amount": amount, "raw": str(amount), "value_concept": concept,
         "value_state": "figure", "limit_type": "monetary", "sid": sid,
         "currency": {"code": "INR", "status": "explicit", "evidence": {"quote": "Sum Insured (INR)", "page": 1}},
         "origin": {"source_type": "policy_document", "document_id": "schedule.pdf", "page": 1}}
    d.update(kw)
    return d


def _p(pid, title, ptype, sid, wording):
    return {"pid": pid, "title": title, "provision_type": ptype, "wording_status": "present", "sid": sid,
            "wording": wording, "origin": {"source_type": "policy_document", "document_id": "schedule.pdf", "page": 2}}


def _src(cat, doc):
    return {"category": cat, "document_id": doc, "page": 1}


from backend.policy_engine import claim as CL  # noqa: E402
_TRN = M.PolicyModel.from_dict({
    "program_family": "inland_transit", "recognition_level": "known_family",
    "documents": [{"doc": "schedule.pdf", "role": "schedule"}],
    "sections": [{"sid": "S1", "title": "Inland transit", "family": "marine_transit", "interest": "marine_transit",
                  "insuring_status": "granted", "heading_present": True, "subject_matters": ["cargo"]}],
    "values": [_v("v1", "Cargo sum insured", 5000000, subject_matter="cargo")],
    "provisions": [_p("i1", "Insuring clause", "insuring_clause", "S1",
                      "all risks of loss of or damage to the goods whilst in transit by road"),
                   _p("x1", "Theft exclusion", "exclusion", "S1", "loss or damage caused by theft or pilferage")],
    "state": {"period": ["2026-01-01", "2026-12-31"], "status_at_loss": "in_period", "break_periods": []}})
_fir = _src("police_record", "fir.pdf")
_EV = CL.build_claim_model([
    {"kind": "event", "event": "E1", "event_type": "accident", "source": _fir},
    {"kind": "event", "event": "E2", "event_type": "theft", "source": _fir},
    {"kind": "relation", "relation": "theft_after_event", "from": "E1", "to": "E2"},
    {"kind": "date", "event": "E1", "role": "occurrence", "raw": "2026-05-10", "source": _fir},
    {"kind": "date", "event": "E2", "role": "occurrence", "raw": "2026-05-11", "source": _fir},
    {"kind": "cause", "event": "E1", "text": "the truck overturned on the road", "source": _fir},
    {"kind": "phase", "event": "E1", "phase": "inland_transit", "raw": "in transit", "source": _src("claim_form", "cf.pdf")},
    {"kind": "cause", "event": "E2", "text": "cartons were stolen from the truck during the night", "source": _fir},
    {"kind": "phase", "event": "E2", "phase": "inland_transit", "raw": "in transit", "source": _src("claim_form", "cf.pdf")},
    {"kind": "subject", "event": "E1", "ref": "G", "description": "cargo", "source": _src("carrier_document", "lr.pdf")},
    {"kind": "subject", "event": "E2", "ref": "G", "description": "cargo", "source": _fir}])
fMX, nMX, dMX = project(_TRN, _EV)
_blob = json.loads(fMX["_policy_derivation"])
q("H1 a claim whose parts have different definite results stays 'mixed' — never collapsed to covered / not covered",
  lambda: dMX.coverage_status == "mixed" and _blob["coverage_status"] == "mixed" and "COVERAGE_MIXED" in codes(nMX))
q("H2 ... the surveyor note says no overall answer is stated, every part keeps its own result",
  lambda: any("No overall answer is stated" in n for n in nMX))
q("H3 event isolation: _policy_derivation keeps one derivation per event, each with its own result",
  lambda: {e["event_id"]: e["derivation"]["coverage_status"] for e in _blob["derivation"]["events"]}
  == {"E1": "covered", "E2": "excluded"})
q("H4 nothing printed claims an overall result the derivation does not have (no client field says 'covered' / 'mixed')",
  lambda: not any(re.search(r"\b(mixed|covered|not admissible)\b", str(fMX.get(k) or ""), re.I)
                  for k in ("policy_excess", "deductible_excess") + tuple(k for k, _l in AD.LIST_FIELDS)))
_MDBI = M.PolicyModel.from_dict({
    "program_family": "industrial_all_risks", "recognition_level": "known_family",
    "documents": [{"doc": "schedule.pdf", "role": "schedule"}],
    "sections": [{"sid": "S1", "title": "Section I - Material Damage", "family": "property_damage", "interest": "material_damage",
                  "insuring_status": "granted", "heading_present": True, "subject_matters": ["plant_machinery"]},
                 {"sid": "S2", "title": "Section II - Business Interruption", "family": "business_interruption",
                  "interest": "business_interruption", "insuring_status": "not_applicable_to_policy", "heading_present": True}],
    "values": [_v("v1", "Plant & Machinery", 200000000, subject_matter="plant_machinery")],
    "provisions": [_p("i1", "Insuring clause", "insuring_clause", "S1",
                      "physical loss or damage to the property insured caused by flood or inundation")],
    "state": {"period": ["2026-01-01", "2026-12-31"], "status_at_loss": "in_period", "break_periods": []}})
_cf = _src("claim_form", "cf.pdf")
_MB = CL.build_claim_model([
    {"kind": "subject", "ref": "g", "description": "generator", "source": _src("oem_report", "oem.pdf")},
    {"kind": "cause", "text": "the generator was damaged by flood", "source": _cf},
    {"kind": "date", "role": "occurrence", "raw": "15/06/2026", "source": _cf},
    {"kind": "interest", "interest": "material_damage", "occurred": True, "claimed": True, "source": _cf},
    {"kind": "interest", "interest": "business_interruption", "occurred": True, "claimed": True, "source": _cf}])
fMB, nMB, dMB = project(_MDBI, _MB)
q("H5 MD + BI (BI not insured): 'mixed' kept, the BI part never lends the MD value a BI meaning",
  lambda: dMB.coverage_status == "mixed" and "COVERAGE_MIXED" in codes(nMB)
  and all(r.get("section") != "Section II - Business Interruption" for r in printed_si(fMB)))

# ═══ I — derivation blob, selection, notes, JSON ══════════════════════════════
print("\nI  _policy_derivation / _policy_selection / notes / JSON")
q("I1 _policy_derivation is COMPLETE: the whole derivation (round-trips), an id index covering every value / provision / "
  "section, the conversion summary",
  lambda: all(M.Derivation.from_dict(json.loads(f["_policy_derivation"])["derivation"]).to_dict() == d.to_dict()
              for f, _n, d in PROJ.values())
  and all(set(json.loads(f["_policy_derivation"])["ids"]) >= {v.vid for v in GOLDENS[k][0].values}
          | {x.pid for x in GOLDENS[k][0].provisions} | {s.sid for s in GOLDENS[k][0].sections}
          for k, (f, _n, _d) in PROJ.items()))
_V1_SEL = {"list", "candidate_type", "name", "amount", "section", "value_kind", "source_file", "source_pages", "decision",
           "reason", "printed"}
q("I2 _policy_selection is ADDITIVE: every entry carries the v1 keys plus the v2 metadata (engine, state, confidence, "
  "value_concept / provision_type, origin)",
  lambda: all(_V1_SEL <= set(e) and e["engine"] == "v2" and "state" in e and "confidence" in e
              for f, _n, _d in PROJ.values() for e in J(f, "_policy_selection")))
q("I3 every JSON field the adapter writes parses (the payload keys are JSON, never money-formatted)",
  lambda: all(json.loads(f[k]) is not None for f, _n, _d in PROJ.values() for k in
              ("si_ai_rows", "fire_si_rows", "_clause_candidates", "_fire_candidates", "_policy_selection",
               "policy_applicable_limits", "co_insurance_rows", "_policy_derivation") if f.get(k)))
q("I4 _policy_derivation and policy_applicable_limits are JSON payload keys (never money-formatted by _apply_fmt)",
  lambda: {"_policy_derivation", "policy_applicable_limits"} <= R._JSON_PAYLOAD_KEYS)
_r2 = repo_fixture()
_fx2, _px2 = {}, {}
AD.apply_v2(_r2, _fx2, _px2)
_first = _fx2.get("_policy_discrepancies")
AD.apply_v2(_r2, _fx2, _px2)
q("I5 notes are idempotent: a second run replaces this writer's notes (no accumulation, no untagged fragment)",
  lambda: _fx2.get("_policy_discrepancies") == _first
  and all(p.split(":", 1)[0].strip() in AD.NOTE_CODES for p in _first.split("; ")))
_fx3 = {"_policy_discrepancies": "FIRE_OTHER_WRITER: kept"}
AD.apply_v2(repo_fixture(), _fx3, {})
q("I6 ... and another writer's note is kept", lambda: "FIRE_OTHER_WRITER: kept" in _fx3["_policy_discrepancies"])
q("I7 every note code the projection emits is a declared code (surveyor-only, never printed)",
  lambda: all(c in AD.NOTE_CODES for f, n, _d in PROJ.values() for c in codes(n)))

# ═══ J — priority, placeholders, cache, reassert, fail closed ══════════════════
print("\nJ  protected sources, API placeholders, field cache, reassert, fail closed")
_fp = {"policy_excess": "Manual excess text", "si_ai_rows": '[{"description": "API SI", "amount": "1"}]'}
_pp = {"policy_excess": {"source": "manual"}, "si_ai_rows": {"source": "website_api"}}
AD.apply_v2(repo_fixture(), _fp, _pp)
q("J1 a MANUAL / website-API value of an owned key is never overwritten or removed",
  lambda: _fp["policy_excess"] == "Manual excess text" and "API SI" in _fp["si_ai_rows"]
  and _pp["policy_excess"] == {"source": "manual"})
from backend.rag import report_prefetch as RPF  # noqa: E402
os.environ["POLICY_ENGINE"] = "v2"
q("J2 v2: an API PLACEHOLDER ('Other', 'NA', 'Unknown') of a policy-core key does not lock it; a real value does",
  lambda: not RPF._api_locks("policy_no", "Other") and not RPF._api_locks("insurer", "Unknown")
  and RPF._api_locks("policy_no", "SYN/IAR/0001") and RPF._api_locks("policy_period", "01/04/2026 to 31/03/2027"))
q("J3 ... the exception is NARROW: a placeholder of any other API key still locks it; blankish never does",
  lambda: RPF._api_locks("appointed_by", "Other") and RPF._api_locks("date_of_loss", "Unknown")
  and not RPF._api_locks("policy_no", ""))
os.environ.pop("POLICY_ENGINE", None)
q("J4 v1: the placeholder exception does not exist (every non-blank API value locks, exactly as before)",
  lambda: RPF._api_locks("policy_no", "Other") and RPF._api_locks("insurer", "Unknown"))
_ft = {"type_of_policy": "Other"}
_pt = {"type_of_policy": {"source": "website_api"}}
AD.apply_v2(repo_fixture(), _ft, _pt)
q("J5 a website-API placeholder type of policy ranks below the schedule's GROUNDED policy-type wording (noted)",
  lambda: _ft["type_of_policy"] == "Industrial All Risks Policy" and _pt["type_of_policy"]["api_placeholder"] == "Other"
  and "API_PLACEHOLDER_OUTRANKED" in _ft.get("_policy_discrepancies", ""))
for _val, _src_ in (("Contractors All Risk", "website_api"), ("Other", "manual")):
    _ft2, _pt2 = {"type_of_policy": _val}, {"type_of_policy": {"source": _src_}}
    AD.apply_v2(repo_fixture(), _ft2, _pt2)
    q("J6 a genuine API value / any manual value of the type of policy is never replaced (%s %r)" % (_src_, _val),
      lambda: _ft2["type_of_policy"] == _val)
_rng = repo_fixture()
_rng["documents"]["schedule.pdf"]["fields"]["type_of_policy"] = "Some Policy Not On The Page"
_ft3, _pt3 = {"type_of_policy": "Other"}, {"type_of_policy": {"source": "website_api"}}
AD.apply_v2(_rng, _ft3, _pt3)
q("J7 an UNGROUNDED document policy type never outranks even a placeholder", lambda: _ft3["type_of_policy"] == "Other")
_cache = {"policy_excess": "cached v1 excess", "sum_insured_total": "9,99,999", "insured": "Cached Insured Ltd"}
_fc_v2 = {"_policy_derivation": "{}", "insured": ""}
R._fill_from_field_cache(_fc_v2, {}, _cache)
_fc_v1 = {"insured": ""}
R._fill_from_field_cache(_fc_v1, {}, _cache)
q("J8 report time: the field cache never refills a key the v2 engine owns (a blank excess stays blank); other keys fill",
  lambda: "policy_excess" not in _fc_v2 and "sum_insured_total" not in _fc_v2 and _fc_v2["insured"] == "Cached Insured Ltd")
q("J9 ... a v1 field set fills from the cache exactly as before",
  lambda: _fc_v1["policy_excess"] == "cached v1 excess" and _fc_v1["sum_insured_total"] == "9,99,999")
_rr = repo_fixture()
_fr, _prr = {}, {}
AD.apply_v2(_rr, _fr, _prr)
_snap = dict(_fr)
_fr["policy_excess"] = "a later v1 writer's guess"
_fr["sum_insured_table"] = "1,23,456"
_fr.pop("_policy_selection", None)
_fixed = AD.reassert(_rr, _fr, _prr)
q("J10 reassert: whatever a later writer did to an owned key is undone (and named); a protected key is left alone",
  lambda: set(_fixed) == {"policy_excess", "sum_insured_table", "_policy_selection"}
  and {k: _fr.get(k) for k in AD.OWNED_KEYS} == {k: _snap.get(k) for k in AD.OWNED_KEYS})
_fr["policy_excess"] = "Manual"
_prr["policy_excess"] = {"source": "manual"}
q("J11 ... a manual edit made after the projection survives the reassert",
  lambda: not AD.reassert(_rr, _fr, _prr) and _fr["policy_excess"] == "Manual")
from backend.rag import repo_fill as RF  # noqa: E402
_orig_apply = AD.apply_v2


def _raise(*a, **k):
    raise RuntimeError("synthetic failure")


AD.apply_v2 = _raise
_ffc, _pfc = {"policy_excess": "stale", "sum_insured_table": "5,00,000"}, {}
try:
    RF._apply_policy_v2(repo_fixture(), _ffc, _pfc)
finally:
    AD.apply_v2 = _orig_apply
q("J12 a v2 failure FAILS CLOSED: nothing auto-printed, every row a candidate, POLICY_ENGINE_V2_FAILED named — no v1 call",
  lambda: "policy_excess" not in _ffc and "sum_insured_table" not in _ffc
  and not printed_si(_ffc) and J(_ffc, "si_ai_rows") and "POLICY_ENGINE_V2_FAILED" in _ffc["_policy_discrepancies"]
  and json.loads(_ffc["_policy_derivation"])["error"].startswith("RuntimeError"))
_fl = {"sum_insured_table": "5,00,000", "sum_insured_md_fire": "7,00,000"}
AD.apply_v2(repo_fixture(), _fl, {})
q("J13 v2 clears the legacy flat SI keys, so the SI table never falls back to a v1 figure",
  lambda: not any(k in _fl for k in AD.LEGACY_SI_KEYS) and not R._normalize_si_rows(_fl))
# The prefetch's GLOBAL display passes (Fix 0b '₹' -> 'INR ', Fix 0c '■' -> 'INR ', Fix 7 '➤➤' -> '➤') run
# AFTER the projection and BEFORE `reassert`. The projection must already be their fixed point, or reassert
# restores the uncleaned snapshot (the display regresses) and names a formatter as a "missed writer".
_GP = ("SECTION I - MATERIAL DAMAGE\n\n| Sl | Description | Sum Insured |\n|---|---|---|\n"
       "| 1 | Building | ■ 1,00,00,000 |\n| 2 | Plant & Machinery | ₹ 4,00,00,000 |\n\n"
       "Excess: 5% of claim amount subject to minimum ₹ 1,00,000 ➤ ➤ for each and every loss\n")
_gps = copy.deepcopy(PS)
_gps["sum_insured_rows"] = [dict(_gps["sum_insured_rows"][0], amount="■ 1,00,00,000"),
                            dict(_gps["sum_insured_rows"][1], amount="₹ 4,00,00,000")]
_gps["excess"] = [dict(_gps["excess"][0], text="5% of claim amount subject to minimum ₹ 1,00,000 ➤ ➤ for each and "
                                              "every loss")]
_gr = repo_fixture(_gps, page=PAGE.split("SECTION I")[0] + _GP)
_gf, _gpv = {}, {}
AD.apply_v2(_gr, _gf, _gpv)


def _global_display_passes(fields):
    """Mirror of report_prefetch Fix 0b / 0c / 7 (the source order is pinned by J16)."""
    for k in list(fields):
        v = fields[k]
        if isinstance(v, str):
            fields[k] = re.sub(r"➤\s*➤", "➤", v.replace("₹", "INR ").replace("■", "INR "))


_gowned = {k: _gf.get(k) for k in AD.OWNED_KEYS}
_global_display_passes(_gf)
_gfixed = AD.reassert(_gr, _gf, _gpv)
q("J14 display cleanup at the WRITE boundary: the projection is the fixed point of the global display passes, so "
  "reassert restores nothing and the cleaned value stands",
  lambda: _gfixed == [] and {k: _gf.get(k) for k in AD.OWNED_KEYS} == _gowned
  and not any(isinstance(v, str) and ("■" in v or "₹" in v or re.search(r"➤\s*➤", v)) for v in _gowned.values()))
_gam = {r["description"]: r["amount"] for r in J(_gf, "si_ai_rows") if r.get("level", 1) > 0}
q("J15 ... '■' is an OCR artefact P3 reads as NO currency: removed, never turned into INR (the unmarked figure keeps "
  "the report convention); '₹' is the explicit rupee marker and becomes its code; the excess reads cleanly",
  lambda: _gam.get("Building") == "1,00,00,000" and _gam.get("Plant & Machinery", "").startswith("INR")
  and "minimum INR" in _gf.get("policy_excess", "") and "➤ ➤" not in _gf.get("policy_excess", "")
  and AD.display("USD 5,000") == "USD 5,000" and AD.display("US$ 5,000") == "US$ 5,000")
_pf_src = open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"), encoding="utf-8").read()
q("J16 the prefetch order J14 mirrors still holds (Fix 0b / 0c / 7 before the v2 reassert)",
  lambda: -1 < _pf_src.find('v.replace("₹", "INR ")') < _pf_src.find("_pe_reassert(_pe_holder")
  and -1 < _pf_src.find('v.replace("■", "INR ")') < _pf_src.find("_pe_reassert(_pe_holder")
  and -1 < _pf_src.find("re.sub(r'➤\\s*➤', '➤', v)") < _pf_src.find("_pe_reassert(_pe_holder"))

# ═══ K — Fire / Engineering compatibility ════════════════════════════════════
print("\nK  Fire and Engineering compatibility")
q("K1 Fire: the Fire keys carry the projection; the Engineering-shaped keys are cleared (one projection, both departments)",
  lambda: J(fR, "fire_si_rows") and fR.get("si_ai_rows") is None and fR.get("policy_excess") is None
  and J(fR, "fire_excess_rows")[0]["text"] == "5% of claim subject to minimum Rs. 10,000")
q("K2 Engineering: the Fire keys are cleared", lambda: all(fC.get(k) is None for k in AD.FIRE_KEYS))
_frep = {"raw_fields": dict(fR, date_of_loss="01-06-2026"), "field_provenance": {k: {"source": AD.ENGINE_SOURCE} for k in fR}}
_fm = R.compose_fire_ila(_frep)
q("K3 the Fire composer takes the v2 rows unchanged: its total is the printed operative value",
  lambda: R.fmt_money("70000000") in json.dumps(_fm, ensure_ascii=False))
_fG2 = project(*GOLDENS["syn_mce_G_excess_requires_confirmation"], dept="Fire")[0]
_fmG = R.compose_fire_ila({"raw_fields": dict(_fG2, date_of_loss="01-06-2026"), "field_provenance": {}})
q("K4 Fire, excess requires confirmation: the red manual slot — never a guessed excess",
  lambda: R.FIRE_USER_FILL in json.dumps(_fmG, ensure_ascii=False) and not J(_fG2, "fire_excess_rows"))
q("K5 Engineering: the SI normalizer prints exactly the projected operative row(s)",
  lambda: [(r["level"], r["description"]) for r in R._normalize_si_rows(fC)]
  == [(0, "Section I - Material Damage"), (1, "Completely erected value")])


def _render(raw):
    import backend.env_loader as _el
    import fitz
    from docx import Document
    tmp = tempfile.mkdtemp(prefix="pe_render_")
    os.environ["REPORTS_DIR"] = tmp
    _orig = _el.load_project_env
    _el.load_project_env = lambda *a, **k: None
    try:
        importlib.reload(R)
        rep = {"report_type": "ILA", "sub_type": "Solar", "department": "Engineering", "case_id": "SYN_ADAPTER_0000",
               "raw_fields": R._apply_fmt(dict(raw)), "sections": {}, "generated_at": "01-01-2026"}
        pdf, dcx = R._render_pdf(rep, "SYN_ADAPTER_0000"), R._render_docx(rep, "SYN_ADAPTER_0000")
        pt = "".join(p.get_text() for p in fitz.open(pdf))
        dd = Document(dcx)
        dt = "\n".join(p.text for p in dd.paragraphs)

        def tt(tables):
            out = []
            for t in tables:
                for r in t.rows:
                    for c in r.cells:
                        out.append("\n".join(p.text for p in c.paragraphs))
                        out.extend(tt(c.tables))
            return out
        return pt, dt + "\n" + "\n".join(tt(dd.tables)), tmp
    finally:
        _el.load_project_env = _orig


_MARK = "ZQXSURVEYORONLYMARK"
_raw = dict(fF, insured="Example Works Private Limited\n1 Example Road", insurer="Example General Insurance Co Ltd",
            policy_no="SYN/IAR/0001", type_of_policy="Industrial All Risks Policy", policy_period="01-04-2026 to 31-03-2027",
            date_of_loss="15-06-2026", date_of_survey="17-06-2026")
_dv = json.loads(_raw["_policy_derivation"])
_dv["marker"] = _MARK
_raw["_policy_derivation"] = json.dumps(_dv)
_raw["_policy_discrepancies"] = "SI_CONFLICT: " + _MARK
_sel = J(_raw, "_policy_selection") + [{"list": "x", "name": _MARK}]
_raw["_policy_selection"] = json.dumps(_sel)
try:
    _pt, _dt, _tmpd = _render(_raw)
    _rendered = True
except Exception as _e:  # noqa: BLE001
    print("         (render failed: %s: %s)" % (type(_e).__name__, _e))
    _pt = _dt = ""
    _rendered = False
q("K6 PDF + DOCX render a v2 field set (temp REPORTS_DIR only)", lambda: _rendered and _pt and _dt)
q("K7 _policy_derivation / _policy_selection / surveyor notes NEVER reach the client report (PDF and DOCX)",
  lambda: _rendered and _MARK not in _pt and _MARK not in _dt and "trigger_graph" not in _pt + _dt)
q("K8 the separate 'Applicable Limits / Sub-limits' row prints the triggered limit in BOTH formats, apart from the "
  "Sum Insured table",
  lambda: _rendered and all("Applicable Limits / Sub-limits" in re.sub(r"\s+", " ", t)
                            and "Limit any one location: Rs. 8,00,00,000" in re.sub(r"\s+", " ", t) for t in (_pt, _dt)))
_fu, _nu, _du = PROJ["ex_uncertain_base_vs_extension_si"]
_cand = next(c for c in J(_fu, "_clause_candidates") if c["list"] == "sum_insured" and c["id"] in _du.operative_value.vids)
_sel_rows = R._merge_si_selection(_fu["si_ai_rows"], _cand)
q("K10 surveyor selections always win: a v2 Sum Insured candidate the surveyor picks prints (report-time merge, "
  "unchanged mechanism); the conflict is otherwise never resolved automatically",
  lambda: not printed_si(_fu) and _cand["name"] in [r["description"] for r in R._normalize_si_rows({"si_ai_rows": _sel_rows})])
q("K9 a report with no applicable limit prints no limits row (v1 never writes the field)",
  lambda: not R._applicable_limits_text("") and not R._applicable_limits_text(None) and not R._applicable_limits_text("[]"))

# ═══ L — stored-case replay (local only) ═════════════════════════════════════
print("\nL  stored v1 extraction replay (local storage only)")
_stored = RP.stored_cases()
if not _stored:
    print("  SKIP  storage/doc_repo is absent in this checkout — nothing replayed (never counted as run)")
else:
    _all = {c: RP.stored_replay(c) for c in _stored}
    # a stored repo holding native P8 reads (e.g. a real pilot's rebuilt state) is never v1-era input (A75)
    _native = sorted(c for c, r in _all.items() if r.get("conversion") == "native")
    _res = {c: r for c, r in _all.items() if c not in _native}
    _stored = [c for c in _stored if c not in _native]
    if _native:
        print("  NOTE  not v1-era (native P8 reads, not replayed by the v1 converter): %s" % ", ".join(_native))
    q("L1 every stored case converts (no ConversionError), links clean: %s" % ", ".join(_stored),
      lambda: all(r.get("conversion") == "ok" and not r["links"] for r in _res.values()))
    q("L2 stored cases: a Sum Insured prints only for a resolved operative value (none of the legacy extractions supports one)",
      lambda: all(r["si_printed"] == 0 or r["operative"] in ("resolved", "resolved_per_subject") for r in _res.values()))
    q("L3 stored cases: every ungrounded v1 figure is counted as quarantined, never selected",
      lambda: all(r["quarantined"] <= r["grounding"].get("ungrounded", 0) for r in _res.values()))
    q("L4 stored cases: an unresolved excess prints nothing (excess and deductible alike)",
      lambda: all(r["excess_printed"] == r["deductible_printed"] for r in _res.values())
      and all(not r["excess_printed"] for r in _res.values() if r["excess"] != "selected"))
    _86 = next((c for c in _stored if c.endswith("03986")), None)
    if _86:
        from backend.policy_engine import adapter as _A  # noqa: E402
        _repo86 = json.load(io.open(os.path.join(_ROOT, "storage", "doc_repo", _86 + ".json"), encoding="utf-8"))
        _up = os.path.join(_ROOT, "storage", "uploads", _86)
        _nm = [n for n, t in _repo86["doc_types"].items() if str(t).upper() in _A.POLICY_DOC_TYPES]
        _cl86 = _A.claim_from_repo(_repo86, {})
        _cv86 = _A.convert_v1(_repo86, _A.stored_pages(_up, _nm), _cl86.loss_date)
        _d86 = D.derive(_cv86.policy, _cl86)
        _f86, _n86 = _A.to_report_fields(_cv86, _d86, _cl86)
        _txt86 = json.dumps({k: _f86.get(k) for k in ("policy_excess", "deductible_excess", "policy_applicable_limits")
                             + tuple(k for k, _l in _A.LIST_FIELDS)}) + json.dumps(printed_si(_f86))
        q("L5 03986 (generic regression): no Sum Insured auto-printed while the operative value is not resolved; neither "
          "competing project value prints",
          lambda: _d86.operative_value.status not in ("resolved",) and not printed_si(_f86)
          and "30451200000" not in _txt86.replace(",", "") and "437969332" not in _txt86.replace(",", ""))
        q("L6 03986: excess and deductible blank (P6 does not select one at print confidence), the debris / TPL limits are "
          "not printed, every note surveyor-only",
          lambda: not _f86.get("policy_excess") and not _f86.get("deductible_excess")
          and not J(_f86, "policy_applicable_limits") and all(c in AD.NOTE_CODES for c in codes(_n86)))

# ═══ M — the prefetch under v2 (local only) ═══════════════════════════════════
print("\nM  the prefetch under v2: one projection, no v1 policy writer or call after it")
_M_CODE = r'''
import os, sys, json
sys.path.insert(0, "tools"); sys.path.insert(0, ".")
import bench_pipeline as B
import backend.rag.report_prefetch as P
import backend.rag.doc_repo as DR
hits, restored, armed = [], [], [False]
def poison(mod, name, always):
    orig = getattr(mod, name)
    def f(*a, **k):
        if always or armed[0]:
            hits.append(name)
            raise AssertionError("legacy v1 policy writer ran under v2: " + name)
        return orig(*a, **k)
    setattr(mod, name, f)
if os.environ.get("POLICY_ENGINE") == "v2":
    import backend.policy_engine.adapter as A
    # the v1 policy AI calls: never, anywhere in a v2 run
    for n in ("_ai_policy_excess", "_smart_excess_selection", "_ai_extract_sum_insured"):
        poison(P, n, True)
    poison(DR, "refresh_policy_relevance", True)
    poison(DR, "rejudge_policy_relevance", True)
    # cloud OCR and the network: never in a v2 run (the engine reads stored page text only)
    import backend.ocr.sarvam_ocr as SV, socket
    for n in ("_client", "_create_job"):
        poison(SV, n, True)
    # the deterministic v1 policy writers, OCR page work and any socket: never AFTER the projection is written
    for n in ("_derive_deductible_excess", "_extract_co_insurance_as_text", "_extract_clauses", "_extract_warranties",
              "_extract_conditions", "_extract_exclusions", "_extract_covers"):
        poison(P, n, False)
    import backend.ocr.engine as OE
    for n in ("_process_page", "_tesseract_ocr", "_ocr_page_image", "_google_vision_ocr", "_llm_clean_ocr_text"):
        poison(OE, n, False)
    poison(socket.socket, "connect", False)
    _apply = A.apply_v2
    def apply_v2(*a, **k):
        r = _apply(*a, **k); armed[0] = True; return r
    A.apply_v2 = apply_v2
    _re = A.reassert
    def rec(*a, **k):
        r = _re(*a, **k); restored.extend(r); return r
    A.reassert = rec
os.environ["BENCH_JSON"] = os.environ["OUT"] + ".json"
os.environ["BENCH_VALUES"] = os.environ["OUT"] + ".values.json"
B.run(os.environ["CASE"])
print("RESULT " + json.dumps({"hits": hits, "restored": restored, "armed": armed[0],
      "adapter": "backend.policy_engine.adapter" in sys.modules}))
'''
q("M0 v2 defers the legacy excess AI call even when a run has no pages (it is then never made); the v1 expression is "
  "unchanged",
  lambda: re.search(r"_defer_excess = \(\(\(os\.getenv\(\"USE_REPO_PIPELINE\", \"false\"\)\.lower\(\) == \"true\"\s+"
                    r"or _fire\) and bool\(all_pages\)\) or _pe_v2\)", _pf_src)
  # the v1 fallback also never runs once the repo decided the excess (repo_fill.project_excess:
  # a blank policy_excess then means 'requires confirmation', never a hole to fill)
  and re.search(r"if \(_defer_excess and not _fire and not _pe_v2 and not _repo_excess\s+and _is_blankish", _pf_src))
_cases_m = [("AKG_MB_26-27_03986", "Engineering"), ("AKG_DL_26-27_03989", "Fire")]
if os.environ.get("POLICY_ADAPTER_PREFETCH") == "0" or not all(
        os.path.isdir(os.path.join(_ROOT, "storage", "uploads", c)) for c, _d in _cases_m):
    print("  SKIP  real prefetch runs (storage/uploads absent or POLICY_ADAPTER_PREFETCH=0) — never counted as run")
else:
    for _case, _dept in _cases_m:
        _out = {}
        for _eng in ("v1", "v2"):
            _o = os.path.join(tempfile.mkdtemp(prefix="pe_bench_"), "run")
            env = dict(os.environ, POLICY_ENGINE=_eng, CASE=_case, OUT=_o, BENCH_DEPARTMENT=_dept, PYTHONIOENCODING="utf-8")
            r = subprocess.run([sys.executable, "-c", _M_CODE], cwd=_ROOT, env=env, capture_output=True, text=True,
                               encoding="utf-8", timeout=900)
            line = [x for x in r.stdout.splitlines() if x.startswith("RESULT ")]
            try:
                _out[_eng] = dict(json.loads(line[-1][7:]), bench=json.load(io.open(_o + ".json", encoding="utf-8")),
                                  values=json.load(io.open(_o + ".values.json", encoding="utf-8")))
            except Exception as _e:  # noqa: BLE001
                print("         (%s %s run failed: %s)\n%s" % (_case, _eng, _e, r.stderr[-1500:]))
                _out[_eng] = {}
        v1, v2 = _out.get("v1") or {}, _out.get("v2") or {}
        _st1, _st2 = (v1.get("bench") or {}).get("by_stage", {}), (v2.get("bench") or {}).get("by_stage", {})
        q("M1 %s: no v1 policy AI call anywhere in the v2 run, and no v1 policy writer after the projection (poisoned: "
          "none ran)" % _case, lambda: v2 and v2["armed"] and not v2["hits"])
        q("M2 %s: no later writer touched the projection (the reassert had nothing to restore)" % _case,
          lambda: v2 and not v2["restored"])
        _cl1, _cl2 = (v1.get("bench") or {}).get("by_class", {}), (v2.get("bench") or {}).get("by_class", {})
        _n = lambda b: sum(x["n"] for x in b.values())                                    # noqa: E731
        _rd2 = {d for d, rt in ((v2.get("bench") or {}).get("routes") or {}).items() if rt.get("read")}
        # P8 (plan 13): the native policy read REPLACES the v1 policy reads; P9: the mapping call REPLACES the v1
        # relevance re-judge — the call classes v2 may add are p8_policy_read (only on a document S0 reads) and
        # p9_policy_mapping (the ONE relevance judgement, never beside a v1 re-judge)
        q("M3 %s: v2 adds no call outside the native policy read and the P9 mapping (every other call class <= v1), "
          "the read runs only on documents S0 reads, no v1 relevance call, total %s -> %s"
          % (_case, _n(_cl1), _n(_cl2)),
          lambda: v2 and all(n["n"] <= _cl1.get(c, {}).get("n", 0) for c, n in _cl2.items()
                             if c not in ("p8_policy_read", "p9_policy_mapping"))
          and {c["document"] for c in v2["bench"]["call_list"] if c["cls"] == "p8_policy_read"} <= _rd2
          and not _cl2.get("v1_policy_relevance")
          and _n(_cl2) - _cl2.get("p9_policy_mapping", {}).get("n", 0) <= _n(_cl1) * (1.1 if _dept == "Fire" else 1.0))
        q("M4 %s: the v1 policy calls v2 REPLACES do not run (relevance re-judge, legacy excess)" % _case,
          lambda: v2 and not any("rejudge" in s or "_ai_policy_excess" in s or "_ai_extract_sum_insured" in s
                                 or "_smart_excess" in s for s in _st2))
        q("M5 %s: every non-policy call class keeps exactly its v1 calls; no v1 policy call class survives under v2 "
          "(a policy-typed document S0 routes as claim evidence keeps ONE menu call, never more)" % _case,
          lambda: v2 and all(_cl2.get(c) == n for c, n in _cl1.items() if not c.startswith("v1_policy"))
          and not [c for c in _cl2 if c.startswith("v1_policy")]
          and _cl2.get("claim_extraction_policy_typed_doc", {}).get("n", 0)
          <= _cl1.get("v1_policy_flat_menu", {}).get("n", 0))
        q("M6 %s: the v1 run never imports the adapter; the v2 run writes _policy_derivation" % _case,
          lambda: v1 and not v1["adapter"] and "_policy_derivation" in v2["values"]
          and "_policy_derivation" not in v1["values"])
        _vv = v2.get("values") or {}
        q("M7 %s: under v2 the owned policy keys hold the projection only (no legacy SI key, deductible follows the excess)"
          % _case, lambda: v2 and not any(k in _vv for k in AD.LEGACY_SI_KEYS)
          and bool(_vv.get("policy_excess")) == bool(_vv.get("deductible_excess")))

# ═══ Z — isolation, poison, P8 / P9, literals ════════════════════════════════
print("\nZ  isolation, provider poison, P8 + P9 present, no case literal")
q("Z1 only the approved P7 integration points name the engine, through their approved names (plan 15.1) %s"
  % PI.violations(), lambda: not PI.violations())
_ad_src = io.open(AD.__file__, encoding="utf-8").read()
q("Z2 the adapter / converter imports no provider, router, embedding, network or cloud-OCR module",
  lambda: not re.search(r"^\s*(from|import)\s+(backend\.llm|backend\.rag\.embedding|requests|httpx|urllib|socket|"
                        r"backend\.ocr\.sarvam|openai|anthropic)", _ad_src, re.M))
q("Z3 the checker itself refuses an unapproved name and an unapproved module (self-test)",
  lambda: PI._IMPORT.search("from backend.policy_engine.derive import derive").group(1) == "derive"
  and "derive" not in PI.ALLOWED["backend/api/report.py"])
q("Z4 P8 + P9 present: the native read (extract.py) is the v2 policy model and the P7 converter its migration "
  "fallback only (apply_v2 routes on extract.native_status); the P9 mapping (mapping.py) runs only through the "
  "adapter's injected call and derive receives its validated result — no provider call inside the adapter",
  lambda: os.path.exists(os.path.join(_ROOT, "backend", "policy_engine", "extract.py"))
  and os.path.exists(os.path.join(_ROOT, "backend", "policy_engine", "mapping.py"))
  and re.search(r'if EX\.native_status\(repo, pages\) == "legacy":\s+# migration', _ad_src)
  and "DV.derive(conv.policy, claim, policy_mapping(" in _ad_src
  and "call_with_completion" not in _ad_src and "backend.llm" not in _ad_src)
_banned = re.compile(r"03986|03790|03843|03887|03888|03989|04118|AKG[/_]|Tata|Bajaj|ICICI|HDFC|Reliance|New India|"
                     r"Oriental|United India|National Insurance|Munich|SBI General|IFFCO", re.I)
_data_src = io.open(AD.DATA_PATH, encoding="utf-8").read()
q("Z5 no case / insurer literal in the adapter or its reference data",
  lambda: not _banned.search(_ad_src) and not _banned.search(_data_src))
q("Z6 POLICY_ENGINE still defaults to v1", lambda: __import__("backend.policy_engine", fromlist=["x"]).engine_version() == "v1")

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
