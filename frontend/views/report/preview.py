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
