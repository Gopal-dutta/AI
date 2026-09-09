# report_jobs_db.py

from __future__ import annotations
import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict

from backend.env_loader import load_project_env

load_project_env()

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_DB_PATH = os.path.join(_ROOT, "storage", "chat.db")
_LOCK = threading.Lock()


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(_DB_PATH), exist_ok=True)
    c = sqlite3.connect(_DB_PATH, check_same_thread=False, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS report_jobs (
            id          TEXT PRIMARY KEY,
            payload     TEXT NOT NULL,
            updated_ts  REAL NOT NULL
        )
        """
    )
    c.commit()
    return c


def set_report_job(job_id: str, payload: Dict[str, Any]) -> None:
    blob = json.dumps(payload, ensure_ascii=False)
    now = time.time()
    with _LOCK:
        db = _conn()
        db.execute(
            "INSERT OR REPLACE INTO report_jobs (id, payload, updated_ts) VALUES (?,?,?)",
            (job_id, blob, now),
        )
        db.commit()
        db.close()


def get_report_job(job_id: str) -> Dict[str, Any]:
    with _LOCK:
        db = _conn()
        row = db.execute("SELECT payload FROM report_jobs WHERE id=?", (job_id,)).fetchone()
        db.close()
    if not row:
        return {}
    try:
        data = json.loads(row["payload"])
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def update_report_job(job_id: str, **patch: Any) -> None:
    with _LOCK:
        db = _conn()
        row = db.execute("SELECT payload FROM report_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            db.close()
            return
        try:
            data = json.loads(row["payload"])
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}
        data.update(patch)
        db.execute(
            "UPDATE report_jobs SET payload=?, updated_ts=? WHERE id=?",
            (json.dumps(data, ensure_ascii=False), time.time(), job_id),
        )
        db.commit()
        db.close()


def cleanup_report_jobs(max_age_seconds: int = 86400) -> int:
    cutoff = time.time() - max_age_seconds
    with _LOCK:
        db = _conn()
        cur = db.execute("DELETE FROM report_jobs WHERE updated_ts < ?", (cutoff,))
        db.commit()
        count = cur.rowcount if cur.rowcount is not None else 0
        db.close()
    return count


def list_report_jobs_by_session(session_id: str, limit: int = 50) -> list[Dict[str, Any]]:
    with _LOCK:
        db = _conn()
        rows = db.execute(
            "SELECT payload FROM report_jobs ORDER BY updated_ts DESC LIMIT ?",
            (limit,),
        ).fetchall()
        db.close()

    out: list[Dict[str, Any]] = []
    for row in rows:
        try:
            data = json.loads(row["payload"])
            if isinstance(data, dict) and data.get("session_id") == session_id:
                out.append(data)
        except Exception:
            continue
    return out
