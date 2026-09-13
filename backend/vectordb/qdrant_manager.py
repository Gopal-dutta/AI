"""
qdrant_manager.py — AKG AI ClaimBrain v6.3
===========================================
FIXES ALL QDRANT-RELATED CRASHES:

  ERROR: 'collections'
    Cause: Qdrant local DB is corrupt (empty meta.json, missing files,
           or partial writes from a previous crash). The Qdrant client
           initialises but calling .get_collections() throws AttributeError
           or KeyError because the internal state is invalid.
    Fix:   _get_or_repair_db() checks DB health on every startup.
           If corrupt → deletes the entire vector_db folder and starts fresh.
           A fresh DB is always valid — Qdrant creates its own structure.

  ERROR: Expecting value: line 1 column 1 (char 0)
    Cause: storage/vector_db/meta.json is empty (zero bytes).
    Fix:   Caught and repaired by _repair_meta_json().

  PATTERN: Every new ingestion wipes the collection for that session,
           so losing the vector_db folder only means re-uploading files.
           No user data is lost — uploaded PDFs are in storage/uploads/.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from typing import Optional

from backend.env_loader import load_project_env

load_project_env()
log = logging.getLogger(__name__)

_CLIENT = None
_LOCK   = threading.Lock()
# get_qdrant_client() re-probed the DB with get_collections() on EVERY call,
# and several callers ask for the client two or three times to serve ONE chat
# question — a full round trip each in server mode. The probe exists to notice a
# DB that went bad under us, which is not a per-call event; once every
# QDRANT_HEALTH_TTL_SEC is just as timely and costs nothing in between.
_HEALTH_TTL = float(os.getenv("QDRANT_HEALTH_TTL_SEC", "30"))
_last_health = 0.0


# ── DB health check & repair ──────────────────────────────────────────────────

def _repair_meta_json(db_path: str) -> bool:
    """Fix empty/corrupt meta.json including UTF-8 BOM. Returns True if repair was needed."""
    meta_path = os.path.join(db_path, "meta.json")
    if not os.path.exists(meta_path):
        return False
    try:
        # Use utf-8-sig to handle BOM (byte order mark) that Windows sometimes writes
        with open(meta_path, "r", encoding="utf-8-sig") as f:
            raw = f.read().strip()
        if not raw:
            raise ValueError("empty")
        json.loads(raw)
        # Re-write without BOM to prevent future issues
        with open(meta_path, "w", encoding="utf-8") as f:
            f.write(raw)
        return False  # Valid — no repair needed
    except json.JSONDecodeError as e:
        log.warning(f"Corrupt Qdrant meta.json (JSON error: {e}) — rewriting as empty object")
    except Exception as e:
        log.warning(f"Corrupt Qdrant meta.json ({e}) — rewriting as empty object")
    try:
        # Rewriting this as {} un-registers EVERY collection in the DB: the
        # point files survive under collection/<sid>/ but nothing lists them.
        # Keep the original so the registry can be reconstructed by hand.
        try:
            shutil.copy2(meta_path, meta_path + ".corrupt")
        except Exception:
            pass
        with open(meta_path, "w", encoding="utf-8") as f:
            f.write("{}")
        return True
    except Exception as we:
        log.error(f"Cannot repair meta.json: {we}")
        return False


def _test_db_health(client) -> bool:
    """
    Quick health check: try calling get_collections().
    If it throws ANY exception, the DB is corrupt.
    """
    try:
        client.get_collections()
        return True
    except Exception as e:
        log.warning(f"Qdrant health check failed: {e}")
        return False


def _get_or_repair_db(db_path: str):
    """
    Create a healthy QdrantClient for the given path.

    Strategy:
      1. Repair meta.json if empty/corrupt
      2. Try to create QdrantClient and test it
      3. If health check fails → wipe the entire db_path and start fresh
         (uploaded PDFs are safe — they live in storage/uploads, not here)
      4. Return working client

    This guarantees the returned client always passes .get_collections().
    """
    from qdrant_client import QdrantClient

    os.makedirs(db_path, exist_ok=True)

    # Pass 1: repair meta.json
    _repair_meta_json(db_path)

    # Pass 2: try initialising normally
    try:
        client = QdrantClient(path=db_path)
        if _test_db_health(client):
            return client
        log.warning("Qdrant client created but health check failed")
        try:
            client.close()
        except Exception:
            pass
    except Exception as e:
        # Local Qdrant is single-process: a second process (a test run, a
        # second uvicorn worker, a stray python) attaching to the same folder
        # fails HERE. Treating that as corruption and deleting the folder threw
        # away every case's vectors — re-OCR and re-embedding, real money — for
        # a condition that resolves by closing the other process. Never wipe on
        # a concurrent-access error.
        if any(w in str(e).lower() for w in
               ("already accessed", "already in use", "storage folder",
                "lock", "being used by another")):
            raise RuntimeError(
                f"Local Qdrant at '{db_path}' is already open by another "
                f"process. Close the other backend/test process and retry; "
                f"the vectors are intact. ({e})") from e
        log.warning(f"QdrantClient init failed ({e})")

    # Pass 3: move the unusable DB aside and start fresh.
    # rmtree here used to destroy every case in the installation. Renaming
    # keeps the points recoverable while still giving the app a working DB.
    quarantine = f"{db_path}.corrupt.{int(__import__('time').time())}"
    log.warning(
        f"Qdrant DB at '{db_path}' is unusable — moving it to '{quarantine}' "
        f"and starting a fresh one. Uploaded PDFs are NOT affected. "
        f"Re-upload (or restore the folder) to index again."
    )
    try:
        os.rename(db_path, quarantine)
    except Exception as e:
        log.error(f"Could not move DB aside ({e}) — leaving it in place")
    try:
        os.makedirs(db_path, exist_ok=True)
    except Exception as e:
        log.error(f"Could not create DB directory: {e}")

    # Pass 4: fresh DB — always works
    client = QdrantClient(path=db_path)
    log.info("Fresh Qdrant DB created successfully")
    return client


# ── Public API ─────────────────────────────────────────────────────────────────

def get_qdrant_client():
    global _CLIENT, _last_health
    if _CLIENT is not None:
        import time as _t
        now = _t.monotonic()
        if now - _last_health < _HEALTH_TTL:
            return _CLIENT
        # Re-check health in case DB went corrupt since last call
        if _test_db_health(_CLIENT):
            _last_health = now
            return _CLIENT
        log.warning("Cached Qdrant client failed health check — recreating")
        _CLIENT = None

    with _LOCK:
        if _CLIENT is not None:
            return _CLIENT

        mode = os.getenv("QDRANT_MODE", "local").lower()
        if mode == "local":
            root = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..", "..", "storage", "vector_db")
            )
            db_path = os.getenv("VECTOR_DB_DIR", root)
            if not os.path.isabs(db_path):
                db_path = os.path.abspath(
                    os.path.join(os.path.dirname(__file__), "..", "..", db_path)
                )
            _CLIENT = _get_or_repair_db(db_path)
        else:
            from qdrant_client import QdrantClient
            url = os.getenv("QDRANT_URL", "http://127.0.0.1:6333")
            log.info(f"Qdrant server: {url}")
            _CLIENT = QdrantClient(url=url)
        # A client we just built is known good; start its probe window now.
        import time as _t
        _last_health = _t.monotonic()

    return _CLIENT


def reset_client():
    """Force the singleton to be recreated on the next call."""
    global _CLIENT, _last_health
    _last_health = 0.0
    with _LOCK:
        if _CLIENT is not None:
            try:
                _CLIENT.close()
            except Exception:
                pass
        _CLIENT = None


def close_qdrant_client():
    global _CLIENT, _last_health
    _last_health = 0.0
    if _CLIENT is not None:
        try:
            _CLIENT.close()
        except Exception:
            pass
        _CLIENT = None


def _local_db_path() -> str:
    """Where the local Qdrant files live. Same resolution as get_qdrant_client."""
    root = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "storage", "vector_db"))
    p = os.getenv("VECTOR_DB_DIR", root)
    if not os.path.isabs(p):
        p = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", p))
    return p


def delete_session_index(session_id: str) -> bool:
    """Really delete a session's vectors (P12-2).

    `client.delete_collection()` removes the collection from the LISTING but
    leaves storage/vector_db/collection/<sid>/storage.sqlite on disk, so the
    next ingest writes ON TOP of the old points — a re-uploaded corrected
    document leaves the old one still answering in chat. The only reliable
    wipe is to close the client and rmtree that folder BEFORE any client
    touches it again.

    Returns True if anything was removed.
    """
    from backend.rag.ingestion import sanitize_id
    coll = sanitize_id(session_id)
    removed = False

    if os.getenv("QDRANT_MODE", "local").lower() != "local":
        try:
            get_qdrant_client().delete_collection(collection_name=coll)
            removed = True
        except Exception as e:
            log.warning("delete_collection '%s' failed: %s", coll, e)
        return removed

    # Local mode: drop the collection first (keeps meta.json consistent), then
    # close the client so Windows releases the sqlite handle, then rmtree.
    try:
        get_qdrant_client().delete_collection(collection_name=coll)
    except Exception as e:
        log.debug("delete_collection '%s': %s", coll, e)
    reset_client()

    folder = os.path.join(_local_db_path(), "collection", coll)
    if os.path.isdir(folder):
        try:
            shutil.rmtree(folder)
            removed = True
            log.info("Deleted vector index folder %s", folder)
        except Exception as e:
            log.warning("Could not remove %s: %s", folder, e)
    return removed


def delete_file_points(collection_name: str, file_names) -> int:
    """U-15: drop every stored chunk belonging to these documents.

    Re-uploading a corrected document produces DIFFERENT chunk texts, so the
    deterministic point ids change and the upsert cannot overwrite the old
    points — the superseded document keeps answering chat alongside the new
    one. Deleting the file's points immediately before re-storing it is the
    only thing that makes a replacement a replacement.

    Scoped to the named files, so unchanged documents in the same case are
    never re-embedded. Returns the number of files it issued a delete for.
    """
    names = [n for n in {str(f or "") for f in (file_names or [])} if n]
    if not names:
        return 0
    try:
        from qdrant_client.models import Filter, FieldCondition, MatchAny
        client = get_qdrant_client()
        existing = [c.name for c in client.get_collections().collections]
        if collection_name not in existing:
            return 0
        # Cloud mode stores node metadata flat in the payload; the llama_index
        # local path nests it under "metadata". Match either, or the delete is
        # a silent no-op in one of the two modes and the superseded document
        # keeps answering chat.
        client.delete(
            collection_name=collection_name,
            points_selector=Filter(should=[
                FieldCondition(key="file_name", match=MatchAny(any=names)),
                FieldCondition(key="metadata.file_name", match=MatchAny(any=names)),
            ]),
        )
        log.info("Removed prior vectors for %d file(s) in '%s'", len(names), collection_name)
        return len(names)
    except Exception as e:
        log.warning("delete_file_points('%s') failed: %s", collection_name, e)
        return 0


# ─── Cloud mode: ensure_collection with dynamic dimensions ────────────────────
def ensure_collection(collection_name: str) -> None:
    """
    Create Qdrant collection if it doesn't exist.
    Uses correct dimensions: 3072 (OpenAI cloud) or 768 (local bge-base).
    Called by ingestion.py cloud embed path.
    """
    from qdrant_client.models import VectorParams, Distance
    from backend.rag.embedding_factory import get_embed_dim
    client = get_qdrant_client()
    dim    = get_embed_dim()
    try:
        existing = [c.name for c in client.get_collections().collections]
        if collection_name not in existing:
            client.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(size=dim, distance=Distance.COSINE))
            log.info(f"Created Qdrant collection '{collection_name}' (dim={dim})")
        else:
            info = client.get_collection(collection_name)
            existing_dim = info.config.params.vectors.size
            if existing_dim != dim:
                log.warning(
                    f"Collection '{collection_name}' has dim={existing_dim} but "
                    f"current mode needs dim={dim}. "
                    f"Delete storage/vector_db/ and re-index to switch modes.")
    except Exception as e:
        log.error(f"ensure_collection '{collection_name}' failed: {e}")
        raise
