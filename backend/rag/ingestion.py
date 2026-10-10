# ingestion.py

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import requests
import concurrent.futures
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

from llama_index.core import Settings, StorageContext, VectorStoreIndex
from llama_index.core.schema import Document, TextNode

from backend.env_loader import load_project_env
from backend.rag.document_intelligence import profile_document, llm_enrich_fields
from backend.rag.embedding_factory import get_embedding_model
from backend.vectordb.qdrant_manager import get_qdrant_client, reset_client

load_project_env()
log = logging.getLogger(__name__)

# --- NYAAI API HELPERS ---
def nyaai_api_headers():
    api_key = os.getenv("NYAAI_API_KEY")
    return {"x-api-key": api_key} if api_key else {}

def nyaai_api_base():
    return os.getenv("NYAAI_BASE_URL", "https://api.nyaai.com")

def use_nyaai():
    return os.getenv("USE_NYAAI", "false").lower() == "true"

def nyaai_mode():
    return os.getenv("NYAAI_MODE", "approve").lower()

def nyaai_ingest(files: list[str]) -> dict:
    url = f"{nyaai_api_base()}/api/v1/ingest"
    files_payload = [("files", (os.path.basename(f), open(f, "rb"))) for f in files]
    resp = requests.post(url, headers=nyaai_api_headers(), files=files_payload)
    resp.raise_for_status()
    return resp.json()

def nyaai_check_job(job_id: str) -> dict:
    url = f"{nyaai_api_base()}/api/v1/jobs/{job_id}"
    resp = requests.get(url, headers=nyaai_api_headers())
    resp.raise_for_status()
    return resp.json()

def nyaai_query(question, document_ids=None, file=None):
    url = f"{nyaai_api_base()}/api/v1/query"
    data = {"question": question}
    files_payload = None
    if document_ids:
        data["document_ids"] = document_ids
    if file:
        files_payload = {"file": (os.path.basename(file), open(file, "rb"))}
    resp = requests.post(url, headers=nyaai_api_headers(), data=data, files=files_payload)
    resp.raise_for_status()
    return resp.json()

PROJECT_ROOT       = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".txt", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
IMAGE_EXTENSIONS   = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
_META_FILENAME     = ".ingestion_meta.json"
_PAGE_BREAK        = "--- PAGE BREAK ---"
# One re-entrant lock for the whole read-modify-write cycle on
# .ingestion_meta.json. Three threads write it (ingestion task, prefetch
# daemon, refresh endpoint) and a lost update there discards the prefetch
# blob or every document profile.
_META_RMW_LOCK = threading.RLock()
_META_LOCK = _META_RMW_LOCK

def sanitize_id(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_\-]", "_", name)[:50].strip("_") or "workspace"


def session_upload_dir(session_id: str) -> str:
    """Absolute path of one case's upload folder. Read-only: never creates it.

    The ONE place that maps a case id to its folder. Several readers built this
    path by hand as `os.path.join(os.getenv("UPLOAD_DIR"), session_id)`, which
    is wrong twice over: the folder is named `sanitize_id(session_id)` (so a
    case ref carrying '/' pointed at a path that does not exist and the scan
    silently found nothing), and UPLOAD_DIR is relative by default, so the
    result depended on the process's working directory. It is also the
    directory-traversal guard for a session id that arrives from a request.
    """
    base = os.getenv("UPLOAD_DIR", "./storage/uploads")
    if not os.path.isabs(base):
        base = os.path.join(PROJECT_ROOT, base)
    return os.path.join(base, sanitize_id(session_id))

# ── Local Text Extractors ───────────────────────────────────────────────────────
def _extract_text_from_file(file_path: str) -> List[Document]:
    ext      = Path(file_path).suffix.lower()
    filename = os.path.basename(file_path)
    from backend.ocr.sarvam_doc_ai import selected, extract_document
    if selected() and (ext == '.pdf' or ext in IMAGE_EXTENSIONS):
        # One canonical strict source path, before any legacy cloud fallback.
        result = extract_document(file_path)
        return [Document(text=p['text'], metadata={
            'file_name': filename, 'source': filename, 'file_path': file_path,
            'page': p['page'], 'page_label': str(p['page']), 'method': p['method'],
            'source_hash': p['source_hash'], 'ocr_job_id': p['job_id'],
            'source_quality_flags': result.get('source_quality_flags', [])})
            for p in result['pages'] if p['text'].strip()]

    if ext == ".txt":
        try:
            with open(file_path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            return [Document(text=text, metadata={"file_name": filename, "page": 1})] if text.strip() else []
        except Exception as e:
            log.error(f"TXT read failed {filename}: {e}")
            return []

    if ext == ".docx":
        try:
            from docx import Document as DocxDoc
            doc   = DocxDoc(file_path)
            parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        parts.append(" | ".join(cells))
            text = "\n".join(parts)
            return [Document(text=text, metadata={"file_name": filename, "page": 1})] if text.strip() else []
        except Exception as e:
            log.warning(f"DOCX parse failed {filename}: {e}")
            return []

    if ext == ".xlsx":
        # Stock statements, claim bills and quotations arrive as spreadsheets.
        # One sheet becomes one page so a cited value keeps a location, and the
        # rows are written as the same " | " cell join the DOCX tables use, so
        # every label regex downstream sees the flattened markup it expects.
        try:
            import openpyxl
            wb   = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
            docs = []
            for n, ws in enumerate(wb.worksheets, start=1):
                lines = [f"[Sheet: {ws.title}]"]
                for row in ws.iter_rows(values_only=True):
                    cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
                    if cells:
                        lines.append(" | ".join(cells))
                if len(lines) > 1:
                    docs.append(Document(text="\n".join(lines),
                                         metadata={"file_name": filename, "page": n}))
            wb.close()
            return docs
        except Exception as e:
            log.warning(f"XLSX parse failed {filename}: {e}")
            return []

    if ext in IMAGE_EXTENSIONS:
        try:
            from backend.ocr.engine import extract_image_text
            text = extract_image_text(file_path)
            return [Document(text=text, metadata={"file_name": filename, "page": 1})] if text.strip() else []
        except Exception as e:
            log.error(f"Image OCR failed {filename}: {e}")
            return []

    if ext == ".pdf":
        return _extract_pdf_documents(file_path, filename)

    return []

def _extract_pdf_documents(file_path: str, filename: str) -> List[Document]:
    docs: List[Document] = []
    # SPEED FIX: Use SYNC router directly — no asyncio.run() overhead.
    # route_and_extract_sync uses PyMuPDF (instant for digital PDFs with tables).
    # Unstructured.io is REMOVED from routing — it was causing 5-10min delays.
    # A scanned page carries the scanner app's own (garbage) OCR as an
    # invisible text layer, so the fast PyMuPDF router happily calls it
    # "digital" and real OCR never runs — the chat index then answers from
    # nonsense. Route any PDF containing a full-page scan straight to the OCR
    # engine; only genuinely digital PDFs take the fast path.
    try:
        from backend.ocr.engine import _scanned_page_set
        _has_scan = bool(_scanned_page_set(file_path))
    except Exception:
        _has_scan = False

    try:
        if _has_scan:
            raise RuntimeError("scanned pdf — OCR engine path")
        with open(file_path, "rb") as f:
            raw_content = f.read()

        from backend.rag.document_router import route_and_extract_sync, _PAGE_BREAK as PB
        text, method_str = route_and_extract_sync(raw_content, filename)

        if text and text.strip():
            raw_pages = text.split(PB)
            for idx, page_text in enumerate(raw_pages, start=1):
                page_text = page_text.strip()
                if not page_text:
                    continue
                docs.append(Document(
                    text=f"[Page {idx} of {filename}]\n\n{page_text}",
                    metadata={
                        "file_name":  filename,
                        "file_path":  file_path,
                        "page":       idx,
                        "page_label": str(idx),
                        "source":     filename,
                        "chars":      len(page_text),
                        "method":     method_str,
                    },
                ))
            if docs:
                log.info(f"Extracted {len(docs)} pages from {filename} via {method_str}")
                return docs

    except Exception as e:
        log.debug(f"Sync router failed for {filename}: {e} — falling back to OCR engine")

    result = {}
    try:
        from backend.ocr.engine import extract_pdf_text
        result = extract_pdf_text(file_path)
    except Exception as e:
        log.warning(f"OCR engine failed for {filename}: {e}")

    pages = result.get("pages", [])
    if isinstance(pages, list):
        for page_data in pages:
            if not isinstance(page_data, dict):
                continue
            text     = (page_data.get("text") or "").strip()
            page_num = page_data.get("page", 1)
            if not text:
                continue
            docs.append(Document(
                text=f"[Page {page_num} of {filename}]\n\n{text}",
                metadata={
                    "file_name":  filename,
                    "file_path":  file_path,
                    "page":       page_num,
                    "page_label": str(page_num),
                    "source":     filename,
                    "chars":      len(text),
                    "method":     page_data.get("method", "ocr_engine"),
                },
            ))

    if not docs:
        try:
            from pypdf import PdfReader
            reader = PdfReader(file_path, strict=False)
            for idx, page in enumerate(reader.pages, start=1):
                try:
                    text = (page.extract_text() or "").strip()
                except Exception:
                    text = ""
                if len(text) > 20:
                    docs.append(Document(
                        text=f"[Page {idx} of {filename}]\n\n{text}",
                        metadata={
                            "file_name":  filename,
                            "file_path":  file_path,
                            "page":       idx,
                            "page_label": str(idx),
                            "source":     filename,
                            "method":     "pypdf_fallback",
                        },
                    ))
        except Exception as e:
            pass

    return docs

def _page_is_truncated(text: str) -> bool:
    """
    Detect if a page's text is cut off mid-sentence, mid-list, or mid-clause.
    This happens when legal/financial content spans across page boundaries.
    e.g. Page 29 ends: "...and\n  ii)  amount claimed by Buyer, if any, from the WPD..."
    and Page 30 starts: "surcharge will be applicable on day to day basis."
    """
    stripped = text.strip()
    if not stripped:
        return False
    # Last non-empty line
    last_line = ""
    for line in reversed(stripped.splitlines()):
        if line.strip():
            last_line = line.strip()
            break
    if not last_line:
        return False
    # Common truncation signals at end of page
    if re.search(r"\band\s*$|\bor\s*$|,\s*$|:\s*$|;\s*$", last_line, re.IGNORECASE):
        return True
    # Ends with a numbered/lettered list item marker (more items expected)
    if re.search(r"\b(?:i|ii|iii|iv|v)\)\s*$", last_line, re.IGNORECASE):
        return True
    # Ends mid-sentence (no terminating punctuation and not a heading)
    if (not last_line.endswith((".", "!", "?", '"', "'"))
            and len(last_line.split()) > 3
            and not re.match(r"^(?:page|section|article|\d+\.)", last_line, re.IGNORECASE)):
        return True
    return False


def _page_starts_as_continuation(text: str) -> bool:
    """
    Detect if a page starts mid-sentence (continuation from previous page).
    e.g. "surcharge will be applicable on day to day basis."
    starts with lowercase = continuation.
    """
    stripped = text.strip()
    if not stripped:
        return False
    # First non-empty line
    first_line = ""
    for line in stripped.splitlines():
        if line.strip():
            first_line = line.strip()
            break
    if not first_line:
        return False
    # Starts with lowercase letter = continuation sentence
    if first_line and first_line[0].islower():
        return True
    # Starts with a page number header like "WPD-ISTS... Page 29 of 61" — skip
    if re.match(r"(?:WPD|page\s+\d+|\d+\s+of\s+\d+)", first_line, re.IGNORECASE):
        return False
    return False


def _chunk_documents(docs: List[Document]) -> List[TextNode]:
    from backend.rag.intelligent_chunking import intelligent_chunk_pages, chunks_to_text_nodes

    file_groups: Dict[str, List[Document]] = {}
    for doc in docs:
        fname = doc.metadata.get("file_name", "unknown")
        file_groups.setdefault(fname, []).append(doc)

    all_nodes: List[TextNode] = []

    for fname, fdocs in file_groups.items():
        fdocs.sort(key=lambda d: d.metadata.get("page", 0))

        raw_pages: List[str] = []
        for doc in fdocs:
            text = doc.text
            text = re.sub(r"^\[Page \d+ of .+?\]\s*\n*", "", text).strip()
            raw_pages.append(text)

        # BUG 3 FIX: Stitch cross-page content
        # If page N is truncated AND page N+1 starts as a continuation,
        # prepend the trailing paragraph of page N into page N+1 context
        # so the chunk containing the continuation also has its beginning.
        pages: List[str] = []
        for i, page_text in enumerate(raw_pages):
            if (i > 0
                    and _page_is_truncated(raw_pages[i - 1])
                    and _page_starts_as_continuation(page_text)):
                # Find the last paragraph of the previous page (trailing content)
                prev_paragraphs = [p.strip() for p in
                                   re.split(r'\n\s*\n', raw_pages[i - 1]) if p.strip()]
                if prev_paragraphs:
                    trailing = prev_paragraphs[-1]
                    # Prepend trailing para from prev page as context bridge
                    pages.append(f"{trailing}\n\n{page_text}")
                else:
                    pages.append(page_text)
            else:
                pages.append(page_text)

        base_meta = {
            "file_name": fname,
            "source":    fname,
        }
        if fdocs:
            base_meta["file_path"] = fdocs[0].metadata.get("file_path", "")

        chunks = intelligent_chunk_pages(
            pages,
            document_id=fname,
            max_words=int(os.getenv("RAG_CHUNK_MAX_WORDS", "350")),
            min_chunk_size=30,
            respect_clauses=True,
        )

        if not chunks:
            for doc in fdocs:
                node = TextNode(text=doc.text, metadata=dict(doc.metadata))
                node.metadata["section_type"] = "GENERAL"
                all_nodes.append(node)
            continue

        page_meta_map = {doc.metadata.get("page", i+1): doc.metadata for i, doc in enumerate(fdocs)}
        nodes = chunks_to_text_nodes(chunks, base_metadata=base_meta)

        for node in nodes:
            page_no = node.metadata.get("page", 1)
            src_meta = page_meta_map.get(page_no, {})
            if "method" in src_meta and "method" not in node.metadata:
                node.metadata["method"] = src_meta["method"]
            if "chars" in src_meta:
                node.metadata["source_chars"] = src_meta["chars"]

        all_nodes.extend(nodes)

    return all_nodes

# ── Pipeline Class ──────────────────────────────────────────────────────────────

class IngestionPipeline:
    def __init__(self, session_id: str):
        # P0-5: session_id reaches this from path parameters; sanitize before
        # it becomes a filesystem path. upload.py._upload_dir already applies
        # sanitize_id, so existing session directories keep the same names.
        self.session_id  = sanitize_id(session_id)
        self.upload_dir  = self._resolve(os.getenv("UPLOAD_DIR", "./storage/uploads"))
        self.session_dir = os.path.join(self.upload_dir, self.session_id)
        self.meta_path   = os.path.join(self.session_dir, _META_FILENAME)
        os.makedirs(self.session_dir, exist_ok=True)

    def _resolve(self, path: str) -> str:
        return path if os.path.isabs(path) else os.path.abspath(os.path.join(PROJECT_ROOT, path))

    def _load_meta(self) -> Dict:
        # Under the same lock as the write: on Windows os.replace() fails with
        # "Access is denied" while any other handle on the target is open, so an
        # unsynchronised reader silently made the concurrent write disappear.
        with _META_RMW_LOCK:
            if os.path.exists(self.meta_path):
                try:
                    with open(self.meta_path, encoding="utf-8") as f:
                        return json.load(f)
                except Exception: pass
            return {"files": {}, "profiles": {}}

    def _merge_meta(self, updates: Dict[str, Any]) -> None:
        """Re-read, merge the given top-level dict keys, write — all under one
        lock. Holding a snapshot across a long ingestion and writing it back at
        the end discarded whatever the prefetch thread stored meanwhile."""
        with _META_RMW_LOCK:
            meta = self._load_meta()
            for k, v in (updates or {}).items():
                if isinstance(v, dict) and isinstance(meta.get(k), dict):
                    meta[k].update(v)
                else:
                    meta[k] = v
            self._save_meta(meta)

    def _save_meta(self, meta: Dict) -> None:
        """Write the case metadata atomically.

        This file holds the report_prefetch blob and the document profiles, and
        it is written from three places on different threads (the ingestion
        background task, the prefetch daemon, the refresh endpoint). A plain
        open("w") truncates first, so a crash or an interleaved write left
        invalid JSON — and _load_meta swallows that and returns an EMPTY case,
        silently discarding the prefetch result and every profile.
        """
        tmp = None
        try:
            with _META_LOCK:
                fd, tmp = tempfile.mkstemp(dir=self.session_dir,
                                           prefix=".meta_", suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(meta, f, ensure_ascii=False, indent=2)
                os.replace(tmp, self.meta_path)
                tmp = None
        except Exception as e:
            log.warning(f"Meta save failed: {e}")
            if tmp and os.path.exists(tmp):
                try: os.remove(tmp)
                except Exception: pass

    def ingest_files(self, file_paths: List[str], progress_cb=None) -> Dict:
        # Ingestion's own provider spend — per-page OCR cleanup and table
        # formatting — was attributed to NO case at all, because nothing here
        # ever opened a case_scope. It is roughly half of what a case costs and
        # it was missing from every per-case figure the product reported.
        from backend.llm.router import case_scope as _ing_scope
        with _ing_scope(self.session_id, "ingest"):
            from backend import strict_runtime as SR
            SR.checkpoint()
            if use_nyaai():
                SR.fail("STRICT_UNMETERED_PROVIDER_UNSUPPORTED")
            result = self._ingest_files_inner(file_paths, progress_cb)
            SR.checkpoint()
            return result

    def _ingest_files_inner(self, file_paths: List[str], progress_cb=None) -> Dict:
        t0 = time.time()

        def _pb(phase, done=0, total=0, current=""):
            """Report live progress to the API layer. Never breaks ingestion."""
            if progress_cb is None:
                return
            try:
                progress_cb(phase=phase, done=done, total=total, current=current)
            except Exception:
                pass
        _pb("reading", 0, len(file_paths))
        meta = self._load_meta()
        
        # 1. PURE NYAAI MODE (Decline)
        if use_nyaai() and nyaai_mode() == "decline":
            log.info("Sending full documents to Nyaai API...")
            try:
                resp = nyaai_ingest(file_paths)
                job_id = resp.get("job_id")
                
                # Poll job status
                while True:
                    job_status = nyaai_check_job(job_id)
                    if job_status.get("status") in ["completed", "failed"]:
                        break
                    time.sleep(2)
                
                doc_ids = resp.get("document_ids", [])
                meta["nyaai_document_ids"] = meta.get("nyaai_document_ids", []) + doc_ids
                self._save_meta(meta)
                
                return {"success": file_paths, "failed": [], "chunks": 0, "elapsed_s": time.time() - t0, "nyaai_job": job_id}
            except Exception as e:
                log.error(f"NYAAI ingest failed: {e}")
                return {"success": [], "failed": file_paths, "chunks": 0, "elapsed_s": time.time() - t0, "error": str(e)}

        # 2. LOCAL / HYBRID MODE
        success, failed = [], []
        all_docs = []
        profiles: Dict[str, Dict] = {}

        def _process_file(fp: str):
            fname = os.path.basename(fp)
            try:
                docs = _extract_text_from_file(fp)
                if not docs:
                    return fname, [], None

                raw_text  = "\n\n".join(d.text for d in docs)
                full_text = raw_text

                # NLP cleaning
                try:
                    from backend.nlp.nlp_pipeline import clean_ocr_text
                    cleaned = clean_ocr_text(raw_text)
                    if len(cleaned) > 50:
                        full_text = cleaned
                        for d in docs:
                            c = clean_ocr_text(d.text)
                            if len(c) > 20: d.text = c
                except Exception:
                    pass

                # Profile
                try:
                    profile = profile_document(full_text, fname)
                    if not isinstance(profile, dict):
                        profile = {"doc_type": "GENERAL", "fields": {}, "summary": str(profile), "filename": fname}
                except Exception:
                    profile = {"doc_type": "GENERAL", "fields": {}, "summary": "", "filename": fname}

                # NLP Enrichment (spaCy NER + KeyBERT) — heavy and only feeds
                # the auto-summary, NOT report generation. Skipped by default
                # (LIGHT_INGEST=true) to cut indexing time. Set LIGHT_INGEST=
                # false to restore the old behaviour.
                _light = os.getenv("LIGHT_INGEST", "true").lower() == "true"
                if not _light:
                    try:
                        from backend.nlp.nlp_pipeline import run_nlp_pipeline, build_nlp_enhanced_summary
                        nlp = run_nlp_pipeline(full_text, profile.get("fields",{}), profile.get("doc_type", "GENERAL"), fname)
                        profile["fields"]   = nlp["enriched_fields"]
                        profile["entities"] = nlp["entities"]
                        profile["summary"]  = build_nlp_enhanced_summary(full_text, profile.get("doc_type", "GENERAL"), profile["fields"], nlp["entities"], [kw for kw, _ in nlp["keywords"][:8]])
                    except Exception:
                        pass

                # LLM Field Fallback — a per-file Haiku/Ollama call during
                # ingestion. Redundant under the repo pipeline (which extracts
                # fields at report time) and adds latency+cost to every upload.
                # Skipped under LIGHT_INGEST.
                if not _light and len(profile.get("fields", {})) < 4:
                    try:
                        first_pages_text = "\n\n".join(
                            d.text for d in docs[:2]  # Only first 2 pages
                        )
                        enriched = llm_enrich_fields(first_pages_text, profile.get("fields", {}), profile.get("doc_type", "GENERAL"))
                        if isinstance(enriched, dict): profile["fields"] = enriched
                    except Exception:
                        pass

                return fname, docs, profile

            except Exception as e:
                log.error(f"Local extract failed {fname}: {e}")
                return fname, [], None

        workers = min(4, max(1, len(file_paths)))
        _done_n = 0
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = [(fp, ex.submit(_process_file, fp)) for fp in file_paths]
            for fp, fut in futures:
                # The document this future belongs to is tracked here: a future
                # that raises or times out used to land in NEITHER success nor
                # failed, so the user was told "N files indexed" with no mention
                # that one of them was never read.
                _name = os.path.basename(fp)
                try:
                    fname, docs, profile = fut.result(timeout=1800)
                    if docs:
                        all_docs.extend(docs)
                        if profile: profiles[fname] = profile
                        success.append(fname)
                    else:
                        failed.append(fname)
                    _done_n += 1
                    _pb("reading", _done_n, len(file_paths), fname)
                except Exception as e:
                    log.error("ingest failed for %s: %s", _name, e)
                    failed.append(_name)
                    _done_n += 1
                    _pb("reading", _done_n, len(file_paths), _name)

        if all_docs:
            _pb("chunking", len(file_paths), len(file_paths))
            chunks = _chunk_documents(all_docs)
            _pb("embedding", 0, len(chunks))
            self._embed_and_store(chunks)
            _pb("finishing", len(chunks), len(chunks))
            self._merge_meta({
                "files": {f: {"indexed": True} for f in success},
                "profiles": profiles,
            })
            
            try:
                from backend.rag.query_engine import invalidate_index_cache
                invalidate_index_cache(self.session_id)
                # The BM25 corpus is a second, independent copy of the chunks.
                from backend.rag.hybrid_retrieval import invalidate_lexical_cache
                invalidate_lexical_cache(sanitize_id(self.session_id))
            except Exception:
                pass

            return {"success": success, "failed": failed, "chunks": len(chunks), "elapsed_s": time.time() - t0}
            
        return {"success": [], "failed": failed, "chunks": 0, "elapsed_s": time.time() - t0}

    def _embed_and_store(self, nodes: List[TextNode]) -> None:
        embed_model = get_embedding_model()
        collection  = sanitize_id(self.session_id)

        # U-15: a re-uploaded document produces new chunk texts and therefore
        # new point ids, so the upsert cannot overwrite its predecessor — the
        # superseded version kept answering chat next to the corrected one.
        # Drop this file's prior points first. Only the files being stored are
        # touched, so nothing else in the case is re-embedded.
        try:
            from backend.vectordb.qdrant_manager import delete_file_points
            delete_file_points(collection,
                               [n.metadata.get("file_name") for n in nodes])
        except Exception as e:
            log.warning(f"stale-vector cleanup skipped: {e}")

        if os.getenv("LLM_MODE","local").lower() == "cloud":
            # ─── Cloud mode: OpenAI batch embed → direct Qdrant upsert ──────
            from backend.vectordb.qdrant_manager import ensure_collection
            from qdrant_client.models import PointStruct
            import uuid as _uuid
            ensure_collection(collection)
            qclient    = get_qdrant_client()
            texts      = [n.text for n in nodes]
            log.info(f"Cloud embed: {len(texts)} chunks via OpenAI text-embedding-3-large")
            embeddings = embed_model.get_text_embedding_batch(texts)
            points = []
            for i, (node, vec) in enumerate(zip(nodes, embeddings)):
                pid = str(_uuid.uuid5(_uuid.NAMESPACE_DNS, node.node_id or f"{collection}_{i}"))
                points.append(PointStruct(
                    id=pid, vector=vec,
                    payload={**node.metadata, "text": node.text, "node_id": node.node_id or pid}))
            for i in range(0, len(points), 100):
                qclient.upsert(collection_name=collection, points=points[i:i+100])
            log.info(f"Stored {len(points)} vectors in Qdrant '{collection}'")
            return

        # ─── Local mode: original llama_index path (unchanged) ───────────────
        Settings.embed_model = embed_model
        Settings.chunk_size  = int(os.getenv("RAG_CHUNK_SIZE", "1200"))
        from llama_index.vector_stores.qdrant import QdrantVectorStore
        qclient      = get_qdrant_client()
        vector_store = QdrantVectorStore(client=qclient, collection_name=collection)
        storage_ctx  = StorageContext.from_defaults(vector_store=vector_store)
        VectorStoreIndex(nodes=nodes, storage_context=storage_ctx, show_progress=False)

    def get_profiles(self) -> Dict:
        return self._load_meta().get("profiles", {})

    def get_file_list(self) -> List[str]:
        if not os.path.isdir(self.session_dir): return []
        return [f for f in os.listdir(self.session_dir) if f != _META_FILENAME and os.path.isfile(os.path.join(self.session_dir, f))]

    @staticmethod
    def _prefetch_profile(profile: str = "Engineering") -> str:
        """Stable, storage-safe identity for department-specific prefetches."""
        return re.sub(r"[^a-z0-9_-]", "_", str(profile or "Engineering").strip().lower()) or "engineering"

    def get_report_prefetch(self, profile: str = "Engineering") -> Dict[str, Any]:
        """The persisted prefetch blob, minus any DERIVED value an older
        version of the selection rules produced.

        One choke point: every reader of the prefetch (the Report Builder, the
        report API, both renderers through it) comes through here, so a field
        whose meaning a code change altered cannot survive as a stale value.
        The blob on disk is left alone — a re-extraction rebuilds it from the
        same documents, with no re-OCR and no re-embedding.
        """
        meta = self._load_meta()
        key = self._prefetch_profile(profile)
        pf = (meta.get("report_prefetches", {}) or {}).get(key)
        if not isinstance(pf, dict):
            # Read a pre-profile cache only when it positively identifies as
            # this profile.  An old unlabelled cache is deliberately not
            # reusable: treating it as Fire or Engineering would reintroduce
            # cross-department extraction reuse.
            legacy = meta.get("report_prefetch", {})
            if (isinstance(legacy, dict)
                    and self._prefetch_profile(legacy.get("department", "")) == key):
                pf = legacy
            else:
                pf = {}
        try:
            from backend.rag.derived_version import drop_stale
            if isinstance(pf, dict) and isinstance(pf.get("fields"), dict):
                fields = dict(pf["fields"])
                fields, n = drop_stale(fields)
                if n:
                    log.warning("prefetch for %s carries %d derived value(s) "
                                "from an older algorithm version - dropped",
                                self.session_id, n)
                    pf = dict(pf, fields=fields)
        except Exception as e:
            log.debug("derived-version check skipped: %s", e)
        return pf

    def set_report_prefetch(self, payload: Dict[str, Any], profile: str = "Engineering") -> None:
        # Read-modify-write under one lock: a concurrent ingestion writing
        # meta["files"] from a snapshot taken before this call would otherwise
        # drop the prefetch blob (and vice versa).
        key = self._prefetch_profile(profile)
        # Keep the legacy slot for older diagnostics, but all production
        # readers below pass a profile and therefore never use it blindly.
        # Pass just this profile into the locked merge; reading the whole map
        # before acquiring that lock could otherwise overwrite another profile
        # that completed concurrently.
        self._merge_meta({"report_prefetches": {key: payload},
                          "report_prefetch": payload})
