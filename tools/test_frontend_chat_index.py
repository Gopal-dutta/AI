"""
tools/test_frontend_chat_index.py — the Chat composer's two jobs, and the
Report Builder's refusal to handle documents.

Frontend wiring only. No backend, no provider, no network: services.workspace
is stubbed, so what is asserted is which existing call the UI makes, never what
that call then does.

    venv\\Scripts\\python.exe tools\\test_frontend_chat_index.py

The contract under test:

    documents staged  ->  send indexes them          (ws.upload_files)
    nothing staged    ->  send asks the question     (ws.ask)
    indexing running  ->  send does neither, and keeps the selection
    Report Builder    ->  no upload, no picker, no indexing control
"""
from __future__ import annotations

import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "frontend")):
    if p not in sys.path:
        sys.path.insert(0, p)

CHECKS = 0
FAILS = []


def check(name, ok, detail=""):
    global CHECKS
    CHECKS += 1
    print(("  PASS  " if ok else "  FAIL  ") + name +
          (("  -- " + detail) if (detail and not ok) else ""))
    if not ok:
        FAILS.append(name)


# ── A session-state stub with attribute access, like Streamlit's ────────────
class State(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k)

    def __setattr__(self, k, v):
        self[k] = v


def fresh_state():
    import streamlit as st
    from state.session import DEFAULTS
    s = State()
    for k, v in DEFAULTS.items():
        s[k] = (dict(v) if isinstance(v, dict) else list(v)
                if isinstance(v, list) else set(v) if isinstance(v, set) else v)
    st.session_state = s
    return s


CALLS = []


def stub_workspace():
    """Replace every network call in services.workspace with a recorder."""
    from services import workspace as ws

    def rec(name, ret):
        def f(*a, **kw):
            CALLS.append(name)
            return ret
        return f

    ws.upload_files = rec("upload_files", (True, ""))
    ws.ask = rec("ask", {"answer": "ok", "sources": []})
    ws.load_history = rec("load_history", None)
    ws.refresh_files = rec("refresh_files", None)
    ws.ensure_files = rec("ensure_files", None)
    ws.ensure_history = rec("ensure_history", None)
    return ws


class Staged:
    def __init__(self, name):
        self.name, self.type, self.size = name, "application/pdf", 2048

    def getvalue(self):
        return b"x" * 2048


def run():
    import streamlit as st

    class _Null:
        def __enter__(self):
            return self

        def __exit__(self, *e):
            return False

    st.spinner = lambda *a, **kw: _Null()

    stub_workspace()
    from components import documents as docs

    # ── start_indexing: the one upload path, and its duplicate guard ────────
    s = fresh_state()
    CALLS.clear()
    s.staged_files = [Staged("Policy.pdf"), Staged("JIR.pdf")]
    ok = docs.start_indexing()
    check("staged documents are uploaded through the existing upload call",
          ok and CALLS == ["upload_files", "load_history"], str(CALLS))
    check("indexing state is entered after a successful upload", s.indexing is True)
    check("the staged selection is cleared only on success", s.staged_files == [])

    s = fresh_state()
    CALLS.clear()
    s.staged_files = [Staged("Policy.pdf")]
    s.indexing = True
    ok = docs.start_indexing()
    check("a second send while indexing uploads nothing",
          ok is False and CALLS == [], str(CALLS))
    check("and the selection is kept, not dropped", len(s.staged_files) == 1)

    s = fresh_state()
    CALLS.clear()
    ok = docs.start_indexing()
    check("with nothing staged, indexing is not started",
          ok is False and CALLS == [], str(CALLS))

    # ── the composer's branch ──────────────────────────────────────────────
    import views.chat as chat

    def composer_with(submitted, state):
        """Drive views.chat._composer with one submission."""
        CALLS.clear()
        st.session_state = state
        st.chat_input = lambda *a, **kw: submitted
        st.rerun = lambda *a, **kw: None
        chat._ask_and_store = lambda q: CALLS.append("ask:" + q)
        chat._composer()
        return list(CALLS)

    Sub = lambda text, files: types.SimpleNamespace(text=text, files=files)

    s = fresh_state()
    calls = composer_with(Sub("What is the sum insured?", None), s)
    check("with nothing staged, send asks the question",
          calls == ["ask:What is the sum insured?"], str(calls))

    s = fresh_state()
    calls = composer_with(Sub("", [Staged("Policy.pdf")]), s)
    check("send with attached documents indexes them",
          "upload_files" in calls and not any(c.startswith("ask") for c in calls),
          str(calls))
    check("no empty question is posted alongside the upload",
          not any(c.startswith("ask") for c in calls), str(calls))

    s = fresh_state()
    s.staged_files = [Staged("Policy.pdf")]
    calls = composer_with(Sub("and what is the excess?", None), s)
    check("a question typed while documents are staged indexes instead of asking",
          "upload_files" in calls and not any(c.startswith("ask") for c in calls),
          str(calls))
    check("and the user is told the question was not sent",
          "not sent" in str(st.session_state.stage_note).lower(),
          str(st.session_state.stage_note))

    s = fresh_state()
    s.staged_files = [Staged("Policy.pdf")]
    s.indexing = True
    calls = composer_with(Sub("", None), s)
    check("send while indexing starts no second run",
          calls == [], str(calls))
    check("and says why", "already running" in str(st.session_state.stage_note).lower(),
          str(st.session_state.stage_note))

    # ── document status is read, never claimed ─────────────────────────────
    s = fresh_state()
    check("an indexed document reports Indexed",
          docs.doc_state({"indexed": True})[0] == "Indexed")
    check("an unindexed document is never called Indexed",
          docs.doc_state({"indexed": False})[0] == "Not indexed")
    s.indexing = True
    check("while ingestion runs it reports Indexing",
          docs.doc_state({"indexed": False})[0] == "Indexing")
    s.indexing = False
    s.index_progress = {"phase": "failed"}
    check("a failed run reports Failed",
          docs.doc_state({"indexed": False})[0] == "Failed")
    s.files = [{"indexed": True}, {"indexed": False}]
    check("the counts come from the backend's own file list",
          docs.index_counts() == (2, 1), str(docs.index_counts()))

    # ── the staging panel offers no Index button any more ──────────────────
    src = open(os.path.join(ROOT, "frontend", "components", "documents.py"),
               encoding="utf-8").read()
    check("no INDEX DOCUMENTS button remains in the staging panel",
          "Index documents (" not in src and "stage_index" not in src)

    # ── Report Builder handles no documents ────────────────────────────────
    rb = open(os.path.join(ROOT, "frontend", "views", "report", "__init__.py"),
              encoding="utf-8").read()
    check("Report Builder has no uploader",
          "file_uploader" not in rb and "docs.uploader" not in rb)
    check("Report Builder offers no Add documents action",
          "Add documents" not in rb)
    check("Report Builder does not stage or index",
          "stage(" not in rb and "start_indexing" not in rb)
    check("the empty case names the next step instead",
          "No documents uploaded" in rb and "Upload documents in Chat" in rb)
    check("Report Builder reports what is indexed",
          "Documents available for reports" in rb and "Indexed:" in rb)
    check("the supported report types are unchanged",
          '"ILA"' in rb and '"FSR"' in rb and "Solar" in rb and "WTG" in rb
          and "Erection" in rb and "Engineering" in rb)

    # ── the room is the same one the welcome screen uses ───────────────────
    for name, path in (("Chat", ("frontend", "views", "chat.py")),
                       ("Report Builder", ("frontend", "views", "report", "__init__.py"))):
        txt = open(os.path.join(ROOT, *path), encoding="utf-8").read()
        check(f"{name} paints the shared AKG room",
              "room_backdrop(welcome_bg_uri())" in txt)

    theme = open(os.path.join(ROOT, "frontend", "styles", "theme.py"),
                 encoding="utf-8").read()
    check("the room is scoped to both of Streamlit's main containers",
          "stAppScrollToBottomContainer" in theme)
    check("no second asset loader was introduced",
          theme.count("def room_backdrop") == 1 and "welcome_bg_uri" not in theme)

    print("\n%d checks, %d failed" % (CHECKS, len(FAILS)))
    for f in FAILS:
        print("  FAILED: " + f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    print("frontend chat/index wiring (stubbed, no backend)\n")
    sys.exit(run())
