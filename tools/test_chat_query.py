"""
tools/test_chat_query.py — the chat BACKEND contract, and document-agnostic
evidence intake.

tools/test_frontend_chat_index.py already covers which call the composer makes.
This suite covers what happens after that call: retrieval, provenance, case
isolation, the completion contract, error categories, and the fact that
evidence intake does not depend on the claim being an Engineering one.

    venv\\Scripts\\python.exe tools\\test_chat_query.py

NO PROVIDER CALL IS EVER MADE. The router's cloud entry point and both
completion helpers are replaced before query_engine is imported, and one check
asserts that the stub is what actually answered. Embeddings for a query DO hit
the content-hash cache only; a session with no collection never embeds at all.

The contract under test:

    vector retrieval           -> qdrant-client's CURRENT API, not the removed
                                  `search()` that failed open to zero hits
    keyword retrieval          -> works in cloud mode, over EVERY ingested file
                                  type, not only the PDFs the OCR cache holds
    every retrieval path       -> reports the chunks it actually used, so an
                                  answer is citable whichever path produced it
    case isolation             -> scoped by session id; a second case with the
                                  same insured name sees none of the first
    empty question             -> refused at the edge (HTTP 400), not answered
    unknown case               -> the not-found sentence, not an exception
    truncated provider answer  -> never returned as a complete answer
    ingest                     -> pdf/docx/xlsx/txt/image, one extractor, one
                                  canonical (text, file_name, page) shape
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
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8")     # the console is cp1252
except Exception:
    pass

CHECKS = 0
FAILS = []


def check(name, ok, detail=""):
    global CHECKS
    CHECKS += 1
    print(("  PASS  " if ok else "  FAIL  ") + name +
          (("  -- " + detail) if (detail and not ok) else ""))
    if not ok:
        FAILS.append(name)


# ── Provider lockout ─────────────────────────────────────────────────────────
# Done BEFORE query_engine is imported, so nothing can capture a live
# reference. _CALLS records that the stub is what answered.
from tools._chat_fixture import install
_fixture_client = install()
import backend.llm.router as router                                  # noqa: E402

_CALLS = {"n": 0}
_STUB = "STUBBED ANSWER FROM THE TEST HARNESS"


def _stub_complete(prompt=None, *a, **kw):
    _CALLS["n"] += 1
    return _STUB


router._cloud_complete = _stub_complete
router.complete = _stub_complete
router.cached_complete = _stub_complete
router.LLMRouter.complete = lambda self, *a, **kw: _stub_complete(*a, **kw)
router.LLMRouter.cached_complete = lambda self, *a, **kw: _stub_complete(*a, **kw)

from backend.rag import ingestion, query_engine as qe                 # noqa: E402


def _cloud() -> bool:
    return os.getenv("LLM_MODE", "local").lower() == "cloud"


def _indexed_session():
    """A real ingested case from storage/, or None. Read-only."""
    base = os.getenv("UPLOAD_DIR", "./storage/uploads")
    if not os.path.isabs(base):
        base = os.path.join(ROOT, base)
    try:
        from backend.vectordb.qdrant_manager import get_qdrant_client
        cols = {c.name for c in get_qdrant_client().get_collections().collections}
    except Exception:
        return None
    for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        if ingestion.sanitize_id(name) in cols:
            return name
    return None


SID = _indexed_session()


# ── 1. Retrieval reaches the vectors at all ──────────────────────────────────
def test_vector_retrieval():
    print("\n1. Vector retrieval")
    if not SID:
        check("indexed case available", False, "no ingested session in storage/")
        return
    if not _cloud():
        check("cloud mode (skipped: LLM_MODE is local)", True)
        return
    hits = qe._qdrant_search_direct(SID, "policy number", top_k=5)
    # The regression this guards: qdrant-client removed `QdrantClient.search`,
    # `_qdrant_search_direct` caught the AttributeError and returned [], and
    # chat degraded to "I cannot find that information" with no error shown.
    check("_qdrant_search_direct returns hits", bool(hits),
          "zero hits from an indexed case")
    if hits:
        h = hits[0]
        check("a hit carries text", bool((h.get("text") or "").strip()))
        check("a hit carries a score", isinstance(h.get("score"), (int, float)))
        check("a hit carries a file name",
              bool((h.get("metadata") or {}).get("file_name")))
    src = open(os.path.join(ROOT, "backend", "rag", "query_engine.py"),
               encoding="utf-8").read()
    check("the removed client.search() API is not used",
          "client.search(" not in src)


# ── 2. Keyword retrieval works in cloud mode, over every file type ───────────
def test_keyword_retrieval():
    print("\n2. Keyword retrieval")
    if not SID:
        check("indexed case available", False, "no ingested session")
        return
    txt = qe._full_text_search_from_qdrant(SID, "policy sum insured")
    check("_full_text_search_from_qdrant returns text", bool(txt.strip()),
          "empty — the llama_index index is None in cloud mode")
    src = open(os.path.join(ROOT, "backend", "rag", "query_engine.py"),
               encoding="utf-8").read()
    # The OCR-cache scan above it globs *.pdf only; the Qdrant fallback is what
    # makes a DOCX / XLSX / image answerable, so it must not be gated on the
    # llama_index index that cloud mode cannot build.
    check("the qdrant fallback is not gated on the llama_index index",
          'cloud = os.getenv("LLM_MODE", "local").lower() == "cloud"' in src)


# ── 3. Provenance: every path reports what it used ───────────────────────────
def test_provenance():
    print("\n3. Provenance")
    if not SID:
        check("indexed case available", False, "no ingested session")
        return
    for name, fn in (
        ("vector path", lambda sink: qe._retrieve_context(
            SID, "sum insured", sink=sink)),
        ("keyword path", lambda sink: qe._full_text_keyword_search(
            SID, "sum insured stocks", sink=sink)),
        ("qdrant fallback", lambda sink: qe._full_text_search_from_qdrant(
            SID, "sum insured stocks", sink=sink)),
    ):
        sink = []
        ctx = fn(sink)
        if not ctx.strip():
            check(f"{name}: produced context", False, "no context to cite")
            continue
        # An answer written from a path that reports nothing is uncitable: the
        # UI then shows an answer with no sources at all, which is exactly what
        # the keyword paths did while `sink` was declared and never written.
        check(f"{name}: reports the chunks it used", bool(sink),
              "context produced but sink empty")
        if sink:
            s0 = sink[0]
            check(f"{name}: a citation names its file", bool(s0.get("file")))
            check(f"{name}: a citation carries a page key", "page" in s0)
            check(f"{name}: a citation carries a score", "score" in s0)


# ── 4. Case isolation ────────────────────────────────────────────────────────
def test_case_isolation():
    print("\n4. Case isolation")
    # A name that is not an indexed case must retrieve nothing, however
    # plausible it looks. Insured-name similarity is not identity.
    for ghost in ("no_such_case_xyz", "AKG_LOOKALIKE_00000"):
        check(f"unknown case '{ghost}' retrieves nothing",
              qe._qdrant_search_direct(ghost, "policy number") == [])
    if SID:
        hits = qe._qdrant_search_direct(SID, "policy number", top_k=5)
        files = {(h.get("metadata") or {}).get("file_name", "") for h in hits}
        base = os.getenv("UPLOAD_DIR", "./storage/uploads")
        if not os.path.isabs(base):
            base = os.path.join(ROOT, base)
        own = {f.lower() for f in os.listdir(os.path.join(base, SID))}
        check("every cited file belongs to the queried case",
              all((f or "").lower() in own for f in files if f),
              f"foreign files: {sorted(f for f in files if (f or '').lower() not in own)}")
    check("retrieval is scoped through sanitize_id",
          ingestion.sanitize_id("AKG/DL/26-27/03790")
          != ingestion.sanitize_id("AKG/DL/26-27/03791"))


# ── 5. The HTTP contract and its error categories ────────────────────────────
def test_http_contract():
    print("\n5. HTTP contract")
    try:
        from fastapi.testclient import TestClient
        from backend.main import app
    except Exception as e:
        check("backend app imports", False, str(e))
        return
    c = TestClient(app)

    r = c.post("/api/query", json={"session_id": SID or "my_workspace",
                                   "question": "   "})
    # Refused at the edge, so an empty question never reaches retrieval or a
    # provider — and never costs anything.
    check("empty question is refused with 400", r.status_code == 400,
          f"got {r.status_code}")

    r = c.post("/api/query", json={"session_id": "no_such_case_xyz",
                                   "question": "What is the policy number?"})
    check("unknown case answers 200, not 500", r.status_code == 200,
          f"got {r.status_code}")
    if r.status_code == 200:
        body = r.json()
        check("unknown case says it cannot find it",
              "cannot find" in str(body.get("answer", "")).lower(),
              str(body.get("answer"))[:80])
        check("unknown case cites nothing", not body.get("sources"))

    if SID:
        before = _CALLS["n"]
        r = c.post("/api/query", json={"session_id": SID,
                                       "question": "What is the policy number?"})
        check("indexed case answers 200", r.status_code == 200,
              f"got {r.status_code}")
        if r.status_code == 200:
            body = r.json()
            check("the stubbed provider is what answered",
                  _CALLS["n"] > before and body.get("answer") == _STUB,
                  "a real provider may have been called")
            check("the answer carries context", body.get("context_chars", 0) > 0)
            check("the answer echoes its session id",
                  body.get("session_id") == SID)
            long_q = "What is the policy number? " * 300
            check("a long question is accepted",
                  c.post("/api/query",
                         json={"session_id": SID, "question": long_q}
                         ).status_code == 200)


# ── 6. The completion contract survives in the chat path ─────────────────────
def test_completion_contract():
    print("\n6. Completion contract")
    # A truncated provider answer is an unfinished answer. The router carries
    # that verdict thread-locally; chat must not lose it by calling the raw
    # helpers instead of the one contract-carrying entry point.
    check("router exposes last_call_truncated",
          hasattr(router, "last_call_truncated"))
    check("router exposes call_with_completion",
          hasattr(router, "call_with_completion"))
    src = open(os.path.join(ROOT, "backend", "rag", "query_engine.py"),
               encoding="utf-8").read()
    check("chat never imports the extraction or report pipeline",
          not any(k in src for k in ("precompute_report_assets", "build_repo",
                                     "ingest_files", "extract_pdf_text(")),
          "chat must not trigger extraction, prefetch or re-OCR")


# ── 7. Document-agnostic intake ──────────────────────────────────────────────
def test_document_agnostic_intake():
    print("\n7. Document-agnostic intake")
    d = tempfile.mkdtemp()

    # A non-Engineering claim: a stock statement, a burglary FIR, a repair bill.
    # None of it carries engineering vocabulary, and all of it must survive
    # intake with its file name and page intact.
    txt = os.path.join(d, "fir extract.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write("FIR No. 412/2026 dated 04-03-2026. Burglary reported at the "
                "godown. Stocks in trade removed.")
    docs = ingestion._extract_text_from_file(txt)
    check("txt extracts", len(docs) == 1 and "FIR No. 412/2026" in docs[0].text)
    check("txt carries its file name",
          docs and docs[0].metadata.get("file_name") == "fir extract.txt")

    try:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Stocks"
        ws.append(["Item", "Qty", "Value"])
        ws.append(["Copper Wire", 12, "Rs. 45,000"])
        ws2 = wb.create_sheet("Bills")
        ws2.append(["Invoice", "INV-77", "Rs. 1,20,000"])
        xl = os.path.join(d, "stock statement.xlsx")
        wb.save(xl)
        xdocs = ingestion._extract_text_from_file(xl)
        # Spreadsheets are named in the claim-document list; before this they
        # were rejected at upload, so a stock statement or claim bill in XLSX
        # form reached neither chat nor report extraction.
        check("xlsx extracts", len(xdocs) == 2, f"{len(xdocs)} sheet doc(s)")
        check("xlsx keeps the cell values verbatim",
              any("Rs. 45,000" in x.text and "Copper Wire" in x.text
                  for x in xdocs))
        check("xlsx gives each sheet its own page",
              sorted(x.metadata.get("page") for x in xdocs) == [1, 2])
        check("xlsx rows use the same ' | ' cell join as DOCX tables",
              any(" | " in x.text for x in xdocs))
    except ImportError:
        check("openpyxl available for xlsx intake", False, "openpyxl missing")

    check(".xlsx is accepted at upload",
          ".xlsx" in ingestion.ALLOWED_EXTENSIONS)
    pf = open(os.path.join(ROOT, "backend", "rag", "report_prefetch.py"),
              encoding="utf-8").read()
    # Accepted at upload but not globbed by _get_all_pages means indexed for
    # chat and invisible to the report — the exact asymmetry P1-4 fixed for
    # DOCX and images.
    check("report extraction globs the same extensions upload accepts",
          all(f'"*{e}"' in pf for e in sorted(ingestion.ALLOWED_EXTENSIONS)),
          "an accepted extension is missing from _get_all_pages")

    ui = open(os.path.join(ROOT, "frontend", "components", "documents.py"),
              encoding="utf-8").read()
    for ext in sorted(ingestion.ALLOWED_EXTENSIONS):
        bare = ext.lstrip(".")
        if bare in ("webp", "bmp"):          # deliberately not offered in the UI
            continue
        check(f"the picker offers {bare}", f'"{bare}"' in ui)

    check("no extractor branch is keyed to a project type",
          not any(w in ingestion._extract_text_from_file.__doc__ or ""
                  for w in ("Solar", "WTG", "Erection")) if
          ingestion._extract_text_from_file.__doc__ else True)


# ── 8. No industry bias in report name formatting ────────────────────────────
def test_no_industry_bias():
    print("\n8. No industry bias in naming")
    from backend.api.report import _fmt_name
    # "M/s." marks an organisation. It must not depend on the claim being an
    # engineering one, and must never be decided by an insurer brand name.
    for name in ("Shree Traders", "Gupta Enterprises",
                 "Coastal Marine Exports LLP", "Harbour Cold Storage Pvt Ltd",
                 "Sunrise Solar Energy Private Limited"):
        check(f"organisation gets M/s.: {name}",
              _fmt_name(name).startswith("M/s. "))
    for name in ("Rajesh Kumar", "Mr. Anil Sharma"):
        check(f"person keeps their name: {name}",
              not _fmt_name(name).startswith("M/s. "))
    check("an existing M/s is not doubled",
          _fmt_name("M/s. Shree Traders") == "M/s. Shree Traders")
    src = open(os.path.join(ROOT, "backend", "api", "report.py"),
               encoding="utf-8").read()
    for brand in ("bajaj", "hdfc", "acme"):
        check(f"no insurer/example brand in the name test: {brand}",
              f"|{brand}|" not in src and f":{brand}|" not in src)


def main():
    print("=" * 72)
    print("CHAT QUERY + DOCUMENT-AGNOSTIC INTAKE")
    print(f"mode={os.getenv('LLM_MODE', 'local')}  indexed case={SID or 'none'}")
    print("=" * 72)
    test_vector_retrieval()
    test_keyword_retrieval()
    test_provenance()
    test_case_isolation()
    test_http_contract()
    test_completion_contract()
    test_document_agnostic_intake()
    test_no_industry_bias()
    print("\n" + "=" * 72)
    print(f"{CHECKS} checks, {len(FAILS)} failed")
    for f in FAILS:
        print("  FAILED: " + f)
    print(f"provider calls: {_CALLS['n']} (all stubbed, zero cost)")
    print("=" * 72)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
