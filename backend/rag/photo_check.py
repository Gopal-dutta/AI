"""Conservative photograph checks for a report's appendix. Deterministic, offline, read-only.

Flags only -- nothing is removed, reordered or re-encoded here:
  PHOTO_DUPLICATE       two files with the same bytes (the same photograph twice);
  PHOTO_NEAR_DUPLICATE  visually near-identical frames (the surveyor decides whether each
                        carries different evidence -- a similar view is never dropped);
  PHOTO_DECODE_SUSPECT  the file does not decode, or a band of it decodes to a colour field
                        unlike the rest of the frame (a damaged JPEG). Re-rendering from the
                        original cannot repair damage that is in the original file itself.
"""
from __future__ import annotations

import hashlib
import os
from typing import Any, Dict, List

NEAR_DUPLICATE_BITS = 6          # of 256: an 'almost the same frame' threshold, conservative


def _ahash(im) -> List[int]:
    g = im.convert("L").resize((16, 16))
    px = list(g.getdata())
    m = sum(px) / len(px)
    return [1 if x > m else 0 for x in px]


def _damaged_band(im) -> bool:
    """A bottom band (>= 25% of the height) whose colour balance collapses to one channel
    while the band above it is a normal photograph -- the signature of a truncated / corrupt
    JPEG decode (a flat dark-red / green smear)."""
    rgb = im.convert("RGB").resize((32, 64))
    w, h = rgb.size
    px = rgb.load()
    rows = []
    for y in range(h):
        r = g = b = 0
        for x in range(w):
            pr, pg, pb = px[x, y]
            r, g, b = r + pr, g + pg, b + pb
        rows.append((r / w, g / w, b / w))

    def collapsed(c):
        hi, lo = max(c), sorted(c)[1]
        return hi > 25 and lo < 0.2 * hi

    run = 0
    for c in reversed(rows):
        if not collapsed(c):
            break
        run += 1
    if run < h // 4 or run == h:
        return False
    above = rows[: h - run]
    return sum(1 for c in above if not collapsed(c)) >= 0.8 * len(above)


def check(paths: List[str]) -> List[Dict[str, Any]]:
    """[{code, photos: [1-based positions], files, detail}] for the photographs as ordered."""
    try:
        from PIL import Image
    except ImportError:
        return []
    out: List[Dict[str, Any]] = []
    shas, hashes = {}, []
    for i, p in enumerate(paths or [], 1):
        name = os.path.basename(str(p))
        try:
            data = open(p, "rb").read()
        except OSError:
            hashes.append(None)
            continue
        sha = hashlib.sha256(data).hexdigest()
        if sha in shas:
            out.append({"code": "PHOTO_DUPLICATE", "photos": [shas[sha][0], i], "files": [shas[sha][1], name],
                        "detail": "photographs %d and %d are the same file" % (shas[sha][0], i)})
        else:
            shas[sha] = (i, name)
        try:
            im = Image.open(p)
            im.load()
        except Exception as e:                                   # does not decode at all
            out.append({"code": "PHOTO_DECODE_SUSPECT", "photos": [i], "files": [name],
                        "detail": "photograph %d does not decode (%s)" % (i, type(e).__name__)})
            hashes.append(None)
            continue
        if _damaged_band(im):
            out.append({"code": "PHOTO_DECODE_SUSPECT", "photos": [i], "files": [name],
                        "detail": "photograph %d: part of the frame decodes to a flat colour band (a damaged "
                                  "image file) - replace it from the camera original" % i})
        hashes.append((i, name, _ahash(im)))
    seen = [h for h in hashes if h]
    for a in range(len(seen)):
        for b in range(a + 1, len(seen)):
            d = sum(x != y for x, y in zip(seen[a][2], seen[b][2]))
            if d <= NEAR_DUPLICATE_BITS and not any(
                    f["code"] == "PHOTO_DUPLICATE" and set(f["photos"]) == {seen[a][0], seen[b][0]} for f in out):
                out.append({"code": "PHOTO_NEAR_DUPLICATE", "photos": [seen[a][0], seen[b][0]],
                            "files": [seen[a][1], seen[b][1]],
                            "detail": "photographs %d and %d are near-identical frames - keep both only if "
                                      "each shows different evidence" % (seen[a][0], seen[b][0])})
    return out
