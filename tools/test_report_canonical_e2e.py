"""Report Builder -> report model -> PDF + DOCX, end to end and offline.

Covers the consumer half of the canonical pass: a value the surveyor sees or
edits in the Report Builder must reach BOTH rendered formats unchanged in
meaning, in English, with canonical money and canonical list markers — and the
occurrence section each report type owns must be the one that report shows.

Every fixture is synthetic and generic (no real case, insured, insurer, policy,
project, item, amount or address). No provider call, no OCR, no embedding, no
network: the report generator runs zero AI by design, and the renderers are
called directly on a report dict.

    venv\\Scripts\\python.exe tools\\test_report_canonical_e2e.py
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
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

_checks = 0
_failed: list[str] = []


def ck(cond, msg):
    global _checks
    _checks += 1
    if not cond:
        _failed.append(msg)
        print("  FAIL:", msg)


def eq(got, want, msg):
    ck(got == want, f"{msg}: got {got!r}, want {want!r}")


from backend.rag.report_text import BULLET, SUB_BULLET, has_non_english  # noqa: E402

DASH = "—"
HI = "हिंदी"            # a Hindi word
BN = "বাংলা"            # a Bengali word

# A generic case. Every value is invented for this test.
BASE = {
    "insured": "Example Traders Private Limited\n"
               "1 Example Road, Example City - 000000",
    "insurer": "Example General Insurance Co Ltd\n"
               "2 Example Street, Example City - 000000",
    "policy_no": "EX/0000/0000/00000000",
    "type_of_policy": "Burglary Insurance Policy",
    "policy_period": "01-04-2026 to 31-03-2027",
    "date_of_loss": "24-07-2026",
    "date_of_survey": "31-07-2026",
    "location_of_loss": "Example Industrial Area, Example City",
    "affected_item_name": "Stock of trading goods",
    # Structured item evidence, grouped, with a source-script gloss and a
    # currency-marked figure — the three things the canonical layer owns.
    "affected_items_specification": (
        "<b>Cooking appliances</b>\n"
        f"{BULLET} Alpha Grill 2000 (Sandwich Griller) {DASH} 2 Nos.\n"
        f"{BULLET} Beta Induction X {DASH} 1 No.\n"
        "<b>Computer equipment</b>\n"
        f"{BULLET} Gamma Notebook (Model G7) {DASH} 1 Pc."),
    # The Builder's affected-items TABLE (the editor's key for the items above)
    "affected_items_rows": json.dumps([
        {"item": "Alpha Grill 2000", "specification": "Sandwich Griller", "quantity": "2 Nos.",
         "condition": "", "location": "", "category": "Cooking appliances"},
        {"item": "Beta Induction X", "specification": "", "quantity": "1 No.", "condition": "",
         "location": "", "category": "Cooking appliances"},
        {"item": "Gamma Notebook", "specification": "Model G7", "quantity": "1 Pc.", "condition": "",
         "location": "", "category": "Computer equipment"}]),
    # Survey particulars, security and project summary: the fields reported as
    # not reaching the editor / the report.
    "place_held_at": "Example Works, Plot 9, Example Industrial Area",
    "held_in_presence_of": "Mr. Example Person - Works Manager",
    "security_arrangement_name": "Example Security Services",
    "security_guards": "Day - 2, Night - 2",
    "cctv_detail": "6 Nos.",
    "project_description": ("The insured operates a trading and storage "
                           "facility at the risk location."),
    "co_insurance_rows": ('[{"sno": "1", "insurer": "Example General '
                          'Insurance Co Ltd", "percent": "60%"}, '
                          '{"sno": "2", "insurer": "Second Example Insurance '
                          'Ltd", "percent": "40%"}]'),
    "policy_excess": "5% of the claim amount subject to a minimum of Rs 10000/-",
    "md_intimated_loss": "335214",
    "claim_bill_amount": "412500",
    "preliminary_reserve": "1000000",
    # An ORDERED list, flattened onto one line the way extraction delivers it.
    "documents_collected": "1. Claim form  2. Invoice copies  3. Stock register",
    # A source-script gloss plus a wholly source-script sentence.
    "about_the_insured": (f"The insured is engaged in trading ({HI}). "
                          f"{BN} {BN} {BN}."),
    "ila_occurrence": "\n".join(
        f"{BULLET} Observation number {i} recorded during the survey."
        for i in range(1, 6)),
    "incident_in_brief": "The premises were found broken into.",
    "cause_of_loss": "Forcible entry through the rear shutter.",
    "nature_extent_of_damage": "Stock removed from the storage area.",
    "observation_and_findings": "The shutter lock was found cut.",
}


def _render(report_type, extra=None):
    """Render one report to PDF + DOCX in a temp folder and return the text."""
    import backend.env_loader as _el
    import fitz
    from docx import Document

    tmp = tempfile.mkdtemp()
    os.environ["REPORTS_DIR"] = tmp
    _orig = _el.load_project_env
    _el.load_project_env = lambda *a, **k: None   # .env would reclaim REPORTS_DIR
    try:
        import backend.api.report as R
        importlib.reload(R)
        raw = dict(BASE)
        raw.update(extra or {})
        rep = {"report_type": report_type, "sub_type": "Solar",
               "department": "Engineering", "case_id": "EX_TEST_0000",
               "raw_fields": R._apply_fmt(dict(raw)), "sections": {},
               "generated_at": "01-01-2026"}
        pdf = R._render_pdf(rep, "EX_TEST_0000")
        dcx = R._render_docx(rep, "EX_TEST_0000")
        ptxt = "".join(p.get_text() for p in fitz.open(pdf))
        d = Document(dcx)
        dtxt = "\n".join(p.text for p in d.paragraphs)

        def _tbl_text(tables):
            out = []
            for t in tables:
                for r in t.rows:
                    for c in r.cells:
                        out.append("\n".join(p.text for p in c.paragraphs))
                        # Nested tables (co-insurance, Sum Insured) do NOT
                        # appear in cell.text — recurse or they read as lost.
                        out.extend(_tbl_text(c.tables))
            return out

        dtxt += "\n" + "\n".join(_tbl_text(d.tables))
        return R, rep, ptxt, dtxt, d
    finally:
        _el.load_project_env = _orig


# ── 46. Report Builder -> report model: nothing disappears ──────────────────
def t_builder_to_model():
    """A value shown/edited in the editor survives the payload unchanged."""
    from views.report.payload import build as build_payload
    from views.report.context import RB
    from views.report.schema import field_sections

    import streamlit as st

    for rt in ("ILA", "FSR"):
        secs = field_sections(rt, "Solar")
        keys = [k for rows in secs.values() for k, _ in rows]
        # The real builder reads the workspace's session state. Seed it from
        # the app's OWN defaults so this suite cannot drift from the running
        # app's state contract.
        from state.session import DEFAULTS
        for k, v in DEFAULTS.items():
            st.session_state[k] = (dict(v) if isinstance(v, dict)
                                   else list(v) if isinstance(v, list)
                                   else set(v) if isinstance(v, set) else v)
        st.session_state["rb_fields"] = dict(BASE)
        st.session_state["session_id"] = "EX_TEST_0000"
        ctx = RB(dept="Engineering", rtype=rt, sub="Solar", sections=secs,
                 fields=dict(BASE), edited={})
        # Edit every field the editor exposes, exactly as the section editor
        # does (ctx.edited is what the payload is built from).
        for k in keys:
            if k in BASE:
                ctx.edited[k] = BASE[k]
        payload = build_payload(ctx, "pdf")
        mf = (payload.get("request") or {}).get("manual_fields") or {}
        for k in keys:
            if k not in BASE:
                continue
            ck(k in mf, f"{rt}: editor field {k} never reached the payload")
            got = str(mf.get(k, ""))
            # The payload may canonicalise markers/money; it must not empty a
            # field or lose its substance.
            ck(got.strip() != "", f"{rt}: {k} arrived empty in the payload")

        # The occurrence section the editor shows is the one this report owns.
        occ = [k for k, _ in secs["10. OCCURRENCE OF LOSS & OBSERVATIONS"]]
        if rt == "ILA":
            ck("ila_occurrence" in occ, "ILA editor hides its own occurrence")
            for k in ("incident_in_brief", "cause_of_loss",
                      "nature_extent_of_damage", "observation_and_findings"):
                ck(k not in occ, f"ILA editor shows the FSR field {k}")
        else:
            for k in ("incident_in_brief", "cause_of_loss",
                      "nature_extent_of_damage", "observation_and_findings"):
                ck(k in occ, f"FSR editor hides {k}")
            ck("ila_occurrence" not in occ,
               "FSR editor shows the ILA occurrence summary")

        # Co-Insurance is a policy fact and belongs to both report types.
        pol = [k for k, _ in secs["4. POLICY PARTICULARS"]]
        ck("co_insurance_rows" in pol,
           f"{rt}: Co-Insurance Details is not in the editor")


# ── 67/68/69. Both renderers carry the same canonical content ───────────────
def t_render_matrix():
    for rt in ("ILA", "FSR"):
        R, rep, ptxt, dtxt, doc = _render(rt)
        for name, txt in (("PDF", ptxt), ("DOCX", dtxt)):
            tag = f"{rt} {name}"

            # 42/43/44/41 — the fields reported as missing actually print.
            ck("Plot 9" in txt, f"{tag}: Place Held At lost")
            ck("Example Security Services" in txt,
               f"{tag}: security arrangement lost")
            ck("Day - 2" in txt or "Day-2" in txt,
               f"{tag}: security guards lost")
            ck("6 Nos." in txt, f"{tag}: CCTV detail lost")
            ck("trading and storage" in txt, f"{tag}: Project Summary lost")
            ck("60%" in txt and "40%" in txt,
               f"{tag}: Co-Insurance shares lost")
            ck("Second Example Insurance" in txt,
               f"{tag}: Co-Insurance follower lost")

            # 16-20 — item detail, grouping, quantity and unit all survive.
            ck("Alpha Grill 2000" in txt, f"{tag}: item name lost")
            ck("Sandwich Griller" in txt, f"{tag}: specification lost")
            ck("Gamma Notebook" in txt, f"{tag}: second group's item lost")
            ck("Model G7" in txt, f"{tag}: model lost")
            ck("2 Nos." in txt, f"{tag}: quantity/unit lost")
            ck("Cooking appliances" in txt, f"{tag}: grouping lost")

            # 35/36 — every rendered amount is Rs. with Indian grouping.
            # Policy Liability and Remarks are ILA-only sections BY DESIGN, so
            # the fields they carry are asserted for the ILA alone.
            if rt == "ILA":
                ck("Rs. 3,35,214" in txt, f"{tag}: intimated loss not canonical")
                ck("Rs. 10,00,000" in txt, f"{tag}: reserve not canonical")
            ck("Rs. 10,000" in txt, f"{tag}: excess minimum not canonical")
            ck(not re.search(r"(?<![\d,])335214(?![\d,])", txt),
               f"{tag}: an ungrouped amount was printed")
            ck("₹" not in txt, f"{tag}: a rupee sign was printed")
            ck(not re.search(r"\bINR\b", txt), f"{tag}: INR was printed")

            # 13/15 — English only, and nothing undisplayable.
            ck(not has_non_english(txt), f"{tag}: source-script text printed")
            ck("\x00" not in txt, f"{tag}: NUL printed")
            ck("�" not in txt, f"{tag}: replacement character printed")
            ck("engaged in trading" in txt,
               f"{tag}: the English half of a mixed value was lost")

            # 21-26/33 — canonical markers only.
            ck("➤" not in txt, f"{tag}: an arrow marker printed")
            ck(not re.search(rf"{re.escape(BULLET)}\s*\d+[.)]", txt),
               f"{tag}: a bullet and a number on the same item")
            ck("<b>" not in txt, f"{tag}: literal markup printed")

            # 25 — numbered items are separate blocks, never one inline row.
            if rt == "ILA":
                ck(re.search(r"1\.\s*Claim form", txt),
                   f"{tag}: first ordered item lost")
                ck(re.search(r"2\.\s*Invoice copies", txt),
                   f"{tag}: second ordered item lost")
                # A LINE BREAK between them is the point; only same-line
                # neighbours are "inline".
                ck(not re.search(r"Claim form[ \t]+2\.[ \t]*Invoice", txt),
                   f"{tag}: ordered items printed inline")

            # 38/39 — the two fixed sentences. The renderers wrap a long line,
            # so the sentence is matched with whitespace collapsed.
            flat = re.sub(r"\s+", " ", txt)
            ck("as per instruction received from" in flat,
               f"{tag}: preamble opening not per spec")
            ck("at the request of" not in flat,
               f"{tag}: the old preamble opening survived")
            ck("and Policy Number EX/0000/0000/00000000" in flat,
               f"{tag}: Regarding does not name the policy number in full")

        # 8/9 — the occurrence content each report type owns, and only that.
        if rt == "ILA":
            ck("Observation number 1" in ptxt,
               "ILA PDF lost its own occurrence section")
            ck("The shutter lock was found cut" not in ptxt,
               "ILA printed the FSR's Observation and Findings")
        else:
            ck("The shutter lock was found cut" in ptxt,
               "FSR PDF lost Observation and Findings")
            ck("Observation number 1" not in ptxt,
               "FSR printed the ILA occurrence summary")


# ── 69/52. Real DOCX paragraph properties, not just its text ────────────────
def t_docx_properties():
    """Inspect what Word will actually do with a list item.

    A hanging indent means: left indent > 0, first-line indent NEGATIVE and
    equal in magnitude, and a tab stop at the indent — so the marker sits in
    the gutter and every wrapped line starts under the first text character.
    """
    from docx.shared import Cm
    long_bullet = (f"{BULLET} A deliberately long bullet sentence, long enough "
                   "that Word must wrap it onto a second and a third line so "
                   "the continuation alignment is observable.")
    long_order = ("1. A deliberately long numbered sentence, long enough that "
                  "Word must wrap it onto a second and a third line so the "
                  "continuation alignment is observable.\n"
                  "2. A second numbered item, also long enough to wrap onto "
                  "another printed line in the rendered document.")
    R, rep, ptxt, dtxt, doc = _render(
        "ILA", {"documents_collected": long_order,
                "documents_requested": long_bullet})

    hung_bullet = hung_order = 0
    for p in doc.paragraphs + [c.paragraphs[i]
                               for t in doc.tables for r in t.rows
                               for c in r.cells
                               for i in range(len(c.paragraphs))]:
        txt = p.text.strip()
        if not txt:
            continue
        pf = p.paragraph_format
        is_bullet = txt.startswith(BULLET) or txt.startswith("•\t")
        is_order = bool(re.match(r"^\d{1,3}[.)][\s\t]", txt))
        if not (is_bullet or is_order):
            continue
        li = pf.left_indent
        fli = pf.first_line_indent
        if li is None or fli is None:
            continue
        if li > 0 and fli < 0 and abs(int(fli) + int(li)) < 2000:
            stops = [int(ts.position) for ts in pf.tab_stops]
            ck(any(abs(s - int(li)) < 2000 for s in stops),
               f"hanging item has no matching tab stop: {txt[:40]!r}")
            if is_order:
                hung_order += 1
            else:
                hung_bullet += 1

    ck(hung_bullet >= 1,
       "no DOCX bullet carries a hanging indent (wraps would return to margin)")
    ck(hung_order >= 1,
       "no DOCX ORDERED item carries a hanging indent — numbered wraps would "
       "return to the margin")

    # 30 — spacing comes from the shared tunables, once, for the whole document.
    normal = doc.styles["Normal"].paragraph_format
    ck(normal.line_spacing is not None, "Normal has no line spacing")
    eq(round(float(normal.line_spacing), 2), round(float(R.REPORT_LINE_SPACING), 2),
       "DOCX line spacing does not come from the shared tunable")
    ck(normal.space_after is not None, "Normal has no paragraph spacing")
    eq(int(normal.space_after.pt), int(R.REPORT_PARA_SPACE_PT),
       "DOCX paragraph spacing does not come from the shared tunable")

    # 29 — long body text is justified, short labels are not stretched.
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    cells = [c for t in doc.tables for r in t.rows for c in r.cells]
    justified = [c for c in cells
                 if any(p.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
                        for p in c.paragraphs)]
    ck(justified, "no DOCX paragraph is justified")
    for c in justified:
        # A short SINGLE-LINE value must never be stretched to the full width.
        # A short line inside a longer multi-line block is not stretched by
        # Word (justification only affects lines that actually wrap).
        body = [p.text.strip() for p in c.paragraphs if p.text.strip()]
        ck(len(body) > 1 or (body and len(body[0]) > 40),
           f"a short single-line value was justified: {body[:1]!r}")


# ── 58. Case isolation is not weakened by any of this ───────────────────────
def t_case_isolation():
    from backend.rag.field_cache import (COMMON_FIELDS, REPORT_SPECIFIC_FIELDS,
                                         load_common_fields)
    for k in ("incident_in_brief", "cause_of_loss", "nature_extent_of_damage",
              "observation_and_findings", "our_observations", "ila_occurrence"):
        ck(k in REPORT_SPECIFIC_FIELDS,
           f"{k} must be report-specific, never shared between report types")
        ck(k not in COMMON_FIELDS, f"{k} must not be a common field")
    # The cache is keyed by case reference, and the read filters report-specific
    # keys out of the common snapshot even for a cache written before the split.
    ck(load_common_fields("EX_NO_SUCH_REF_0000") == {},
       "an unknown case reference must yield nothing")

    from backend.rag.field_memory import is_rememberable
    for k in ("si_ai_rows", "policy_clauses", "type_of_policy",
              "observation_and_findings", "place_held_at", "security_guards",
              "cctv_detail", "project_description", "co_insurance_rows"):
        ck(not is_rememberable(k),
           f"{k} is case data and must never be remembered across cases")


def main():
    for fn in (t_builder_to_model, t_render_matrix, t_docx_properties,
               t_case_isolation):
        try:
            fn()
        except Exception as e:                                  # noqa: BLE001
            import traceback
            traceback.print_exc()
            _failed.append(f"{fn.__name__} raised {e!r}")
    print(f"\n{_checks} checks, {len(_failed)} failed")
    for m in _failed:
        print("  -", m)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
