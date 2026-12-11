"""frontend/components/documents.py — the document list, uploader and scope.

Shared by the Documents workspace and the Chat page, so the two can never show
a different set of documents or a different question scope. Each control is
rendered by exactly one page per run, so they can safely share widget keys.

The vocabulary is the user's, not the pipeline's: a document is Processing,
Indexed or Needs attention. Whether that involved OCR, chunking, embeddings or
a vector store is the backend's business.
"""
from __future__ import annotations

import streamlit as st

from components.status import esc, pill
from services import workspace as ws
from state.session import DOC_CODE, DOC_LABEL, open_drawer

UPLOAD_TYPES = ["pdf", "docx", "xlsx", "csv", "txt", "png", "jpg", "jpeg", "tif", "tiff"]


def doc_names() -> list:
    return [f["name"] for f in (st.session_state.files or [])]


# ── Staging (Chat) ───────────────────────────────────────────────────────────
class Staged:
    """A document chosen in Chat but not yet sent.

    The bytes are copied out of the uploader immediately: a Streamlit
    UploadedFile is tied to the widget that produced it, and the composer's
    value changes the moment the next message is typed. Holding the bytes keeps
    the selection alive until the user presses Index. The attribute names match
    what services.workspace.upload_files() already expects — the upload path is
    unchanged.
    """

    __slots__ = ("name", "type", "size", "_data")

    def __init__(self, name: str, mime: str, data: bytes):
        self.name = name
        self.type = mime or "application/octet-stream"
        self._data = data
        self.size = len(data)

    def getvalue(self) -> bytes:
        return self._data


def _sig(f) -> tuple:
    return (str(getattr(f, "name", "")), int(getattr(f, "size", 0) or 0))


def stage(files) -> int:
    """Add the composer's picked files to the staging list. Returns how many
    were new — the same file picked twice is not queued twice."""
    if not files:
        return 0
    have = {_sig(f) for f in st.session_state.staged_files}
    added = 0
    for f in files:
        try:
            item = Staged(f.name, getattr(f, "type", ""), f.getvalue())
        except Exception:
            continue
        if _sig(item) in have:
            continue
        st.session_state.staged_files.append(item)
        have.add(_sig(item))
        added += 1
    return added


def _kb(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(1, n // 1024)} KB"


def start_indexing() -> bool:
    """Send the staged documents. Returns True when the upload was accepted.

    The same POST /upload the Index button always called — the button is gone,
    the call is not. Guarded against a second submission while ingestion is
    running, so pressing Enter twice cannot queue the same documents twice.
    """
    staged = st.session_state.staged_files or []
    if not staged or st.session_state.indexing:
        return False
    with st.spinner("Uploading…"):
        ok, err = ws.upload_files(staged)
    if not ok:
        st.session_state.upload_error = err or "Upload failed."
        return False
    st.session_state.staged_files = []
    st.session_state.upload_error = ""
    st.session_state.index_summary = None
    st.session_state.indexing = True
    st.session_state.pop("_index_started_at", None)
    st.session_state["_index_poll_at"] = 0.0
    ws.load_history()
    return True


def staging_panel() -> None:
    """The staged documents, shown ONLY when documents have actually been
    chosen. Nothing renders in the idle state.

    There is no Index button: the send action of the composer below is what
    starts indexing, so the panel is a list of what will be sent and a way to
    take something back out of it.
    """
    staged = st.session_state.staged_files or []
    if not staged:
        return
    st.markdown(f'<p class="stage-head">Selected documents · {len(staged)} · '
                f'not indexed yet</p>', unsafe_allow_html=True)
    # The chips scroll inside their own box, so however many are chosen the
    # Index action below stays on screen instead of being pushed off it.
    with st.container(key="stage_list"):
        for i, f in enumerate(staged):
            c1, c2 = st.columns([9, 1])
            c1.markdown(
                f'<div class="doc-chip"><div class="n">{i + 1}</div>'
                f'<div class="f">{esc(f.name)}</div>'
                f'<div class="s">{esc(_kb(int(getattr(f, "size", 0) or 0)))}</div></div>',
                unsafe_allow_html=True)
            if c2.button("Remove", key=f"stage_rm_{i}", type="tertiary",
                         help=f"Remove {f.name}"):
                st.session_state.staged_files.pop(i)
                st.rerun()

    a1, a2 = st.columns([3.4, 1])
    a1.caption("Indexing is already running — wait for it to finish, then send "
               "these." if st.session_state.indexing else
               "Press Enter, or the send button, to index these documents.")
    if a2.button("Clear", key="stage_clear", use_container_width=True):
        st.session_state.staged_files = []
        st.rerun()


def count_line() -> str:
    """The document line for the top of Chat. Real counts only."""
    n = len(st.session_state.files or [])
    return f"Documents: {n}" + ("" if n else " · No documents yet")


# ── Status ───────────────────────────────────────────────────────────────────
def doc_state(f: dict) -> tuple:
    """(label, tone) for one document — the four states a user can be in.

    "Indexed" is claimed only when the backend's own file list says so. The
    other three are read from the ingestion status the backend reports; none of
    them is inferred from the passage of time.
    """
    if f.get("indexed"):
        return "Indexed", "ok"
    if f.get("status") == "failed":
        return "Failed", "err"           # this document's own ingestion record
    phase = str((st.session_state.index_progress or {}).get("phase") or "")
    if phase == "failed":
        return "Failed", "err"
    if st.session_state.indexing:
        return "Indexing", "warn"
    return "Not indexed", "warn"


def index_counts() -> tuple:
    """(total, indexed) for the open case, straight from the file list."""
    files = st.session_state.files or []
    return len(files), sum(1 for f in files if f.get("indexed"))


# ── Upload ───────────────────────────────────────────────────────────────────
def uploader(key: str = "doc_upload") -> None:
    """Add documents to the open case. Indexing runs in the background; the
    case header shows the progress wherever the user goes next."""
    files = st.file_uploader("Drop PDFs, Word files, scans or photos here",
                             type=UPLOAD_TYPES, accept_multiple_files=True,
                             key=key)
    if not files:
        return
    if st.button(f"Add {len(files)} document(s)", key=f"{key}_go",
                 type="primary", use_container_width=True):
        with st.spinner("Uploading…"):
            ok, err = ws.upload_files(files)
        if ok:
            st.session_state.indexing = True
            ws.load_history()
            st.rerun()
        else:
            st.error(f"Upload failed: {err}")


# ── Scope ────────────────────────────────────────────────────────────────────
def scope_summary() -> str:
    names = doc_names()
    sel = st.session_state.selected_docs or []
    if not names:
        return "No documents yet"
    if not sel or len(sel) >= len(names):
        return f"Answering from all {len(names)} documents"
    return f"Answering from {len(sel)} of {len(names)} documents"


def scope_control(key: str = "doc_scope") -> None:
    """Which documents a question is answered from.

    Rendered on whichever page is active — never twice in one run — so the one
    widget key is safe and the choice survives navigation.
    """
    names = doc_names()
    if not names:
        return
    if key not in st.session_state:
        st.session_state[key] = list(st.session_state.selected_docs or names)
    picked = st.multiselect("Documents used to answer", names, key=key)
    st.session_state.selected_docs = list(picked) if picked else list(names)
    if not picked:
        st.caption("Nothing selected — all documents are used.")


# ── List ─────────────────────────────────────────────────────────────────────
def _details(f: dict) -> None:
    open_drawer(
        f.get("name", ""),
        rows=[("Document type", DOC_LABEL.get(f.get("doc_type", "UNKNOWN"), "Document")),
              ("Status", doc_state(f)[0]),
              ("Values read from this document", str(f.get("fields", 0)))],
        body=("This document has been read and is searchable. Values it "
              "supplied are marked with its filename wherever they appear in "
              "the report."),
        kind="Document")


def document_rows(limit: int | None = None, with_details: bool = True) -> None:
    files = st.session_state.files or []
    if not files:
        st.markdown('<div class="empty"><div class="t">No documents yet</div>'
                    '<div class="d">Add the policy, the survey report and any '
                    'invoices — everything else follows from them.</div></div>',
                    unsafe_allow_html=True)
        return
    shown = files[:limit] if limit else files
    for i, f in enumerate(shown):
        dtype = f.get("doc_type", "UNKNOWN")
        state, tone = doc_state(f)
        n_fields = int(f.get("fields", 0) or 0)
        meta = DOC_LABEL.get(dtype, "Document")
        if n_fields:
            meta += f" · {n_fields} values read"
        cols = st.columns([7.0, 1.2, 1.2]) if with_details else [st.container()]
        target = cols[0] if with_details else cols[0]
        with target:
            st.markdown(
                f'<div class="row"><div class="icon">{esc(DOC_CODE.get(dtype, "DOC"))}</div>'
                f'<div class="grow"><div class="title">{esc(f.get("name", ""))}</div>'
                f'<div class="meta">{esc(meta)}</div></div>'
                f'{pill(state, tone, dot=True)}'
                f'</div>', unsafe_allow_html=True)
        if with_details and cols[1].button("Details", key=f"doc_det_{i}",
                                           use_container_width=True):
            _details(f)
            st.rerun()
        if with_details:
            with cols[2].popover("Remove", use_container_width=True):
                st.caption("Takes this document out of the case: it is no longer used in answers or "
                           "reports (a copy is kept for audit). Re-Extract the report afterwards.")
                if st.button("Remove from case", key=f"doc_rm_{i}", type="primary"):
                    ws.remove_document(f.get("name", ""))
                    st.rerun()
    if limit and len(files) > limit:
        st.caption(f"{len(files) - limit} more document(s).")
