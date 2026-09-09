"""frontend/components/chat_history.py — conversation navigation.

What the backend actually stores (verified in backend/db/chat_db.py) is ONE
message stream per case: `messages(session, role, content, model, ts)`. There
is no conversation/thread table and no rename column, so this module does not
pretend otherwise:

  * the sidebar lists CASES, grouped by the timestamp of their last message —
    Today / Yesterday / Previous 7 days / Older — which is real data;
  * "New chat" clears this case's saved conversation via the existing
    DELETE /history/{session_id}, behind a confirmation, because that is what
    starting over means when a case has exactly one conversation;
  * renaming a conversation is not offered, because nothing would store it.

Known limitation, stated in the UI rather than faked: multiple named threads
per case would need a backend table that does not exist.
"""
from __future__ import annotations

import re
import time

import streamlit as st

from components.status import esc
from services.api import last_activity
from services import workspace as ws

_DAY = 86400
# A case with no saved message is still a real case: it is listed under "Older"
# rather than under an empty-looking placeholder heading.
_BUCKETS = ("Today", "Yesterday", "Previous 7 days", "Older")


def _bucket(ts) -> str:
    if not ts:
        return "Older"
    age = time.time() - float(ts)
    if age < _DAY and time.localtime(ts).tm_yday == time.localtime().tm_yday:
        return "Today"
    if age < 2 * _DAY:
        return "Yesterday"
    if age < 7 * _DAY:
        return "Previous 7 days"
    return "Older"


def group_cases(names, activity: dict) -> dict:
    """{bucket: [(name, ts), ...]} — newest first inside each bucket."""
    out = {b: [] for b in _BUCKETS}
    for n in names:
        out[_bucket(activity.get(n))].append((n, activity.get(n) or 0))
    for b in out:
        out[b].sort(key=lambda x: x[1], reverse=True)
    return {b: v for b, v in out.items() if v}


def display_name(session_id: str) -> str:
    """A case id reads better with its own separators: AKG_DL_25-26_00155."""
    return str(session_id).replace("_", "/") if session_id.upper().startswith("AKG") \
        else str(session_id).replace("_", " ")


def _norm(s) -> str:
    """Comparison form for a case reference: letters and digits only.

    So "AKG/DL/26-27/03666", "akg dl 26 27 03666" and the bare tail "3666" all
    match the same stored id. Purely local — it filters the list already loaded,
    and issues no request.
    """
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def match(names, query: str) -> list:
    """Case ids matching a partial, case-insensitive query."""
    q = _norm(query)
    return [n for n in names if q in _norm(n)] if q else list(names)


def sidebar_list(names, on_open, query: str = "") -> None:
    """Case list grouped by last activity. `on_open(name)` does the switching."""
    names = match(list(names), query)
    if not names:
        st.markdown('<p class="side-empty">No case matches that reference.</p>',
                    unsafe_allow_html=True)
        return
    activity = last_activity(tuple(sorted(names)))
    current = st.session_state.session_id
    for bucket, rows in group_cases(names, activity).items():
        st.markdown(f'<p class="side-day">{esc(bucket)}</p>',
                    unsafe_allow_html=True)
        for name, _ts in rows:
            label = display_name(name)
            if st.button(label, key=f"side_case_{name}",
                         use_container_width=True, help=label,
                         type="primary" if name == current else "secondary"):
                on_open(name)


def conversation_title(messages: list) -> str:
    """The first thing the user asked, which is what the conversation is about."""
    for m in messages:
        if m.get("role") == "user" and m.get("content"):
            t = " ".join(str(m["content"]).split())
            return t[:58] + ("…" if len(t) > 58 else "")
    return "New conversation"


def new_chat_control(key: str = "newchat") -> None:
    """Start over on this case. Two-step, because it deletes saved messages."""
    if not st.session_state.messages:
        return
    if not st.session_state.confirm_clear_chat:
        if st.button("New chat", key=f"{key}_ask", type="secondary",
                     help="Clears this case's saved conversation and starts a "
                          "fresh one. A case stores one conversation."):
            st.session_state.confirm_clear_chat = True
            st.rerun()
        return
    c1, c2 = st.columns(2)
    if c1.button("Clear conversation", key=f"{key}_yes", type="primary"):
        ws.clear_history()
        st.session_state.confirm_clear_chat = False
        st.rerun()
    if c2.button("Keep", key=f"{key}_no"):
        st.session_state.confirm_clear_chat = False
        st.rerun()
