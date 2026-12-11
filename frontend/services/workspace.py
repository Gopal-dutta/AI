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


def document_reading(name: str) -> dict:
    """One case document as the backend's deterministic document reader read it (GET, no AI, no credit;
    the reader's own analysis cache). Case-scoped, so never st.cache_data."""
    from urllib.parse import quote
    return api_get(f"/docint/{sid()}/document?name={quote(name)}", timeout=180)


def docint_get(kind: str, **params) -> dict:
    """A Document Analyser read (coverage / information / search / compare / chronology / transactions / review):
    GET, deterministic, no AI, no credit. Case-scoped, so never st.cache_data."""
    from urllib.parse import urlencode
    q = urlencode({k: v for k, v in params.items() if v not in (None, "")})
    return api_get(f"/docint/{sid()}/{kind}" + (f"?{q}" if q else ""), timeout=300)


def docint_ask(question: str, documents=None, context=None, assisted: bool = False) -> dict:
    """POST /docint/{case}/ask -- an evidence-grounded answer. Deterministic (no provider, no credit) unless `assisted`
    is requested AND the backend has model assistance enabled; the answer's `mode` / `assisted` say which ran."""
    return api_post(f"/docint/{sid()}/ask", json=dict(question=question, documents=documents or None,
                                                       context=context or None, assisted=bool(assisted)), timeout=300)


def docint_preview(name: str, version: str = "", sha256: str = "", page: int = 1, highlight: str = "") -> dict:
    """The original document as the backend renders it: {png, headers} for a PDF page / image, {structured} for a
    DOCX / XLSX / CSV / TXT text preview, {error, code} for a missing / mismatched / unsupported source."""
    try:
        r = requests.get(f"{API}/docint/{sid()}/preview", params=dict(name=name, version=version, sha256=sha256,
                         page=page, highlight=highlight), timeout=120)
    except Exception as e:
        return {"error": str(e)}
    if r.status_code != 200:
        try:
            d = (r.json() or {}).get("detail") or {}
        except Exception:
            d = {}
        return {"error": d.get("detail") if isinstance(d, dict) else str(d), "code": d.get("code") if isinstance(d, dict) else "",
                "status": r.status_code}
    if r.headers.get("content-type", "").startswith("image/"):
        return {"png": r.content, "headers": dict(r.headers)}
    return {"structured": r.json()}


def docint_review_submit(decision: dict, token: str) -> dict:
    """POST one review decision with the reviewer's token (Authorization header); the actor is the backend's."""
    try:
        r = requests.post(f"{API}/docint/{sid()}/review", json=decision,
                          headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=300)
        body = r.json()
    except Exception as e:
        return {"error": str(e)}
    if r.status_code != 200:
        d = body.get("detail") if isinstance(body, dict) else body
        return {"error": (d or {}).get("detail") if isinstance(d, dict) else str(d),
                "code": (d or {}).get("code") if isinstance(d, dict) else "", "status": r.status_code,
                "current_token": (d or {}).get("current_token") if isinstance(d, dict) else None}
    return body if isinstance(body, dict) else {"error": "unexpected response"}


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


def cost_ledger():
    """The per-case AI cost ledger (GET /llm/ledger/{sid}: totals, per-operation, the last
    rows), or None. A read of the backend's own ledger file -- it calls no model and
    starts no work."""
    try:
        data = api_get(f"/llm/ledger/{sid()}", timeout=8)
        return data if isinstance(data, dict) and "error" not in data else None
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
def _saved_fire_narrative_blank(key, value, overrides, department, report_type):
    """Only an attributed Fire edit may restore an intentional empty value: a Fire ILA narrative
    section, or the Bajaj General Fire FSR's enclosure list (otherwise the suggestion would show
    again on screen while the report prints the surveyor's empty list).

    Legacy empty autosaves and API fields keep their established behaviour.
    """
    keys = {"ILA": {"fire_preamble", "about_the_insured", "fire_construction", "fire_circumstances",
                    "fire_newspaper_police_report", "fire_nature_extent", "fire_observations_final",
                    "fire_pp_cause", "fire_insured_claim"},
            # the Bajaj General Fire FSR's enclosure list the surveyor deliberately emptied
            "FSR": {"bfsr_enclosures"}}
    rtype = str(report_type).upper()
    if str(department).casefold() != "fire" or key not in keys.get(rtype, ()):
        return False
    profile = (overrides.get("field_edit_provenance") or {}).get("fire:" + rtype) or {}
    record = profile.get(key) or {}
    return (value == "" and record.get("source") == "manual" and record.get("value") == ""
            and bool(record.get("original_value") or record.get("edited_at")))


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
                "page1_photo": h.get("page1_photo", ""),
            }
            saved = ov.get("field_overrides", {}) or {}
            for k, v in saved.items():
                if v or _saved_fire_narrative_blank(k, v, ov, st.session_state.get('rb_department'),
                                                    st.session_state.get('rb_report_type') or 'ILA'):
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
    # the fields on screen were just replaced (first open, re-open, Re-Extract): the saved
    # edits are applied on top again, or the next save would post the fresh values over them
    st.session_state.rb_overrides_loaded = False
    st.session_state.rb_narrative = {
        "status": prefetch.get("narrative_status", ""),
        "reason": prefetch.get("narrative_reason", ""),
        "failure": prefetch.get("narrative_failure"),
        "keys": list(prefetch.get("narrative_keys") or []),
        # every value as handed: what the surveyor has not touched follows a refresh
        "handed": dict(fields),
        "superseded": list(prefetch.get("narrative_superseded_keys") or [])}
    st.session_state.rb_conflicts = list(prefetch.get("material_conflicts") or [])
    st.session_state.rb_review_items = list(prefetch.get("review_items") or [])
    # Bajaj General Fire FSR: the policy's insurer beside the one the format prints (a read)
    st.session_state.rb_fsr_insurer = dict(prefetch.get("fsr_insurer") or {})
    st.session_state.rb_revision = {"enabled": bool(prefetch.get("revision_enabled")),
                                    "cap": float(prefetch.get("revision_cap_usd") or 0.0)}
    # whether the case's documents are still the ones this data was built from, and which
    # common narrative sections / surveyor edits were written against earlier evidence
    st.session_state.rb_evidence = dict(prefetch.get("evidence") or {})
    st.session_state.rb_common_stale = list(prefetch.get("common_narrative_stale") or [])
    st.session_state.rb_stale_edits = list(prefetch.get("stale_edits") or [])


def revise_section(section: str, by: str, max_cost_usd: float, rtype: str, sub: str, dept: str) -> dict:
    """EXPLICIT and billed: ONE AI correction attempt of a failed narrative section, within
    the stated cost cap (the backend refuses when revision is off, the text is the
    surveyor's, or this text was already attempted). Returns the backend's answer."""
    r = api_post(f"/report/prefetch/{sid()}/narrative/revise",
                 json={"section": section, "authorized": True, "authorized_by": str(by or "").strip(),
                       "max_cost_usd": float(max_cost_usd or 0.0), "department": dept,
                       "report_type": rtype, "sub_type": sub}, timeout=300)
    return r if isinstance(r, dict) else {"error": "no answer"}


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


# ── The release review (Fire ILA): narrative findings, the surveyor's own text ──
# The backend states each item (id, severity, the exact text, evidence, action, status);
# the surveyor's resolution is the SAME attributed record as a conflict confirmation,
# stored under CONFIRMATIONS_KEY. The backend re-validates every record at generation.
FINDING_BASES = {
    "PHYSICAL_VERIFICATION": "Verified physically at the survey",
    "ORIGINAL_DOCUMENT_SIGHTED": "Original document sighted",
    "WRITTEN_CONFIRMATION": "Written confirmation received",
    "EVIDENCE_LOCATED": "Supporting evidence located (name the document and page)",
    "REVIEWED_NOT_MATERIAL": "Reviewed - not material to this loss (state why)",
    "ACKNOWLEDGED_AS_WRITTEN": "Reviewed - the text stands as written",
}
SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2}


def review_items() -> list:
    """The handed release review, most severe first."""
    items = [i for i in st.session_state.get("rb_review_items") or [] if isinstance(i, dict)]
    return sorted(items, key=lambda i: (SEVERITY_ORDER.get(i.get("severity"), 3), i.get("section") or ""))


def finding_bases(item: dict) -> dict:
    """The bases that can resolve this item: a CRITICAL finding is never resolved by
    'the text stands' -- the text is corrected, or the evidence for it is recorded."""
    if item.get("severity") == "critical":
        return {k: v for k, v in FINDING_BASES.items() if k != "ACKNOWLEDGED_AS_WRITTEN"}
    return dict(FINDING_BASES)


def fsr_final_blockers():
    """Bajaj General Fire FSR: what a FINAL issue still waits for, as the server listed it for the
    latest preview (the report as posted, your edits included); None while no preview was built.
    The server re-checks on every FINAL request."""
    model = (st.session_state.get("rb_preview") or {}).get("fire_fsr")
    if not isinstance(model, dict):
        return None
    return [b for b in model.get("release_blockers") or [] if isinstance(b, dict)]


def open_review_items() -> list:
    """The CRITICAL / MAJOR items with no resolution record: a FINAL report waits on them
    (a record made here is re-validated by the backend; opening or saving the Builder
    never makes one)."""
    recs = confirmations()
    return [i for i in review_items() if i.get("resolution") == "confirmation"
            and i.get("severity") in ("critical", "major") and i.get("id") not in recs]


def record_resolution(item: dict, basis: str, basis_note: str, by: str) -> str:
    """Add the surveyor's attributed resolution of ONE review item. Returns an error
    text, or "" when recorded. Typing in a field never does this."""
    import json
    from datetime import datetime
    if basis not in finding_bases(item):
        return ("A critical finding is resolved by correcting the text or recording the evidence for it."
                if basis == "ACKNOWLEDGED_AS_WRITTEN" else "Choose how the finding was resolved.")
    if basis != "ACKNOWLEDGED_AS_WRITTEN" and not str(basis_note or "").strip():
        return "Name the evidence (document and page) or the reason in the note."
    if not str(by or "").strip():
        return "State who reviewed it."
    recs = confirmations()
    recs[item["id"]] = {"conflict_id": item["id"], "readings": item.get("note", ""), "confirmed_value": "",
                        "basis": basis, "basis_note": str(basis_note or "").strip(),
                        "confirmed_by": str(by).strip(),
                        "confirmed_at": datetime.now().isoformat(timespec="seconds")}
    st.session_state.rb_fields[CONFIRMATIONS_KEY] = json.dumps(list(recs.values()), ensure_ascii=False)
    save_overrides()
    return ""


def withdraw_resolution(item_id: str) -> None:
    import json
    recs = confirmations()
    recs.pop(item_id, None)
    st.session_state.rb_fields[CONFIRMATIONS_KEY] = json.dumps(list(recs.values()), ensure_ascii=False)
    save_overrides()


# ── Fire ILA: an explicit override of a case-record (API) value ──────────────
API_OVERRIDES_KEY = "_api_display_overrides"


def api_overrides() -> dict:
    """{field key: override record} (the backend re-validates each against the API value)."""
    import json
    try:
        recs = json.loads(st.session_state.rb_fields.get(API_OVERRIDES_KEY) or "{}")
    except (TypeError, ValueError):
        recs = {}
    return recs if isinstance(recs, dict) else {}


def record_api_override(key: str, api_value: str, value: str, basis: str, by: str) -> str:
    """Record ONE attributed override of the displayed case-record value of `key`. Returns
    an error text, or "" when recorded. Typing into the field never does this."""
    import json
    from datetime import datetime
    if not str(value or "").strip():
        return "State the value to print."
    if not str(basis or "").strip():
        return "State the basis for overriding the case record."
    if not str(by or "").strip():
        return "State who authorised it."
    recs = api_overrides()
    recs[key] = {"value": str(value).strip(), "api_value": str(api_value or ""),
                 "basis": str(basis).strip(), "by": str(by).strip(),
                 "at": datetime.now().isoformat(timespec="seconds")}
    st.session_state.rb_fields[API_OVERRIDES_KEY] = json.dumps(recs, ensure_ascii=False)
    save_overrides()
    return ""


def withdraw_api_override(key: str) -> None:
    import json
    recs = api_overrides()
    recs.pop(key, None)
    st.session_state.rb_fields[API_OVERRIDES_KEY] = json.dumps(recs, ensure_ascii=False)
    save_overrides()


# ── The statement review (Fire ILA): the surveyor's explicit approvals ──────
STATEMENT_APPROVALS_KEY = "_statement_approval"
STATEMENT_BASIS = "SOURCE_COMPARED"     # backend statement_fidelity.APPROVAL_BASES


def statement_approvals() -> dict:
    """{statement id: approval record} the surveyor has made (the backend
    re-validates each against the source and the exact text)."""
    import json
    try:
        recs = json.loads(st.session_state.rb_fields.get(STATEMENT_APPROVALS_KEY) or "[]")
    except (TypeError, ValueError):
        recs = []
    recs = [recs] if isinstance(recs, dict) else recs
    return {r.get("statement_id"): r for r in recs if isinstance(r, dict) and r.get("statement_id")}


def record_statement_approval(record: dict) -> None:
    """Store ONE explicit review record (replacing an earlier one of the same
    statement) and persist it. Only the Approve action calls this."""
    import json
    recs = statement_approvals()
    recs[record["statement_id"]] = record
    st.session_state.rb_fields[STATEMENT_APPROVALS_KEY] = json.dumps(list(recs.values()), ensure_ascii=False)
    save_overrides()


def withdraw_statement_approval(statement_id: str) -> None:
    import json
    recs = statement_approvals()
    recs.pop(statement_id, None)
    st.session_state.rb_fields[STATEMENT_APPROVALS_KEY] = json.dumps(list(recs.values()), ensure_ascii=False)
    save_overrides()


def statement_page_image(document: str, page: int, source_hash: str = "") -> bytes | None:
    """One source page of a case document as PNG (a local render on the backend;
    no OCR, no provider). Memoised per case + document version + page."""
    key = (sid(), document, int(page), source_hash)
    memo = st.session_state.setdefault("_stmt_page_png", {})
    if key in memo:
        return memo[key]
    try:
        r = requests.get(f"{API}/report/statement/{quote(sid(), safe='')}/page",
                         params={"document": document, "page": int(page)}, timeout=30)
        data = r.content if r.status_code == 200 else None
    except Exception:
        data = None
    memo[key] = data
    return data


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
        "failure": pf.get("narrative_failure"),
        "keys": list(pf.get("narrative_keys") or []), "handed": dict(new), "superseded": []}
    st.session_state.rb_conflicts = list(pf.get("material_conflicts") or [])
    st.session_state.rb_review_items = list(pf.get("review_items") or [])
    st.session_state.rb_fsr_insurer = dict(pf.get("fsr_insurer") or {})
    st.session_state.rb_evidence = dict(pf.get("evidence") or {})
    st.session_state.rb_common_stale = list(pf.get("common_narrative_stale") or [])
    st.session_state.rb_stale_edits = list(pf.get("stale_edits") or [])
    return sorted(kept)


def ready_prefetch(rtype: str, sub: str, dept: str, prefetch: dict) -> dict:
    """A ready prefetch with its narrative: when the read says the narrative is
    MISSING, ask for it once for this case + report (explicit, never a poll)."""
    if prefetch.get("status") != "ready" or prefetch.get("narrative_status") != "missing":
        return prefetch
    if prefetch.get("narrative_reason") == "GENERATION_FAILED":
        return prefetch          # the last attempt failed: retrying is the surveyor's explicit click
    key = (sid(), rtype, sub, dept)
    done = st.session_state.setdefault("_narrative_prepared", set())
    if key in done:
        return prefetch
    done.add(key)
    return prepare_narrative(rtype, sub, dept) or prefetch


def reextract_plan(dept: str, rtype: str, sub: str) -> dict:
    """GET /report/prefetch/{sid}/plan -- a READ: what a Re-Extract would re-read, reuse and
    rewrite, with its ESTIMATED cost. Calls no model and starts nothing."""
    r = api_get(f"/report/prefetch/{sid()}/plan?department={quote(dept)}&report_type={quote(rtype)}"
                f"&sub_type={quote(sub)}", timeout=60)
    return r if isinstance(r, dict) else {}


def remove_document(name: str) -> dict:
    """DELETE /workspace/{sid}/files/{name}: the document leaves the case (the backend keeps
    a copy for audit and drops its vectors). The report data then says the evidence changed."""
    r = api_delete(f"/workspace/{sid()}/files/{quote(name, safe='')}")
    refresh_files()
    return r if isinstance(r, dict) else {}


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
