"""
test_plan_guards.py — one runnable check per non-trivial branch the P0-P12
implementation pass introduced or fixed.

No framework, no fixtures, no network, no LLM calls. Plain asserts. If a guard
here fails, the corresponding fix has regressed.

Run:  venv\\Scripts\\python.exe tools\\test_plan_guards.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import builtins
import io
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
# The frontend is a package rooted at frontend/ (its modules import each other
# as `services.api`, `views.report`, ...), so the U-1 guard needs it on the path.
sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "frontend")))
sys.stdout.reconfigure(encoding="utf-8")   # console is cp1252; specs carry en-dashes

FAILURES: list = []


def check(name):
    def deco(fn):
        try:
            fn()
            print(f"  PASS  {name}")
        except AssertionError as e:
            FAILURES.append((name, str(e)))
            print(f"  FAIL  {name}: {e}")
        except Exception as e:                       # noqa: BLE001
            FAILURES.append((name, f"{type(e).__name__}: {e}"))
            print(f"  ERROR {name}: {type(e).__name__}: {e}")
        return fn
    return deco


# ── P0-1 — EAR commissioning rule reaches Erection cases ─────────────────────
@check("P0-1 erection_commissioning_date is filled by repo_fill")
def _p0_1_map():
    from backend.rag.repo_fill import _FIELD_MAP
    keys = {f[0] for f in _FIELD_MAP}
    assert "erection_commissioning_date" in keys, (
        "the EAR rule reads erection_commissioning_date and nothing writes it")


@check("P0-1 _ear_claim_note fires on all four documented branches")
def _p0_1_branches():
    from backend.api.report import _ear_claim_note
    base = {"type_of_policy": "ERECTION ALL RISKS"}

    # 1. loss after policy expiry -> NO CLAIM
    r = _ear_claim_note({**base, "date_of_loss": "01-01-2027",
                         "policy_period": "01-01-2025 to 31-12-2026"},
                        "FSR", "Erection")
    assert "NO CLAIM" in r, f"loss-after-expiry gave {r!r}"

    # 2. commissioned inside the period and before the loss -> NO CLAIM
    #    THIS is the branch that could never fire before P0-1.
    r = _ear_claim_note({**base, "date_of_loss": "01-06-2026",
                         "policy_period": "01-01-2025 to 31-12-2026",
                         "erection_commissioning_date": "01-03-2026"},
                        "FSR", "Erection")
    assert "NO CLAIM" in r, f"commissioned-before-loss gave {r!r}"

    # 3. commissioning after the policy ends -> claim admissible
    r = _ear_claim_note({**base, "date_of_loss": "01-06-2026",
                         "policy_period": "01-01-2025 to 31-12-2026",
                         "erection_commissioning_date": "01-03-2027"},
                        "FSR", "Erection")
    assert "admissible" in r, f"not-yet-commissioned gave {r!r}"

    # 4. no data -> silent (the surveyor decides), and ILA never carries it
    assert _ear_claim_note(base, "FSR", "Erection") == ""
    assert _ear_claim_note({**base, "date_of_loss": "01-01-2027",
                            "policy_period": "01-01-2025 to 31-12-2026"},
                           "ILA", "Erection") == "", "ILA must never carry the EAR note"


# ── P0-2 — future timeouts must not be shorter than the HTTP timeout ─────────
@check("P0-2 no future timeout shorter than OPENAI_TIMEOUT")
def _p0_2():
    for path in ("backend/rag/doc_repo.py", "backend/rag/report_prefetch.py"):
        src = io.open(path, encoding="utf-8").read()
        assert "fut.result(timeout=" not in src, (
            f"{path} still caps a future below the HTTP timeout — the call is "
            f"billed and the answer thrown away")


# ── P0-4 — LLM failures are visible, not silent ──────────────────────────────
@check("P0-4 llm failures are counted and surfaced")
def _p0_4():
    from backend.llm.router import record_llm_failure, get_llm_failures, get_credit_status
    before = get_llm_failures()["count"]
    record_llm_failure("deep", "boom")
    after = get_credit_status()
    assert after["llm_failures"] == before + 1, after
    assert after["degraded"] is True
    assert "boom" in after["last_llm_error"]


# ── P0-5 — session_id can never escape the uploads directory ─────────────────
@check("P0-5 sanitize_id blocks traversal")
def _p0_5():
    from backend.rag.ingestion import sanitize_id, IngestionPipeline
    for evil in ("../../etc", "..\\..\\windows", "a/b/c", "../"):
        s = sanitize_id(evil)
        assert "/" not in s and "\\" not in s and ".." not in s, (evil, s)
    p = IngestionPipeline("../../escape")
    assert ".." not in os.path.relpath(p.session_dir, p.upload_dir), p.session_dir


# ── P0-6 — no machine-specific absolute paths ────────────────────────────────
@check("P0-6 no hardcoded D:/New_2.0 image paths")
def _p0_6():
    src = io.open("backend/api/report.py", encoding="utf-8").read()
    assert "D:/New_2.0/Header" not in src and "D:\\New_2.0\\Header" not in src
    assert "D:/New_2.0/Stamp" not in src and "D:\\New_2.0\\Stamp" not in src


# ── P1-1 — schema coverage: nothing is left with no filler at all ────────────
@check("P1-1 every non-narrative schema key has a repo_fill mapping")
def _p1_1():
    from backend.rag.report_schema import get_schema
    from backend.rag.repo_fill import _FIELD_MAP
    filled = {f[0] for f in _FIELD_MAP}
    # AI narrative by design (repo_narrative._NARRATIVE_SPEC); then the
    # derived/hardcoded ones. `ila_occurrence` is the ILA-only occurrence
    # section, generated for the ILA being created (item 41).
    narrative = {"cause_of_loss", "incident_in_brief", "our_observations",
                 "affected_item_spec", "nature_extent_of_damage",
                 "observation_and_findings", "ila_occurrence"}
    derived = {"policy_reference_values", "basis_of_reserve", "is_different_than_intended",
               "liability_under_policy", "preliminary_reserve"}
    # the recorded excess inventory and its applicability line: written by
    # repo_fill.project_excess from the documentary excess inventory
    from backend.rag.repo_fill import EXCESS_KEYS
    derived |= set(EXCESS_KEYS)
    fsr_user_entered = {f.key for f in get_schema("Engineering", "FSR", "Erection")
                        if f.key.startswith("fsr_")}
    keys = {f.key for f in get_schema("Engineering", "FSR", "Erection")}
    gap = keys - filled - narrative - derived - fsr_user_entered
    assert not gap, f"schema keys with no source at all: {sorted(gap)}"


# ── P1-2 — no case-specific company names in the schema ──────────────────────
@check("P1-2 no hardcoded insurer/insured names in report_schema")
def _p1_2():
    src = io.open("backend/rag/report_schema.py", encoding="utf-8").read().lower()
    for bad in ("acme ", "bajaj", "hdfc", "icici", "tata aig", "new india assurance"):
        assert bad not in src, f"case-specific name still in the schema: {bad!r}"


# ── P3 — FSR sections 11-14 exist in a schema ────────────────────────────────
@check("P3 FSR assessment fields are in the FSR schema")
def _p3():
    from backend.rag.report_schema import get_schema, get_sections
    ila = {f.key for f in get_schema("Engineering", "ILA", "Erection")}
    fsr = {f.key for f in get_schema("Engineering", "FSR", "Erection")}
    assert "fsr_adequacy_of_si" in fsr and "fsr_breach_warranty" in fsr
    assert "fsr_adequacy_of_si" not in ila, "ILA must not carry FSR-only fields"
    secs = get_sections(get_schema("Engineering", "FSR", "Erection"))
    for s in ("11. ADEQUACY OF SUM INSURED", "13. UNDERWRITER LIABILITY",
              "14. BREACH OF WARRANTY"):
        assert s in secs, f"missing FSR section {s}"


# ── P4 — SI table: v1/v2/legacy, Nil, and position-keyed state ───────────────
@check("P4 _normalize_si_rows handles v2, v1 and legacy shapes")
def _p4_norm():
    from backend.api.report import _normalize_si_rows
    # Contract as of items 31.3 / 33.2: the table prints GENUINE MONETARY sum
    # insured rows. A figure-less line is not invented as a "Nil" row — it
    # becomes a dropdown candidate and prints only once the surveyor picks it
    # (which sets `selected`).
    v2 = [{"sl_no": "1", "description": "Plant & Equipments", "amount": "5,00,000",
           "level": 1, "section": "SECTION I", "value_kind": "main_si"},
          {"sl_no": "1(a)", "description": "Spares", "amount": "",
           "level": 2, "section": "SECTION I", "value_kind": "sub_limit"}]
    rows = _normalize_si_rows({"si_ai_rows": json.dumps(v2)})
    assert len(rows) == 1, rows
    assert rows[0]["description"].lower().startswith("plant"), rows
    v2_sel = json.loads(json.dumps(v2))
    v2_sel[1]["selected"] = True
    rows = _normalize_si_rows({"si_ai_rows": json.dumps(v2_sel)})
    assert len(rows) == 2, rows
    assert rows[1]["amount"] == "", "an explicitly selected Nil row must survive"

    v1 = [{"description": "Total", "amount": "10,00,000"}]
    rows = _normalize_si_rows({"si_ai_rows": json.dumps(v1)})
    assert len(rows) == 1 and int(rows[0].get("level", 1)) == 1, rows

    legacy = _normalize_si_rows({"sum_insured_md_fire": "1,00,000"})
    assert legacy, "legacy sum_insured_* keys must still produce a table"


@check("P4 blank SI amount prints Nil, policy's own wording is kept verbatim")
def _p4_nil():
    from backend.api.report import _si_amount_text
    assert _si_amount_text("") == "Nil"
    # The policy's own WORDING is kept verbatim - "N/A" and "Not Covered" are
    # statements, not figures, and do not mean the same thing as Nil.
    for verbatim in ("N/A", "Not Covered"):
        assert _si_amount_text(verbatim) == verbatim, verbatim
    # A FIGURE is a figure: zero is an amount and prints like every other
    # rendered amount (ONE money formatter, report_text.fmt_money).
    assert _si_amount_text("0") == "Rs. 0", _si_amount_text("0")
    assert _si_amount_text("1000000") == "Rs. 10,00,000", "Indian grouping"


@check("P4 position-keyed SI state is cleared on re-extraction")
def _p4_stale():
    src = io.open("backend/rag/repo_fill.py", encoding="utf-8").read()
    assert '_si_deleted_keys' in src and 'fields.pop("_si_deleted_keys"' in src, (
        "a position-keyed row deletion must not survive a re-extraction — it "
        "would hide a different row")


# ── P5 — co-insurance: role, and 100% reconciliation flagged not fixed ───────
@check("P5 co-insurance role is rendered and shares are validated")
def _p5():
    from backend.rag.repo_fill import _apply_policy_structure, _validate_policy
    fields, prov = {}, {}
    repo = {"by_field": {"policy_structure": [{"value": {
        "co_insurance": [
            {"sl_no": "1", "insurer": "Alpha", "share": "75%", "role": "leader"},
            {"sl_no": "2", "insurer": "Beta", "share": "20%", "role": "follower"},
        ]}, "source": "policy.pdf", "doc_type": "POLICY"}]},
        "doc_types": {"policy.pdf": "POLICY"}}
    _apply_policy_structure(repo, fields, prov)
    rows = json.loads(fields["co_insurance_rows"])
    assert "Leader" in rows[0]["insurer"] and "Follower" in rows[1]["insurer"], rows
    # 75 + 20 != 100 -> flagged, and the values are NOT silently corrected.
    assert "CO_INSURANCE_TOTAL" in fields.get("_policy_discrepancies", "")
    assert rows[0]["percent"] == "75%" and rows[1]["percent"] == "20%", (
        "shares must be reported as printed, never repaired")


# ── P6 — clause catalogue: safeguards against inventing a match ──────────────
@check("P6 clause catalogue matches exactly, suggests cautiously, never invents")
def _p6_cat():
    from backend.rag.clause_catalogue import load_catalogue, match_clause, classify_items
    cat = load_catalogue(force=True)
    assert cat, "catalogue file missing or unreadable"

    _, _, st = match_clause("50:50 Clause")
    assert st == "exact", st
    _, _, st = match_clause("Fifty Fifty Clause")          # alias
    assert st == "exact", st
    _, _, st = match_clause("Zzzz Qqqq Wwww")
    assert st == "unmatched", st
    # Similar wording with no corroborating code must NOT auto-match.
    _, _, st = match_clause("Escalation Clauses for the Works")
    assert st in ("candidate", "unmatched"), st

    matched, cands = classify_items([{"name": "72 Hours Clause"},
                                     {"name": "Some Bespoke Endorsement"}])
    assert len(matched) == 1 and len(cands) == 1, (matched, cands)
    assert cands[0]["match_status"] in ("candidate", "unmatched")


@check("P6 OCR line-wraps are folded back into one clause")
def _p6_cont():
    from backend.rag.repo_fill import _merge_continuations
    rows = _merge_continuations([
        {"name": "Warranty Concerning Storage of Materials at", "kind": "item"},
        {"name": "site on raised platforms above flood level", "kind": "continuation"},
        {"name": "72 Hours Clause", "kind": "item"},
    ])
    assert len(rows) == 2, [r["name"] for r in rows]
    assert rows[0]["name"].endswith("flood level"), rows[0]["name"]
    # Untagged rows fall back to sentence shape: a lower-case start is a wrap.
    rows = _merge_continuations([
        {"name": "Exclusion of Terrorism Damage and"},
        {"name": "any consequential loss arising therefrom"},
    ])
    assert len(rows) == 1, [r["name"] for r in rows]


@check("P6 one policy item lives in exactly one list")
def _p6_dupe():
    from backend.rag.repo_fill import _dedupe_across_lists
    ps = {"exclusions": [{"name": "Exclusion of Terrorism Damage"}],
          "clauses": [{"name": "Exclusion of Terrorism Damage"},
                      {"name": "72 Hours Clause"}]}
    notes = _dedupe_across_lists(ps)
    assert len(ps["exclusions"]) == 1
    assert [c["name"] for c in ps["clauses"]] == ["72 Hours Clause"], ps["clauses"]
    assert any("DUPLICATE_POLICY_ITEM" in n for n in notes), notes


@check("P6 an add-on's excess column is not turned into a policy excess entry")
def _p6_excess():
    from backend.rag.repo_fill import _apply_policy_structure
    fields, prov = {}, {}
    repo = {"by_field": {"policy_structure": [{"value": {
        "addon_covers": [{"name": "Debris Removal", "limit": "5,00,00,000",
                          "excess": "Policy Excess"}],
        "excess": [
            # Both carry a verdict: automatic inclusion fails closed, so a
            # fixture with no verdict would test nothing about the add-on leak.
            {"claim_type": "", "text": "Policy Excess",
             "applies_to_loss": True},                            # the stray cell
            {"claim_type": "For Storage and Erection Claims",
             "text": "5% of the claim amount subject to a minimum of Rs. 50,000",
             "applies_to_loss": True},
        ]}, "source": "policy.pdf", "doc_type": "POLICY"}]},
        "doc_types": {"policy.pdf": "POLICY"}}
    _apply_policy_structure(repo, fields, prov)
    exc = fields.get("policy_excess", "")
    assert "5% of the claim amount" in exc, exc
    assert exc.count("Policy Excess") == 0, f"add-on excess cell leaked in: {exc!r}"
    # Heading is bold and carries NO bullet; the value below it is the
    # bullet (item 31.5 — a heading is not a list item).
    assert "<b>For Storage and Erection Claims</b>" in exc, exc
    head = [ln for ln in exc.splitlines() if "<b>" in ln][0]
    assert not head.lstrip()[0] in "➤•◦", head
    # ONE canonical bullet (report_text.BULLET). The renderers used to convert
    # the arrow at render time while the Report Builder showed the arrow, so
    # the screen and the report disagreed about the same value.
    from backend.rag.report_text import BULLET
    assert f"{BULLET} 5% of the claim amount" in exc, exc
    assert "➤" not in exc, f"a non-canonical marker survived: {exc!r}"


@check("P6 policy list keys render markup so <b> is not printed literally")
def _p6_rich():
    from backend.api.report import _RICH_KEYS
    for k in ("policy_excess", "policy_clauses", "policy_warranties",
              "policy_conditions", "policy_exclusions", "policy_addon_covers"):
        assert k in _RICH_KEYS, k


# ── P7 / P1-4 — the report pipeline is no longer PDF-only ────────────────────
@check("P7 report extraction reads every uploaded file type")
def _p7():
    src = io.open("backend/rag/report_prefetch.py", encoding="utf-8").read()
    for pat in ("*.docx", "*.jpg", "*.png", "*.txt"):
        assert pat in src, f"_get_all_pages still ignores {pat}"
    assert "realpath" in src, (
        "Windows globs match .PDF too; dedupe on realpath, not normcase")


@check("P7 documents are classified once and the label is shared")
def _p7_classify():
    import inspect
    from backend.rag.doc_repo import _build_cache_bundle
    assert "doc_types" in inspect.signature(_build_cache_bundle).parameters, (
        "the bundle re-classified on truncated text and could disagree with "
        "build_repo's classification")


# ── P8 — FSR/ILA parity ──────────────────────────────────────────────────────
@check("P8 PDF and DOCX agree on Breach of Warranty and Photographs")
def _p8():
    src = io.open("backend/api/report.py", encoding="utf-8").read()
    assert src.count('_fsr_fields.get("fsr_breach_warranty"') >= 1, (
        "the PDF must honour fsr_breach_warranty like the DOCX does")
    assert "not _is_fsr and SEC_10" not in src, (
        "photographs must render for FSR too")
    assert "not _is_fsr_docx" not in src.split("_SEC10 not in _hidden_docx")[-1][:80]


@check("P8 a ready prefetch is reusable across sub-types")
def _p8_subtype():
    import glob
    src = "".join(io.open(f, encoding="utf-8").read()
                  for f in glob.glob("frontend/**/*.py", recursive=True))
    assert 'prefetch.get("sub_type") == sub' not in src, (
        "the sub-type equality check was the only unbounded stall in the flow")


# ── P9 — validation is computed AND surfaced; endorsements supersede loudly ──
@check("P9 discrepancies reach the surveyor")
def _p9_surfaced():
    # The frontend is a package now; the panel lives in the report workspace.
    import glob
    src = "".join(io.open(f, encoding="utf-8").read()
                  for f in glob.glob("frontend/**/*.py", recursive=True))
    assert "_policy_discrepancies" in src and "_amount_discrepancies" in src, (
        "both were written by repo_fill and read by nothing")


@check("P9 new validators flag, never repair")
def _p9_validators():
    from backend.rag.repo_fill import _validate_policy
    notes = _validate_policy(
        {"co_insurance": [{"insurer": "A", "share": "140%"},
                          {"insurer": "B", "share": "10%", "role": "leader"},
                          {"insurer": "C", "share": "10%", "role": "leader"}]},
        [{"description": "Plant", "amount": "1.00.000"}])
    joined = " ".join(notes)
    assert "IMPOSSIBLE_SHARE" in joined, notes
    assert "CO_INSURANCE_ROLE" in joined, notes
    assert "MALFORMED_AMOUNT" in joined, notes


@check("P9 endorsement is its own document type and supersedes the schedule")
def _p9_endorsement():
    from backend.rag.doc_repo import classify_document, repo_get, _DOC_FIELDS
    t = classify_document(
        "ENDORSEMENT NO. 1 to Policy No. OG-26-1113\n"
        "In consideration of the additional premium, it is hereby agreed and "
        "declared that the sum insured is revised.\n"
        "All other terms and conditions remain unaltered.", "endorsement_1.pdf")
    assert t == "ENDORSEMENT", t
    assert "ENDORSEMENT" in _DOC_FIELDS, "endorsements need a field menu"

    repo = {"by_field": {"policy_period": [
        {"value": "01-01-2025 to 31-12-2025", "source": "policy.pdf", "doc_type": "POLICY"},
        {"value": "01-01-2025 to 30-06-2026", "source": "endt.pdf", "doc_type": "ENDORSEMENT"},
    ]}}
    val, src = repo_get(repo, "policy_period")
    assert src == "endt.pdf", (val, src)
    # The superseded value is still retrievable — never silently destroyed.
    from backend.rag.doc_repo import repo_get_all
    assert len(repo_get_all(repo, "policy_period")) == 2


@check("P9 chat fast path declines questions its facts do not cover")
def _p9_fastpath():
    src = io.open("backend/rag/query_engine.py", encoding="utf-8").read()
    assert "_facts_cover_question" in src, (
        "the repo-first fast path answered from a truncated fact blob and "
        "returned score 1.0 without ever consulting retrieval")
    assert "_repo_facts_for_ctx" in src, (
        "declining the fast path must not drop the facts from retrieval context")


# ── P12 — clearing a workspace clears every layer ────────────────────────────
@check("P12 delete_session_index removes the collection folder, not just the listing")
def _p12_index():
    import inspect
    from backend.vectordb.qdrant_manager import delete_session_index
    src = inspect.getsource(delete_session_index)
    assert "rmtree" in src and "reset_client" in src, (
        "delete_collection leaves storage.sqlite on disk and the next ingest "
        "writes on top of the old points")


@check("P12 clear_workspace clears all six persistence layers")
def _p12_clear():
    import inspect
    from backend.api.upload import clear_workspace
    src = inspect.getsource(clear_workspace)
    for layer in ("delete_session_index", "_repo_path", "clear_overrides",
                  "clear_session", "rmtree"):
        assert layer in src, f"clear_workspace does not clear {layer}"


@check("P12 the current report points back at its immutable snapshot")
def _p12_rev():
    src = io.open("backend/api/report.py", encoding="utf-8").read()
    assert '"revision": revision' in src and '"snapshot"' in src, (
        "FSR.json/ILA.json is overwritten in place with no link to the "
        "timestamped snapshot it came from")



# ═════════════════════════════════════════════════════════════════════════════
# U-pass (2026-09-04) — the audit findings U-1 .. U-16
# ═════════════════════════════════════════════════════════════════════════════

@check("U-1 the frontend payload keeps the whole Sum Insured row")
def _u1():
    import glob
    src = "".join(io.open(f, encoding="utf-8").read()
                  for f in glob.glob("frontend/**/*.py", recursive=True))
    assert '"description": _row.get("description", "")' not in src, (
        "rebuilding a row as {description, amount} destroys sl_no / level / "
        "section / value_kind / source_file / applies_to_loss / relevance / "
        "selected — the hierarchy, the relevance filter and every Sum Insured "
        "dropdown pick die on every download")
    from views.report.payload import _si_rows_for_payload   # noqa: E402
    rows = [{"sl_no": "1", "description": "Plant", "amount": "1,00,00,000",
             "level": 1, "section": "MD", "value_kind": "main_si",
             "source_file": "p.pdf", "applies_to_loss": False,
             "relevance": "not involved", "selected": True}]
    out = json.loads(_si_rows_for_payload({"si_ai_rows": json.dumps(rows)}, set()))
    assert out[0] == rows[0], out


@check("U-2 the OCR cache is keyed by content, not by file path")
def _u2():
    import tempfile
    from backend.ocr import engine as EG
    with tempfile.TemporaryDirectory() as td:
        f = os.path.join(td, "doc.pdf")
        open(f, "wb").write(b"v1")
        k1 = EG._cache_path(f)
        open(f, "wb").write(b"v2-corrected")
        # Content identity now reads bytes even when size/mtime are unchanged.
        assert EG._cache_path(f) != k1, (
            "a corrected document re-uploaded under the same name would be "
            "served the old OCR for ever")


@check("U-3 a long document is read in page windows, never head-truncated")
def _u3():
    import os as _os
    from backend.rag.doc_repo import _doc_windows, _merge_flat, _merge_policy_structure
    pages = [("p.pdf", i, "X" * 1000) for i in range(1, 26)]

    # Overlap OFF: every page appears exactly once, nothing is head-truncated.
    _prev = _os.environ.get("REPO_WINDOW_OVERLAP_PAGES")
    _os.environ["REPO_WINDOW_OVERLAP_PAGES"] = "0"
    try:
        w = _doc_windows(pages, 5000)
        assert len(w) > 1 and sum(t.count("[p") for _, _, t in w) == 25, w
        assert w[0][0] == 1 and w[-1][1] == 25
        assert len(_doc_windows(pages[:2], 60000)) == 1, "a short doc is one call"

        # Overlap ON (the default): every page is still covered, and the tail
        # page of a window is repeated at the head of the next so a table or
        # clause spanning the break is seen whole by at least one window.
        _os.environ["REPO_WINDOW_OVERLAP_PAGES"] = "1"
        w2 = _doc_windows(pages, 5000)
        seen = set()
        for a, b, t in w2:
            seen |= {int(n) for n in __import__("re").findall(r"\[p(\d+)\]", t)}
        assert seen == set(range(1, 26)), sorted(seen)
        assert w2[0][0] == 1 and w2[-1][1] == 25
        for i in range(1, len(w2)):
            assert w2[i][0] <= w2[i - 1][1], "windows must overlap by a page"
        assert len(_doc_windows(pages[:2], 60000)) == 1, "a short doc is one call"
    finally:
        if _prev is None:
            _os.environ.pop("REPO_WINDOW_OVERLAP_PAGES", None)
        else:
            _os.environ["REPO_WINDOW_OVERLAP_PAGES"] = _prev
    d = {}
    _merge_flat(d, {"a": "1", "b": None})
    _merge_flat(d, {"a": "2", "b": "from a later page"})
    assert d == {"a": "1", "b": "from a later page"}, d
    ps = {}
    _merge_policy_structure(ps, {"clauses": [{"name": "A"}]})
    _merge_policy_structure(ps, {"clauses": [{"name": "A"}, {"name": "B"}]})
    assert [c["name"] for c in ps["clauses"]] == ["A", "B"], ps


@check("U-4 clearing a workspace clears the ref-keyed field cache too")
def _u4():
    import inspect
    from backend.api.upload import clear_workspace
    src = inspect.getsource(clear_workspace)
    assert "clear_cache" in src, (
        "the field cache is keyed by ref_no, so it survived a clear and "
        "re-injected stale values at prefetch priority 1b")
    assert src.index("_ref = _prefetch_ref_no") < src.index("rmtree(upload_dir)"), (
        "the ref must be read before the folder holding the prefetch is deleted")
    from backend.rag.field_cache import clear_cache
    assert clear_cache("") is False


@check("U-5 the OCR page cap is reported, not silent")
def _u5():
    src = io.open("backend/ocr/engine.py", encoding="utf-8").read()
    assert "page_count_total" in src and "truncated_pages" in src, (
        "pages past OCR_MAX_PDF_PAGES were dropped with nothing in the result "
        "to say so")


@check("U-7 one prompt is one call, however many fields share it")
def _u7():
    src = io.open("backend/rag/repo_narrative.py", encoding="utf-8").read()
    assert "_groups.setdefault(_p, []).append(_j)" in src, (
        "our_observations and observation_and_findings share a prompt builder "
        "and were generating the same section twice, at full bundle price")
    assert "results.append((g[0], g[3], g[2](raw)))" in src, (
        "each deduplicated job still post-processes the same raw response; a Fire post-processing failure is recorded per field")


@check("U-8 chat cites the passages the answer was written from")
def _u8():
    src = io.open("backend/rag/query_engine.py", encoding="utf-8").read()
    assert "similarity_top_k=5).retrieve(question)" not in src, (
        "sources came from a SECOND, independent search run after the answer")
    assert "sink=_used" in src and "_used = _kw_used" in src


@check("U-9 no non-document content is merged into a document answer")
def _u9():
    """External lookup is ALLOWED (a surveyor asking a statutory question
    should not hit a dead end) but must be completely isolated:

      * it may run only when the documents produced neither an answer nor a
        single source;
      * it may never edit, merge into or re-word a document answer;
      * it is never given the case documents or the extracted facts;
      * its answer is prefixed and its sources are tagged origin="external",
        so it can never be displayed as document evidence.

    Amended 2026-09-06: the guard used to assert the whole path was DELETED.
    That over-shot the invariant, which is isolation, not absence."""
    import inspect
    from backend.rag import query_engine as QE

    src = inspect.getsource(QE.query_documents)
    # It runs only on a genuine dead end.
    assert "_external_knowledge(question" in src, "external path missing"
    i = src.index("_external_knowledge(question")
    guard = src[max(0, i - 400):i]
    assert "NO_ANSWER in answer" in guard and "not sources" in guard, (
        "external lookup is not gated on the documents having failed")
    # It returns its own answer; it never assigns into the document answer.
    tail = src[i:]
    assert 'origin": "external"' in tail, "the external answer is not labelled"
    assert "answer = ext" not in src, (
        "an external answer is being merged into the document answer")

    fx = inspect.getsource(QE._external_knowledge)
    for leak in ("context", "_facts_ctx", "_repo_facts", "session_id"):
        assert leak not in fx, (
            f"external lookup is being handed case data ({leak})")
    assert "OUT_OF_SCOPE" in inspect.getsource(QE), (
        "the external prompt must refuse case-specific questions")
    assert "EXTERNAL_PREFIX" in fx and "origin" in fx

    # Behaviour: a router that answers still yields a labelled, external result.
    class _R:
        def complete(self, *a, **k):
            return "Generally, a surveyor report must state the cause of loss."
    QE._external_web_snippet = lambda q: ("", "")
    with __import__('unittest.mock', fromlist=['patch']).patch.dict(os.environ, {'CHAT_EXTERNAL_LOOKUP': 'true'}):
        out = QE._external_knowledge("what must a surveyor report contain", _R())
    assert out and out["answer"].startswith(QE.EXTERNAL_PREFIX)
    assert all(x.get("origin") == "external" for x in out["sources"])
    # OUT_OF_SCOPE and short answers are dropped, not shown.
    class _R2:
        def complete(self, *a, **k):
            return "OUT_OF_SCOPE"
    assert QE._external_knowledge("what is the sum insured", _R2()) is None


@check("U-11 new extraction candidates reach the review dropdown")
def _u11():
    import inspect
    from backend.api.overrides import get_clause_review
    src = inspect.getsource(get_clause_review)
    assert "if not cands:" not in src, (
        "seeding only when the stored list was empty meant a re-extraction's "
        "new candidates could never be offered")


@check("every in-project `from backend.X import name` (function-local ones included) resolves")
def _imports_resolve():
    # An incomplete revert once left the overrides router importing two report.py functions
    # that no longer existed: every Builder load / Fire save returned HTTP 500, silently.
    import ast, glob

    def defined(path):
        names, star = set(), False

        def visit(body):
            nonlocal star
            for n in body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(n.name)
                elif isinstance(n, ast.Assign):
                    names.update(x.id for t in n.targets for x in ast.walk(t) if isinstance(x, ast.Name))
                elif isinstance(n, (ast.AnnAssign, ast.AugAssign)) and isinstance(n.target, ast.Name):
                    names.add(n.target.id)
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    star = star or any(a.name == "*" for a in n.names)
                    names.update((a.asname or a.name).split(".")[0] for a in n.names)
                elif isinstance(n, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                    for part in (n.body, getattr(n, "orelse", []), getattr(n, "finalbody", []),
                                 *[h.body for h in getattr(n, "handlers", [])]):
                        visit(part)
        visit(ast.parse(io.open(path, encoding="utf-8-sig").read(), path).body)
        return names, star

    def module_file(mod):
        base = mod.replace(".", os.sep)
        return next((p for p in (base + ".py", os.path.join(base, "__init__.py")) if os.path.isfile(p)), None)

    bad, seen = [], {}
    for f in glob.glob("backend/**/*.py", recursive=True):
        for n in ast.walk(ast.parse(io.open(f, encoding="utf-8-sig").read(), f)):
            if not (isinstance(n, ast.ImportFrom) and n.level == 0 and (n.module or "").startswith("backend")):
                continue
            path = module_file(n.module)
            if path is None:
                bad.append("%s:%d %s" % (f, n.lineno, n.module))
                continue
            names, star = seen.setdefault(path, defined(path))
            bad += ["%s:%d %s.%s" % (f, n.lineno, n.module, a.name) for a in n.names
                    if not (star or a.name in names or module_file(n.module + "." + a.name))]
    assert not bad, "imports of names that do not exist: %s" % bad


@check("the Builder's saved state round-trips through the REAL overrides router (department + report type)")
def _overrides_roundtrip():
    # the frontend ALWAYS sends department + report_type (workspace.load_overrides / save_overrides)
    import asyncio, tempfile
    from unittest.mock import patch
    import backend.db.user_overrides_db as UO
    import backend.rag.ingestion as ING
    from backend.api import overrides as OV

    class _NoCase:                       # no case folder is read or created
        def __init__(self, *a, **k):
            pass

        def get_report_prefetch(self, *a, **k):
            return {}

        def _load_meta(self):
            return {}
    with tempfile.TemporaryDirectory() as tmp, patch.object(UO, "_DB_PATH", os.path.join(tmp, "chat.db")), \
            patch.object(ING, "IngestionPipeline", _NoCase):
        for dept, key in (("Fire", "fire_circumstances"), ("Engineering", "ila_occurrence")):
            sid = "zqx_overrides_" + dept.lower()
            req = OV.OverrideSaveRequest(department=dept, report_type="ILA", field_overrides={key: "My own text."},
                                         photos=[{"path": "p1.jpg"}], header_overrides={"regarding": "R"},
                                         hidden_sections=["SECTION X"])
            assert asyncio.run(OV.save_overrides_endpoint(sid, req))["ok"], dept
            got = asyncio.run(OV.get_overrides_endpoint(sid, department=dept, report_type="ILA"))["overrides"]
            assert got.get("field_overrides") == {key: "My own text."}, (dept, got.get("field_overrides"))
            assert got.get("photos") == [{"path": "p1.jpg"}] and got.get("header_overrides") == {"regarding": "R"} \
                and got.get("hidden_sections") == ["SECTION X"], (dept, got)


@check("U-12 a ready prefetch of the case's CURRENT documents is not re-run without an explicit force")
def _u12():
    # 2026-10-24: a ready state built from OTHER documents (one added / replaced / removed
    # since) is re-derived when the Builder opens -- mode 'open', which pays no narrative on
    # a case with a report; Re-Extract (force) is mode 'reextract'. Exercised, not grepped.
    src = io.open("backend/api/report.py", encoding="utf-8").read()
    assert "force: bool = False" in src
    from fastapi import BackgroundTasks
    from backend.api import report as R
    import backend.rag.ingestion as ING
    state = {"status": "ready", "fields": {"x": "1"}}
    ev = {"status": "current"}
    marked = []

    class _P:
        def __init__(self, *_a, **_k):
            pass

        def get_report_prefetch(self, *_a, **_k):
            return dict(state)

        def set_report_prefetch(self, payload, profile="Engineering"):
            marked.append((dict(payload), profile))
    saved = (ING.IngestionPipeline, R.evidence_state, R._profile_or_409)
    ING.IngestionPipeline = _P
    R.evidence_state = lambda *_a, **_k: dict(ev)
    R._profile_or_409 = lambda sid, d, r, s: ("Fire", "ILA", "Fire")
    try:
        bt = BackgroundTasks()
        out = R.refresh_prefetch("u12_case", bt, department="Fire", report_type="ILA", sub_type="Fire")
        assert out == {"status": "ready", "started": False} and not bt.tasks and not marked, (out, bt.tasks)
        ev["status"] = "changed"
        bt = BackgroundTasks()
        out = R.refresh_prefetch("u12_case", bt, department="Fire", report_type="ILA", sub_type="Fire")
        assert out.get("started") and bt.tasks and bt.tasks[0].args[-1] == "open", bt.tasks
        # a run that replaces a ready state marks it running BEFORE answering (a read in between
        # never returns the old data as the result); the previous fields stay readable
        assert marked == [({"status": "running", "fields": {"x": "1"}}, "Fire")], marked
        ev["status"] = "current"
        bt = BackgroundTasks()
        out = R.refresh_prefetch("u12_case", bt, department="Fire", report_type="ILA", sub_type="Fire",
                                 force=True)
        assert out.get("started") and bt.tasks[0].args[-1] == "reextract", bt.tasks
    finally:
        ING.IngestionPipeline, R.evidence_state, R._profile_or_409 = saved


@check("U-13 every LLM failure path registers, including Anthropic")
def _u13():
    import inspect
    from backend.llm.router import _claude_complete
    src = inspect.getsource(_claude_complete)
    assert src.count("record_llm_failure") >= 3, (
        "a degraded run reported clean and shipped blank narrative")


@check("U-15 replacing a document drops its prior vectors")
def _u15():
    src = io.open("backend/rag/ingestion.py", encoding="utf-8").read()
    assert "delete_file_points(collection," in src, (
        "a re-uploaded document produces new chunk ids, so the upsert cannot "
        "overwrite the old one — the superseded version kept answering chat")
    from backend.vectordb.qdrant_manager import delete_file_points
    assert delete_file_points("nope", []) == 0


@check("U-16 repo provenance carries a page range, not just a filename")
def _u16():
    from backend.rag.doc_repo import _merge_flat
    pages = {}
    d = {}
    _merge_flat(d, {"x": "1"}, pages, "1-4")
    _merge_flat(d, {"y": "2"}, pages, "5-9")
    assert pages == {"x": "1-4", "y": "5-9"}, pages
    src = io.open("backend/rag/doc_repo.py", encoding="utf-8").read()
    assert '"pages": _fp.get(k, "")' in src


@check("the frontend holds no second extraction or report-data path")
def _fe_no_backend_creep():
    import ast, glob
    banned = {"precompute_report_assets", "build_repo", "extract_pdf_text",
              "is_si_amount", "_apply_policy_structure", "_normalize_si_rows",
              "cached_complete", "get_router", "classify_document",
              "fill_exact_fields", "generate_narrative"}
    for f in glob.glob("frontend/**/*.py", recursive=True):
        tree = ast.parse(io.open(f, encoding="utf-8").read(), f)
        # Identifiers only — a docstring may NAME a backend function to explain
        # who owns the decision; calling one is the thing that must not happen.
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for n in ast.walk(tree):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                used |= {a.name.split(".")[0] for a in n.names}
                used |= {a.asname or a.name for a in n.names}
        hit = used & banned
        assert not hit, f"{f} reaches into backend logic: {sorted(hit)}"




# ═════════════════════════════════════════════════════════════════════════════
# V-pass (2026-09-05) — targeted document/page-aware extraction.
# One guard per branch the pass introduced.
# ═════════════════════════════════════════════════════════════════════════════

def _v_pages(fn, n, per, seed="policy schedule sum insured warranties clauses"):
    return [(fn, i, (seed + " ") * (per // (len(seed) + 1))) for i in range(1, n + 1)]


@check("V-1 extraction is given a DIGEST, not the full document bundle")
def _v1():
    from backend.rag import doc_repo as DR
    pages = (_v_pages("JIR.pdf", 6, 5000, "joint inspection date of survey")
             + _v_pages("Policy.pdf", 30, 6000))
    groups = DR._group_pages_by_file(pages)
    dts = {fn: DR.classify_document(" ".join(t for _, _, t in g), fn)
           for fn, g in groups.items()}
    bundle = DR._build_cache_bundle(groups, doc_types=dts)
    digest = DR._build_xref_digest(groups, doc_types=dts)
    assert digest and len(digest) < len(bundle) * 0.35, (
        f"digest {len(digest)} vs bundle {len(bundle)} — the extraction prefix "
        f"is supposed to be a fraction of the narrative bundle")
    for fn in groups:
        assert fn in digest, f"{fn} missing from the cross-reference digest"
    assert "cross-reference only" in digest.lower()


@check("V-2 every extraction call carries the text it must read")
def _v2():
    """A prompt may only point at the cached bundle when the cached prefix IS
    the bundle. In WINDOWED mode the prefix is the compact digest, so a bundle
    pointer would name text the model was never given, and the window text must
    be reproduced in the request.

    Amended 2026-09-06: the SINGLE-PASS route (small case, whole bundle is the
    prefix, every document one window) legitimately points at the bundle. The
    guard now checks the pointer lives ONLY inside that branch."""
    import inspect
    from backend.rag import doc_repo as DR
    src = inspect.getsource(DR.build_repo)
    i = src.index("def _prompt_for")
    body = src[i:src.index("_mt = ", i)]
    # The bundle pointer must sit inside the single-pass branch, and that branch
    # must come first (it returns before the windowed branch is reached).
    if "is in the cached context above" in body:
        assert "if _single_pass:" in body, (
            "a prompt points at bundle text with no single-pass guard")
        assert body.index("if _single_pass:") < body.index(
            "is in the cached context above"), (
            "the bundle pointer is outside the single-pass branch")
    assert "{wt}" in body, "the window text must be reproduced in the prompt"
    # And the prefix actually switches with the mode.
    assert "_prefix = (cache_bundle" in src and "else xref_flat" in src, (
        "the cached prefix no longer switches between bundle and digest")
    assert "cache_context=_prefix" in src, (
        "the extraction call is not reading the chosen prefix")

    ps = inspect.getsource(DR.extract_policy_structure)
    win_branch = ps[ps.index("if window and window[2]:"):ps.index("    else:")]
    assert "{_wtext}" in win_branch


@check("V-3 the constant field menu lives in the cached prefix, not each prompt")
def _v3():
    import inspect
    from backend.rag import doc_repo as DR
    menu = DR._field_menu_block()
    q = DR._build_doc_question("POLICY", "x.pdf")
    assert len(menu) > 4000, "the menu is the big constant; it must be the block"
    assert len(q) < 2000, f"per-call question is {len(q)} chars — menu leaked back in"
    assert '"insured": null' not in q and "null,  //" not in q, (
        "the field menu is back inside the per-call prompt")
    assert "xref_flat" in inspect.getsource(DR.build_repo)


@check("V-4 page windows overlap, cover every page, and stay disable-able")
def _v4():
    import os as _os
    import re as _re
    from backend.rag.doc_repo import _doc_windows
    pages = [("p.pdf", i, "Y" * 1000) for i in range(1, 31)]
    prev = _os.environ.get("REPO_WINDOW_OVERLAP_PAGES")
    try:
        _os.environ["REPO_WINDOW_OVERLAP_PAGES"] = "1"
        w = _doc_windows(pages, 5000)
        seen = set()
        for a, b, t in w:
            seen |= {int(x) for x in _re.findall(r"\[p(\d+)\]", t)}
        assert seen == set(range(1, 31)), sorted(seen)
        assert all(w[i][0] <= w[i - 1][1] for i in range(1, len(w))), w
        _os.environ["REPO_WINDOW_OVERLAP_PAGES"] = "0"
        w0 = _doc_windows(pages, 5000)
        assert sum(t.count("[p") for _, _, t in w0) == 30
    finally:
        if prev is None:
            _os.environ.pop("REPO_WINDOW_OVERLAP_PAGES", None)
        else:
            _os.environ["REPO_WINDOW_OVERLAP_PAGES"] = prev


@check("V-5 U-10 POLICY PARTICULARS is in the schema and in completeness")
def _v5():
    from backend.rag.report_schema import (get_schema, get_sections,
                                           POLICY_PARTICULAR_KEYS)
    from backend.api.report import _compute_completeness
    for rt in ("ILA", "FSR"):
        sc = get_schema("Engineering", rt, "Solar")
        secs = get_sections(sc)
        assert "2. POLICY PARTICULARS" in secs, (
            f"{rt}: the report's biggest section is still in no schema")
        keys = {f.key for f in sc}
        for k in ("policy_clauses", "policy_warranties", "policy_conditions",
                  "policy_exclusions", "policy_addon_covers", "co_insurance_rows"):
            assert k in keys, f"{rt}: {k} invisible to the field cache/completeness"
        # optional on purpose: a policy with no warranties is not incomplete
        req = {f.key for f in sc if f.required}
        assert not (req & {"policy_warranties", "policy_conditions"}), (
            "an absent policy category must not be scored as a deficiency")
    sc = get_schema("Engineering", "ILA", "Solar")
    q = _compute_completeness({"si_ai_rows": '[{"description":"P","amount":"1,00,000"}]'}, sc)
    assert "sum_insured_table" not in q["missing"], (
        "the Sum Insured lives in si_ai_rows — completeness reported it missing "
        "on every report ever scored")
    assert "sum_insured" in q["policy_particulars"]["present"]
    assert "clauses" in q["policy_particulars"]["absent"]
    assert set(dict(POLICY_PARTICULAR_KEYS)) >= {
        "sum_insured", "excess", "clauses", "warranties", "conditions",
        "exclusions", "addon_covers", "co_insurance"}


@check("V-6 provider telemetry is recorded and resettable")
def _v6():
    from backend.llm import router as RT
    RT.reset_llm_stats()
    RT.record_llm_call("deep", "gpt-x", 1000, 900, 40, 12, 0.02, 3.0, retries=1,
                       truncated=True)
    st = RT.get_llm_stats()
    t = st["total"]
    assert t["calls"] == 1 and t["tokens_cached"] == 900 and t["retries"] == 1
    assert t["truncations"] == 1 and st["by_task"]["deep"]["tokens_in"] == 1000
    assert st["by_model"]["gpt-x"]["cost_usd"] == 0.02
    RT.reset_llm_stats()
    assert RT.get_llm_stats()["total"]["calls"] == 0
    import inspect
    assert "record_llm_call" in inspect.getsource(RT._openai_complete)


@check("V-7 the BM25 corpus cache is invalidated on re-ingest and on clear")
def _v7():
    import inspect
    from backend.rag.hybrid_retrieval import (invalidate_lexical_cache,
                                              _LEXICAL_CACHE)
    _LEXICAL_CACHE["x"] = {"ts": 0, "items": [("a", {})]}
    invalidate_lexical_cache("x")
    assert "x" not in _LEXICAL_CACHE
    from backend.rag.ingestion import IngestionPipeline
    from backend.api.upload import clear_workspace
    # `ingest_files` is now a thin case_scope wrapper (the C-pass gave
    # ingestion's own provider spend a case to be billed to); the work — and
    # this invalidation — lives in `_ingest_files_inner`.
    assert "invalidate_lexical_cache" in inspect.getsource(
        IngestionPipeline._ingest_files_inner), (
        "a re-uploaded document would be answered from the superseded chunks "
        "for HYBRID_CACHE_TTL_SEC")
    assert "invalidate_lexical_cache" in inspect.getsource(clear_workspace)


@check("V-8 stale-vector delete matches both Qdrant payload shapes")
def _v8():
    import inspect
    from backend.vectordb.qdrant_manager import delete_file_points
    src = inspect.getsource(delete_file_points)
    assert '"file_name"' in src and '"metadata.file_name"' in src, (
        "cloud mode stores metadata flat, llama_index nests it — matching one "
        "makes the delete a silent no-op in the other mode")
    assert "should=" in src, "the two conditions must be OR, not AND"
    assert delete_file_points("nope", []) == 0


@check("V-9 a truncated extraction answer keeps the fields that arrived")
def _v9():
    from backend.rag.doc_repo import _parse_json_lenient
    good = '{"policy_no": "OG-1", "insured": "M/s X", "date_of_loss": "24/07/2026"'
    out = _parse_json_lenient(good + ', "sum_insu')
    assert out and out.get("policy_no") == "OG-1" and out.get("insured") == "M/s X", out
    assert _parse_json_lenient("not json at all") is None


@check("V-10 a long policy's structure pass is windowed and de-duplicated")
def _v10():
    from backend.rag import doc_repo as DR
    seen = []

    class R:
        def cached_complete(self, prompt, cache_context="", **kw):
            seen.append(prompt)
            return json.dumps({"clauses": [{"name": "Escalation Clause"},
                                           {"name": "50:50 Clause"}]})

    wins = DR._doc_windows(_v_pages("Policy.pdf", 40, 6000), 60000)
    assert len(wins) > 1, "fixture must need more than one window"
    out = DR.extract_policy_structure_all("Policy.pdf", "DIGEST", R(),
                                          loss_context="boiler", windows=wins)
    assert len(seen) == len(wins), f"{len(seen)} calls for {len(wins)} windows"
    names = [c["name"] for c in out["clauses"]]
    assert names == ["Escalation Clause", "50:50 Clause"], names
    for p, w in zip(seen, wins):
        assert w[2][:200] in p, "a window's own text never reached its call"


@check("V-11 a page-less document (DOCX/TXT) is still split, losslessly")
def _v11():
    from backend.rag.doc_repo import _doc_windows, _split_oversized
    para = "This is a policy wording paragraph about warranties. " * 40
    txt = "\n\n".join(para for _ in range(600))
    assert len(txt) > 60000
    parts = _split_oversized(txt, 60000)
    assert len(parts) > 1, "an oversized single page must be split"
    assert "".join(parts) == txt, "splitting must not lose or alter a character"
    assert all(len(p) <= 60000 for p in parts), [len(p) for p in parts]
    # a DOCX arrives as ONE page: without this it went to the model whole
    w = _doc_windows([("policy.docx", 1, txt)], 60000)
    assert len(w) > 1, "a page-less document had no boundary to split on"
    assert max(len(t) for _, _, t in w) <= 62000, max(len(t) for _, _, t in w)




# =============================================================================
# W-PASS — production hardening (2026-09-06, item 38)
#
# Case AI Orchestrator, engineering domain knowledge, adaptive small/large
# routing, decompose-instead-of-retry, bounded concurrency, relevance
# re-judgement, and the truncation mechanisms removed from the legacy path.
#
# Every one of these runs locally with stubs. No provider is contacted.
# =============================================================================

class _StubRouter:
    """A router that never touches a network. Records what it was asked."""

    def __init__(self, reply="{}", fail_on=None, concurrency_probe=None):
        self.reply = reply
        self.fail_on = fail_on or (lambda prompt: False)
        self.calls = []
        self._probe = concurrency_probe
        import threading
        self._lock = threading.Lock()

    def cached_complete(self, prompt, cache_context="", task="deep",
                        max_tokens=2048, system=""):
        import threading, time
        if self._probe is not None:
            with self._lock:
                self._probe["now"] += 1
                self._probe["peak"] = max(self._probe["peak"], self._probe["now"])
            time.sleep(0.02)
        with self._lock:
            self.calls.append({"prompt": prompt, "prefix": cache_context,
                               "max_tokens": max_tokens})
        try:
            if self.fail_on(prompt):
                return ""
            return self.reply(prompt) if callable(self.reply) else self.reply
        finally:
            if self._probe is not None:
                with self._lock:
                    self._probe["now"] -= 1

    def complete(self, prompt, task="deep", max_tokens=2048, system=""):
        return self.cached_complete(prompt, "", task, max_tokens, system)


def _w_pages(fn, n, per, seed="policy schedule sum insured warranties clauses"):
    return [(fn, i, (seed + " ") * max(1, per // (len(seed) + 1)))
            for i in range(1, n + 1)]


@check("W-1 engineering domain knowledge can never become case evidence")
def _w1():
    from backend.rag import engineering_domain as ED
    assert ED.profiles() and ED.ontology()
    # Every profile names checks that actually exist in domain_notes.
    import inspect
    body = inspect.getsource(ED.domain_notes)
    for pid, prof in ED.profiles().items():
        for c in prof.get("checks") or []:
            assert f'"{c}"' in body, f"{pid} declares an unimplemented check {c}"
    # Vocabulary always ships with its disclaimer and asserts nothing.
    for pid in ED.list_profiles():
        h = ED.extraction_hints(pid)
        if h:
            assert "never report a cover" in h.lower(), pid
            assert "reference only" in h.lower(), pid
    # A case that says nothing produces no notes at all.
    assert ED.domain_notes("ERECTION", {}) == []
    assert ED.domain_notes("BOILER", {}) != []      # standing warranty question
    # Every note is a question, never a finding, and prefixed as a check.
    notes = ED.domain_notes("MACHINERY_BREAKDOWN",
                            {"item_description": "drive belts and cutter blades",
                             "cause_of_loss": "mechanical breakdown"})
    assert notes and all(n.startswith("DOMAIN_CHECK") for n in notes)
    assert all(("confirm" in n.lower() or "check" in n.lower()
                or "verify" in n.lower()) for n in notes), notes
    # No tariff figures were imported: the source is de-tariffed.
    import io as _io, json as _json
    raw = _io.open("backend/data/engineering_profiles.json", encoding="utf-8").read()
    for banned in ("per mille", "0.25% p.a", "premium rate", "discount on extension"):
        assert banned.lower() not in raw.lower(), banned
    _json.loads(raw)


@check("W-2 a detected engineering class never overrides the chosen sub-type")
def _w2():
    from backend.rag import engineering_domain as ED
    # Wind wording on a case the surveyor set to Solar keeps the Solar format.
    assert ED.detect_profile("wind turbine nacelle rotor blade",
                             sub_type="Solar") == "SOLAR"
    assert ED.detect_profile("solar pv module photovoltaic",
                             sub_type="WTG") == "WTG"
    # With nothing chosen and nothing detected it degrades, it does not guess.
    assert ED.detect_profile("", "", "") == "GENERAL_ENGINEERING"
    # The finer class is still available as vocabulary.
    rel = ED.related_profiles("machinery breakdown of the inverter",
                              sub_type="Solar")
    assert "SOLAR" in rel and "MACHINERY_BREAKDOWN" in rel, rel


@check("W-3 the orchestrator sizes windows from the real context budget")
def _w3():
    from backend.rag import case_orchestrator as CO
    import os
    ceiling = int(os.getenv("REPO_BUNDLE_DOC_MAX_CHARS", "60000"))
    assert CO.window_chars(0) == ceiling, "the configured ceiling must stand"
    # A prefix that eats the budget shrinks the window instead of overflowing.
    big = CO.context_budget_chars()
    assert CO.window_chars(big) < ceiling
    assert CO.window_chars(big) >= 8000, "a window may never collapse to nothing"
    assert CO.estimate_tokens("x" * 4000) == 1000


@check("W-4 single-pass is chosen on cost but is ILLEGAL when a doc needs windows")
def _w4():
    from backend.rag import case_orchestrator as CO
    small = (_w_pages("intimation.pdf", 1, 6000, "claim intimation policy no")
             + _w_pages("jir.pdf", 2, 8000, "joint inspection date of survey")
             + _w_pages("policy.pdf", 3, 9000))
    p = CO.build_plan(small, sub_type="Solar")
    assert p.workload == CO.SMALL
    assert all(d.windows == 1 for d in p.documents)
    assert p.extraction_context in ("bundle", "digest")
    assert p.context_reason, "the route must explain itself"

    # A document longer than one window forces windowing whatever it costs.
    heavy = _w_pages("policy.pdf", 90, 8000)
    ph = CO.build_plan(heavy, doc_types={"policy.pdf": "POLICY"},
                       sub_type="Erection")
    assert ph.total_windows > 1
    assert ph.extraction_context == "digest", ph.context_reason
    assert "must be windowed" in ph.context_reason
    # A policy costs two calls per window (flat + structure).
    assert ph.est_extraction_calls == ph.total_windows * 2
    # Everything reported is labelled an estimate.
    assert "ESTIMATED" in ph.as_dict()["_measurement"]


@check("W-5 splitting a window is lossless and terminates")
def _w5():
    from backend.rag import doc_repo as DR
    text = "\n\n".join(f"[p{i}]\nrow {i} " + "x" * 900 for i in range(1, 9))
    parts = DR._split_window((1, 8, text), 60000)
    assert len(parts) == 2
    assert "".join(p[2] for p in parts).replace("\n\n", "") == \
        text.replace("\n\n", ""), "splitting a window lost characters"
    # A single indivisible page still splits, and a tiny window does not.
    one = "[p1]\n" + "y" * 40000
    parts2 = DR._split_window((1, 1, one), 60000)
    assert len(parts2) >= 2 and "".join(p[2] for p in parts2) == one
    assert DR._split_window((1, 1, "short"), 60000) == [(1, 1, "short")]


@check("W-6 an empty answer is DECOMPOSED, not re-sent as the same giant request")
def _w6():
    """The forbidden loop is call -> truncated -> same giant request -> truncated.
    A window that comes back empty is split and the halves are extracted."""
    from backend.rag import doc_repo as DR
    pages = _w_pages("evidence.pdf", 8, 9000, "date of loss 01-01-2026 invoice no")
    seen = {"full": 0, "half": 0}

    def _reply(prompt):
        # The full window is recognisable by carrying every page marker.
        markers = sum(1 for i in range(1, 9) if f"[p{i}]" in prompt)
        if markers >= 8:
            seen["full"] += 1
            return ""                      # simulate a truncated JSON answer
        seen["half"] += 1
        return '{"date_of_loss": "01-01-2026"}'

    r = _StubRouter(reply=_reply)
    repo = DR.build_repo(pages, r, session_id="", persist=False,
                         incremental=False)
    got = (repo["documents"]["evidence.pdf"]["fields"] or {})
    assert got.get("date_of_loss") == "01-01-2026", (
        "decomposition did not recover the fields the full window lost")
    assert seen["half"] >= 2, "the window was never split"
    # The same giant request is not hammered: at most the one larger-budget
    # fallback, and only after decomposition has already been tried.
    assert seen["full"] <= 2, f"the full window was re-sent {seen['full']} times"


@check("W-7 model calls are bounded process-wide, across documents AND windows")
def _w7():
    import os
    from backend.rag import doc_repo as DR
    probe = {"now": 0, "peak": 0}
    r = _StubRouter(reply='{"policy_no": "P/1"}', concurrency_probe=probe)
    # Several documents, each needing several windows: without one global gate
    # the two levels multiply.
    pages = []
    for d in range(1, 5):
        pages += _w_pages(f"doc{d}.pdf", 6, 30000, "sum insured policy schedule")
    old = os.environ.get("REPO_BUNDLE_DOC_MAX_CHARS")
    os.environ["REPO_BUNDLE_DOC_MAX_CHARS"] = "40000"
    try:
        DR.build_repo(pages, r, session_id="", persist=False, incremental=False)
    finally:
        if old is None:
            os.environ.pop("REPO_BUNDLE_DOC_MAX_CHARS", None)
        else:
            os.environ["REPO_BUNDLE_DOC_MAX_CHARS"] = old
    assert probe["peak"] <= DR._max_concurrent(), (
        f"peak concurrency {probe['peak']} exceeded the bound "
        f"{DR._max_concurrent()}")
    assert probe["peak"] > 1, "nothing ran in parallel at all"


@check("W-8 relevance re-judgement changes the flag and NOTHING else")
def _w8():
    import copy, json
    from backend.rag import doc_repo as DR
    ps = {"sum_insured_rows": [
              {"sl_no": "1", "description": "Plant and Machinery",
               "amount": "3,16,81,15,444.00", "level": 1, "section": "SECTION I",
               "value_kind": "main_si", "applies_to_loss": True},
              {"sl_no": "2", "description": "Stock at Godown",
               "amount": "1,06,70,08,690.00", "level": 1, "section": "SECTION I",
               "value_kind": "main_si", "applies_to_loss": True}],
          "excess": [{"claim_type": "Policy Excess", "text": "5% of claim amount"}]}
    before = copy.deepcopy(ps)

    def _reply(prompt):
        assert "REPORTED LOSS" in prompt
        # The re-judge must NOT be handed the policy text, only the rows.
        assert "3,16,81,15,444.00" not in prompt, (
            "the re-judge is re-sending amounts it does not need")
        return json.dumps({"rows": [
            {"id": "sum_insured_rows:0", "applies_to_loss": True,
             "relevance": "damaged boiler is plant and machinery"},
            {"id": "sum_insured_rows:1", "applies_to_loss": False,
             "relevance": "no stock was damaged"},
            {"id": "excess:0", "applies_to_loss": True, "relevance": "operative"}]})

    r = _StubRouter(reply=_reply)
    assert DR.rejudge_policy_relevance(ps, "Cause: boiler tube failure", r)
    assert len(r.calls) == 1, "the re-judge must be ONE small call"
    rows = ps["sum_insured_rows"]
    assert rows[1]["applies_to_loss"] is False
    assert rows[0]["relevance"].startswith("damaged boiler")
    # Everything that is not the flag/reason is byte-identical.
    for i, row in enumerate(rows):
        for k in ("sl_no", "description", "amount", "level", "section",
                  "value_kind"):
            assert row[k] == before["sum_insured_rows"][i][k], k
    assert ps["excess"][0]["text"] == "5% of claim amount"

    # A failed re-judge keeps the flags that were there. Fail-open, never blank.
    ps2 = copy.deepcopy(before)
    assert not DR.rejudge_policy_relevance(ps2, "ctx", _StubRouter(reply=""))
    assert ps2 == before


@check("W-9 report values are no longer cut at 600 characters")
def _w9():
    from backend.rag import report_prefetch as RP
    long_v = "Item A - 100 nos; " * 120                      # ~2,100 chars
    assert len(RP._clean(long_v, "affected_item_name")) > 1500, (
        "the affected-items line is still being truncated")
    assert len(RP._clean(long_v, "documents_collected")) > 1500
    assert len(RP._clean(long_v, "policy_excess")) > 1500
    # A short scalar keeps its guard against a runaway regex match.
    assert len(RP._clean(long_v, "policy_no")) == RP._SHORT_VALUE_CAP
    assert "affected_items_specification" in RP._LONG_VALUE_KEYS


@check("W-10 the legacy policy-list extractors do not ellipsis-truncate")
def _w10():
    import io as _io
    src = _io.open("backend/rag/report_prefetch.py", encoding="utf-8").read()
    for banned in ('body[:597]', 'content[:1197]', 'final[:50]'):
        assert banned not in src, f"{banned} still truncates report data"
    assert "max_items: int = 30" not in src, "the 30-item list cap is back"


@check("W-11 pages a run did not read are reported, not swallowed")
def _w11():
    import inspect
    from backend.rag import report_prefetch as RP
    src = inspect.getsource(RP._get_all_pages)
    assert "truncated_pages" in src and "PAGES_NOT_READ" in src, (
        "the OCR page cap is only logged, so the loss is invisible")
    assert "_COVERAGE_NOTES[session_id]" in src
    # And the note reaches the fields the UI reads.
    body = inspect.getsource(RP._precompute_report_assets)
    assert '_coverage_notes' in body
    import io as _io
    ui = _io.open("frontend/views/report/__init__.py", encoding="utf-8").read()
    assert '"_coverage_notes"' in ui, "the surveyor is never shown the note"


@check("W-12 sub-type auto-detection carries no case-specific hardcoding")
def _w12():
    from backend.rag.report_schema import AUTO_DETECT_PATTERNS, detect_sub_type
    joined = " ".join(AUTO_DETECT_PATTERNS.values())
    import re as _re
    assert not _re.search(r"\d{2,4}\s*\\?s\*?mw", joined, _re.I), (
        "a capacity figure is acting as a technology signal")
    assert detect_sub_type("wind turbine generator wtg") == "WTG"
    assert detect_sub_type("solar pv module photovoltaic") == "Solar"
    assert detect_sub_type("nothing relevant here") == "Solar"   # documented default


@check("W-13 domain vocabulary widens retrieval only, it never answers")
def _w13():
    from backend.rag.engineering_domain import expand_query_terms
    from backend.rag.query_engine import _get_related_terms
    t = expand_query_terms("what is the deductible")
    assert any("excess" in x for x in t), t
    assert len(t) <= 8
    # The retrieval hook returns terms, never prose.
    r = _get_related_terms("what is the deductible under this policy")
    assert isinstance(r, list) and all(len(x) < 60 for x in r)
    # A question with no domain term expands to nothing.
    assert expand_query_terms("hello there") == []


@check("W-14 the plan and profile endpoints are read-only")
def _w14():
    import inspect
    from backend.api import health as H
    for fn in (H.case_plan, H.engineering_profiles):
        src = inspect.getsource(fn)
        for banned in ("cached_complete", "complete(", "build_repo",
                       "precompute_report_assets", "generate_narrative"):
            assert banned not in src, f"{fn.__name__} can spend money ({banned})"
    from backend.main import app
    paths = {r.path for r in app.routes}
    assert "/api/case/plan/{session_id}" in paths
    assert "/api/engineering/profiles" in paths



# ═════════════════════════════════════════════════════════════════════════════
# X-pass (2026-09-06) — final production hardening.
# ═════════════════════════════════════════════════════════════════════════════


@check("X-1 a truncated answer is never accepted as a complete one")
def _x1():
    from backend.rag.doc_repo import _parse_json_checked
    whole, ok = _parse_json_checked('{"a": "one", "b": "two"}')
    assert ok and whole == {"a": "one", "b": "two"}
    part, ok = _parse_json_checked('{"a": "one", "b": "tw')
    assert part == {"a": "one"}, part
    assert ok is False, "a SALVAGED object was reported as complete"
    none, ok = _parse_json_checked("no json here")
    assert none is None and ok is False


@check("X-2 the provider reports truncation to the caller")
def _x2():
    import inspect
    from backend.llm import router as R
    assert hasattr(R, "last_call_truncated")
    src = inspect.getsource(R._openai_complete)
    assert "_set_truncated(bool(truncated))" in src, (
        "a truncated-but-non-empty answer is returned without the flag")
    assert "truncated=bool(truncated)" in src, (
        "telemetry still ignores a truncation that produced partial text")
    assert "_set_truncated(bool(truncated))" in src
    csrc = inspect.getsource(R._claude_complete)
    assert 'stop_reason' in csrc and "_set_truncated" in csrc, (
        "the Anthropic path does not report truncation")


@check("X-3 a truncated window is DECOMPOSED, not stored as the whole document")
def _x3():
    import backend.rag.doc_repo as DR
    pages = _w_pages("policy.pdf", 8, 30000, "sum insured policy schedule")
    seen = {"full": 0, "half": 0}

    from backend.llm.router import _set_truncated

    class _TruncRouter(_StubRouter):
        def cached_complete(self, prompt, cache_context="", **kw):
            markers = sum(1 for i in range(1, 9) if f"[p{i}]" in prompt)
            if markers >= 8:
                seen["full"] += 1
                # PARSES, and would have been stored as this document's
                # complete field set — but the model was cut off mid-object.
                _set_truncated(True)
                return '{"policy_no": "P/1", "insured": "Acme'
            seen["half"] += 1
            _set_truncated(False)
            return '{"policy_no": "P/1", "date_of_loss": "01-01-2026"}'

    r = _TruncRouter(reply="")
    old = os.environ.get("REPO_BUNDLE_DOC_MAX_CHARS")
    os.environ["REPO_BUNDLE_DOC_MAX_CHARS"] = "300000"     # one window
    try:
        repo = DR.build_repo(pages, r, session_id="", persist=False,
                             incremental=False)
    finally:
        if old is None:
            os.environ.pop("REPO_BUNDLE_DOC_MAX_CHARS", None)
        else:
            os.environ["REPO_BUNDLE_DOC_MAX_CHARS"] = old
    got = repo["documents"]["policy.pdf"]["fields"] or {}
    assert seen["half"] >= 2, "a truncated answer was accepted without splitting"
    assert got.get("date_of_loss") == "01-01-2026", (
        "the fields the truncated answer never reached were not recovered")


@check("X-4 Sum Insured keeps the schedule's Section -> subsection -> item shape")
def _x4():
    from backend.rag.repo_fill import _build_si_rows
    from backend.api.report import _si_monetary_only
    ps = {"sum_insured_rows": [
        {"description": "SECTION I - MATERIAL DAMAGE", "amount": "", "level": 0,
         "value_kind": "section"},
        {"description": "Block A", "amount": "", "level": 0,
         "value_kind": "section"},
        {"description": "Plant and Machinery", "amount": "3,16,81,15,444.00",
         "level": 1},
    ]}
    rows, _n, _c = _build_si_rows(ps)
    d = [r["description"] for r in rows]
    assert "SECTION I - MATERIAL DAMAGE" in d, (
        "a section heading followed by a SUBSECTION heading was dropped")
    assert "Block A" in d
    assert [r for r in rows if r["level"] == 0], "level 0 was promoted to 1"
    d2 = [r["description"] for r in _si_monetary_only(rows)]
    assert "SECTION I - MATERIAL DAMAGE" in d2 and "Block A" in d2, (
        "the renderer flattened the hierarchy the builder preserved")


@check("X-5 a relevant Nil row prints; an unjudged one stays a candidate")
def _x5():
    from backend.rag.repo_fill import _build_si_rows
    from backend.api.report import _si_monetary_only
    ps = {"sum_insured_rows": [
        {"description": "Plant", "amount": "5,00,00,000", "level": 1,
         "applies_to_loss": True},
        {"description": "Debris Removal", "amount": "Nil", "level": 1,
         "applies_to_loss": True, "relevance": "debris cleared"},
        {"description": "Add On Covers", "amount": "", "level": 1},
    ]}
    rows, _n, cands = _build_si_rows(ps)
    d = [r["description"] for r in rows]
    assert "Debris Removal" in d, "a RELEVANT Nil row was withheld"
    assert "Add On Covers" not in d, "an unjudged figure-less caption printed"
    assert any(c["name"] == "Add On Covers" for c in cands)
    assert "Debris Removal" in [r["description"] for r in _si_monetary_only(rows)]


@check("X-6 relevant add-on limits are in the SI table; the section lists names")
def _x6():
    from backend.rag.repo_fill import _build_si_rows, _apply_policy_structure
    ps = {"sum_insured_rows": [{"description": "Plant", "amount": "5,00,00,000",
                                "level": 1}],
          "addon_covers": [
              {"name": "Professional Fees Cover", "limit": "50,00,000",
               "applies_to_loss": True, "kind": "item"},
              {"name": "Escalation", "limit": "COVERED UPTO INR 5 CR AOA;AOY",
               "applies_to_loss": True, "kind": "item"},
          ]}
    rows, _n, _c = _build_si_rows(ps)
    d = [r["description"] for r in rows]
    assert "Professional Fees Cover" in d, "a relevant add-on limit is missing"
    assert "Escalation" not in d, "a non-monetary limit entered the SI table"
    fields, prov = {}, {}
    repo = {"documents": {"policy.pdf": {"doc_type": "POLICY",
                                         "fields": {"policy_structure": ps}}},
            "doc_types": {"policy.pdf": "POLICY"},
            "by_field": {"policy_structure": [{"value": ps, "source": "policy.pdf",
                                               "doc_type": "POLICY"}]}}
    _apply_policy_structure(repo, fields, prov)
    covers = fields.get("policy_addon_covers", "")
    assert "Professional Fees Cover" in covers
    assert "Limit:" not in covers, "the add-on section is not names-only"
    assert "ADDON_LIMIT_NOT_TABULATED" in (fields.get("_policy_discrepancies") or ""), \
        "a limit that could not be tabulated was not reported"


@check("X-7 insured-level memory cannot carry case data between cases")
def _x7():
    from backend.rag.field_memory import is_rememberable
    for stable in ("insured", "insured_address", "nature_of_business"):
        assert is_rememberable(stable), stable
    for case_specific in ("si_ai_rows", "policy_clauses", "type_of_policy",
                          "sum_insured", "co_insurance_rows", "date_of_loss",
                          "solar_project_location", "erection_project_name",
                          "fsr_adequacy", "policy_no", "_clause_candidates",
                          "documents_collected", "cause_of_loss"):
        assert not is_rememberable(case_specific), (
            f"{case_specific} would leak from one case to another")


@check("X-8 unchanged content is not re-embedded")
def _x8():
    import tempfile
    from backend.rag import embedding_factory as EF
    old = os.environ.get("STORAGE_DIR")
    os.environ["STORAGE_DIR"] = tempfile.mkdtemp()
    EF._emb_cache_conn = None
    try:
        e = EF._OpenAIEmbedding.__new__(EF._OpenAIEmbedding)
        e.model_name, e._dim, e._supports_dimensions = "m-test", 4, True
        n = {"texts": 0}

        def fake(texts):
            n["texts"] += len(texts)
            return [[float(len(t))] * 4 for t in texts]
        e._call = fake
        t = ["clause one", "clause two"]
        v1 = e.get_text_embedding_batch(t)
        assert n["texts"] == 2
        v2 = e.get_text_embedding_batch(t)
        assert n["texts"] == 2, "unchanged content was re-embedded"
        assert v1 == v2
        e.get_text_embedding_batch(["clause one", "CHANGED"])
        assert n["texts"] == 3, "the whole batch was re-embedded for one change"
        e._dim = 8                      # a different vector => a different key
        e.get_text_embedding_batch(t)
        assert n["texts"] == 5, "vectors were reused across a dimension change"
    finally:
        EF._emb_cache_conn = None
        if old is None:
            os.environ.pop("STORAGE_DIR", None)
        else:
            os.environ["STORAGE_DIR"] = old


@check("X-9 one provider-level governor bounds every LLM path")
def _x9():
    import inspect, threading
    from backend.llm import router as R
    src = inspect.getsource(R._cloud_complete)
    oi = inspect.getsource(R._openai_complete)
    cl = inspect.getsource(R._claude_complete)
    assert ("llm_gate()" in oi and "llm_gate()" in cl
            and "llm_gate()" not in src), (
        "the provider gate must surround the HTTP request, not retry/backoff")
    # Re-entrant: a caller that already holds it must not block on itself.
    done = []

    def _worker():
        with R.llm_gate():
            with R.llm_gate():
                done.append(1)
    t = threading.Thread(target=_worker)
    t.start(); t.join(timeout=5)
    assert done == [1], "the governor deadlocks on nested acquisition"
    # doc_repo no longer owns a second, independent semaphore.
    ds = io.open("backend/rag/doc_repo.py", encoding="utf-8").read()
    assert "BoundedSemaphore" not in ds, (
        "doc_repo still has its own ceiling, which adds to the router's")


@check("X-10 a failed repo stage recovers only that stage")
def _x10():
    src = io.open("backend/rag/report_prefetch.py", encoding="utf-8").read()
    assert "_repo_narr_ok" in src, "the narrative stage has no separate outcome"
    assert "_run_llm, _need_fields, _need_obs" in src, (
        "the legacy path is still entered wholesale")
    assert "def _run_llm(do_fields: bool = True, do_obs: bool = True)" in src


@check("X-11 no arbitrary source truncation is left in the extraction paths")
def _x11():
    rp = io.open("backend/rag/report_prefetch.py", encoding="utf-8").read()
    # Only code counts — the comments record what the cap used to be.
    _code = chr(10).join(l for l in rp.splitlines()
                         if not l.strip().startswith("#"))
    assert "[:18000]" not in _code, (
        "a policy prompt still reads only the first 18,000 characters")
    assert "_window_text(" in rp, "the SI fallback does not window its context"
    assert "block = policy_text[:8000]" not in rp, (
        "co-insurance is still read from the first 8,000 characters only")
    dr = io.open("backend/rag/doc_repo.py", encoding="utf-8").read()
    assert "characters from the middle of this document" in dr, (
        "the shared bundle head-truncates a long document silently")


@check("X-12 the OCR page cap is opt-in and never silent")
def _x12():
    src = io.open("backend/ocr/engine.py", encoding="utf-8").read()
    assert 'os.getenv("OCR_MAX_PDF_PAGES", "0")' in src, (
        "a page cap is still applied by default")
    assert "if OCR_MAX_PAGES > 0:" in src
    assert "THIS CASE IS PARTIAL" in src
    assert "Cache ignored for" in src, (
        "a cache entry written under a lower cap is still served")


@check("X-13 per-case accounting exists and never invents a measurement")
def _x13():
    import tempfile, json as _j
    from backend.llm import router as R
    old = R._LEDGER_DIR
    R._LEDGER_DIR = __import__("pathlib").Path(tempfile.mkdtemp())
    try:
        with R.case_scope("CASE_X", "extract", document="policy.pdf"):
            R.record_case_call("synthetic-unpriced-model", "deep", {
                "tokens_in": 100, "tokens_cached": 90, "tokens_out": 10,
                "cost_usd": 0.001, "seconds": 1.0, "retries": 0,
                "truncated": False})
        led = R.get_case_ledger("CASE_X")
        assert led["total"]["calls"] == 1, led
        assert led["total"]["tokens_cached"] == 90
        assert led["by_operation"]["extract"]["calls"] == 1
        assert led["rows"][0]["document"] == "policy.pdf"
        assert led["usage_basis"] == "observed_provider_usage"
        # A deliberately unknown model must never claim a published rate.
        assert led["cost_basis"] == "estimated_rate", led["cost_basis"]
        assert R.price_basis("gpt-5.5") == "published"
        assert R.price_basis("text-embedding-3-large") == "published"
    finally:
        R._LEDGER_DIR = old
    from backend.main import app
    paths = {r.path for r in app.routes}
    assert "/api/llm/ledger/{session_id}" in paths


@check("X-14 nothing outside a case can be attributed to it")
def _x14():
    from backend.llm import router as R
    assert R.get_case() == "", "a case id leaked outside its scope"
    with R.case_scope("A", "extract"):
        assert R.get_case() == "A"
        with R.case_scope("B", "narrative"):
            assert R.get_case() == "B"
        assert R.get_case() == "A", "a nested scope did not restore its parent"
    assert R.get_case() == ""

# ─────────────────────────────────────────────────────────────────────────────
# Y-pass (2026-09-06) — the COMPLETION CONTRACT.
#
# One rule, checked at every structured caller: PROVIDER completion and PARSER
# completion must BOTH hold before a result becomes business data. A response
# can be syntactically valid JSON and still carry finish_reason=length; that is
# an unfinished answer, not a finished one.
# ─────────────────────────────────────────────────────────────────────────────
class _StubResp:
    def __init__(self, payload):
        self.status_code = 200
        self._p = payload
        self.request = None
        self.text = ""

    def raise_for_status(self):
        return None

    def json(self):
        return self._p


def _oa_stub(payload):
    """Run one _openai_complete against a canned provider response. No network:
    httpx.post is replaced, and the spend recorder is stubbed so the guard
    writes nothing to storage/."""
    import httpx
    from backend.llm import router as R
    old_post, old_spend, old_key = httpx.post, R._record_spend, R._OPENAI_KEY
    httpx.post = lambda *a, **k: _StubResp(payload)
    R._record_spend = lambda cost: 0.0
    # a FAKE credential for the stubbed transport: the offline sandbox carries none, and
    # a missing key ends the call before the response this guard examines
    R._OPENAI_KEY = "offline-test-key"
    try:
        return R._openai_complete("q", task="fast", max_tokens=100)
    finally:
        httpx.post, R._record_spend, R._OPENAI_KEY = old_post, old_spend, old_key


def _chat(text, finish):
    return {"choices": [{"message": {"content": text}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


@check("Y-1 a finished answer is reported complete")
def _y1():
    from backend.llm import router as R
    out = _oa_stub(_chat('{"a": 1}', "stop"))
    assert out == '{"a": 1}'
    assert not R.last_call_truncated()


@check("Y-2 VALID JSON with finish_reason=length is still INCOMPLETE")
def _y2():
    from backend.llm import router as R
    # The whole point of the pass: this parses. Accepting it BECAUSE it parses
    # is the defect.
    out = _oa_stub(_chat('{"policy_no": "P/1"}', "length"))
    assert out == '{"policy_no": "P/1"}', "the partial text must still reach the caller"
    assert R.last_call_truncated(), "a length-stopped answer was reported complete"
    # malformed + length is equally incomplete
    _oa_stub(_chat('{"policy_no": "P/1", "insured": "Ac', "length"))
    assert R.last_call_truncated()


@check("Y-3 Responses-API status=incomplete is truncation")
def _y3():
    from backend.llm import router as R
    old = R._use_responses
    R._use_responses = lambda m: True
    try:
        # the Responses API's own shape: the assistant text is an "output_text" part
        # (the router reads only that type since the OpenAI integration, 293a3e8)
        payload = {"status": "incomplete",
                   "output": [{"type": "message",
                               "content": [{"type": "output_text", "text": '{"a": 1}'}]}],
                   "usage": {"input_tokens": 5, "output_tokens": 2}}
        out = _oa_stub(payload)
    finally:
        R._use_responses = old
    assert out == '{"a": 1}'
    assert R.last_call_truncated()


@check("Y-4 call_with_completion binds text and completion state together")
def _y4():
    from backend.llm import router as R

    class _R:
        def complete(self, prompt, **kw):
            R._set_truncated(True)
            return '{"a": 1}'

    o = R.call_with_completion(_R(), "complete", "q")
    assert o.text == '{"a": 1}' and o.complete is False
    assert o.reason == "provider_truncated"

    class _E:
        def complete(self, prompt, **kw):
            return ""

    e = R.call_with_completion(_E(), "complete", "q")
    assert e.complete is False and e.reason == "empty"


@check("Y-5 a repaired or salvaged parse is never reported complete")
def _y5():
    from backend.rag.report_prefetch import _robust_json_parse
    from backend.rag.doc_repo import _parse_json_checked
    ok = _robust_json_parse('{"a": "x"}', ["a"])
    assert ok.complete and ok.data["a"] == "x"
    # cut off mid-object: the regex safety net recovers the field that arrived
    # and reports the result as partial.
    part = _robust_json_parse('{"a": "x", "b": "yy', ["a", "b"])
    assert part.complete is False
    assert "b" not in part.data, "a field the model never finished was fabricated"
    _d, whole = _parse_json_checked('{"a": "x", "b": "yy')
    assert whole is False, "doc_repo salvage reported a truncated object as whole"


@check("Y-6 a field the model never reached is MISSING, not empty")
def _y6():
    from backend.rag.report_prefetch import _robust_json_parse
    p = _robust_json_parse('{"date_of_loss": "01-01-2026", "insured": "Ac',
                           ["date_of_loss", "insured", "policy_no"])
    for k in ("insured", "policy_no"):
        assert k not in p.data or p.data[k], (
            f"{k} was fabricated as an empty value")


@check("Y-7 a truncated SI array is not final data")
def _y7():
    from backend.rag.report_prefetch import _json_array_rows_checked
    rows, ok = _json_array_rows_checked(
        '[{"description": "Plant", "amount": "1,00,00,000"}, {"desc')
    assert ok is False, "a cut-off array was reported complete"
    assert len(rows) == 1, "the row that DID arrive was lost"
    rows2, ok2 = _json_array_rows_checked(
        '[{"description": "Plant", "amount": "1,00,00,000"}]')
    assert ok2 is True and len(rows2) == 1


@check("Y-8 a truncated relevance batch changes no verdict")
def _y8():
    import copy
    from backend.rag import doc_repo as DR
    from backend.llm import router as R
    ps = {"clauses": [{"name": "Escalation Clause", "applies_to_loss": True,
                       "relevance": "original"}]}
    before = copy.deepcopy(ps)

    class _T:
        def cached_complete(self, prompt, cache_context="", **kw):
            R._set_truncated(True)
            return '{"rows": [{"id": "clauses:0", "applies_to_loss": false}]}'

    changed = DR.rejudge_policy_relevance(ps, "a boiler superheater failed",
                                          _T(), fn="p.pdf")
    assert changed is False, "an incomplete batch applied its verdicts"
    assert ps == before, "a truncated batch overwrote an existing verdict"


@check("Y-9 truncated OCR cleanup cannot replace the source text")
def _y9():
    import backend.ocr.engine as E
    from backend.llm import router as R
    fn = getattr(E, "_llm_clean_ocr_text", None)
    assert fn is not None, "the OCR cleanup entry point was renamed"
    raw = "policy schedule sum insured 1,00,00,000 " * 20

    class _T:
        def complete(self, prompt, **kw):
            R._set_truncated(True)
            return "policy schedule sum insured 1,00,00,000 " * 20

    old_env, old_get = os.environ.get("LLM_MODE"), R.get_router
    os.environ["LLM_MODE"] = "cloud"
    R.get_router = lambda: _T()
    try:
        out = fn(raw, 1)
    finally:
        R.get_router = old_get
        if old_env is None:
            os.environ.pop("LLM_MODE", None)
        else:
            os.environ["LLM_MODE"] = old_env
    assert out == raw, "incomplete cleaned text replaced the source OCR"


@check("Y-10 truncated table formatting keeps the raw table")
def _y10():
    from backend.rag import table_extractor as T
    from backend.llm import router as R

    class _T:
        def complete(self, prompt, **kw):
            R._set_truncated(True)
            return "| Item | Amount |\n| Plant | 1,00,00,000 |"

    old = R.get_router
    R.get_router = lambda: _T()
    try:
        got = T._llm_format_table("raw ocr table text", 1, "sum insured?")
    finally:
        R.get_router = old
    assert got is None, "a truncated table replaced the complete source table"


@check("Y-11 truncated field extraction populates nothing")
def _y11():
    from backend.rag import document_intelligence as DI
    from backend.llm import router as R

    class _T:
        def complete(self, prompt, **kw):
            R._set_truncated(True)
            return '{"policy_no": "P/1"}'

    old = R.get_router
    R.get_router = lambda: _T()
    try:
        out = DI.llm_enrich_fields("some policy text", {"insured": "Acme"},
                                   "POLICY")
    finally:
        R.get_router = old
    assert "policy_no" not in out, "an incomplete answer populated a final field"
    assert out.get("insured") == "Acme", "existing fields were disturbed"


@check("Y-12 an unrecoverable unit is reported, not silently absent")
def _y12():
    from backend.rag import doc_repo as DR
    from backend.llm import router as R

    class _T(_StubRouter):
        def cached_complete(self, prompt, cache_context="", **kw):
            R._set_truncated(True)
            return '{"clauses": [{"name": "Escalation'

    # One short window: it cannot be split, so it must be LABELLED and its
    # partial rows must not be merged.
    out = DR.extract_policy_structure_all(
        "policy.pdf", "", _T(reply=""),
        windows=[(1, 1, "short policy text")])
    assert out.get("_incomplete_windows"), (
        "a window that could not be completed was not reported")
    assert not out.get("clauses"), "partial clauses were merged as real ones"


@check("Y-13 the surveyor is told which units were not completed")
def _y13():
    base = os.path.join(os.path.dirname(__file__), "..", "backend", "rag")
    src = io.open(os.path.join(base, "report_prefetch.py"),
                  encoding="utf-8").read()
    for marker in ("EXTRACTION_INCOMPLETE", "OBSERVATION_INCOMPLETE",
                   "POLICY_EXCESS_INCOMPLETE"):
        assert marker in src, f"{marker} never reaches _coverage_notes"
    fill = io.open(os.path.join(base, "repo_fill.py"), encoding="utf-8").read()
    assert "POLICY_PAGES_NOT_STRUCTURED" in fill


@check("Y-14 every call_with_completion site has the name in scope")
def _y14():
    """Catches a real defect from this pass: one converted call site was left
    without its import, so EVERY flat document extraction raised NameError into
    a broad `except` and the repo pipeline returned zero fields — silently."""
    import ast
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
    bad = []

    def bindings(node):
        """Names bound directly in this scope (not in nested scopes)."""
        out = set()
        stack = list(ast.iter_child_nodes(node))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            for a in node.args.args + node.args.kwonlyargs + node.args.posonlyargs:
                out.add(a.arg)
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    out.add(a.asname or a.name.split(".")[0])
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                out.add(n.id)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.add(n.name)
                continue                     # its body is a separate scope
            stack.extend(ast.iter_child_nodes(n))
        return out

    def walk(node, visible, path):
        here = visible | bindings(node)
        stack = list(ast.iter_child_nodes(node))
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                walk(n, here, path)
                continue
            if (isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
                    and n.id == "call_with_completion" and n.id not in here):
                bad.append(f"{path}:{n.lineno}")
            stack.extend(ast.iter_child_nodes(n))

    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in files:
            if not f.endswith(".py"):
                continue
            p = os.path.join(dirpath, f)
            walk(ast.parse(io.open(p, encoding="utf-8").read(), p),
                 set(dir(builtins)), os.path.relpath(p, root))
    assert not bad, ("call_with_completion is not in scope at: "
                     + ", ".join(sorted(set(bad))))


if __name__ == "__main__":
    print("plan guards (P0-P12)\n")
    if FAILURES:
        print(f"\n{len(FAILURES)} FAILED:")
        for n, e in FAILURES:
            print(f"  - {n}: {e}")
        sys.exit(1)
    print("\nall guards pass")
