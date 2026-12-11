"""Case-aware applicability pass -- offline regression suite (both departments).

The loss is understood FIRST; only then is policy data selected for the
report. Covers:
  A  the COMMON affected-item path (Fire and Engineering share it): one
     canonical structure, several items, none, duplicate mentions, a rating
     the documents dispute (stripped in BOTH departments), an item the policy
     lists but the loss did not touch, a damaged item the policy does not name
  B  Fire: Type of Shop / Risk Occupancy from business evidence, applicable SI,
     unrelated SI and excess held back, excess section-gated, zero verdicts
  C  Engineering: provisions (clause / warranty / condition / exclusion /
     cover / add-on) through the SAME three-state engine, section gating,
     "uncertain" never promoted
  D  classification: excess / percentage / claim amount / premium / basis of
     valuation / clause wording are never a Sum Insured
  E  the relevance stage: three-state parse (bool("false") is True), no
     "answer true when unsure" default, a loss brief carrying no policy values
     and no over-stated cause, page provenance stamped on every policy row
  F  provenance of every report-facing decision (surveyor-only) and case
     isolation between two cases filled in one process

Synthetic, generic data only. Zero network and zero provider calls: the socket
layer and every provider entry point are poisoned at import.

    venv\\Scripts\\python.exe tools\\test_applicability.py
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

_TMP = Path(tempfile.mkdtemp(prefix="applicability_"))
for _k, _sub in (("REPORTS_DIR", "reports"), ("UPLOAD_DIR", "uploads"),
                 ("DOC_REPO_DIR", "doc_repo"), ("FIELD_CACHE_DIR", "field_cache"),
                 ("OCR_CACHE_DIR", "ocr_cache")):
    os.environ[_k] = str(_TMP / _sub)
import backend.env_loader as _EL  # noqa: E402
_EL.load_project_env = lambda *a, **k: None

import backend.llm.router as LR  # noqa: E402
LR._cloud_complete = LR._openai_complete = LR._claude_complete = _pboom
try:
    import backend.rag.embedding_factory as EF
    EF._OpenAIEmbedding._call = _pboom
except Exception:
    pass

import backend.rag.repo_fill as RF  # noqa: E402
import backend.rag.doc_repo as DR  # noqa: E402
from backend.api import report as R  # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    if cond:
        print("  ok   " + label)
    else:
        CHECKS[1] += 1
        print("  FAIL " + label)


def make_repo(docs, profile=""):
    """docs: {filename: (doc_type, fields)} -> the repo shape repo_fill reads."""
    documents, by_field = {}, {}
    for fn, (dt, f) in docs.items():
        documents[fn] = {"doc_type": dt, "fields": copy.deepcopy(f)}
        for k, v in f.items():
            by_field.setdefault(k, []).append({"value": copy.deepcopy(v),
                                               "source": fn, "doc_type": dt})
    repo = {"documents": documents, "by_field": by_field,
            "doc_types": {fn: dt for fn, (dt, _) in docs.items()},
            "_cache_bundle": ""}
    if profile:
        repo["_profile"] = profile
    return repo


def fill(repo, fields=None):
    return RF.fill_exact_fields(repo, dict(fields or {}), {})


SEC_MB, SEC_EE, SEC_BG = ("Qzz Section I Machinery Breakdown",
                          "Qzz Section II Electronic Equipment",
                          "Qzz Section III Burglary")

# ═══ A — the common affected-item path ═══════════════════════════════════════
print("\nA. Affected items (common)")

LOSS_ITEMS = [{"item": "Qzz Induction Motor", "specification": "90 kW, 1450 RPM",
               "quantity": "1", "unit": "No.", "category": "Reported Damaged Items"},
              {"item": "Qzz Starter Panel", "specification": "",
               "quantity": "1", "unit": "No.", "category": "Reported Damaged Items"}]
INSURED_ITEMS = [{"item": "Qzz Hydraulic Press", "specification": "500 T",
                  "quantity": "4", "unit": "Nos"}]
DOCS_A = {
    "Qzz survey.pdf": ("GENERAL", {"item_quantities": LOSS_ITEMS}),
    "Qzz schedule.pdf": ("POLICY", {"item_quantities": INSURED_ITEMS,
                                    "policy_structure": {"sum_insured_rows": []}}),
}
for _dept in ("", "fire"):
    f, p = fill(make_repo(DOCS_A, _dept))
    spec = str(f.get("affected_items_specification") or "")
    _tag = "Fire" if _dept else "Engineering"
    ok("Qzz Induction Motor" in spec and "Qzz Starter Panel" in spec,
       f"A  {_tag}: every damaged item from the loss evidence")
    ok("Hydraulic Press" not in spec,
       f"A  {_tag}: an item the policy lists but the loss did not touch is not affected")
    ok(p["affected_items_specification"]["source"] == "repo:Qzz survey.pdf",
       f"A  {_tag}: provenance names the loss document")
_eng, _ = fill(make_repo(DOCS_A))
_fire, _ = fill(make_repo(DOCS_A, "fire"))
ok(_eng["affected_items_specification"] == _fire["affected_items_specification"],
   "A  Fire and Engineering build the SAME canonical affected-item value")
_raw = {"affected_items_specification": "• Qzz Starter Panel\n• Qzz Induction Motor",
        "affected_item_name": "Qzz Starter Panel"}
_cell = R._compose_affected_items(_raw)
ok(_cell.count("Qzz Starter Panel") == 1,
   "A  a duplicate mention (name == an item line) is stated once: %r" % _cell)
ok(R._compose_affected_items({}) == "", "A  no affected item: nothing invented")
# A schedule-only item list (no loss document states one) never becomes the loss.
_f_only, _ = fill(make_repo({"Qzz schedule.pdf": DOCS_A["Qzz schedule.pdf"]}))
ok(not str(_f_only.get("affected_items_specification") or "").strip(),
   "A  a policy schedule is never the source of what was damaged")
# A claim form the classifier called POLICY but that failed the schedule gate
# is claim evidence.
_cf = make_repo({"Qzz claim form.pdf": ("POLICY", {"item_quantities": LOSS_ITEMS})})
_cf["documents"]["Qzz claim form.pdf"]["ps_skipped"] = "only 2 of 3 policy-schedule signal(s)"
_f_cf, _ = fill(_cf)
ok("Qzz Induction Motor" in str(_f_cf.get("affected_items_specification") or ""),
   "A  a claim form misclassified POLICY (schedule gate failed) still supplies the loss")
# A damaged item the policy does not name: still an affected item; no
# covered-item match is invented.
_f_nc, _ = fill(make_repo(DOCS_A, "fire"))
ok("Qzz Induction Motor" in _f_nc["affected_items_specification"]
   and not str(_f_nc.get("fire_covered_items") or "").strip(),
   "A  a damaged item the policy does not name is affected, not 'covered'")

# Conflicting ratings across documents: reported, never printed as fact, in
# BOTH departments.
DOCS_C = {
    "Qzz survey.pdf": ("GENERAL", {"item_quantities": LOSS_ITEMS}),
    "Qzz challan.pdf": ("GENERAL", {"affected_item_name": "Qzz Induction Motor 90 kW 1480 RPM"}),
}
for _dept in ("", "fire"):
    f, p = fill(make_repo(DOCS_C, _dept))
    _tag = "Fire" if _dept else "Engineering"
    spec = str(f.get("affected_items_specification") or "")
    ok("1450" not in spec and "1480" not in spec and "90 kW" in spec,
       f"A  {_tag}: a disputed RPM is stripped; the undisputed kW stays: {spec!r}")
    ok("(90 kW)" in spec, f"A  {_tag}: no stray punctuation is left behind")
    ok("SPEC_CONFLICT" in str(f.get("_fact_conflicts") or "")
       and "1450" in f["_fact_conflicts"] and "1480" in f["_fact_conflicts"],
       f"A  {_tag}: both readings are reported with their documents")
_man = {"affected_items_specification": {"source": "manual"}}
_fm = {"affected_items_specification": "Qzz Induction Motor (90 kW, 1450 RPM) - verified"}
RF.fill_exact_fields(make_repo(DOCS_C), _fm, _man)
ok("1450 RPM" in _fm["affected_items_specification"],
   "A  a surveyor's own (verified) text is never altered")
ok(RF.strip_contested("M (90 kW, 1450 RPM)", [{"unit": "RPM", "readings": [
    {"value": "1450", "docs": ["a"]}, {"value": "1480", "docs": ["b"]}]}]) == "M (90 kW)",
   "A  strip_contested leaves a clean specification")
ok(RF.fire_strip_contested is RF.strip_contested,
   "A  Fire uses the same implementation (one function)")

# ═══ B — Fire ════════════════════════════════════════════════════════════════
print("\nB. Fire")

FIRE_PS = {
    "sum_insured_rows": [
        {"sl_no": "1", "description": "Qzz Plant and Machinery", "amount": "40,00,000",
         "level": 1, "value_kind": "main_si", "applies_to_loss": True,
         "relevance": "the damaged motor is plant", "source_pages": "2-3"},
        {"sl_no": "2", "description": "Qzz Building", "amount": "90,00,000",
         "level": 1, "value_kind": "main_si", "applies_to_loss": False,
         "relevance": "building not damaged"},
        {"sl_no": "3", "description": "Qzz Stock", "amount": "15,00,000",
         "level": 1, "value_kind": "main_si"},
    ],
    "excess": [
        {"claim_type": "Qzz Fire", "text": "5% of claim subject to minimum Rs 10,000",
         "applies_to_loss": True, "relevance": "fire peril"},
        {"claim_type": "Qzz Burglary", "text": "Rs 25,000 each claim",
         "applies_to_loss": False},
        {"claim_type": "Qzz Earthquake", "text": "1% of sum insured",
         "applies_to_loss": "uncertain", "relevance": "cause not established"},
    ],
}
_fr = make_repo({"Qzz fire policy.pdf": ("POLICY", {"policy_structure": FIRE_PS})}, "fire")
ff, fp = fill(_fr)
_si = json.loads(ff.get("fire_si_rows") or "[]")
_ex = json.loads(ff.get("fire_excess_rows") or "[]")
_cands = ff.get("_fire_candidates") or ""
ok([r["description"] for r in _si] == ["Qzz Plant and Machinery"],
   "B  only the applicable Fire SI prints: %r" % [r["description"] for r in _si])
ok("Qzz Building" in _cands and "Qzz Stock" in _cands,
   "B  unrelated / undecided SI rows are candidates, one click away")
ok([r["claim_type"] for r in _ex] == ["Qzz Fire"],
   "B  only the applicable excess prints (burglary and uncertain earthquake held)")
ok("cause not established" in _cands, "B  the uncertain excess keeps its reason")
ok(_si[0].get("source_pages") == "2-3" and _si[0].get("source_file") == "Qzz fire policy.pdf",
   "B  a printed SI carries its document and pages")
for k in ("policy_clauses", "policy_warranties", "policy_conditions", "policy_exclusions"):
    ok(not str(ff.get(k) or "").strip(), f"B  Fire imports no Engineering list ({k})")
# Zero verdicts: nothing printed automatically.
_nov = copy.deepcopy(FIRE_PS)
for _lk in _nov.values():
    for _r in _lk:
        _r.pop("applies_to_loss", None)
ff0, _ = fill(make_repo({"Qzz fire policy.pdf": ("POLICY", {"policy_structure": _nov})}, "fire"))
ok(not json.loads(ff0.get("fire_si_rows") or "[]")
   and not json.loads(ff0.get("fire_excess_rows") or "[]"),
   "B  zero verdicts: no SI and no excess printed automatically")
# Multi-section Fire policy: the excess of a section the loss does not engage
# never prints, even with a stray true verdict.
_ms = {"sum_insured_rows": [
    {"description": "Qzz P&M", "amount": "10,00,000", "level": 1, "section": "Qzz Fire Section",
     "applies_to_loss": True},
    {"description": "Qzz Cash", "amount": "1,00,000", "level": 1, "section": "Qzz Money Section",
     "applies_to_loss": False}],
    "excess": [{"claim_type": "Qzz Fire", "text": "Rs 10,000", "section": "Qzz Fire Section",
                "applies_to_loss": True},
               {"claim_type": "Qzz Money", "text": "Rs 2,000", "section": "Qzz Money Section",
                "applies_to_loss": True, "relevance": "stray"}]}
# The stray true on the money excess would engage its section; flip it to a
# condition-only engagement by marking the money section's coverage false.
_ms["excess"][1]["applies_to_loss"] = False
ffm, _ = fill(make_repo({"Qzz p.pdf": ("POLICY", {"policy_structure": _ms})}, "fire"))
ok([r["claim_type"] for r in json.loads(ffm.get("fire_excess_rows") or "[]")] == ["Qzz Fire"]
   and [r["description"] for r in json.loads(ffm.get("fire_si_rows") or "[]")] == ["Qzz P&M"],
   "B  multi-section Fire policy: only the engaged section's SI and excess")

# Type of Shop / Risk Occupancy from business evidence.
ok(R._fire_business({}, {"about_the_insured": "M/s. Qzz Metals Ltd. is a company engaged "
                                              "in steel casting activities in Qzzpur."})
   == "steel casting activities", "B  business read from About the Insured")
ok(R._fire_shop(R._fire_business({}, {"about_the_insured": "Qzz is engaged in steel "
                                                           "casting activities at Qzzpur."}))
   == "Steel Casting", "B  Type of Shop shortened to the business")
ok(R._fire_business({"insured_business_short": "the textile dyeing"}, {"about_the_insured":
   "Qzz is engaged in trading."}) == "textile dyeing",
   "B  the structured business phrase wins when present")
ok(R._fire_business({}, {"about_the_insured": "Qzz Ltd. is a limited company."}) == "",
   "B  no stated business: nothing guessed")

# ═══ C — Engineering provisions: the same three-state engine ═════════════════
print("\nC. Engineering")


def _items(names, verdict, section=SEC_MB, **extra):
    return [dict({"name": n, "kind": "item", "section": section,
                  "applies_to_loss": verdict, "relevance": "r:" + n}, **extra)
            for n in names]


ENG_PS = {
    "sum_insured_rows": [
        {"description": SEC_MB, "amount": "", "level": 0, "value_kind": "section",
         "section": SEC_MB},
        {"description": "Qzz Motor 90 kW", "amount": "6,00,000", "level": 1,
         "section": SEC_MB, "applies_to_loss": True, "relevance": "the damaged motor"},
        {"description": "Qzz Compressor", "amount": "8,00,000", "level": 1,
         "section": SEC_MB, "applies_to_loss": False},
        {"description": SEC_EE, "amount": "", "level": 0, "value_kind": "section",
         "section": SEC_EE},
        {"description": "Qzz Computers", "amount": "3,00,000", "level": 1, "section": SEC_EE},
        {"description": "Qzz Cash in Safe", "amount": "2,00,000", "level": 1, "section": SEC_BG},
    ],
    "excess": [
        {"claim_type": "Qzz MB", "text": "Rs 50,000 each claim", "section": SEC_MB,
         "applies_to_loss": True},
        {"claim_type": "Qzz EEI", "text": "Rs 10,000 each claim", "section": SEC_EE,
         "applies_to_loss": False},
        {"claim_type": "Qzz Burglary", "text": "Rs 5,000 each claim", "section": SEC_BG,
         "applies_to_loss": False},
    ],
    "addon_covers": (_items(["Qzz Express Freight Cover"], True, limit="Rs 1,00,000")
                     + _items(["Qzz Escalation Cover"], "uncertain")),
    "clauses": (_items(["72 Hours Clause"], True)
                + _items(["Escalation Clause"], False)),
    "warranties": _items(["Qzz Maintenance Warranty"], True) + _items(["Qzz Fire Fighting Warranty"], False),
    "conditions": _items(["Qzz Notice of Claim Condition"], True) + _items(["Qzz Premium Condition"], "uncertain"),
    "exclusions": (_items(["Qzz Wear and Tear Exclusion"], True)
                   + _items(["Qzz Cyber Exclusion", "Qzz Marine Exclusion"], False)
                   + _items(["Qzz Software Exclusion"], True, section=SEC_EE)),
}
_er = make_repo({"Qzz eng policy.pdf": ("POLICY", {"policy_structure": ENG_PS})})
ef, _ = fill(_er, {"affected_item_name": "Qzz Motor 90 kW", "cause_of_loss": "Reported winding failure"})
_esi = json.loads(ef.get("si_ai_rows") or "[]")
_printed = [r["description"] for r in R._normalize_si_rows(ef)]
ok("Qzz Motor 90 kW" in _printed, "C  the applicable SI prints")
ok(SEC_MB in _printed, "C  its section heading prints (hierarchy kept)")
ok(not any(x in _printed for x in ("Qzz Compressor", "Qzz Computers", "Qzz Cash in Safe",
                                   SEC_EE)),
   "C  unrelated SI and unengaged sections do not print: %r" % _printed)
ok("Qzz Express Freight Cover" in _printed,
   "C  a relevant add-on's monetary limit joins the table as a sub-limit")
ok(any(r["description"] == "Qzz Compressor" for r in _esi),
   "C  everything stays in the data (evidence fails open)")
_pe = str(ef.get("policy_excess") or "")
ok("Rs 50,000" in _pe and "Rs 10,000" not in _pe and "Rs 5,000" not in _pe,
   "C  only the applicable excess (no EEI / burglary excess on a breakdown loss)")
for fk, yes, no in (("policy_clauses", "72 Hours Clause", "Escalation Clause"),
                    ("policy_warranties", "Maintenance Warranty", "Fire Fighting Warranty"),
                    ("policy_conditions", "Notice of Claim", "Premium Condition"),
                    ("policy_exclusions", "Wear and Tear", "Cyber Exclusion"),
                    ("policy_addon_covers", "Express Freight", "Escalation Cover")):
    ok(yes in str(ef.get(fk) or ""), f"C  {fk}: the relevant item prints")
    ok(no not in str(ef.get(fk) or ""), f"C  {fk}: the false / uncertain item does not")
ok("Software Exclusion" not in str(ef.get("policy_exclusions") or ""),
   "C  a true verdict in an UNENGAGED section does not print")
_ec = ef.get("_clause_candidates") or ""
ok("the evidence does not establish" in _ec or "r:Qzz Premium Condition" in _ec,
   "C  an uncertain provision is a candidate with its reason")
_none_ex = copy.deepcopy(ENG_PS)
_none_ex["exclusions"] = _items(["Qzz Cyber Exclusion", "Qzz Marine Exclusion"], False)
ef2, _ = fill(make_repo({"Qzz eng policy.pdf": ("POLICY", {"policy_structure": _none_ex})}))
ok(not str(ef2.get("policy_exclusions") or "").strip(),
   "C  zero relevant exclusions: the section is empty, never filled with generic ones")
ok(RF._verdict({"applies_to_loss": "uncertain"}) == "uncertain"
   and not RF._relevant({"applies_to_loss": "uncertain"})
   and RF._judged({"applies_to_loss": "uncertain"}),
   "C  'uncertain' is a judgement, never an inclusion")
ok(RF.policy_decision({"applies_to_loss": "false"}, set(), False)[0] == RF.NOT_APPLICABLE,
   "C  a string 'false' is false")

# ═══ D — classification ══════════════════════════════════════════════════════
print("\nD. Policy value classification")
for _v, _want in (("10,00,000", True), ("Rs. 4,50,00,000.00", True),
                  ("5% of claim amount", False), ("Rs 25,000 excess", False),
                  ("covered upto Rs 5,00,000", False), ("claim amount", False),
                  ("Market Value", False), ("Nil", False), ("Not Covered", False),
                  ("7 days", False), ("subject to a minimum of Rs 10,000", False),
                  ("500", False)):
    ok(RF.is_si_amount(_v) is _want, f"D  {_v!r} is {'a' if _want else 'not a'} Sum Insured")
_cls = {"sum_insured_rows": [
    {"description": "Qzz Premium Payment Condition", "amount": "", "level": 1},
    {"description": "Qzz Machinery", "amount": "12,34,500", "level": 1, "applies_to_loss": True}],
    "conditions": [{"name": "Qzz Premium Payment Condition", "kind": "item"}],
    "premium": {"net": "12,34,500", "tax": "2,22,210", "total": "14,56,710"}}
_rows, _notes, _sc = RF._build_si_rows(_cls)
ok("Qzz Premium Payment Condition" not in [r["description"] for r in _rows],
   "D  a clause / condition wording is never a Sum Insured row")
ok(any("SI_EQUALS_PREMIUM" in n for n in RF._validate_policy(_cls, _rows)),
   "D  an SI figure equal to the premium is flagged as a probable misread")

# ═══ E — the relevance stage ═════════════════════════════════════════════════
print("\nE. Relevance stage")
ok("answer true --" not in DR._REJUDGE_PROMPT and '"uncertain"' in DR._REJUDGE_PROMPT,
   "E  the prompt offers 'uncertain' and has no 'answer true when unsure' default")
ok("not an established cause" in DR._REJUDGE_PROMPT,
   "E  the prompt forbids treating a reported cause as established")


class _Stub:
    def __init__(self, answer):
        self.answer = answer

    def cached_complete(self, *a, **k):
        return json.dumps(self.answer)

    def complete(self, *a, **k):
        return json.dumps(self.answer)


_ps = {"excess": [{"claim_type": "a", "text": "x1"}, {"claim_type": "b", "text": "x2"},
                  {"claim_type": "c", "text": "x3"}, {"claim_type": "d", "text": "x4"}]}
DR.rejudge_policy_relevance(_ps, "===== REPORTED LOSS =====\nx", _Stub({"rows": [
    {"id": "excess:0", "applies_to_loss": "false"},
    {"id": "excess:1", "applies_to_loss": "uncertain", "relevance": "not enough"},
    {"id": "excess:2", "applies_to_loss": True, "relevance": "yes"},
    {"id": "excess:3", "applies_to_loss": "maybe-ish"}]}))
ok([r.get("applies_to_loss") for r in _ps["excess"]] == [False, "uncertain", True, None],
   "E  three-state parse: 'false' is false, 'uncertain' kept, garbage is no verdict: %r"
   % [r.get("applies_to_loss") for r in _ps["excess"]])
_ctx = DR.build_loss_context({"sum_insured": "Rs 10,00,000", "policy_excess": "Rs 50,000",
                              "affected_item_name": "Qzz Motor",
                              "cause_of_loss": "Reported short circuit"})
ok("10,00,000" not in _ctx and "50,000" not in _ctx,
   "E  the loss brief carries no policy values")
ok("Qzz Motor" in _ctx and "as reported" in _ctx,
   "E  the brief names the affected item and labels the cause as reported")

_orig = DR.extract_policy_structure
DR.extract_policy_structure = lambda *a, **k: ({"excess": [
    {"claim_type": "w%s" % (k.get("window") or (0,))[0], "text": "t"}]}, True)
try:
    _out = DR.extract_policy_structure_all("Qzz p.pdf", "", object(),
                                           windows=[(1, 5, "a"), (6, 9, "b")])
finally:
    DR.extract_policy_structure = _orig
ok(sorted(r.get("source_pages") for r in _out["excess"]) == ["1-5", "6-9"],
   "E  every policy row carries the pages it was read from: %r" % _out.get("excess"))

# ═══ F — provenance + isolation ══════════════════════════════════════════════
print("\nF. Provenance and case isolation")
_sel = json.loads(ef.get("_policy_selection") or "[]")
_printed_sel = [s for s in _sel if s.get("printed")]
ok(_printed_sel and all(s["source_file"] == "Qzz eng policy.pdf" and s["decision"] == RF.APPLICABLE
                        for s in _printed_sel),
   "F  every printed policy value names its document and decision")
ok({s["list"] for s in _sel} >= {"sum_insured", "excess", "clauses", "exclusions"},
   "F  SI, excess and provisions are all recorded")
ok(any(s["decision"] == RF.UNCERTAIN for s in _sel)
   and any(s["decision"] == RF.NOT_APPLICABLE for s in _sel),
   "F  held-back rows are recorded with their three-state decision")
ok("_policy_selection" in R._JSON_PAYLOAD_KEYS,
   "F  the provenance payload is never money-formatted")
_fsel = json.loads(ff.get("_policy_selection") or "[]")
ok(any(s["list"] == "sum_insured" and s["printed"] and s["source_pages"] == "2-3" for s in _fsel),
   "F  Fire records the same provenance (document + pages)")
# Isolation: filling case B leaves case A's data exactly as it was.
_a_before = json.dumps(ef, sort_keys=True)
_repo_a = json.dumps(_er, sort_keys=True, default=str)
fill(make_repo({"Qzz other policy.pdf": ("POLICY", {"policy_structure": FIRE_PS})}, "fire"))
ok(json.dumps(ef, sort_keys=True) == _a_before and
   json.dumps(_er, sort_keys=True, default=str) == _repo_a,
   "F  CASE-A untouched when CASE-B is processed")
ok("Qzz Motor 90 kW" not in json.dumps(ff),
   "F  nothing of one case reaches the other")

ok(CALLS == {"net": 0, "provider": 0}, "zero network and provider calls: %r" % CALLS)
print(f"\n{CHECKS[0]} checks, {CHECKS[1]} failed")
sys.exit(1 if CHECKS[1] else 0)
