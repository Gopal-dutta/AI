"""frontend/components/drawer.py — the contextual side panel.

Not a permanent third column: it exists only while the user has asked to see
the detail behind something — a document, a source passage, a held-back Sum
Insured row, a policy candidate. When nothing is selected the workspace gets
the full width.

It renders EXISTING data that is already in session state. It never calls the
backend, never re-searches and never re-extracts.
"""
from __future__ import annotations

import streamlit as st

from components.status import esc
from state.session import close_drawer


def is_open() -> bool:
    return bool(st.session_state.get("drawer"))


def split(ratio=(2.7, 1.0)):
    """(main, side) — `side` is None when the panel is closed.

    Usage:
        main, side = drawer.split()
        with main: ...
        drawer.render(side)
    """
    if not is_open():
        return st.container(), None
    main, side = st.columns(list(ratio), gap="large")
    return main, side


def render(side) -> None:
    if side is None or not is_open():
        return
    d = st.session_state.drawer or {}
    with side:
        head, btn = st.columns([4, 1])
        head.markdown(f'<p class="eyebrow">{esc(d.get("kind", "detail"))}</p>'
                      f'<div style="font-size:15px;font-weight:620;line-height:1.35;'
                      f'overflow-wrap:anywhere">{esc(d.get("title", ""))}</div>',
                      unsafe_allow_html=True)
        if btn.button("Close", key="drawer_close", type="tertiary"):
            close_drawer()
            st.rerun()
        st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
        for label, value in d.get("rows", []):
            st.markdown(
                f'<div class="field-label">{esc(label)}</div>'
                f'<div style="font-size:13px;padding:1px 0 9px;white-space:pre-wrap;'
                f'overflow-wrap:anywhere">{esc(value) or "—"}</div>',
                unsafe_allow_html=True)
        if d.get("body"):
            st.markdown(f'<div class="evidence">{esc(d["body"])}</div>',
                        unsafe_allow_html=True)
