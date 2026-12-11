"""Document quality: document -> page -> region (DOCINT-1A). Field quality is each
DocumentFact's own status.

Assessed from what the offline route actually knows: the routing decision (native /
OCR / rejected text layer), whether a cached transcription exists, the text itself
(blank, garbled-token ratio, unreadable markers), duplicate pages (same normalized
text), tables found and their quality. What cannot be assessed offline (rotation and
blur need image analysis) is listed in `not_assessed`, never reported as fine.

One bad page never fails a document: the document status is the WORST page status only
for display; every page keeps its own status and usable pages stay usable.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from backend.docint.schemas import ExtractedTable, sha

READABLE, LOW_QUALITY, BLANK, UNREADABLE, OCR_NOT_AVAILABLE = (
    "READABLE", "LOW_QUALITY", "BLANK", "UNREADABLE", "OCR_NOT_AVAILABLE")
_ORDER = {READABLE: 0, BLANK: 1, LOW_QUALITY: 2, OCR_NOT_AVAILABLE: 3, UNREADABLE: 4}
_UNREADABLE_MARK = re.compile(r"\[(?:illegible|unclear|unreadable)[^\]]*\]", re.I)
_HANDWRITING = re.compile(r"\bhand[\s-]?writ\w*|\[(?:illegible|unclear)", re.I)
_TOKEN = re.compile(r"\S+")


def _garbled_ratio(text: str) -> float:
    toks = _TOKEN.findall(text)
    if not toks:
        return 0.0
    bad = sum(1 for t in toks if len(t) > 2 and sum(ch.isalnum() for ch in t) / len(t) < 0.5)
    return round(bad / len(toks), 3)


def page_quality(page: Dict[str, Any], tables: List[ExtractedTable]) -> Dict[str, Any]:
    text = str(page.get("text") or "")
    flags = list(page.get("flags") or [])
    chars = len(text.strip())
    garbled = _garbled_ratio(text)
    regions = [dict(region=t.table_id, kind="table", status=t.quality.get("status")) for t in tables]
    for m in _UNREADABLE_MARK.finditer(text):
        regions.append(dict(region="chars %d-%d" % (m.start(), m.end()), kind="unreadable_marker",
                            status=UNREADABLE, excerpt=m.group(0)))
    if page.get("ocr_required") and not page.get("ocr_available"):
        status = OCR_NOT_AVAILABLE
        flags.append("IMAGE_ONLY_NO_CACHED_OCR")
    elif chars == 0:
        status = BLANK
    elif garbled > 0.35 or chars < 25:
        status = LOW_QUALITY
    else:
        status = READABLE
    if page.get("ocr_required"):
        flags.append("OCR_TRANSCRIPTION_UNVERIFIED")
    if _HANDWRITING.search(text):
        flags.append("HANDWRITING_SUSPECTED")
    if any(r["kind"] == "unreadable_marker" for r in regions):
        flags.append("UNREADABLE_REGIONS")
    return dict(page=page.get("page"), sheet=page.get("sheet", ""), method=page.get("method"),
                ocr_required=bool(page.get("ocr_required")), ocr_available=bool(page.get("ocr_available")),
                status=status, text_chars=chars, garbled_token_ratio=garbled, tables=len(tables),
                regions=regions, flags=sorted(set(flags)), signals=page.get("signals") or {})


def document_quality(doc: Dict[str, Any], tables: List[ExtractedTable]) -> Dict[str, Any]:
    pages = []
    seen: Dict[str, Any] = {}
    for p in doc.get("pages") or []:
        q = page_quality(p, [t for t in tables if t.page == p.get("page") and t.sheet == p.get("sheet", "")])
        norm = re.sub(r"\s+", " ", str(p.get("text") or "")).strip().lower()
        if len(norm) > 40:
            h = sha(norm)
            if h in seen:
                q["flags"].append("DUPLICATE_OF_PAGE_%s" % seen[h])
            else:
                seen[h] = p.get("page")
        pages.append(q)
    methods = {p["method"] for p in pages if p["method"] not in ("none", "")}
    native = any(p["method"] in ("native_pdf", "docx", "xlsx", "csv", "txt") for p in pages)
    ocr = any(p["ocr_required"] for p in pages)
    worst = max((p["status"] for p in pages), key=lambda s: _ORDER[s], default=UNREADABLE)
    usable = [p["page"] for p in pages if p["status"] in (READABLE, LOW_QUALITY)]
    # a page sequence with a hole is a missing page only for page-addressed sources
    nums = sorted(p["page"] for p in pages if isinstance(p["page"], int) and not p["sheet"])
    missing = sorted(set(range(1, nums[-1] + 1)) - set(nums)) if nums else []
    return dict(
        overall=(UNREADABLE if not usable else worst if worst in (READABLE, BLANK) else "PARTIAL_" + worst),
        mode=("mixed" if native and ocr else "ocr" if ocr else "native" if native else "none"),
        methods=sorted(methods), page_count=len(pages), usable_pages=usable,
        ocr_pages=[p["page"] for p in pages if p["ocr_required"]],
        ocr_missing_pages=[p["page"] for p in pages if p["status"] == OCR_NOT_AVAILABLE],
        blank_pages=[p["page"] for p in pages if p["status"] == BLANK],
        duplicate_pages=[p["page"] for p in pages if any(f.startswith("DUPLICATE_OF_PAGE_") for f in p["flags"])],
        handwriting_pages=[p["page"] for p in pages if "HANDWRITING_SUSPECTED" in p["flags"]],
        missing_pages=missing,
        table_quality={t.table_id: t.quality.get("status") for t in tables},
        abstained=list(doc.get("abstained") or []),
        not_assessed=["rotation", "blur", "glare"] + (["image_quality"] if doc.get("modality") == "image" else []),
        pages=pages)
