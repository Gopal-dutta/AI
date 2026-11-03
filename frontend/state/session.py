"""frontend/state/session.py — session-state contract for the whole UI.

Every key the app reads is declared here with its default, so no view has to
guess whether a key exists. Nothing in this module talks to the backend.
"""
from __future__ import annotations

import time

import streamlit as st

EMPTY_HEADER = {
    "ref_no": "", "date": "", "regarding": "", "policy_no": "",
    "insurer_claim_no": "", "insured_claim_no": "", "insurer": "",
}

DEFAULTS = {
    # workspace / documents / chat
    "messages": [], "session_id": "my_workspace", "doc_ready": False,
    "files": [], "selected_docs": [], "indexing": False, "page": "home",
    "staged_files": [],          # documents chosen in Chat, not yet indexed
    "index_summary": None,       # one-shot result banner after indexing ends
    "upload_error": "",          # last upload failure, shown in Chat
    "stage_note": "",            # one-shot note about the last send in Chat
    # report builder
    "rb_step": 0, "rb_department": None, "rb_report_type": None,
    "rb_sub_type": None, "rb_fields": {}, "rb_prefetch_status": "not_started",
    "rb_jobs": {}, "rb_include_obs": True,
    "rb_custom_fields": {},      # {section_name: [{key, label, value}, ...]}
    "rb_custom_sections": [],    # [{id, name, rows: [{key, label, value}]}]
    "rb_hidden_sections": [],    # section names the user removed
    "rb_selected_photos": [],    # [{id, path, filename}]
    "rb_header": dict(EMPTY_HEADER),
    "rb_overrides_loaded": False,
    "rb_preview": None,          # last report object returned by /report/generate
    # the report narrative as the backend states it: status (ready / stale /
    # missing), reason, its keys, the values handed, the superseded autosaves
    "rb_narrative": {},
    # material conflicts the reconciliation reported (id, tag, note, critical)
    "rb_conflicts": [],
    # the release review of the handed report (Fire ILA): narrative findings, the review
    # of the surveyor's own text, statement blockers -- id, severity, evidence, status
    "rb_review_items": [],
    # Bajaj General Fire FSR: the policy's insurer beside the one the format prints (a read)
    "rb_fsr_insurer": {},
    # whether the backend offers ONE explicit AI correction attempt, and its cap (USD)
    "rb_revision": {},
    # the documents the report data was built from vs the case now (evidence status),
    # common narrative sections and surveyor edits written against earlier evidence
    "rb_evidence": {},
    "rb_common_stale": [],
    "rb_stale_edits": [],
    # website API integration
    "api_fields_loaded": False,
    "api_fields": {},
    "api_job_no": "",
    "api_case_id": None,
    # navigation / shell
    "nav_query": "",             # sidebar search box
    "drawer": None,              # contextual right panel payload
    "recent_cases": [],          # workspaces opened in THIS browser session, newest first
    "confirm_clear_chat": False,
    # transient
    "index_progress": {},
    "rb_uploaded_sigs": set(),
}

# Document types the backend classifier emits, in plain words plus a short
# monogram for the list icon. No emoji: the type is the information.
DOC_LABEL = {
    "POLICY": "Policy", "ENDORSEMENT": "Endorsement", "JIR": "Joint inspection",
    "MOM": "Minutes of meeting", "POLICE": "Police / FIR", "INTIMATION": "Intimation",
    "INVOICE": "Invoice", "STATEMENT": "Statement", "GR_LR": "GR / LR",
    "GENERAL": "Document", "UNKNOWN": "Document",
}
DOC_CODE = {
    "POLICY": "PL", "ENDORSEMENT": "EN", "JIR": "JI", "MOM": "MM",
    "POLICE": "FIR", "INTIMATION": "IN", "INVOICE": "IV", "STATEMENT": "ST",
    "GR_LR": "GR", "GENERAL": "DOC", "UNKNOWN": "DOC",
}

# Case-scoped widget prefixes. Anything matching these is dropped when the
# workspace changes — a value typed in case A must never be shown, or saved,
# in case B.
CASE_WIDGET_PREFIXES = (
    "fld_", "cf_", "hdr_", "_coi_", "_rn_", "ins_", "cs_", "clause_",
    "_deleted_fields_", "_inserted_fields_", "_render_gen_", "_renaming_field_",
    "chat_ro_", "ph_del_", "sugg_", "follow_", "doc_", "si_", "cc_",
)


def init_state() -> None:
    for k, v in DEFAULTS.items():
        if k not in st.session_state:
            st.session_state[k] = (dict(v) if isinstance(v, dict)
                                   else list(v) if isinstance(v, list)
                                   else set(v) if isinstance(v, set) else v)


def reset_rb() -> None:
    """Reset the report builder. Website-API case data is workspace-level and
    deliberately NOT cleared — it survives a report-type change."""
    st.session_state.rb_step = 0
    st.session_state.rb_department = None
    st.session_state.rb_report_type = None
    st.session_state.rb_sub_type = None
    st.session_state.rb_fields = {}
    st.session_state.rb_prefetch_status = "not_started"
    st.session_state.rb_jobs = {}
    st.session_state.pop("_jobs_finished", None)
    st.session_state.pop("_job_artifacts", None)
    st.session_state.pop("_job_status_cache", None)
    st.session_state.rb_custom_fields = {}
    st.session_state.rb_custom_sections = []
    st.session_state.rb_hidden_sections = []
    st.session_state.rb_selected_photos = []
    st.session_state.rb_header = dict(EMPTY_HEADER)
    st.session_state.rb_overrides_loaded = False
    st.session_state.rb_preview = None
    st.session_state.rb_narrative = {}
    st.session_state.rb_conflicts = []
    st.session_state.rb_review_items = []
    st.session_state.rb_fsr_insurer = {}
    st.session_state.rb_revision = {}
    st.session_state.rb_evidence = {}
    st.session_state.rb_common_stale = []
    st.session_state.rb_stale_edits = []
    st.session_state.pop("_reextract_plan", None)
    st.session_state.pop("rb_finalize", None)
    st.session_state.pop("_clause_cache", None)
    # Setup widgets keep their own state; a previous case's choice must not survive.
    for key in ("setup_dept", "setup_rtype", "setup_sub", "setup_fsr_template"):
        st.session_state.pop(key, None)


def clear_case_state() -> None:
    """Switching workspace: drop everything that belongs to the previous case.

    Case isolation in the UI. Widget state is keyed by field name, so a value
    typed in case A would otherwise be shown — and saved — in case B.
    """
    st.session_state.messages = []
    st.session_state.files = []
    st.session_state.selected_docs = []
    st.session_state.doc_ready = False
    st.session_state.index_progress = {}
    st.session_state.rb_uploaded_sigs = set()
    st.session_state.staged_files = []
    st.session_state.index_summary = None
    st.session_state.upload_error = ""
    st.session_state.stage_note = ""
    st.session_state.pop("_llm_calls_cache", None)
    st.session_state.pop("_index_started_at", None)
    st.session_state.pop("_index_poll_at", None)
    st.session_state.drawer = None
    st.session_state.confirm_clear_chat = False
    st.session_state.pop("_photo_cache", None)
    st.session_state.pop("_clause_cache", None)
    st.session_state.pop("_files_loaded_for", None)
    st.session_state.pop("_history_loaded_for", None)
    st.session_state.pop("doc_scope", None)
    for k in list(st.session_state.keys()):
        if str(k).startswith(CASE_WIDGET_PREFIXES):
            st.session_state.pop(k, None)
    reset_rb()


def touch_recent(session_id: str) -> None:
    """Remember that this case was opened, newest first. Browser-session only —
    the backend has no per-user history table, so this is not persisted."""
    rec = [r for r in st.session_state.recent_cases if r.get("id") != session_id]
    rec.insert(0, {"id": session_id, "ts": time.time()})
    st.session_state.recent_cases = rec[:25]


def open_drawer(title: str, rows=None, body: str = "", kind: str = "info") -> None:
    """Show the contextual right-hand panel. `rows` is [(label, value), ...]."""
    st.session_state.drawer = {"title": title, "rows": list(rows or []),
                               "body": body, "kind": kind}


def close_drawer() -> None:
    st.session_state.drawer = None
