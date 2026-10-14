"""frontend/services/workspace.py — case-scoped reads and writes.

Nothing here is cached: every value is case state, and a stale one is a wrong
report. All of it is a thin wrapper over an existing endpoint — no business
logic lives in the frontend.
"""
from __future__ import annotations

import time

import requests
import streamlit as st

from urllib.parse import quote

from services.api import (API, api_get, api_post, api_delete, last_activity,
                          invalidate_workspaces)


def sid() -> str:
    return st.session_state.session_id


# ── Chat / documents ────────────────────────────────────────────────────────
def load_history() -> None:
    data = api_post("/history", json={"session_id": sid(), "limit": 80})
    if "messages" in data:
        st.session_state.messages = data["messages"]
    st.session_state["_history_loaded_for"] = sid()


def ensure_history() -> None:
    """Load the saved conversation once per case.

    The chat view used to call load_history() whenever the message list was
    empty, so a case with no conversation paid one POST /history per rerun.
    """
    if st.session_state.get("_history_loaded_for") == sid():
        return
    load_history()


def refresh_files() -> None:
    data = api_get(f"/workspace/{sid()}/files")
    if "files" in data:
        st.session_state.files = data["files"]
        st.session_state.doc_ready = bool(data["files"])
        st.session_state["_files_loaded_for"] = sid()


def ensure_files() -> None:
    """Load the file list once per case.

    The old code re-fetched on every rerun whenever the list came back empty,
    which is exactly the case where nothing can have changed — one HTTP GET per
    keystroke on an empty workspace.
    """
    if st.session_state.get("_files_loaded_for") == sid():
        return
    refresh_files()
    st.session_state["_files_loaded_for"] = sid()


def upload_files(file_objs) -> tuple:
    """POST /upload — (ok, message). Ingestion continues in the background.

    A real timeout: the old call used timeout=None, so a wedged backend pinned
    the Streamlit worker for ever.
    """
    payload = [("files", (f.name, f.getvalue(), f.type)) for f in file_objs]
    try:
        r = requests.post(f"{API}/upload", data={"session_id": sid()},
                          files=payload, timeout=600)
    except Exception as e:
        return False, str(e)[:200]
    if r.status_code != 200:
        return False, r.text[:200]
    return True, ""


def poll_indexing() -> bool:
    """True while ingestion is still running."""
    data = api_get(f"/upload/status/{sid()}")
    st.session_state.index_progress = data.get("progress") or {}
    if data.get("indexing"):
        return True
    st.session_state.indexing = False
    refresh_files()
    load_history()
    return False


def llm_calls():
    """LLM calls the backend has recorded for THIS case, or None.

    GET /llm/ledger/{sid} — an existing endpoint that reads the per-case ledger
    file the backend already writes. It runs no model call and starts no work,
    so it is safe to read while indexing. None means the installation keeps no
    ledger (LLM_LEDGER_ENABLED off) or has recorded nothing yet, and the UI
    then shows no count rather than a made-up one.
    """
    try:
        data = api_get(f"/llm/ledger/{sid()}", timeout=8)
        if not isinstance(data, dict) or "error" in data:
            return None
        total = data.get("total") or {}
        calls = total.get("calls")
        return int(calls) if isinstance(calls, (int, float)) else None
    except Exception:
        return None


def ask(question: str) -> dict:
    r = api_post("/query", json={
        "session_id": sid(),
        "question": question,
        "selected_documents": st.session_state.selected_docs or None,
    })
    # The sidebar groups cases by their last message; a new answer moves this
    # one to the top of "Today".
    try:
        last_activity.clear()
    except Exception:
        pass
    return r


def clear_history() -> dict:
    """DELETE /history/{sid} — removes this case's saved conversation.

    Destructive and irreversible, so every caller confirms first. There is no
    conversation/thread table in the backend: a case has exactly one saved
    conversation, so "start a new chat" means clearing this one.
    """
    r = api_delete(f"/history/{sid()}")
    st.session_state.messages = []
    st.session_state["_history_loaded_for"] = sid()
    try:
        last_activity.clear()
    except Exception:
        pass
    return r


# ── Overrides ───────────────────────────────────────────────────────────────
def load_overrides() -> None:
    """Load saved user overrides from the backend into session state."""
    if not st.session_state.get('rb_department'):
        return  # overrides are filed per department; none chosen yet -> nothing to load
    try:
        from urllib.parse import urlencode
        query = urlencode({'department': st.session_state.get('rb_department'),
                           'report_type': st.session_state.get('rb_report_type') or 'ILA'})
        resp = api_get(f"/overrides/{sid()}?{query}")
        if resp.get("ok"):
            ov = resp.get("overrides", {})
            st.session_state.rb_custom_fields = ov.get("custom_fields", {}) or {}
            st.session_state.rb_custom_sections = ov.get("custom_sections", []) or []
            st.session_state.rb_hidden_sections = ov.get("hidden_sections", []) or []
            st.session_state.rb_selected_photos = ov.get("photos", []) or []
            h = ov.get("header_overrides", {}) or {}
            st.session_state.rb_header = {
                "ref_no":    h.get("ref_no", ""),
                "date":      h.get("date", ""),
                "regarding": h.get("regarding", ""),
            }
            saved = ov.get("field_overrides", {}) or {}
            for k, v in saved.items():
                if v:
                    st.session_state.rb_fields[k] = v
    except Exception:
        pass
    st.session_state.rb_overrides_loaded = True


def save_overrides(patch: dict | None = None) -> None:
    """Persist overrides. Called on explicit user actions only — never on a
    plain rerun, which would be a network round trip per keystroke."""
    try:
        if patch is None:
            patch = {
                "field_overrides":  st.session_state.rb_fields,
                "custom_fields":    st.session_state.rb_custom_fields,
                "custom_sections":  st.session_state.rb_custom_sections,
                "hidden_sections":  st.session_state.rb_hidden_sections,
                "photos":           st.session_state.rb_selected_photos,
                "header_overrides": st.session_state.rb_header,
            }
        if not st.session_state.get('rb_department'):
            return  # never file a case's edits under a department nobody chose
        patch = dict(patch, department=st.session_state.get('rb_department'),
                     report_type=st.session_state.get('rb_report_type') or 'ILA')
        api_post(f"/overrides/{sid()}", json=patch)
    except Exception:
        pass


# ── Policy-item candidates (clauses / warranties / ... / sum insured) ───────
def clause_review() -> dict:
    """Candidates + selections. Read once per rerun and memoised in session
    state so a page with many sections does not re-fetch it repeatedly; any
    selection bumps the token and forces a fresh read."""
    tok = st.session_state.get("_clause_tok", 0)
    key = (sid(), tok)
    cached = st.session_state.get("_clause_cache")
    if cached and cached[0] == key:
        return cached[1]
    data = api_get(f"/overrides/{sid()}/clauses")
    st.session_state["_clause_cache"] = (key, data)
    return data


def bump_clause_review() -> None:
    st.session_state["_clause_tok"] = st.session_state.get("_clause_tok", 0) + 1


def select_candidate(index: int, target_list: str, name: str) -> dict:
    r = api_post(f"/overrides/{sid()}/clauses/select",
                 json={"candidate_index": int(index), "list": target_list, "name": name})
    bump_clause_review()
    return r


def unselect_candidate(order) -> dict:
    r = api_delete(f"/overrides/{sid()}/clauses/select/{order}")
    bump_clause_review()
    return r


# ── Photos ──────────────────────────────────────────────────────────────────
def upload_photo(file_obj):
    try:
        files = {"file": (file_obj.name, file_obj.getvalue(),
                          file_obj.type or "image/jpeg")}
        r = requests.post(f"{API}/photos/{sid()}/upload", files=files, timeout=30)
        if r.status_code == 200:
            bump_photos()
            return r.json().get("photo")
    except Exception as e:
        st.error(f"Photo upload error: {e}")
    return None


def list_photos() -> list:
    """Photos for this case, memoised per rerun.

    The gallery lives inside an expander, and Streamlit runs an expander's body
    whether or not it is open — so this was one HTTP GET on every keystroke in
    the field editor. Same contract as clause_review(): a token bumped by any
    upload or delete forces a fresh read, so the list is never stale."""
    key = (sid(), st.session_state.get("_photo_tok", 0))
    cached = st.session_state.get("_photo_cache")
    if cached and cached[0] == key:
        return cached[1]
    photos = []
    try:
        resp = api_get(f"/photos/{sid()}")
        if resp.get("ok"):
            photos = resp.get("photos", [])
    except Exception:
        pass
    st.session_state["_photo_cache"] = (key, photos)
    return photos


def bump_photos() -> None:
    st.session_state["_photo_tok"] = st.session_state.get("_photo_tok", 0) + 1


def delete_photo(photo_id) -> None:
    try:
        requests.delete(f"{API}/photos/{sid()}/{photo_id}", timeout=10)
    except Exception:
        pass
    bump_photos()


def photo_url(photo: dict) -> str:
    ts = photo.get("added_ts", 0)
    return f"{API}/photos/{sid()}/{photo['id']}?t={int(ts) if ts else 0}"


# ── Report prefetch / jobs ──────────────────────────────────────────────────
def report_profile() -> dict:
    """The report format the case record names, or why the surveyor must choose
    one (GET /report/profile/{sid}, a read). {} when it cannot be read."""
    r = api_get(f"/report/profile/{sid()}")
    return r if isinstance(r, dict) and r.get("status") else {}


def get_prefetch(rtype: str = "", sub: str = "", dept: str = "") -> dict:
    """The case's report data. A READ — it never starts a billed extraction.

    `rtype` names the report type being built, so the backend can hand back
    the occurrence family that belongs to it (ILA: "Occurrence of Loss &
    Observation"; FSR: the four sections). Without it the Builder showed an
    empty occurrence box while the generated PDF carried bullets.
    """
    q = ""
    if rtype:
        q = (f"?report_type={quote(rtype)}&sub_type={quote(sub)}"
             f"&department={quote(dept)}")
    pf = api_get(f"/report/prefetch/{sid()}{q}", timeout=120)
    return pf.get("prefetch", {}) if isinstance(pf, dict) else {}


def prepare_narrative(rtype: str, sub: str, dept: str, regenerate: bool = False) -> dict:
    """EXPLICIT: the report-type narrative (ILA occurrence / the Fire ILA sections)
    is generated once when nothing reusable is saved -- the only billed step of
    opening a report. Called once per report opened, never from a poll; the
    backend reuses a saved asset, so a repeat costs nothing. Returns the same
    prefetch the GET returns."""
    pf = api_post(f"/report/prefetch/{sid()}/narrative",
                  params={"report_type": rtype, "sub_type": sub, "department": dept,
                          "regenerate": bool(regenerate)},
                  timeout=300)
    return pf.get("prefetch", {}) if isinstance(pf, dict) else {}


def _same(a, b) -> bool:
    return " ".join(str(a or "").split()) == " ".join(str(b or "").split())


def adopt_prefetch(prefetch: dict) -> None:
    """A READY prefetch into the Builder: its fields, and the narrative as the
    backend states it -- ready / stale / missing, why, its keys, the values
    handed, and which SAVED values are superseded model copies (autosaves)."""
    fields = dict(prefetch.get("fields", {}) or {})
    st.session_state.rb_fields = fields
    st.session_state.rb_narrative = {
        "status": prefetch.get("narrative_status", ""),
        "reason": prefetch.get("narrative_reason", ""),
        "keys": list(prefetch.get("narrative_keys") or []),
        # every value as handed: what the surveyor has not touched follows a refresh
        "handed": dict(fields),
        "superseded": list(prefetch.get("narrative_superseded_keys") or [])}
    st.session_state.rb_conflicts = list(prefetch.get("material_conflicts") or [])


# ── Material conflicts: the surveyor's confirmation records ─────────────────
CONFIRMATIONS_KEY = "_conflict_confirmations"
CONFIRMATION_BASES = {
    "PHYSICAL_VERIFICATION": "Verified physically at the survey",
    "ORIGINAL_DOCUMENT_SIGHTED": "Original document sighted",
    "WRITTEN_CONFIRMATION": "Written confirmation received",
    "ACKNOWLEDGED_UNRESOLVED": "Acknowledge as unresolved (the report states the readings)",
}


def confirmations() -> dict:
    """{conflict id: record} the surveyor has made (the backend re-validates each)."""
    import json
    try:
        recs = json.loads(st.session_state.rb_fields.get(CONFIRMATIONS_KEY) or "[]")
    except (TypeError, ValueError):
        recs = []
    return {r.get("conflict_id"): r for r in recs if isinstance(r, dict) and r.get("conflict_id")}


def open_conflicts() -> list:
    """The critical conflicts with no confirmation record: a FINAL report waits on them."""
    recs = confirmations()
    return [c for c in st.session_state.get("rb_conflicts") or []
            if c.get("critical") and c.get("id") not in recs]


def record_confirmation(conflict: dict, value: str, basis: str, basis_note: str, by: str) -> str:
    """Add the surveyor's attributed confirmation of ONE conflict. Returns an error
    text, or "" when recorded. Typing in a field never does this."""
    import json
    from datetime import datetime
    if basis not in CONFIRMATION_BASES:
        return "Choose how the value was established."
    if basis != "ACKNOWLEDGED_UNRESOLVED" and not str(value or "").strip():
        return "State the confirmed value."
    if not str(by or "").strip():
        return "State who confirmed it."
    recs = confirmations()
    recs[conflict["id"]] = {"conflict_id": conflict["id"], "readings": conflict.get("note", ""),
                            "confirmed_value": str(value or "").strip(), "basis": basis,
                            "basis_note": str(basis_note or "").strip(),
                            "confirmed_by": str(by).strip(),
                            "confirmed_at": datetime.now().isoformat(timespec="seconds")}
    st.session_state.rb_fields[CONFIRMATIONS_KEY] = json.dumps(list(recs.values()), ensure_ascii=False)
    save_overrides()
    return ""


def restore_superseded() -> None:
    """After the saved overrides are loaded: a saved value the backend identifies
    as a superseded model copy (an autosave, never the surveyor's text) shows the
    current narrative instead."""
    nar = st.session_state.get("rb_narrative") or {}
    for k in nar.get("superseded") or []:
        st.session_state.rb_fields[k] = (nar.get("handed") or {}).get(k, "")


def refresh_narrative(rtype: str, sub: str, dept: str, regenerate: bool = False) -> list:
    """EXPLICIT and billed: write the report narrative again and show it, keeping
    every section the surveyor edited. Returns the keys whose edits were kept."""
    before = st.session_state.get("rb_narrative") or {}
    handed = before.get("handed") or {}
    pf = prepare_narrative(rtype, sub, dept, regenerate=regenerate)
    if not pf.get("fields"):
        return []
    new = pf["fields"]
    # a superseded autosave was already reset to the handed value (restore_superseded),
    # so an untouched value equals what was handed and follows the new narrative --
    # its sections AND what is composed from them (a Fire derived key, its seed);
    # anything else is the surveyor's and is never replaced
    cur, kept = st.session_state.rb_fields, []
    for k in set(new) | set(handed):
        mine = cur.get(k, "")
        # equal to what was handed (blank included) = untouched; a section the
        # surveyor emptied is their state and stays empty
        if _same(mine, handed.get(k)):
            cur[k] = new.get(k, "")
        elif not _same(mine, new.get(k)) and k in (pf.get("narrative_keys") or []):
            kept.append(k)
    st.session_state.rb_narrative = {
        "status": pf.get("narrative_status", ""), "reason": pf.get("narrative_reason", ""),
        "keys": list(pf.get("narrative_keys") or []), "handed": dict(new), "superseded": []}
    st.session_state.rb_conflicts = list(pf.get("material_conflicts") or [])
    return sorted(kept)


def ready_prefetch(rtype: str, sub: str, dept: str, prefetch: dict) -> dict:
    """A ready prefetch with its narrative: when the read says the narrative is
    MISSING, ask for it once for this case + report (explicit, never a poll)."""
    if prefetch.get("status") != "ready" or prefetch.get("narrative_status") != "missing":
        return prefetch
    key = (sid(), rtype, sub, dept)
    done = st.session_state.setdefault("_narrative_prepared", set())
    if key in done:
        return prefetch
    done.add(key)
    return prepare_narrative(rtype, sub, dept) or prefetch


def start_prefetch(dept: str, rtype: str, sub: str, force: bool = False) -> dict:
    """`force=True` is what the Re-Extract buttons send. Without it a prefetch
    that is already ready is returned as-is instead of being billed again."""
    return api_post(f"/report/prefetch/{sid()}/refresh",
                    params={"department": dept, "report_type": rtype,
                            "sub_type": sub, "force": bool(force)})


# Job status is polled from two places in the same render pass (the format
# column and the job watcher), so a two-format build issued four identical GETs
# per rerun — and the watcher fires every 3s. A short TTL collapses the
# duplicates within one pass without ever holding a status across a real poll
# interval.
_JOB_TTL = 1.5


def job_status(job_id: str) -> dict:
    now = time.monotonic()
    cache = st.session_state.setdefault("_job_status_cache", {})
    hit = cache.get(job_id)
    if hit and now - hit[0] < _JOB_TTL:
        return hit[1]
    data = api_get(f"/report/jobs/{job_id}")
    cache[job_id] = (now, data)
    return data


def start_job(payload: dict) -> dict:
    return api_post("/report/jobs/start", json=payload)


def download_job(job_id: str, fallback_name: str) -> tuple:
    """(bytes, filename) or (None, error_message).

    Memoised by job id: a finished job's artifact never changes, and this feeds
    st.download_button, which re-renders on EVERY interaction — so a 2 MB PDF
    was being pulled from the backend again on every keystroke in the editor.
    """
    cached = st.session_state.setdefault("_job_artifacts", {}).get(job_id)
    if cached is not None:
        return cached
    try:
        r = requests.get(f"{API}/report/jobs/{job_id}/download", timeout=60)
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}"
        disp = r.headers.get("Content-Disposition", "")
        name = (disp.split("filename=")[-1].strip('"')
                if "filename=" in disp else fallback_name)
        st.session_state["_job_artifacts"][job_id] = (r.content, name)
        return r.content, name
    except Exception as e:
        return None, str(e)[:80]


def api_post_generate(request: dict) -> dict:
    """POST /report/generate. The ONLY frontend path that can re-run the model,
    and only when the request carries force_regenerate."""
    return api_post("/report/generate", json=request)


# ── Case linking (website API) ──────────────────────────────────────────────
def link_case(query: str, into: str) -> dict:
    """POST /case/lookup — resolve a job number / case id and bind it to a
    workspace. Unchanged contract; this is just the one place that calls it."""
    r = api_post("/case/lookup", json={"input": query.strip(), "session_id": into})
    if r.get("ok"):
        invalidate_workspaces()
    return r


def case_fields(session_id: str) -> dict:
    """GET /case/fields/{sid} — the website-API values already saved for a
    workspace. Used when switching to a case that was linked earlier."""
    return api_get(f"/case/fields/{session_id}")
