# upload.py — AKG AI ClaimBrain v11.1
# FIXES:
#   - QnA never blocked: summary + prefetch run as daemon threads, not in executor
#   - Sequential LLM: summary first (5-10s), then prefetch (60-90s)
#   - Header.jpg auto-found at D:\New\ root and project root
from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, UploadFile

from backend.env_loader import load_project_env
from backend.db.chat_db import save_message
from backend.rag.ingestion import (ALLOWED_EXTENSIONS, IngestionPipeline,
                                   sanitize_id)

load_project_env()
router = APIRouter()

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
# ONE allowlist, owned by the extractor that has to read the file. A second
# copy here is how .xlsx became readable everywhere downstream while the
# upload endpoint still answered 400 for it.
ALLOWED_EXT  = ALLOWED_EXTENSIONS
MAX_MB       = int(os.getenv("MAX_UPLOAD_MB", "200"))
# session -> number of ingestions currently running for it. A SET could not
# express "two uploads in flight": the second _run_ingestion replaced the
# progress record, and whichever finished first discarded the flag and marked
# the phase "done" — so the UI unlocked and the Report Builder started reading
# a case that was still being read. A refcount only reports done at zero.
_active: dict[str, int] = {}
_progress: dict[str, dict] = {}   # live ingestion progress per session
_active_lock = threading.Lock()
# Neither dict was ever pruned. Finished records are kept for a while (the UI
# polls after completion) and then dropped.
_PROGRESS_TTL_S = 3600


def _prune_progress() -> None:
    import time as _t
    now = _t.time()
    with _active_lock:
        for sid in [s for s, p in _progress.items()
                    if _active.get(s, 0) <= 0
                    and now - float(p.get("started_at") or 0) > _PROGRESS_TTL_S]:
            _progress.pop(sid, None)


def _sanitize(name: str) -> str:
    name = os.path.basename(name or "")
    return re.sub(r"[^a-zA-Z0-9._\- ]", "_", name).strip()[:180] or "upload.pdf"


def _upload_dir(session_id: str) -> str:
    base = os.getenv("UPLOAD_DIR", "./storage/uploads")
    if not os.path.isabs(base):
        base = os.path.join(PROJECT_ROOT, base)
    path = os.path.join(base, sanitize_id(session_id))
    os.makedirs(path, exist_ok=True)
    return path


def _run_ingestion(session_id: str, file_paths: list[str], filenames: list[str]):
    """
    Phase 1 (BLOCKING on purpose): ingest + embed → very fast, just PyMuPDF + Qdrant.
    Phase 2 (BACKGROUND daemon thread): auto-summary → uses Ollama ~30s.
    Phase 3 (BACKGROUND daemon thread): report prefetch → uses Ollama ~60-90s.
    
    Phases 2+3 are daemon threads: they NEVER block QnA.
    QnA can run immediately after Phase 1 completes.
    """
    import time as _time
    with _active_lock:
        _active[session_id] = _active.get(session_id, 0) + 1
        _progress[session_id] = {
            "phase": "starting", "done": 0, "total": len(file_paths),
            "current": "", "started_at": _time.time(),
        }
    _prune_progress()

    def _progress_cb(phase="", done=0, total=0, current=""):
        _p = _progress.get(session_id)
        if _p is not None:
            _p.update({"phase": phase, "done": done, "total": total,
                       "current": current})

    try:
        pipeline = IngestionPipeline(session_id)
        try:
            pipeline.set_report_prefetch({
                "status": "stale",
                "updated_at": datetime.utcnow().isoformat(),
                "reason": "new_upload",
            })
        except Exception:
            pass
        # OCR cleanup, table formatting and embeddings are billed calls; they
        # belong to this case's ledger, not to nobody's.
        from backend.llm.router import case_scope
        with case_scope(session_id, "ingest"):
            result = pipeline.ingest_files(file_paths, progress_cb=_progress_cb)

        elapsed = result.get("elapsed_s", 0)
        status  = (
            f"✅ **Ingestion complete** — {len(result.get('success', []))} file(s) indexed "
            f"in {elapsed:.0f}s · {result.get('chunks', 0)} chunks created\n\n"
            f"You can now ask questions about your documents."
        )
        if result.get("failed"):
            status += f"\n\n⚠️ Failed: {', '.join(result['failed'])}"

        save_message(session_id, "assistant", status, model="System")

    except Exception as e:
        save_message(session_id, "assistant", f"❌ Ingestion failed: {e}", model="System")
        _p = _progress.get(session_id)
        if _p is not None: _p["phase"] = "failed"
    finally:
        # CRITICAL: unlock UI immediately after embedding — before any LLM work.
        # "Immediately" means when THIS case has no ingestion left running: a
        # second concurrent upload must not be declared done by the first one
        # finishing.
        with _active_lock:
            _left = max(0, _active.get(session_id, 1) - 1)
            if _left:
                _active[session_id] = _left
            else:
                _active.pop(session_id, None)
            _p = _progress.get(session_id)
            if _p is not None and _left == 0 and _p.get("phase") != "failed":
                _p["phase"] = "done"

    # Phase 2+3: run as daemon threads so they NEVER block QnA
    def _background_llm_work():
        """Sequential: summary then prefetch. One Ollama call at a time."""
        # Step A: Auto-summary — controlled by AUTO_SUMMARY_ENABLED in .env
        # Set AUTO_SUMMARY_ENABLED=false to skip (saves ~$0.03 per ingestion)
        if os.getenv("AUTO_SUMMARY_ENABLED", "true").lower() == "true":
            try:
                from backend.rag.query_engine import auto_generate_summary
                summary = auto_generate_summary(session_id, filenames)
                save_message(session_id, "assistant", summary, model="AutoSummary")
            except Exception:
                pass
        else:
            save_message(session_id, "assistant",
                "✅ Documents indexed. Auto-summary is disabled — ask me anything about your documents.",
                model="System")

        # Step B: Report prefetch (~60-90s) — only if enabled.
        # P11-3: REPORT_PREFETCH_LAZY=true builds the document repo eagerly (it
        # is what the chat fast path and every later stage read) but defers the
        # expensive narrative/exact-fill until the user actually opens Report
        # Builder — /report/prefetch/{sid}/refresh triggers it. Chat-only
        # sessions stop paying for a report nobody asked for.
        if os.getenv("REPORT_PREFETCH_ENABLED", "true").lower() != "true":
            return
        if os.getenv("REPORT_PREFETCH_LAZY", "false").lower() == "true":
            try:
                from backend.rag.report_prefetch import _get_all_pages
                from backend.rag.doc_repo import build_repo
                from backend.llm.router import get_router
                pages = _get_all_pages(session_id, None)
                if pages:
                    build_repo(pages, get_router(), session_id=session_id, persist=True)
                    save_message(
                        session_id, "assistant",
                        "✅ Documents analysed. Open Report Builder to generate a report.",
                        model="DocRepo")
            except Exception:
                pass
            return
        try:
            from backend.rag.report_prefetch import precompute_report_assets
            include_obs = os.getenv("REPORT_PREFETCH_OBSERVATION", "true").lower() == "true"
            _profile = case_report_profile(session_id)
            if not _profile:
                # No format the case record names: nothing billed runs until the
                # surveyor chooses one in the Report Builder (which starts the ONE
                # prefetch of that format) -- never a guessed department.
                save_message(
                    session_id, "assistant",
                    "✅ Documents indexed. Open Report Builder and choose the report format "
                    "for this claim.", model="ReportPrefetch")
                return
            _dept, _rtype, _sub = _profile
            out = precompute_report_assets(
                session_id, None, include_observation=include_obs,
                department=_dept, report_type=_rtype, sub_type=_sub)
            if out.get("status") == "ready":
                save_message(
                    session_id,
                    "assistant",
                    "✅ Report fields precomputed. Open Report Builder for instant load.",
                    model="ReportPrefetch",
                )
        except Exception:
            pass

    def _scoped_background_llm_work():
        from backend.llm.router import case_scope
        with case_scope(session_id, "ingest_background"):
            _background_llm_work()

    t = threading.Thread(target=_scoped_background_llm_work, daemon=True)
    t.start()


def report_profile_state(session_id: str) -> dict:
    """Which report format the case's OWN claim record (_api_fields.json) names:
    {status, department, report_type, sub_type, claim_type, reason}. A claim type
    a dedicated format covers resolves (FIRE -> Fire ILA, MARINE* -> Marine cargo
    ILA, ENGINEERING -> Engineering ILA). Anything else -- MISC. (burglary, package,
    contingency policies ...), an unknown type, no record -- is CONFIRMATION_REQUIRED:
    no format is chosen for the surveyor, because a template that does not fit the
    loss (a container claim on a solar-plant template) frames a misleading report."""
    try:
        from backend.rag.ingestion import session_upload_dir
        with open(os.path.join(session_upload_dir(session_id), "_api_fields.json"),
                  encoding="utf-8") as f:
            api = json.load(f) or {}
        raw = str((api.get("mapped_fields") or {}).get("_api_claim_type")
                  or (api.get("raw_summary") or {}).get("claimType") or "").strip()
    except Exception:
        raw = ""
    ct = raw.upper()
    profile = (("Fire", "ILA", "Fire") if ct == "FIRE" else
               ("Marine", "ILA", "Cargo") if ct.startswith("MARINE") else
               ("Engineering", "ILA", "Solar") if ct.startswith("ENGINEERING") else None)
    if profile:
        return {"status": "RESOLVED", "department": profile[0], "report_type": profile[1],
                "sub_type": profile[2], "claim_type": raw,
                "reason": "the case record's claim type %s" % raw}
    return {"status": "CONFIRMATION_REQUIRED", "department": "", "report_type": "", "sub_type": "",
            "claim_type": raw,
            "reason": ("The case record's claim type %s names no dedicated report format. Choose "
                       "the format that fits the loss; nothing is prepared from a format that "
                       "does not fit it." % (repr(raw) if raw else "(none)"))}


def case_report_profile(session_id: str) -> tuple:
    """(department, report_type, sub_type) of the upload-time prefetch, or () when
    the case record names no format (report_profile_state). A prefetch of the wrong
    department is a whole billed run nobody asked for -- and it ran beside the
    Report Builder's own run of the right one, each extracting the same documents."""
    st = report_profile_state(session_id)
    return ((st["department"], st["report_type"], st["sub_type"])
            if st["status"] == "RESOLVED" else ())


@router.post("/upload")
async def upload_files(
    background_tasks: BackgroundTasks,
    session_id: str = Form("my_workspace"),
    files: list[UploadFile] = File(...),
):
    if not files:
        raise HTTPException(400, "No files provided")

    upload_dir  = _upload_dir(session_id)
    saved_paths = []
    saved_names = []

    for f in files:
        ext = Path(f.filename or "").suffix.lower()
        if ext not in ALLOWED_EXT:
            raise HTTPException(400, f"File type {ext} not supported")

        fname   = _sanitize(f.filename)
        fpath   = os.path.join(upload_dir, fname)
        content = await f.read()

        if len(content) > MAX_MB * 1024 * 1024:
            raise HTTPException(413, f"{fname} exceeds {MAX_MB}MB limit")

        with open(fpath, "wb") as out:
            out.write(content)

        saved_paths.append(fpath)
        saved_names.append(fname)

    save_message(session_id, "user", f"Uploaded {len(saved_names)} file(s): {', '.join(saved_names)}")
    background_tasks.add_task(_run_ingestion, session_id, saved_paths, saved_names)

    return {
        "status":     "processing",
        "session_id": session_id,
        "files":      saved_names,
        "message":    "Files uploaded. Indexing in background...",
    }


@router.get("/upload/status/{session_id}")
def upload_status(session_id: str):
    return {"session_id": session_id,
            "indexing": _active.get(session_id, 0) > 0,
            "progress": _progress.get(session_id)}


@router.get("/workspaces")
def list_workspaces():
    base = os.getenv("UPLOAD_DIR", "./storage/uploads")
    if not os.path.isabs(base):
        base = os.path.join(PROJECT_ROOT, base)
    if not os.path.isdir(base):
        return {"workspaces": []}
    return {"workspaces": [d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))]}


@router.get("/workspace/{session_id}/files")
def list_files(session_id: str):
    pipeline = IngestionPipeline(session_id)
    files    = pipeline.get_file_list()
    profiles = pipeline.get_profiles()
    result   = []
    for f in files:
        p = profiles.get(f, {})
        result.append({
            "name":     f,
            "doc_type": p.get("doc_type", "UNKNOWN"),
            "fields":   len(p.get("fields", {})),
            "indexed":  True,
        })
    return {"files": result}


@router.delete("/workspace/{session_id}")
def clear_workspace(session_id: str):
    """Clear a workspace — every layer, not just the files.

    P12-2: this used to remove the upload folder and the chat rows only. The
    Qdrant collection, the doc repo, the field cache and the user overrides all
    survived, so a "cleared" case kept answering chat questions from documents
    the user had deleted and kept re-filling report fields from them. There are
    six persistence layers and a clear has to mean all of them.
    """
    import shutil
    cleared = []

    # Read the case ref BEFORE the upload folder (which holds the prefetch
    # blob) is removed — the field cache is keyed by ref_no, not by session.
    _ref = _prefetch_ref_no(session_id)

    upload_dir = _upload_dir(session_id)
    if os.path.isdir(upload_dir):
        shutil.rmtree(upload_dir)
        cleared.append("uploads")

    from backend.db.chat_db import clear_session
    clear_session(session_id)
    cleared.append("chat")

    # Vector index — real deletion, not just an unlisted collection.
    try:
        from backend.vectordb.qdrant_manager import delete_session_index
        if delete_session_index(session_id):
            cleared.append("vector_index")
        from backend.rag.query_engine import invalidate_index_cache
        invalidate_index_cache(session_id)
        from backend.rag.hybrid_retrieval import invalidate_lexical_cache
        from backend.rag.ingestion import sanitize_id as _sid
        invalidate_lexical_cache(_sid(session_id))
    except Exception as e:
        log_msg = f"vector index clear failed: {e}"
        print(log_msg)

    # Document intelligence (doc repo JSON).
    try:
        from backend.rag.doc_repo import _repo_path
        rp = _repo_path(session_id)
        if os.path.exists(rp):
            os.remove(rp)
            cleared.append("doc_repo")
    except Exception:
        pass

    # U-4: field cache. It is keyed by ref_no, NOT by session, so it used to
    # survive a clear entirely — the case was wiped, the documents corrected
    # and re-uploaded, and the stale values were re-injected at prefetch
    # priority 1b before extraction had a chance to run. The ref comes from
    # the prefetch blob when it is still readable, otherwise the session id
    # itself is the case ref for AKG workspaces.
    try:
        from backend.rag.field_cache import clear_cache
        refs = {session_id}
        if _ref:
            refs.add(_ref)
        if any(clear_cache(r) for r in refs if r):
            cleared.append("field_cache")
    except Exception as e:
        print(f"field cache clear failed: {e}")

    # User overrides (field overrides, custom sections, clause review state).
    try:
        from backend.db.user_overrides_db import clear_overrides
        clear_overrides(session_id)
        cleared.append("overrides")
    except Exception:
        pass

    return {"status": "cleared", "session_id": session_id, "cleared": cleared}


def _prefetch_ref_no(session_id: str) -> str:
    """ref_no this session's prefetch was cached under, if still readable."""
    try:
        meta = os.path.join(_upload_dir(session_id), ".ingestion_meta.json")
        with open(meta, encoding="utf-8") as f:
            blob = json.load(f) or {}
        f_ = ((blob.get("report_prefetch") or {}).get("fields") or {})
        return str(f_.get("ref_no") or f_.get("akg_ref") or "")
    except Exception:
        return ""