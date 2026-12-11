"""frontend/views/documents.py — the document workspace.

One screen that answers "what belongs to this case, and is it ready". Adding
documents is the primary action; the rest is a readable list with a details
panel. No pipeline vocabulary and no controls the user cannot act on.
"""
from __future__ import annotations

import streamlit as st

from components import document_analysis, documents as docs, drawer
from components.case_header import case_data_panel, header
from services import workspace as ws
from styles.assets import welcome_bg_uri
from styles.theme import room_backdrop


def render() -> None:
    room_backdrop(welcome_bg_uri())
    header("documents")
    ws.ensure_files()

    n = len(st.session_state.files or [])
    main, side = drawer.split()
    with main:
        head, act = st.columns([6, 2])
        head.markdown(
            f'<div class="page-title">Documents</div>'
            f'<div class="page-sub">{n} document(s) in this case</div>',
            unsafe_allow_html=True)
        with act:
            with st.popover("Add documents", use_container_width=True):
                docs.uploader()
        st.markdown('<div style="height:8px"></div>', unsafe_allow_html=True)

        docs.document_rows()

        if n:
            st.markdown('<p class="eyebrow">Question scope</p>',
                        unsafe_allow_html=True)
            docs.scope_control()

        document_analysis.render()
        case_data_panel()
    drawer.render(side)
