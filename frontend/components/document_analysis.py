"""frontend/components/document_analysis.py — the document reader panel (DOCINT-P1).

Shows what the backend's deterministic document reader read from ONE case document: its
particulars, item rows, printed totals, the alternatives it could not choose between, what it
could not read, and which line calculations it checked. VIEW ONLY: the backend card is the one
source (GET /docint/{case}/document, no AI, no credit); nothing here parses, calculates,
selects or approves. Printed values are shown exactly as read, never re-computed; a document-
wide comparison is shown as an unverified diagnostic, never as a verification.

`build_view` is pure (no streamlit) so its contract is testable; `render` draws it.
"""
from __future__ import annotations

from typing import Any, Dict, List

import streamlit as st

from services import workspace as ws

# user words for the reader's states; pipeline vocabulary never reaches the screen
_STATE = {"COMPLETE": "All pages / sheets read", "PARTIAL": "Some pages / sheets not read",
          "UNREADABLE": "Could not be read",
          "EMPTY": "No content", "NOT_ADMITTED": "File type not read"}
_UNIT = {"EXTRACTED": "read", "EMPTY": "blank", "UNREADABLE": "not readable (no transcription available)"}
_CHECK = {"PASS": "agrees", "PASS_ROUNDED": "agrees after rounding", "MISMATCH": "does not agree",
          "NOT_CHECKABLE": "not checked"}


def _where(ref: Dict[str, Any]) -> str:
    ref = ref or {}
    parts = []
    if ref.get("sheet"):
        parts.append("sheet " + str(ref["sheet"]))
    elif ref.get("page") is not None:
        parts.append("page %s" % ref["page"])
    if ref.get("cell"):
        parts.append("cell " + str(ref["cell"]))
    elif ref.get("line") is not None:
        parts.append("line %s" % ref["line"])
    return ", ".join(parts)


def _native(fact: Dict[str, Any]) -> str:
    """P2.1: the native worksheet cell a reading was taken from, as the backend established it (or not)."""
    p = (fact or {}).get("source_provenance") or {}
    c = p.get("correspondence") or {}
    if p.get("native"):
        return ", ".join(str(n.get("address", "")) for n in p["native"]) + (
            "" if c.get("status") == "ESTABLISHED" else " (" + str(c.get("status", "")).lower() + ")")
    if p.get("candidate_native"):
        return "not established - candidates " + ", ".join(str(n.get("address", "")) for n in p["candidate_native"][:4])
    return "" if not p.get("locator_kind") else "no native cell (%s)" % str(p["locator_kind"]).lower().replace("_", " ")


def _label(key: str) -> str:
    return str(key).replace("_", " ").capitalize()


def _disposition(display: Dict[str, Any], pos: str, fact: Dict[str, Any], shown: str) -> Dict[str, Any]:
    """P2.3 consumer closure: the canonical disposition the backend computed for THIS display position
    (`backend.docint.consumer`), accepted only for the same record and the same displayed value -- never re-decided
    here. Absent or not matching: verification unavailable, never 'as printed'."""
    d = (display or {}).get(pos)
    if not d or d.get("fact_id") != fact.get("fact_id") or str(d.get("displayed")) != shown:
        return dict(confirmed=False, verification_state=None, label="verification unavailable",
                    reasons=["CANONICAL_VERIFICATION_UNAVAILABLE"], why="no canonical evidence record")
    return d


def _status(fact: Dict[str, Any], d: Dict[str, Any]) -> str:
    st_ = str(fact.get("status") or "")
    if fact.get("semantic_status") in ("UNRESOLVED", "REVIEW") or st_ == "REQUIRES_REVIEW":
        return "requires review"
    if not d.get("confirmed"):
        # the canonical evidence record does not confirm this reading: never shown as printed
        return str(d.get("label") or "verification unavailable")
    if st_ == "LAYOUT_INFERRED":
        return "inferred from layout - confirm"
    return "as printed" if st_ == "SOURCE_EXACT" else st_.lower().replace("_", " ")


def _unit_where(u: Dict[str, Any]) -> str:
    if u.get("sheet"):
        return "sheet %s" % u["sheet"] + (" (hidden)" if u.get("sheet_state") not in ("", "visible") else "")
    return "page %s" % u.get("page")


def _unit_state(u: Dict[str, Any]) -> str:
    state = _UNIT.get(u.get("status"), u.get("status"))
    if u.get("content") == "FORMULAS_ONLY":
        state = "read - formulas only"
    if u.get("encoding_status") == "UNCERTAIN":
        state += " - character encoding uncertain"
    return state


def _unit_detail(u: Dict[str, Any]) -> str:
    detail = ("%s row(s), %s filled cell(s)" % (u.get("rows"), u.get("filled_cells"))
              if u.get("rows") is not None else "%s characters" % u.get("text_chars"))
    if u.get("formulas"):
        detail += ", %s formula cell(s) (%s without a stored result)" % (u["formulas"], u.get("formulas_without_cached_value", 0))
    if u.get("encoding"):
        detail += ", decoded as %s" % u["encoding"]
    return detail


def _notices(inventory: Dict[str, Any]) -> List[str]:
    """What the backend's source inventory says qualifies the reading, in the user's words (the backend state,
    never a guess here)."""
    out = []
    for u in inventory.get("units") or []:
        where = _unit_where(u)
        if u.get("encoding_status") == "UNCERTAIN":
            out.append("The characters of %s were decoded as %s, but the file does not say which character encoding "
                       "it uses: accented or non-English text may be misread. Values containing such characters are "
                       "marked 'requires review'." % (where, u.get("encoding") or "a fallback encoding"))
        if u.get("formulas_without_cached_value"):
            out.append("%s has %s formula cell(s) whose result the file does not store: the formula text is kept and "
                       "nothing is calculated." % (where[:1].upper() + where[1:], u["formulas_without_cached_value"]))
    return out


def build_view(card: Dict[str, Any]) -> Dict[str, Any]:
    """The panel's content from one backend card, values verbatim."""
    card = card or {}
    inv = card.get("invoice") or {}
    # P2.3 consumer closure: each displayed reading's canonical disposition (GET /docint/{case}/document
    # `consumer_display`); the card's own stored status never presents a reading the evidence record does not confirm
    display = (card.get("consumer_display") or {}).get("fields") or {}
    inventory = card.get("source_inventory") or {}
    ident = card.get("identification") or {}
    out: Dict[str, Any] = dict(
        name=ident.get("name", ""),
        kind=str((card.get("classification") or {}).get("primary") or "UNRESOLVED").replace("_", " ").title(),
        state=_STATE.get(inventory.get("status"), inventory.get("status") or "Unknown"),
        units=[dict(where=_unit_where(u),
                    read=("transcribed scan" if u.get("route") == "OCR" else "digital text"),
                    state=_unit_state(u),
                    detail=_unit_detail(u))
               for u in inventory.get("units") or []],
        notices=_notices(inventory), formulas=[],
        particulars=[], alternatives=[], items=[], item_columns=[], totals=[], checks=[], limitations=[],
        header_paths=[], summary_readings=[], is_itemised=bool(inv), worksheets=[], workbook_relationships=[],
        logical_units=[], unit_readings=[], unit_relationships=[], unassigned_source=[], unverified_readings=[])
    for u in inventory.get("units") or []:
        for f in u.get("formula_cells") or []:
            stored = f.get("cached_value_available")
            out["formulas"].append(dict(where=_unit_where(u), cell=str(f.get("cell", "")), formula=str(f.get("formula", "")),
                                        stored_result=(str(f.get("cached_value")) if stored else
                                                       "not stored in the file" if stored is False else "unknown")))
    def unverified(section: str, field: str, value: str, f: Dict[str, Any], d: Dict[str, Any]) -> None:
        # the rejected interpretation stays retrievable for review, with its source and reasons
        if d.get("label") in ("source support not established", "document membership not established"):
            out["unverified_readings"].append(dict(section=section, field=field, value=value, where=_where(f.get("ref")),
                                                   status=d["label"], reason=str(d.get("why") or "")))

    for key, f in (inv.get("header") or {}).items():
        shown = str(f.get("raw_text") or f.get("value") or "")
        d = _disposition(display, "header/" + key, f, shown)
        out["particulars"].append(dict(field=_label(key), value=str(f.get("value", "")), where=_where(f.get("ref")),
                                       native=_native(f), status=_status(f, d)))
        unverified("Particulars", _label(key), str(f.get("value", "")), f, d)
    for key, facts in (inv.get("conflicts") or {}).items():
        for f in facts:
            out["alternatives"].append(dict(field=_label(key), value=str(f.get("value", "")),
                                            where=_where(f.get("ref")), basis=str(f.get("basis", ""))))
    cols: List[str] = []
    for i, ln in enumerate(inv.get("lines") or []):
        row, open_ = {"Line": str(ln.get("line_no", ""))}, {}
        for key, f in (ln.get("fields") or {}).items():
            label = _label(key)
            if label not in cols:
                cols.append(label)
            # the printed text where the source has one: never a re-formatted number
            shown = str(f.get("raw_text") or f.get("value") or "")
            d = _disposition(display, "lines/%d/%s" % (i, key), f, shown)
            if d.get("label") == "source support not established":
                # a rejected interpretation is never an established cell: its uncertainty is attached to the value
                shown = "%s (%s - %s)" % (shown, d["label"], d.get("why") or "")
            row[label] = shown
            if not d.get("confirmed"):
                open_.setdefault(str(d.get("label")), []).append(label)
            unverified("Item line %s" % ln.get("line_no", ""), label, str(f.get("raw_text") or f.get("value") or ""), f, d)
        refs = [_where(f.get("ref")) for f in (ln.get("fields") or {}).values()]
        row["Source"] = refs[0] if refs else ""
        row["Verification"] = "; ".join("%s: %s" % (k, ", ".join(v)) for k, v in open_.items()) or "as printed"
        out["items"].append(row)
    out["item_columns"] = ["Line"] + cols + ["Source", "Verification"]
    for key, f in (inv.get("totals") or {}).items():
        shown = str(f.get("raw_text") or f.get("value") or "")
        d = _disposition(display, "totals/" + key, f, shown)
        out["totals"].append(dict(field=_label(key), printed=shown,
                                  where=_where(f.get("ref")), native=_native(f), status=_status(f, d)))
        unverified("Printed totals", _label(key), shown, f, d)
    # P2.1: every printed summary reading with its value / label cells and origin; competing ones stay side by side
    for g in card.get("summary_correspondence") or []:
        for r in g.get("readings") or []:
            out["summary_readings"].append(dict(
                field=_label(str(g.get("key", "")).split(".", 1)[-1]), printed=str(r.get("printed") or r.get("value") or ""),
                value_cells=", ".join(r.get("value_cells") or []) or "not established",
                label_cells=", ".join((r.get("label_cells") or {}).get("cells") or []) or "not established",
                origin=str(r.get("origin", "")).lower(), state=str(g.get("status", "")).lower().replace("_", " ")))
    # P2.1: each column's complete header path; its meaning is a candidate, never a verified role
    for t in card.get("tables") or []:
        for col in ((t.get("quality") or {}).get("header_hierarchy") or {}).get("columns") or []:
            sem = col.get("candidate_semantics") or {}
            out["header_paths"].append(dict(
                table=str(t.get("table_id", "")), column=str(col.get("column", 0) + 1),
                path=" / ".join(col.get("path_labels") or []),
                structure=str(col.get("relationship_status", "")).lower(),
                candidate_meaning=(", ".join(sem.get("measure_candidates") or []) + (" (" + ", ".join(
                    q["qualifier"].lower() for q in sem.get("qualifier_candidates") or []) + ")"
                    if sem.get("qualifier_candidates") else "")) or "not recognised",
                note="candidate only - not verified"))
    for c in inv.get("checks") or []:
        auth = c.get("authorization") or {}
        local = auth.get("scope") == "LINE_ARITHMETIC" and auth.get("status") == "AUTHORIZED"
        out["checks"].append(dict(
            scope=str(c.get("scope", "")), check=str(c.get("check", "")),
            result=(_CHECK.get(c.get("status"), c.get("status")) if local
                    else "unverified diagnostic - not a verification"),
            detail=("expected %s, printed %s" % (c.get("expected"), c.get("stated")) if local
                    and c.get("status") in ("MISMATCH", "PASS_ROUNDED") else str(c.get("note") or "")[:160])))
    # P2.2: every worksheet (order, visibility, content, role CANDIDATES) and the workbook relationships, as the backend
    # states them -- a candidate is never shown as a decision, visibility never as relevance
    full_wb = (card.get("full_extraction") or {}).get("workbook") or {}
    for s in (full_wb.get("sheets") or (card.get("workbook") or {}).get("sheets") or []):
        role = s.get("role") if isinstance(s.get("role"), dict) else None
        roles = [c.get("role", "") for c in (role or {}).get("candidates", [])] if role else s.get("role_candidates") or []
        out["worksheets"].append(dict(
            sheet="%s. %s" % (s.get("index"), s.get("name")), visibility=str(s.get("visibility") or "visible"),
            content=str(s.get("content", "")).lower().replace("_", " "),
            regions=str(len(s.get("regions") or []) if isinstance(s.get("regions"), list) else s.get("regions", "")),
            role_candidates=", ".join(r.lower().replace("_", " ") for r in roles) or "unknown",
            note="candidates only - none selected"))
    regions = {r.get("region_id"): r for r in full_wb.get("regions") or []}
    where = lambda rid: ("%s!%s" % (regions[rid]["sheet"], regions[rid]["range"])) if rid in regions else str(rid or "")
    for r in full_wb.get("relationships") or []:
        out["workbook_relationships"].append(dict(
            relationship=str(r.get("type", "")).lower().replace("_", " "), source=where(r.get("source_region")),
            target=where(r.get("target_region")), status=str(r.get("status", "")).lower(),
            basis=str(r.get("basis", "")).lower().replace("_", " "), note="not a financial verification"))
    # P2.3: the printed documents inside the file (logical units), their own readings with membership, relationships and
    # the source no unit owns -- as the backend states them; a candidate is never shown as a decision
    lu = card.get("logical_units") or {}
    for u in lu.get("units") or []:
        out["logical_units"].append(dict(
            unit=str(u.get("ordinal")), document_type=str(u.get("document_type", "")).replace("_", " ").lower(),
            identifier=", ".join(i.get("value", "") for i in u.get("identifiers") or []) or "-",
            location=("sheet " + ", ".join(u["sheets"])) if u.get("sheets") else "page " + ", ".join(
                map(str, u.get("pages") or [])),
            boundary=str(u.get("boundary_status", "")).lower(), start=str(u.get("start_status", "")).lower(),
            end=str(u.get("end_status", "")).lower(), note=str(u.get("evidential_note") or "")))
        inv = u.get("invoice") or {}
        recs = [(k, x) for k, g in (inv.get("particulars") or {}).items() for x in g] + [
            ("%s %s" % (r.lower(), x.get("observed_attribute", "")), x) for r, g in (inv.get("parties") or {}).items()
            for x in g] + [(x.get("summary_role", "").lower().replace("_", " "), x) for x in
                           (inv.get("summary_readings") or []) + (inv.get("carry_forward") or [])]
        for k, x in recs:
            loc = x.get("locator") or {}
            shown = str(x.get("value", ""))
            # the reading is the card's canonical fact (same fact_id): its canonical disposition, never the membership
            d = _disposition(display, "units/%s/%s" % (u.get("ordinal"), x.get("fact_id")), x, shown)
            source = ("%s!%s" % (loc.get("sheet"), loc.get("cell")) if loc.get("cell") and loc.get("sheet") else
                      "page %s line %s" % (loc.get("page"), loc.get("line")))
            out["unit_readings"].append(dict(
                unit=str(u.get("ordinal")), reading=str(k).replace("_", " "), value=shown,
                membership=str(x.get("membership", "")).lower(),
                role=str(x.get("role_status", x.get("reading_role", "")) or "").lower().replace("_", " "),
                source=source,
                verification="as printed" if d.get("confirmed") else d["label"] + (
                    " - " + str(d.get("why")) if d.get("why") and d["label"] not in (
                        "verification unavailable", "not verified") else "")))
            unverified("Document %s" % u.get("ordinal"), str(k).replace("_", " "), shown,
                       dict(ref=dict(page=loc.get("page"), line=loc.get("line"), cell=loc.get("cell"),
                                     sheet=loc.get("sheet"))), d)
    for r in lu.get("relationships") or []:
        out["unit_relationships"].append(dict(
            relationship=str(r.get("kind", "")).lower().replace("_", " "), status=str(r.get("status", "")).lower(),
            source=str(r.get("from_unit") or r.get("from_region") or ""), target=str(r.get("to_unit") or
                                                                                    r.get("to_region") or ""),
            note="a candidate relationship: never a merge or a duplicate decision"))
    for x in lu.get("unassigned") or []:
        out["unassigned_source"].append(dict(
            location=("sheet %s " % x["sheet"] if x.get("sheet") else "") + "page %s" % x.get("page") + (
                " lines %s-%s" % (x["line_start"], x["line_end"]) if x.get("line_start") else ""),
            status=str(x.get("status", "")).lower(), reason=str(x.get("reason", "")).lower().replace("_", " "),
            candidates=str(len(x.get("candidates") or []))))
    out["limitations"] = [str(x) for x in (card.get("missing_unclear") or [])] + \
                         [str(x) for x in (card.get("review_points") or [])]
    return out


def _render_reading(files) -> None:
    if True:
        st.caption("What the document reader found in one document, as printed; a reading whose source support "
                   "is not established is marked so and listed for review. Nothing here is calculated for you, "
                   "approved or sent to an AI service.")
        name = st.selectbox("Document", files, key="docint_pick")
        if not st.button("Read this document", key="docint_go"):
            return
        with st.spinner("Reading the document…"):
            card = ws.document_reading(name)
        if card.get("error"):
            st.error("The document could not be read here: %s" % card["error"])
            return
        v = build_view(card)
        st.markdown("**%s** — %s · %s" % (v["name"], v["kind"], v["state"]))
        for notice in v["notices"]:
            st.warning(notice)
        if v["units"]:
            st.dataframe(v["units"], use_container_width=True, hide_index=True)
        if v["formulas"]:
            st.markdown("**Spreadsheet formulas** (as written in the file; not calculated)")
            st.dataframe(v["formulas"], use_container_width=True, hide_index=True)
        if not v["is_itemised"]:
            st.info("This document was not read as an invoice, bill or quotation; its facts remain in the case.")
        if v["particulars"]:
            st.markdown("**Particulars**")
            st.dataframe(v["particulars"], use_container_width=True, hide_index=True)
        if v["alternatives"]:
            st.markdown("**Readings the reader could not choose between** (each kept with its source)")
            st.dataframe(v["alternatives"], use_container_width=True, hide_index=True)
        if v["items"]:
            st.markdown("**Item rows**")
            st.dataframe([{c: r.get(c, "") for c in v["item_columns"]} for r in v["items"]],
                         use_container_width=True, hide_index=True)
        if v["totals"]:
            st.markdown("**Printed totals** (as printed; not verified)")
            st.dataframe(v["totals"], use_container_width=True, hide_index=True)
        if v.get("unverified_readings"):
            st.markdown("**Readings whose source support is not established** (kept for review; never an "
                        "established value)")
            st.dataframe(v["unverified_readings"], use_container_width=True, hide_index=True)
        if v.get("summary_readings"):
            st.markdown("**Where each printed total was read** (source cells; none selected)")
            st.dataframe(v["summary_readings"], use_container_width=True, hide_index=True)
        if v.get("header_paths"):
            st.markdown("**Column headings** (as structured in the file; meanings are candidates only)")
            st.dataframe(v["header_paths"], use_container_width=True, hide_index=True)
        if len(v.get("logical_units") or []) > 1 or v.get("unassigned_source"):
            st.markdown("**Documents inside this file** (boundaries as established / candidate / unresolved)")
            st.dataframe(v["logical_units"], use_container_width=True, hide_index=True)
            if v.get("unit_readings"):
                st.markdown("**Each document's own readings** (membership as the backend states it; each value with its "
                            "canonical verification)")
                st.dataframe(v["unit_readings"], use_container_width=True, hide_index=True)
            if v.get("unit_relationships"):
                st.dataframe(v["unit_relationships"], use_container_width=True, hide_index=True)
            if v.get("unassigned_source"):
                st.markdown("**Source not assigned to any document**")
                st.dataframe(v["unassigned_source"], use_container_width=True, hide_index=True)
        if v.get("worksheets"):
            st.markdown("**Worksheets** (every sheet kept; roles are candidates, visibility is not relevance)")
            st.dataframe(v["worksheets"], use_container_width=True, hide_index=True)
        if v.get("workbook_relationships"):
            st.markdown("**How the sheets and tables relate** (references and candidates; nothing calculated)")
            st.dataframe(v["workbook_relationships"], use_container_width=True, hide_index=True)
        if v["checks"]:
            st.markdown("**Calculations**")
            st.dataframe(v["checks"], use_container_width=True, hide_index=True)
        if v["limitations"]:
            st.markdown("**Not read / needs review**")
            for x in v["limitations"]:
                st.markdown("- " + x)


# ── Universal Document Analyser tabs (VIEW + INTERACTION only: every answer, comparison, register and decision is the
# backend's; nothing here parses, calculates, matches or approves) ─────────────────────────────────────────────────

def _cites(cites) -> None:
    if cites:
        st.dataframe([{k: c.get(k, "") for k in ("where", "value", "text", "fact_id")} for c in cites],
                     use_container_width=True, hide_index=True)


def _render_original(files) -> None:
    name = st.selectbox("Document", files, key="doc_ua_prev_pick")
    c1, c2 = st.columns([1, 3])
    page = c1.number_input("Page", min_value=1, value=1, step=1, key="doc_ua_prev_page")
    hl = c2.text_input("Highlight text on the page (exact words from the document)", key="doc_ua_prev_hl")
    if st.button("Show original", key="doc_ua_prev_go"):
        out = ws.docint_preview(name, page=int(page), highlight=hl)
        if out.get("error") or out.get("code"):
            st.error("%s (%s)" % (out.get("error") or "Preview not available", out.get("code") or out.get("status")))
        elif out.get("png"):
            h = out.get("headers") or {}
            st.image(out["png"], caption="%s - page %s of %s - version %s - SHA-256 %s" % (
                name, int(page), h.get("x-docint-pages", "?"), h.get("x-docint-version", ""),
                str(h.get("x-docint-sha256", ""))[:16]))
            geo = h.get("x-docint-geometry", "")
            if hl and geo == "UNAVAILABLE":
                st.info("The highlighted words were not found in this page's text layer (a scanned page has none): "
                        "no region is marked. Use the page and line reference instead.")
        else:
            sp = out.get("structured") or {}
            st.caption(sp.get("note", ""))
            for u in sp.get("units") or []:
                st.markdown("**%s**" % (("sheet " + u["sheet"]) if u.get("sheet") else "page %s" % u.get("page")))
                st.text(u.get("text", ""))
            for t in sp.get("tables") or []:
                st.markdown("Table %s" % t.get("table_id"))
                st.dataframe([[c.get("text") for c in r] for r in t.get("rows") or []], use_container_width=True)


INFO_PAGE = 500        # passages per page: bounded pages, every passage reachable (never a silent cap)


def _render_information(files) -> None:
    name = st.selectbox("Document", files, key="doc_ua_info_pick")
    if st.button("Show all information and coverage", key="doc_ua_info_go"):
        st.session_state["doc_ua_info_doc"] = name
        st.session_state["doc_ua_info_page"] = 1
    if st.session_state.get("doc_ua_info_doc") == name:
        page = int(st.session_state.get("doc_ua_info_page") or 1)
        cov = ws.docint_get("coverage", name=name)
        if cov.get("error"):
            st.error(cov["error"])
            return
        processed = all(d.get("status") != "NOT_PROCESSED" for d in cov.get("documents") or [])
        info = ws.docint_get("information", name=name, offset=(page - 1) * INFO_PAGE, limit=INFO_PAGE) if processed else {}
        if info.get("error"):
            st.error(info["error"])
            return
        for d in cov.get("documents") or []:
            (st.success if d.get("complete") else st.warning)(
                "%s: %s - %s page(s), %s worksheet(s), %s text line(s), %s table(s), %s filled cell(s). %s" % (
                    d.get("document"), d.get("status"), d.get("pages"), d.get("worksheets"), d.get("text_regions"),
                    d.get("tables"), d.get("meaningful_cells"), d.get("disclosure")))
            for x in d.get("not_read_units") or []:
                st.error("Not read: %s %s (%s)" % ("sheet" if x.get("sheet") else "page", x.get("sheet") or x.get("page"), x.get("state")))
            for x in d.get("extraction_failures") or []:
                st.error("Not processed: " + str(x))
            if d.get("unresolved_regions"):
                st.info("%s source region(s) carry figures the reader could not interpret (kept, listed below)." % d["unresolved_regions"])
                st.dataframe(d.get("unresolved_examples") or [], use_container_width=True, hide_index=True)
        if not processed:
            return
        total = int(info.get("total") or 0)
        pages = max(1, -(-total // INFO_PAGE))
        shown = info.get("passages") or []
        st.caption("Every original passage, with its exact source reference: passages %d-%d of %d (page %d of %d)." % (
            (page - 1) * INFO_PAGE + (1 if shown else 0), (page - 1) * INFO_PAGE + len(shown), total, page, pages))
        st.dataframe([{k: p.get(k, "") for k in ("kind", "page", "sheet", "line", "cell", "text", "route")}
                      for p in shown], use_container_width=True, hide_index=True)
        if pages > 1:
            c1, c2, c3 = st.columns(3)
            if c1.button("Previous page", key="doc_ua_info_prev", disabled=page <= 1):
                st.session_state["doc_ua_info_page"] = page - 1
                st.rerun()
            if c2.button("Next page", key="doc_ua_info_next", disabled=page >= pages):
                st.session_state["doc_ua_info_page"] = page + 1
                st.rerun()
            jump = c3.number_input("Go to page", min_value=1, max_value=pages, value=page, key="doc_ua_info_jump_%s" % page)
            if int(jump) != page:
                st.session_state["doc_ua_info_page"] = int(jump)
                st.rerun()
            st.info("This document has %d passages over %d pages; every page is reachable here." % (total, pages))


def _render_ask(files) -> None:
    st.caption("Answers come only from the case documents, each statement with its source. No AI service is "
               "called unless model assistance is requested AND enabled on the server; every answer states the mode that "
               "ran. Where the documents disagree both readings are shown; arithmetic is diagnostic only.")
    q = st.text_input("Question", key="doc_ua_q")
    scope = st.multiselect("Limit to documents (optional)", files, key="doc_ua_q_docs")
    assist = st.checkbox("Request a model-assisted answer (used only if enabled on the server)", key="doc_ua_assist")
    if st.button("Ask", key="doc_ua_ask") and q.strip():
        out = ws.docint_ask(q, scope, st.session_state.get("doc_ua_ctx"), assisted=assist)
        if out.get("error"):
            st.error(out["error"])
            return
        st.session_state["doc_ua_ctx"] = out.get("context")
        st.session_state.setdefault("doc_ua_turns", []).append(out)
    for out in reversed(st.session_state.get("doc_ua_turns") or []):
        st.markdown("**Q:** %s" % out.get("question"))
        a = out.get("assisted") or {}
        st.markdown("*%s* - mode: %s%s" % (str(out.get("status", "")).replace("_", " ").lower(), out.get("mode", ""),
                                            "" if not a else " (model %s%s)" % ("called" if a.get("invoked") else "NOT called",
                                                                               ": " + a["reason"] if a.get("reason") else "")))
        st.text(out.get("answer", ""))
        _cites(out.get("citations"))


def _render_compare(files) -> None:
    pick = st.multiselect("Documents to compare (none = the whole case)", files, key="doc_ua_cmp_docs")
    if st.button("Compare", key="doc_ua_cmp_go"):
        r = ws.docint_get("compare", docs=",".join(pick))
        if r.get("error"):
            st.error(r["error"])
            return
        st.caption((r.get("authority") or {}).get("note", ""))
        rows = [dict(field=f["field"], status=f["status"], difference=f.get("difference") or "",
                     values="; ".join("%s = %s [%s]" % (v.get("document"), v.get("value"), v.get("where")) for v in f["values"]))
                for f in r.get("fields") or []]
        if rows:
            st.markdown("**Fields**")
            st.dataframe(rows, use_container_width=True, hide_index=True)
        for ic in r.get("items") or []:
            st.markdown("**Items: %s vs %s**" % (ic["document_a"], ic["document_b"]))
            st.dataframe([dict(match=m["match"], item=(m.get("item_a") or {}).get("value"), field=fd.get("column") or fd["field"],
                               status=fd["status"], difference=fd.get("difference") or "",
                               values="; ".join("%s [%s]" % (v.get("value"), v.get("where")) for v in fd["values"] if isinstance(v, dict)))
                          for m in ic["matched"] for fd in m["fields"]], use_container_width=True, hide_index=True)
            un = [dict(item=(u["item"] or {}).get("value"), status=u["status"], missing_from=u["other_document"],
                       found_in_text_at="; ".join(x["where"] for x in u["found_at"])) for side in ("unmatched_a", "unmatched_b")
                  for u in ic[side]]
            if un:
                st.dataframe(un, use_container_width=True, hide_index=True)
        if r.get("shared_identifiers"):
            st.markdown("**Identifiers printed in more than one document**")
            st.dataframe([dict(identifier=k, where="; ".join(x["where"] for x in v)) for k, v in r["shared_identifiers"].items()],
                         use_container_width=True, hide_index=True)
        for w in r.get("within_document") or []:
            st.markdown("**%s - columns side by side**" % w["document"])
            st.dataframe([dict(parameter=x["parameter"], status=x["status"], values="; ".join(
                "%s = %s" % (v["column"], v["value"]) for v in x["values"])) for x in w["rows"]], use_container_width=True, hide_index=True)
    if st.button("Chronology of dated readings", key="doc_ua_chrono"):
        ev = ws.docint_get("chronology").get("events") or []
        st.dataframe(ev, use_container_width=True, hide_index=True)


def _render_registers(files) -> None:
    if st.button("Read stock / transaction registers", key="doc_ua_reg_go"):
        r = ws.docint_get("transactions")
        if r.get("error"):
            st.error(r["error"])
            return
        regs = r.get("registers") or []
        if not regs:
            st.info("No stock or transaction register was recognised in the case documents.")
        for g in regs:
            st.markdown("**%s - %s** (%s)" % (g["document"], g["register_type"].replace("_", " ").lower(),
                                            g.get("sheet") or "page %s" % g.get("page")))
            st.caption("Columns (header wording only): %s. Checks are diagnostic: never an authorised finding." % ", ".join(
                "%s = %s" % kv for kv in g["columns"].items()))
            st.dataframe([dict(row=x["row"], kind=x["kind"], **{k: v.get("raw_text") or v["state"].lower() for k, v in x["cells"].items()},
                               check="; ".join("%s %s" % (c["check"].lower(), c["status"].lower()) for c in x["checks"]))
                          for x in g["rows"]], use_container_width=True, hide_index=True)
            if g.get("column_totals"):
                st.dataframe(g["column_totals"], use_container_width=True, hide_index=True)
    if st.button("Trace movements across documents (PO / invoice / challan / gate pass / GRN / issue voucher)",
                 key="doc_ua_links_go"):
        lk = ws.docint_get("links")
        if lk.get("error"):
            st.error(lk["error"])
            return
        st.caption(lk.get("note", ""))
        for title, rows in (("Links (a printed reference)", [dict(source=e["from_document"], kind=e["from_kind"], refers_to=e["to_document"],
                                                                 reference=e["reference"], where=e["where"], quantity_differences="; ".join(
                                                                     "%s %s (%s)" % (q["item"], q["status"].lower(), q["difference"]) for q in e["quantity_differences"]))
                                                            for e in lk.get("edges") or []]),
                            ("Register rows and their supporting documents", lk.get("register_links") or []),
                            ("References printed but not in the case", lk.get("referenced_but_absent") or []),
                            ("Duplicates", lk.get("duplicates") or []), ("Unmatched transactions", lk.get("unmatched") or []),
                            ("Register reconciliation with documented movements", lk.get("reconciliation") or [])):
            if rows:
                st.markdown("**%s**" % title)
                st.dataframe([{k: (v if isinstance(v, (str, int, float)) or v is None else str(v)) for k, v in r.items()}
                              for r in rows], use_container_width=True, hide_index=True)


def _render_families(files) -> None:
    st.caption("Readings by document family - policy schedule and wording (clause tree, endorsement effects as "
               "candidates), incidents (dates by role, reported vs observed), operating records (zero vs missing), "
               "engineering reports - each value as printed with its source. Nothing is decided or corrected.")
    pick = st.selectbox("Document (or the whole case)", ["(whole case)"] + files, key="doc_ua_fam_pick")
    if st.button("Read document families", key="doc_ua_fam_go"):
        r = ws.docint_get("families", name="" if pick == "(whole case)" else pick)
        if r.get("error"):
            st.error(r["error"])
            return
        for d in r.get("documents") or []:
            if not (d.get("families") or d.get("form_readings") or d.get("ocr_consistency")):
                continue
            st.markdown("**%s** - %s" % (d["document"], ", ".join(d.get("families") or []) or "form / OCR readings"))
            p = d.get("policy")
            if p:
                st.dataframe([dict(field=k, value=v["value"], where=v["where"]) for k, vs in p["fields"].items() for v in vs],
                             use_container_width=True, hide_index=True)
                st.dataframe([dict(kind=c["kind"], number=c["number"], title=c["title"], parent=c.get("parent") or "",
                                   wording=c["wording"], where=c["where"]) for c in p["clauses"]], use_container_width=True, hide_index=True)
                if p.get("endorsement_effects"):
                    st.dataframe([dict(effects="/".join(e["effects"]), wording=e["wording"], where=e["where"])
                                  for e in p["endorsement_effects"]], use_container_width=True, hide_index=True)
            i = d.get("incident")
            if i:
                st.dataframe([dict(role=e["role"], date=e["date"], time=e.get("time") or "", where=e["where"]) for e in i["events"]],
                             use_container_width=True, hide_index=True)
                st.dataframe([dict(kind=k, text=x["text"], where=x["where"]) for k in ("observations", "reported_statements")
                              for x in i[k]], use_container_width=True, hide_index=True)
            for t in d.get("technical_records") or []:
                st.dataframe([{k: x.get(k) for k in ("equipment", "date", "column", "reading", "state", "status", "fault",
                                                     "downtime", "where")} for x in t["readings"]], use_container_width=True, hide_index=True)
            e = d.get("engineering")
            if e:
                st.dataframe([dict(attribute=k, value=v["value"], where=v["where"]) for k, vs in e["attributes"].items() for v in vs],
                             use_container_width=True, hide_index=True)
            for f in d.get("form_readings") or []:
                st.write("- %s: %s (%s)" % (f.get("label") or f["kind"], f["value"], f["status"]))
            for c in d.get("ocr_consistency") or []:
                (st.warning if c.get("status") == "DOES_NOT_RECONCILE" else st.info)(
                    "Scanned table %s: %s (rows %s, printed total %s). %s" % (c["table_id"], c["status"], c.get("sum_of_rows"),
                                                                             c.get("stated_total"), c.get("consequence", "")))
        for x in r.get("identifier_candidates") or []:
            st.info("OCR reading '%s' [%s] - alternative candidate '%s' [%s] (%d edit(s)); not a correction." % (
                x["read_as"], x["ocr_source"]["where"], x["candidate"], x["candidate_source"]["where"], x["edit_distance"]))


def _render_review(files) -> None:
    st.caption("Record your decision on a reading. The original document and its reading are never changed; a "
               "correction is stored as your own entry (manual), with your reason. Accepting a reading does not "
               "approve any amount, coverage or report.")
    token = st.text_input("Reviewer token", type="password", key="doc_ua_rev_token")
    name = st.selectbox("Document", files, key="doc_ua_rev_pick")
    if st.button("Load readings", key="doc_ua_rev_load"):
        st.session_state["doc_ua_rev_card"] = ws.document_reading(name)
        st.session_state["doc_ua_rev_proj"] = ws.docint_get("review")
    card = st.session_state.get("doc_ua_rev_card") or {}
    proj = st.session_state.get("doc_ua_rev_proj") or {}
    facts = card.get("evidence_facts") or []
    if card.get("error"):
        st.error(card["error"])
        return
    if not facts:
        return
    targets = {t["target"].get("fact_id"): t for t in (proj.get("targets") or {}).values()}
    labels = ["%s = %s  [%s]" % (f["fact_key"].replace("docint.", ""), f.get("value"), f.get("verification_state")) for f in facts]
    i = st.selectbox("Reading", range(len(facts)), format_func=lambda k: labels[k], key="doc_ua_rev_fact")
    f = facts[i]
    t = targets.get(f["fact_id"]) or {}
    st.json(dict(original_reading=f.get("raw_text"), normalized=f.get("normalized_value"), locator=f.get("locator"),
                 verification_state=f.get("verification_state"), source_role=f.get("source_role"),
                 conflict_group=f.get("conflict_group"), current_decision=t.get("effective_action", "NO_DECISION"),
                 decision_state=t.get("state"), stale_reasons=t.get("stale_reasons")), expanded=False)
    action = st.selectbox("Decision", ["ACCEPT", "CORRECT", "REJECT", "REVIEW_NEEDED", "WITHDRAW"], key="doc_ua_rev_action")
    corrected = st.text_input("Corrected value", key="doc_ua_rev_value") if action == "CORRECT" else ""
    reason = st.text_input("Reason", key="doc_ua_rev_reason")
    if st.button("Record decision", key="doc_ua_rev_go"):
        import uuid
        out = ws.docint_review_submit(dict(
            target=dict(document=card["identification"]["name"], document_version_id=card.get("document_version_id"),
                        original_hash=card["identification"]["sha256"], fact_id=f["fact_id"]),
            action=action, corrected=dict(value=corrected) if action == "CORRECT" else None, reason=reason,
            expected_token=t.get("token", "NO_DECISION"), displayed_value=f.get("value"),
            effective_state=f.get("verification_state"), request_id=str(uuid.uuid4())), token)
        if out.get("error") or out.get("code"):
            st.error("Not recorded: %s (%s)" % (out.get("error"), out.get("code")))
        else:
            st.success("Recorded as %s by %s." % (out["event"]["action"], out["event"]["actor_id"]))
            st.session_state["doc_ua_rev_proj"] = ws.docint_get("review")
    hist = proj.get("history") or []
    if hist:
        st.markdown("**Decision history** (append-only)")
        st.dataframe([dict(time=e["time"], actor=e["actor_id"], action=e["action"], document=e["target"]["document"],
                           reading=e["target"].get("original_value"), corrected=(e.get("corrected") or {}).get("value", ""),
                           reason=e["reason"]) for e in hist], use_container_width=True, hide_index=True)


def render() -> None:
    files = [f.get("name", "") for f in (st.session_state.files or []) if f.get("name")]
    if not files:
        return
    with st.expander("Document Analyser - read, see the original, ask, compare and review", expanded=False):
        tabs = st.tabs(["Reading", "Original", "All information", "Ask the documents", "Compare", "Registers", "Families",
                        "Review"])
        for tab, fn in zip(tabs, (_render_reading, _render_original, _render_information, _render_ask, _render_compare,
                                  _render_registers, _render_families, _render_review)):
            with tab:
                fn(files)
