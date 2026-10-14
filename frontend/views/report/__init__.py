"""frontend/views/report — the report workspace.

Two screens, not five:

  * SETUP — department, report type and project type on ONE screen, because
    they are three choices, not a three-step journey;
  * WORKSPACE — a tabbed editor (Overview · Policy · Sum Insured · Loss &
    Project · Survey · Assessment · Photos · Preview · Download) so a 50-field
    report is never one endless scroll.

The frontend never generates report data. Every value shown here came from
POST /report/prefetch and every value sent back goes through the same
manual_fields contract as before.
"""
from __future__ import annotations

import streamlit as st

from components import drawer
from components import case_header
from components import documents as docs
from components.status import esc, pill
from services import workspace as ws
from styles.assets import welcome_bg_uri
from styles.theme import room_backdrop
from views.report import (derivation, downloads, fields as fields_view,
                          header as header_view, photos, policy, preview)
from views.report.context import RB
from views.report.schema import FSR_DEFAULTS, TAB_GROUPS, field_sections

DEPARTMENTS = ["Engineering", "Marine", "Fire", "MISC"]
DEPARTMENT_READY = {"Engineering", "Fire", "Marine"}
REPORT_TYPES = {
    "ILA": "Immediate Loss Advice — first advice to underwriters: policy, loss "
           "details and reserve, concise narrative.",
    "FSR": "Final Survey Report — assessment of loss, adequacy of sum insured, "
           "underwriter liability and breach of warranty.",
}
SUB_TYPES = {
    "Solar": "Ground-mounted or rooftop solar PV plants",
    "WTG": "Wind turbine generator projects",
    "Erection": "Contractors' All Risk / Erection All Risk",
}
FIRE_SUB_TYPE = "Fire"
MARINE_SUB_TYPE = "Cargo"

POLICY_SECTION = "4. POLICY PARTICULARS"
SURVEY_TAB = "Survey"


# ── Source documents ─────────────────────────────────────────────────────────
def _source_documents() -> None:
    """What this report will be written from.

    Read-only, and deliberately so: documents are added and indexed in Chat.
    Report Builder states what the case holds and never claims a document is
    ready before the backend's own file list says it is.
    """
    total, indexed = docs.index_counts()
    tone = "ok" if indexed == total else "warn"
    st.markdown(
        f'<div class="case-head"><div>'
        f'<div class="ref">Documents available for reports: {total}</div>'
        f'<div class="who">Indexed: {indexed}</div></div>'
        f'<div class="spacer"></div>'
        f'<div>{pill("All indexed" if indexed == total else f"{total - indexed} not indexed yet", tone, dot=True)}</div>'
        f'</div>', unsafe_allow_html=True)
    if indexed < total:
        st.caption("A document that is not indexed yet contributes nothing to "
                   "the report. Finish indexing it in Chat first.")
    with st.expander(f"Documents in this case ({total})", expanded=False):
        docs.document_rows(with_details=False)


# ── Setup ────────────────────────────────────────────────────────────────────
def _setup() -> None:
    st.markdown('<div class="page-title">Report setup</div>'
                '<div class="page-sub">Three choices, then the workspace opens '
                'with the extracted data.</div>', unsafe_allow_html=True)
    st.markdown('<div style="height:12px"></div>', unsafe_allow_html=True)
    _source_documents()
    st.markdown('<div style="height:6px"></div>', unsafe_allow_html=True)

    st.markdown('<p class="eyebrow">Department</p>', unsafe_allow_html=True)
    # The format the case record names; when it names none, the surveyor is told
    # so -- a default is only a starting point, never the case's own choice.
    profile = ws.report_profile()
    unconfirmed = profile.get("status") == "CONFIRMATION_REQUIRED"
    if unconfirmed:
        st.warning(profile.get("reason") or "Choose the report format that fits this loss.")
    # A case whose record names no format gets NO preselected department: one click
    # on a default would start a billed run framed by a template that may not fit.
    # A failed or unknown profile lookup is not a choice either: no Engineering fallback.
    resolved = profile.get("department") if profile.get("status") == "RESOLVED" else None
    default_dept = next((d for d in (st.session_state.rb_department, resolved)
                         if d in DEPARTMENT_READY), None)
    dept = st.segmented_control(
        "Department", DEPARTMENTS, key="setup_dept",
        default=default_dept, label_visibility="collapsed")
    if dept and dept not in DEPARTMENT_READY:
        st.info(f"{dept} reports are not available yet — Engineering is the "
                f"department this build covers.")

    st.markdown('<p class="eyebrow">Report type</p>', unsafe_allow_html=True)
    report_options = ["ILA"] if dept in ("Fire", "Marine") else list(REPORT_TYPES)
    default_rtype = st.session_state.rb_report_type
    if default_rtype not in report_options:
        default_rtype = report_options[0]
    rtype = st.segmented_control(
        "Report type", report_options, key="setup_rtype",
        default=default_rtype, label_visibility="collapsed")
    if rtype:
        st.caption(REPORT_TYPES[rtype])
    if dept in ("Fire", "Marine"):
        st.caption(f"{dept} FSR is not enabled in this build.")

    if dept == "Fire":
        st.session_state.setup_sub = FIRE_SUB_TYPE
        sub = FIRE_SUB_TYPE
        st.markdown('<p class="eyebrow">Profile</p>', unsafe_allow_html=True)
        st.caption("Fire ILA profile")
    elif dept == "Marine":
        st.session_state.setup_sub = MARINE_SUB_TYPE
        sub = MARINE_SUB_TYPE
        st.markdown('<p class="eyebrow">Profile</p>', unsafe_allow_html=True)
        st.caption("Marine cargo ILA profile: shipment particulars, cargo condition and shortage")
    else:
        st.markdown('<p class="eyebrow">Project type</p>', unsafe_allow_html=True)
        sub = st.segmented_control(
            "Project type", list(SUB_TYPES), key="setup_sub",
            default=(st.session_state.rb_sub_type
                     if st.session_state.rb_sub_type in SUB_TYPES else None),
            label_visibility="collapsed")
        if sub:
            st.caption(SUB_TYPES[sub])

    st.markdown('<div style="height:14px"></div>', unsafe_allow_html=True)
    ready = bool(dept in DEPARTMENT_READY and rtype and sub
                 and not (dept in ("Fire", "Marine") and rtype == "FSR"))
    c1, _ = st.columns([2, 5])
    if c1.button("Open report workspace", type="primary", disabled=not ready,
                 use_container_width=True, key="setup_go"):
        st.session_state.rb_department = dept
        st.session_state.rb_report_type = rtype
        st.session_state.rb_sub_type = sub
        st.session_state.rb_step = 3
        st.session_state.rb_fields = {}
        st.session_state.rb_jobs = {}
        st.session_state.rb_preview = None
        # Sub-type only selects WHICH project fields are shown — the repo and
        # the exact-fill are sub-type independent, so a ready prefetch is
        # reusable and must not trigger a billed re-extraction.
        prefetch = ws.ready_prefetch(rtype, sub, dept, ws.get_prefetch(rtype, sub, dept))
        if prefetch.get("status") == "ready":
            ws.adopt_prefetch(prefetch)
            st.session_state.rb_prefetch_status = "ready"
        else:
            ws.start_prefetch(dept, rtype, sub)
            st.session_state.rb_prefetch_status = "running"
        st.rerun()
    if not ready:
        st.caption("Choose the available report options to continue.")
    else:
        st.caption("Opening the workspace prepares this report's narrative once (an AI "
                   "step) when none is saved. A saved narrative is reused; one written "
                   "from earlier evidence is rewritten only when you ask.")


# ── Waiting room ─────────────────────────────────────────────────────────────
@st.fragment(run_every="3s")
def _await_prefetch(dept: str, rtype: str, sub: str) -> None:
    """Extraction is running.

    Polling is a fragment, not `time.sleep(3); st.rerun()` — only this block
    ticks, and GET /report/prefetch is a read that never starts a billed run.
    """
    prefetch = ws.get_prefetch(rtype, sub, dept)
    if prefetch.get("status") == "ready":
        # The poll only READS; the narrative is asked for once, explicitly.
        prefetch = ws.ready_prefetch(rtype, sub, dept, prefetch)
        ws.adopt_prefetch(prefetch)
        st.session_state.rb_prefetch_status = "ready"
        st.rerun(scope="app")
        return
    elapsed = prefetch.get("elapsed_s", "")
    suffix = f" — {float(elapsed):.0f}s so far" if elapsed else ""
    st.progress(0.4, text=f"Reading the documents and preparing report data{suffix}")
    st.caption("Usually 60–120 seconds. This page updates itself, and you can "
               "use Chat in the meantime.")
    c1, c2 = st.columns([1.4, 1.4])
    if c1.button("Check now", use_container_width=True, key="pf_check"):
        st.rerun(scope="app")
    if c2.button("Start over", use_container_width=True, key="pf_force",
                 help="Discard the run in progress and read the documents again"):
        ws.start_prefetch(dept, rtype, sub, force=True)
        st.rerun(scope="app")


# ── Reconciliation ───────────────────────────────────────────────────────────
def _reconciliation(ctx) -> None:
    """Deterministic validator findings. Shown to the surveyor, never printed in
    the client's report, and nothing is auto-corrected — these are flags."""
    notes = []
    from backend.rag.narrative_quality import validate as _writing_quality
    for finding in _writing_quality(ctx.fields)["findings"]:
        notes.append(("Writing quality", "%s / %s: %s" % (
            finding["section"], finding["code"], finding["text"])))
    # "_coverage_notes" carries two things the surveyor must see and the client
    # must not: pages a document had that this run did not read, and
    # engineering-domain questions to verify against the actual policy wording.
    # Neither is a finding and neither changes a field.
    for key, label in (("_policy_discrepancies", "Policy"),
                       ("_amount_discrepancies", "Amounts"),
                       ("_fact_conflicts", "Documents disagree"),
                       ("_coverage_notes", "Coverage / domain")):
        val = str(ctx.fields.get(key, "") or "").strip()
        for part in [p.strip() for p in val.split(";") if p.strip()]:
            notes.append((label, part))
    _conflict_confirmation()
    if not notes:
        return
    with st.expander(f"Points for reconciliation ({len(notes)}) — review before "
                     f"you send the report", expanded=True):
        st.caption("Deterministic checks flagged these. Nothing was changed "
                   "automatically. Fix them in the fields below, or leave them "
                   "for the report to state as unreconciled.")
        for label, part in notes:
            st.markdown(f"- **{label}:** {part}")


def _conflict_confirmation() -> None:
    """The documents disagree on a material fact: show every reading with its
    sources and let the surveyor record how the value was established. A draft
    may be issued with these open; a FINAL report needs each one confirmed or
    acknowledged. Typing a value into a field never confirms a conflict."""
    critical = [c for c in st.session_state.get("rb_conflicts") or [] if c.get("critical")]
    if not critical:
        return
    recs, open_ = ws.confirmations(), ws.open_conflicts()
    with st.expander(f"Material conflicts — {len(open_)} of {len(critical)} awaiting your "
                     f"confirmation before a FINAL report", expanded=bool(open_)):
        st.caption("A draft can be issued while these are open. Record how each value was "
                   "established, or acknowledge it as unresolved. A value typed into a "
                   "field is your edit, not a confirmation.")
        for c in critical:
            st.markdown(f"**{c.get('tag', '')}** — {c.get('note', '')}")
            rec = recs.get(c.get("id"))
            if rec:
                st.caption("Recorded: %s — %s, by %s on %s" % (
                    rec.get("confirmed_value") or "(no value)",
                    ws.CONFIRMATION_BASES.get(rec.get("basis"), rec.get("basis")),
                    rec.get("confirmed_by"), rec.get("confirmed_at")))
            with st.form(f"cc_{c.get('id')}"):
                v = st.text_input("Confirmed value", value=(rec or {}).get("confirmed_value", ""),
                                  key=f"cc_v_{c.get('id')}")
                b = st.selectbox("How it was established", list(ws.CONFIRMATION_BASES),
                                 format_func=lambda x: ws.CONFIRMATION_BASES[x],
                                 key=f"cc_b_{c.get('id')}")
                n = st.text_input("Note (optional)", key=f"cc_n_{c.get('id')}")
                who = st.text_input("Confirmed by", key=f"cc_w_{c.get('id')}")
                if st.form_submit_button("Record confirmation"):
                    err = ws.record_confirmation(c, v, b, n, who)
                    if err:
                        st.error(err)
                    else:
                        st.rerun()


# ── Workspace ────────────────────────────────────────────────────────────────
def _setup_bar(dept: str, rtype: str, sub: str) -> None:
    status, tone = {"ready": ("Data ready", "ok"),
                    "running": ("Extracting", "warn")}.get(
        st.session_state.rb_prefetch_status, ("Draft", "idle"))
    c1, c2 = st.columns([7, 1.5])
    c1.markdown(
        f'<div class="case-head"><div>'
        f'<div class="ref">{esc(rtype)} · {esc(sub)}</div>'
        f'<div class="who">{esc(dept)} department</div></div>'
        f'<div class="spacer"></div><div>{pill(status, tone, dot=True)}</div></div>',
        unsafe_allow_html=True)
    if c2.button("Change setup", use_container_width=True, key="rb_change_setup"):
        st.session_state.rb_step = 0
        st.rerun()


_NARRATIVE_REASON = {
    "SOURCE_REVISION_CHANGED": "the case evidence changed after it was written",
    "NARRATIVE_RULES_CHANGED": "it was written under earlier narrative rules",
}


def _narrative_notice(dept: str, rtype: str, sub: str) -> None:
    """When the saved narrative cannot be used: say why, and let the surveyor
    choose to rewrite it -- an explicit, billed action, never triggered by
    opening the case. Edited sections are kept."""
    if st.session_state.rb_prefetch_status != "ready":
        return
    if st.session_state.get("_narrative_kept"):
        st.caption("Narrative rewritten. Your edited sections were kept: "
                   + ", ".join(st.session_state.pop("_narrative_kept")))
    nar = st.session_state.get("rb_narrative") or {}
    status = nar.get("status")
    if status not in ("stale", "missing"):
        return
    if status == "stale":
        st.warning("The saved report narrative is not used: "
                   + _NARRATIVE_REASON.get(nar.get("reason"), "it is out of date")
                   + ". Its sections stay empty until you regenerate it.")
    else:
        st.info("This report's narrative has not been prepared yet.")
    c1, _ = st.columns([2, 5])
    if c1.button("Regenerate narrative (AI)" if status == "stale" else "Prepare narrative (AI)",
                 key="rb_narrative_regen", use_container_width=True,
                 help="One billed AI step. Sections you edited are kept as you wrote them."):
        with st.spinner("Writing the report narrative..."):
            kept = ws.refresh_narrative(rtype, sub, dept)
        if kept:
            st.session_state["_narrative_kept"] = kept
        st.rerun()


def _workspace() -> None:
    dept = st.session_state.rb_department
    rtype = st.session_state.rb_report_type
    sub = st.session_state.rb_sub_type

    if not st.session_state.rb_overrides_loaded and \
            st.session_state.rb_prefetch_status == "ready":
        ws.load_overrides()
        # a saved value that is only an autosave of a superseded narrative shows
        # the current one (the backend names them; the surveyor's text is kept)
        ws.restore_superseded()

    _setup_bar(dept, rtype, sub)
    _narrative_notice(dept, rtype, sub)

    if st.session_state.rb_prefetch_status != "ready":
        _await_prefetch(dept, rtype, sub)
        return

    # API values fill blanks; anything already extracted or edited wins.
    for k, v in (st.session_state.api_fields or {}).items():
        if v and not st.session_state.rb_fields.get(k):
            st.session_state.rb_fields[k] = v

    if rtype == "FSR":
        for k, v in FSR_DEFAULTS.items():
            if not st.session_state.rb_fields.get(k):
                st.session_state.rb_fields[k] = v

    sections = field_sections(rtype, sub, dept)
    ctx = RB(dept=dept, rtype=rtype, sub=sub, sections=sections,
             fields=dict(st.session_state.rb_fields))

    main, side = drawer.split()
    with main:
        header_view.common_information(ctx)
        _reconciliation(ctx)
        if dept == "Fire" and rtype == "ILA":
            header_view.fire_report_header(ctx)
        else:
            header_view.report_header(ctx)
        fields_view.hidden_sections_panel()

        fire_mode = dept == "Fire" and rtype == "ILA"
        if fire_mode:
            tab_names = ["Claim", "Policy", "Narrative", "Purview", "Final",
                         "Photos", "Preview", "Download"]
        else:
            tab_names = ([TAB_GROUPS[0][0], "Policy", "Sum insured"]
                         + [n for n, _ in TAB_GROUPS[2:]]
                         + ["Photos", "Preview", "Download"])
        tabs = st.tabs(tab_names)

        if fire_mode:
            fire_tab_sections = [
                "1. CLAIM DETAILS", "2. POLICY PARTICULARS", "3. REPORT NARRATIVE",
                "4. POLICY PURVIEW", "5. FINAL DETAILS",
            ]
            for tab, sec in zip(tabs[:5], fire_tab_sections):
                with tab:
                    fields_view.render_section(ctx, sec, sections.get(sec, []))
            with tabs[1]:                               # Policy: surveyor-only, view only
                derivation.render(ctx.fields)
            with tabs[-3]:
                photos.gallery()
                st.divider()
                st.markdown('<div class="section-header">Extra sections</div>',
                            unsafe_allow_html=True)
                fields_view.custom_sections(ctx)
            with tabs[-2]:
                preview.render(ctx)
            with tabs[-1]:
                downloads.render(ctx)
            drawer.render(side)
            merged = dict(st.session_state.rb_fields)
            merged.update(ctx.edited)
            st.session_state.rb_fields = merged
            return

        with tabs[0]:                                   # Overview
            for sec in TAB_GROUPS[0][1]:
                if sec in sections:
                    fields_view.render_section(ctx, sec, sections[sec])

        with tabs[1]:                                   # Policy particulars
            if POLICY_SECTION in sections:
                fields_view.render_section(ctx, POLICY_SECTION,
                                           sections[POLICY_SECTION],
                                           si_mode="skip")
            derivation.render(ctx.fields)       # surveyor-only, view only
            if dept != "Fire":
                policy.category_panel(policy.POLICY_CATEGORIES,
                                      "Clauses, warranties, conditions, exclusions, "
                                      "covers and excess", key="pol")

        with tabs[2]:                                   # Sum insured
            st.markdown('<div class="section-header">Sum insured</div>',
                        unsafe_allow_html=True)
            if dept != "Fire":
                policy.si_summary()
            if POLICY_SECTION in sections:
                fields_view.render_section(ctx, POLICY_SECTION,
                                           sections[POLICY_SECTION],
                                           title="", si_mode="only",
                                           show_actions=False)
            if dept != "Fire":
                policy.si_empty_state(ctx)
                policy.category_panel(["sum_insured"], "Sum insured rows held back",
                                      key="si")

        for tab, (name, group) in zip(tabs[3:3 + len(TAB_GROUPS) - 2],
                                      TAB_GROUPS[2:]):
            with tab:
                if name == SURVEY_TAB:
                    st.session_state.rb_include_obs = st.toggle(
                        "Include Occurrence of Loss & Observations in the report",
                        value=st.session_state.rb_include_obs,
                        key="rb_include_obs_toggle")
                rendered = False
                for sec in group:
                    if sec in sections:
                        fields_view.render_section(ctx, sec, sections[sec])
                        rendered = True
                if not rendered:
                    st.caption("Nothing in this group for this report type.")

        with tabs[-3]:                                  # Photos
            photos.gallery()
            st.divider()
            st.markdown('<div class="section-header">Extra sections</div>',
                        unsafe_allow_html=True)
            fields_view.custom_sections(ctx)
        with tabs[-2]:                                  # Preview
            preview.render(ctx)
        with tabs[-1]:                                  # Download
            downloads.render(ctx)

    drawer.render(side)

    # Persist the edits into session state, keeping prefetch metadata and every
    # hidden key (akg_ref, _regarding_line, si_ai_rows, ...) intact.
    merged = dict(st.session_state.rb_fields)
    merged.update(ctx.edited)
    st.session_state.rb_fields = merged


def render() -> None:
    room_backdrop(welcome_bg_uri())
    case_header.header("report")
    ws.ensure_files()
    if not st.session_state.files:
        # No upload control here, by design: documents are added and indexed in
        # Chat, and a second entry point would be a second way to get the case
        # into an inconsistent state. This screen names the next step instead.
        st.markdown('<div class="empty"><div class="t">No documents uploaded'
                    '</div><div class="d">Upload documents in Chat before '
                    'generating a report — a report is written only from what '
                    'the case documents say.</div></div>',
                    unsafe_allow_html=True)
        c1, _ = st.columns([1.6, 5])
        if c1.button("Go to Chat", type="primary", key="rb_go_chat",
                     use_container_width=True):
            st.session_state.page = "chat"
            st.rerun()
        return
    if st.session_state.rb_step < 3 or not st.session_state.rb_sub_type:
        _setup()
    else:
        _workspace()
