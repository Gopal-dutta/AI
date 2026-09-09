"""app.py — AKG AI ClaimBrain frontend entry point.

Thin by design: page config, the session-state contract, one stylesheet, the
sidebar, and the router. Everything else lives in a module:

    services/    HTTP to the backend — the only place that talks to it
    state/       session-state contract
    styles/      the single stylesheet and the design tokens
    components/  sidebar, case header, case search, chat history, documents,
                 status vocabulary, contextual drawer
    views/       home, chat, documents, report workspace

The frontend is VIEW + INTERACTION + STATE PRESENTATION. It does not extract,
classify, judge relevance, generate report data, or hold a second copy of the
truth: every value comes from the backend's one report object and every edit
goes back through the same manual_fields contract.

Navigation follows the work, not the architecture:
    case → documents → chat → report
"""
from __future__ import annotations

import os
import sys

import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

st.set_page_config(page_title="AKG Claim Brain", page_icon="◆",
                   layout="wide", initial_sidebar_state="expanded")

from components import case_search, sidebar   # noqa: E402
from state.session import init_state     # noqa: E402
from styles.theme import inject          # noqa: E402
from views import chat, documents, home  # noqa: E402
from views import report                 # noqa: E402

init_state()
inject()
sidebar.render()

PAGES = {"home": home.render, "chat": chat.render,
         "documents": documents.render, "report": report.render}

# A tool needs a case. Opening one from here is the only thing offered — a case
# exists in the AKG system or it does not, so there is no "create case".
_PICKER = {
    "chat":      ("Chat", "Choose the case you want to ask about."),
    "report":    ("Report Builder", "Choose the case you want to report on."),
    "documents": ("Documents", "Choose a case to see its documents."),
}
_page = st.session_state.page
if _page in _PICKER and not case_search.has_case():
    # The picker stands in for the tool the user asked for, so it is that
    # tool's room — otherwise Chat and Report Builder flash a white page on
    # the way in.
    from styles.assets import welcome_bg_uri   # noqa: E402
    from styles.theme import room_backdrop     # noqa: E402
    room_backdrop(welcome_bg_uri())
    case_search.picker(_page, *_PICKER[_page])
else:
    PAGES.get(_page, home.render)()
