"""frontend/services/api.py — the ONE place the frontend talks to the backend.

Every call in the UI goes through here. There is no second data path: the
frontend never extracts, classifies, scores relevance or generates report data
— it renders what these endpoints return and posts what the user typed.

Caching rule of thumb:
  * cache things that describe the INSTALLATION (health, credits, workspace list)
  * NEVER cache things that describe the CASE (prefetch, overrides, fields,
    photos, files, job status) — a stale value there is a wrong report.
"""
from __future__ import annotations

import requests
import streamlit as st

import os

# 127.0.0.1, not "localhost": on Windows "localhost" resolves to ::1 first, the backend
# binds IPv4 (0.0.0.0) and every request paid a ~2 s refused-IPv6 fallback (GEF v1,
# measured 2046 ms vs 13 ms median). AKG_API_BASE overrides it for another host.
API = os.getenv("AKG_API_BASE", "http://127.0.0.1:8000/api").rstrip("/")

# A wedged backend must not hang the Streamlit worker for ever. Report
# generation is the long one (a forced narrative regeneration runs the model),
# so the ceiling is generous but finite. Override per call with timeout=N.
API_TIMEOUT = 900


def _as_dict(body, path: str) -> dict:
    """Every call here is annotated -> dict and every caller reads it with
    .get(). A JSON body that is not an object (a bare string, a list, null)
    would raise AttributeError inside the view instead — which is how a
    controlled backend outcome becomes a Streamlit traceback on screen. This is
    the trust boundary, so the narrowing happens once, here."""
    if isinstance(body, dict):
        return body
    return {"error": f"{path}: unexpected response shape "
                     f"({type(body).__name__})", "raw": body}


def api_post(path: str, **kwargs) -> dict:
    kwargs.setdefault("timeout", API_TIMEOUT)
    try:
        r = requests.post(f"{API}{path}", **kwargs)
        r.raise_for_status()
        return _as_dict(r.json(), path)
    except Exception as e:
        return {"error": str(e)}


def api_get(path: str, timeout: int = 15) -> dict:
    try:
        r = requests.get(f"{API}{path}", timeout=timeout)
        r.raise_for_status()
        return _as_dict(r.json(), path)
    except Exception as e:
        return {"error": str(e)}


def api_delete(path: str) -> dict:
    try:
        r = requests.delete(f"{API}{path}", timeout=30)
        r.raise_for_status()
        return _as_dict(r.json(), path)
    except Exception as e:
        return {"error": str(e)}


# ── Cached reads ─────────────────────────────────────────────────────────────
# These describe the installation, not the case. Before this, /credits alone
# was an uncached HTTP round trip on EVERY widget interaction, because the
# sidebar re-runs with the whole script.

@st.cache_data(ttl=30, show_spinner=False)
def get_credits() -> dict:
    return api_get("/credits")


@st.cache_data(ttl=300, show_spinner=False)
def get_health() -> dict:
    return api_get("/health")


@st.cache_data(ttl=60, show_spinner=False)
def get_workspaces() -> list:
    data = api_get("/workspaces")
    return data.get("workspaces", []) if "error" not in data else []


@st.cache_data(ttl=600, show_spinner=False)
def get_cases() -> list:
    """The AKG website case directory (GET /case/list).

    Thousands of rows and it changes slowly, so it is fetched once per ten
    minutes and searched in the browser — a search box that hit the network on
    every keystroke would be both slow and pointless.
    """
    data = api_get("/case/list", timeout=25)
    return data.get("cases", []) if isinstance(data, dict) and "error" not in data else []


@st.cache_data(ttl=120, show_spinner=False)
def last_activity(workspaces: tuple) -> dict:
    """{workspace: last message timestamp} for the local cases.

    One POST /history?limit=1 per workspace, cached for two minutes and capped,
    so the sidebar can group cases by real activity instead of guessing. There
    is no per-conversation table in the backend — this is the last message of a
    case, which is the closest true signal available.
    """
    out = {}
    for ws_id in list(workspaces)[:25]:
        data = api_post("/history", json={"session_id": ws_id, "limit": 1}, timeout=10)
        msgs = data.get("messages") or []
        if msgs:
            out[ws_id] = float(msgs[-1].get("ts") or 0)
    return out


def invalidate_workspaces() -> None:
    """Call after creating or linking a workspace."""
    get_workspaces.clear()
    last_activity.clear()
