"""
ocr/engine.py — AKG AI ClaimBrain v7.0  COMPLETE REWRITE
==========================================================

ROOT CAUSE ANALYSIS (why OCR was 0% success):
  1. Vision OCR timed out — qwen2.5vl:7b on RTX 3050 4GB takes 3-6 MIN per page
     for a high-res image. 30-page doc = 3 hours. Ollama hard-kills at 60s → all
     pages fail. FIX: Remove vision OCR entirely from OCR path.

  2. Tesseract quality was bad on insurance PDFs (tables, fine print).
     FIX: Add python-doctr as primary deep-learning OCR engine (CPU, 1-3s/page).

  3. LLM cleaning called for EVERY page even with good text → wasted 5-15s per page.
     FIX: Only call LLM clean when confidence < 0.55 threshold.

  4. Parallel workers loading vision model simultaneously → OOM.
     FIX: No vision model. Reduced workers to 3.

NEW OCR PIPELINE (v7.0):
  Layer 1:  pdfplumber   — digital PDFs (instant, 100% accurate)
  Layer 2:  doctr        — deep-learning OCR (python-doctr, CPU, 1-3s/page)
                           Best free OCR for scanned insurance/legal documents
  Layer 3:  Tesseract v5 — fallback (10-step CV preprocessing, auto-rotation)
  Layer 4:  LLM clean    — ONLY for pages with confidence < 0.55
                           qwen2.5:7b TEXT inference = 5-15s (NOT vision)
"""
from __future__ import annotations
from backend import strict_runtime as SR

import concurrent.futures
import functools
import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageFilter

log = logging.getLogger(__name__)

# ── Optional imports ───────────────────────────────────────────────────────────
try:
    import cv2
    CV2_OK = True
except ImportError:
    CV2_OK = False

try:
    import pytesseract
    TESS_OK = True
except ImportError:
    TESS_OK = False

try:
    import pdfplumber
    PLUMBER_OK = True
except ImportError:
    PLUMBER_OK = False

try:
    from pdf2image import convert_from_path
    PDF2IMAGE_OK = True
except ImportError:
    PDF2IMAGE_OK = False

# doctr — python-doctr: best free deep-learning OCR
DOCTR_OK = False
_doctr_model = None
_doctr_lock  = threading.Lock()

# ─── Cloud OCR: Google Cloud Vision ──────────────────────────────────────────
@SR.provider
def _google_vision_ocr(image_bytes: bytes) -> str:
    """
    Send PNG/JPEG bytes to Google Cloud Vision DOCUMENT_TEXT_DETECTION.
    Uses stdlib urllib (no external dependencies).
    Returns extracted text. Used when LLM_MODE=cloud.
    Cost: $1.50/1000 pages. First 1000 pages/month FREE.
    """
    SR.fail("STRICT_OCR_BILLING_UNAVAILABLE")
    import base64, json as _json
    import urllib.request, urllib.error
    api_key = os.getenv("GOOGLE_CLOUD_VISION_API_KEY", "")
    if not api_key:
        log.warning("GOOGLE_CLOUD_VISION_API_KEY not set — cannot OCR scanned pages")
        return ""
    b64 = base64.b64encode(image_bytes).decode("utf-8")
    payload = _json.dumps({
        "requests": [{
            "image": {"content": b64},
            "features": [{"type": "DOCUMENT_TEXT_DETECTION", "maxResults": 1}],
            "imageContext": {"languageHints": ["en"]}
        }]
    }).encode("utf-8")
    url = f"https://vision.googleapis.com/v1/images:annotate?key={api_key}"
    try:
        req = urllib.request.Request(url, data=payload, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        ann = data.get("responses", [{}])[0]
        text = ann.get("fullTextAnnotation", {}).get("text", "").strip()
        if text:
            log.debug(f"Google Vision OCR: {len(text)} chars extracted")
        return text
    except urllib.error.HTTPError as e:
        body = ""
        try: body = e.read().decode()[:200]
        except Exception: pass
        log.warning(f"Google Vision OCR HTTP {e.code}: {body}")
        return ""
    except Exception as e:
        log.warning(f"Google Vision OCR failed: {e}")
        return ""



def _local_ocr_enabled() -> bool:
    """False when the configured production path is cloud OCR only.

    LLM_MODE=cloud + OCR_CLOUD_PROVIDER=sarvam is sarvam-only by design:
    _process_page returns the Sarvam result (or an empty page) and never falls
    through to doctr/Tesseract. Loading the local model in that configuration
    costs an import attempt and a warning per document for an engine that is
    never called."""
    if os.getenv("LLM_MODE", "local").lower() != "cloud":
        return True
    return os.getenv("OCR_CLOUD_PROVIDER", "sarvam").lower() != "sarvam"


def _load_doctr():
    global _doctr_model, DOCTR_OK
    if _doctr_model is not None:
        return _doctr_model
    with _doctr_lock:
        if _doctr_model is not None:
            return _doctr_model
        try:
            from doctr.models import ocr_predictor
            import os as _os
            _os.environ.setdefault("USE_TORCH", "1")
            _os.environ.setdefault("DOCTR_CACHE_DIR", "./storage/doctr_models")
            _doctr_model = ocr_predictor(
                det_arch="db_resnet50",
                reco_arch="crnn_vgg16_bn",
                pretrained=True,
                assume_straight_pages=False,
            )
            DOCTR_OK = True
            log.info("doctr OCR model loaded (CPU, db_resnet50 + crnn_vgg16_bn)")
        except Exception as e:
            log.warning(f"doctr unavailable: {e}. Install: pip install python-doctr[torch]")
            DOCTR_OK = False
    return _doctr_model


# ── Config ─────────────────────────────────────────────────────────────────────
from backend.env_loader import load_project_env
load_project_env()

_CACHE_VERSION = "v8_global_raw_transcription"


# ── Scanned-page detection ─────────────────────────────────────────────────────
# Scanner apps (Adobe Scan, CamScanner, office copiers) embed their OWN OCR as
# an invisible text layer over the page image. On handwriting that layer is
# garbage ("24o4|2026" for 24/07/2026), yet pdfplumber extracts it and the
# char-level confidence score passes — so real OCR never runs. The reliable
# signal is structural: a scanned page IS one big raster image. Any page whose
# largest image covers most of the page area is a scan, whatever text it carries.

_SCAN_IMG_COVERAGE = float(os.getenv("OCR_SCAN_IMG_COVERAGE", "0.60"))


def _scanned_page_set(pdf_path: str) -> set:
    """Compatibility name: pages requiring OCR under the canonical decision."""
    from backend.ocr.native_pdf import inspect_pdf_routing
    return {p - 1 for p in inspect_pdf_routing(pdf_path)['ocr_page_numbers']}


_TESS_PATHS = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    r"D:\Tesseract-OCR\tesseract.exe",
    r"E:\Tesseract-OCR\tesseract.exe",
]
_POPPLER_PATHS = [
    r"C:\poppler", r"C:\Program Files\poppler",
    r"C:\poppler\poppler-25.12.0", r"C:\poppler\poppler-24.12.0",
    r"C:\poppler\poppler-24.08.0",
    r"D:\poppler",
]

OCR_DPI              = int(os.getenv("OCR_DPI", "300"))
OCR_LANG             = os.getenv("OCR_LANG", "eng")
OCR_PAGE_WORKERS     = int(os.getenv("OCR_PAGE_WORKERS", "3"))
OCR_TESS_TIMEOUT     = int(os.getenv("OCR_TESS_TIMEOUT", "60"))
# 0 (the default) = no cap: every page of every document is read. Set
# OCR_MAX_PDF_PAGES only as a deliberate safety limit; when it bites,
# extract_pdf_text reports it in `truncated_pages` and the report shows
# a PAGES_NOT_READ coverage note, so a partial case is never silent.
OCR_MAX_PAGES        = int(os.getenv("OCR_MAX_PDF_PAGES", "0") or 0)
OCR_PAGE_BATCH_SIZE  = int(os.getenv("OCR_PAGE_BATCH_SIZE", "6"))
OCR_PAGE_TIMEOUT     = int(os.getenv("OCR_PAGE_TIMEOUT", "180"))

OCR_LLM_CLEAN_ENABLED   = os.getenv("OCR_LLM_CLEAN_ENABLED", "true").lower() == "true"
OCR_LLM_CLEAN_MIN_CHARS = int(os.getenv("OCR_LLM_CLEAN_MIN_CHARS", "80"))
OCR_LLM_CLEAN_TIMEOUT   = int(os.getenv("OCR_LLM_CLEAN_TIMEOUT", "90"))
OCR_LLM_CLEAN_THRESHOLD = float(os.getenv("OCR_LLM_CLEAN_THRESHOLD", "0.55"))
OCR_LLM_MODEL           = os.getenv("LOCAL_LLM_MODEL", "qwen2.5:7b")
OLLAMA_BASE_URL         = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")

_MIN_CHARS_GOOD = 50
_MAX_GARBLE     = 0.40
_tess_lang_fallback: bool = False
# Minimum seconds between mid-run partial-cache writes (see extract_pdf_text).
_PARTIAL_SAVE_EVERY_S = float(os.getenv("OCR_PARTIAL_SAVE_SEC", "20"))


# ── Path detection ─────────────────────────────────────────────────────────────

def _find_tesseract() -> Optional[str]:
    t = shutil.which("tesseract")
    if t:
        return t
    for p in _TESS_PATHS:
        if os.path.isfile(p):
            return p
    return None


def _find_poppler() -> Optional[str]:
    for base in _POPPLER_PATHS:
        if not os.path.isdir(base):
            continue
        for sub in [r"Library\bin", "bin"]:
            c = os.path.join(base, sub)
            if os.path.isdir(c):
                return c
        try:
            for item in sorted(os.listdir(base), reverse=True):
                p = os.path.join(base, item)
                if os.path.isdir(p):
                    for sub in [r"Library\bin", "bin"]:
                        c = os.path.join(p, sub)
                        if os.path.isdir(c):
                            return c
        except Exception:
            pass
    return None


_tess_path    = _find_tesseract()
_poppler_path = _find_poppler()
if _tess_path and TESS_OK:
    pytesseract.pytesseract.tesseract_cmd = _tess_path
    log.info(f"Tesseract: {_tess_path}")


# ── Quality scoring ────────────────────────────────────────────────────────────

def _garble_score(text: str) -> float:
    """
    Detect garbled/scrambled OCR text.
    Returns 0.0 (perfect) to 1.0 (completely unreadable).

    Detects TWO types of bad OCR:
    1. CHARACTER-LEVEL garbage: wrong chars, non-ASCII noise, mixed case
    2. SEMANTIC SCRAMBLING: correct chars but wrong word order from column interleaving
       e.g. "charges Operating" instead of "Operating charges"
           "23% 30% 27% 300) 400) 400) VI VI Zone-4 Zone-3 Zone-2"
    """
    if not text or len(text.strip()) < 10:
        return 1.0

    # ── Character-level garbage detection ─────────────────────────────────────
    non_ascii_r = sum(1 for c in text if ord(c) > 127) / max(1, len(text))
    if non_ascii_r > 0.10:
        return min(1.0, 0.5 + non_ascii_r * 2.0)
    words  = re.findall(r"\b[A-Za-z]{3,}\b", text)
    tokens = text.split()
    if tokens and len(words) / len(tokens) < 0.15:
        return 0.80
    if not words:
        return 0.5
    avg_len = sum(len(t) for t in tokens) / max(1, len(tokens))
    if avg_len < 2.0:
        return 0.75
    garbled  = sum(1 for w in words if re.search(r"[a-z]{2}[A-Z]|[A-Z][a-z]{2}[A-Z]", w))
    word_g   = garbled / len(words)
    single_r = len(re.findall(r"(?<![A-Za-z])[A-Za-z](?![A-Za-z])", text)) / max(1, len(re.findall(r"[A-Za-z]", text)))
    sparse   = max(0.0, 1.0 - sum(c.isalnum() for c in text) / max(1, len(text)))
    char_score = max(word_g * 0.4, single_r * 0.4, sparse * 0.3)

    # ── Semantic scrambling detection (column-interleave problem) ──────────────
    # Signs of column-interleaved scrambling:
    # 1. Lines with many isolated numbers/percentages not in numeric context
    #    "23% 30% 27% 300) 400)" — percentages should be in a table row
    # 2. Reversed word pairs — common legal phrases appearing in wrong order
    #    "charges Operating" "Energy Reactive" "factor Power" "Zone Wind"
    # 3. High word-count lines where most words are unrelated to each other
    #    (column mixing puts distant words on the same line)
    scramble_score = 0.0

    # Check for reversed legal/technical phrases (strong signal)
    reversed_phrases = [
        (r"charges\s+Operating", 0.6),
        (r"Energy\s+Reactive", 0.6),
        (r"factor\s+Power", 0.5),
        (r"Zone\s+Wind.*Zone\s+Wind", 0.5),   # "Zone Wind Zone Wind" = garbled zone table
        (r"\d+%.*\d+%.*\d+%.*\d+%", 0.4),  # 4+ percentages on one line = garbled table row
        (r"(?:\d+\s+){5,}", 0.4),              # 5+ standalone numbers in a row
        (r"[A-Z][a-z]+\s+[A-Z][a-z]+\s+[A-Z][a-z]+\s+[A-Z][a-z]+\s+[A-Z][a-z]+", 0.0),  # normal prose (reduce false positive)
    ]
    for pattern, weight in reversed_phrases:
        if weight > 0 and re.search(pattern, text):
            scramble_score = max(scramble_score, weight)
        elif weight == 0 and re.search(pattern, text):
            scramble_score *= 0.5  # reduce score if normal prose detected

    return max(char_score, scramble_score)


def _is_text_usable(text: str) -> bool:
    t = (text or "").strip()
    return len(t) >= _MIN_CHARS_GOOD and _garble_score(t) <= _MAX_GARBLE


def _text_confidence(text: str) -> float:
    if not text or len(text.strip()) < 20:
        return 0.0
    garble = _garble_score(text)
    length_score = min(1.0, len(text.strip()) / 500)
    return (1.0 - garble) * length_score


# ── doctr OCR ──────────────────────────────────────────────────────────────────

def _doctr_ocr_image(img: Image.Image) -> Tuple[str, float]:
    """
    Run python-doctr OCR with block-aware extraction + table reconstruction.

    v7.4 — Table reconstruction added on top of v7.3 block-aware fix.

    WHY TABLES WERE STILL WRONG after v7.3:
      doctr detects each table CELL as a separate block. When a scanned
      page has a 2-column table like:
        | Load Requisitioned | Operating Charges Per Month |
        | Up to 5 MW         | 10,000                      |
        | More than 5 MW     | 20,000                      |

      doctr creates separate blocks for each cell, roughly at:
        Block A: y=0.50, x=0.10  → "Load Requisitioned"
        Block B: y=0.50, x=0.40  → "Operating Charges Per Month"
        Block C: y=0.60, x=0.10  → "Up to 5 MW"
        Block D: y=0.60, x=0.40  → "10,000"
        Block E: y=0.70, x=0.10  → "More than 5 MW"
        Block F: y=0.70, x=0.40  → "20,000"

      Due to scan variance, Block C might be y=0.601 and Block D y=0.597.
      When sorted by Y, D comes before C → "10,000 Up to 5 MW" ← WRONG.

    v7.4 FIX — Table reconstruction via X-column clustering:
      1. After extracting all blocks (same as v7.3), detect if the page
         has a TABLE STRUCTURE: multiple blocks at similar X positions
         (same column) and similar Y positions (same row).
      2. If detected: cluster blocks into COLUMNS by X-centre proximity.
         Blocks within 12% of page width of each other = same column.
      3. Within each column, sort blocks by Y (top to bottom).
      4. Reconstruct rows by matching column entries at similar Y positions.
      5. Format as markdown table: | col1 | col2 | col3 |
      6. Non-table blocks (paragraphs, headings) are output normally.

    This works for ANY table in ANY document — insurance, legal, financial,
    survey reports, invoices — without any hardcoded document knowledge.
    """
    model = _load_doctr()
    if not DOCTR_OK or model is None:
        return "", 0.0
    try:
        img_rgb = img.convert("RGB")
        arr     = np.array(img_rgb)
        result  = model([arr])

        LINE_TOLERANCE  = 0.025   # 2.5% Y tolerance for same-line grouping within block
        COLUMN_TOLERANCE = 0.12   # 12% X tolerance for same-column grouping
        ROW_TOLERANCE    = 0.025  # 2.5% Y tolerance for same-row grouping across columns

        confidence_scores = []
        # Each entry: (block_y_top, block_x_centre, block_x1, block_x2, block_y1, block_y2, block_text)
        all_blocks = []

        for page in result.pages:
            for block in page.blocks:
                try:
                    bx1, by1 = block.geometry[0]
                    bx2, by2 = block.geometry[1]
                    block_x_centre = (bx1 + bx2) / 2.0
                    block_y_top    = by1
                    block_width    = bx2 - bx1
                except Exception:
                    bx1, by1, bx2, by2 = 0.0, 0.0, 1.0, 1.0
                    block_x_centre = 0.5
                    block_y_top    = 0.0
                    block_width    = 1.0

                # Skip narrow right-margin blocks (signatures/stamps)
                if block_x_centre > 0.80 and block_width < 0.25:
                    continue

                # Extract words with positions
                block_words = []
                for line in block.lines:
                    for word in line.words:
                        geo = word.geometry
                        x1, y1 = geo[0]
                        x2, y2 = geo[1]
                        xc = (x1 + x2) / 2.0
                        yc = (y1 + y2) / 2.0
                        block_words.append((yc, xc, word.value, word.confidence))
                        confidence_scores.append(word.confidence)

                if not block_words:
                    continue

                # Sort within block by Y then X
                block_words.sort(key=lambda w: (w[0], w[1]))

                # Group into lines within block
                lines_grouped  = []
                current_line   = [(block_words[0][1], block_words[0][2])]
                current_y_sum  = block_words[0][0]
                current_y_n    = 1

                for yc, xc, text, _ in block_words[1:]:
                    avg_y = current_y_sum / current_y_n
                    if abs(yc - avg_y) <= LINE_TOLERANCE:
                        current_line.append((xc, text))
                        current_y_sum += yc
                        current_y_n   += 1
                    else:
                        lines_grouped.append(current_line)
                        current_line  = [(xc, text)]
                        current_y_sum = yc
                        current_y_n   = 1
                lines_grouped.append(current_line)

                # Sort each line L→R, join
                block_lines = []
                for line in lines_grouped:
                    line.sort(key=lambda w: w[0])
                    block_lines.append(" ".join(w[1] for w in line))

                block_text = "\n".join(block_lines).strip()
                if block_text:
                    all_blocks.append((block_y_top, block_x_centre,
                                       bx1, bx2, by1, by2, block_text))

        if not all_blocks:
            return "", 0.0

        # ── TABLE RECONSTRUCTION ──────────────────────────────────────────────
        # Detect table structure: groups of blocks aligned in columns.
        # A table exists when 3+ blocks share similar X centres (same column)
        # AND there are at least 2 such columns side by side.

        def _cluster_by_x(blocks, tol):
            """Group blocks into columns by X-centre proximity."""
            columns = []  # list of [block, block, ...]
            for b in blocks:
                xc = b[1]
                placed = False
                for col in columns:
                    col_x = sum(c[1] for c in col) / len(col)
                    if abs(xc - col_x) <= tol:
                        col.append(b)
                        placed = True
                        break
                if not placed:
                    columns.append([b])
            return columns

        def _reconstruct_table(columns):
            """
            Given columns (each a sorted list of blocks),
            match blocks across columns by Y position to form rows.
            Returns markdown table string.
            """
            # Sort each column top-to-bottom
            for col in columns:
                col.sort(key=lambda b: b[0])

            # Find all unique Y positions across all columns
            all_y = []
            for col in columns:
                for b in col:
                    all_y.append(b[0])  # block_y_top

            # Cluster Y positions into rows
            all_y_sorted = sorted(set(all_y))
            row_y_groups = []
            if all_y_sorted:
                current_group = [all_y_sorted[0]]
                for y in all_y_sorted[1:]:
                    if abs(y - current_group[-1]) <= ROW_TOLERANCE:
                        current_group.append(y)
                    else:
                        row_y_groups.append(sum(current_group) / len(current_group))
                        current_group = [y]
                row_y_groups.append(sum(current_group) / len(current_group))

            # Build table: for each row Y, find the best matching block in each column
            n_cols = len(columns)
            rows   = []
            for row_y in row_y_groups:
                row = []
                for col in columns:
                    best_block = None
                    best_dist  = ROW_TOLERANCE * 2
                    for b in col:
                        dist = abs(b[0] - row_y)
                        if dist < best_dist:
                            best_dist  = dist
                            best_block = b
                    cell_text = best_block[6].replace("\n", " ") if best_block else ""
                    row.append(cell_text.strip())
                rows.append(row)

            if len(rows) < 2:
                return None  # Not enough rows to be a real table

            # Format as markdown
            lines = []
            # Header row
            lines.append("| " + " | ".join(rows[0]) + " |")
            # Separator
            lines.append("|" + "|".join(["-" * (len(c) + 2) for c in rows[0]]) + "|")
            # Data rows
            for row in rows[1:]:
                lines.append("| " + " | ".join(row) + " |")
            return "\n".join(lines)

        # ── Classify each block: table-candidate or normal text ───────────────
        # Strategy: if a region of the page (by Y range) has blocks clustered
        # into 2+ clear columns with 3+ blocks each → it's a table region.

        # Sort all blocks by Y
        all_blocks.sort(key=lambda b: (b[0], b[1]))

        # Use sliding window to find table regions
        TABLE_MIN_COLS    = 2   # need at least 2 columns
        TABLE_MIN_ROWS    = 2   # need at least 2 rows per column
        TABLE_WINDOW_SIZE = 8   # look at groups of up to 8 blocks at a time

        output_segments = []  # list of (y_top, text_or_table_string)
        i = 0
        used_indices = set()

        while i < len(all_blocks):
            if i in used_indices:
                i += 1
                continue

            # Try to detect a table starting at block i
            # Look at blocks in the next WINDOW_SIZE positions with close Y values
            window_end = min(i + TABLE_WINDOW_SIZE, len(all_blocks))
            y_ref      = all_blocks[i][0]
            window     = [j for j in range(i, window_end)
                          if j not in used_indices and all_blocks[j][0] - y_ref < 0.4]

            if len(window) >= TABLE_MIN_COLS * TABLE_MIN_ROWS:
                window_blocks = [all_blocks[j] for j in window]
                columns       = _cluster_by_x(window_blocks, COLUMN_TOLERANCE)
                # Filter to columns with enough rows
                valid_cols    = [c for c in columns if len(c) >= TABLE_MIN_ROWS]

                if len(valid_cols) >= TABLE_MIN_COLS:
                    table_str = _reconstruct_table(valid_cols)
                    if table_str:
                        # Mark all blocks in the table as used
                        table_block_ids = {id(b) for col in valid_cols for b in col}
                        for j in window:
                            if id(all_blocks[j]) in table_block_ids:
                                used_indices.add(j)
                        y_top = min(b[0] for col in valid_cols for b in col)
                        output_segments.append((y_top, table_str))
                        i += 1
                        continue

            # Not a table — output as normal text
            if i not in used_indices:
                b = all_blocks[i]
                output_segments.append((b[0], b[6]))
                used_indices.add(i)
            i += 1

        # Sort all segments by Y and join
        output_segments.sort(key=lambda s: s[0])
        text = "\n\n".join(seg for _, seg in output_segments)

        avg_conf = sum(confidence_scores) / max(1, len(confidence_scores))
        log.debug(f"doctr v7.4: {len(text)} chars, conf={avg_conf:.3f}")
        return text, avg_conf

    except Exception as e:
        log.debug(f"doctr OCR failed: {e}")
        return "", 0.0


# ── Tesseract preprocessing ───────────────────────────────────────────────────

def _quick_quality_check(img: Image.Image) -> float:
    if not TESS_OK or not _tess_path:
        return 0.0
    try:
        thumb = img.copy()
        thumb.thumbnail((600, 600), Image.Resampling.LANCZOS)
        gray = thumb.convert("L")
        if CV2_OK:
            arr  = np.array(gray)
            arr  = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(arr)
            _, arr = cv2.threshold(arr, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            gray = Image.fromarray(arr)
        data = pytesseract.image_to_data(
            gray, config="--oem 3 --psm 6 -l eng",
            output_type=pytesseract.Output.DICT, timeout=8,
        )
        words = [str(w) for w in data["text"] if str(w).strip()]
        confs = [float(c) for c, w in zip(data["conf"], data["text"])
                 if str(w).strip() and isinstance(c, (int, float)) and float(c) > 0]
        text  = " ".join(words)
        if not confs:
            return 0.0
        avg_conf = sum(confs) / len(confs) / 100.0
        return avg_conf * (1.0 - _garble_score(text))
    except Exception:
        return 0.0


def _auto_rotate(img: Image.Image) -> Image.Image:
    """
    Auto-rotate using OSD first, then brute-force 4-angle check.
    Also corrects upside-down scanned pages (180° rotation) which
    is common in Indian insurance/legal stamp paper documents.
    """
    # Step 1: Try Tesseract OSD (fast path)
    if TESS_OK and _tess_path:
        try:
            osd   = pytesseract.image_to_osd(img, config="--psm 0 -l eng", timeout=10)
            match = re.search(r"Rotate:\s*(\d+)", osd)
            if match:
                angle = int(match.group(1))
                if angle in (90, 180, 270):
                    log.info(f"OSD detected rotation: {angle}° — correcting")
                    return img.rotate(-angle, expand=True)
        except Exception:
            pass

    # Step 2: Brute-force all 4 angles — picks highest quality score
    # This catches upside-down stamp papers that OSD fails on
    if not TESS_OK or not _tess_path:
        return img

    best_img, best_score = img, -1.0
    best_angle = 0
    for angle in [0, 90, 180, 270]:
        candidate = img if angle == 0 else img.rotate(angle, expand=True)
        score = _quick_quality_check(candidate)
        log.debug(f"Rotation {angle}°: quality={score:.3f}")
        if score > best_score:
            best_score = score
            best_img   = candidate
            best_angle = angle

    if best_angle != 0:
        log.info(f"Brute-force rotation fix: {best_angle}° (score={best_score:.3f})")
    return best_img


def _remove_scan_borders(gray: "np.ndarray") -> "np.ndarray":
    if not CV2_OK:
        return gray
    try:
        _, binary   = cv2.threshold(gray, 20, 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            x, y, w, h = cv2.boundingRect(max(contours, key=cv2.contourArea))
            if w * h > gray.shape[0] * gray.shape[1] * 0.70:
                m = 5
                return gray[max(0,y-m):min(gray.shape[0],y+h+m),
                            max(0,x-m):min(gray.shape[1],x+w+m)]
    except Exception:
        pass
    return gray


def _preprocess_for_tesseract(img: Image.Image) -> Image.Image:
    img = _auto_rotate(img)
    if not CV2_OK:
        gray = img.convert("L")
        w, h = gray.size
        if min(w, h) < 1200:
            gray = gray.resize((int(w*2), int(h*2)), Image.LANCZOS)
        return gray.filter(ImageFilter.SHARPEN)

    arr  = np.array(img.convert("RGB"))
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    gray = _remove_scan_borders(gray)
    h, w = gray.shape
    if min(h, w) < 1500:
        scale = max(1.5, 2000 / max(h, w))
        gray  = cv2.resize(gray, (int(w*scale), int(h*scale)), interpolation=cv2.INTER_CUBIC)

    gray = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(gray)
    gray = cv2.bilateralFilter(gray, d=9, sigmaColor=75, sigmaSpace=75)

    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    adaptive = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                     cv2.THRESH_BINARY, 21, 10)
    binary = otsu if np.sum(otsu > 128) >= np.sum(adaptive > 128) else adaptive

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)

    coords = np.column_stack(np.where(binary < 128))
    if len(coords) > 200:
        angle = cv2.minAreaRect(coords)[-1]
        if angle < -45:
            angle = 90 + angle
        if 0.3 < abs(angle) < 20:
            ch, cw = binary.shape
            M = cv2.getRotationMatrix2D((cw//2, ch//2), angle, 1.0)
            binary = cv2.warpAffine(binary, M, (cw, ch),
                                    flags=cv2.INTER_CUBIC,
                                    borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(binary)


def _get_tess_lang() -> str:
    global _tess_lang_fallback
    if not TESS_OK or not _tess_path:
        return "eng"
    lang = OCR_LANG.strip()
    if lang in ("eng", ""):
        return "eng"
    try:
        test_img = Image.new("RGB", (100, 20), "white")
        pytesseract.image_to_string(test_img, config=f"--psm 6 -l {lang}", timeout=5)
        return lang
    except Exception as e:
        err = str(e).lower()
        if "tessdata" in err or "failed loading" in err or "error" in err:
            if not _tess_lang_fallback:
                log.warning(f"OCR_LANG='{lang}' tessdata missing → fallback to 'eng'")
                _tess_lang_fallback = True
            return "eng"
        return lang


def _safe_tess_data(img: Image.Image, psm: int, lang: str) -> Optional[Dict]:
    configs = [(lang, f"--oem 3 --psm {psm} -l {lang}")]
    if lang != "eng":
        configs.append(("eng", f"--oem 3 --psm {psm} -l eng"))
    for lang_used, config in configs:
        try:
            return pytesseract.image_to_data(
                img, config=config,
                output_type=pytesseract.Output.DICT,
                timeout=OCR_TESS_TIMEOUT,
            )
        except Exception as e:
            err_str = str(e).lower()
            if lang_used != "eng" and ("tessdata" in err_str or "error" in err_str):
                continue
            return None
    return None


def _tesseract_ocr(img: Image.Image) -> Tuple[str, float]:
    if not TESS_OK or not _tess_path:
        return "", 0.0

    best_text, best_score = "", 0.0
    try:
        processed = _preprocess_for_tesseract(img)
    except Exception as e:
        log.debug(f"Preprocess error: {e}")
        processed = img.convert("L")

    tess_lang = _get_tess_lang()

    for psm in [6, 4, 3, 11]:
        data = _safe_tess_data(processed, psm, tess_lang)
        if data is None:
            continue
        try:
            words = [str(w) for w in data["text"] if str(w).strip()]
            confs = [float(c) for c, w in zip(data["conf"], data["text"])
                     if str(w).strip() and isinstance(c, (int, float)) and float(c) > 0]
            text  = " ".join(words)
            score = (sum(confs)/len(confs)/100.0 if confs else 0.0) * (1.0 - _garble_score(text))
            if score > best_score:
                best_score, best_text = score, text
        except Exception:
            pass

    return best_text, best_score


# ── LLM text cleaning (only for low-confidence pages) ─────────────────────────

# How much of a page is sent to the cleaner. The completion budget below
# (1200 tokens) is what bounds it; anything past this is re-attached
# verbatim rather than lost.
_CLEAN_INPUT_CHARS = 3000


def _llm_clean_ocr_text(raw_text: str, page_num: int) -> str:
    """
    Use LLM to fix garbled OCR output.
    Cloud mode: uses Haiku (fast, cheap). Local mode: uses Ollama.
    Only called when confidence < OCR_LLM_CLEAN_THRESHOLD (0.55).
    """
    if not raw_text or len(raw_text.strip()) < OCR_LLM_CLEAN_MIN_CHARS:
        return raw_text

    try:
        import httpx
    except ImportError:
        return raw_text

    # Detect if this page has table/formula content that needs special reconstruction
    has_table_signal = any(kw in raw_text.lower() for kw in [
        "operating", "charges", "tariff", "zone", "cuf", "mw", "kwh",
        "rs.", "load", "requisition", "formula", "eg", "es ", "eaux",
        "section 8", "section 11", "per month", "levellised",
    ])
    has_numbers_only_lines = bool(re.search(
        r"(?:^|\n)(?:[\d.,% ()]+\s+){3,}[\d.,% ()]+(?:\n|$)", raw_text
    ))

    if has_table_signal or has_numbers_only_lines:
        # Special prompt for pages with tables/formulas
        prompt = (
            f"This is OCR text from page {page_num} of an Indian legal/financial document. "
            "The text has been scrambled because the scanner mixed up two columns "
            "(main text on left, signatures/stamps on right). Words and numbers are correct "
            "but in wrong order.\n\n"
            "YOUR TASK: Reconstruct the correct reading order. Specifically:\n"
            "1. If you see a TABLE with scrambled rows/columns: reconstruct it as a proper "
            "markdown table with correct column headers and data rows.\n"
            "   Example of scrambled table: '23% 30% 27% (>300 (>250 Zone-3 Zone-2 Wind Wind 400) VI VI'\n"
            "   Should become: | Wind Zone | Annual Mean Wind Power Density | CUF |\n"
            "   etc.\n"
            "2. If you see a FORMULA with scrambled variables: reconstruct it correctly.\n"
            "   Example: 'Eaux EG ES = -' should become 'ES = EG - Eaux'\n"
            "3. For section headings and paragraph text: fix word order so sentences read naturally.\n"
            "4. Keep ALL numbers, percentages, amounts exactly as they appear.\n"
            "5. Output ONLY the reconstructed text. No explanations.\n\n"
            f"SCRAMBLED TEXT:\n{raw_text[:_CLEAN_INPUT_CHARS]}\n\nRECONSTRUCTED TEXT:"
        )
    else:
        prompt = (
            f"This is raw OCR text from page {page_num} of a legal/insurance/financial document. "
            "Fix character-level OCR errors only: broken words, merged text, 0/O and l/1 substitutions. "
            "Preserve ALL content and structure exactly. "
            "Output ONLY the corrected text, nothing else.\n\n"
            f"RAW OCR TEXT:\n{raw_text[:_CLEAN_INPUT_CHARS]}\n\nCORRECTED TEXT:"
        )

    tokens: List[str] = []
    completion_ok = [False]
    done   = threading.Event()

    def _worker():
        try:
            # Cloud mode: use Haiku for OCR cleaning (cheap, fast, no local Ollama needed)
            import os as _os
            if _os.getenv("LLM_MODE","local").lower() == "cloud":
                from backend.llm.router import call_with_completion, get_router
                outcome = call_with_completion(
                    get_router(), "complete", prompt, task="fast", max_tokens=1200)
                if outcome.complete:
                    tokens.append(outcome.text)
                    completion_ok[0] = True
                done.set()
                return
            # Local mode: original Ollama streaming
            with httpx.stream(
                "POST",
                f"{OLLAMA_BASE_URL}/api/generate",
                json={
                    "model":   OCR_LLM_MODEL,
                    "prompt":  prompt,
                    "stream":  True,
                    "options": {"temperature": 0, "num_predict": 1200, "num_ctx": 4096},
                },
                timeout=OCR_LLM_CLEAN_TIMEOUT + 15,
            ) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line or done.is_set():
                        break
                    try:
                        d = json.loads(line)
                        if d.get("response"):
                            tokens.append(d["response"])
                        if d.get("done"):
                            completion_ok[0] = d.get("done_reason") not in {
                                "length", "max_tokens"}
                            break
                    except Exception:
                        pass
        except Exception as e:
            log.debug(f"LLM clean p{page_num}: {e}")
        finally:
            done.set()

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    finished = done.wait(timeout=OCR_LLM_CLEAN_TIMEOUT)

    result = "".join(tokens).strip()
    if not finished:
        log.debug(f"LLM clean timeout p{page_num} — using raw OCR")
        done.set()
        return raw_text

    # Only the first _CLEAN_INPUT_CHARS were sent, so the model can only have
    # rewritten that slice. Comparing its length against the WHOLE page made
    # every page over ~4,600 chars discard a call it had already paid for, and
    # a page between 3,000 and 4,600 chars ACCEPT a "cleaned" text that had
    # silently lost its tail. Judge the slice, then re-attach the remainder
    # verbatim so nothing is dropped either way.
    head = raw_text[:_CLEAN_INPUT_CHARS]
    tail = raw_text[_CLEAN_INPUT_CHARS:]
    if completion_ok[0] and result and len(result) >= len(head) * 0.65:
        return result + tail
    return raw_text


# ── pdfplumber ────────────────────────────────────────────────────────────────

_plumber_lock = threading.Lock()
_plumber_memo: Dict[tuple, List[str]] = {}


def _plumber_all_pages(abs_path: str, size: int, mtime: float) -> List[str]:
    """Every page's pdfplumber text, from ONE open of the document.

    _plumber_page used to open the whole PDF per page, and it is called once
    per page from a thread pool — a 300-page document meant 300 full
    pdfplumber opens (each parses the xref and the page tree) to read 300
    pages. Opening once and keeping the text is strictly less work.

    Keyed on (path, size, mtime) so a corrected re-upload is never served the
    old text. Bounded to a couple of documents: this is a within-run memo, not
    a cache (the durable one is the OCR cache, keyed by content).
    """
    key = (abs_path, size, mtime)
    with _plumber_lock:
        hit = _plumber_memo.get(key)
    if hit is not None:
        return hit
    out: List[str] = []
    try:
        with pdfplumber.open(abs_path) as pdf:
            for page in pdf.pages:
                try:
                    tbls  = page.extract_tables()
                    ttext = ""
                    if tbls:
                        for tbl in tbls:
                            rows = [" | ".join(str(c or "").strip() for c in row)
                                    for row in tbl]
                            ttext += "\n[TABLE]\n" + "\n".join(rows) + "\n[/TABLE]\n"
                    words = page.extract_words(x_tolerance=3, y_tolerance=3,
                                               keep_blank_chars=False,
                                               use_text_flow=True)
                    out.append((" ".join(w["text"] for w in words)
                                + "\n" + ttext).strip())
                except Exception as e:
                    log.debug(f"pdfplumber page: {e}")
                    out.append("")
    except Exception as e:
        log.debug(f"pdfplumber open {abs_path}: {e}")
        return []
    with _plumber_lock:
        if len(_plumber_memo) > 2:
            _plumber_memo.clear()
        _plumber_memo[key] = out
    return out


def _plumber_page(pdf_path: str, page_idx: int) -> str:
    if not PLUMBER_OK:
        return ""
    try:
        ap = os.path.abspath(pdf_path)
        st = os.stat(ap)
        pages = _plumber_all_pages(ap, st.st_size, st.st_mtime)
    except Exception as e:
        log.debug(f"pdfplumber p{page_idx}: {e}")
        return ""
    return pages[page_idx] if 0 <= page_idx < len(pages) else ""


# ── Cache ─────────────────────────────────────────────────────────────────────

def _cache_dir() -> str:
    d = os.getenv("OCR_CACHE_DIR", "./storage/ocr_cache")
    os.makedirs(d, exist_ok=True)
    return d


def _content_key(abs_path: str, size: int, mtime: float) -> str:
    """Hash current bytes; equal size and timestamps do not prove identity."""
    h = hashlib.md5()
    try:
        with open(abs_path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        # Unreadable: fall back to the path so behaviour is never worse than before.
        h.update(os.path.normcase(abs_path).encode())
    return h.hexdigest()


def _cache_path(fp: str) -> str:
    # U-2: keyed by CONTENT, not by path. It used to be md5(abspath) — so
    # re-uploading a corrected document under the same name served the OLD
    # OCR for ever and Sarvam was never reached. Content keying also makes the
    # same document uploaded to a second case a free cache hit.
    ap = os.path.abspath(fp)
    try:
        st = os.stat(ap)
        key = _content_key(ap, st.st_size, st.st_mtime)
    except OSError:
        key = os.path.normcase(ap)
    h = hashlib.md5((key + _CACHE_VERSION).encode()).hexdigest()
    return os.path.join(_cache_dir(), f"{h}.json")


def _load_cache(fp: str) -> Optional[Dict]:
    from backend.ocr.sarvam_doc_ai import selected, read_cached_document
    if selected():
        return read_cached_document(fp)
    cp = _cache_path(fp)
    if not os.path.exists(cp):
        return None
    try:
        with open(cp, encoding="utf-8") as f:
            raw = f.read().strip()
        if not raw:
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        try:
            os.remove(cp)
        except Exception:
            pass
        return None


def _save_cache(fp: str, data: Dict) -> None:
    cp = _cache_path(fp)
    tmp_path = None
    try:
        raw = json.dumps(data, ensure_ascii=False)
        tmp_fd, tmp_path = tempfile.mkstemp(dir=_cache_dir(), suffix=".tmp", prefix="ocr_")
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            f.write(raw)
        shutil.move(tmp_path, cp)
    except Exception as e:
        log.debug(f"Cache save failed: {e}")
        if tmp_path:
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def _save_partial(fp: str, results: Dict, methods: Dict, total: int) -> None:
    pages = [
        {"page": i+1, "text": results.get(i,""), "method": methods.get(i,""),
         "chars": len(results.get(i,""))}
        for i in sorted(results)
    ]
    ft = "\n\n".join(f"[Page {p['page']}]\n{p['text']}" for p in pages if p["text"])
    _save_cache(fp, {
        "pages": pages, "full_text": ft,
        "page_count": total, "cached": False, "partial": True
    })


# ── Single page processor ─────────────────────────────────────────────────────

def _process_page(
    pdf_path:    str,
    page_idx:    int,
    page_img:    Optional[Image.Image],
    total_pages: int,
    doc_id:      str,
    native_route: Optional[Dict] = None,
) -> Tuple[int, str, str]:
    """
    Full OCR pipeline for one page.

    Priority (v7.0 + rotation fix):
      0. Auto-rotate   — fix upside-down/sideways pages GLOBALLY before any OCR
      1. pdfplumber    — digital PDFs, instant
      2. doctr         — deep-learning, 1-3s/page CPU
      3. Tesseract     — 10-step CV preprocessing
      4. LLM clean     — ONLY when confidence < 0.55
    """
    # ── Layer 1: pdfplumber ───────────────────────────────────────────────────
    from backend.ocr.native_pdf import inspect_pdf_routing
    # extract_pdf_text already inspected the unchanged source once. Reusing
    # that exact decision avoids parsing an entire >8 MiB PDF in every child
    # for every page (the content-keyed routing cache deliberately caps bytes).
    route = native_route if native_route is not None else inspect_pdf_routing(pdf_path)['pages'][page_idx]
    if route['route'] == 'NATIVE_ACCEPTED':
        return page_idx, route['native_text'], 'native_pdf'
    # Rejected text is never a fallback transcription or a quality competitor.
    plumber = ''
    plumber_conf = 0.0

    # A full-page raster scan is NEVER a digital page, even when a scanner app
    # embedded its own (often garbage) OCR text layer — force real OCR and keep
    # the plumber text only as a last-resort fallback.
    _is_scan = route['route'] != 'NATIVE_ACCEPTED'

    if not _is_scan and _is_text_usable(plumber) and plumber_conf >= 0.6:
        return page_idx, plumber, f"plumber(conf={plumber_conf:.2f})"

    if page_img is None:
        return page_idx, "", "OCR_REQUIRED"

    # ── Layer 0: auto-rotation, for the image-OCR paths only ──────────────────
    # Fixes upside-down / sideways scans before doctr, Tesseract or cloud OCR
    # read the image. It used to run FIRST, ahead of the pdfplumber check —
    # _auto_rotate costs one Tesseract OSD call plus four brute-force quality
    # checks (five Tesseract invocations), and a digital page returns above on
    # the plumber text without ever using the image. Rotating after the early
    # return is the same rotation for every page that is actually OCR'd, and no
    # work at all for the pages that are not.
    if CV2_OK:
        page_img = _auto_rotate(page_img)

    # ── Cloud mode: Google Vision API (primary OCR for scanned pages) ────────
    # In cloud mode we skip doctr/Tesseract entirely — Vision handles
    # handwriting, stamps, tables, and any language far better than local models.
    _llm_mode = os.getenv("LLM_MODE", "local").lower()
    if _llm_mode == "cloud":
        import io as _io
        png_buf = _io.BytesIO()
        page_img.save(png_buf, format="PNG")
        # Provider dispatcher: OCR_CLOUD_PROVIDER=sarvam -> Sarvam Vision
        # (any Indian language, auto-detected); default -> Google Vision.
        # Sarvam failure auto-falls back to Google inside the dispatcher.
        from backend.ocr.sarvam_ocr import cloud_ocr_image as _cloud_ocr
        vision_text = _cloud_ocr(png_buf.getvalue())
        _prov = os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower()
        if vision_text and len(vision_text.strip()) >= 10:
            log.info(f"p{page_idx+1}: cloud OCR [{_prov}] OK ({len(vision_text)} chars)")
            return page_idx, vision_text.strip(), f"cloud_{_prov}"
        if _prov == "sarvam":
            # SARVAM-ONLY MODE: never fall through to doctr/Tesseract. Keep
            # whatever pdfplumber found (digital text) or return empty.
            log.warning(f"p{page_idx+1}: Sarvam OCR empty — sarvam-only mode, no local OCR")
            return page_idx, (plumber or "").strip(), "sarvam_empty"
        log.warning(f"p{page_idx+1}: cloud OCR returned empty — falling back to local OCR")
        # Fall through to local OCR as last resort

    # ── Layer 2: doctr ────────────────────────────────────────────────────────
    doctr_text, doctr_conf = "", 0.0
    if not DOCTR_OK and _local_ocr_enabled():
        _load_doctr()
    if DOCTR_OK:
        doctr_text, doctr_conf = _doctr_ocr_image(page_img)

    if doctr_text and len(doctr_text.strip()) >= _MIN_CHARS_GOOD and doctr_conf >= 0.75:
        best = doctr_text
        if plumber and len(plumber) > len(doctr_text) * 1.3:
            best = plumber
        return page_idx, best.strip(), f"doctr(conf={doctr_conf:.2f})"

    # ── Layer 3: Tesseract ────────────────────────────────────────────────────
    tess_text, tess_conf = _tesseract_ocr(page_img)

    # ── Pick best result ──────────────────────────────────────────────────────
    candidates = [
        (plumber,    plumber_conf, "plumber"),
        (doctr_text, doctr_conf,   "doctr"),
        (tess_text,  tess_conf,    "tesseract"),
    ]
    valid = [(t, c, m) for t, c, m in candidates if t and len(t.strip()) > 10]
    if not valid:
        return page_idx, "", "empty"

    best_text, best_conf, best_method = max(valid, key=lambda x: x[1] * len(x[0].strip()))

    # ── Layer 4: LLM clean ────────────────────────────────────────────────────
    # Triggered by EITHER:
    #   A) Low OCR confidence (character-level noise)
    #   B) Table/formula page with semantic scrambling detected
    #      (words fine individually but mixed across columns — garble_score>=0.35)
    _has_table_kw  = any(kw in best_text.lower() for kw in [
        "operating", "tariff", "zone", "cuf", "per month", "requisition",
        "levellised", "charges", "es =", "eg =", "eaux", "kvarh",
        "section 8.", "section 11.", "load requisitioned",
    ])
    _is_scrambled  = _garble_score(best_text) >= 0.35
    _force_table   = _has_table_kw and _is_scrambled
    _needs_clean   = OCR_LLM_CLEAN_ENABLED and (
        best_conf < OCR_LLM_CLEAN_THRESHOLD or _force_table
    )

    if _needs_clean and len(best_text.strip()) >= OCR_LLM_CLEAN_MIN_CHARS:
        # A language model improving readability cannot verify the source.
        # Keep the raw transcription and expose the uncertainty for review.
        best_method += ':requires_verification'

    return page_idx, best_text, f"{best_method}(conf={best_conf:.2f})"




# ── Main API ──────────────────────────────────────────────────────────────────

def _blank_source_page(pdf_path, page_idx):
    """Conservative source proof, independent of the provider's response.

    Text, drawings, annotations, widgets or any non-white pixel rule out
    automatic verification. In particular, faint marks are never thresholded.
    """
    try:
        import fitz
        with fitz.open(pdf_path) as doc:
            page = doc[page_idx]
            if (page.get_text().strip() or page.get_drawings()
                    or next(page.annots(), None) is not None
                    or next(page.widgets(), None) is not None):
                return False
            images = page.get_images(full=True)
            if len(page.get_image_info()) > len(images):
                return False  # inline/repeated image placement needs source review
            for image in images:
                if image[1] or image[4] not in (1, 8):
                    return False
                # Decode outside MuPDF's global image store. Creating a Pixmap
                # for every nonblank scan retains a large decoded-image cache
                # throughout a long document, despite closing each PDF handle.
                encoded = doc.extract_image(image[0]).get("image")
                if not encoded:
                    return False
                with Image.open(io.BytesIO(encoded)) as source:
                    if source.mode not in ("RGB", "L", "1", "P") or "transparency" in source.info:
                        return False
                    with source.convert("RGB") as rgb:
                        if any(extrema != (255, 255) for extrema in rgb.getextrema()):
                            return False
            rendered = page.get_pixmap(dpi=200, alpha=False)
            return bool(rendered.samples) and np.frombuffer(rendered.samples, dtype=np.uint8).min() == 255
    except Exception:
        return False  # unreadable/unsupported is never proof of blankness


def page_failures(result: Dict) -> List[Dict]:
    """Conservative transcription accounting, including legacy cache entries.

    Empty OCR is not proof of a blank original. Only an explicitly accepted
    blank page may have no text without requiring source review.
    """
    pages = {p.get("page"): p for p in result.get("pages", []) if isinstance(p, dict)}
    failures = []
    for number in range(1, int(result.get("page_count") or 0) + 1):
        page = pages.get(number)
        method = str((page or {}).get("method") or "unknown")
        code = ("OCR_PAGE_MISSING" if page is None else
                "OCR_TIMEOUT" if method == "timeout" else
                "OCR_PAGE_FAILED" if method in ("failed", "OCR_REQUIRED") else
                "OCR_EMPTY_RESPONSE" if not str(page.get("text") or "").strip()
                and method != "blank_verified" else "")
        if code:
            failures.append({"page": number, "code": code, "method": method})
    if not pages and not failures:
        failures.append({"page": None, "code": "SOURCE_UNREADABLE", "method": "unknown"})
    return failures


@SR.boundary
def extract_pdf_text(
    pdf_path:   str,
    use_vision: bool = False,
    force_ocr:  bool = False,
) -> Dict:
    """
    Extract text using doctr + Tesseract hybrid pipeline.
    Returns: {pages, full_text, page_count, cached, elapsed_s}
    """
    from backend.ocr.sarvam_doc_ai import selected, extract_document
    if selected():
        return extract_document(pdf_path)
    t0    = time.time()
    fname = os.path.basename(pdf_path)
    doc_id = hashlib.md5(os.path.abspath(pdf_path).encode()).hexdigest()[:12]

    if not force_ocr:
        c = _load_cache(pdf_path)
        if c and not c.get("partial") and not page_failures(c):
            # A cache entry written while a page cap was in force covers only
            # part of the document. Serving it now that the cap allows more
            # would make raising the cap a no-op.
            _missed = int(c.get("truncated_pages") or 0)
            if _missed and (OCR_MAX_PAGES <= 0
                            or OCR_MAX_PAGES > int(c.get("page_count") or 0)):
                log.info("Cache ignored for %s: it was capped at %s of %s pages "
                         "and more can be read now", fname,
                         c.get("page_count"), c.get("page_count_total"))
            else:
                log.info(f"Cache hit: {fname}")
                c["cached"] = True
                return c

    page_count = 0
    if PLUMBER_OK:
        try:
            with pdfplumber.open(pdf_path) as pdf:
                page_count = len(pdf.pages)
        except Exception as e:
            log.warning(f"pdfplumber page count: {e}")

    if not page_count:
        return {"pages":[], "full_text":"", "page_count":0, "cached":False, "elapsed_s":0,
                "status": "incomplete", "partial": True,
                "page_failures": [{"page": None, "code": "SOURCE_UNREADABLE", "method": "unknown"}]}

    # U-5: the cap used to truncate silently — pages past it were never OCR'd,
    # never indexed and never extracted, with nothing in the result to say so.
    total_pages = page_count
    if OCR_MAX_PAGES > 0:
        page_count = min(page_count, OCR_MAX_PAGES)
    if total_pages > page_count:
        log.warning("OCR page cap: %s has %d pages, only the first %d are read "
                    "— THIS CASE IS PARTIAL (raise OCR_MAX_PDF_PAGES, or unset "
                    "it for complete coverage)", fname, total_pages, page_count)

    # Warm up doctr model before batch processing — but only when local OCR is
    # actually part of the configured path.
    # Local models are loaded inside the bounded page worker, not here where
    # a native-library/model startup could escape the page deadline.

    log.info(
        f"OCR v7.0: {fname} — {page_count}p | "
        f"doctr={'OK' if DOCTR_OK else 'MISSING'} | "
        f"tess={'OK' if TESS_OK else 'MISSING'}"
    )

    all_results: Dict[int, str] = {}
    all_methods: Dict[int, str] = {}
    _last_partial = [0.0]        # see the throttle note at the save site
    # Digital pages need no worker/model startup. Use the same canonical
    # routing decision as _process_page; rejected scanner text stays rejected.
    from backend.ocr.native_pdf import inspect_pdf_routing
    routes = inspect_pdf_routing(pdf_path)["pages"][:page_count]
    for i, route in enumerate(routes):
        if route["route"] == "NATIVE_ACCEPTED":
            all_results[i] = route["native_text"]
            all_methods[i] = "native_pdf"
        elif _blank_source_page(pdf_path, i):
            all_results[i] = ""
            all_methods[i] = "blank_verified"

    # ── Sarvam smart pre-pass (cloud + OCR_CLOUD_PROVIDER=sarvam only) ──────
    # Finds the scanned pages, packs ONLY those into a mini-PDF and OCRs them
    # in one chunked Sarvam Vision call (any Indian language, auto-detected).
    # Digital pages stay free on pdfplumber; failure -> {} -> old path runs.
    if len(all_results) < page_count and os.getenv("LLM_MODE", "local").lower() == "cloud":
        try:
            from backend.ocr.sarvam_ocr import sarvam_prepass
            _unal: set = set()
            _blanks = {i for i, method in all_methods.items() if method == "blank_verified"}
            _pre = sarvam_prepass(pdf_path, include_empty=True, unaligned=_unal,
                                  **({"skip_pages": _blanks} if _blanks else {}))
            for _pi, _pt in _pre.items():
                if _pi < page_count and all_methods.get(_pi) != "blank_verified":
                    all_results[_pi] = _pt.strip()
                    # "sarvam_unaligned": the text is Sarvam's, but WHICH page
                    # it sits on could not be established -- reported to the
                    # surveyor (report_prefetch._get_all_pages), never hidden.
                    all_methods[_pi] = ("sarvam_unaligned" if _pi in _unal
                                        else "sarvam_vision" if _pt.strip()
                                        else "sarvam_empty")
            if _pre:
                _empty_pre = sum(1 for _v in _pre.values() if not _v.strip())
                log.info("Sarvam pre-pass recorded %d scanned page(s), %d empty",
                         len(_pre), _empty_pre)
        except Exception as _e:
            log.warning(f"Sarvam pre-pass skipped: {_e}")

    from backend.ocr.page_workers import run_pages, PagePool
    from backend.llm.router import get_case
    with PagePool() as pool:
        for batch_start in range(0, page_count, OCR_PAGE_BATCH_SIZE):
            batch_end     = min(batch_start + OCR_PAGE_BATCH_SIZE, page_count)
            batch_indices = [i for i in range(batch_start, batch_end)
                             if i not in all_results]   # skip pre-pass pages
            if not batch_indices:
                continue
            log.info(f"Batch {batch_start+1}-{batch_end}/{page_count}")

            batch_imgs: Dict[int, Image.Image] = {}
            if PDF2IMAGE_OK and _poppler_path:
                kw = {"dpi": OCR_DPI, "fmt": "jpeg",
                      "first_page": batch_start+1, "last_page": batch_end}
                if _poppler_path:
                    kw["poppler_path"] = _poppler_path
                try:
                    for li, im in enumerate(convert_from_path(pdf_path, **kw)):
                        batch_imgs[batch_start + li] = im
                except Exception as e:
                    log.warning(f"pdf2image batch: {e}")
            if not batch_imgs:
                # poppler-free fallback — without page images every scanned page
                # silently degrades to the (often garbage) pdfplumber text.
                try:
                    import fitz
                    with fitz.open(pdf_path) as _fd:
                        for i in batch_indices:
                            pix = _fd[i].get_pixmap(dpi=min(OCR_DPI, 200))
                            batch_imgs[i] = Image.frombytes(
                                "RGB", (pix.width, pix.height), pix.samples)
                except Exception as e:
                    log.warning(f"fitz rasterize batch: {e}")
            tasks = [(i, (pdf_path, i, batch_imgs.get(i), page_count, doc_id, routes[i])) for i in batch_indices]
            for idx, text, method in run_pages(tasks, OCR_PAGE_WORKERS, OCR_PAGE_TIMEOUT, case=get_case(), pool=pool):
                all_results[idx] = text
                all_methods[idx] = method
                log.info("  p%s: [%s] %s chars", idx + 1, method, len(text))
            del tasks
            batch_imgs.clear()

            # Keep crash-resilience writes throttled across the document.
            if time.time() - _last_partial[0] >= _PARTIAL_SAVE_EVERY_S:
                _save_partial(pdf_path, all_results, all_methods, page_count)
                _last_partial[0] = time.time()

    pages, parts = [], []
    for i in range(page_count):
        t = all_results.get(i, "").strip()
        m = all_methods.get(i, "unknown")
        pages.append({"page": i+1, "text": t, "raw_ocr_text": t, "method": m, "chars": len(t),
                      "verification_status": "NATIVE_ACCEPTED" if m == "native_pdf" else
                      "BLANK_VERIFIED" if m == "blank_verified" else "OCR_TRANSCRIPTION_UNVERIFIED"})
        if t:
            parts.append(f"[Page {i+1}]\n{t}")

    result = {
        "pages":      pages,
        "full_text":  "\n\n".join(parts),
        "page_count": page_count,
        # U-5: what the document actually has, and whether the cap cut it.
        # Callers can now see that pages were left unread instead of the
        # truncation being invisible in the result.
        "page_count_total": total_pages,
        "truncated_pages":  max(0, total_pages - page_count),
        "cached":     False,
        "elapsed_s":  round(time.time() - t0, 1),
    }
    result["page_failures"] = page_failures(result)
    result["partial"] = bool(result["page_failures"] or result["truncated_pages"])
    result["status"] = "incomplete" if result["partial"] else "complete"
    _save_cache(pdf_path, result)
    total_chars = sum(p["chars"] for p in pages)
    log.info(f"OCR done: {fname} — {result['elapsed_s']}s, {total_chars} chars")
    return result


@SR.boundary
def extract_image_text(image_path: str, use_vision: bool = False) -> str:
    from backend.ocr.sarvam_doc_ai import selected, extract_document
    if selected():
        return extract_document(image_path)['full_text']
    c = _load_cache(image_path)
    if c:
        return c.get("full_text", "")
    try:
        img = Image.open(image_path)
    except Exception as e:
        log.warning(f"Cannot open {image_path}: {e}")
        return ""

    # Cloud mode: uploaded photos/scans (JPG/PNG of FIRs, invoices, JIRs in
    # ANY Indian language) go to the cloud OCR dispatcher first.
    if os.getenv("LLM_MODE", "local").lower() == "cloud":
        try:
            import io as _io
            from backend.ocr.sarvam_ocr import cloud_ocr_image as _cloud_ocr
            buf = _io.BytesIO()
            img.save(buf, format="PNG")
            ctext = _cloud_ocr(buf.getvalue())
            if ctext and len(ctext.strip()) >= 10:
                _save_cache(image_path, {"full_text": ctext.strip()})
                return ctext.strip()
            if os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower() == "sarvam":
                # SARVAM-ONLY MODE: no doctr/Tesseract for images either.
                log.warning(f"{image_path}: Sarvam OCR empty — sarvam-only mode, no local OCR")
                _save_cache(image_path, {"full_text": ""})
                return ""
        except Exception as _e:
            log.warning(f"cloud image OCR failed ({_e}) — falling back to local")

    if DOCTR_OK:
        doctr_text, doctr_conf = _doctr_ocr_image(img)
        if _is_text_usable(doctr_text) and doctr_conf >= 0.65:
            _save_cache(image_path, {"full_text": doctr_text})
            return doctr_text

    tess, tess_conf = _tesseract_ocr(img)
    if _is_text_usable(tess) and tess_conf >= OCR_LLM_CLEAN_THRESHOLD:
        _save_cache(image_path, {"full_text": tess})
        return tess

    if OCR_LLM_CLEAN_ENABLED and tess and len(tess.strip()) > 50:
        _save_cache(image_path, {"full_text": tess, "raw_ocr_text": tess,
                                "verification_status": "OCR_TRANSCRIPTION_UNVERIFIED"})
        return tess

    _save_cache(image_path, {"full_text": tess})
    return tess
@SR.boundary
def _ocr_page_image(png_bytes: bytes, filename: str = "", page_num: int = 0) -> tuple:
    """
    Route scanned page through correct OCR based on LLM_MODE.
    Returns (text, method_name).
    Cloud mode: Google Vision API (~300ms, handles tables/stamps/handwriting)
    Local mode: doctr → Tesseract (original logic)
    """
    _llm_mode = os.getenv("LLM_MODE", "local").lower()
    if _llm_mode == "cloud":
        from backend.ocr.sarvam_ocr import cloud_ocr_image as _cloud_ocr
        text = _cloud_ocr(png_bytes)
        _prov = os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower()
        if text.strip():
            return text, f"cloud_{_prov}"
        return "", f"cloud_{_prov}_empty"
    # Local mode: original doctr + Tesseract logic (unchanged)
    return None, "use_local_ocr"  # Signal to use existing local OCR path


