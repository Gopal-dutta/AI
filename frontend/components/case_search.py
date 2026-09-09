"""frontend/components/case_search.py — find a case and open it.

Replaces the old "Workspace" dropdown + "Enter Case ID or Job Number" +
"Fetch Case Data" trio, which asked the user to understand the application's
storage model before they could start work. One search box now covers both:

  * cases already on this machine  (GET /workspaces)
  * the AKG case directory        (GET /case/list, cached 10 min)

Opening a directory case still goes through the same POST /case/lookup it
always did — the backend contract is untouched.
"""
from __future__ import annotations

import re

import streamlit as st

from services.api import get_cases, get_workspaces
from services import workspace as ws
from state.session import clear_case_state, touch_recent

_MAX_RESULTS = 12


# ── Opening ──────────────────────────────────────────────────────────────────
def open_case(session_id: str, goto: str = "chat") -> None:
    """Switch to a case already present on this machine."""
    if session_id != st.session_state.session_id:
        st.session_state.session_id = session_id
        clear_case_state()
    check = ws.case_fields(session_id)
    if check.get("ok"):
        st.session_state.api_fields = check.get("fields", {})
        st.session_state.api_job_no = check.get("job_number", "")
        st.session_state.api_case_id = check.get("case_id")
        st.session_state.api_fields_loaded = True
    else:
        st.session_state.api_fields = {}
        st.session_state.api_job_no = ""
        st.session_state.api_case_id = None
        st.session_state.api_fields_loaded = False
    ws.refresh_files()
    ws.load_history()
    touch_recent(session_id)
    st.session_state.page = goto
    st.rerun()


def link_and_open(query: str) -> None:
    """Resolve a job number / case id against the AKG website and open it."""
    with st.spinner("Opening case…"):
        resp = ws.link_case(query, st.session_state.session_id)
    if not resp.get("ok"):
        st.error(resp.get("detail", resp.get("error", "Could not open that case.")))
        return
    target = resp.get("workspace_name") or resp.get("workspace", "")
    if target and target != st.session_state.session_id:
        st.session_state.session_id = target
        clear_case_state()
    api_f = resp.get("fields", {}) or {}
    st.session_state.api_fields = api_f
    st.session_state.api_job_no = resp.get("job_no", resp.get("job_number", ""))
    st.session_state.api_case_id = resp.get("case_id")
    st.session_state.api_fields_loaded = True
    st.session_state.rb_header.update({
        "ref_no":           api_f.get("ref_no", ""),
        "policy_no":        api_f.get("policy_no", ""),
        "insurer_claim_no": api_f.get("insurer_claim_no", ""),
        "insured_claim_no": api_f.get("insured_claim_no", "Awaited"),
        "insurer":          api_f.get("insurer", ""),
    })
    ws.refresh_files()
    ws.load_history()
    touch_recent(st.session_state.session_id)
    st.session_state.page = "chat"
    st.rerun()


# ── Matching ─────────────────────────────────────────────────────────────────
def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def local_cases() -> list:
    """The cases on this machine, plus the one that is open.

    The sidebar and the search screen must build this list the same way: both
    feed it to the cached last_activity() lookup, and two different tuples
    would mean two identical batches of requests.
    """
    names = list(get_workspaces())
    sid = st.session_state.session_id
    # The default placeholder workspace is not a case: it must never appear in
    # the sidebar as if it were one. Only a real, opened case is listed.
    if sid and sid != "my_workspace" and sid not in names:
        names.insert(0, sid)
    return [n for n in names if n != "my_workspace"]


def match_local(query: str) -> list:
    names = local_cases()
    if not query:
        return names
    q = _norm(query)
    return [n for n in names if q in _norm(n)]


def match_directory(query: str) -> list:
    """Search the AKG case directory by job number, insured, insurer, policy or
    case id. Returns [] when the query is too short to be meaningful."""
    q = (query or "").strip()
    if len(q) < 2:
        return []
    cases = get_cases()
    if not cases:
        return []
    nq = _norm(q)
    hits = []
    for c in cases:
        blob = _norm("".join(str(c.get(k, "")) for k in
                             ("jobNumber", "insuredName", "insurerName",
                              "policyNo", "caseId")))
        if nq and nq in blob:
            hits.append(c)
            if len(hits) >= 60:
                break
    return hits


def has_case() -> bool:
    """Is a real case open? The default placeholder workspace is not one."""
    return st.session_state.session_id != "my_workspace"


# ── Rendering ────────────────────────────────────────────────────────────────
def picker(goto: str, title: str, note: str) -> None:
    """Choose an existing case before a tool can open.

    Deliberately offers no "create case": a case exists in the AKG system or it
    does not, and the sidebar's case-number box is the one way in.
    """
    st.markdown(f'<div class="page-title">{title}</div>'
                f'<div class="page-sub">{note}</div>', unsafe_allow_html=True)
    st.markdown('<div style="height:10px"></div>', unsafe_allow_html=True)
    names = local_cases()
    if not names:
        st.markdown('<div class="empty"><div class="t">No cases yet</div>'
                    '<div class="d">Enter a case number in the sidebar — for '
                    'example AKG/DL/26-27/03666 — to open one.</div></div>',
                    unsafe_allow_html=True)
        return
    st.markdown('<p class="eyebrow">Open a case</p>', unsafe_allow_html=True)
    for i, name in enumerate(names[:_MAX_RESULTS]):
        if st.button(_display(name), key=f"pick_{goto}_{i}_{name}",
                     use_container_width=True):
            open_case(name, goto=goto)
    if len(names) > _MAX_RESULTS:
        st.caption(f"{len(names) - _MAX_RESULTS} more in the sidebar.")


def _display(name: str) -> str:
    from components.chat_history import display_name
    return display_name(name)


def directory_results(query: str, limit: int = 6) -> None:
    """AKG-directory matches for a sidebar query, when nothing local matches.

    The full case history lives in the sidebar and nowhere else; this is the
    escape hatch for a case that has never been opened on this machine. Same
    GET /case/list the search screen always used, same POST /case/lookup to
    open one.
    """
    hits = match_directory(query)
    if not hits:
        return
    st.markdown('<p class="side-label">AKG directory</p>', unsafe_allow_html=True)
    for i, case in enumerate(hits[:limit]):
        job = str(case.get("jobNumber", "") or f"Case {case.get('caseId', '')}")
        insured = str(case.get("insuredName", "") or "")[:34]
        if st.button(job, key=f"side_dir_{i}_{case.get('caseId')}",
                     use_container_width=True,
                     help=insured or "Open from the AKG case directory"):
            link_and_open(str(case.get("caseId") or job))
    if len(hits) > limit:
        st.markdown(f'<p class="side-empty">{len(hits) - limit} more match — '
                    f'refine the search.</p>', unsafe_allow_html=True)
