"""main.py — AKG AI ClaimBrain v6.1 FastAPI application."""
import os
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.extension import _rate_limit_exceeded_handler
import uvicorn

from backend.api import upload, query, report, health, overrides, photos
from backend.api import case_api

from backend.vectordb.qdrant_manager import close_qdrant_client

# ── Rate limiter ──────────────────────────────────────────────────────────────
limiter = Limiter(key_func=get_remote_address)

# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="AKG AI ClaimBrain v6.1",
    description="Insurance document intelligence — zero-hallucination RAG",
    version="6.1",
)

app.state.limiter = limiter
app.add_middleware(SlowAPIMiddleware)
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routes ────────────────────────────────────────────────────────────────────
app.include_router(upload.router, prefix="/api", tags=["Upload"])
app.include_router(query.router,  prefix="/api", tags=["Query"])
app.include_router(report.router, prefix="/api", tags=["Report"])
app.include_router(health.router, prefix="/api", tags=["Health"])
app.include_router(overrides.router, prefix="/api", tags=["Overrides"])
app.include_router(photos.router,    prefix="/api", tags=["Photos"])
app.include_router(case_api.router,  prefix="/api", tags=["CaseAPI"])


@app.get("/")
def root():
    return {
        "name":    "AKG AI ClaimBrain v6.1",
        "status":  "running",
        "models":  {
            "primary": os.getenv("LOCAL_LLM_MODEL", "qwen2.5:7b"),
            "fast":    os.getenv("FAST_LLM_MODEL",  "llama3.2:3b"),
            "vision":  os.getenv("VISION_MODEL",     "minicpm-v"),
        },
        "endpoints": ["/api/upload", "/api/query", "/api/report/fields",
                      "/api/report/generate", "/api/report/pdf", "/api/health",
                      "/api/case/lookup", "/api/case/list"],
    }


@app.on_event("shutdown")
async def shutdown():
    close_qdrant_client()


if __name__ == "__main__":
    uvicorn.run(
        "backend.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        timeout_keep_alive=600,
    )
