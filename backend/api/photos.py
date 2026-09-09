"""
photos.py — API endpoints for workspace photo gallery

Photos stored at: storage/photos/<session_id>/<uuid>.jpg (or png/jpeg)
Registered in user_overrides.db so they persist and can be attached to reports.
"""
from __future__ import annotations

import os
import uuid
from typing import Any, Dict, List

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from backend.db.user_overrides_db import add_photo, get_overrides, remove_photo

router = APIRouter()

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_PHOTO_ROOT = os.path.join(_ROOT, "storage", "photos")
_MAX_MB = 10
_ALLOWED = {".jpg", ".jpeg", ".png"}


def _session_dir(session_id: str) -> str:
    # Sanitize: only allow alnum + _ - for session IDs
    safe = "".join(c for c in session_id if c.isalnum() or c in "_-")
    if not safe:
        safe = "default"
    d = os.path.join(_PHOTO_ROOT, safe)
    os.makedirs(d, exist_ok=True)
    return d


@router.get("/photos/{session_id}")
async def list_photos(session_id: str) -> Dict[str, Any]:
    """Return all photos in a workspace."""
    state = get_overrides(session_id)
    photos = state.get("photos", [])
    # Filter out any photos whose file no longer exists
    valid = [p for p in photos if p.get("path") and os.path.exists(p["path"])]
    return {"ok": True, "photos": valid}


@router.post("/photos/{session_id}/upload")
async def upload_photo(session_id: str, file: UploadFile = File(...)) -> Dict[str, Any]:
    """Upload a photo. Returns the stored photo record."""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in _ALLOWED:
        raise HTTPException(status_code=400, detail=f"Only {_ALLOWED} allowed")

    contents = await file.read()
    if len(contents) > _MAX_MB * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"Max {_MAX_MB} MB per photo")

    photo_id = uuid.uuid4().hex[:12]
    dest = os.path.join(_session_dir(session_id), f"{photo_id}{ext}")
    with open(dest, "wb") as f:
        f.write(contents)

    add_photo(session_id, photo_id, dest, file.filename or f"{photo_id}{ext}")
    return {"ok": True, "photo": {"id": photo_id, "path": dest, "filename": file.filename}}


@router.get("/photos/{session_id}/{photo_id}")
async def get_photo(session_id: str, photo_id: str):
    """Serve photo bytes (for frontend thumbnails)."""
    state = get_overrides(session_id)
    for p in state.get("photos", []):
        if p.get("id") == photo_id and os.path.exists(p.get("path", "")):
            return FileResponse(p["path"])
    raise HTTPException(status_code=404, detail="Photo not found")


@router.delete("/photos/{session_id}/{photo_id}")
async def delete_photo(session_id: str, photo_id: str) -> Dict[str, Any]:
    """Delete a photo from workspace."""
    state = get_overrides(session_id)
    for p in state.get("photos", []):
        if p.get("id") == photo_id:
            try:
                if os.path.exists(p.get("path", "")):
                    os.remove(p["path"])
            except Exception:
                pass
            break
    remove_photo(session_id, photo_id)
    return {"ok": True}
