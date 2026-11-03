"""frontend/views/report/preview.py — read the report before you build it.

Renders `report["sections"]` exactly as POST /report/generate returned it. That
call runs ZERO AI (it renders the report object extraction already produced),
and it is made only when the user asks for a preview — never on a rerun.

This is a reading view, not a second renderer: it shows the same section rows
the PDF and Word writers consume. Values that the writers assemble at print
time (the Sum Insured table) are named rather than re-created here, because a
second implementation of that logic in the frontend is exactly how screen and
report drift apart.
"""
from __future__ import annotations

import streamlit as st

from components.status import esc
from services import workspace as ws
from views.report import payload as payload_mod

_SKIP_KEYS = {"_regarding_line", "_regarding_full"}


def _quality(report: dict) -> None:
    writing = report.get("narrative_quality") or {}
    if writing.get("requires_surveyor_review"):
        st.warning("Narrative requires surveyor review before issue. "
                   "Writing checks flag possible defects; no facts were rewritten.")
    q = report.get("quality") or {}
    if not q:
        return
    pp = q.get("policy_particulars") or {}
    st.markdown(
        f'<div class="stat-row">'
        f'<div class="stat"><div class="k">Required fields</div>'
        f'<div class="v">{esc(q.get("score", 0))}%</div>'
        f'<div class="m">{esc(q.get("total", 0) - len(q.get("missing", [])))} '
        f'of {esc(q.get("total", 0))} present</div></div>'
        f'<div class="stat"><div class="k">Policy particulars</div>'
        f'<div class="v">{esc(pp.get("score", 0))}%</div>'
        f'<div class="m">{esc(len(pp.get("present", [])))} of '
        f'{esc(len(pp.get("present", [])) + len(pp.get("absent", [])))} sections '
        f'carry values</div></div>'
        f'<div class="stat"><div class="k">Sections</div>'
        f'<div class="v">{esc(len(report.get("sections") or {}))}</div>'
        f'<div class="m">printed in the report</div></div>'
        f'</div>', unsafe_allow_html=True)
    missing = q.get("missing") or []
    absent = pp.get("absent") or []
    if missing or absent:
        with st.expander(f"Still empty ({len(missing) + len(absent)})",
                         expanded=False):
            for m in missing:
                st.markdown(f"- Required field **{esc(m)}**")
            for a in absent:
                st.markdown(f"- Policy particulars: **{esc(a)}** has no value")


def _rows(rows: list) -> None:
    for r in rows:
        key = r.get("key", "")
        if key in _SKIP_KEYS:
            continue
        label = str(r.get("label", "") or key)
        value = str(r.get("value", "") or "")
        nt = r.get("nested_table")
        if key == "sum_insured_table":
            value = ("Sum Insured table — assembled by the report writer from "
                     "the rows on the Sum Insured tab.")
        elif nt and not value:
            value = "\n".join(" · ".join(str(c) for c in row)
                              for row in nt if isinstance(row, (list, tuple)))
        if not value.strip():
            continue
        st.markdown(f'<div class="kv"><div class="k">{esc(label)}</div>'
                    f'<div class="v">{esc(value)}</div></div>',
                    unsafe_allow_html=True)


# The Bajaj General Fire FSR's rows in the template's order (backend fire_fsr): (label, value key)
_FSR_ROWS = [("SURVEY REPORT", None), ("Insurance Company", "insurance_company"),
             ("Surveyor Reference Number", "ref_no"), ("Claim Number", "claim_no"), ("Date of Loss", "date_of_loss"),
             ("Date of Intimation", "date_of_intimation"), ("Date of Surveyor Appointment", "appointment_date"),
             ("Surveyor Contact Person", "contact_person"), ("Contact Number", "contact_number"),
             ("HYPOTHECATIONS / LOAN PARTICULARS", None), ("Bank Name", "bank_name"),
             ("Bank Account Number", "bank_account_no"), ("Bank Branch Name", "bank_branch"),
             ("CC Limit / Loan amount", "cc_limit"), ("INSURANCE POLICY PARTICULARS", None),
             ("Insured's Name", "insured_name"), ("Place of Loss Detailed Address", "loss_address"),
             ("Pin Code", "pin_code"), ("Risk Location", "risk_location"), ("Type of Policy", "policy_type"),
             ("Insurance Policy Number", "policy_no"), ("Occupancy", "occupancy"),
             ("SURVEY PARTICULARS", None), ("Nature of Business", "nature_of_business"),
             ("Circumstances of Loss", "circumstances"), ("Cause of Loss", "cause"),
             ("Nature & Extent of damage", "nature_extent"), ("Water level inside the premises", "water_level"),
             ("Insured's Claimed Amount", "claimed_amount"), ("Our comment on Liability", "liability_comment"),
             ("Dead Stock, Slow moving factor", "dead_stock"), ("Salvage Component", "salvage"),
             ("Hypothecation Clause", "hypothecation_clause"), ("Endorsements", "endorsements"),
             ("Remark on Overall Survey", "overall_remark")]


def _kv(label: str, value: str) -> None:
    st.markdown(f'<div class="kv"><div class="k">{esc(label)}</div><div class="v">{esc(value)}</div></div>',
                unsafe_allow_html=True)


def _fire_fsr(m: dict) -> None:
    """The Bajaj General Fire FSR model as both writers print it (a reading view)."""
    v = m.get("values") or {}
    st.markdown('<div class="pv">', unsafe_allow_html=True)
    _kv("Survey Report Date", str(m.get("date") or ""))
    _kv("Report Received Date", str(m.get("received_date") or ""))
    for label, key in _FSR_ROWS:
        if key is None:
            st.markdown(f'<div class="pv-sec">{esc(label)}</div>', unsafe_allow_html=True)
            continue
        if key == "overall_remark":          # the template's order: the enclosures, then the remark
            _kv("Enclosures Documents", "\n".join("%d. %s" % (i + 1, x)
                                                  for i, x in enumerate(m.get("enclosures") or [])))
        _kv(label, str(v.get(key) or ""))
        if key == "occupancy":
            per = m.get("period") or {}
            _kv("Policy Period", "Start Date : %s    End Date : %s" % (per.get("start", ""), per.get("end", "")))
            si = m.get("si") or {}
            rows = [" | ".join(x for x in (r.get("description"), r.get("amount"), r.get("remark")) if x)
                    for r in si.get("rows") or []]
            _kv("Section Wise Detailed Description & Sum Insured",
                "\n".join(rows + ["Total | %s" % si.get("total", "")]))
    st.markdown('</div>', unsafe_allow_html=True)


def render(ctx) -> None:
    st.markdown('<div class="section-header">Preview</div>', unsafe_allow_html=True)
    st.caption("Shows the report data exactly as the PDF and Word writers will "
               "receive it. No AI runs — this is the extraction as it stands.")

    c1, c2 = st.columns([2, 6])
    if c1.button("Build preview", type="primary", use_container_width=True,
                 key="pv_build"):
        with st.spinner("Assembling the report…"):
            gen = ws.api_post_generate(payload_mod.build(ctx, "pdf")["request"])
        if gen.get("error"):
            st.error(f"Preview failed: {gen['error'][:200]}")
        else:
            st.session_state.rb_preview = gen.get("report") or {}
            # the release review of the report AS POSTED (Fire ILA): your edits included
            _rel = (st.session_state.rb_preview or {}).get("release") or {}
            if isinstance(_rel.get("review_items"), list):
                st.session_state.rb_review_items = _rel["review_items"]
        st.rerun()

    report = st.session_state.rb_preview
    if not report:
        st.markdown('<div class="empty"><div class="t">No preview yet</div>'
                    '<div class="d">Build one to read the report before you '
                    'generate the files.</div></div>', unsafe_allow_html=True)
        return

    _quality(report)

    if isinstance(report.get("fire_fsr"), dict) and report["fire_fsr"].get("values"):
        _fire_fsr(report["fire_fsr"])        # the Bajaj General Fire FSR prints its own model
        return

    sections = report.get("sections") or {}
    obs = report.get("observations") or {}
    st.markdown('<div class="pv">', unsafe_allow_html=True)
    for name, rows in sections.items():
        st.markdown(f'<div class="pv-sec">{esc(name)}</div>', unsafe_allow_html=True)
        _rows(rows if isinstance(rows, list) else rows.get("rows", []))
    live_obs = {k: v for k, v in obs.items() if str(v or "").strip()}
    if live_obs and st.session_state.rb_include_obs:
        st.markdown('<div class="pv-sec">Occurrence of loss &amp; observations</div>',
                    unsafe_allow_html=True)
        for k, v in live_obs.items():
            st.markdown(f'<div class="kv"><div class="k">'
                        f'{esc(k.replace("_", " ").title())}</div>'
                        f'<div class="v">{esc(v)}</div></div>',
                        unsafe_allow_html=True)
    st.markdown('</div>', unsafe_allow_html=True)
