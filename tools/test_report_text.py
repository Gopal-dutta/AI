"""Canonical report-text contract — money, lists, English.

Offline, deterministic, no provider call, no real case value. Every fixture
here is synthetic and generic: this suite proves the SHARED layer behaves, so
the behaviour is the same for every case, insured, insurer, document, language,
loss type, report type and renderer.

    venv\\Scripts\\python.exe tools\\test_report_text.py
"""
from __future__ import annotations

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


from backend.rag.report_text import (                                  # noqa: E402
    BULLET, SUB_BULLET, fmt_money, group_inr, money_in_text,
    normalize_list_text, parse_list, is_list_text, to_english_text,
    canonical_report_text, has_non_english,
)


# ── 54. MONEY ───────────────────────────────────────────────────────────────
def t_money():
    # Indian grouping, "Rs. " prefix, whole rupees lose the .00 tail.
    eq(fmt_money("335214"), "Rs. 3,35,214", "bare integer")
    eq(fmt_money("335214.00"), "Rs. 3,35,214", "whole rupees drop .00")
    eq(fmt_money("1414343.43"), "Rs. 14,14,343.43", "paise kept")
    eq(fmt_money("1000000"), "Rs. 10,00,000", "lakh grouping")
    eq(fmt_money(1000000), "Rs. 10,00,000", "int input")
    eq(fmt_money(1414343.43), "Rs. 14,14,343.43", "float input")
    eq(fmt_money("0"), "Rs. 0", "zero is an amount")
    eq(fmt_money(""), "", "blank stays blank")
    eq(fmt_money(None), "", "None stays blank")

    # Every currency form converges on one output.
    for src in ("₹3,35,214", "INR 3,35,214", "Rs 3,35,214",
                "Rs. 3,35,214", "rs.3,35,214", "₹ 335214"):
        eq(fmt_money(src), "Rs. 3,35,214", f"currency form {src!r}")

    # Idempotent — the layer runs at more than one choke point.
    eq(fmt_money(fmt_money("335214")), "Rs. 3,35,214", "money idempotent")

    # A wrongly grouped figure is regrouped, never trusted blindly.
    eq(fmt_money("3,352,14"), "Rs. 3,35,214", "regroups western grouping")
    eq(group_inr("12345678"), "1,23,45,678", "crore grouping")

    # PROSE is not an amount: the marked figures inside it are normalised and
    # the condition itself is untouched.
    got = fmt_money("5% of the claim amount subject to a minimum of Rs 50000")
    eq(got, "5% of the claim amount subject to a minimum of Rs. 50,000",
       "formula keeps its wording")
    ck("5%" in got, "a percentage survived")

    # An UNMARKED number is never given a currency: it may be a count, a
    # capacity or a quantity.
    for plain in ("4 panels", "1500 metres", "7 Days of Standard Gross Profit",
                  "Capacity 250 MW", "18 Nos."):
        eq(money_in_text(plain), plain, f"unmarked number untouched: {plain!r}")

    # Policy wording that is not a figure passes through.
    for wording in ("N/A", "Not Covered", "Nil", "As per Policy"):
        eq(fmt_money(wording), wording, f"wording kept: {wording!r}")


# ── 51/23/24/25/26/27. LISTS ────────────────────────────────────────────────
def t_lists():
    # 33: a bullet is a bullet — no arrow markers anywhere.
    eq(normalize_list_text("➤ Alpha\n➤ Beta"),
       f"{BULLET} Alpha\n{BULLET} Beta", "arrows become bullets")
    for glyph in ("●", "▪", "○", "►", "‣", "∙"):
        eq(normalize_list_text(f"{glyph} Alpha\n{glyph} Beta"),
           f"{BULLET} Alpha\n{BULLET} Beta", f"glyph {glyph!r} normalised")

    # 23/26: never a bullet AND a number on the same item.
    eq(normalize_list_text("• 1. First\n• 2. Second"),
       "1. First\n2. Second", "bullet+number deduplicated")
    eq(normalize_list_text("➤ 1. First"), "1. First",
       "arrow+number deduplicated")

    # 24: meaningful source numbering is PRESERVED, not replaced by bullets.
    src = "1. First point\n2. Second point\n3. Third point"
    eq(normalize_list_text(src), src, "ordered list preserved")
    ck(BULLET not in normalize_list_text(src),
       "no bullet was added to an ordered list")

    # 25: numbered items are separate blocks, never one inline row.
    eq(normalize_list_text("1. First  2. Second  3. Third"),
       "1. First\n2. Second\n3. Third", "inline ordered run split")
    eq(normalize_list_text("• Alpha • Beta • Gamma"),
       f"{BULLET} Alpha\n{BULLET} Beta\n{BULLET} Gamma",
       "inline bullet run split")

    # 27: nesting survives, and a sub-item is its own level.
    eq(normalize_list_text("• Parent\n    • Child"),
       f"{BULLET} Parent\n{SUB_BULLET} Child", "indent implies nesting")
    eq(normalize_list_text(f"{BULLET} Parent\n{SUB_BULLET} Child"),
       f"{BULLET} Parent\n{SUB_BULLET} Child", "sub-bullet glyph kept")

    items = parse_list(f"{BULLET} Parent\n{SUB_BULLET} Child")
    eq([i.level for i in items], [1, 2], "explicit levels")
    eq([i.kind for i in items], ["bullet", "bullet"], "explicit kinds")
    eq([i.kind for i in parse_list("1. one")], ["ordered"], "ordered kind")
    eq(parse_list("1. one")[0].marker, "1.", "source marker preserved")

    # Other source marker shapes.
    for src in ("a. Alpha", "a) Alpha", "(1) Alpha", "iv. Alpha", "1) Alpha"):
        eq(parse_list(src)[0].kind, "ordered", f"ordered shape {src!r}")

    # Plain prose is NOT a list and is never given a marker.
    eq(normalize_list_text("A single plain sentence."),
       "A single plain sentence.", "prose untouched")
    para = "First sentence here.\nSecond line of the same paragraph."
    eq(normalize_list_text(para), para, "multi-line prose untouched")
    ck(not is_list_text(para), "prose is not a list")
    ck(is_list_text(f"{BULLET} x"), "a bullet is a list")
    ck(is_list_text("1. x"), "an ordered item is a list")

    # A heading line inside a list keeps NO marker (a heading is not an item).
    got = normalize_list_text(f"<b>Category A</b>\n{BULLET} Alpha")
    ck(got.splitlines()[0] == "<b>Category A</b>", f"heading kept bare: {got!r}")

    # Idempotent at every choke point.
    once = normalize_list_text("➤ 1. First  2. Second\n   ● Child")
    eq(normalize_list_text(once), once, "list normalisation idempotent")


# ── 50/13/14/15. ENGLISH ────────────────────────────────────────────────────
def t_english():
    HI = "कॉपर की पत्तियां"   # Hindi words
    BN = "কপার পাত"                                             # Bengali words
    AS = "তামৰ পাত"                                             # Assamese words

    # A source-script GLOSS beside English is dropped: the English already
    # carries the fact, so nothing is lost and nothing is invented.
    eq(to_english_text(f"Copper bus-bar plates ({HI})"),
       "Copper bus-bar plates", "Hindi gloss dropped")
    eq(to_english_text(f"Copper sheet [{BN}]"),
       "Copper sheet", "Bengali gloss dropped")

    # A wholly source-script SENTENCE is omitted, never guessed at.
    got = to_english_text(f"The godown shutter was cut open. {HI} {HI}.")
    eq(got, "The godown shutter was cut open.", "script sentence omitted")
    ck(not has_non_english(got), "no source script left in the value")

    # Mixed-language lines: the English survives line by line.
    got = to_english_text(f"Panel damaged.\n{AS}\nCable stolen.")
    ck("Panel damaged." in got and "Cable stolen." in got,
       f"English lines survived: {got!r}")
    ck(not has_non_english(got), "no Assamese left")

    # 14: IDENTIFIERS are preserved verbatim, script and all.
    for ident in ("OG-26-1113-4010-00000272", "EX/0000/0000/00000000",
                  "22AAAAA0000A1Z5", "surveyor@example.com", "MODEL-XT9000"):
        got = to_english_text(f"{ident} {HI}")
        ck(ident in got, f"identifier lost: {ident}")

    # English input is returned byte-identical (no gratuitous rewriting).
    for eng in ("plain english value", "Rs. 3,35,214",
                f"{BULLET} Alpha\n{BULLET} Beta", "M/s. Example Works Pvt Ltd"):
        eq(to_english_text(eng), eng, f"English untouched: {eng!r}")

    # 15: nothing undisplayable survives — no replacement char, no NUL, no
    # control character, no soft hyphen, no bidi mark.
    dirty = "bad�char\x00 and­ more‏ " + HI
    got = to_english_text(dirty)
    for bad in ("�", "\x00", "­", "‏"):
        ck(bad not in got, f"undisplayable char survived: {bad!r}")
    ck("bad" in got and "char" in got, f"English text lost: {got!r}")

    eq(to_english_text(""), "", "blank")
    eq(to_english_text(None), None, "None passes through")

    # Idempotent.
    once = to_english_text(f"Copper plates ({HI}). {HI}. Cable stolen.")
    eq(to_english_text(once), once, "English normalisation idempotent")


# ── The single entry point every report-data writer calls ───────────────────
def t_canonical():
    HI = "हिंदी वाक्य"
    src = (f"➤ Copper plates ({HI}) valued at ₹335214\n"
           f"➤ 1. Cable  2. Conduit")
    got = canonical_report_text(src)
    ck(not has_non_english(got), f"source script survived: {got!r}")
    ck("Rs. 3,35,214" in got, f"money not canonical: {got!r}")
    ck("➤" not in got, f"arrow survived: {got!r}")
    lines = got.splitlines()
    ck(lines[0].startswith(BULLET), f"first item not a bullet: {lines!r}")
    ck(any(l.startswith("1.") for l in lines) and
       any(l.startswith("2.") for l in lines),
       f"ordered items not split: {lines!r}")
    ck(not any(l.startswith(f"{BULLET} 1.") for l in lines),
       f"bullet+number survived: {lines!r}")
    eq(canonical_report_text(got), got, "canonical pass is idempotent")
    eq(canonical_report_text(""), "", "blank")


# ── The shared layer is reachable from the renderers' own choke point ───────
def t_wired():
    src = io.open("backend/api/report.py", encoding="utf-8").read()
    ck("from backend.rag.report_text import" in src,
       "report.py does not import the canonical layer")
    for fn in ("normalize_list_text(", "money_in_text(", "to_english_text("):
        ck(fn in src, f"report.py never calls {fn}")
    ck("fmt_money(v)" in src, "_apply_fmt does not use the one money formatter")

    pre = io.open("backend/rag/report_prefetch.py", encoding="utf-8").read()
    ck("canonical_report_text(v)" in pre,
       "the prefetch write choke point does not canonicalise report data")

    # No emitter writes a non-canonical marker any more.
    for path in ("backend/rag/repo_fill.py", "backend/rag/repo_narrative.py"):
        body = io.open(path, encoding="utf-8").read()
        ck('f"➤ ' not in body and '"➤ " +' not in body,
           f"{path} still emits an arrow marker")

    # Both renderers ask ONE predicate what a list line is.
    ck(src.count("_is_marker_line(") >= 6,
       "renderer dispatch sites do not share the list predicate")
    ck("_list_marker(" in src, "no shared marker resolver")


# ── 52. Hanging indent / 29. justification, in the real renderers ───────────
def t_hanging_indent():
    """A wrapped line starts under the first CHARACTER of the item text.

    In the PDF that means the marker is reportlab `bulletText` (drawn outside
    the text body at bulletIndent) and every text line sits at leftIndent. In
    the DOCX it means a negative first-line indent plus a tab stop at the same
    width. Proven by inspecting what the renderers build, for a bullet AND for
    an ordered item — the ordered case had no hanging indent at all before.
    """
    import backend.api.report as R

    long_bullet = (f"{BULLET} A long bullet sentence that is easily long "
                   "enough to wrap onto a second and a third printed line.")
    long_number = ("1. A long numbered sentence that is easily long enough to "
                   "wrap onto a second and a third printed line.")

    src = io.open("backend/api/report.py", encoding="utf-8").read()
    # PDF: the marker leaves the text body, for both kinds.
    ck('bulletText="•"' in src, "PDF bullet is not drawn as bulletText")
    ck("bulletText=_mk" in src,
       "PDF ordered marker is not drawn as bulletText (no hanging indent)")
    ck("firstLineIndent=0" in src,
       "PDF list style still carries a first-line indent")
    # DOCX: negative first line + a tab stop of the same width, both kinds.
    ck("pf.first_line_indent = Cm(-indent_cm)" in src,
       "DOCX list item has no hanging indent")
    ck("pf.tab_stops.add_tab_stop(Cm(indent_cm))" in src,
       "DOCX hanging indent has no matching tab stop")
    ck('_mk + "\\t"' in src,
       "DOCX ordered marker is not followed by the hanging tab")
    ck("_kind == \"ordered\"" in src,
       "the DOCX list helper does not recognise an ordered item")

    # The predicate the dispatch sites use really does accept both kinds, so
    # both reach the hanging-indent path at all.
    ck(R._is_marker_line(long_bullet), "a bullet line is not recognised")
    ck(R._is_marker_line(long_number),
       "an ordered line is not recognised (it would lose its hanging indent)")
    ck(R._is_marker_line(f"{SUB_BULLET} child"), "a sub-bullet is not recognised")
    ck(not R._is_marker_line("Plain prose line."), "prose read as a list item")
    ck(R._is_marker_line("<b>1. Bold numbered</b>"),
       "markup hid the marker from the renderer")
    eq(R._list_marker(long_number)[1], "1.", "wrong marker resolved")
    eq(R._list_marker(long_bullet)[1], BULLET, "wrong bullet resolved")
    ck(R._multi_items(f"{BULLET} a\n{BULLET} b"), "two bullets not seen")
    ck(R._multi_items("1. a\n2. b"), "two ordered items not seen")
    ck(not R._multi_items("1. only one"), "one item read as many")


# ── 30/53. One spacing rule, not per-field hacks ────────────────────────────
def t_spacing():
    src = io.open("backend/api/report.py", encoding="utf-8").read()
    # The typography tunables are single sources of truth consumed by BOTH
    # renderers; spacing is not set per field.
    import re as _re
    for name in ("REPORT_FONT_PT", "REPORT_LINE_SPACING", "REPORT_PARA_SPACE_PT"):
        ck(_re.search(rf"^{name}\s*=", src, _re.M) is not None,
           f"{name} is not defined once")
    ck("line_spacing = REPORT_LINE_SPACING" in src or
       "line_spacing=REPORT_LINE_SPACING" in src,
       "DOCX line spacing does not come from the shared tunable")
    ck("REPORT_PARA_SPACE_PT" in src, "paragraph spacing tunable unused")


def main():
    for fn in (t_money, t_lists, t_english, t_canonical, t_wired,
               t_hanging_indent, t_spacing):
        fn()
    print(f"\n{_checks} checks, {len(_failed)} failed")
    if _failed:
        for m in _failed:
            print("  -", m)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
