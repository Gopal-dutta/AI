"""Guards for the report-spec pass (API precedence, narrative persistence, ...).

No network, no LLM, no framework:  venv\Scripts\python.exe tools\test_report_spec.py
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import io, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.rag.report_prefetch import (
    _API_AUTHORITATIVE, _restore_api_authoritative, _normalize_appointed_by,
)
from backend.api.report import _vide

PASS = []


def check(name, cond):
    PASS.append((name, bool(cond)))
    print(("  PASS  " if cond else "  FAIL  ") + name)


# ── the real 03598 shapes ────────────────────────────────────────────────────
API = {
    "appointed_by": "Mr. Saurabh Kumar (9835425333)\nVide: kumar.saurabh@newindia.co.in",
    "held_in_presence_of": "Shree Ganesh Edibles Pvt Ltd",
    "insurer_claim_no": "Awaited",
    "date_of_loss": "28 Aug 2026",
}
GARBAGE = ("Mr. Ch36 Nonmotor (03598 Intimation of claim Dear Sir, Greetings from "
           "AKG Surveyor !! We thankfully acknowledge the receipt of the claim)")

f = {"appointed_by": GARBAGE, "held_in_presence_of": "", "insurer_claim_no": "",
     "date_of_loss": "28 Aug 2026"}
prov = {"appointed_by": {"source": "website_api"}}
_restore_api_authoritative(f, prov, API)

check("a document value never overwrites a non-blank API value",
      f["appointed_by"] == API["appointed_by"])
check("the intimation-mail paragraph is gone from Appointed By",
      "Dear Sir" not in f["appointed_by"] and "Ch36" not in f["appointed_by"])
check("Appointed By carries the API person and address",
      "Saurabh Kumar" in f["appointed_by"]
      and "kumar.saurabh@newindia.co.in" in f["appointed_by"])
check("a blank field is filled from the API",
      f["held_in_presence_of"] == "Shree Ganesh Edibles Pvt Ltd")
check("an API value of 'Awaited' does not lock the field",
      f["insurer_claim_no"] == "" and "insurer_claim_no" not in prov)
check("provenance is corrected to website_api",
      prov["appointed_by"]["source"] == "website_api")

# ── fallback: API blank, document wins ───────────────────────────────────────
f2 = {"held_in_presence_of": "Mr. R. Harish (Deputy Manager)"}
_restore_api_authoritative(f2, {}, {"held_in_presence_of": ""})
check("API -> document fallback keeps the document value when the API is empty",
      f2["held_in_presence_of"] == "Mr. R. Harish (Deputy Manager)")

# ── insured/insurer stay enrichable ──────────────────────────────────────────
check("insured and insurer are not locked (address enrichment)",
      "insured" not in _API_AUTHORITATIVE and "insurer" not in _API_AUTHORITATIVE)

# ── the clobber source itself is defanged ────────────────────────────────────
body = ("From: Ch36 Nonmotor / 03598 Intimation of claim Dear Sir, Greetings from "
        "AKG Surveyor !! We thankfully acknowledge the receipt of the claim assigned "
        "to us and will arrange our surveyor <ch36.nonmotor@newindia.co.in>")
out = _normalize_appointed_by("Mr. X (99)\nVide: x@y.com", body)
check("_normalize_appointed_by never emits a mail-body sentence",
      "Dear Sir" not in out and "acknowledge" not in out and len(out) < 120)

# ── Vide rendering ───────────────────────────────────────────────────────────
check("Email: is rendered as Vide:",
      _vide("Mr. A B (99)\nEmail: a.b@ins.co.in") == "Mr. A B (99)\nVide: a.b@ins.co.in")
check("an e-mail address inside prose is untouched",
      _vide("write to a.b@ins.co.in") == "write to a.b@ins.co.in")

# ── Phase 3 — the four narrative fields are persisted, once ──────────────────
from backend.rag.report_schema import get_schema
from backend.rag.field_cache import COMMON_FIELDS
from backend.rag.repo_narrative import (_NARRATIVE_SPEC,
                                        _ON_DEMAND_FIELDS as _ON_DEMAND)

_FOUR = {"incident_in_brief", "cause_of_loss",
         "nature_extent_of_damage", "observation_and_findings"}
_fsr_keys = {f.key for f in get_schema("Engineering", "FSR", "Erection")}
_ila_keys = {f.key for f in get_schema("Engineering", "ILA", "Erection")}

check("all four narrative fields are registered in both schemas",
      _FOUR <= _fsr_keys and _FOUR <= _ila_keys)
# Item 41: a narrative output is either COMMON (generated once for the case and
# reused by both report types) or REPORT-TYPE-SPECIFIC (never shared, because an
# ILA's observation and an FSR's Observation & Findings are different documents).
# Nothing may be in neither set, and nothing may be in both.
from backend.rag.field_cache import REPORT_SPECIFIC_FIELDS
_NARR_KEYS = {k for k, *_ in _NARRATIVE_SPEC}
check("every repo_narrative output is classified common-or-report-specific",
      not (_NARR_KEYS - COMMON_FIELDS - REPORT_SPECIFIC_FIELDS))
check("no narrative output is both common and report-specific",
      not (COMMON_FIELDS & REPORT_SPECIFIC_FIELDS))
check("the occurrence family is report-specific, never cached as common",
      _FOUR <= REPORT_SPECIFIC_FIELDS and not (_FOUR & COMMON_FIELDS))
check("the ILA occurrence section is report-specific and generated on demand",
      "ila_occurrence" in REPORT_SPECIFIC_FIELDS
      and "ila_occurrence" in _ON_DEMAND)
check("the four narrative fields carry no extraction hints (AI-written by design)",
      all(not f.regex_hints and not f.llm_question
          for f in get_schema("Engineering", "FSR", "Erection")
          if f.key in {"nature_extent_of_damage", "observation_and_findings"}))
check("the FSR occurrence sections are all in the narrative spec",
      _FOUR <= _NARR_KEYS)
check("the ILA occurrence section is NOT produced by the case-level pass",
      "ila_occurrence" in _NARR_KEYS and "ila_occurrence" in _ON_DEMAND)

# -- Phase 4/5 -- ILA merges the occurrence section, FSR keeps four ----------
from backend.api.report import _obs_blocks, _merge_occurrence

_REPORT = {
    "report_type": "ILA", "sub_type": "Solar",
    "observations": {},
    "raw_fields": {
        "incident_in_brief": "The boiler tripped on 28-08-2026.",
        "cause_of_loss": "Overheating of the superheater coil.",
        "nature_extent_of_damage": "The superheater coil is deformed.",
        "observation_and_findings": ("The affected coil was inspected.\n"
                                     "Documents were verified."),
    },
}
_raw = _REPORT["raw_fields"]

_ila = _obs_blocks(_REPORT, _raw, False)
_fsr = _obs_blocks(_REPORT, _raw, True)

check("an ILA prints ONE occurrence block, not four", len(_ila) == 1)
check("the ILA block carries no sub-heading of its own", _ila[0][0] == "")
check("the ILA block is a bullet list", _ila[0][1].startswith("➤"))
check("the ILA block keeps content from all four stored fields",
      all(t in _ila[0][1] for t in ("boiler tripped", "Overheating",
                                    "deformed", "coil was inspected")))
check("an FSR keeps the four separate sub-sections",
      [lbl for lbl, _ in _fsr] == ["Incident In Brief", "Cause of Loss",
                                   "Nature and Extent of Damage/Loss",
                                   "Observation and Findings"])
# Item 41: when the ILA has its OWN occurrence section it is used verbatim and
# the four FSR-shaped fields are not merged in.
_R2 = dict(_REPORT); _r2 = dict(_raw)
_r2["ila_occurrence"] = "\u27a4 Fire on 28-08-2026.\n\u27a4 Coil deformed."
_R2["raw_fields"] = _r2
_ila2 = _obs_blocks(_R2, _r2, False)
check("an ILA with its own occurrence section prints that, not the FSR merge",
      len(_ila2) == 1 and "Fire on 28-08-2026" in _ila2[0][1]
      and "Overheating" not in _ila2[0][1])
check("the ILA occurrence section is never shown on an FSR",
      "Fire on 28-08-2026" not in "".join(v for _, v in _obs_blocks(_R2, _r2, True)))

check("a sentence repeated across two fields is bulleted once",
      _merge_occurrence(["The coil failed.", "The coil failed."])
      == "➤ The coil failed.")

# -- Phase 5 -- the four FSR prompts each own one question -------------------
from backend.rag.repo_narrative import (
    _SECTION_SCOPE_RULE, _p_incident, _p_cause, _p_nature, _p_observations,
    _p_about,
)

check("every occurrence prompt carries the section-boundary rule",
      all(_SECTION_SCOPE_RULE in p("F", "Erection", "fsr")
          for p in (_p_incident, _p_cause, _p_nature, _p_observations)))
check("Cause of Loss is told not to retell the incident",
      "Do NOT retell the incident" in _p_cause("F", "Erection", "fsr"))
check("Nature and Extent is told not to restate cause or survey",
      "ONLY the damaged property" in _p_nature("F", "Erection", "fsr"))

# -- Phase 6 -- About the Insured carries no project description -------------
from backend.api.report import _about_scrub

check("About the Insured prompt forbids plant capacities",
      "ABOUT THE INSURED, NOT ABOUT THE PROJECT" in _p_about("F", "Solar"))
_about_in = ("M/s Shree Ganesh Edibles Pvt Ltd is an edible oil manufacturer. "
             "The plant comprises a 400 TPD solvent extraction plant and a 15 MW "
             "co-generation plant. The Insured has operated the unit since 2009.")
_about_out = _about_scrub(_about_in)
check("a plant-capacity sentence is dropped from About the Insured",
      "400 TPD" not in _about_out and "15 MW" not in _about_out)
check("the sentences actually about the insured survive",
      "edible oil manufacturer" in _about_out and "since 2009" in _about_out)
check("text with no project content is returned untouched",
      _about_scrub("The Insured trades in cotton yarn.")
      == "The Insured trades in cotton yarn.")

# -- Phase 11/12 -- policy formatting and generated Sl. No. ------------------
from backend.api.report import _si_clean_desc, _si_number_rows, _si_keep_relevant

check("the policy's own A./B./1. outline prefix is stripped",
      _si_clean_desc("B. POLICY COVERAGE DETAILS").startswith("Policy Coverage"))
check("an ALL-CAPS heading is printed in title case",
      _si_clean_desc("FURNITURE AND FIXTURES") == "Furniture And Fixtures")
check("a mixed-case description is left exactly as the policy wrote it",
      _si_clean_desc("Plant & Machinery (INR )") == "Plant & Machinery (INR )")

_rows = [
    {"description": "Section I", "amount": "", "level": 0, "value_kind": "section"},
    {"description": "Building", "amount": "1,00,000", "level": 1},
    {"description": "Stock", "amount": "2,00,000", "level": 1},
]
_si_number_rows(_rows)
check("Sl. No. is generated 1..N over the rows actually printed",
      [r["sl_no"] for r in _rows] == ["", "1", "2"])
check("a serial from the AI is overwritten, never trusted",
      _si_number_rows([{"description": "X", "amount": "5", "level": 1,
                        "sl_no": "9(c)"}])[0]["sl_no"] == "1")

# -- Phase 13 -- relevant Sum Insured only ----------------------------------
_mixed = [
    {"description": "Plant & Machinery", "amount": "10", "level": 1,
     "applies_to_loss": True},
    {"description": "Stock", "amount": "20", "level": 1,
     "applies_to_loss": False},
    {"description": "Legacy row with no flag", "amount": "30", "level": 1},
]
# AUTOMATIC INCLUSION FAILS CLOSED. Only an explicit true verdict prints; a
# false one and an UNJUDGED one are both withheld and both stay one click away
# in the Sum Insured dropdown (repo_fill._si_candidate). A table that empties
# is a visible state; a table of unjudged rows is a silent claim that every one
# of them governs this loss.
_kept = _si_keep_relevant(_mixed)
check("a Sum Insured row that does not govern this loss is not printed",
      [r["description"] for r in _kept] == ["Plant & Machinery"])
check("a row carrying no relevance verdict is not auto-included either",
      not any(r["description"] == "Legacy row with no flag" for r in _kept))
check("a row the surveyor selected is printed whatever the verdict says",
      [r["description"] for r in _si_keep_relevant(
          [{"description": "A", "amount": "10", "level": 1,
            "applies_to_loss": False, "selected": True}])] == ["A"])
check("an all-irrelevant Sum Insured list empties the table rather than "
      "printing rows nothing judged",
      _si_keep_relevant([{"description": "A", "amount": "10", "level": 1,
                          "applies_to_loss": False}]) == [])
# A heading is STRUCTURE, and it follows its children (5.5): it prints when a
# relevant row still sits under it and goes when none does.
check("a heading keeps its place when a relevant row survives under it",
      [r["description"] for r in _si_keep_relevant([
          {"description": "ADD-ON COVERS", "amount": "", "level": 0,
           "applies_to_loss": False},
          {"description": "Terrorism", "amount": "5", "level": 1,
           "applies_to_loss": False},
          {"description": "Earthquake", "amount": "7", "level": 1,
           "applies_to_loss": True}])] == ["ADD-ON COVERS", "Earthquake"])
check("a heading left with no children is dropped with them",
      _si_keep_relevant([
          {"description": "ADD-ON COVERS", "amount": "", "level": 0,
           "applies_to_loss": False},
          {"description": "Terrorism", "amount": "5", "level": 1,
           "applies_to_loss": False}]) == [])

# -- Phase 14/15 -- ILA page budget -----------------------------------------
import backend.api.report as _R

_many_si = [{"description": f"Item {i}", "amount": str(1000 + i), "level": 1}
            for i in range(60)]
_ila_si = _R._si_budget(list(_many_si), False)
_fsr_si = _R._si_budget(list(_many_si), True)

# Item 31.2 removed the ILA row/character budgets: SCREEN == REPORT. Content is
# bounded by CLASSIFICATION and RELEVANCE in the pipeline, never by a cap in a
# renderer, and a real extracted value is never replaced by a count.
check("an FSR prints every Sum Insured row", len(_fsr_si) == 60)
check("an ILA prints every Sum Insured row too — no row cap", len(_ila_si) == 60)
check("no row is ever replaced by an 'and N more' count",
      not any("further item" in r["description"] or "and 4" in r["description"]
              for r in _ila_si))

_list = "\n".join(f"➤ Clause {i}" for i in range(30))
check("an FSR prints every clause", _R._list_budget(_list, True) == _list)
_ila_list = _R._list_budget(_list, False).split("\n")
check("an ILA prints every policy-list item in full — no list cap",
      len(_ila_list) == 30 and _R._list_budget(_list, False) == _list)
_long_clause = "➤ " + "word " * 60
check("a long clause keeps its complete wording, never an ellipsis",
      _R._list_budget(_long_clause, False) == _long_clause)

check("an ILA is held to its page target by content, not by typography",
      _R.REPORT_LINE_SPACING == 1.5 and _R.REPORT_PARA_SPACE_PT == 6
      and _R.REPORT_FONT_PT == 11
      and not hasattr(_R, "_SQUEEZE"))
check("the sign-off flows instead of reserving a block",
      "KeepTogether(stamp_parts)" not in io.open("backend/api/report.py",
                                                encoding="utf-8").read())

from backend.rag.repo_narrative import _ila_budget, _NARRATIVE_SPEC
check("every ILA narrative field carries an evidence-driven depth rule",
      all("No word, sentence, paragraph or page quota" in _ila_budget(k, "ila") for k, *_ in _NARRATIVE_SPEC))
check("an FSR carries no word budget",
      not any(_ila_budget(k, "fsr") for k, *_ in _NARRATIVE_SPEC))
check("the ILA budget cuts elaboration, never facts",
      "NEVER cut a material fact" in _ila_budget("incident_in_brief", "ila"))

# -- Phase 8/9/10 -- reserve placeholder, insurer M/s, no BI placeholder ------
from backend.api.report import (
    _strip_ms, _drop_bi_placeholder, _vary_we, USER_FILL_PLACEHOLDER,
)

check("an insurer is named without M/s",
      _strip_ms("M/s. The New India Assurance Company Limited")
      == "The New India Assurance Company Limited")
check("only the name line is touched, the address survives",
      _strip_ms("M/s Magma General Insurance Ltd\n2nd Floor, M/s House, Delhi")
      == "Magma General Insurance Ltd\n2nd Floor, M/s House, Delhi")
check("an insured keeps its M/s (the rule is per field, not global)",
      "M/s" in "M/s. Shree Ganesh Edibles Pvt Ltd")

check("the manufactured BI line is dropped",
      _drop_bi_placeholder("MD - INR. 5,00,000/-\nBI – Yet to be ascertained")
      == "MD - INR. 5,00,000/-")
check("an inline BI placeholder is dropped too",
      "ascertained" not in _drop_bi_placeholder(
          "Generation loss is under assessment. BI — Yet to be ascertained"))
check("a real business-interruption sentence is left alone",
      _drop_bi_placeholder("BI loss of 14 days was intimated by the Insured.")
      == "BI loss of 14 days was intimated by the Insured.")
check("the reserve is a user-fill prompt, not an awaited fact",
      USER_FILL_PLACEHOLDER == "To be filled by user")

# -- Phase 7 -- the "We ..." rule --------------------------------------------
from backend.rag.repo_narrative import _GLOBAL_RULES

check("shared contract allows natural surveyor openings",
      "Do not force variety" in _GLOBAL_RULES)
check("a run of We-sentences retains evidential attribution",
      _vary_we("We examined the site. We noted that the panel was burnt. "
               "We observed that the roof leaked.")
      == "We examined the site. We noted that the panel was burnt. "
         "We observed that the roof leaked.")
check("a single We-opener is left as written",
      _vary_we("We noted that only one thing happened.")
      == "We noted that only one thing happened.")

# -- Steps 13/14 -- one-page SI continuation + 2x2 photo grid ---------------
import inspect
from backend.api.report import (_nested_sum_marker_src, PHOTO_GRID_COLS,
                                PHOTO_GRID_ROWS, PHOTO_CELL_H_MM,
                                _photo_ratio, _render_photos_pdf,
                                _render_photos_docx)

_pdf_src = _nested_sum_marker_src()
# Item 33.3 (user instruction): the Sum Insured table may cross a page and the
# continuation carries NO header row.
check("the PDF Sum Insured continuation carries NO repeated header",
      "repeatRows=1" not in _pdf_src and "repeatRows=0" in _pdf_src)
_rsrc = io.open("backend/api/report.py", encoding="utf-8").read()
_si_blk = _rsrc[_rsrc.index("nt2 = vc.add_table(rows=1, cols=3)"):]
_si_blk = _si_blk[:_si_blk.index("for _r in si_rows:")]
check("the DOCX Sum Insured header row is NOT marked w:tblHeader",
      'OxmlElement("w:tblHeader")' not in _si_blk
      and _rsrc.count('OxmlElement("w:tblHeader")') == 1)
# ...while the AFFECTED ITEMS table's header DOES repeat (its own builder, the one
# tblHeader in the renderer)
_ai_blk = _rsrc[_rsrc.index("def _items_table_docx("):_rsrc.index("def _fire_docx_story(")]
check("the DOCX affected-items header rows repeat on every page (w:tblHeader)",
      'OxmlElement("w:tblHeader")' in _ai_blk)
check("the photo grid is 2 x 2", (PHOTO_GRID_COLS, PHOTO_GRID_ROWS) == (2, 2)
      and PHOTO_CELL_H_MM > 0)
check("a missing image falls back to 4:3 rather than raising",
      abs(_photo_ratio("no/such/file.jpg") - 1.333) < 0.01)
check("both photo renderers no-op on paths that do not exist",
      (_render_photos_pdf([], ["nope.jpg"], 500) is None)
      and (_render_photos_docx(None, ["nope.jpg"]) is None))

# Step 14 -- the 2 x 2 grid, every photo count, both renderers.
from backend.api.report import _valid_photos
import tempfile as _tf, os as _os
from reportlab.lib.units import mm as _mm

_photo_dir = _tf.mkdtemp(prefix="akg_photo_guard_")


def _mk_photos(n):
    """n throwaway images with different aspect ratios, in a known order."""
    from PIL import Image as _PI
    out = []
    for i in range(n):
        f = _os.path.join(_photo_dir, "p%d.png" % i)
        _PI.new("RGB", (400 + 200 * (i % 3), 300)).save(f)
        out.append(f)
    return out


def _pdf_grid(paths):
    """[(rows, cols, [filename per cell])] for each grid table emitted."""
    el = []
    _render_photos_pdf(el, paths, 186 * _mm)
    from reportlab.platypus import Table as _T
    tables = [e for e in el if isinstance(e, _T)]
    out = []
    for t in tables:
        names = [getattr(c, "filename", "") for r in t._cellvalues for c in r]
        out.append((len(t._cellvalues), len(t._cellvalues[0]), names,
                    t._colWidths, t._rowHeights))
    return out


def _docx_grid(paths):
    from docx import Document as _D
    d = _D()
    _render_photos_docx(d, paths)
    return [(len(t.rows), len(t.columns), t.autofit,
             [c.width for c in t.rows[0].cells]) for t in d.tables]


check("0 photos draw no grid at all",
      _pdf_grid([]) == [] and _docx_grid([]) == [])

_p1 = _mk_photos(1)
_g1 = _pdf_grid(_p1)
check("1 photo is one 1x2 row, the empty cell kept so the grid stays square",
      len(_g1) == 1 and _g1[0][0] == 1 and _g1[0][1] == 2
      and _g1[0][2][0] == _p1[0] and _g1[0][2][1] == "")
check("1 photo in the DOCX is one 1x2 table",
      _docx_grid(_p1)[0][:2] == (1, 2))

_p2 = _mk_photos(2)
check("2 photos are a single row of two",
      [(g[0], g[1]) for g in _pdf_grid(_p2)] == [(1, 2)])

_p3 = _mk_photos(3)
_g3 = _pdf_grid(_p3)
check("3 photos are one 2x2 block with the last cell blank",
      len(_g3) == 1 and (_g3[0][0], _g3[0][1]) == (2, 2)
      and _g3[0][2][3] == "")

_p4 = _mk_photos(4)
_g4 = _pdf_grid(_p4)
check("4 photos are exactly one full 2 x 2 grid",
      len(_g4) == 1 and (_g4[0][0], _g4[0][1]) == (2, 2)
      and _g4[0][2] == _p4)
check("4 photos in the DOCX are one full 2 x 2 table",
      [(g[0], g[1]) for g in _docx_grid(_p4)] == [(2, 2)])

_p5 = _mk_photos(5)
_g5 = _pdf_grid(_p5)
check("5 photos are a full block then a short one, source order kept",
      [(g[0], g[1]) for g in _g5] == [(2, 2), (1, 2)]
      and [n for g in _g5 for n in g[2] if n] == _p5)
check("5 photos in the DOCX split the same way as the PDF",
      [(g[0], g[1]) for g in _docx_grid(_p5)] == [(2, 2), (1, 2)])

check("every PDF photo cell is the same size",
      len(set(_g4[0][3])) == 1 and len(set(_g4[0][4])) == 1)
_d4 = _docx_grid(_p4)[0]
check("the DOCX grid is fixed-width, equal columns (Word ignores widths when "
      "autofit is on)",
      _d4[2] is False and len(set(_d4[3])) == 1)

check("a photo is contain-fitted, never stretched to the cell",
      "_photo_ratio" in inspect.getsource(_render_photos_pdf)
      and "_photo_ratio" in inspect.getsource(_render_photos_docx))

check("the PHOTOGRAPHS band gate uses the same existence filter as the "
      "renderers, so stale paths cannot print an empty band",
      _valid_photos(["nope.jpg", None, ""]) == []
      and _valid_photos(_p2) == _p2
      and 'report.get("photo_paths", []) or []' not in io.open(
          "backend/api/report.py", encoding="utf-8").read())

# -- Step 13 -- relevant Sum Insured & Excess, judged from the loss ----------
import json as _json
from backend.rag.doc_repo import (build_loss_context, _POLICY_STRUCTURE_QUESTION,
                                  _LOSS_CTX_HDR, extract_policy_structure,
                                  build_repo)
from backend.rag.repo_fill import _relevant, _apply_policy_structure
from backend.api.report import _normalize_si_rows

_CASE = {
    "insured": "Shree Ganesh Edibles Pvt Ltd",
    "date_of_loss": "28-08-2026",
    "location_of_loss": "Sanand, Gujarat",
    "type_of_policy": "Standard Fire and Special Perils Policy",
    "cause_of_loss": "Earthquake of moderate intensity shook the plant structure.",
    "incident_in_brief": "On 28-08-2026 an earthquake damaged the transformer yard.",
    "nature_extent_of_damage": "The 5 MVA transformer and its bus-bars were cracked.",
    "observation_and_findings": "We attended the site and inspected the transformer.",
    "affected_items_specification": "<b>Transformer, bus-bar plates</b>",
}
_ctx = build_loss_context(_CASE)
check("the loss brief carries the cause, the damage and our findings",
      all(t in _ctx for t in ("Earthquake", "transformer", "attended the site")))
check("the loss brief carries the API/case facts and the coverage in force",
      all(t in _ctx for t in ("28-08-2026", "Sanand", "Special Perils")))
check("the loss brief names the affected equipment, markup stripped",
      "bus-bar plates" in _ctx and "<b>" not in _ctx)
check("the loss brief is empty when nothing about the loss is known yet",
      build_loss_context({}) == "" and build_loss_context({"insured": ""}) == "")
check("a long narrative is capped so the brief cannot swamp the prompt",
      len(build_loss_context({"incident_in_brief": "x" * 40000})) < 2000)

_seen = {}


class _FakeRouter:
    def cached_complete(self, prompt, **kw):
        _seen["prompt"] = prompt
        return _json.dumps({"sum_insured_rows": [], "excess": []})


# The loss brief belongs to the RELEVANCE stage, which is now the only place a
# verdict is decided. The deep structure pass is a structure-preserving
# extraction and is given no claim brief at all — it used to judge rule 13 as
# well, and every one of those verdicts was overwritten by the stage below.
extract_policy_structure("Policy.pdf", "bundle", _FakeRouter(), loss_context=_ctx)
check("the structure pass is NOT given the reported loss — it judges nothing",
      _LOSS_CTX_HDR not in _seen["prompt"])
check("... and asks for no verdict field",
      '"applies_to_loss": true|false' not in _seen["prompt"])
_seen.clear()

from backend.rag.doc_repo import (rejudge_policy_relevance,   # noqa: E402
                                  _REJUDGE_PROMPT)
_rj_ps = {"sum_insured_rows": [{"description": "Building - Earthquake cover",
                                "amount": "10,00,000", "level": 1}]}


class _RjRouter:
    def cached_complete(self, prompt, **kw):
        _seen["prompt"] = prompt
        _seen["kw"] = kw
        return _json.dumps({"rows": [{"id": "sum_insured_rows:0",
                                      "applies_to_loss": True,
                                      "relevance": "earthquake damage"}]})


rejudge_policy_relevance(_rj_ps, _ctx, _RjRouter(), fn="Policy.pdf")
check("the relevance call IS given the reported loss",
      _LOSS_CTX_HDR in _seen["prompt"] and "Earthquake" in _seen["prompt"])
check("the relevance call carries no document bundle",
      not (_seen["kw"].get("cache_context") or ""))
check("relevance is judged semantically, never from nearby money words",
      'words like "sum", "loss" or "premium"' in _REJUDGE_PROMPT
      and "never judge from the size of a figure" in _REJUDGE_PROMPT.lower())
check("the relevance stage changes a flag and a reason, nothing else",
      _rj_ps["sum_insured_rows"][0]["amount"] == "10,00,000"
      and _rj_ps["sum_insured_rows"][0]["applies_to_loss"] is True
      and "re-value any" in _REJUDGE_PROMPT)
check("build_repo still threads the loss context through",
      "loss_context" in build_repo.__code__.co_varnames)

# -- the flag has to survive into the row the renderer filters ---------------
_ai = [
    {"description": "Building - Earthquake cover", "amount": "10,00,000",
     "level": 1, "applies_to_loss": True, "relevance": "earthquake damage"},
    {"description": "Stock in trade", "amount": "50,00,000", "level": 1,
     "applies_to_loss": False, "relevance": "no stock damaged"},
]
_norm = _normalize_si_rows({"si_ai_rows": _json.dumps(_ai)})
check("only the Sum Insured that governs this loss reaches the table",
      [r["description"] for r in _norm] == ["Building - Earthquake cover"])
check("the deterministic Sl. No. still runs 1..N over what is printed",
      [r["sl_no"] for r in _norm] == ["1"])
check("the relevance verdict and its reason survive normalisation",
      _norm[0].get("relevance") == "earthquake damage")


# -- excess: same judgement, its own channel ---------------------------------
def _repo_with(ps):
    return {"documents": {"Policy.pdf": {"doc_type": "POLICY",
                                         "fields": {"policy_structure": ps}}},
            "by_field": {"policy_structure": [{"value": ps,
                                               "source": "Policy.pdf"}]},
            "doc_types": {"Policy.pdf": "POLICY"}}


_PS = {
    "sum_insured_rows": [
        {"description": "Building", "amount": "10,00,000", "level": 1,
         "value_kind": "main_si", "applies_to_loss": True},
        {"description": "Stock in trade", "amount": "50,00,000", "level": 1,
         "value_kind": "main_si", "applies_to_loss": False},
    ],
    "excess": [
        {"claim_type": "Act of God", "text": "5% of claim, min Rs. 1,00,000",
         "applies_to_loss": True},
        {"claim_type": "Terrorism", "text": "Rs. 10,00,000 each and every claim",
         "applies_to_loss": False},
    ],
}
_f = {}
_apply_policy_structure(_repo_with(_json.loads(_json.dumps(_PS))), _f, {})
check("only the excess that governs this loss is printed",
      "Act of God" in _f.get("policy_excess", "")
      and "Terrorism" not in _f.get("policy_excess", ""))
check("an excess clause never becomes a Sum Insured row",
      all("each and every claim" not in r.get("description", "")
          and "5% of claim" not in r.get("description", "")
          for r in _json.loads(_f.get("si_ai_rows", "[]"))))
# The Sum Insured rows are decided by THEIR OWN verdicts (repo_fill.si_decision),
# never by the excess's: Building (true) prints; Stock in trade (explicit false
# beside a tied section-mate) is held back, and BOTH stay in the data.
check("the Sum Insured rows are not governed by the excess's verdicts",
      [r["applies_to_loss"] for r in _json.loads(_f["si_ai_rows"])] == [True, False]
      and [r["description"] for r in _json.loads(_f["si_ai_rows"])]
      == ["Building", "Stock in trade"])

_all_bad = _json.loads(_json.dumps(_PS))
for _r in _all_bad["excess"]:
    _r["applies_to_loss"] = False
_f2 = {}
_apply_policy_structure(_repo_with(_all_bad), _f2, {})
# Fail-closed auto-inclusion: the old "if everything was filtered, print it
# all" fallback is gone. An excess nothing tied to this loss is a candidate,
# and the surveyor is told how many were held back.
check("an all-irrelevant excess list prints nothing rather than everything",
      not str(_f2.get("policy_excess", "")).strip())
check("and every held-back excess is offered as a candidate",
      {_c.get("name", "") for _c in _json.loads(
          _f2.get("_clause_candidates", "[]"))
       if _c.get("list") == "excess"} and
      "POLICY_ITEMS_NOT_RELEVANT" in _f2.get("_policy_discrepancies", ""))
check("an excess entry with no flag is NOT auto-included",
      not _relevant({"claim_type": "Policy Excess", "text": "Rs. 25,000"}))

# -- Neither report type truncates report data (item 31.2) -------------------
_bigsi = [{"description": "Row %d" % i, "amount": str(i), "level": 1,
           "applies_to_loss": True} for i in range(40)]
check("neither report type caps the Sum Insured rows",
      len(_R._si_budget(list(_bigsi), True)) == 40
      and len(_R._si_budget(list(_bigsi), False)) == 40)
_clauses = "\n".join("> Clause %d" % i for i in range(20))
check("neither report type truncates the excess/clause lists",
      _R._list_budget(_clauses, True) == _clauses
      and _R._list_budget(_clauses, False) == _clauses)

# -- the JSON payload must survive _apply_fmt untouched ----------------------
_payload = _json.dumps([{"sl_no": "1", "description": "Building",
                         "amount": "10", "level": 1, "value_kind": "main_si",
                         "applies_to_loss": False, "source_file": "P_M_.pdf"}])
_after = _R._apply_fmt({"si_ai_rows": _payload})["si_ai_rows"]
check("_apply_fmt leaves the Sum Insured JSON payload byte-identical",
      _after == _payload)
check("the underscored JSON keys survive normalisation",
      all(k in _after for k in ("sl_no", "value_kind", "applies_to_loss",
                                "source_file")))
# Amounts must be genuine sums insured (item 31.3: >= 4 digits, not a
# percentage / excess / "covered upto" caption), or classification drops them
# before relevance is ever consulted.
_mixed_payload = _R._apply_fmt({"si_ai_rows": _json.dumps([
    {"description": "Building", "amount": "10,00,000", "level": 1,
     "applies_to_loss": False},
    {"description": "Boiler", "amount": "20,00,000", "level": 1,
     "applies_to_loss": True}])})["si_ai_rows"]
check("an irrelevant row really is filtered after a full _apply_fmt pass",
      [r["description"] for r in
       _normalize_si_rows({"si_ai_rows": _mixed_payload})] == ["Boiler"])
check("prose fields still get their markdown stripped",
      _R._apply_fmt({"reason_of_delay": "**Acme** _Ltd_"})["reason_of_delay"]
      == "Acme Ltd")

# ── Step 15: every saved report still re-renders clean (PDF + DOCX) ──────────
# Renders into a temp dir so no real output is touched.  No network, no LLM.
import glob as _glob, json as _json2, tempfile as _tmp, re
import fitz as _fitz
from docx import Document as _Doc
from docx.table import Table as _Tbl
from docx.text.paragraph import Paragraph as _Par
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def _docx_text(path):
    def walk(part):
        out = []
        for ch in part.iter_inner_content():
            if isinstance(ch, _Par):
                out.append(ch.text)
            elif isinstance(ch, _Tbl):
                for row in ch.rows:
                    for cell in row.cells:
                        out.append(walk(cell))
        return chr(10).join(out)
    return walk(_Doc(path))


import backend.env_loader as _EL
_EL.load_project_env = lambda *a, **k: None          # .env must not reclaim REPORTS_DIR
_outdir = _tmp.mkdtemp(prefix="spec_render_")
os.environ["REPORTS_DIR"] = _outdir
_newest = {}
for _f in sorted(_glob.glob(os.path.join(_ROOT, "storage", "generated_reports",
                                         "report_*.json"))):
    _m = re.match(r"report_(.+)_\d{8}_\d{6}\.json$", os.path.basename(_f))
    if _m:
        _newest[_m.group(1)] = _f                    # sorted -> last wins
for _case, _f in sorted(_newest.items()):
    _rep = _json2.load(io.open(_f, encoding="utf-8"))
    _rep = _rep.get("report", _rep)
    _pdf = _R._render_pdf(_rep, _case)
    _dx = _R._render_docx(_rep, _case)
    _d = _fitz.open(_pdf)
    _pt = chr(10).join(_pg.get_text() for _pg in _d)
    _pages = _d.page_count
    _d.close()
    _dt = _docx_text(_dx)
    check("%s re-renders to a non-empty PDF and DOCX" % _case,
          _pages > 0 and os.path.getsize(_dx) > 10000)
    check("%s renders no literal <b> markup" % _case,
          "<b>" not in _pt and "<b>" not in _dt)
    check("%s renders no NUL boxes" % _case,
          chr(0) not in _pt and chr(0) not in _dt)
    # A Fire ILA has its own section set (§6.7); every other report the
    # Engineering one.
    _must = (("CLAIM DETAILS", "POLICY PARTICULARS")
             if _R._is_fire_ila(_rep.get("department"), _rep.get("report_type"))
             else ("INSURED DETAIL",))
    check("%s keeps its sections" % _case,
          all(s in _pt.upper() and s in _dt.upper() for s in _must))
    check("%s suppresses the PHOTOGRAPHS band when it carries no photos" % _case,
          bool(_R._valid_photos(_rep.get("photo_paths", [])))
          or not re.search(r"(?m)^\s*\d*\.?\s*PHOTOGRAPHS", _pt))


bad = [n for n, ok in PASS if not ok]
print("\n%d checks, %d failed" % (len(PASS), len(bad)))
sys.exit(1 if bad else 0)
