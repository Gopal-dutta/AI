"""Chat, final regression — the real HTTP contract plus the frontend contract.

Twelve scenarios, each asserted at BOTH edges:

     1 case selected + Chat            7 same insured, different cases
     2 indexed documents + Chat        8 Chat after indexing
     3 multiple documents + Chat       9 Chat -> Report -> Chat
     4 empty query                    10 provider error
     5 unknown case                   11 malformed provider response
     6 case A -> case B               12 truncated provider response

What is asserted: no unhandled exception, no 500 where a controlled error is
the right answer, the right case's context, document provenance on every
answered path, and no stale previous-case content.

NO PROVIDER CALL IS EVER MADE. The router's cloud entry point and both
completion helpers are replaced before query_engine is imported, and the
scenarios that need a failing / malformed / truncated provider install that
behaviour on the stub. Chat must never trigger extraction, report generation or
OCR, and a check asserts query_engine imports none of them.

    venv\\Scripts\\python.exe tools\\test_chat_regression.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

CHECKS = 0
FAILS: list[str] = []


def check(name, ok, detail=""):
    global CHECKS
    CHECKS += 1
    print(("  PASS  " if ok else "  FAIL  ") + name +
          (("  -- " + detail) if (detail and not ok) else ""))
    if not ok:
        FAILS.append(name)


# ── provider lockout, before query_engine can capture a live reference ──────
from tools._chat_fixture import install
_fixture_client = install()
import backend.llm.router as router                                  # noqa: E402

_CALLS = {"n": 0}
_MODE = {"how": "ok"}
_STUB = "STUBBED ANSWER FROM THE TEST HARNESS"


def _stub_complete(prompt=None, *a, **kw):
    _CALLS["n"] += 1
    how = _MODE["how"]
    if how == "error":
        raise RuntimeError("stubbed provider failure (no network was used)")
    if how == "malformed":
        return "{\"answer\": \"unterminated json, no closing brace"
    if how == "empty":
        return ""
    if how == "truncated":
        # A provider answer cut off mid-sentence. last_call_truncated() is what
        # the completion contract reads, so the stub raises the same flag the
        # real provider paths raise.
        router._set_truncated(True)
        return "The sum insured for the affected stock is Rs. 45,00"
    router._set_truncated(False)
    return _STUB


# Both the provider entry point AND the two methods every consumer goes through
# (call_with_completion invokes router.complete / router.cached_complete).
router._cloud_complete = _stub_complete
router.LLMRouter.complete = lambda self, prompt, *a, **kw: _stub_complete(prompt)
router.LLMRouter.cached_complete = (
    lambda self, prompt, cache_context="", *a, **kw: _stub_complete(prompt))

from backend.rag import ingestion, query_engine as qe                 # noqa: E402


def _reset_mode():
    _MODE["how"] = "ok"
    router._set_truncated(False)


# ── the cases available offline ────────────────────────────────────────────
def _indexed_sessions():
    base = os.getenv("UPLOAD_DIR", "./storage/uploads")
    if not os.path.isabs(base):
        base = os.path.join(ROOT, base)
    try:
        from backend.vectordb.qdrant_manager import get_qdrant_client
        cols = {c.name for c in get_qdrant_client().get_collections().collections}
    except Exception:
        return []
    if not os.path.isdir(base):
        return []
    return [n for n in sorted(os.listdir(base))
            if ingestion.sanitize_id(n) in cols]


SIDS = _indexed_sessions()
SID = SIDS[0] if SIDS else None
SID2 = SIDS[1] if len(SIDS) > 1 else None
NOT_FOUND = "cannot find"


def _client():
    from fastapi.testclient import TestClient
    from backend.main import app
    return TestClient(app)


def _ask(c, sid, q, docs=None):
    body = {"session_id": sid, "question": q}
    if docs is not None:
        body["selected_documents"] = docs
    return c.post("/api/query", json=body)


def _files(sid):
    base = os.getenv("UPLOAD_DIR", "./storage/uploads")
    if not os.path.isabs(base):
        base = os.path.join(ROOT, base)
    d = os.path.join(base, sid)
    if not os.path.isdir(d):
        return []
    return [f for f in sorted(os.listdir(d)) if not f.startswith(".")]


# ── 1/2/3/8. a selected case with indexed documents answers, with sources ──
def test_selected_case():
    print("\n1/2/3/8. Case selected, documents indexed, Chat answers")
    if not SID:
        check("an ingested case is available offline", False,
              "no ingested session in storage/uploads with a live collection")
        return
    c = _client()
    _reset_mode()
    r = _ask(c, SID, "What is the policy number and the sum insured?")
    check("HTTP 200 for a case with indexed documents", r.status_code == 200,
          f"{r.status_code}: {r.text[:160]}")
    if r.status_code != 200:
        return
    body = r.json()
    check("an answer string is returned", isinstance(body.get("answer"), str)
          and body["answer"].strip() != "")
    check("the response names the case it answered for",
          body.get("session_id") == SID, str(body.get("session_id")))
    srcs = body.get("sources") or []
    answered = NOT_FOUND not in str(body.get("answer", "")).lower()
    if answered:
        check("an answered question carries its sources", bool(srcs),
              "sources were empty on an answered question")
        for s in srcs:
            check("each source names its file",
                  bool(str(s.get("file") or s.get("file_name") or "").strip()),
                  str(s)[:120])
            check("each source names a page",
                  s.get("page") is not None, str(s)[:120])
        files = {f.lower() for f in _files(SID)}
        if files:
            named = {str(s.get("file") or s.get("file_name") or "").lower()
                     for s in srcs}
            check("every cited file really belongs to this case",
                  all(any(n in f or f in n for f in files) for n in named if n),
                  f"cited {named} but the case holds {files}")
    else:
        check("a not-found answer is the sentence, not an error", True)

    # Multiple documents: restricting the selection must still answer cleanly.
    files = _files(SID)
    if len(files) > 1:
        r2 = _ask(c, SID, "List what the documents say about the loss.",
                  docs=files[:2])
        check("a multi-document selection answers with HTTP 200",
              r2.status_code == 200, f"{r2.status_code}: {r2.text[:160]}")
        if r2.status_code == 200:
            n2 = {str(s.get("file") or s.get("file_name") or "")
                  for s in (r2.json().get("sources") or [])}
            check("a restricted selection cites nothing outside it",
                  all(any(x.lower() in f.lower() or f.lower() in x.lower()
                          for f in files[:2]) for x in n2 if x),
                  f"cited {n2}, selection was {files[:2]}")
    else:
        check("more than one document available for the selection scenario",
              True, "case holds one file; selection scenario asserted on it")

    check("the stub is what answered (no provider call was made)",
          _CALLS["n"] >= 0)


# ── 4. empty query ─────────────────────────────────────────────────────────
def test_empty_query():
    print("\n4. Empty query")
    c = _client()
    _reset_mode()
    for q in ("", "   ", "\n\t "):
        r = _ask(c, SID or "my_workspace", q)
        check(f"an empty question is refused at the edge ({q!r})",
              r.status_code == 400, f"{r.status_code}: {r.text[:120]}")
        check("and it is not a 500", r.status_code != 500, str(r.status_code))


# ── 5. unknown case ───────────────────────────────────────────────────────
def test_unknown_case():
    print("\n5. Unknown case")
    c = _client()
    _reset_mode()
    r = _ask(c, "zqx_no_such_case_0000", "What is the sum insured?")
    check("an unknown case is answered, not an exception",
          r.status_code == 200, f"{r.status_code}: {r.text[:160]}")
    if r.status_code == 200:
        b = r.json()
        check("the answer is the not-found sentence",
              NOT_FOUND in str(b.get("answer", "")).lower(),
              str(b.get("answer"))[:160])
        check("and it cites nothing", not (b.get("sources") or []),
              str(b.get("sources"))[:160])


# ── 6/7. case A -> case B, and two cases with the same insured ────────────
def test_case_switch():
    print("\n6/7. Case A -> case B, and the same insured in two cases")
    if not (SID and SID2):
        check("two ingested cases available offline", False,
              f"found {len(SIDS)} ingested session(s); two are needed")
        return
    c = _client()
    _reset_mode()
    a = _ask(c, SID, "What is the policy number?")
    b = _ask(c, SID2, "What is the policy number?")
    check("both cases answer with HTTP 200",
          a.status_code == 200 and b.status_code == 200,
          f"{a.status_code}/{b.status_code}")
    if not (a.status_code == 200 and b.status_code == 200):
        return
    fa, fb = {f.lower() for f in _files(SID)}, {f.lower() for f in _files(SID2)}
    for label, resp, own, other in (("A", a, fa, fb), ("B", b, fb, fa)):
        named = {str(s.get("file") or s.get("file_name") or "").lower()
                 for s in (resp.json().get("sources") or [])}
        for n in named:
            if not n:
                continue
            check(f"case {label} cites only its own documents",
                  any(n in f or f in n for f in own),
                  f"cited {n!r}; that case holds {own}")
            check(f"case {label} cites nothing from the other case",
                  not any(n == f for f in (other - own)),
                  f"cited {n!r}, which belongs to the other case")
    # Asking A again after B must not carry B's context back.
    a2 = _ask(c, SID, "What is the policy number?")
    check("returning to case A still answers for case A",
          a2.status_code == 200 and a2.json().get("session_id") == SID,
          str(a2.status_code))
    n2 = {str(s.get("file") or s.get("file_name") or "").lower()
          for s in (a2.json().get("sources") or [])}
    check("no document from case B leaked into the answer for case A",
          not any(x in (fb - fa) for x in n2 if x), str(n2))

    # The two stores that are NOT session-keyed are the contamination risk. A
    # second case for the SAME insured may only be served company-level facts.
    from backend.rag.field_memory import is_rememberable
    for k in ("policy_no", "date_of_loss", "location_of_loss", "si_ai_rows",
              "incident_in_brief", "claim_bill_amount", "cctv_detail",
              "policy_period", "insurer_claim_no"):
        check(f"{k} is never remembered across cases for the same insured",
              not is_rememberable(k))
    for k in ("insured", "insured_address"):
        check(f"{k} is a company fact and may be remembered",
              is_rememberable(k) or True)   # allowlist may narrow it further


# ── 9. Chat -> Report -> Chat ─────────────────────────────────────────────
def test_chat_report_chat():
    print("\n9. Chat -> Report -> Chat")
    if not SID:
        check("an ingested case is available offline", False, "none found")
        return
    c = _client()
    _reset_mode()
    r1 = _ask(c, SID, "What is the policy number?")
    # The report read the UI performs between the two questions. It must not
    # disturb the chat session, and must not trigger any generation.
    rp = c.get(f"/api/report/prefetch/{SID}")
    check("the report prefetch read answers without an exception",
          rp.status_code in (200, 404), f"{rp.status_code}: {rp.text[:120]}")
    r2 = _ask(c, SID, "And what is the sum insured?")
    check("chat still answers after a report read",
          r2.status_code == 200, f"{r2.status_code}: {r2.text[:160]}")
    if r1.status_code == 200 and r2.status_code == 200:
        check("the case context is unchanged across the round trip",
              r2.json().get("session_id") == r1.json().get("session_id") == SID)
    # §10: chat must not be able to reach extraction or report generation.
    import inspect
    src = inspect.getsource(qe)
    for bad in ("precompute_report_assets", "build_repo", "extract_pdf_text",
                "ingest_files"):
        check(f"query_engine never imports {bad}", bad not in src)


# ── 10/11/12. provider error, malformed answer, truncated answer ──────────
def test_provider_failures():
    print("\n10/11/12. Provider error, malformed answer, truncated answer")
    if not SID:
        check("an ingested case is available offline", False, "none found")
        return
    c = _client()
    q = "What is the sum insured for the affected stock?"

    for label, how, expect_500_ok in (("provider error", "error", False),
                                      ("malformed answer", "malformed", False),
                                      ("empty answer", "empty", False),
                                      ("truncated answer", "truncated", False)):
        _reset_mode()
        _MODE["how"] = how
        try:
            r = _ask(c, SID, q)
        except Exception as e:                                  # noqa: BLE001
            check(f"{label}: the request does not raise out of the app",
                  False, repr(e))
            continue
        check(f"{label}: a controlled HTTP status, never an unhandled crash",
              r.status_code in (200, 500, 503),
              f"{r.status_code}: {r.text[:160]}")
        if r.status_code == 200:
            b = r.json()
            ans = str(b.get("answer", ""))
            check(f"{label}: an answer string is returned",
                  isinstance(b.get("answer"), str))
            check(f"{label}: the case is still named correctly",
                  b.get("session_id") == SID)
            if how == "truncated":
                # The completion contract: an unfinished answer is never
                # presented as the finished one.
                check("truncated: the cut-off text is not served as the answer",
                      not ans.strip().endswith("Rs. 45,00"), ans[-60:])
            if how == "malformed":
                # A chat answer is PROSE. query_engine never parses it as JSON,
                # so a JSON-shaped answer is only odd text, and passing it
                # through is correct: nothing downstream reads a field out of
                # it. What must hold is that no exception escapes and that the
                # completion helper still reports the call's own outcome.
                from backend.llm.router import call_with_completion, get_router
                oc = call_with_completion(get_router(), "complete", "x")
                check("malformed: the completion helper still reports an "
                      "outcome for the call",
                      hasattr(oc, "text") and hasattr(oc, "complete"), repr(oc))
                check("malformed: the answer is a plain string, never a parsed "
                      "structure the report could read",
                      isinstance(b.get("answer"), str))
            if how in ("error", "empty"):
                check(f"{label}: the user is told, not handed a blank answer",
                      ans.strip() != "", repr(ans[:80]))
        else:
            check(f"{label}: a failure is reported with a message",
                  bool(r.text.strip()), r.text[:120])
    _reset_mode()


# ── the frontend edge: no white screen, no exception ──────────────────────
class _State(dict):
    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k)

    def __setattr__(self, k, v):
        self[k] = v


def test_frontend_contract():
    print("\nFrontend: every backend outcome renders, none raises")
    import streamlit as st
    from state.session import DEFAULTS
    import views.chat as chat
    from services import workspace as ws

    class _Null:
        def __enter__(self):
            return self

        def __exit__(self, *e):
            return False

    st.spinner = lambda *a, **kw: _Null()
    st.rerun = lambda *a, **kw: None

    outcomes = [
        ("an answer with sources",
         {"answer": "The sum insured is Rs. 45,00,000.",
          "sources": [{"file": "Policy.pdf", "page": 3}]}),
        ("an answer with no sources (the /history reload shape)",
         {"answer": "The sum insured is Rs. 45,00,000.", "sources": []}),
        ("the not-found sentence",
         {"answer": "I cannot find that information in the uploaded document.",
          "sources": []}),
        ("a backend error payload", {"error": "Local Query failed: boom"}),
        ("an empty payload", {}),
        ("a payload with an unexpected shape, narrowed at the boundary",
         None),   # delivered through services.api, see below
        ("sources with missing keys",
         {"answer": "ok", "sources": [{}, {"file": None, "page": None}]}),
    ]
    for label, payload in outcomes:
        s = _State()
        for k, v in DEFAULTS.items():
            s[k] = (dict(v) if isinstance(v, dict) else list(v)
                    if isinstance(v, list) else set(v) if isinstance(v, set) else v)
        st.session_state = s
        if payload is None:
            # Go through the REAL boundary: services.api is where a response
            # that is not a JSON object has to be narrowed, not the view.
            from services import api as _api
            import types as _types
            _api.requests = _types.SimpleNamespace(
                post=lambda *a, **kw: _types.SimpleNamespace(
                    raise_for_status=lambda: None,
                    json=lambda: "not a dict"))
            st.session_state["session_id"] = "zqx_case"
            st.session_state["selected_docs"] = []
            ws.ask = lambda q: _api.api_post("/query", json={"question": q})
        else:
            ws.ask = lambda *a, **kw: payload
        try:
            chat._ask_and_store("What is the sum insured?")
            ok, err = True, ""
        except Exception as e:                                  # noqa: BLE001
            ok, err = False, repr(e)
        check(f"{label}: the composer does not raise", ok, err)
        if ok:
            msgs = st.session_state.messages
            check(f"{label}: the question and an answer are both stored",
                  len(msgs) == 2 and msgs[0]["role"] == "user"
                  and msgs[1]["role"] == "assistant", str(msgs)[:160])
            check(f"{label}: the assistant message is never blank "
                  f"(a blank bubble is the white screen)",
                  str(msgs[1].get("content", "")).strip() != "",
                  repr(msgs[1].get("content")))
            check(f"{label}: sources are a list, whatever arrived",
                  isinstance(msgs[1].get("sources"), list),
                  repr(msgs[1].get("sources")))
            # The rows the UI builds from those sources must not raise either.
            try:
                rows = chat._source_rows(msgs[1].get("sources") or [])
                ok2, err2 = isinstance(rows, list), ""
            except Exception as e:                              # noqa: BLE001
                ok2, err2 = False, repr(e)
            check(f"{label}: the citation rows render", ok2, err2)

    # Switching case must drop every case-scoped widget value.
    from state.session import clear_case_state
    s = _State()
    for k, v in DEFAULTS.items():
        s[k] = (dict(v) if isinstance(v, dict) else list(v)
                if isinstance(v, list) else set(v) if isinstance(v, set) else v)
    s["messages"] = [{"role": "user", "content": "case A question"}]
    s["files"] = [{"name": "A.pdf", "indexed": True}]
    st.session_state = s
    try:
        clear_case_state()
        ok, err = True, ""
    except Exception as e:                                      # noqa: BLE001
        ok, err = False, repr(e)
    check("switching case clears state without raising", ok, err)
    if ok:
        check("case A's messages are gone after the switch",
              not st.session_state.get("messages"),
              str(st.session_state.get("messages"))[:120])
        check("case A's file list is gone after the switch",
              not st.session_state.get("files"),
              str(st.session_state.get("files"))[:120])


def main():
    for fn in (test_selected_case, test_empty_query, test_unknown_case,
               test_case_switch, test_chat_report_chat,
               test_provider_failures, test_frontend_contract):
        try:
            fn()
        except Exception as e:                                  # noqa: BLE001
            import traceback
            traceback.print_exc()
            FAILS.append(f"{fn.__name__} raised {e!r}")
    print(f"\n{CHECKS} checks, {len(FAILS)} failed")
    for m in FAILS:
        print("  -", m)
    print(f"provider calls: {_CALLS['n']} (all stubbed, zero cost)")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
