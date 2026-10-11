"""
user_overrides_db.py — persistent storage for user's report customizations

Stores per-session overrides:
  - field_overrides: values user edited (takes precedence over AI-extracted)
  - custom_fields: new rows added inside existing sections
  - custom_sections: entirely new sections added by user
  - hidden_sections: sections user deleted (still in DB for undo)
  - photos: list of photo paths for Section 10
  - header_overrides: custom Ref No, Date, Regarding text

Schema (single JSON blob per session for simplicity + atomicity):
  CREATE TABLE user_overrides (
      session_id TEXT PRIMARY KEY,
      data       TEXT NOT NULL,
      updated_ts REAL NOT NULL
  )
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from backend.env_loader import load_project_env

load_project_env()

log = logging.getLogger(__name__)

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_DB_PATH = os.path.join(_ROOT, "storage", "chat.db")
_LOCK = threading.RLock()


def _default_state() -> Dict[str, Any]:
    """Empty override state — returned when session has no saved overrides."""
    return {
        "field_overrides": {},      # {key: value}
        "custom_fields": {},         # {section_name: [{key, label, value}, ...]}
        "custom_sections": [],       # [{id, name, rows: [{key, label, value}]}]
        "hidden_sections": [],       # ["1. INSURED DETAIL", ...]
        "photos": [],                # [{id, path, filename}, ...]
        "header_overrides": {},      # {ref_no, date, regarding}
        # P6 (clause review): candidates the catalogue could not confirm, and
        # the surveyor's selections. Stored here rather than in a new table
        # because this blob is already per-session, already survives a
        # Streamlit rerun, already reloaded by _generate_report_impl, and
        # already round-trips through the overrides API.
        # clause_selections is APPEND-only: selecting a candidate never removes
        # it from clause_candidates, and the same candidate may be selected
        # more than once.
        "clause_candidates": [],     # [{list,name,code,wording,suggested_name,
                                     #   match_status,match_score,source_file}]
        "clause_selections": [],     # [{candidate_index, list, name, order}]
    }


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(_DB_PATH), exist_ok=True)
    c = sqlite3.connect(_DB_PATH, check_same_thread=False, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS user_overrides (
            session_id TEXT PRIMARY KEY,
            data       TEXT NOT NULL,
            updated_ts REAL NOT NULL
        )
        """
    )
    c.commit()
    return c


def get_overrides(session_id: str) -> Dict[str, Any]:
    """Load overrides for a session. Returns default state if not found."""
    with _LOCK:
        try:
            c = _conn()
            row = c.execute(
                "SELECT data FROM user_overrides WHERE session_id = ?",
                (session_id,)
            ).fetchone()
            c.close()
        except Exception:
            return _default_state()
    if not row:
        return _default_state()
    try:
        data = json.loads(row["data"])
        # Merge with defaults so missing keys don't crash older data
        defaults = _default_state()
        for k, v in defaults.items():
            data.setdefault(k, v)
        return data
    except Exception:
        return _default_state()


def save_overrides(session_id: str, data: Dict[str, Any]) -> None:
    """Save overrides for a session (full replace)."""
    blob = json.dumps(data, ensure_ascii=False)
    now = time.time()
    with _LOCK:
        c = _conn()
        c.execute(
            """
            INSERT INTO user_overrides (session_id, data, updated_ts)
            VALUES (?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                data = excluded.data,
                updated_ts = excluded.updated_ts
            """,
            (session_id, blob, now)
        )
        c.commit()
        c.close()


def patch_overrides(session_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    """Merge a partial update into existing overrides and return full state."""
    with _LOCK:
        # A SQLite transaction also serializes independent application workers.
        c = _conn()
        try:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT data FROM user_overrides WHERE session_id = ?', (session_id,)).fetchone()
            current = dict(_default_state(), **(json.loads(row['data']) if row else {}))
            for k, v in patch.items():
                if k in ('report_field_overrides', 'field_edit_provenance') and isinstance(v, dict):
                    current.setdefault(k, {}).update(v)
                else:
                    current[k] = v
            c.execute('INSERT INTO user_overrides(session_id,data,updated_ts) VALUES(?,?,?) '
                      'ON CONFLICT(session_id) DO UPDATE SET data=excluded.data, updated_ts=excluded.updated_ts',
                      (session_id, json.dumps(current, ensure_ascii=False), time.time()))
            c.commit()
            return current
        finally:
            c.close()


def drop_stale_field_overrides(session_id: str, stale: Dict[str, Any],
                               drop_keys: Optional[List[str]] = None) -> int:
    """Remove field_overrides that are verbatim copies of a SUPERSEDED
    extraction (e.g. saved before an OCR fix), plus `drop_keys` outright.

    Overrides sit at the top of the priority chain, so a stale copy freezes the
    report on the old wrong value. A value the user actually changed differs
    from the old extraction and is left alone.

    stale: {field_key: old_extracted_value}
    Returns the number of overrides removed.
    """
    if not session_id or not (stale or drop_keys):
        return 0
    current = get_overrides(session_id)
    fo = current.get("field_overrides")
    if not isinstance(fo, dict) or not fo:
        return 0
    removed = 0
    # Narrative edits are surveyor-owned. A source change cannot justify
    # deleting them blindly; only proven unchanged autosaves below are stale.
    for k, old in (stale or {}).items():
        cur = fo.get(k)
        if isinstance(cur, str) and isinstance(old, str) and cur.strip() == old.strip():
            fo.pop(k, None)
            removed += 1
    if removed:
        current["field_overrides"] = fo
        save_overrides(session_id, current)
        log.info("Dropped %d stale field override(s) for %s", removed, session_id)
    return removed


def report_fields(state, department, report_type):
    """A surveyor edit belongs to the profile in which it was made."""
    key = str(department or 'Engineering').strip().casefold() + ':' + str(report_type or 'ILA').upper()
    scoped = (state.get('report_field_overrides') or {}).get(key)
    if isinstance(scoped, dict):
        return dict(scoped)
    from backend.rag.field_cache import REPORT_SPECIFIC_FIELDS
    # Old unscoped narrative has no trustworthy report-type ownership.
    return {k: v for k, v in (state.get('field_overrides') or {}).items() if k not in REPORT_SPECIFIC_FIELDS}


def clear_overrides(session_id: str) -> None:
    """Delete all overrides for a session (full reset)."""
    with _LOCK:
        c = _conn()
        c.execute("DELETE FROM user_overrides WHERE session_id = ?", (session_id,))
        c.commit()
        c.close()


# ── Photo management helpers ──────────────────────────────────────────────────

def add_photo(session_id: str, photo_id: str, path: str, filename: str) -> Dict[str, Any]:
    """Add a photo reference to session overrides."""
    state = get_overrides(session_id)
    state.setdefault("photos", []).append({
        "id": photo_id,
        "path": path,
        "filename": filename,
        "added_ts": time.time(),
    })
    save_overrides(session_id, state)
    return state


def remove_photo(session_id: str, photo_id: str) -> Dict[str, Any]:
    """Remove a photo reference from session overrides."""
    state = get_overrides(session_id)
    photos = state.get("photos", [])
    state["photos"] = [p for p in photos if p.get("id") != photo_id]
    save_overrides(session_id, state)
    return state
