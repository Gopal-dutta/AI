"""health.py — System health and model status API."""
from fastapi import APIRouter
from pydantic import BaseModel
from typing import List, Optional
from backend.env_loader import load_project_env
load_project_env()

router = APIRouter()


class BenchmarkRequest(BaseModel):
    session_id: str = "my_workspace"
    dataset_path: str = "./storage/generated_reports/benchmark_dataset.json"
    selected_documents: Optional[List[str]] = None

@router.get("/llm/stats")
def llm_stats():
    """MEASURED provider telemetry for this backend process.

    Cost/token claims elsewhere were code-based estimates because the per-call
    numbers were logged and discarded. This aggregates what the provider
    actually returned: calls, input/cached/output/reasoning tokens, retries,
    truncations, failures, wall time — split by task and by model. Reset it
    (POST /llm/stats/reset) immediately before a run to measure that run alone.
    """
    from backend.llm.router import get_llm_stats
    return get_llm_stats()


@router.post("/llm/stats/reset")
def llm_stats_reset():
    from backend.llm.router import reset_llm_stats, get_llm_stats
    reset_llm_stats()
    return {"ok": True, "stats": get_llm_stats()}


@router.get("/llm/ledger/{session_id}")
def llm_ledger(session_id: str):
    """Per-case accounting (P1-K). One row per provider call made for this
    case: operation, model, effort, document/window, tokens, cache hits,
    retries, truncations, elapsed time and cost.

    `usage_basis` says the token counts are what the provider reported;
    `cost_basis` says whether the money used a published rate or an ESTIMATED
    one (an unpublished model tier). A guessed figure is never presented as a
    billed one.
    """
    from backend.llm.router import get_case_ledger
    out = get_case_ledger(session_id)
    # the OCR document-processing charges the case's own OCR runs recorded (native INR;
    # a read, nothing estimated): where none are recorded, the cost is unknown, not zero
    try:
        from backend.ocr.sarvam_doc_ai import case_ocr_ledger
        from backend.rag.ingestion import sanitize_id
        ocr = case_ocr_ledger(session_id)
        if not ocr["jobs"] and sanitize_id(session_id) != session_id:
            ocr = case_ocr_ledger(sanitize_id(session_id))
        out["ocr"] = ocr
    except Exception:
        out["ocr"] = None
    return out


@router.delete("/llm/ledger/{session_id}")
def llm_ledger_reset(session_id: str):
    from backend.llm.router import reset_case_ledger
    return {"ok": reset_case_ledger(session_id)}


@router.get("/case/plan/{session_id}")
def case_plan(session_id: str, sub_type: str = "", policy_type: str = ""):
    """READ-ONLY plan for one case. Runs no model call and spends nothing.

    What the Case AI Orchestrator would do with this case: the documents it
    sees, how they split into lossless windows, the workload class, the
    engineering risk profile, whether extraction would run single-pass or
    windowed and why, and the ESTIMATED call count / tokens / cost.

    Every figure here is ESTIMATED from character counts. For MEASURED usage
    read GET /llm/stats after a real run.
    """
    from backend.rag.report_prefetch import _get_all_pages
    from backend.rag.case_orchestrator import build_plan
    pages = _get_all_pages(session_id)
    if not pages:
        return {"session_id": session_id, "documents": [],
                "note": "no readable documents for this case"}
    plan = build_plan(pages, session_id=session_id, sub_type=sub_type,
                      policy_type=policy_type)
    out = plan.as_dict()
    out["session_id"] = session_id
    return out


@router.get("/engineering/profiles")
def engineering_profiles():
    """The engineering-insurance domain reference this build carries.

    Reference knowledge, never case evidence: it says what a class of policy
    MAY print and what a term means. It can never populate a report field.
    """
    from backend.rag import engineering_domain as ed
    return {
        "authority": [
            "1. actual case documents / actual policy evidence",
            "2. explicit human-confirmed case data",
            "3. existing AKG ClaimBrain business rules",
            "4. approved engineering-domain reference knowledge (this)",
            "5. general model knowledge",
        ],
        "disclaimer": ed.DOMAIN_DISCLAIMER,
        "concepts": sorted(ed.ontology().keys()),
        "profiles": {pid: {"label": p.get("label", ""),
                           "implemented": bool(p.get("implemented")),
                           "sub_type": p.get("sub_type", ""),
                           "concepts": p.get("concepts", []),
                           "checks": p.get("checks", [])}
                     for pid, p in ed.profiles().items()},
    }


@router.get("/health")
def health():
    from backend.llm.router import get_router, get_llm_failures
    import os
    r      = get_router()
    ok     = r.is_available()
    models = r.list_models() if ok else []
    mode   = os.getenv("LLM_MODE", "local").lower()
    # P0-4: a failed LLM call returns "" and every caller swallows it, so a
    # degraded run looks identical to a clean one. Say so here.
    fails  = get_llm_failures()

    # Which policy engine THIS process runs and the derived stamp its field sets
    # carry -- read now, secret-free (derived_version.engine_status).
    from backend.rag.derived_version import engine_status
    engine = engine_status()

    if mode == "cloud":
        # Cloud mode: report API key status instead of Ollama models
        claude_k = "set" if os.getenv("ANTHROPIC_API_KEY","") else "MISSING"
        openai_k = "set" if os.getenv("OPENAI_API_KEY","")     else "MISSING"
        gcp_k    = "set" if os.getenv("GOOGLE_CLOUD_VISION_API_KEY","") else "MISSING"
        return {
            "status":        "ok" if ok else "api_key_missing",
            "mode":          "cloud",
            "ollama":        ok,   # True if Anthropic key set
            "models":        models,
            "provider":      r.get_provider(),
            "llm_chunking":  models[0] if models else "",
            "llm_qna":       models[-1] if models else "",
            "embedding":     os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-large"),
            "ocr_digital":   "PyMuPDF / pdfplumber",
            # U-14: this said "Google Cloud Vision" unconditionally while the
            # configured provider was Sarvam — the frontend printed the wrong
            # provider on every health panel.
            "ocr_scanned":   {"sarvam": "Sarvam Document Intelligence",
                              "google": "Google Cloud Vision"}.get(
                                  os.getenv("OCR_CLOUD_PROVIDER", "sarvam").strip().lower(),
                                  os.getenv("OCR_CLOUD_PROVIDER", "sarvam")),
            "vector_store":  "Qdrant (local — data never leaves machine)",
            "claude_key":    claude_k,
            "openai_key":    openai_k,
            "gcp_key":       gcp_k,
            "llm_failures":  fails["count"],
            "llm_failure_kinds": fails["kinds"],
            "last_llm_error":fails["last_error"],
            "last_llm_failure_kind": fails["last_kind"],
            "degraded":      fails["count"] > 0,
            **engine,
        }

    # Local mode: original response (unchanged)
    return {
        "status":  "ok" if ok else "ollama_offline",
        "mode":    "local",
        "ollama":  ok,
        "models":  models,
        "primary": os.getenv("LOCAL_LLM_MODEL", "qwen2.5:7b"),
        "fast":    os.getenv("FAST_LLM_MODEL",  "llama3.2:3b"),
        "vision":  os.getenv("VISION_MODEL",     "minicpm-v"),
        "llm_failures":   fails["count"],
        "llm_failure_kinds": fails["kinds"],
        "last_llm_error": fails["last_error"],
        "last_llm_failure_kind": fails["last_kind"],
        "degraded":       fails["count"] > 0,
        **engine,
    }

@router.get("/credits")
def credits():
    """Claude API budget: how much was allowed, spent, and is left."""
    from backend.llm.router import get_credit_status
    return get_credit_status()


@router.get("/health/ocr")
def health_ocr():
    import os, shutil
    mode = os.getenv("LLM_MODE","local").lower()
    try:
        import fitz; pymupdf_ok = True
    except Exception:
        pymupdf_ok = False
    result = {"mode": mode, "pymupdf": pymupdf_ok}
    if mode == "cloud":
        provider = os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower()
        result["provider"] = provider
        if provider == "sarvam":
            result["sarvam"] = "key_set" if os.getenv("SARVAM_API_KEY", "").strip() else "key_missing"
            result["note"] = "PyMuPDF for digital pages, Sarvam for scanned pages"
        else:
            gcp_key = os.getenv("GOOGLE_CLOUD_VISION_API_KEY", "")
            result["google_vision"] = "key_set" if gcp_key else "key_missing"
            result["note"] = "PyMuPDF for digital pages, Google Vision for scanned pages"
    else:
        tess = shutil.which("tesseract") is not None
        try:
            import pdfplumber; plumber = True
        except Exception:
            plumber = False
        try:
            import cv2; cv2_ok = True
        except Exception:
            cv2_ok = False
        try:
            from doctr.models import ocr_predictor; doctr_ok = True
        except Exception:
            doctr_ok = False
        result.update({"tesseract": tess, "pdfplumber": plumber,
                        "opencv": cv2_ok, "doctr": doctr_ok})
    return result


@router.post("/health/benchmark")
def run_benchmark(req: BenchmarkRequest):
    from backend.rag.benchmark import run_rag_benchmark
    return run_rag_benchmark(req.session_id, req.dataset_path, req.selected_documents)
