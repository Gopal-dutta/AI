"""
sarvam_ocr.py — Sarvam Vision (Document Digitization) OCR for AKG ClaimBrain
=============================================================================
v2 — automatic language for ALL 22 Indian languages + smart scanned-page
pre-pass so mixed digital/scanned PDFs cost only what needs OCR.

PLACEMENT:  backend/ocr/sarvam_ocr.py   (new file, sits next to engine.py)

What Sarvam Vision does:  scanned/handwritten page in ANY Indian language or
English -> selectable text in the SAME language, layout preserved. Claude
(Haiku/Sonnet) then reads that Indic text natively and writes the English
report — no separate translation step.

LANGUAGE — automatic by default:
  SARVAM_OCR_LANGUAGE=auto  (default) -> job is created WITHOUT a language
  hint; Sarvam Vision auto-detects script, including language switches inside
  one document. If the API insists on a hint, we retry once with "hi-IN"
  (a soft hint — other scripts are still read). You may pin a code when a
  whole case is one language for best accuracy:
    hi-IN Hindi      bn-IN Bengali    ta-IN Tamil      te-IN Telugu
    kn-IN Kannada    ml-IN Malayalam  mr-IN Marathi    gu-IN Gujarati
    pa-IN Punjabi    or-IN Odia       as-IN Assamese   ur-IN Urdu
    sa-IN Sanskrit   kok-IN Konkani   mai-IN Maithili  ne-IN Nepali
    sd-IN Sindhi     doi-IN Dogri     mni-IN Manipuri  sat-IN Santali
    ks-IN Kashmiri   brx-IN Bodo      en-IN English
  After OCR we also DETECT the script from the output (Unicode ranges) and
  log/store it, so you can see per-document what language came back.

Env:
  SARVAM_API_KEY        — subscription key from dashboard.sarvam.ai
  OCR_CLOUD_PROVIDER    — "sarvam" | "google"  (default google = old behaviour)
  SARVAM_OCR_LANGUAGE   — "auto" (default) or a code from the table above
  SARVAM_JOB_PAGE_LIMIT — pages per job (API cap, default 10)
  SARVAM_OCR_TIMEOUT    — seconds per job (default 300)

Caching: storage/ocr_cache/sarvam/{sha1}.json — re-indexing the same file
costs zero credits.
"""
from __future__ import annotations
from backend import strict_runtime as SR

import hashlib
import io
import json
import logging
import os
import re
import tempfile
import time
import zipfile
from typing import Dict, List, Optional

log = logging.getLogger(__name__)

_PAGE_LIMIT_DEFAULT = 10
_TIMEOUT_DEFAULT = 300
# bump when output post-processing changes (v2: per-page split + blob strip)
_CACHE_V = b"v2"

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_CACHE_DIR = os.path.join(PROJECT_ROOT, "storage", "ocr_cache", "sarvam")

# Unicode block -> script/language guess (post-OCR detection, for logging/meta)
_SCRIPT_RANGES = [
    ((0x0900, 0x097F), "Devanagari (Hindi/Marathi/Sanskrit/...)"),
    ((0x0980, 0x09FF), "Bengali/Assamese"),
    ((0x0A00, 0x0A7F), "Gurmukhi (Punjabi)"),
    ((0x0A80, 0x0AFF), "Gujarati"),
    ((0x0B00, 0x0B7F), "Odia"),
    ((0x0B80, 0x0BFF), "Tamil"),
    ((0x0C00, 0x0C7F), "Telugu"),
    ((0x0C80, 0x0CFF), "Kannada"),
    ((0x0D00, 0x0D7F), "Malayalam"),
    ((0x0600, 0x06FF), "Arabic script (Urdu/Sindhi/Kashmiri)"),
    ((0x1C50, 0x1C7F), "Ol Chiki (Santali)"),
    ((0xABC0, 0xABFF), "Meetei Mayek (Manipuri)"),
]


def detect_script(text: str) -> str:
    """Best-effort script detection from OCR output (for logs/metadata)."""
    counts: Dict[str, int] = {}
    for ch in text[:4000]:
        cp = ord(ch)
        for (lo, hi), name in _SCRIPT_RANGES:
            if lo <= cp <= hi:
                counts[name] = counts.get(name, 0) + 1
                break
    if not counts:
        return "Latin/English"
    return max(counts, key=counts.get)


# ── internals ─────────────────────────────────────────────────────────────────
def _api_key() -> str:
    return os.getenv("SARVAM_API_KEY", "").strip()


def _client():
    from sarvamai import SarvamAI  # pip install sarvamai
    return SarvamAI(api_subscription_key=_api_key())


def _sha1_of(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _cache_get(key: str) -> Optional[dict]:
    try:
        fp = os.path.join(_CACHE_DIR, f"{key}.json")
        if os.path.exists(fp):
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
                pages = d.get("pages")
                return d if isinstance(pages, list) and pages and all(
                    isinstance(p, str) and p.strip() for p in pages) else None
    except Exception:
        pass
    return None


def _cache_put(key: str, pages: List[str], meta: Optional[dict] = None) -> None:
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        payload = {"pages": pages}
        if meta:
            payload["meta"] = meta
        with open(os.path.join(_CACHE_DIR, f"{key}.json"), "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except Exception as e:
        log.debug("sarvam cache write skipped: %s", e)


def _extract_pages_from_zip(zip_bytes: bytes) -> List[str]:
    """Job output ZIP -> ordered page texts. Prefer the always-included JSON
    (page-level blocks); fall back to md/html files in name order."""
    pages: List[str] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except Exception as e:
        log.error("sarvam: output not a zip (%s)", e)
        return pages
    names = sorted(zf.namelist())
    for n in names:
        if n.lower().endswith(".json"):
            try:
                data = json.loads(zf.read(n).decode("utf-8", "replace"))
                plist = data.get("pages") if isinstance(data, dict) else data
                if isinstance(plist, list) and plist:
                    for pg in plist:
                        if isinstance(pg, dict):
                            blocks = pg.get("blocks") or []
                            txt = "\n".join(
                                (b.get("text") or "").strip()
                                for b in blocks if isinstance(b, dict)
                            ).strip()
                            if not txt:
                                txt = (pg.get("text") or pg.get("markdown") or "").strip()
                            pages.append(txt)
                        elif isinstance(pg, str):
                            pages.append(pg.strip())
                    if any(pages):
                        return pages
                    pages = []
            except Exception as e:
                log.debug("sarvam json parse (%s): %s", n, e)
    for n in names:
        if n.lower().endswith((".md", ".html", ".htm", ".txt")):
            try:
                pages.append(zf.read(n).decode("utf-8", "replace").strip())
            except Exception:
                pass
    return pages


def _accepts_timeout(fn) -> bool:
    try:
        import inspect
        return "timeout" in inspect.signature(fn).parameters
    except Exception:
        return False


# Sarvam Document Intelligence exposes ONE model (the API has no model
# selector) — output_format is the only quality knob: "md" keeps table and
# heading structure, "html" is richer but noisier for downstream chunking.
_OUT_FMT = os.getenv("SARVAM_OCR_OUTPUT_FORMAT", "md").strip().lower() or "md"


@SR.provider
def _create_job(api, language: str):
    """Create a digitization job. language='auto' -> try WITHOUT the hint
    first (Sarvam Vision auto-detects scripts); retry with hi-IN soft hint if
    the API/SDK requires the parameter."""
    SR.checkpoint()
    if SR.enabled() and language == "auto":
        SR.fail("STRICT_OCR_EXPLICIT_LANGUAGE_REQUIRED")
    if SR.enabled():
        SR.fail("STRICT_SARVAM_LEGACY_SDK_DISABLED")
    create = getattr(api, "create_job")
    if language == "auto":
        try:
            return create(output_format=_OUT_FMT)
        except TypeError:
            pass
        except Exception as e:
            log.debug("sarvam create_job without language: %s — retrying with hint", e)
        return create(language="hi-IN", output_format=_OUT_FMT)
    return create(language=language, output_format=_OUT_FMT)


# Sarvam md/html output embeds each scanned page as a base64 data-URI image
# (100K+ chars of noise per page) and returns ONE md file for the whole job,
# not one per page. Strip the blobs and split the md back into per-page texts
# (each page opens with its embedded image, so the markers ARE the page breaks).
_IMG_MD_RE = re.compile(r"!\[[^\]]*\]\(data:image/[^)]*\)")


def _normalize_job_pages(pages: List[str], expected: int) -> List[str]:
    if expected > 1 and len(pages) == 1 and pages[0]:
        n_markers = len(_IMG_MD_RE.findall(pages[0]))
        segs = [s.strip() for s in _IMG_MD_RE.split(pages[0])]
        segs = [s for s in segs if s]
        if n_markers == expected and len(segs) == expected:
            pages = segs
        elif n_markers == expected:
            # some pages came back empty — resplit keeping positional slots
            segs = _IMG_MD_RE.split(pages[0])
            head = segs[0].strip()
            body = segs[1:]  # one slot per marker/page
            if head and body:
                body[0] = (head + "\n" + body[0]).strip()
            if len(body) == expected:
                pages = [s.strip() for s in body]
    return [_IMG_MD_RE.sub("", p).strip() for p in pages]


def _pdf_page_count(file_path: str) -> int:
    if not file_path.lower().endswith(".pdf"):
        return 1
    try:
        from pypdf import PdfReader
        return len(PdfReader(file_path).pages)
    except Exception:
        return 0


# Sarvam's md output for a multi-page job is ONE text whose pages are joined
# by a markdown thematic break -- a line holding only "---" between blank
# lines. Measured on the real OCR cache: a 4-page FIR came back as one text
# with 3 breaks, a 3-page account statement with 2. A page that itself prints
# a horizontal rule adds a break, which is why the count must MATCH before the
# text is split (see _align_to_pages).
_PAGE_SEP_RE = re.compile(r"\n[ \t]*\n[ \t]*-{3,}[ \t]*\n[ \t]*\n")


def _split_on_separators(pages: List[str]) -> List[str]:
    """Every text split at the page separators, in order (blank parts kept:
    a blank page is a real page slot)."""
    out: List[str] = []
    for p in pages:
        out.extend(x.strip() for x in _PAGE_SEP_RE.split("\n\n" + (p or "") + "\n\n"))
    return out


def _align_to_pages(pages: List[str], expected: int, label: str = ""):
    """(texts, uncertain) -- exactly one text slot per source page, in order.

    A long PDF is OCR'd as several <=10-page jobs and the results are
    CONCATENATED, so position i of the joined list is taken to be source page i.
    A job that returns fewer texts than the pages it was given shifts every
    following page by one — page 17's text is filed under page 16, for the rest
    of the document, silently. Callers then attribute a value to the wrong page
    (citations, extraction windows, `sarvam_prepass`'s index mapping).

    1. As many texts as pages: taken as they are.
    2. Otherwise, when splitting at Sarvam's page separators yields EXACTLY one
       part per page, that split is the page alignment (deterministic).
    3. Otherwise the alignment is AMBIGUOUS: nothing is dropped (a short answer
       is padded with blank slots, a long one folds its surplus into the last
       slot) and `uncertain` is True, so the caller marks those pages instead
       of presenting a guessed page number as a fact.
    """
    if expected <= 0:
        return list(pages), False
    n = len(pages)
    if n == expected:
        return list(pages), False
    if n and any((p or "").strip() for p in pages):
        parts = _split_on_separators(pages)
        if len(parts) == expected:
            return parts, False
    where = f" of {label}" if label else ""
    if n < expected:
        log.warning("sarvam OCR returned %d text(s) for %d page(s)%s and its page "
                    "separators do not match -- page ALIGNMENT UNCERTAIN; the text "
                    "is kept and the missing slot(s) recorded blank", n, expected, where)
        return list(pages) + [""] * (expected - n), True
    log.warning("sarvam OCR returned %d text(s) for %d page(s)%s -- page ALIGNMENT "
                "UNCERTAIN; the surplus is appended to the last page rather than "
                "dropped", n, expected, where)
    head = list(pages[:expected - 1])
    tail = "\n\n".join(p for p in pages[expected - 1:] if p and p.strip())
    return head + [tail], True


def _repair_cached(pages: List[str]):
    """(pages, uncertain) for a cache entry written before separator splitting:
    [whole text, "", "", ...] is re-split for free when its separators match
    the slot count. Idempotent on an already aligned entry."""
    if len(pages) > 1 and (pages[0] or "").strip() \
            and not any((p or "").strip() for p in pages[1:]):
        parts = _split_on_separators(pages[:1])
        if len(parts) == len(pages):
            return parts, False
        if len(parts) > 1:              # a multi-page text that cannot be placed
            return pages, True
    return pages, False


def _run_one_job(file_path: str, language: str, timeout: int) -> List[str]:
    """One digitization job (<= page limit pages). Tries both SDK surfaces
    from Sarvam docs so minor SDK renames don't break the pipeline."""
    if SR.enabled():
        from backend.ocr.sarvam_doc_ai import extract_document
        return [p['text'] for p in extract_document(file_path, language)['pages']]
    client = _client()
    for attr in ("document_intelligence", "document_digitization", "doc_digitization"):
        api = getattr(client, attr, None)
        if api is None:
            continue
        if getattr(api, "create_job", None) is not None:
            job = _create_job(api, language)
            job.upload_file(file_path)
            job.start()
            if hasattr(job, "wait_until_complete"):
                if _accepts_timeout(job.wait_until_complete):
                    job.wait_until_complete(timeout=timeout)
                else:
                    job.wait_until_complete()
            else:
                t0 = time.time()
                while time.time() - t0 < timeout:
                    st = str(getattr(job, "status", lambda: "")()).lower()
                    if st in ("completed", "succeeded", "success", "done"):
                        break
                    if st in ("failed", "error"):
                        raise RuntimeError(f"sarvam job failed: {st}")
                    time.sleep(3)
            with tempfile.TemporaryDirectory() as td:
                out_zip = os.path.join(td, "out.zip")
                job.download_output(out_zip)
                with open(out_zip, "rb") as f:
                    return _normalize_job_pages(
                        _extract_pages_from_zip(f.read()),
                        _pdf_page_count(file_path),
                    )
        digitize = getattr(api, "digitize", None)
        if digitize is not None:
            kwargs = dict(file_path=file_path, output_format=_OUT_FMT)
            if language != "auto":
                kwargs["language"] = language
            resp = digitize(**kwargs)
            pages = []
            for pg in getattr(resp, "pages", []) or []:
                blocks = getattr(pg, "blocks", None) or []
                txt = "\n".join((getattr(b, "text", "") or "").strip() for b in blocks).strip()
                pages.append(txt or (getattr(pg, "text", "") or ""))
            if pages:
                return pages
    raise RuntimeError(
        "sarvamai SDK surface not recognized — run test_sarvam_key.py; it prints "
        "the client attributes so the correct method name can be wired in one line."
    )


# ── public API ────────────────────────────────────────────────────────────────
@SR.boundary
def sarvam_ocr_pdf(pdf_path: str, language: Optional[str] = None,
                   unaligned: Optional[set] = None) -> List[str]:
    """OCR a whole PDF via Sarvam Vision. Auto-splits into <=10-page jobs,
    preserves order, caches by file hash, auto language by default.
    Returns page texts in the ORIGINAL language of the document, one per
    source page. `unaligned`, when given, receives the 0-based indices of the
    pages whose placement could not be established (_align_to_pages)."""
    if SR.enabled():
        from backend.ocr.sarvam_doc_ai import extract_document
        return [p['text'] for p in extract_document(pdf_path, language)['pages']]
    _unal = unaligned if unaligned is not None else set()
    if not _api_key():
        SR.fail("STRICT_PROVIDER_KEY_MISSING")
        log.warning("SARVAM_API_KEY not set — sarvam OCR skipped")
        return []
    language = (language or os.getenv("SARVAM_OCR_LANGUAGE", "auto")).strip() or "auto"
    timeout = int(os.getenv("SARVAM_OCR_TIMEOUT", str(_TIMEOUT_DEFAULT)))
    limit = int(os.getenv("SARVAM_JOB_PAGE_LIMIT", str(_PAGE_LIMIT_DEFAULT)))

    with open(pdf_path, "rb") as f:
        raw = f.read()
    ck = _sha1_of(raw + language.encode() + _CACHE_V)
    cached = _cache_get(ck)
    if cached is not None:
        pages, bad = _repair_cached(cached["pages"])
        _unal.update(int(i) for i in (cached.get("meta") or {}).get("unaligned") or [])
        if bad:
            _unal.update(range(len(pages)))
        log.info("sarvam OCR cache hit: %s (%d pages)", os.path.basename(pdf_path), len(pages))
        return pages

    try:
        from pypdf import PdfReader, PdfWriter
        reader = PdfReader(io.BytesIO(raw))
        n = len(reader.pages)
    except Exception as e:
        log.warning("sarvam: pypdf read failed (%s) — sending file whole", e)
        reader, n = None, 0

    all_pages: List[str] = []
    _base = os.path.basename(pdf_path)
    try:
        if reader is None or n <= limit:
            all_pages, bad = _align_to_pages(
                _run_one_job(pdf_path, language, timeout), n, _base)
            if bad:
                _unal.update(range(len(all_pages)))
        else:
            for start in range(0, n, limit):
                stop = min(start + limit, n)
                w = PdfWriter()
                for i in range(start, stop):
                    w.add_page(reader.pages[i])
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                    w.write(tf)
                    chunk = tf.name
                try:
                    # Each chunk is aligned to ITS OWN page count before being
                    # appended, so a short answer cannot shift the chunks after
                    # it (see _align_to_pages).
                    part, bad = _align_to_pages(
                        _run_one_job(chunk, language, timeout), stop - start,
                        "%s pages %d-%d" % (_base, start + 1, stop))
                    if bad:
                        _unal.update(range(start, stop))
                    all_pages.extend(part)
                finally:
                    try: os.unlink(chunk)
                    except Exception: pass
    except Exception as e:
        log.error("sarvam OCR failed for %s: %s", pdf_path, e)
        return []

    if any(p.strip() for p in all_pages):
        script = detect_script("\n".join(all_pages))
        log.info("sarvam OCR done: %s — %d pages — detected script: %s",
                 os.path.basename(pdf_path), len(all_pages), script)
        _cache_put(ck, all_pages, meta={"detected_script": script, "language_hint": language,
                                        "unaligned": sorted(_unal)})
    return all_pages


@SR.boundary
def sarvam_prepass(pdf_path: str, include_empty: bool = False,
                   unaligned: Optional[set] = None, skip_pages: Optional[set] = None) -> Dict[int, str]:
    """SMART PRE-PASS for engine.extract_pdf_text (cloud+sarvam mode).

    1. pdfplumber finds which pages already have usable digital text (free).
    2. ONLY the scanned/empty pages are packed into a mini-PDF (order kept).
    3. ONE chunked Sarvam call OCRs just those pages (pay only what needs OCR).
    4. Returns {original_page_index: text} for the OCR'd pages; digital pages
       are left for the normal pdfplumber path.  With ``include_empty=True``,
       a completed-but-empty OCR result is retained as ``""`` so the caller
       can record the attempt and avoid buying the identical page OCR again.
       `unaligned`, when given, receives the ORIGINAL page indices whose OCR
       page placement is uncertain (sarvam_ocr_pdf).
       `skip_pages` contains zero-based pages independently verified blank by
       the engine. They are not submitted or charged again during a retry.

    Any failure returns {} — the engine then falls back to its existing
    per-page Google/local pipeline, so indexing never dies.
    """
    if os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower() != "sarvam":
        return {}
    if SR.enabled():
        from backend.ocr.sarvam_doc_ai import extract_document
        return {p['page']-1: p['text'] for p in extract_document(pdf_path)['pages']
                if p['method'] == 'sarvam_doc_ai' and p['page']-1 not in (skip_pages or set())}
    if not _api_key():
        return {}
    try:
        import pdfplumber
        from pypdf import PdfReader, PdfWriter
    except Exception as e:
        log.warning("sarvam prepass deps missing: %s", e)
        return {}

    # Full-page raster scans need OCR even when a scanner app embedded its own
    # (garbage) text layer — structural detection, not text-length guessing.
    try:
        from backend.ocr.engine import _scanned_page_set
        img_scans = _scanned_page_set(pdf_path)
    except Exception:
        img_scans = set()

    scanned_idx: List[int] = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for i, pg in enumerate(pdf.pages):
                if i in (skip_pages or set()):
                    continue
                try:
                    t = (pg.extract_text() or "").strip()
                except Exception:
                    t = ""
                # scanned = full-page image OR no real digital text
                if i in img_scans or len(t) < 40:
                    scanned_idx.append(i)
    except Exception as e:
        log.warning("sarvam prepass plumber scan failed: %s", e)
        return {}

    if not scanned_idx:
        return {}
    log.info("sarvam prepass: %d/%s pages need OCR -> one chunked Sarvam call",
             len(scanned_idx), os.path.basename(pdf_path))

    try:
        reader = PdfReader(pdf_path)
        w = PdfWriter()
        for i in scanned_idx:
            w.add_page(reader.pages[i])
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
            w.write(tf)
            mini = tf.name
    except Exception as e:
        log.warning("sarvam prepass mini-pdf failed: %s", e)
        return {}

    _mini_unal: set = set()
    try:
        texts = sarvam_ocr_pdf(mini, unaligned=_mini_unal)
    finally:
        try: os.unlink(mini)
        except Exception: pass

    if not texts:
        return {}
    if unaligned is not None:
        unaligned.update(scanned_idx[i] for i in _mini_unal if i < len(scanned_idx))
    out: Dict[int, str] = {}
    for pos, orig_idx in enumerate(scanned_idx):
        if pos < len(texts):
            value = texts[pos].strip()
            if value or include_empty:
                out[orig_idx] = value
    return out


@SR.boundary
def sarvam_ocr_image_bytes(image_bytes: bytes, language: Optional[str] = None) -> str:
    """OCR one page image (PNG/JPEG bytes). Signature-compatible replacement
    for _google_vision_ocr(image_bytes)."""
    if SR.enabled():
        # Byte-only compatibility has no original filename/hash provenance.
        # File-based strict ingestion/engine paths above retain both.
        SR.fail("STRICT_SARVAM_SOURCE_PATH_REQUIRED")
    if not _api_key():
        SR.fail("STRICT_PROVIDER_KEY_MISSING")
        return ""
    language = (language or os.getenv("SARVAM_OCR_LANGUAGE", "auto")).strip() or "auto"
    timeout = int(os.getenv("SARVAM_OCR_TIMEOUT", str(_TIMEOUT_DEFAULT)))
    ck = _sha1_of(image_bytes + language.encode() + _CACHE_V)
    cached = _cache_get(ck)
    if cached is not None:
        pages, _ = _repair_cached(cached["pages"])
        return "\n".join(pages)
    suffix = ".png" if image_bytes[:8].startswith(b"\x89PNG") else ".jpg"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
        tf.write(image_bytes)
        img_path = tf.name
    try:
        pages = _run_one_job(img_path, language, timeout)
    except Exception as e:
        log.error("sarvam image OCR failed: %s", e)
        return ""
    finally:
        try: os.unlink(img_path)
        except Exception: pass
    txt = [p for p in pages if p.strip()]
    if txt:
        _cache_put(ck, txt, meta={"detected_script": detect_script("\n".join(txt))})
    return "\n".join(txt)


@SR.boundary
def cloud_ocr_image(image_bytes: bytes) -> str:
    """Provider dispatcher for PER-PAGE image OCR.
    OCR_CLOUD_PROVIDER=sarvam -> Sarvam Vision (auto language);
    anything else            -> existing Google Vision path, unchanged.
    Sarvam empty/failed      -> automatic Google fallback (never dies)."""
    provider = os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower()
    if provider == "sarvam":
        # SARVAM-ONLY MODE: no Google/doctr/Tesseract fallback. If Sarvam
        # returns nothing, the page simply has no OCR text (digital pages are
        # unaffected — they never reach here; pdfplumber reads them for free).
        txt = sarvam_ocr_image_bytes(image_bytes)
        if not txt.strip():
            log.warning("sarvam OCR returned empty — sarvam-only mode, no other OCR attempted")
        return txt
    from backend.ocr.engine import _google_vision_ocr
    return _google_vision_ocr(image_bytes)
