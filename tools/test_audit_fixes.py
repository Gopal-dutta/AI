"""tools/test_audit_fixes.py — the forensic-audit fixes, each proven by running it.

Offline. No provider call, no network, no real case touched: every test works in
a temp directory with stubbed collaborators.

Covers:
  A1  local Qdrant held by another process is NEVER wiped
  A2  .ingestion_meta.json survives concurrent writers (atomic + locked)
  A3  a document whose extraction raises is reported as FAILED, not dropped
  A4  local-mode retrieval returns context (4-tuple unpack) and cites it
  A5  the OCR LLM cleaner keeps the part of the page it never sent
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

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CHECKS = [0, 0]


def ok(cond, label):
    CHECKS[0] += 1
    if cond:
        print(f"  PASS  {label}")
    else:
        CHECKS[1] += 1
        print(f"  FAIL  {label}")


# ── A1 ───────────────────────────────────────────────────────────────────────
def t_qdrant_never_wipes_a_locked_db():
    print("\nA1. a locked local Qdrant is never deleted")
    from backend.vectordb import qdrant_manager as QM

    db = tempfile.mkdtemp(prefix="vdb_")
    marker = os.path.join(db, "collection", "case_a", "storage.sqlite")
    os.makedirs(os.path.dirname(marker), exist_ok=True)
    io.open(marker, "w").write("points")

    import qdrant_client as _qc
    real = _qc.QdrantClient

    class _Locked:
        def __init__(self, *a, **k):
            raise RuntimeError(
                "Storage folder %s is already accessed by another instance" % db)

    _qc.QdrantClient = _Locked
    try:
        raised = ""
        try:
            QM._get_or_repair_db(db)
        except RuntimeError as e:
            raised = str(e)
        ok("already open by another process" in raised,
           "a concurrent-access failure raises instead of repairing")
        ok(os.path.exists(marker), "the other case's vectors are still on disk")
    finally:
        _qc.QdrantClient = real


# ── A2 ───────────────────────────────────────────────────────────────────────
def t_meta_survives_concurrent_writers():
    print("\nA2. .ingestion_meta.json survives concurrent writers")
    from backend.rag import ingestion as ING

    tmp = tempfile.mkdtemp(prefix="up_")
    os.environ["UPLOAD_DIR"] = tmp
    p = ING.IngestionPipeline("concurrency_case")

    errors: list = []

    def writer_prefetch(n):
        try:
            for i in range(25):
                p.set_report_prefetch({"status": "ready", "run": n, "i": i,
                                       "fields": {"ref_no": "R/1"}})
        except Exception as e:      # pragma: no cover - the bug being guarded
            errors.append(e)

    def writer_files(n):
        try:
            for i in range(25):
                p._merge_meta({"files": {f"doc_{n}_{i}.pdf": {"indexed": True}}})
        except Exception as e:      # pragma: no cover
            errors.append(e)

    threads = ([threading.Thread(target=writer_prefetch, args=(n,)) for n in range(3)]
               + [threading.Thread(target=writer_files, args=(n,)) for n in range(3)])
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    ok(not errors, "no writer raised")
    raw = io.open(p.meta_path, encoding="utf-8").read()
    try:
        blob = json.loads(raw)
        parsed = True
    except Exception:
        blob, parsed = {}, False
    ok(parsed, "the file on disk is still valid JSON")
    ok(bool(blob.get("report_prefetch")), "the prefetch blob survived")
    ok(len(blob.get("files") or {}) == 75,
       "every file row survived (no lost update): %d" % len(blob.get("files") or {}))
    # the temp write must not leave litter behind
    ok(not [f for f in os.listdir(p.session_dir) if f.endswith(".tmp")],
       "no temp files left behind")


# ── A3 ───────────────────────────────────────────────────────────────────────
def t_failed_document_is_reported():
    print("\nA3. a document that raises is reported as failed")
    from backend.rag import ingestion as ING

    tmp = tempfile.mkdtemp(prefix="up2_")
    os.environ["UPLOAD_DIR"] = tmp
    good = os.path.join(tmp, "good.txt")
    bad = os.path.join(tmp, "bad.txt")
    io.open(good, "w", encoding="utf-8").write("a readable page of text " * 20)
    io.open(bad, "w", encoding="utf-8").write("x")

    real_extract = ING._extract_text_from_file

    def _boom(path):
        if os.path.basename(path) == "bad.txt":
            raise MemoryError("simulated reader crash")
        return real_extract(path)

    real_chunk, real_embed = ING._chunk_documents, ING.IngestionPipeline._embed_and_store
    ING._extract_text_from_file = _boom
    ING._chunk_documents = lambda docs: []
    ING.IngestionPipeline._embed_and_store = lambda self, nodes: None
    try:
        res = ING.IngestionPipeline("fail_case").ingest_files([good, bad])
    finally:
        ING._extract_text_from_file = real_extract
        ING._chunk_documents = real_chunk
        ING.IngestionPipeline._embed_and_store = real_embed

    seen = set(res.get("success", [])) | set(res.get("failed", []))
    ok("bad.txt" in set(res.get("failed", [])),
       "the crashing document is named in `failed`")
    ok(seen == {"good.txt", "bad.txt"},
       "every uploaded document is accounted for: %s" % sorted(seen))


# ── A4 ───────────────────────────────────────────────────────────────────────
def t_local_retrieval_returns_context():
    print("\nA4. local-mode retrieval returns context and cites it")
    from backend.rag import query_engine as QE

    class _Node:
        def __init__(self, text, page, fname):
            self.score = 0.9
            self.metadata = {"page": page, "file_name": fname}
            self._t = text

        def get_content(self):
            return self._t

    class _Retriever:
        def __init__(self, index=None, similarity_top_k=4):
            pass

        def retrieve(self, q):
            return [_Node("the sum insured is Rs. 1,00,00,000", 3, "Policy.pdf")]

    prev_mode = os.environ.get("LLM_MODE")
    os.environ["LLM_MODE"] = "local"
    real_idx, real_ret = QE._get_or_build_index, QE.VectorIndexRetriever
    real_fuse = QE.fuse_candidates
    QE._get_or_build_index = lambda sid: object()
    QE.VectorIndexRetriever = _Retriever
    QE.fuse_candidates = lambda **kw: []
    try:
        sink: list = []
        ctx = QE._retrieve_context("case_x", "sum insured", top_k=4, sink=sink)
    finally:
        QE._get_or_build_index, QE.VectorIndexRetriever = real_idx, real_ret
        QE.fuse_candidates = real_fuse
        if prev_mode is None:
            os.environ.pop("LLM_MODE", None)
        else:
            os.environ["LLM_MODE"] = prev_mode

    ok("1,00,00,000" in ctx, "the retrieved chunk reaches the context")
    ok(bool(sink) and sink[0]["file"] == "Policy.pdf",
       "the chunk that built the context is citable")


# ── A5 ───────────────────────────────────────────────────────────────────────
def t_ocr_cleaner_keeps_the_untouched_tail():
    print("\nA5. the OCR cleaner never drops the part of the page it did not send")
    from backend.ocr import engine as OE
    from backend.llm import router as R

    cap = OE._CLEAN_INPUT_CHARS
    page = ("garbled scanned line with numbers 1,234 " * 200)[:cap + 2500]
    ok(len(page) > cap, "the fixture page is longer than one cleaner window")

    sent = {}

    class _Router:
        def complete(self, prompt, task="deep", max_tokens=2048, system=""):
            sent["prompt"] = prompt
            # a plausible "cleaned" rewrite of exactly what it was given
            return page[:cap].replace("garbled", "cleaned")

    real_get = R.get_router
    prev_mode = os.environ.get("LLM_MODE")
    os.environ["LLM_MODE"] = "cloud"
    R.get_router = lambda: _Router()
    try:
        out = OE._llm_clean_ocr_text(page, 1)
    finally:
        R.get_router = real_get
        if prev_mode is None:
            os.environ.pop("LLM_MODE", None)
        else:
            os.environ["LLM_MODE"] = prev_mode

    ok("cleaned" in out, "the cleaned window is used (the call is not wasted)")
    ok(len(out) >= len(page) - 5,
       "the whole page survives: %d chars in, %d out" % (len(page), len(out)))
    ok(out.endswith(page[-40:]), "the tail is re-attached verbatim")


for fn in (t_qdrant_never_wipes_a_locked_db,
           t_meta_survives_concurrent_writers,
           t_failed_document_is_reported,
           t_local_retrieval_returns_context,
           t_ocr_cleaner_keeps_the_untouched_tail):
    fn()

print("\n" + "=" * 70)
print(f"{CHECKS[0]} checks, {CHECKS[1]} failed")
print("=" * 70)
sys.exit(1 if CHECKS[1] else 0)
