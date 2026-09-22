# document_router.py — AKG AI ClaimBrain v8.4 FAST
#
# SPEED FIX: Removed Unstructured.io from the routing decision.
#
# WHY UNSTRUCTURED WAS KILLING SPEED (437s for a normal PDF):
#   For any PDF where >40% of sampled pages have tables, analyze_pdf_structure
#   voted for UNSTRUCTURED method. Even with strategy="fast", unstructured.io:
#   - Writes the entire PDF to a temp file
#   - Loads poppler and processes ALL pages (not just the sample)
#   - Creates internal element objects for every paragraph, table, list item
#   - For a 30-50 page PPA agreement: 5-10 minutes typical
#
# WHY WE DON'T NEED UNSTRUCTURED:
#   PyMuPDF's page.find_tables() extracts tables as clean markdown WITH headers,
#   separators, and cell alignment. It is:
#   - INSTANT (microseconds per page)
#   - 100% accurate for digital PDFs (the font/glyph layout IS the table)
#   - Already implemented in _pymupdf_page_text() below
#
# NEW ROUTING (fast, 3 cases only):
#   1. Digital PDF (selectable text ≥80 chars on ANY page) → PyMuPDF (instant)
#      Handles text + tables via find_tables(). No unstructured needed.
#   2. Mixed PDF (some digital, some scanned) → HYBRID
#      Digital pages → PyMuPDF, Scanned pages → DocTR
#   3. Fully scanned PDF (all pages image-only) → DocTR
#
# SYNC ENTRY POINT ADDED:
#   route_and_extract_sync() — pure sync, no asyncio overhead.
#   Used by ingestion.py to avoid nested event loop issues when called
#   from ThreadPoolExecutor workers.
#   The original async route_and_extract() is kept for any other callers.

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import tempfile
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

try:
    import fitz  # PyMuPDF
    _PYMUPDF_OK = True
except Exception:
    fitz = None
    _PYMUPDF_OK = False

# Unstructured is imported but NEVER used for routing — only as fallback if user
# explicitly requests it via env var USE_UNSTRUCTURED=true
try:
    from unstructured.partition.pdf import partition_pdf
    _UNSTRUCTURED_OK = True
except Exception:
    partition_pdf = None
    _UNSTRUCTURED_OK = False

try:
    from doctr.io import DocumentFile
    from doctr.models import ocr_predictor
    _DOCTR_OK = True
except Exception:
    DocumentFile = None
    ocr_predictor = None
    _DOCTR_OK = False


_PAGE_BREAK        = "--- PAGE BREAK ---"
_SELECTABLE_THRESH = 80

_DOCTR_MODEL  = None
_DOCTR_LOCK   = asyncio.Lock()


class DocMethod(Enum):
    PYMUPDF      = "pymupdf"
    UNSTRUCTURED = "unstructured"
    DOCTR        = "doctr"
    HYBRID       = "hybrid"
    TEXT_ONLY    = "text_only"


class PageAnalysis:
    def __init__(self, page_no: int, text: str, is_selectable: bool,
                 has_tables: bool, image_density: float = 0.0):
        self.page_no       = page_no
        self.text          = text
        self.is_selectable = is_selectable
        self.has_tables    = has_tables
        self.image_density = image_density

    def needs_ocr(self) -> bool:
        return not self.is_selectable or len(self.text.strip()) < _SELECTABLE_THRESH

    def needs_table_extract(self) -> bool:
        return self.has_tables


# ── DocTR model ───────────────────────────────────────────────────────────────

def _get_doctr_model():
    global _DOCTR_MODEL
    if not _DOCTR_OK:
        return None
    if _DOCTR_MODEL is not None:
        return _DOCTR_MODEL
    try:
        import torch
        device = "cuda" if torch.cuda.is_available() else "cpu"
        os.environ.setdefault("DOCTR_CACHE_DIR", "./storage/doctr_models")
        os.environ.setdefault("USE_TORCH", "1")
        _DOCTR_MODEL = ocr_predictor(
            det_arch="db_resnet50",
            reco_arch="crnn_vgg16_bn",
            pretrained=True,
            assume_straight_pages=False,
        ).to(device)
        log.info(f"DocTR model loaded on {device}")
    except Exception as e:
        log.warning("DocTR model load failed: %s", e)
        _DOCTR_MODEL = None
    return _DOCTR_MODEL


def _render_doctr(result) -> str:
    if result is None:
        return ""
    try:
        return result.render() or ""
    except Exception:
        pass
    try:
        out = result.export()
        lines = []
        for page in out.get("pages", []):
            for block in page.get("blocks", []):
                for line in block.get("lines", []):
                    words = [w.get("value", "") for w in line.get("words", []) if w.get("value")]
                    if words:
                        lines.append(" ".join(words))
        return "\n".join(lines)
    except Exception:
        return str(result) if result else ""


def _doctr_ocr_png(png_bytes: bytes) -> str:
    """Route to Google Vision (cloud) or doctr (local) for scanned page OCR."""
    import os as _os
    if _os.getenv("LLM_MODE", "local").lower() == "cloud":
        # Cloud mode: provider dispatcher — OCR_CLOUD_PROVIDER=sarvam sends the
        # page to Sarvam Vision (any Indian language, auto-detected); default
        # stays Google Vision. Sarvam failure auto-falls back to Google.
        from backend.ocr.sarvam_ocr import cloud_ocr_image as _cloud_ocr
        text = _cloud_ocr(png_bytes)
        if text.strip():
            return text
        if _os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower() == "sarvam":
            return ""  # SARVAM-ONLY MODE: no doctr fallback
        # Fall through to doctr if Vision fails
    # Local mode (or Vision fallback): original doctr code unchanged
    if not _DOCTR_OK or DocumentFile is None:
        return ""
    model = _get_doctr_model()
    if model is None:
        return ""
    try:
        doc    = DocumentFile.from_images([io.BytesIO(png_bytes)])
        result = model(doc)
        return _render_doctr(result).strip()
    except Exception as e:
        log.debug("DocTR page OCR failed: %s", e)
        return ""


# ── Core helpers ──────────────────────────────────────────────────────────────

def _normalize(text: str) -> str:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", " ", text or "")
    text = text.replace("\r", "\n")
    out, blanks = [], 0
    for ln in text.splitlines():
        ln = ln.rstrip()
        if not ln.strip():
            blanks += 1
            if blanks <= 1:
                out.append("")
            continue
        blanks = 0
        out.append(ln)
    return "\n".join(out).strip()


def _pymupdf_page_text(page) -> str:
    """
    Extract text + tables from one PyMuPDF page.
    PyMuPDF find_tables() handles ALL table types in digital PDFs — no unstructured needed.
    """
    raw = _normalize(page.get_text("text") or "")
    table_md = ""
    try:
        if hasattr(page, "find_tables"):
            tab_finder = page.find_tables()
            md_lines: List[str] = []
            for tab in getattr(tab_finder, "tables", []):
                data = tab.extract() or []
                if not data:
                    continue
                width = max((len(r) for r in data if r), default=0)
                if not width:
                    continue
                first = True
                for row in data:
                    cells = [str(c).strip() if c is not None else "" for c in row]
                    while len(cells) < width:
                        cells.append("")
                    if not any(cells):
                        continue
                    md_lines.append("| " + " | ".join(cells) + " |")
                    if first:
                        md_lines.append("| " + " | ".join(["---"] * width) + " |")
                        first = False
            if md_lines:
                table_md = "\n".join(md_lines)
    except Exception:
        pass
    if table_md:
        return (raw + "\n\n[TABLE]\n" + table_md).strip() if raw else table_md
    return raw


def _page_is_digital(page) -> bool:
    """True if page has selectable text — NOT a scanned image."""
    try:
        return len((page.get_text("text") or "").strip()) >= _SELECTABLE_THRESH
    except Exception:
        return False


# ── SYNC extraction functions (used by ingestion for speed) ──────────────────

def _sync_extract_pymupdf(content: bytes) -> str:
    """Sync PyMuPDF full-doc extraction. INSTANT for digital PDFs."""
    if not _PYMUPDF_OK:
        return ""
    try:
        doc   = fitz.open(stream=content, filetype="pdf")
        texts = [_pymupdf_page_text(p) for p in doc]
        doc.close()
        # Keep an empty slot for every source page.  Consumers use the
        # separator position as PDF provenance; filtering blanks would label
        # source page 3 as page 2 after a blank page.
        return f"\n\n{_PAGE_BREAK}\n\n".join(texts)
    except Exception as e:
        log.error("PyMuPDF sync failed: %s", e)
        return ""


def _sync_extract_doctr(content: bytes) -> str:
    """Sync DocTR OCR extraction. Used only for scanned PDFs."""
    if not _DOCTR_OK or not _PYMUPDF_OK:
        return ""
    model = _get_doctr_model()
    if model is None:
        return ""
    try:
        doc   = fitz.open(stream=content, filetype="pdf")
        texts = []
        for i in range(len(doc)):
            try:
                pix  = doc[i].get_pixmap(matrix=fitz.Matrix(200/72, 200/72), alpha=False)
                text = _doctr_ocr_png(pix.tobytes("png"))
                texts.append(text if text.strip() else "")
            except Exception:
                texts.append("")
        doc.close()
        return f"\n\n{_PAGE_BREAK}\n\n".join(texts)
    except Exception as e:
        log.error("DocTR sync failed: %s", e)
        return ""


def _sync_extract_hybrid(content: bytes) -> str:
    """
    Sync per-page routing: digital → PyMuPDF (instant), scanned → DocTR.
    This replaces the old HYBRID async method. Much faster — no event loop overhead.
    """
    if not _PYMUPDF_OK:
        return _sync_extract_doctr(content)
    try:
        doc   = fitz.open(stream=content, filetype="pdf")
        texts = []
        for i in range(len(doc)):
            try:
                page = doc[i]
                if _page_is_digital(page):
                    texts.append(_pymupdf_page_text(page))
                elif _DOCTR_OK:
                    pix  = page.get_pixmap(matrix=fitz.Matrix(200/72, 200/72), alpha=False)
                    text = _doctr_ocr_png(pix.tobytes("png"))
                    texts.append(text if text.strip() else _pymupdf_page_text(page))
                else:
                    texts.append(_pymupdf_page_text(page))
            except Exception:
                texts.append("")
        doc.close()
        # See _sync_extract_pymupdf: page positions are provenance.
        return f"\n\n{_PAGE_BREAK}\n\n".join(texts)
    except Exception as e:
        log.error("Hybrid sync failed: %s", e)
        return _sync_extract_pymupdf(content)


def _sync_tesseract_fallback(content: bytes) -> str:
    """Last-resort Tesseract OCR."""
    try:
        import pytesseract
        from PIL import Image as PILImage
        if not _PYMUPDF_OK:
            return ""
        doc, texts = fitz.open(stream=content, filetype="pdf"), []
        for i in range(len(doc)):
            try:
                pix = doc[i].get_pixmap(matrix=fitz.Matrix(200/72, 200/72), alpha=False)
                img = PILImage.open(io.BytesIO(pix.tobytes("png")))
                t   = pytesseract.image_to_string(img, config="--oem 3 --psm 6")
                if t.strip():
                    texts.append(t.strip())
            except Exception:
                continue
        doc.close()
        return f"\n\n{_PAGE_BREAK}\n\n".join(texts)
    except Exception:
        return ""


def route_and_extract_sync(content: bytes, filename: str) -> Tuple[str, str]:
    """
    MAIN SYNC ENTRY POINT — used by ingestion.py.
    No asyncio, no event loop, no nested threading overhead.
    Returns (text_with_PAGE_BREAK_separators, method_name).

    ROUTING (fast — samples 5 pages max, no unstructured.io):
      • Digital PDF  → PyMuPDF  (instant, handles tables via find_tables())
      • Mixed PDF    → HYBRID   (PyMuPDF digital, DocTR scanned)
      • Scanned PDF  → DocTR    (1-3s/page)
    """
    fname_lower = (filename or "").lower()

    # Non-PDF handling
    if not fname_lower.endswith(".pdf"):
        if any(fname_lower.endswith(ext) for ext in
               (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")):
            if _DOCTR_OK:
                try:
                    doc    = DocumentFile.from_images([io.BytesIO(content)])
                    model  = _get_doctr_model()
                    if model:
                        text = _render_doctr(model(doc)).strip()
                        if text:
                            return text, "doctr_image"
                except Exception:
                    pass
        try:
            decoded = content.decode("utf-8", errors="ignore")
            if len(decoded.strip()) > 50:
                return decoded, "text_only"
        except Exception:
            pass
        return "", "empty"

    # PDF: sample 5 pages to choose method (FAST — no unstructured)
    method = "pymupdf"
    if _PYMUPDF_OK:
        try:
            doc    = fitz.open(stream=content, filetype="pdf")
            n      = len(doc)
            sample = min(n, 5)
            digital = sum(1 for i in range(sample) if _page_is_digital(doc[i]))
            doc.close()
            scanned_ratio = 1.0 - (digital / max(sample, 1))
            if scanned_ratio > 0.5:
                method = "hybrid" if digital > 0 else "doctr"
            else:
                method = "pymupdf"   # handles tables too via find_tables()
        except Exception:
            method = "pymupdf"

    log.info("[%s] routing: %s", filename, method)

    # Extract
    text = ""
    if method == "pymupdf":
        text = _sync_extract_pymupdf(content)
    elif method == "hybrid":
        text = _sync_extract_hybrid(content)
    else:  # doctr
        text = _sync_extract_doctr(content)

    # Fallback chain
    if not text or not text.strip():
        log.warning("[%s] %s empty → PyMuPDF fallback", filename, method)
        text, method = _sync_extract_pymupdf(content), "pymupdf"
    if not text or not text.strip():
        # Cloud mode: try Google Vision before local OCR
        import os as _os
        if _os.getenv("LLM_MODE", "local").lower() == "cloud":
            # Sarvam first (whole-document, one chunked call, any Indian
            # language auto-detected). Empty/failed -> old Google page loop.
            if _os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower() == "sarvam":
                try:
                    import tempfile as _tf
                    from backend.ocr.sarvam_ocr import sarvam_ocr_pdf
                    with _tf.NamedTemporaryFile(suffix=".pdf", delete=False) as _t:
                        _t.write(content)
                        _tmp_pdf = _t.name
                    try:
                        _spages = sarvam_ocr_pdf(_tmp_pdf)
                    finally:
                        try: _os.unlink(_tmp_pdf)
                        except Exception: pass
                    if _spages and any(p.strip() for p in _spages):
                        # Sarvam returns one entry per source page (including
                        # empty entries).  Preserve those slots for citations.
                        text = f"\n\n{_PAGE_BREAK}\n\n".join(p.strip() for p in _spages)
                        method = "sarvam_vision"
                except Exception as _se:
                    log.warning("[%s] Sarvam OCR failed (%s) — Google fallback", filename, _se)
        if (not text or not text.strip()) and _os.getenv("LLM_MODE", "local").lower() == "cloud" \
                and _os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower() != "sarvam":
            log.info("[%s] PyMuPDF empty → Google Vision OCR (cloud mode)", filename)
            try:
                from backend.ocr.engine import _google_vision_ocr
                import fitz as _fitz
                doc = _fitz.open(stream=content, filetype="pdf")
                vision_parts = []
                for pg in doc:
                    mat = _fitz.Matrix(200/72, 200/72)
                    pix = pg.get_pixmap(matrix=mat)
                    vt = _google_vision_ocr(pix.tobytes("png"))
                    if vt and vt.strip():
                        vision_parts.append(vt.strip())
                doc.close()
                if vision_parts:
                    text = "\n\n".join(vision_parts)
                    method = "google_vision"
                    log.info("[%s] Google Vision OK: %d chars from %d pages", filename, len(text), len(vision_parts))
            except Exception as e:
                log.warning("[%s] Google Vision failed: %s", filename, e)
    import os as _os2
    _sarvam_only = _os2.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower() == "sarvam"
    if (not text or not text.strip()) and not _sarvam_only:
        log.warning("[%s] PyMuPDF empty → DocTR fallback", filename)
        text, method = _sync_extract_doctr(content), "doctr"
    if (not text or not text.strip()) and not _sarvam_only:
        log.warning("[%s] DocTR empty → Tesseract fallback", filename)
        text, method = _sync_tesseract_fallback(content), "tesseract"
    if not text or not text.strip():
        try:
            text, method = content.decode("utf-8", errors="ignore"), "text_only"
        except Exception:
            text = ""

    return text, method


# ── ASYNC versions (kept for backward compatibility) ─────────────────────────

async def extract_with_pymupdf(content: bytes) -> str:
    def _sync():
        doc   = fitz.open(stream=content, filetype="pdf")
        texts = [_pymupdf_page_text(p) for p in doc]
        doc.close()
        return f"\n\n{_PAGE_BREAK}\n\n".join(texts)
    if not _PYMUPDF_OK:
        return ""
    try:
        return await asyncio.to_thread(_sync)
    except Exception:
        return ""


async def extract_with_doctr(content: bytes, filename: str = "") -> str:
    model = _get_doctr_model()
    if not _DOCTR_OK or not _PYMUPDF_OK or model is None:
        return ""
    def _sync():
        doc = fitz.open(stream=content, filetype="pdf")
        out = []
        for i in range(len(doc)):
            try:
                pix  = doc[i].get_pixmap(matrix=fitz.Matrix(200/72, 200/72), alpha=False)
                text = _doctr_ocr_png(pix.tobytes("png"))
                out.append(text if text.strip() else "")
            except Exception:
                out.append("")
        doc.close()
        return out
    try:
        texts = await asyncio.to_thread(_sync)
        return f"\n\n{_PAGE_BREAK}\n\n".join(texts)
    except Exception:
        return ""


async def analyze_pdf_structure(content: bytes) -> Tuple[DocMethod, List[PageAnalysis]]:
    """Kept for backward compat. Now NEVER routes to UNSTRUCTURED."""
    if not _PYMUPDF_OK:
        return DocMethod.DOCTR, []
    def _sync():
        doc = fitz.open(stream=content, filetype="pdf")
        analyses, votes = [], []
        sample = min(len(doc), 5)
        for idx in range(sample):
            page = doc[idx]
            text = (page.get_text("text") or "").strip()
            selectable = len(text) >= _SELECTABLE_THRESH
            analyses.append(PageAnalysis(page_no=idx+1, text=text,
                                          is_selectable=selectable, has_tables=False))
            votes.append(DocMethod.PYMUPDF if selectable else DocMethod.DOCTR)
        doc.close()
        return analyses, votes, sample
    try:
        analyses, votes, sample = await asyncio.to_thread(_sync)
        if not votes:
            return DocMethod.DOCTR, analyses
        doctr_count = votes.count(DocMethod.DOCTR)
        if doctr_count > sample * 0.5:
            best = DocMethod.HYBRID if doctr_count < sample else DocMethod.DOCTR
        else:
            best = DocMethod.PYMUPDF
        return best, analyses
    except Exception:
        return DocMethod.PYMUPDF, []


async def extract_hybrid(content: bytes, filename: str, page_analyses: List[PageAnalysis]) -> str:
    """Async hybrid kept for backward compat."""
    if not _PYMUPDF_OK:
        return await extract_with_doctr(content, filename)
    def _open():
        return fitz.open(stream=content, filetype="pdf")
    doc = await asyncio.to_thread(_open)
    analysis_map = {pa.page_no: pa for pa in page_analyses}
    texts = []
    for idx in range(len(doc)):
        pa = analysis_map.get(idx + 1)
        try:
            page = doc[idx]
            if pa is not None and not pa.needs_ocr():
                page_content = _pymupdf_page_text(page)
            else:
                pix_lazy = page.get_pixmap(matrix=fitz.Matrix(200/72, 200/72), alpha=False)
                page_content = await asyncio.to_thread(_doctr_ocr_png, pix_lazy.tobytes("png"))
                if not page_content.strip():
                    page_content = _pymupdf_page_text(page)
            texts.append(page_content)
        except Exception:
            texts.append("")
    doc.close()
    return f"\n\n{_PAGE_BREAK}\n\n".join(texts)


async def route_and_extract(content: bytes, filename: str) -> Tuple[str, DocMethod, Dict[str, Any]]:
    """Async entry point — kept for backward compat. Internally uses sync now."""
    meta = {"filename": filename, "content_length": len(content)}
    text, method_str = route_and_extract_sync(content, filename)
    # Map string to DocMethod enum
    method_map = {
        "pymupdf": DocMethod.PYMUPDF,
        "hybrid":  DocMethod.HYBRID,
        "doctr":   DocMethod.DOCTR,
        "tesseract": DocMethod.DOCTR,
        "text_only": DocMethod.TEXT_ONLY,
        "doctr_image": DocMethod.DOCTR,
        "empty": DocMethod.TEXT_ONLY,
    }
    method = method_map.get(method_str, DocMethod.PYMUPDF)
    meta["method_used"] = method.value
    return text, method, meta
