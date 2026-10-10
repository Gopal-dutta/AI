"""env_loader.py — loads .env from project root."""
import os
from pathlib import Path


def load_project_env() -> str:
    """Load .env from the project root (two levels up from this file or cwd)."""
    # Try walking up from this file
    candidates = [
        Path(__file__).resolve().parent.parent / ".env",
        Path(__file__).resolve().parent.parent.parent / ".env",
        Path(os.getcwd()) / ".env",
    ]
    for p in candidates:
        if p.is_file():
            from dotenv import load_dotenv
            # Explicit controlled-process settings must survive later imports.
            # All ordinary .env precedence stays unchanged outside strict mode.
            strict_process = os.getenv("STRICT_PROVIDER_SINGLE_ATTEMPT", "0").lower() in ("1", "true", "yes")
            controls = {k: os.environ[k] for k in (
                "STRICT_PROVIDER_SINGLE_ATTEMPT", "STRICT_RUN_MAX_COST_USD",
                "SARVAM_OCR_LANGUAGE", "POLICY_ENGINE", "LLM_MODE", "OCR_CLOUD_PROVIDER",
                "SARVAM_DIGITISE_COST_INR_PER_PAGE", "STRICT_SARVAM_RUN_MAX_INR",
                "SARVAM_OCR_TIMEOUT", "SARVAM_OCR_CONTENT_TYPE",
                "NARRATIVE_WORKERS", "LLM_MAX_CONCURRENT_CALLS") if strict_process and k in os.environ}
            # .env is the source of truth for this app: a stale shell variable
            # must not shadow it (an old AKG_WEBSITE_API IP did exactly that).
            load_dotenv(str(p), override=True)
            os.environ.update(controls)
            return str(p)
    return ""
