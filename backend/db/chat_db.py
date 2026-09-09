"""chat_db.py — SQLite chat history store."""
from __future__ import annotations
import os, sqlite3, threading, time
from typing import List, Dict
from backend.env_loader import load_project_env

load_project_env()

_ROOT    = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_DB_PATH = os.path.join(_ROOT, "storage", "chat.db")
_LOCK    = threading.Lock()


def _conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(_DB_PATH), exist_ok=True)
    c = sqlite3.connect(_DB_PATH, check_same_thread=False, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            session   TEXT NOT NULL,
            role      TEXT NOT NULL,
            content   TEXT NOT NULL,
            model     TEXT DEFAULT '',
            ts        REAL NOT NULL
        )
    """)
    c.commit()
    return c


def save_message(session_id: str, role: str, content: str, model: str = "") -> None:
    with _LOCK:
        db = _conn()
        db.execute(
            "INSERT INTO messages (session, role, content, model, ts) VALUES (?,?,?,?,?)",
            (session_id, role, content, model, time.time()),
        )
        db.commit()
        db.close()


def get_messages(session_id: str, limit: int = 100) -> List[Dict]:
    with _LOCK:
        db = _conn()
        rows = db.execute(
            "SELECT role, content, model, ts FROM messages WHERE session=? ORDER BY ts DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
        db.close()
    return [dict(r) for r in reversed(rows)]


def clear_session(session_id: str) -> None:
    with _LOCK:
        db = _conn()
        db.execute("DELETE FROM messages WHERE session=?", (session_id,))
        db.commit()
        db.close()


def list_sessions() -> List[str]:
    with _LOCK:
        db = _conn()
        rows = db.execute(
            "SELECT DISTINCT session FROM messages ORDER BY MAX(ts) DESC"
        ).fetchall()
        db.close()
    return [r[0] for r in rows]
