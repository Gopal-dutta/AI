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

import json
import re

import streamlit as st

from components import drawer
from components import case_header
from components import documents as docs
from components.status import ai_failure_lines, esc, pill
from services import workspace as ws
from styles.assets import welcome_bg_uri
from styles.theme import room_backdrop
from views.report import (cost, derivation, downloads, fields as fields_view,
                          header as header_view, photos, policy, preview)
from views.report.context import RB
from views.report.schema import (FIRE_FSR_TABS, FIRE_FSR_TEMPLATE, FSR_DEFAULTS, TAB_GROUPS,
                                 field_sections)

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
    report_options = ["ILA"] if dept == "Marine" else list(REPORT_TYPES)
    default_rtype = st.session_state.rb_report_type
    if default_rtype not in report_options:
        default_rtype = report_options[0]
    rtype = st.segmented_control(
        "Report type", report_options, key="setup_rtype",
        default=default_rtype, label_visibility="collapsed")
    if rtype:
        st.caption(REPORT_TYPES[rtype])
    if dept == "Marine":
        st.caption("Marine FSR is not enabled in this build.")

    if dept == "Fire" and rtype == "FSR":
        # ONE Fire FSR template today: chosen explicitly, never a default for every Fire FSR
        st.markdown('<p class="eyebrow">Template</p>', unsafe_allow_html=True)
        sub = st.segmented_control(
            "Template", [FIRE_FSR_TEMPLATE], key="setup_fsr_template",
            default=(FIRE_FSR_TEMPLATE if st.session_state.rb_sub_type == FIRE_FSR_TEMPLATE else None),
            format_func=lambda x: f"{x} (Cyclone-Arnab format)", label_visibility="collapsed")
        st.caption("Bajaj General Insurance Limited's Fire Final Survey Report format: the insurance company "
                   "prints as Bajaj General Insurance Limited. Choose it only for a Bajaj General claim.")
    elif dept == "Fire":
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
                 and not (dept == "Marine" and rtype == "FSR")
                 and not (dept == "Fire" and rtype == "FSR" and sub != FIRE_FSR_TEMPLATE))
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
        prefetch = ws.get_prefetch(rtype, sub, dept)
        if prefetch.get("status") == "ready" and (prefetch.get("evidence") or {}).get("status") != "changed":
            prefetch = ws.ready_prefetch(rtype, sub, dept, prefetch)
        if prefetch.get("status") == "ready" and (prefetch.get("evidence") or {}).get("status") != "changed":
            ws.adopt_prefetch(prefetch)
            st.session_state.rb_prefetch_status = "ready"
        else:
            # not prepared yet, or prepared from other documents than the case holds now: the
            # facts are re-derived from ALL of them first (no narrative is paid for by opening)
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
    in_review = bool(ws.review_items())
    for key, label in (("_policy_discrepancies", "Policy"),
                       ("_amount_discrepancies", "Amounts"),
                       ("_fact_conflicts", "Documents disagree"),
                       ("_coverage_notes", "Coverage / domain")):
        val = str(ctx.fields.get(key, "") or "").strip()
        for part in [p.strip() for p in val.split(";") if p.strip()]:
            # the narrative findings and the review of the surveyor's own text are shown in
            # full (severity, evidence, status) under Release review
            if in_review and part.startswith(("NARRATIVE_CONSISTENCY", "NARRATIVE_EDIT_REVIEW")):
                continue
            # the Fire narrative's cross-section checks and a document whose file name
            # and content disagree: their own labels, the same surveyor-only notes
            notes.append(("Narrative consistency" if part.startswith("NARRATIVE_CONSISTENCY")
                          else "Document type" if part.startswith("DOCUMENT_TYPE_REVIEW")
                          else label, part))
    _conflict_confirmation()
    _release_review()
    if not notes:
        return
    with st.expander(f"Points for reconciliation ({len(notes)}) — review before "
                     f"you send the report", expanded=True):
        st.caption("Deterministic checks flagged these. Nothing was changed "
                   "automatically. Fix them in the fields below, or leave them "
                   "for the report to state as unreconciled.")
        for label, part in notes:
            st.markdown(f"- **{label}:** {part}")


def _fsr_insurer_notice() -> None:
    """Bajaj General Fire FSR: the policy's insurer as the backend read it (case record / policy
    documents) beside the insurer this format prints. Shown, never decided here."""
    chk = st.session_state.get("rb_fsr_insurer") or {}
    if not isinstance(chk, dict):
        return
    mine = chk.get("template_insurer") or "the template's insurer"
    if chk.get("status") == "mismatch":
        said = "; ".join("%s (%s)" % (r.get("name"), ", ".join(r.get("sources") or []))
                         for r in chk.get("readings") or [] if isinstance(r, dict))
        st.warning(f"This format prints **{mine}**, but the policy's insurer reads: {said}. Use this format only "
                   f"for a {mine} policy. A FINAL report waits for your confirmation under Material conflicts that "
                   f"the policy IS {mine}'s - the original policy document sighted or the insurer's written "
                   "confirmation, named in the note. Acknowledging the conflict as unresolved allows a draft only; "
                   "otherwise choose the report format of the policy's insurer.")
    elif chk.get("status") == "unknown":
        st.info(f"No case record or policy document names the policy's insurer. This format prints {mine}: "
                "confirm the policy is theirs before you issue it.")


def _evidence_package(ctx) -> None:
    """Fire ILA: the evidence package the narrative is written from (built by the backend,
    read here only): each fact with the kind of document that records it. Surveyor only."""
    try:
        pkg = json.loads(ctx.fields.get("_fire_evidence_package") or "{}")
    except (TypeError, ValueError):
        pkg = {}
    if not isinstance(pkg, dict) or not pkg:
        return

    def src(e):
        s = str(e.get("label") or "")
        if e.get("page"):
            s += ", page %s" % e["page"]
        return "%s [%s]" % (s, e.get("kind") or "")
    lines = [("Chronology", "%s: %s — %s" % (c.get("event"), c.get("value"), src(c)))
             for c in pkg.get("chronology") or [] if isinstance(c, dict)]
    lines += [("Statement", "%s — content %s, verification %s" % (
        s.get("maker") or s.get("role") or "maker", s.get("content"), s.get("verification")))
        for s in pkg.get("statements") or [] if isinstance(s, dict)]
    sv = pkg.get("survey") if isinstance(pkg.get("survey"), dict) else {}
    lines.append(("Survey record", "; ".join("%s (%s)" % (r.get("label"), "reliable" if r.get("reliable")
                                                           else "transcription unreliable")
                                             for r in sv.get("records") or []) or "none on record"))
    lines += [("Damage", "%s — %s — %s" % (r.get("item"), r.get("condition") or "condition not recorded", src(r)))
              for r in (pkg.get("inventory") or []) + (pkg.get("other_damage") or []) if isinstance(r, dict)]
    lines += [("Unresolved", str(c)) for c in pkg.get("conflicts") or []]
    with st.expander("Evidence package — what the narrative is written from (surveyor only)"):
        st.caption("Each fact with the kind of document that records it. [reported] is the author's "
                   "account; only [our survey record] is what was seen at the survey. A file name is "
                   "never evidence.")
        for label, part in lines:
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


_SEVERITY_TONE = {"critical": "err", "major": "warn", "minor": "idle"}


def _evidence_page(item: dict, e: dict, n: int) -> None:
    """One evidence entry, with its source page on request (a local page render on the
    backend: no OCR, no provider)."""
    doc, page = str(e.get("document") or ""), str(e.get("page") or "")
    label = " — ".join(x for x in (str(e.get("label") or ""), doc, ("page " + page) if page else "") if x)
    st.caption("Evidence: " + (label or "not located"))
    first = re.match(r"\d+", page)
    if doc and first and st.toggle("Show the source page", key=f"rv_pg_{item.get('id')}_{n}"):
        png = ws.statement_page_image(doc, int(first.group(0)))
        if png:
            st.image(png, use_container_width=True)
        else:
            st.caption("The page could not be shown.")


_REVISABLE = {"circumstances": "fire_circumstances", "nature": "fire_nature_extent",
              "observations": "fire_observations", "cause": "fire_pp_cause"}


def _revision_offer(item: dict) -> None:
    """Only when the backend has AI revision switched on: ONE explicit, attributed, capped
    correction attempt of the model-written section this finding is in (billed). Hidden
    otherwise -- nothing here ever runs on its own."""
    rev = st.session_state.get("rb_revision") or {}
    key = _REVISABLE.get(str(item.get("section") or ""))
    if not (rev.get("enabled") and key and item.get("kind") == "narrative"):
        return
    with st.form(f"rv_ai_{item.get('id')}"):
        st.caption("Ask AI to correct this section once (billed; kept only if the evidence checks pass "
                   "it; never your own text or the statement).")
        cap = st.number_input("Spending cap (USD)", min_value=0.0, max_value=float(rev.get("cap") or 0.0),
                              value=float(rev.get("cap") or 0.0), step=0.01, key=f"rv_ai_cap_{item.get('id')}")
        who = st.text_input("Authorised by", key=f"rv_ai_by_{item.get('id')}")
        if st.form_submit_button("Correct this section with AI (one attempt)"):
            if not who.strip():
                st.error("State who authorises the attempt.")
                return
            r = ws.revise_section(key, who, cap, st.session_state.rb_report_type,
                                  st.session_state.rb_sub_type, st.session_state.rb_department)
            if r.get("error"):
                st.error("Not run: %s" % str(r["error"])[:200])
            else:
                st.info("Attempt %s%s." % (r.get("outcome"), (": " + "; ".join(r.get("reasons") or []))
                                           if r.get("reasons") else ""))


def _release_review() -> None:
    """Fire ILA: every narrative finding of the report AS COMPOSED and every review point
    of the surveyor's own text -- section, the exact statement, category, severity, the
    evidence, the values that disagree, the required action and its status. A CRITICAL or
    MAJOR item holds back a FINAL report until the surveyor records how it was resolved
    (an attributed, evidence-linked record); a draft can be issued meanwhile. Opening or
    saving the Builder never resolves anything, and nothing here changes the report."""
    items = ws.review_items()
    if not items:
        return
    recs, open_ = ws.confirmations(), ws.open_review_items()
    blocking = [i for i in items if i.get("severity") in ("critical", "major")
                and i.get("resolution") == "confirmation"]
    with st.expander(f"Release review — {len(open_)} of {len(blocking)} finding(s) awaiting your review "
                     f"before a FINAL report", expanded=bool(open_)):
        st.caption("Critical: the text must be corrected, or the evidence that supports it recorded. "
                   "Major: record your review. Minor: information only. A finding re-opens when the "
                   "text, the evidence or the narrative changes.")
        for it in items:
            sev = str(it.get("severity") or "")
            st.markdown(f"{pill(sev.upper() or 'INFO', _SEVERITY_TONE.get(sev, 'idle'))} "
                        f"**{esc(it.get('category') or it.get('code') or '')}** — section: "
                        f"{esc(it.get('section') or '')}", unsafe_allow_html=True)
            if it.get("text"):
                st.markdown("> " + esc(str(it["text"])[:600]))
            st.caption("Problem: " + str(it.get("note") or it.get("code") or ""))
            if it.get("values"):
                st.caption("Values: " + " | ".join(str(v) for v in it["values"]))
            for n, e in enumerate(it.get("evidence") or []):
                if isinstance(e, dict):
                    _evidence_page(it, e, n)
            if it.get("action"):
                st.caption("Required action: " + str(it["action"]))
            if it.get("resolution") == "statement_review":
                st.caption("Status: resolved in the statement review (Narrative → Statement of Eyewitness).")
                st.divider()
                continue
            if it.get("resolution") != "confirmation":
                st.caption("Status: information (never blocks the report).")
                st.divider()
                continue
            rec = recs.get(it.get("id"))
            if rec:
                st.caption("Status: RESOLVED — %s, by %s on %s%s" % (
                    ws.FINDING_BASES.get(rec.get("basis"), rec.get("basis")), rec.get("confirmed_by"),
                    rec.get("confirmed_at"), (" — " + rec["basis_note"]) if rec.get("basis_note") else ""))
                if st.button("Withdraw this resolution", key=f"rv_w_{it.get('id')}"):
                    ws.withdraw_resolution(it.get("id"))
                    st.rerun()
            else:
                st.caption("Status: OPEN")
                _revision_offer(it)
                bases = ws.finding_bases(it)
                with st.form(f"rv_{it.get('id')}"):
                    b = st.selectbox("How it was resolved", list(bases), format_func=lambda x: bases[x],
                                     key=f"rv_b_{it.get('id')}")
                    n_ = st.text_input("Evidence or reason (document and page, or why)", key=f"rv_n_{it.get('id')}")
                    who = st.text_input("Reviewed by", key=f"rv_by_{it.get('id')}")
                    if st.form_submit_button("Record review"):
                        err = ws.record_resolution(it, b, n_, who)
                        if err:
                            st.error(err)
                        else:
                            st.rerun()
            st.divider()


_API_OVERRIDE_FIELDS = {"insurer_claim_no": "Insurers' Claim No.", "policy_no": "Policy No.",
                        "policy_period": "Period of Insurance", "type_of_policy": "Policy Type",
                        "date_of_loss": "Date of Loss", "date_of_intimation": "Date of Intimation",
                        "date_of_survey": "Date of Survey", "location_of_loss": "Place of Loss",
                        "cause_of_loss_brief": "Cause of Loss"}


def _api_override_panel() -> None:
    """Fire ILA: the case record's (API) values print in their fields; a value typed over
    one is kept out and named. Printing another value needs this explicit, attributed
    record, made against the current case-record value."""
    api_f = st.session_state.api_fields or {}
    keys = [k for k in _API_OVERRIDE_FIELDS if str(api_f.get(k) or "").strip()]
    if not keys:
        return
    recs = ws.api_overrides()
    with st.expander(f"Case record values — {len(recs)} authorised override(s)", expanded=False):
        st.caption("The case record's value prints in each of these fields. A value typed into "
                   "the field does not replace it; record an authorised override to print another.")
        for k in keys:
            if k in recs:
                r = recs[k]
                st.markdown(f"**{_API_OVERRIDE_FIELDS[k]}:** {r.get('value')} (case record: "
                            f"{r.get('api_value')}) — {r.get('basis')}, by {r.get('by')} on {r.get('at')}")
                if st.button("Withdraw", key=f"api_ov_w_{k}"):
                    ws.withdraw_api_override(k)
                    st.rerun()
        with st.form("api_override"):
            k = st.selectbox("Field", keys, format_func=lambda x: _API_OVERRIDE_FIELDS[x])
            v = st.text_input("Value to print")
            b = st.text_input("Basis (e.g. insurer's written confirmation)")
            who = st.text_input("Authorised by")
            if st.form_submit_button("Record override"):
                err = ws.record_api_override(k, str(api_f.get(k) or ""), v, b, who)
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
    "SURVEY_VISITS_CHANGED": "it was written before the survey visits now on record were taken into account",
}
_COMMON_LABEL = {"about_the_insured": "About the Insured", "preamble": "the Preamble",
                 "item_description": "the item description", "page1_survey_brief": "the page-1 survey brief",
                 "project_description": "the project details", "affected_items_specification":
                 "the affected-items specification"}


def reextract_confirm(dept: str, rtype: str, sub: str, key: str) -> bool:
    """The explicit Re-Extract, in two steps: what it would do and its ESTIMATED cost (a read,
    nothing runs), then the surveyor's confirmation. Returns True when it was started."""
    plan = st.session_state.get("_reextract_plan")
    if plan is None:
        if st.button("Re-Extract (AI) — re-read the case", key=f"{key}_plan",
                     help="Shows what will be re-read and its estimated cost first; nothing runs yet."):
            st.session_state["_reextract_plan"] = ws.reextract_plan(dept, rtype, sub) or {}
            st.rerun()
        return False
    est = plan.get("estimate")
    if not isinstance(est, dict) or plan.get("error") or est.get("price_basis") == "unknown":
        # unknown cost is never shown as zero: a plan that could not be read (or priced) says so
        st.warning("The Re-Extract plan could not be read%s: what it would re-read and its AI cost are "
                   "UNKNOWN (not zero). Confirm only if you accept a billed re-read of the new or changed "
                   "documents." % ((" (%s)" % str(plan["error"])[:160]) if plan.get("error") else ""))
    else:
        st.markdown("**Re-Extract plan** — %d document(s) in the case" % int(plan.get("documents") or 0))
        st.caption("Read again (new or replaced): %s" % (", ".join(plan.get("read") or []) or "none"))
        st.caption("Reused as already read (no OCR, no embedding, no AI): %d document(s)"
                   % len(plan.get("reused") or []))
        if plan.get("retry_incomplete"):
            st.caption("Pages an earlier reading left incomplete, read again: " + ", ".join(plan["retry_incomplete"]))
        if plan.get("common_narrative"):
            st.caption("Rewritten from all the documents: " + ", ".join(
                _COMMON_LABEL.get(k, k) for k in plan["common_narrative"]))
        st.caption("Every report fact is then re-derived from ALL the documents. Estimated AI cost: about USD %.3f "
                   "(%d extraction and %d narrative call(s), %s rates) — an estimate, not an invoice.%s Your edits "
                   "are kept; the report narrative is rewritten only when you ask."
                   % (float(est.get("usd") or 0), int(est.get("extraction_calls") or 0),
                      int(est.get("narrative_calls") or 0), est.get("price_basis") or "configured",
                      (" The text length of %s is not known, so its share is a rough allowance."
                       % ", ".join(est["text_length_unknown"])) if est.get("text_length_unknown") else ""))
    c1, c2 = st.columns(2)
    if c1.button("Confirm Re-Extract", key=f"{key}_go", type="primary", use_container_width=True):
        st.session_state.pop("_reextract_plan", None)
        ws.start_prefetch(dept, rtype, sub, force=True)
        return True
    if c2.button("Cancel", key=f"{key}_cancel", use_container_width=True):
        st.session_state.pop("_reextract_plan", None)
        st.rerun()
    return False


def _evidence_notice(dept: str, rtype: str, sub: str) -> None:
    """The case's documents are no longer the ones this report data was built from (a
    document added, replaced or removed since): say which, and offer the explicit
    Re-Extract. A document whose upload was not processed is named too."""
    if st.session_state.rb_prefetch_status != "ready":
        return
    ev = st.session_state.get("rb_evidence") or {}
    ch = ev.get("changes") or {}
    for d in ev.get("not_processed") or []:
        st.warning("%s is not used in the report: %s. Upload it again to include it." % (
            d.get("name"), "its upload is still being processed or was interrupted"
            if d.get("status") == "pending" else "its text could not be read (%s)" % (d.get("error") or "unreadable")))
    if ev.get("status") != "changed":
        return
    bits = [("added", "added"), ("replaced", "replaced"), ("removed", "removed")]
    if (ev.get("derivation") or {}).get("stale") and not any(ch.get(k) for k, _ in bits):
        st.warning("This report data was prepared by an earlier version of the report rules. "
                   "Re-Extract to re-derive the facts from the same documents (your edits are kept).")
        if reextract_confirm(dept, rtype, sub, "rb_ev_reextract"):
            st.session_state.rb_prefetch_status = "running"
            st.rerun()
        return
    st.warning("The case's documents changed after this report data was prepared — " + "; ".join(
        "%s: %s" % (lbl, ", ".join(ch[k])) for k, lbl in bits if ch.get(k))
        + ". Re-Extract to re-derive every fact from all the documents.")
    if reextract_confirm(dept, rtype, sub, "rb_ev_reextract"):
        st.session_state.rb_prefetch_status = "running"
        st.rerun()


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
    status, failure = nar.get("status"), nar.get("failure") or {}
    failed = bool(failure) or nar.get("reason") == "GENERATION_FAILED"
    common = [k for k in st.session_state.get("rb_common_stale") or []]
    if common and status == "ready" and not failed:
        names = ", ".join(_COMMON_LABEL.get(k, k) for k in common)
        st.warning("%s was written from earlier evidence (the case's documents changed since) and is shown as "
                   "it was. Regenerate the narrative to rewrite it from all the documents."
                   % (names[:1].upper() + names[1:]))
    if status not in ("stale", "missing") and not failed and not common:
        return
    if failed:
        # WHY, in the surveyor's words: a call the application's own spending limit refused
        # never reached the AI provider -- "the provider returned no answer" misdirected the fix
        labels = {k: lbl for rows in field_sections(rtype, sub, dept).values() for k, lbl in rows}
        secs = [labels.get(k, k) for k in failure.get("sections") or []]
        why = (ai_failure_lines((failure.get("reasons") or {}).values())
               if failure.get("causes_recorded") else [])
        st.warning("The last attempt to prepare this report's narrative did not complete%s%s. "
                   "Nothing was saved as finished%s. %s"
                   % (" for %d section(s) (%s)" % (len(secs), ", ".join(secs)) if secs else "",
                      " on %s" % failure["at"].replace("T", " ") if failure.get("at") else "",
                      "; the narrative shown is the earlier one" if status == "ready" else "",
                      ("Cause: " + "; ".join(why) + ". Resolve it before preparing the narrative again "
                       "— each attempt is billed.") if why else
                      "Its cause was not recorded (an attempt made before causes were kept): check the "
                      "AI budget left in the System panel and the backend log before trying again "
                      "— each attempt is billed."))
    elif status == "stale":
        st.warning("The saved report narrative is not used: "
                   + _NARRATIVE_REASON.get(nar.get("reason"), "it is out of date")
                   + ". Its sections stay empty until you regenerate it.")
    elif status == "missing":
        st.info("This report's narrative has not been prepared yet.")
    c1, _ = st.columns([2, 5])
    if c1.button("Prepare narrative (AI)" if status == "missing" else "Regenerate narrative (AI)",
                 key="rb_narrative_regen", use_container_width=True,
                 help="One billed AI step. Sections you edited are kept as you wrote them."):
        with st.spinner("Writing the report narrative..."):
            # a current report narrative is kept when only a common section is stale: the
            # same explicit action rewrites what is stale and nothing else
            kept = ws.refresh_narrative(rtype, sub, dept, regenerate=(status == "ready" and not common))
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
    _evidence_notice(dept, rtype, sub)
    _narrative_notice(dept, rtype, sub)

    if st.session_state.rb_prefetch_status != "ready":
        _await_prefetch(dept, rtype, sub)
        return

    # API values fill blanks; anything already extracted or edited wins.
    for k, v in (st.session_state.api_fields or {}).items():
        if v and not st.session_state.rb_fields.get(k):
            st.session_state.rb_fields[k] = v

    if rtype == "FSR" and dept != "Fire":       # the Engineering FSR's standard wording only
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
        if dept == "Fire" and rtype == "FSR":
            # the Bajaj General Fire FSR: its own fixed template (Cyclone-Arnab format)
            _fsr_insurer_notice()
            _evidence_package(ctx)
            _api_override_panel()
            header_view.fire_fsr_report_header(ctx)
            names = [n for n, _ in FIRE_FSR_TABS] + ["Preview", "Download"]
            tabs = st.tabs(names)
            for tab, (_n, secs) in zip(tabs, FIRE_FSR_TABS):
                with tab:
                    for sec in secs:
                        fields_view.render_section(ctx, sec, sections.get(sec, []), fixed=True)
            with tabs[-2]:
                preview.render(ctx)
            with tabs[-1]:
                downloads.render(ctx)
                cost.render()          # read-only ledger view
            drawer.render(side)
            merged = dict(st.session_state.rb_fields)
            merged.update(ctx.edited)
            st.session_state.rb_fields = merged
            return
        if dept == "Fire" and rtype == "ILA":
            _evidence_package(ctx)
            _api_override_panel()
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
            # in report order: the Preamble follows the claim details, on the Claim tab
            fire_tab_sections = [
                ("1. CLAIM DETAILS", "PREAMBLE"), ("2. POLICY PARTICULARS",), ("3. REPORT NARRATIVE",),
                ("4. POLICY PURVIEW",), ("5. FINAL DETAILS",),
            ]
            for tab, secs in zip(tabs[:5], fire_tab_sections):
                with tab:
                    for sec in secs:
                        fields_view.render_section(ctx, sec, sections.get(sec, []))
            with tabs[1]:                               # Policy: surveyor-only, view only
                derivation.render(ctx.fields)
            with tabs[-3]:
                photos.gallery(fire=True)
                st.divider()
                st.markdown('<div class="section-header">Extra sections</div>',
                            unsafe_allow_html=True)
                fields_view.custom_sections(ctx)
            with tabs[-2]:
                preview.render(ctx)
            with tabs[-1]:
                downloads.render(ctx)
                cost.render()          # read-only ledger view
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
            cost.render()              # read-only ledger view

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
