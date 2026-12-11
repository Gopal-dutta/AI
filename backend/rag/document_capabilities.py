"""The ONE document-capability registry (GEF v1).

Each file extension maps to what the ingestion path can actually do with it: a status
(SUPPORTED / PARTIAL / UNSUPPORTED / REVIEW_REQUIRED), the extraction route
`ingestion._extract_text_from_file` takes, and what provenance the route keeps (page,
sheet, cell, table, formula, OCR). `ingestion.ALLOWED_EXTENSIONS` is derived from it, so
the upload gate, the extractor and this registry can never disagree.

An extension in the registry is not proof that a file extracts: `content_matches`
checks the file's own leading bytes against its extension (a renamed file is
REVIEW_REQUIRED, never silently routed). Pure; no I/O beyond reading a byte prefix.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional

SUPPORTED = "SUPPORTED"
PARTIAL = "PARTIAL"
UNSUPPORTED = "UNSUPPORTED"
REVIEW_REQUIRED = "REVIEW_REQUIRED"
ADMITTED = (SUPPORTED, PARTIAL)

_IMAGE = dict(status=PARTIAL, route="image_ocr", mime="image/*", locator="page",
              tables=False, formulas=False, ocr=True,
              reason="OCR transcription is unverified until reviewed")

REGISTRY: Dict[str, Dict[str, Any]] = {
    ".pdf": dict(status=SUPPORTED, route="pdf_native_or_ocr", mime="application/pdf",
                 locator="page", tables=True, formulas=False, ocr=True,
                 reason="native text per page; scanned pages through the OCR route"),
    ".docx": dict(status=SUPPORTED, route="docx_body", mime=(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
                  locator="paragraph/table cell", tables=True, formulas=False, ocr=False,
                  reason="body paragraphs and tables; headers, footers and text boxes not read"),
    ".xlsx": dict(status=PARTIAL, route="xlsx_sheets", mime=(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                  locator="sheet/cell", tables=True, formulas=True, ocr=False,
                  reason="cached values only; a formula with no cached value requires confirmation"),
    ".txt": dict(status=SUPPORTED, route="text", mime="text/plain", locator="line",
                 tables=False, formulas=False, ocr=False, reason="UTF-8 text"),
    ".csv": dict(status=SUPPORTED, route="csv_rows", mime="text/csv", locator="row/cell",
                 tables=True, formulas=False, ocr=False,
                 reason="RFC 4180 records (quoted commas / line breaks kept); every cell the exact source text"),
    **{e: dict(_IMAGE) for e in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")},
    # Not admitted: no extraction route exists. Each says why and what to do.
    ".doc": dict(status=UNSUPPORTED, route=None, reason="legacy Word .doc has no reader; save it as .docx or PDF"),
    ".xls": dict(status=UNSUPPORTED, route=None, reason="legacy Excel .xls has no reader; save it as .xlsx"),
    ".ppt": dict(status=UNSUPPORTED, route=None, reason="PowerPoint has no reader; save it as PDF"),
    ".pptx": dict(status=UNSUPPORTED, route=None, reason="PowerPoint has no reader; save it as PDF"),
    ".eml": dict(status=REVIEW_REQUIRED, route=None, reason="e-mail files have no reader; print the mail and its attachments to PDF"),
    ".msg": dict(status=REVIEW_REQUIRED, route=None, reason="Outlook .msg has no reader; print the mail and its attachments to PDF"),
}

# leading-byte signatures: the file must look like what its extension says
_MAGIC = {
    ".pdf": (b"%PDF",),
    ".docx": (b"PK\x03\x04",), ".xlsx": (b"PK\x03\x04",),
    ".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
    ".webp": (b"RIFF",), ".bmp": (b"BM",), ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
}


def admitted_extensions() -> set:
    return {e for e, c in REGISTRY.items() if c["status"] in ADMITTED}


def capability(name: str) -> Dict[str, Any]:
    """The registry entry for a file name (a copy, with `extension`); unknown -> UNSUPPORTED."""
    ext = Path(str(name or "")).suffix.lower()
    cap = dict(REGISTRY.get(ext) or dict(status=UNSUPPORTED, route=None,
                                         reason="file type %s has no reader" % (ext or "(none)")))
    cap["extension"] = ext
    return cap


# Signatures of binary formats a text file (.csv) can never start with. Only unambiguous ones: 'BM' / 'RIFF'
# also begin ordinary words and are deliberately absent.
_BINARY_HEADS = (b"%PDF", b"PK\x03\x04", b"\x89PNG", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*",
                 b"\xd0\xcf\x11\xe0", b"GIF8", b"7z\xbc\xaf", b"Rar!", b"\x1f\x8b")
_TEXT_BOMS = (b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")


def text_content_problem(raw: bytes, text: Optional[str] = None) -> str:
    """The ONE check that a delimited TEXT file (.csv) is text: '' when it is, else why not. A known binary
    signature, or -- in the decoded text when given, else in the raw bytes of a file with no UTF-16 / UTF-32 BOM --
    a NUL or any C0 control character other than tab / line breaks / form feed / Ctrl-Z. Legitimate Unicode text
    (UTF-8, BOM-marked UTF-16 / UTF-32, 8-bit encodings) has none. Used on the upload's byte prefix (`assess`) and
    on the whole file by the CSV reader."""
    if any(raw.startswith(s) for s in _BINARY_HEADS):
        return "binary file signature"
    if text is None:
        if raw.startswith(_TEXT_BOMS):
            return ""          # BOM-marked text; its decoded content is checked by the reader
        text = raw.decode("latin-1")
    bad = [ch for ch in text if ord(ch) < 32 and ch not in "\t\n\r\x0c\x1a"]
    return ("NUL byte" if "\x00" in bad else "control characters") if bad else ""


def content_matches(ext: str, head: bytes) -> Optional[bool]:
    """True / False when the extension has a signature; None when it has none (.txt). A .csv has no signature, but
    its prefix must be text (`text_content_problem`): False for a binary file renamed .csv, else None."""
    if str(ext).lower() == ".csv":
        return False if head and text_content_problem(head) else None
    sigs = _MAGIC.get(str(ext).lower())
    if not sigs:
        return None
    if str(ext).lower() == ".pdf":
        # PDF readers accept the header after leading junk within the first 1024 bytes (insurer-issued policy copies
        # start with ~127 bytes of CR/LF/space, some with a portal's '<!--...-->' comment); only WHITESPACE and
        # complete HTML comments may precede it -- never other bytes
        head = re.sub(rb"^(?:[ \t\r\n\x00\x0c]+|<!--[^\x00]{0,200}?-->)+", b"", head[:1024])
    return bool(head) and any(head.startswith(s) for s in sigs) and (
        ext != ".webp" or head[8:12] == b"WEBP")


def assess(name: str, head: bytes = b"") -> Dict[str, Any]:
    """{status, route, reason, extension, content_match}: the registry entry, downgraded to
    REVIEW_REQUIRED when the bytes contradict an admitted extension."""
    cap = capability(name)
    sample = head[:1024] if cap["extension"] == ".pdf" else head[:16]
    match = content_matches(cap["extension"], sample) if cap["status"] in ADMITTED else None
    cap["content_match"] = match
    if match is False:
        cap.update(status=REVIEW_REQUIRED,
                   reason="content does not look like a %s file" % cap["extension"])
    return cap
