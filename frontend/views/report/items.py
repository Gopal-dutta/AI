"""views/report/items.py — the AFFECTED ITEMS table in the Report Builder.

VIEW + INTERACTION + STATE only. `affected_items_rows` is a STRUCTURED field
(JSON rows, the backend's affected_items model). The surveyor sees a table of
plain cells -- never the JSON -- and may edit any cell, add a row or remove one.
The row dict is kept whole (category, source_document ...), so an edited cell
changes THAT record and the report prints the same record: SCREEN == REPORT.
The report decides which columns print from the data (a column nobody filled
does not print); the Builder always offers the four editable cells.
"""
from __future__ import annotations

import json
import copy

import streamlit as st

from services import workspace as ws

KEY = "affected_items_rows"
# (row field, heading) -- the backend's column headings, without S. No.
CELLS = (("item", "Affected Item"), ("specification", "Specification / Particulars"),
         ("quantity", "Quantity / Extent"), ("condition", "Observed Condition / Damage"))
_WIDTHS = [3.2, 3.6, 1.8, 2.4, 1.0]


def rows_of(raw) -> list:
    """The row dicts of the field; [] for anything else. Pure."""
    try:
        rows = json.loads(raw) if str(raw or "").strip() else []
    except (TypeError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def view(raw) -> list:
    """[(S. No., item, specification, quantity, condition)] as the surveyor sees
    them -- plain values, no JSON. Pure, so the no-JSON contract is testable."""
    result = []
    for i, row in enumerate(rows_of(raw)):
        result.append((str(i + 1),) + tuple(str(row.get(f) or "") for f, _ in CELLS))
        for j, child in enumerate(source_view(row)):
            result.append((f"{i + 1}.{j + 1}",) + tuple(str(child.get(f) or "") for f, _ in CELLS))
    return result


def source_view(row) -> list:
    """Effective child cells; originals/provenance remain immutable in source_rows."""
    edits = row.get("source_row_edits") or {}
    result = []
    for i, original in enumerate(row.get("source_rows") or []):
        if not isinstance(original, dict):
            continue
        identity = str(original.get("row_id") or f"source-position-{i}")
        child = dict(original)
        child.update({k: v for k, v in (edits.get(identity) or {}).items()
                      if k in dict(CELLS) or k == "verification_status"})
        child["_edit_identity"] = identity
        result.append(child)
    return result


def with_source_edit(row, identity, values):
    """Store surveyor corrections separately; never promote children into totals."""
    out = copy.deepcopy(row)
    original = next((r for i, r in enumerate(out.get("source_rows") or [])
                     if isinstance(r, dict) and str(r.get("row_id") or f"source-position-{i}") == identity), None)
    if original is None:
        return out
    edits = out.setdefault("source_row_edits", {})
    delta = dict(edits.get(identity) or {})
    for field in list(dict(CELLS)) + ["verification_status"]:
        if field in values:
            value = str(values[field] or "")
            if value == str(original.get(field) or ""):
                delta.pop(field, None)
            else:
                delta[field] = value
    if delta:
        edits[identity] = delta
    else:
        edits.pop(identity, None)
    if not edits:
        out.pop("source_row_edits", None)
    return out


def with_edit(rows: list, i: int, values: dict) -> list:
    """`rows` with row i's visible cells replaced; every other key of every row
    (and every other row) kept as it was. Pure."""
    out = [dict(r) for r in rows]
    if 0 <= i < len(out):
        out[i].update({f: str(values.get(f, out[i].get(f, "")) or "") for f, _ in CELLS})
    return out


def without(rows: list, i: int) -> list:
    return [dict(r) for j, r in enumerate(rows) if j != i]


def with_new(rows: list) -> list:
    """A new blank row, in the last row's group (so it prints beside its peers)."""
    cat = str(rows[-1].get("category") or "") if rows else ""
    return [dict(r) for r in rows] + [dict({f: "" for f, _ in CELLS}, category=cat,
                                           source_document="Report Builder")]


def editor(ctx, key: str, label: str, section: str) -> None:
    gen = ctx.gen(section)
    rows = rows_of(ctx.fields.get(key))
    st.markdown(f"**{label}**")
    st.caption("Printed as a full-width table. A column nobody fills is left out of the "
               "report; a blank cell prints as —.")

    def save(new):
        st.session_state.rb_fields[key] = json.dumps(new, ensure_ascii=False)
        ctx.fields[key] = st.session_state.rb_fields[key]
        ctx.bump_gen(section)
        ws.save_overrides()
        st.rerun()

    # the backend's row checks (a heading in a quantity cell, a status in a
    # specification cell, an OCR misreading of a name): shown, never auto-fixed
    try:
        issues = json.loads(ctx.fields.get("_affected_items_issues") or "[]")
    except (TypeError, ValueError):
        issues = []
    for iss in issues if isinstance(issues, list) else []:
        if isinstance(iss, dict):
            st.warning("Row %s: %s" % (iss.get("row"), iss.get("detail")))
    # a condition the claim list records is not our observation
    as_recorded = any(str(r.get("condition_basis") or "") == "as_recorded" for r in rows)
    if rows:
        hs = st.columns(_WIDTHS)
        for c, (f, h) in zip(hs, CELLS):
            c.markdown("**%s**" % ("Condition / Damage (as recorded)" if f == "condition" and as_recorded else h))
    new_rows = []
    group = None
    for i, row in enumerate(rows):
        cat = str(row.get("category") or "")
        if cat and cat != group:
            st.caption(cat)
        group = cat
        cs = st.columns(_WIDTHS)
        vals = {f: cs[j].text_input(h, value=str(row.get(f) or ""), label_visibility="collapsed",
                                    key=f"_ai_{f}_{i}_g{gen}")
                for j, (f, h) in enumerate(CELLS)}
        if cs[4].button("Remove", key=f"_ai_del_{i}_g{gen}", type="tertiary",
                        help=f"Remove row {i + 1}"):
            save(without(rows, i))
        edited_row = with_edit([row], 0, vals)[0]
        if row.get("source_rows"):
            with st.expander(f"Source inventory for row {i + 1} ({len(row['source_rows'])} entries)"):
                st.caption("Corrections are saved separately from the original evidence. "
                           "Saved child corrections print in the consolidated row's particulars, "
                           "without adding rows or changing its overall quantity. "
                           "Review the summary quantity and condition separately after a child correction.")
                for j, child in enumerate(source_view(row)):
                    identity = child["_edit_identity"]
                    original = row["source_rows"][j]
                    st.caption(f"{identity} | {child.get('source_document', '')} | "
                               f"Page {child.get('source_page', '')} | "
                               f"Original verification: {original.get('verification_status', '')}")
                    st.caption("Original reading: " + " | ".join(
                        str(original.get(f) or "") for f, _ in CELLS))
                    if original.get("quantity_raw") or original.get("unit_raw"):
                        st.caption("Source quantity / unit: " + str(original.get("quantity_raw") or "")
                                   + " / " + str(original.get("unit_raw") or ""))
                    child_values = {}
                    for f, heading in CELLS + (("verification_status", "Verification status (surveyor correction)"),):
                        child_values[f] = st.text_input(heading, value=str(child.get(f) or ""),
                            key=f"_ai_source_{i}_{j}_{f}_g{gen}")
                    edited_row = with_source_edit(edited_row, identity, child_values)
            from backend.rag.affected_items import source_correction_note
            correction_note = source_correction_note(edited_row)
            if correction_note:
                st.caption(correction_note)
        new_rows.append(edited_row)
    if not rows:
        st.caption("No affected item. Add one by hand.")
    if st.button("Add row", key=f"_ai_add_g{gen}"):
        save(with_new(new_rows))
    val = json.dumps(new_rows, ensure_ascii=False) if rows else str(ctx.fields.get(key) or "")
    ctx.edited[key] = val
    st.session_state.rb_fields[key] = val
