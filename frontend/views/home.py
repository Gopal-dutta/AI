"""frontend/views/home.py — the welcome screen.

Shown when no case is open, and wherever the brand is clicked. It is an
arrival, not a workspace: a greeting and one sentence about what happens here.
Case history is not repeated on it — the sidebar is the single place cases are
listed, so there is exactly one list to scan and one place to look for it.

The artwork is the ground of the WHOLE main area, not a card sitting on the
canvas: styles.theme.main_backdrop() paints it and this view only places the
type on top. The AKG mark is centred above the name, using the same logo loader the
sidebar uses — one asset, two placements, no copy. If either image is missing
the screen still renders, without it.
"""
from __future__ import annotations

import streamlit as st

from styles.assets import logo_uri, welcome_bg_uri
from styles.theme import main_backdrop


def _greeting_name() -> str:
    """Who to greet.

    Prefers a name the installation already knows over an invented one; falls
    back to a neutral greeting rather than a fabricated identity.
    """
    return str(st.session_state.get("user_name") or "").strip()


def render() -> None:
    main_backdrop(welcome_bg_uri())
    who = _greeting_name()
    logo = logo_uri()
    mark = (f'<img class="wlogo" src="{logo}" alt="AKG"/>' if logo else "")

    st.markdown(
        f'<div class="welcome"><div class="inner">'
        f'{mark}'
        f'<div class="kicker">AKG Claim Brain</div>'
        f'<h1>Welcome, {who or "User"}</h1>'
        f'<p>Your workspace for insurance claim documents — read a case, ask '
        f'questions of its policy and survey papers, and build the ILA or '
        f'Final Survey Report from what the documents actually say.</p>'
        f'<div class="hint">Open a case with its reference — '
        f'<code>AKG/DL/26-27/03666</code> — in the sidebar</div>'
        f'</div></div>', unsafe_allow_html=True)
