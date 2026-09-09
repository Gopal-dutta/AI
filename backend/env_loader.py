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
            # .env is the source of truth for this app: a stale shell variable
            # must not shadow it (an old AKG_WEBSITE_API IP did exactly that).
            load_dotenv(str(p), override=True)
            return str(p)
    return ""
