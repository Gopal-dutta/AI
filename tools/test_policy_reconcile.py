"""P4 — structural evidence, relations, references, policy state
(backend/policy_engine/reconcile.py, state.py).

POLICY RELATIONSHIPS AND POLICY STATE ONLY: these checks prove what the policy
evidence SUPPORTS — never an operative sum insured, an applicable excess, an
add-on response, exclusion engagement, warranty breach or admissibility.
Offline: providers poisoned, sockets blocked; real text from local PDFs through
the pipeline's own pdfplumber reader and the stored OCR cache.

  T  component / total: >= 2 structural signals, arithmetic corroborates, never searched
  M  total mismatch kept, never repaired
  P  percentages: corroborative only unless the wording states the base
  R  references: resolved / ambiguous / missing / claim-side unresolved; formula links
  S  limit / deductible scopes as printed
  K  co-insurance, floater, locations
  U  duplicates: representations linked, equal numbers never duplicates
  L  lineage: grounded identifiers only
  E  endorsement effects: same contract + target + effective + wording, else unresolved
  Q  policy state: periods, breaks, extensions, allowed durations, missing loss date
  A  adversarial: the same number everywhere
  G  03986 regression replay (no case literal in the engine)
  C  real corpus sweep
  Z  no decision logic, no case literal, offline, v1 default, unwired

    venv\\Scripts\\python.exe tools\\test_policy_reconcile.py
"""
from __future__ import annotations

import glob
import io
import json
import logging
import os
import re
import socket
import sys
import time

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

from backend.llm import router as _RT  # noqa: E402
_RT._cloud_complete = _RT._openai_complete = _RT._claude_complete = _boom

from backend.policy_engine import layout as LY  # noqa: E402
from backend.policy_engine import model as M  # noqa: E402
from backend.policy_engine import reconcile as RC  # noqa: E402
from backend.policy_engine import state as ST  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    print(("  PASS  " if cond else "  FAIL  ") + label)
    if not cond:
        CHECKS[1] += 1


def D(doc_id, *pages):
    return LY.parse_document(doc_id, [{"page_no": i + 1, "method": "sarvam_vision", "text": t}
                                      for i, t in enumerate(pages)])


def run(*docs):
    fs = RC.facts_of(list(docs))
    before = {k: v.to_dict() for k, v in fs.items()}
    g = RC.reconcile(list(docs), fs)
    errs = RC.check_graph(g, list(docs), fs)
    same = before == {k: v.to_dict() for k, v in fs.items()}
    rt = RC.PolicyGraph.from_dict(g.to_dict()).to_dict() == g.to_dict()
    return g, fs, (errs, same, rt)


def sound(name, res):
    errs, same, rt = res
    ok(not errs, "%s: every id / input the graph names exists; no arithmetic-only relation %s" % (name, errs[:3]))
    ok(same, "%s: the P3 facts are unchanged by reconciliation" % name)
    ok(rt, "%s: the graph round-trips through JSON" % name)


def F(fs, doc_id, normalized=None, kind=None, text=None):
    """Facts of one document by value / kind / raw text (cells first)."""
    out = []
    for f in fs[doc_id].facts:
        if kind and f.kind != kind:
            continue
        if normalized is not None and not (f.number and f.number.normalized == normalized):
            continue
        if text and text.lower() not in (f.grounding.raw_quote or "").lower() \
                and not (f.formula and text.lower() in f.formula.raw_formula.lower()):
            continue
        out.append(f)
    return sorted(out, key=lambda f: 0 if f.grounding.cell_id else 1)


def rels(g, type_=None, source=None, target=None):
    return [r for r in g.relations if (type_ is None or r.type == type_) and (source is None or r.source == source)
            and (target is None or r.target == target)]


SCHED = "## POLICY SCHEDULE\n\nPolicy No: {no}   Period of Insurance: 15/04/2026 to 14/04/2027   Insured: Synthetic Mills Ltd\n\n"

# ═══ T — component / total ══════════════════════════════════════════════════
print("\nT  component / total")
T1 = D("p4_total", SCHED.format(no="SYN-P4-TOT-01") +
       "### SECTION I - MATERIAL DAMAGE\n\n| Item | Sum Insured (₹) |\n|---|---|\n| Building | 4,00,00,000 |\n"
       "| Plant & Machinery | 5,00,00,000 |\n| Stocks | 1,00,00,000 |\n| Total Sum Insured | 10,00,00,000 |\n")
g, fs, res = run(T1)
sound("T1", res)
tot = F(fs, "p4_total", "100000000")[0].fact_id
comps = {F(fs, "p4_total", v)[0].fact_id for v in ("40000000", "50000000", "10000000")}
cr = rels(g, "component_of", target=tot)
ok({r.source for r in cr} == comps and all(r.strength == "strong" and r.status == "established" for r in cr),
   "T1  exact total + 3 components -> three strong component_of relations")
ok(all({"same_table", "column_relationship", "total_like_label", "exact_arithmetic"} <= set(r.evidence) for r in cr),
   "T1  each relation keeps its evidence: same_table, column_relationship, total_like_label, exact_arithmetic")
ok(all(r.derivation.method == "arithmetic" and set(r.derivation.inputs) == comps | {tot} for r in cr),
   "T1  derivation 'arithmetic' naming every component and the total as inputs")
k = [c for c in g.checks if c.kind == "total"]
ok(len(k) == 1 and k[0].status == "ok" and k[0].printed_total == "100000000" and k[0].difference == "0",
   "T1  total check ok (printed 10 Cr = computed)")
ok(all(not hasattr(f, "value_concept") for f in fs["p4_total"].facts), "T1  no value_concept is written onto a fact")

T2 = D("p4_accident", SCHED.format(no="SYN-P4-ACC-01") +
       "### SECTION I - MATERIAL DAMAGE\n\n| Item | Sum Insured (₹) |\n|---|---|\n| Total Sum Insured | 10,00,000 |\n\n"
       "### SECTION II - LIMITS\n\n| Description | Limit (₹) |\n|---|---|\n| Limit any one location | 4,00,000 |\n"
       "| Removal of debris | 6,00,000 |\n\n### SECTION III - PREMIUM\n\n| Description | Amount (₹) |\n|---|---|\n"
       "| Stock value declared | 3,00,000 |\n| Building value declared | 7,00,000 |\n| Premium | 10,00,000 |\n")
g, fs, res = run(T2)
sound("T2", res)
ok(not rels(g, "component_of"), "T2  4 L + 6 L elsewhere add up to the 10 L total: NO relation (never searched for)")
ok(not rels(g, "component_of", target=F(fs, "p4_accident", "1000000", text="10,00,000")[-1].fact_id),
   "T2  a premium equal to the sum of two values is not their total (no total-like label, no structure)")
ok(not g.checks, "T2  no check invented from arithmetic alone")
try:
    M.Relation(type="component_of", source="a", target="b", strength="strong", evidence=["exact_arithmetic"]).validate("Relation")
    ok(False, "T2  model: component_of on arithmetic alone rejected")
except M.ModelError:
    ok(True, "T2  model: a relation resting on exact_arithmetic alone is rejected")
try:
    M.Relation(type="component_of", source="a", target="b", strength="strong",
               evidence=["total_like_label", "exact_arithmetic"]).validate("Relation")
    ok(False, "T2  model: one structural signal + arithmetic is not strong")
except M.ModelError:
    ok(True, "T2  model: a strong component_of needs >= 2 STRUCTURAL signals (arithmetic does not count)")

# ═══ M — total mismatch ═════════════════════════════════════════════════════
print("\nM  total mismatch")
T3 = D("p4_mismatch", SCHED.format(no="SYN-P4-MIS-01") +
       "### SECTION I - MATERIAL DAMAGE\n\n| Item | Sum Insured (₹) |\n|---|---|\n| Building | 4,00,00,000 |\n"
       "| Plant & Machinery | 5,00,00,000 |\n| Stocks | 1,00,00,000 |\n| Total Sum Insured | 12,00,00,000 |\n")
g, fs, res = run(T3)
sound("M1", res)
k = [c for c in g.checks if c.kind == "total"]
ok(len(k) == 1 and k[0].status == "mismatch" and k[0].reason_code == "TOTAL_MISMATCH" and k[0].printed_total == "120000000"
   and k[0].computed_total == "100000000" and k[0].difference == "20000000" and len(k[0].component_ids) == 3,
   "M1  TOTAL_MISMATCH: printed 12 Cr, computed 10 Cr, difference 2 Cr, component ids kept")
cr = rels(g, "component_of")
ok(len(cr) == 3 and all(r.strength == "candidate" and r.reason_code == "TOTAL_MISMATCH" and "exact_arithmetic"
                        not in r.evidence for r in cr), "M1  components stay CANDIDATES (never strong) with the reason")
ok(F(fs, "p4_mismatch", "120000000") and not F(fs, "p4_mismatch", "100000000"),
   "M1  the printed total is kept; no computed total is substituted into the facts")

# ═══ P — percentages ════════════════════════════════════════════════════════
print("\nP  percentages")
P1 = D("p4_pct", SCHED.format(no="SYN-P4-PCT-01") +
       "### SECTION I - MATERIAL DAMAGE\n\n| Item | Sum Insured (₹) |\n|---|---|\n| Building | 6,00,00,000 |\n"
       "| Plant & Machinery | 4,00,00,000 |\n| Total Sum Insured | 10,00,00,000 |\n\n### SECTION II - ADD ON COVERS\n\n"
       "| Cover | Limit of Indemnity (₹) |\n|---|---|\n| Removal of debris | 50,00,000 |\n| Professional fees | 7,33,000 |\n")
g, fs, res = run(P1)
sound("P1", res)
tot = F(fs, "p4_pct", "100000000")[0].fact_id
deb = F(fs, "p4_pct", "5000000")[0].fact_id
pr = rels(g, "percentage_of", deb, tot)
ok(len(pr) == 1 and pr[0].strength == "corroborative_only" and pr[0].pct == 5 and pr[0].evidence == ["exact_arithmetic"]
   and pr[0].reason_code == "ARITHMETIC_ONLY" and pr[0].status == "candidate",
   "P1  50 L = exactly 5% of 10 Cr -> percentage_of corroborative_only (ARITHMETIC_ONLY), never contractual")
ok(not rels(g, "percentage_of", F(fs, "p4_pct", "733000")[0].fact_id), "P1  a non-round ratio (0.733%) is not recorded")
try:
    M.Relation(type="percentage_of", source="a", target="b", strength="strong", evidence=["exact_arithmetic"]).validate("Relation")
    ok(False, "P1  model: strong percentage_of on arithmetic")
except M.ModelError:
    ok(True, "P1  model: an exact percentage can never be a strong percentage_of on its own")
P2 = D("p4_pctword", SCHED.format(no="SYN-P4-PCW-01") +
       "### SECTION I - MATERIAL DAMAGE\n\n| Item | Sum Insured (₹) |\n|---|---|\n| Plant & Machinery | 5,00,00,000 |\n\n"
       "### SECTION II - ADD ON COVERS\n\n| Cover | Limit of Indemnity |\n|---|---|\n"
       "| Removal of debris | 10% of Section I Sum Insured |\n")
g, fs, res = run(P2)
sound("P2", res)
si = F(fs, "p4_pctword", "50000000")[0].fact_id
fm = F(fs, "p4_pctword", kind="formula")[0].fact_id
pr = rels(g, "percentage_of", fm, si)
ok(len(pr) == 1 and pr[0].strength == "strong" and "percentage_wording" in pr[0].evidence and pr[0].pct == 10,
   "P2  '10% of Section I Sum Insured' resolved to the one Section I value -> strong percentage_of (the WORDING)")
ok(any(r.resolution_status == "resolved" and r.target_id == si for r in g.references),
   "P2  the formula's base reference is resolved to that value node")

# ═══ R — references ═════════════════════════════════════════════════════════
print("\nR  references")
R1 = D("p4_memo", SCHED.format(no="SYN-P4-MEM-01") +
       "### EXCESS\n\nExcess for Acts of God claims as per Memo 6: 10% of claim amount subject to minimum Rs 1,00,000.\n")
g, fs, res = run(R1)
sound("R1", res)
ref = [r for r in g.references if "memo 6" in r.text.lower()]
ok(len(ref) == 1 and ref[0].resolution_status == "missing" and ref[0].reason_code == "REFERENCE_UNRESOLVED"
   and ref[0].target_id is None and ref[0].target_type == "memo",
   "R1  'as per Memo 6' with no Memo 6 anywhere -> missing, REFERENCE_UNRESOLVED, no target")
ok(not rels(g, "references"), "R1  nothing is linked in place of the missing memo (no catalogue wording)")
cl = [r for r in g.references if r.text == "claim amount"]
ok(cl and all(r.resolution_status == "unresolved" and r.reason_code == "FORMULA_BASE_UNRESOLVED" for r in cl),
   "R1  a claim-side base ('claim amount') stays an unresolved claim input — never bound to a policy value")
ENDA = D("p4_endA", "## ENDORSEMENT\n\nEndorsement No: SYN-END-7\n\nPolicy No: SYN-P4-ANX-01\n\nIt is hereby agreed that the "
         "plant listed as per Annexure is covered. The premises are described as per Schedule.\n")
ANX1 = D("p4_anx1", "## ANNEXURE\n\nList of machinery\n\n| Sl. No. | Description | Make |\n|---|---|---|\n| 1 | Crusher | X |\n")
ANX2 = D("p4_anx2", "## ANNEXURE\n\nList of equipment\n\n| Sl. No. | Description | Make |\n|---|---|---|\n| 1 | Conveyor | Y |\n")
S1 = D("p4_s1", SCHED.format(no="SYN-P4-ANX-01") + "Sum Insured: Rs 1,00,00,000\n")
S2 = D("p4_s2", SCHED.format(no="SYN-P4-ANX-02") + "Sum Insured: Rs 2,00,00,000\n")
S3 = D("p4_s3", SCHED.format(no="SYN-P4-ANX-03") + "Sum Insured: Rs 3,00,00,000\n")
ok(all(a.role.role == "annexure" or "annexure" in a.role.candidate_roles for a in (ANX1, ANX2))
   and ENDA.role.role == "endorsement",
   "R2  fixture roles: two annexure(-candidate)s, one endorsement (P2 conservative roles)")
g, fs, res = run(ENDA, ANX1, ANX2, S1, S2, S3)
sound("R2", res)
an = [r for r in g.references if r.text.lower() == "as per annexure"]
ok(len(an) == 1 and an[0].resolution_status == "ambiguous" and set(an[0].candidates) == {"doc:p4_anx1", "doc:p4_anx2"}
   and an[0].target_id is None and an[0].reason_code == "REFERENCE_AMBIGUOUS",
   "R2  'as per Annexure' with two annexures -> ambiguous, BOTH candidates kept, none chosen")
sc = [r for r in g.references if r.text.lower() == "as per schedule"]
ok(len(sc) == 1 and sc[0].resolution_status == "ambiguous" and len(sc[0].candidates) == 3,
   "R2  'as per Schedule' with three schedules and no discriminator -> ambiguous with all three")
g, fs, res = run(ENDA, ANX1, S1)
ok([r.resolution_status for r in g.references if r.text.lower() == "as per annexure"] == ["resolved"]
   and [r.target_id for r in g.references if r.text.lower() == "as per annexure"] == ["doc:p4_anx1"],
   "R2  with exactly one annexure the reference resolves to it (unique_candidate)")
R3 = D("p4_tpe", SCHED.format(no="SYN-P4-TPE-01") +
       "### EXCESS\n\n| Description | Excess |\n|---|---|\n"
       "| Testing Period Claims | 5% of claim amount subject to minimum Rs 2,00,000 |\n"
       "| Acts of God Claims | 10% of claim amount subject to minimum of Testing Period Excess |\n"
       "| Other claims | Rs 50,000 |\n")
g, fs, res = run(R3)
sound("R3", res)
tp = F(fs, "p4_tpe", kind="formula", text="minimum Rs 2,00,000")[0].fact_id
aog = F(fs, "p4_tpe", kind="formula", text="Testing Period Excess")[0].fact_id
rr = [r for r in g.references if r.from_ == aog and r.text.lower() == "testing period excess"]
ok(len(rr) == 1 and rr[0].resolution_status == "resolved" and rr[0].target_id == tp
   and rr[0].derivation.method == "reference_resolution",
   "R3  'minimum of Testing Period Excess' -> resolved to the ONE testing-period excess node")
ok(rels(g, "references", aog, tp) and not [r for r in g.relations if r.type in ("deductible_for",) and r.target == tp],
   "R3  the dependency is a 'references' relation; which excess applies to a claim is NOT decided")
R4 = D("p4_tpe2", SCHED.format(no="SYN-P4-TPE-02") +
       "### SECTION I - MATERIAL DAMAGE\n\n| Description | Excess |\n|---|---|\n"
       "| Testing Period Claims | Rs 2,00,000 |\n\n### SECTION II - MACHINERY\n\n| Description | Excess |\n|---|---|\n"
       "| Testing Period Claims | Rs 3,00,000 |\n| Acts of God Claims | 10% of claim amount subject to minimum of Testing Period Excess |\n")
g, fs, res = run(R4)
rr = [r for r in g.references if r.text.lower() == "testing period excess"]
ok(len(rr) == 1 and rr[0].resolution_status == "ambiguous" and len(rr[0].candidates) == 2,
   "R4  two testing-period excesses -> ambiguous with both; none chosen")

# ═══ S — scopes ═════════════════════════════════════════════════════════════
print("\nS  limit / deductible scopes")
S_ = D("p4_scope", SCHED.format(no="SYN-P4-SCP-01") +
       "### SECTION II - LIMITS\n\n| Description | Limit (₹) |\n|---|---|\n| Limit any one location | 2,00,00,000 |\n"
       "| Limit any one conveyance | 50,00,000 |\n| Third party liability any one accident | 1,00,00,000 |\n"
       "| Annual aggregate limit | 3,00,00,000 |\n| Limit as per Location Clause | 40,00,000 |\n\n"
       "### EXCESS\n\n| Description | Excess |\n|---|---|\n| Testing Period Claims | Rs 2,00,000 |\n"
       "| AOG claims | Rs 5,00,000 |\n| Machinery breakdown claims | Rs 1,00,000 |\n"
       "| Transit claims | 0.5% of consignment value subject to minimum Rs 25,000 |\n"
       "| All other claims | Rs 10,000 each and every loss |\n")
g, fs, res = run(S_)
sound("S1", res)


def scope_of(v, typ):
    return sorted(r.target for f in F(fs, "p4_scope", v) for r in rels(g, typ, f.fact_id))


ok(scope_of("20000000", "limits") == ["scope:location"], "S1  'any one location' limit -> limits scope:location")
ok(scope_of("5000000", "limits") == ["scope:conveyance"], "S1  'any one conveyance' -> scope:conveyance")
ok(scope_of("10000000", "limits") == ["scope:accident"], "S1  'any one accident' -> scope:accident")
ok(scope_of("30000000", "limits") == ["scope:aggregate"], "S1  'annual aggregate' -> scope:aggregate")
ok(scope_of("4000000", "limits") == [], "S1  'as per Location Clause' is NOT 'per location' (no clause text -> no scope)")
ok(scope_of("200000", "deductible_for") == ["stage:testing"], "S1  testing period excess -> deductible_for stage:testing")
ok(scope_of("500000", "deductible_for") == ["peril:acts_of_god"], "S1  AOG excess -> deductible_for peril:acts_of_god")
ok(scope_of("100000", "deductible_for") == ["peril:machinery_breakdown"], "S1  MB excess -> peril:machinery_breakdown")
tr = F(fs, "p4_scope", kind="formula", text="consignment")[0].fact_id
ok([r.target for r in rels(g, "deductible_for", tr)] == ["scope:conveyance"], "S1  transit excess -> scope:conveyance")
ok(scope_of("10000", "deductible_for") == ["scope:each_and_every_loss"], "S1  'each and every loss' excess scope")
ok(all(r.strength == "strong" and r.status == "established" and r.derivation.inputs for r in g.relations
       if r.type in ("limits", "deductible_for")), "S1  scope relations are what the label PRINTS (no trigger decided)")

# ═══ K — co-insurance, floater, locations ════════════════════════════════════
print("\nK  co-insurance, floater, locations")
CO = SCHED.format(no="SYN-P4-COI-01") + "Sum Insured: Rs 100 Crore\n\n### CO-INSURANCE\n\n| Co-insurer | Share (%) |\n|---|---|\n{rows}\n"
K1 = D("p4_coi", CO.format(rows="| Insurer A (leader) | 50 |\n| Insurer B | 30 |\n| Insurer C | 20 |"))
g, fs, res = run(K1)
sound("K1", res)
k = [c for c in g.checks if c.kind == "co_insurance"]
ok(len(k) == 1 and k[0].status == "ok" and k[0].computed_total == "100", "K1  shares 50 + 30 + 20 = 100: check ok")
ok(not F(fs, "p4_coi", "500000000") and not [r for r in g.relations if set(k[0].component_ids) & {r.source, r.target}],
   "K1  a 50% share never produces a 50 Cr value nor any relation to the 100% sum insured")
K2 = D("p4_coi2", CO.format(rows="| Insurer A (leader) | 50 |\n| Insurer B | 30 |"))
g, fs, res = run(K2)
k = [c for c in g.checks if c.kind == "co_insurance"]
ok(len(k) == 1 and k[0].status == "mismatch" and k[0].reason_code == "COINSURANCE_TOTAL_MISMATCH"
   and k[0].computed_total == "80" and k[0].difference == "20", "K2  shares total 80%: COINSURANCE_TOTAL_MISMATCH, not repaired")
LOC = "### LOCATIONS\n\n| Sl. No. | Risk Location |\n|---|---|\n| 1 | Plot 1, Synth City |\n| 2 | Plot 2, Synth City |\n| 3 | Warehouse, Synth Port |\n\n"
K3 = D("p4_float", SCHED.format(no="SYN-P4-FLT-01") + LOC + "Sum Insured on floater basis for all locations: Rs 5,00,00,000\n")
g, fs, res = run(K3)
sound("K3", res)
fl = rels(g, "shares_floater_si")
si = F(fs, "p4_float", "50000000")[0].fact_id
ok(len(fl) == 1 and fl[0].target == si and len(fl[0].detail["members"]) == 3 and "floater_wording" in fl[0].evidence,
   "K3  floater: one shared value, the three locations as one group (shares_floater_si)")
ok(not rels(g, "applies_to_location") and len(fs["p4_float"].facts) == len(RC.facts_of([K3])["p4_float"].facts),
   "K3  no per-location sum insured manufactured, nothing allocated")
K4 = D("p4_multi", SCHED.format(no="SYN-P4-MLT-01") + LOC + "Sum Insured: Rs 5,00,00,000\n")
g, fs, res = run(K4)
ok(not rels(g, "shares_floater_si") and not rels(g, "applies_to_location")
   and [n.reason_code for n in g.notes] == ["LOCATION_ALLOCATION_NOT_STATED"],
   "K4  several locations, no floater wording, no allocation -> LOCATION_ALLOCATION_NOT_STATED, no split")
K5 = D("p4_alloc", SCHED.format(no="SYN-P4-ALC-01") + "### LOCATIONS\n\n| Risk Location | Sum Insured (₹) |\n|---|---|\n"
       "| Plot 1, Synth City | 3,00,00,000 |\n| Plot 2, Synth City | 2,00,00,000 |\n")
g, fs, res = run(K5)
ok(len(rels(g, "applies_to_location")) == 2, "K5  a value PRINTED in a location's row applies_to_location (structure)")
g, fs, res = run(D("p4_party", SCHED.format(no="SYN-P4-PTY-01") + "| Name | Address |\n|---|---|\n| A Ltd | Plot 1 |\n| B Ltd | Plot 2 |\n"))
ok(not g.locations and not g.notes, "K6  a party table's addresses are not risk locations")

# ═══ L / E — lineage and endorsement effects ════════════════════════════════
print("\nL  lineage")
BASE = D("p4_base", SCHED.format(no="SYN-P4-END-01") +
         "### SECTION I - MATERIAL DAMAGE\n\n| Item | Sum Insured (₹) |\n|---|---|\n| Plant & Machinery | 1,00,00,00,000 |\n")
ENDR = D("p4_end", "## ENDORSEMENT\n\nEndorsement No: SYN-END-1\n\nPolicy No: SYN-P4-END-01\n\nIt is hereby agreed that with "
         "effect from 01-06-2026 the Sum Insured under Section I stands revised to ₹120 Cr. All other terms remain unchanged.\n")
ENDU = D("p4_end_u", "## ENDORSEMENT\n\nEndorsement No: SYN-END-2\n\nPolicy No: SYN-P4-END-01\n\nIt is hereby agreed that with "
         "effect from 15/06/2026 the Sum Insured under Section I stands revised to ₹130 Cr.\n")
ENDX = D("p4_end_x", "## ENDORSEMENT\n\nEndorsement No: SYN-END-3\n\nPolicy No: SYN-P4-OTHER-99\n\nIt is hereby agreed that with "
         "effect from 15/06/2026 the Sum Insured under Section I stands revised to ₹150 Cr.\n")
ok(BASE.role.role == "schedule" and ENDR.role.role == "endorsement", "L0  fixture roles: schedule + endorsement (P2)")
ok(RC.same_policy("SYN-1", "SYN-1") == "same" and RC.same_policy("syn 1", "SYN-1") == "same"
   and RC.same_policy("SYN-1", "SYN-1/01") == "suffix_variant" and RC.same_policy("SYN-1", "SYN-12") == "different",
   "L1  same_policy: same number (punctuation aside) = same; separated suffix = suffix_variant (NOT same); prefix digits = different")
g, fs, res = run(BASE, ENDR, ENDX)
sound("L2", res)
lk = {(x.doc_a, x.doc_b): x for x in g.lineage}
ok(lk[("p4_base", "p4_end")].kind == "same_policy" and "same_policy_number" in lk[("p4_base", "p4_end")].evidence,
   "L2  schedule + endorsement printing the same policy number -> same_policy")
ok(lk[("p4_base", "p4_end_x")].kind == "different_policy" and lk[("p4_base", "p4_end_x")].reason_code == "LINEAGE_UNPROVEN"
   and g.group_of("p4_end_x") != g.group_of("p4_base"),
   "L2  an endorsement of ANOTHER policy number: different_policy, its own contract group (no automatic lineage)")
ok(not [r for r in g.relations if r.source.startswith("p4_end_x") or r.target.startswith("p4_end_x")
        if r.type in ("modifies", "supersedes", "extends", "restricts")]
   and any(n.reason_code == "LINEAGE_UNPROVEN" for n in g.notes),
   "L2  ... and it modifies nothing in the schedule (noted, never applied)")
N1 = D("p4_noid", "## ENDORSEMENT\n\nIt is hereby agreed that with effect from 15/06/2026 the Sum Insured under Section I "
       "stands revised to ₹140 Cr.\n")
g2, fs2, _ = run(BASE, N1)
ok(lk and [x.kind for x in g2.lineage] == ["unknown"] and all(r.strength != "strong" for r in rels(g2, "modifies"))
   and all(r.reason_code == "LINEAGE_UNPROVEN" for r in rels(g2, "modifies")),
   "L3  no printed policy number: lineage unknown — never assumed the same contract (insured / dates / order ignored)")

print("\nE  endorsement effects")
base_si = F(fs, "p4_base", "1000000000")[0].fact_id
new_si = F(fs, "p4_end", "1200000000")[0].fact_id
mo = rels(g, "modifies", new_si, base_si)
ok(len(mo) == 1 and mo[0].strength == "strong" and mo[0].scope_match == "confirmed" and mo[0].status == "established"
   and mo[0].effective is not None and "stands revised to" in mo[0].wording_support
   and {"modifying_wording", "same_policy_number", "effective_date_stated", "target_named"} <= set(mo[0].evidence),
   "E1  same contract + one named target + effective date + 'stands revised to' -> strong modifies")
ok(base_si in {f.fact_id for f in fs["p4_base"].facts}, "E1  the base value is NOT deleted (lineage preserved)")
st = ST.policy_state(g, [BASE, ENDR, ENDX], fs, "2026-08-15")
es = {e.relation_id: e for e in st.effects}
ok(es[mo[0].rid].state == "operative", "E2  loss 15-08-2026 (after either reading of 01-06-2026) -> effect operative")
st = ST.policy_state(g, [BASE, ENDR, ENDX], fs, "2025-12-01")
ok({e.relation_id: e for e in st.effects}[mo[0].rid].state == "not_yet_effective",
   "E3  loss before the effective date -> not_yet_effective (the endorsement is not operative for that date)")
st = ST.policy_state(g, [BASE, ENDR, ENDX], fs, "2026-03-01")
e = {e.relation_id: e for e in st.effects}[mo[0].rid]
ok(e.state == "unresolved" and e.reason_code == "DATE_PARSE_AMBIGUOUS",
   "E4  loss between the two readings of 01-06-2026 (1 June / 6 January) -> unresolved, never guessed")
gu, fsu, _ = run(BASE, ENDU)
mu = rels(gu, "modifies", F(fsu, "p4_end_u", "1300000000")[0].fact_id)
st = ST.policy_state(gu, [BASE, ENDU], fsu, "2026-05-01")
ok(len(mu) == 1 and mu[0].strength == "strong" and {e.relation_id: e for e in st.effects}[mu[0].rid].state
   == "not_yet_effective" and st.status_at_loss == "in_period",
   "E5  unambiguous 15/06/2026, loss 01-05-2026 inside the period -> endorsement not yet effective")
WEAK = D("p4_ext", "## EXTENSION OF POLICY\n\nPolicy No: SYN-P4-END-01\n\nExtension Type : Extension of Policy Period\n\n"
         "| Extension Details | | |\n|---|---|---|\n| Cover Valid From | : | 15-APR-2027 |\n| Cover Valid Upto | : | 14-JUL-2027 |\n"
         "| Applicable Sum Insured during Extension Period | : | 43,79,69,332 |\n")
ok(WEAK.role.role == "endorsement" and WEAK.role.subrole == "extension_of_policy", "E6  fixture role: extension of policy (P2)")
gw, fsw, res = run(BASE, WEAK)
sound("E6", res)
ws = rels(gw, "modifies", F(fsw, "p4_ext", "437969332")[0].fact_id, base_si)
ok(len(ws) == 1 and ws[0].strength == "unresolved" and ws[0].status == "unresolved" and ws[0].scope_match == "unproven"
   and ws[0].reason_code == "SI_CONFLICT", "E6  'Applicable Sum Insured during Extension Period' with no wording -> unresolved")
ok([c.reason_code for c in gw.conflicts] == ["SI_CONFLICT"] and set(gw.conflicts[0].fact_ids) == {base_si, ws[0].source},
   "E6  both values kept as an SI_CONFLICT (conflict_unresolved) — no winner")
ok(not [r for r in gw.relations if r.type in ("component_of", "limits", "supersedes") and ws[0].source in (r.source, r.target)],
   "E6  the extension figure is never made a component, a cap or a superseding value")
st = ST.policy_state(gw, [BASE, WEAK], fsw, "2026-08-15")
ok({e.relation_id: e for e in st.effects}[ws[0].rid].state == "unresolved",
   "E6  a weak effect stays unresolved whatever the loss date")
st = ST.policy_state(gw, [BASE, WEAK], fsw, "2027-05-01")
ok(st.status_at_loss == "in_extension" and {e.relation_id: e for e in st.effects}[ws[0].rid].state == "unresolved",
   "E6  loss after expiry inside the printed extension window -> in_extension; the SI relationship stays unresolved")
LATE = D("p4_late", "## ENDORSEMENT\n\nEndorsement No: SYN-END-9\n\nPolicy No: SYN-P4-END-01\n\nIn consideration of the "
         "additional premium the schedule below is issued. All other terms and conditions remain unaltered.\n\n"
         "### SECTION I - MATERIAL DAMAGE\n\n| Item | Sum Insured (₹) |\n|---|---|\n| Plant & Machinery | 1,20,00,00,000 |\n")
gl, fsl, _ = run(BASE, LATE)
ml = rels(gl, "modifies")
ok(LATE.role.role == "endorsement" and len(ml) == 1 and ml[0].strength == "unresolved" and ml[0].reason_code == "SI_CONFLICT"
   and [c.reason_code for c in gl.conflicts] == ["SI_CONFLICT"] and not [r for r in gl.relations if r.type == "supersedes"],
   "E7  a later document restating a different sum insured with no modifying wording: unresolved + SI_CONFLICT "
   "('latest document wins' is forbidden)")
S2b = D("p4_base2", SCHED.format(no="SYN-P4-END-01") +
        "### SECTION I - MATERIAL DAMAGE\n\n| Item | Sum Insured (₹) |\n|---|---|\n| Plant & Machinery | 90,00,00,000 |\n")
gs, _fs, _ = run(BASE, S2b)
ok([c.reason_code for c in gs.conflicts] == ["SI_CONFLICT"] and not rels(gs, "modifies"),
   "E8  two schedules of one contract, different values: SI_CONFLICT only — neither 'modifies' the other")
try:
    M.Relation(type="supersedes", source="a", target="b", strength="strong", evidence=["modifying_wording"]).validate("Relation")
    ok(False, "E9  model: strong effect without period / scope")
except M.ModelError:
    ok(True, "E9  model: a strong effect without effective period + confirmed scope + wording is rejected")

# ═══ Q — policy state ═══════════════════════════════════════════════════════
print("\nQ  policy state")
Q1 = D("p4_state", "## POLICY SCHEDULE\n\nPolicy No: SYN-P4-STA-01\n\nPeriod of Insurance: 15/04/2026 to 14/04/2027 "
       "(including 4 weeks testing) plus 12 months maintenance period\n\nBreak period from 14/05/2026 to 20/05/2026\n\n"
       "Testing period: 4 weeks\n\nSum Insured: Rs 5,00,00,000\n")
g, fs, res = run(Q1)
sound("Q1", res)
s = ST.policy_state(g, [Q1], fs, "2026-05-17")
ok(s.status_at_loss == "in_break", "Q1  loss inside the printed break period -> in_break")
ok(s.period == ["2026-04-15", "2027-04-14"] and s.break_periods == [["2026-05-14", "2026-05-20"]],
   "Q1  period and break period as printed")
ok(ST.policy_state(g, [Q1], fs, "2026-08-01").status_at_loss == "in_period"
   and ST.policy_state(g, [Q1], fs, "2026-01-01").status_at_loss == "before_inception"
   and ST.policy_state(g, [Q1], fs, "2027-06-01").status_at_loss == "after_expiry",
   "Q1  in_period / before_inception / after_expiry")
names = {str(getattr(p.name, "value", p.name)).lower(): p for p in s.phases}
ok(any("testing" in n and p.allowed_duration == "4 weeks" for n, p in names.items())
   and all(p.actual_from is None and p.actual_to is None and p.actual_origin is None for p in s.phases),
   "Q2  'Testing period: 4 weeks' is an ALLOWED duration; no testing_start / testing_end fabricated")
ok(any(p.allowed_duration == "12 months" for p in s.phases), "Q2  maintenance: allowed duration only")
ok(not any(w.kind not in ("policy_period", "break_period") for w in s.windows),
   "Q2  no testing / maintenance WINDOW is derived from a duration")
s = ST.policy_state(g, [Q1], fs, None)
ok(s.status_at_loss == "unresolved" and s.reason_code == "LOSS_DATE_MISSING" and s.missing_facts == ["loss_date"]
   and all(d.state == "unresolved" for d in s.documents), "Q3  no loss date -> unresolved, LOSS_DATE_MISSING named")
ok(M.PolicyState.from_dict(s.to_dict()).to_dict() == s.to_dict(), "Q3  PolicyState round-trips through JSON")
try:
    ST.policy_state(g, [Q1], fs, "17/05/2026")
    ok(False, "Q4  a non-ISO loss date is refused")
except ValueError:
    ok(True, "Q4  a non-ISO loss date is refused (the caller normalises; nothing is guessed)")
Q5 = D("p4_state2", "## POLICY SCHEDULE\n\nPolicy No: SYN-P4-STA-02\n\nPeriod of Insurance: 01/04/2026 to 31/03/2027\n\n"
       "Sum Insured: Rs 5,00,00,000\n")
g5, fs5, _ = run(Q5)
ok(ST.policy_state(g5, [Q5], fs5, "2026-02-15").status_at_loss == "unresolved"
   and ST.policy_state(g5, [Q5], fs5, "2026-02-15").reason_code == "DATE_PARSE_AMBIGUOUS"
   and ST.policy_state(g5, [Q5], fs5, "2026-08-01").status_at_loss == "in_period",
   "Q5  an ambiguous inception (01/04 = 1 Apr or 4 Jan): decided only where every reading agrees")

# ═══ U — duplicates ═════════════════════════════════════════════════════════
print("\nU  duplicates")


def src(name):
    s = json.load(io.open(os.path.join(_TOOLS, "golden", "policy", "sources", name + ".json"), encoding="utf-8"))
    return LY.parse_document(s["doc_id"], s["pages"])


MCE = LY.parse_document("p4_dup", [{"page_no": 1, "method": "plumber", "text":
    "POLICY SCHEDULE Policy No. : SYN-P4-DUP-01 Period of Insurance : 15/04/2026 to 14/04/2027 Item Sum Insured "
    "Plant 1500000 Building 2500000 Stocks 2500000\n\n[TABLE]\nItem | Sum Insured\nPlant | 1500000\nBuilding | 2500000\n"
    "Stocks | 2500000\n[/TABLE]"}])
ok(any(b.duplicates for p in MCE.pages for b in p.blocks), "U1  fixture: the flowing text is a duplicate representation (P2)")
g, fs, res = run(MCE)
sound("U1", res)
du = rels(g, "duplicate_of")
ok(du and all("repeated_representation" in r.evidence for r in du), "U1  flowing text re-printing a table: linked duplicate_of")
ok(all(grp.canonical in grp.members and len(grp.members) >= 2 for grp in g.duplicates)
   and sum(len(grp.members) for grp in g.duplicates) == len(g.duplicates) + len(du),
   "U1  each group keeps EVERY representation (nothing collapsed away)")
ok(len(du) == 1 and all(r.source in {f.fact_id for f in fs["p4_dup"].facts} for r in du)
   and F(fs, "p4_dup", "1500000")[0].fact_id in {r.target for r in du},
   "U1  the unique value (15 L) is linked; 25 L printed in TWO cells stays unlinked (ambiguous); both representations remain facts")
P_BASE = D("p4_prem", SCHED.format(no="SYN-P4-PRM-01") + "| Premium | GST | Total |\n|---|---|---|\n| 1,00,000 | 18,000 | 1,18,000 |\n")
P_END = D("p4_prem_e", "## ENDORSEMENT\n\nEndorsement No: SYN-END-5\n\nPolicy No: SYN-P4-PRM-01\n\n"
          "| Premium | Stamp duty |\n|---|---|\n| 1,00,000 | 18,000 |\n")
g, fs, res = run(P_BASE, P_END)
sound("U2", res)
pk = [c for c in g.checks if c.kind == "premium"]
ok(len(pk) == 1 and pk[0].status == "ok" and pk[0].printed_total == "118000", "U2  premium + GST = total: premium check ok")
d = rels(g, "duplicate_of")
ok(len(d) == 1 and d[0].source == F(fs, "p4_prem_e", "100000")[0].fact_id and d[0].target == F(fs, "p4_prem", "100000")[0].fact_id
   and {"same_label", "same_value", "same_contract"} <= set(d[0].evidence),
   "U2  the endorsement restating 'Premium 1,00,000' is a duplicate (same label + value + contract)")
ok(not rels(g, "duplicate_of", F(fs, "p4_prem_e", "18000")[0].fact_id),
   "U2  18,000 labelled 'Stamp duty' vs 18,000 labelled 'GST': equal number alone is NOT a duplicate")
PM = D("p4_premx", SCHED.format(no="SYN-P4-PRM-02") + "| Premium | GST | Total |\n|---|---|---|\n| 1,00,000 | 18,000 | 1,20,000 |\n")
g, fs, res = run(PM)
pk = [c for c in g.checks if c.kind == "premium"]
ok(len(pk) == 1 and pk[0].status == "mismatch" and pk[0].reason_code == "PREMIUM_MISMATCH" and pk[0].difference == "2000",
   "U3  premium arithmetic that does not add up: PREMIUM_MISMATCH, never repaired (and never read as cover)")

# ═══ A — the same number everywhere ═════════════════════════════════════════
print("\nA  adversarial: same number")
SN = src("src_p3_same_number")
g, fs, res = run(SN)
sound("A1", res)
ten = {f.fact_id for f in F(fs, "src_p3_same_number", "100000000")}
tot = [f for f in F(fs, "src_p3_same_number", "100000000") if "total" in (f.grounding.row_label or "").lower()][0].fact_id
lim_ids = {f.fact_id for f in F(fs, "src_p3_same_number", "100000000") if (f.grounding.caption or "") == ""
           and "SECTION II" in " ".join(f.grounding.heading_path)}
bad = [r for r in g.relations if r.type in ("component_of", "percentage_of", "supersedes", "modifies", "duplicate_of")
       and r.source in ten and r.target in ten and not ({r.source, r.target} <= {x.node for x in []})
       and (r.source in lim_ids or r.target in lim_ids)]
ok(not bad, "A1  the location / TPL / debris 10 Cr are never related to the 10 Cr sum insured %s" % bad[:2])
ok(all(r.target == tot for r in rels(g, "component_of")) and all(r.strength == "candidate" for r in rels(g, "component_of")),
   "A1  inside the SI table the 10 Cr + 10 Cr rows vs a 10 Cr total: candidates with TOTAL_MISMATCH, never strong")
ok(not [r for r in g.relations if r.type == "duplicate_of" and r.source in ten and r.target in ten],
   "A1  equal amounts in different rows are never duplicates")
ok(not [r for r in g.relations if r.type == "deductible_for" and r.source in ten],
   "A1  a 10 Cr figure is never a deductible because a deductible prints the same number")
ok(sorted(r.target for f in ten for r in rels(g, "limits", f)) == ["scope:accident", "scope:location"],
   "A1  only the labels 'any one location' / 'any one accident' carry a scope")
SNB = D("p4_sn_base", SCHED.format(no="SYN-P4-SN-01") +
        "### SECTION I - MATERIAL DAMAGE\n\n| Item | Sum Insured (₹) |\n|---|---|\n| Plant & Machinery | 10,00,00,000 |\n\n"
        "### SECTION II - LIMITS\n\n| Description | Limit (₹) |\n|---|---|\n| Limit any one location | 10,00,00,000 |\n"
        "| Third party liability any one accident | 10,00,00,000 |\n")
SNE = D("p4_sn_end", "## ENDORSEMENT\n\nEndorsement No: SYN-END-4\n\nPolicy No: SYN-P4-SN-01\n\nIt is hereby noted that the "
        "insured has requested a survey. Estimated project cost stated by the insured: Rs 10 Crore.\n")
g, fs, res = run(SNB, SNE)
sound("A2", res)
e10 = F(fs, "p4_sn_end", "100000000")[0].fact_id
ok(not [r for r in g.relations if e10 in (r.source, r.target) and r.type != "duplicate_of"] and not g.conflicts,
   "A2  endorsement '10 Cr' = base SI = location limit = TPL: no supersedes / modifies / component relation, no conflict")

# ═══ X — generic classes the real corpus exposed (each a synthetic fixture) ═
print("\nX  corpus-derived generic classes")
X1 = D("p4_prev", "## POLICY SCHEDULE\n\nPolicy no. : SYN-P4-PRV-02 Period of Insurance: 15/04/2026 to 14/04/2027\n\n"
       "Prev. Policy no. : SYN-P4-PRV-01 Insured: Synthetic Mills Ltd\n\nSum Insured: Rs 5,00,00,000\n")
g, fs, res = run(X1)
ok(not g.conflicts and {(i.kind, i.raw) for i in g.identifiers} == {("policy_no", "SYN-P4-PRV-02"), ("renewal_of", "SYN-P4-PRV-01")},
   "X1  'Prev. Policy no.' is the renewal link, not a second policy number (no false FACT_CONFLICT)")
X2s = D("p4_mb", SCHED.format(no="SYN-P4-ANN-01") + "| Item | Sum Insured (₹) |\n|---|---|\n| Total Sum Insured | 6,00,000 |\n")
X2a = D("p4_mb_list", "## ANNEXURE\n\nList of machinery\n\n| Sl. No. | Description | Sum Insured |\n|---|---|---|\n"
        "| 1 | Motor | 2,50,000 |\n| 2 | Pump | 3,50,000 |\n| | Total | 6,00,000 |\n")
g, fs, res = run(X2s, X2a)
sound("X2", res)
ok(not rels(g, "modifies") and not g.conflicts,
   "X2  an annexure item list is read beside the schedule, never as an amendment (no modifies / SI_CONFLICT per item)")
ok(len([r for r in rels(g, "component_of") if r.strength == "strong"]) == 2,
   "X2  the annexure's own items reconcile to the annexure's own total")
X3 = D("p4_flt_wording", SCHED.format(no="SYN-P4-FLW-01") +
       "### Stocks at many locations on floater basis\n\n| | Condition |\n|---|---|\n"
       "| i. | You have declared all locations, and these are shown in the schedule |\n| ii. | Maximum cover 10% |\n\n"
       "Declared value 4,00,000\n")
g, fs, res = run(X3)
ok(not rels(g, "shares_floater_si") and not g.locations,
   "X3  a floater HEADING over a wording table: no floater value, no location list invented")
X4 = D("p4_running", SCHED.format(no="SYN-P4-RUN-01") +
       "| Description | Amount (₹) |\n|---|---|\n| Fire Premium | 5,331 |\n| Terrorism Premium | 480 |\n"
       "| Total Premium (Before GST) | 5,811 |\n| CGST | 523 |\n| SGST | 523 |\n| Gross Premium Total | 6,857 |\n")
g, fs, res = run(X4)
k = {c.printed_total: c for c in g.checks}
ok(k.get("5811") and k["5811"].status == "ok" and k.get("6857") and k["6857"].status == "ok"
   and set(k["6857"].component_ids) == {f.fact_id for v in ("5811", "523") for f in F(fs, "p4_running", v)
                                        if f.grounding.cell_id},
   "X4  a running total (subtotal + GST lines) reconciles through its printed subtotal")
X5 = D("p4_round", SCHED.format(no="SYN-P4-RND-01") +
       "| Risk Location | Fire Premium (INR) | Add On Premium (INR) | Terrorism Premium (INR) | Total Premium (INR) |\n"
       "|---|---|---|---|---|\n| Location 1 | 5331 | 0 | 480.48 | 5,811.00 |\n")
g, fs, res = run(X5)
k = [c for c in g.checks if c.kind == "premium"]
ok(len(k) == 1 and k[0].status == "mismatch" and k[0].computed_total == "5811.48" and k[0].difference == "-0.48",
   "X5  a printed rounding difference (5331 + 0 + 480.48 vs 5,811.00) is flagged, never rounded away")
X6 = D("p4_totonly", SCHED.format(no="SYN-P4-TOT-02") +
       "| Description | Amount (₹) |\n|---|---|\n| Total Fire Premium | 5,331 |\n| Total Terrorism Premium | 480 |\n")
g, fs, res = run(X6)
ok(not g.checks and not rels(g, "component_of"), "X6  a 'total' set against nothing but another total proves nothing: no check")
X7 = D("p4_sitax", SCHED.format(no="SYN-P4-TAX-01") +
       "| Description | Sum Insured (₹) |\n|---|---|\n| Taxes as applicable | 3,111 |\n| Cess | 0 |\n| Total Sum Insured | 5,00,000 |\n")
g, fs, res = run(X7)
ok(not rels(g, "component_of") and not g.checks, "X7  a sum-insured total is never summed from tax / cess lines")
try:
    RC.reconcile([X1, X1])
    ok(False, "X8  duplicate document ids refused")
except ValueError:
    ok(True, "X8  the same document handed in twice is refused (ids must be unique)")

# ═══ G — 03986 regression replay ════════════════════════════════════════════
print("\nG  regression replay (a stored marine-cum-erection case)")
_case = os.path.join(_ROOT, "storage", "uploads", "AKG_MB_26-27_03986")
if os.path.isdir(_case) and os.path.isfile(os.path.join(_case, "Policy.PDF")):
    from backend.ocr.engine import _plumber_all_pages
    docs = []
    for fn in ("Policy.PDF", "RT_-1_dae28c58.pdf"):
        p = os.path.join(_case, fn)
        s = os.stat(p)
        docs.append(LY.parse_document(fn, [{"page_no": i + 1, "text": t, "method": "plumber"}
                                           for i, t in enumerate(_plumber_all_pages(p, s.st_size, s.st_mtime))]))
    g, fs, res = run(*docs)
    sound("G1", res)
    cev = F(fs, "Policy.PDF", "3045120000")[0].fact_id
    parts = {F(fs, "Policy.PDF", v)[0].fact_id for v in ("1692378771", "552980179", "799761050")}
    cr = rels(g, "component_of", target=cev)
    ok(parts <= {r.source for r in cr} and all(r.strength == "strong" and len(set(r.evidence) - {"exact_arithmetic"}) >= 2
                                               for r in cr if r.source in parts),
       "G1  CEV 3,04,51,20,000 <- indigenous machinery + erection + permanent civil works: strong, >= 2 structural signals")
    k = [c for c in g.checks if c.total_id == cev]
    ok(k and k[0].status == "ok", "G1  the CEV reconciles exactly with its printed components")
    ext = F(fs, "RT_-1_dae28c58.pdf", "437969332")[0].fact_id
    er = [r for r in g.relations if ext in (r.source, r.target) and r.type != "duplicate_of"]
    ok(len(er) == 1 and er[0].type == "modifies" and er[0].target == cev and er[0].strength == "unresolved"
       and er[0].scope_match == "unproven", "G1  extension 'Applicable Sum Insured' vs CEV: unresolved (never replaces / caps / joins)")
    ok(any(c.reason_code == "SI_CONFLICT" and set(c.fact_ids) == {cev, ext} for c in g.conflicts), "G1  SI_CONFLICT keeps both")
    m6 = [r for r in g.references if "memo 6" in r.text.lower()]
    ok(m6 and all(r.resolution_status == "missing" for r in m6), "G1  'as per Memo 6' -> missing (never invented)")
    tp = [r for r in g.references if r.text.lower().startswith("testing period excess")]
    ok(tp and all(r.resolution_status == "resolved" for r in tp)
       and len({r.target_id for r in tp}) == 1, "G1  'minimum of testing period excess' -> the one testing-period excess")
    ok(any(r.type == "percentage_of" and r.target == F(fs, "Policy.PDF", "1692378771")[0].fact_id
           and "cross_reference_wording" in r.evidence and r.strength == "corroborative_only" for r in g.relations),
       "G1  '... as per 1(b) above' 10% relation: corroborative_only with the cross-reference")
    ok(any(k.kind == "premium" and k.status == "ok" for k in g.checks), "G1  premium + GST + stamp duty = total")
    s = ST.policy_state(g, docs, fs, "2026-08-18")
    ok(s.status_at_loss == "in_period" and s.period == ["2026-02-19", "2027-01-31"], "G1  state at the loss date: in_period")
    ok(all(p.actual_from is None for p in s.phases) and any(p.allowed_duration == "1 months" for p in s.phases),
       "G1  '(including 1 months Testing)' is an allowed duration only")
else:
    print("  SKIP  stored case not on this machine")

# ═══ C — real corpus ════════════════════════════════════════════════════════
print("\nC  real corpus")
POLICY_ROLES = {"schedule", "endorsement", "annexure", "wording", "declaration", "policy_candidate"}
STATS = {"cases": 0, "docs": 0, "relations": {}, "checks": {}, "refs": {}, "conflicts": 0, "secs": 0.0}


def sweep(where, groups):
    bad = []
    for name, docs in groups:
        docs = [d for d in docs if d.role and d.role.role in POLICY_ROLES]
        if not docs:
            continue
        t0 = time.time()
        g, fs, (errs, same, rt) = run(*docs)
        STATS["secs"] += time.time() - t0
        STATS["cases"] += 1
        STATS["docs"] += len(docs)
        if errs or not same or not rt:
            bad.append((name, "integrity", errs[:2], same, rt))
        for r in g.relations:
            STATS["relations"][r.type] = STATS["relations"].get(r.type, 0) + 1
            if r.type == "component_of" and r.strength == "strong" and len(set(r.evidence) - {"exact_arithmetic"}) < 2:
                bad.append((name, "component_of on < 2 structural signals", r.rid))
            if r.type in ("modifies", "supersedes", "extends", "restricts") and r.strength == "strong" \
                    and RC.lineage_kind(g, RC_doc(r.source), RC_doc(r.target)) != "same_policy":
                bad.append((name, "strong effect across contracts", r.rid))
            if r.type == "percentage_of" and r.strength == "strong" and "percentage_wording" not in r.evidence:
                bad.append((name, "strong percentage without wording", r.rid))
            if r.type != "duplicate_of" and r.source == r.target:
                bad.append((name, "self relation", r.rid))
        for c in g.checks:
            STATS["checks"]["%s:%s" % (c.kind, c.status)] = STATS["checks"].get("%s:%s" % (c.kind, c.status), 0) + 1
            if c.status == "mismatch" and (c.printed_total is None or c.computed_total is None):
                bad.append((name, "mismatch without printed / computed", c.check_id))
        for x in g.references:
            STATS["refs"][x.resolution_status] = STATS["refs"].get(x.resolution_status, 0) + 1
            if x.resolution_status == "ambiguous" and len(x.candidates) < 2:
                bad.append((name, "ambiguous with < 2 candidates", x.rid))
        STATS["conflicts"] += len(g.conflicts)
        for ld in (None, "2026-08-18"):
            try:
                s = ST.policy_state(g, docs, fs, ld)
                if M.PolicyState.from_dict(s.to_dict()).to_dict() != s.to_dict():
                    bad.append((name, "state round trip"))
                if any(p.actual_from or p.actual_to for p in s.phases):
                    bad.append((name, "actual phase dates fabricated"))
                if ld is None and s.status_at_loss != "unresolved":
                    bad.append((name, "state decided without a loss date"))
            except Exception as ex:  # noqa: BLE001
                bad.append((name, "state raised", repr(ex)[:120]))
    ok(not bad, "C  %s: integrity, >= 2 structural signals, no cross-contract strong effect, no fabricated state %s"
       % (where, bad[:4]))


def RC_doc(x):
    return x[4:] if x.startswith("doc:") else re.split(r"[#@]", x)[0]


groups = []
up = os.path.join(_ROOT, "storage", "uploads")
if os.path.isdir(up):
    from backend.ocr.engine import _plumber_all_pages
    for case in sorted(os.listdir(up)):
        docs = []
        for fp in sorted(glob.glob(os.path.join(up, case, "*"))):
            if not fp.lower().endswith(".pdf"):
                continue
            try:
                s = os.stat(fp)
                texts = _plumber_all_pages(os.path.abspath(fp), s.st_size, s.st_mtime)
            except Exception:  # noqa: BLE001
                continue
            if any((t or "").strip() for t in texts):
                docs.append(LY.parse_document(os.path.basename(fp),
                                              [{"page_no": i + 1, "text": t, "method": "plumber"} for i, t in enumerate(texts)]))
        if docs:
            groups.append((case, docs))
if groups:
    sweep("stored uploads grouped by case (%d cases)" % len(groups), groups)
else:
    print("  SKIP  no storage/uploads on this machine")
cache = sorted(glob.glob(os.path.join(_ROOT, "storage", "ocr_cache", "*.json")))
cgroups = []
for pth in cache:
    try:
        d = json.load(io.open(pth, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        continue
    pages = [{"page_no": pg.get("page", i + 1), "text": pg.get("text") or "", "method": str(pg.get("method") or "")}
             for i, pg in enumerate(d.get("pages") or []) if isinstance(pg, dict)]
    if pages:
        cgroups.append((os.path.basename(pth)[:8], [LY.parse_document(os.path.basename(pth)[:8], pages)]))
if cgroups:
    sweep("OCR cache documents (%d)" % len(cgroups), cgroups)
if os.getenv("POLICY_LAYOUT_CASES", "1") != "0":
    files = sorted(f for f in glob.glob(os.path.join(_ROOT, "Cases", "**", "*"), recursive=True)
                   if f.lower().endswith(".pdf") and "police" not in f.lower()
                   and any(k in os.path.basename(f).lower() for k in ("polic", "schedule", "endors")))
    by_dir = {}
    if files:
        from backend.ocr.engine import _plumber_all_pages
        for fp in files:
            s = os.stat(fp)
            texts = _plumber_all_pages(os.path.abspath(fp), s.st_size, s.st_mtime)
            by_dir.setdefault(os.path.dirname(fp), []).append(LY.parse_document(
                os.path.basename(fp), [{"page_no": i + 1, "text": t, "method": "plumber"} for i, t in enumerate(texts)]))
        sweep("Cases/ policy PDFs grouped by folder (%d)" % len(by_dir), sorted(by_dir.items()))
print("  corpus: %d case groups, %d policy documents, relations %s, checks %s, references %s, conflicts %d, %.1fs"
      % (STATS["cases"], STATS["docs"], STATS["relations"], STATS["checks"], STATS["refs"], STATS["conflicts"], STATS["secs"]))

# ═══ Z — no decision logic, offline, no case literal ════════════════════════
print("\nZ  no decision logic / offline / unwired")
import ast  # noqa: E402

FORBID = re.compile(r"operative_value|applicab|admissib|derivation_role|insuring_status|coverage_status|engage|trigger_met|"
                    r"primary_si|select_si|choose|responds|breach|winner", re.I)
for mod in ("reconcile", "state"):
    path = os.path.join(_ROOT, "backend", "policy_engine", mod + ".py")
    tree = ast.parse(io.open(path, encoding="utf-8").read())
    idents = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            idents.add(node.id)
        elif isinstance(node, ast.Attribute):
            idents.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            idents.add(node.name)
        elif isinstance(node, ast.arg):
            idents.add(node.arg)
    hits = sorted(i for i in idents if FORBID.search(i))
    ok(not hits, "Z  %s.py: no claim-decision identifier (operative value / applicable / admissible / breach ...) %s" % (mod, hits))
    imports = {(n.module or "") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
              {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    ok(all(m.startswith("backend.policy_engine") or m in ("__future__", "re", "io", "json", "os", "dataclasses", "decimal",
                                                          "typing") for m in imports),
       "Z  %s.py imports no provider / pipeline / network module %s" % (mod, sorted(imports)))
_src = "".join(io.open(os.path.join(_ROOT, "backend", "policy_engine", m), encoding="utf-8").read()
               for m in ("reconcile.py", "state.py")) + io.open(RC.SIGNALS_PATH, encoding="utf-8").read()
lits = [p for p in (r"AKG", r"/26-27/", r"\b0\d{4}\b", r"\d{7,}", r"New India", r"Bajaj", r"SBI", r"IFFCO", r"Tokio",
                    r"ICICI", r"HDFC", r"Reliance", r"Tata AIG", r"03986", r"Munich", r"\bEAR\b", r"\bMCE\b",
                    r"policy_family", r"Completely Erected Value") if re.search(p, _src)]
ok(not lits, "Z  no case / insurer / family literal in reconcile.py / state.py / the signals file %s" % lits)
ok(not re.search(r"completely\s+erected\s+value.*primary|primary.*completely", _src, re.I),
   "Z  a total-like label is a recognition signal, never 'always primary'")
from backend.policy_engine import engine_version  # noqa: E402
_old = os.environ.pop("POLICY_ENGINE", None)
ok(engine_version() == "v1", "Z  POLICY_ENGINE still defaults to v1")
if _old is not None:
    os.environ["POLICY_ENGINE"] = _old
_imp = [p for p in glob.glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True)
        if os.sep + "policy_engine" + os.sep not in p and "policy_engine" in io.open(p, encoding="utf-8", errors="ignore").read()]
_imp += [p for p in glob.glob(os.path.join(_ROOT, "frontend", "**", "*.py"), recursive=True)
         if "policy_engine" in io.open(p, encoding="utf-8", errors="ignore").read()]
ok(not _imp, "Z  nothing in the pipeline / frontend imports the engine (v2 unwired) %s" % _imp)

print("\n%d checks, %d failed" % (CHECKS[0], CHECKS[1]))
sys.exit(1 if CHECKS[1] else 0)
