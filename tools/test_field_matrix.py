"""Field-by-field audit matrix — every report field, end to end, offline.

One row per field. Each row DECLARES the path a value takes:

    FIELD | SOURCE | MAPPING FN | CANONICAL STORAGE | BUILDER | PDF | DOCX
          | MISSING-DATA BEHAVIOUR

and the suite then PROVES the row instead of trusting it:

  * SOURCE / MAPPING FN  — the named producer module really writes this key
    (a source scan for the literal key in the module that claims it).
  * CANONICAL STORAGE    — the key survives the prefetch blob and is correctly
    classified by field_cache (common vs report-specific vs prefetch-only).
  * BUILDER              — the key reaches `views.report.payload.build`'s
    manual_fields for the report type that owns it, and is ABSENT for the type
    that must not show it.
  * PDF / DOCX           — a unique sentinel seeded into that field is found in
    the rendered PDF text AND the rendered DOCX text (paragraphs + tables).
  * MISSING-DATA         — with the field blank, neither renderer prints a
    placeholder, a fabricated value or the sentinel.

A field that is intentionally EVIDENCE-GENERATED rather than extracted, or
intentionally NOT APPLICABLE to a report type, is declared as such and the
suite asserts THAT instead. Nothing is marked verified by assumption.

Every fixture is synthetic. No provider call, no OCR, no embedding, no network.

    venv\\Scripts\\python.exe tools\\test_field_matrix.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import importlib
import io
import os
import re
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.join(_ROOT, "frontend"))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

_checks = 0
_failed: list[str] = []
_notverified: list[str] = []


def ck(cond, msg):
    global _checks
    _checks += 1
    if not cond:
        _failed.append(msg)
        print("  FAIL:", msg)
    return bool(cond)


def nv(msg):
    _notverified.append(msg)


# ── the declared matrix ────────────────────────────────────────────────────
# source:   api | doc        — extracted (website API field / document evidence)
#           evidence         — written by the narrative layer FROM evidence,
#                              never "extracted" as a labelled value
#           user             — the surveyor types it; no extractor exists
# owner:    "both" | "ILA" | "FSR" | "none"  (which report type prints it)
# render:   True  — a seeded value must appear in PDF and DOCX
#           False — declared non-printing (surveyor-only / carrier key)
#
# (field, source, mapper_module, storage, owner, render, missing_behaviour)
M = [
    ('initial_estimate', 'doc', 'repo_fill', 'prefetch', 'both', True, 'blank'),
    ('policy_reference_values', 'doc', 'repo_fill', 'prefetch', 'both', True, 'blank'),
    # the recorded excess inventory and its applicability line (repo_fill.project_excess)
    ('policy_excess_inventory', 'doc', 'repo_fill', 'prefetch', 'both', True, 'blank'),
    ('applicable_excess', 'doc', 'repo_fill', 'prefetch', 'both', True, 'blank'),
    # amount roles, each in its own Loss Details row
    ('repair_estimate', 'doc', 'repo_fill', 'prefetch', 'both', True, 'blank'),
    ('claim_bill_amount', 'doc', 'repo_fill', 'prefetch', 'both', True, 'blank'),
    # ── 1. INSURED DETAIL ───────────────────────────────────────────────────
    ("insured", "api", "repo_fill", "common", "both", True, "blank"),
    ("insurer", "api", "repo_fill", "common", "both", True, "blank"),
    ("type_of_policy", "doc", "repo_fill", "common", "both", True, "blank"),
    ("policy_no", "doc", "repo_fill", "common", "both", True, "blank"),
    ("policy_period", "doc", "repo_fill", "common", "both", True, "blank"),
    # Superseded at render by the structured si_ai_rows; it is the LEGACY flat
    # fallback and is proved as such in t_fallbacks.
    ("sum_insured_table", "doc", "repo_fill", "prefetch", "both", False,
     "legacy fallback for si_ai_rows"),
    ("policy_excess", "doc", "repo_fill", "common", "both", True, "blank"),
    # ── 2. POLICY PARTICULARS (AI-structured policy, mapped with no AI) ─────
    ("policy_clauses", "doc", "repo_fill", "prefetch", "both", True, "blank"),
    ("policy_warranties", "doc", "repo_fill", "prefetch", "both", True, "blank"),
    ("policy_conditions", "doc", "repo_fill", "prefetch", "both", True, "blank"),
    ("policy_exclusions", "doc", "repo_fill", "prefetch", "both", True, "blank"),
    ("policy_addon_covers", "doc", "repo_fill", "prefetch", "both", True, "blank"),
    ("co_insurance_rows", "doc", "repo_fill", "prefetch", "both", True, "blank"),
    # ── 3. APPOINTMENT ──────────────────────────────────────────────────────
    ("appointed_by", "api", "report_prefetch", "common", "both", True, "blank"),
    ("date_of_appointment", "api", "report_prefetch", "common", "both", True, "blank"),
    # ── 4. LOSS DETAILS ─────────────────────────────────────────────────────
    ("date_of_loss", "api", "report_prefetch", "common", "both", True, "blank"),
    ("location_of_loss", "api", "report_prefetch", "common", "both", True, "blank"),
    ("affected_item_name", "doc", "repo_fill", "common", "both", True, "blank"),
    # affected_item_spec is the LEGACY key; affected_items_specification is the
    # canonical one the renderers read. Declared non-printing on its own.
    ("affected_item_spec", "doc", "report_prefetch", "prefetch", "none", False,
     "superseded by affected_items_specification"),
    ("affected_items_specification", "evidence", "repo_narrative", "common",
     "both", True, "blank"),
    # The Builder's affected-items TABLE (affected_items.py): the surveyor's rows,
    # printed as the full-width table; render proved in test_affected_items_table.
    ("affected_items_rows", "user", "none", "prefetch", "both", False,
     "the affected-items table rows; derived from affected_items_specification when untouched"),
    # Fallback for affected_items_specification (proved in t_fallbacks).
    ("item_description", "evidence", "repo_narrative", "common", "both", False,
     "fallback for affected_items_specification"),
    # ── 5. PROJECT DETAILS — Solar / WTG / Erection ─────────────────────────
    ("solar_insured_business", "doc", "repo_fill", "prefetch", "both", True, "blank"),
    ("solar_project_capacity", "doc", "repo_fill", "common", "both", True, "blank"),
    ("solar_commissioning_date", "doc", "repo_fill", "common", "both", True, "blank"),
    ("solar_risk_location", "doc", "repo_fill", "common", "both", True, "blank"),
    ("wtg_insured_business", "doc", "repo_fill", "common", "both", True, "blank"),
    ("wtg_total_nos", "doc", "report_prefetch", "prefetch", "both", True, "blank"),
    ("wtg_total_capacity", "doc", "report_prefetch", "common", "both", True, "blank"),
    ("wtg_affected_capacity", "doc", "report_prefetch", "prefetch", "both", True, "blank"),
    ("wtg_commissioning_date", "doc", "report_prefetch", "common", "both", True, "blank"),
    ("wtg_location", "doc", "repo_fill", "common", "both", True, "blank"),
    ("erection_principal", "doc", "report_prefetch", "common", "both", True, "blank"),
    ("erection_contractor", "doc", "report_prefetch", "common", "both", True, "blank"),
    ("erection_project_name", "doc", "repo_fill", "prefetch", "both", True, "blank"),
    ("erection_contract_value", "doc", "report_prefetch", "prefetch", "both", True, "blank"),
    ("erection_project_location", "doc", "repo_fill", "common", "both", True, "blank"),
    ("erection_commissioning_date", "doc", "repo_fill", "prefetch", "both",
     True, "blank"),
    ("project_description", "evidence", "repo_narrative", "common", "both", True, "blank"),
    # ── 6. SECURITY — never inferred ────────────────────────────────────────
    ("security_arrangement_name", "doc", "report_prefetch", "common", "both", True,
     "blank / Not Reported, never an invented guard"),
    ("security_guards", "doc", "report_prefetch", "common", "both", True,
     "blank / Not Reported"),
    ("cctv_detail", "doc", "report_prefetch", "common", "both", True,
     "blank / Not Reported"),
    # ── 7. SURVEY PARTICULARS ───────────────────────────────────────────────
    ("date_of_survey", "doc", "report_prefetch", "common", "both", True, "blank"),
    ("held_in_presence_of", "doc", "report_prefetch", "common", "both", True, "blank"),
    ("place_held_at", "doc", "report_prefetch", "common", "both", True, "blank"),
    # DERIVED, not extracted: _revalidate_location overwrites whatever was
    # extracted with its own Yes/No verdict (proved in t_fallbacks).
    ("is_different_than_intended", "derived", "report_prefetch", "common", "both",
     False, "computed Yes/No, never blank"),
    ("reason_of_delay", "doc", "report_prefetch", "common", "both", True, "blank"),
    # ── 8. OCCURRENCE — the family that is NEVER shared ─────────────────────
    ("ila_occurrence", "evidence", "repo_narrative", "report_specific", "ILA", True,
     "blank; the section is omitted, never padded"),
    ("incident_in_brief", "evidence", "repo_narrative", "report_specific", "FSR", True,
     "blank"),
    ("cause_of_loss", "evidence", "repo_narrative", "report_specific", "FSR", True,
     "blank"),
    ("nature_extent_of_damage", "evidence", "repo_narrative", "report_specific", "FSR",
     True, "blank"),
    ("observation_and_findings", "evidence", "repo_narrative", "report_specific", "FSR",
     True, "blank"),
    # our_observations is the legacy alias of observation_and_findings; it is a
    # read fallback only and is not offered in the editor.
    ("our_observations", "evidence", "repo_narrative", "report_specific", "none", False,
     "legacy read-fallback for observation_and_findings"),
    # ── 9. POLICY LIABILITY (ILA) ───────────────────────────────────────────
    # The authoritative claim amount is named in Regarding, which BOTH report
    # types print; the Policy Liability row itself is ILA-only.
    ("md_intimated_loss", "api", "report_prefetch", "prefetch", "both", True, "blank"),
    ("deductible_excess", "doc", "report_prefetch", "prefetch", "ILA", True, "blank"),
    ("preliminary_reserve", "doc", "report_prefetch", "prefetch", "ILA", True, "blank"),
    ("basis_of_reserve", "doc", "report_prefetch", "prefetch", "ILA", True, "blank"),
    ("liability_under_policy", "doc", "report_prefetch", "prefetch", "ILA", True, "blank"),
    ("provision_amount", "user", "none", "prefetch", "both", True, "blank"),
    # Policy Purview: surveyor-typed. No extractor exists for any of them by
    # design, so MAPPING FN is "none" and the proof is that they still reach
    # the Builder and BOTH renderers, and print nothing when blank.
    ("pp_cause_of_loss", "user", "none", "prefetch", "ILA", True, "blank"),
    ("pp_policy_validity", "user", "none", "prefetch", "ILA", True, "blank"),
    ("pp_place_risk_location", "user", "none", "prefetch", "ILA", True, "blank"),
    ("pp_property_covered", "user", "none", "prefetch", "ILA", True, "blank"),
    ("pp_risk_occupancy", "user", "none", "prefetch", "ILA", True, "blank"),
    ("pp_insurable_interest", "user", "none", "prefetch", "ILA", True, "blank"),
    ("pp_fir_section", "user", "none", "prefetch", "ILA", True, "blank"),
    # ── 10. REMARKS (ILA) ───────────────────────────────────────────────────
    ("documents_collected", "doc", "report_prefetch", "prefetch", "ILA", True, "blank"),
    ("documents_requested", "doc", "report_prefetch", "prefetch", "ILA", True, "blank"),
    ("status", "user", "report_prefetch", "prefetch", "ILA", True, "blank"),
    # ── 11-14. FSR-only assessment ──────────────────────────────────────────
    ("fsr_adequacy_of_si", "user", "report_prefetch", "prefetch", "FSR", True, "blank"),
    ("fsr_claim_quantity", "user", "report_prefetch", "prefetch", "FSR", True, "blank"),
    ("fsr_claim_rates", "user", "report_prefetch", "prefetch", "FSR", True, "blank"),
    ("fsr_claim_depreciation", "user", "report_prefetch", "prefetch", "FSR", True, "blank"),
    ("fsr_claim_salvage", "user", "report_prefetch", "prefetch", "FSR", True, "blank"),
    ("fsr_claim_under_insurance", "user", "report_prefetch", "prefetch", "FSR", True,
     "standard sentence default"),
    ("fsr_claim_excess", "user", "report_prefetch", "prefetch", "FSR", True, "blank"),
    ("fsr_uw_damage_section", "user", "report_prefetch", "prefetch", "FSR", True,
     "standard default"),
    ("fsr_uw_liability_amount", "user", "report_prefetch", "prefetch", "FSR", True, "blank"),
    ("fsr_breach_warranty", "user", "report_prefetch", "prefetch", "FSR", True,
     "standard default"),
    # ── header / narrative / carrier keys the editor does not expose ────────
    ("preamble", "evidence", "repo_narrative", "common", "both", True, "blank"),
    ("about_the_insured", "evidence", "repo_narrative", "common", "both", True, "blank"),
    ("page1_survey_brief", "evidence", "repo_narrative", "common", "both", True, "blank"),
    ("insured_claim", "api", "report_prefetch", "prefetch", "both", True, "blank"),
    ("si_ai_rows", "doc", "repo_fill", "prefetch", "both", True,
     "no printed row; a figure-less line is a review candidate"),
]

MATRIX = {r[0]: r for r in M}

# Fields deliberately NOT rendered into the client's report (§5.4).
SURVEYOR_ONLY = {
    "_amount_discrepancies", "_policy_discrepancies", "_coverage_notes",
    "_clause_candidates", "PAGES_NOT_READ", "DOMAIN_CHECK",
    "EXTRACTION_INCOMPLETE", "OBSERVATION_INCOMPLETE",
}

# ── sentinels ──────────────────────────────────────────────────────────────
# A sentinel must survive formatting, so amounts and dates get type-correct
# values and the probe is the CANONICAL form the renderer is expected to print.
AMOUNT_FIELDS = {
    "sum_insured_table": ("52131456", "Rs. 5,21,31,456"),
    "md_intimated_loss": ("33512401", "Rs. 3,35,12,401"),
    "preliminary_reserve": ("21334502", "Rs. 2,13,34,502"),
    "fsr_uw_liability_amount": ("19224603", "Rs. 1,92,24,603"),
    "erection_contract_value": ("77881904", "Rs. 7,78,81,904"),
    "provision_amount": ("45667805", "Rs. 4,56,67,805"),
}
DATE_FIELDS = {
    "date_of_loss": "03-02-2026",
    "date_of_appointment": "05-02-2026",
    "date_of_survey": "07-02-2026",
    "solar_commissioning_date": "09-02-2026",
    "wtg_commissioning_date": "11-02-2026",
    "erection_commissioning_date": "13-02-2026",
}
STRUCTURED = {
    "co_insurance_rows": ('[{"sno": "1", "insurer": "Zqxcoa Underwriters", '
                          '"percent": "70%"}]', "Zqxcoa"),
    "si_ai_rows": ('[{"sl_no": "1", "description": "Zqxsir stock of goods", '
                   '"amount": "Rs. 12,34,567", "level": 1, "section": "", '
                   '"value_kind": "sum_insured", "applies_to_loss": true, '
                   '"selected": true}]', "Zqxsir"),
}


def _token(key: str) -> str:
    """A unique, formatting-proof alphabetic sentinel for one field."""
    return "Zqx" + "".join(c for c in key.title() if c.isalpha())[:14]


def seed(key: str):
    """(value to seed, probe expected in the rendered text)."""
    if key in AMOUNT_FIELDS:
        return AMOUNT_FIELDS[key]
    if key in DATE_FIELDS:
        return DATE_FIELDS[key], DATE_FIELDS[key]
    if key in STRUCTURED:
        return STRUCTURED[key]
    t = _token(key)
    return f"{t} value recorded in the documents", t


BASE_SUB = "Solar"


def _all_seeded(sub_type):
    raw = {}
    for k in MATRIX:
        raw[k] = seed(k)[0]
    # Project fields belong to the selected sub-type only; seed all of them and
    # let each sub-type's render prove its own set.
    raw["ref_no"] = "EX/TEST/0000/00000"
    return raw


def _render(report_type, raw, sub_type=BASE_SUB):
    import backend.env_loader as _el
    import fitz
    from docx import Document

    tmp = tempfile.mkdtemp()
    os.environ["REPORTS_DIR"] = tmp
    _orig = _el.load_project_env
    _el.load_project_env = lambda *a, **k: None
    try:
        import backend.api.report as R
        importlib.reload(R)
        from backend.rag.report_schema import get_schema
        # The PRODUCTION path: _generate_report_impl builds the report with
        # _build_report and hands that to both renderers. Hand-rolling an empty
        # `sections` would hide every field only _build_report puts on the page.
        schema = get_schema("Engineering", report_type, sub_type)
        rep = R._build_report(R._apply_fmt(dict(raw)), {}, schema,
                              "Engineering", report_type, sub_type)
        rep["case_id"] = "EX_MATRIX_0000"
        rep.setdefault("generated_at", "01-01-2026")
        pdf = R._render_pdf(rep, "EX_MATRIX_0000")
        dcx = R._render_docx(rep, "EX_MATRIX_0000")
        ptxt = "".join(p.get_text() for p in fitz.open(pdf))
        d = Document(dcx)
        dtxt = "\n".join(p.text for p in d.paragraphs)

        def _tbl(tables):
            out = []
            for t in tables:
                for r in t.rows:
                    for c in r.cells:
                        out.append("\n".join(p.text for p in c.paragraphs))
                        out.extend(_tbl(c.tables))
            return out

        dtxt += "\n" + "\n".join(_tbl(d.tables))
        return R, ptxt, dtxt
    finally:
        _el.load_project_env = _orig


# ── 1. the matrix covers the whole field universe ──────────────────────────
def t_coverage():
    from backend.rag import report_schema as S
    from views.report.schema import field_sections

    schema_keys = {fd.key for v in S.SCHEMA_REGISTRY.values() for fd in v}
    editor_keys = set()
    for rt in ("ILA", "FSR"):
        for sub in ("Solar", "WTG", "Erection"):
            for rows in field_sections(rt, sub).values():
                editor_keys |= {k for k, _ in rows}
    universe = schema_keys | editor_keys
    missing = sorted(universe - set(MATRIX))
    ck(not missing, f"fields with no matrix row (cannot be verified): {missing}")
    extra = sorted(set(MATRIX) - universe)
    # Extra rows are fine (narrative/carrier keys), but they must be real keys
    # somewhere in the backend, not invented for the test.
    for k in extra:
        ck(_written_anywhere(k), f"matrix row {k} names a key nothing produces")
    print(f"  matrix covers {len(MATRIX)} fields "
          f"({len(schema_keys)} schema, {len(editor_keys)} editor)")


_SRC_CACHE: dict[str, str] = {}


def _src(mod: str) -> str:
    if mod not in _SRC_CACHE:
        p = os.path.join(_ROOT, "backend", "rag", mod + ".py")
        _SRC_CACHE[mod] = io.open(p, encoding="utf-8").read()
    return _SRC_CACHE[mod]


_PRODUCERS = ("repo_fill", "report_prefetch", "repo_narrative", "doc_repo",
              "field_cache", "report_schema")


def _written_anywhere(key: str) -> bool:
    return any(f'"{key}"' in _src(m) or f"'{key}'" in _src(m)
               for m in _PRODUCERS)


# ── 2. SOURCE / MAPPING FN: the declared producer really writes the key ────
def t_producers():
    for key, source, mapper, storage, owner, render, missing in M:
        if mapper == "none":
            # Declared surveyor-typed. Assert the opposite of a producer: no
            # extraction path may invent it.
            ck(source in ("user",),
               f"{key}: MAPPING FN none but source is {source!r}")
            continue
        src = _src(mapper)
        hit = f'"{key}"' in src or f"'{key}'" in src
        if not hit and mapper != "repo_narrative":
            # repo_fill maps many keys through a table; report_prefetch writes
            # some through a shared loop. Fall back to any producer, but say so.
            ck(_written_anywhere(key),
               f"{key}: declared mapper {mapper} does not name it and no "
               f"other producer writes it either")
            if _written_anywhere(key):
                nv(f"{key}: written by a producer other than the declared "
                   f"{mapper} (matrix row is approximate on MAPPING FN)")
        elif mapper == "repo_narrative" and not hit:
            # A narrative field may be composed under a different key name in
            # the spec; require it to exist in SOME producer.
            ck(_written_anywhere(key),
               f"{key}: declared evidence-generated but no producer writes it")


# ── 3. CANONICAL STORAGE: field_cache classification is correct ────────────
def t_storage():
    from backend.rag.field_cache import COMMON_FIELDS, REPORT_SPECIFIC_FIELDS
    for key, source, mapper, storage, owner, render, missing in M:
        if storage == "report_specific":
            ck(key in REPORT_SPECIFIC_FIELDS,
               f"{key} is owned by one report type but is not report-specific")
            ck(key not in COMMON_FIELDS, f"{key} must not be a common field")
        elif storage == "common":
            ck(key in COMMON_FIELDS,
               f"{key} declared common but field_cache.COMMON_FIELDS omits it")
            ck(key not in REPORT_SPECIFIC_FIELDS,
               f"{key} is both common and report-specific")
        else:  # prefetch-only
            ck(key not in REPORT_SPECIFIC_FIELDS,
               f"{key} declared prefetch-only but is report-specific")
            if key in COMMON_FIELDS:
                nv(f"{key}: declared prefetch-only but IS in COMMON_FIELDS")
    # The occurrence family is the one that must never cross report types.
    ck(REPORT_SPECIFIC_FIELDS >= {
        "ila_occurrence", "incident_in_brief", "cause_of_loss",
        "nature_extent_of_damage", "observation_and_findings"},
       "the occurrence family is not fully report-specific")


# ── 4. BUILDER: the editor shows the fields the report type owns ───────────
def t_builder():
    from views.report.payload import build as build_payload
    from views.report.context import RB
    from views.report.schema import field_sections
    from state.session import DEFAULTS
    import streamlit as st

    raw = _all_seeded(BASE_SUB)
    for rt in ("ILA", "FSR"):
        secs = field_sections(rt, BASE_SUB)
        keys = [k for rows in secs.values() for k, _ in rows]
        for k, v in DEFAULTS.items():
            st.session_state[k] = (dict(v) if isinstance(v, dict)
                                   else list(v) if isinstance(v, list)
                                   else set(v) if isinstance(v, set) else v)
        st.session_state["rb_fields"] = dict(raw)
        st.session_state["session_id"] = "EX_MATRIX_0000"
        ctx = RB(dept="Engineering", rtype=rt, sub=BASE_SUB, sections=secs,
                 fields=dict(raw), edited={k: raw[k] for k in keys if k in raw})
        mf = (build_payload(ctx, "pdf").get("request") or {}).get("manual_fields") or {}

        for key, source, mapper, storage, owner, render, missing in M:
            if owner in ("both", rt):
                if key in keys:
                    ck(key in mf and str(mf[key]).strip(),
                       f"{rt} Builder: {key} did not reach the payload")
            elif owner not in ("none",):
                ck(key not in keys,
                   f"{rt} Builder: shows {key}, which belongs to {owner} only")
        # The occurrence family, explicitly.
        occ = [k for k, _ in secs["10. OCCURRENCE OF LOSS & OBSERVATIONS"]]
        if rt == "ILA":
            ck("ila_occurrence" in occ, "ILA Builder hides its own occurrence")
            ck(not ({"incident_in_brief", "cause_of_loss",
                     "nature_extent_of_damage", "observation_and_findings"}
                    & set(occ)), "ILA Builder shows FSR occurrence fields")
        else:
            ck({"incident_in_brief", "cause_of_loss", "nature_extent_of_damage",
                "observation_and_findings"} <= set(occ),
               "FSR Builder hides its occurrence fields")
            ck("ila_occurrence" not in occ, "FSR Builder shows ila_occurrence")


# ── 5/6. PDF + DOCX: a seeded sentinel actually prints ─────────────────────
_RENDERED: dict[str, tuple] = {}


def _rendered(rt, sub=BASE_SUB):
    k = f"{rt}/{sub}"
    if k not in _RENDERED:
        _RENDERED[k] = _render(rt, _all_seeded(sub), sub)
    return _RENDERED[k]


_PROJECT_SUB = {
    "solar_insured_business": "Solar", "solar_project_capacity": "Solar",
    "solar_commissioning_date": "Solar", "solar_risk_location": "Solar",
    "wtg_insured_business": "WTG", "wtg_total_nos": "WTG",
    "wtg_total_capacity": "WTG", "wtg_affected_capacity": "WTG",
    "wtg_commissioning_date": "WTG", "wtg_location": "WTG",
    "erection_principal": "Erection", "erection_contractor": "Erection",
    "erection_project_name": "Erection", "erection_contract_value": "Erection",
    "erection_project_location": "Erection",
    "erection_commissioning_date": "Erection",
}


def t_render():
    for rt in ("ILA", "FSR"):
        for sub in ("Solar", "WTG", "Erection"):
            R, ptxt, dtxt = _rendered(rt, sub)
            for key, source, mapper, storage, owner, render, missing in M:
                if not render or owner not in ("both", rt):
                    continue
                want_sub = _PROJECT_SUB.get(key)
                if want_sub and want_sub != sub:
                    continue
                if not want_sub and sub != BASE_SUB:
                    continue          # non-project fields proved once
                probe = seed(key)[1]
                for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
                    # Case-insensitive: a narrative field is lower-cased when it
                    # is spliced into a fixed sentence, which is not data loss.
                    ck(probe.lower() in txt.lower(),
                       f"{rt}/{sub} {name}: {key} never printed "
                       f"(probe {probe!r})")


# `cause_of_loss` is FSR-owned, but Regarding (both report types) must name a
# cause, and its key order is cause_of_loss_short THEN cause_of_loss. So an ILA
# whose short cause was never extracted borrows the FSR narrative for that ONE
# identification line. Blanking it instead would leave Regarding with no cause,
# which is worse, so the fallback stands and is asserted explicitly below.
_REG_CAUSE_FALLBACK = {"cause_of_loss"}


def t_render_ownership():
    """The type that must NOT show a field really does not show it."""
    for rt in ("ILA", "FSR"):
        R, ptxt, dtxt = _rendered(rt)
        other = "FSR" if rt == "ILA" else "ILA"
        for key, source, mapper, storage, owner, render, missing in M:
            if owner != other or not render or key in _REG_CAUSE_FALLBACK:
                continue
            probe = seed(key)[1]
            for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
                ck(probe.lower() not in txt.lower(),
                   f"{rt} {name}: printed {key}, which belongs to {other}")


# ── 7. MISSING-DATA BEHAVIOUR ──────────────────────────────────────────────
_PLACEHOLDERS = ("TODO", "PLACEHOLDER", "lorem", "XXXX", "None", "null",
                 "undefined", "example.com")


def t_missing():
    """Blank everything. Nothing is invented, nothing prints a placeholder."""
    blank = {k: "" for k in MATRIX}
    blank["ref_no"] = "EX/TEST/0000/00000"
    for rt in ("ILA", "FSR"):
        R, ptxt, dtxt = _render(rt, blank)
        for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
            for key in MATRIX:
                probe = seed(key)[1]
                ck(probe.lower() not in txt.lower(),
                   f"{rt} {name}: {key} printed a value from a BLANK field")
            for ph in _PLACEHOLDERS:
                ck(ph not in txt, f"{rt} {name}: placeholder {ph!r} printed")
            # No project-type contamination when no project fact exists.
            for word in ("Solar", "WTG", "Wind Turbine", "Erection All Risks"):
                ck(word not in txt,
                   f"{rt} {name}: project-type word {word!r} manufactured "
                   f"from an empty case")


# ── 8. surveyor-only keys never print ──────────────────────────────────────
def t_surveyor_only():
    raw = _all_seeded(BASE_SUB)
    for k in SURVEYOR_ONLY:
        raw[k] = "Zqxsurveyoronly internal note"
    for rt in ("ILA", "FSR"):
        R, ptxt, dtxt = _render(rt, raw)
        for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
            ck("Zqxsurveyoronly" not in txt,
               f"{rt} {name}: a surveyor-only note was printed in the "
               f"client's report")



def t_reg_cause_fallback():
    """With a short cause extracted (the normal case), the FSR narrative field
    must not reach an ILA at all."""
    raw = _all_seeded(BASE_SUB)
    raw["cause_of_loss_short"] = "Zqxshortcause reported by the insured"
    R, ptxt, dtxt = _render("ILA", raw)
    for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
        ck("Zqxshortcause" in txt.lower() or "zqxshortcause" in txt.lower(),
           f"ILA {name}: Regarding did not name the extracted short cause")
        ck(seed("cause_of_loss")[1].lower() not in txt.lower(),
           f"ILA {name}: the FSR cause_of_loss narrative printed even though "
           f"the short cause was available")


# ── 7b. supersession chains and derived values ─────────────────────────────
def t_fallbacks():
    """A field declared render=False because a stronger key wins must still
    print when that stronger key is absent. Otherwise "superseded" is just a
    word for lost."""
    # affected_items_specification > item_description > affected_item_spec
    raw = _all_seeded(BASE_SUB)
    raw["affected_items_specification"] = ""
    R, ptxt, dtxt = _render("ILA", raw)
    for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
        ck(seed("item_description")[1].lower() in txt.lower(),
           f"ILA {name}: item_description did not take over when "
           f"affected_items_specification was blank")
    raw["item_description"] = ""
    R, ptxt, dtxt = _render("ILA", raw)
    for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
        ck(seed("affected_item_spec")[1].lower() in txt.lower(),
           f"ILA {name}: affected_item_spec did not take over when both "
           f"stronger keys were blank")

    # si_ai_rows > the legacy flat Sum Insured keys
    raw = _all_seeded(BASE_SUB)
    raw["si_ai_rows"] = ""
    for rt in ("ILA", "FSR"):
        R, ptxt, dtxt = _render(rt, raw)
        for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
            ck(seed("sum_insured_table")[1] in txt,
               f"{rt} {name}: the legacy Sum Insured value did not print when "
               f"si_ai_rows was absent")

    # is_different_than_intended is DERIVED — the renderer recomputes it, so a
    # seeded string must be replaced by the verdict, never printed as data.
    raw = _all_seeded(BASE_SUB)
    raw["location_of_loss"] = "Zqxloc Industrial Area, Zqxcity - 000000"
    raw["solar_risk_location"] = "Zqxloc Industrial Area, Zqxcity - 000000"
    R, ptxt, dtxt = _render("ILA", raw)
    for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
        ck(seed("is_different_than_intended")[1].lower() not in txt.lower(),
           f"ILA {name}: a seeded value survived into a DERIVED field")
        ck(re.search(r"Is\s*It\s*Different\s*Than\s*Intended", txt, re.I),
           f"ILA {name}: the derived survey verdict row is missing")


def main():
    for fn in (t_coverage, t_producers, t_storage, t_builder, t_render,
               t_render_ownership, t_reg_cause_fallback, t_fallbacks, t_missing, t_surveyor_only):
        try:
            fn()
        except Exception as e:                                  # noqa: BLE001
            import traceback
            traceback.print_exc()
            _failed.append(f"{fn.__name__} raised {e!r}")
    print(f"\n{_checks} checks, {len(_failed)} failed")
    for m in _failed:
        print("  -", m)
    if _notverified:
        print(f"\nNOT VERIFIED / approximate ({len(_notverified)}):")
        for m in _notverified:
            print("  ~", m)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
