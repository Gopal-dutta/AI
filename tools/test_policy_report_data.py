"""tools/test_policy_report_data.py — the report-facing POLICY DATA contract.

Offline. No provider call, no network, no real case touched: the provider entry
points, the embedding call, the Sarvam entry points and the socket layer are
poisoned at import, and the report is built by the real `_generate_report_impl`,
which runs zero AI by design.

The contract (both halves of it):

    COMPLETE INTERNAL POLICY KNOWLEDGE
  + STRICT CLAIM-SPECIFIC REPORT SELECTION
  + NO LOSS OF VALID APPLICABLE POLICY DATA

  A  every extracted row stays in the policy structure and in the candidates
  B  more relevant provisions than the report may carry -> the cap, ranked
  C  fewer than the cap -> no padding; none relevant -> an empty section
  D  FALSE / NO VERDICT / truncated relevance never leaks back into a list
  E  repeated boilerplate is collapsed before the cap is spent
  F  claim-aware SECTION GATING keeps an unengaged section out
  G  a valid applicable SUM INSURED is never lost to a per-row verdict
  H  the Sum Insured table is typed: 0, blank, Not Applicable, Market Value,
     a percentage and provision wording are each handled as what they are
  I  ONE authoritative dataset: Builder == PDF == DOCX
  J  repeated prefetch is idempotent
  K  diagnostics stay diagnostics (never report content, never a log dump)
  L  case isolation and document-agnostic behaviour are intact

Run:  venv\\Scripts\\python.exe tools\\test_policy_report_data.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import json
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)

_TMP = tempfile.mkdtemp(prefix="polrep_")
for _sub in ("uploads", "reports", "fieldcache", "repo"):
    os.makedirs(os.path.join(_TMP, _sub), exist_ok=True)
os.environ["UPLOAD_DIR"] = os.path.join(_TMP, "uploads")
os.environ["REPORTS_DIR"] = os.path.join(_TMP, "reports")
os.environ["FIELD_CACHE_DIR"] = os.path.join(_TMP, "fieldcache")
os.environ["DOC_REPO_DIR"] = os.path.join(_TMP, "repo")

import backend.env_loader as _EL                        # noqa: E402
_EL.load_project_env = lambda *a, **k: None             # .env must not reclaim them


def _forbid_provider():
    def _boom(*a, **k):
        raise AssertionError(
            "a REAL provider call was attempted — this suite must be offline")

    from backend.llm import router as RT
    RT._cloud_complete = _boom
    RT._openai_complete = _boom
    RT._claude_complete = _boom
    try:
        import backend.rag.embedding_factory as EF
        EF._OpenAIEmbedding._call = _boom
    except Exception:
        pass
    try:
        import backend.ocr.sarvam_ocr as SO
        SO.sarvam_ocr_pdf = _boom
        SO.sarvam_prepass = _boom
        SO.sarvam_ocr_image_bytes = _boom
    except Exception:
        pass
    import socket
    socket.socket.connect = _boom
    socket.create_connection = _boom
    try:
        import urllib.request as _ur
        _ur.urlopen = _boom
    except Exception:
        pass
    return _boom


TRIPWIRE = _forbid_provider()

import backend.db.user_overrides_db as _OVDB            # noqa: E402
_OVDB._DB_PATH = os.path.join(_TMP, "overrides.db")

import backend.api.report as R                          # noqa: E402
import backend.rag.repo_fill as RF                      # noqa: E402
import backend.rag.doc_repo as DR                       # noqa: E402
import backend.rag.derived_version as DV                # noqa: E402
from backend.rag.ingestion import IngestionPipeline     # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    if cond:
        print(f"  PASS  {label}")
    else:
        CHECKS[1] += 1
        print(f"  FAIL  {label}")


CAP = RF.policy_item_cap()

# ═══ fixture — a two-section package policy, invented names only ═════════════
SEC_A = "SECTION I - MATERIAL DAMAGE"
SEC_B = "SECTION VII - MARINE CARGO"


def _items(prefix, n, verdict=True, section=SEC_A, **extra):
    out = []
    for i in range(1, n + 1):
        row = {"name": f"{prefix} {i}", "kind": "item", "section": section}
        row.update(extra)
        if verdict is not None:
            row["applies_to_loss"] = verdict
            row["relevance"] = "tied to the reported cause" if verdict else "unrelated"
        out.append(row)
    return out


PS = {
    "sum_insured_rows": [
        {"description": SEC_A, "amount": "", "level": 0,
         "value_kind": "section", "section": SEC_A, "applies_to_loss": True},
        # A TRUE verdict — the section engages this claim.
        {"sl_no": "1", "description": "Qzz Stocks", "amount": "200,002",
         "level": 1, "value_kind": "main_si", "section": SEC_A,
         "applies_to_loss": True, "relevance": "stock was affected"},
        # FALSE verdict on a real declared value in the SAME (engaged) section.
        {"sl_no": "2", "description": "Qzz Contents", "amount": "10,000,001",
         "level": 1, "value_kind": "main_si", "section": SEC_A,
         "applies_to_loss": False, "relevance": "model said contents"},
        # NO verdict at all on a real declared value.
        {"sl_no": "3", "description": "Qzz Plant and Machinery",
         "amount": "10,000,000", "level": 1, "value_kind": "main_si",
         "section": SEC_A},
        # Typed non-values.
        {"description": "Qzz Declared Zero Cover", "amount": "0", "level": 1,
         "value_kind": "main_si", "section": SEC_A},
        {"description": "Qzz Basis Of Valuation", "amount": "Market Value",
         "level": 1, "value_kind": "main_si", "section": SEC_A},
        {"description": "Qzz Blank Row", "amount": "", "level": 1,
         "value_kind": "main_si", "section": SEC_A},
        {"description": "Qzz Not Applicable Row", "amount": "Not Applicable",
         "level": 1, "value_kind": "main_si", "section": SEC_A},
        {"description": "Qzz Percentage Row", "amount": "5% of claim amount",
         "level": 1, "value_kind": "main_si", "section": SEC_A},
        # A CONDITION's wording that leaked into the schedule table.
        {"description": "Qzz Condition 1", "amount": "", "level": 1,
         "value_kind": "main_si", "section": SEC_A},
        # A real monetary value in a section this claim does NOT engage.
        {"sl_no": "9", "description": "Qzz Marine Cargo Stock",
         "amount": "5,00,000", "level": 1, "value_kind": "main_si",
         "section": SEC_B, "applies_to_loss": False,
         "relevance": "nothing was in transit"},
    ],
    # 8 relevant excess provisions + one held back + one duplicate.
    "excess": ([{"claim_type": f"Qzz Peril {i}",
                 "text": f"Excess of Rs {i}5,000 each claim",
                 "section": SEC_A, "applies_to_loss": True,
                 "relevance": "applies to the reported peril"}
                for i in range(1, 9)]
               + [{"claim_type": "Qzz Peril 1",
                   "text": "Excess of Rs 15,000 each claim",
                   "section": SEC_A, "applies_to_loss": True}]
               + [{"claim_type": "Qzz Breakdown", "text": "Excess of Rs 9,00,000",
                   "section": SEC_A, "applies_to_loss": False,
                   "relevance": "no breakdown reported"}]),
    "conditions": (_items("Qzz Condition", 8)
                   + [{"name": "Qzz Condition 1", "kind": "item",
                       "section": SEC_A, "applies_to_loss": True}]
                   + _items("Qzz Unjudged Condition", 2, verdict=None)),
    "exclusions": (_items("Qzz Exclusion", 8)
                   + _items("Qzz Rejected Exclusion", 2, verdict=False)
                   + _items("Qzz Unjudged Exclusion", 2, verdict=None)
                   + _items("Qzz Marine Exclusion", 2, section=SEC_B)),
    "warranties": _items("Qzz Warranty", 3),
    # Clauses carry a SECOND gate that predates this pass: only a clause the
    # master catalogue confirms is auto-inserted, so these are catalogue names.
    "clauses": [{"name": _n, "kind": "item", "section": SEC_A,
                 "applies_to_loss": True, "relevance": "tied to this loss"}
                for _n in ("50:50 Clause", "72 Hours Clause",
                           "Escalation Clause", "Reinstatement Value Clause",
                           "Waiver of Subrogation Clause",
                           "Cross Liability Clause",
                           "Designation of Property Clause",
                           "Local Authorities Clause")],
    "addon_covers": _items("Qzz Cover", 8, limit="Rs 1,50,000"),
}

LOSS_FIELDS = {
    "affected_item_name": "Qzz Condition 1 cable stolen from the yard",
    "cause_of_loss": "Theft of cable",
}


def make_repo(ps=None, extra_docs=None):
    ps = json.loads(json.dumps(PS if ps is None else ps))
    docs = {"Qzz policy.pdf": {"doc_type": "POLICY",
                               "fields": {"policy_structure": ps}}}
    docs.update(extra_docs or {})
    by_field = {}
    for fn, d in docs.items():
        for k, v in (d.get("fields") or {}).items():
            by_field.setdefault(k, []).append(
                {"value": v, "source": fn, "doc_type": d["doc_type"]})
    return {"documents": docs, "by_field": by_field,
            "doc_types": {fn: d["doc_type"] for fn, d in docs.items()},
            "_cache_bundle": ""}


def fill(ps=None, seed=None):
    return RF.fill_exact_fields(make_repo(ps), dict(seed or LOSS_FIELDS), {})


FIELDS, PROV = fill()
CANDS = json.loads(FIELDS.get("_clause_candidates") or "[]")
SI = json.loads(FIELDS.get("si_ai_rows") or "[]")
NOTES = str(FIELDS.get("_policy_discrepancies") or "")


def bullets(key):
    return [ln for ln in str(FIELDS.get(key) or "").split("\n") if ln.strip()]


# ═══ A — nothing is deleted ══════════════════════════════════════════════════
print("\nA. Full policy extraction is preserved internally")

_repo = make_repo()
_ps = _repo["documents"]["Qzz policy.pdf"]["fields"]["policy_structure"]
RF.fill_exact_fields(_repo, dict(LOSS_FIELDS), {})
ok(len(_ps["exclusions"]) == 14 and len(_ps["conditions"]) == 11,
   "A  every extracted row is still in the policy structure after the fill")
ok(len([c for c in CANDS if c.get("list") == "exclusions"]) >= 8,
   "A  what the report does not carry is offered as a candidate")
ok(all(str(c.get("reason") or "").strip() for c in CANDS),
   "A  every candidate states WHY it was held back")


# ═══ B/C — the cap ═══════════════════════════════════════════════════════════
print("\nB-C. The cap is a ceiling, never a target")

ok(CAP == 6, "B  the centralized cap is 6 (POLICY_REPORT_ITEM_CAP)")
for _fk, _label in (("policy_conditions", "conditions"),
                    ("policy_exclusions", "exclusions"),
                    ("policy_clauses", "clauses"),
                    ("policy_addon_covers", "add-on covers"),
                    ("policy_excess", "excess provisions")):
    _n = len([b for b in bullets(_fk) if b.startswith("•") or b.startswith("➤")])
    ok(_n <= CAP, f"B  more than {CAP} relevant {_label} -> at most {CAP} printed")
    ok(_n > 0, f"B  ... and the section is not emptied ({_label})")
ok(len([b for b in bullets("policy_warranties") if not b.startswith("<b>")]) == 3,
   "C  three relevant warranties print three — the cap never pads")
_none = dict(PS)
_none = json.loads(json.dumps(PS))
for _r in _none["exclusions"]:
    _r["applies_to_loss"] = False
_f_none, _ = fill(_none)
ok(not str(_f_none.get("policy_exclusions") or "").strip()
   or _f_none.get("policy_exclusions") == "As per Policy",
   "C  zero relevant exclusions -> an empty section, never a filler list")
ok("POLICY_ITEMS_CAPPED" in NOTES,
   "B  what the cap held back is reported to the surveyor")
ok(any("beyond the" in str(c.get("reason", "")) for c in CANDS),
   "B  and each capped provision is offered back with that reason")

os.environ["POLICY_REPORT_ITEM_CAP"] = "2"
_f2, _ = fill()
os.environ.pop("POLICY_REPORT_ITEM_CAP")
ok(len([b for b in str(_f2.get("policy_conditions") or "").split("\n")
        if b.startswith("•") or b.startswith("➤")]) == 2,
   "B  the cap is ONE configurable, honoured without a code change")
ok(RF.policy_item_cap() == CAP, "B  and it returns to its default when unset")


# ═══ D — fail-closed relevance still holds ═══════════════════════════════════
print("\nD. FALSE / NO VERDICT / truncated never leak back")

_exc_txt = str(FIELDS.get("policy_exclusions") or "")
ok("Qzz Rejected Exclusion" not in _exc_txt,
   "D  a FALSE verdict is not printed")
ok("Qzz Unjudged Exclusion" not in _exc_txt,
   "D  NO verdict is not printed either (fail closed)")
ok("Qzz Unjudged Condition" not in str(FIELDS.get("policy_conditions") or ""),
   "D  the same rule on conditions")
ok(RF._relevant({}, "conditions") is False and RF._relevant({}, "clauses") is False,
   "D  the one predicate still requires an EXPLICIT true verdict")
ok(not RF._judged({}) and RF._judged({"applies_to_loss": False}),
   "D  'never judged' stays distinguishable from 'judged false'")

# A truncated re-judge applies NOTHING (the completion contract), so the rows
# stay unjudged and therefore unprinted.
_PS_RJ = {"exclusions": [{"name": "Qzz Truncated Exclusion", "kind": "item"}]}


class _TruncRouter:
    def cached_complete(self, *a, **k):
        return '{"rows": [{"id": "exclusions:0", "applies_to_l'


import backend.llm.router as _RT                          # noqa: E402
_real_cwc = _RT.call_with_completion
_RT.call_with_completion = lambda *a, **k: _RT.CompletionOutcome(
    text='{"rows": [{"id": "exclusions:0", "applies_to_l', complete=False,
    reason="length")
try:
    import backend.rag.doc_repo as _DR
    _DR.call_with_completion = _RT.call_with_completion
    _ps_rj = json.loads(json.dumps(_PS_RJ))
    DR.rejudge_policy_relevance(_ps_rj, "a theft of cable", _TruncRouter())
    ok("applies_to_loss" not in _ps_rj["exclusions"][0],
       "D  a TRUNCATED relevance answer applies no verdict at all")
finally:
    _RT.call_with_completion = _real_cwc
_f_rj, _ = fill(_PS_RJ)
ok("Qzz Truncated Exclusion" not in str(_f_rj.get("policy_exclusions") or ""),
   "D  ... and an unjudged row is therefore not printed")

_src_pf = open(os.path.join(_ROOT, "backend/rag/report_prefetch.py"),
               encoding="utf-8").read()
_i_pop = _src_pf.find('fields.pop("_policy_lists_extracted", None)')
_i_apply = _src_pf.find("_apply_policy_structure(repo, fields, prov)")
ok(-1 < _i_pop < _i_apply,
   "D  the structured-list marker is cleared BEFORE the rebuild, never after "
   "(popping it after re-opened the legacy regex refill)")


# ═══ E — duplicates ══════════════════════════════════════════════════════════
print("\nE. Repeated boilerplate is collapsed before the cap is spent")

ok(len([b for b in bullets("policy_conditions")
        if "Qzz Condition 1" in b]) <= 1,
   "E  a condition the policy reprints appears once")
ok("DUPLICATE_POLICY_ITEM" in NOTES,
   "E  the collapse is reported, not silent")
_ded, _n = RF._dedupe_items([{"name": "A", "kind": "item"},
                             {"name": "a", "kind": "item"},
                             {"name": "B", "kind": "heading"},
                             {"name": "B", "kind": "heading"}])
ok(len(_ded) == 3 and _n == 1,
   "E  headings are structure and are never collapsed")


# ═══ F — claim-aware section gating ══════════════════════════════════════════
print("\nF. Claim-aware section gating")

_app, _act = RF.applicable_sections(
    make_repo()["documents"]["Qzz policy.pdf"]["fields"]["policy_structure"])
ok(_act and RF._norm_name(SEC_A) in _app and RF._norm_name(SEC_B) not in _app,
   "F  a section is applicable only where a COVERAGE row engages this loss")
ok("Qzz Marine Exclusion" not in _exc_txt,
   "F  a provision of an unengaged section does not reach the report "
   "even with a true verdict")
_marine = [r for r in SI if "Marine Cargo Stock" in str(r.get("description"))]
ok(_marine and _marine[0].get("applies_to_loss") is False,
   "F  that section's sum insured is kept as EVIDENCE with a false verdict")
ok(not any("Marine Cargo Stock" in r["description"]
           for r in R._normalize_si_rows(FIELDS)),
   "F  ... and is not printed in the Sum Insured table")
ok(any("section does not apply" in str(c.get("reason", "")) for c in CANDS)
   or any("not applicable" in str(c.get("reason", "")).lower() for c in CANDS),
   "F  the reason given is the section, not the row")
_one_sec = json.loads(json.dumps(PS))
for _lk in _one_sec:
    for _r in _one_sec[_lk]:
        _r["section"] = SEC_A
_a2, _act2 = RF.applicable_sections(_one_sec)
ok(not _act2,
   "F  a single-section policy is never gated — there is nothing to gate")
_no_verdict = json.loads(json.dumps(PS))
for _lk in _no_verdict:
    for _r in _no_verdict[_lk]:
        _r.pop("applies_to_loss", None)
ok(not RF.applicable_sections(_no_verdict)[1],
   "F  gating with no evidence to act on does nothing, it never empties a case")


# ═══ G — Sum Insured: the loss first, then the section, then the row ════════
# CONTRACT (repo_fill.si_decision, common to Fire and Engineering). A value the
# loss engages prints; an explicit false, or an undecided row whose
# section-mate was tied to the loss, is held back WITH its reason (evidence
# fails open, report inclusion does not); an undecided row in an engaged
# section with no row tied is preserved on the section's evidence.
print("\nG. Sum Insured applicability")

_desc = [r["description"] for r in SI]
for _want in ("Qzz Stocks", "Qzz Contents", "Qzz Plant and Machinery"):
    ok(_want in _desc, f"G  {_want}: the declared schedule value stays in the DATA")
_row = {r["description"]: r for r in SI}
ok(_row["Qzz Stocks"].get("applies_to_loss") is True
   and _row["Qzz Stocks"].get("applicability") == RF.APPLICABLE,
   "G  the value the loss engages is APPLICABLE")
ok(_row["Qzz Contents"].get("applies_to_loss") is False
   and _row["Qzz Contents"].get("applicability") == RF.NOT_APPLICABLE,
   "G  an explicit FALSE beside a tied section-mate is NOT APPLICABLE")
ok(_row["Qzz Plant and Machinery"].get("applies_to_loss") is False
   and _row["Qzz Plant and Machinery"].get("applicability") == RF.UNCERTAIN,
   "G  an UNDECIDED row beside a tied section-mate is UNCERTAIN, not promoted")
ok("model said contents" in str(_row["Qzz Contents"].get("relevance")),
   "G  the pass's own reason is preserved beside the row")
ok({"Qzz Contents", "Qzz Plant and Machinery"}
   <= {str(c.get("name")) for c in CANDS if c.get("list") == "sum_insured"},
   "G  both are Sum Insured candidates, one click away")
ok([r["description"] for r in R._si_keep_relevant(SI)]
   == [r["description"] for r in SI if r.get("applies_to_loss") is True],
   "G  the renderer keeps exactly what the pipeline marked, no more, no less")
_printed = [r["description"] for r in R._normalize_si_rows(FIELDS)]
ok("Qzz Stocks" in _printed and "Qzz Contents" not in _printed
   and "Qzz Plant and Machinery" not in _printed,
   "G  only the applicable value reaches the rendered table")

# Section engaged by its EXCESS, no schedule row tied: the undecided value is
# preserved on the section's evidence, an explicit false is not.
_ps_eng = {"sum_insured_rows": [
    {"description": "Qzz Machinery", "amount": "4,00,000", "level": 1,
     "section": SEC_A, "value_kind": "main_si"},
    {"description": "Qzz Building", "amount": "9,00,000", "level": 1,
     "section": SEC_A, "value_kind": "main_si", "applies_to_loss": False},
    {"description": "Qzz Marine Stock", "amount": "5,00,000", "level": 1,
     "section": SEC_B, "value_kind": "main_si"}],
    "excess": [{"claim_type": "Qzz Breakdown", "text": "Rs 25,000 each claim",
                "section": SEC_A, "applies_to_loss": True},
               {"claim_type": "Qzz Transit", "text": "Rs 5,000 each claim",
                "section": SEC_B, "applies_to_loss": False}]}
_d = {r["description"]: RF.si_decision(r, RF.si_context(_ps_eng))[0]
      for r in _ps_eng["sum_insured_rows"]}
ok(_d == {"Qzz Machinery": RF.APPLICABLE, "Qzz Building": RF.NOT_APPLICABLE,
          "Qzz Marine Stock": RF.NOT_APPLICABLE},
   "G  engaged section: undecided preserved, explicit false held, other section out: %r" % _d)
# Multi-section policy, NO coverage row tied: no section is established, so
# nothing is guessed -- every schedule value is UNCERTAIN.
_ps_none = json.loads(json.dumps(_ps_eng))
_ps_none["excess"][0]["applies_to_loss"] = False
_d2 = {RF.si_decision(r, RF.si_context(_ps_none))[0]
       for r in _ps_none["sum_insured_rows"] if "applies_to_loss" not in r}
ok(_d2 == {RF.UNCERTAIN},
   "G  no section established: undecided schedule values are UNCERTAIN, not dumped")
ok(RF.si_decision({"description": "x", "amount": "1,00,000", "selected": True,
                   "applies_to_loss": False}, RF.si_context(_ps_eng))[0] == RF.APPLICABLE,
   "G  a surveyor selection always prints")


# ═══ H — the Sum Insured table is typed ══════════════════════════════════════
print("\nH. Sum Insured typing")

_cand_names = {str(c.get("name") or "") for c in CANDS}
ok("Qzz Percentage Row" not in _desc,
   "H  a percentage is not a sum insured")
ok("Qzz Basis Of Valuation" not in _desc
   and "Qzz Basis Of Valuation" in _cand_names,
   "H  'Market Value' is a basis, not a value — held as a candidate")
ok(any("basis of valuation" in str(c.get("reason", "")).lower()
       for c in CANDS),
   "H  ... and the candidate says so")
ok("Qzz Not Applicable Row" not in _desc,
   "H  'Not Applicable' does not reach the table as a value")
ok("Qzz Condition 1" not in _desc,
   "H  a condition's wording can never become a Sum Insured row")
ok(any("provision wording" in str(c.get("reason", "")).lower() for c in CANDS),
   "H  ... and it is reported as provision wording, not as a missing value")
ok("Qzz Blank Row" not in _desc and "Qzz Declared Zero Cover" not in _desc,
   "H  an unjudged row with no figure is not printed (nothing to state)")
ok(RF._SI_NIL_RE.match("0") and RF._SI_NIL_RE.match("0.00")
   and RF._SI_NIL_RE.match("Rs. 0.00"),
   "H  a declared ZERO is recognised as a real, stated policy value")
ok(not RF._SI_NIL_RE.match("10,000,001") and not RF._SI_NIL_RE.match("200,002"),
   "H  ... and a genuine figure is never mistaken for one")
_zero_rows, _, _ = RF._build_si_rows({"sum_insured_rows": [
    {"description": "Qzz Zero", "amount": "0", "level": 1,
     "value_kind": "main_si", "applies_to_loss": True}]})
ok([r["amount"] for r in _zero_rows] == ["0"],
   "H  a RELEVANT declared zero prints, and prints as the policy wrote it")
ok(R._si_amount_text("0") != R._si_amount_text("")
   and "0" in R._si_amount_text("0")
   and R._si_amount_text("") == R._SI_NIL,
   "H  0 and blank are rendered as different things")
ok(not RF.is_si_amount("Market Value") and not RF.is_si_amount("5%")
   and not RF.is_si_amount("Not Covered") and RF.is_si_amount("200,002"),
   "H  the one qualifier decides, at build time and at render time")


# ═══ I — ONE authoritative dataset: Builder == PDF == DOCX ═══════════════════
print("\nI. One authoritative final policy dataset")

REF = "AKG/PR/00-00/00007"
SID = "polrep_case_a"
BASE = dict(FIELDS)
BASE.update({
    "ref_no": REF, "akg_ref": REF,
    "insured": "Qzz Example Industries Private Limited",
    "insurer": "Qzz Assurance Company Limited",
    "policy_no": "QZZ/0000/0000",
    "type_of_policy": "Standard Fire and Special Perils Policy",
    "policy_period": "01-04-2026 to 31-03-2027",
    "date_of_loss": "18-08-2026",
    "intimation_date": "20-08-2026",
    "location_of_loss": "Qzz Site, Qzztown, Qzzstate - 100001",
    "insured_claim": "2500000",
})
DV.stamp(BASE)
IngestionPipeline(SID).set_report_prefetch({
    "status": "ready", "fields": dict(BASE),
    "field_provenance": {k: {"source": "repo:test"} for k in BASE},
    "detailed_observations": {}})

GEN_CALLS = []
R._gen_report_narrative = lambda req, flds, keys, depth: (
    GEN_CALLS.append(tuple(keys))
    or {"fields": {k: f"Qzz {k} text." for k in keys}})

_builder = R._ensure_report_type_narrative(SID, dict(BASE), "ILA", "Solar")
rep = R._generate_report_impl(R.ReportRequest(
    session_id=SID, report_type="ILA", department="Engineering",
    sub_type="Solar", manual_fields=dict(_builder)))["report"]

import fitz as _fitz                                      # noqa: E402
_d = _fitz.open(R._render_pdf(rep, SID))
PDF_TXT = "\n".join(p.get_text() for p in _d)
_d.close()
from docx import Document as _Docx                        # noqa: E402
_doc = _Docx(R._render_docx(rep, SID))
def _cells(tables):
    """Every cell, NESTED TABLES INCLUDED — the Sum Insured table is drawn
    inside a cell, so a one-level walk silently reports it as missing."""
    for t in tables:
        for r in t.rows:
            for c in r.cells:
                yield c.text
                for x in _cells(c.tables):
                    yield x


DOCX_TXT = ("\n".join(p.text for p in _doc.paragraphs) + "\n"
            + "\n".join(_cells(_doc.tables)))


def _both(frag):
    import re
    norm = lambda t: re.sub(r'\s+', ' ', t).casefold()
    return norm(frag) in norm(PDF_TXT) and norm(frag) in norm(DOCX_TXT)


ok(rep["raw_fields"].get("policy_exclusions") == _builder.get("policy_exclusions"),
   "I  the Builder's policy data IS the report's policy data")
ok(_both("Qzz Stocks"), "I  the applicable sum insured reaches BOTH renderers")
for _want in ("Qzz Contents",):
    ok(_want not in PDF_TXT and _want not in DOCX_TXT,
       f"I  {_want} (not tied to this loss) reaches NEITHER renderer")
ok(_both('Qzz Plant and Machinery') and _both('applicability requires confirmation'),
   'I unresolved monetary provision survives as a labelled policy reference')
ok(not _both("Qzz Rejected Exclusion")
   and "Qzz Rejected Exclusion" not in PDF_TXT
   and "Qzz Rejected Exclusion" not in DOCX_TXT,
   "I  a held-back provision reaches neither")
ok("Qzz Marine Cargo Stock" not in PDF_TXT
   and "Qzz Marine Cargo Stock" not in DOCX_TXT,
   "I  an unengaged section reaches neither")
_pdf_exc = sum(1 for i in range(1, 9) if f"Qzz Exclusion {i}" in PDF_TXT)
_docx_exc = sum(1 for i in range(1, 9) if f"Qzz Exclusion {i}" in DOCX_TXT)
ok(_pdf_exc == _docx_exc <= CAP and _pdf_exc > 0,
   "I  PDF and DOCX print the SAME capped set")
ok("re-extract" not in PDF_TXT,
   "I  no renderer re-reads raw policy text (structural: both take raw_fields)")


# ═══ J — idempotency ═════════════════════════════════════════════════════════
print("\nJ. Repeated prefetch is idempotent")

_f_a, _ = fill()
_f_b, _ = fill()
ok(_f_a.get("policy_exclusions") == _f_b.get("policy_exclusions")
   and _f_a.get("policy_conditions") == _f_b.get("policy_conditions")
   and _f_a.get("policy_excess") == _f_b.get("policy_excess"),
   "J  the same evidence produces byte-identical policy lists")
ok(_f_a.get("si_ai_rows") == _f_b.get("si_ai_rows"),
   "J  ... and byte-identical Sum Insured rows")
_seeded, _ = RF.fill_exact_fields(make_repo(), dict(FIELDS), dict(PROV))
ok(len(json.loads(_seeded.get("_clause_candidates") or "[]")) == len(CANDS),
   "J  re-running over its own output does not duplicate candidates")
_re_rep = R._generate_report_impl(R.ReportRequest(
    session_id=SID, report_type="ILA", department="Engineering",
    sub_type="Solar", manual_fields=dict(_builder)))["report"]
ok(_re_rep["raw_fields"].get("policy_exclusions")
   == rep["raw_fields"].get("policy_exclusions"),
   "J  regenerating the report changes no policy content")


# ═══ K — diagnostics stay diagnostics ════════════════════════════════════════
print("\nK. Diagnostics are surveyor data, not report content and not a dump")

for _diag in ("POLICY_ITEMS_NOT_RELEVANT", "SI_NON_MONETARY_ROWS",
              "ADDON_LIMIT_NOT_TABULATED", "POLICY_ITEMS_CAPPED",
              "DUPLICATE_POLICY_ITEM"):
    ok(_diag not in PDF_TXT and _diag not in DOCX_TXT,
       f"K  {_diag} is never printed for the client")
ok(RF._note_list([f"item {i}" for i in range(40)]).count(";") <= 3
   and "36 more" in RF._note_list([f"item {i}" for i in range(40)]),
   "K  a diagnostic names a few examples and COUNTS the rest")
_long = RF._note_list(["x" * 900])
ok(len(_long) <= 130, "K  ... and never carries a whole clause's wording")


# ═══ L — isolation and document-agnostic behaviour ═══════════════════════════
print("\nL. Case isolation and document-agnostic behaviour")

_no_policy = make_repo(extra_docs={
    "Qzz invoice.pdf": {"doc_type": "INVOICE", "fields": {}}})
_no_policy["documents"].pop("Qzz policy.pdf")
_no_policy["by_field"] = {}
_no_policy["doc_types"] = {"Qzz invoice.pdf": "INVOICE"}
_f_np, _ = RF.fill_exact_fields(_no_policy, {}, {})
ok(not str(_f_np.get("policy_exclusions") or "").strip(),
   "L  a case with no policy document invents no policy content")
ok("Qzz Exclusion" not in str(_f_np.get("policy_exclusions") or ""),
   "L  and nothing leaks from the other case built in this process")
_ps_min = {"conditions": [{"name": "Qzz Lone Condition", "kind": "item",
                           "applies_to_loss": True}]}
_f_min, _ = fill(_ps_min)
ok("Qzz Lone Condition" in str(_f_min.get("policy_conditions") or ""),
   "L  a policy with no sections at all still reports its relevant provision")
ok(not str(_f_min.get("si_ai_rows") or "").strip()
   or json.loads(_f_min.get("si_ai_rows") or "[]") == [],
   "L  ... and no Sum Insured table is invented for it")

print(f"\n{CHECKS[0]} checks, {CHECKS[1]} failed")
sys.exit(1 if CHECKS[1] else 0)
