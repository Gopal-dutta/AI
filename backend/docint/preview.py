"""DOCINT-P3 original-source preview: the immutable original, bound to (case, physical document, version, hash).

Read-only. The original bytes are located through the ONE case-folder resolver (`session_upload_dir`), or, for a
superseded / removed version, the archived copy whose SHA-256 equals the version's content hash; the requested hash is
re-verified against the bytes on every request. Rendering never writes or executes the original:

  PDF     the page rasterised by PyMuPDF (PNG); highlight rectangles ONLY where the requested excerpt is found in
          that page's own text layer (`search_for`) -- otherwise `geometry: UNAVAILABLE`, never an invented region
  image   decoded and re-encoded as PNG by Pillow (EXIF orientation applied)
  DOCX / XLSX / CSV / TXT   no raster renderer exists offline: the structured text preview of the card's own
          extraction (the page / sheet text and every table row with cell addresses), marked as such

Distinct outcomes: DOCUMENT_NOT_FOUND / SOURCE_MISSING (404), SOURCE_HASH_MISMATCH / VERSION_NOT_AVAILABLE (409),
PREVIEW_UNSUPPORTED (415), PAGE_OUT_OF_RANGE (422).
"""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
from typing import Any, Dict, Optional

PREVIEW_VERSION = "docint-preview-1.0"
_IMAGES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
_TEXTUAL = {".docx", ".xlsx", ".csv", ".txt"}


class PreviewError(Exception):
    def __init__(self, status: int, code: str, detail: str = ""):
        super().__init__(code)
        self.status, self.code, self.detail = status, code, detail


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def locate(case_id: str, name: str, version_id: Optional[str], content_hash: Optional[str], result: Dict[str, Any]) -> Dict[str, Any]:
    """The original file of one document version, its hash verified."""
    from backend.rag.ingestion import session_upload_dir
    versions = result.get("document_versions") or {}
    card = next((c for c in result.get("cards") or [] if (c.get("identification") or {}).get("name") == name), None)
    vid = version_id or (card or {}).get("document_version_id")
    ver = versions.get(vid) if vid else None
    if card is None and ver is None:
        raise PreviewError(404, "DOCUMENT_NOT_FOUND", "no such document in this case")
    want = content_hash or (ver or {}).get("content_hash") or ((card or {}).get("identification") or {}).get("sha256")
    folder = Path(session_upload_dir(case_id))
    candidates = []
    if card is not None and (card.get("document_version_id") == vid or not vid):
        candidates.append(folder / name)
    if ver:
        if ver.get("archived_source_reference"):
            candidates.append(Path(ver["archived_source_reference"]))
        for sub in (".superseded", ".removed"):
            d = folder / sub
            if d.is_dir():
                candidates += [p for p in d.iterdir() if p.is_file()]
    seen_missing = True
    for p in candidates:
        if not p.is_file():
            continue
        seen_missing = False
        try:
            if p.resolve().relative_to(folder.resolve()) is None:
                continue
        except ValueError:
            continue        # never serve a path outside the case folder
        if _sha(str(p)) == want:
            return dict(path=str(p), name=name, version_id=vid, content_hash=want,
                        current=card is not None and card.get("document_version_id") == vid)
    if seen_missing:
        raise PreviewError(404, "SOURCE_MISSING", "the original file is not on disk")
    raise PreviewError(409, "SOURCE_HASH_MISMATCH" if card is not None and card.get("document_version_id") == vid
                       else "VERSION_NOT_AVAILABLE", "no original with the requested content hash is available")


def render(loc: Dict[str, Any], card: Optional[Dict[str, Any]], page: int = 1, highlight: str = "",
           zoom: float = 1.5) -> Dict[str, Any]:
    ext = os.path.splitext(loc["name"])[1].lower()
    if ext == ".pdf":
        import fitz
        with fitz.open(loc["path"]) as doc:
            if page < 1 or page > doc.page_count:
                raise PreviewError(422, "PAGE_OUT_OF_RANGE", "the document has %d page(s)" % doc.page_count)
            pg = doc[page - 1]
            rects = [list(r) for r in pg.search_for(highlight)] if highlight and highlight.strip() else []
            for r in rects:
                pg.add_highlight_annot(fitz.Rect(r))      # on the in-memory copy only: the file is never saved
            png = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), annots=True).tobytes("png")
            return dict(media_type="image/png", content=png, pages=doc.page_count, page=page,
                        geometry="TEXT_LAYER_MATCH" if rects else ("UNAVAILABLE" if highlight else "NOT_REQUESTED"),
                        highlight_rects=rects)
    if ext in _IMAGES:
        from PIL import Image, ImageOps
        with Image.open(loc["path"]) as im:
            im = ImageOps.exif_transpose(im)
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "PNG")
        return dict(media_type="image/png", content=buf.getvalue(), pages=1, page=1,
                    geometry="UNAVAILABLE" if highlight else "NOT_REQUESTED", highlight_rects=[])
    if ext in _TEXTUAL:
        fe = (card or {}).get("full_extraction") or {}
        units = [dict(page=p.get("page"), sheet=p.get("sheet") or "", text=p.get("text") or "") for p in fe.get("pages") or []]
        tables = [dict(table_id=t.get("table_id"), page=t.get("page"), sheet=t.get("sheet") or "",
                       rows=[[dict(cell=(c.get("ref") or {}).get("cell"), text=c.get("raw_text") or c.get("text") or "")
                              for c in r] for r in t.get("rows") or []]) for t in fe.get("tables") or []]
        return dict(media_type="application/json", structured=dict(
            kind="STRUCTURED_TEXT_PREVIEW", note="no offline raster renderer for this format: the document's own "
            "extracted text and cells (with addresses) are shown; the original bytes are unchanged", units=units,
            tables=tables, highlight=highlight, geometry="TEXT_REFERENCE_ONLY"))
    raise PreviewError(415, "PREVIEW_UNSUPPORTED", "no preview for %s files" % (ext or "extension-less"))
