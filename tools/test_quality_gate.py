"""tools/test_quality_gate.py — the real-case quality-correction gate.

Offline. No provider call, no network, no real case touched: the provider entry
points, the embedding call, the Sarvam entry points and the socket layer are
poisoned at import, the prefetch is a synthetic dict in a temporary UPLOAD_DIR,
and the report is built by the real `_generate_report_impl`, which runs zero AI
by design.

What it proves (the letters are the specification's own):

  A  the FULL policy is extracted and preserved
  B  an irrelevant policy provision does NOT reach the report
  C  a relevant policy provision survives
  D  Sum Insured selection is case-relevant
  E  an irrelevant Sum Insured row does not render
  F  a Report Builder selection reaches the PDF and the DOCX
  G  the ILA occurrence is populated for the Report Builder
  H  the SAME occurrence asset is used by the renderers
  I  the occurrence is not regenerated once it exists
  J  affected_item_name reaches the PDF and the DOCX
  K  the detailed specification stays separate from the name
  L  an installed quantity is not merged into the loss list
  M  conflicting evidence is flagged, not reconciled
  N  stale derived state cannot override the current logic
  O  report regeneration uses the current authoritative assets
  P  ILA -> FSR -> ILA -> FSR reuses, it does not regenerate
  Q  truncation protection is intact on every changed path
  R  case isolation is intact

Run:  venv\\Scripts\\python.exe tools\\test_quality_gate.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import io
import json
import os
import re
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _ROOT)

_TMP = tempfile.mkdtemp(prefix="qgate_")
for _sub in ("uploads", "reports", "fieldcache", "repo"):
    os.makedirs(os.path.join(_TMP, _sub), exist_ok=True)
os.environ["UPLOAD_DIR"] = os.path.join(_TMP, "uploads")
os.environ["REPORTS_DIR"] = os.path.join(_TMP, "reports")
os.environ["FIELD_CACHE_DIR"] = os.path.join(_TMP, "fieldcache")
os.environ["DOC_REPO_DIR"] = os.path.join(_TMP, "repo")

import backend.env_loader as _EL                        # noqa: E402
_EL.load_project_env = lambda *a, **k: None             # .env must not reclaim them


# ── tripwire: no real provider call, no network, ever ────────────────────────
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

from backend.llm import router as ROUTER                # noqa: E402
import backend.api.report as R                          # noqa: E402
import backend.rag.repo_fill as RF                      # noqa: E402
import backend.rag.doc_repo as DR                       # noqa: E402
import backend.rag.derived_version as DV                # noqa: E402
import backend.rag.field_cache as FC                    # noqa: E402
from backend.rag.ingestion import IngestionPipeline     # noqa: E402

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    if cond:
        print(f"  PASS  {label}")
    else:
        CHECKS[1] += 1
        print(f"  FAIL  {label}")


def src_of(fn) -> str:
    import inspect
    return inspect.getsource(fn)


# ═══ fixtures — invented names only ══════════════════════════════════════════
REF = "AKG/QG/00-00/00001"

# One policy document whose structure carries, per list, an item the relevance
# pass tied to this loss and an item it did not — plus, in `exclusions`, an item
# NOBODY judged, which is the case that put a cyber exclusion into a cable-theft
# report.
PS = {
    "sum_insured_rows": [
        {"sl_no": "", "description": "SECTION I - MATERIAL DAMAGE",
         "amount": "", "level": 0, "value_kind": "section",
         "applies_to_loss": True},
        {"sl_no": "1", "description": "Qgx Plant and Machinery",
         "amount": "4,50,00,000.00", "level": 1, "value_kind": "main_si",
         "section": "SECTION I - MATERIAL DAMAGE", "applies_to_loss": True,
         "relevance": "the stolen property is plant"},
        {"sl_no": "2", "description": "Qgx Stock in trade",
         "amount": "1,20,00,000.00", "level": 1, "value_kind": "main_si",
         "section": "SECTION I - MATERIAL DAMAGE", "applies_to_loss": False,
         "relevance": "no stock was affected"},
    ],
    "excess": [{"claim_type": "Theft", "text": "Excess of Rs 25,000 each claim",
                "applies_to_loss": True},
               {"claim_type": "Machinery Breakdown",
                "text": "Excess of Rs 5,00,000 each breakdown claim",
                "applies_to_loss": False, "relevance": "no breakdown reported"}],
    # Clauses carry a SECOND gate that predates this pass: only a clause the
    # master catalogue confirms is auto-inserted. "Agreed Bank Clause" is a
    # catalogue clause, so this tests the relevance gate and not that one.
    "clauses": [{"name": "Agreed Bank Clause", "kind": "item",
                 "applies_to_loss": True},
                {"name": "Marine Cargo Clause", "kind": "item",
                 "applies_to_loss": False,
                 "relevance": "nothing was in transit"}],
    "warranties": [{"name": "Qgx Watchman Warranty", "kind": "item",
                    "applies_to_loss": True},
                   {"name": "Qgx Boiler Inspection Warranty", "kind": "item",
                    "applies_to_loss": False, "relevance": "no boiler involved"}],
    "conditions": [{"name": "Qgx Reasonable Care Condition", "kind": "item",
                    "applies_to_loss": True},
                   {"name": "Qgx Premium Payment Condition", "kind": "item",
                    "applies_to_loss": False, "relevance": "administrative"}],
    "exclusions": [
        {"name": "Qgx Exclusion of theft by employees", "kind": "item",
         "applies_to_loss": True, "relevance": "theft is the reported peril"},
        {"name": "Qgx Communicable Disease Exclusion", "kind": "item",
         "applies_to_loss": False, "relevance": "no disease element"},
        # NO verdict at all — the fail-closed case.
        {"name": "Qgx Cyber Loss Exclusion", "kind": "item"},
        {"name": "Qgx Cold Storage Temperature Exclusion", "kind": "item"},
    ],
    "addon_covers": [{"name": "Qgx Debris Removal Cover",
                      "limit": "Rs 1,50,000", "applies_to_loss": True},
                     {"name": "Qgx Terrorism Cover", "limit": "Rs 10,00,000",
                      "applies_to_loss": False, "relevance": "not a terror act"}],
}

ITEMS_JIR = [
    {"item": "DC Cable", "specification": "4 sq. mm", "quantity": "3500",
     "unit": "Metre", "category": "Cables"},
    {"item": "Earthing Cable", "specification": "70 sq. mm", "quantity": "110",
     "unit": "Metre", "category": "Cables"},
]
ITEMS_CLAIMFORM = [
    # The INSTALLED array, not the affected property. Merging it would report
    # 424 modules as stolen.
    {"item": "Qgx Modules installed at site", "specification": "590 Wp",
     "quantity": "424", "unit": "Nos", "category": "Modules"},
]


def make_repo(ps: dict | None = None) -> dict:
    """A fresh repo. `by_field` is rebuilt from the documents, so a caller that
    swaps the policy structure really swaps what the fillers read."""
    ps = json.loads(json.dumps(ps if ps is not None else PS))
    docs = {
        "Qgx policy.pdf": {"doc_type": "POLICY",
                           "fields": {"policy_structure": ps},
                           "ps_ctx": "OLD"},
        "Qgx jir.pdf": {"doc_type": "JIR",
                        "fields": {"item_quantities": ITEMS_JIR,
                                   "affected_item_name":
                                       "Theft/DC cable got Theft"}},
        "Qgx claim form.pdf": {"doc_type": "GENERAL",
                               "fields": {"item_quantities": ITEMS_CLAIMFORM}},
    }
    by_field: dict = {}
    for fn, d in docs.items():
        for k, v in (d.get("fields") or {}).items():
            by_field.setdefault(k, []).append(
                {"value": v, "source": fn, "doc_type": d["doc_type"]})
    return {"documents": docs, "by_field": by_field,
            "doc_types": {fn: d["doc_type"] for fn, d in docs.items()},
            "_cache_bundle": ""}


# ═══ A-C: policy relevance ═══════════════════════════════════════════════════
print("\nA-C. Policy relevance — full evidence in, case-relevant content out")

repo = make_repo()
fields, prov = RF.fill_exact_fields(repo, {}, {})

ok(len((repo["documents"]["Qgx policy.pdf"]["fields"]["policy_structure"]
        or {}).get("exclusions") or []) == 4,
   "A  every extracted exclusion is still in the policy structure")
_cands = json.loads(fields.get("_clause_candidates") or "[]")
ok(len([c for c in _cands if c.get("list") == "exclusions"]) == 3,
   "A  the three held-back exclusions are offered as candidates, not deleted")

_exc = fields.get("policy_exclusions", "")
ok("theft by employees" in _exc.lower(),
   "C  the exclusion the evidence connects to this loss prints")
ok("communicable disease" not in _exc.lower(),
   "B  an exclusion judged irrelevant does not print")
ok("cyber" not in _exc.lower() and "cold storage" not in _exc.lower(),
   "B  an exclusion NOBODY judged does not print either (fail closed)")

for _f, _keep, _drop in (
        ("policy_clauses", "agreed bank", "marine cargo"),
        ("policy_warranties", "watchman", "boiler"),
        ("policy_conditions", "reasonable care", "premium payment"),
        ("policy_addon_covers", "debris removal", "terrorism"),
        ("policy_excess", "25,000", "5,00,000")):
    _v = str(fields.get(_f, "")).lower()
    ok(_keep in _v, f"C  {_f}: the relevant item prints")
    ok(_drop not in _v, f"B  {_f}: the irrelevant item does not print")

ok("POLICY_ITEMS_NOT_RELEVANT" in str(fields.get("_policy_discrepancies", "")),
   "B  what was held back is reported to the surveyor, never hidden")

# AUTOMATIC INCLUSION FAILS CLOSED ON EVERY LIST. A row nobody judged is
# absent information, not a judgement that it applies.
ok(all(not RF._relevant({}, _l) for _l in
       ("clauses", "warranties", "conditions", "exclusions", "excess",
        "addon_covers", "sum_insured_rows")),
   "C  no list auto-includes a row that carries no verdict")
ok(all(RF._relevant({"applies_to_loss": True}, _l) for _l in
       ("clauses", "exclusions", "sum_insured_rows")),
   "A  an explicit true verdict auto-includes on every list")
ok(all(not RF._relevant({"applies_to_loss": False}, _l) for _l in
       ("clauses", "exclusions", "sum_insured_rows")),
   "B  an explicit false verdict never auto-includes")

# The relevance verdict is asked for EVERY list, and after the case is read.
ok(set(DR._REJUDGE_LISTS) >= {"clauses", "warranties", "conditions",
                              "exclusions", "sum_insured_rows", "excess",
                              "addon_covers"},
   "A  the re-judge pass covers all seven policy lists")
# Rule 13a moved WITH the judgement. The extraction prompt no longer decides
# relevance at all, so the conservative exclusion rule has to be — and is — in
# the prompt that does. Same requirement, asserted where the work now happens.
ok("EXCLUSIONS are the exception" in DR._REJUDGE_PROMPT
   and "GENUINE connection" in DR._REJUDGE_PROMPT,
   "B  the relevance prompt carries the conservative exclusion rule")
ok("RELEVANCE TO THIS LOSS" not in DR._POLICY_STRUCTURE_QUESTION,
   "B  ... and the extraction prompt no longer judges, so it cannot disagree")
_RP_SRC = io.open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"),
                  encoding="utf-8").read()
_after_narr = _RP_SRC.find("repo narrative done")
ok(0 < _after_narr < _RP_SRC.find("refresh_policy_relevance"),
   "A  relevance is re-judged AFTER the narrative, from the case as understood")

# A policy that prints no list at all still gets the surveyor's wording; a list
# that WAS printed and was filtered empty must not be relabelled "As per Policy".
_ps_empty = {k: ([] if k in ("clauses", "warranties", "conditions",
                             "exclusions", "addon_covers") else v)
             for k, v in PS.items()}
_f2, _ = RF.fill_exact_fields(make_repo(_ps_empty), {}, {})
ok(_f2.get("policy_exclusions") == "As per Policy",
   "C  a policy with no itemised list keeps the surveyor's standard wording")

_ps_none = json.loads(json.dumps(PS))
_ps_none["exclusions"] = [{"name": "Qgx Cyber Loss Exclusion", "kind": "item"}]
_f3, _ = RF.fill_exact_fields(make_repo(_ps_none), {}, {})
ok(not str(_f3.get("policy_exclusions", "")).strip(),
   "B  a list filtered to nothing stays empty — no 'As per Policy' placeholder")

# A heading with no relevant children is structure over nothing.
_ps_head = json.loads(json.dumps(PS))
_ps_head["exclusions"] = [
    {"name": "EXCLUSIONS APPLICABLE TO ALL SECTIONS", "kind": "heading"},
    {"name": "Qgx Cyber Loss Exclusion", "kind": "item",
     "applies_to_loss": False}]
_f4, _ = RF.fill_exact_fields(make_repo(_ps_head), {}, {})
ok("APPLICABLE TO ALL SECTIONS" not in str(_f4.get("policy_exclusions", "")),
   "B  a heading whose items were all held back does not print alone")


# ═══ D-E: Sum Insured selection ══════════════════════════════════════════════
print("\nD-E. Sum Insured selection")

_si = json.loads(fields.get("si_ai_rows") or "[]")
ok(any("Plant and Machinery" in r["description"] for r in _si),
   "D  the SI row for the affected property is in the table")
_stock = [r for r in _si if "Stock in trade" in r["description"]]
# CONTRACT (common applicability engine, repo_fill.si_decision): the loss is
# understood first, then the section that responds, then the row. An EXPLICIT
# false verdict on a schedule row whose section-mate was tied to this loss is
# NOT printed -- it stays in the data with its reason and is one click away.
# (An UNDECIDED row in an engaged section with no row tied is still preserved
# on the section's evidence; see test_policy_report_data G.)
ok(bool(_stock),
   "D  the unrelated schedule value is kept in the DATA (evidence fails open)")
ok(_stock and _stock[0].get("applies_to_loss") is False
   and "no stock was affected" in str(_stock[0].get("relevance", "")),
   "D  ... held back with the relevance pass's own reason, never erased")
ok(bool(_stock) and not R._si_row_relevant(_stock[0]),
   "E  Builder and renderer read the SAME verdict for that row")
ok(all(str(r.get("amount") or "").strip() or RF._si_level(r) <= 0
       for r in _si),
   "E  no empty-amount row reaches the table except a section heading")


# ═══ F-K: one report, one set of values ══════════════════════════════════════
print("\nF-K. Report Builder == report == PDF == DOCX")

BASE = dict(fields)
BASE.update({
    "ref_no": REF, "akg_ref": REF,
    "insured": "Qgx Example Energy Private Limited",
    "insurer": "Qgx Assurance Company Limited",
    "policy_no": "QGX/0000/0000",
    "type_of_policy": "Erection All Risks Policy",
    "policy_period": "01-04-2026 to 31-03-2027",
    "date_of_loss": "18-08-2026",
    "intimation_date": "20-08-2026",
    "location_of_loss": "Qgx Site, Qgxtown, Qgxstate - 100001",
    "insured_claim": "2500000",
})
DV.stamp(BASE)

SID_A, SID_B = "qg_case_a", "qg_case_b"


def seed(sid: str, extra: dict | None = None) -> None:
    f = dict(BASE)
    f.update(extra or {})
    IngestionPipeline(sid).set_report_prefetch({
        "status": "ready", "fields": f,
        "field_provenance": {k: {"source": "repo:test"} for k in f},
        "detailed_observations": {}})


seed(SID_A)

# The occurrence asset. The generator is stubbed — the point is WHO calls it and
# HOW OFTEN, not what a model would write.
GEN_CALLS = []
_real_gen = R._gen_report_narrative


def _fake_gen(req, flds, keys, depth):
    GEN_CALLS.append((req.session_id, req.report_type, tuple(keys), depth))
    if "ila_occurrence" in keys:
        return {"fields": {"ila_occurrence":
                           "➤ Qgx occurrence bullet one.\n"
                           "➤ Qgx occurrence bullet two."}}
    return {"fields": {k: f"Qgx {k} text." for k in keys}}


R._gen_report_narrative = _fake_gen

_builder = R._ensure_report_type_narrative(SID_A, dict(BASE), "ILA", "Solar")
ok(str(_builder.get("ila_occurrence", "")).strip(),
   "G  the Report Builder is handed a populated ILA occurrence")
ok(len(GEN_CALLS) == 1 and GEN_CALLS[0][2] == ("ila_occurrence",),
   "G  it cost exactly one generation of exactly that section")
ok(str(FC.load_report_type_fields(REF, "ILA").get("ila_occurrence", "")).strip(),
   "H  the generated occurrence is PERSISTED as the case's ILA asset")

_again = R._ensure_report_type_narrative(SID_A, dict(BASE), "ILA", "Solar")
ok(len(GEN_CALLS) == 1 and _again.get("ila_occurrence") ==
   _builder.get("ila_occurrence"),
   "I  reopening the Report Builder reuses it and generates nothing")

req = R.ReportRequest(session_id=SID_A, report_type="ILA",
                      department="Engineering", sub_type="Solar",
                      manual_fields=dict(_builder))
gen = R._generate_report_impl(req)
rep = gen["report"]
ok(len(GEN_CALLS) == 1,
   "I  generating the report regenerates nothing either")
# Identical CONTENT; the only difference the report makes is the canonical
# bullet glyph every list goes through (report_text.parse_list).
_rep_occ = str(rep["raw_fields"].get("ila_occurrence", ""))
ok("occurrence bullet one" in _rep_occ and "occurrence bullet two" in _rep_occ,
   "H  the report carries the occurrence the Builder showed")

pdf_path = R._render_pdf(rep, SID_A)
import fitz as _fitz                                     # noqa: E402
_d = _fitz.open(pdf_path)
PDF_TXT = "\n".join(p.get_text() for p in _d)
_d.close()
docx_path = R._render_docx(rep, SID_A)
from docx import Document as _Docx                        # noqa: E402
_doc = _Docx(docx_path)
DOCX_TXT = "\n".join(p.text for p in _doc.paragraphs) + "\n" + "\n".join(
    c.text for t in _doc.tables for r in t.rows for c in r.cells)

ok("occurrence bullet one" in PDF_TXT and "occurrence bullet one" in DOCX_TXT,
   "H  both renderers print that one asset")
ok("Theft/DC cable got Theft" in PDF_TXT,
   "J  the affected item NAME reaches the PDF")
ok("Theft/DC cable got Theft" in DOCX_TXT,
   "J  the affected item NAME reaches the DOCX")
ok("DC Cable" in PDF_TXT and "3,500" in PDF_TXT.replace(" ", "")
   or "3500" in PDF_TXT.replace(",", ""),
   "K  the itemised specification is printed beside it, not instead of it")
# The Regarding block names the damaged item by design (6.5); the Loss Details
# cell must state it exactly once beside the specification, not twice.
_cell = R._compose_affected_items(rep["raw_fields"])
ok(_cell.count("Theft/DC cable got Theft") == 1 and "DC Cable" in _cell,
   "K  the name is stated once in the cell, above the itemised specification")
ok("424" not in PDF_TXT,
   "L  an installed quantity from another document is not in the loss list")
ok("ITEM_LIST_NOT_RECONCILED" in str(fields.get("_amount_discrepancies", "")),
   "M  the other document's item list is flagged, not merged")
# The list that describes the LOSS wins, whatever document type carries it: a
# JIR repeating the installed array must not outrank a survey observation whose
# rows say "Reported Damaged/Missing Items".
_pick = RF.pick_loss_item_list(make_repo())
ok(_pick and _pick[1] == "Qgx jir.pdf",
   "L  the loss list is chosen from what the ROWS say, not the doc type")
_swapped = make_repo()
_swapped["by_field"]["item_quantities"] = [
    {"value": [dict(r, category="Specification of Solar Modules")
               for r in ITEMS_CLAIMFORM], "source": "Qgx jir.pdf",
     "doc_type": "JIR"},
    {"value": [dict(r, category="Reported Damaged/Missing Items")
               for r in ITEMS_JIR], "source": "Qgx survey.pdf",
     "doc_type": "GENERAL"}]
_p2 = RF.pick_loss_item_list(_swapped)
ok(_p2 and _p2[1] == "Qgx survey.pdf",
   "L  a survey's damaged-items list outranks a JIR's installed inventory")
ok("ITEM_LIST_NOT_RECONCILED" not in PDF_TXT,
   "M  that flag is surveyor-only and never printed for the client")
ok("Qgx Communicable Disease" not in PDF_TXT
   and "Cyber Loss Exclusion" not in PDF_TXT,
   "B  no irrelevant exclusion reaches the printed report")
ok("theft by employees" in PDF_TXT.lower(),
   "C  the relevant exclusion does reach it")
ok("Stock in trade" not in PDF_TXT,
   "E  a schedule value the loss does not engage is not printed in the PDF")
ok("Stock in trade" in str(fields.get("_clause_candidates") or ""),
   "E  ... and is a Sum Insured candidate, one click away")
ok("Plant and Machinery" in PDF_TXT,
   "D  the relevant Sum Insured row is printed")

# F — a Report Builder selection reaches both outputs.
_ov = _OVDB.get_overrides(SID_A)
_pick = next(c for c in _cands
             if c.get("list") == "exclusions"
             and "Communicable" in str(c.get("name")))
_OVDB.patch_overrides(SID_A, {
    "clause_candidates": _cands,
    "clause_selections": [dict(_pick, candidate_index=_cands.index(_pick),
                               list="exclusions", name=_pick["name"], order=1)]})
rep2 = R._generate_report_impl(
    R.ReportRequest(session_id=SID_A, report_type="ILA",
                    department="Engineering", sub_type="Solar",
                    manual_fields=dict(_builder)))["report"]
_d = _fitz.open(R._render_pdf(rep2, SID_A))
_t2 = "\n".join(p.get_text() for p in _d)
_d.close()
ok("Communicable Disease" in _t2,
   "F  an exclusion the surveyor selects DOES reach the report")
_doc2 = _Docx(R._render_docx(rep2, SID_A))
ok("Communicable Disease" in "\n".join(p.text for p in _doc2.paragraphs) +
   "\n".join(c.text for t in _doc2.tables for r in t.rows for c in r.cells),
   "F  and the DOCX agrees with the PDF")
_OVDB.patch_overrides(SID_A, {"clause_selections": []})


# ═══ P: report-type reuse ════════════════════════════════════════════════════
print("\nP. ILA -> FSR -> ILA -> FSR")

GEN_CALLS.clear()
for _rt in ("ILA", "FSR", "ILA", "FSR"):
    R._ensure_report_type_narrative(SID_A, dict(BASE), _rt, "Solar")
_ila = [c for c in GEN_CALLS if c[1] == "ILA"]
_fsr = [c for c in GEN_CALLS if c[1] == "FSR"]
ok(not _ila, "P  the ILA occurrence already existed and was reused twice")
ok(len(_fsr) <= 1, "P  the FSR sections are generated at most once")
ok(str(FC.load_report_type_fields(REF, "ILA").get("ila_occurrence", "")).strip()
   and "ila_occurrence" not in FC.load_report_type_fields(REF, "FSR"),
   "P  each report type keeps its OWN occurrence; neither reads the other's")


# ═══ N-O: stale derived state ════════════════════════════════════════════════
print("\nN-O. Stale derived state")

_stale = dict(BASE)
_stale["policy_exclusions"] = "➤ Qgx Cyber Loss Exclusion"
_stale.pop(DV.STAMP_KEY, None)
IngestionPipeline("qg_stale").set_report_prefetch({
    "status": "ready", "fields": _stale, "field_provenance": {},
    "detailed_observations": {}})
_read = IngestionPipeline("qg_stale").get_report_prefetch()["fields"]
ok("policy_exclusions" not in _read,
   "N  an unstamped derived policy value is dropped, not served")
ok(DV.STALE_NOTE in str(_read.get("_coverage_notes", "")),
   "N  and the surveyor is told why it is missing")
_fresh = IngestionPipeline(SID_A).get_report_prefetch()["fields"]
ok(_fresh.get("policy_exclusions") == BASE.get("policy_exclusions"),
   "O  a value stamped with the CURRENT version is served untouched")
ok(DV.drop_stale(dict(DV.stamp({"policy_exclusions": "x"})))[1] == 0,
   "O  stamping is what decides — not the field's age on disk")
_raw_meta = json.load(io.open(os.path.join(
    os.environ["UPLOAD_DIR"], "qg_stale", ".ingestion_meta.json"),
    encoding="utf-8"))
ok("policy_exclusions" in (_raw_meta.get("report_prefetch", {})
                           .get("fields") or {}),
   "N  nothing is deleted from disk — only the SERVED value is withheld")


# ═══ Q: truncation protection ════════════════════════════════════════════════
print("\nQ. Truncation protection intact")

_dr_src = io.open(os.path.join(_ROOT, "backend", "rag", "doc_repo.py"),
                  encoding="utf-8").read()
ok(_dr_src.count("call_with_completion(") >= 3
   and "outcome.complete" in _dr_src,
   "Q  every doc_repo provider call still goes through the completion contract")
ok("if not _whole or not outcome.complete:" in _dr_src,
   "Q  a truncated re-judge applies NOTHING and says which rows kept their flag")



class _BudgetProbe:
    """Records the completion budget the re-judge asks for."""

    def __init__(self):
        self.budgets = []

    def cached_complete(self, prompt, cache_context="", task="deep",
                        max_tokens=2048, system=""):
        self.budgets.append(int(max_tokens))
        return '{"rows": []}'


def _probe_budget(n):
    _p = {"exclusions": [{"description": "Qzz %d" % i, "kind": "item"}
                         for i in range(n)]}
    _pr = _BudgetProbe()
    DR.rejudge_policy_relevance(_p, "REPORTED LOSS: theft of cable", _pr,
                                fn="p.pdf")
    return _pr.budgets[0]


# BEHAVIOURAL, not a literal formula: the budget must GROW with the batch, and
# carry real per-row headroom, so adding a list can never silently truncate the
# verdicts. The C-pass lowered the constants (a rejected non-schedule row no
# longer returns a reason, so each row's answer is smaller) — what must not
# change is that the budget scales and leaves room per row.
_b_small, _b_big = _probe_budget(10), _probe_budget(40)
ok(_b_big > _b_small,
   "Q  the re-judge budget grows with the batch, never a flat cap")
ok((_b_big - _b_small) / 30.0 >= 12,
   "Q  ... with real per-row headroom (%.1f tokens/row)"
   % ((_b_big - _b_small) / 30.0))
ok(_b_small >= 1000,
   "Q  and a floor under it, so a small batch is never starved (%d)" % _b_small)
_rp_src = io.open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"),
                  encoding="utf-8").read()
ok("refresh_policy_relevance" in _rp_src
   and "_apply_policy_structure(repo, fields, prov)" in _rp_src,
   "Q  the post-narrative stage re-judges flags only; it re-extracts nothing")
for _mod, _name in (("backend/api/report.py", "report"),
                    ("backend/rag/repo_fill.py", "repo_fill")):
    _s = io.open(os.path.join(_ROOT, _mod), encoding="utf-8").read()
    ok("router.complete(" not in _s,
       f"Q  {_name} makes no raw router.complete() call")
ok(RF._judged({"applies_to_loss": False}) and not RF._judged({}),
   "Q  'no verdict' and 'verdict false' stay distinguishable")


# ═══ R: case isolation ═══════════════════════════════════════════════════════
print("\nR. Case isolation")

seed(SID_B, {"ref_no": "AKG/QG/00-00/00002", "akg_ref": "AKG/QG/00-00/00002",
             "insured": "Qgx Other Company Private Limited"})
_b = R._ensure_report_type_narrative(SID_B, dict(
    BASE, ref_no="AKG/QG/00-00/00002", akg_ref="AKG/QG/00-00/00002",
    ila_occurrence=""), "ILA", "Solar")
ok(_b.get("ila_occurrence") != "" and
   FC.load_report_type_fields("AKG/QG/00-00/00002", "ILA").get(
       "ila_occurrence") is not None,
   "R  case B gets its OWN occurrence asset")
ok(IngestionPipeline(SID_B).get_report_prefetch()["fields"]["insured"]
   != IngestionPipeline(SID_A).get_report_prefetch()["fields"]["insured"],
   "R  the two cases' prefetch blobs never mix")
ok("Qgx Other Company" not in PDF_TXT,
   "R  case B's insured never appears in case A's report")

R._gen_report_narrative = _real_gen


# ═══ S. FAIL-CLOSED AUTOMATIC INCLUSION (A-G) ════════════════════════════════
print("\nS. Automatic inclusion fails closed on every policy list")

_LISTS = ("clauses", "warranties", "conditions", "exclusions")


def _ps_with(verdict):
    """The same policy structure with ONE item per wording list, carrying
    `verdict`: True, False, or absent entirely."""
    ps = json.loads(json.dumps(PS))
    for lk in _LISTS:
        row = {"name": "Qgx %s Under Test" % lk[:-1].title(), "kind": "item"}
        if lk == "clauses":
            row["name"] = "Agreed Bank Clause"      # catalogue-confirmed
        if verdict is not None:
            row["applies_to_loss"] = verdict
        ps[lk] = [row]
    ps["excess"] = [dict({"claim_type": "Theft",
                          "text": "Excess of Rs 25,000 each claim"},
                         **({"applies_to_loss": verdict}
                            if verdict is not None else {}))]
    ps["sum_insured_rows"] = [dict(
        {"sl_no": "1", "description": "Qgx Plant Under Test",
         "amount": "4,50,00,000.00", "level": 1, "value_kind": "main_si"},
        **({"applies_to_loss": verdict} if verdict is not None else {}))]
    ps["addon_covers"] = [dict(
        {"name": "Qgx Debris Removal Cover", "limit": "Rs 1,50,000"},
        **({"applies_to_loss": verdict} if verdict is not None else {}))]
    return ps


def _printed(verdict):
    f, _ = RF.fill_exact_fields(make_repo(_ps_with(verdict)), {}, {})
    return f


_f_true = _printed(True)
_f_false = _printed(False)
_f_none = _printed(None)

for _fk, _frag in (("policy_clauses", "agreed bank"),
                   ("policy_warranties", "under test"),
                   ("policy_conditions", "under test"),
                   ("policy_exclusions", "under test"),
                   ("policy_excess", "25,000"),
                   ("policy_addon_covers", "debris removal")):
    ok(_frag in str(_f_true.get(_fk, "")).lower(),
       "A  %s: a TRUE verdict is automatically printed" % _fk)
    ok(_frag not in str(_f_false.get(_fk, "")).lower(),
       "B  %s: a FALSE verdict is not printed" % _fk)
    ok(_frag not in str(_f_none.get(_fk, "")).lower(),
       "C  %s: NO verdict is not printed either" % _fk)

# D — the unjudged row survives as evidence and as a candidate.
_c_none = json.loads(_f_none.get("_clause_candidates") or "[]")
ok({c.get("list") for c in _c_none} >= set(_LISTS) | {"excess"},
   "D  every unjudged wording row is offered back as a candidate")
ok(any("no relevance verdict" in str(c.get("reason", "")).lower()
       for c in _c_none),
   "D  the candidate says the row carries no verdict, not that it is irrelevant")
ok(len((make_repo(_ps_with(None))["documents"]["Qgx policy.pdf"]["fields"]
        ["policy_structure"])["exclusions"]) == 1,
   "D  and the row itself is still in the policy structure, undeleted")
ok("no relevance verdict at all" in str(_f_none.get("_policy_discrepancies", "")),
   "D  the surveyor is told how many rows carried no verdict")

# The Sum Insured table obeys the same rule at RENDER time, where a saved
# report is filtered too.
_si_true = json.loads(_f_true.get("si_ai_rows") or "[]")
_si_none = json.loads(_f_none.get("si_ai_rows") or "[]")
ok(any(r.get("applies_to_loss") is True for r in _si_true)
   and R._si_keep_relevant(_si_true),
   "A  a TRUE Sum Insured row prints")
_si_none_m = [r for r in _si_none
             if RF._si_level(r) > 0 and RF.is_si_amount(r.get("amount"))]
ok(_si_none_m and all(r.get("applies_to_loss") is False
                      and r.get("applicability") == RF.UNCERTAIN for r in _si_none_m),
   "C  an unjudged MONETARY schedule value with no section tied to the loss is "
   "UNCERTAIN: kept in the data, not printed")
ok(not R._si_keep_relevant(_si_none_m),
   "C  ... and the renderer prints none of them")
ok(RF._build_si_rows({"sum_insured_rows": [
       {"description": "Qgx Caption With No Figure", "amount": "",
        "level": 1, "value_kind": "main_si"}]})[0] == [],
   "C  an unjudged row with NO figure is still withheld (nothing to state)")
ok(R._si_keep_relevant([{"description": "X", "amount": "10", "level": 1}])
   == [],
   "C  the render-time filter withholds a judged-pipeline row with no verdict")
ok([r["description"] for r in R._si_keep_relevant(
       [{"description": "X", "amount": "10", "level": 1, "selected": True}])]
   == ["X"],
   "D  a row the surveyor selected prints whatever the verdict says")
ok([r["description"] for r in R._si_keep_relevant(
       [{"description": "X", "amount": "10", "level": 1,
         "_prerelevance": True}])] == ["X"],
   "D  v1/legacy rows the pass never saw are not withheld")
ok("SI_NON_MONETARY_ROWS" in RF._build_si_rows({"sum_insured_rows": [
       {"description": "Qgx Caption With No Figure", "amount": "",
        "level": 1, "value_kind": "main_si"}]})[1][0],
   "D  withheld Sum Insured rows are reported to the surveyor")

# E/F — a truncated or malformed relevance answer must leave rows UNJUDGED,
# which now means "not automatically printed". Exercised against the real
# re-judge function with a stubbed router; no provider is reached.
_PS_RJ = {"exclusions": [{"name": "Qgx Exclusion One", "kind": "item"}],
          "clauses": [{"name": "Qgx Clause One", "kind": "item"}]}


class _StubRouter:
    """Returns one canned provider answer. Never touches the network."""

    def __init__(self, text, complete=True):
        self.text, self.complete, self.calls = text, complete, 0

    def cached_complete(self, prompt, **kw):
        self.calls += 1
        # Same thread-local the real provider paths set, so the completion
        # contract sees a genuinely truncated answer.
        ROUTER._set_truncated(not self.complete)
        return self.text


for _label, _text, _complete, _letter in (
        ("truncated", '{"rows": [{"id": "exclusions:0", "applies_to_loss": true',
         False, "E"),
        ("malformed", "not json at all", True, "F"),
        ("empty", "", True, "F")):
    _ps = json.loads(json.dumps(_PS_RJ))
    _stale: list = []
    _rt = _StubRouter(_text, _complete)
    _changed = DR.rejudge_policy_relevance(_ps, "REPORTED LOSS: theft of cable",
                                           _rt, fn="p.pdf", stale=_stale)
    _rows = _ps["exclusions"] + _ps["clauses"]
    ok(all("applies_to_loss" not in r for r in _rows),
       "%s  a %s relevance answer leaves every row UNJUDGED" % (_letter, _label))
    ok(all(not RF._relevant(r, "exclusions") for r in _rows),
       "%s  and an unjudged row is not automatically included" % _letter)
    ok(bool(_stale),
       "%s  the ids that kept their previous flag are reported (%s)"
       % (_letter, _label))

# G — a COMPLETE, well-formed answer behaves normally.
_ps_ok = json.loads(json.dumps(_PS_RJ))
_rt_ok = _StubRouter(json.dumps({"rows": [
    {"id": "exclusions:0", "applies_to_loss": False, "relevance": "no link"},
    {"id": "clauses:0", "applies_to_loss": True, "relevance": "governs cover"}]}))
_stale_ok: list = []
ok(DR.rejudge_policy_relevance(_ps_ok, "REPORTED LOSS: theft of cable", _rt_ok,
                               fn="p.pdf", stale=_stale_ok),
   "G  a complete relevance answer is applied")
ok(_ps_ok["clauses"][0].get("applies_to_loss") is True
   and _ps_ok["exclusions"][0].get("applies_to_loss") is False
   and not _stale_ok,
   "G  each row takes its own verdict and nothing is reported stale")
# A row the answer simply omits must not be defaulted to true.
_ps_part = json.loads(json.dumps(_PS_RJ))
_rt_part = _StubRouter(json.dumps({"rows": [
    {"id": "clauses:0", "relevance": "mentions the cover"}]}))
DR.rejudge_policy_relevance(_ps_part, "REPORTED LOSS: theft", _rt_part,
                            fn="p.pdf")
ok("applies_to_loss" not in _ps_part["clauses"][0],
   "C  a verdict object with no applies_to_loss key does not become TRUE")
ok("call_with_completion" in src_of(DR.rejudge_policy_relevance),
   "E  the re-judge still goes through the completion contract")


# ═══ T. ONE FINAL ILA OCCURRENCE ASSET (H-L) ═════════════════════════════════
print("\nT. Builder == report == PDF == DOCX for the ILA occurrence")


def _bullets_of(text):
    """The comparable content of an occurrence block: bullet glyphs, markup and
    whitespace removed. Renderer formatting may differ; content may not."""
    out = []
    for ln in str(text or "").split("\n"):
        t = re.sub(r"</?b>", "", ln).strip().lstrip("•◦➤-*► ").strip()
        t = re.sub(r"\s+", " ", t)
        if t:
            out.append(t)
    return out


def _pdf_text(rep, sid):
    d = _fitz.open(R._render_pdf(rep, sid))
    t = "\n".join(p.get_text() for p in d)
    d.close()
    return t


def _docx_text(rep, sid):
    d = _Docx(R._render_docx(rep, sid))
    return ("\n".join(p.text for p in d.paragraphs) + "\n"
            + "\n".join(c.text for t in d.tables for r in t.rows
                        for c in r.cells))


OCC_SRC = ("➤ Qgx bullet one about the loss.\n"
           "➤ Qgx bullet two about the site.\n"
           "➤ Qgx bullet three about the findings.")
SPEC_WITH_NARR = ("The theft was noticed by the site engineer on his round.\n"
                  "<b>Loss Items Specifications</b>\n"
                  "◦ DC Cable 4 sq. mm — 3,500 metres")


def _occ_case(sid, dol, dint):
    """Seed one ILA case and return (builder_fields, report)."""
    f = dict(BASE)
    f.update({"date_of_loss": dol, "intimation_date": dint,
              "ila_occurrence": OCC_SRC,
              "affected_items_specification": SPEC_WITH_NARR})
    DV.stamp(f)
    IngestionPipeline(sid).set_report_prefetch({
        "status": "ready", "fields": f,
        "field_provenance": {}, "detailed_observations": {}})
    builder = R._ensure_report_type_narrative(sid, dict(f), "ILA", "Solar")
    rep = R._generate_report_impl(R.ReportRequest(
        session_id=sid, report_type="ILA", department="Engineering",
        sub_type="Solar", manual_fields=dict(builder)))["report"]
    return builder, rep


for _sid, _dol, _dint, _delay_expected, _letter in (
        ("qg_occ_short", "18-08-2026", "25-08-2026", False, "I"),
        ("qg_occ_long", "18-08-2026", "20-09-2026", True, "J")):
    _b, _rep = _occ_case(_sid, _dol, _dint)
    _bb = _bullets_of(_b.get("ila_occurrence"))
    _rb = _bullets_of(_rep["raw_fields"].get("ila_occurrence"))
    _pdf = _pdf_text(_rep, _sid)
    _docx = _docx_text(_rep, _sid)

    ok(_bb == _rb,
       "H  %s-day case: Builder occurrence == report occurrence, bullet for "
       "bullet" % ("<=14" if not _delay_expected else ">14"))
    ok(all(any(b in re.sub(r"\s+", " ", _pdf) for b in [x]) for x in _bb),
       "K  every Builder bullet is in the PDF")
    ok(all(x in re.sub(r"\s+", " ", _docx) for x in _bb),
       "K  every Builder bullet is in the DOCX")
    _has_delay = any("delay in intimation" in b.lower() for b in _bb)
    ok(_has_delay is _delay_expected,
       "%s  the delay point is %s in the FINAL asset the Builder holds"
       % (_letter, "present" if _delay_expected else "absent"))
    ok(("Delay in Intimation" in _pdf) is _delay_expected,
       "%s  and the PDF agrees" % _letter)
    ok(_bullets_of(R.compose_ila_occurrence(_rep["raw_fields"]))
       == _bullets_of(_rep["raw_fields"].get("ila_occurrence")),
       "H  the composed asset is a fixed point — re-composing changes nothing")
    ok(len(_bb) <= 7, "H  the section's bullet ceiling is applied in the asset")

# The renderer must not change a finalised asset: rendering is a pure read.
_b2, _rep2 = _occ_case("qg_occ_idem", "18-08-2026", "20-09-2026")
_before = _rep2["raw_fields"]["ila_occurrence"]
ok(R.compose_ila_occurrence(_rep2["raw_fields"]) == _before,
   "H  composing an already-composed asset returns it unchanged (idempotent)")
ok(_rep2["raw_fields"].get(R.ILA_FINAL_MARK) == "1",
   "H  the asset is marked FINAL in the report the renderers read")
_blk = R._obs_blocks(_rep2, _rep2["raw_fields"], False)
ok(_bullets_of(_blk[0][1]) == _bullets_of(_before),
   "H  _obs_blocks returns the asset verbatim — no render-time append")
ok(_bullets_of(R._obs_blocks(_rep2, _rep2["raw_fields"], False)[0][1])
   == _bullets_of(R._obs_blocks(_rep2, _rep2["raw_fields"], False)[0][1]),
   "H  and repeated rendering is stable")

# A bullet the surveyor DELETED stays deleted — the renderer may not put the
# loss narrative back.
_edited = dict(_b2)
_drop = _bullets_of(_b2["ila_occurrence"])[0]
_edited["ila_occurrence"] = chr(10).join(
    ln for ln in str(_b2["ila_occurrence"]).split(chr(10))
    if _drop not in ln)
_rep3 = R._generate_report_impl(R.ReportRequest(
    session_id="qg_occ_idem", report_type="ILA", department="Engineering",
    sub_type="Solar", manual_fields=_edited))["report"]
ok(_drop not in _bullets_of(_rep3["raw_fields"]["ila_occurrence"]),
   "H  a bullet the surveyor removed does not come back at render")
ok(_drop not in re.sub(r"\s+", " ", _pdf_text(_rep3, "qg_occ_idem")),
   "K  and it is absent from the PDF too")

# L — ILA -> FSR -> ILA does not regenerate what already exists.
GEN_CALLS.clear()
for _rt in ("ILA", "FSR", "ILA"):
    R._ensure_report_type_narrative("qg_occ_long", dict(BASE), _rt, "Solar")
ok(not [c for c in GEN_CALLS if c[1] == "ILA"],
   "L  the existing ILA occurrence is reused, never regenerated")
ok(len([c for c in GEN_CALLS if c[1] == "FSR"]) <= 1,
   "L  the FSR sections are generated at most once")

# No second generator, and no renderer-side composition left behind.
_R_SRC = io.open(os.path.join(_ROOT, "backend", "api", "report.py"),
                 encoding="utf-8").read()
ok(_R_SRC.count("def compose_ila_occurrence") == 1
   and _R_SRC.count("def finalise_ila_occurrence") == 1,
   "H  there is exactly ONE composer and ONE finaliser")
# The legacy regex fallback must not re-fill a list the relevance pass emptied.
_RP2 = io.open(os.path.join(_ROOT, "backend", "rag", "report_prefetch.py"),
               encoding="utf-8").read()
_blk = _RP2[_RP2.index("_addon_map = ["):_RP2.index("FSR addon regex extraction failed")]
ok("_policy_lists_extracted" in _blk and "continue" in _blk,
   "B  the legacy policy regex is skipped for a structured, relevance-filtered list")
ok("_policy_lists_extracted" in _f_none,
   "B  and the marker reaches the fields that fallback reads")
ok(src_of(R._obs_blocks).count("_intimation_delay_note(") == 1,
   "H  _obs_blocks computes the delay point only on the pre-asset legacy path")
ok("_intimation_delay_note(" in src_of(R.compose_ila_occurrence),
   "H  the composer is where the delay point is decided for a current report")


print(f"\n{CHECKS[0]} checks, {CHECKS[1]} failed")
sys.exit(1 if CHECKS[1] else 0)
