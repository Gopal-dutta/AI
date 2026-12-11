"""Item 41 guards: common-section reuse + report-specific observation.

No network, no LLM, no framework. The model is stubbed and every call is
counted, so this proves the CALL BEHAVIOUR, not just the code shape.

    venv\Scripts\python.exe tools\test_report_reuse.py
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import io, json, os, sys, tempfile, types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TMP = tempfile.mkdtemp()
os.environ["REPORTS_DIR"] = _TMP
# _workspace_report_path writes under UPLOAD_DIR, not REPORTS_DIR — point it
# at the temp dir too or the persisted ILA.json survives between runs.
os.environ["UPLOAD_DIR"] = _TMP
os.environ["USE_REPO_PIPELINE"] = "true"
# .env reclaims REPORTS_DIR with override=True on any later load.
import backend.env_loader as _el
_el.load_project_env = lambda *a, **k: None

from backend.api import report as R
from backend.rag import repo_narrative as RN
from backend.rag import doc_repo as DR
from backend.rag import field_cache as FC

PASS = []


def check(name, cond):
    PASS.append((name, bool(cond)))
    print(("  PASS  " if cond else "  FAIL  ") + name)


CALLS = []            # every key the model was asked to write


def _fake_generate_narrative(repo, fields, router, sub_type="Solar",
                             cache_bundle="", only_missing=True,
                             depth="ila", keys=None, all_or_nothing=False):
    asked = sorted(keys or {k for k, *_ in RN._NARRATIVE_SPEC})
    CALLS.append((depth, tuple(asked)))
    out = {k: f"[{depth}] generated {k}" for k in asked}
    return {"fields": out, "detailed_observations": {}}


RN.generate_narrative = _fake_generate_narrative
DR.load_repo = lambda sid: {"_cache_bundle": "bundle", "documents": {}}
R.get_router = getattr(R, "get_router", None)
sys.modules["backend.llm.router"].get_router = lambda: object()


def req(rtype, force=False, sid="CASE_A"):
    return types.SimpleNamespace(session_id=sid, report_type=rtype,
                                 sub_type="Solar", force_regenerate=force)


def persist(sid, rtype, fields):
    """What _save_workspace_report writes, in the shape _saved_narrative reads."""
    p = R._workspace_report_path(sid, rtype)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with io.open(p, "w", encoding="utf-8") as f:
        json.dump({"fields": fields, "detailed_observations": {}}, f)


# The case-level prefetch output: COMMON narrative + the FSR-shaped occurrence.
def prefetch_fields():
    return {
        "ref_no": "AKG/DL/26-27/00001",
        "insured": "Some Co", "policy_no": "P/1", "preamble": "common preamble",
        "about_the_insured": "common about", "project_description": "common project",
        "incident_in_brief": "case incident", "cause_of_loss": "case cause",
        "nature_extent_of_damage": "case damage",
        "observation_and_findings": "case findings",
        "our_observations": "case observations",
    }


COMMON = ("preamble", "about_the_insured", "project_description",
          "insured", "policy_no")

# ── 1. ILA first ────────────────────────────────────────────────────────────
CALLS.clear()
f = prefetch_fields(); prov = {}; obs = {}
R._resolve_narrative(req("ILA"), f, prov, obs)
check("ILA first: exactly one model call", len(CALLS) == 1)
check("ILA first: the call asks ONLY for the ILA occurrence section",
      CALLS and CALLS[0][1] == ("ila_occurrence",))
check("ILA first: no common section is regenerated",
      all(f[k] == prefetch_fields()[k] for k in COMMON))
check("ILA first: the ILA occurrence section exists", f.get("ila_occurrence"))
persist("CASE_A", "ILA", dict(f))

# ── 2. ILA again (no force) ─────────────────────────────────────────────────
CALLS.clear()
f2 = prefetch_fields(); R._resolve_narrative(req("ILA"), f2, {}, {})
check("ILA again: zero model calls", not CALLS)
check("ILA again: the persisted ILA occurrence is reused",
      f2.get("ila_occurrence") == f.get("ila_occurrence"))

# ── 3. FSR after ILA ────────────────────────────────────────────────────────
CALLS.clear()
f3 = prefetch_fields(); R._resolve_narrative(req("FSR"), f3, {}, {})
check("FSR after ILA: zero model calls (common sections reused)", not CALLS)
check("FSR after ILA: no common section changed",
      all(f3[k] == prefetch_fields()[k] for k in COMMON))
check("FSR NEVER receives the ILA occurrence section",
      not str(f3.get("ila_occurrence", "")).strip())
check("FSR keeps its own four occurrence sections",
      f3["incident_in_brief"] == "case incident"
      and f3["observation_and_findings"] == "case findings")
persist("CASE_A", "FSR", dict(f3))

# ── 4. ILA after FSR — must not borrow the FSR's observation ────────────────
CALLS.clear()
f4 = prefetch_fields(); R._resolve_narrative(req("ILA"), f4, {}, {})
check("ILA after FSR: still zero calls (its own section is persisted)",
      not CALLS)
check("ILA does not take the FSR's Observation & Findings",
      f4.get("ila_occurrence") == f.get("ila_occurrence"))

# ── 5. explicit regeneration ────────────────────────────────────────────────
CALLS.clear()
f5 = prefetch_fields(); R._resolve_narrative(req("ILA", force=True), f5, {}, {})
check("regenerate ILA: one call, ILA section only",
      len(CALLS) == 1 and CALLS[0][1] == ("ila_occurrence",))
check("regenerate ILA: common sections are NOT regenerated",
      all(f5[k] == prefetch_fields()[k] for k in COMMON))

CALLS.clear()
f6 = prefetch_fields(); R._resolve_narrative(req("FSR", force=True), f6, {}, {})
check("regenerate FSR: one call at FSR depth, occurrence only",
      len(CALLS) == 1 and CALLS[0][0] == "fsr"
      and "ila_occurrence" not in CALLS[0][1]
      and "preamble" not in CALLS[0][1]
      and set(CALLS[0][1]) == set(R._FSR_NARRATIVE_KEYS))

# ── 6. case isolation ───────────────────────────────────────────────────────
CALLS.clear()
f7 = prefetch_fields(); R._resolve_narrative(req("ILA", sid="CASE_B"), f7, {}, {})
check("case B does not reuse case A's ILA occurrence",
      len(CALLS) == 1 and f7.get("ila_occurrence") != "",)

# ── 7. the cache split, on read ─────────────────────────────────────────────
check("the field cache never serves an occurrence value as common",
      not (FC.COMMON_FIELDS & FC.REPORT_SPECIFIC_FIELDS))
ref = "AKG/TEST/00-00/00001"
FC.save_fields(ref, "ILA", {"insured": "X", "ila_occurrence": "ILA obs",
                            "observation_and_findings": "shared?"})
FC.save_fields(ref, "FSR", {"insured": "X", "observation_and_findings": "FSR obs"})
_cf = FC.load_common_fields(ref)
check("load_common_fields returns no report-specific field",
      not (set(_cf) & FC.REPORT_SPECIFIC_FIELDS) and _cf.get("insured") == "X")
check("load_report_type_fields is scoped to its own report type",
      FC.load_report_type_fields(ref, "ILA").get("ila_occurrence") == "ILA obs"
      and "ila_occurrence" not in FC.load_report_type_fields(ref, "FSR")
      and FC.load_report_type_fields(ref, "FSR").get(
          "observation_and_findings") == "FSR obs")
FC.clear_cache(ref)

bad = [n for n, ok in PASS if not ok]
print("\n%d checks, %d failed" % (len(PASS), len(bad)))
for n in bad:
    print("  FAILED:", n)
sys.exit(1 if bad else 0)
