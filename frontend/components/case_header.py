"""frontend/components/case_header.py — "which case am I working on".

One compact bar, shown on every case page, so Chat, Documents and Report can
never disagree about what the case is. It answers the four questions a user has
on arrival: which case, who is it for, how many documents, what is happening
right now — and it puts the next step one click away.

It also hosts the two global status surfaces (ingestion progress and the
degraded-AI banner) so they appear wherever the user happens to be.
"""
from __future__ import annotations

import streamlit as st

from components.status import case_state, degraded_banner, esc, indexing_progress, pill

# The website-API common fields, in the order a surveyor reads them.
CASE_GRID = [
    [("ref_no", "Reference No."), ("insurer_claim_no", "Insurer Claim No."),
     ("policy_no", "Policy No.")],
    [("insurer", "Insurer"), ("insured", "Insured")],
    [("type_of_policy", "Type of Policy"), ("policy_period", "Policy Period")],
    [("appointed_by", "Appointed By"), ("date_of_appointment", "Date of Appointment")],
    [("date_of_loss", "Date of Loss"), ("location_of_loss", "Location of Loss")],
    [("date_of_survey", "Date of Survey"), ("held_in_presence_of", "Held In Presence of")],
    [("md_intimated_loss", "Intimated Loss Amount"), ("insured_claim_no", "Insured Claim No."),
     ("cause_of_loss_brief", "Cause of Loss")],
]

# Two destinations: documents live inside Chat now, so the header moves
# between the two tools and nowhere else.
_NAV = [("chat", "Chat"), ("report", "Report Builder")]


def case_ref() -> str:
    return (st.session_state.api_job_no
            or st.session_state.rb_fields.get("ref_no", "")
            or st.session_state.session_id)


def case_who() -> str:
    """The insured, first line only — the human name for the case."""
    api_f = st.session_state.api_fields or {}
    ins = str(api_f.get("insured", "") or
              st.session_state.rb_fields.get("insured", "") or "").strip()
    return ins.split("\n")[0][:60]


def header(active: str = "chat") -> None:
    n_docs = len(st.session_state.files or [])
    label, tone = case_state()
    bits = [pill(f"{n_docs} document" + ("s" if n_docs != 1 else ""), "idle")]
    if st.session_state.api_fields_loaded:
        bits.append(pill("Case data linked", "info"))
    bits.append(pill(label, tone, dot=True))

    who = case_who()
    cols = st.columns([6.4, 1.35, 1.95])
    with cols[0]:
        st.markdown(
            f'<div class="case-head"><div>'
            f'<div class="ref">{esc(case_ref())}</div>'
            f'<div class="who">{esc(who) if who else "Insured not identified yet"}</div>'
            f'</div><div class="spacer"></div><div>{"".join(bits)}</div></div>',
            unsafe_allow_html=True)
    for col, (page, text) in zip(cols[1:], _NAV):
        if col.button(text, key=f"hdrnav_{page}", use_container_width=True,
                      type="primary" if active == page else "secondary"):
            st.session_state.page = page
            st.rerun()

    indexing_progress()
    degraded_banner()


def case_data_panel(expanded: bool = False) -> None:
    """The website-API case data, read-only.

    Editing happens in Report Builder, which is the single place that writes
    report fields — showing an editable copy here would be a second source of
    truth.
    """
    api_f = st.session_state.api_fields or {}
    if not (st.session_state.api_fields_loaded and api_f):
        return
    with st.expander(f"Case data from the AKG website — {st.session_state.api_job_no}",
                     expanded=expanded):
        for row in CASE_GRID:
            if not any(api_f.get(k) or st.session_state.rb_fields.get(k) for k, _ in row):
                continue
            for col, (k, lbl) in zip(st.columns(len(row)), row):
                v = str(api_f.get(k, "") or st.session_state.rb_fields.get(k, "") or "—")
                col.markdown(
                    f'<div class="field-label">{esc(lbl)}</div>'
                    f'<div class="field-value">{esc(v)}</div>',
                    unsafe_allow_html=True)
        st.caption("Supplied by the AKG website. Edit these in Report Builder.")
