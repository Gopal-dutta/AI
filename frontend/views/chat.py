"""frontend/views/chat.py — the conversation, and the case's documents.

Retrieval, prompting and answering all live in the backend; this view sends a
question to POST /query and renders what comes back. The sources it shows are
the ones the backend says produced the answer — it never re-searches.

Documents live here too. There is no separate Documents destination any more:
the composer carries a "+" that opens the operating system's own file picker,
the chosen files are listed above the input, and one button starts the same
POST /upload ingestion that has always run. Progress is shown in place, so the
user never has to leave the conversation to watch it.
"""
from __future__ import annotations

import streamlit as st

from components import chat_history, documents as docs, drawer
from components.case_header import case_data_panel, header
from components.status import completion_summary, esc, pill
from services import workspace as ws
from state.session import open_drawer
from styles.assets import welcome_bg_uri
from styles.theme import room_backdrop

try:
    from utils.chat_actions import render_message_actions
except ImportError:            # optional export helpers
    def render_message_actions(*a, **kw):
        pass

SUGGESTIONS = [
    "What is the policy number and period?",
    "Which clauses apply to this loss?",
    "What is the sum insured?",
    "Summarise the incident and the cause of loss.",
]
FOLLOW_UPS = [
    "List every date and amount in the documents",
    "Who are the parties involved?",
    "Summarise all documents",
]


def _source_rows(sources: list) -> list:
    rows = []
    for s in sources:
        where = str(s.get("file", ""))
        page = str(s.get("page") or "")
        if page:
            where += f" — page {page}"
        score = s.get("score")
        rows.append((where, f"relevance {score}" if score is not None else "cited"))
    return rows


def _sources(sources: list, idx: int) -> None:
    if not sources:
        return
    external = any(str(x.get("origin") or "") == "external" for x in sources)
    title = ("Reference sources — NOT this case's documents"
             if external else f"Sources ({len(sources)})")
    with st.expander(title, expanded=False):
        st.caption("General reference, outside this case. Verify before relying "
                   "on it for the claim."
                   if external else
                   "The passages this answer was written from.")
        for s in sources:
            page = str(s.get("page") or "")
            score = s.get("score")
            meta = (f" · page {page}" if page else "")
            meta += (f" · relevance {score}" if score is not None else "")
            st.markdown(f'<div class="src-line"><b>{esc(s.get("file", ""))}</b>'
                        f'{esc(meta)}</div>', unsafe_allow_html=True)
        if st.button("Show in panel", key=f"src_open_{idx}", type="tertiary"):
            open_drawer("Sources for this answer", rows=_source_rows(sources),
                        body="Provenance reported by the backend for the "
                             "passages that produced this answer.",
                        kind="Evidence")
            st.rerun()


def _ask_and_store(question: str) -> None:
    with st.spinner("Reading the documents…"):
        result = ws.ask(question)
    answer = result.get("answer", result.get("error", "Error occurred"))
    st.session_state.messages.extend([
        {"role": "user", "content": question},
        {"role": "assistant", "content": answer, "sources": result.get("sources", [])},
    ])


def _documents_bar() -> None:
    """Document count and status, at the top of the conversation.

    Counts come from GET /workspace/{sid}/files — the same list the report
    workspace reads. Nothing here is derived or guessed.
    """
    n, indexed = docs.index_counts()
    staged = len(st.session_state.staged_files or [])
    failed = str((st.session_state.index_progress or {}).get("phase") or "") == "failed"
    bits = [pill(docs.count_line(), "info" if n else "idle")]
    if n and indexed == n:
        bits.append(pill(f"{indexed} indexed", "ok", dot=True))
    elif n and failed:
        bits.append(pill(f"{n - indexed} not indexed", "err", dot=True))
    elif n:
        bits.append(pill(f"{indexed} of {n} indexed", "warn", dot=True))
    if staged:
        bits.append(pill(f"{staged} selected, not indexed", "warn", dot=True))

    left, right = st.columns([6.2, 2.4])
    left.markdown(f'<div style="padding:2px 0 6px">{"".join(bits)}</div>',
                  unsafe_allow_html=True)
    with right:
        c1, c2 = st.columns(2)
        with c1:
            if n:
                with st.popover("Documents", use_container_width=True,
                                help="The documents in this case, and which of "
                                     "them answers are drawn from"):
                    docs.document_rows(with_details=False)
                    st.markdown('<p class="eyebrow">Question scope</p>',
                                unsafe_allow_html=True)
                    docs.scope_control()
        with c2:
            chat_history.new_chat_control()


def _empty_state() -> None:
    st.markdown(
        '<div class="hero"><h1>What would you like to know?</h1>'
        '<p>Ask about policy coverage, clauses, loss details, dates, amounts '
        'or anything in the uploaded documents.</p></div>',
        unsafe_allow_html=True)
    if not st.session_state.files:
        st.markdown('<div class="empty"><div class="t">This case has no documents yet</div>'
                    '<div class="d">Choose the policy and the survey documents with '
                    'the + button below, then press Enter to index them. Answers '
                    'are written only from what the case contains.</div></div>',
                    unsafe_allow_html=True)
        return
    cols = st.columns(2)
    for i, q in enumerate(SUGGESTIONS):
        if cols[i % 2].button(q, key=f"sugg_{i}", use_container_width=True):
            _ask_and_store(q)
            st.rerun()


def _composer() -> None:
    """The message box — one control, two jobs, decided by what is staged.

    `accept_file` is Streamlit's own attachment control, so the "+" opens the
    native picker and no second upload widget is needed. Picking a file stages
    it and sends nothing; the send action is what confirms it, so nothing is
    indexed merely by being chosen and no empty question is ever posted.

        documents staged  ->  send indexes them (POST /upload, unchanged)
        nothing staged    ->  send asks the question (POST /query, unchanged)
    """
    submitted = st.chat_input(
        "Ask anything about this case…",
        accept_file="multiple", file_type=docs.UPLOAD_TYPES)
    if not submitted:
        return
    text = getattr(submitted, "text", None)
    files = getattr(submitted, "files", None)
    if text is None and isinstance(submitted, str):      # older signature
        text, files = submitted, None
    if files:
        docs.stage(files)
    question = str(text or "").strip()

    if st.session_state.staged_files:
        if st.session_state.indexing:
            st.session_state.stage_note = (
                "Indexing is already running. These documents were kept — send "
                "them again once it finishes.")
        else:
            if question:
                st.session_state.stage_note = (
                    "Indexing started, so your question was not sent yet. Ask "
                    f"it again when the documents are ready: “{question}”")
            docs.start_indexing()
    elif question:
        _ask_and_store(question)
    st.rerun()


def render() -> None:
    room_backdrop(welcome_bg_uri())
    header("chat")
    ws.ensure_files()
    ws.ensure_history()

    main, side = drawer.split()
    with main:
        msgs = st.session_state.messages
        if msgs:
            st.markdown(
                f'<div class="page-title" style="font-size:19px">'
                f'{esc(chat_history.conversation_title(msgs))}</div>'
                f'<div class="page-sub">{esc(docs.scope_summary())}</div>',
                unsafe_allow_html=True)
        _documents_bar()

        if st.session_state.upload_error:
            st.error(f"Upload failed: {st.session_state.upload_error}")
        # Shown for exactly one rerun: what the last send actually did, when it
        # was not what the typed text alone would suggest.
        if st.session_state.stage_note:
            st.info(st.session_state.stage_note)
            st.session_state.stage_note = ""
        completion_summary()

        if not msgs:
            _empty_state()

        for i, msg in enumerate(msgs[-40:]):
            role = msg.get("role", "user")
            with st.chat_message(role):
                st.markdown(msg.get("content", ""))
                render_message_actions(msg.get("content", ""), i, role)
                if role == "assistant":
                    _sources(msg.get("sources") or [], i)

        if msgs and st.session_state.files:
            st.markdown('<p class="eyebrow">Try next</p>', unsafe_allow_html=True)
            fcols = st.columns(len(FOLLOW_UPS))
            for col, q in zip(fcols, FOLLOW_UPS):
                if col.button(q, use_container_width=True, key=f"follow_{q[:18]}"):
                    _ask_and_store(q)
                    st.rerun()

        case_data_panel()

    drawer.render(side)

    # Staged documents sit directly above the composer, in Streamlit's bottom
    # container, so they stay in view with the input rather than scrolling away
    # at the end of the conversation.
    try:
        with st._bottom:
            with st.container(key="stage_panel"):
                docs.staging_panel()
    except Exception:
        docs.staging_panel()

    _composer()
