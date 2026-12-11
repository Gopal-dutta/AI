"""frontend/views/report/downloads.py — generate and download PDF / Word.

A plain Generate runs ZERO AI on the backend: it renders the report object that
extraction already produced, so PDF and Word always carry identical data. The
only two buttons that spend AI credit live behind "Advanced" and say so.
"""
from __future__ import annotations

import time

import streamlit as st

from services import workspace as ws
from services.workspace import save_overrides
from views.report import payload as payload_mod
from views.report import statement

_PDF_MIME = "application/pdf"
_DOCX_MIME = ("application/vnd.openxmlformats-officedocument"
              ".wordprocessingml.document")


def _format_column(ctx, fmt: str, label: str, mime: str, primary: bool,
                   finalize: bool = False, blocked: bool = False) -> None:
    job_key = f"{ctx.sub}:{fmt}"
    job_id = st.session_state.rb_jobs.get(job_key)
    kind = "primary" if primary else "secondary"
    if not job_id:
        if st.button(f"Generate {label}" + (" (final)" if finalize else ""),
                     key=f"gen_{fmt}_{ctx.sub}", disabled=blocked,
                     use_container_width=True, type=kind):
            save_overrides()
            resp = ws.start_job(payload_mod.build(ctx, fmt, finalize=finalize))
            if resp.get("job_id"):
                st.session_state.rb_jobs[job_key] = resp["job_id"]
                st.rerun()
            else:
                st.error(f"Could not start the {label} job: {resp.get('error', '')}")
        return

    status = ws.job_status(job_id)
    state = status.get("status", "unknown") if isinstance(status, dict) else "unknown"
    if state == "completed":
        data, name = ws.download_job(job_id, f"AKG_{ctx.rtype}_{ctx.sub}.{fmt}")
        if data is None:
            st.error(f"{label} download failed: {name}")
        else:
            st.download_button(label=f"Download {label}", data=data,
                               file_name=name, mime=mime, key=f"dl_{job_key}",
                               use_container_width=True, type=kind)
        if st.button(f"Rebuild {label}", key=f"regen_{fmt}_{ctx.sub}",
                     use_container_width=True, type="tertiary"):
            st.session_state.rb_jobs.pop(job_key, None)
            st.session_state.get("_job_artifacts", {}).pop(job_id, None)
            st.session_state.get("_job_status_cache", {}).pop(job_id, None)
            st.session_state.get("_jobs_finished", set()).discard(job_id)
            st.rerun()
    elif state in ("queued", "running"):
        st.button(f"Building {label}…", disabled=True, use_container_width=True)
    elif state == "failed":
        err = status.get("error", "") if isinstance(status, dict) else ""
        st.error(f"{label} failed: {err[:120]}")
        if st.button(f"Try {label} again", key=f"retry_{fmt}_{ctx.sub}",
                     use_container_width=True):
            st.session_state.rb_jobs.pop(job_key, None)
            st.session_state.get("_jobs_finished", set()).discard(job_id)
            st.rerun()


@st.fragment(run_every="3s")
def _job_watcher() -> None:
    """Re-runs the whole page ONCE, at the moment the last job finishes.

    A fragment, not `time.sleep(3); st.rerun()` at page scope — that blocked
    the Streamlit worker and re-rendered the entire editor every three seconds
    while a report was building.

    It also has to stop. A watcher that reruns the app whenever a *completed*
    job is present never stops: the rerun re-renders the watcher, which reruns
    the app again, for as long as the finished job sits in rb_jobs. So the
    rerun fires only on the transition from pending to done, and once a job id
    is known to be finished its status is never fetched again.
    """
    jobs = [j for j in st.session_state.rb_jobs.values() if j]
    done = st.session_state.setdefault("_jobs_finished", set())
    watch = [j for j in jobs if j not in done]
    if not watch:
        return
    pending = []
    for jid in watch:
        j = ws.job_status(jid)
        if isinstance(j, dict) and j.get("status") in ("queued", "running"):
            pending.append(jid)
        else:
            done.add(jid)
    if pending:
        st.caption("Building the report…")
        return
    st.rerun(scope="app")


def render(ctx) -> None:
    st.markdown('<div class="section-header">Generate the report</div>',
                unsafe_allow_html=True)
    st.caption("Renders the report data as it stands. No AI runs, so the PDF "
               "and the Word file always carry identical content.")
    # A preliminary draft may carry unresolved material conflicts; the FINAL issue
    # waits until each is confirmed or acknowledged (Points for reconciliation).
    finalize = st.checkbox("Issue as the FINAL report", key="rb_finalize")
    open_ = ws.open_conflicts()
    # Fire ILA: the statement of record must be complete and its English text
    # approved against the source (the backend refuses a FINAL issue otherwise)
    stmt_open = (statement.open_blockers(dict(st.session_state.rb_fields), ctx.edited)
                 if ctx.dept == "Fire" and ctx.rtype == "ILA" else [])   # the Fire FSR quotes no statement
    # Fire ILA: the narrative findings (critical / major) and the review of your own text
    review_open = ws.open_review_items() if ctx.dept == "Fire" else []
    # Bajaj General Fire FSR: a FINAL issue waits for the surveyor's part; the AKG stamp prints on every issue
    fsr = ctx.dept == "Fire" and ctx.rtype == "FSR"
    fsr_open = (ws.fsr_final_blockers() if fsr else None) or []
    if fsr:
        st.caption("The AKG stamp prints beside the signatory lines on every issue; a draft stays a draft. "
                   "A FINAL issue needs every red entry, the Value at Risk total, the adequacy row, the Net "
                   "Adjusted Loss and the enclosures complete (write 'Nil' or 'Not applicable' where nothing "
                   "applies). The discharge voucher prints at the end unless you leave it out, always unsigned.")
    if finalize and fsr and ws.fsr_final_blockers() is None:
        st.info("Build a preview (Preview tab) to see what a FINAL issue still needs; the server refuses an "
                "incomplete FINAL report.")
    if finalize and fsr_open:
        st.warning("Not ready for a FINAL issue (as of the last preview) - complete: "
                   + "; ".join(str(b.get("field") or "") for b in fsr_open)
                   + ". Then build the preview again, or generate a draft.")
    blocked = bool(finalize and (open_ or stmt_open or review_open or fsr_open))
    if finalize and open_:
        st.warning("%d material conflict(s) are not yet confirmed or acknowledged. "
                   "Record them under Points for reconciliation, or generate a draft."
                   % len(open_))
    if finalize and review_open:
        crit = sum(1 for i in review_open if i.get("severity") == "critical")
        st.warning("%d narrative finding(s) (%d critical) are not yet reviewed. Record each under "
                   "Release review, correct the text, or generate a draft." % (len(review_open), crit))
    if finalize and (st.session_state.get("rb_narrative") or {}).get("status") in ("missing", "stale"):
        st.warning("The report narrative is not prepared: its sections will print empty. Prepare it at "
                   "the top of the Builder, or write the sections yourself.")
    if finalize and stmt_open:
        st.warning("The statement is not ready for a FINAL report: " + "; ".join(stmt_open)
                   + ". Review it under Narrative → Statement of Eyewitness, or generate a draft "
                     "(the draft labels the statement as requiring source verification).")
    c1, c2 = st.columns(2)
    with c1:
        _format_column(ctx, "pdf", "PDF", _PDF_MIME, primary=True,
                       finalize=finalize, blocked=blocked)
    with c2:
        _format_column(ctx, "docx", "Word (.docx)", _DOCX_MIME, primary=False,
                       finalize=finalize, blocked=blocked)
    _job_watcher()

    with st.expander("Advanced — these spend AI credit or discard edits",
                     expanded=False):
        if ctx.rtype == "FSR":
            st.markdown("**Rewrite the narrative**")
            st.caption("Rewrites Preamble and Occurrence of Loss with AI. "
                       "Everything else stays exactly as extracted from the "
                       "documents. This is the only button here that spends credit.")
            if st.button("Regenerate narrative (AI)", key=f"regen_content_{ctx.sub}"):
                save_overrides()
                # the ONE explicit narrative action (report generation never calls a
                # provider): sections the surveyor edited are kept as written
                with st.spinner("Rewriting the report narrative…"):
                    kept = ws.refresh_narrative(ctx.rtype, ctx.sub, ctx.dept, regenerate=True)
                st.session_state.rb_jobs = {}
                st.session_state["_jobs_finished"] = set()
                st.session_state.rb_preview = None
                _fail = (st.session_state.get("rb_narrative") or {}).get("failure")
                if _fail:
                    from components.status import ai_failure_lines
                    _why = (ai_failure_lines((_fail.get("reasons") or {}).values())
                            if _fail.get("causes_recorded") else [])
                    st.error("The narrative was NOT regenerated%s. Nothing changed."
                             % (": " + "; ".join(_why) if _why else ": the AI step did not complete"))
                else:
                    st.success("Narrative regenerated. Generate the files again to "
                               "pick it up." + (" Your edited sections were kept: "
                                                + ", ".join(kept) if kept else ""))
                time.sleep(1)
                st.rerun()
            st.divider()

        st.markdown("**Read the documents again**")
        st.caption("Re-derives every extracted value on this screen from ALL the case documents: new or "
                   "replaced documents are read, the others' stored facts are reused (no OCR, no "
                   "embedding). Manual edits saved as overrides are kept; unsaved ones are not.")
        from views.report import reextract_confirm
        if reextract_confirm(ctx.dept, ctx.rtype, ctx.sub, "re_extract_all"):
            st.session_state.rb_fields = {}
            st.session_state.rb_jobs = {}
            st.session_state["_jobs_finished"] = set()
            st.session_state.rb_preview = None
            st.session_state.rb_prefetch_status = "running"
            st.success("Re-extraction started.")
            time.sleep(1)
            st.rerun()
