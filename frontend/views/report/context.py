"""frontend/views/report/context.py — the report workspace's shared render state.

One object passed to every report component instead of a page-wide closure.
`fields` is the value map being rendered; `edited` collects what the widgets
returned this run. Nothing here contacts the backend.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Tuple

import streamlit as st


@dataclass
class RB:
    dept: str
    rtype: str
    sub: str
    sections: Dict[str, List[Tuple[str, str]]]
    fields: Dict[str, str] = field(default_factory=dict)
    edited: Dict[str, str] = field(default_factory=dict)
    # keys already rendered in the Common Information card — not repeated below
    common_rendered: set = field(default_factory=set)

    # ── per-section widget bookkeeping ──────────────────────────────────────
    def deleted(self, sec: str) -> set:
        k = f"_deleted_fields_{sec}"
        if k not in st.session_state:
            st.session_state[k] = set()
        return st.session_state[k]

    def inserted(self, sec: str) -> dict:
        k = f"_inserted_fields_{sec}"
        if k not in st.session_state:
            st.session_state[k] = {}
        return st.session_state[k]

    def gen(self, sec: str) -> int:
        """Render generation. Bumped on any delete/insert so every widget key in
        the section changes — without it Streamlit's widget cache bleeds the
        value of a removed row into the row that takes its place."""
        k = f"_render_gen_{sec}"
        if k not in st.session_state:
            st.session_state[k] = 0
        return st.session_state[k]

    def bump_gen(self, sec: str) -> None:
        st.session_state[f"_render_gen_{sec}"] = self.gen(sec) + 1

    def renaming(self, sec: str):
        k = f"_renaming_field_{sec}"
        if k not in st.session_state:
            st.session_state[k] = None
        return st.session_state[k]

    def set_renaming(self, sec: str, key) -> None:
        st.session_state[f"_renaming_field_{sec}"] = key
