"""frontend/components/sidebar.py — identity, case entry, case history, tools.

The sidebar carries only what is true all the time, in the order the work
happens:

    AKG CLAIM BRAIN
    [ Enter full case number… ]     open a case by its reference
    CASES                           the ONE place case history lives
      [ Search cases… ]             local, partial, case-insensitive
      AKG/DL/26-27/03666 …          grouped by last activity
    TOOLS                           Chat · Report Builder

Everything else lives where it is used: documents and indexing are inside
Chat, and report setup is inside Report Builder. Every control still calls the
same endpoint it always did — this module adds no data path of its own.
"""
from __future__ import annotations

import streamlit as st

from components import case_search, chat_history
from styles.assets import logo_uri

# Two tools, not three: documents are handled inside Chat now.
_NAV = [("chat", "Chat"), ("report", "Report Builder")]

_CASENO_KEY = "side_caseno"
_QUERY_KEY = "nav_query"


def _brand() -> None:
    """The application header, and the way back to the welcome screen.

    The mark and the name are drawn once, as markup; a transparent button is
    then laid over them by the stylesheet, so clicking the brand is ordinary
    navigation. It opens no case, creates nothing and clears nothing — it only
    changes which page is shown, exactly like the Tools buttons.
    """
    logo = logo_uri()
    mark = (f'<img class="logo" src="{logo}" alt="AKG"/>' if logo
            else '<div class="mark">AKG</div>')
    st.markdown(
        f'<div class="brand">{mark}<div>'
        f'<div class="name">AKG Claim Brain</div>'
        f'<div class="sub">Claim intelligence</div></div></div>',
        unsafe_allow_html=True)
    with st.container(key="brand_click"):
        if st.button("Home", key="nav_brand_home", use_container_width=True):
            st.session_state.page = "home"
            st.rerun()


def _open_by_reference(entered: str) -> None:
    """Open a case from a typed reference.

    A case already on this machine is opened directly; anything else goes
    through the same POST /case/lookup the search screen has always used, so
    the AKG website fetch is unchanged. Both paths end in the same chatroom.
    """
    local = case_search.local_cases()
    exact = chat_history.match(local, entered)
    for name in exact:
        if chat_history._norm(name) == chat_history._norm(entered):
            case_search.open_case(name)      # reruns
            return
    if len(exact) == 1:
        case_search.open_case(exact[0])      # reruns
        return
    case_search.link_and_open(entered)       # reruns on success


def _case_entry() -> None:
    """The case-number box. Enter submits — there is no separate button, and
    no 'create case': a case exists in the AKG system or it does not."""
    with st.container(key="side_caseno"):
        entered = st.text_input(
            "Case number", key=f"{_CASENO_KEY}_input",
            label_visibility="collapsed",
            placeholder="Enter full case number…",
            help="For example AKG/DL/26-27/03666 — press Enter to open it.")
    value = (entered or "").strip()
    # Fire once per distinct entry: the box keeps its text across the rerun,
    # and re-submitting it on every rerun would re-hit the website API.
    if value and value != st.session_state.get("_caseno_last"):
        st.session_state["_caseno_last"] = value
        _open_by_reference(value)


def _cases() -> None:
    st.markdown('<p class="side-label">Cases</p>', unsafe_allow_html=True)
    with st.container(key="side_search"):
        query = st.text_input("Search cases", key=_QUERY_KEY,
                              label_visibility="collapsed",
                              placeholder="Search cases…")
    local = case_search.local_cases()
    with st.container(key="side_cases"):
        if local:
            chat_history.sidebar_list(local, case_search.open_case, query)
        else:
            st.markdown('<p class="side-empty">No cases opened yet. Enter a '
                        'case number above to begin.</p>',
                        unsafe_allow_html=True)
        # Only when the local list cannot answer: the directory is the escape
        # hatch for a case that has never been opened on this machine.
        if query.strip() and not chat_history.match(local, query):
            case_search.directory_results(query)


def _tools() -> None:
    st.markdown('<p class="side-label">Tools</p>', unsafe_allow_html=True)
    page = st.session_state.page
    with st.container(key="side_tools"):
        for key, label in _NAV:
            if st.button(label, key=f"nav_{key}", use_container_width=True,
                         type="primary" if page == key else "secondary"):
                st.session_state.page = key
                st.rerun()


def render() -> None:
    with st.sidebar:
        _brand()
        _case_entry()
        _cases()
        _tools()
