"""tools/test_efficiency_fixes.py — the E-pass fixes, each proven by running it.

Offline. No provider call, no network, no real case touched: every test works
on a temp directory or a stubbed collaborator, and nothing here spends a token.

CORRECTNESS
  E1  a short Sarvam job pads instead of shifting every page after it
  E2  session_upload_dir sanitizes + resolves; a page lookup for a case ref
      carrying '/' actually finds its page
  E3  the doc repo is written atomically — a failed write leaves the old repo
  E4  the report snapshot filename cannot become a path

COST
  E5  a truncated narrative retries with a LARGER completion budget (once)
  E6  one chat question = ONE embedding request for the whole fan-out
  E7  the Qdrant health probe is throttled, not per call
  E8  build_plan reuses the prefixes build_repo already built
  E9  the field menu block is built once
  E10 the website case list is fetched once per TTL, not twice per lookup

TIME
  E11 a digital page is never auto-rotated (5 Tesseract calls saved per page)
  E12 pdfplumber opens a document ONCE, not once per page
  E13 the mid-run partial cache write is time-throttled

RELIABILITY
  E14 an embeddings 429 retries instead of killing the ingestion
  E15 embedding usage reaches the budget + telemetry counters
  E16 a long text is SPLIT (averaged), never truncated
  E17 two concurrent uploads for one case report "done" only at the end
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import io
import json
import os
import sys
import tempfile
import threading
import time

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CHECKS = [0, 0]


def _forbid_provider():
    """No real provider call, ever. A stray one must raise here rather than
    reach the network and spend. (The embedding _call is deliberately exercised
    by E14/E15 with a stubbed urlopen, so only the LLM paths are poisoned.)"""
    from backend.llm import router as RT

    def _boom(*a, **k):
        raise AssertionError(
            "a REAL provider call was attempted — this suite must be offline")

    RT._cloud_complete = _boom
    RT._openai_complete = _boom
    RT._claude_complete = _boom


_forbid_provider()


def ok(cond, label):
    CHECKS[0] += 1
    if cond:
        print(f"  PASS  {label}")
    else:
        CHECKS[1] += 1
        print(f"  FAIL  {label}")


# ── E1 ───────────────────────────────────────────────────────────────────────
def t_sarvam_page_alignment():
    print("\nE1. a short Sarvam job cannot shift the pages after it")
    from backend.ocr import sarvam_ocr as S

    ok(S._align_to_pages(["a", "b", "c"], 3) == (["a", "b", "c"], False),
       "an exact answer passes through untouched")
    ok(S._align_to_pages(["a", "c"], 3) == (["a", "c", ""], True),
       "a short answer with no page separators is padded AND marked uncertain")
    merged, unsure = S._align_to_pages(["a", "b", "c", "d"], 3)
    ok(len(merged) == 3 and "c" in merged[-1] and "d" in merged[-1] and unsure,
       "a long answer folds the surplus into the last slot, dropping nothing, marked uncertain")

    # The real failure: two chunks, the FIRST returning one text short.
    calls = []

    def _fake_job(path, language, timeout):
        calls.append(path)
        return ["p1", "p2"] if len(calls) == 1 else ["p11", "p12", "p13"]

    src = os.path.join(tempfile.mkdtemp(prefix="sarvam_"), "doc.pdf")
    try:
        from pypdf import PdfWriter as _W
        w = _W()
        for _ in range(13):
            w.add_blank_page(width=200, height=200)
        with open(src, "wb") as fh:
            w.write(fh)
    except Exception as e:
        ok(False, f"could not build the fixture PDF ({e})")
        return

    _real_job, _real_limit = S._run_one_job, os.environ.get("SARVAM_JOB_PAGE_LIMIT")
    _real_key = os.environ.get("SARVAM_API_KEY")
    S._run_one_job = _fake_job
    os.environ["SARVAM_JOB_PAGE_LIMIT"] = "10"
    os.environ["SARVAM_API_KEY"] = "test-key"
    S._cache_get = lambda k: None
    S._cache_put = lambda *a, **k: None
    try:
        pages = S.sarvam_ocr_pdf(src)
    finally:
        S._run_one_job = _real_job
        if _real_limit is None:
            os.environ.pop("SARVAM_JOB_PAGE_LIMIT", None)
        else:
            os.environ["SARVAM_JOB_PAGE_LIMIT"] = _real_limit
        if _real_key is None:
            os.environ.pop("SARVAM_API_KEY", None)
        else:
            os.environ["SARVAM_API_KEY"] = _real_key

    ok(len(pages) == 13, f"13 source pages produce 13 slots (got {len(pages)})")
    ok(pages[10] == "p11",
       "page 11's text is on page 11 — the short first chunk did not shift it")


# ── E2 ───────────────────────────────────────────────────────────────────────
def t_session_dir_resolution():
    print("\nE2. a case ref carrying '/' resolves to its real folder")
    from backend.rag.ingestion import sanitize_id, session_upload_dir
    from backend.rag import query_engine as QE

    base = tempfile.mkdtemp(prefix="up_")
    ref = "AKG/DL/26-27/03790"
    real = os.path.join(base, sanitize_id(ref))
    os.makedirs(real, exist_ok=True)
    io.open(os.path.join(real, "jir.pdf"), "w").write("%PDF-1.4")

    _old = os.environ.get("UPLOAD_DIR")
    os.environ["UPLOAD_DIR"] = base
    try:
        ok(os.path.normcase(session_upload_dir(ref)) == os.path.normcase(real),
           "session_upload_dir maps the raw ref to the sanitized folder")
        ok(".." not in session_upload_dir("../../etc"),
           "a traversal attempt is sanitized away")

        import backend.ocr.engine as ENG
        _real_cache = ENG._load_cache
        ENG._load_cache = lambda p: {"pages": [{"page": 5, "text": "PAGE FIVE BODY",
                                                "method": "stub"}]}
        try:
            res = QE._page_direct_lookup(ref, 5)
        finally:
            ENG._load_cache = _real_cache
        ok("PAGE FIVE BODY" in res.get("answer", ""),
           "'what is on page 5' finds the page (it used to answer 'not found')")
    finally:
        if _old is None:
            os.environ.pop("UPLOAD_DIR", None)
        else:
            os.environ["UPLOAD_DIR"] = _old


# ── E3 ───────────────────────────────────────────────────────────────────────
def t_repo_write_is_atomic():
    print("\nE3. a failed repo write leaves the previous repo intact")
    from backend.rag import doc_repo as DR

    d = tempfile.mkdtemp(prefix="repo_")
    _old = os.environ.get("DOC_REPO_DIR")
    os.environ["DOC_REPO_DIR"] = d
    try:
        DR._save_repo("case_a", {"documents": {"a.pdf": {"fields": {"x": "1"}}}})
        ok(DR.load_repo("case_a") is not None, "a good write is readable back")

        class _Boom:
            def __iter__(self):
                raise RuntimeError("disk full")

        try:
            DR._save_repo("case_a", {"documents": _Boom()})
        except Exception:
            pass
        again = DR.load_repo("case_a")
        ok(again is not None and again["documents"]["a.pdf"]["fields"]["x"] == "1",
           "the earlier repo survived — no truncated file, so no re-extraction")
        ok(not [f for f in os.listdir(d) if f.startswith(".repo_")],
           "the temp file is cleaned up")
    finally:
        if _old is None:
            os.environ.pop("DOC_REPO_DIR", None)
        else:
            os.environ["DOC_REPO_DIR"] = _old


# ── E4 ───────────────────────────────────────────────────────────────────────
def t_snapshot_name_is_not_a_path():
    print("\nE4. the report snapshot filename cannot become a path")
    import backend.api.report as R
    src = io.open(R.__file__, encoding="utf-8").read()
    ok("f\"report_{_sid_snap(req.session_id)}_{ts}.json\"" in src,
       "the snapshot name is built from the sanitized session id")
    from backend.rag.ingestion import sanitize_id
    ok("/" not in sanitize_id("../../x") and "\\" not in sanitize_id("..\\..\\x"),
       "the sanitizer removes every separator")


# ── E5 ───────────────────────────────────────────────────────────────────────
def t_narrative_retry_gets_more_room():
    print("\nE5. a truncated narrative retries ONCE with a larger budget")
    from backend.rag import repo_narrative as RN
    from backend.llm import router as RT

    budgets = []

    class _Router:
        def cached_complete(self, prompt, cache_context="", task="deep",
                            max_tokens=0, system=""):
            budgets.append(max_tokens)
            RT._set_truncated(len(budgets) == 1)   # first answer is cut off
            return "Some narrative text that was cut off mid-sen"

    out = RN.generate_narrative(
        {"documents": {"jir.pdf": {"doc_type": "JIR", "fields": {}}},
         "doc_types": {"jir.pdf": "JIR"}, "by_field": {}},
        {"insured": "M/s. Test", "date_of_loss": "01-01-2026"},
        _Router(), cache_bundle="DOCS", keys={"cause_of_loss"},
        only_missing=False)
    RT._set_truncated(False)

    ok(len(budgets) == 2, f"exactly one retry ({len(budgets)} call(s) made)")
    ok(len(budgets) == 2 and budgets[1] > budgets[0],
       f"the retry asks for MORE room ({budgets[0]} -> "
       f"{budgets[1] if len(budgets) > 1 else '-'})")
    ok(bool((out.get("fields") or {}).get("cause_of_loss")),
       "the completed retry is what gets written")


# ── E6 ───────────────────────────────────────────────────────────────────────
def t_chat_fanout_is_one_embedding_request():
    print("\nE6. the chat fan-out costs ONE embedding request")
    from backend.rag import query_engine as QE

    batches = []

    class _Embed:
        def get_text_embedding_batch(self, texts, **kw):
            batches.append(list(texts))
            return [[0.0, 0.1] for _ in texts]
        def get_query_embedding(self, q):
            return self.get_text_embedding_batch([q])[0]

    class _Pt:
        def __init__(self):
            self.payload = {"text": "chunk body", "file_name": "a.pdf", "page": 2}
            self.score = 0.9

    class _Resp:
        points = [_Pt()]

    class _Client:
        def get_collections(self):
            class _C:
                name = "case_x"
            return type("R", (), {"collections": [_C()]})()
        def query_points(self, **kw):
            return _Resp()

    _re, _rc = QE.get_embedding_model, QE.get_qdrant_client
    QE.get_embedding_model = lambda: _Embed()
    QE.get_qdrant_client = lambda: _Client()
    _mode = os.environ.get("LLM_MODE")
    os.environ["LLM_MODE"] = "cloud"
    try:
        ctx = QE._retrieve_context("case_x", "what is in 9.4 and the surcharge",
                                   top_k=5, subsection_nums=["9.4", "17.6"],
                                   related_terms=["surcharge", "interest", "due date"])
    finally:
        QE.get_embedding_model, QE.get_qdrant_client = _re, _rc
        if _mode is None:
            os.environ.pop("LLM_MODE", None)
        else:
            os.environ["LLM_MODE"] = _mode

    ok(len(batches) == 1,
       f"one embedding request for the whole fan-out (was up to 5; got {len(batches)})")
    ok(len(batches) == 1 and len(batches[0]) == 5,
       "all five query variants travelled in that one request")
    ok("chunk body" in ctx, "the context is still built from the hits")


# ── E7 ───────────────────────────────────────────────────────────────────────
def t_qdrant_health_probe_is_throttled():
    print("\nE7. the Qdrant health probe is throttled, not per call")
    from backend.vectordb import qdrant_manager as QM

    probes = [0]

    class _C:
        def get_collections(self):
            probes[0] += 1
            return type("R", (), {"collections": []})()
        def close(self):
            pass

    _saved, _sh = QM._CLIENT, QM._last_health
    QM._CLIENT = _C()
    QM._last_health = time.monotonic()
    try:
        for _ in range(10):
            QM.get_qdrant_client()
        ok(probes[0] == 0, f"10 client lookups inside the window = 0 probes "
                           f"(was 10; got {probes[0]})")
        QM._last_health = time.monotonic() - (QM._HEALTH_TTL + 1)
        QM.get_qdrant_client()
        ok(probes[0] == 1, "the probe still runs once the window expires")
    finally:
        QM._CLIENT, QM._last_health = _saved, _sh


# ── E8 / E9 ──────────────────────────────────────────────────────────────────
def t_plan_reuses_prefixes():
    print("\nE8/E9. build_plan reuses the prefixes; the field menu is built once")
    from backend.rag import case_orchestrator as CO
    from backend.rag import doc_repo as DR

    pages = [("jir.pdf", 1, "Joint Inspection Report. Date of survey 01-01-2026. " * 50),
             ("policy.pdf", 1, "Policy Schedule. Sum Insured 5,00,00,000. " * 50)]
    built = [0]
    _real = DR._build_cache_bundle

    def _counted(*a, **k):
        built[0] += 1
        return _real(*a, **k)

    DR._build_cache_bundle = _counted
    try:
        CO.build_plan(pages, doc_types={"jir.pdf": "JIR", "policy.pdf": "POLICY"},
                      xref="XREF", bundle="BUNDLE")
        ok(built[0] == 0, "the 600k-char bundle is NOT rebuilt when handed in")
        CO.build_plan(pages, doc_types={"jir.pdf": "JIR", "policy.pdf": "POLICY"})
        ok(built[0] == 1, "it is still built when the caller does not supply it")
    finally:
        DR._build_cache_bundle = _real

    ok(DR._field_menu_block() is DR._field_menu_block(),
       "the ~17k-char field menu is built once and reused")


# ── E10 ──────────────────────────────────────────────────────────────────────
def t_case_list_is_cached():
    print("\nE10. the website case list is fetched once per TTL")
    from backend.api import case_api as CA

    hits = [0]

    class _R:
        status_code = 200
        def raise_for_status(self):
            pass
        def json(self):
            hits[0] += 1
            return [{"caseId": 1, "jobNumber": "AKG/DL/26-27/00155",
                     "insurerName": "Test Insurance Limited"}]

    _real = CA.http_requests.get
    CA.http_requests.get = lambda *a, **k: _R()
    CA._cases_cache["rows"], CA._cases_cache["ts"] = [], 0.0
    try:
        CA._fetch_all_cases()
        CA._fetch_all_cases()
        CA._fetch_all_cases()
        ok(hits[0] == 1, f"three reads, one HTTP fetch (got {hits[0]})")
        cid = CA._resolve_case_id("AKG/DL/26-27/00155")
        CA._find_dashboard_case(cid)
        ok(hits[0] == 1, "a full lookup (resolve + insurer name) adds no fetch")
    finally:
        CA.http_requests.get = _real
        CA._cases_cache["rows"], CA._cases_cache["ts"] = [], 0.0


# ── E11 ──────────────────────────────────────────────────────────────────────
def t_digital_page_is_not_rotated():
    print("\nE11. a digital page is never auto-rotated")
    from backend.ocr import engine as ENG
    from backend.ocr import native_pdf as NP
    old_routing = NP.inspect_pdf_routing

    rotations = [0]
    _rot, _plumb, _scan = ENG._auto_rotate, ENG._plumber_page, ENG._scanned_page_set

    def _count_rot(img):
        rotations[0] += 1
        return img

    good = ("The insured property is described in the schedule below. " * 20)
    ENG._auto_rotate = _count_rot
    ENG._plumber_page = lambda p, i: good
    ENG._scanned_page_set = lambda p: set()
    NP.inspect_pdf_routing = lambda p: {'pages': [{'route': 'NATIVE_ACCEPTED', 'native_text': good}]}
    try:
        idx, text, method = ENG._process_page("x.pdf", 0, object(), 1, "d")
        ok(rotations[0] == 0,
           "the digital fast path costs no rotation (5 Tesseract calls saved)")
        ok(text == good and method == "native_pdf",
           "and it still returns the pdfplumber text")

        # A scanned page must STILL be rotated before OCR reads the image.
        ENG._scanned_page_set = lambda p: {0}
        NP.inspect_pdf_routing = lambda p: {'pages': [{'route': 'OCR_REQUIRED'}]}
        _mode = os.environ.get("LLM_MODE")
        os.environ["LLM_MODE"] = "local"
        ENG._tesseract_ocr = lambda img: ("", 0.0)
        try:
            if ENG.CV2_OK:
                ENG._process_page("x.pdf", 0, object(), 1, "d")
                ok(rotations[0] == 1, "a scanned page IS still rotated")
            else:
                ok(True, "cv2 unavailable — rotation is off entirely (skipped)")
        finally:
            if _mode is None:
                os.environ.pop("LLM_MODE", None)
            else:
                os.environ["LLM_MODE"] = _mode
    finally:
        ENG._auto_rotate, ENG._plumber_page = _rot, _plumb
        ENG._scanned_page_set = _scan
        NP.inspect_pdf_routing = old_routing


# ── E12 ──────────────────────────────────────────────────────────────────────
def t_plumber_opens_once():
    print("\nE12. pdfplumber opens a document once, not once per page")
    from backend.ocr import engine as ENG
    if not ENG.PLUMBER_OK:
        ok(True, "pdfplumber unavailable — skipped")
        return

    d = tempfile.mkdtemp(prefix="plumb_")
    pdf = os.path.join(d, "doc.pdf")
    try:
        from pypdf import PdfWriter as _W
        w = _W()
        for _ in range(8):
            w.add_blank_page(width=300, height=300)
        with open(pdf, "wb") as fh:
            w.write(fh)
    except Exception as e:
        ok(False, f"could not build the fixture PDF ({e})")
        return

    opens = [0]
    _real = ENG.pdfplumber.open

    def _counted(path, *a, **k):
        opens[0] += 1
        return _real(path, *a, **k)

    ENG.pdfplumber.open = _counted
    ENG._plumber_memo.clear()
    try:
        for i in range(8):
            ENG._plumber_page(pdf, i)
        ok(opens[0] == 1, f"8 pages, 1 open (was 8; got {opens[0]})")
        ok(ENG._plumber_page(pdf, 99) == "", "an out-of-range page is empty, not an error")
    finally:
        ENG.pdfplumber.open = _real
        ENG._plumber_memo.clear()


# ── E13 ──────────────────────────────────────────────────────────────────────
def t_partial_save_is_throttled():
    print("\nE13. the mid-run partial cache write is time-throttled")
    from backend.ocr import engine as ENG
    src = io.open(ENG.__file__, encoding="utf-8").read()
    ok("_PARTIAL_SAVE_EVERY_S" in src and "_last_partial[0]" in src,
       "the batch loop guards _save_partial with an elapsed-time check")
    ok(ENG._PARTIAL_SAVE_EVERY_S > 0, "the interval is a positive number of seconds")


# ── E14 / E15 / E16 ──────────────────────────────────────────────────────────
def t_embeddings_retry_and_report():
    print("\nE14/E15/E16. embeddings retry, report their spend, and never truncate")
    import urllib.error
    import urllib.request
    from backend.rag import embedding_factory as EF
    from backend.llm import router as RT

    # E16 — split, not truncate.
    long_txt = "word " * 40000
    pieces = EF._split_to_input_limit(long_txt)
    ok(len(pieces) > 1, "a long text is split into pieces")
    ok(sum(len(p) for p in pieces) >= len(long_txt),
       "the pieces cover the WHOLE text (overlap, no truncation)")
    ok(EF._split_to_input_limit("short") == ["short"],
       "a normal chunk is untouched")

    attempts = [0]

    class _Body:
        def read(self):
            return json.dumps({
                "data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(2)],
                "usage": {"prompt_tokens": 1234},
            }).encode()
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def _flaky(req, timeout=0):
        attempts[0] += 1
        if attempts[0] == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "rate", {}, None)
        return _Body()

    before = RT.get_llm_stats()["total"]["calls"]
    _real_open, _real_sleep = urllib.request.urlopen, time.sleep
    # The spend counter and the per-case ledger are REAL files. This check must
    # not move the installation's budget, so both are redirected at a temp dir
    # for the duration.
    import pathlib
    _tmp = tempfile.mkdtemp(prefix="spend_")
    _real_spend_file, _real_ledger = RT._SPEND_FILE, RT._LEDGER_DIR
    RT._SPEND_FILE = pathlib.Path(_tmp) / "credit_spend.json"
    RT._LEDGER_DIR = pathlib.Path(_tmp) / "llm_ledger"
    urllib.request.urlopen = _flaky
    time.sleep = lambda s: None
    try:
        m = EF._OpenAIEmbedding()
        vecs = m._call(["a", "b"])
    finally:
        urllib.request.urlopen = _real_open
        time.sleep = _real_sleep
        RT._SPEND_FILE, RT._LEDGER_DIR = _real_spend_file, _real_ledger

    ok(attempts[0] == 2, f"a 429 is retried, not fatal ({attempts[0]} attempt(s))")
    ok(len(vecs) == 2, "and the batch still returns one vector per input")
    after = RT.get_llm_stats()
    ok(after["total"]["calls"] > before,
       "the embedding call reaches the telemetry counters")
    ok(after["by_task"].get("embed", {}).get("tokens_in", 0) >= 1234,
       "its tokens are attributed to the 'embed' task (budget can see it)")


# ── E17 ──────────────────────────────────────────────────────────────────────
def t_two_uploads_report_done_once():
    print("\nE17. two concurrent uploads for one case finish only once")
    from backend.api import upload as U

    sid = "case_two_uploads"
    started = threading.Event()
    release = threading.Event()
    seen_mid = {}

    class _Pipe:
        def __init__(self, _s):
            pass
        def set_report_prefetch(self, p):
            pass
        def ingest_files(self, paths, progress_cb=None):
            if not started.is_set():
                started.set()
                release.wait(timeout=5)
            return {"success": paths, "failed": [], "chunks": 1, "elapsed_s": 0.1}

    _real_pipe, _real_save = U.IngestionPipeline, U.save_message
    _real_thread = threading.Thread
    U.IngestionPipeline = _Pipe
    U.save_message = lambda *a, **k: None
    # _run_ingestion ends by starting a DAEMON thread that runs the real
    # auto-summary and the real report prefetch — against the real provider,
    # after this function has returned. Switch both off for the duration, or a
    # test of the upload refcount quietly starts a whole pipeline run.
    _envs = {k: os.environ.get(k) for k in
             ("REPORT_PREFETCH_ENABLED", "AUTO_SUMMARY_ENABLED")}
    os.environ["REPORT_PREFETCH_ENABLED"] = "false"
    os.environ["AUTO_SUMMARY_ENABLED"] = "false"
    try:
        U._active.pop(sid, None)
        U._progress.pop(sid, None)
        slow = threading.Thread(target=U._run_ingestion, args=(sid, ["a.pdf"], ["a.pdf"]))
        slow.start()
        started.wait(timeout=5)
        fast = threading.Thread(target=U._run_ingestion, args=(sid, ["b.pdf"], ["b.pdf"]))
        fast.start()
        fast.join(timeout=5)
        seen_mid["phase"] = (U._progress.get(sid) or {}).get("phase")
        seen_mid["active"] = U._active.get(sid, 0)
        release.set()
        slow.join(timeout=5)
    finally:
        U.IngestionPipeline, U.save_message = _real_pipe, _real_save
        threading.Thread = _real_thread
        for _k, _v in _envs.items():
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v
        # _upload_dir() makedirs the case folder, and GET /workspaces lists
        # directories — an empty test case would show up as a real one.
        import shutil as _sh
        time.sleep(0.2)                      # let the daemon thread settle
        _sh.rmtree(os.path.join(_ROOT, "storage", "uploads", sid),
                   ignore_errors=True)

    ok(seen_mid["phase"] != "done",
       f"the still-running case is not reported done (phase={seen_mid['phase']})")
    ok(seen_mid["active"] >= 1, "the refcount still shows an ingestion in flight")
    ok((U._progress.get(sid) or {}).get("phase") == "done",
       "it reports done once the last ingestion ends")
    ok(U._active.get(sid, 0) == 0, "and the active entry is dropped, not leaked")
    U._progress.pop(sid, None)


# ── E18 ──────────────────────────────────────────────────────────────────────
def t_regarding_keeps_its_policy_sentence():
    print("\nE18. the Report Builder's Regarding box carries the policy sentence")
    import ast
    import backend.api.report as R

    raw = {"affected_item_name": "1x ABB 1 MW Solar Inverter",
           "cause_of_loss_short": "fire", "date_of_loss": "31-08-2026",
           "type_of_policy": "Industrial All Risk Policy",
           "policy_no": "OG-27-2405-4056-00000132"}
    full = R._with_regarding_full(raw).get("_regarding_full", "")
    ok("The risk was covered under" in full,
       "the composed value carries the deterministic closing sentence")
    ok("<b>" in full and "OG-27-2405-4056-00000132" in full,
       "…with the policy name + number in the report's only bold span")

    # The renderer prints an override VERBATIM, so seeding the box with this
    # exact text is what puts the sentence back into the report.
    ok(R._compose_regarding_v2(raw, "") == full,
       "the builder is seeded by the SAME composer both renderers use")

    src = io.open(os.path.join(_ROOT, "frontend", "views", "report", "header.py"),
                  encoding="utf-8").read()
    tree = ast.parse(src)
    seeds = [n for n in ast.walk(tree)
             if isinstance(n, ast.Constant) and n.value == "_regarding_full"]
    ok(bool(seeds), "the header view reads _regarding_full")
    ok(src.index('"_regarding_full"') < src.index('"_regarding_line"'),
       "and prefers it over the AI lead sentence alone")


def main():
    print("=" * 70)
    print("E-pass efficiency + correctness fixes — offline, zero provider cost")
    print("=" * 70)
    for fn in (t_sarvam_page_alignment, t_session_dir_resolution,
               t_repo_write_is_atomic, t_snapshot_name_is_not_a_path,
               t_narrative_retry_gets_more_room,
               t_chat_fanout_is_one_embedding_request,
               t_qdrant_health_probe_is_throttled, t_plan_reuses_prefixes,
               t_case_list_is_cached, t_digital_page_is_not_rotated,
               t_plumber_opens_once, t_partial_save_is_throttled,
               t_embeddings_retry_and_report, t_two_uploads_report_done_once,
               t_regarding_keeps_its_policy_sentence):
        try:
            fn()
        except Exception as e:
            import traceback
            CHECKS[0] += 1
            CHECKS[1] += 1
            print(f"  FAIL  {fn.__name__} raised {type(e).__name__}: {e}")
            traceback.print_exc()
    print("\n" + "=" * 70)
    print(f"{CHECKS[0]} checks, {CHECKS[1]} failed")
    print("=" * 70)
    return 1 if CHECKS[1] else 0


if __name__ == "__main__":
    sys.exit(main())
