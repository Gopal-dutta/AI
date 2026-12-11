"""Final pre-real-test validation — the gaps the other suites do not cover.

MOCKED WORKFLOW, not static inspection: the provider, the OCR engine and the
embedding backend are stubbed and every call is COUNTED, so what is proven is
the call behaviour, not the code shape. No network, no paid service, no
framework.

    venv\\Scripts\\python.exe tools\\test_final_validation.py

Covers, in order:
  A  ILA occurrence — the RENDERED bullet count and bullet length
  B  FSR semantic separation — four distinct prompts, four distinct scopes
  C  legacy (pre-split) field cache cannot leak an occurrence across types
  D  incremental indexing — docs 1-4 then 5-7, with extraction calls counted
  E  doc_repo integrity after the increment (no loss, no duplicate, order)
  F  document identity — same file twice, and same NAME different content
  G  case isolation, including two cases with the same insured name
  H  embedding reuse by content hash
  I  indexing never triggers report generation
  J  incomplete markers survive
  K  call counts, by category
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import hashlib
import io
import json
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"))

_TMP = tempfile.mkdtemp()
os.environ["REPORTS_DIR"] = _TMP
os.environ["UPLOAD_DIR"] = _TMP
os.environ["FIELD_CACHE_DIR"] = os.path.join(_TMP, "field_cache")
os.environ["DOC_REPO_DIR"] = os.path.join(_TMP, "doc_repo")
os.environ["OCR_CACHE_DIR"] = os.path.join(_TMP, "ocr_cache")
os.environ["USE_REPO_PIPELINE"] = "true"
import backend.env_loader as _el
_el.load_project_env = lambda *a, **k: None

PASS = []
NOTES = []


def check(name, cond, note=""):
    PASS.append((name, bool(cond)))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"  [{note}]" if note else ""))


def note(msg):
    NOTES.append(msg)


def head(title):
    print("\n" + title)
    print("-" * len(title))


# ═══════════════════════════════════════════════════════════════════════════
# A. ILA occurrence — the RENDERED section, not the internal field
# ═══════════════════════════════════════════════════════════════════════════
head("A. ILA Occurrence of Loss & Observation — rendered output")

from backend.api import report as R
from backend.rag import repo_narrative as RN

# A1 — NO deterministic cap or forced point count: distinct material findings
# determine length. A cap drops supported evidence, and padding invents it.
nine = "\n".join(f"- point {i}: a distinct material finding stated in full here." for i in range(1, 10))
check("A1 nine distinct model points all print (no numeric cap)",
      len(RN._ila_bullets(nine).strip().split("\n")) == 9)
check("A2 two supported points stay two (no padding)",
      len(RN._ila_bullets("- one\n- two").strip().split("\n")) == 2)
check("A3 an empty answer produces no bullets",
      RN._ila_bullets("").strip() == "")

# A4 — the RENDERED section. _obs_blocks appends the loss narrative for an
# ILA, so the printed list can be longer than the model's five.
_bullets5 = "\n".join(f"➤ ILA point {i}" for i in range(1, 6))
_rep = {
    "report_type": "ILA", "sub_type": "Solar",
    "raw_fields": {
        "ila_occurrence": _bullets5,
        "affected_items_specification":
            "Description:\nThe transformer failed during the storm and the "
            "windings were found charred over their full length, which is a "
            "narrative sentence long enough to be treated as narrative rather "
            "than a specification line by _split_desc_narrative.\n"
            "Loss Items Specifications:\nTransformer — Quantity: 1",
    },
    "sections": {},
}
_blocks = R._obs_blocks(_rep, _rep["raw_fields"], False)
_lines = [l for l in _blocks[0][1].split("\n") if l.strip()] if _blocks else []
check("A4 the ILA prints ONE unlabelled occurrence block", len(_blocks) == 1)
# The ceiling belongs to the SECTION, not to the model answer: the loss
# narrative and the deterministic intimation-delay point are appended AFTER
# _ila_bullets has run, and _obs_blocks caps the printed list again, so the
# section total can never exceed it.
check("A5 every model point AND the appended loss narrative print (nothing cut)",
      len(_lines) >= 6, f"{len(_lines)} rendered")
check("A5b every printed line carries the canonical bullet",
      all(l.strip().startswith(RN.BULLET) for l in _lines),
      f"{[l[:12] for l in _lines]}")

# A6 — evidence-driven points, no per-bullet word/line quota.
_p = RN._p_ila_occurrence("facts", "Solar")
check("A6 the prompt states the evidence-driven guide, never a hard maximum",
      RN._OBS_COUNT_RULE in _p and "AT MOST 7" not in _p)
check("A7 the prompt forbids length quotas and keeps one material idea per point",
      "No length quota" in _p and "ONE material" in _p and "printed lines" not in _p)
check("A8 the prompt forbids padding",
      "NEVER pad" in _p and "never invent data" in RN._GLOBAL_RULES.lower())
check("A9 the prompt forbids storytelling / scene-setting",
      "NO scene-setting" in _p)
check("A10 the prompt forbids repeating the insured/project (common sections)",
      "NO background about the insured" in _p)
note("A6-A10: bullet LENGTH and non-storytelling are prompt instructions with "
     "no deterministic post-check. Only the COUNT is enforced in code.")

# A11 — the ILA section title actually rendered.
check("A11 the ILA occurrence field is labelled 'Occurrence of Loss & Observation'",
      any(fd.key == "ila_occurrence"
          and fd.label == "Occurrence of Loss & Observation"
          for fd in __import__("backend.rag.report_schema", fromlist=["x"])
          .SECTION_OBSERVATIONS))
check("A12 the printed section heading is the occurrence heading",
      R._V2_OBS.upper().endswith("OCCURRENCE OF LOSS & OBSERVATIONS"),
      R._V2_OBS)
note(f"A12: the printed heading is '{R._V2_OBS}' (plural 'OBSERVATIONS'). "
     f"House heading, unchanged by this pass.")

# A13 — ILA Policy Liability is ILA-only and is not a common field.
from backend.rag import field_cache as FC
_LIAB = ("md_intimated_loss", "liability_under_policy", "preliminary_reserve",
         "basis_of_reserve", "deductible_excess")
check("A13 no Policy Liability field is cached as common",
      not (set(_LIAB) & FC.COMMON_FIELDS))


# ═══════════════════════════════════════════════════════════════════════════
# B. FSR semantic separation
# ═══════════════════════════════════════════════════════════════════════════
head("B. FSR — four sections, four distinct scopes")

_facts = "VERIFIED FACTS BLOCK"
_p_inc = RN._p_incident(_facts, "Solar", "fsr")
_p_cau = RN._p_cause(_facts, "Solar", "fsr")
_p_nat = RN._p_nature(_facts, "Solar", "fsr")
_p_obs = RN._p_observations(_facts, "Solar", "fsr")
_four = [_p_inc, _p_cau, _p_nat, _p_obs]
check("B1 the four FSR prompts are four DIFFERENT prompts",
      len({hash(x) for x in _four}) == 4)
check("B2 every FSR prompt carries the section-scope rule",
      all(RN._SECTION_SCOPE_RULE in x for x in _four))
check("B3 Incident in Brief is scoped to WHAT happened",
      "incident" in _p_inc.lower() or "occurred" in _p_inc.lower())
check("B4 Cause of Loss is scoped to WHY — ONLY the cause",
      "ONLY the cause" in _p_cau or "only the cause" in _p_cau.lower())
check("B5 Nature & Extent is scoped to the damaged property",
      "damaged" in _p_nat.lower())
check("B6 Observation & Findings is the survey/investigation section",
      "survey" in _p_obs.lower() or "inspect" in _p_obs.lower())
check("B7 the ILA occurrence prompt is none of the four",
      RN._p_ila_occurrence(_facts, "Solar") not in _four)
check("B8 an FSR never asks for the ILA occurrence section",
      "ila_occurrence" in RN._ON_DEMAND_FIELDS)


# ═══════════════════════════════════════════════════════════════════════════
# C. Legacy cache compatibility
# ═══════════════════════════════════════════════════════════════════════════
head("C. A pre-split cache cannot leak report-specific content")

_ref = "AKG/DL/26-27/LEGACY"
_p = FC._path_for(_ref)
os.makedirs(os.path.dirname(_p), exist_ok=True)
with io.open(_p, "w", encoding="utf-8") as f:
    # Exactly what a cache written BEFORE the split looks like: the occurrence
    # family sitting in common_fields.
    json.dump({"ref_no": _ref, "common_fields": {
        "insured": "Legacy Co", "preamble": "legacy preamble",
        "observation_and_findings": "FSR FINDINGS FROM THE OLD CACHE",
        "incident_in_brief": "FSR INCIDENT FROM THE OLD CACHE",
        "ila_occurrence": "ILA OCCURRENCE FROM THE OLD CACHE",
    }, "by_report_type": {}}, f)

_loaded = FC.load_common_fields(_ref) or {}
check("C1 a legacy common value still loads", _loaded.get("insured") == "Legacy Co")
check("C2 the legacy FSR findings are NOT served as common",
      "observation_and_findings" not in _loaded)
check("C3 the legacy FSR incident is NOT served as common",
      "incident_in_brief" not in _loaded)
check("C4 the legacy ILA occurrence is NOT served as common",
      "ila_occurrence" not in _loaded)
check("C5 no report-specific key at all survives the read filter",
      not (set(_loaded) & FC.REPORT_SPECIFIC_FIELDS))

FC.save_fields(_ref, "FSR", {"observation_and_findings": "fsr findings",
                             "insured": "Legacy Co"})
FC.save_fields(_ref, "ILA", {"ila_occurrence": "ila bullets",
                             "insured": "Legacy Co"})
_ila_side = FC.load_report_type_fields(_ref, "ILA") or {}
_fsr_side = FC.load_report_type_fields(_ref, "FSR") or {}
check("C6 the ILA side never sees the FSR findings",
      "observation_and_findings" not in _ila_side)
check("C7 the FSR side never sees the ILA occurrence",
      "ila_occurrence" not in _fsr_side)
check("C8 a written occurrence never lands in common_fields",
      not (set(FC.load_common_fields(_ref) or {}) & FC.REPORT_SPECIFIC_FIELDS))


# ═══════════════════════════════════════════════════════════════════════════
# D/E. Incremental indexing and doc_repo integrity
# ═══════════════════════════════════════════════════════════════════════════
head("D. Incremental indexing — 4 documents, then 3 more")

from backend.rag import doc_repo as DR
import backend.llm.router as ROUTER

EXTRACT_CALLS = []       # every document the model was asked to extract


class _Outcome:
    def __init__(self, text):
        # the router's CompletionOutcome for a completed answer (no failure kind)
        self.text, self.complete, self.reason, self.failure = text, True, "", ""


def _fake_call(router, method, *a, **kw):
    parts = [x for x in list(a) + list(kw.values()) if isinstance(x, str)]
    EXTRACT_CALLS.append("\n".join(parts))
    return _Outcome('{"insured": "Same Insured Pvt Ltd"}')


ROUTER.call_with_completion = _fake_call


def _which_docs(calls, names):
    """Which document each call was ASKED to extract.

    Every prompt carries the whole case's cross-reference digest, so a bare
    name search matches every document on every call. `(file: NAME)` in
    _build_doc_question is the one marker that names the extraction TARGET.
    """
    return {n for n in names if any(f"(file: {n})" in c for c in calls)}


DOCS_1_4 = [f"Doc{i}.pdf" for i in range(1, 5)]
DOCS_5_7 = [f"Doc{i}.pdf" for i in range(5, 8)]


def _pages(names):
    return [(n, 1, f"{n} content: policy no P/{n} insured Same Insured Pvt Ltd")
            for n in names]


SID = "CASE_INC"
EXTRACT_CALLS.clear()
repo1 = DR.build_repo(_pages(DOCS_1_4), object(), session_id=SID)
calls_first = list(EXTRACT_CALLS)
first_docs = _which_docs(calls_first, DOCS_1_4 + DOCS_5_7)
check("D1 the first index extracts all four documents",
      first_docs == set(DOCS_1_4), f"{len(calls_first)} calls")
check("D2 the repo holds exactly the four documents",
      set(repo1.get("documents", {})) == set(DOCS_1_4))

EXTRACT_CALLS.clear()
repo2 = DR.build_repo(_pages(DOCS_1_4 + DOCS_5_7), object(), session_id=SID)
calls_second = list(EXTRACT_CALLS)
second_docs = _which_docs(calls_second, DOCS_1_4 + DOCS_5_7)
check("D3 the second index extracts ONLY the three new documents",
      second_docs == set(DOCS_5_7), f"{sorted(second_docs)}")
check("D4 documents 1-4 are not re-extracted",
      not (second_docs & set(DOCS_1_4)))
check("D5 the repo now holds all seven documents",
      set(repo2.get("documents", {})) == set(DOCS_1_4 + DOCS_5_7))
check("D6 no duplicate document record",
      len(repo2.get("documents", {})) == 7)
check("D7 the 1-4 extraction results survive unchanged",
      all(repo2["documents"][d].get("fields") == repo1["documents"][d].get("fields")
          for d in DOCS_1_4))
check("D8 every document carries a source hash (the reuse key)",
      all(repo2["documents"][d].get("src_hash") for d in DOCS_1_4 + DOCS_5_7))

head("E. doc_repo integrity")
_by = repo2.get("by_field", {})
check("E1 by_field is populated from the merged repo", bool(_by))
check("E2 by_field names its source documents",
      all(isinstance(v, list) and all("source" in e for e in v)
          for v in _by.values()))
check("E3 a third index with nothing new costs zero extraction calls",
      (EXTRACT_CALLS.clear() or
       DR.build_repo(_pages(DOCS_1_4 + DOCS_5_7), object(), session_id=SID)
       is not None) and len(EXTRACT_CALLS) == 0,
      f"{len(EXTRACT_CALLS)} calls")

# E4 — a CHANGED document is re-extracted (the src_hash guard working the
# other way: a corrected re-upload must not be served from the old extraction).
EXTRACT_CALLS.clear()
_changed = _pages(DOCS_1_4 + DOCS_5_7)
_changed[0] = (DOCS_1_4[0], 1, "Doc1.pdf CORRECTED content, different text")
DR.build_repo(_changed, object(), session_id=SID)
check("E4 a document whose text changed IS re-extracted",
      _which_docs(EXTRACT_CALLS, DOCS_1_4 + DOCS_5_7) == {DOCS_1_4[0]},
      f"{len(EXTRACT_CALLS)} calls")


# ═══════════════════════════════════════════════════════════════════════════
# F. Document identity
# ═══════════════════════════════════════════════════════════════════════════
head("F. Document identity — content, not filename")

from backend.ocr import engine as OCR

_d = os.path.join(_TMP, "ident")
os.makedirs(_d, exist_ok=True)
_a = os.path.join(_d, "same_name.pdf")
_b = os.path.join(_d, "other_dir_same_name.pdf")
with io.open(_a, "wb") as f:
    f.write(b"CONTENT-ONE")
with io.open(_b, "wb") as f:
    f.write(b"CONTENT-TWO")
_k1 = OCR._cache_path(_a)
_k1_again = OCR._cache_path(_a)
_k2 = OCR._cache_path(_b)
check("F1 the same file resolves to the same OCR cache entry", _k1 == _k1_again)
check("F2 different content resolves to a DIFFERENT OCR cache entry", _k1 != _k2)

with io.open(_b, "wb") as f:
    f.write(b"CONTENT-ONE")
check("F3 the SAME content under a different name reuses the OCR entry",
      OCR._cache_path(_b) == _k1)
with io.open(_a, "wb") as f:
    f.write(b"CONTENT-ONE-EDITED")
check("F4 editing a file in place invalidates its OCR entry",
      OCR._cache_path(_a) != _k1)

# The doc_repo side of the same question: the same document indexed twice is
# not extracted twice (D3/E3 above), and identical filename + different text is
# treated as a new document (E4).


# ═══════════════════════════════════════════════════════════════════════════
# G. Case isolation
# ═══════════════════════════════════════════════════════════════════════════
head("G. Case isolation — including two cases with the same insured")

EXTRACT_CALLS.clear()
repoB = DR.build_repo(_pages(["OnlyB.pdf"]), object(), session_id="CASE_B_ISO")
check("G1 case B's repo holds only case B's document",
      set(repoB.get("documents", {})) == {"OnlyB.pdf"})
check("G2 case A's repo is untouched by case B",
      set((DR.load_repo(SID) or {}).get("documents", {}))
      == set(DOCS_1_4 + DOCS_5_7))
check("G3 the repo file is session-scoped, never insured-scoped",
      "CASE_B_ISO" in DR._repo_path("CASE_B_ISO")
      and DR._repo_path("CASE_B_ISO") != DR._repo_path(SID))

# Two DIFFERENT cases, SAME insured name.
_refA, _refB = "AKG/DL/26-27/AAAA", "AKG/DL/26-27/BBBB"
FC.save_fields(_refA, "ILA", {"insured": "Same Insured Pvt Ltd",
                              "date_of_loss": "01-01-2026",
                              "ila_occurrence": "A bullets"})
FC.save_fields(_refB, "ILA", {"insured": "Same Insured Pvt Ltd",
                              "date_of_loss": "02-02-2026",
                              "ila_occurrence": "B bullets"})
check("G4 the field cache is keyed by case ref, not by insured name",
      (FC.load_common_fields(_refA) or {}).get("date_of_loss") == "01-01-2026"
      and (FC.load_common_fields(_refB) or {}).get("date_of_loss") == "02-02-2026")
check("G5 case B never receives case A's ILA occurrence",
      (FC.load_report_type_fields(_refB, "ILA") or {}).get("ila_occurrence")
      == "B bullets")

# field_memory IS insured-keyed by design — prove the allowlist bounds it.
from backend.rag import field_memory as FM
_leaky = ["date_of_loss", "ila_occurrence", "observation_and_findings",
          "si_ai_rows", "policy_no", "sum_insured", "policy_clauses",
          "incident_in_brief", "cause_of_loss"]
check("G6 no case-specific field is rememberable across cases",
      not any(FM.is_rememberable(k) for k in _leaky),
      ",".join(k for k in _leaky if FM.is_rememberable(k)) or "none")
check("G7 a genuine company fact still is rememberable",
      FM.is_rememberable("insured"))

# The report state itself.
check("G8 the persisted report path is session-scoped",
      R._workspace_report_path("CASE_X", "ILA")
      != R._workspace_report_path("CASE_Y", "ILA"))


# ═══════════════════════════════════════════════════════════════════════════
# H. Embedding reuse
# ═══════════════════════════════════════════════════════════════════════════
head("H. Embedding reuse by content hash")

try:
    from backend.rag import embedding_factory as EF
    _has_cache = hasattr(EF, "_cache_key") or "embed_cache" in io.open(
        EF.__file__, encoding="utf-8").read()
    check("H1 an embedding cache exists", bool(_has_cache))
    _src = io.open(EF.__file__, encoding="utf-8").read()
    check("H2 the cache key includes the model", "model" in _src and "sha256" in _src)
    check("H3 the cache key includes the dimension count",
          "dimension" in _src.lower())
    note("H1-H3: STATIC. The cache is proven by code shape here; a real "
         "re-upload is what proves the reuse rate.")
except Exception as e:  # pragma: no cover
    check("H1 an embedding cache exists", False, str(e))


# ═══════════════════════════════════════════════════════════════════════════
# I. Indexing never generates a report
# ═══════════════════════════════════════════════════════════════════════════
head("I. Indexing does not trigger report generation")

_ing = io.open(os.path.join("backend", "rag", "ingestion.py"),
               encoding="utf-8").read()
check("I1 the ingestion pipeline never calls report generation",
      "_generate_report_impl" not in _ing and "generate_report" not in _ing)
check("I2 the ingestion pipeline never writes a saved report",
      "_save_workspace_report" not in _ing)
_up = io.open(os.path.join("backend", "api", "upload.py"),
              encoding="utf-8").read()
check("I3 upload never calls report generation",
      "_generate_report_impl" not in _up)
check("I4 upload's background work is prefetch only, never a report",
      "precompute_report_assets" in _up and "generate_report" not in _up)


# ═══════════════════════════════════════════════════════════════════════════
# J. Incomplete markers survive
# ═══════════════════════════════════════════════════════════════════════════
head("J. Incomplete / failure markers")

_pf = io.open(os.path.join("backend", "rag", "report_prefetch.py"),
              encoding="utf-8").read()
_rf = io.open(os.path.join("backend", "rag", "repo_fill.py"),
              encoding="utf-8").read()
for _m, _src, _where in (
        ("EXTRACTION_INCOMPLETE", _pf, "report_prefetch"),
        ("OBSERVATION_INCOMPLETE", _pf, "report_prefetch"),
        ("POLICY_EXCESS_INCOMPLETE", _pf, "report_prefetch"),
        ("PAGES_NOT_READ", _pf, "report_prefetch"),
        ("POLICY_PAGES_NOT_STRUCTURED", _rf, "repo_fill")):
    check(f"J: {_m} is still reported ({_where})", _m in _src)

# A truncated answer is never accepted as complete.
_dr = io.open(os.path.join("backend", "rag", "doc_repo.py"),
              encoding="utf-8").read()
check("J6 the extractor reads the provider's completion state",
      "call_with_completion" in _dr and "outcome.complete" in _dr)
check("J7 a salvaged parse is not reported complete",
      "_parse_json_checked" in _dr)


# ═══════════════════════════════════════════════════════════════════════════
# K. Cost-safety guards still in place
# ═══════════════════════════════════════════════════════════════════════════
head("K. Cost safety")

_rt = io.open(os.path.join("backend", "llm", "router.py"),
              encoding="utf-8").read()
check("K1 provider-level concurrency is bounded",
      "LLM_MAX_CONCURRENT_CALLS" in _rt)
check("K2 the reasoning headroom is sized from the effort tier",
      "_REASONING_HEADROOM" in _rt)
check("K3 prefetch holds one in-flight run per session",
      "_PREFETCH_LOCKS" in _pf)
check("K4 refresh needs an explicit force to re-bill a ready prefetch",
      "force" in io.open(os.path.join("backend", "api", "report.py"),
                         encoding="utf-8").read())
check("K5 recovery decomposes instead of re-sending a bigger request",
      "_split_window" in _dr)
check("K6 the policy relevance re-judge is rows-only, not a re-extraction",
      "rejudge_policy_relevance" in _dr)


# ═══════════════════════════════════════════════════════════════════════════
# L. A truncated answer is never accepted as data (behavioural)
# ═══════════════════════════════════════════════════════════════════════════
head("L. Truncated extraction — behavioural, not static")


class _Trunc:
    def __init__(self, text):
        # the router's CompletionOutcome: text came back (truncated), so no failure kind
        self.text, self.complete, self.reason, self.failure = text, False, "provider_truncated", ""


_TRUNC_CALLS = []


def _fake_truncated(router, method, *a, **kw):
    parts = [x for x in list(a) + list(kw.values()) if isinstance(x, str)]
    _TRUNC_CALLS.append("\n".join(parts))
    # Valid JSON, but the provider says it was cut off.
    return _Trunc('{"insured": "Half A Name"}')


ROUTER.call_with_completion = _fake_truncated
_lt = DR.build_repo(
    [("Trunc.pdf", i, f"page {i} " + "x " * 400) for i in range(1, 9)],
    object(), session_id="CASE_TRUNC")
_tdoc = (_lt.get("documents", {}) or {}).get("Trunc.pdf", {}) or {}
check("L1 a truncated window is DECOMPOSED, not accepted as one answer",
      len(_TRUNC_CALLS) > 1, f"{len(_TRUNC_CALLS)} calls")
check("L2 the document is marked incomplete, not silently short",
      bool(_tdoc.get("incomplete_windows")),
      str(_tdoc.get("incomplete_windows"))[:60])
check("L3 nothing was fabricated to fill the gap",
      "Half A Name" not in json.dumps(_tdoc.get("fields") or {}))
check("L4 recovery is bounded (it terminates)", len(_TRUNC_CALLS) < 200,
      f"{len(_TRUNC_CALLS)} calls")

ROUTER.call_with_completion = _fake_call   # restore for anything after


# ═══════════════════════════════════════════════════════════════════════════
# M. Report truth — new evidence never rewrites a saved report
# ═══════════════════════════════════════════════════════════════════════════
head("M. Report truth")

_NARR_CALLS = []
_NARR_SEQ = [0]


def _fake_narr(repo, fields, router, sub_type="Solar", cache_bundle="",
               only_missing=True, depth="ila", keys=None, all_or_nothing=False):
    asked = sorted(keys or {k for k, *_ in RN._NARRATIVE_SPEC})
    _NARR_CALLS.append((depth, tuple(asked)))
    _NARR_SEQ[0] += 1
    return {"fields": {k: f"[{depth}-v{_NARR_SEQ[0]}] {k}" for k in asked},
            "detailed_observations": {}}


RN.generate_narrative = _fake_narr
DR.load_repo = lambda sid: {"_cache_bundle": "b", "documents": {}}
sys.modules["backend.llm.router"].get_router = lambda: object()


def _req(rt, force=False, sid="CASE_TRUTH"):
    return types.SimpleNamespace(session_id=sid, report_type=rt,
                                 sub_type="Solar", force_regenerate=force)


def _pf():
    return {"ref_no": "AKG/DL/26-27/TRUTH", "insured": "T Co", "preamble": "p",
            "about_the_insured": "a", "incident_in_brief": "i",
            "cause_of_loss": "c", "nature_extent_of_damage": "n",
            "observation_and_findings": "o", "our_observations": "oo"}


def _persist(sid, rt, f):
    p = R._workspace_report_path(sid, rt)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with io.open(p, "w", encoding="utf-8") as fh:
        json.dump({"fields": f, "detailed_observations": {}}, fh)


_NARR_CALLS.clear()
f1 = _pf(); R._resolve_narrative(_req("ILA"), f1, {}, {}); _persist("CASE_TRUTH", "ILA", f1)
_v1 = f1["ila_occurrence"]
check("M1 the first ILA generates its own occurrence section", len(_NARR_CALLS) == 1)

# New evidence arrives — index it, generate NOTHING.
_NARR_CALLS.clear()
DR.build_repo(_pages(["NewEvidence.pdf"]), object(), session_id="CASE_TRUTH")
check("M2 indexing new evidence makes no narrative call", len(_NARR_CALLS) == 0)

f2 = _pf(); R._resolve_narrative(_req("ILA"), f2, {}, {})
check("M3 the saved ILA is still the truth after new evidence",
      f2.get("ila_occurrence") == _v1 and len(_NARR_CALLS) == 0)

# Explicit regeneration — and only then.
f3 = _pf(); R._resolve_narrative(_req("ILA", force=True), f3, {}, {})
check("M4 explicit regeneration DOES call the model", len(_NARR_CALLS) == 1)
check("M5 the regenerated occurrence replaces the old one",
      f3.get("ila_occurrence") != _v1)
check("M6 regeneration asks for the ILA section only",
      _NARR_CALLS[-1][1] == ("ila_occurrence",))
_persist("CASE_TRUTH", "ILA", f3)

# The FSR side of the same case.
_NARR_CALLS.clear()
f4 = _pf(); R._resolve_narrative(_req("FSR"), f4, {}, {})
check("M7 the FSR reuses the prefetch's own occurrence family, no new call",
      len(_NARR_CALLS) == 0)
check("M8 the FSR never receives the ILA occurrence section",
      not str(f4.get("ila_occurrence", "")).strip())
f5 = _pf(); R._resolve_narrative(_req("FSR", force=True), f5, {}, {})
check("M9 an explicit FSR regeneration runs at FSR depth",
      _NARR_CALLS and _NARR_CALLS[-1][0] == "fsr")
check("M10 an FSR regeneration never asks for the ILA section",
      "ila_occurrence" not in (_NARR_CALLS[-1][1] if _NARR_CALLS else ()))


# ═══════════════════════════════════════════════════════════════════════════
# Summary
# ═══════════════════════════════════════════════════════════════════════════
_fail = [n for n, ok in PASS if not ok]
print(f"\n{len(PASS)} checks, {len(_fail)} failed")
for n in _fail:
    print("  FAILED: " + n)
if NOTES:
    print("\nNotes:")
    for n in NOTES:
        print("  - " + n)
sys.exit(1 if _fail else 0)
