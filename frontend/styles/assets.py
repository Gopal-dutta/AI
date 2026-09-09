"""frontend/styles/assets.py — local image assets as data URIs.

Streamlit serves no static directory of its own, so the only safe way to put a
project image into CSS or into an <img> tag is to inline it. Each file is read
once per process and cached.

Nothing here is moved, renamed or copied: the brand mark is still the project
root's "Logo AKG.jpeg" and the backdrop is still the PNG the user placed on
disk. Both are looked for in the frontend's own assets folder first, so an
installation that keeps its images there needs no code change.
"""
from __future__ import annotations

import base64
import functools
import mimetypes
import os

_HERE = os.path.dirname(os.path.abspath(__file__))          # frontend/styles
_FRONTEND = os.path.dirname(_HERE)                          # frontend
_ROOT = os.path.dirname(_FRONTEND)                          # project root

# First match wins. The frontend copy is preferred so a deployment can keep its
# own assets; the project-root originals are the fallback and are never edited.
LOGO_CANDIDATES = (
    os.path.join(_FRONTEND, "assets", "Logo AKG.jpeg"),
    os.path.join(_FRONTEND, "assets", "logo.png"),
    os.path.join(_ROOT, "assets", "Logo AKG.jpeg"),
    os.path.join(_ROOT, "Logo AKG.jpeg"),
)
BACKDROP_CANDIDATES = (
    os.path.join(_FRONTEND, "assets", "akg_processing_background.png"),
    os.path.join(_ROOT, "assets", "akg_processing_background.png"),
)
# The welcome screen's full-bleed artwork. Both spellings and both asset
# folders are tried so the file can live wherever the installation put it.
WELCOME_BG_CANDIDATES = (
    os.path.join(_FRONTEND, "assets", "BG.jpeg"),
    os.path.join(_FRONTEND, "assets", "BG.jpg"),
    os.path.join(_ROOT, "assets", "BG.jpeg"),
    os.path.join(_ROOT, "assets", "BG.jpg"),
)


@functools.lru_cache(maxsize=8)
def _data_uri(paths: tuple) -> str:
    """`data:` URI for the first readable path, or "" when none exists.

    Returning "" rather than raising is deliberate: a missing decorative image
    must degrade to a plain background, never to a broken screen.
    """
    for path in paths:
        try:
            if not os.path.isfile(path):
                continue
            mime = mimetypes.guess_type(path)[0] or "image/png"
            with open(path, "rb") as fh:
                return f"data:{mime};base64," + base64.b64encode(fh.read()).decode("ascii")
        except Exception:
            continue
    return ""


def logo_uri() -> str:
    return _data_uri(LOGO_CANDIDATES)


def backdrop_uri() -> str:
    return _data_uri(BACKDROP_CANDIDATES)


def welcome_bg_uri() -> str:
    """The welcome screen's background artwork, or "" when it is missing."""
    return _data_uri(WELCOME_BG_CANDIDATES)


def found() -> dict:
    """Which assets resolved — used by the welcome screen to decide layout."""
    return {"logo": bool(logo_uri()), "backdrop": bool(backdrop_uri()),
            "welcome_bg": bool(welcome_bg_uri())}
