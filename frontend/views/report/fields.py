"""frontend/views/report/fields.py — the section field editor.

Every control the old editor had is here: edit, rename, undo rename, delete,
restore, insert a field between two fields, add a custom field, add a Sum
Insured row, add a spec-table row, hide and restore a section. Behaviour is
unchanged; what changed is that the actions are named in words instead of
emoji, and the Sum Insured rows can be rendered on their own tab.
"""
from __future__ import annotations

import uuid

import streamlit as st

from services.workspace import save_overrides
from views.report import fsr_tables, items, policy, statement
from views.report.schema import LONG_FIELDS, SI_ANCHOR_FIELD, SI_CARRIER_SECTION

_SI_PREFIXES = ("si_ai_row_", "sum_insured_")


def statement_verification_note(raw) -> str:
    """The Builder's 'Requires statement verification' line for a statement record
    whose automated checks did not pass ('' otherwise). Pure; reads the stored record
    (a single record, or the {'statements': [...]} container -- its first one)."""
    import json
    try:
        rec = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
    except ValueError:
        return ""
    if isinstance(rec, dict) and isinstance(rec.get("statements"), list):
        rec = next((r for r in rec["statements"] if isinstance(r, dict)), {})
    fid = (rec or {}).get("fidelity") if isinstance(rec, dict) else None
    if not isinstance(fid, dict) or fid.get("status") != "STATEMENT_REQUIRES_CONFIRMATION":
        return ""
    words = [f"{u.get('transcription')} (source reads: {u.get('source') or '—'})"
             for u in (fid.get("unverified") or [])[:8] if isinstance(u, dict)]
    return ("Requires statement verification — the report prints this text between Quote and "
            "Unquote as a DRAFT English translation, labelled 'requires source verification', until "
            "you compare it with the source pages and approve it (saving or editing never approves "
            "it; a FINAL report waits for the approval). Coverage: "
            f"{fid.get('complete_source_coverage')}; transcription: "
            f"{fid.get('transcription_fidelity')}; translation: {fid.get('translation_fidelity')}."
            + (" Unverified words: " + "; ".join(words) if words else ""))


# CONSTRUCTION / NEWSPAPER-POLICE (Fire ILA): written from the evidence located in the documents.
# The Builder says why such a section is blank and shows the located facts it was written from.
_EVIDENCE_LED = {"fire_construction": "fire_construction_facts",
                 "fire_newspaper_police_report": "fire_newspaper_police_facts"}
_BLANK_WHY = {
    "no_evidence": "No such evidence was located in the documents on record.",
    "ok": "The documents on record record none.",
    "ungrounded": "The AI answer cited nothing located in the documents, so it was withheld.",
    "generation_failed": "The AI step for this section did not complete: prepare / regenerate the narrative.",
    "unparsed": "The AI answer was not usable: prepare / regenerate the narrative.",
}


def evidence_led_view(raw_record, text: str):
    """(caption, rows) for an evidence-led section. Pure: reads the stored record only."""
    import json
    try:
        rec = json.loads(raw_record) if isinstance(raw_record, str) and raw_record.strip() else (raw_record or {})
    except ValueError:
        rec = {}
    rec = rec if isinstance(rec, dict) else {}
    items = [x for x in (rec.get("facts") or rec.get("records") or []) if isinstance(x, dict)]
    if not rec:
        caption = ("" if str(text or "").strip() else
                   "This section was added after the report narrative was prepared. Regenerate the narrative (AI) "
                   "to prepare it from the documents, or type it here.")
    else:
        caption = "" if str(text or "").strip() else _BLANK_WHY.get(rec.get("status"), "")
        if not str(text or "").strip() and rec.get("status") == "ok" and (rec.get("pack") or {}).get("passages"):
            caption = ("Source passages were located, but this section is blank. Review the evidence and complete "
                       "the section, or record why the passages do not support report content.")
    rows = [{"located": "yes" if x.get("grounded") else "no (%s)" % x.get("grounding", ""),
             "what": x.get("attribute") or x.get("type") or "",
             "value": x.get("value") or x.get("reference_no") or x.get("publication") or x.get("incident_description") or "",
             "basis": x.get("basis") or x.get("record_type") or x.get("embedded") or "",
             "document": x.get("document") or "", "page": x.get("found_page") or x.get("page") or "",
             "quote": x.get("quote") or ""} for x in items]
    return caption, rows


def _evidence_led_note(ctx, key: str, text: str) -> None:
    caption, rows = evidence_led_view(ctx.fields.get(_EVIDENCE_LED[key]), text)
    if caption:
        st.caption(caption)
    if rows:
        with st.expander("Located evidence this section was written from (surveyor only)", expanded=False):
            st.dataframe(rows, use_container_width=True, hide_index=True)


def _is_si(key: str) -> bool:
    return key.startswith(_SI_PREFIXES)


def _textarea_height(text: str) -> int:
    """Grow the box to the content so long narrative is readable without
    scrolling inside a 100px window."""
    t = text or ""
    explicit = t.count("\n") + 1
    wrapped = sum(max(1, len(ln) // 60 + 1) for ln in t.split("\n"))
    return max(110, max(explicit, wrapped, 2) * 28)


def _effective_fields(ctx, sec_name: str, field_list: list, si_mode: str) -> list:
    """Field list for this section.

    si_mode:
      inline — Sum Insured rows injected in the policy's own order, immediately
               before the excess field (the original behaviour);
      skip   — the section without them (they live on their own tab);
      only   — nothing but the Sum Insured rows.
    """
    if sec_name != SI_CARRIER_SECTION or si_mode == "skip":
        return list(field_list)
    si = policy.si_field_list(ctx)
    if si_mode == "only":
        return si
    out = []
    for fk, fl in field_list:
        if fk == SI_ANCHOR_FIELD:
            out.extend(si)
        out.append((fk, fl))
    return out


def _rename_row(ctx, sec_name: str, key: str, display_label: str,
                original_label: str) -> None:
    gen = ctx.gen(sec_name)
    lc, vc, sc, xc = st.columns([3, 5.2, 0.9, 0.9])
    lc.markdown("**Rename**")
    new_label = vc.text_input("New label", value=display_label,
                              key=f"_rn_input_{sec_name}_{key}_g{gen}",
                              label_visibility="collapsed")
    if sc.button("Save", key=f"_rn_save_{sec_name}_{key}_g{gen}"):
        clean = (new_label or "").strip()
        if key.startswith("si_ai_row_"):
            policy.rename_si_row(key, clean)
        elif clean and clean != original_label:
            st.session_state.rb_fields[f"_label_{key}"] = clean
        else:
            st.session_state.rb_fields.pop(f"_label_{key}", None)
        ctx.set_renaming(sec_name, None)
        save_overrides()
        st.rerun()
    if xc.button("Cancel", key=f"_rn_cxl_{sec_name}_{key}_g{gen}", type="tertiary"):
        ctx.set_renaming(sec_name, None)
        st.rerun()


def _delete_field(ctx, sec_name: str, key: str) -> None:
    deleted = ctx.deleted(sec_name)
    deleted.add(key)
    st.session_state.rb_fields.pop(key, None)
    st.session_state.rb_fields.pop(f"_label_{key}", None)
    # The widget's own session_state entry is deliberately NOT deleted: that
    # widget is on screen in this very run, and removing the server's record of
    # a widget the browser still holds is what leaves the page in a state it
    # cannot re-render. Bumping the generation re-keys every widget in the
    # section instead, so nothing bleeds into the row that moves up.
    ctx.bump_gen(sec_name)
    if _is_si(key):
        rows = policy.load_si_rows()
        kept = [r for i, r in enumerate(rows) if f"si_ai_row_{i}" not in deleted]
        policy.renumber_si(kept, deleted)


def render_section(ctx, sec_name: str, field_list: list, title: str | None = None,
                   si_mode: str = "inline", show_actions: bool = True, fixed: bool = False) -> None:
    """Render one section of the editor.

    `sec_name` stays the canonical schema name whatever the heading says: the
    delete / insert / rename bookkeeping keys and the payload's deleted_fields
    map are keyed by it. `fixed`: a template whose rows are fixed (the Bajaj
    General Fire FSR) -- every value is editable, but no row is renamed, removed
    or added there (the report could not print the change: SCREEN == REPORT).
    """
    if sec_name in st.session_state.rb_hidden_sections:
        return

    heading = title if title is not None else sec_name
    if heading:
        st.markdown(f'<div class="section-header">{heading}</div>',
                    unsafe_allow_html=True)

    deleted = ctx.deleted(sec_name)
    inserted = ctx.inserted(sec_name)
    gen = ctx.gen(sec_name)
    renaming = ctx.renaming(sec_name)
    effective = _effective_fields(ctx, sec_name, field_list, si_mode)

    si_seen = 0
    for fi, (key, label) in enumerate(effective):
        if key in deleted:
            continue

        # Already shown in the Common Information card — carry the value so the
        # payload still sees it, but do not render a duplicate input.
        if key in ctx.common_rendered:
            ctx.edited[key] = str(ctx.fields.get(key, ""))
            if _is_si(key):
                si_seen += 1
            continue

        current = str(ctx.fields.get(key, ""))

        if key == "co_insurance_rows":
            policy.co_insurance_editor(ctx, key, label)
            continue
        if key in fsr_tables.KEYS:
            # the Fire FSR's tables: plain cells, never the JSON behind them
            fsr_tables.editor(ctx, key, label, sec_name)
            continue
        if key == items.KEY:
            # the affected items TABLE: plain cells, never the JSON behind them
            items.editor(ctx, key, label, sec_name)
            continue
        if key in policy.FIRE_ROW_TABLES:
            # Structured rows: a table of plain values, never the JSON behind it.
            policy.fire_rows_editor(ctx, key, label, sec_name)
            continue
        if key == "fire_eyewitness" and ctx.dept == "Fire":
            # the STATEMENT REVIEW: every statement on record, its source pages,
            # transcription, English text and the explicit approval (statement.py)
            statement.render(ctx)
            continue

        override = str(st.session_state.rb_fields.get(f"_label_{key}", "")).strip()
        display_label = override or label
        has_rename = bool(override)

        if renaming == key:
            _rename_row(ctx, sec_name, key, display_label, label)
            ctx.edited[key] = current
            if _is_si(key):
                si_seen += 1
            continue

        if key == "fire_eyewitness":
            _note = statement_verification_note(ctx.fields.get("fire_statement"))
            if _note:
                st.warning(_note)
        badge = '<span class="locked-badge">renamed</span>' if has_rename else ""
        lc, vc, ac = st.columns([3, 6.0, 1.3])
        lc.markdown(f'<div class="field-label">{display_label}{badge}</div>',
                    unsafe_allow_html=True)
        with vc:
            wkey = f"fld_{key}__g{gen}"
            if key in LONG_FIELDS:
                new_val = st.text_area(display_label, value=current, key=wkey,
                                       height=_textarea_height(current),
                                       label_visibility="collapsed")
            else:
                new_val = st.text_input(display_label, value=current, key=wkey,
                                        label_visibility="collapsed")
            if key == fsr_tables.ENCLOSURES_KEY and ctx.dept == "Fire" and ctx.rtype == "FSR":
                fsr_tables.enclosure_note(ctx)
        if fixed:
            ctx.edited[key] = new_val
            if key in _EVIDENCE_LED:
                _evidence_led_note(ctx, key, new_val)
            continue
        with ac:
            with st.popover("Edit", use_container_width=True):
                if st.button("Rename field", key=f"_rn_btn_{sec_name}_{key}_g{gen}",
                             use_container_width=True):
                    ctx.set_renaming(sec_name, key)
                    st.rerun()
                if has_rename and st.button(
                        "Undo rename", key=f"_rn_undo_{sec_name}_{key}_g{gen}",
                        use_container_width=True):
                    st.session_state.rb_fields.pop(f"_label_{key}", None)
                    save_overrides()
                    st.rerun()
                if _is_si(key) and st.button(
                        "Insert Sum Insured row below", key=f"ins_si_{sec_name}_{key}",
                        use_container_width=True):
                    rows = policy.insert_si_row_after(si_seen, ctx)
                    policy.renumber_si(rows, deleted)
                    ctx.bump_gen(sec_name)
                    save_overrides()
                    st.rerun()
                if key.startswith("item_") and st.button(
                        "Add row to the spec table", key=f"addspec_{sec_name}_{fi}",
                        use_container_width=True):
                    lst = st.session_state.rb_custom_fields.get(sec_name, [])
                    lst.append({"key": f"spec_table_{len(lst)}",
                                "label": "New Spec Row", "value": ""})
                    st.session_state.rb_custom_fields[sec_name] = lst
                    save_overrides()
                    st.rerun()
                if st.button(f"Remove “{display_label}”",
                             key=f"delf_{sec_name}_{key}_g{gen}",
                             use_container_width=True):
                    _delete_field(ctx, sec_name, key)
                    save_overrides()
                    st.rerun()
        ctx.edited[key] = new_val
        if key in _EVIDENCE_LED:
            _evidence_led_note(ctx, key, new_val)

        # Fields the user inserted at this position
        for pi, pf in enumerate([] if si_mode == "only" else list(inserted.get(fi, []))):
            pf_id = pf.get("id") or pf.get("key") or f"ins_{sec_name}_{fi}_{pi}"
            pf["id"] = pf_id
            p1, p2, p3 = st.columns([3, 6.0, 1.3])
            pf["label"] = p1.text_input("Label", value=pf.get("label", ""),
                                        key=f"ins_lbl_{sec_name}_{fi}_{pf_id}",
                                        label_visibility="collapsed")
            pf["value"] = p2.text_input("Value", value=pf.get("value", ""),
                                        key=f"ins_val_{sec_name}_{fi}_{pf_id}",
                                        label_visibility="collapsed")
            if p3.button("Remove", key=f"ins_del_{sec_name}_{fi}_{pf_id}",
                         type="tertiary"):
                inserted[fi] = [x for x in inserted[fi]
                                if (x.get("id") or x.get("key")) != pf_id]
                st.rerun()
            pf_key = pf.get("key", f"ins_{sec_name}_{fi}_{pi}")
            ctx.edited[pf_key] = pf["value"]
            ctx.edited[f"_label_{pf_key}"] = pf["label"]

        if _is_si(key):
            si_seen += 1

    if not show_actions or fixed:
        # A partial view of a section (the Sum Insured tab) must not render the
        # section's management UI a second time — same widget keys, same state;
        # a fixed template has none.
        return

    # ── custom fields the user added to this section ────────────────────────
    custom = st.session_state.rb_custom_fields.get(sec_name, [])
    for i, cf in enumerate(list(custom)):
        cf_id = cf.get("key") or cf.get("id") or f"cf_{sec_name}_{i}"
        cf["id"] = cf_id
        c1, c2, c3 = st.columns([3, 6.0, 1.3])
        cf["label"] = c1.text_input("Custom label", value=cf.get("label", ""),
                                    key=f"cf_lbl_{sec_name}_{cf_id}",
                                    label_visibility="collapsed")
        cf["value"] = c2.text_area("Value", value=cf.get("value", ""),
                                   key=f"cf_val_{sec_name}_{cf_id}", height=70,
                                   label_visibility="collapsed")
        if c3.button("Remove", key=f"cf_del_{sec_name}_{cf_id}", type="tertiary"):
            custom[:] = [x for x in custom if (x.get("key") or x.get("id")) != cf_id]
            st.session_state.rb_custom_fields[sec_name] = custom
            save_overrides()
            st.rerun()

    n_deleted = len(deleted)
    a1, a2, a3 = st.columns([2, 1.4, 1.4])
    if a1.button("Add field", key=f"addf_{sec_name}"):
        new_key = f"custom_{sec_name.split('.')[0].strip()}_{uuid.uuid4().hex[:8]}"
        custom.append({"key": new_key, "id": new_key,
                       "label": "New Field", "value": ""})
        st.session_state.rb_custom_fields[sec_name] = custom
        save_overrides()
        st.rerun()
    if n_deleted and a2.button(f"Restore removed ({n_deleted})",
                               key=f"restore_flds_{sec_name}"):
        st.session_state[f"_deleted_fields_{sec_name}"] = set()
        st.rerun()
    if a3.button("Hide section", key=f"del_{sec_name}", type="tertiary",
                 help="Hide this section from the generated report. Reversible."):
        st.session_state.rb_hidden_sections.append(sec_name)
        save_overrides()
        st.rerun()


def custom_sections(ctx) -> None:
    for i, cs in enumerate(list(st.session_state.rb_custom_sections)):
        name = cs.get("name", f"Custom Section {i + 1}")
        if name in st.session_state.rb_hidden_sections:
            continue
        with st.expander(f"{name} (custom section)", expanded=True):
            cs["name"] = st.text_input("Section name", value=name, key=f"cs_name_{i}")
            rows = cs.setdefault("rows", [])
            for ri, r in enumerate(list(rows)):
                row_id = r.get("id") or r.get("key") or f"crow_{i}_{ri}"
                r["id"] = row_id
                c1, c2, c3 = st.columns([3, 5, 1.2])
                r["label"] = c1.text_input("Field label", value=r.get("label", ""),
                                           key=f"cs_lbl_{i}_{row_id}",
                                           label_visibility="collapsed")
                r["value"] = c2.text_area("Value", value=r.get("value", ""),
                                          key=f"cs_val_{i}_{row_id}", height=70,
                                          label_visibility="collapsed")
                if c3.button("Remove", key=f"cs_del_{i}_{row_id}", type="tertiary"):
                    rows[:] = [x for x in rows
                               if (x.get("id") or x.get("key")) != row_id]
                    save_overrides()
                    st.rerun()
            b1, b2 = st.columns([2, 1.4])
            if b1.button("Add field", key=f"cs_addf_{i}"):
                rid = f"crow_{uuid.uuid4().hex[:8]}"
                rows.append({"key": rid, "id": rid, "label": "New Field", "value": ""})
                save_overrides()
                st.rerun()
            if b2.button("Delete section", key=f"cs_delsec_{i}", type="tertiary"):
                st.session_state.rb_hidden_sections.append(cs["name"])
                save_overrides()
                st.rerun()

    c1, c2 = st.columns([3, 1.4])
    new_name = c1.text_input("New section name",
                             placeholder="e.g. 11. ADDITIONAL FINDINGS",
                             key="new_sec_name_input", label_visibility="collapsed")
    if c2.button("Add section", use_container_width=True):
        if new_name.strip():
            st.session_state.rb_custom_sections.append(
                {"id": uuid.uuid4().hex[:8], "name": new_name.strip(), "rows": []})
            save_overrides()
            st.rerun()
        else:
            st.warning("Enter a section name first.")


def hidden_sections_panel() -> None:
    hidden = st.session_state.rb_hidden_sections
    if not hidden:
        return
    with st.expander(f"Hidden sections ({len(hidden)})", expanded=False):
        st.caption("These are left out of the generated report. Restore any of "
                   "them here.")
        for hs in list(hidden):
            c1, c2 = st.columns([4, 1.2])
            c1.text(hs)
            if c2.button("Restore", key=f"restore_{hs}"):
                hidden.remove(hs)
                save_overrides()
                st.rerun()
