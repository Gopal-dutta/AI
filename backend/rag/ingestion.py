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
from typing import Any, Dict, List, Optional, Tuple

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
# derived from the ONE capability registry (document_capabilities): upload gate, extractor
# and registry can never disagree
from backend.rag.document_capabilities import admitted_extensions as _admitted
ALLOWED_EXTENSIONS = _admitted()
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


# ── The case's document inventory: which uploaded files are ACTIVE evidence ──────
# Each file's ingestion leaves a record in .ingestion_meta.json["files"][name]:
#   {status: pending | indexed | failed, indexed, sha256, size, uploaded_at, error}
# A report reads only ACTIVE documents: on disk and not recorded as pending (its
# ingestion has not finished -- or was interrupted) or failed. A record from before
# these statuses existed ({"indexed": true}) and a file with no record are active, as
# they always were. A removed or superseded file is moved out of the folder.
INACTIVE_STATUSES = ("pending", "failed")
_SHA_MEMO: Dict[Tuple[str, int, int], str] = {}
_SHA_LOCK = threading.Lock()


def file_sha256(path: str) -> str:
    """The file's content hash, memoised on (path, size, mtime) -- the Builder's read
    path compares inventories on every poll."""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
    with _SHA_LOCK:
        hit = _SHA_MEMO.get(key)
    if hit:
        return hit
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    digest = h.hexdigest()
    with _SHA_LOCK:
        if len(_SHA_MEMO) > 4096:
            _SHA_MEMO.clear()
        _SHA_MEMO[key] = digest
    return digest


def _now_iso() -> str:
    from datetime import datetime
    return datetime.utcnow().isoformat(timespec="seconds")


def is_document_file(name: str) -> bool:
    """An uploaded document (never the case's own metadata / API record)."""
    return (Path(name).suffix.lower() in ALLOWED_EXTENSIONS
            and not str(name).startswith((".", "_")))


def document_records(session_id: str) -> Dict[str, Dict[str, Any]]:
    """{file name: ingestion record} for the case (a copy; legacy records as stored).
    A read: never creates the case folder."""
    path = os.path.join(session_upload_dir(session_id), _META_FILENAME)
    with _META_RMW_LOCK:
        try:
            with open(path, encoding="utf-8") as f:
                files = (json.load(f) or {}).get("files") or {}
        except (OSError, ValueError):
            files = {}
    return {k: dict(v) for k, v in files.items() if isinstance(v, dict)}


def active_documents(session_id: str, with_hash: bool = True) -> List[Dict[str, Any]]:
    """[{name, path, sha256, record}] of every document a report may read, in name
    order: on disk, an allowed type, and not pending / failed by its ingestion. Read
    only: never creates the folder, never writes the meta. `with_hash=False`: the
    names alone (sha256 ''), no file is read."""
    folder = session_upload_dir(session_id)
    if not os.path.isdir(folder):
        return []
    recs = document_records(session_id)
    out = []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not (os.path.isfile(path) and is_document_file(name)):
            continue
        rec = recs.get(name) or {}
        if str(rec.get("status") or "") in INACTIVE_STATUSES:
            continue
        out.append({"name": name, "path": path, "sha256": file_sha256(path) if with_hash else "", "record": rec})
    return out


def inactive_documents(session_id: str) -> List[Dict[str, Any]]:
    """[{name, status, error}] -- documents on disk a report does NOT read, and why."""
    folder = session_upload_dir(session_id)
    out = []
    for name, rec in sorted(document_records(session_id).items()):
        if (str(rec.get("status") or "") in INACTIVE_STATUSES
                and os.path.isfile(os.path.join(folder, name))):
            out.append({"name": name, "status": rec.get("status"), "error": str(rec.get("error") or "")})
    return out


def inventory_of(docs: List[Dict[str, Any]]) -> Dict[str, str]:
    """{name: sha256} -- the evidence inventory a derived state is built from."""
    return {d["name"]: d["sha256"] for d in docs}


def inventory_digest(inventory: Dict[str, str]) -> str:
    """One hash of the documents' CONTENTS (names excluded: a renamed copy is the same
    evidence, a duplicate copy is no new evidence)."""
    import hashlib
    return hashlib.sha256("\n".join(sorted(set((inventory or {}).values()))).encode()).hexdigest()


def inventory_changes(before: Optional[Dict[str, str]], after: Dict[str, str]) -> Dict[str, List[str]]:
    """{added, removed, replaced} between two inventories by document NAME ({} when
    `before` is unknown) -- the report names its documents, so a renamed copy is a change
    too (its facts are then reused: doc_repo's content-keyed record)."""
    if not isinstance(before, dict):
        return {}
    return {"added": sorted(n for n in after if n not in before),
            "removed": sorted(n for n in before if n not in after),
            "replaced": sorted(n for n in after if n in before and before[n] != after[n])}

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
            'raw_ocr_text': p.get('raw_ocr_text', p['text']),
            'verification_status': p.get('verification_status', 'OCR_TRANSCRIPTION_UNVERIFIED'),
            'source_quality_flags': result.get('source_quality_flags', [])})
            for p in result['pages'] if p['text'].strip()]

    if ext == ".txt":
        try:
            with open(file_path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            return [Document(text=text, metadata={"file_name": filename, "page": 1,
                "source_quality_flags": ['SOURCE_ENCODING_UNCERTAIN'] if '\ufffd' in text else []})] if text.strip() else []
        except Exception as e:
            log.error(f"TXT read failed {filename}: {e}")
            raise ValueError(f'SOURCE_UNREADABLE: TXT {filename}') from e

    if ext == ".csv":
        # The ONE CSV reader (docint.loader.read_csv): quoted commas / line breaks kept, rows joined
        # with the same " | " cell join as XLSX / DOCX tables, so downstream label readers see one shape.
        try:
            from backend.docint.loader import read_csv
            r = read_csv(file_path)
            return [Document(text=r["text"], metadata={"file_name": filename, "page": 1,
                "csv_delimiter": r["delimiter"], "source_encoding": r["encoding"],
                "source_quality_flags": list(r["flags"])})] if r["text"].strip() else []
        except Exception as e:
            log.warning(f"CSV parse failed {filename}: {e}")
            raise ValueError(f'SOURCE_UNREADABLE: CSV {filename}') from e

    if ext == ".docx":
        try:
            from docx import Document as DocxDoc
            doc   = DocxDoc(file_path)
            from docx.table import Table
            from docx.text.paragraph import Paragraph
            parts = []
            for element in doc.element.body.iterchildren():
                if element.tag.endswith('}p'):
                    text = Paragraph(element, doc).text.strip()
                    if text:
                        parts.append(text)
                elif element.tag.endswith('}tbl'):
                    for row in Table(element, doc).rows:
                        cells = [c.text.strip() for c in row.cells]
                        if any(cells):
                            parts.append(" | ".join(cells))
            text = "\n".join(parts)
            return [Document(text=text, metadata={"file_name": filename, "page": 1})] if text.strip() else []
        except Exception as e:
            log.warning(f"DOCX parse failed {filename}: {e}")
            raise ValueError(f'SOURCE_UNREADABLE: DOCX {filename}') from e

    if ext == ".xlsx":
        # Stock statements, claim bills and quotations arrive as spreadsheets.
        # One sheet becomes one page so a cited value keeps a location, and the
        # rows are written as the same " | " cell join the DOCX tables use, so
        # every label regex downstream sees the flattened markup it expects.
        try:
            import openpyxl
            wb   = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
            formula_wb = openpyxl.load_workbook(file_path, data_only=False, read_only=True)
            docs = []
            for n, ws in enumerate(wb.worksheets, start=1):
                lines = [f"[Sheet: {ws.title}]"]
                unresolved = []
                formula_rows = formula_wb[ws.title].iter_rows()
                for row, formula_row in zip(ws.iter_rows(values_only=True), formula_rows):
                    cells = [str(c).strip() if c is not None else "" for c in row]
                    for column, source_cell in enumerate(formula_row):
                        if source_cell.data_type == 'f' and row[column] is None:
                            unresolved.append(source_cell.coordinate)
                            cells[column] = '[FORMULA_REQUIRES_CONFIRMATION: %s]' % source_cell.value
                    if any(cells):
                        lines.append(" | ".join(cells))
                if len(lines) > 1:
                    docs.append(Document(text="\n".join(lines),
                                         metadata={"file_name": filename, "page": n,
                                                   "sheet": ws.title, "sheet_state": ws.sheet_state}))
                    docs[-1].metadata['source_quality_flags'] = ['FORMULA_REQUIRES_CONFIRMATION'] if unresolved else []
                    docs[-1].metadata['unresolved_formula_cells'] = unresolved
            wb.close()
            formula_wb.close()
            return docs
        except Exception as e:
            log.warning(f"XLSX parse failed {filename}: {e}")
            raise ValueError(f'SOURCE_UNREADABLE: XLSX {filename}') from e

    if ext in IMAGE_EXTENSIONS:
        try:
            from backend.ocr.engine import extract_image_text
            text = extract_image_text(file_path)
            if not text.strip():
                raise ValueError('OCR_REQUIRED: no image transcription')
            return [Document(text=text, metadata={"file_name": filename, "page": 1,
                    'raw_ocr_text': text, 'verification_status': 'OCR_TRANSCRIPTION_UNVERIFIED'})]
        except Exception as e:
            log.error(f"Image OCR failed {filename}: {e}")
            raise ValueError(f'SOURCE_UNREADABLE: image {filename}') from e

    if ext == ".pdf":
        return _extract_pdf_documents(file_path, filename)

    raise ValueError(f'SOURCE_UNSUPPORTED: {ext or "no extension"}')

def _extract_pdf_documents(file_path: str, filename: str) -> List[Document]:
    """One page-routing decision for ingestion and report extraction."""
    from backend.ocr.native_pdf import inspect_pdf_routing
    routing = inspect_pdf_routing(file_path)
    if routing['sarvam_pages_required'] == 0:
        pages = [dict(p, text=p['native_text'], method='native_pdf') for p in routing['pages']]
    else:
        from backend.ocr.engine import extract_pdf_text
        result = extract_pdf_text(file_path)
        pages = result.get('pages') or []
    docs = []
    unread = [p['page'] for p in routing['pages']
              if not any(q.get('page') == p['page'] and str(q.get('text') or '').strip() for q in pages)]
    for page in pages:
        text = str(page.get('text') or '').strip()
        if not text:
            continue
        number = page['page']
        docs.append(Document(text=f"[Page {number} of {filename}]\n\n{text}", metadata={
            'file_name': filename, 'file_path': file_path, 'page': number,
            'page_label': str(number), 'source': filename, 'chars': len(text),
            'method': page.get('method', 'ocr_engine'), 'source_hash': routing['source_hash'],
            'raw_ocr_text': page.get('raw_ocr_text', text),
            'verification_status': page.get('verification_status', 'NATIVE_ACCEPTED' if page.get('method') == 'native_pdf' else 'OCR_TRANSCRIPTION_UNVERIFIED'),
            'source_quality_flags': ['SOURCE_PAGES_UNREAD'] if unread else [], 'unread_pages': unread,
            'quality_state': 'NATIVE_ACCEPTED' if page.get('method') == 'native_pdf' else 'OCR_TRANSCRIPTION',
        }))
    if not docs and routing['total_pages']:
        raise ValueError('SOURCE_UNREADABLE: no accepted page transcription')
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

        # Chunker numbers its input sequence. It must not renumber physical
        # pages when blank/unreadable pages were excluded before chunking.
        page_meta_map = {i+1: doc.metadata for i, doc in enumerate(fdocs)}
        nodes = chunks_to_text_nodes(chunks, base_metadata=base_meta)

        for node in nodes:
            page_no = node.metadata.get("page", 1)
            src_meta = page_meta_map.get(page_no, {})
            node.metadata['page'] = src_meta.get('page', page_no)
            node.metadata['page_label'] = str(node.metadata['page'])
            for key in ('source_hash', 'ocr_job_id', 'verification_status', 'source_quality_flags'):
                if key in src_meta:
                    node.metadata[key] = src_meta[key]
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

    def set_file_records(self, updates: Dict[str, Optional[Dict[str, Any]]]) -> None:
        """Merge per-file ingestion records under the meta lock: each named file's record
        is updated (its sha256 / upload time kept), never replaced wholesale; None drops it."""
        with _META_RMW_LOCK:
            meta = self._load_meta()
            files = meta.get("files") if isinstance(meta.get("files"), dict) else {}
            for name, rec in (updates or {}).items():
                if rec is None:
                    files.pop(name, None)
                    continue
                cur = files.get(name) if isinstance(files.get(name), dict) else {}
                files[name] = dict(cur, **rec)
            meta["files"] = files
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
                # each file's outcome, as on the local path (a pending record is never evidence)
                self.set_file_records({os.path.basename(f): {"indexed": True, "status": "indexed", "error": ""}
                                       for f in file_paths})
                return {"success": file_paths, "failed": [], "chunks": 0, "elapsed_s": time.time() - t0, "nyaai_job": job_id}
            except Exception as e:
                log.error(f"NYAAI ingest failed: {e}")
                self.set_file_records({os.path.basename(f): {"indexed": False, "status": "failed",
                                                             "error": str(e)[:300] or type(e).__name__}
                                       for f in file_paths})
                return {"success": [], "failed": file_paths, "chunks": 0, "elapsed_s": time.time() - t0, "error": str(e)}

        # 2. LOCAL / HYBRID MODE
        success, failed = [], []
        all_docs = []
        profiles: Dict[str, Dict] = {}
        errors: Dict[str, str] = {}

        def _process_file(fp: str):
            fname = os.path.basename(fp)
            try:
                docs = _extract_text_from_file(fp)
                if not docs:
                    errors[fname] = "no text could be read from the document"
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
                errors[fname] = str(e)[:300] or type(e).__name__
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
                    errors.setdefault(_name, str(e)[:300] or type(e).__name__)
                    _done_n += 1
                    _pb("reading", _done_n, len(file_paths), _name)

        # Every file's outcome is recorded with its content hash: a FAILED file is never
        # report evidence (active_documents) and keeps no vectors of an earlier version.
        _sha = {os.path.basename(fp): file_sha256(fp) for fp in file_paths}
        if failed:
            self.set_file_records({f: {"indexed": False, "status": "failed", "sha256": _sha.get(f, ""),
                                       "error": errors.get(f, "the document could not be read")}
                                   for f in failed})
            try:
                from backend.vectordb.qdrant_manager import delete_file_points
                delete_file_points(sanitize_id(self.session_id), failed)
            except Exception as e:
                log.warning("vectors of a failed document not dropped: %s", e)

        if all_docs:
            _pb("chunking", len(file_paths), len(file_paths))
            try:
                chunks = _chunk_documents(all_docs)
                _pb("embedding", 0, len(chunks))
                self._embed_and_store(chunks)
            except Exception as e:
                # nothing of this batch becomes active evidence half-stored
                self.set_file_records({f: {"indexed": False, "status": "failed", "sha256": _sha.get(f, ""),
                                           "error": "indexing failed: %s" % (str(e)[:250] or type(e).__name__)}
                                       for f in success})
                raise
            _pb("finishing", len(chunks), len(chunks))
            _per_file: Dict[str, int] = {}
            for _n in chunks:
                _fn = str((_n.metadata or {}).get("file_name") or "")
                _per_file[_fn] = _per_file.get(_fn, 0) + 1
            self.set_file_records({f: {"indexed": True, "status": "indexed", "sha256": _sha.get(f, ""),
                                       "chunks": _per_file.get(f, 0), "indexed_at": _now_iso(), "error": ""}
                                   for f in success})
            self._merge_meta({"profiles": profiles})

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
        """The case's uploaded documents on disk (never its metadata or API record)."""
        if not os.path.isdir(self.session_dir): return []
        return [f for f in os.listdir(self.session_dir)
                if is_document_file(f) and os.path.isfile(os.path.join(self.session_dir, f))]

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
